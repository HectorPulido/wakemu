"""Native earning/admission criterion, including the client's mercenary loader.

aZx.a(aJM, Multimap) adds effective level, optional licence possession and
every lower rank in the same category to cjI for cjW definitions. aHe remains
visibility only. The small reviewed index includes all 95 native contracts,
including unpublished/invisible ones; runtime never scans a combat catalogue.
"""

from functools import lru_cache
import json
from pathlib import Path

_BILBYZA_INTRO_DEFINITION = (
    "992d3ce467619b36356eae136b4fa2d54a2b21630868d6c7725bd6215681fb8e"
)
_OHWYMI_INTRO_DEFINITION = (
    "a6fc82cf1b777af76d0f80b6b683a544fb78d1d21c9295887e38dac3dee3f4fc"
)
_BRAKMAR_PLATFORM_DEFINITION = (
    "a6953cb814494c8a037b7b1335deed537e279fd6ddcddd47430dd33d706d4795"
)
_BRAKMAR_PLATFORM_PREREQUISITES = (
    "IsAchievementObjectiveComplete(6065) && IsAchievementObjectiveComplete(6066)"
)
_SUFOKIA_TUNNEL_DEFINITION = (
    "4ef24fcdfc5f9bb877cdeaffae7699cefcfb45e37a9e58081f81906d7a84bdaa"
)
_MISTY_ISLE_CANYON_DEFINITION = (
    "0172a8cc0a9d753580740939bef08c34f9cbadafa59010f4c518dc5f9c7072aa"
)
_WABBIT_LEGACY_DEFINITION = (
    "eb2dda964b29de513f86b7a3430d05f11798a227422d0175b0445631db9ffcdc"
)


def achievement_queries(state, definition, character):
    """Scope the original village survey to the exact archived royal quest."""
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    queries = queries_from_state(state)
    if definition["d"] == 1409:
        from wakfu_server import wabbit_royal_survey
        from .conversation import _digest

        if (
            wabbit_royal_survey.attested(character)
            and _digest(definition) == _WABBIT_LEGACY_DEFINITION
        ):
            native_complete = queries["IsAchievementComplete"]
            queries["IsAchievementComplete"] = (
                lambda quest_id: quest_id == 1408 or native_complete(quest_id)
            )
    return queries


def reviewed_hidden_mentor_definition(definition):
    """Recognize only the exact hidden native mentor objectives we publish."""
    if not isinstance(definition, dict) or definition.get("d") not in (2964, 2965):
        return False
    identity = definition["d"]
    return (
        definition.get("native_class") == "aJM"
        and definition.get("aqb") is True
        and definition.get("cjI") == "not IsNewPlayer()"
        and definition.get("cjJ")
        == [
            {
                "d": 6201 if identity == 2964 else 6202,
                "ckb": True,
                "ckc": "",
                "ckd": [],
                "cke": "",
                "ckf": [],
                "native_class": "aJN",
            }
        ]
    )


def objective_criteria(definition, objective):
    """Keep native objective gates with reviewed circular conditions repaired."""
    start, completion = objective["ckc"], objective["cke"]
    identity = (definition.get("d"), objective.get("d"))
    if identity == (4280, 8909):
        from .mission_branches import dependency_gate

        return dependency_gate(definition, objective), completion
    if identity == (4722, 9824):
        from .conversation import _digest

        if (
            _digest(definition)
            != "6f059a9204b319495b2d53abdcd91a92a6dde551f1e388b391dc37f49a008fc7"
            or start
            or completion
        ):
            raise ValueError("Unqualified Sadida Kingdom arrival objective")
        return start, "GetRealLevel() >= 81"
    if identity not in ((2927, 6067), (2930, 6313), (5344, 11311)):
        return start, completion
    from .conversation import _digest

    if identity == (5344, 11311):
        if (
            _digest(definition) != _MISTY_ISLE_CANYON_DEFINITION
            or start != "IsAchievementObjectiveComplete(11311)"
            or completion
        ):
            raise ValueError("Unqualified Misty Isle Canyon source examination")
        return "IsAchievementObjectiveComplete(11310)", ""

    if identity == (2930, 6313):
        if (
            _digest(definition) != _SUFOKIA_TUNNEL_DEFINITION
            or start != "IsAchievementObjectiveComplete(6106)"
            or completion != "IsAchievementObjectiveComplete(6313)"
        ):
            raise ValueError("Unqualified Sufokia tunnel objective")
        return start, ""

    if (
        _digest(definition) != _BRAKMAR_PLATFORM_DEFINITION
        or start
        != "IsAchievementObjectiveComplete(6197) && !IsAchievementObjectiveComplete(6064)"
        or completion
        != f"{_BRAKMAR_PLATFORM_PREREQUISITES} && IsAchievementObjectiveComplete(6067)"
    ):
        raise ValueError("Unqualified Brakmar platform C objective")
    # The qualified platform interaction supplies 6067 itself. Requiring that
    # fact before inserting it would prevent the genuine interaction from settling.
    return start, _BRAKMAR_PLATFORM_PREREQUISITES


