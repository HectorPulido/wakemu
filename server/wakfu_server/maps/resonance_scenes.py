"""Owner-bound continuation for installed Resonance cinematics."""

from dataclasses import dataclass, replace
from functools import lru_cache
import struct
from time import monotonic
from uuid import uuid4

from wakfu_server import world_clock
from wakfu_server.achievements import mission_toolkit, srambad_reunion, storage
from wakfu_server.paid_containers import _leased_owner
from wakfu_server.simple_item_actions import _idle


@dataclass(frozen=True)
class Scene:
    map_id: int
    quest: int
    objective: int
    prerequisite: int
    scenario: int
    phases: tuple
    terminal: tuple
    alternatives: tuple = ()


AUDIENCE = Scene(1136, 4700, 9754, 9753, 2395, ((20655, 3),), (20656, 0), (4692, 4283))
NIGHT = Scene(
    1136,
    4700,
    9756,
    9755,
    2395,
    ((20647, 5), (20648, 1), (20649, 4), (20650, 1), (20651, 1)),
    (20654, 1),
)
OFFICE = Scene(1081, 4702, 9761, 9764, 2397, ((20662, 3),), (20663, 0))
DEFENSE = Scene(1137, 4702, 9766, 9765, 2404, ((20711, 3),), (20712, 0))
AFTER_BATTLE = Scene(1137, 4702, 9766, 9765, 2404, ((20728, 4),), (20729, 0))
REUNION = Scene(
    srambad_reunion.MAP,
    srambad_reunion.QUEST,
    srambad_reunion.OBJECTIVE,
    None,
    srambad_reunion.SCENARIO,
    ((srambad_reunion.OPEN, 0),),
    (srambad_reunion.END, 0),
)
# Installed 2395, 2397 and 2404 use Mobile.moveMobile on the local leader.
# Their terminal callbacks hand control back without restoring its position.
# DEFENSE hands off to the combat bootstrap instead.
_WALKING_SCENES = (AUDIENCE, NIGHT, OFFICE, AFTER_BATTLE)
BONTA_ACTOR = -2251799934994806
BONTA_REF = 4806
BONTA_ACTION = 1008
BONTA_CHOICE = struct.pack(">ii", 4743, 11660)
BONTA_REPLY = struct.pack(">i", 0)
OFFICE_ACTOR = -2251799934992927
OFFICE_CHOICES = tuple(struct.pack(">ii", 3526, choice) for choice in (11673, 11674))
OFFICE_PORT = struct.pack(">qHH", 26780, 0, 0).hex()
CALLBACKS = frozenset(
    event
    for scene in (AUDIENCE, NIGHT, OFFICE, DEFENSE, AFTER_BATTLE, REUNION)
    for event, _ in scene.phases
)


@dataclass(frozen=True)
class Pending:
    scene: Scene
    owner: int
    account: int
    generation: str
    instance: int
    event: int
    deadline: float
    token: str
    origin: tuple


def packet(scene, entry, arguments=()):
    event, count = entry
    if len(arguments) != count or any(type(value) is not int for value in arguments):
        raise ValueError("Invalid installed Resonance scene arguments")
    return (
        13411,
        struct.pack(">BiiB", 0, event, scene.scenario, count)
        + b"".join(struct.pack(">q", value) for value in arguments),
    )


def eligible(scene, state):
    return (
        scene.quest in state["running"]
        and scene.prerequisite in state["objectives"]
        and scene.objective not in state["objectives"]
        and (
            not scene.alternatives
            or any(q in state["completed"] for q in scene.alternatives)
        )
    )


def current_location(actual, owner):
    return all(actual[k] == owner[k] for k in ("map_id", "instance_id", "x", "y", "z"))


@lru_cache(maxsize=1)
def night_polygon():
    from wakfu_server import native_interactive_activation, world_static

    (source,) = [
        row
        for row in world_static.objects(NIGHT.map_id)
        if row["id"] == 32247 and row["type"] == "PositionTrigger"
    ]
    return frozenset(map(tuple, native_interactive_activation.decode(source)))


