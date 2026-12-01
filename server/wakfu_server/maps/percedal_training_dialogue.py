"""Goultard's training offers and ordinary training whistle."""

import struct
from functools import lru_cache

from wakfu_server import dungeon_criteria, npc_dialogue, npc_world
from wakfu_server.achievements import (
    conversation,
    percedal_training as training,
    recurring_missions,
    rewards,
    storage,
    wire,
)

ACTOR = -1776810790485981
ACTION = training.GOULTARD_ACTION
SETTING = "reviewed_percedal_training_low_tier_v1"
EXPANSION_SETTING = "reviewed_percedal_training_all_assignments_v1"
SOURCE_SHA256 = "bf84a92d0c33851c8ecc74367dfb6035844a65979be9c6bfd069db8b4f5de325"
ROOT = 4149
INITIAL = training.INITIAL_DIALOGUE
RECOVERY = training.RECOVERY_DIALOGUE
EXIT = (ROOT, 10349, 0)
WARRIOR_DIALOGUE = (
    (ROOT, 13868, 6160),
    (6160, 13869, 6161),
    (6161, 13870, 6162),
    (6162, 13871, 6163),
    (6163, 13872, 6164),
    (6164, 13873, 0),
)
INITIAL_CRITERION = (
    "GetRealLevel() >= 9 and not IsAchievementComplete(4221) "
    "and GetAchievementCategoryActiveCount(682) <= 0"
)
RESET_CRITERION = (
    "IsAchievementComplete(4221) and GetAchievementCategoryCanBeResetCount(682) "
    "== GetAchievementCategoryCount(682)"
)
RECOVERY_CRITERION = (
    "GetItemQuantity(25012) < 1 and GetAchievementCategoryRunningCount(682) >= 1"
)
BETA_CRITERION = 'not GetBooleanSystemConfiguration("beta.mode")'


def _enabled(db):
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    return row is not None and row["value"] == {
        "enabled": True,
        "policy": training.POLICY,
    }


def _scope(db):
    row = db.execute(
        "SELECT value FROM settings WHERE name=%s", (EXPANSION_SETTING,)
    ).fetchone()
    if row is not None and row["value"] == {"enabled": True, "policy": training.POLICY}:
        return training.ASSIGNMENTS.keys()
    return training.LOW_TIER


def _actor(db):
    row = db.execute(
        "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s AND enabled FOR SHARE",
        (ACTOR,),
    ).fetchone()
    if row is None or conversation._digest(dict(row)) != SOURCE_SHA256:
        raise ValueError("The captured Goultard training provider changed")
    return row


def _definitions(db, scope):
    rows = db.execute(
        "SELECT definition_id,data FROM native_quest_metadata_definitions WHERE revision="
        "(SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1) "
        "AND definition_id=ANY(%s) ORDER BY definition_id",
        (sorted(scope),),
    ).fetchall()
    definitions = {row["definition_id"]: row["data"]["native"] for row in rows}
    if set(definitions) != scope:
        raise ValueError("Missing installed Percedal training assignments")
    for definition in definitions.values():
        training._source(definition)
    return definitions


def _prior_cycles(db, character_id, scope):
    return {
        row["definition_id"]: row["cycle_index"]
        for row in db.execute(
            "SELECT definition_id,max(cycle_index) AS cycle_index "
            "FROM character_recurring_mission_cycles WHERE character_id=%s "
            "AND definition_id=ANY(%s) GROUP BY definition_id",
            (character_id, sorted(scope)),
        ).fetchall()
    }


def _carried_whistle(character):
    return any(
        item.get("character_id") == character["id"]
        and item.get("reference") == training.WHISTLE
        and item.get("quantity", 0) > 0
        for item in character.get("inventory_items", ())
    )


def _offered_edges(character, state, prior, cycle, scope=training.LOW_TIER):
    """Project the installed branches against the owner and published scope."""
    running = set(state["running"])
    completed = set(state["completed"])
    active = set(state.get("active", running))
    if character["level"] < 9 or 5568 in running:
        return ()
    if active & (training.ASSIGNMENTS.keys() - scope):
        return ()
    if any(prior.get(quest) == cycle for quest in running & scope):
        return () if _carried_whistle(character) else RECOVERY
    expired = {quest for quest, period in prior.items() if period < cycle}
    if 4221 in completed or active & (scope - expired):
        return ()
    eligible = training.eligible_assignments(character["level"], scope)
    if (running | completed) & (eligible - prior.keys()):
        return ()
    if any(period >= cycle for period in prior.values()):
        return ()
    return INITIAL


