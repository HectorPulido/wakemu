"""Exact source-triggered quest encounters using ordinary native combat.

Clicking an ambush source creates no quest victory. A frozen owner/group receipt
binds the actual normal fight; only its original, durably defeated roster can
advance the original source objective. Other breeds or ordinary world kills do
not qualify. Configuration is dormant until explicitly published.
"""

import ast
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import secrets
import struct

from psycopg.types.json import Jsonb

from . import (
    storage,
    mission_progress,
    mission_dependencies,
    native_effective_eligibility,
)
from .service import _owner
from .quest_source_receipts import ADMINISTRATIVE_VICTORY, GENUINE_VICTORY, SCHEMA
from wakfu_server import kwismas_clothing
from wakfu_server.native_interactive_activation import walkon_floor_matches
from wakfu_server.objectives import local_pirate_crew
from . import (
    amakna_moogrr_contest,
    amakna_sample_encounter,
    eliocalypse_pact,
    kelba_mercenary_smuggler,
    local_fleaster,
    madrague_sand_hunt,
    neo_feca_outing,
    pandalucia_ghost_ambush,
    quest_source_waves,
    resonance_defense,
    ruel_red_makhar,
    sadida_sylargh_encounter,
    srambad_eminence_encounter,
    zwombbit_encounters,
    red_eyes,
)

SETTING = "owned_quest_source_encounters"
ASTRUB_RESERVE = "astrub-reserve-chaos-plants-2158"
REGIONAL_HUNT = "ReviewedRegionHunt"
LABORATORY_HENCHMEN = "misty-isle-5334-laboratory-henchmen"
MISTY_ASSAULT_NOX = "misty-isle-5337-nox"
TEMPLE_BULAK = "misty-isle-5474-bulak"
PANDALUCIA_LIBRARY_ENCOUNTER = "pandalucia-4661-library-mekas"
PANDALUCIA_PLANTALA_LURE = "pandalucia-4664-plantala-lure"
MISTY_ISLE_CANYON_EXCAVATION = "misty-isle-5343-northern-dig-excavation"
SOURCE = (
    Path(__file__).with_name("quest_source_profiles") / "astrub-fields-ambushes.json"
)


class SourceFormationUnavailable(ValueError):
    """A valid region has no available nearby native combat formation."""


def digest(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
    ).hexdigest()


def _validate_owned_source(row):
    from wakfu_server import generic_transports
    from wakfu_server.dungeon_runtime_config import canonical_hash

    scope = row["owned_dungeon"]
    if (
        row["mode"] != "gather"
        or not isinstance(scope, dict)
        or set(scope)
        != {
            "definition_id",
            "entry_map_id",
            "entry_source_id",
            "destination_id",
            "source_sha256",
        }
        or any(
            type(scope[k]) is not int or scope[k] <= 0
            for k in (
                "definition_id",
                "entry_map_id",
                "entry_source_id",
                "destination_id",
            )
        )
    ):
        raise ValueError("Malformed owned native quest read scope")
    source = generic_transports.source(scope["entry_map_id"], scope["entry_source_id"])
    if (
        source is None
        or canonical_hash(source) != scope["source_sha256"]
        or not any(
            d["destination_id"] == scope["destination_id"]
            and d["map_id"] == row["source"]["map_id"]
            for d in source["destinations"]
        )
    ):
        raise ValueError("Owned quest read lost its actual native dungeon entrance")


def _validate_opening(row):
    import re

    scenario = row["scenario"]
    opening = scenario["opening"]
    if (
        type(opening) is not dict
        or set(opening)
        != {
            "event",
            "duration_ms",
            "owner_position",
            "script_sha256",
            "script_source",
            "evidence",
        }
        or type(opening["event"]) is not int
        or opening["event"] <= 0
        or type(opening["duration_ms"]) is not int
        or not 0 < opening["duration_ms"] <= 60000
        or not opening["evidence"]
        or type(opening["owner_position"]) is not list
        or len(opening["owner_position"]) != 3
        or any(type(v) is not int for v in opening["owner_position"])
    ):
        raise ValueError("Malformed native quest-source cinematic")
    path = opening["script_source"]
    if type(path) is not str or Path(path).name != path or not path.endswith(".json"):
        raise ValueError("Quest source cinematic escapes the reviewed native directory")
    native = json.loads(SOURCE.with_name(path).read_text())
    if (
        native.get("schema") != "native-script-source-v1"
        or native.get("scenario_id") != scenario["id"]
        or type(native.get("script")) is not str
    ):
        raise ValueError("Quest source cinematic lacks its frozen native program")
    text = native["script"]
    raw = text.encode("utf-8")
    if sha256(raw).hexdigest() != opening["script_sha256"]:
        raise ValueError("Quest source cinematic script changed")
    start = re.search(
        r"function\s+event_"
        + str(scenario["id"])
        + "_"
        + str(opening["event"])
        + r"\s*\(\s*\)",
        text,
    )
    begin = re.search(
        r"function\s+event_"
        + str(scenario["id"])
        + "_"
        + str(scenario["begin_event"])
        + r"\s*\(([^)]*)\)",
        text,
    )
    if (
        start is None
        or begin is None
        or len(begin[1].split(",")) != scenario.get("actor_slots", 8) + 3
    ):
        raise ValueError("Quest source cinematic lost its original event signature")
    body = text[start.end() :].split("\nfunction ", 1)[0]
    if (
        re.search(
            r"invoke_custom\(\s*"
            + str(opening["duration_ms"])
            + r'\s*,\s*1\s*,\s*"skipCinematic"\s*,\s*'
            + str(opening["event"]),
            body,
        )
        is None
    ):
        raise ValueError("Quest source cinematic duration is not native")
    coordinates = r"\s*,\s*".join(map(str, opening["owner_position"]))
    if (
        re.search(
            r'"Mobile.moveMobile"\s*,\s*playerId\s*,\s*' + coordinates + r"\s*[,)]",
            body,
        )
        is None
    ):
        raise ValueError("Quest source cinematic endpoint is not native")


_DESPAIR_CRYPT = "despair-4952-crypt-chest"
_DESPAIR_MEETING = "despair-4952-meeting"
_DESPAIR_ENCOUNTERS = (_DESPAIR_CRYPT, _DESPAIR_MEETING)


def _despair_handoff(row):
    if row["id"] not in _DESPAIR_ENCOUNTERS:
        return False
    source, action = row["source"], row["action"]
    crypt = row["id"] == _DESPAIR_CRYPT
    if (
        row["quest_id"] != 4952
        or row["mode"] != "encounter"
        or row["objective_id"] != (10197 if crypt else 10200)
        or (source["map_id"], source["id"], source["type"])
        != (
            (1350, 33237, "GenericActivableInteractiveElement")
            if crypt
            else (1351, 33239, "PositionTrigger")
        )
        or row["roster"]
        != [
            {"reference": ref, "count": 1}
            for ref in ((5274, 5275) if crypt else (5274, 5275, 5276))
        ]
    ):
        raise ValueError("Despair source lost its exact authored encounter")
    if crypt:
        if (
            source["descriptor_id"] != 1469
            or row["group"]["id"] != 1813
            or row["native_occupation_ms"] != 5000
            or row["scenario"] is not None
            or action["wire_action"] != 0
            or action["native_id"] != 1864
            or action["criterion"] != ""
            or action["effects"]
            != [
                {
                    "native_class": "aLm",
                    "action_reference": 3329,
                    "effect_type": 1,
                    "criterion": "IsAchievementRunning(4952)\r\nand not IsAchievementObjectiveComplete(10197)",
                    "parameters": [],
                }
            ]
        ):
            raise ValueError("Despair crypt lost its original occupied action")
    elif (
        row["native_occupation_ms"] != 0
        or action["criterion"]
        != ("IsAchievementRunning(4952) and IsAchievementObjectiveComplete(10199)")
        or action["effects"] != []
        or row["scenario"]
        != {
            "id": 2489,
            "begin_event": 21653,
            "win_event": 21654,
            "opening": {
                "event": 21652,
                "duration_ms": 64000,
                "owner_position": [-1, -20, 0],
                "script_sha256": "b6e631fa15e6bd8389872de9e35f1f1804e7df9f796e1f91b33c97dba642091e",
            },
        }
    ):
        raise ValueError("Despair meeting lost its installed cinematic boundary")
    return True


_VOID_PILLAR_DEFENSES = {
    "void-spiral-4963-arlemia": {
        "source_id": 33180,
        "descriptor_id": 1466,
        "objective_id": 10219,
        "group_id": 1806,
        "action_id": 1857,
        "effect": {
            "native_class": "aLm",
            "action_reference": 3320,
            "effect_type": 10,
            "criterion": "IsAchievementRunning(4963)\r\n"
            "and "
            "IsAchievementObjectiveComplete(10218)\r\n"
            "and not "
            "IsAchievementObjectiveComplete(10219)\r\n"
            "and not IsHero()",
            "parameters": ["2481"],
        },
        "roster": [{"reference": 5282, "count": 1}],
        "authority": {
            "scenario": 2481,
            "opening_event": 21553,
            "begin_event": 21554,
            "end_event": 21557,
            "script_sha256": "479f203c7040e17682781fbd65fe9ac2eca66fea90b50fa5a19ec138e7ba7e5b",
        },
    },
    "void-spiral-4963-milo": {
        "source_id": 33181,
        "descriptor_id": 1467,
        "objective_id": 10220,
        "group_id": 1807,
        "action_id": 1858,
        "effect": {
            "native_class": "aLm",
            "action_reference": 3321,
            "effect_type": 10,
            "criterion": "IsAchievementRunning(4963)\r\n"
            "and IsAchievementObjectiveComplete(10219)\r\n"
            "and not "
            "IsAchievementObjectiveComplete(10220)\r\n"
            "and not IsHero()",
            "parameters": ["2483"],
        },
        "roster": [{"reference": 5280, "count": 1}],
        "authority": {
            "scenario": 2483,
            "opening_event": 21566,
            "begin_event": 21567,
            "end_event": 21568,
            "script_sha256": "21b9b779ba9339d08a7387875c958b8b8f30a04ffe874d3d2af4a4ecd7d716a4",
        },
    },
}


def _void_pillar_defense(row):
    expected = _VOID_PILLAR_DEFENSES.get(row["id"])
    if expected is None:
        return False
    site, action = row["source"], row["action"]
    if (
        (site["map_id"], site["id"], site["descriptor_id"], site["type"])
        != (
            1309,
            expected["source_id"],
            expected["descriptor_id"],
            "GenericActivableInteractiveElement",
        )
        or row["quest_id"] != 4963
        or row["mode"] != "encounter"
        or row["objective_id"] != expected["objective_id"]
        or row["group"]["id"] != expected["group_id"]
        or action["native_id"] != expected["action_id"]
        or action["wire_action"] != 0
        or action["criterion"]
        or action["effects"] != [expected["effect"]]
        or row["native_occupation_ms"] != 0
        or row["scenario"] is not None
        or row["roster"] != expected["roster"]
        or row["pillar_authority"] != expected["authority"]
    ):
        raise ValueError(
            "Void Spiral protection lost its exact native source and local formation"
        )
    return True


def _ordinary_position_handoff(row):
    handoff = row.get("ordinary_position_encounter")
    if handoff is None:
        return None
    action = row["action"]
    if (
        type(handoff) is not dict
        or set(handoff)
        != {"native_scenario", "native_event", "script_sha256", "evidence"}
        or any(
            type(handoff[key]) is not int or handoff[key] <= 0
            for key in ("native_scenario", "native_event")
        )
        or type(handoff["script_sha256"]) is not str
        or len(handoff["script_sha256"]) != 64
        or any(digit not in "0123456789abcdef" for digit in handoff["script_sha256"])
        or not handoff["evidence"]
        or row["source"]["type"] != "PositionTrigger"
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or action["effects"] != []
        or not action["criterion"]
    ):
        raise ValueError("Invalid reviewed ordinary position encounter")
    return handoff


def _observatory_handoff(row):
    """The original three-second inspection starts a local wave challenge."""
    source = row["source"]
    action = row["action"]
    handoff = row.get("ordinary_interaction_encounter")
    gate = "IsAchievementRunning(2497) and !IsAchievementObjectiveComplete(4941)"
    if (
        (row["quest_id"], row["objective_id"]) != (2497, 4941)
        or (source["type"], source["map_id"], source["id"], source["descriptor_id"])
        != ("GenericActivableInteractiveElement", 929, 25063, 830)
        or (source["x"], source["y"], source["z"]) != (5, -10, 0)
        or row["approaches"] != [[5, -9, 0], [4, -10, 0]]
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 3000
        or row["group"]["id"] != 1040
        or (action["native_id"], action["wire_action"], action.get("parameter", 0))
        != (1060, 0, 0)
        or action["criterion"] != gate
        or action["effects"]
        != [
            dict(
                native_class="aLm",
                action_reference=2200,
                effect_type=1,
                criterion=gate,
                parameters=[],
            )
        ]
        or row.get("native_feedback") != [2200]
        or type(handoff) is not dict
        or set(handoff) != {"criterion", "evidence"}
        or handoff["criterion"] != gate + " and !IsHero()"
        or not handoff["evidence"]
        or row.get("waves") != quest_source_waves.XEL_WAVES
        or row["roster"] != quest_source_waves.XEL_WAVES[0]
        or any(
            type(member[key]) is not int
            for wave in row["waves"]
            for member in wave
            for key in ("reference", "count")
        )
        or any(
            key in row
            for key in ("prelude_objective_id", "encounter_clearing", "owned_dungeon")
        )
    ):
        raise ValueError(
            "The Observatory requires the original inspection and three reviewed waves"
        )
    return handoff


def _ordinary_interaction_handoff(row):
    from .national_mine_contracts import MINE_SECTORS

    if row["id"] in MINE_SECTORS:
        if digest(row) != MINE_SECTORS[row["id"]]:
            raise ValueError("Amakna mine battle differs from its reviewed source")
        return row["ordinary_interaction_encounter"]
    if row["id"] == quest_source_waves.XEL_BINDING:
        return _observatory_handoff(row)
    handoff = row.get("ordinary_interaction_encounter")
    if handoff is None:
        return None
    reserve = row["id"] == ASTRUB_RESERVE
    if reserve and (
        (row["quest_id"], row["objective_id"]) != (2158, 4275)
        or (row["source"]["map_id"], row["source"]["id"]) != (888, 23650)
        or row["action"]["wire_action"] != 0
        or row["action"].get("parameter", 0) != 0
        or row["action"]["effects"]
        != [
            {
                "native_class": "aLm",
                "action_reference": 1459,
                "effect_type": 1,
                "criterion": "!IsAchievementComplete(2158)",
                "parameters": [],
            }
        ]
        or row["roster"] != [{"reference": 3259, "count": 2}]
    ):
        raise ValueError("Reserve encounter lost its native chest or Chaos Plants")
    if (
        type(handoff) is not dict
        or set(handoff) != {"criterion", "evidence"}
        or any(
            type(handoff[key]) is not str or not handoff[key].strip()
            for key in ("criterion", "evidence")
        )
        or row["source"]["type"] != "GenericActivableInteractiveElement"
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or (
            row["action"]["effects"] != []
            and not reserve
            and not (
                row["id"] == TEMPLE_BULAK
                and (row["quest_id"], row["objective_id"]) == (5474, 11348)
                and (row["source"]["map_id"], row["source"]["id"]) == (1417, 35135)
                and len(row["action"]["effects"]) == 1
                and row["action"]["effects"][0]["effect_type"] == 1
                and row["action"]["effects"][0]["action_reference"] == 3511
            )
        )
        or row["action"]["criterion"]
    ):
        raise ValueError("Invalid reviewed ordinary interaction encounter")
    return handoff


