"""Award the certificate for an earned Lv51–65 Guild of Hunters quest."""

from . import conversation_supplies, mission_toolkit, rewards, storage

QUEST = 3878
OBJECTIVE = 8268
REGIONAL_ARRIVAL = 8274
CERTIFICATE = 24202
WEEKLY = 3763
CATEGORY = 691
ISSUERS = {(711, 2786, 432), (455, 5412, 1464)}


def pending(state):
    return (
        QUEST in state["running"]
        and REGIONAL_ARRIVAL in state["objectives"]
        and OBJECTIVE not in state["objectives"]
    )


def earned(db, character):
    """Require this owner's accepted quest and persisted qualifying victory."""
    return (
        db.execute(
            """SELECT 1
        FROM recurring_hunter_acceptances a
        JOIN recurring_hunter_victories v
          USING(character_id,definition_id,period_index,version)
        JOIN recurring_hunter_contracts c USING(definition_id,version)
        WHERE a.account_id=%s AND a.character_id=%s
          AND a.completed_at_ms IS NOT NULL
          AND v.occurred_at_ms BETWEEN a.accepted_at_ms AND a.completed_at_ms
          AND a.real_level>=51 AND c.minimum_level=51 AND (
            a.definition_id=%s OR EXISTS (
                SELECT 1
                FROM recurring_hunter_daily_members m
                JOIN recurring_hunter_daily_pools p USING(pool_version)
                WHERE m.category_id=%s AND m.definition_id=a.definition_id
                  AND m.version=a.version AND p.sealed
            )
          )
        LIMIT 1""",
            (character["account_id"], character["id"], WEEKLY, CATEGORY),
        ).fetchone()
        is not None
    )


def settle(db, store, character, state, actor, action_id):
    """Called by the authenticated spoken-objective producer under the owner lock."""
    from wakfu_server.ecology_feedback import information

    source = actor["map_id"], actor["reference_id"], action_id
    if (
        source not in ISSUERS
        or character["map_id"] != actor["map_id"]
        or character.get("instance_id", 0) != 0
        or not pending(state)
    ):
        return []
    if not earned(db, character):
        return [
            information(
                "Complete a level 51–65 boss hunt from the Guild of Hunters. "
                "Magnum can offer the hunt. Return here to collect your certificate."
            )
        ]

    try:
        with db.transaction():
            packets = mission_toolkit.settle(
                db,
                store,
                character,
                token="ouginak-guild-certificate",
                kind="npc_spoken",
                reference=OBJECTIVE,
            )
            if OBJECTIVE not in storage.load_locked(db, character["id"])["objectives"]:
                return packets
            if not conversation_supplies.quantity(character, CERTIFICATE):
                packets.extend(rewards._item(db, store, character, CERTIFICATE, 1))
    except rewards.RewardCapacity:
        return [
            information("Make room in your quest inventory to take the certificate.")
        ]
    return packets
