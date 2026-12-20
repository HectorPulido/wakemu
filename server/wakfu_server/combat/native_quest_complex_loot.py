"""Reviewed eligibility over exact native complex quest-loot rows.

The client exposes only ``hasComplexCriteria``; original server expressions
are absent. Contracts therefore declare reconstruction explicitly. Each grant
requires an authenticated encounter, its native roster and its native consumer.
Native chances, quantities and the ordinary drop/delivery engine stay intact.
"""

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path

from wakfu_server import (
    frigost_rum,
    frigost_nileza_vault,
    kwismas_clothing,
    native_scoped_quest_loot,
)
from wakfu_server.combat_test_commands import winning_team_administrative_victory
from wakfu_server.achievements import latatouille

SCHEMA = "reviewed-owned-quest-complex-loot-v1"
SOURCE = Path(__file__).with_name("native_quest_complex_loot.json")
NYL_ASSEMBLY = "nyl_journal_assembly"
NYL_ACTIONS = {20435: 8066, 20436: 8067, 20437: 8068, 20438: 8069, 20439: 8070}
NYL_FINAL = {
    "route_key": "native_dungeon_110",
    "definition_id": 110,
    "template_id": 113,
    "required_objectives": [],
    "loot_objective_id": 5912,
}
NYL_ARCH = {
    "required_objectives": [],
    "loot_objective_id": 5912,
    "source_scope": {"kind": "archmonster_habitat", "region_id": 82201},
}
FORFUT_DARK_PURPLE = "forfut-4277-dark-purple-v1"
ITEM_DISCOVERY = "mission_starter_item"


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


@lru_cache(maxsize=1)
def contracts():
    value = json.loads(SOURCE.read_text())
    if value.get("schema") != SCHEMA or not isinstance(value.get("contracts"), list):
        raise ValueError("Unqualified native quest loot contracts")
    seen = set()
    for row in value["contracts"]:
        if (
            set(row) - {"dungeon_final", "public_group"}
            != {
                "id",
                "quest_id",
                "map_id",
                "monster_reference",
                "item_reference",
                "native_row_sha256",
                "consumer",
                "evidence",
            }
            or not isinstance(row["id"], str)
            or not row["id"]
            or row["id"] in seen
            or any(
                type(row[k]) is not int or row[k] <= 0
                for k in ("quest_id", "map_id", "monster_reference", "item_reference")
            )
            or not isinstance(row["native_row_sha256"], str)
            or len(row["native_row_sha256"]) != 64
            or not row["evidence"]
        ):
            raise ValueError("Invalid reviewed native quest loot contract")
        nyl_assembly = row["consumer"].get("kind") == NYL_ASSEMBLY
        if nyl_assembly and not _valid_nyl_scope(row):
            raise ValueError("Invalid native Nyl journal loot scope")
        if "dungeon_final" in row:
            gate = row["dungeon_final"]
            levels = gate.get("effective_levels") if isinstance(gate, dict) else None
            if (
                isinstance(gate, dict)
                and "effective_levels" in gate
                and (
                    not isinstance(levels, list)
                    or len(levels) != 2
                    or any(type(level) is not int for level in levels)
                    or not 0 < levels[0] <= levels[1] <= 245
                )
                or not isinstance(gate, dict)
                or set(gate) - {"effective_levels", "owned_story"}
                != {
                    "route_key",
                    "definition_id",
                    "template_id",
                    "required_objectives",
                    "loot_objective_id",
                }
                or "owned_story" in gate
                and (
                    type(gate["owned_story"]) is not str
                    or not gate["owned_story"]
                    or "reviewed_public_payment" not in row["consumer"]
                )
                or not isinstance(gate["route_key"], str)
                or not gate["route_key"]
                or any(
                    type(gate[k]) is not int or gate[k] <= 0
                    for k in ("definition_id", "template_id", "loot_objective_id")
                )
                or not isinstance(gate["required_objectives"], list)
                or not gate["required_objectives"]
                and not nyl_assembly
                or any(
                    type(objective) is not int
                    or objective <= 0
                    or objective == gate["loot_objective_id"]
                    for objective in gate["required_objectives"]
                )
                or len(set(gate["required_objectives"]))
                != len(gate["required_objectives"])
                or row["consumer"].get("kind") != "native_dialogue_payment"
                and not nyl_assembly
            ):
                raise ValueError("Invalid reviewed final dungeon loot scope")
        if row["consumer"].get("kind") == native_scoped_quest_loot.KIND:
            if not native_scoped_quest_loot.validates(row):
                raise ValueError("Invalid scoped public group loot")
        elif row["consumer"].get("kind") == kwismas_clothing.CONSUMER:
            if not kwismas_clothing.qualifies_loot_contract(row):
                raise ValueError("Invalid scoped Kwismas loot contract")
        elif row["consumer"].get("kind") == latatouille.CONSUMER:
            if not latatouille.qualifies(row):
                raise ValueError("Invalid Latatouille loot scope")
        elif row["consumer"].get("kind") == frigost_rum.CONSUMER:
            if not frigost_rum.qualifies_loot_contract(row):
                raise ValueError("Invalid Frigost rum loot scope")
        elif row["consumer"].get("kind") == ITEM_DISCOVERY:
            _discovery_binding(row)
        elif row["consumer"].get("kind") == frigost_nileza_vault.COMPLEX_LOOT_CONSUMER:
            if not frigost_nileza_vault.qualifies_loot_contract(row):
                raise ValueError("Invalid Nileza vault loot scope")
        elif "public_group" in row and not nyl_assembly:
            gate = row["public_group"]
            if (
                "dungeon_final" in row
                or not isinstance(gate, dict)
                or set(gate) != {"required_objectives", "loot_objective_id"}
                or type(gate["loot_objective_id"]) is not int
                or gate["loot_objective_id"] <= 0
                or not isinstance(gate["required_objectives"], list)
                or not gate["required_objectives"]
                or any(
                    type(objective) is not int
                    or objective <= 0
                    or objective == gate["loot_objective_id"]
                    for objective in gate["required_objectives"]
                )
                or len(set(gate["required_objectives"]))
                != len(gate["required_objectives"])
                or row["consumer"].get("kind") != "native_dialogue_payment"
                or "reviewed_public_payment" not in row["consumer"]
            ):
                raise ValueError("Invalid reviewed public group loot scope")
        seen.add(row["id"])
    return value["contracts"]


def _valid_nyl_scope(row):
    item = row["item_reference"]
    if (
        row["quest_id"] != 2907
        or item not in NYL_ACTIONS
        or row["consumer"] != {"kind": NYL_ASSEMBLY, "action_id": NYL_ACTIONS[item]}
    ):
        return False
    return (
        row["monster_reference"] == 3971
        and row["map_id"] == 1054
        and row.get("dungeon_final") == NYL_FINAL
        and "public_group" not in row
    ) or (
        row["monster_reference"] == 3972
        and row["map_id"] == 999
        and row.get("public_group") == NYL_ARCH
        and "dungeon_final" not in row
    )