def _ordinary_arrival_handoff(row):
    """Qualify a local encounter by the exact installed free public endpoint."""
    from wakfu_server import generic_transports

    scope = row.get("ordinary_arrival_encounter")
    source, action = row["source"], row["action"]
    if (
        type(scope) is not dict
        or set(scope) != {"definition_id", "destination_id", "map_id", "position"}
        or any(
            type(scope[key]) is not int or scope[key] <= 0
            for key in ("definition_id", "destination_id", "map_id")
        )
        or type(scope["position"]) is not list
        or len(scope["position"]) != 3
        or any(type(value) is not int for value in scope["position"])
        or source["type"] != "Teleporter"
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != []
        or set(action) != {"criterion", "effects"}
        or not action["criterion"]
        or action["effects"] != []
    ):
        raise ValueError("Invalid native arrival encounter")
    native = generic_transports.source(source["map_id"], source["id"])
    if native is None or native["definition_id"] != scope["definition_id"]:
        raise ValueError("Arrival encounter lost its installed source")
    targets = [
        target
        for target in native["destinations"]
        if target["destination_id"] == scope["destination_id"]
        and target["map_id"] == scope["map_id"]
        and [target[axis] for axis in ("x", "y", "z")] == scope["position"]
        and target["native_altitude_walkable"]
        and target["cyZ"] < 0
        and not (target["cyW"] or target["cyX"])
    ]
    if len(targets) != 1 or source["map_id"] == scope["map_id"]:
        raise ValueError("Arrival encounter has no exact free public destination")
    return scope


def _regional_hunt(row, definitions):
    source, action = row["source"], row["action"]
    hunt = row.get("regional_hunt")
    if (
        type(hunt) is not dict
        or set(hunt)
        != {"region_id", "family_id", "challenge_id", "challenge_objective_id"}
        or any(type(value) is not int or value <= 0 for value in hunt.values())
        or set(source) != {"id", "map_id", "type", "auto"}
        or type(source["map_id"]) is not int
        or source["map_id"] <= 0
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != []
        or action.get("effects") != []
        or set(action) != {"criterion", "effects"}
        or not action["criterion"]
        or len(row["roster"]) != 1
        or row["roster"][0]["count"] != 1
    ):
        raise ValueError("Invalid reviewed region hunt")
    challenge = definitions.get(hunt["challenge_id"], {})
    if (
        challenge.get("cjN") is not True
        or challenge.get("cjL") != 3600
        or challenge.get("cjK") != []
        or {goal["d"] for goal in challenge["cjJ"]} != {hunt["challenge_objective_id"]}
    ):
        raise ValueError("Region hunt lost its native challenge identity")
    return hunt


def _matches_source_approach(source, mode, point):
    """A center-only inspection requires the exact native object floor."""
    if len(point) != 3 or any(type(value) is not int for value in point):
        return False
    if mode == "gather" and source["type"] == "GenericActivableInteractiveElement":
        payload = bytes.fromhex(source["payload_hex"])
        if len(payload) < 33:
            return False
        mask = struct.unpack_from(">H", payload, 31)[0]
        if mask == 0x100:
            return tuple(point) == (source["x"], source["y"], source["z"])
    return abs(point[0] - source["x"]) + abs(point[1] - source["y"]) == 1


@lru_cache(maxsize=8)
def _read_document(path):
    value = json.loads(path.read_text())
    if value.get("schema") != SCHEMA or not value.get("provenance"):
        raise ValueError("Missing reviewed quest-source declaration")
    definitions = {row["d"]: row for row in value["definitions"]}
    seen = set()
    for row in value["bindings"]:
        source, action = row["source"], row["action"]
        if "waves" in row and row["id"] != quest_source_waves.XEL_BINDING:
            raise ValueError("Undeclared quest-source waves")
        identity = source["id"]
        if (
            type(identity) is not int
            or identity <= 0
            or identity in seen
            or source["type"]
            not in (
                "GenericActivableInteractiveElement",
                "PositionTrigger",
                "Teleporter",
                REGIONAL_HUNT,
                ruel_red_makhar.SOURCE_TYPE,
                local_pirate_crew.SOURCE_TYPE,
                local_fleaster.SOURCE_TYPE,
                kwismas_clothing.SOURCE_TYPE,
                neo_feca_outing.SOURCE_TYPE,
                madrague_sand_hunt.SOURCE_TYPE,
                pandalucia_ghost_ambush.SOURCE_TYPE,
                zwombbit_encounters.SOURCE_TYPE,
            )
            and row["id"] not in (eliocalypse_pact.BINDING, resonance_defense.BINDING)
            or source["auto"] is not False
            or row["mode"] not in ("encounter", "gather", "feedback")
            or not row["evidence"]
            or row["native_definition_sha256"] != digest(definitions[row["quest_id"]])
            or row["objective_id"]
            not in {item["d"] for item in definitions[row["quest_id"]]["cjJ"]}
            or type(row["native_occupation_ms"]) is not int
            or not 0 <= row["native_occupation_ms"] <= 60000
        ):
            raise ValueError("Quest source lost its exact native action")
        book_handoff = row["id"] == PANDALUCIA_LIBRARY_ENCOUNTER
        dialogue_handoff = source["type"] == pandalucia_ghost_ambush.SOURCE_TYPE
        resonance_handoff = row["id"] == resonance_defense.BINDING
        pact_handoff = row["id"] == eliocalypse_pact.BINDING
        if source["type"] == zwombbit_encounters.SOURCE_TYPE:
            zwombbit_encounters.validate_binding(row)
        elif source["type"] == ruel_red_makhar.SOURCE_TYPE:
            ruel_red_makhar.validate_binding(row, definitions[row["quest_id"]])
        elif source["type"] == local_pirate_crew.SOURCE_TYPE:
            local_pirate_crew.validate_binding(row, definitions[row["quest_id"]])
        elif source["type"] == local_fleaster.SOURCE_TYPE:
            local_fleaster.validate_binding(row, definitions[row["quest_id"]])
        elif source["type"] == kwismas_clothing.SOURCE_TYPE:
            kwismas_clothing.validate_binding(row, definitions[row["quest_id"]])
        elif source["type"] == neo_feca_outing.SOURCE_TYPE:
            neo_feca_outing.validate_binding(row, definitions[row["quest_id"]])
        elif source["type"] == madrague_sand_hunt.SOURCE_TYPE:
            madrague_sand_hunt.validate_binding(row, definitions[row["quest_id"]])
        elif source["type"] == REGIONAL_HUNT:
            _regional_hunt(row, definitions)
        elif dialogue_handoff:
            if row["id"] == amakna_moogrr_contest.BINDING:
                amakna_moogrr_contest.validate_binding(row)
            elif row["id"] == kelba_mercenary_smuggler.BINDING:
                kelba_mercenary_smuggler.validate_binding(row)
            elif row["id"] == sadida_sylargh_encounter.BINDING:
                sadida_sylargh_encounter.validate_binding(row)
            elif row["id"] in srambad_eminence_encounter.BINDINGS:
                srambad_eminence_encounter.validate_binding(row)
            else:
                pandalucia_ghost_ambush.validate_binding(row)
        elif resonance_handoff:
            resonance_defense.validate_binding(row)
        elif pact_handoff:
            eliocalypse_pact.validate_binding(row)
        elif row["id"] == MISTY_ASSAULT_NOX:
            if (
                (source["map_id"], source["id"], source["type"])
                != (1448, 35256, "GenericActivableInteractiveElement")
                or (source["x"], source["y"], source["z"]) != (176, 171, 0)
                or (row["quest_id"], row["objective_id"]) != (5337, 11467)
                or row["approaches"] != [[176, 172, 0]]
                or row["roster"] != [{"reference": 5718, "count": 1}]
                or row["native_occupation_ms"] != 0
                or row["scenario"] is not None
                or row["action"]
                != {
                    "criterion": "IsAchievementRunning(5337) and IsAchievementObjectiveComplete(11466) and not IsAchievementObjectiveComplete(11467) and not IsHero()",
                    "effects": [],
                }
                or not row.get("reviewed_scene_encounter", {}).get("evidence")
            ):
                raise ValueError("Nox encounter lost its exact installed scene anchor")
        elif source["type"] == "Teleporter":
            _ordinary_arrival_handoff(row)
        elif source["type"] == "PositionTrigger":
            from wakfu_server import native_interactive_activation

            native_cells = {
                tuple(cell) for cell in native_interactive_activation.decode(source)
            }
            trigger_cells = row.get("activation_cells")
            if (
                row["mode"] != "encounter"
                or action.get("wire_action") != 5
                or action.get("parameter") != 0
                or not native_cells
                or not isinstance(trigger_cells, list)
                or {tuple(cell) for cell in trigger_cells} != native_cells
                or row.get("approaches") not in (None, [])
            ):
                raise ValueError("Quest source lost its literal native trigger polygon")
        elif (
            type(action.get("wire_action")) is not int
            or not 0 <= action["wire_action"] <= 65535
            or not row.get("approaches")
            or action not in row["group"]["actions"]
            or row["group"] not in row["descriptor"]["groups"]
            or row["descriptor"]["descriptor_id"] != source["descriptor_id"]
            or row["native_occupation_ms"] != row["group"]["cog"]
        ):
            raise ValueError("Quest source lost its exact native action group")
        elif not book_handoff:
            for point in row["approaches"]:
                if not _matches_source_approach(source, row["mode"], point):
                    raise ValueError(
                        "Quest source approach is outside the native interaction cells"
                    )
        if book_handoff:
            from . import pandalucia_meka_encounter

            pandalucia_meka_encounter.validate_binding(row)
        plantala_lure = row["id"] == PANDALUCIA_PLANTALA_LURE
        if plantala_lure:
            from . import pandalucia_plantala_encounter

            pandalucia_plantala_encounter.validate_binding(row)
        amakna_sample = row["id"] == amakna_sample_encounter.BINDING
        if amakna_sample:
            amakna_sample_encounter.validate_binding(row)
        ordinary_handoff = (
            source["type"] == REGIONAL_HUNT
            or source["type"] == ruel_red_makhar.SOURCE_TYPE
            or source["type"] == local_pirate_crew.SOURCE_TYPE
            or source["type"] == local_fleaster.SOURCE_TYPE
            or source["type"] == kwismas_clothing.SOURCE_TYPE
            or source["type"] == neo_feca_outing.SOURCE_TYPE
            or source["type"] == madrague_sand_hunt.SOURCE_TYPE
            or book_handoff
            or plantala_lure
            or amakna_sample
            or dialogue_handoff
            or source["type"] == zwombbit_encounters.SOURCE_TYPE
            or resonance_handoff
            or pact_handoff
            or _despair_handoff(row)
            or _void_pillar_defense(row)
            or source["type"] == "Teleporter"
            or row["id"] == MISTY_ASSAULT_NOX
            or _ordinary_position_handoff(row) is not None
            or _ordinary_interaction_handoff(row) is not None
        )
        if "encounter_clearing" in row:
            from . import quest_encounter_clearing

            quest_encounter_clearing.validate(row)
        if row["mode"] == "encounter":
            if (
                not row["roster"]
                or row["scenario"] is None
                and not ordinary_handoff
                or not 1 <= sum(member["count"] for member in row["roster"]) <= 8
            ):
                raise ValueError("Quest source lacks its reviewed real encounter")
            if not ordinary_handoff:
                launch = [
                    effect
                    for effect in action["effects"]
                    if effect["effect_type"] == 10
                ]
                if len(launch) != 1 or launch[0]["parameters"] != [
                    str(row["scenario"]["id"])
                ]:
                    raise ValueError("Quest source lost its original scenario launch")
            for member in row["roster"]:
                if set(member) != {"reference", "count"} or any(
                    type(member[k]) is not int or member[k] <= 0 for k in member
                ):
                    raise ValueError(
                        "Quest encounter does not declare native species/count"
                    )
        elif row["roster"] or row["scenario"] is not None:
            raise ValueError("Ordinary gathering cannot impersonate an ambush")
        if row["mode"] == "encounter" and not ordinary_handoff:
            slots = row["scenario"].get("actor_slots", 8)
            if (
                type(slots) is not int
                or not 1 <= slots <= 8
                or sum(m["count"] for m in row["roster"]) > slots
            ):
                raise ValueError("Quest scenario has invalid original actor slots")
            opening = row["scenario"].get("opening")
            if opening is not None:
                _validate_opening(row)
        if "prelude_objective_id" in row:
            if (
                row["mode"] != "encounter"
                or row["prelude_objective_id"] == row["objective_id"]
                or row["prelude_objective_id"]
                not in {o["d"] for o in definitions[row["quest_id"]]["cjJ"]}
                or (
                    source["type"] != "PositionTrigger"
                    and not any(e["effect_type"] == 1 for e in row["action"]["effects"])
                )
            ):
                raise ValueError("Quest source prelude is not its native read action")
        if row["mode"] == "feedback" and (
            source["type"] != "GenericActivableInteractiveElement"
            or not row.get("native_feedback")
            or any(effect["effect_type"] != 1 for effect in action["effects"])
            or row["group"]["cod"]
            or row["group"]["coe"]
            or row["group"]["cof"]
        ):
            raise ValueError("A quest clue requires only its original native feedback")
        if "native_feedback" in row:
            expected_feedback = [
                e["action_reference"]
                for e in row["action"]["effects"]
                if e["effect_type"] == 1
            ]
            if (
                type(row["native_feedback"]) is not list
                or not row["native_feedback"]
                or row["native_feedback"] != expected_feedback
                or any(
                    type(value) is not int or value <= 0
                    for value in row["native_feedback"]
                )
            ):
                raise ValueError(
                    "Quest-source feedback is not its exact native type1 effect"
                )
        followup = row.get("followup_gather_objective")
        if followup is not None:
            if (
                row["mode"] != "gather"
                or not isinstance(followup, dict)
                or set(followup) != {"objective_id", "effect_reference"}
                or followup["objective_id"] == row["objective_id"]
                or followup["objective_id"]
                not in {item["d"] for item in definitions[row["quest_id"]]["cjJ"]}
                or sum(
                    effect["effect_type"] == 4
                    and effect["action_reference"] == followup["effect_reference"]
                    for effect in action["effects"]
                )
                != 1
            ):
                raise ValueError(
                    "Quest-source follow-up needs an independent native effect"
                )
        if row.get("owned_dungeon") is not None:
            _validate_owned_source(row)
        seen.add(identity)
    return value


