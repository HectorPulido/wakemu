"""Authored supply orders over the shared recurring item delivery lifecycle."""

from functools import lru_cache
import json
from pathlib import Path

from wakfu_server.achievements import conversation, lifecycle, recurring_turnin, storage


SETTING = "local_supply_order_profiles_v1"
SCHEMA = "local-supply-orders-v1"
ROOT = Path(__file__).with_name("supply_contract_profiles")
USAGE = "Use !supplies astrub, !supplies astrub list <level>, or !supplies astrub accept|deliver <order ID>."


@lru_cache(maxsize=8)
def profile(region):
    if not region.isascii() or not region.isalpha() or len(region) > 32:
        raise ValueError("Unknown supply station.")
    source = ROOT / (region + ".json")
    if not source.is_file():
        raise ValueError("Unknown supply station.")
    document = json.loads(source.read_text())
    if (
        document.get("schema") != SCHEMA
        or document.get("id") != region
        or not document["orders"]
        or len({row["quest_id"] for row in document["orders"]})
        != len(document["orders"])
        or any(
            type(row.get("minimum_level")) is not int
            or row["minimum_level"] < document["minimum_level"]
            for row in document["orders"]
        )
    ):
        raise ValueError("Invalid supply orders profile.")
    return document


def _settings(db):
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    if row is None or not isinstance(row["value"], dict):
        return {}
    return row["value"]


def _enabled(db, region):
    return _settings(db).get(region) is True


def _enabled_tiers(settings, document):
    region = document["id"]
    if settings.get(region) is not True:
        return set()
    additional = settings.get(f"{region}_tiers", [])
    tiers = {document["minimum_level"]}
    if isinstance(additional, list):
        tiers.update(level for level in additional if type(level) is int)
    return tiers


def _location(character):
    return tuple(character[key] for key in ("map_id", "instance_id", "x", "y", "z"))


def _nearby(character, actor):
    return (
        (character["map_id"], character["instance_id"])
        == (actor["map_id"], actor["instance_id"])
        and abs(character["z"] - actor["z"]) <= 1
        and abs(character["x"] - actor["x"]) + abs(character["y"] - actor["y"])
        <= actor["interaction_range"]
    )


def discovery_packet(store, character, actor_id, action_id):
    """Offer the authored menu alongside an already authorized native offer."""
    from wakfu_server.ecology_feedback import information

    with store.connection() as db:
        if not _enabled(db, "astrub"):
            return None
    document = profile("astrub")
    actor = document["actor"]
    if (
        (actor_id, action_id) != (actor["actor_id"], actor["action_id"])
        or character["level"] < document["minimum_level"]
        or not _nearby(character, actor)
    ):
        return None
    return information(
        "Local supply orders are available here. Use !supplies astrub to view them."
    )


def _verify_actor(db, actor):
    row = db.execute(
        "SELECT actor_id,reference_id,map_id,instance_id,x,y,z,native_action_ids "
        "FROM world_native_npc_placements WHERE actor_id=%s AND enabled FOR SHARE",
        (actor["actor_id"],),
    ).fetchone()
    if (
        row is None
        or any(
            row[key] != actor[key]
            for key in ("reference_id", "map_id", "instance_id", "x", "y", "z")
        )
        or actor["action_id"] not in row["native_action_ids"]
    ):
        raise ValueError("The supply station is unavailable.")


def _definition(definition, order, minimum):
    if (
        definition is None
        or conversation._digest(definition) != order["definition_sha256"]
        or definition["d"] != order["quest_id"]
        or definition["aHe"] != "False"
        or definition["cjP"] != order.get("minimum_level", minimum)
        or definition["cjU"] <= 0
        or [row["d"] for row in definition["cjJ"]] != [order["objective_id"]]
    ):
        raise ValueError(
            "The archived supply definition differs from the reviewed source."
        )
    return definition


def _source_event(region, identity, cycle):
    return f"local-supply:{region}:{identity}:{cycle}:accept"


def _source_fact(document, order, cycle):
    return dict(
        kind=SCHEMA,
        profile=document["id"],
        quest_id=order["quest_id"],
        cycle=cycle,
        actor_id=document["actor"]["actor_id"],
    )


