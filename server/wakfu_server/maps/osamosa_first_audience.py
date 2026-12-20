"""Resume the installed public Antechamber audience for its first arrival owner."""

import struct
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.combat_monster_world import remove_message
from wakfu_server.intro_cinematic import scenario_event
from wakfu_server.npc_world import spawn
from wakfu_server.paid_containers import _leased_owner
from wakfu_server.simple_item_actions import _idle

MAP = 1289
SCENARIO = 2422
OPENING, FINISH = 20941, 20942
ACTORS = (
    (5210, 1141, 4845, -1, -5),
    (5209, 1140, 4839, 1, -5),
)


@dataclass(frozen=True)
class Pending:
    owner: int
    account: int
    generation: str
    token: str
    expires: float
    origin: tuple[int, int, int]


def eligible(state):
    return (
        4750 in state["running"]
        and {9861, 9862} <= set(state["objectives"])
        and 9863 not in state["objectives"]
    )


def scope(owner):
    return owner is not None and (owner["map_id"], owner["instance_id"]) == (MAP, 0)


def accepts(pending, owner, account, generation):
    return (
        pending is not None
        and scope(owner)
        and (pending.owner, pending.account, pending.generation)
        == (owner["id"], account, generation)
        and pending.expires > monotonic()
    )


def _actor_rows():
    return [
        {
            "actor_id": -2251799934990000 - ref,
            "reference_id": ref,
            "map_id": MAP,
            "instance_id": 0,
            "x": x,
            "y": y,
            "z": 0,
            "direction": 4,
            "action_ids": [action],
            "dialogue_root": root,
            "interaction_range": 1,
        }
        for ref, action, root, x, y in ACTORS
    ]


def _qualified(db, store, account, generation, owner):
    if not scope(owner):
        return None
    _leased_owner(store, db, account, generation, owner)
    actual = store.character(account, owner["id"], db)
    if not scope(actual) or any(actual[k] != owner[k] for k in ("x", "y", "z")):
        return None
    _idle(db, actual["id"], store.now())
    if not eligible(storage.load_locked(db, actual["id"])):
        return None
    receipt = db.execute(
        "SELECT 1 FROM character_achievement_events WHERE character_id=%s "
        "AND event_key LIKE 'mission-toolkit:transport_entered:3248:%%' "
        'AND payload @> \'{"kind":"transport_entered","reference":3248,"map_id":839}\'::jsonb '
        "LIMIT 1",
        (actual["id"],),
    ).fetchone()
    return actual if receipt is not None else None


def offer(store, account, generation, owner):
    with store.connection() as db:
        actual = _qualified(db, store, account, generation, owner)
        if actual is None:
            return None, ()
    actors = _actor_rows()
    origin = (actual["x"], actual["y"], actual["z"])
    pending = Pending(
        owner["id"], account, generation, uuid4().hex, monotonic() + 300, origin
    )
    return pending, (
        *(spawn(actor, language=owner.get("language", "es")) for actor in actors),
        scenario_event(OPENING, SCENARIO, *(actor["actor_id"] for actor in actors)),
    )


def complete(store, account, generation, owner, pending, event):
    if event != OPENING or not accepts(pending, owner, account, generation):
        return ()
    with store.connection() as db:
        actual = _qualified(db, store, account, generation, owner)
        if actual is None:
            return ()
        result = mission_toolkit.settle(
            db,
            store,
            actual,
            token=f"osamosa-audience:{pending.token}",
            kind="scenario_completed",
            reference=FINISH,
        )
        if not result:
            return ()
    residents = (actor["actor_id"] for actor in _actor_rows())
    packets = (scenario_event(FINISH, SCENARIO), remove_message(residents), *result)
    # Scene 20941 walks the owner locally. Early skips can leave the actor
    # between waypoints and 20942 has no return movement.
    if (
        scope(actual)
        and pending.origin == (actual["x"], actual["y"], actual["z"])
        and not any(opcode in (13259, 13530, 13974) for opcode, _ in packets)
    ):
        # A movement correction (13530) makes the client walk back from
        # its cinematic waypoint and submit a path with an invalid start.
        position = struct.pack(">qiihBB", actual["id"], *pending.origin, 0, 0)
        return (*packets, (13259, position))
    return packets