@lru_cache(maxsize=1)
def document():
    """Keep the original source and its already-published receipt digest stable."""
    return _read_document(SOURCE)


@lru_cache(maxsize=1)
def registered_documents():
    paths = (
        SOURCE.with_name("astrub-city-2141.v1.json"),
        SOURCE.with_name("astrub-city-2142.v1.json"),
        SOURCE.with_name("astrub-reserve-ambush.v1.json"),
        SOURCE.with_name("xel-present-box-security.v1.json"),
        SOURCE.with_name("xelorium-mercenary-156.v1.json"),
        SOURCE.with_name("xelorium-observatory-2497.v1.json"),
        SOURCE.with_name("ereboria-pirate-ambush.v1.json"),
        SOURCE.with_name("ereboria-goomy-continuation.v1.json"),
        SOURCE.with_name("whispering-lieutenant-4872.v1.json"),
        SOURCE.with_name("astrub-magnum-well.v1.json"),
        SOURCE.with_name("wild-estate-burger.v1.json"),
        SOURCE.with_name("kelba-2550-crates.v1.json"),
        SOURCE.with_name("kelba-mercenary-lands.v1.json"),
        SOURCE.with_name("kelba-mercenary-peaks-signs.v1.json"),
        SOURCE.with_name("kelba-mercenary-peaks-growling.v1.json"),
        SOURCE.with_name("kelba-mercenary-bridge.v1.json"),
        SOURCE.with_name("zinit-lower-slope-henchmen.v1.json"),
        SOURCE.with_name("osamosa-mine-dolls.v1.json"),
        SOURCE.with_name("plantiguard-honey.v1.json"),
        SOURCE.with_name("brakmar-sidimote-inspections.v1.json"),
        SOURCE.with_name("bonta-cania-4693.v1.json"),
        SOURCE.with_name("forfut-mercenary-81.v1.json"),
        SOURCE.with_name("moon-mercenary-inspections.v1.json"),
        SOURCE.with_name("zinit-lower-slope-mercenary.v1.json"),
        SOURCE.with_name("zinit-north-mercenary.v1.json"),
        SOURCE.with_name("zinit-dormor-mercenary.v1.json"),
        SOURCE.with_name("zinit-schnek-mercenary.v1.json"),
        SOURCE.with_name("zinit-wild-beach-mishell.v1.json"),
        SOURCE.with_name("moon-zinit-archmonsters.v1.json"),
        SOURCE.with_name("1975-timed-alley.source-quest.json"),
        SOURCE.with_name("zinit-summit-noxine-3684.v1.json"),
        SOURCE.with_name("zinit-summit-mercenary.v1.json"),
        SOURCE.with_name("pandalucia-library-mekas.v1.json"),
        SOURCE.with_name("pandalucia-ghost-ambush.v1.json"),
        SOURCE.with_name("sadida-sylargh.v1.json"),
        SOURCE.with_name("srambad-chapter-two-rescue.v1.json"),
        SOURCE.with_name("pandalucia-plantala-lure.v1.json"),
        SOURCE.with_name("amakna-mutant-sample.v1.json"),
        SOURCE.with_name("amakna-4276.v1.json"),
        SOURCE.with_name("amakna-4250.v1.json"),
        SOURCE.with_name("pandalucia-harebourg-image.v1.json"),
        SOURCE.with_name("resonance-bonta-monk-wine.v1.json"),
        SOURCE.with_name("resonance-brakmar-defense.v1.json"),
        SOURCE.with_name("grampar-panic.v1.json"),
        SOURCE.with_name("eliocalypse-five-pact.v1.json"),
        SOURCE.with_name("kingdom-of-despair-4952.v1.json"),
        SOURCE.with_name("void-spiral-4963.v1.json"),
        SOURCE.with_name("misty-isle-5334-henchmen.v1.json"),
        SOURCE.with_name("misty-isle-5337-nox.v1.json"),
        SOURCE.with_name("misty-isle-5334-heart-archives.v1.json"),
        SOURCE.with_name("misty-isle-canyon-5343.v1.json"),
        SOURCE.with_name("misty-isle-5474-bulak.v1.json"),
        SOURCE.with_name("zwombbit-laboratory.v1.json"),
        SOURCE.with_name("ruel-wild-estate-3984.v1.json"),
        SOURCE.with_name("astrub-dock-pirate-crew-4165.v1.json"),
        SOURCE.with_name("fair-fleaster-counter.v1.json"),
        SOURCE.with_name("kwismas-garments.v1.json"),
        SOURCE.with_name("neo-feca-outing.v1.json"),
        SOURCE.with_name("madrague-sand-hunts.v1.json"),
        SOURCE.with_name("sufokia-kokokobana-4294.v1.json"),
        SOURCE.with_name("sufokia-golden-api-4230.v1.json"),
        SOURCE.with_name("amakna-mine-4266.v1.json"),
        SOURCE.with_name("amakna-mine-4275.v1.json"),
        SOURCE.with_name("red-eyes-terminal.v1.json"),
    )
    documents = (document(), *(_read_document(path) for path in paths if path.exists()))
    seen_ids, seen_objects = set(), set()
    for value in documents:
        for row in value["bindings"]:
            key = (
                row["source"]["map_id"],
                row["source"]["id"],
                row["action"].get("wire_action"),
                row["action"].get("parameter", 0),
            )
            if row["id"] in seen_ids or key in seen_objects:
                raise ValueError("Conflicting registered quest-source identity")
            seen_ids.add(row["id"])
            seen_objects.add(key)
    return documents


def _all_bindings():
    return tuple(row for value in registered_documents() for row in value["bindings"])


def _document_for(row):
    matches = [
        value
        for value in registered_documents()
        if any(item["id"] == row["id"] for item in value["bindings"])
    ]
    if len(matches) != 1:
        raise ValueError("Quest source has no unique immutable declaration")
    return matches[0]


def _source_digest(row):
    return digest(_document_for(row))


def _source_body(row):
    return struct.pack(
        ">qHH",
        row["source"]["id"],
        row["action"]["wire_action"],
        row["action"].get("parameter", 0),
    )


def publish(db, value, revision):
    """Publish reviewed sources without changing player progress."""
    if (
        value not in registered_documents()
        or revision != value["native_metadata_revision"]
    ):
        raise ValueError("Quest source publication differs from reviewed native source")
    from wakfu_server import world_static, monsters, dungeon_monster_admission
    from wakfu_server.combat_geometry import published_geometry

    for definition in value["definitions"]:
        row = db.execute(
            "SELECT data FROM native_quest_metadata_definitions WHERE revision=%s AND definition_id=%s",
            (revision, definition["d"]),
        ).fetchone()
        if row is None or row["data"]["native"] != definition:
            raise ValueError("Quest source native definition changed")
        native_effective_eligibility.criterion(definition)
    admission = dungeon_monster_admission.current_policy()
    for row in value["bindings"]:
        source = row["source"]
        if source["type"] == REGIONAL_HUNT:
            from .moon_archmonster_hunts import validate_population

            native = validate_population(row)
            dungeon_monster_admission.require(
                admission,
                native["ref"],
                native["min_level"],
                native["min_level"],
                native=native,
            )
            continue
        if source["type"] == zwombbit_encounters.SOURCE_TYPE:
            zwombbit_encounters.validate_native_source()
        elif source["type"] == ruel_red_makhar.SOURCE_TYPE:
            ruel_red_makhar.validate_terrain()
        elif source["type"] == local_pirate_crew.SOURCE_TYPE:
            local_pirate_crew.validate_terrain()
        elif source["type"] == local_fleaster.SOURCE_TYPE:
            local_fleaster.validate_counter(db)
            local_fleaster.validate_terrain()
        elif source["type"] == kwismas_clothing.SOURCE_TYPE:
            kwismas_clothing.native_node()
            kwismas_clothing.validate_terrain()
        elif source["type"] == neo_feca_outing.SOURCE_TYPE:
            neo_feca_outing.validate_source()
        elif source["type"] == madrague_sand_hunt.SOURCE_TYPE:
            madrague_sand_hunt.validate_source(row)
        elif source["type"] == pandalucia_ghost_ambush.SOURCE_TYPE:
            if row["id"] == amakna_moogrr_contest.BINDING:
                amakna_moogrr_contest.validate_native_source()
            elif row["id"] == kelba_mercenary_smuggler.BINDING:
                kelba_mercenary_smuggler.validate_native_source()
            elif row["id"] == sadida_sylargh_encounter.BINDING:
                sadida_sylargh_encounter.validate_native_source()
            elif row["id"] in srambad_eminence_encounter.BINDINGS:
                srambad_eminence_encounter.validate_native_source()
            else:
                pandalucia_ghost_ambush.validate_native_source()
        else:
            actual = world_static._MAPS.get(source["map_id"], {}).get(source["id"])
            if actual is None or any(
                actual.get(k) != source[k]
                for k in ("id", "map_id", "type", "x", "y", "z", "payload_hex")
            ):
                raise ValueError("Quest source differs from installed world object")
        geometry = published_geometry(source["map_id"])
        if source["type"] == "PositionTrigger":
            from wakfu_server import native_interactive_activation

            if {tuple(cell) for cell in row["activation_cells"]} != {
                tuple(cell) for cell in native_interactive_activation.decode(source)
            }:
                raise ValueError("Quest source trigger polygon differs from native")
        elif source["type"] == "Teleporter":
            arrival = _ordinary_arrival_handoff(row)
            if (
                tuple(arrival["position"])
                not in published_geometry(arrival["map_id"]).cells
            ):
                raise ValueError("Quest source has no actual native destination floor")
        elif not {tuple(point) for point in row["approaches"]} <= geometry.cells:
            raise ValueError("Quest source has no actual native approach")
        if "encounter_clearing" in row:
            from . import quest_encounter_clearing

            for point in row["approaches"]:
                quest_encounter_clearing.origin(geometry, row, point)
        opening = (row.get("scenario") or {}).get("opening")
        if (
            opening is not None
            and tuple(opening["owner_position"]) not in geometry.cells
        ):
            raise ValueError("Quest cinematic endpoint has no native walkable terrain")
        for member in _all_members(row):
            native = monsters.reference(member["reference"])
            if row["id"] == ASTRUB_RESERVE and native["min_level"] != 2:
                raise ValueError("Reserve requires level 2 Chaos Plants")
            if not native["native_abilities"] or native["min_level"] <= 0:
                raise ValueError("Quest encounter has no native fighting species")
            dungeon_monster_admission.require(
                admission,
                native["ref"],
                native["min_level"],
                native["min_level"],
                native=native,
            )
    previous = db.execute(
        "SELECT value FROM settings WHERE name=%s", (SETTING,)
    ).fetchone()
    old = {} if previous is None else previous["value"]
    if old.get("enabled") is not True:
        old = {}
    elif old.get("schema") != SCHEMA:
        raise ValueError("Existing quest-source publication has an unknown schema")
    sources = dict(old.get("sources", {}))
    if old.get("enabled") is True and old.get("source_sha256"):
        sources[old["source_sha256"]] = old["native_revision"]
    sources[digest(value)] = revision
    if any(row["id"] == ASTRUB_RESERVE for row in value["bindings"]):
        # Replace the old immediate payout in this same publication transaction.
        db.execute(
            "DELETE FROM quest_interactive_bindings WHERE map_id=888 "
            "AND object_id=23650 AND action_id=0 AND parameter=0 "
            "AND quest_id=2158 AND objective_id=4275 AND revision=%s",
            (revision,),
        )
    db.execute(
        "INSERT INTO settings(name,value) VALUES(%s,%s) ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
        (
            SETTING,
            Jsonb(
                dict(
                    schema=SCHEMA,
                    enabled=True,
                    source_sha256=old.get("source_sha256", digest(value)),
                    native_revision=old.get("native_revision", revision),
                    sources=sources,
                )
            ),
        ),
    )
    return dict(quests=len(value["definitions"]), sources=len(value["bindings"]))


def _publication(db, row=None):
    saved = db.execute(
        "SELECT value FROM settings WHERE name=%s", (SETTING,)
    ).fetchone()
    if saved is None or saved["value"].get("enabled") is not True:
        return None
    publication = saved["value"]
    native = document() if row is None else _document_for(row)
    sources = dict(publication.get("sources", {}))
    if publication.get("source_sha256"):
        sources[publication["source_sha256"]] = publication.get("native_revision")
    if publication.get("schema") != SCHEMA:
        raise ValueError("Quest source publication lost its immutable source")
    if sources.get(digest(native)) != native["native_metadata_revision"]:
        return None
    return publication


def _interaction_binding(map_id, body):
    if type(body) is not bytes or len(body) != 12:
        return None
    identity = struct.unpack_from(">q", body)[0]
    return next(
        (
            row
            for row in _all_bindings()
            if row["source"]["type"]
            not in (
                REGIONAL_HUNT,
                ruel_red_makhar.SOURCE_TYPE,
                local_pirate_crew.SOURCE_TYPE,
                local_fleaster.SOURCE_TYPE,
                kwismas_clothing.SOURCE_TYPE,
                neo_feca_outing.SOURCE_TYPE,
                madrague_sand_hunt.SOURCE_TYPE,
                "Teleporter",
                pandalucia_ghost_ambush.SOURCE_TYPE,
                zwombbit_encounters.SOURCE_TYPE,
            )
            and row["id"]
            not in (
                PANDALUCIA_LIBRARY_ENCOUNTER,
                resonance_defense.BINDING,
                TEMPLE_BULAK,
            )
            and row["id"] != MISTY_ASSAULT_NOX
            and row["source"]["map_id"] == map_id
            and row["source"]["id"] == identity
            and _source_body(row) == body
        ),
        None,
    )


def recognizes(map_id, body):
    return zwombbit_encounters.recognizes(map_id, body) or (
        _interaction_binding(map_id, body) is not None
    )


def source_guard(expression, state, *, is_hero):
    """Restricted native source booleans, including an actual company role."""
    from wakfu_server.combat_local_criteria import parse_local_criterion
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    if type(is_hero) is not bool:
        raise ValueError("Missing authoritative quest-source company role")
    if expression == "":
        return True
    tree = parse_local_criterion(expression)
    queries = queries_from_state(state)

    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not visit(node.operand)
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            values = [visit(item) for item in node.values]
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and not node.keywords
        ):
            name = node.func.id
            if name == "IsHero" and not node.args:
                return is_hero
            if (
                name
                in (
                    "IsAchievementRunning",
                    "IsAchievementActive",
                    "IsAchievementComplete",
                    "IsAchievementObjectiveComplete",
                )
                and len(node.args) == 1
                and isinstance(node.args[0], ast.Constant)
                and type(node.args[0].value) is int
                and node.args[0].value > 0
            ):
                value = queries[name](node.args[0].value)
                if type(value) is bool:
                    return value
        raise ValueError("Unsupported native quest-source predicate")

    return visit(tree)


