"""Archived Chef offer, local ingredient exchange and original Cook recipes."""

from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass

from wakfu_server.achievements import (
    conversation,
    lifecycle,
    mission_dependencies,
    mission_progress,
    rewards,
    storage,
    wire,
)

from . import dungeon_entry_payment, npc_dialogue, npc_world, transport_criteria


SETTING = "seasonal_stuffing_2026_v1"
MAP = 527
ACTOR, REFERENCE, ACTION, ROOT = -2251799893494801, 4801, 1003, 4513
HUNK, DISH = 14754, 14215
EXCHANGE = ((11528, 2), (2702, 2))
CHOICE_SHA256 = "2f8e3a16e2e0b2c55d9ff7349b2f06c0ba79f306b0007b340e4ba819c863b955"
CHEF = {
    "actor_id": ACTOR,
    "reference_id": REFERENCE,
    "map_id": MAP,
    "instance_id": 0,
    "x": 24,
    "y": -38,
    "z": 4,
    "direction": 5,
    "dialogue_root": ROOT,
    "action_ids": [ACTION],
    "interaction_range": 3,
    "enabled": True,
    "provenance": "local_seasonal_chef_at_astrub_kitchen",
}


@dataclass(frozen=True)
class Event:
    quest: int
    recipe: int
    reply: int
    date: str
    definition_digest: str
    recipe_digest: str

    @property
    def objectives(self):
        first = 1538 if self.quest == 739 else 1540
        return first, first + 1

    @property
    def guard(self):
        month, first, last = self.date.split()
        return f"IsAfter({first},{month},2026,10,00,00) and IsBefore({last},{month},2026,10,00,00)"


EVENTS = (
    Event(
        739,
        8113,
        4148,
        "10 12 13",
        "6f11144753fae4fcd82a07c021c51bbad39b7c8904d0129665c1666554ae36b3",
        "d1bc97fa4b7445134ed6e25732457cd26c36e96f5dd17f6d4a45efdc05d95025",
    ),
    Event(
        740,
        8112,
        4220,
        "11 26 27",
        "17d57eb798ef984a052db7db64a5b3425ffbf625b06190307ee91b98cec9f6ef",
        "8787ef05f56f9d062548e80aaadf048369478df14cbc1ecdccb558216676865e",
    ),
)
RECIPES = {event.recipe: event for event in EVENTS}


def _now_ms(store):
    return int(store.now().timestamp() * 1000)


def _definition(db, event):
    definition = lifecycle._native(db, (event.quest,)).get(event.quest)
    if (
        definition is None
        or conversation._digest(definition) != event.definition_digest
    ):
        raise ValueError(
            "The seasonal Chef quest differs from its archived definition."
        )
    return definition


def _event(db, store, character):
    if character is None or character["instance_id"] != 0 or character["level"] < 10:
        return None
    flag = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    if flag is None or flag["value"] is not True:
        return None
    now_ms = _now_ms(store)
    return next(
        (
            event
            for event in EVENTS
            if transport_criteria.evaluate(event.guard, character, now_ms=now_ms)
        ),
        None,
    )


def for_owner(db, store, character):
    if store is None or character is None or character["map_id"] != MAP:
        return None
    event = _event(db, store, character)
    if event is None:
        return None
    _definition(db, event)
    completed = db.execute(
        "SELECT snapshot->'completed' AS completed FROM character_achievement_authority WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    if completed is None or event.quest in completed["completed"]:
        return None
    return dict(CHEF, action_ids=[ACTION])


def qualified_placement(row):
    return row.get("native_capture_id") is None and all(
        row.get(k) == v for k, v in CHEF.items()
    )


def _event_key(event, action):
    return f"seasonal-stuffing:{event.quest}:{action}"


def _receipt(db, character, event, action):
    row = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], _event_key(event, action)),
    ).fetchone()
    return row["payload"] if row else None


def _chef_receipt(db, character, event):
    return _receipt(db, character, event, "chef") == {
        "actor": ACTOR,
        "reference": REFERENCE,
        "action": ACTION,
        "node": 1932,
        "choice": event.reply,
        "quest": event.quest,
        "hunk": HUNK,
    }


