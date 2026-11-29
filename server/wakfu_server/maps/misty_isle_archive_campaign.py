"""Selected-owner actions for local archive and headquarters handoffs."""

from dataclasses import dataclass

from wakfu_server import generic_transports, mission_transport
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.dungeon_achievement_authority import queries_from_state
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle


COMMAND = ("!supplies", "expedition")
HUT = (1420, 0, -2, 0)
SPIRIT = (1420, 90, 75, -16)
SPIRIT_RECEIPT = "misty-isle-expedition:spirit-arrival"
SPIRIT_RETURN = dict(map_id=1401, instance_id=0, x=-2, y=0, z=0, direction=1)
TEMPLE_GATE = (1401, -72, -205, 0)
LIFT = (1416, -1, 6, -80)
LIFT_EXIT = dict(map_id=1416, instance_id=0, x=-10, y=-19, z=-8, direction=5)
ESCORT = (1417, 0, -31, 8)
TEMPLE_RECEIPT = "misty-isle-expedition:temple-entrance"
ESCORT_RECEIPT = "misty-isle-expedition:escort"
FIELD = (1401, -124, -100, 12)
MILO = (1423, 22, 8, -19)
WORKBENCH = (1423, 17, 6, -19)
JULPI = (1423, 16, -2, -19)
LAURA = (1423, 15, 8, -19)
PLAN = frozenset(range(11255, 11262))


@dataclass(frozen=True)
class Station:
    quest: int
    objective: int
    site: tuple
    required: tuple
    result: str
    material: tuple = ()
    completed: tuple = ()
    active: tuple = ()


STATIONS = {
    "jenry": Station(
        5335,
        11278,
        HUT,
        (),
        "The ruins have another entrance. Travel to the marked passage and ask the spirit for help.",
    ),
    "spirit": Station(
        5335,
        11279,
        SPIRIT,
        (11278,),
        "The spirit granted assistance. Follow the marked path near the temple.",
    ),
    "temple": Station(
        5335,
        0,
        TEMPLE_GATE,
        (11280,),
        "Explore the lower passage. Use the lift near (-1,6).",
    ),
    "lift": Station(
        5335, 0, LIFT, (11280,), "Follow the upper passage to the inner temple."
    ),
    "escort": Station(
        5335,
        0,
        ESCORT,
        (11321,),
        "Escort duty recorded. Return to Jenry at the hut.",
        completed=(5474,),
    ),
    "reunite": Station(
        5335,
        11328,
        HUT,
        (11321,),
        "The Zurikat received the rescued traveler.",
        completed=(5342, 5474),
    ),
    "field": Station(
        5336,
        11253,
        FIELD,
        (11252,),
        "Field report received. Meet the expedition at headquarters.",
    ),
    "plan": Station(
        5336,
        11254,
        MILO,
        (11253,),
        "Collect the parts and confirm the three allies before meeting Laura.",
    ),
    "metal": Station(
        5336,
        11255,
        WORKBENCH,
        (11254,),
        "Lebbocq received 20 Rusted Metal.",
        (31778, 20),
    ),
    "intockts": Station(
        5336,
        11256,
        WORKBENCH,
        (11254,),
        "Lebbocq received 9 Tick Intockts.",
        (31779, 9),
    ),
    "clock": Station(
        5336, 11257, MILO, (11254,), "Milo received one Water Clock.", (31780, 1)
    ),
    "tubes": Station(
        5336,
        11258,
        WORKBENCH,
        (11254,),
        "Milo received 60 Pipedream Tubes.",
        (31783, 60),
    ),
    "starvannah": Station(
        5336,
        11259,
        WORKBENCH,
        (11254,),
        "The Starvannahs accepted the planned assault.",
        completed=(5335,),
    ),
    "grambo": Station(
        5336, 11260, JULPI, (11254,), "The Grambos accepted the machinery sabotage."
    ),
    "bwork": Station(
        5336,
        11261,
        WORKBENCH,
        (11254, 11190),
        "The Bworks accepted the planned assault.",
        active=(5346,),
    ),
    "laura": Station(
        5336,
        11262,
        LAURA,
        tuple(sorted(PLAN)),
        "Laura is ready. Activate the three marked scrambler stations.",
    ),
    "regroup": Station(
        5336,
        11266,
        MILO,
        (11259, 11260, 11261, 11263, 11264, 11265),
        "The expedition regrouped at headquarters.",
    ),
}


def _site(character):
    if character is None or character.get("instance_id") != 0:
        return None
    return tuple(character[key] for key in ("map_id", "x", "y", "z"))


def _settle(db, store, owner, station, command):
    packets = []
    consumed = []
    if station.material:
        reference, quantity = station.material
        owner, packets, consumed = _payment(
            db, store, owner, {"group_cod": reference, "group_coe": quantity}
        )
        if sum(row["consumed"] for row in consumed) != quantity:
            raise ValueError("Bring the exact requested quantity to the station.")
    token = f"misty-isle-expedition:{station.objective}"
    packets.extend(
        mission_toolkit.settle(
            db, store, owner, token, "generic_action_completed", station.objective
        )
    )
    after = storage.load_locked(db, owner["id"])
    if station.objective not in after["objectives"] or not storage.record_event(
        db,
        owner["id"],
        token,
        dict(
            quest_id=station.quest,
            objective_id=station.objective,
            command=command,
            site=list(station.site),
            consumed=consumed,
        ),
    ):
        raise ValueError("The expedition could not record that handoff.")
    return packets


