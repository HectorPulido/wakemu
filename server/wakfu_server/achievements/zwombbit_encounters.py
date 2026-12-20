"""Connect a paid personal laboratory craft to its own ordinary battle."""

import struct
from uuid import UUID

from . import storage, zwombbit_laboratory as laboratory

SOURCE_TYPE = "LaboratoryCraft"
MAP = laboratory.MAP_ID
OBJECT = 20107
BODY = struct.pack(">qHH", OBJECT, 0, 0)
APPROACH = (-6, 16, 0)
# The skull sign conceals the nearest floor south of the control. Keep
# Womewo's tile clear and use the open aisle east of the speaker instead.
EXPERIMENT_CELLS = ((-3, 16, 0), (-3, 17, 0), (-3, 15, 0), (-2, 16, 0))
SCENERY = ((-6, 17, 0), (-5, 17, 0))
CREATION = {1567: 2947, 1569: 2949}
VICTORY = {1567: 2950, 1569: 2951}
CREATURES = {3361: 2692, 3425: 2691, 3426: 2693, 3427: 2690, 3428: 2741}
INGREDIENT_COUNTS = {3361: 25, 3425: 20, 3426: 35, 3427: 35, 3428: 23}
BINDINGS = tuple(f"zwombbit-laboratory-{recipe}" for recipe in CREATURES)


def recognizes(map_id, body):
    return map_id == MAP and type(body) is bytes and body == BODY


def validate_binding(row):
    recipe_id = row["source"]["id"]
    pair = laboratory.RECIPES.get(recipe_id)
    if pair is None:
        raise ValueError("Unknown laboratory encounter recipe")
    quest, _ = pair
    if (
        row["id"] != f"zwombbit-laboratory-{recipe_id}"
        or row["source"] != dict(type=SOURCE_TYPE, id=recipe_id, map_id=MAP, auto=False)
        or (row["quest_id"], row["objective_id"]) != (quest, VICTORY[quest])
        or row["roster"] != [{"reference": CREATURES[recipe_id], "count": 1}]
        or row["native_occupation_ms"] != 0
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["approaches"] != [list(APPROACH)]
        or row["action"]
        != {
            "criterion": f"IsAchievementRunning({quest}) "
            f"and IsAchievementObjectiveComplete({CREATION[quest]}) "
            f"and not IsAchievementObjectiveComplete({VICTORY[quest]}) and not IsHero()",
            "effects": [],
        }
    ):
        raise ValueError("Laboratory encounter differs from its reviewed craft source")


def validate_native_source():
    from wakfu_server import world_static

    actual = world_static._MAPS.get(MAP, {}).get(OBJECT)
    if (
        actual is None
        or actual["type"] != "GenericActivableInteractiveElement"
        or tuple(actual[axis] for axis in ("x", "y", "z")) != (-7, 16, 2)
        or actual["payload_hex"]
        != "02000000000b010000000d0000010251fffffff9000000100002000101010100010000000331383600000000000101"
    ):
        raise ValueError("Laboratory encounter lost its installed control")


def _craft_proof(occupation, recipe_id, output):
    if occupation is None or occupation["recipe_id"] != recipe_id:
        return None
    batch = occupation["batch_count"]
    used = occupation["consumed_items"]
    if (
        type(batch) is not int
        or batch <= 0
        or type(used) is not list
        or not used
        or any(
            type(item) is not dict
            or type(item.get("uid")) is not int
            or item["uid"] <= 0
            or type(item.get("quantity")) is not int
            or item["quantity"] <= 0
            for item in used
        )
        or len({item["uid"] for item in used}) != len(used)
        or sum(item["quantity"] for item in used)
        != INGREDIENT_COUNTS[recipe_id] * batch
        or occupation["products"]
        != [dict(reference=output, quantity=batch, quest_item=True)]
        or not isinstance(occupation["token"], UUID)
    ):
        return None
    return dict(
        token=str(occupation["token"]),
        recipe_id=recipe_id,
        product_reference=output,
        batch_count=batch,
    )


def _eligible_crafts(db, character, recipes, *, token=None):
    restriction = "" if token is None else " AND token=%s"
    args = (
        character["id"],
        character["account_id"],
        MAP,
        laboratory.DEFINITION_ID,
        laboratory.PROFESSION_ID,
        sorted(recipes),
    )
    if token is not None:
        args += (token,)
    # The occupied crafting station, item debits and quest product are the
    # durable proof. Neither a carried item alone nor a client recipe ID is.
    return db.execute(
        "SELECT token,recipe_id,batch_count,consumed_items,products "
        "FROM craft_occupations WHERE character_id=%s AND account_id=%s "
        "AND map_id=%s AND instance_id=0 AND definition_id=%s AND profession_id=%s "
        "AND recipe_id=ANY(%s) AND state='completed' AND finished_at IS NOT NULL"
        + restriction
        + " ORDER BY finished_at DESC,token DESC",
        args,
    ).fetchall()


