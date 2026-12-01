"""The owner-paid public factory wager and its literal installed transfers."""

import struct

from wakfu_server import mission_transport, owned_story_mechanics
from . import (
    conversation,
    lifecycle,
    recurring_missions,
    recurring_turnin,
    storage,
    wire,
)

MAP, QUEST, PREREQUISITE, OBJECTIVE = 1063, 2962, 2963, 6199
ACTOR, REFERENCE, ACTION, NODE, CHOICE = -2251799910634041, 4041, 764, 3555, 9107
INSUFFICIENT, COOLDOWN = 9108, 9127
CHOICES = (CHOICE, INSUFFICIENT, COOLDOWN)
COST = 500
CONFIG = {"cycle_policy": "fixed_native_anchor_v1"}
DEFINITION_HASH = "d47d5364322a119dd79525f1e7c48612f9eb667c1808daaea9b832982be54068"
NATIVE = {
    "map_id": MAP,
    "steps": [],
    "native_sources": {
        "path": "nations-brakmar-factory-1063.native.v1.json",
        "sha256": "8b7ec72776a9b3ccb32e16cb7b07046efcd4ff358977192e06e0c2f67fdf8d32",
    },
}
# Only this ordering and the terminal quest credit are locally authored.
# Source objects, action choices, effects, guards and endpoints are installed.
ROUTE = (
    (26780, 1, 2618, (-155, -87, 0), 5),
    (26781, 0, 2622, (-153, -14, 0), 5),
    (26783, 0, 2623, (-154, 57, 0), 5),
    (26784, 1, 2645, (-62, 1, 0), 1),
)
REQUESTS = {
    struct.pack(">qHH", source, action, 0): index
    for index, (source, action, *_rest) in enumerate(ROUTE)
}


def matches(row):
    return (
        row["actor_id"],
        row["reference_id"],
        row["map_id"],
        row["instance_id"],
        row["dialogue_root"],
        tuple(row["action_ids"]),
    ) == (ACTOR, REFERENCE, MAP, 0, NODE, (ACTION,))


def definition(db):
    native = lifecycle._native(db, {QUEST}).get(QUEST)
    if native is None or conversation._digest(native) != DEFINITION_HASH:
        return None
    return native


def _public(character):
    return (
        character is not None
        and (character.get("map_id"), character.get("instance_id"))
        == (
            MAP,
            0,
        )
        and character["hp"] > 0
    )


def _journal(db, character):
    row = db.execute(
        "SELECT COALESCE(p.state,a.snapshot) AS state FROM character_achievement_authority a "
        "LEFT JOIN character_achievement_progress p USING(character_id) WHERE a.character_id=%s",
        (character["id"],),
    ).fetchone()
    return None if row is None else row["state"]


def _can_offer(db, store, character, native, journal):
    return (
        PREREQUISITE in journal["completed"]
        and 6037 in journal["objectives"]
        and recurring_turnin.can_offer(
            db, character, native, CONFIG, now_ms=_now_ms(store), state=journal
        )
    )


def _now_ms(store):
    return int(store.now().timestamp() * 1000)


def authorize(db, store, character, native, choice=CHOICE):
    from wakfu_server.owned_story_npcs import _wallet_balance

    if native is None or not _public(character) or choice not in CHOICES:
        return False
    journal = _journal(db, character)
    if journal is None or PREREQUISITE not in journal["completed"]:
        return False
    if choice == COOLDOWN:
        prior = recurring_turnin._last(db, character["id"], QUEST)
        return (
            prior is not None
            and prior["completed_at_ms"] is not None
            and QUEST in journal["completed"]
            and prior["cycle_index"]
            == recurring_missions.cycle_index(
                native, _now_ms(store), policy=CONFIG["cycle_policy"]
            )
        )
    return _can_offer(db, store, character, native, journal) and (
        (_wallet_balance(db, character["account_id"]) >= COST) == (choice == CHOICE)
    )


def _event_key(cycle, part):
    return f"brakmar-factory-daily:{cycle}:{part}"


def _receipt(db, owner, cycle, part):
    row = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner, _event_key(cycle, part)),
    ).fetchone()
    return None if row is None else row["payload"]


def accept(db, store, character, native):
    """Charge the original 500-kama wager with durable current-cycle admission."""
    from wakfu_server.owned_story_npcs import _consume_wallet
    from wakfu_server.simple_item_actions import _idle

    if not authorize(db, store, character, native):
        raise ValueError("A fresh factory wager requires 500 kamas and completed 2963")
    owner, account = character["id"], character["account_id"]
    _idle(db, owner, store.now())
    packets = recurring_turnin.accept(db, store, character, native, CONFIG)
    if not packets:
        raise ValueError("The factory wager could not start a new cycle")
    cycle = recurring_turnin._last(db, owner, QUEST)["cycle_index"]
    payment = _consume_wallet(db, account, COST)
    if not storage.record_event(
        db,
        owner,
        _event_key(cycle, "paid"),
        dict(
            owner=owner,
            account=account,
            cycle=cycle,
            cost=COST,
            source=[ACTOR, NODE, CHOICE],
        ),
    ):
        raise ValueError("The daily factory wager already has a payment receipt")
    return [payment, *packets]


