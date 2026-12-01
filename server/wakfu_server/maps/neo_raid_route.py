"""Literal Neo routes under an explicit local owner scope."""

from wakfu_server.achievements import neo_raid_contracts as neo
from wakfu_server.achievements import neo_raid_scope

REGISTRATION = "local_native_neo_raid_v1"
DUNGEON = 208
ROUTE = "native_neo_raid_208"
VERSION = 1
_BY_MAP = {raid.map_id: raid for raid in neo.RAIDS}
_BY_KEY = {f"native_neo_raid_{raid.dungeon}": raid for raid in neo.RAIDS}
SOURCE_MAPS = frozenset(raid.source_map for raid in neo.RAIDS)


def route_document(dungeon=DUNGEON):
    raid = neo.BY_DUNGEON.get(dungeon)
    if raid is None:
        raise ValueError("Unreviewed Neo raid route")
    _, destination = neo.native_entrance(raid)
    return dict(
        key=f"native_neo_raid_{dungeon}",
        template_id=1_000_000 + raid.map_id,
        definition_id=dungeon,
        entry_map_id=raid.source_map,
        entry_object_id=raid.entrance,
        destination_id=raid.destination,
        start_map_id=raid.map_id,
        criterion=destination["criterion"],
        registration_policy=REGISTRATION,
        native_definition_id=dungeon,
        native_localization_key=f"content.77.{raid.map_id}",
        native_template_id=destination["cyZ"],
    )


def recognize(destination_map_id, criterion):
    raid = _BY_MAP.get(destination_map_id)
    if raid is not None and criterion == neo._criterion(raid):
        return raid
    return None


def offer_raid(route_key, source=None):
    raid = _BY_KEY.get(route_key)
    if raid is None:
        return None
    if source is not None and source != neo.native_entrance(raid)[0]:
        return None
    return raid


def offer_label(raid):
    return f"Enter Neo raid {raid.dungeon} at level"


def entry_allowed(db, store, character, raid=neo.BY_DUNGEON[DUNGEON]):
    from wakfu_server.dungeon_achievement_authority import queries_from_snapshot

    scope = neo_raid_scope.for_owner(db, character)
    key = f"native_neo_raid_{raid.dungeon}"
    if (
        scope is None
        or (character["map_id"], character["instance_id"]) != (raid.source_map, 0)
        or scope.route_pins().get(raid.dungeon, (None,))[0] != key
    ):
        return False
    route = db.execute(
        "SELECT policy_version FROM dungeon_runtime_active_configurations WHERE route_key=%s",
        (key,),
    ).fetchone()
    if route is None or scope.route_pins().get(raid.dungeon) != (
        key,
        route["policy_version"],
    ):
        return False
    row = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    if row is None:
        return False
    journal = row["snapshot"]
    return neo.INTRODUCTION in journal["completed"] and neo.entrance_allowed(
        store,
        character,
        raid,
        scoped_neo=True,
        unlocked=scope.unlocked,
        queries=queries_from_snapshot(journal),
    )


def freeze_scoped_mode(db, character, fight_id):
    """Set Neo only for the exact owner's already-bound immutable dungeon fight."""
    raid = _BY_MAP.get(character.get("map_id"))
    if raid is None or character.get("instance_id", 0) <= 0:
        return False
    row = db.execute(
        "SELECT i.definition_id,i.context_route_key,i.context_policy_version "
        "FROM dungeon_room_encounters e JOIN dungeon_instances i ON i.instance_id=e.instance_id "
        "JOIN dungeon_instance_members m ON m.instance_id=i.instance_id AND m.party_id=i.party_id "
        "WHERE e.fight_id=%s AND i.instance_id=%s AND m.character_id=%s",
        (fight_id, character["instance_id"], character["id"]),
    ).fetchone()
    key = f"native_neo_raid_{raid.dungeon}"
    if row is None or (row["definition_id"], row["context_route_key"]) != (
        raid.dungeon,
        key,
    ):
        return False
    scope = neo_raid_scope.for_owner(db, character)
    if scope is None or scope.route_pins().get(raid.dungeon) != (
        key,
        row["context_policy_version"],
    ):
        raise ValueError("The owned Neo raid scope is no longer available")
    return True
