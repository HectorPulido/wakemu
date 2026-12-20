"""Native flora request and stage-specific action authorization.

This module does not infer yield, XP or stage transitions from client metadata.
The occupation coordinator owns location, leases and reward transactions.
"""

from copy import deepcopy
import struct
import uuid
from datetime import timedelta
from psycopg.types.json import Jsonb
from wakfu_server.objectives import lenaldix_expedition

from .planting import RESOURCES
from .wire import proto_fields
from .inventory_items import _lease


class HarvestNotReady(ValueError):
    """A valid occupation must wait for its authoritative completion time."""

    def __init__(self, completes_at):
        self.completes_at = completes_at
        super().__init__("Resource harvest completed before duration")


def decode_result(body):
    if len(body) != 3:
        raise ValueError("Invalid resource occupation result")
    result, kind = struct.unpack(">Bh", body)
    if kind != 3 or result not in (2, 3):
        raise ValueError("Unsupported resource occupation result")
    return result


def start_packet(character, resource, rule):
    """cyJ12230/chT type3, verified against successful native captures.

    ivx is the occupation duration in milliseconds (a long). The capture's
    status2 starts a normal, non-cooperative collection with modifier0.
    """
    actor_id = character["id"]
    profession = rule["profession_id"]
    duration = rule["duration_ms"]
    action_id = rule["action_id"]
    if (
        type(actor_id) is not int
        or not 0 < actor_id < 2**63
        or type(profession) is not int
        or not 0 <= profession < 128
        or type(duration) is not int
        or not 0 <= duration < 2**63
        or type(action_id) is not int
        or not 0 < action_id < 2**31
        or any(
            type(resource[k]) is not int or not -(2**31) <= resource[k] < 2**31
            for k in ("x", "y")
        )
    ):
        raise ValueError("Invalid resource occupation start")
    return 12230, struct.pack(
        ">BhqqBiiBiBdi",
        1,
        3,
        actor_id,
        duration,
        2,
        resource["x"],
        resource["y"],
        profession,
        action_id,
        1,
        0.0,
        0,
    )


def decode_request(body):
    fields = list(proto_fields(body))
    if len(fields) != 3 or {tag for tag, _ in fields} != {8, 16, 24}:
        raise ValueError("Invalid resource harvest protobuf")
    values = dict(fields)
    action = values[8]
    if type(action) is not int or not 0 < action < 2**31:
        raise ValueError("Invalid resource harvest action")

    def coordinate(value):
        # zg uses signed int32 protobuf fields. Negative values may have
        # the native ten-byte sign extension rather than five-byte encoding.
        if type(value) is not int or not 0 <= value < 2**64:
            raise ValueError("Invalid resource harvest coordinate")
        if value >= 2**63:
            value -= 2**64
        elif 2**31 <= value < 2**32:
            value -= 2**32
        if not -(2**31) <= value < 2**31:
            raise ValueError("Invalid resource harvest coordinate")
        return value

    return dict(action_id=action, x=coordinate(values[16]), y=coordinate(values[24]))


def action(resource_reference, stage, action_id):
    if any(type(v) is not int for v in (resource_reference, stage, action_id)):
        raise ValueError("Invalid resource action identity")
    definition = RESOURCES.get(resource_reference)
    if definition is None or definition["monster_resource"]:
        raise ValueError("Unknown vegetal resource")
    if stage == 16:
        raise ValueError("Resource stage is not harvestable")
    step = next(
        (s for s in definition["stage_definitions"] if s["stage_id"] == stage),
        None,
    )
    native = (
        None
        if step is None
        else next((a for a in step["actions"] if a["action_id"] == action_id), None)
    )
    if native is None:
        raise ValueError("Action does not belong to this resource stage")
    return deepcopy(native)


def _cut_signature(rule):
    """Only destructive herbalist cuts can survive a stale menu."""
    native = rule["raw_getters"]
    if (
        rule["profession_id"] != 72
        or rule["criteria"].strip()
        or rule["item_reference"] <= 0
        or native["csN"] != 3
        or native["cvF"] != 0
        or not native["csR"]
    ):
        return None
    # cvK and cmI vary with maturity. Keep the current stage's actual values
    # and require every other field, including all products and costs, to match.
    return {
        **rule,
        "action_id": None,
        "raw_getters": {k: v for k, v in native.items() if k not in ("cvK", "cmI")},
    }