def _supplement_available(db, character, state, scope, prior, cycle):
    if scope != training.ASSIGNMENTS.keys() or 5568 in state["running"]:
        return False
    missing = training.eligible_assignments(character["level"], scope) - (
        prior.keys() | set(state["running"]) | set(state["completed"])
    )
    enrolled = [
        f"percedal-training:{quest}:{cycle}:accept"
        for quest, period in prior.items()
        if period == cycle
    ]
    return bool(
        missing
        and enrolled
        and db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s "
            "AND event_key=ANY(%s) AND payload->>'kind'='percedal_training_acceptance' LIMIT 1",
            (character["id"], enrolled),
        ).fetchone()
    )


def _live_context(db, store, account_id, generation, character):
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
    store.lock_character(db, account_id, generation, character["id"], selected=True)
    current = store.character(account_id, character["id"], db)
    row = _actor(db)
    if not npc_world.nearby(current, row):
        raise ValueError("Percedal training requires the nearby public Goultard")
    state = storage.load_locked(db, current["id"])
    scope = _scope(db)
    definitions = _definitions(db, scope)
    prior = _prior_cycles(db, current["id"], scope)
    now_ms = int(store.now().timestamp() * 1000)
    cycle = recurring_missions.cycle_index(
        next(iter(definitions.values())), now_ms, policy=training.CYCLE_POLICY
    )
    return current, row, state, definitions, prior, now_ms, cycle


@lru_cache(maxsize=1)
def _native_nodes():
    catalogue = npc_dialogue.catalog()
    nodes = catalogue["node_index"]
    expected = {
        (ROOT, 10352): (5, INITIAL_CRITERION),
        (ROOT, 10357): (7, RECOVERY_CRITERION),
        (ROOT, 10349): (10, ""),
        (4151, 10353): (5, ""),
        (4152, 10354): (5, f"({RESET_CRITERION}) or ({INITIAL_CRITERION})"),
        (4154, 10358): (7, ""),
    }
    for (node_id, choice_id), authority in expected.items():
        node = nodes[node_id]
        choices = [choice for choice in node["choices"] if choice["id"] == choice_id]
        if (
            node["criteria"]
            or len(choices) != 1
            or (choices[0]["type"], choices[0]["criteria"]) != authority
        ):
            raise ValueError("Installed Goultard training dialogue changed")
    return nodes


def try_begin(
    store, account_id, generation, character, actor_id, action_id, *, character_provider
):
    """Keep all ordinary and reviewed story consumers ahead of this branch."""
    if (
        (actor_id, action_id) != (ACTOR, ACTION)
        or character.get("map_id") != training.GOULTARD_MAP
        or character.get("instance_id") != 0
        or character.get("level", 0) < 9
    ):
        return None
    with store.connection() as db:
        if not _enabled(db):
            return None
        current, row, state, definitions, prior, now_ms, cycle = _live_context(
            db, store, account_id, generation, character
        )
        if not dungeon_criteria.evaluate(store, BETA_CRITERION, character=current):
            return None
        scope = definitions.keys()
        packets = []
        edges = _offered_edges(current, state, prior, cycle, scope)
        if _supplement_available(db, current, state, scope, prior, cycle):
            from wakfu_server.ecology_feedback import information

            packets = _accept(
                db, store, current, state, definitions, prior, now_ms, add_only=True
            )
            packets.append(
                information(
                    "Goultard added new training assignments to your quest journal."
                )
            )
            edges = () if _carried_whistle(current) else RECOVERY
        if not edges:
            return (None, packets) if packets else None
    graph = {
        (source, choice): target
        for source, choice, target in (*edges, *WARRIOR_DIALOGUE, EXIT)
    }
    offered_nodes = {source for source, _ in graph}
    offered_choices = {choice for _, choice in graph}
    session = npc_dialogue.DialogueSession(
        _native_nodes(),
        graph,
        authorize_node=lambda node: node["id"] in offered_nodes,
        authorize_choice=lambda choice: choice["id"] in offered_choices,
    )
    session.percedal_training_branch = edges
    session.percedal_training_owner = (account_id, current["id"], generation)

    def speaker(speaker_id, node_id):
        actor = character_provider()
        return (
            speaker_id == ACTOR
            and node_id in offered_nodes
            and (actor.get("account_id"), actor.get("id"))
            == (account_id, current["id"])
            and npc_world.nearby(actor, row)
        )

    return session, packets + [session.open(ROOT, ACTOR, speaker)]