def _status(db, character, document, order, definition, now_ms):
    quest = order["quest_id"]
    cycle = recurring_turnin._cycle(definition, now_ms, order["cycle_policy"])
    last = recurring_turnin._last(db, character["id"], quest)
    if last is not None and last["cycle_index"] == cycle:
        if last["completed_at_ms"] is not None:
            return "delivered", cycle
        proof = db.execute(
            "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (character["id"], _source_event(document["id"], quest, cycle)),
        ).fetchone()
        if proof is not None and proof["payload"] == _source_fact(
            document, order, cycle
        ):
            return "accepted", cycle
    if recurring_turnin.can_offer(db, character, definition, order, now_ms=now_ms):
        return "available", cycle
    return "unavailable", cycle


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    """Run a selected player's action at the authored public station."""
    parts = text.lower().split()
    if (
        len(parts) not in (2, 4)
        or parts[0] != "!supplies"
        or (
            len(parts) == 4
            and (
                parts[2] not in ("list", "accept", "deliver")
                or not (
                    parts[3].isascii() and parts[3].isdigit() and len(parts[3]) <= 9
                )
            )
        )
    ):
        raise ValueError(USAGE)
    document = profile(parts[1])
    actor = document["actor"]
    if not loaded or blocked or not _nearby(character, actor):
        raise ValueError("Stand near the Astrub supply station outside combat.")
    action = parts[2] if len(parts) == 4 else "list"
    selection = int(parts[3]) if len(parts) == 4 else None
    requested = None if action == "list" else selection
    with store.connection() as db:
        tiers = _enabled_tiers(_settings(db), document) & {
            row["minimum_level"] for row in document["orders"]
        }
        if not tiers:
            raise ValueError("Local supply orders are currently unavailable.")
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        _verify_actor(db, actor)
        if _location(owner) != _location(character) or not _nearby(owner, actor):
            raise ValueError("The supply station is out of reach.")
        if owner["level"] < document["minimum_level"]:
            raise ValueError(
                f"Supply orders require real level {document['minimum_level']}."
            )
        orders = {
            row["quest_id"]: row
            for row in document["orders"]
            if row["minimum_level"] in tiers
        }
        shown_tier = None
        available_tiers = sorted(tier for tier in tiers if tier <= owner["level"])
        if action == "list":
            if not available_tiers:
                raise ValueError("No supply order tier is available for your level.")
            if selection is not None:
                if selection not in available_tiers:
                    raise ValueError(
                        "This supply order tier is unavailable for your level."
                    )
                shown_tier = selection
            elif len(tiers) >= 3:
                shown_tier = available_tiers[-1]
            orders = {
                identity: order
                for identity, order in orders.items()
                if order["minimum_level"] in available_tiers
                and shown_tier in (None, order["minimum_level"])
            }
        elif requested not in orders:
            raise ValueError("This supply order is not offered here.")
        elif owner["level"] < orders[requested]["minimum_level"]:
            raise ValueError(
                f"This supply order requires real level {orders[requested]['minimum_level']}."
            )

        now = store.now()
        now_ms = int(now.timestamp() * 1000)
        native = lifecycle._native(db, orders if requested is None else (requested,))
        if requested is None:
            from wakfu_server.combat_inventory_date_conditions import (
                owned_item_quantity,
            )

            messages = [
                "Astrub supply orders. Accept an order before delivering materials."
            ]
            if shown_tier is not None:
                labels = ", ".join(str(tier) for tier in available_tiers)
                messages[
                    0
                ] = f"Astrub supply orders for level {shown_tier}. Available tiers: {labels}."
            for identity, order in orders.items():
                definition = _definition(
                    native.get(identity), order, document["minimum_level"]
                )
                status, _ = _status(db, owner, document, order, definition, now_ms)
                held = owned_item_quantity(
                    owner["inventory_items"], (order["item_reference"],)
                )
                messages.append(
                    f"{identity} {order['label']} ({held}/{order['item_quantity']}) — {status}. "
                    + order["source_hint"]
                )
            return [], messages + [USAGE]

        from wakfu_server.items.simple_item_actions import _idle

        _idle(db, owner["id"], now)
        identity = requested
        order = orders[identity]
        definition = _definition(native.get(identity), order, document["minimum_level"])
        status, _ = _status(db, owner, document, order, definition, now_ms)
        if action == "accept" and status == "available":
            packets = recurring_turnin.accept(db, store, owner, definition, order)
            cycle = recurring_turnin._last(db, owner["id"], identity)["cycle_index"]
            if not storage.record_event(
                db,
                owner["id"],
                _source_event(document["id"], identity, cycle),
                _source_fact(document, order, cycle),
            ):
                raise ValueError("This supply order was already accepted.")
            return packets, [
                f"Accepted {order['label']}. Deliver {order['item_quantity']} at this station."
            ]
        if action == "deliver" and status == "accepted":
            result = recurring_turnin.deliver(db, store, owner, definition, order)
            if result["applied"]:
                return result["packets"], [
                    f"Delivered {order['label']} for this period."
                ]
        return [], [
            f"{order['label']} — {status}. Use !supplies astrub to review your orders."
        ]