@lru_cache(maxsize=1)
def monster_references():
    """Cheap producer index; ordinary fights never read quest loot authority."""
    return frozenset(row["monster_reference"] for row in contracts())


def validate_native(row, native_rows, *, db=None):
    from wakfu_server import generic_transports

    selected = [
        r for r in native_rows if r.get("reference_id") == row["item_reference"]
    ]
    conditions = (
        [{"id": 3, "value": 5, "native_enum": "MIN_STASIS_LEVEL"}]
        if row["id"] == FORFUT_DARK_PURPLE and _reviewed_public_payment_scope(row)
        else []
    )
    if (
        len(selected) != 1
        or digest(selected[0]) != row["native_row_sha256"]
        or selected[0].get("complex_criteria") is not True
        or selected[0].get("is_loot_table") is not False
        or selected[0].get("conditions") != conditions
    ):
        raise ValueError("Reviewed quest loot differs from its exact native row")
    consumer = row["consumer"]
    if consumer.get("kind") == NYL_ASSEMBLY:
        _validate_nyl_assembly(db, row)
        return
    if consumer.get("kind") == native_scoped_quest_loot.KIND:
        native_scoped_quest_loot.validate_active_consumer(db, row)
        return
    if consumer.get("kind") == kwismas_clothing.CONSUMER:
        if not kwismas_clothing.qualifies_loot_contract(row):
            raise ValueError("Invalid scoped Kwismas garment hand-in")
        kwismas_clothing.native_node()
        return
    if consumer.get("kind") == latatouille.CONSUMER:
        latatouille.validate_consumer(db, row)
        return
    if consumer.get("kind") == frigost_rum.CONSUMER:
        frigost_rum.validate_distillery(db, row)
        return
    if consumer.get("kind") == ITEM_DISCOVERY:
        _discovery_binding(row)
        return
    if consumer.get("kind") == frigost_nileza_vault.COMPLEX_LOOT_CONSUMER:
        frigost_nileza_vault.validate_active_loot_contract(db, row)
        return
    if consumer.get("kind") == "native_dialogue_payment":
        validate_dialogue_consumer(row, db=db)
        return
    if consumer.get("kind") == "native_item_merge":
        validate_merge_consumer(row)
        return
    if set(consumer) != {"object_id", "destination_id", "quantity"}:
        raise ValueError("Malformed native quest loot consumer")
    if any(type(value) is not int or value <= 0 for value in consumer.values()):
        raise ValueError("Invalid native quest loot consumer identity")
    source = generic_transports.source(row["map_id"], consumer["object_id"])
    targets = (
        []
        if source is None
        else [
            d
            for d in source["destinations"]
            if d["destination_id"] == consumer["destination_id"]
        ]
    )
    if (
        len(targets) != 1
        or targets[0].get("item_reference") != row["item_reference"]
        or targets[0].get("cyW") != consumer["quantity"]
    ):
        raise ValueError("Reviewed quest key lost its actual native payment consumer")


def _validate_nyl_assembly(db, row):
    from wakfu_server import journal_part_item_actions

    if not _valid_nyl_scope(row):
        raise ValueError("Invalid native Nyl journal loot scope")
    item = row["item_reference"]
    action = row["consumer"]["action_id"]
    group = next(
        group
        for group in journal_part_item_actions.descriptors()["groups"]
        if group["group_id"] == "journal_part_3"
    )
    if (
        group["mission_binding"] != {"definition_id": 2907, "objective_id": 5912}
        or group["products"] != {"20445": 1}
        or item not in group["input_references"]
        or not any(
            candidate["item_ref"] == item and candidate["action_id"] == action
            for candidate in group["items"]
        )
    ):
        raise ValueError("Nyl page lost its exact installed item assembly")
    if (
        db is not None
        and db.execute(
            "SELECT 1 FROM native_journal_part_item_actions WHERE item_ref=%s AND action_id=%s "
            "AND policy=%s AND source_sha256=%s",
            (
                item,
                action,
                journal_part_item_actions.POLICY,
                journal_part_item_actions.SOURCE_SHA256,
            ),
        ).fetchone()
        is None
    ):
        raise ValueError("Nyl page has no active native assembly action")


def validate_merge_consumer(row, contexts=None):
    """Pin an existing native merge; never grant its output from combat loot."""
    from wakfu_server.simple_item_actions import native_use_contexts

    consumer = row["consumer"]
    if (
        set(consumer)
        != {
            "kind",
            "action_id",
            "quantity",
            "output_reference",
            "output_quantity",
            "unfinished_objective_id",
            "native_source_sha256",
        }
        or consumer.get("kind") != "native_item_merge"
        or any(
            type(consumer[k]) is not int or consumer[k] <= 0
            for k in (
                "action_id",
                "quantity",
                "output_reference",
                "output_quantity",
                "unfinished_objective_id",
            )
        )
    ):
        raise ValueError("Malformed native merge quest loot consumer")
    source = (native_use_contexts() if contexts is None else contexts).get(
        consumer["action_id"]
    )
    if (
        not isinstance(source, dict)
        or digest(source) != consumer["native_source_sha256"]
        or source.get("action_id") != consumer["action_id"]
        or source.get("item_ref") != row["item_reference"]
        or source.get("native_class") != "bHS"
        or source.get("type") != "MERGE_ITEMS"
        or source.get("action_parameters")
        != [str(consumer["quantity"]), str(consumer["output_reference"])]
        or consumer["output_quantity"] != 1
    ):
        raise ValueError("Native merge quest loot consumer source changed")
    # This consumer grammar proves both original literal input and world gates.
    # More complex native merge predicates need their own reviewed adapter.
    import ast

    try:
        expression = ast.parse(source["action_criterion"], mode="eval").body
    except (KeyError, TypeError, SyntaxError):
        raise ValueError("Native merge consumer lacks its original criterion") from None
    expected = ast.parse(
        f'GetItemQuantity({row["item_reference"]}) >= {consumer["quantity"]} '
        f'and GetInstanceId() == {row["map_id"]}',
        mode="eval",
    ).body
    if ast.dump(expression) != ast.dump(expected):
        raise ValueError("Native merge consumer item or map criterion changed")
    return source


def contract_eligible(row, state):
    """Only the declared merge consumer adds an earning quest-state gate.

    Existing keys and dialogue deliveries retain their ordinary content-visitor
    policy. The native merge still owns the actual item debit and output.
    """
    if row["consumer"].get("kind") != "native_item_merge":
        return True
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    authority = queries_from_state(state)
    return authority["IsAchievementRunning"](row["quest_id"]) and not authority[
        "IsAchievementObjectiveComplete"
    ](row["consumer"]["unfinished_objective_id"])