def _hero(db, character):
    row = db.execute(
        "SELECT leader_id FROM account_hero_rosters WHERE account_id=%s",
        (character["account_id"],),
    ).fetchone()
    return row is not None and row["leader_id"] != character["id"]


def _eligible(db, store, character, row, *, repeat_lure=False, activating_pledge=False):
    from wakfu_server.dungeon_criteria import evaluate
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    state = storage.load_locked(db, character["id"])
    if row["id"] == neo_feca_outing.BINDING:
        if not neo_feca_outing.eligible(db, store, character, state):
            return None
        (definition,) = _document_for(row)["definitions"]
        return state, definition
    if (
        row["quest_id"] not in state["running"]
        or row["objective_id"] in state["objectives"]
        and not (repeat_lure and row["id"] == PANDALUCIA_PLANTALA_LURE)
        and row["id"] != kwismas_clothing.BINDING
    ):
        return None
    if row["quest_id"] == 1975 and row["source"]["map_id"] == 844:
        from wakfu_server import srambad_hunt

        if not srambad_hunt.allowed(db, store, character, row["source"]["id"]):
            return None
    definition = next(
        native
        for native in _document_for(row)["definitions"]
        if native["d"] == row["quest_id"]
    )
    native = db.execute(
        "SELECT data FROM native_quest_metadata_definitions WHERE revision=%s AND definition_id=%s",
        (_document_for(row)["native_metadata_revision"], row["quest_id"]),
    ).fetchone()
    if (
        native is None
        or digest(native["data"]["native"]) != row["native_definition_sha256"]
    ):
        raise ValueError("Quest-source native objective authority changed")
    objective = next(
        item for item in definition["cjJ"] if item["d"] == row["objective_id"]
    )
    authority = queries_from_state(state)
    if not all(
        evaluate(store, expression, character=character, queries=authority)
        for expression in (
            native_effective_eligibility.criterion(definition),
            objective["ckc"],
            objective["cke"],
        )
    ):
        return None
    hero = _hero(db, character)
    if not source_guard(row["action"]["criterion"], state, is_hero=hero):
        return None
    if row["id"] == local_pirate_crew.BINDING:
        if (character["map_id"], character["instance_id"]) == (
            local_pirate_crew.MAP,
            0,
        ) and local_pirate_crew.current_scope(db, character) is not None:
            return state, definition
        return None
    if row["id"] == local_fleaster.BINDING:
        return (
            (state, definition)
            if (character["map_id"], character["instance_id"])
            == (local_fleaster.MAP, 0)
            else None
        )
    if row["id"] == kwismas_clothing.BINDING:
        if (character["map_id"], character["instance_id"]) == (
            kwismas_clothing.MAP,
            0,
        ) and (
            kwismas_clothing.current_hunt_cycle(db, store, character, state) is not None
        ):
            return state, definition
        return None
    if row["source"]["type"] == madrague_sand_hunt.SOURCE_TYPE:
        if (character["map_id"], character["instance_id"]) == (
            madrague_sand_hunt.MAP,
            0,
        ) and madrague_sand_hunt.current_cycle(
            db, store, character, state, definition
        ) is not None:
            return state, definition
        return None
    if row["id"] == ruel_red_makhar.BINDING:
        if (
            _publication(db, row) is not None
            and (character["map_id"], character["instance_id"])
            == (ruel_red_makhar.MAP, 0)
            and ruel_red_makhar.assigned(db, character, _source_digest(row))
        ):
            return state, definition
        return None
    if row["id"] == eliocalypse_pact.BINDING:
        if (
            activating_pledge
            or row["objective_id"] == eliocalypse_pact.PLEDGE_OBJECTIVE
            or eliocalypse_pact.active(db, character, _source_digest(row))
        ):
            return state, definition
        return None
    if row["id"] == PANDALUCIA_PLANTALA_LURE:
        from .pandalucia_plantala_encounter import lure_ready

        if lure_ready(state, is_hero=hero):
            return state, definition
        return None
    if row["id"] == MISTY_ISLE_CANYON_EXCAVATION:
        from wakfu_server.combat_inventory_date_conditions import (
            complete_owned_item_quantity,
        )

        if complete_owned_item_quantity(character, (10611,)) < 1:
            return None
    if row["source"]["type"] in (
        REGIONAL_HUNT,
        pandalucia_ghost_ambush.SOURCE_TYPE,
        zwombbit_encounters.SOURCE_TYPE,
    ) or row["id"] in (
        PANDALUCIA_LIBRARY_ENCOUNTER,
        amakna_sample_encounter.BINDING,
        resonance_defense.BINDING,
    ):
        return state, definition
    interaction_handoff = _ordinary_interaction_handoff(row)
    if interaction_handoff is not None:
        if not source_guard(interaction_handoff["criterion"], state, is_hero=hero):
            return None
        return state, definition
    if row["id"] == _DESPAIR_CRYPT:
        return (
            (state, definition)
            if source_guard(
                row["action"]["effects"][0]["criterion"], state, is_hero=hero
            )
            else None
        )
    if row["id"] == _DESPAIR_MEETING:
        return state, definition
    if row["id"] == MISTY_ASSAULT_NOX or row["source"]["type"] == "Teleporter":
        return state, definition
    if row.get("ordinary_position_encounter") is not None:
        # The source and tested journal predicate admit the owner. The empty
        # installed handoff has no beginning or closing client presentation.
        return state, definition
    if row["mode"] == "prelude" and row["source"]["type"] == "PositionTrigger":
        # The authenticated movement crossing is the native trigger itself.
        # Its prelude step is independent of the following type-10 encounter
        # effect, whose native criterion requires this prelude to be complete.
        effects = []
    else:
        effects = [
            effect
            for effect in row["action"]["effects"]
            if effect["effect_type"] == (10 if row["mode"] == "encounter" else 1)
        ]
        if not effects or not any(
            source_guard(effect["criterion"], state, is_hero=hero) for effect in effects
        ):
            return None
    return state, definition


def defer_dungeon_completion(db, store, instance_id):
    """Keep an accepted native read in its original owned dungeon reachable."""
    reads = [
        row
        for row in _all_bindings()
        if row.get("owned_dungeon") is not None
        and row["mode"] == "gather"
        and _publication(db, row) is not None
    ]
    if not reads:
        return False
    members = db.execute(
        "SELECT c.*,i.definition_id AS read_definition_id,i.entry_map_id AS read_entry_map_id,"
        "i.entry_object_id AS read_entry_source_id,i.entry_destination_id AS read_destination_id,"
        "i.start_map_id AS read_asset_map_id FROM dungeon_instances i "
        "JOIN dungeon_instance_members m USING(instance_id) "
        "JOIN characters c ON c.id=m.character_id "
        "WHERE i.instance_id=%s AND i.status IN ('active','completed') "
        "AND m.status='active' AND c.instance_id=i.instance_id AND c.map_id=i.start_map_id",
        (instance_id,),
    ).fetchall()
    for character in members:
        for row in reads:
            scope = row["owned_dungeon"]
            if (
                character["read_asset_map_id"] == row["source"]["map_id"]
                and all(
                    character["read_" + key] == scope[key]
                    for key in (
                        "definition_id",
                        "entry_map_id",
                        "entry_source_id",
                        "destination_id",
                    )
                )
                and _eligible(db, store, character, row) is not None
            ):
                return True
    return False


def _advance(db, store, character, row, *, event_key, evidence):
    qualified = _eligible(db, store, character, row)
    if qualified is None:
        return []
    before, definition = qualified
    now_ms = int(store.now().timestamp() * 1000)
    if row["id"] == ruel_red_makhar.BINDING:
        from wakfu_server import hunter_rotation

        now_ms = hunter_rotation.effective_ms(db, now_ms)
    planned = mission_progress.advance_objective(
        before,
        definition,
        row["objective_id"],
        character=character,
        store=store,
        now_ms=now_ms,
    )
    if not planned[2]:
        return []
    if row["id"] == ruel_red_makhar.BINDING and planned[3]:
        from .ruel_hunts import count_completion

        count_completion(planned[0])
    if not storage.record_event(db, character["id"], event_key, evidence):
        raise ValueError("Quest source receipt conflicts with missing progress")
    definitions = {definition["d"]: definition}
    if row["id"] == pandalucia_ghost_ambush.BINDING:
        from . import mission_toolkit

        successors = mission_toolkit.activate_earned_successor(
            db,
            store,
            character,
            planned[0],
            row["quest_id"],
            row["objective_id"],
            now_ms,
        )
        definitions.update(successors)
    result = mission_dependencies.settle(
        db,
        store,
        character,
        before,
        planned,
        definitions,
        (),
        now_ms=now_ms,
    )
    return result["packets"]


def _spawn_key(binding, instance_id=0, *, red_eyes_week=None):
    key = "quest-source-created:" + binding["id"]
    if binding["id"] == "red-eyes-4486-terminal-victory":
        if type(red_eyes_week) is not int or red_eyes_week < 0:
            raise ValueError("Red Eyes encounter requires its current weekly cycle")
        return f"{key}:{red_eyes_week}"
    if binding["id"] == PANDALUCIA_LIBRARY_ENCOUNTER:
        if type(instance_id) is not int or instance_id <= 0:
            raise ValueError("Library encounter requires its private Tower visit")
        return f"{key}:{instance_id}"
    return key


def on_native_public_arrival(db, store, source, saved, route):
    """Register an owner-private group after validated committed native travel."""
    from wakfu_server.combat_group_store import PersistentGroups

    if (
        (source["id"], source["account_id"]) != (saved["id"], saved["account_id"])
        or source.get("instance_id", 0)
        or saved.get("instance_id", 0)
    ):
        return
    for row in _all_bindings():
        native = row["source"]
        if (native["map_id"], native["id"], native["type"]) != (
            source["map_id"],
            route.get("interactive_element_id"),
            "Teleporter",
        ):
            continue
        arrival = row["ordinary_arrival_encounter"]
        if (
            arrival["definition_id"] != route.get("native_definition_id")
            or arrival["destination_id"] != route.get("destination_id")
            or arrival["map_id"] != saved["map_id"]
            or arrival["position"] != [saved[axis] for axis in ("x", "y", "z")]
            or _publication(db, row) is None
            or _eligible(db, store, saved, row) is None
        ):
            continue
        # The transport transaction already holds the exact selected owner lock.
        # Retain a defeated, reserved or retryable group through public re-entry.
        if (
            db.execute(
                "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                (saved["id"], _spawn_key(row)),
            ).fetchone()
            is None
        ):
            _spawn(db, store, PersistentGroups(store), saved, row)
        return


def _expire_prior_red_eyes_groups(db, character, week):
    """Remove only this owner's stale available Red Eyes copies on rollover."""
    rows = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s "
        "AND event_key LIKE %s AND payload->>'binding'=%s "
        "AND (payload->>'red_eyes_week')::bigint < %s",
        (
            character["id"],
            "quest-source-created:red-eyes-4486-terminal-victory:%",
            "red-eyes-4486-terminal-victory",
            week,
        ),
    ).fetchall()
    for saved in rows:
        payload = saved["payload"]
        key = payload.get("group_key")
        members = payload.get("members")
        if (
            not isinstance(key, list)
            or len(key) != 3
            or key[:2] != [1210, 0]
            or not isinstance(members, list)
        ):
            continue
        db.execute(
            "DELETE FROM combat_groups WHERE map_id=%s AND instance_id=%s "
            "AND group_id=%s AND status='available' AND members=%s",
            (*key, Jsonb(members)),
        )


def on_red_eyes_passage(db, store, character):
    """Spawn the owner-only Red Eyes fight inside the committed D150 exit."""
    from wakfu_server.combat_group_store import PersistentGroups
    from . import red_eyes_passage

    binding_id = "red-eyes-4486-terminal-victory"
    row = next((item for item in _all_bindings() if item["id"] == binding_id), None)
    if row is None:
        return None
    passage = red_eyes_passage.current_passage(db, store, character)
    if passage is None or (
        character["map_id"],
        character["instance_id"],
        character["x"],
        character["y"],
        character["z"],
    ) != (1210, 0, 45, -103, -39):
        return None
    week = red_eyes.current_week(int(store.now().timestamp() * 1000))
    if passage.get("week") != week:
        return None
    if _publication(db, row) is None or _eligible(db, store, character, row) is None:
        return None
    _expire_prior_red_eyes_groups(db, character, week)
    return _finish_action(
        db, store, PersistentGroups(store), character, row, red_eyes_week=week
    )


@lru_cache(maxsize=1)
def _ordinary_walkon_sources():
    by_map = {}
    for row in _all_bindings():
        if row.get("ordinary_position_encounter") is None or row.get("owned_dungeon"):
            continue
        polygon = frozenset(map(tuple, row["activation_cells"]))
        by_map.setdefault(row["source"]["map_id"], []).append((row, polygon))
    return by_map


def walkon_floor_request(character, origin, approved):
    """The client's exact Point3 lookup can miss a trigger above a slope."""
    if character.get("instance_id", 0):
        return None
    map_id = character["map_id"]
    sources = _ordinary_walkon_sources().get(map_id)
    if not sources:
        return None
    end = tuple(character[k] for k in ("x", "y", "z"))
    if end not in approved or not 1 <= len(approved) <= 257:
        return None
    entered = approved.difference({tuple(origin[k] for k in ("x", "y", "z"))})
    for row, polygon in sources:
        # Let the native WALKON packet handle any literal crossing.
        if polygon.isdisjoint(approved) and walkon_floor_matches(
            map_id, polygon, entered
        ):
            return _source_body(row)
    return None


def _native_neighbor(row, position, geometry):
    """Check an alternate client walk-up against the object's own floor mask."""
    source = row["source"]
    if (
        source["type"] != "GenericActivableInteractiveElement"
        or row.get("owned_dungeon")
        or not row["approaches"]
        or row["mode"] not in ("gather", "encounter")
        or abs(position[0] - source["x"]) + abs(position[1] - source["y"]) != 1
    ):
        return False
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.native_interaction_approaches import native_interaction_approaches

    payload = bytes.fromhex(source["payload_hex"])
    if len(payload) < 33:
        return False
    return position in native_interaction_approaches(
        geometry,
        [int(source[key]) for key in ("x", "y", "z")],
        direction=payload[30],
        approach_mask=struct.unpack_from(">H", payload, 31)[0],
        physical_columns=NativeSnColumns.from_published(source["map_id"]),
        center_allowed=False,
    )