def _grant_whistle(db, store, character):
    """The enclosing owner lease serializes this grant with owned storage moves."""
    if _carried_whistle(character):
        items = [
            item
            for item in character["inventory_items"]
            if item["reference"] == training.WHISTLE and item["quantity"] > 0
        ]
        if len(items) == 1 and training._owns_whistle(character, items[0]["uid"]):
            return []
        raise ValueError("Invalid owned training whistle")
    account = character["account_id"]
    owned = db.execute(
        "SELECT 1 FROM inventory_items i JOIN characters c ON c.id=i.character_id "
        "WHERE c.account_id=%s AND c.deleted_at IS NULL AND i.reference=%s "
        "UNION ALL SELECT 1 FROM account_haven_chests h "
        "CROSS JOIN LATERAL jsonb_array_elements(h.items) i "
        "WHERE h.account_id=%s AND i->'item'->>'reference'=%s LIMIT 1",
        (account, training.WHISTLE, account, str(training.WHISTLE)),
    ).fetchone()
    if owned is not None:
        raise ValueError("Recupera el silbato de entrenamiento que ya tiene tu cuenta.")
    from wakfu_server.combat_drop_delivery import _template_binding
    from wakfu_server.inventory_move import ACQUISITION_STACKS

    if (
        _template_binding(training.WHISTLE)[1:] != (4, True)
        or ACQUISITION_STACKS.get(training.WHISTLE, {}).get("maximum") != 1
    ):
        raise ValueError(
            "Installed training whistle does not match its bound single unit"
        )
    return rewards._item(db, store, character, training.WHISTLE, 1)


def _accept(db, store, character, state, definitions, prior, now_ms, *, add_only=False):
    after, accepted = training.enroll(
        character,
        state,
        definitions,
        prior,
        now_ms=now_ms,
        beta_mode=False,
        add_only=add_only,
    )
    if not accepted:
        raise ValueError("This Percedal training period is already accepted")
    packets = [] if add_only else _grant_whistle(db, store, character)
    identity = character["id"]
    baseline, reset = state, []
    for quest, cycle in sorted(accepted.items()):
        fact = dict(
            kind="percedal_training_supplement"
            if add_only
            else "percedal_training_acceptance",
            quest_id=quest,
            cycle=cycle,
            actor_id=ACTOR,
            action_id=ACTION,
        )
        if not add_only:
            fact.update(node_id=4152, choice_id=10354)
        if not storage.record_event(
            db, identity, f"percedal-training:{quest}:{cycle}:accept", fact
        ):
            raise ValueError(
                "Percedal training acceptance lacks its owned journal state"
            )
        db.execute(
            "INSERT INTO character_recurring_mission_cycles "
            "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES(%s,%s,%s,%s)",
            (identity, quest, cycle, now_ms),
        )
        if quest in prior:
            packets.append((13205, struct.pack(">qi", identity, quest)))
            baseline = recurring_missions.reset(baseline, definitions[quest])
            reset.append(quest)
    storage.store(db, identity, after)
    return packets + wire.changes(
        identity,
        baseline,
        after,
        [],
        [],
        now_ms,
        definitions=definitions,
        already_reset=tuple(reset),
    )


def choose(store, account_id, generation, character, session, body):
    if session.percedal_training_owner != (account_id, character["id"], generation):
        raise ValueError("This Percedal training dialogue belongs to another selection")
    request = npc_dialogue.decode_request(npc_dialogue.CHOICE_REQUEST, body)
    previous = (
        session.node_id,
        session.speaker_id,
        session.authorize_speaker,
        session.previous_choice_id,
    )
    try:
        with store.connection() as db:
            if not _enabled(db):
                raise ValueError("Percedal training is unavailable")
            current, _, state, definitions, prior, now_ms, cycle = _live_context(
                db, store, account_id, generation, character
            )
            if not dungeon_criteria.evaluate(store, BETA_CRITERION, character=current):
                raise ValueError("Percedal training is unavailable")
            edges = _offered_edges(current, state, prior, cycle, definitions.keys())
            if edges != session.percedal_training_branch:
                raise ValueError("Percedal training changed; speak to Goultard again")
            packet = session.choose(**request)
            terminal = (request["node_id"], request["choice_id"], 0)
            if terminal == INITIAL[-1]:
                packets = _accept(db, store, current, state, definitions, prior, now_ms)
            elif terminal == RECOVERY[-1]:
                packets = _grant_whistle(db, store, current)
                if packets:
                    from uuid import uuid4

                    storage.record_event(
                        db,
                        current["id"],
                        f"percedal-whistle:{uuid4().hex}",
                        dict(
                            kind="percedal_training_whistle_recovered",
                            cycle=cycle,
                            actor_id=ACTOR,
                            choice_id=10358,
                        ),
                    )
            else:
                packets = []
            return packets + ([] if packet is None else [packet])
    except BaseException:
        (
            session.node_id,
            session.speaker_id,
            session.authorize_speaker,
            session.previous_choice_id,
        ) = previous
        raise