def dialogue_consumer_source(consumer, native):
    """Select literal native source records, without inferring dialogue edges."""
    speakers = [s for s in native["speakers"] if s["ref"] == consumer["reference_id"]]
    nodes = [n for n in native["nodes"] if n["id"] == consumer["node_id"]]
    if len(speakers) != 1 or len(nodes) != 1:
        raise ValueError("Quest loot dialogue consumer lost its native speaker/node")
    actions = [a for a in speakers[0]["actions"] if a["id"] == consumer["action_id"]]
    choices = [c for c in nodes[0]["choices"] if c["id"] == consumer["choice_id"]]
    if len(actions) != 1 or len(choices) != 1:
        raise ValueError("Quest loot dialogue consumer lost its native action/choice")
    return dict(reference_id=speakers[0]["ref"], action=actions[0], node=nodes[0])


def validate_dialogue_consumer(row, native=None, *, db=None):
    """Qualify an explicit native running-quest and real item-payment branch.

    This establishes a physical loot consumer, not a reconstructed conversation
    graph or permission to complete an objective. The NPC payment adapter still
    owns admission, actual inventory debit and objective settlement.
    """
    from wakfu_server import npc_dialogue
    from wakfu_server.achievements.conversation_authoring import objective_predicates

    consumer = row["consumer"]
    if (
        set(consumer) - {"reviewed_owner_profile", "reviewed_public_payment"}
        != {
            "kind",
            "reference_id",
            "action_id",
            "node_id",
            "choice_id",
            "objective_id",
            "quantity",
            "native_source_sha256",
        }
        or consumer["kind"] != "native_dialogue_payment"
    ):
        raise ValueError("Malformed native dialogue quest loot consumer")
    if any(
        type(consumer[k]) is not int or consumer[k] <= 0
        for k in (
            "reference_id",
            "action_id",
            "node_id",
            "choice_id",
            "objective_id",
            "quantity",
        )
    ):
        raise ValueError("Invalid native dialogue quest loot consumer identity")
    source = dialogue_consumer_source(
        consumer, npc_dialogue.catalog() if native is None else native
    )
    node = source["node"]
    choice = next(c for c in node["choices"] if c["id"] == consumer["choice_id"])
    if digest(source) != consumer["native_source_sha256"] or choice["type"] not in (
        7,
        8,
    ):
        raise ValueError("Native dialogue quest loot consumer source changed")
    if "reviewed_public_payment" in consumer:
        if "reviewed_owner_profile" in consumer:
            raise ValueError("Reviewed loot payment has conflicting authorities")
        validate_reviewed_public_payment(
            db, row, npc_dialogue.catalog() if native is None else native
        )
        return
    reviewed_profile = consumer.get("reviewed_owner_profile")
    if "reviewed_owner_profile" in consumer:
        validate_reviewed_owner_consumer(row, reviewed_profile, native)
        return
    expression = " && ".join(
        f"({value})"
        for value in (node.get("criteria", ""), choice.get("criteria", ""))
        if value.strip()
    )
    delivery_objective = consumer["objective_id"]
    required = ()
    if "dungeon_final" in row:
        gate = row["dungeon_final"]
        required = [*gate["required_objectives"], gate["loot_objective_id"]]
    _, payment = objective_predicates(
        expression,
        row["quest_id"],
        {delivery_objective, *required},
        payment=True,
        single_objective=not required,
        remaining_objective=delivery_objective if required else None,
        required_objectives=required,
    )
    if payment != (row["item_reference"], consumer["quantity"]):
        raise ValueError("Native dialogue quest loot consumer payment changed")


def validate_reviewed_owner_consumer(row, identity, native):
    """Check a pinned native dialogue whose server-only inventory debit is missing."""
    from wakfu_server import npc_dialogue, owned_story_npcs

    consumer = row["consumer"]
    gate = row.get("dungeon_final")
    if (
        type(identity) is not str
        or not identity
        or not isinstance(gate, dict)
        or "effective_levels" not in gate
    ):
        raise ValueError(
            "Reviewed dungeon delivery needs an owned payment and level band"
        )
    profile = next(
        (item for item in owned_story_npcs.profiles() if item["id"] == identity), None
    )
    if (
        profile is None
        or profile["quest_id"] != row["quest_id"]
        or gate["loot_objective_id"] not in profile.get("requires_objectives", ())
        or consumer["objective_id"] not in profile.get("until_objectives", ())
    ):
        raise ValueError("Reviewed dungeon loot lost its owned recipient stage")
    template = next(
        (
            item
            for item in profile["npcs"]
            if (
                item["reference_id"] == consumer["reference_id"]
                and item["action_ids"] == [consumer["action_id"]]
                and item.get("binding_node_id", item["dialogue_root"])
                == consumer["node_id"]
                and item["choice_id"] == consumer["choice_id"]
                and item["objective_id"] == consumer["objective_id"]
            )
        ),
        None,
    )
    if template is None or {
        "reference": row["item_reference"],
        "quantity": consumer["quantity"],
        "consume": True,
    } not in owned_story_npcs._reviewed_item_payment(template):
        raise ValueError("Owned dialogue no longer consumes its native quest loot")
    owned_story_npcs._dialogue_contract(
        profile, template, npc_dialogue.catalog() if native is None else native
    )