def night_ending(path):
    cells = night_polygon()
    if any(
        before not in cells and after in cells for before, after in zip(path, path[1:])
    ):
        return path[-1]
    return None


def start(db, store, account, generation, owner, scene):
    _leased_owner(store, db, account, generation, owner)
    actual = store.character(account, owner["id"], db)
    if (
        actual["map_id"] != scene.map_id
        or actual["instance_id"] != 0
        or not current_location(actual, owner)
    ):
        return None, None
    _idle(db, actual["id"], store.now())
    if not _eligible_scene(db, scene, actual):
        return None, None
    pending = Pending(
        scene,
        owner["id"],
        account,
        generation,
        actual["instance_id"],
        scene.phases[0][0],
        monotonic() + 900,
        uuid4().hex,
        (actual["x"], actual["y"], actual["z"]),
    )
    return actual, pending


def _eligible_scene(db, scene, actual):
    state = storage.load_locked(db, actual["id"])
    if scene == REUNION:
        return srambad_reunion.at_site(actual) and srambad_reunion.qualified(
            db, actual, state
        )
    return eligible(scene, state)


def start_reunion(store, account, generation, owner):
    with store.connection() as db:
        _, pending = start(db, store, account, generation, owner, REUNION)
    return (pending, (packet(REUNION, REUNION.phases[0]),)) if pending else (None, ())


def start_audience(store, account, generation, owner, selected_dialogue, body, packets):
    """Start after the guarded Jonk branch's accepted native acknowledgement."""
    from wakfu_server import npc_dialogue, quest_npc

    if (
        body != BONTA_CHOICE
        or getattr(selected_dialogue, "quest_conversation_actor_id", None)
        != BONTA_ACTOR
        or (npc_dialogue.NODE_RESPONSE, BONTA_REPLY) not in packets
    ):
        return None, ()
    with store.connection() as db:
        actual, pending = start(db, store, account, generation, owner, AUDIENCE)
        if pending is None:
            return None, ()
        publication = quest_npc.publication(db)
        if publication is None:
            return None, ()
        speaker, placement = quest_npc._row(db, BONTA_ACTOR, publication)
        if (
            speaker["reference_id"] != BONTA_REF
            or speaker["action_ids"] != [BONTA_ACTION]
            or [4543, 11659, 4743] not in placement["graph"]
            or [4743, 11660, 0] not in placement["graph"]
            or not quest_npc._nearby_placement(actual, speaker, placement)
        ):
            return None, ()
    # The last two legacy arguments only hide optional background actors.
    return pending, (packet(AUDIENCE, AUDIENCE.phases[0], (BONTA_ACTOR, 0, 0)),)


def start_night(store, account, generation, owner, endpoint):
    """Require a committed crossing and the native clock at admission."""
    if tuple(owner[k] for k in ("x", "y", "z")) != endpoint:
        return None, ()
    with store.connection() as db:
        _, pending = start(db, store, account, generation, owner, NIGHT)
        if pending is None:
            return None, ()
        if world_clock.daytime(world_clock.current_time_ms()):
            from wakfu_server.ecology_feedback import information

            return None, (information("Return to this street after dark."),)
    return pending, (packet(NIGHT, NIGHT.phases[0], (0, 0, 0, 0, 0)),)


def accepts(pending, account, generation, owner):
    return (
        pending is not None
        and pending.deadline > monotonic()
        and pending.owner == owner["id"]
        and pending.account == account
        and pending.generation == generation
        and pending.scene.map_id == owner["map_id"]
        and pending.instance == owner["instance_id"]
    )


