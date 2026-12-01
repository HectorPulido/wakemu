"""Append the reviewed Advent 2025 deliveries to the existing conversation rules."""

import argparse
import ast
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

from tools.install_mission_bundle import local_connection
from wakfu_server.achievements import conversation, conversation_authoring
from wakfu_server.combat_local_criteria import parse_local_criterion

QUESTS = (5323, *range(5349, 5372))
REFERENCE, ACTION = 5662, 1335
ACTOR = -2251799934995662
OPENING, CALENDAR = 6265, 6263
PLACEMENT = dict(
    actor_id=ACTOR,
    reference_id=REFERENCE,
    map_id=337,
    instance_id=0,
    x=52,
    y=-126,
    z=0,
    direction=3,
    dialogue_root=CALENDAR,
    action_ids=[ACTION],
    interaction_range=3,
    enabled=True,
    provenance="wakemu.qualified-quest-conversation.v1:advent-2025-marker-reconstruction",
)
ARCHIVE_REVISION = "3d1e48353eef085e9d2159340ea170ac51d6a878093e90f1214a60ab2eed4a06"


def _date_window(day):
    return (
        f"GetDate() >= GetDate({day},12,2025,00,00,01) and "
        "GetDate() <= GetDate(10,01,2026,23,59,59)"
    )


def _same_criterion(actual, expected):
    return ast.dump(parse_local_criterion(" ".join(actual.split()))) == ast.dump(
        parse_local_criterion(expected)
    )