def _reviewed_public_payment_scope(row):
    gate = row.get("dungeon_final", {})
    if row["id"] == FORFUT_DARK_PURPLE:
        return (
            row["quest_id"] == 4277
            and row["map_id"] == 330
            and row["monster_reference"] == 1836
            and row["item_reference"] == 26342
            and gate
            == {
                "route_key": "native_dungeon_49",
                "definition_id": 49,
                "template_id": 47,
                "required_objectives": [8879],
                "loot_objective_id": 8887,
                "effective_levels": [1, 95],
            }
        )
    if row["id"] == "zinit-gravedigger-fourth-tear-v1":
        return gate.get("owned_story") is not None
    if row["id"] == "zinit-badgwitch-left-eye-v1":
        return (
            row["quest_id"] == 3617
            and row["map_id"] == 1130
            and row["monster_reference"] == 4318
            and row["item_reference"] == 22492
            and gate
            == {
                "route_key": "native_dungeon_126",
                "definition_id": 126,
                "template_id": 129,
                "required_objectives": [7423, 7424, 7425],
                "loot_objective_id": 7426,
            }
        )
    if row["id"] == "zinit-sorhon-sacred-basalt-v1":
        return (
            row["quest_id"] == 3619
            and row["map_id"] == 1131
            and row["monster_reference"] == 4327
            and row["item_reference"] == 22132
            and gate
            == {
                "route_key": "native_dungeon_127",
                "definition_id": 127,
                "template_id": 130,
                "required_objectives": [7439],
                "loot_objective_id": 7442,
            }
        )
    vapor = {
        "zinit-3694-silver-vapor-v1": (1124, 4259, 22797, [7655], 7656),
        "zinit-3694-chrome-vapor-v1": (1124, 4258, 23754, [7655], 7657),
        "zinit-3694-golden-vapor-v1": (1133, 4260, 22798, [7656, 7657], 7658),
    }.get(row["id"])
    if vapor is not None:
        map_id, monster, item, prerequisites, loot_objective = vapor
        expected = dict(
            required_objectives=prerequisites, loot_objective_id=loot_objective
        )
        if loot_objective == 7658:
            expected.update(
                route_key="native_dungeon_128", definition_id=128, template_id=131
            )
            scoped = gate == expected
        else:
            scoped = row.get("public_group") == expected
        return (
            scoped
            and row["quest_id"] == 3694
            and row["map_id"] == map_id
            and row["monster_reference"] == monster
            and row["item_reference"] == item
            and row["consumer"]["objective_id"] == 7659
            and row["consumer"]["quantity"] == 1
            and row["consumer"]["reviewed_public_payment"].get("basket")
            == [22797, 23754, 22798]
        )
    if row["id"] != "zinit-lower-slope-four-tears-v1":
        return False
    return (
        row["quest_id"] == 3235
        and row["map_id"] == 1127
        and row["monster_reference"] == 4231
        and row["item_reference"] == 21602
        and gate
        == {
            "route_key": "native_dungeon_123",
            "definition_id": 123,
            "template_id": 126,
            "required_objectives": [6763, 6764, 6765],
            "loot_objective_id": 6766,
        }
    )


def validate_reviewed_public_payment(db, row, native):
    """Qualify the exact reviewed public boss-quest payment route and debit."""
    from wakfu_server import quest_npc
    from wakfu_server.achievements import conversation

    consumer = row["consumer"]
    review = consumer["reviewed_public_payment"]
    if (
        db is None
        or not isinstance(review, dict)
        or set(review)
        != {
            "actor_id",
            "map_id",
            "opening_node_id",
            "opening_choice_id",
            "opening_source_sha256",
            "guard_sha256",
            *({"basket"} if row["quest_id"] == 3694 else ()),
        }
        or type(review["actor_id"]) is not int
        or review["actor_id"] >= 0
        or type(review["map_id"]) is not int
        or review["map_id"] <= 0
        or not _reviewed_public_payment_scope(row)
    ):
        raise ValueError("Reviewed public loot payment has no exact owned route")
    published = quest_npc.publication(db)
    if published is None:
        raise ValueError("Reviewed public loot payment has no published dialogue")
    document, _, bindings = published
    key = tuple(
        consumer[k] for k in ("reference_id", "action_id", "node_id", "choice_id")
    )
    debit = dict(zip(("reference_id", "action_id", "node_id", "choice_id"), key))
    if "basket" in review:
        debit["items"] = [
            dict(item_reference=reference, quantity=1) for reference in review["basket"]
        ]
    else:
        debit.update(
            item_reference=row["item_reference"], quantity=consumer["quantity"]
        )
    binding = bindings.get(key)
    placements = [
        placement
        for placement in document["placements"]
        if placement["row"]["actor_id"] == review["actor_id"]
        and placement["row"]["map_id"] == review["map_id"]
        and placement["row"]["instance_id"] == 0
        and placement["row"]["reference_id"] == consumer["reference_id"]
        and consumer["action_id"] in placement["row"]["action_ids"]
    ]
    if (
        document.get("turnins", ()).count(debit) != 1
        or binding is None
        or binding.quest_id != row["quest_id"]
        or binding.objective_id != consumer["objective_id"]
        or len(placements) != 1
    ):
        raise ValueError(
            f"Reviewed public loot payment for item {row['item_reference']} lost its exact dialogue debit"
        )
    placement = placements[0]
    path = [
        [review["opening_node_id"], review["opening_choice_id"], consumer["node_id"]],
        [consumer["node_id"], consumer["choice_id"], 0],
    ]
    guards = [
        record["criterion"]
        for record in placement.get("choice_criteria", ())
        if (record["node_id"], record["choice_id"]) == key[2:]
    ]
    opening = dialogue_consumer_source(
        dict(
            consumer,
            node_id=review["opening_node_id"],
            choice_id=review["opening_choice_id"],
        ),
        native,
    )
    if (
        binding.placement_sha256 != conversation.placement_signature(placement["row"])
        or any(edge not in placement["graph"] for edge in path)
        or placement.get("running_roots", {}).get(str(row["quest_id"]))
        != review["opening_node_id"]
        or len(guards) != 1
        or digest(guards[0]) != review["guard_sha256"]
        or digest(opening) != review["opening_source_sha256"]
    ):
        raise ValueError(
            "Reviewed public loot payment differs from its original source and guard"
        )


def reviewed_story_final(configuration, room, row):
    """Allow a pinned original story enemy to use the same native final gate."""
    from wakfu_server import owned_story_controller, owned_story_victory_qualification

    story = owned_story_controller.policy(configuration)
    gate = row["dungeon_final"]
    if (
        story is None
        or story["id"] != gate["owned_story"]
        or story["map_id"] != row["map_id"]
        or story["admission"]["quest_id"] != row["quest_id"]
        or owned_story_controller.optional_entry_phase(story)
        != (row["quest_id"], tuple(gate["required_objectives"]))
        or len(room["monsters"]) != 1
        or room["monsters"][0]["ref_id"] != row["monster_reference"]
        or room["monsters"][0]["count"] != 1
    ):
        return None
    for qualified in owned_story_victory_qualification.policy(story):
        if (
            qualified.get("kind") == "native_death"
            and qualified["room_order"] == room["order"]
            and qualified["original_monster_reference"] == row["monster_reference"]
        ):
            return story
    return None


def encounter_policy(configuration):
    """Reuse either actual owned archetype without inventing quest objectives."""
    from wakfu_server.achievements import owned_quest_encounters
    from wakfu_server import owned_story_controller

    selected = owned_quest_encounters.policy(configuration)
    if selected is not None:
        return selected
    story = owned_story_controller.policy(configuration)
    if story is None:
        return None
    identity = story.get("admission", {}).get("quest_id")
    if type(identity) is not int or identity <= 0:
        return None
    if any(
        configuration.get(key, {}).get("asset_map_id") != story["map_id"]
        for key in ("topology", "compiled_plan")
    ):
        raise ValueError("Owned story loot asset differs from its pinned controller")
    rooms = configuration.get("compiled_plan", {}).get("rooms", [])
    if len(rooms) != 1 or rooms[0].get("order") != 1:
        return None
    roster = []
    for monster in rooms[0].get("monsters", []):
        if monster.get("role") != "monster" or any(
            type(monster.get(key)) is not int or monster[key] <= 0
            for key in ("ref_id", "count")
        ):
            return None
        roster.append(dict(reference=monster["ref_id"], count=monster["count"]))
    if not roster:
        return None
    return dict(quest_id=identity, roster=roster)