def _source_position(
    character, row, body, *, db=None, generation=None, approved_positions=()
):
    from wakfu_server import world_static
    from wakfu_server.combat_geometry import published_geometry

    source = row["source"]
    owned = row.get("owned_dungeon")
    if owned is not None:
        if db is None or generation is None or not character.get("instance_id"):
            raise ValueError("Quest read requires its actual owned dungeon membership")
        member = db.execute(
            "SELECT i.definition_id,i.entry_map_id,i.entry_object_id,i.entry_destination_id,i.start_map_id "
            "FROM dungeon_instances i JOIN dungeon_instance_members m USING(instance_id) "
            "WHERE i.instance_id=%s AND i.status IN ('active','completed') "
            "AND m.character_id=%s AND m.status='active' AND m.session_generation=%s",
            (character["instance_id"], character["id"], generation),
        ).fetchone()
        if (
            member is None
            or member["definition_id"] != owned["definition_id"]
            or member["entry_map_id"] != owned["entry_map_id"]
            or member["entry_object_id"] != owned["entry_source_id"]
            or member["entry_destination_id"] != owned["destination_id"]
            or member["start_map_id"] != source["map_id"]
        ):
            raise ValueError("Quest read belongs to a different original dungeon run")
    elif character.get("instance_id", 0) != 0:
        raise ValueError("Public quest source cannot enter a private context")
    actual = world_static.interaction(dict(character, instance_id=0), body)
    position = tuple(character[k] for k in ("x", "y", "z"))
    if any(actual[k] != source[k] for k in ("id", "map_id", "type", "x", "y", "z")):
        raise ValueError("Quest source differs from its installed native object")
    if source["type"] == "PositionTrigger":
        from wakfu_server import native_interactive_activation

        polygon = {tuple(cell) for cell in row["activation_cells"]}
        if (
            actual["action"] != "WALKON"
            or actual["action_id"] != row["action"]["wire_action"]
            or actual["parameter"] != row["action"].get("parameter", 0)
            or polygon
            != {tuple(cell) for cell in native_interactive_activation.decode(source)}
        ):
            raise ValueError("Quest source lost its native WALKON polygon")
        if position in polygon:
            return
        positions = (position,)
        if approved_positions:
            if (
                not isinstance(approved_positions, (tuple, list, set, frozenset))
                or not 1 <= len(approved_positions) <= 257
                or any(
                    not isinstance(cell, tuple)
                    or len(cell) != 3
                    or any(type(value) is not int for value in cell)
                    for cell in approved_positions
                )
                or position not in approved_positions
            ):
                raise ValueError("Quest trigger is outside its actual movement path")
            positions = approved_positions
            if polygon.intersection(positions):
                return
        if owned is None and walkon_floor_matches(source["map_id"], polygon, positions):
            return
        raise ValueError("Quest trigger is outside its actual movement path")
    geometry = published_geometry(source["map_id"])
    if (
        abs(character["x"] - source["x"]) + abs(character["y"] - source["y"]) > 1
        or position not in geometry.cells
        or (
            position not in map(tuple, row["approaches"])
            and not _native_neighbor(row, position, geometry)
        )
    ):
        raise ValueError("Quest source is outside its actual native approach")


def _feedback(db, character, row):
    """Readable clues use their original conditional Lua, without granting facts."""
    if not row.get("native_feedback"):
        return []
    from wakfu_server.exploration_artifact_actions import _script_packet

    state = storage.load_locked(db, character["id"])
    hero = _hero(db, character)
    if not source_guard(row["action"]["criterion"], state, is_hero=hero):
        return []
    return [
        _script_packet(character["id"], row["source"]["id"], effect["action_reference"])
        for effect in row["action"]["effects"]
        if effect["effect_type"] == 1
        and effect["action_reference"] in row["native_feedback"]
        and source_guard(effect["criterion"], state, is_hero=hero)
    ]


def interact(
    store,
    groups,
    account_id,
    generation,
    location,
    body,
    *,
    loaded,
    blocked,
    approved_positions=(),
):
    """Authenticate the real source; ambushes return an ordinary attack target."""
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.environment_interactions import _guard

    laboratory = (
        loaded
        and not blocked
        and zwombbit_encounters.recognizes(location["map_id"], body)
    )
    row = (
        None
        if laboratory or blocked or not loaded
        else _interaction_binding(location["map_id"], body)
    )
    if row is None and not laboratory:
        raise ValueError("Quest-source interaction is unavailable")
    identity = None if laboratory else row["source"]["id"]
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        _guard(db, location["id"])
        character = store.character(account_id, location["id"], db)
        _owner(db, character)
        if laboratory:
            return zwombbit_encounters.interact(db, store, groups, character, body)
        if _publication(db, row) is None:
            return dict(handled=False, character=character, packets=[], target=None)
        _source_position(
            character,
            row,
            body,
            db=db,
            generation=generation,
            approved_positions=approved_positions,
        )
        if row["id"] == eliocalypse_pact.BINDING:
            return eliocalypse_pact.interact(db, store, groups, character, row)
        if (
            row["id"] == PANDALUCIA_PLANTALA_LURE
            and _eligible(db, store, character, row, repeat_lure=True) is None
        ):
            return dict(handled=False, character=character, packets=[], target=None)
        packets = (
            []
            if row["id"] == _DESPAIR_CRYPT or row["mode"] == "feedback"
            else _feedback(db, character, row)
        )
        if "prelude_objective_id" in row:
            prelude_mode = (
                "prelude" if row["source"]["type"] == "PositionTrigger" else "gather"
            )
            packets.extend(
                _advance(
                    db,
                    store,
                    character,
                    dict(
                        row,
                        objective_id=row["prelude_objective_id"],
                        mode=prelude_mode,
                    ),
                    event_key="quest-source-prelude:" + row["id"],
                    evidence=dict(
                        schema=SCHEMA,
                        kind="actual_source_read",
                        source_object=identity,
                        owner=character["id"],
                    ),
                )
            )
        if (
            row["id"] != PANDALUCIA_PLANTALA_LURE
            and _eligible(db, store, character, row) is None
        ):
            return dict(handled=True, character=character, packets=packets, target=None)
        opening = (row.get("scenario") or {}).get("opening")
        opening_shown = False
        if opening is not None:
            from . import tutorial_presentation_once

            opening_shown = tutorial_presentation_once.claim(
                db, character["id"], row["scenario"]["id"], opening["event"]
            )
            if opening_shown:
                packets.append(
                    (
                        13411,
                        struct.pack(
                            ">BiiB", 0, opening["event"], row["scenario"]["id"], 0
                        ),
                    )
                )
        now_ms = int(store.now().timestamp() * 1000)
        token = secrets.token_hex(16)
        ticket = dict(
            schema=SCHEMA,
            token=token,
            owner=character["id"],
            account_id=account_id,
            generation=str(generation),
            binding=row["id"],
            source_sha256=_source_digest(row),
            position={
                key: character[key] for key in ("map_id", "instance_id", "x", "y", "z")
            },
            due_ms=now_ms
            + row["native_occupation_ms"]
            + (opening["duration_ms"] + 250 if opening_shown else 0),
            opening_shown=opening_shown,
        )
        if "waves" in row:
            ticket["stage"] = quest_source_waves.current(db, character["id"], row)
        if row["source"]["type"] == "PositionTrigger":
            ticket["activation_path"] = [list(cell) for cell in approved_positions]
        if row["quest_id"] == 1975 and row["source"]["map_id"] == 844:
            from wakfu_server import srambad_hunt

            attempt = srambad_hunt.attempt_for_source(db, store, character, identity)
            if attempt is None:
                return dict(
                    handled=True, character=character, packets=packets, target=None
                )
            ticket["srambad_hunt_attempt"] = attempt
        if not storage.record_event(
            db, character["id"], "quest-source-operation:" + token, ticket
        ):
            raise ValueError("Quest-source operation token collided")
        return dict(
            handled=True,
            character=character,
            packets=packets,
            target=None,
            ticket=ticket,
        )


def start_temple_bulak(store, groups, account_id, generation, location):
    """Start the explicit temple challenge using the existing ordinary encounter."""
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    row = next(
        (binding for binding in _all_bindings() if binding["id"] == TEMPLE_BULAK),
        None,
    )
    if row is None:
        raise ValueError("The temple challenge is unavailable.")
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        character = store.character(account_id, location["id"], db)
        if character is None or any(
            character[key] != location[key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError("Your position changed before challenging Bulak.")
        _owner(db, character)
        _idle(db, character["id"], store.now())
        if _publication(db, row) is None:
            raise ValueError("The temple challenge is unavailable.")
        _source_position(character, row, _source_body(row))
        if _eligible(db, store, character, row) is None:
            raise ValueError(
                "Finish the previous temple steps before challenging Bulak."
            )
        return _finish_action(db, store, groups, character, row)


def start_misty_nox(store, groups, account_id, generation, location):
    """Admit only the owned local challenge at the installed arena landmark."""
    from wakfu_server.misty_isle_assault import CUBE, at_site
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    if not at_site(location, CUBE):
        raise ValueError("Stand beside the cube to challenge Nox.")
    row = next(
        (binding for binding in _all_bindings() if binding["id"] == MISTY_ASSAULT_NOX),
        None,
    )
    if row is None:
        raise ValueError("The assault encounter is unavailable.")
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        character = store.character(account_id, location["id"], db)
        if not at_site(character, CUBE):
            raise ValueError("Stand beside the cube to challenge Nox.")
        _owner(db, character)
        _idle(db, character["id"], store.now())
        if (
            _publication(db, row) is None
            or _eligible(db, store, character, row) is None
        ):
            raise ValueError("Complete the theater audience before challenging Nox.")
        return _finish_action(db, store, groups, character, row)


def _finish_action(
    db,
    store,
    groups,
    character,
    row,
    *,
    operation=None,
    spawn_origin=None,
    red_eyes_week=None,
):
    identity = row["source"]["id"]
    if row["mode"] == "feedback":
        # A false lead has a real timed search, but produces no quest facts.
        return dict(
            handled=True,
            character=character,
            packets=_feedback(db, character, row),
            target=None,
        )
    if row["quest_id"] == 1975 and row["source"]["map_id"] == 844:
        from wakfu_server import srambad_hunt

        if identity in srambad_hunt.SOURCES[:-1]:
            return dict(
                handled=True,
                character=character,
                packets=srambad_hunt.finish_clue(db, store, character, identity),
                target=None,
            )
    if row["mode"] == "gather":
        group = row["group"]
        reference, quantity, consumes = group["cod"], group["coe"], group["cof"]
        if (
            type(reference) is not int
            or reference < 0
            or type(quantity) is not int
            or quantity < 0
            or type(consumes) is not bool
            or reference
            and quantity <= 0
        ):
            raise ValueError("Quest source has invalid native item operands")
        packets, payment = [], []
        if reference:
            from wakfu_server.combat_inventory_date_conditions import (
                complete_owned_item_quantity,
            )

            if complete_owned_item_quantity(character, (reference,)) < quantity:
                raise ValueError("Quest source requires its actual native item")
            if consumes:
                from wakfu_server.native_generic_rewards import _payment

                character, packets, payment = _payment(
                    db,
                    store,
                    character,
                    dict(group_cod=reference, group_coe=quantity),
                )
        followup = row.get("followup_gather_objective")
        if followup is not None:
            effect = next(
                effect
                for effect in row["action"]["effects"]
                if effect["action_reference"] == followup["effect_reference"]
            )
            state = storage.load_locked(db, character["id"])
            if source_guard(effect["criterion"], state, is_hero=_hero(db, character)):
                objective = followup["objective_id"]
                packets += _advance(
                    db,
                    store,
                    character,
                    dict(row, objective_id=objective),
                    event_key=f"quest-source-gather-followup:{row['id']}:{objective}",
                    evidence=dict(
                        schema=SCHEMA,
                        kind="actual_source_gather_followup",
                        source_object=identity,
                        native_effect=effect["action_reference"],
                        owner=character["id"],
                    ),
                )
        packets += _advance(
            db,
            store,
            character,
            row,
            event_key="quest-source-gather:" + row["id"],
            evidence=dict(
                schema=SCHEMA,
                kind="actual_source_gather",
                source_object=identity,
                owner=character["id"],
                **({"native_item_payment": payment} if reference else {}),
            ),
        )
        # The journal marker at (26, -173) misses the entrance trigger on some paths.
        if (
            row["id"] == "brakmar-4696-house-inspection-32168"
            and (13832, struct.pack(">qi", character["id"], 9738)) in packets
        ):
            from wakfu_server.ecology_feedback import information

            packets.append(
                information(
                    "Near the Sidimote marker, walk from (27, -169) to (27, -168) "
                    "to cross the entrance. Then read the notice at (30, -165)."
                )
            )
        return dict(handled=True, character=character, packets=packets, target=None)
    if row["id"] == PANDALUCIA_PLANTALA_LURE:
        from .pandalucia_plantala_encounter import instructions, retained_group

        if operation is None:
            raise ValueError("Plantala lure requires its completed original operation")
        receipt = retained_group(db, character, row)
        if receipt is None:
            receipt = _spawn(
                db,
                store,
                groups,
                character,
                row,
                spawn_key=f"{_spawn_key(row)}:{operation}",
            )
        result = _encounter_result(character, row, receipt, receipt["members"])
        result["packets"].append(instructions())
        return result
    key = _spawn_key(row, red_eyes_week=red_eyes_week)
    stage = None
    if "waves" in row:
        stage = quest_source_waves.current(db, character["id"], row)
        key = f"{key}:round:{stage[0]}"
    pirate_acceptance = None
    if row["id"] == local_pirate_crew.BINDING:
        pirate_acceptance = local_pirate_crew.current_scope(db, character)
        if pirate_acceptance is None:
            raise ValueError("Missing current personal pirate challenge acceptance")
        key = f"{key}:{pirate_acceptance['period']}"
    old = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], key),
    ).fetchone()
    if old is not None:
        receipt = old["payload"]
        if stage is not None and receipt.get("stage") != stage:
            raise ValueError("The retained battle belongs to a different wave")
        if (
            pirate_acceptance is not None
            and receipt.get("pirate_acceptance") != pirate_acceptance
        ):
            raise ValueError("The private pirate crew belongs to another acceptance")
        if (
            row["id"] == "red-eyes-4486-terminal-victory"
            and receipt.get("red_eyes_week") != red_eyes_week
        ):
            raise ValueError("The Red Eyes group belongs to another weekly acceptance")
        group = db.execute(
            "SELECT members,status FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s",
            tuple(receipt["group_key"]),
        ).fetchone()
        if (
            group is None
            or group["members"] != receipt["members"]
            or group["status"] != "available"
        ):
            raise ValueError("Quest-source original group is not available for retry")
        members = group["members"]
    else:
        receipt = _spawn(
            db,
            store,
            groups,
            character,
            row,
            spawn_key=(
                key
                if stage is not None
                or pirate_acceptance is not None
                or row["id"] == "red-eyes-4486-terminal-victory"
                else None
            ),
            stage=stage,
            spawn_origin=spawn_origin,
            pirate_acceptance=pirate_acceptance,
            red_eyes_week=red_eyes_week,
        )
        members = receipt["members"]
    result = _encounter_result(character, row, receipt, members)
    if stage is not None:
        result["packets"].append(quest_source_waves.announce(row, stage))
    if "encounter_clearing" in row:
        from . import quest_encounter_clearing

        quest_encounter_clearing.announce(row, result)
    return result


