"""Public Api Tree harvest for the Golden Api contract on Sufokia."""

from . import mission_toolkit, storage

GOLDEN_API = 26270


def selected(db, character, resource, rule, token):
    """Evaluate native table 2018 entry 8011 in the leased harvest transaction."""
    if (
        (character["map_id"], character["instance_id"]) != (1135, 0)
        or (resource["map_id"], resource["instance_id"]) != (1135, 0)
        or (resource["resource_reference"], resource["stage"]) != (6, 5)
        or (rule["action_id"], rule["item_reference"]) != (1645, 1734)
        or GOLDEN_API not in rule["product_references"]
    ):
        return False
    state = storage.load_locked(db, character["id"])
    if (
        4230 not in state["running"]
        or 8732 not in state["objectives"]
        or 8733 in state["objectives"]
    ):
        return False
    event = dict(kind="resource_harvest", reference=GOLDEN_API, quantity=1)
    if not any(
        profile["id"] == "sufokia-golden-api-4230"
        and any(
            (row["quest_id"], row["objective_id"]) == (4230, 8733)
            for row in profile["bindings"]
        )
        for profile, _ in mission_toolkit._event_profiles(db, event, character, ())
    ):
        return False
    from wakfu_server.quest_resource_slots import private_harvest_draw

    # Type 1 chooses one weighted entry. Exactly one ordinary Api row
    # (3836 or 140, weight 0.50) applies alongside 8011 (weight 0.05).
    # The remaining two entries require a Neo server.
    draw = private_harvest_draw(
        db, character["account_id"], rule["action_id"], resource["resource_uid"], token
    )
    return draw.randbelow(11) == 0