def _original_defeat_proof(fight, originals, *, character_id, account_id):
    """Check the native deaths or a winning operator outcome for an eligible member."""
    if not any(event.get("kind") == "administrative_outcome" for event in fight.events):
        deaths = {
            event.get("actor_id")
            for event in fight.events
            if event.get("kind") == "death"
        }
        return all(identity in deaths for identity in originals)
    actor = fight.actors.get(character_id)
    return (
        actor is not None
        and actor.controlled is True
        and type(account_id) is int
        and account_id > 0
        and actor.owner_id == account_id
        and actor.team == fight.winner
        and not getattr(actor, "pve_withdrawn", False)
        and winning_team_administrative_victory(fight)
    )


def permission(db, fight_id, character_id, *, fight=None, original_monsters=None):
    """Build authority from the pinned encounter, never from client loot input."""
    from wakfu_server import combat_drops, dungeon_runtime_config
    from wakfu_server.achievements import owned_quest_encounters

    encounter = db.execute(
        "SELECT e.*,i.context_route_key,i.context_policy_version,i.start_map_id,"
        "i.definition_id,i.template_id,i.party_id,"
        "p.account_id,p.team FROM dungeon_room_encounters e JOIN dungeon_instances i USING(instance_id) "
        "JOIN combat_fight_participants p ON p.fight_id=e.fight_id AND p.character_id=%s "
        "WHERE e.fight_id=%s",
        (character_id, fight_id),
    ).fetchone()
    if encounter is None:
        pool = pool_permission(
            db, fight_id, character_id, fight=fight, original_monsters=original_monsters
        )
        if pool is not None:
            return pool
        return public_group_permission(
            db, fight_id, character_id, fight=fight, original_monsters=original_monsters
        )
    final_candidates = [
        row
        for row in contracts()
        if "dungeon_final" in row
        and row["dungeon_final"]["route_key"] == encounter["context_route_key"]
        and row["map_id"] == encounter["start_map_id"]
    ]
    if final_candidates:
        return dungeon_final_permission(
            db, encounter, character_id, final_candidates, fight, original_monsters
        )
    if (
        encounter["encounter_scope"] != "main"
        or encounter["room_order"] != 1
        or encounter["team"] != encounter["player_team"]
    ):
        return None
    configuration = dungeon_runtime_config.pinned_configuration(
        db, encounter["context_route_key"], encounter["context_policy_version"]
    )
    selected = encounter_policy(configuration)
    if selected is None:
        return None
    candidates = [
        r
        for r in contracts()
        if "dungeon_final" not in r
        and r["quest_id"] == selected["quest_id"]
        and r["map_id"] == encounter["start_map_id"]
    ]
    if not candidates:
        return None
    participants = db.execute(
        "SELECT character_id FROM combat_fight_participants WHERE fight_id=%s",
        (fight_id,),
    ).fetchall()
    membership = db.execute(
        "SELECT character_id FROM dungeon_instance_members WHERE instance_id=%s AND status='active'",
        (encounter["instance_id"],),
    ).fetchall()
    if participants != [dict(character_id=character_id)] or membership != participants:
        raise ValueError("Quest loot requires its actual single owned encounter")
    # The quest ID identifies the reviewed encounter content, not an assignment
    # gate. A genuine content visitor earns its physical key even when the
    # associated mission is absent or already complete.
    group = db.execute(
        "SELECT g.members FROM dungeon_room_spawn_receipts r JOIN combat_groups g "
        "ON g.map_id=r.asset_map_id AND g.instance_id=r.instance_id AND g.group_id=r.group_id "
        "WHERE r.instance_id=%s AND r.room_order=%s",
        (encounter["instance_id"], encounter["room_order"]),
    ).fetchone()
    if group is None:
        raise ValueError("Quest loot has no original native spawn receipt")
    originals = group["members"]
    from collections import Counter

    expected = Counter()
    for member in selected["roster"]:
        expected[member["reference"]] += member["count"]
    if Counter(member["ref"] for member in originals) != expected:
        raise ValueError("Quest loot differs from its pinned original encounter roster")
    if fight is not None:
        if (
            fight.id != fight_id
            or fight.phase != "finished"
            or fight.winner != encounter["player_team"]
            or not owned_quest_encounters.qualified_roster(fight, originals, selected)
            or not _original_defeat_proof(
                fight,
                (member["id"] for member in originals),
                character_id=character_id,
                account_id=encounter.get("account_id"),
            )
        ):
            raise ValueError("Quest loot lacks its qualified original-enemy victory")
        if original_monsters is None or {
            (m["id"], m["ref"]) for m in original_monsters
        } != {(m["id"], m["ref"]) for m in originals}:
            raise ValueError(
                "Quest loot differs from the actual admitted original roster"
            )
    else:
        earned = db.execute(
            "SELECT snapshot FROM fight_reward_policy_receipts WHERE fight_id=%s AND character_id=%s",
            (fight_id, character_id),
        ).fetchone()
        context = {} if earned is None else earned["snapshot"].get("context", {})
        if context.get("winner_team") != encounter["player_team"]:
            raise ValueError("Quest loot has no durable original winner reward context")
    permissions = []
    for row in candidates:
        if not any(m["ref"] == row["monster_reference"] for m in originals):
            continue
        if row["consumer"].get(
            "kind"
        ) == frigost_nileza_vault.COMPLEX_LOOT_CONSUMER and not frigost_nileza_vault.loot_eligible(
            db,
            row,
            character_id=character_id,
            encounter=encounter,
            configuration=configuration,
            originals=originals,
        ):
            continue
        native_rows = combat_drops.native_drop_catalog()["monsters"][
            row["monster_reference"]
        ]
        validate_native(row, native_rows, db=db)
        permissions.append(
            dict(
                contract=row["id"],
                contract_sha256=digest(row),
                monster_reference=row["monster_reference"],
                item_reference=row["item_reference"],
                native_row_sha256=row["native_row_sha256"],
            )
        )
    if not permissions:
        return None
    return dict(
        schema=SCHEMA,
        fight_id=fight_id,
        character_id=character_id,
        instance_id=encounter["instance_id"],
        route_key=encounter["context_route_key"],
        policy_version=encounter["context_policy_version"],
        rows=permissions,
    )


