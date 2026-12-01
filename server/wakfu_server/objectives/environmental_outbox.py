"""Poll shared monster outboxes independently of selected character refresh."""

from . import (
    environmental_destroy_publication,
    environmental_group_publication,
    environmental_service,
    lenaldix_expedition,
)


def _recover_expeditions(store, world, groups, players, record):
    from psycopg import Error as DatabaseError
    from wakfu_server.territory_cells import region_at

    occupied_sites = set()
    for player in players:
        map_id = player["map_id"]
        if player["instance_id"] != 0 or map_id not in lenaldix_expedition.COMBAT_MAPS:
            continue
        try:
            site = (map_id, region_at(map_id, player["x"], player["y"]))
        except ValueError:
            continue
        if site in lenaldix_expedition.REGION_SITES:
            occupied_sites.add(site)
    for map_id, region_id in sorted(occupied_sites):
        try:
            lenaldix_expedition.poll(
                store,
                world,
                groups,
                dict(map_id=map_id, instance_id=0, region_id=region_id),
            )
        except (DatabaseError, ValueError) as error:
            if record is None:
                raise
            record(
                event="lenaldix_expedition_poll_deferred",
                map_id=map_id,
                region_id=region_id,
                reason=str(error),
            )


def publish_pending_scopes(store, world, groups, *, record=None):
    """Drain each occupied scope once using its existing publication fences."""
    from wakfu_server.world import WorldBatchDeliveryDeferred

    players = world.ecology_snapshot()
    if not players:
        return 0
    _recover_expeditions(store, world, groups, players, record)
    scopes = sorted({(row["map_id"], row["instance_id"]) for row in players})
    maps, instances = map(list, zip(*scopes))
    # This unlocked read only skips empty work. The existing publishers each
    # revalidate the live scope, ownership, row locks and delivery receipt.
    with store.connection() as db:
        pending = db.execute(
            """
            SELECT s.map_id, s.instance_id, flags.destroy_pending, flags.group_pending
            FROM unnest(%s::integer[], %s::bigint[]) AS s(map_id, instance_id)
            CROSS JOIN LATERAL (
                SELECT EXISTS (
                    SELECT 1
                    FROM environmental_owned_groups o
                    JOIN environmental_destroy_publications p
                        USING (instance_id, group_ordinal)
                    WHERE o.map_id = s.map_id AND o.world_instance_id = s.instance_id
                      AND p.published_at_ms IS NULL
                ) AS destroy_pending, EXISTS (
                    SELECT 1
                    FROM environmental_owned_groups o
                    JOIN environmental_group_publications p
                        USING (instance_id, group_ordinal)
                    WHERE o.map_id = s.map_id AND o.world_instance_id = s.instance_id
                      AND p.published_at_ms IS NULL AND p.superseded_at_ms IS NULL
                ) AS group_pending
            ) AS flags
            WHERE flags.destroy_pending OR flags.group_pending
            ORDER BY s.map_id, s.instance_id
            """,
            (maps, instances),
        ).fetchall()
    if not pending:
        return 0
    now_ms = environmental_service._clock(store, None)
    sent = 0
    for row in pending:
        for kind, publisher in (
            ("destroy", environmental_destroy_publication),
            ("group", environmental_group_publication),
        ):
            if not row[kind + "_pending"]:
                continue
            try:
                sent += publisher.publish(
                    store,
                    world,
                    groups,
                    map_id=row["map_id"],
                    instance_id=row["instance_id"],
                    now_ms=now_ms,
                )
            except WorldBatchDeliveryDeferred:
                # A disconnected peer's batch stays pending for the next tick.
                continue
            except Exception as error:
                if record is None:
                    raise
                record(
                    event="environmental_outbox_publish_failed",
                    map_id=row["map_id"],
                    instance_id=row["instance_id"],
                    kind=kind,
                    error_type=type(error).__name__,
                    reason=str(error),
                )
    return sent