def _grown_cut(db, resource, stage, rule, *, entered_at=None):
    """Follow the configured growth path, never a harvest or a reverse transition."""
    signature = _cut_signature(rule)
    current = resource["stage"]
    if signature is None or stage >= current:
        return None
    reference = resource["resource_reference"]
    steps = RESOURCES[reference]["stage_definitions"]
    for edge in db.execute(
        "SELECT from_stage,to_stage,delay_ms FROM resource_growth_transitions "
        "WHERE resource_reference=%s AND from_stage>=%s AND from_stage<%s "
        "AND probability>0 ORDER BY from_stage",
        (reference, stage, current),
    ):
        if edge["from_stage"] != stage:
            continue
        stage = edge["to_stage"]
        matches = [
            candidate
            for step in steps
            if step["stage_id"] == stage
            for candidate in step["actions"]
            if _cut_signature(candidate) == signature
        ]
        if len(matches) != 1:
            return None
        if entered_at is not None:
            entered_at += edge["delay_ms"]
        if stage == current:
            if entered_at is not None and entered_at != resource["creation_time"]:
                return None
            return deepcopy(matches[0])
    return None


def _requested_rule(db, resource, action_id):
    reference, stage = resource["resource_reference"], resource["stage"]
    try:
        return action(reference, stage, action_id)
    except ValueError:
        definition = RESOURCES.get(reference)
        if not definition or definition["monster_resource"] or stage == 16:
            raise
        origins = [
            (step["stage_id"], rule)
            for step in definition["stage_definitions"]
            for rule in step["actions"]
            if rule["action_id"] == action_id
        ]
        if len(origins) == 1:
            current = _grown_cut(db, resource, *origins[0])
            if current is not None:
                return current
        raise


def authorize(rule, *, profession_id, profession_level):
    if (
        type(profession_id) is not int
        or profession_id != rule["profession_id"]
        or type(profession_level) is not int
        or profession_level < rule["minimum_level"]
    ):
        raise ValueError("Resource harvest profession requirement not met")
    if rule["criteria"].strip():
        raise ValueError("Resource harvest criteria require authoritative evaluation")
    return rule


def _lock_owned_scope(db, resource):
    from wakfu_server import quest_resource_slots

    if quest_resource_slots.lock_scope(db, resource):
        return
    from wakfu_server import dungeon_resource_obstacles

    if not dungeon_resource_obstacles.lock_scope(db, resource):
        from wakfu_server.objectives.environmental_resource_actions import lock_scope

        lock_scope(db, resource)


def _authorize_owned_action(
    store, db, account_id, generation, character, resource, rule
):
    from wakfu_server import misty_isle_fruit_harvest

    if rule["action_id"] == misty_isle_fruit_harvest.ACTION:
        return misty_isle_fruit_harvest.authorize(db, store, character, resource, rule)
    if rule["profession_id"] == 0:
        from wakfu_server import quest_resource_slots

        owned = quest_resource_slots.authorize(
            db, store, account_id, generation, character, resource, rule
        )
        if owned is not None:
            return owned
        from wakfu_server import dungeon_resource_obstacles

        owned = dungeon_resource_obstacles.authorize(
            db, store, account_id, generation, character, resource, rule
        )
        if owned is not None:
            return owned
        from wakfu_server.objectives.environmental_resource_actions import (
            authorize_action,
        )

        return authorize_action(
            db,
            store=store,
            account_id=account_id,
            generation=generation,
            character=character,
            resource=resource,
            rule=rule,
        )
    from .profession_store import stored_level

    profession = stored_level(db, account_id, rule["profession_id"])
    if profession is None:
        raise ValueError("Resource harvest profession is unlearned")
    authorize(rule, profession_id=rule["profession_id"], profession_level=profession)
    return None


def prepare(
    store,
    account_id,
    generation,
    character_id,
    body,
    *,
    reachable,
    location_context=None,
):
    """Resolve the target from leased SQL state, never supplied client metadata.

    This read snapshot does not reserve the cell or grant a harvest. Completion
    must lock and compare the resource again before applying its transaction.
    """
    request = decode_request(body)
    with store.connection() as db:
        _lease(store, db, account_id, generation, character_id)
        character = store.character(account_id, character_id, db)
        if location_context is not None:
            character = location_context(character)
        resource = db.execute(
            "SELECT * FROM planted_resources WHERE map_id=%s AND instance_id=%s "
            "AND x=%s AND y=%s",
            (character["map_id"], character["instance_id"], request["x"], request["y"]),
        ).fetchone()
        if resource is None:
            raise ValueError("Resource harvest target is unavailable")
        resource = dict(resource)
        rule = _requested_rule(db, resource, request["action_id"])
        _authorize_owned_action(
            store, db, account_id, generation, character, resource, rule
        )
    if reachable(character, resource) is not True:
        raise ValueError("Resource harvest target is unreachable")
    return dict(character=character, resource=resource, request=request, rule=rule)