def extend_advent(document, definitions, native):
    """Compile exact native payment choices and restrict opening to their calendar."""
    if set(definitions) != set(QUESTS):
        raise ValueError("Incomplete Advent 2025 native definitions")
    speakers = [row for row in native["speakers"] if row["ref"] == REFERENCE]
    nodes = native["node_index"]
    if (
        len(speakers) != 1
        or speakers[0]["actions"] != [{"id": ACTION, "type": 4, "criteria": ""}]
        or nodes[CALENDAR]["criteria"]
        or not _same_criterion(
            nodes[OPENING]["criteria"], "not IsAchievementComplete(5323)"
        )
    ):
        raise ValueError("Advent 2025 lost its installed speaker, action or roots")
    choices = {
        (root, row["id"]): row
        for root in (OPENING, CALENDAR)
        for row in nodes[root]["choices"]
    }
    if set(choices) != {(OPENING, 14011), (OPENING, 14012)} | {
        (CALENDAR, choice) for choice in range(14013, 14040)
    }:
        raise ValueError("Advent 2025 choice set changed")
    graph = [[OPENING, 14012, 0], [CALENDAR, 14013, 0]]
    for root, choice, _ in graph:
        exit_choice = choices.pop((root, choice))
        if exit_choice["type"] != 10 or exit_choice["criteria"]:
            raise ValueError("Advent 2025 lost its native closing choice")

    result = deepcopy(document)
    if {row["d"] for row in result["definitions"]}.intersection(QUESTS) or any(
        item["row"]["actor_id"] == ACTOR for item in result["placements"]
    ):
        raise ValueError("Advent 2025 is already present in the conversation source")
    signature = conversation.placement_signature(PLACEMENT)
    roots, windows, bindings, deliveries = {}, {}, [], []
    expected_counts = {5357: 2, 5365: 3}
    for day, quest in enumerate(QUESTS, 1):
        definition = definitions[quest]
        window = _date_window(day)
        root = OPENING if day == 1 else CALENDAR
        eligibility = "GetRealLevel() >= 25 and " + (
            f"({window})" if day == 1 else f"IsAchievementComplete({QUESTS[day - 2]})"
        )
        visibility = f"IsAchievementActive({quest})" + (
            "" if day == 1 else f" and ({window})"
        )
        objectives = {row["d"] for row in definition["cjJ"]}
        if (
            (definition["d"], definition["cjG"], definition["cjP"]) != (quest, 120, 25)
            or definition["native_class"] != "aJM"
            or any(definition[key] is not False for key in ("aqb", "cjM", "cjN"))
            or any(definition[key] != 0 for key in ("cjL", "cjU", "getDuration"))
            or len(objectives) != len(definition["cjJ"])
            or len(objectives) != expected_counts.get(quest, 1)
            or not _same_criterion(definition["cjI"], eligibility)
            or not _same_criterion(definition["aHe"], visibility)
        ):
            raise ValueError(f"Advent 2025 native definition changed for {quest}")
        roots[str(quest)] = root
        windows[str(quest)] = window
        delivered = set()
        for (native_root, choice), row in tuple(choices.items()):
            if native_root != root:
                continue
            criterion = row["criteria"]
            try:
                objective, payment = conversation_authoring.objective_predicates(
                    criterion, quest, objectives, payment=True
                )
            except ValueError:
                continue
            reference, quantity = payment
            if (
                row["type"] != 8
                or objective in delivered
                or not _same_criterion(
                    criterion,
                    f"IsAchievementRunning({quest}) and not IsAchievementObjectiveComplete({objective}) "
                    f"and GetItemQuantity({reference}) >= {quantity} and ({window})",
                )
            ):
                raise ValueError("Advent 2025 native payment or calendar changed")
            delivered.add(objective)
            choices.pop((root, choice))
            graph.append([root, choice, 0])
            bindings.append(
                asdict(
                    conversation.QualifiedConversation(
                        quest,
                        objective,
                        REFERENCE,
                        ACTION,
                        root,
                        choice,
                        signature,
                        conversation._digest(definition),
                    )
                )
            )
            deliveries.append(
                dict(
                    reference_id=REFERENCE,
                    action_id=ACTION,
                    node_id=root,
                    choice_id=choice,
                    item_reference=reference,
                    quantity=quantity,
                )
            )
        if delivered != objectives:
            raise ValueError(f"Missing exact Advent 2025 choices for {quest}")
    if choices or len(bindings) != 27:
        raise ValueError("Unbound or duplicate Advent 2025 native objectives")
    result["definitions"].extend(deepcopy(definitions[quest]) for quest in QUESTS)
    result["bindings"].extend(bindings)
    result["turnins"].extend(deliveries)
    result["placements"].append(
        {
            "row": PLACEMENT,
            "quest_id": QUESTS[0],
            "activation_policy": "already_running",
            "running_root": OPENING,
            "running_roots": roots,
            "available_quests_on_open": list(QUESTS),
            "opening_quest_criteria": windows,
            "graph": sorted(graph),
            "personal_offer": {
                "label": None,
                "criterion": "GetRealLevel() >= 25 and (" + _date_window(1) + ")",
                "refresh_on": list(QUESTS),
                "evidence": (
                    "Local placement at the reviewed native Advent quest marker. "
                    "The archived native calendar and minimum level remain in force."
                ),
            },
        }
    )
    conversation.validate_rules(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    from wakfu_server import npc_dialogue
    from wakfu_server.store import Store

    url = os.environ["WAKFU_DATABASE_URL"]
    local_connection(url)
    store = Store(url, password_file=os.environ["WAKFU_DATABASE_PASSWORD_FILE"])
    try:
        with store.connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            definitions = {
                row["definition_id"]: row["data"]["native"]
                for row in db.execute(
                    "SELECT definition_id,data FROM native_quest_metadata_definitions "
                    "WHERE revision=%s AND definition_id=ANY(%s)",
                    (ARCHIVE_REVISION, list(QUESTS)),
                )
            }
        document = extend_advent(
            json.loads(args.base.read_bytes()), definitions, npc_dialogue.catalog()
        )
        raw = (
            json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        ).encode()
        args.output.write_bytes(raw)
        print(hashlib.sha256(raw).hexdigest())
    finally:
        store.close()


if __name__ == "__main__":
    main()