@lru_cache(maxsize=1)
def _index():
    document = json.loads(
        Path(__file__).with_name("native_mercenary_ranks.json").read_text()
    )
    if (
        document.get("schema_version") != 1
        or document.get("policy") != "native_aZx_mercenary_eligibility_v1"
    ):
        raise ValueError("Unqualified native mercenary rank source")
    result = {}
    for row in document["definitions"]:
        if (
            set(row) != {"d", "cjG", "cjY", "cjP", "cjX", "cjI"}
            or any(
                type(row[k]) is not int or row[k] < 0
                for k in ("d", "cjG", "cjY", "cjP", "cjX")
            )
            or not row["d"]
            or not row["cjG"]
            or not row["cjY"]
            or not row["cjP"]
            or type(row["cjI"]) is not str
            or row["d"] in result
        ):
            raise ValueError("Invalid native mercenary rank source")
        result[row["d"]] = row
    return result


def criterion(definition, *, running_objective=None):
    """Return the effective criterion without rewriting the native definition.

    An unknown or changed mercenary definition fails closed until its complete
    rank index is reviewed. GetLevel requires the evaluator's explicit owned
    effective-level context. The pinned Bilbyza introduction has a local
    admission rule that keeps its two travel variants exclusive.
    """
    raw = definition["cjI"]
    if type(raw) is not str:
        raise ValueError("Invalid native quest availability")
    flag = definition.get("cjW", False)
    if type(flag) is not bool:
        raise ValueError("Invalid native mercenary flag")
    if definition.get("d") == 1512:
        from .conversation import _digest

        if _digest(definition) != _BILBYZA_INTRO_DEFINITION:
            raise ValueError("Unqualified Bilbyza introduction definition")
        # The two installed travel offers require each other to be active.
        # Locally 1512 is the new offer and 1510 remains valid history.
        availability = raw.rstrip().removesuffix(" && IsAchievementActive(1510)")
        if running_objective == 2830:
            # Arrival on 458 starts 1260 independently. It blocks a new offer,
            # but an accepted voyage can still earn its real boat departure.
            availability = availability.removesuffix(
                " and not IsAchievementRunning(1260)"
            )
        return (
            availability
            + " && not IsAchievementComplete(1510) && not IsAchievementActive(1510)"
        )
    if definition.get("d") == 1845:
        from .conversation import _digest

        if _digest(definition) != _OHWYMI_INTRO_DEFINITION:
            raise ValueError("Unqualified native Ohwymi introduction definition")
        # Keep owners who already earned the legacy voyage or village opening
        # on their existing continuation even after the old offer stops running.
        return (
            raw
            + " and not IsAchievementComplete(1743) and not IsAchievementComplete(1744)"
        )
    index = _index()
    if not flag:
        if definition.get("d") in index:
            raise ValueError("Missing native mercenary eligibility flag")
        return raw
    row = index.get(definition.get("d"))
    if row is None or any(
        type(definition.get(key)) is not type(value) or definition.get(key) != value
        for key, value in row.items()
    ):
        raise ValueError("Unqualified native mercenary eligibility")
    parts = [f"GetLevel() >= {row['cjP']}"]
    if row["cjX"] > 0:
        parts.append(f"GetItemQuantity({row['cjX']}) > 0")
    parts.extend(
        f"IsAchievementComplete({identity})"
        for identity, other in sorted(index.items())
        if other["cjG"] == row["cjG"] and other["cjY"] < row["cjY"]
    )
    generated = "(" + " && ".join(parts) + ")"
    return generated if not raw else generated + " && (" + raw + ")"