def dungeon_final_permission(
    db, encounter, character_id, candidates, fight, original_monsters
):
    """Qualify the final required boss for each actually eligible dungeon member."""
    from wakfu_server import (
        combat_drops,
        dungeon_aguabrial_intervention,
        dungeon_runtime_config,
    )
    from wakfu_server.dungeon_achievement_authority import queries_from_snapshot
    from wakfu_server.dungeon_optional_rooms import main_room_orders
    from wakfu_server.achievements import owned_quest_encounters

    if (
        encounter["encounter_scope"] != "main"
        or encounter["team"] != encounter["player_team"]
    ):
        return None
    configuration = dungeon_runtime_config.pinned_configuration(
        db, encounter["context_route_key"], encounter["context_policy_version"]
    )
    room_order = encounter["room_order"]
    if room_order != main_room_orders(configuration["topology"])[-1]:
        return None
    room = next(
        room
        for room in configuration["compiled_plan"]["rooms"]
        if room["order"] == room_order
    )
    bosses = {
        monster["ref_id"] for monster in room["monsters"] if monster["role"] == "boss"
    }
    member = db.execute(
        "SELECT a.snapshot FROM dungeon_instance_members m "
        "JOIN character_achievement_authority a USING(character_id) "
        "WHERE m.instance_id=%s AND m.party_id=%s AND m.character_id=%s "
        "AND m.status='active'",
        (encounter["instance_id"], encounter["party_id"], character_id),
    ).fetchone()
    if member is None:
        return None
    authority = queries_from_snapshot(member["snapshot"])
    complete = authority["IsAchievementObjectiveComplete"]
    stories = {
        row["id"]: reviewed_story_final(configuration, room, row)
        for row in candidates
        if "owned_story" in row["dungeon_final"]
    }
    eligible = [
        row
        for row in candidates
        if (
            stories[row["id"]] is not None
            if row["id"] in stories
            else row["monster_reference"] in bosses
        )
        and row["dungeon_final"]["definition_id"] == encounter["definition_id"]
        and row["dungeon_final"]["template_id"] == encounter["template_id"]
        and (row["consumer"].get("kind") != NYL_ASSEMBLY or fight is not None)
        and authority["IsAchievementRunning"](row["quest_id"])
        and not complete(row["dungeon_final"]["loot_objective_id"])
        and all(
            complete(objective)
            for objective in row["dungeon_final"]["required_objectives"]
        )
    ]
    if not eligible:
        return None
    group = db.execute(
        "SELECT g.group_id,g.members FROM dungeon_room_spawn_receipts r JOIN combat_groups g "
        "ON g.map_id=r.asset_map_id AND g.instance_id=r.instance_id AND g.group_id=r.group_id "
        "WHERE r.instance_id=%s AND r.room_order=%s AND r.asset_map_id=%s",
        (encounter["instance_id"], room_order, encounter["start_map_id"]),
    ).fetchone()
    if group is None:
        return None
    originals = group["members"]
    fight_id = encounter["fight_id"]
    # Only an extra original actor can extend a pinned room. Legacy rooms
    # already containing Aguabrial keep their own complete roster.
    dragon = dungeon_aguabrial_intervention.BREED
    intervention = (
        encounter["start_map_id"] in dungeon_aguabrial_intervention.PROFILES
        and any(m["ref"] == dragon for m in originals)
        and not any(m["ref_id"] == dragon for m in room["monsters"])
    )
    if intervention and not dungeon_aguabrial_intervention.paid_final_addition(
        db, encounter, group, room
    ):
        return None
    if fight is not None:
        selected = {
            "roster": [
                dict(reference=monster["ref_id"], count=monster["count"])
                for monster in room["monsters"]
            ]
        }
        if intervention:
            owner = fight.actors.get(character_id)
            if (
                owner is None
                or owner.controlled is not True
                or owner.owner_id != encounter["account_id"]
                or owner.team != encounter["player_team"]
                or getattr(owner, "pve_withdrawn", False)
            ):
                return None
            selected["roster"].append(dict(reference=dragon, count=1))
        if (
            fight.id != fight_id
            or fight.phase != "finished"
            or fight.winner != encounter["player_team"]
            or not owned_quest_encounters.qualified_roster(fight, originals, selected)
            or not _original_defeat_proof(
                fight,
                (monster["id"] for monster in originals),
                character_id=character_id,
                account_id=encounter.get("account_id"),
            )
            or original_monsters is None
            or {(monster["id"], monster["ref"]) for monster in original_monsters}
            != {(monster["id"], monster["ref"]) for monster in originals}
        ):
            return None
    else:
        earned = db.execute(
            "SELECT snapshot FROM fight_reward_policy_receipts WHERE fight_id=%s AND character_id=%s",
            (fight_id, character_id),
        ).fetchone()
        if (
            earned is None
            or earned["snapshot"].get("context", {}).get("winner_team")
            != encounter["player_team"]
        ):
            return None
    level = None
    if any("effective_levels" in row["dungeon_final"] for row in eligible):
        if fight is not None:
            level = getattr(fight.actors.get(character_id), "effective_level", None)
        else:
            levels = [
                actor.get("level")
                for actor in earned["snapshot"]["context"].get("winners", ())
                if actor.get("player") is True
                and actor.get("character_id") == character_id
            ]
            level = levels[0] if len(levels) == 1 else None
    from wakfu_server import owned_story_victory_qualification

    rows = []
    for row in eligible:
        if (
            row["id"] in stories
            and fight is not None
            and not owned_story_victory_qualification.qualified(
                stories[row["id"]], fight, character_id, originals, room_order
            )
        ):
            continue
        band = row["dungeon_final"].get("effective_levels")
        if band is not None and (
            type(level) is not int or not band[0] <= level <= band[1]
        ):
            continue
        if not any(monster["ref"] == row["monster_reference"] for monster in originals):
            continue
        if (
            row["id"] == FORFUT_DARK_PURPLE
            and db.execute(
                "SELECT 1 FROM character_quest_items WHERE character_id=%s "
                "AND reference=%s AND quantity>0",
                (character_id, row["item_reference"]),
            ).fetchone()
            is not None
        ):
            continue
        validate_native(
            row,
            combat_drops.native_drop_catalog()["monsters"][row["monster_reference"]],
            db=db,
        )
        rows.append(
            dict(
                contract=row["id"],
                contract_sha256=digest(row),
                monster_reference=row["monster_reference"],
                item_reference=row["item_reference"],
                native_row_sha256=row["native_row_sha256"],
            )
        )
    if not rows:
        return None
    return dict(
        schema=SCHEMA,
        fight_id=fight_id,
        character_id=character_id,
        instance_id=encounter["instance_id"],
        route_key=encounter["context_route_key"],
        policy_version=encounter["context_policy_version"],
        rows=rows,
    )


