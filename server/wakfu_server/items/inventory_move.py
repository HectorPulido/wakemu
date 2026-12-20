"""Native12804 minimal-item transfer; client performs the visual move first."""

from wakfu_server import native_catalog as protocol_catalog
from wakfu_server.paths import DATA_ROOT
import struct
import json
from pathlib import Path
from .inventory_items import _lease

STACKS = {
    entry["reference"]: entry
    for entry in protocol_catalog.load(DATA_ROOT / "item-stack-rules.json")["items"]
}

# Plain unidentified equipment retains native stack capacity. Identification
# and build selection split one owned unit at their existing boundaries.
ACQUISITION_STACKS = STACKS


class EquippedTransferError(ValueError):
    """An ownership transfer requires removing a selected equipment unit."""

    feedback_kind = "equipped_item"


def decode(body):
    if len(body) not in (27, 37):
        raise ValueError("Invalid native item transfer length")
    uid, destination, source, position, split = struct.unpack_from(">qqqhB", body)
    if (
        uid <= 0
        or destination <= 0
        or source <= 0
        or position < -1
        or split not in (0, 1)
    ):
        raise ValueError("Invalid native item transfer fields")
    if len(body) != 27 + 10 * split:
        raise ValueError("Invalid native item split payload")
    clone, quantity = struct.unpack_from(">qh", body, 27) if split else (None, None)
    if split and (clone <= 0 or clone == uid or quantity <= 0 or position < 0):
        raise ValueError("Invalid partial transfer identity or quantity")
    return dict(
        uid=uid,
        destination=destination,
        source=source,
        position=position,
        clone_uid=clone,
        quantity=quantity,
    )