def _settle(db, store, character, event, state, objective):
    definition = _definition(db, event)
    now_ms = _now_ms(store)
    planned = mission_progress.advance_objective(
        state, definition, objective, character=character, store=store, now_ms=now_ms
    )
    return mission_dependencies.settle(
        db,
        store,
        character,
        state,
        planned,
        {event.quest: definition},
        (),
        now_ms=now_ms,
    )["packets"]


def begin(db, store, character, generation):
    event = _event(db, store, character)
    if event is None or not npc_world.nearby(character, CHEF):
        raise ValueError(
            "The seasonal Chef is unavailable or outside interaction range."
        )
    definition = _definition(db, event)
    state = storage.load_locked(db, character["id"])
    if event.quest in state["completed"]:
        raise ValueError("You have already finished this seasonal recipe.")
    native = npc_dialogue.catalog()
    nodes = native["node_index"]
    speakers = [row for row in native["speakers"] if row["ref"] == REFERENCE]
    if (
        len(speakers) != 1
        or {"id": ACTION, "type": 4, "criteria": ""} not in speakers[0]["actions"]
    ):
        raise ValueError("The installed seasonal Chef action changed.")
    graph = {
        (ROOT, 11150): 1931,
        (1931, 4149): 1932,
        (1932, event.reply): 0,
        (ROOT, 11025): 0,
    }
    published_choices = {
        node: [item for item in nodes[node]["choices"] if item["id"] in choices]
        for node, choices in (
            (ROOT, {11150, 11025}),
            (1931, {4149}),
            (1932, {4148, 4220}),
        )
    }
    if conversation._digest(published_choices) != CHOICE_SHA256:
        raise ValueError("The installed Chef choices or their native criteria changed.")
    if event.objectives[0] in state["objectives"]:
        graph = {(ROOT, 11025): 0}
    packets = []
    if event.quest not in state["running"]:
        after = deepcopy(state)
        after["running"] = sorted([*after["running"], event.quest])
        mission_progress.auto_track(after, event.quest)
        storage.store(db, character["id"], after)
        packets.extend(
            wire.changes(
                character["id"],
                state,
                after,
                [],
                [],
                _now_ms(store),
                definitions={event.quest: definition},
            )
        )
    session = npc_dialogue.DialogueSession(
        nodes,
        graph,
        authorize_choice=lambda choice: any(choice["id"] == key[1] for key in graph),
    )
    session.seasonal_stuffing = (
        character["id"],
        character["account_id"],
        generation,
        event.quest,
    )
    packets.append(
        session.open(
            ROOT,
            ACTOR,
            lambda speaker, node: speaker == ACTOR and node in (ROOT, 1931, 1932),
        )
    )
    return session, packets


def choose(db, store, character, generation, session, node_id, choice_id):
    event = _event(db, store, character)
    if (
        event is None
        or session.seasonal_stuffing
        != (character["id"], character["account_id"], generation, event.quest)
        or not npc_world.nearby(character, CHEF)
    ):
        raise ValueError("The seasonal Chef conversation is no longer available.")
    packet = session.choose(node_id, choice_id)
    packets = [] if packet is None else [packet]
    if (node_id, choice_id) != (1932, event.reply):
        return packets
    state = storage.load_locked(db, character["id"])
    objective = event.objectives[0]
    if event.quest not in state["running"] or objective in state["objectives"]:
        raise ValueError("The Chef has already provided this quest's hunk.")
    if not storage.record_event(
        db,
        character["id"],
        _event_key(event, "chef"),
        {
            "actor": ACTOR,
            "reference": REFERENCE,
            "action": ACTION,
            "node": node_id,
            "choice": choice_id,
            "quest": event.quest,
            "hunk": HUNK,
        },
    ):
        raise ValueError("The Chef's hunk receipt lacks its objective.")
    packets.extend(rewards.grant(db, store, character, {"aeV": 5, "ckl": [HUNK, 1]}))
    packets.extend(_settle(db, store, character, event, state, objective))
    return packets


