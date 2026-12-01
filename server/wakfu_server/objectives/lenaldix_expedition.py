"""Public expeditions opened by a real harvest, portal trip and two victories."""

from dataclasses import dataclass
from hashlib import sha256
import logging

from psycopg import Error as DatabaseError

from . import environmental_presence as presence
from . import environmental_storage as storage

SETTING = "lenaldix_public_expedition_v1"
MAP = 1384
REGION = 93301
PORTAL_APPROACH = (-113, -52, 2)
OUTBOUND = (34736, 4647, MAP, 604, (0, 0, 7))
RETURN = (34800, 1292, 604, MAP, PORTAL_APPROACH)
HARVEST_REFERENCE = 379
HARVEST_ACTIONS = {2: 941, 3: 942}
HARVEST_PRODUCT = 11472
GUARDIAN = (4385, 140)
BOSS = (2630, 143)
WINDOW_MS = 30 * 60 * 1000
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Expedition:
    key: str
    map_id: int
    region_id: int
    outbound: tuple
    return_route: tuple
    harvest_reference: int
    harvest_actions: dict
    harvest_product: int
    opponents: tuple
    briefing: str
    opening_hint: str
    return_hint: str

    @property
    def scope(self):
        return self.map_id, 0


LENALDIX = Expedition(
    SETTING,
    MAP,
    REGION,
    OUTBOUND,
    RETURN,
    HARVEST_REFERENCE,
    HARVEST_ACTIONS,
    HARVEST_PRODUCT,
    (GUARDIAN, BOSS),
    "Harvest a mature bush outside Lenald Prison, then take the prison passage and return to track the quarry. A forester can help open the route.",
    "A public expedition is open. Enter the Lenald Prison passage and return to look for its guardian.",
    "The passage is complete. Look for the expedition guardian outside the prison.",
)
GLACIER = Expedition(
    "glacier_public_expedition_v1",
    1390,
    93701,
    (22145, 1644, 1390, 821, (2, 13, 14)),
    (22111, 1645, 821, 1390, (-95, -161, 16)),
    533,
    {1: 1303},
    17490,
    ((4386, 153), (2743, 158)),
    "Mine a vein in the glacier hunting grounds, then take the nearby passage and return to track the quarry. A miner can help open the route.",
    "A public expedition is open. Take the nearby passage and return to look for its guardian.",
    "The passage is complete. Look for the expedition guardian near the return portal.",
)
GARDEN = Expedition(
    "garden_public_expedition_v1",
    1384,
    93801,
    (34767, 4646, 1384, 1393, (670, 673, 0)),
    (34776, 4643, 1393, 1384, (-65, -220, 3)),
    556,
    {3: 1387},
    18121,
    ((5479, 153), (5480, 158)),
    "Harvest a mature crop in the southern Wabbit gardens, then cross the nearby passage and return to track the quarry. A farmer can help open the route.",
    "A public expedition is open. Enter the garden passage and return to look for its guardian.",
    "The passage is complete. Look for the expedition guardian near the garden entrance.",
)

EXPEDITIONS = (LENALDIX, GLACIER, GARDEN)
HUNT_TARGETS = {route.opponents[-1][0]: route for route in EXPEDITIONS}
HARVEST_SITES = {
    (route.map_id, route.harvest_reference): route for route in EXPEDITIONS
}
REGION_SITES = {(route.map_id, route.region_id): route for route in EXPEDITIONS}
TRAVEL_ROUTES = {
    trip: route
    for route in EXPEDITIONS
    for trip in (route.outbound, route.return_route)
}
TRAVEL_ELEMENTS = frozenset(trip[0] for trip in TRAVEL_ROUTES)
COMBAT_MAPS = frozenset(route.map_id for route in EXPEDITIONS)