def reserve(store, account_id, generation, prepared, *, location_context=None):
    """Lock the same plant and bind the occupation to its current native action."""
    character_id = prepared["character"]["id"]
    expected = prepared["resource"]
    rule = prepared["rule"]
    now = store.now()
    token = uuid.uuid4().hex
    with store.connection() as db:
        _lease(store, db, account_id, generation, character_id)
        character = store.character(account_id, character_id, db)
        if location_context is not None:
            character = location_context(character)
        if any(
            character[k] != prepared["character"][k]
            for k in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError("Resource harvest actor moved before reservation")
        setting = db.execute(
            "SELECT value FROM settings WHERE name='resource_harvest_occupation'"
        ).fetchone()
        configuration = None if setting is None else setting["value"]
        if (
            not isinstance(configuration, dict)
            or set(configuration) != {"completion_grace_ms"}
            or type(configuration["completion_grace_ms"]) is not int
            or not 0 < configuration["completion_grace_ms"] <= 60000
        ):
            raise ValueError("Invalid resource occupation policy")
        if rule["profession_id"] == 0:
            _lock_owned_scope(db, expected)
        resource = db.execute(
            "SELECT * FROM planted_resources WHERE resource_uid=%s FOR UPDATE",
            (expected["resource_uid"],),
        ).fetchone()
        if resource is None:
            raise ValueError("Resource changed before harvest reservation")
        if _requested_rule(db, expected, prepared["request"]["action_id"]) != rule:
            raise ValueError("Resource harvest action changed before reservation")
        if dict(resource) != expected:
            # Growth changes only these two fields. A replacement, relocation
            # or stage reset cannot inherit this character's prior reach check.
            if (
                dict(
                    expected,
                    stage=resource["stage"],
                    creation_time=resource["creation_time"],
                )
                != resource
            ):
                raise ValueError("Resource changed before harvest reservation")
            rule = _grown_cut(
                db,
                resource,
                expected["stage"],
                rule,
                entered_at=expected["creation_time"],
            )
            if rule is None:
                raise ValueError("Resource changed before harvest reservation")
            expected = dict(resource)
        environmental_action = _authorize_owned_action(
            store, db, account_id, generation, character, resource, rule
        )
        db.execute(
            "DELETE FROM resource_harvest_occupations "
            "WHERE (resource_uid=%s OR character_id=%s) AND "
            "(expires_at<=%s OR (character_id=%s AND generation<>%s))",
            (expected["resource_uid"], character_id, now, character_id, generation),
        )
        if db.execute(
            "SELECT 1 FROM resource_harvest_occupations "
            "WHERE resource_uid=%s OR character_id=%s",
            (expected["resource_uid"], character_id),
        ).fetchone():
            raise ValueError("Resource harvest occupation busy")
        if environmental_action is not None:
            effective_duration = rule["duration_ms"]
        else:
            from wakfu_server.profession_consumable_modifiers import (
                modifiers,
                duration_ms,
            )
            from wakfu_server.native_world_context import is_battleground

            speed = modifiers(
                store,
                db,
                character_id,
                rule["profession_id"],
                generation=generation,
                is_battleground=is_battleground(character["map_id"]),
            )["collect_speed"]
            effective_duration = duration_ms(rule["duration_ms"], speed)
        due = now + timedelta(milliseconds=effective_duration)
        expiry = due + timedelta(milliseconds=configuration["completion_grace_ms"])
        db.execute(
            "INSERT INTO resource_harvest_occupations "
            "(resource_uid,token,account_id,generation,character_id,action_id,"
            "started_at,completes_at,expires_at,resource_snapshot,"
            "actor_map_id,actor_instance_id,actor_x,actor_y,actor_z) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                expected["resource_uid"],
                token,
                account_id,
                generation,
                character_id,
                rule["action_id"],
                now,
                due,
                expiry,
                Jsonb(expected),
                character["map_id"],
                character["instance_id"],
                character["x"],
                character["y"],
                character["z"],
            ),
        )
    return dict(
        token=token,
        resource_uid=expected["resource_uid"],
        character_id=character_id,
        account_id=account_id,
        generation=generation,
        action_id=rule["action_id"],
        duration_ms=effective_duration,
        completes_at=due,
        expires_at=expiry,
    )