def exchange(db, store, character):
    from wakfu_server import craft_station, native_generic_rewards

    event = _event(db, store, character)
    if event is None or not npc_world.nearby(character, CHEF):
        raise ValueError(
            "Visit the seasonal Chef at the Astrub kitchen to trade for stuffing supplies."
        )
    _definition(db, event)
    state = storage.load_locked(db, character["id"])
    if event.quest not in state["running"] or not _chef_receipt(db, character, event):
        raise ValueError(
            "Speak to the Chef and receive your hunk before trading for supplies."
        )
    if _receipt(db, character, event, "supplies") is not None:
        raise ValueError("You have already traded for supplies in this event.")
    recipe = craft_station.native_catalog().recipes[event.recipe]
    if conversation._digest(recipe) != event.recipe_digest:
        raise ValueError("The seasonal stuffing ingredients changed.")
    if any(
        not dungeon_entry_payment.available(db, character["id"], reference, quantity)
        for reference, quantity in EXCHANGE
    ):
        raise ValueError(
            "Bring two Gobball Skins and two Piwi Beaks for the local stuffing exchange."
        )
    current, packets = character, []
    for reference, quantity in EXCHANGE:
        current, delta, _ = native_generic_rewards._payment(
            db, store, current, {"group_cod": reference, "group_coe": quantity}
        )
        packets.extend(delta)
    materials = [
        [item["item_id"], item["quantity"]]
        for item in recipe["ingredients"]
        if item["item_id"] != HUNK
    ]
    for reference, quantity in materials:
        packets.extend(
            rewards.grant(db, store, current, {"aeV": 5, "ckl": [reference, quantity]})
        )
    if not storage.record_event(
        db,
        character["id"],
        _event_key(event, "supplies"),
        {
            "recipe": event.recipe,
            "payment": [list(item) for item in EXCHANGE],
            "materials": materials,
        },
    ):
        raise ValueError("The supplies exchange receipt was already reserved.")
    return packets


def authorize_recipe(db, store, character, definition, recipe):
    if db is None or store is None:
        raise ValueError("The archived recipe requires an authenticated owner.")
    event = _event(db, store, character)
    if (
        event is None
        or event.recipe != recipe["recipe_id"]
        or definition.get("profession_id") != 76
        or definition.get("definition_id") not in (93, 153, 169)
        or conversation._digest(recipe) != event.recipe_digest
    ):
        raise ValueError("This seasonal stuffing recipe is closed.")
    _definition(db, event)
    progress = storage.load_locked(db, character["id"])
    if (
        event.quest not in progress["running"]
        or event.objectives[0] not in progress["objectives"]
        or not _chef_receipt(db, character, event)
    ):
        raise ValueError("Get the hunk from the seasonal Chef before stuffing it.")
    return event


def cooked(db, store, character, definition, recipe, token, consumed, products):
    """Credit only a committed original recipe occupation and its exact debit."""
    event = authorize_recipe(db, store, character, definition, recipe)
    row = db.execute(
        "SELECT character_id,account_id,recipe_id,state,batch_count,consumed_items,products FROM craft_occupations WHERE token=%s",
        (token,),
    ).fetchone()
    if (
        row is None
        or (
            row["character_id"],
            row["account_id"],
            row["recipe_id"],
            row["state"],
            row["batch_count"],
        )
        != (character["id"], character["account_id"], event.recipe, "completed", 1)
        or row["consumed_items"] != consumed
        or row["products"] != products
    ):
        raise ValueError("The seasonal craft lacks its exact finished occupation.")
    references = {
        item["uid"]: item["reference"] for item in character["inventory_items"]
    }
    paid = Counter()
    for item in consumed:
        paid[references[item["uid"]]] += item["quantity"]
    expected = {item["item_id"]: item["quantity"] for item in recipe["ingredients"]}
    if paid != expected or [
        (row["reference"], row["quantity"]) for row in products
    ] != [(DISH, 1)]:
        raise ValueError("The seasonal craft does not match its archived recipe.")
    progress = storage.load_locked(db, character["id"])
    if not storage.record_event(
        db,
        character["id"],
        _event_key(event, "craft"),
        {
            "quest": event.quest,
            "recipe": event.recipe,
            "occupation": str(token),
            "product": DISH,
        },
    ):
        raise ValueError("The seasonal craft receipt was already reserved.")
    return _settle(db, store, character, event, progress, event.objectives[1])