def transfer(store, account_id, generation, character_id, body):
    request = decode(body)
    with store.connection() as db:
        _lease(store, db, account_id, generation, character_id)
        clone = request["clone_uid"]
        if clone is not None:
            reservation = db.execute(
                "SELECT * FROM inventory_reserved_uids WHERE uid=%s AND account_id=%s AND generation=%s AND character_id=%s",
                (clone, account_id, generation, character_id),
            ).fetchone()
            if reservation is None:
                raise ValueError("Partial item UID was not reserved by this session")
            if reservation["used_request"] is not None:
                if bytes(reservation["used_request"]) != body:
                    raise ValueError(
                        "Reserved item UID already consumed by another request"
                    )
                return dict(
                    character=store.character(account_id, character_id, db),
                    packets=[],
                    applied=False,
                )
        item = db.execute(
            "SELECT * FROM inventory_items WHERE uid=%s FOR UPDATE",
            (request["uid"],),
        ).fetchone()
        destination = db.execute(
            "SELECT * FROM inventory_containers WHERE uid=%s FOR UPDATE",
            (request["destination"],),
        ).fetchone()
        source = db.execute(
            "SELECT * FROM inventory_containers WHERE uid=%s FOR UPDATE",
            (request["source"],),
        ).fetchone()
        if (
            item is None
            or source is None
            or destination is None
            or item["character_id"] != source["character_id"]
            or item["container"] != source["uid"]
            or source["kind"] not in (0, 1, 2, 3)
            or destination["kind"] not in (0, 1, 2, 3)
        ):
            raise ValueError("Foreign item/container or unsupported container type")
        owners = {source["character_id"], destination["character_id"]}
        allowed = {character_id}
        allowed.update(
            row["character_id"]
            for row in db.execute(
                "SELECT h.character_id FROM account_hero_slots h "
                "JOIN account_hero_rosters r USING(account_id) "
                "WHERE h.account_id=%s AND r.leader_id=%s FOR UPDATE OF h,r",
                (account_id, character_id),
            )
        )
        if not owners <= allowed:
            raise ValueError("Inventory transfer requires the active owned hero roster")
        owned_characters = {}
        for owner in sorted(owners):
            if (
                db.execute(
                    "SELECT id FROM characters WHERE id=%s AND account_id=%s FOR UPDATE",
                    (owner, account_id),
                ).fetchone()
                is None
            ):
                raise ValueError("Foreign inventory transfer owner")
            owned_characters[owner] = store.character(account_id, owner, db)
        cross_owner = source["character_id"] != destination["character_id"]
        if cross_owner:
            if item.get("instance_custody_id") is not None:
                raise ValueError("Temporary dungeon tools must stay with their owner")
            from wakfu_server.wire import proto_fields

            for owned in owned_characters.values():
                for build in owned["builds"].values():
                    for tag, value in proto_fields(bytes.fromhex(build["equipment"])):
                        if (
                            tag == 10
                            and dict(proto_fields(value)).get(8) == item["uid"]
                        ):
                            raise EquippedTransferError(
                                "Desequip the selected unit before transferring ownership"
                            )
            if (
                db.execute(
                    "SELECT 1 FROM player_exchange_items i JOIN player_exchanges e ON e.id=i.exchange_id "
                    "WHERE i.uid=%s AND e.state IN ('invitation','active') LIMIT 1",
                    (item["uid"],),
                ).fetchone()
                is not None
            ):
                raise ValueError("Offered item cannot change inventory owner")
        rule = STACKS.get(item["reference"])
        if rule is None or not 1 <= item["quantity"] <= rule.get(
            "native_maximum", rule["maximum"]
        ):
            raise ValueError(
                "Unknown native item stack rule or oversized owned quantity"
            )
        quantity = item["quantity"] if clone is None else request["quantity"]
        if clone is not None and quantity >= item["quantity"]:
            raise ValueError("Partial transfer must leave an owned source remainder")
        position = request["position"]
        if position == -1:
            occupied = {
                entry["slot"]
                for entry in db.execute(
                    "SELECT slot FROM inventory_items WHERE container=%s",
                    (destination["uid"],),
                )
            }
            position = next(
                (
                    index
                    for index in range(destination["capacity"])
                    if index not in occupied
                ),
                -1,
            )
        if not 0 <= position < destination["capacity"]:
            raise ValueError("Inventory destination full or outside capacity")
        other = db.execute(
            "SELECT * FROM inventory_items WHERE container=%s AND slot=%s",
            (destination["uid"], position),
        ).fetchone()
        if cross_owner and other is not None:
            if other.get("instance_custody_id") is not None:
                raise ValueError("Temporary dungeon tools must stay with their owner")
            for owned in owned_characters.values():
                for build in owned["builds"].values():
                    for tag, value in proto_fields(bytes.fromhex(build["equipment"])):
                        if (
                            tag == 10
                            and dict(proto_fields(value)).get(8) == other["uid"]
                        ):
                            raise EquippedTransferError(
                                "Desequip the destination unit before exchanging ownership"
                            )
            if (
                db.execute(
                    "SELECT 1 FROM player_exchange_items i JOIN player_exchanges e ON e.id=i.exchange_id "
                    "WHERE i.uid=%s AND e.state IN ('invitation','active') LIMIT 1",
                    (other["uid"],),
                ).fetchone()
                is not None
            ):
                raise ValueError("Offered destination cannot change inventory owner")
        unit_ids = [item["uid"]] + ([] if other is None else [other["uid"]])
        bindings = {
            row["uid"]: dict(row)
            for row in db.execute(
                "SELECT * FROM inventory_item_bindings WHERE uid=ANY(%s)", (unit_ids,)
            )
        }
        recycling = {
            row["uid"]: dict(row)
            for row in db.execute(
                "SELECT * FROM inventory_item_recycling_state WHERE uid=ANY(%s)",
                (unit_ids,),
            )
        }
        if cross_owner:
            from wakfu_server.exchange_rules import ITEMS

            for unit in (item,) if other is None else (item, other):
                definition = ITEMS.get(str(unit["reference"]), {})
                template = definition.get("binding_template", {})
                scope = template.get("enum")
                binding = bindings.get(unit["uid"], {})
                if binding.get("binding_type") is not None:
                    from .item_binding import validate_override

                    override = validate_override(binding["binding_type"])
                    scope = (
                        "NOT_BOUND"
                        if override == 0
                        else (
                            "BOUND_ON_PICKUP_TO_ACCOUNT"
                            if override in (4, 8)
                            else (
                                "BOUND_ON_EQUIP_TO_ACCOUNT"
                                if override in (3, 7)
                                else (
                                    "BOUND_ON_PICKUP_TO_CHARACTER"
                                    if override in (2, 6)
                                    else "BOUND_ON_EQUIP_TO_CHARACTER"
                                )
                            )
                        )
                    )
                initial_bound = template.get("default_eKo")
                if binding.get("binding_type") is not None:
                    initial_bound = False
                persisted_bound = binding.get("bound", False)
                if (
                    type(initial_bound) is not bool
                    or type(persisted_bound) is not bool
                    or scope
                    not in (
                        "NOT_BOUND",
                        "BOUND_ON_EQUIP_TO_CHARACTER",
                        "BOUND_ON_PICKUP_TO_CHARACTER",
                        "BOUND_ON_EQUIP_TO_ACCOUNT",
                        "BOUND_ON_PICKUP_TO_ACCOUNT",
                    )
                    or (initial_bound or persisted_bound)
                    and scope
                    not in (
                        "BOUND_ON_EQUIP_TO_ACCOUNT",
                        "BOUND_ON_PICKUP_TO_ACCOUNT",
                    )
                ):
                    raise ValueError("Character-bound item cannot change hero owner")
        socketed = {
            row["uid"]
            for row in db.execute(
                "SELECT uid FROM inventory_item_shards WHERE uid=ANY(%s)",
                ([item["uid"]] + ([] if other is None else [other["uid"]]),),
            )
        }
        if clone is not None and item["uid"] in socketed:
            raise ValueError("Socketed item cannot be split")
        if other is not None and other["uid"] == item["uid"]:
            if clone is not None:
                raise ValueError("Cannot split item into itself")
            return dict(
                character=store.character(account_id, character_id, db),
                packets=[],
                applied=False,
            )
        companion_info = db.execute(
            "SELECT uid FROM inventory_item_companions WHERE uid=ANY(%s)",
            (unit_ids,),
        ).fetchall()
        if companion_info and (
            clone is not None
            or (other is not None and other["reference"] == item["reference"])
        ):
            raise ValueError(
                "Unlinked companions are distinct native XP units and cannot merge or split"
            )
        merge = (
            other is not None
            and other["reference"] == item["reference"]
            and rule["minimal_mergeable"]
        )
        use_counters = list(
            db.execute(
                "SELECT source_uid,next_use FROM random_item_use_counters "
                "WHERE source_uid=ANY(%s) ORDER BY source_uid FOR UPDATE",
                (unit_ids,),
            )
        )
        if merge and use_counters:
            # Random outcomes are bound to physical UID plus its durable
            # cursor. Merging would discard one identity even for equal cursors.
            raise ValueError("Random-use item identities cannot be merged")
        if other is not None and not merge and clone is not None:
            raise ValueError("Native partial transfer cannot swap incompatible items")
        if merge:
            if socketed:
                raise ValueError("Socketed items cannot be merged")
            from .item_appearance import hydrate as hydrate_appearances

            appearances = hydrate_appearances(db, [dict(item), dict(other)])
            if appearances[0].get("appearance_ref", 0) != appearances[1].get(
                "appearance_ref", 0
            ):
                raise ValueError("Native item appearances differ; units cannot merge")
            from .inventory_elements import hydrate, masks

            source_item, target_item = hydrate(db, [dict(item), dict(other)])
            if masks(source_item) != masks(target_item):
                raise ValueError("Native element selections differ; units cannot merge")
            for metadata in (bindings, recycling):
                states = [
                    {
                        key: value
                        for key, value in metadata.get(unit["uid"], {}).items()
                        if key != "uid"
                    }
                    for unit in (item, other)
                ]
                if states[0] != states[1]:
                    raise ValueError(
                        "Native item binding/recycling states differ; units cannot merge"
                    )
            if (
                other["character_id"] != destination["character_id"]
                or not 1 <= other["quantity"] <= rule["maximum"]
            ):
                raise ValueError("Invalid destination stack ownership or quantity")
            # A minimal build selects individual units; a merge must not leave
            # persisted selection references dangling or turn one unit into a stack.
            from wakfu_server.wire import proto_fields

            builds = [
                build
                for owned in owned_characters.values()
                for build in owned["builds"].values()
            ]
            for build in builds:
                for tag, value in proto_fields(bytes.fromhex(build["equipment"])):
                    if tag == 10 and dict(proto_fields(value)).get(8) in (
                        item["uid"],
                        other["uid"],
                    ):
                        raise ValueError(
                            "Desequip the selected unit before merging its stack"
                        )
            moved = min(quantity, rule["maximum"] - other["quantity"])
            db.execute(
                "UPDATE inventory_items SET quantity=quantity+%s WHERE uid=%s",
                (moved, other["uid"]),
            )
            if moved == item["quantity"]:
                db.execute("DELETE FROM inventory_items WHERE uid=%s", (item["uid"],))
            else:
                db.execute(
                    "UPDATE inventory_items SET quantity=quantity-%s WHERE uid=%s",
                    (moved, item["uid"]),
                )
        elif other is not None:
            # Both native containers are ordinary bags: exchange their two
            # owned records without ever exposing a duplicate UNIQUE slot.
            db.execute(
                "UPDATE inventory_items SET slot=32767 WHERE uid=%s", (item["uid"],)
            )
            db.execute(
                "UPDATE inventory_items SET character_id=%s,container=%s,slot=%s WHERE uid=%s",
                (source["character_id"], source["uid"], item["slot"], other["uid"]),
            )
            db.execute(
                "UPDATE inventory_items SET character_id=%s,container=%s,slot=%s WHERE uid=%s",
                (
                    destination["character_id"],
                    destination["uid"],
                    position,
                    item["uid"],
                ),
            )
        elif clone is not None:
            db.execute(
                "UPDATE inventory_items SET quantity=quantity-%s WHERE uid=%s",
                (quantity, item["uid"]),
            )
            db.execute(
                "INSERT INTO inventory_items(uid,character_id,reference,quantity,container,slot) VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    clone,
                    destination["character_id"],
                    item["reference"],
                    quantity,
                    destination["uid"],
                    position,
                ),
            )
        else:
            db.execute(
                "UPDATE inventory_items SET character_id=%s,container=%s,slot=%s WHERE uid=%s",
                (
                    destination["character_id"],
                    destination["uid"],
                    position,
                    item["uid"],
                ),
            )
        if clone is not None:
            from .inventory_elements import copy as copy_elements

            if not merge:
                copy_elements(db, item["uid"], clone)
                from .item_appearance import copy as copy_appearance

                copy_appearance(db, item["uid"], clone)
                db.execute(
                    "INSERT INTO inventory_item_bindings(uid,bound,template_reference,binding_type) "
                    "SELECT %s,bound,template_reference,binding_type FROM inventory_item_bindings WHERE uid=%s",
                    (clone, item["uid"]),
                )
                db.execute(
                    "INSERT INTO inventory_item_recycling_state(uid,unidentified,socketed) "
                    "SELECT %s,unidentified,socketed FROM inventory_item_recycling_state WHERE uid=%s",
                    (clone, item["uid"]),
                )
                db.execute(
                    "INSERT INTO random_item_use_counters(source_uid,next_use) "
                    "SELECT %s,next_use FROM random_item_use_counters WHERE source_uid=%s",
                    (clone, item["uid"]),
                )
            db.execute(
                "UPDATE inventory_reserved_uids SET used_request=%s WHERE uid=%s",
                (body, clone),
            )
        # biB/flW updated the client before cpR was sent: duplicate12471 would
        # trigger inventory duplication. Persistence needs no success mutation.
        return dict(
            character=store.character(account_id, character_id, db),
            affected_characters=tuple(sorted(owners)),
            packets=[],
            applied=True,
        )


def synchronization(character):
    from .inventory import bags

    # eHf.BAGS (ordinal 35) selects only eHe.BAGS. cwY13713/chK
    # passes the remainder to eHd.ew, whose first byte is a format ID.
    return 13713, struct.pack(">qB", character["id"], 35) + bags(character)


def reload_inventory(store, account_id, character, *, saved=None):
    """Refresh committed inventory without replacing live combat/map state."""
    if saved is None:
        saved = store.character(account_id, character["id"])
    return dict(
        character,
        inventory_containers=saved["inventory_containers"],
        quest_items=saved["quest_items"],
        inventory_items=saved["inventory_items"],
    )