def validate_actor_position(character, occupation):
    """Reject completion after movement, including instance and elevation.

    Call with the character loaded under the completion transaction's lease.
    The durable reservation supplies every expected coordinate.
    """
    for key in ("map_id", "instance_id", "x", "y", "z"):
        if character[key] != occupation["actor_" + key]:
            raise ValueError("Resource harvest actor moved during occupation")


def cancel(store, ticket):
    """An expired session may release its ticket, never a replacement ticket."""
    with store.connection() as db:
        row = db.execute(
            "DELETE FROM resource_harvest_occupations WHERE resource_uid=%s "
            "AND token=%s AND account_id=%s AND generation=%s AND character_id=%s "
            "RETURNING token",
            tuple(
                ticket[k]
                for k in (
                    "resource_uid",
                    "token",
                    "account_id",
                    "generation",
                    "character_id",
                )
            ),
        ).fetchone()
    return row is not None


def pending(store, account_id, generation, character_id):
    """Find this generation's durable occupation after reopening storage.

    A replacement login cannot take over the previous generation's ticket.
    """
    with store.connection() as db:
        _lease(store, db, account_id, generation, character_id)
        row = db.execute(
            "SELECT * FROM resource_harvest_occupations "
            "WHERE account_id=%s AND generation=%s AND character_id=%s",
            (account_id, generation, character_id),
        ).fetchone()
    return None if row is None else dict(row)