@contextmanager
def _selected_owner(app):
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    if (
        not state.loaded
        or state.spectator_session is not None
        or state.bag_session is not None
        or state.environment_ticket is not None
        or app.environment_blocked()
        or app.environment_actor_is_hero()
    ):
        raise ValueError(
            "Finish your current activity before visiting the seasonal Chef."
        )
    account, generation, character_id = (
        state.account_id,
        state.generation,
        state.character["id"],
    )
    store = runtime.STORE
    with runtime.POSITIONS.account_barrier(account):
        runtime.flush_positions(
            account_id=account, generation=generation, character_id=character_id
        )
        with store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            store.lock_character(db, account, generation, character_id, selected=True)
            _idle(db, character_id, store.now())
            character = store.character(account, character_id, db)
            if character["hp"] <= 0:
                raise ValueError("You must be alive to visit the seasonal Chef.")
            yield db, store, character, generation


def handle(app):
    from wakfu_server.ecology_feedback import information

    state = app.state
    prior = state.npc_dialogue_session
    incoming = None
    if state.opcode == npc_dialogue.CHOICE_REQUEST and hasattr(
        prior, "seasonal_stuffing"
    ):
        incoming = npc_dialogue.decode_request(state.opcode, state.body)
    elif state.opcode == npc_world.INTERACTION_REQUEST and len(state.body) == 16:
        actor, action = npc_world.decode_interaction(state.body)
        if actor != ACTOR:
            return False
        if action != ACTION:
            raise ValueError("That seasonal Chef action is unavailable.")
    elif state.opcode == npc_dialogue.OPEN_REQUEST and len(state.body) == 13:
        request = npc_dialogue.decode_request(state.opcode, state.body)
        if request["speaker_id"] != ACTOR:
            return False
        if (
            request["node_id"] != ROOT
            or request["speaker_type"] != npc_dialogue.NPC_SPEAKER
        ):
            raise ValueError("That seasonal Chef dialogue is unavailable.")
    else:
        return False

    previous = (
        None
        if incoming is None
        else (
            prior.node_id,
            prior.speaker_id,
            prior.authorize_speaker,
            prior.previous_choice_id,
        )
    )
    try:
        with _selected_owner(app) as (db, store, character, generation):
            if incoming is None:
                session, packets = begin(db, store, character, generation)
            else:
                session = prior
                packets = choose(db, store, character, generation, session, **incoming)
                if (incoming["node_id"], incoming["choice_id"]) in {
                    (1932, event.reply) for event in EVENTS
                }:
                    packets.append(
                        information(
                            "For this local event, bring two Gobball Skins and two Piwi Beaks to the Chef and use !stuffing supplies. Then use the nearby Cook kitchen."
                        )
                    )
    except BaseException:
        if previous is not None:
            (
                prior.node_id,
                prior.speaker_id,
                prior.authorize_speaker,
                prior.previous_choice_id,
            ) = previous
        raise
    if incoming is None and prior is not None:
        prior.close()
    state.npc_dialogue_session = session if session.node_id is not None else None
    app.publish_settled_quest_packets(packets)
    return True


def command(app, text):
    import logging
    from psycopg import DatabaseError
    from psycopg_pool import PoolTimeout
    from wakfu_server.ecology_feedback import information
    from wakfu_server.position_buffer import PositionOwnerBusy

    try:
        if text.lower().split() != ["!stuffing", "supplies"]:
            raise ValueError("Use !stuffing supplies beside the seasonal Chef.")
        with _selected_owner(app) as (db, store, character, _generation):
            packets = exchange(db, store, character)
        packets.append(
            information(
                "The Chef has packed your stuffing supplies. Use the Cook kitchen to finish the recipe."
            )
        )
        app.publish_settled_quest_packets(packets)
        return
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        logging.getLogger(__name__).exception("Seasonal stuffing exchange deferred")
        message = "The seasonal supplies exchange is temporarily unavailable."
    except ValueError as error:
        message = str(error)
    app.runtime.send(app.state.connection, app.state.service, *information(message))