def _active_cycle(db, character, native, state, now_ms):
    prior = recurring_turnin._last(db, character["id"], QUEST)
    cycle = recurring_missions.cycle_index(
        native, now_ms, policy=CONFIG["cycle_policy"]
    )
    if (
        QUEST not in state["running"]
        or PREREQUISITE not in state["completed"]
        or prior is None
        or prior["cycle_index"] != cycle
        or prior["completed_at_ms"] is not None
    ):
        return None
    paid = _receipt(db, character["id"], cycle, "paid")
    if paid != dict(
        owner=character["id"],
        account=character["account_id"],
        cycle=cycle,
        cost=COST,
        source=[ACTOR, NODE, CHOICE],
    ):
        raise ValueError("The current factory wager has no owned payment receipt")
    return cycle


def _finish(db, store, character, native, before, cycle, now_ms):
    from .service import drain_rewards

    after, rewards, changed = recurring_missions.finish(
        before,
        native,
        OBJECTIVE,
        now_ms=now_ms,
        accepted_cycle=cycle,
        policy=CONFIG["cycle_policy"],
    )
    if not changed:
        raise ValueError("The final factory transfer lost its accepted wager")
    owner = character["id"]
    for reward in rewards:
        if not storage.claim_reward(
            db, owner, QUEST, f"cycle:{cycle}", reward["d"], reward
        ):
            raise ValueError("A current factory reward was already claimed")
    storage.store(db, owner, after)
    if (
        db.execute(
            "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
            "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s AND completed_at_ms IS NULL",
            (now_ms, owner, QUEST, cycle),
        ).rowcount
        != 1
    ):
        raise ValueError("The factory wager cycle changed during settlement")
    return wire.changes(
        owner, before, after, [OBJECTIVE], [QUEST], now_ms, definitions={QUEST: native}
    ) + drain_rewards(db, store, character)


def _transfer(db, store, character, index):
    source, action, expected_effect, xyz, direction = ROUTE[index]
    installed = owned_story_mechanics.sources(NATIVE)
    path = [character[key] for key in "xyz"]
    if path not in installed["interaction_approaches"][str(source)]:
        raise ValueError("Use the factory airlock from its native approach")
    selected = owned_story_mechanics.authorize_action(
        db, store, character, NATIVE, source, action
    )
    (effect,) = selected["effects"]
    if (
        effect["action_reference"] != expected_effect
        or effect["effect_type"] != 3
        or effect["parameters"]
        != ["{" + ",".join(map(str, xyz)) + "}", str(MAP), str(direction)]
        or not owned_story_mechanics.allowed(db, store, character, effect["criterion"])
    ):
        raise ValueError("The installed public factory transfer changed")
    return {
        "destination": dict(map_id=MAP, instance_id=0, **dict(zip("xyz", xyz))),
        "direction": direction,
    }


def traverse(store, account, generation, source, body):
    from wakfu_server.simple_item_actions import _idle

    """Fence and commit one exact paid public airlock with ordered stage evidence."""
    index = REQUESTS.get(body)
    if index is None or not _public(source):
        return None
    owner = source["id"]
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
        store.lock_character(db, account, generation, owner, selected=True)
        character = store.character(account, owner, db)
        native = definition(db)
        if native is None or not _public(character):
            return None
        now_ms = _now_ms(store)
        journal = storage.load_locked(db, owner)
        cycle = _active_cycle(db, character, native, journal, now_ms)
        if cycle is None:
            return None
        _idle(db, owner, store.now())
        if _receipt(db, owner, cycle, index) or (
            index > 0 and _receipt(db, owner, cycle, index - 1) is None
        ):
            raise ValueError("Complete the public factory airlocks in order")
        route = _transfer(db, store, character, index)
        current, packets = mission_transport.public_transition_locked(
            db, store, account, generation, source, route["destination"]
        )
        source_id, action, effect, *_rest = ROUTE[index]
        if not storage.record_event(
            db,
            owner,
            _event_key(cycle, index),
            dict(
                owner=owner,
                cycle=cycle,
                source_id=source_id,
                action=action,
                effect=effect,
                destination=route["destination"],
            ),
        ):
            raise ValueError("The factory airlock stage already committed")
        if index == len(ROUTE) - 1:
            packets.extend(_finish(db, store, current, native, journal, cycle, now_ms))
            current = store.character(account, owner, db)
    return route, current, packets


def handle(app):
    state, runtime = app.state, app.runtime
    if state.body not in REQUESTS or not _public(state.character):
        return False
    if (
        not state.loaded
        or app.environment_blocked()
        or state.environment_ticket is not None
    ):
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        result = traverse(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            state.body,
        )
        if result is None:
            return False
        route, saved, packets = result
        app.publish_public_transport(
            route,
            saved,
            generic_route=True,
            before_bootstrap=lambda: app.publish_settled_quest_packets(packets),
        )
    return True