def complete(store, ticket, body, *, location_context=None, on_dungeon_unlocked=None):
    """Commit a successful flora occupation and its rewards exactly once.

    Catalog cvF is an explicit local transition policy, supported by captured
    examples, not a claim about all official transition rules. A quest product
    can replace the primary product only through a qualified native draw.
    """
    result = decode_result(body)
    account, generation, actor = (
        ticket[k] for k in ("account_id", "generation", "character_id")
    )
    token = ticket["token"]
    if type(token) is not str or not 1 <= len(token) <= 128:
        raise ValueError("Invalid resource harvest identity")
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
        _lease(store, db, account, generation, actor)
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("resource-harvest:" + token,),
        )
        previous = db.execute(
            "SELECT * FROM resource_harvest_receipts WHERE token=%s", (token,)
        ).fetchone()
        if previous is not None:
            if any(
                previous[k] != ticket[k]
                for k in ("account_id", "character_id", "resource_uid", "action_id")
            ):
                raise ValueError("Foreign resource harvest receipt")
            return dict(applied=False, packets=[], world_packets=[])
        occupation = db.execute(
            "SELECT * FROM resource_harvest_occupations WHERE token=%s",
            (token,),
        ).fetchone()
        if occupation is None:
            return dict(applied=False, packets=[], world_packets=[])
        if any(
            occupation[k] != ticket[k]
            for k in (
                "account_id",
                "generation",
                "character_id",
                "resource_uid",
                "action_id",
            )
        ):
            raise ValueError("Foreign resource harvest occupation")
        if result != 3:
            snapshot = occupation["resource_snapshot"]
            snapshot_rule = action(
                snapshot["resource_reference"],
                snapshot["stage"],
                occupation["action_id"],
            )
            if snapshot_rule["profession_id"] == 0:
                # Own scope before locking the occupation or resource rows.
                _lock_owned_scope(db, snapshot)
        locked_occupation = db.execute(
            "SELECT * FROM resource_harvest_occupations WHERE token=%s FOR UPDATE",
            (token,),
        ).fetchone()
        if locked_occupation is None:
            return dict(applied=False, packets=[], world_packets=[])
        if dict(locked_occupation) != dict(occupation):
            raise ValueError("Resource harvest occupation changed before completion")
        occupation = locked_occupation
        if result == 3:
            db.execute(
                "DELETE FROM resource_harvest_occupations WHERE token=%s", (token,)
            )
            return dict(applied=False, packets=[], world_packets=[])
        now = store.now()
        if now < occupation["completes_at"]:
            raise HarvestNotReady(occupation["completes_at"])
        if now >= occupation["expires_at"]:
            raise ValueError("Resource harvest occupation expired")
        resource = db.execute(
            "SELECT * FROM planted_resources WHERE resource_uid=%s FOR UPDATE",
            (ticket["resource_uid"],),
        ).fetchone()
        if resource is None or dict(resource) != occupation["resource_snapshot"]:
            raise ValueError("Resource changed during harvest occupation")
        character = store.character(account, actor, db)
        if location_context is not None:
            character = location_context(character)
        validate_actor_position(character, occupation)
        rule = action(
            resource["resource_reference"], resource["stage"], occupation["action_id"]
        )
        environmental_action = _authorize_owned_action(
            store, db, account, generation, character, resource, rule
        )
        recovered_seed = False
        from .planting_runtime import state_packet

        if environmental_action is not None:
            stage = environmental_action["destination_stage"]
            packets, product = [], None
            item_reference = 0
            reward, ecology = {"xp": 0}, {}
        else:
            from .profession_store import award
            from .profession_rewards import base_xp
            from .harvest_inventory import grant
            from .planting_runtime import state_packet
            from hashlib import sha256

            setting = db.execute(
                "SELECT value FROM settings WHERE name='resource_harvest_rewards'"
            ).fetchone()
            policy = None if setting is None else setting["value"]
            if (
                not isinstance(policy, dict)
                or set(policy) != {"version", "product_quantity", "stage_policy"}
                or type(policy["version"]) is not int
                or policy["version"] != 1
                or type(policy["product_quantity"]) is not int
                or not 1 <= policy["product_quantity"] <= 32767
                or policy["stage_policy"] != "catalog_cvF"
            ):
                raise ValueError("Invalid resource harvest reward policy")
            stage = rule["raw_getters"]["cvF"]
            if type(stage) is not int or (
                stage != 0
                and stage not in RESOURCES[resource["resource_reference"]]["stages"]
            ):
                raise ValueError("Unsupported resource harvest destination stage")
            from .flora_ecology import change as ecological_change

            ecology = ecological_change(
                db,
                actor,
                dict(resource),
                operation="flora:" + sha256(token.encode()).hexdigest(),
                action="remove" if stage == 0 else "harvest",
            )
            item_reference = rule["item_reference"]
            if rule["profession_id"] == 73:
                from .mining_products import resolve

                item_reference = resolve(db, rule)
            if rule["profession_id"] == 75:
                from .fishing_products import resolve

                item_reference = resolve(db, rule)
            packets = []
            product = None
            if item_reference:
                from wakfu_server.profession_consumable_modifiers import (
                    modifiers,
                    collected_quantity,
                )
                from wakfu_server.native_world_context import is_battleground

                quantity_percent = modifiers(
                    store,
                    db,
                    actor,
                    rule["profession_id"],
                    generation=generation,
                    is_battleground=is_battleground(character["map_id"]),
                )["collect_quantity"]
                quantity = collected_quantity(
                    policy["product_quantity"],
                    quantity_percent,
                    operation=f"flora:{token}:{item_reference}",
                )
                if item_reference == 1734 and resource["map_id"] == 1135:
                    from wakfu_server.achievements import sufokia_golden_api

                    if sufokia_golden_api.selected(
                        db, character, resource, rule, token
                    ):
                        item_reference = sufokia_golden_api.GOLDEN_API
                        quantity, quantity_percent = 1, 0
                if item_reference == 31006 and resource["resource_reference"] == 825:
                    from wakfu_server.achievements import rii_starter_seed

                    recovered_seed = rii_starter_seed.can_recover_from_cut(
                        db, character, resource, rule
                    )
                if recovered_seed:
                    from .harvest_inventory import grant_products

                    product = grant_products(
                        db, character, {item_reference: quantity, 31007: 1}
                    )
                else:
                    product = grant(db, character, item_reference, quantity)
                packets.extend(product["packets"])
            from wakfu_server.territory_bonuses import (
                current_region,
                profession_xp_percent,
            )

            territory = current_region(db, character)
            territory_percent = profession_xp_percent(territory, "harvest")
            reward = award(
                store,
                db,
                account,
                generation,
                actor,
                rule["profession_id"],
                base_xp=base_xp(db, "harvest") if product else 0,
                operation="flora:" + sha256(token.encode()).hexdigest(),
                territory_percent=territory_percent,
                action_category="harvest",
                native_map_id=character["map_id"],
            )
            packets.extend(reward["packets"])
            packets.extend(ecology["packets"])
        dungeon_action = (
            environmental_action is not None
            and environmental_action.get("kind") == "dungeon_resource_obstacle"
        )
        quest_action = (
            environmental_action is not None
            and environmental_action.get("kind") == "quest_resource_slot"
        )
        from wakfu_server import misty_isle_fruit_harvest

        fruit_action = (
            environmental_action is not None
            and environmental_action.get("kind") == misty_isle_fruit_harvest.KIND
        )
        dungeon_group = None
        consumed = []
        quest_products = {}
        if dungeon_action:
            from wakfu_server import dungeon_resource_obstacles

            event, payment_packets, consumed = dungeon_resource_obstacles.apply(
                db, store, character, resource, environmental_action, token
            )
            packets.extend(payment_packets)
            if on_dungeon_unlocked is not None:
                if not callable(on_dungeon_unlocked):
                    raise ValueError("Dungeon resource group callback is invalid")
                dungeon_group = on_dungeon_unlocked(db, resource["instance_id"])
        elif quest_action:
            from wakfu_server import quest_resource_slots

            event = quest_resource_slots.apply(db, store, resource, token)
            drawn = quest_resource_slots.products(
                store,
                db,
                account,
                generation,
                character,
                dict(environmental_action, occupation_token=token),
            )
            if drawn is not None:
                packets.extend(drawn["packets"])
                character = drawn["character"]
                quest_products = drawn["products"]
        elif fruit_action:
            from .harvest_inventory import grant

            # This quest action collects exactly one fruit and leaves the tree
            # at the same stage without restarting its ordinary growth cycle.
            event = dict(resource)
            item_reference, quantity, quantity_percent = rule["item_reference"], 1, 0
            product = grant(db, character, item_reference, quantity)
            packets.extend(product["packets"])
        elif environmental_action is not None:
            from wakfu_server.objectives.environmental_resource_population import retire

            if (
                retire(
                    db,
                    resource["resource_uid"],
                    now_ms=int(now.timestamp() * 1000),
                    reason="interaction",
                )
                is not True
            ):
                raise ValueError("Environmental resource retirement did not commit")
            event = dict(resource, stage=0)
        else:
            # Supersede the prior growth event before changing/removing its target.
            # The world coordinator serializes this with the growth publisher.
            db.execute(
                "DELETE FROM planting_growth_outbox WHERE resource_uid=%s",
                (resource["resource_uid"],),
            )
            # A harvest starts a new growth cycle even when it preserves the UID.
            # Rare-stage decisions are durable within one cycle, not forever: an
            # old accepted/rejected draw must not block regrowth after collecting.
            db.execute(
                "DELETE FROM resource_growth_decisions WHERE resource_uid=%s",
                (resource["resource_uid"],),
            )
            from .resource_domains import is_fish

            if is_fish(resource["resource_reference"]):
                from .fishing_spots import deplete

                deplete(db, resource, now)
            if stage == 0:
                from .resource_domains import is_mineral

                if is_mineral(resource["resource_reference"]):
                    from .mining_veins import deplete

                    deplete(db, resource, now)
                db.execute(
                    "DELETE FROM planted_resources WHERE resource_uid=%s",
                    (resource["resource_uid"],),
                )
                event = dict(resource, stage=0)
            else:
                creation_time = int(store.clock() * 1000)
                db.execute(
                    "UPDATE planted_resources SET stage=%s,creation_time=%s WHERE resource_uid=%s",
                    (stage, creation_time, resource["resource_uid"]),
                )
                event = dict(resource, stage=stage, creation_time=creation_time)
            db.execute(
                "INSERT INTO planting_growth_outbox(resource_uid,resource,group_payload) VALUES(%s,%s,NULL)",
                (resource["resource_uid"], Jsonb(event)),
            )
        db.execute("DELETE FROM resource_harvest_occupations WHERE token=%s", (token,))
        outcome = dict(
            stage=stage,
            item_reference=item_reference,
            quantity=quantity if product else 0,
            xp=reward["xp"],
            ecology={key: val for key, val in ecology.items() if key != "packets"},
        )
        if product:
            outcome["item_grants"] = product["grants"]
        if recovered_seed:
            outcome["native_products"] = {31007: 1}
        if dungeon_action:
            outcome["dungeon_resource_action"] = environmental_action
            outcome["consumed"] = consumed
        elif quest_action:
            outcome["quest_resource_action"] = environmental_action
            if quest_products:
                outcome["native_products"] = quest_products
        elif environmental_action is not None:
            outcome["environmental_action"] = environmental_action
        if product and quantity_percent:
            outcome.update(
                base_quantity=policy["product_quantity"],
                consumable_quantity_percent=quantity_percent,
                quantity_rounding_policy="server_stochastic_per_occupation_v1",
            )
        db.execute(
            "INSERT INTO resource_harvest_receipts(token,account_id,character_id,resource_uid,action_id,result,completed_at) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (
                token,
                account,
                actor,
                resource["resource_uid"],
                rule["action_id"],
                Jsonb(outcome),
                now,
            ),
        )
        if (
            resource["map_id"],
            resource["resource_reference"],
        ) in lenaldix_expedition.HARVEST_SITES:
            packets.extend(
                lenaldix_expedition.optional(
                    db,
                    lenaldix_expedition.harvested,
                    store,
                    character,
                    resource,
                    token,
                    action_id=rule["action_id"],
                    outcome=outcome,
                )
            )
        from wakfu_server.achievements import mission_toolkit

        if fruit_action:
            packets.extend(
                misty_isle_fruit_harvest.settle(
                    db, store, character, resource, token=token, outcome=outcome
                )
            )
        packets.extend(
            mission_toolkit.settle(
                db,
                store,
                character,
                token=token,
                kind="resource_action_completed",
                reference=rule["action_id"],
                quantity=1,
            )
        )
        if product:
            packets.extend(
                mission_toolkit.settle(
                    db,
                    store,
                    character,
                    token=token,
                    kind="resource_harvest",
                    reference=item_reference,
                    quantity=quantity,
                )
            )
            if recovered_seed:
                packets.extend(
                    mission_toolkit.settle(
                        db,
                        store,
                        character,
                        token=f"rii-flower-cut-seed:{resource['resource_uid']}",
                        kind="resource_harvest",
                        reference=31007,
                    )
                )
                from .ecology_feedback import information

                packets.append(
                    information(
                        "You saved a seed from this flower. Gather seeds before cutting to grow more."
                    )
                )
            if resource["map_id"] == 1361 and resource["resource_reference"] == 824:
                from wakfu_server.achievements import incarnam_resources

                packets.extend(
                    incarnam_resources.harvested(
                        db,
                        store,
                        character,
                        resource,
                        rule,
                        token=token,
                        product_reference=item_reference,
                    )
                )
        for reference, amount in sorted(quest_products.items()):
            packets.extend(
                mission_toolkit.settle(
                    db,
                    store,
                    character,
                    token=token,
                    kind="resource_harvest",
                    reference=reference,
                    quantity=amount,
                )
            )
        environmental_updates = ()
        if not fruit_action:
            from wakfu_server.objectives.environmental_gameplay import (
                committed_resource,
            )

            environmental_updates = committed_resource(
                db,
                account_id=account,
                character_id=actor,
                token=token,
                resource=dict(resource),
                region_id=(
                    environmental_action["region_id"]
                    if environmental_action is not None and not quest_action
                    else None
                ),
            )
    environmental_publication = (
        environmental_action is not None and not dungeon_action and not quest_action
    )
    return dict(
        applied=True,
        packets=packets,
        world_packets=(
            []
            if event is None or environmental_publication
            else [state_packet(event, stage)]
        ),
        environmental_owned_publication=environmental_publication,
        dungeon_group=dungeon_group,
        event=event,
        map_id=resource["map_id"],
        instance_id=resource["instance_id"],
        outcome=outcome,
        environmental_updates=environmental_updates,
    )


def acknowledge_publication(store, result):
    """Acknowledge this event only; a subsequent transition retains its outbox.

    The caller holds the world's growth publisher lock while delivering and
    acknowledging. Delivery failure leaves a durable retry for that publisher.
    """
    if (
        not result["applied"]
        or result.get("environmental_owned_publication", False)
        or result["event"] is None
    ):
        return
    event = result["event"]
    with store.connection() as db:
        db.execute(
            "UPDATE planting_growth_outbox SET published=TRUE "
            "WHERE resource_uid=%s AND resource=%s",
            (event["resource_uid"], Jsonb(event)),
        )
