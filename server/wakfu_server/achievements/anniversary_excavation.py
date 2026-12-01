"""Local excavation routes for the archived 2017 anniversary."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import logging

from psycopg import DatabaseError
from psycopg_pool import PoolTimeout

from protocol_codec import DIRECTIONS
from wakfu_server import combat_geometry, dungeon_criteria, npc_dialogue
from wakfu_server.achievements import (
    lifecycle,
    mission_dependencies,
    mission_progress,
    native_effective_eligibility,
    storage,
)
from wakfu_server.achievements.conversation import _digest
from wakfu_server.dungeon_achievement_authority import queries_from_state


SETTING = "anniversary_excavation_2017_v1"
ASTRUB, QUEST = 527, 3245
SCENARIO_SHA256 = "93237bbbf7f0fea82a5d5718a80e32491a0179408fae6ef9ffdf733ccbf37e44"
DEFINITION_SHA256 = "4e74dcbd0cc197790719d47e9cacacbdf0f6045bb3a9c7540bc340d1e52c8dd3"
WINDOW = "(IsAfter(21,02,2017,10,00,00) and IsBefore(06,03,2017,10,00,00))"
# Installed scenario 2233 retains the cells in this order. The server callback
# is absent, so this local binding assigns objectives in the same order.
EXCAVATIONS = {
    (-32, -158, 40): 6791,
    (-99, -104, 0): 6792,
    (48, 122, 0): 6793,
    (-179, -29, 0): 6794,
    (-95, 82, 0): 6795,
}

SUMMARY = 3250
SUMMARY_SHA256 = "76b371c106d996b916720d02b703f840a73f014f57c1f1fc07ac8dc83223a5dc"


@dataclass(frozen=True)
class Route:
    name: str
    map_id: int
    quest_id: int
    definition_sha256: str
    sites: tuple

    def deposits(self):
        return dict(
            zip(
                self.sites,
                range(
                    6791 + 5 * (self.quest_id - QUEST),
                    6796 + 5 * (self.quest_id - QUEST),
                ),
            )
        )


# Current nation routes are local authoring around the ordinary port districts.
# The archived points of maps 131, 208, 159 and 235 are not used here.
ROUTES = {
    route.map_id: route
    for route in (
        Route("Astrub", ASTRUB, QUEST, DEFINITION_SHA256, tuple(EXCAVATIONS)),
        Route(
            "Amakna",
            1134,
            3246,
            "1031ac20468eb294f04e77f7f0a599240c3e25a6e447790f024f25440a75c273",
            ((-60, 1, 0), (-51, -7, 0), (-49, 15, 0), (-26, 3, 0), (-40, -25, 28)),
        ),
        Route(
            "Brakmar",
            1137,
            3247,
            "53d2bd97603d5646cb864c2c9981cb23d41cf71227ae388651030d1ad2e28834",
            ((-9, 21, -77), (-10, 7, -78), (7, 12, -85), (-27, 3, -78), (1, -15, -60)),
        ),
        Route(
            "Bonta",
            1136,
            3248,
            "69f0f3e7eba7648e1c2efcac50e95124dff01969794850cb60f8c2cdd5d414d4",
            (
                (13, -77, -78),
                (14, -65, -82),
                (1, -68, -82),
                (15, -46, -62),
                (-15, -65, -82),
            ),
        ),
        Route(
            "Sufokia",
            1135,
            3249,
            "8cfe9bd79ee993345ecb0186fb1a2f87172eb432d29192be23f064d313dc1cd1",
            ((3, 66, -59), (8, 54, -60), (-4, 58, -60), (27, 58, -60), (7, 22, -60)),
        ),
    )
}


def _definition(db, identity, expected_digest):
    definition = lifecycle._native(db, (identity,)).get(identity)
    if definition is None or _digest(definition) != expected_digest:
        raise ValueError("The archived excavation lacks its reviewed definition.")
    if identity == QUEST:
        source = npc_dialogue.catalog().get("scripts", {}).get("scenario/2233.lua", {})
        script = source.get("source")
        if (
            not isinstance(script, str)
            or sha256(script.encode()).hexdigest() != SCENARIO_SHA256
        ):
            raise ValueError(
                "The archived Astrub excavation lacks its reviewed site list."
            )
    return definition


def _hint(target, candidates):
    x, y, _ = target
    nearest = min(candidates, key=lambda cell: abs(cell[0] - x) + abs(cell[1] - y))
    dx, dy = nearest[0] - x, nearest[1] - y
    if not dx and not dy:
        return "The nearest deposit is on another elevation."
    labels = {
        (mx, my): label.lower().replace("_", "-")
        for label, mx, my in DIRECTIONS.values()
    }
    step_x, step_y = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
    direction = labels[step_x, step_y]
    if step_x and step_y and abs(dx) != abs(dy):
        dominant = (step_x, 0) if abs(dx) > abs(dy) else (0, step_y)
        direction += f", mostly {labels[dominant]}"
    prefix = (
        "A nearby deposit lies"
        if abs(dx) + abs(dy) <= 10
        else "The nearest remaining deposit lies"
    )
    return f"{prefix} {direction}."


def _advance(before, character, store, definition, objective_ids, now_ms):
    # Hidden definitions are excluded by the general objective planner.
    # Its native window and objective predicates still apply to this exact
    # audited local binding. No other hidden definition enters this path.
    candidate = deepcopy(before)
    quest_id = definition["d"]
    if quest_id not in candidate["running"]:
        candidate["running"] = sorted([*candidate["running"], quest_id])
        mission_progress.auto_track(candidate, quest_id)
    objectives = {row["d"]: row for row in definition["cjJ"]}
    changed = []
    for objective_id in objective_ids:
        authority = queries_from_state(candidate)
        gates = (
            native_effective_eligibility.criterion(definition),
            *native_effective_eligibility.objective_criteria(
                definition, objectives[objective_id]
            ),
        )
        if any(
            not dungeon_criteria.evaluate(
                store, gate, character=character, queries=authority, now_ms=now_ms
            )
            for gate in gates
        ):
            raise ValueError("This archived excavation objective is unavailable.")
        if objective_id not in candidate["objectives"]:
            candidate["objectives"] = sorted([*candidate["objectives"], objective_id])
            changed.append(objective_id)
    completed, intents = [], []
    if objectives.keys() <= set(candidate["objectives"]):
        candidate["running"].remove(quest_id)
        candidate["completed"] = sorted([*candidate["completed"], quest_id])
        candidate["completion_dates"][str(quest_id)] = now_ms
        candidate["recent"] = (
            candidate["recent"] + [{"id": quest_id, "date_ms": now_ms}]
        )[-255:]
        candidate["tracking"] = [
            identity for identity in candidate["tracking"] if identity != quest_id
        ]
        completed = [quest_id]
        intents = [(quest_id, reward) for reward in definition["cjK"]]
    return candidate, intents, changed, completed


def _deposit_key(objective):
    return f"anniversary-excavation-2017:{objective}"


def _deposit_source(route, objective, target):
    fact = {
        "quest_id": route.quest_id,
        "objective_id": objective,
        "map_id": route.map_id,
        "target": list(target),
        "definition_sha256": route.definition_sha256,
        "source": "local_dig_at_authored_nation_site",
    }
    if route.map_id == ASTRUB:
        fact.update(
            source="local_dig_at_installed_scenario_hint",
            scenario_sha256=SCENARIO_SHA256,
        )
    return fact


def _summary(db, store, owner, before, now_ms):
    if SUMMARY in before["completed"] or not {
        r.quest_id for r in ROUTES.values()
    } <= set(before["completed"]):
        return []
    expected = {
        _deposit_key(objective): _deposit_source(route, objective, target)
        for route in ROUTES.values()
        for target, objective in route.deposits().items()
    }
    rows = db.execute(
        "SELECT event_key,payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=ANY(%s)",
        (owner["id"], list(expected)),
    ).fetchall()
    if len(rows) != len(expected) or any(
        any(
            row["payload"].get(key) != value
            for key, value in expected[row["event_key"]].items()
        )
        for row in rows
    ):
        return []
    definition = _definition(db, SUMMARY, SUMMARY_SHA256)
    planned = _advance(
        before,
        owner,
        store,
        definition,
        (row["d"] for row in definition["cjJ"]),
        now_ms,
    )
    if not storage.record_event(
        db,
        owner["id"],
        "anniversary-excavation-2017:summary",
        {
            "quest_id": SUMMARY,
            "definition_sha256": SUMMARY_SHA256,
            "earned_deposits": sorted(expected),
        },
    ):
        raise ValueError("The anniversary summary receipt lacks its journal entry.")
    return mission_dependencies.settle(
        db, store, owner, before, planned, {SUMMARY: definition}, (), now_ms=now_ms
    )["packets"]


def dig(db, store, account_id, generation, character_id):
    """Use only the selected owner's durable public cell and actual facing."""
    from wakfu_server.simple_item_actions import _idle

    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
    store.lock_character(db, account_id, generation, character_id, selected=True)
    owner = store.character(account_id, character_id, db)
    _idle(db, character_id, store.now())
    enabled = db.execute(
        "SELECT value FROM settings WHERE name=%s", (SETTING,)
    ).fetchone()
    now_ms = int(store.now().timestamp() * 1000)
    if (
        enabled is None
        or enabled["value"] is not True
        or not dungeon_criteria.evaluate(
            store, WINDOW, character=owner, queries={}, now_ms=now_ms
        )
    ):
        raise ValueError("The archived anniversary excavation is closed.")
    route = ROUTES.get(owner["map_id"])
    if route is None or owner["instance_id"] != 0:
        raise ValueError(
            "Visit public Astrub or a nation capital to use the local anniversary dig."
        )
    facing = owner["direction"]
    if facing not in (1, 3, 5, 7):
        raise ValueError("Face an adjoining cell to dig.")
    definition = _definition(db, route.quest_id, route.definition_sha256)
    before = storage.load_locked(db, character_id)
    if route.quest_id in before["completed"]:
        packets = _summary(db, store, owner, before, now_ms)
        return packets, f"You have already finished the {route.name} excavation."
    origin = tuple(owner[axis] for axis in "xyz")
    _, dx, dy = DIRECTIONS[facing]
    target = origin[0] + dx, origin[1] + dy, origin[2]
    deposits = route.deposits()
    objective_id = deposits.get(target)
    if objective_id is None:
        remaining = [
            cell
            for cell, objective in deposits.items()
            if objective not in before["objectives"]
        ]
        if not remaining:
            raise ValueError("The regional excavation journal is inconsistent.")
        return [], _hint(target, remaining)
    if target not in combat_geometry.published_geometry(route.map_id).outgoing.get(
        origin, ()
    ):
        raise ValueError(
            "Approach the deposit on the same walkable level before digging."
        )
    if objective_id in before["objectives"]:
        return [], "You have already uncovered this deposit."
    planned = _advance(before, owner, store, definition, (objective_id,), now_ms)
    if not storage.record_event(
        db,
        character_id,
        _deposit_key(objective_id),
        _deposit_source(route, objective_id, target)
        | {"origin": list(origin), "facing": facing},
    ):
        raise ValueError("The excavation receipt lacks its journal entry.")
    result = mission_dependencies.settle(
        db,
        store,
        owner,
        before,
        planned,
        {route.quest_id: definition},
        (),
        now_ms=now_ms,
    )
    packets = result["packets"]
    if route.quest_id in result["completed"]:
        packets.extend(_summary(db, store, owner, result["state"], now_ms))
    count = len(set(deposits.values()) & set(result["state"]["objectives"]))
    return (
        packets,
        f"Anniversary deposits uncovered in {route.name} ({count}/{len(deposits)}).",
    )


def handle(app, text):
    """Bridge the local command to the selected character's normal activity lock."""
    from wakfu_server.ecology_feedback import information
    from wakfu_server.position_buffer import PositionOwnerBusy

    state, runtime = app.state, app.runtime
    try:
        if text.lower().split() != ["!anniversary", "dig"]:
            raise ValueError(
                "Use !anniversary dig while facing a nearby cell in Astrub or a nation capital."
            )
        if (
            not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
            or app.environment_actor_is_hero()
        ):
            raise ValueError(
                "Use the anniversary dig as your selected character while idle."
            )
        with runtime.POSITIONS.account_barrier(state.account_id):
            identity = state.character["id"]
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=identity,
            )
            with runtime.STORE.connection() as db:
                packets, message = dig(
                    db, runtime.STORE, state.account_id, state.generation, identity
                )
        app.publish_settled_quest_packets([*packets, information(message)])
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        logging.getLogger(__name__).exception("Anniversary excavation deferred")
        runtime.send(
            state.connection,
            state.service,
            *information("The excavation is temporarily unavailable."),
        )
    except ValueError as error:
        runtime.send(state.connection, state.service, *information(str(error)))
