"""Evidence for the level 156 Amakna and Sufokia mercenary contracts."""

# Reviewed timed actions from scenario 2345. The reviewed signatures bind
# source payload, three-second action, eligibility and reconstructed roster.
MINE_SECTORS = {
    "amakna-mine-30881": "083e139c98894a9531800b815308ea812225dc28c05b8ac0b5e23e3a63eb6d29",
    "amakna-mine-30882": "a13f27168e4bb641661abf24f5dfbf05c4532806df84f59b45ddb43d699a09ca",
    "amakna-mine-30883": "11c38fa833301e958d8449e66bb8d1802039269e4c308aa5946de60df4251936",
}


def seated(db, store, character, object_id):
    """Scenario 2345 event 19890 on a newly claimed seat at the break table."""
    from . import mission_toolkit, storage

    if (character["map_id"], character["instance_id"]) != (
        1207,
        0,
    ) or object_id not in (29267, 29268, 29269):
        return []
    state = storage.load_locked(db, character["id"])
    if (
        4266 not in state["running"]
        or 8826 not in state["objectives"]
        or 8827 in state["objectives"]
    ):
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"mine-stool:{object_id}:4266",
        kind="generic_action_completed",
        reference=object_id,
    )


# Native text keys 64.9258 through 64.9261 distinguish helping each NPC.
# The hidden record 4296 has four False gates. Keep it untouched and read the
# two accepted 4509 decisions exclusively while offering the report to 4746.
_CHOICES = {
    9256: (
        2016,
        1067,
        4569,
        {11180: 9260, 11181: 9261},
        "77b529586ab29cc022779e186b15b96a559116811bbcc872d59dff11e8b896e3",
    ),
    9257: (
        2018,
        1066,
        4583,
        {11305: 9258, 11306: 9259},
        "12aff5a677d9103702a8aa4e92fd1eb311a78bbc7c37d4ec962f2beecd8f71fa",
    ),
}
_DEFINITION = "ee284a4e2481f2e2cbd533652d2e5e43b6e95d78371cf399bd6d8f026aeca927"


def decisions(rows, character):
    chosen = set()
    for row in rows:
        fact = row["payload"]
        step = fact.get("objective_id")
        if step not in _CHOICES:
            return frozenset()
        ref, action, node, choices, placement = _CHOICES[step]
        flag = choices.get(fact.get("choice_id"))
        if (
            row["event_key"] != f"native-quest-conversation:4509:{step}"
            or fact.get("kind") != "qualified_native_quest_conversation_v1"
            or fact.get("character_id") != character["id"]
            or fact.get("account_id") != character["account_id"]
            or fact.get("quest_id") != 4509
            or fact.get("reference_id") != ref
            or fact.get("action_id") != action
            or fact.get("node_id") != node
            or fact.get("placement_sha256") != placement
            or fact.get("native_definition_sha256") != _DEFINITION
            or flag is None
        ):
            return frozenset()
        chosen.add(flag)
    return frozenset(chosen) if len(rows) == len(chosen) == 2 else frozenset()


_REPORTS = {
    frozenset((9259, 9261)): (11315, 4584),
    frozenset((9258, 9261)): (11316, 4585),
    frozenset((9259, 9260)): (11317, 4587),
    frozenset((9258, 9260)): (11318, 4589),
}


def report_root(db, character, item):
    """Select the original response only after two committed dungeon choices."""
    from . import conversation_supplies, storage

    if (character["map_id"], character["instance_id"]) != (
        1135,
        0,
    ) or conversation_supplies.quantity(character, 26583) < 1:
        return None
    state = storage.load_locked(db, character["id"])
    if (
        4285 not in state["running"]
        or 4509 not in state["completed"]
        or not {9184, 9255, 9256, 9257} <= set(state["objectives"])
        or 9262 in state["objectives"]
    ):
        return None
    rows = db.execute(
        "SELECT event_key,payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key IN "
        "('native-quest-conversation:4509:9256','native-quest-conversation:4509:9257')",
        (character["id"],),
    ).fetchall()
    report = _REPORTS.get(decisions(rows, character))
    if report is None or [4207, *report] not in item["graph"]:
        return None
    # The client hides the four original reply buttons without hidden flags.
    # Retain the mandatory final player confirmation and item debit at 4591.
    return report[1]