def record_spirit_arrival(db, source, saved):
    """Called after the existing resolver has qualified exact native destination 4720."""
    journal = storage.load_locked(db, saved["id"])
    if (
        5335 in journal["running"]
        and 11278 in journal["objectives"]
        and 11279 not in journal["objectives"]
    ):
        storage.record_event(
            db,
            saved["id"],
            SPIRIT_RECEIPT,
            dict(
                source_map=source["map_id"],
                source=34976,
                destination=4720,
                landing=[1420, 90, 76, -16],
            ),
        )


def _has_receipt(db, owner, token):
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (owner["id"], token),
        ).fetchone()
        is not None
    )


def _public_route(db, store, account_id, generation, owner, destination, packets):
    saved, transition_packets = mission_transport.public_transition_locked(
        db, store, account_id, generation, owner, destination
    )
    return packets + transition_packets, (saved, destination["direction"])


def _temple_route(db, store, owner, command):
    if command == "lift":
        if not _has_receipt(db, owner, TEMPLE_RECEIPT):
            raise ValueError("Use the marked temple entrance before taking the lift.")
        return LIFT_EXIT
    native = generic_transports.source(1401, 34978)
    if native is None or native["definition_id"] != 4391:
        raise ValueError("The original temple entrance is unavailable.")
    # The story lane reuses the landing of the separately instantiated temple.
    candidates = [
        row
        for row in native["destinations"]
        if row["destination_id"] == 4682
        and row["cyZ"] == 189
        and not (row["cyW"] or row["cyX"])
        and row["native_altitude_walkable"]
    ]
    if len(candidates) != 1:
        raise ValueError("The original temple destination is unavailable.")
    (target,) = candidates
    if (target["map_id"], target["x"], target["y"], target["z"]) != (1416, 12, 12, -80):
        raise ValueError("The original temple arrival differs from the reviewed floor.")
    if not _has_receipt(db, owner, TEMPLE_RECEIPT):
        storage.record_event(
            db, owner["id"], TEMPLE_RECEIPT, dict(source=34978, destination=4682)
        )
    return {
        **{k: target[k] for k in ("map_id", "x", "y", "z", "direction")},
        "instance_id": 0,
    }


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    fields = tuple(text.lower().split())
    if len(fields) not in (2, 3) or fields[:2] != COMMAND:
        raise ValueError("Use !supplies expedition at a marked expedition station.")
    command = fields[2] if len(fields) == 3 else None
    if command is not None and command not in STATIONS:
        raise ValueError(
            "Use !supplies expedition to see actions available at this station."
        )
    site = _site(character)
    available = {name: row for name, row in STATIONS.items() if row.site == site}
    if not loaded or blocked or not available:
        raise ValueError("Stand at a marked expedition station.")
    if command is None:
        return [], ["Station actions: " + ", ".join(available)]
    station = available.get(command)
    if station is None:
        raise ValueError("Use that action at its own marked expedition station.")
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if _site(owner) != site:
            raise ValueError("Stand at a marked expedition station.")
        journal = storage.load_locked(db, owner["id"])
        if station.objective in journal["objectives"]:
            return [], ["That handoff has already been recorded."]
        admitted = station.quest in journal["running"] or (
            command in ("temple", "lift") and station.quest in journal["completed"]
        )
        if not admitted or not (
            set(station.required) <= set(journal["objectives"])
            and set(station.completed) <= set(journal["completed"])
            and all(
                queries_from_state(journal)["IsAchievementActive"](q)
                for q in station.active
            )
        ):
            raise ValueError("Finish the preceding expedition work first.")
        _idle(db, owner["id"], store.now())
        if command in ("temple", "lift"):
            destination = _temple_route(db, store, owner, command)
            packets, travel = _public_route(
                db, store, account_id, generation, owner, destination, []
            )
            return packets, [station.result], travel
        if command == "escort":
            if not _has_receipt(db, owner, ESCORT_RECEIPT):
                storage.record_event(
                    db,
                    owner["id"],
                    ESCORT_RECEIPT,
                    dict(
                        temple_quest=5474,
                        objective=11321,
                        site=list(ESCORT),
                    ),
                )
            return [], [station.result]
        if command == "reunite" and not _has_receipt(db, owner, ESCORT_RECEIPT):
            raise ValueError(
                "Pick up the rescued traveler at the end of the temple first."
            )
        if command != "spirit":
            return _settle(db, store, owner, station, command), [station.result]
        if not _has_receipt(db, owner, SPIRIT_RECEIPT):
            raise ValueError(
                "Enter through the marked native arrival before asking the spirit for help."
            )
        packets = _settle(db, store, owner, station, command)
        # The original landing has no connected return. Return only once the
        # selected owner earns the spirit objective at the separate station.
        packets, travel = _public_route(
            db, store, account_id, generation, owner, SPIRIT_RETURN, packets
        )
        return packets, [station.result], travel