def optional(db, operation, *args, **kwargs):
    """Isolate this expedition from the native action that produced its fact."""
    try:
        with db.transaction():
            return operation(db, *args, **kwargs)
    except (DatabaseError, ValueError):
        LOGGER.exception("Public expedition could not record %s", operation.__name__)
        return ()


def enabled(db, profile=LENALDIX):
    row = db.execute(
        "SELECT value FROM settings WHERE name=%s", (profile.key,)
    ).fetchone()
    return (
        row is not None
        and isinstance(row["value"], dict)
        and row["value"].get("enabled") is True
    )


def assignment_hint(db, target_id):
    profile = HUNT_TARGETS.get(target_id)
    if profile is None or not enabled(db, profile):
        return ()
    from wakfu_server.ecology_feedback import information

    return (information(profile.briefing),)


def _now(store):
    return int(store.now().timestamp() * 1000)


def _live(db, profile, now_ms):
    return db.execute(
        "SELECT e.*,l.stage FROM environmental_event_instances e "
        "JOIN lenaldix_expeditions l USING(instance_id) WHERE e.profile_key=%s "
        "AND e.state='active' AND (e.map_id,e.world_instance_id,e.region_id)=(%s,0,%s) "
        "AND e.started_at_ms<=%s AND e.deadline_ms>%s FOR UPDATE OF e,l",
        (profile.key, profile.map_id, profile.region_id, now_ms, now_ms),
    ).fetchone()


def harvested(db, store, character, resource, token, *, action_id, outcome):
    """Open one public cycle from the same transaction as the real harvest."""
    profile = HARVEST_SITES.get((resource["map_id"], resource["resource_reference"]))
    if (
        profile is None
        or resource["instance_id"] != 0
        or profile.harvest_actions.get(resource["stage"]) != action_id
        or outcome["item_reference"] != profile.harvest_product
        or outcome["quantity"] <= 0
        or (character["map_id"], character["instance_id"]) != profile.scope
    ):
        return ()
    from wakfu_server.territory_cells import region_at

    try:
        resource_region = region_at(profile.map_id, resource["x"], resource["y"])
        owner_region = region_at(profile.map_id, character["x"], character["y"])
    except ValueError:
        return ()
    if (resource_region, owner_region) != (
        profile.region_id,
        profile.region_id,
    ) or not enabled(db, profile):
        return ()
    now_ms = _now(store)
    storage._scope_lock(db, *profile.scope)
    if (
        db.execute(
            "SELECT 1 FROM environmental_event_instances "
            "WHERE profile_key=%s AND deadline_ms>%s LIMIT 1",
            (profile.key, now_ms),
        ).fetchone()
        is not None
    ):
        return ()
    receipt = db.execute(
        "SELECT 1 FROM resource_harvest_receipts h JOIN characters c "
        "ON (c.account_id,c.id)=(h.account_id,h.character_id) "
        "WHERE h.token=%s AND c.id=%s AND h.resource_uid=%s AND h.action_id=%s "
        "AND h.result->>'item_reference'=%s AND (h.result->>'quantity')::int>0",
        (
            token,
            character["id"],
            resource["resource_uid"],
            action_id,
            str(profile.harvest_product),
        ),
    ).fetchone()
    if (
        receipt is None
        or db.execute(
            "SELECT 1 FROM lenaldix_expeditions WHERE harvest_token=%s", (token,)
        ).fetchone()
        is not None
    ):
        return ()

    from wakfu_server.native_catalog import release

    # The regular scheduler never admits this profile. Its sealed event row is
    # shared authority for the ordinary group registry, outbox and expiry.
    digest = sha256(
        repr(
            (
                profile.scope,
                profile.region_id,
                profile.outbound,
                profile.return_route,
                profile.harvest_reference,
                *profile.opponents,
                WINDOW_MS,
            )
        ).encode()
    ).hexdigest()
    db.execute(
        "INSERT INTO environmental_runtime_profiles "
        "(profile_key,version,family,mode,map_id,region_id,duration_ms,anchor_ms,"
        "level_min,level_max,authority,source_sha256,catalog_revision,enabled,sealed) "
        "VALUES(%s,1,'group_defeat','collaborative',%s,%s,%s,0,1,245,%s,%s,%s,false,true) "
        "ON CONFLICT(profile_key,version) DO NOTHING",
        (
            profile.key,
            profile.map_id,
            profile.region_id,
            WINDOW_MS,
            "Wakemu public expedition",
            digest,
            release(),
        ),
    )
    event = db.execute(
        "INSERT INTO environmental_event_instances "
        "(profile_key,version,map_id,world_instance_id,region_id,cycle_key,started_at_ms,deadline_ms) "
        "VALUES(%s,1,%s,0,%s,%s,%s,%s) RETURNING instance_id",
        (
            profile.key,
            profile.map_id,
            profile.region_id,
            now_ms,
            now_ms,
            now_ms + WINDOW_MS,
        ),
    ).fetchone()
    db.execute(
        "INSERT INTO lenaldix_expeditions(instance_id,harvest_token) VALUES(%s,%s)",
        (event["instance_id"], token),
    )
    from wakfu_server.ecology_feedback import information

    return (information(profile.opening_hint),)


