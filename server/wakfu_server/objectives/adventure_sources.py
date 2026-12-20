"""Player-facing hints derived from the active dungeon rosters and published goals."""


def annotate_cards(sections, definitions, dungeons):
    """Decorate unfinished objectives without changing their assignment or progress."""
    rules = {row["key"]: row["definition"] for row in definitions}
    sources = []
    for dungeon in sorted(dungeons, key=lambda row: row["level"] or float("inf")):
        key = f"content-v1.dungeon.{dungeon['dungeon_id']}"
        rule = rules.get(key)
        if not rule or not rule["enabled"]:
            continue
        sources.append((key, frozenset(dungeon["breeds"])))

    for section in ("board", "daily", "weekly", "first_steps"):
        for card in sections.get(section, ()):
            if card["state"] not in ("available", "in_progress"):
                continue
            remaining = {
                goal["key"]
                for goal in card["objectives"]
                if goal["current"] < goal["target"]
            }
            destinations = {}
            for goal in rules[card["key"]]["objectives"]:
                if goal["key"] not in remaining:
                    continue
                filters = goal.get("filters", {})
                if goal["event"] == "original_monster_killed" and filters.keys() == {
                    "references"
                }:
                    for key, breeds in sources:
                        if not breeds.isdisjoint(filters["references"]):
                            destinations[key] = rules[key]["title"].removeprefix(
                                "Dungeon: "
                            )
                            break
                elif (
                    goal["event"] == "monster_seed_planted"
                    and filters.get("family_id") == 68
                    and filters.get("seed_reference") == 7361
                ):
                    # Gobball family harvest actions grant seed 7361 before combat.
                    card["source_hint"] = (
                        "Harvest seeds from a live Gobball before fighting it."
                    )
            if destinations:
                label = "Dungeon" if len(destinations) == 1 else "Dungeons"
                card["source_hint"] = label + " · " + ", ".join(destinations.values())
                if len(destinations) == 1:
                    card["source_achievement_key"] = next(iter(destinations))