# Only reviewed speaker-to-fighter pairs. Some dialogue encounters summon
# an unrelated enemy while their speaker remains a separate character.
_SPEAKER_COUNTERPARTS = {
    sadida_sylargh_encounter.BINDING: (sadida_sylargh_encounter.ACTOR, 2354),
}


@lru_cache(maxsize=None)
def _replacement_source(binding):
    row = next(item for item in _all_bindings() if item["id"] == binding)
    return row, _source_digest(row)


def _replacement_speaker(receipt):
    binding = receipt.get("binding")
    pair = _SPEAKER_COUNTERPARTS.get(binding)
    if pair is None:
        return None
    speaker, counterpart = pair
    row, signature = _replacement_source(binding)
    members = receipt["members"]
    if (
        receipt.get("schema") != SCHEMA
        or receipt.get("source_sha256") != signature
        or row["source"]["actor_id"] != speaker
        or receipt["group_key"][:2] != [row["source"]["map_id"], 0]
        or not members
        or members[0].get("ref") != counterpart
        or Counter(m["ref"] for m in members)
        != Counter({r["reference"]: r["count"] for r in row["roster"]})
    ):
        return None
    return speaker


def _encounter_result(character, row, receipt, members):
    from wakfu_server.combat_monster_world import spawn_group

    result = dict(
        handled=True,
        character=character,
        packets=[],
        target=members[0],
        scene_packet=(
            12608,
            spawn_group(members, group_id=receipt["group_key"][2]),
        ),
        binding=row["id"],
    )
    if (
        row["id"] in _SPEAKER_COUNTERPARTS
        and receipt.get("binding") == row["id"]
        and receipt.get("owner") == character["id"]
        and receipt.get("members") == list(members)
        and receipt["group_key"][:2] == [character["map_id"], character["instance_id"]]
        and (speaker := _replacement_speaker(receipt)) is not None
    ):
        result["speaker_swap"] = speaker, tuple(m["id"] for m in members)
    if row["id"] == kelba_mercenary_smuggler.BINDING:
        from wakfu_server.owned_story_attack_menu import manual_attack_updates

        result["scene_updates"] = manual_attack_updates(members)
    return result


def acknowledge_opening(store, account_id, generation, location, ticket, event):
    """Accept only the native end/skip of this owner's actually offered movie."""
    from wakfu_server.paid_containers import _leased_owner

    if (
        not isinstance(ticket, dict)
        or ticket.get("schema") != SCHEMA
        or ticket.get("opening_shown") is not True
        or (ticket.get("owner"), ticket.get("account_id"), ticket.get("generation"))
        != (location["id"], account_id, str(generation))
    ):
        raise ValueError("Quest-source cinematic is not offered to this owner")
    row = next((r for r in _all_bindings() if r["id"] == ticket.get("binding")), None)
    opening = None if row is None else (row.get("scenario") or {}).get("opening")
    if (
        opening is None
        or opening["event"] != event
        or ticket.get("source_sha256") != _source_digest(row)
    ):
        raise ValueError("Quest-source cinematic callback is not its original end")
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        current = store.character(account_id, location["id"], db)
        saved = db.execute(
            "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (current["id"], "quest-source-operation:" + ticket["token"]),
        ).fetchone()
        if saved is None or saved["payload"] != ticket:
            raise ValueError("Quest-source movie lost its actual issued operation")
        _source_position(
            current,
            row,
            _source_body(row),
            db=db,
            generation=generation,
            approved_positions=ticket.get("activation_path", ()),
        )
        storage.record_event(
            db,
            current["id"],
            "quest-source-opening-ended:" + ticket["token"],
            dict(
                kind="native_source_movie_ended",
                binding=row["id"],
                owner=current["id"],
                event=event,
            ),
        )


def complete_operation(
    store, groups, account_id, generation, location, ticket, *, loaded, blocked
):
    """Only the owner's live server ticket can finish the reviewed source delay.

    The native client already executes its local generic-IE animation before
    cpF. No guessed occupation packet or duplicated local script is emitted.
    """
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.environment_interactions import _guard

    if (
        type(ticket) is not dict
        or ticket.get("schema") != SCHEMA
        or (ticket.get("owner"), ticket.get("account_id"), ticket.get("generation"))
        != (location["id"], account_id, str(generation))
    ):
        raise ValueError("Quest-source operation belongs to another lease")
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        character = store.character(account_id, location["id"], db)
        saved = db.execute(
            "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (character["id"], "quest-source-operation:" + ticket["token"]),
        ).fetchone()
        if saved is None or saved["payload"] != ticket:
            raise ValueError("Quest-source operation lost its immutable start")
        old = db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (character["id"], "quest-source-operation-ended:" + ticket["token"]),
        ).fetchone()
        if old is not None:
            return dict(handled=True, character=character, packets=[], target=None)
        row = next(
            binding for binding in _all_bindings() if binding["id"] == ticket["binding"]
        )
        if ticket["source_sha256"] != _source_digest(row):
            raise ValueError("Quest-source operation lost its immutable declaration")
        opening = (row.get("scenario") or {}).get("opening")
        opening_ended = False
        if opening is not None and ticket.get("opening_shown") is True:
            acknowledged = db.execute(
                "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                (character["id"], "quest-source-opening-ended:" + ticket["token"]),
            ).fetchone()
            opening_ended = acknowledged is not None
        not_before = ticket["due_ms"] - (
            opening["duration_ms"] + 250 if opening_ended else 0
        )
        if int(store.now().timestamp() * 1000) < not_before:
            return dict(
                handled=True,
                character=character,
                packets=[],
                target=None,
                ticket=ticket,
            )
        cancelled = (
            blocked
            or not loaded
            or _publication(db, row) is None
            or any(character[key] != value for key, value in ticket["position"].items())
        )
        if not cancelled:
            _guard(db, character["id"])
            cancelled = _eligible(db, store, character, row, repeat_lure=True) is None
        if not cancelled and "waves" in row:
            cancelled = ticket.get("stage") != quest_source_waves.current(
                db, character["id"], row
            )
        if not cancelled and row["quest_id"] == 1975 and row["source"]["map_id"] == 844:
            from wakfu_server import srambad_hunt

            attempt = srambad_hunt.attempt_for_source(
                db, store, character, row["source"]["id"]
            )
            cancelled = attempt is None or attempt != ticket.get("srambad_hunt_attempt")
        if cancelled:
            result = dict(handled=True, character=character, packets=[], target=None)
        else:
            _source_position(
                character,
                row,
                _source_body(row),
                db=db,
                generation=generation,
                approved_positions=tuple(
                    tuple(cell) for cell in ticket.get("activation_path", ())
                ),
            )
            relocation = _finish_opening(db, character, row)
            result = _finish_action(
                db, store, groups, character, row, operation=ticket["token"]
            )
            if row["id"] == _DESPAIR_CRYPT:
                result["packets"][:0] = _feedback(db, character, row)
            if relocation is not None:
                result["packets"].insert(0, relocation)
                result["relocated"] = True
        if not storage.record_event(
            db,
            character["id"],
            "quest-source-operation-ended:" + ticket["token"],
            dict(
                schema=SCHEMA,
                owner=character["id"],
                binding=row["id"],
                token=ticket["token"],
                cancelled=cancelled,
            ),
        ):
            raise ValueError("Quest-source completion raced its actual effects")
        return result


def _finish_opening(db, character, row):
    opening = (row.get("scenario") or {}).get("opening")
    if opening is None:
        return None
    from wakfu_server.combat_geometry import published_geometry

    position = tuple(opening["owner_position"])
    if position not in published_geometry(character["map_id"]).cells:
        raise ValueError("Native source cinematic ends outside its real surface")
    previous = tuple(character[k] for k in ("x", "y", "z"))
    changed = db.execute(
        "UPDATE characters SET x=%s,y=%s,z=%s WHERE id=%s AND account_id=%s AND map_id=%s "
        "AND instance_id=0 AND x=%s AND y=%s AND z=%s",
        (
            *position,
            character["id"],
            character["account_id"],
            character["map_id"],
            *previous,
        ),
    )
    if changed.rowcount != 1:
        raise ValueError("Native source cinematic lost its committed owner position")
    character.update(zip(("x", "y", "z"), position))
    return 13530, struct.pack(">qiihBi", character["id"], *position, 7, -1)


def ordinary_source_formation(
    geometry, origin, references, profiles, occupied, columns, *, candidates=None
):
    """Keep a native walking approach to the primary target for its whole group.

    Other members need legal native anchors; they do not each need their own
    simultaneous attack edge to the source owner's one standing cell.
    """
    from wakfu_server.actor_approach import (
        ApproachUnavailable,
        approach_path,
        combat_approach,
    )
    from wakfu_server.combat_geometry import reachable
    from wakfu_server.combat_obstacle_condition import footprint
    from wakfu_server.combat_walk_surface_policy import (
        native_npc_point_placement_allowed,
        native_player_point_placement_allowed,
    )

    origin = tuple(origin)
    occupied = set(occupied)
    component = reachable(origin, geometry.cells, geometry.outgoing) & reachable(
        origin, geometry.cells, geometry.incoming
    )
    by_xy = {}
    for cell in geometry.cells:
        by_xy.setdefault(cell[:2], []).append(cell)
    occupied.update(
        surface
        for point in footprint(origin, profiles["default_actor_radius"])
        for surface in by_xy.get(point, ())
        if abs(surface[2] - origin[2]) <= 1
    )
    player_point = profiles["default_actor_radius"] == 0
    player_allowed = (
        (lambda cell: native_player_point_placement_allowed(columns, cell))
        if player_point
        else None
    )
    if player_point and not player_allowed(origin):
        raise SourceFormationUnavailable(
            "Quest-source owner lacks an ordinary native attack surface"
        )
    if candidates is None:
        candidates = sorted(
            geometry.cells,
            key=lambda cell: (
                abs(cell[0] - origin[0]) + abs(cell[1] - origin[1]),
                abs(cell[2] - origin[2]),
                cell,
            ),
        )
    members = []
    for reference in references:
        radius = profiles["npc_profiles"][str(reference)]["physical_radius"]
        for cell in candidates:
            if (
                cell in occupied
                or cell not in component
                or abs(cell[0] - origin[0]) + abs(cell[1] - origin[1]) > 4
                or radius == 0
                and not native_npc_point_placement_allowed(columns, cell)
            ):
                continue
            points = set(footprint(cell, radius))
            body = {
                surface
                for point in points
                for surface in by_xy.get(point, ())
                if abs(surface[2] - cell[2]) <= 1
            }
            if (
                {surface[:2] for surface in body} != points
                or not body <= component
                or body & occupied
            ):
                continue
            member = dict(
                id=-(len(members) + 1), ref=reference, x=cell[0], y=cell[1], z=cell[2]
            )
            proposed = members + [member]
            approaches, blocked = combat_approach(
                geometry,
                proposed,
                proposed[0]["id"],
                profiles,
                final_cell_allowed=player_allowed,
            )
            if origin in blocked:
                continue
            try:
                approach_path(
                    geometry,
                    origin,
                    approaches.__contains__,
                    blocked=blocked | occupied,
                )
            except ApproachUnavailable:
                continue
            members.append(member)
            occupied.update(body)
            break
        else:
            raise SourceFormationUnavailable(
                "Quest-source encounter has no ordinary native attack approach"
            )
    return [tuple(member[k] for k in ("x", "y", "z")) for member in members]


def _spawn(
    db,
    store,
    groups,
    character,
    row,
    *,
    spawn_key=None,
    spawn_origin=None,
    stage=None,
    craft_receipt=None,
    pirate_acceptance=None,
    kwismas_cycle=None,
    madrague_cycle=None,
    red_eyes_week=None,
):
    from wakfu_server import monsters
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.npc_actor_identity import allocate_block
    from wakfu_server.combat_obstacle_condition import footprint

    instance_id = (
        character["instance_id"] if row["id"] == PANDALUCIA_LIBRARY_ENCOUNTER else 0
    )
    if spawn_key is None:
        spawn_key = _spawn_key(row, instance_id)
    origin = tuple(character[k] for k in ("x", "y", "z"))
    if spawn_origin is not None and (
        row["id"] != kelba_mercenary_smuggler.BINDING
        or (character["map_id"], character["instance_id"])
        != (kelba_mercenary_smuggler.MAP, 0)
        or spawn_origin != kelba_mercenary_smuggler.FIGHT_APPROACH
    ):
        raise ValueError("Quest source cannot override its ordinary spawn origin")
    geometry = published_geometry(character["map_id"])
    if spawn_origin is not None:
        origin = kelba_mercenary_smuggler.spawn_origin(geometry, origin)
    elif "encounter_clearing" in row:
        from . import quest_encounter_clearing

        origin = quest_encounter_clearing.origin(geometry, row, origin)
    profiles = native_actor_catalog()
    by_xy = {}
    for cell in geometry.cells:
        by_xy.setdefault(cell[:2], []).append(cell)
    occupied = {
        surface
        for group in groups.available(character["map_id"], instance_id)
        for member in group["members"]
        for point in footprint(
            (member["x"], member["y"]),
            profiles["npc_profiles"][str(member["ref"])]["physical_radius"],
        )
        for surface in by_xy.get(point, ())
        if abs(surface[2] - member["z"]) <= 1
    }
    roster = row["roster"]
    if "waves" in row:
        roster = quest_source_waves.roster(row, stage)
        occupied.add(tuple(row["source"][key] for key in ("x", "y", "z")))
    references = [entry["reference"] for entry in roster for _ in range(entry["count"])]
    if row["id"] in (ASTRUB_RESERVE, "zinit-summit-3726-28481"):
        # Keep the chest and the honey source selectable beside the spawned group.
        occupied.add(tuple(row["source"][key] for key in ("x", "y", "z")))
    if row["id"] == amakna_moogrr_contest.BINDING:
        occupied.add((85, 48, 4))  # Keep the original contest speaker accessible.
    if row["source"]["type"] == REGIONAL_HUNT:
        from .moon_archmonster_hunts import outside_region

        occupied.update(outside_region(row, geometry, origin))
    candidates = None
    if row["id"] in zwombbit_encounters.BINDINGS:
        occupied.update(zwombbit_encounters.SCENERY)
        candidates = zwombbit_encounters.EXPERIMENT_CELLS
    positions = ordinary_source_formation(
        geometry,
        origin,
        references,
        profiles,
        occupied,
        NativeSnColumns.from_published(character["map_id"]),
        candidates=candidates,
    )
    magnitude = allocate_block(db, len(references))
    members = []
    for reference, cell in zip(references, positions):
        native = monsters.reference(reference)
        members.append(
            monsters.owned_instance(
                native["ref"],
                native["min_level"],
                -(magnitude + len(members)),
                map_id=character["map_id"],
                instance_id=instance_id,
                x=cell[0],
                y=cell[1],
                z=cell[2],
            )
        )
    group_id = secrets.randbits(51) + 1
    key = (character["map_id"], instance_id, group_id)
    payload = dict(
        schema=SCHEMA,
        owner=character["id"],
        binding=row["id"],
        source_sha256=_source_digest(row),
        group_key=list(key),
        members=members,
    )
    if stage is not None:
        payload["stage"] = stage
    if craft_receipt is not None:
        payload["craft_receipt"] = craft_receipt
    if pirate_acceptance is not None:
        if not local_pirate_crew.valid_formation(members):
            raise ValueError("The pirate crew lost its exact installed native levels")
        payload["pirate_acceptance"] = pirate_acceptance
    if row["id"] == kwismas_clothing.BINDING:
        if type(kwismas_cycle) is not int or kwismas_cycle < 0:
            raise ValueError("Kwismas group lacks its current hunt cycle")
        payload["kwismas_cycle"] = kwismas_cycle
    if row["id"] == "red-eyes-4486-terminal-victory":
        if type(red_eyes_week) is not int or red_eyes_week < 0:
            raise ValueError("Red Eyes encounter lacks its weekly acceptance")
        payload["red_eyes_week"] = red_eyes_week
    if row["source"]["type"] == madrague_sand_hunt.SOURCE_TYPE:
        if type(madrague_cycle) is not int or madrague_cycle < 0:
            raise ValueError("Bilbiza sand group lacks its current hunt cycle")
        payload["madrague_cycle"] = madrague_cycle
        payload["madrague_quest"] = row["quest_id"]
    if not storage.record_event(db, character["id"], spawn_key, payload):
        raise ValueError("Quest-source group creation raced")
    for member in members:
        if not storage.record_event(
            db, character["id"], f"quest-source-actor:{-member['id']}", payload
        ):
            raise ValueError("Quest-source actor identity collided")
    groups.register_transaction(db, *key, members)
    return payload