def start_office(store, account, generation, owner, selected_dialogue, body, packets):
    """Bind the accepted Charles-Henri reply to the real factory travel."""
    from wakfu_server import npc_dialogue, quest_npc

    if (
        body not in OFFICE_CHOICES
        or getattr(selected_dialogue, "quest_conversation_actor_id", None)
        != OFFICE_ACTOR
        or (npc_dialogue.NODE_RESPONSE, BONTA_REPLY) not in packets
    ):
        return None, ()
    with store.connection() as db:
        actual, pending = start(db, store, account, generation, owner, OFFICE)
        if pending is None:
            return None, ()
        publication = quest_npc.publication(db)
        if publication is None:
            return None, ()
        speaker, placement = quest_npc._row(db, OFFICE_ACTOR, publication)
        if (
            speaker["reference_id"] != 4039
            or speaker["action_ids"] != [763]
            or not quest_npc._nearby_placement(actual, speaker, placement)
            or not office_arrival(db, owner["id"], account)
        ):
            return None, ()
    return pending, (
        packet(OFFICE, (20661, 0)),
        packet(OFFICE, OFFICE.phases[0], (OFFICE_ACTOR, 0, 0)),
    )


def office_arrival(db, owner, account):
    """Read the paired exact start/success of the original factory airlock."""
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events first "
            "JOIN character_achievement_events last ON last.character_id=first.character_id "
            "AND last.event_key='owned-generic-entry-ended:' || (first.payload->>'token') "
            "WHERE first.character_id=%s AND first.event_key='owned-generic-entry-start:' || (first.payload->>'token') "
            "AND first.payload->>'operation_kind'='owned_generic_return' "
            "AND first.payload->>'route_key'='quest-map-1063-26832-2494' AND first.payload->>'body_hex'=%s "
            "AND first.payload->'account_id'=to_jsonb(%s::bigint) "
            "AND first.payload->'position'->>'map_id'='1063' AND last.payload->'cancelled'='false'::jsonb LIMIT 1",
            (owner, OFFICE_PORT, account),
        ).fetchone()
        is not None
    )


def complete(store, account, generation, owner, pending, callback):
    """Qualify the next exact native callback and settle only its terminal."""
    if not accepts(pending, account, generation, owner) or callback != pending.event:
        return pending, ()
    scene = pending.scene
    with store.connection() as db:
        _leased_owner(store, db, account, generation, owner)
        actual = store.character(account, owner["id"], db)
        _idle(db, actual["id"], store.now())
        if not current_location(actual, owner) or not _eligible_scene(
            db, scene, actual
        ):
            return None, ()
        if scene == OFFICE and not office_arrival(db, owner["id"], account):
            return None, ()
        if scene == AFTER_BATTLE:
            from wakfu_server.achievements import resonance_defense

            if resonance_defense.victory(db, actual) is None:
                return None, ()
        index = next(i for i, step in enumerate(scene.phases) if step[0] == callback)
        if index + 1 < len(scene.phases):
            following = scene.phases[index + 1]
            return replace(pending, event=following[0]), (
                packet(scene, following, (0,) * following[1]),
            )
        credit = mission_toolkit.settle(
            db,
            store,
            actual,
            token=f"resonance-scene:{pending.token}",
            kind="scenario_completed",
            reference=scene.terminal[0],
        )
        packets = [packet(scene, scene.terminal, (0,) * scene.terminal[1]), *credit]
        # Correct only the owner's visual displacement. Never undo a later
        # accepted walk or replace a position/transition issued by settlement.
        if (
            scene in _WALKING_SCENES
            and actual["map_id"] == scene.map_id
            and actual["instance_id"] == pending.instance
            and pending.origin == (actual["x"], actual["y"], actual["z"])
            and not any(opcode in (13259, 13530, 13974) for opcode, _ in packets)
        ):
            packets.append(
                (
                    13530,
                    struct.pack(
                        ">qiihBi",
                        actual["id"],
                        *pending.origin,
                        actual["direction"],
                        -1,
                    ),
                )
            )
        return None, tuple(packets)
