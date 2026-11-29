"""Owner-only Pink Gobballs for the otherwise unpopulated Forgotten Dimension."""

import struct

from wakfu_server import dungeon_achievement_authority, dungeon_criteria, monsters
from wakfu_server.achievements import storage

MAP = 1147
BREED = 4452
ACTION = 4137
WOOL = 22793
CRITERION = (
    "IsAchievementRunning(3687) and IsAchievementObjectiveComplete(7639) "
    "and not IsAchievementObjectiveComplete(7640)"
)
POINTS = ((-5, -31, 0), (-7, -33, 0), (4, -32, 0))
_NAMESPACE = 1 << 56
_CAPACITY = 1 << 32


def _actor_ids(character_id):
    if type(character_id) is not int or not 0 < character_id < _CAPACITY:
        raise ValueError("Invalid harvest owner identity")
    return tuple(-(_NAMESPACE + character_id * 4 + i) for i in range(len(POINTS)))


def owns_namespace(target):
    return -(_NAMESPACE + _CAPACITY * 4) < target < -_NAMESPACE


def _scope(character):
    return (character["map_id"], character["instance_id"]) == (MAP, 0)


def _eligible(store, character, queries):
    return dungeon_criteria.evaluate(
        store, CRITERION, character=character, queries=queries
    )


def _member(actor_id, point):
    return dict(
        monsters.owned_instance(
            BREED, 8, actor_id, map_id=MAP, x=point[0], y=point[1], z=point[2]
        ),
        environmental_world_action_only=True,
    )


def _harvested(db, character_id, actor_ids):
    return {
        row["monster_id"]
        for row in db.execute(
            "SELECT monster_id FROM monster_harvest_receipts "
            "WHERE character_id=%s AND map_id=%s AND instance_id=0 "
            "AND action_id=%s AND monster_id=ANY(%s)",
            (character_id, MAP, ACTION, list(actor_ids)),
        ).fetchall()
    }


def visible(db, store, character):
    if not _scope(character):
        return ()
    owner_id = character["id"]
    authority = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (owner_id,),
    ).fetchone()
    if authority is None:
        return ()
    queries = dungeon_achievement_authority.queries_from_snapshot(
        authority["snapshot"], now_ms=int(store.clock() * 1000)
    )
    if not _eligible(store, character, queries):
        return ()
    actor_ids = _actor_ids(owner_id)
    depleted = _harvested(db, owner_id, actor_ids)
    return tuple(
        _member(actor_id, point)
        for actor_id, point in zip(actor_ids, POINTS)
        if actor_id not in depleted
    )


def resolve(db, store, character, target):
    return next(
        (member for member in visible(db, store, character) if member["id"] == target),
        None,
    )


def require(db, store, character, monster, rule):
    owner_id = character["id"]
    actor_ids = _actor_ids(owner_id)
    target = monster["id"]
    if (
        not _scope(character)
        or target not in actor_ids
        or monster != _member(target, POINTS[actor_ids.index(target)])
        or not accepts(rule, monster)
    ):
        raise ValueError("Foreign Pink Gobball or invalid harvest action")
    state = storage.load_locked(db, owner_id)
    queries = dungeon_achievement_authority.queries_from_state(
        state, now_ms=int(store.clock() * 1000)
    )
    if not _eligible(store, character, queries) or _harvested(db, owner_id, [target]):
        raise ValueError("Pink Gobball harvest is unavailable")


def accepts(rule, monster):
    return (
        monster["ref"] == BREED
        and owns_namespace(monster["id"])
        and monster.get("environmental_world_action_only") is True
        and rule["action_id"] == ACTION
        and rule["item_ref"] == WOOL
        and rule["condition"] == CRITERION
    )


def progress_changed(character, packets):
    return _scope(character) and any(
        opcode == 13832
        and len(payload) >= 12
        and struct.unpack_from(">qi", payload) == (character["id"], 7639)
        for opcode, payload in packets
    )


def spawn_packets(db, store, character):
    from wakfu_server.combat_monster_world import spawn_monster

    return [
        (12608, spawn_monster(member, group_id=-member["id"]))
        for member in visible(db, store, character)
    ]