def started_packet(db, character, fight, monsters):
    """Ordinary admissions stay untouched; source receipts select presentation."""
    if not candidate_monsters(monsters):
        return None
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], f"quest-source-fight:{fight.id}"),
    ).fetchone()
    if saved is None:
        return None
    if saved["payload"]["binding"] == resonance_defense.BINDING:
        return resonance_defense.started_packet(fight.id)
    return scenario_begin(db, character, saved["payload"]["binding"], fight)


def scenario_begin(db, character, binding, fight):
    """Native presentation references only the already-created actual fight."""
    row = next(item for item in _all_bindings() if item["id"] == binding)
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], f"quest-source-fight:{fight.id}"),
    ).fetchone()
    if saved is None or saved["payload"]["binding"] != binding:
        raise ValueError("Native scenario has no actual source-owned fight")
    if row["scenario"] is None:
        return None
    if row["id"] == _DESPAIR_MEETING:
        # This installed client hook is empty. Its movie callback has already
        # authorized the ordinary launch, so there is no actor payload to send.
        return None
    receipt = saved["payload"]
    identities = [member["id"] for member in receipt["members"]]
    slots = row["scenario"].get("actor_slots", 8)
    if len(identities) > slots or not set(identities) <= set(fight.actors):
        raise ValueError("Native scenario roster differs from its ordinary fight")
    if row["scenario"].get("begin_without_arguments") is True:
        return 13411, struct.pack(
            ">BiiB", 0, row["scenario"]["begin_event"], row["scenario"]["id"], 0
        )
    arguments = [
        receipt["group_key"][2],
        *identities,
        *([0] * (slots - len(identities))),
        fight.id,
        character["id"],
    ]
    return 13411, struct.pack(
        ">BiiB",
        0,
        row["scenario"]["begin_event"],
        row["scenario"]["id"],
        len(arguments),
    ) + b"".join(struct.pack(">q", identity) for identity in arguments)


def group_owners(db, groups, *, dialogue_groups=None, receipts=None):
    references = _references()
    candidates = [
        (group, member)
        for group in groups
        for member in group["members"]
        if member.get("ref") in references
        and type(member.get("id")) is int
        and member["id"] < 0
    ]
    if not candidates:
        return {}
    keys = [f"quest-source-actor:{-member['id']}" for _, member in candidates]
    rows = db.execute(
        "SELECT character_id,event_key,payload FROM character_achievement_events WHERE event_key=ANY(%s)",
        (keys,),
    ).fetchall()
    by_key = {row["event_key"]: row for row in rows}
    owners = {}
    for group, member in candidates:
        saved = by_key.get(f"quest-source-actor:{-member['id']}")
        if saved is None:
            continue
        receipt = saved["payload"]
        if (
            receipt.get("schema") != SCHEMA
            or receipt.get("owner") != saved["character_id"]
            or tuple(receipt.get("group_key", ())) != tuple(group["key"])
            or receipt.get("members") != list(group["members"])
        ):
            raise ValueError(
                "Quest-source owner receipt differs from its original group"
            )
        previous = owners.setdefault(tuple(group["key"]), saved["character_id"])
        if previous != saved["character_id"]:
            raise ValueError("Quest-source group has conflicting owners")
        if receipts is not None:
            receipts[tuple(group["key"])] = receipt
        if dialogue_groups is not None and _replacement_speaker(receipt) is not None:
            dialogue_groups.add(tuple(group["key"]))
    return owners


def is_source_owned_group(db, key, members):
    """Identify the frozen group without relying on its current positions."""
    from .ruel_story import trace_group_owners

    if tuple(key[:2]) == (1409, 0):
        from wakfu_server import misty_sanctuary_controller

        if misty_sanctuary_controller.is_source_group(db, key, members):
            return True
    if trace_group_owners(db, [dict(key=key, members=members)]):
        return True
    from wakfu_server.npc_actor_identity import MAXIMUM, MINIMUM

    if key[1] != 0 and key[0] != 516:
        return False
    keys = [
        f"quest-source-actor:{-member['id']}"
        for member in members
        if type(member.get("id")) is int and MINIMUM <= -member["id"] <= MAXIMUM
    ]
    if not keys:
        return False
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE event_key=ANY(%s) "
            "AND payload->>'schema'=%s AND payload->'group_key'=%s "
            "AND payload->'owner'=to_jsonb(character_id) LIMIT 1",
            (keys, SCHEMA, Jsonb(list(key))),
        ).fetchone()
        is not None
    )


def publication_candidates(groups):
    from .ruel_story import trace_candidate

    return any(
        candidate_monsters(group["members"])
        or trace_candidate(tuple(group["key"]), group["members"])
        for group in groups
    )


def publication_group_owners(db, groups, *, dialogue_groups=None, receipts=None):
    from .ruel_story import trace_group_owners

    return group_owners(
        db, groups, dialogue_groups=dialogue_groups, receipts=receipts
    ) | trace_group_owners(db, groups)


def visible_groups(db, groups, owner, *, receipts=None):
    # An available replacement remains retryable through its original
    # dialogue. Only the accepted reply publishes its hostile incarnation.
    dialogue_groups = set()
    owned = publication_group_owners(
        db, groups, dialogue_groups=dialogue_groups, receipts=receipts
    )
    return [
        group
        for group in groups
        if tuple(group["key"]) not in dialogue_groups
        and (tuple(group["key"]) not in owned or owned[tuple(group["key"])] == owner)
    ]


def candidate_monsters(monsters):
    return any(member.get("ref") in _references() for member in monsters)


def _all_members(row):
    for roster in row.get("waves", (row["roster"],)):
        yield from roster


@lru_cache(maxsize=1)
def _references():
    return frozenset(
        entry["reference"]
        for binding in _all_bindings()
        for entry in _all_members(binding)
    )


def admit(db, character, monsters, group_key):
    owners = group_owners(db, [dict(key=tuple(group_key), members=list(monsters))])
    owner = owners.get(tuple(group_key))
    if owner is None:
        return False
    if owner != character["id"]:
        raise ValueError("Quest-source encounter belongs to another character")
    return True


def despair_private_group(db, character, monsters, group_key):
    """Identify the already published owner-bound Despair groups."""
    if tuple(group_key[:2]) not in ((1350, 0), (1351, 0)):
        return False
    return solo_source_group(db, character, monsters, group_key)


def solo_source_group(db, character, monsters, group_key):
    """Freeze the personal party scope of reviewed solo source encounters."""
    scene = tuple(group_key[:2])
    if scene in ((1350, 0), (1351, 0)):
        bindings = _DESPAIR_ENCOUNTERS
    elif scene == (888, 0):
        bindings = (ASTRUB_RESERVE,)
    elif scene == (929, 0):
        bindings = (quest_source_waves.XEL_BINDING,)
    elif scene == (amakna_moogrr_contest.MAP, 0):
        bindings = (amakna_moogrr_contest.BINDING,)
    elif scene == (1309, 0):
        bindings = _VOID_PILLAR_DEFENSES
    elif scene == (1407, 0):
        bindings = (LABORATORY_HENCHMEN,)
    elif scene == (1448, 0):
        bindings = (MISTY_ASSAULT_NOX,)
    elif scene == (1417, 0):
        bindings = (TEMPLE_BULAK,)
    elif scene == (zwombbit_encounters.MAP, 0):
        bindings = zwombbit_encounters.BINDINGS
    elif scene == (ruel_red_makhar.MAP, 0):
        bindings = (ruel_red_makhar.BINDING,)
    elif scene == (local_pirate_crew.MAP, 0):
        bindings = (local_pirate_crew.BINDING,)
    elif scene == (local_fleaster.MAP, 0):
        bindings = (local_fleaster.BINDING,)
    elif scene == (kwismas_clothing.MAP, 0):
        bindings = (kwismas_clothing.BINDING,)
    elif scene == (neo_feca_outing.MAP, 0):
        bindings = (neo_feca_outing.BINDING,)
    elif scene == (madrague_sand_hunt.MAP, 0):
        bindings = madrague_sand_hunt.BY_BINDING
    elif scene == (1210, 0):
        bindings = ("red-eyes-4486-terminal-victory",)
    else:
        return False
    if not monsters:
        return False
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], f"quest-source-actor:{-monsters[0]['id']}"),
    ).fetchone()
    return bool(
        saved
        and saved["payload"].get("binding") in bindings
        and saved["payload"].get("owner") == character["id"]
        and saved["payload"].get("group_key") == list(group_key)
        and saved["payload"].get("members") == list(monsters)
    )


def requires_normal_victory(db, character_id, fight_id):
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character_id, f"quest-source-fight:{fight_id}"),
    ).fetchone()
    return bool(
        saved
        and saved["payload"].get("owner") == character_id
        and saved["payload"].get("fight_id") == fight_id
        and saved["payload"].get("binding")
        in (*_DESPAIR_ENCOUNTERS, *_VOID_PILLAR_DEFENSES)
    )


def bind_fight(db, store, character, fight_id, monsters, group_key, *, generation=None):
    """Called by the normal durable fight constructor, never a client callback."""
    group = dict(key=tuple(group_key), members=list(monsters))
    owners = group_owners(db, [group])
    if tuple(group_key) not in owners:
        return
    if owners[tuple(group_key)] != character["id"]:
        raise ValueError("Quest-source encounter belongs to another character")
    actor = monsters[0]
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], f"quest-source-actor:{-actor['id']}"),
    ).fetchone()
    payload = saved["payload"]
    row = next(item for item in _all_bindings() if item["id"] == payload["binding"])
    if row["id"] == PANDALUCIA_LIBRARY_ENCOUNTER:
        from .pandalucia_meka_encounter import owner_group

        if not owner_group(db, character, generation, monsters, tuple(group_key)):
            raise ValueError("Library combat requires its original owned Tower group")
    if _publication(db, row) is None:
        raise ValueError("Quest-source encounter is not published")
    eligibility = _eligible(db, store, character, row, repeat_lure=True)
    if eligibility is None:
        raise ValueError("Quest-source fight no longer has its active objective")
    if "waves" in row:
        quest_source_waves.check_group(row, payload, character)
        if payload.get("source_sha256") != _source_digest(row) or payload[
            "stage"
        ] != quest_source_waves.current(db, character["id"], row):
            raise ValueError("The quest battle is no longer the active wave")
    if row["id"] == kwismas_clothing.BINDING and payload.get(
        "kwismas_cycle"
    ) != kwismas_clothing.current_hunt_cycle(db, store, character, eligibility[0]):
        raise ValueError("The Kwismas group belongs to a previous hunt cycle")
    if row["id"] == "red-eyes-4486-terminal-victory":
        from . import red_eyes_passage

        passage = red_eyes_passage.current_passage(db, store, character)
        if (
            passage is None
            or passage.get("week") != payload.get("red_eyes_week")
            or payload.get("red_eyes_week")
            != red_eyes.current_week(int(store.now().timestamp() * 1000))
        ):
            raise ValueError("The Red Eyes group belongs to another weekly passage")
    if row["source"]["type"] == madrague_sand_hunt.SOURCE_TYPE and (
        payload.get("source_sha256") != _source_digest(row)
        or payload.get("madrague_quest") != row["quest_id"]
        or type(payload.get("madrague_cycle")) is not int
        or payload["madrague_cycle"]
        != madrague_sand_hunt.current_cycle(db, store, character, *eligibility)
    ):
        raise ValueError("The Bilbiza sand group lacks its current hunt cycle")
    if row["id"] == local_pirate_crew.BINDING and (
        not payload.get("pirate_acceptance")
        or payload["pirate_acceptance"]
        != local_pirate_crew.current_scope(db, character)
        or not local_pirate_crew.valid_formation(monsters)
    ):
        raise ValueError("The pirate challenge fight lacks its current acceptance")
    if row["source"]["type"] == zwombbit_encounters.SOURCE_TYPE:
        zwombbit_encounters.validate_retained_craft(db, character, row, payload)
    admission = None
    if row["id"] == kelba_mercenary_smuggler.BINDING:
        admission = kelba_mercenary_smuggler.admit_bridge(
            character, fight_id, row, payload, group_key, monsters
        )
    recorded = storage.record_event(
        db,
        character["id"],
        f"quest-source-fight:{fight_id}",
        dict(payload, fight_id=fight_id),
    )
    if admission is not None and not recorded:
        raise ValueError("Kelba bridge fight already admitted")
    return admission


