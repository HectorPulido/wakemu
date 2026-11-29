"""Player guidance for committed Misty Isle mission events."""

from wakfu_server.ecology_feedback import information


OBJECTIVES = {
    (
        "transport_entered",
        35000,
        1401,
        11030,
    ): "Expedition orders: Follow the headquarters marker from the landing to the expedition supply desk.",
    (
        "transport_entered",
        4699,
        1423,
        11244,
    ): "Expedition orders: Use the Read emote (/read) here to open the supply instructions.",
    (
        "emote_performed",
        20006,
        1423,
        11245,
    ): "Lebbocq: Use !supplies near the entrance to see the materials we need.",
    (
        "transport_entered",
        4726,
        1436,
        11296,
    ): "Cavern crew: Come to the work area at (0, -9) and use !supplies contact before examining the eggs.",
    (
        "transport_entered",
        4727,
        1427,
        11288,
    ): "Call for help at (294, 232) with !supplies desolation help, then find the escape mechanism.",
}

ACTIVATIONS = {
    (
        "transport_entered",
        4679,
        1417,
        5474,
    ): "Inspect the four clues in the inner temple. Use !relics near the clues for the local report and relic actions.",
    (
        "quest_completed",
        5336,
        1423,
        5337,
    ): "Milo: Meet me at headquarters and use !assault begin when you are ready to leave for the theater.",
    (
        "quest_completed",
        5337,
        1423,
        5553,
    ): "Expedition orders: Start the Ebony survey at the headquarters desk (20, 6) with !supplies ebony survey.",
}


def packets(event, character, before, outcome):
    """Append hints to the original selected-owner settlement packet list."""
    source = event["kind"], event.get("reference"), character["map_id"]
    if character["map_id"] not in {1401, 1417, 1423, 1427, 1436}:
        return []
    activation_sources = {source} | {
        ("quest_completed", quest, character["map_id"])
        for quest in outcome["completed"]
    }
    objective_ids = set(outcome["new_objectives"]) - set(before["objectives"])
    started_ids = set(outcome["state"]["running"]) - set(before["running"])
    objective_messages = [
        message
        for (*scope, objective), message in OBJECTIVES.items()
        if tuple(scope) == source and objective in objective_ids
    ]
    start_messages = [
        message
        for (*scope, quest), message in ACTIVATIONS.items()
        if tuple(scope) in activation_sources and quest in started_ids
    ]
    return [information(message) for message in (*objective_messages, *start_messages)]