def validate_retained_craft(db, character, row, receipt, *, require_product=True):
    from wakfu_server import quest_inventory

    from . import source_quest_encounters as source

    if (
        receipt.get("schema") != source.SCHEMA
        or receipt.get("owner") != character["id"]
        or receipt.get("binding") != row["id"]
        or receipt.get("source_sha256") != source._source_digest(row)
        or receipt.get("group_key", [])[:2] != [MAP, 0]
        or (character["map_id"], character["instance_id"]) != (MAP, 0)
    ):
        raise ValueError("Laboratory encounter belongs to another craft or scene")
    recipe_id = row["source"]["id"]
    _, output = laboratory.RECIPES[recipe_id]
    proof = receipt.get("craft_receipt")
    try:
        token = UUID(proof["token"])
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError("Laboratory encounter lacks its owned craft receipt") from None
    occupations = _eligible_crafts(db, character, (recipe_id,), token=token)
    if (
        len(occupations) != 1
        or _craft_proof(occupations[0], recipe_id, output) != proof
    ):
        raise ValueError("Laboratory encounter lost its paid craft")
    if require_product:
        owned = dict(character, quest_items=quest_inventory.load(db, character["id"]))
        if quest_inventory.quantity(owned, (output,)) < 1:
            raise ValueError("Laboratory encounter lost its personal product")
    return proof


def interact(db, store, groups, character, body):
    """Select one retained craft and publish only this owner's living creature."""
    from wakfu_server import world_static, quest_inventory
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.ecology_feedback import information

    from . import source_quest_encounters as source

    if not recognizes(character.get("map_id"), body):
        raise ValueError("Unknown laboratory control")
    validate_native_source()
    world_static.interaction(character, body)
    if (
        tuple(character[axis] for axis in ("x", "y", "z")) != APPROACH
        or APPROACH not in published_geometry(MAP).cells
    ):
        raise ValueError("Stand at the native laboratory control")
    passive = dict(handled=False, character=character, packets=[], target=None)
    state = storage.load_locked(db, character["id"])
    rows = {
        row["source"]["id"]: row
        for row in source._all_bindings()
        if row["source"]["type"] == SOURCE_TYPE
        and row["quest_id"] in state["running"]
        and CREATION[row["quest_id"]] in state["objectives"]
        and row["objective_id"] not in state["objectives"]
        and source._publication(db, row) is not None
    }
    if not rows:
        return passive
    if source._hero(db, character):
        raise ValueError("The experiment belongs to the character who crafted it")
    keys = {source._spawn_key(row): row for row in rows.values()}
    existing = db.execute(
        "SELECT event_key,payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=ANY(%s) "
        "ORDER BY created_at DESC,event_key DESC LIMIT 1",
        (character["id"], list(keys)),
    ).fetchone()
    if existing is not None:
        row, receipt = keys[existing["event_key"]], existing["payload"]
        validate_retained_craft(db, character, row, receipt)
        if source._eligible(db, store, character, row) is None:
            return passive
        result = source._finish_action(db, store, groups, character, row)
    else:
        recipes = {
            recipe
            for recipe in rows
            if quest_inventory.quantity(character, (laboratory.RECIPES[recipe][1],)) > 0
        }
        if not recipes:
            return passive
        for occupation in _eligible_crafts(db, character, recipes):
            recipe = occupation["recipe_id"]
            row = rows[recipe]
            proof = _craft_proof(occupation, recipe, laboratory.RECIPES[recipe][1])
            if proof is not None and source._eligible(db, store, character, row):
                receipt = source._spawn(
                    db, store, groups, character, row, craft_receipt=proof
                )
                result = source._encounter_result(
                    character, row, receipt, receipt["members"]
                )
                break
        else:
            return passive
    result["manual_attack"] = True
    result["packets"].append(
        information("Your experiment is ready. Approach the creature and challenge it.")
    )
    return result


def settle(db, store, character, row, fight, receipt, original, *, operator_victory):
    from wakfu_server import dungeon_entry_payment, quest_inventory

    from . import source_quest_encounters as source

    proof = validate_retained_craft(db, character, row, receipt, require_product=False)
    packets = source._advance(
        db,
        store,
        character,
        row,
        event_key=f"quest-source-victory:{row['id']}",
        evidence=dict(
            schema=source.SCHEMA,
            kind=(
                "administrative_laboratory_experiment_victory"
                if operator_victory
                else "genuine_laboratory_experiment_victory"
            ),
            fight_id=fight.id,
            group_key=receipt["group_key"],
            owner=character["id"],
            craft_receipt=proof,
            original_actor_ids=sorted(original),
        ),
    )
    if packets:
        before = dict(character, quest_items=quest_inventory.load(db, character["id"]))
        dungeon_entry_payment.consume(
            db, (character["id"],), proof["product_reference"], 1
        )
        current = dict(character, quest_items=quest_inventory.load(db, character["id"]))
        packets.extend(quest_inventory.changes(before, current))
    return packets