def pool_permission(db, fight_id, character_id, *, fight=None, original_monsters=None):
    """Independent owned groups retain their own actual source/winner receipts."""
    from wakfu_server import owned_quest_pools, combat_drops

    basis = owned_quest_pools.loot_basis(
        db, fight_id, character_id, fight=fight, original_monsters=original_monsters
    )
    if basis is None or not basis["eligible"]:
        return None
    declaration, proof = basis["declaration"], basis["proof"]
    selected = [row for row in contracts() if row["id"] == declaration["loot_contract"]]
    if len(selected) != 1:
        raise ValueError("Quest pool has no exact reviewed native loot contract")
    row = selected[0]
    consumer = row["consumer"]
    consumer_kind = consumer.get("kind")
    unfinished = (
        consumer.get("unfinished_objective_id")
        if consumer_kind == "native_item_merge"
        else consumer.get("objective_id")
    )
    if (
        consumer_kind not in ("native_item_merge", "native_dialogue_payment")
        or row["quest_id"] != declaration["quest_id"]
        or row["item_reference"] != declaration["item_reference"]
        or row["map_id"] != proof["map_id"]
        or unfinished != declaration["unfinished_objective_id"]
        or consumer["quantity"] != declaration["stop_quantity"]
        or not any(
            member["ref"] == row["monster_reference"] for member in proof["members"]
        )
    ):
        raise ValueError("Quest pool differs from its actual native merge consumer")
    rows = [row]
    if consumer_kind == "native_dialogue_payment":
        references = {member["ref"] for member in proof["members"]}
        rows = [
            candidate
            for candidate in contracts()
            if "dungeon_final" not in candidate
            and candidate["quest_id"] == row["quest_id"]
            and candidate["map_id"] == row["map_id"]
            and candidate["item_reference"] == row["item_reference"]
            and candidate["consumer"] == consumer
            and candidate["monster_reference"] in references
        ]
        if {candidate["monster_reference"] for candidate in rows} != references or len(
            rows
        ) != len(references):
            raise ValueError(
                "Quest pool lacks each original native dialogue-loot source"
            )
    for candidate in rows:
        validate_native(
            candidate,
            combat_drops.native_drop_catalog()["monsters"][
                candidate["monster_reference"]
            ],
            db=db,
        )
    return dict(
        schema=SCHEMA,
        fight_id=fight_id,
        character_id=character_id,
        instance_id=proof["instance_id"],
        route_key=proof["route_key"],
        policy_version=proof["policy_version"],
        rows=[
            dict(
                contract=candidate["id"],
                contract_sha256=digest(candidate),
                monster_reference=candidate["monster_reference"],
                item_reference=candidate["item_reference"],
                native_row_sha256=candidate["native_row_sha256"],
            )
            for candidate in rows
        ],
    )


def _discovery_binding(row):
    """Only a reviewed original conversion can start a quest after the drop."""
    from wakfu_server.achievements.item_event_missions import BINDINGS
    from wakfu_server.simple_item_actions import native_use_contexts

    if (
        row["map_id"] != 507
        or row["monster_reference"] not in frigost_rum.SOURCE_BREEDS
        or row["item_reference"] != 15985
        or row["quest_id"] != 1217
        or row.get("public_group") != {"phase": "before_start"}
        or "dungeon_final" in row
        or row["consumer"]
        != {"kind": ITEM_DISCOVERY, "action_id": 3614, "output_reference": 15986}
    ):
        raise ValueError("Invalid public quest discovery scope")
    binding = BINDINGS.get(("bHS", 3614, 15985, 15986))
    source = native_use_contexts().get(3614)
    if (
        not binding
        or binding["definition_id"] != row["quest_id"]
        or not source
        or source["native_class"] != "bHS"
        or source["item_ref"] != row["item_reference"]
        or source["action_parameters"] != ["1", "15986"]
        or source["use_criterion"] != binding["criterion"]
        or binding["criterion"] != f'GetRealLevel() >= {binding["minimum_real_level"]}'
    ):
        raise ValueError("Quest discovery lost its native item action")
    return binding


def _can_discover(db, binding, character_id, account_id):
    """Check the same owner and pinned metadata as the eventual item use."""
    result = db.execute(
        """SELECT m.data->'native' AS definition
        FROM characters c JOIN native_quest_metadata_definitions m
          ON m.definition_id=%s AND m.revision=%s
        WHERE c.id=%s AND c.account_id=%s AND c.deleted_at IS NULL AND c.level>=%s""",
        (
            binding["definition_id"],
            binding["revision"],
            character_id,
            account_id,
            binding["minimum_real_level"],
        ),
    ).fetchone()
    definition = result and result["definition"]
    return bool(
        definition
        and definition.get("native_class") == "aJM"
        and definition.get("d") == binding["definition_id"]
        and definition.get("aqb") is False
        and definition.get("cjI") == binding["criterion"]
        and {obj["d"] for obj in definition["cjJ"]} == set(binding["objective_ids"])
    )