def _settle_red_eyes(db, store, character, row, fight, payload, original):
    """Finish this owner's native 4486 objective under its exact week receipt."""
    from . import mission_dependencies, red_eyes_passage

    passage = red_eyes_passage.current_passage(db, store, character)
    now_ms = int(store.now().timestamp() * 1000)
    week = red_eyes.current_week(now_ms)
    if (
        passage is None
        or passage.get("week") != week
        or payload.get("red_eyes_week") != week
    ):
        return []
    qualified = _eligible(db, store, character, row)
    if qualified is None:
        return []
    before, definition = qualified
    planned = mission_progress.advance_objective(
        before,
        definition,
        red_eyes.VICTORY,
        character=character,
        store=store,
        now_ms=now_ms,
    )
    after, intents, objectives, completed = planned
    if red_eyes.QUEST in completed:
        cycle = db.execute(
            "SELECT cycle_index FROM character_recurring_mission_cycles "
            "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s "
            "AND completed_at_ms IS NULL",
            (character["id"], red_eyes.QUEST, week),
        ).fetchone()
        if cycle is None:
            return []
    event_key = f"quest-source-victory:{row['id']}:{week}"
    if not storage.record_event(
        db,
        character["id"],
        event_key,
        dict(
            schema=SCHEMA,
            kind=(
                ADMINISTRATIVE_VICTORY
                if winning_team_operator_victory(fight)
                else GENUINE_VICTORY
            ),
            fight_id=fight.id,
            group_key=payload["group_key"],
            source_object=row["source"]["id"],
            weekly_cycle=week,
            original_actor_ids=sorted(original),
            owner=character["id"],
        ),
    ):
        raise ValueError(
            "Red Eyes weekly victory receipt conflicts with missing progress"
        )
    result = mission_dependencies.settle(
        db,
        store,
        character,
        before,
        planned,
        {definition["d"]: definition},
        (),
        now_ms=now_ms,
        reward_cycles={red_eyes.QUEST: week},
    )
    return result["packets"]


def winning_team_operator_victory(fight):
    from wakfu_server.combat_test_commands import winning_team_administrative_victory

    return winning_team_administrative_victory(fight)


def settle(db, store, character, fight, original_monsters):
    """Complete only the actual source owner's fully defeated original roster."""
    if not candidate_monsters(original_monsters):
        return []
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], f"quest-source-fight:{fight.id}"),
    ).fetchone()
    if saved is None:
        return []
    payload = saved["payload"]
    row = next(item for item in _all_bindings() if item["id"] == payload["binding"])
    if (
        payload.get("schema") != SCHEMA
        or payload.get("owner") != character["id"]
        or payload.get("source_sha256") != _source_digest(row)
        or payload.get("members") != list(original_monsters)
        or payload.get("fight_id") != fight.id
    ):
        raise ValueError("Quest-source settlement lost its original encounter")
    if fight.phase != "finished" or type(fight.winner) is not int:
        raise ValueError("Quest-source fight is not genuinely finished")
    owner = fight.actors.get(character["id"])
    roster = row["roster"]
    if "waves" in row:
        if (
            owner is None
            or not owner.controlled
            or owner.owner_id != character["account_id"]
            or payload.get("stage")
            != quest_source_waves.current(db, character["id"], row)
        ):
            return []
        quest_source_waves.check_group(row, payload, character)
        if owner.team != fight.winner:
            return quest_source_waves.reset_loss(db, character, row, payload, owner)
        if getattr(owner, "pve_withdrawn", False):
            return []
        roster = quest_source_waves.roster(row, payload["stage"])
    if owner is None or not owner.controlled or owner.team != fight.winner:
        return []
    original = {member["id"] for member in original_monsters}
    deaths = {
        event.get("actor_id") for event in fight.events if event.get("kind") == "death"
    }
    from wakfu_server.combat_test_commands import winning_team_administrative_victory

    operator_victory = (
        owner.owner_id == character["account_id"]
        and not getattr(owner, "pve_withdrawn", False)
        and winning_team_administrative_victory(fight)
    )
    if row["id"] == PANDALUCIA_LIBRARY_ENCOUNTER:
        if owner.owner_id != character["account_id"]:
            return []
        if getattr(owner, "pve_withdrawn", False):
            return []
        if (
            payload["group_key"][:2] != [516, character["instance_id"]]
            or character["map_id"] != 516
            or character["instance_id"] <= 0
        ):
            raise ValueError("Library victory belongs to a different Tower visit")
    if row["id"] in (
        ASTRUB_RESERVE,
        PANDALUCIA_PLANTALA_LURE,
        pandalucia_ghost_ambush.BINDING,
        sadida_sylargh_encounter.BINDING,
        *srambad_eminence_encounter.BINDINGS,
        amakna_moogrr_contest.BINDING,
        amakna_sample_encounter.BINDING,
        eliocalypse_pact.BINDING,
        resonance_defense.BINDING,
        *_DESPAIR_ENCOUNTERS,
        *_VOID_PILLAR_DEFENSES,
    ) and (
        owner.owner_id != character["account_id"]
        or getattr(owner, "pve_withdrawn", False)
    ):
        return []
    if row["id"] == ASTRUB_RESERVE and (
        payload["group_key"][:2] != [888, 0]
        or (character["map_id"], character["instance_id"]) != (888, 0)
        or sum(actor.controlled for actor in fight.actors.values()) != 1
    ):
        raise ValueError("Reserve equipment requires its original owner and scene")
    if row["id"] in _VOID_PILLAR_DEFENSES and (
        payload["group_key"][:2] != [1309, 0]
        or character["map_id"] != 1309
        or character["instance_id"] != 0
        or len([actor for actor in fight.actors.values() if actor.controlled]) != 1
    ):
        raise ValueError(
            "Void Spiral protection requires its original single owner and public scene"
        )
    if row["id"] == MISTY_ASSAULT_NOX:
        if owner.owner_id != character["account_id"] or getattr(
            owner, "pve_withdrawn", False
        ):
            return []
        if (
            payload["group_key"][:2] != [1448, 0]
            or character["map_id"] != 1448
            or character["instance_id"] != 0
            or len([actor for actor in fight.actors.values() if actor.controlled]) != 1
        ):
            raise ValueError("Nox victory requires the original owner and arena")
    if row["id"] == LABORATORY_HENCHMEN:
        if owner.owner_id != character["account_id"] or getattr(
            owner, "pve_withdrawn", False
        ):
            return []
        if (
            payload["group_key"][:2] != [1407, 0]
            or character["map_id"] != 1407
            or character["instance_id"] != 0
            or len([actor for actor in fight.actors.values() if actor.controlled]) != 1
        ):
            raise ValueError("Laboratory victory requires the original owner and scene")
    if row["id"] == "red-eyes-4486-terminal-victory":
        if owner.owner_id != character["account_id"] or getattr(
            owner, "pve_withdrawn", False
        ):
            return []
        if (
            payload["group_key"][:2] != [1210, 0]
            or (character["map_id"], character["instance_id"]) != (1210, 0)
            or len([actor for actor in fight.actors.values() if actor.controlled]) != 1
        ):
            raise ValueError("Red Eyes victory requires its original selected owner")
    if row["id"] == ruel_red_makhar.BINDING:
        if owner.owner_id != character["account_id"] or getattr(
            owner, "pve_withdrawn", False
        ):
            return []
        if (
            payload["group_key"][:2] != [ruel_red_makhar.MAP, 0]
            or (character["map_id"], character["instance_id"])
            != (ruel_red_makhar.MAP, 0)
            or sum(actor.controlled for actor in fight.actors.values()) != 1
        ):
            raise ValueError(
                "Local Red Makhar victory requires its individual owner and field"
            )
    if row["id"] == local_pirate_crew.BINDING:
        if owner.owner_id != character["account_id"] or getattr(
            owner, "pve_withdrawn", False
        ):
            return []
        if (
            payload["group_key"][:2] != [local_pirate_crew.MAP, 0]
            or (character["map_id"], character["instance_id"])
            != (local_pirate_crew.MAP, 0)
            or sum(actor.controlled for actor in fight.actors.values()) != 1
            or not local_pirate_crew.valid_formation(original_monsters)
        ):
            raise ValueError(
                "The pirate challenge victory requires its individual dock owner"
            )
    if row["source"]["type"] == zwombbit_encounters.SOURCE_TYPE:
        if owner.owner_id != character["account_id"] or getattr(
            owner, "pve_withdrawn", False
        ):
            return []
        if (
            payload["group_key"][:2] != [zwombbit_encounters.MAP, 0]
            or (character["map_id"], character["instance_id"])
            != (zwombbit_encounters.MAP, 0)
            or len([actor for actor in fight.actors.values() if actor.controlled]) != 1
        ):
            raise ValueError("Laboratory victory requires the original owner and scene")
    if row["id"] == TEMPLE_BULAK:
        if owner.owner_id != character["account_id"] or getattr(
            owner, "pve_withdrawn", False
        ):
            return []
        if (
            payload["group_key"][:2] != [1417, 0]
            or character["map_id"] != 1417
            or character["instance_id"] != 0
            or len([actor for actor in fight.actors.values() if actor.controlled]) != 1
        ):
            raise ValueError("Bulak victory requires the original owner and temple.")
    if row["id"] == eliocalypse_pact.BINDING and (
        payload["group_key"][:2] != [eliocalypse_pact.MAP, 0]
        or character["map_id"] != eliocalypse_pact.MAP
        or character["instance_id"]
        or not eliocalypse_pact.active(db, character, payload["source_sha256"])
    ):
        raise ValueError("Eliocalypse victory lost its active owned pledge")
    if row["id"] == pandalucia_ghost_ambush.BINDING and (
        payload["group_key"][:2] != [pandalucia_ghost_ambush.MAP, 0]
        or character["map_id"] != pandalucia_ghost_ambush.MAP
        or character["instance_id"] != 0
    ):
        raise ValueError("Ghost victory belongs to a different scene")
    if row["id"] == amakna_moogrr_contest.BINDING and (
        payload["group_key"][:2] != [amakna_moogrr_contest.MAP, 0]
        or (character["map_id"], character["instance_id"])
        != (amakna_moogrr_contest.MAP, 0)
    ):
        raise ValueError("Moogrr contest victory belongs to a different scene")
    if row["id"] == sadida_sylargh_encounter.BINDING and (
        payload["group_key"][:2] != [sadida_sylargh_encounter.MAP, 0]
        or character["map_id"] != sadida_sylargh_encounter.MAP
        or character["instance_id"] != 0
    ):
        raise ValueError("Sylargh victory belongs to a different scene")
    if row["id"] in srambad_eminence_encounter.BINDINGS and (
        payload["group_key"][:2] != [srambad_eminence_encounter.MAP, 0]
        or character["map_id"] != srambad_eminence_encounter.MAP
        or character["instance_id"] != 0
    ):
        raise ValueError("Éminence rescue victory belongs to a different scene")
    if (not original <= deaths and not operator_victory) or any(
        identity not in fight.actors
        or fight.actors[identity].controlled
        or fight.actors[identity].team == fight.winner
        or fight.actors[identity].hp != 0
        for identity in original
    ):
        raise ValueError("Quest-source victory lacks its real original enemy deaths")
    if Counter(member["ref"] for member in original_monsters) != Counter(
        {member["reference"]: member["count"] for member in roster}
    ):
        raise ValueError(
            "Quest-source victory differs from its reviewed native formation"
        )
    group = db.execute(
        "SELECT members,status FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s",
        tuple(payload["group_key"]),
    ).fetchone()
    participant = db.execute(
        "SELECT p.team,f.status FROM combat_fight_participants p JOIN combat_fights f ON f.id=p.fight_id WHERE p.fight_id=%s AND p.character_id=%s AND p.account_id=%s",
        (fight.id, character["id"], character["account_id"]),
    ).fetchone()
    if (
        group is None
        or group["status"] != "defeated"
        or group["members"] != payload["members"]
        or participant is None
        or participant["status"] != "finished"
        or participant["team"] != fight.winner
    ):
        raise ValueError("Quest-source victory has no normal durable settlement")
    if "waves" in row:
        if _eligible(db, store, character, row) is None:
            return []
        packets = quest_source_waves.record(db, character["id"], row, payload, won=True)
        if packets:
            return packets
    if row["id"] == "red-eyes-4486-terminal-victory":
        return _settle_red_eyes(db, store, character, row, fight, payload, original)
    if row["id"] == resonance_defense.BINDING:
        if (
            character["map_id"] != resonance_defense.MAP
            or character["instance_id"]
            or payload["group_key"][:2] != [resonance_defense.MAP, 0]
        ):
            raise ValueError("Brakmar defense victory belongs to a different scene")
        return resonance_defense.mark_victory(db, character, fight, payload, original)
    if row["id"] == PANDALUCIA_PLANTALA_LURE:
        from .pandalucia_plantala_encounter import settle_objectives

        return settle_objectives(db, store, character, row, fight, original, payload)
    if row["source"]["type"] == zwombbit_encounters.SOURCE_TYPE:
        return zwombbit_encounters.settle(
            db,
            store,
            character,
            row,
            fight,
            payload,
            original,
            operator_victory=operator_victory,
        )
    if row["id"] == local_pirate_crew.BINDING:
        return local_pirate_crew.complete(
            db,
            store,
            character,
            row,
            fight,
            payload,
            original,
            operator=operator_victory,
        )
    if row["source"]["type"] == madrague_sand_hunt.SOURCE_TYPE or row["id"] in (
        local_fleaster.BINDING,
        kwismas_clothing.BINDING,
        neo_feca_outing.BINDING,
    ):
        # These outings rely on the original breed counter or ordinary drops.
        return []
    proven_source = {"source_object": row["source"]["id"]}
    if row["source"]["type"] == REGIONAL_HUNT:
        proven_source = {"regional_hunt": row["regional_hunt"]}
    elif row["source"]["type"] == pandalucia_ghost_ambush.SOURCE_TYPE:
        proven_source = {"source_dialogue": row["source"]}
    elif row["id"] == ruel_red_makhar.BINDING:
        proven_source = {
            "local_field_source": row["source"],
            "source_sha256": payload["source_sha256"],
        }
    packets = _advance(
        db,
        store,
        character,
        row,
        event_key=f"quest-source-victory:{row['id']}",
        evidence=dict(
            schema=SCHEMA,
            kind=ADMINISTRATIVE_VICTORY if operator_victory else GENUINE_VICTORY,
            fight_id=fight.id,
            group_key=payload["group_key"],
            **proven_source,
            original_actor_ids=sorted(original),
            owner=character["id"],
        ),
    )
    if packets and row["id"] == amakna_sample_encounter.BINDING:
        packets.extend(amakna_sample_encounter.award_sample(db, store, character))
    if not packets or row["scenario"] is None:
        return packets
    if row["id"] == _DESPAIR_MEETING:
        return [(13411, struct.pack(">BiiB", 0, 21654, 2489, 0)), *packets]
    terminal = (
        13411,
        struct.pack(
            ">BiiBq",
            0,
            row["scenario"]["win_event"],
            row["scenario"]["id"],
            1,
            payload["group_key"][2],
        ),
    )
    return [terminal, *packets]