def _route_identity(source, destination, route):
    if (
        source["instance_id"] != 0
        or destination["instance_id"] != 0
        or route.get("source_map") != source["map_id"]
        or (source["id"], source["account_id"])
        != (destination["id"], destination["account_id"])
    ):
        return None
    return (
        route.get("interactive_element_id"),
        route.get("destination_id"),
        source["map_id"],
        destination["map_id"],
        tuple(destination[axis] for axis in "xyz"),
    )


def transported(db, store, source, destination, route):
    """Require the same selected owner to travel out and back during this cycle."""
    identity = _route_identity(source, destination, route)
    profile = TRAVEL_ROUTES.get(identity)
    if profile is None or not enabled(db, profile):
        return ()
    now_ms = _now(store)
    storage._scope_lock(db, *profile.scope)
    event = _live(db, profile, now_ms)
    if event is None or event["stage"] != 0:
        return ()
    owner = (event["instance_id"], source["id"], source["account_id"])
    if identity == profile.outbound:
        db.execute(
            "INSERT INTO lenaldix_expedition_trips "
            "(instance_id,character_id,account_id,departed_at_ms) VALUES(%s,%s,%s,%s) "
            "ON CONFLICT(instance_id,character_id) DO NOTHING",
            (*owner, now_ms),
        )
        return ()
    trip = db.execute(
        "UPDATE lenaldix_expedition_trips SET returned_at_ms=%s WHERE instance_id=%s "
        "AND character_id=%s AND account_id=%s AND returned_at_ms IS NULL "
        "AND departed_at_ms<=%s RETURNING character_id",
        (now_ms, *owner, now_ms),
    ).fetchone()
    if trip is None:
        return ()
    db.execute(
        "UPDATE lenaldix_expeditions SET stage=1 WHERE instance_id=%s",
        (event["instance_id"],),
    )
    from wakfu_server.ecology_feedback import information

    return (information(profile.return_hint),)