def public_group_permission(db, fight_id, character_id, *, fight, original_monsters):
    """Qualify exact native rows while the public group's fight lease is held."""
    from collections import Counter

    from wakfu_server import combat_drops
    from wakfu_server.dungeon_achievement_authority import queries_from_snapshot

    candidates = [row for row in contracts() if "public_group" in row]
    if (
        not candidates
        or fight is not None
        and not any(
            row["monster_reference"] == monster["ref"]
            for row in candidates
            for monster in original_monsters or ()
        )
    ):
        return None
    group = db.execute(
        """SELECT g.map_id,g.group_id,g.members,g.revision,p.team,p.account_id,a.snapshot
        FROM combat_groups g JOIN combat_fights f ON f.id=g.fight_id
        JOIN combat_fight_participants p ON p.fight_id=f.id AND p.character_id=%s
        JOIN character_achievement_authority a USING(character_id)
        WHERE g.fight_id=%s AND g.status='fighting' AND g.instance_id=0
         AND g.map_id=ANY(%s) AND f.status='finished' AND f.fight_kind='pve'
         AND NOT EXISTS(SELECT 1 FROM combat_pve_withdrawals w
                        WHERE w.fight_id=f.id AND w.character_id=p.character_id)""",
        (character_id, fight_id, sorted({row["map_id"] for row in candidates})),
    ).fetchone()
    if group is None:
        return None
    roster = {monster["id"]: monster["ref"] for monster in group["members"]}
    if not roster or len(roster) != len(group["members"]):
        return None
    if fight is not None:
        actor = fight.actors.get(character_id)
        if (
            fight.id != fight_id
            or fight.phase != "finished"
            or fight.winner != group["team"]
            or actor is None
            or not actor.controlled
            or actor.owner_id != group["account_id"]
            or actor.team != fight.winner
            or getattr(actor, "pve_withdrawn", False)
            or roster
            != {monster["id"]: monster["ref"] for monster in original_monsters or ()}
            or not _original_defeat_proof(
                fight, roster, character_id=character_id, account_id=group["account_id"]
            )
            or set(roster) & set(getattr(fight, "native_summon_registrations", {}))
            or any(
                target is None
                or target.controlled
                or target.team == fight.winner
                or target.hp > 0
                for target in (fight.actors.get(identity) for identity in roster)
            )
        ):
            return None
    else:
        earned = db.execute(
            "SELECT snapshot FROM fight_reward_policy_receipts WHERE fight_id=%s AND character_id=%s",
            (fight_id, character_id),
        ).fetchone()
        context = {} if earned is None else earned["snapshot"].get("context", {})
        if (
            context.get("winner_team") != group["team"]
            or not any(
                winner.get("player") is True
                and winner.get("character_id") == character_id
                for winner in context.get("winners", ())
            )
            or Counter(roster.values())
            != Counter(
                row["monster_reference"]
                for row in context.get("losers", ())
                if row.get("monster_reference") is not None
            )
        ):
            return None
    authority = queries_from_snapshot(group["snapshot"])
    complete = authority["IsAchievementObjectiveComplete"]
    rows = []
    kwismas_origin = None
    discovery = {}
    for row in candidates:
        gate = row["public_group"]
        if (
            row["map_id"] != group["map_id"]
            or row["monster_reference"] not in roster.values()
        ):
            continue
        quest = row["quest_id"]
        if row["consumer"].get("kind") == ITEM_DISCOVERY:
            if authority["IsAchievementRunning"](quest) or authority[
                "IsAchievementComplete"
            ](quest):
                continue
            if quest not in discovery:
                discovery[quest] = _can_discover(
                    db, _discovery_binding(row), character_id, group["account_id"]
                )
            if not discovery[quest]:
                continue
        elif (
            not authority["IsAchievementRunning"](quest)
            or complete(gate["loot_objective_id"])
            or not all(complete(objective) for objective in gate["required_objectives"])
        ):
            continue
        if "source_scope" in gate:
            kind = row["consumer"].get("kind")
            if kind == NYL_ASSEMBLY:
                qualified = _nyl_arch_origin(db, row, group, roster, fight)
            elif kind == kwismas_clothing.CONSUMER:
                if kwismas_origin is None:
                    kwismas_origin = kwismas_clothing.qualifies_loot_origin(
                        db, group, roster, fight=fight, owner=character_id
                    )
                qualified = kwismas_origin
            else:
                qualified = native_scoped_quest_loot.qualifies(
                    db, row, group, roster, fight=fight
                )
            if not qualified:
                continue
        validate_native(
            row,
            combat_drops.native_drop_catalog()["monsters"][row["monster_reference"]],
            db=db,
        )
        rows.append(
            dict(
                contract=row["id"],
                contract_sha256=digest(row),
                monster_reference=row["monster_reference"],
                item_reference=row["item_reference"],
                native_row_sha256=row["native_row_sha256"],
            )
        )
    if not rows:
        return None
    return dict(
        schema=SCHEMA,
        fight_id=fight_id,
        character_id=character_id,
        instance_id=0,
        route_key=f"public-group-{group['map_id']}",
        policy_version=group["revision"],
        rows=rows,
    )


def _nyl_arch_origin(db, row, group, roster, fight):
    if fight is None or len(roster) != 1:
        return False
    identity, reference = next(iter(roster.items()))
    if reference != row["monster_reference"]:
        return False
    return (
        db.execute(
            "SELECT 1 FROM archmonster_spawn_births b "
            "JOIN archmonster_spawn_publications p USING(spawn_id) "
            "WHERE b.map_id=%s AND b.world_instance_id=0 AND b.group_id=%s "
            "AND b.region_id=%s AND b.monster_id=%s AND b.monster_reference=%s "
            "AND p.published_at_ms IS NOT NULL",
            (
                group["map_id"],
                group["group_id"],
                NYL_ARCH["source_scope"]["region_id"],
                identity,
                reference,
            ),
        ).fetchone()
        is not None
    )


def validate_context(value):
    if (
        not isinstance(value, dict)
        or set(value)
        != {
            "schema",
            "fight_id",
            "character_id",
            "instance_id",
            "route_key",
            "policy_version",
            "rows",
        }
        or value["schema"] != SCHEMA
    ):
        raise ValueError("Malformed owned quest loot permission")
    if (
        any(
            type(value[k]) is not int or value[k] <= 0
            for k in ("fight_id", "character_id", "policy_version")
        )
        or type(value["instance_id"]) is not int
        or value["instance_id"] < 0
        or not isinstance(value["route_key"], str)
        or not value["route_key"]
        or not isinstance(value["rows"], list)
        or not value["rows"]
    ):
        raise ValueError("Invalid owned quest loot permission")
    known = {r["id"]: r for r in contracts()}
    seen = set()
    for row in value["rows"]:
        if not isinstance(row, dict) or set(row) != {
            "contract",
            "contract_sha256",
            "monster_reference",
            "item_reference",
            "native_row_sha256",
        }:
            raise ValueError("Malformed owned quest loot row permission")
        declaration = known.get(row["contract"])
        if (
            declaration is None
            or row["contract"] in seen
            or ("public_group" in declaration) != (value["instance_id"] == 0)
            or (
                "public_group" in declaration
                and value["route_key"] != f"public-group-{declaration['map_id']}"
            )
            or row["contract_sha256"] != digest(declaration)
            or any(
                row[k] != declaration[k]
                for k in ("monster_reference", "item_reference", "native_row_sha256")
            )
        ):
            raise ValueError("Owned quest loot row is not a reviewed contract")
        seen.add(row["contract"])
    return value


def row_allowed(row, monster_reference, value):
    validate_context(value)
    return any(
        r["monster_reference"] == monster_reference
        and r["item_reference"] == row.get("reference_id")
        and r["native_row_sha256"] == digest(row)
        for r in value["rows"]
    )


def validate_durable(
    db, fight_id, character_id, value, *, fight=None, original_monsters=None
):
    validate_context(value)
    row_ids = {row["contract"] for row in value["rows"]}
    scoped = any(
        row["id"] in row_ids
        and (
            "source_scope" in row.get("public_group", {})
            or row["consumer"].get("kind") == NYL_ASSEMBLY
        )
        for row in contracts()
    )
    witness = dict(fight=fight, original_monsters=original_monsters) if scoped else {}
    if (
        value["fight_id"] != fight_id
        or value["character_id"] != character_id
        or permission(db, fight_id, character_id, **witness) != value
    ):
        raise ValueError("Quest loot permission differs from the actual owned fight")
