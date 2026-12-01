"""Reviewed hooks for the installed Frigost journal, distillery and rum."""

from uuid import uuid4


JOURNAL = (507, 18081, 111)
DISTILLERY = (525, 18098, 112)
FLASK = 15853
BOTTLE = 15856
RUM_STATE = 1821
SOURCE_BREEDS = frozenset((2344, 2345, 2346, 2347))
CONSUMER = "frigost_rum_distillery"
DISTILLERY_CONSUMER = {
    "kind": CONSUMER,
    "object_id": DISTILLERY[1],
    "objective_id": 2145,
    "quantity": 5,
}


def is_journal(rule):
    """Only the installed book display qualifies the public reading event."""
    return (
        (rule["map_id"], rule["object_id"], rule.get("descriptor_id")) == JOURNAL
        and (rule["group_id"], rule["native_action_id"], rule["wire_action"])
        == (121, 120, 0)
        and [
            (
                effect["effect_reference"],
                effect["effect_type"],
                effect["criterion"],
                effect["parameters"],
            )
            for effect in rule["effects"]
        ]
        == [(267, 1, "", ["false"])]
    )


def qualifies_loot_contract(row):
    """Accept only the installed ordinary Northern Chafer flask declarations."""
    return (
        row["map_id"] == JOURNAL[0]
        and row["quest_id"] == 1186
        and row["item_reference"] == FLASK
        and row["monster_reference"] in SOURCE_BREEDS
        and row["consumer"] == DISTILLERY_CONSUMER
        and row.get("public_group")
        == {"required_objectives": [], "loot_objective_id": 2144}
        and "dungeon_final" not in row
    )


def validate_distillery(db, row):
    """Pin the physical consumer, five-flask debit and sole rum loot leaf."""
    from wakfu_server import native_generic_rewards

    if db is None or not qualifies_loot_contract(row):
        raise ValueError("Unqualified Frigost rum loot")
    rule = native_generic_rewards._rule(db, *DISTILLERY[:2])
    if (
        rule is None
        or rule["descriptor_id"] != DISTILLERY[2]
        or (rule["group_id"], rule["native_action_id"], rule["wire_action"])
        != (122, 121, 0)
        or (rule["group_cod"], rule["group_coe"], rule["group_cof"]) != (FLASK, 5, True)
        or [
            (effect["effect_reference"], effect["effect_type"], effect["loot_list_id"])
            for effect in rule["effects"]
        ]
        != [(268, 4, 2281)]
    ):
        raise ValueError("Unqualified Frigost distillery program")
    leaf = native_generic_rewards._inventory_loot_leaf(db, rule["effects"][0])
    if (leaf["aAi"], leaf["cqy"], leaf["cqz"], leaf["czk"]) != (BOTTLE, 1, 1, ""):
        raise ValueError("Frigost distillery lost its original bottle")
    native_generic_rewards._source(rule)


def settle_drink(db, store, character, reference, plan):
    """Publish only a real bottle consumption with its original applied state."""
    if reference != BOTTLE:
        return []
    if [(state["state_id"], state["level"]) for state in plan["states"]] != [
        (RUM_STATE, 1)
    ]:
        raise ValueError("Frigost rum consumption lost its native state")
    from wakfu_server.achievements import mission_toolkit

    return mission_toolkit.settle(
        db,
        store,
        character,
        "frigost-rum-drink:" + uuid4().hex,
        "item_action_completed",
        BOTTLE,
    )