def poll(store, world, groups, location):
    """Recover a pending native group on the next ordinary exploration poll."""
    profile = REGION_SITES.get((location["map_id"], location["region_id"]))
    if profile is None or location["instance_id"] != 0:
        return
    occupied = presence.capture(*profile.scope, world=world)
    if occupied is None:
        return
    with groups.lock, store.connection() as db:
        if not enabled(db, profile):
            return
        now_ms = _now(store)
        storage._scope_lock(db, *profile.scope)
        event = _live(db, profile, now_ms)
        if event is None or event["stage"] not in (1, 2):
            return
        ordinal = event["stage"] - 1
        if (
            db.execute(
                "SELECT 1 FROM environmental_owned_groups WHERE instance_id=%s AND group_ordinal=%s",
                (event["instance_id"], ordinal),
            ).fetchone()
            is not None
        ):
            return
        if not db.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS held",
            (f"monster-population:{profile.map_id}:0",),
        ).fetchone()["held"]:
            return

        from .environmental_archmonster_geometry import plan_geometry
        from .environmental_group_population import register_owned_group
        from wakfu_server.monsters import owned_instance
        from wakfu_server.npc_actor_identity import allocate_block

        reference, level = profile.opponents[ordinal]
        point = plan_geometry(
            db,
            *profile.scope,
            profile.region_id,
            reference,
            level,
            taken=(),
            near=(profile.return_route[-1], 8),
        )
        if point is None or not presence.current(occupied, *profile.scope):
            return
        identity = allocate_block(db, 1)
        member = owned_instance(
            reference,
            level,
            -identity,
            map_id=profile.map_id,
            instance_id=0,
            x=point[0],
            y=point[1],
            z=point[2],
        )
        register_owned_group(
            db, event, groups, ordinal, reference, identity, [member], now_ms=now_ms
        )


def settle(db, store, *, fight_id, scene, killed, eligible):
    """Advance only an authenticated original group victory after lease settlement."""
    if scene is None or not eligible or scene.get("group_lease") is None:
        return
    key, _generation, lease_fight_id, revision = scene["group_lease"]
    scope = scene["map_id"], scene["instance_id"]
    if tuple(key[:2]) != scope or lease_fight_id != fight_id:
        return
    casualties = {(actor["id"], actor["ref"]) for actor in killed}
    references = {reference for _, reference in casualties}
    for profile in EXPEDITIONS:
        if (
            profile.scope == scope
            and any(reference in references for reference, _ in profile.opponents)
            and enabled(db, profile)
        ):
            _settle_profile(
                db,
                profile,
                _now(store),
                fight_id,
                key[2],
                revision,
                casualties,
                eligible,
            )


def _settle_profile(
    db, profile, now_ms, fight_id, group_id, revision, casualties, eligible
):
    storage._scope_lock(db, *profile.scope)
    event = _live(db, profile, now_ms)
    if event is None or event["stage"] not in (1, 2):
        return
    ordinal = event["stage"] - 1
    reference = profile.opponents[ordinal][0]
    source = db.execute(
        "SELECT m.monster_id FROM environmental_owned_groups o "
        "JOIN environmental_owned_group_members m USING(instance_id,group_ordinal) "
        "JOIN combat_groups g ON (g.map_id,g.instance_id,g.group_id)="
        "(o.map_id,o.world_instance_id,o.group_id) "
        "WHERE o.instance_id=%s AND o.group_ordinal=%s AND o.group_id=%s "
        "AND o.retired_at_ms IS NULL AND m.monster_reference=%s "
        "AND g.status='defeated' AND g.revision=%s",
        (event["instance_id"], ordinal, group_id, reference, revision + 1),
    ).fetchone()
    if source is None or (source["monster_id"], reference) not in casualties:
        return

    for account, character in eligible:
        db.execute(
            "INSERT INTO lenaldix_expedition_victories "
            "(instance_id,group_ordinal,fight_id,character_id,account_id) VALUES(%s,%s,%s,%s,%s) "
            "ON CONFLICT(instance_id,group_ordinal,character_id) DO NOTHING",
            (event["instance_id"], ordinal, fight_id, character, account),
        )
    db.execute(
        "UPDATE lenaldix_expeditions SET stage=stage+1 WHERE instance_id=%s",
        (event["instance_id"],),
    )
    if ordinal == 1:
        db.execute(
            "UPDATE environmental_event_instances SET state='completed',terminal_at_ms=%s,"
            "revision=revision+1 WHERE instance_id=%s",
            (now_ms, event["instance_id"]),
        )
        storage._queue_cleanup(db, event, now_ms)
