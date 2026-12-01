"""Optional source-qualified native victories on an original story roster.

The ordinary victory reducer owns membership, roster and result validation.
Profiles may require defeat of an original roster member or a lethal effect
from a declared area constructor whose identity survives normal area retirement.
"""


def policy(selected):
    rules = selected.get("victory_qualification", [])
    if not isinstance(rules, list):
        raise ValueError("Story victory qualification must be a finite list")
    seen = set()
    for rule in rules:
        common = {"room_order", "original_monster_reference", "evidence"}
        kind = rule.get("kind") if isinstance(rule, dict) else None
        exact = (
            common | {"kind"}
            if kind in ("native_death", "controlled_flex")
            else common | {"native_effect_reference", "native_area_reference"}
        )
        if (
            not isinstance(rule, dict)
            or set(rule) != exact
            or any(
                type(rule[key]) is not int or rule[key] <= 0
                for key in exact - {"evidence", "kind"}
            )
            or rule["room_order"] in seen
            or not isinstance(rule["evidence"], str)
            or not rule["evidence"].strip()
            or not any(
                step["kind"] == "room_victory"
                and step["reference"] == rule["room_order"]
                for step in selected["steps"]
            )
            or kind == "controlled_flex"
            and (
                selected.get("id") != "ereboria-5057-flex-lab-1383"
                or selected.get("map_id") != 1383
                or rule["room_order"] not in (1, 2, 3)
                or rule["original_monster_reference"] != 5397
            )
        ):
            raise ValueError("Malformed native story victory qualification")
        seen.add(rule["room_order"])
    return rules


def qualified(selected, fight, character_id, original_monsters, room_order):
    rule = next(
        (row for row in policy(selected) if row["room_order"] == room_order), None
    )
    if rule is None:
        return True
    targets = {
        row["id"]
        for row in original_monsters
        if row["ref"] == rule["original_monster_reference"]
    }
    owner = fight.actors.get(character_id)
    if (
        not targets
        or owner is None
        or owner.hp <= 0
        or fight.phase != "finished"
        or fight.winner != owner.team
    ):
        return False
    events = tuple(fight.events)
    if rule.get("kind") == "controlled_flex":
        from wakfu_server.combat_flex_possession import qualified_victory

        return qualified_victory(fight, character_id, room_order, original_monsters)
    if rule.get("kind") == "native_death":
        from wakfu_server.combat_test_commands import (
            winning_team_administrative_victory,
        )

        if any(event.get("kind") == "administrative_outcome" for event in events):
            defeated = winning_team_administrative_victory(fight)
        else:
            deaths = {
                event.get("actor_id")
                for event in events
                if event.get("kind") == "death"
            }
            defeated = targets <= deaths
        return defeated and all(
            (actor := fight.actors.get(identity)) is not None
            and actor.hp <= 0
            and actor.team != owner.team
            for identity in targets
        )
    sources = {
        row["uid"]
        for row in getattr(fight, "native_environment_glyph_constructors", ())
        if row.get("reference") == rule["native_area_reference"]
        and row.get("neutral_faw_constructor") is not None
    }
    for target_id in targets:
        target = fight.actors.get(target_id)
        if target is None or target.hp > 0 or target.team == owner.team:
            return False
        if not any(
            event.get("kind") == "kill_hp_minimum_update"
            and event.get("effect_class") == 28
            and event.get("generic_effect") == rule["native_effect_reference"]
            and event.get("source_id") in sources
            and event.get("target_id") == target_id
            and type(event.get("hp_before")) is int
            and event["hp_before"] > 0
            and event.get("hp") == 0
            and any(
                later.get("kind") == "death" and later.get("actor_id") == target_id
                for later in events[index + 1 :]
            )
            for index, event in enumerate(events)
        ):
            return False
    return True
