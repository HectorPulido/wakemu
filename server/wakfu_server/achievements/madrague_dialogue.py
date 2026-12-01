"""Owner-scoped La Mädrague Gnat admission and native turn-ins.

The local Gnat placement is a waypoint-derived fallback. Native quest
definitions, dialogue nodes, choices, calendar guards, and rewards remain the
authority; this module does not publish or activate the event globally.
"""

from copy import deepcopy
import struct

from . import conversation, lifecycle, mission_progress, recurring_turnin
from . import storage, wire

QUEST_SHELLS, QUEST_FINE, QUEST_BLACK = 2893, 2898, 2903
QUEST_WEEKLY, QUEST_MONTHLY = 2899, 2900
QUEST_SHORE, QUEST_RESCUE, QUEST_RETURN = 2913, 2915, 2916
OBJECTIVE_SHELLS, OBJECTIVE_FINE, OBJECTIVE_BLACK = 5894, 5901, 5906
OBJECTIVE_SHORE_RETURN, OBJECTIVE_RESCUE, OBJECTIVE_FINAL_RETURN = 5988, 5989, 5990
NODE = 3454
CHOICE_SHELLS, CHOICE_DAILY, CHOICE_BLACK_OFFER = 8722, 8638, 8642
CHOICE_SHORE_RETURN, CHOICE_FINAL_RETURN = 8726, 8728
CHOICE_FINE_PAY, CHOICE_FINE_SHORT = 8639, 8781
CHOICE_BLACK_PAY, CHOICE_BLACK_SHORT = 8666, 8782
EXIT = 8624
REFERENCE, ACTION = 4016, 754
ACTOR = -2251799893494016
POLICY = "wakemu.madrague-native-dialogue.v1"
CYCLE = {"cycle_policy": "fixed_native_anchor_v1"}
COUNTER_QUESTS = {2899, 2900}
DEFINITION_HASHES = {
    QUEST_SHELLS: "4470f0c4e4c2a2b551c5be77e3284e72436b3dcfde2efebf428832ea0bfc3cf3",
    QUEST_FINE: "add6781d078ec5bd864d705a55baae6b994593047b33f091af9a5a0119cb1ff1",
    QUEST_BLACK: "c56ede2c8027a0ff3cd236173640f3069dfb7f3b2024ff04dd9ca2d836600fd8",
    QUEST_SHORE: "81b06f7fc6c8280e4c246031b5ebc9f0c4bea7243bf744b93869777ef9764b26",
    QUEST_RESCUE: "b65d5b3ac420dd680aa55e7568faef6a5bf158d72e4a300579e0b14f89cfbbc1",
    QUEST_RETURN: "0438e467041f4e59d7074c6e343feb8403b073aca73041b22ba2bb8672a985f8",
    2899: "6962a6585aa5cba5071a6705e76ff619548438c2590a8fab97a6860d8a369c62",
    2900: "4bc5f46211d7c835571a06bb9b05009004912a3b682a2c2a6b565ccc81451a98",
    2901: "2b44928a6666e3417068f9d1085d61917d282f109d7aad4a84f00805680585e3",
}
WINDOW = "IsAfter(27,07,2027,10,00,00) and " "IsBefore(31,08,2027,10,00,00)"
PLACEMENT = {
    "actor_id": ACTOR,
    "reference_id": REFERENCE,
    "map_id": 527,
    "instance_id": 0,
    "x": -9,
    "y": 3,
    "z": 3,
    "direction": 1,
    "dialogue_root": NODE,
    "action_ids": [ACTION],
    "interaction_range": 4,
    "enabled": True,
    "provenance": (
        "wakemu.qualified-quest-conversation.v1: locally placed Gnat fallback "
        "at the native La Mädrague waypoint, grounded on a published map527 "
        "SM6 cell; original actor spawn not claimed"
    ),
}
_CHOICES = {
    CHOICE_SHELLS: (7, "IsAchievementRunning(2893)"),
    CHOICE_DAILY: (
        5,
        "IsAchievementComplete(2913) and "
        "(CanResetAchievement(2898) or CanResetAchievement(2899) or "
        "CanResetAchievement(2900))",
    ),
    CHOICE_SHORE_RETURN: (
        7,
        "IsAchievementRunning(2913) and IsAchievementObjectiveComplete(5984) and "
        "IsAchievementObjectiveComplete(5985) and IsAchievementObjectiveComplete(5986) and "
        "IsAchievementObjectiveComplete(5987) and not IsAchievementObjectiveComplete(5988)",
    ),
    CHOICE_FINAL_RETURN: (7, "IsAchievementRunning(2916)"),
    CHOICE_BLACK_OFFER: (
        5,
        "GetRealLevel() >= 36 and IsAchievementComplete(2901) and "
        "CanResetAchievement(2903)",
    ),
    CHOICE_FINE_PAY: (
        8,
        "IsAchievementRunning(2898) and GetItemQuantity(20413) >= 10",
    ),
    CHOICE_FINE_SHORT: (
        10,
        "IsAchievementRunning(2898) and GetItemQuantity(20413) < 10",
    ),
    CHOICE_BLACK_PAY: (
        8,
        "IsAchievementRunning(2903) and GetItemQuantity(20414) >= 10",
    ),
    CHOICE_BLACK_SHORT: (
        10,
        "IsAchievementRunning(2903) and GetItemQuantity(20414) < 10",
    ),
    EXIT: (10, ""),
}


def event_window_open(now_ms):
    """Apply strict native start/end comparisons."""
    from wakfu_server.combat_inventory_date_conditions import calendar_milliseconds

    start = calendar_milliseconds((27, 7, 2027, 10, 0, 0))
    end = calendar_milliseconds((31, 8, 2027, 10, 0, 0))
    return type(now_ms) is int and start < now_ms < end


def _definitions(db):
    definitions = lifecycle._native(db, DEFINITION_HASHES)
    if set(definitions) != set(DEFINITION_HASHES) or any(
        conversation._digest(row) != DEFINITION_HASHES[identity]
        for identity, row in definitions.items()
    ):
        raise ValueError("Installed La Mädrague native definitions changed")
    if any(row.get("cjT") != 1816682400000 for row in definitions.values()):
        raise ValueError("Installed La Mädrague calendar anchor changed")
    return definitions


def _verify_dialogue(native):
    speaker = next(
        (row for row in native["speakers"] if row.get("ref") == REFERENCE), None
    )
    if speaker is None or speaker.get("actions") != [
        {"id": ACTION, "type": 4, "criteria": ""}
    ]:
        raise ValueError("Installed Gnat speaker/action changed")
    if native["translations"].get("en", {}).get("content.7.4016") != (
        "Gnat - Meridia of Shells"
    ):
        raise ValueError("Installed Gnat identity changed")
    node = native["node_index"].get(NODE)
    if node is None:
        raise ValueError("Installed Gnat dialogue node is missing")
    installed = {choice["id"]: choice for choice in node["choices"]}
    for choice_id, (kind, criterion) in _CHOICES.items():
        row = installed.get(choice_id)
        if row is None or (row.get("type"), row.get("criteria")) != (
            kind,
            criterion,
        ):
            raise ValueError("Installed Gnat dialogue choices changed")


def qualified_placement(row):
    return all(row.get(key) == value for key, value in PLACEMENT.items())


def for_owner(db, store, character):
    if (
        store is None
        or character is None
        or (character.get("map_id"), character.get("instance_id", 0)) != (527, 0)
        or type(character.get("level")) is not int
        or character["level"] < 10
        or not event_window_open(int(store.now().timestamp() * 1000))
    ):
        return None
    return dict(PLACEMENT, action_ids=[ACTION])


def _native_criteria(store, definition, character, state, now_ms, *, active=False):
    from wakfu_server import dungeon_criteria
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    queries = queries_from_state(state, now_ms=now_ms)
    checks = [definition.get("cjI", "")]
    if active:
        checks.append(definition.get("aHe", ""))
    return all(
        dungeon_criteria.evaluate(
            store,
            criterion,
            character=character,
            queries=queries,
            now_ms=now_ms,
        )
        for criterion in checks
    )


def _start_shells(db, store, character, definition, before, now_ms):
    """Admit 2893 from the qualified Gnat opening, without replaying history."""
    if (
        QUEST_SHELLS in before["running"]
        or QUEST_SHELLS in before["completed"]
        or QUEST_SHELLS in before.get("active_unknown", ())
        or not event_window_open(now_ms)
        or not _native_criteria(
            store, definition, character, before, now_ms, active=True
        )
    ):
        return []
    # The original node has no start choice. This owner-scoped opener is the
    # local admission trigger; recurring_turnin supplies the anchored native
    # acceptance clock and idempotent cycle receipt.
    return recurring_turnin.accept(db, store, character, definition, CYCLE)


def _accept_followups(db, store, character, definitions, completed, now_ms):
    """Accept only native-eligible periodic successors after durable completion."""
    if not event_window_open(now_ms):
        return []
    successors = {
        QUEST_SHELLS: (QUEST_SHORE,),
        QUEST_SHORE: (2899, 2900, QUEST_RESCUE),
        QUEST_RESCUE: (QUEST_RETURN,),
        QUEST_RETURN: (2901,),
    }
    packets = []
    state = storage.load_locked(db, character["id"])
    for source in sorted(set(completed)):
        for quest in successors.get(source, ()):
            definition = definitions[quest]
            if not _native_criteria(store, definition, character, state, now_ms):
                continue
            if not recurring_turnin.can_offer(
                db,
                character,
                definition,
                CYCLE,
                now_ms=now_ms,
                state=state,
                counter=quest in COUNTER_QUESTS,
            ):
                continue
            packets.extend(
                recurring_turnin.accept(
                    db,
                    store,
                    character,
                    definition,
                    CYCLE,
                    counter=quest in COUNTER_QUESTS,
                )
            )
            state = storage.load_locked(db, character["id"])
    return packets


def _accept_available_followups(db, store, character, definitions, state, now_ms):
    """Recover an eligible native successor on a later Gnat visit."""
    completed = set(state["completed"])
    sources = [
        source
        for source, successors in (
            (QUEST_SHELLS, (QUEST_SHORE,)),
            (QUEST_SHORE, (2899, 2900, QUEST_RESCUE)),
            (QUEST_RESCUE, (QUEST_RETURN,)),
            (QUEST_RETURN, (2901,)),
        )
        if source in completed
        and any(
            recurring_turnin.can_offer(
                db,
                character,
                definitions[quest],
                CYCLE,
                now_ms=now_ms,
                state=state,
                counter=quest in COUNTER_QUESTS,
            )
            and _native_criteria(store, definitions[quest], character, state, now_ms)
            for quest in successors
        )
    ]
    return _accept_followups(db, store, character, definitions, sources, now_ms)


def _complete_summary_at_gnat(db, store, character, definitions, state, now_ms):
    """Close native 2901 at the established Gnat return after earned 2916.

    Native 2901 has one empty objective and no installed object, actor or
    dialogue producer. The local owner-scoped Gnat return is the explicit
    contextual completion point; no native choice or text is invented.
    """
    if (
        not event_window_open(now_ms)
        or 2916 not in state["completed"]
        or 2901 in state.get("active_unknown", ())
        or not _native_criteria(store, definitions[2901], character, state, now_ms)
    ):
        return []
    definition = definitions[2901]
    cycle = recurring_turnin._cycle(definition, now_ms, CYCLE["cycle_policy"])
    receipt = recurring_turnin._last(db, character["id"], 2901)
    if receipt is None or receipt["cycle_index"] != cycle:
        if not recurring_turnin.can_offer(
            db, character, definition, CYCLE, now_ms=now_ms, state=state
        ):
            return []
        accepted = recurring_turnin.accept(db, store, character, definition, CYCLE)
        state = storage.load_locked(db, character["id"])
    else:
        accepted = []
    if 2901 not in state["running"]:
        return accepted
    result = recurring_turnin.deliver(
        db,
        store,
        character,
        definition,
        {
            "cycle_policy": CYCLE["cycle_policy"],
            "objective_id": 6034,
            "item_reference": 0,
            "item_quantity": 0,
        },
    )
    return accepted + result["packets"]


def _settle_daily_milestone(db, store, character, token):
    """Count one real daily 2898 completion and emit its weekly edge once."""
    from . import mission_toolkit

    before = storage.load_locked(db, character["id"])
    reward_cycles = {}
    if (
        QUEST_WEEKLY in before["running"]
        and before.get("variables", {}).get("534", 0) >= 4
    ):
        receipt = recurring_turnin._last(db, character["id"], QUEST_WEEKLY)
        if receipt is not None:
            reward_cycles[QUEST_WEEKLY] = receipt["cycle_index"]
    packets = mission_toolkit.settle(
        db,
        store,
        character,
        token,
        "quest_completed",
        QUEST_FINE,
        only_profile="madrague",
        reward_cycles=reward_cycles,
    )
    after = storage.load_locked(db, character["id"])
    if QUEST_WEEKLY in after["completed"] and QUEST_WEEKLY not in before["completed"]:
        completion_date = after.get("completion_dates", {}).get(str(QUEST_WEEKLY))
        if type(completion_date) is not int:
            raise ValueError(
                "Madrague weekly milestone lacks its durable completion date"
            )
        monthly_before = storage.load_locked(db, character["id"])
        monthly_cycles = {}
        if (
            QUEST_MONTHLY in monthly_before["running"]
            and monthly_before.get("variables", {}).get("535", 0) >= 2
        ):
            receipt = recurring_turnin._last(db, character["id"], QUEST_MONTHLY)
            if receipt is not None:
                monthly_cycles[QUEST_MONTHLY] = receipt["cycle_index"]
        packets.extend(
            mission_toolkit.settle(
                db,
                store,
                character,
                f"madrague-weekly-counter:{completion_date}",
                "madrague_weekly_counter_completed",
                QUEST_WEEKLY,
                only_profile="madrague",
                reward_cycles=monthly_cycles,
            )
        )
    return packets


def _can_offer(db, store, character, definition, state, now_ms):
    if not event_window_open(now_ms) or not _native_criteria(
        store, definition, character, state, now_ms, active=True
    ):
        return False
    return recurring_turnin.can_offer(
        db, character, definition, CYCLE, now_ms=now_ms, state=state
    )


def _graph(db, store, character, definitions, state, now_ms):
    from wakfu_server import dungeon_criteria, npc_dialogue
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    native = npc_dialogue.catalog()
    _verify_dialogue(native)
    queries = queries_from_state(state, now_ms=now_ms)
    graph = {(NODE, EXIT): 0}
    if (
        QUEST_SHELLS in state["running"]
        and event_window_open(now_ms)
        and _native_criteria(store, definitions[QUEST_SHELLS], character, state, now_ms)
    ):
        graph[(NODE, CHOICE_SHELLS)] = 0
    shore = definitions[QUEST_SHORE]
    if (
        QUEST_SHORE in state["running"]
        and event_window_open(now_ms)
        and _native_criteria(store, shore, character, state, now_ms)
        and {5984, 5985, 5986, 5987} <= set(state["objectives"])
        and OBJECTIVE_SHORE_RETURN not in state["objectives"]
    ):
        graph[(NODE, CHOICE_SHORE_RETURN)] = 0
    final_return = definitions[QUEST_RETURN]
    if (
        QUEST_RETURN in state["running"]
        and event_window_open(now_ms)
        and _native_criteria(store, final_return, character, state, now_ms)
    ):
        graph[(NODE, CHOICE_FINAL_RETURN)] = 0
    if 2913 in state["completed"] and _can_offer(
        db, store, character, definitions[QUEST_FINE], state, now_ms
    ):
        graph[(NODE, CHOICE_DAILY)] = 0
    if (
        2901 in state["completed"]
        and character.get("level", 0) >= 36
        and _can_offer(db, store, character, definitions[QUEST_BLACK], state, now_ms)
    ):
        graph[(NODE, CHOICE_BLACK_OFFER)] = 0
    for quest, pay_choice, short_choice in (
        (QUEST_FINE, CHOICE_FINE_PAY, CHOICE_FINE_SHORT),
        (QUEST_BLACK, CHOICE_BLACK_PAY, CHOICE_BLACK_SHORT),
    ):
        if quest not in state["running"] or not event_window_open(now_ms):
            continue
        definition = definitions[quest]
        if not _native_criteria(
            store, definition, character, state, now_ms, active=True
        ):
            continue
        native_choices = native["node_index"][NODE]["choices"]
        pay = next(row for row in native_choices if row["id"] == pay_choice)
        short = next(row for row in native_choices if row["id"] == short_choice)
        if dungeon_criteria.evaluate(
            store,
            pay["criteria"],
            character=character,
            queries=queries,
            now_ms=now_ms,
        ):
            graph[(NODE, pay_choice)] = 0
        elif dungeon_criteria.evaluate(
            store,
            short["criteria"],
            character=character,
            queries=queries,
            now_ms=now_ms,
        ):
            graph[(NODE, short_choice)] = 0
    return native, graph


def dialogue(character_provider, owner, rows_provider, native, graph):
    from wakfu_server import npc_dialogue, npc_world

    allowed = {choice for node, choice in graph if node == NODE}
    session = npc_dialogue.DialogueSession(
        native["node_index"],
        graph,
        authorize_choice=lambda row: row["id"] in allowed,
    )
    session.madrague_owner = owner
    session.madrague = True

    def authorize(actor_id, node_id):
        character = character_provider()
        row = next(
            (entry for entry in rows_provider() if entry.get("actor_id") == ACTOR), None
        )
        return (
            actor_id == ACTOR
            and node_id == NODE
            and row is not None
            and qualified_placement(row)
            and (character["id"], character["account_id"]) == owner
            and npc_world.nearby(character, row)
        )

    return session, session.open(NODE, ACTOR, authorize)


def _binding(quest_id, objective, choice_id):
    from wakfu_server.achievements.conversation import QualifiedConversation

    return QualifiedConversation(
        quest_id,
        objective,
        REFERENCE,
        ACTION,
        NODE,
        choice_id,
        conversation.placement_signature(PLACEMENT),
        DEFINITION_HASHES[quest_id],
    )


def handle(app):
    """Handle only this explicitly published, owner-scoped Gnat fallback."""
    from wakfu_server import npc_dialogue, npc_world
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    session = state.npc_dialogue_session
    opening = (
        state.opcode == npc_world.INTERACTION_REQUEST
        and state.body == struct.pack(">qq", ACTOR, ACTION)
    )
    choosing = state.opcode == npc_dialogue.CHOICE_REQUEST and getattr(
        session, "madrague", False
    )
    if not opening and not choosing:
        return False
    if (
        state.character is None
        or not state.loaded
        or state.fight is not None
        or state.spectator_session is not None
        or state.bag_session is not None
        or state.environment_ticket is not None
        or app.environment_blocked()
    ):
        raise ValueError("Finish your current action before talking to Gnat")
    store, owner = runtime.STORE, state.character["id"]
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(account_id=state.account_id)
        with store.connection() as db:
            db.execute(
                "SELECT id FROM accounts WHERE id=%s FOR UPDATE",
                (state.account_id,),
            )
            store.lock_character(
                db, state.account_id, state.generation, owner, selected=True
            )
            _idle(db, owner, store.now())
            character = store.character(state.account_id, owner, db)
            now_ms = int(store.now().timestamp() * 1000)
            placement = dict(PLACEMENT)
            if (
                not qualified_placement(placement)
                or for_owner(db, store, character) is None
                or not event_window_open(now_ms)
                or character["hp"] <= 0
                or not npc_world.nearby(character, placement)
            ):
                raise ValueError("Gnat is unavailable or outside interaction range")
            native = npc_dialogue.catalog()
            _verify_dialogue(native)
            definitions = _definitions(db)
            before = storage.load_locked(db, owner)
            packets = []
            if opening:
                packets.extend(
                    _start_shells(
                        db,
                        store,
                        character,
                        definitions[QUEST_SHELLS],
                        before,
                        now_ms,
                    )
                )
                current = storage.load_locked(db, owner)
                packets.extend(
                    _accept_available_followups(
                        db, store, character, definitions, current, now_ms
                    )
                )
                current = storage.load_locked(db, owner)
                packets.extend(
                    _complete_summary_at_gnat(
                        db, store, character, definitions, current, now_ms
                    )
                )
                current = storage.load_locked(db, owner)
                rows_provider = lambda: [dict(placement)]
                native, graph = _graph(
                    db, store, character, definitions, current, now_ms
                )
                session, packet = dialogue(
                    lambda: character,
                    (owner, state.account_id),
                    rows_provider,
                    native,
                    graph,
                )
                packets.append(packet)
            else:
                if (
                    session.madrague_owner != (owner, state.account_id)
                    or session.speaker_id != ACTOR
                    or session.node_id != NODE
                    or not session.authorize_speaker(ACTOR, NODE)
                ):
                    raise ValueError("Gnat requires the selected owner's open dialogue")
                request = npc_dialogue.decode_request(state.opcode, state.body)
                edge = request["node_id"], request["choice_id"]
                if edge not in session.graph:
                    raise ValueError("Gnat did not offer that native choice")
                choice = request["choice_id"]
                current = storage.load_locked(db, owner)
                if choice in (CHOICE_DAILY, CHOICE_BLACK_OFFER):
                    quest = QUEST_FINE if choice == CHOICE_DAILY else QUEST_BLACK
                    if (
                        choice == CHOICE_DAILY
                        and 2913 not in current["completed"]
                        or choice == CHOICE_BLACK_OFFER
                        and (
                            2901 not in current["completed"] or character["level"] < 36
                        )
                    ):
                        raise ValueError("Gnat's native repeat prerequisite is missing")
                    if not _can_offer(
                        db, store, character, definitions[quest], current, now_ms
                    ):
                        raise ValueError("Gnat's native repeat cycle is unavailable")
                    accepted = recurring_turnin.accept(
                        db, store, character, definitions[quest], CYCLE
                    )
                    packets.extend(accepted)
                    if accepted:
                        from wakfu_server.ecology_feedback import information

                        sand = "fine" if quest == QUEST_FINE else "black"
                        packets.append(
                            information(
                                "Hunt for sand on the Bilbiza shore at (-62, -29, 0). "
                                f"Use !localhunt madrague {sand} there."
                            )
                        )
                elif choice == CHOICE_SHELLS:
                    result = conversation.settle(
                        db,
                        store,
                        character,
                        session,
                        _binding(QUEST_SHELLS, OBJECTIVE_SHELLS, CHOICE_SHELLS),
                        definitions[QUEST_SHELLS],
                        node_id=NODE,
                        choice_id=CHOICE_SHELLS,
                        speaker_row=placement,
                    )
                    packets.extend(result["packets"])
                    if result["applied"] and result["completed"]:
                        packets.extend(
                            _accept_followups(
                                db,
                                store,
                                store.character(state.account_id, owner, db),
                                definitions,
                                result["completed"],
                                now_ms,
                            )
                        )
                        current = storage.load_locked(db, owner)
                        packets.extend(
                            _complete_summary_at_gnat(
                                db,
                                store,
                                store.character(state.account_id, owner, db),
                                definitions,
                                current,
                                now_ms,
                            )
                        )
                elif choice in (CHOICE_SHORE_RETURN, CHOICE_FINAL_RETURN):
                    quest, objective = (
                        (QUEST_SHORE, OBJECTIVE_SHORE_RETURN)
                        if choice == CHOICE_SHORE_RETURN
                        else (QUEST_RETURN, OBJECTIVE_FINAL_RETURN)
                    )
                    result = conversation.settle(
                        db,
                        store,
                        character,
                        session,
                        _binding(quest, objective, choice),
                        definitions[quest],
                        node_id=NODE,
                        choice_id=choice,
                        speaker_row=placement,
                    )
                    packets.extend(result["packets"])
                    if result["applied"] and result["completed"]:
                        packets.extend(
                            _accept_followups(
                                db,
                                store,
                                store.character(state.account_id, owner, db),
                                definitions,
                                result["completed"],
                                now_ms,
                            )
                        )
                        current = storage.load_locked(db, owner)
                        packets.extend(
                            _complete_summary_at_gnat(
                                db,
                                store,
                                store.character(state.account_id, owner, db),
                                definitions,
                                current,
                                now_ms,
                            )
                        )
                elif choice in (CHOICE_FINE_PAY, CHOICE_BLACK_PAY):
                    quest = QUEST_FINE if choice == CHOICE_FINE_PAY else QUEST_BLACK
                    definition = definitions[quest]
                    if not _native_criteria(
                        store, definition, character, current, now_ms, active=True
                    ):
                        raise ValueError("Gnat's native mission window is closed")
                    result = recurring_turnin.deliver(
                        db,
                        store,
                        character,
                        definition,
                        {
                            "cycle_policy": CYCLE["cycle_policy"],
                            "objective_id": (
                                OBJECTIVE_FINE
                                if quest == QUEST_FINE
                                else OBJECTIVE_BLACK
                            ),
                            "item_reference": 20413 if quest == QUEST_FINE else 20414,
                            "item_quantity": 10,
                        },
                    )
                    packets.extend(result["packets"])
                    if result["applied"] and quest in result["completed"]:
                        committed_character = store.character(
                            state.account_id, owner, db
                        )
                        token = (
                            f"madrague-turnin:{quest}:"
                            f"{recurring_turnin._cycle(definition, now_ms, CYCLE['cycle_policy'])}"
                        )
                        if quest == QUEST_FINE:
                            packets.extend(
                                _settle_daily_milestone(
                                    db, store, committed_character, token
                                )
                            )
                        else:
                            from . import mission_toolkit

                            packets.extend(
                                mission_toolkit.settle(
                                    db,
                                    store,
                                    committed_character,
                                    token,
                                    "quest_completed",
                                    quest,
                                    only_profile="madrague",
                                )
                            )
                packet = session.choose(**request)
                if packet is not None:
                    packets.append(packet)
        if opening and state.npc_dialogue_session is not None:
            state.npc_dialogue_session.close()
        state.npc_dialogue_session = session if session.node_id is not None else None
        app.publish_settled_quest_packets(packets)
    return True


def walk_checkpoint(app, scene_path):
    """Settle the exact native 2915 public waypoint on an accepted walk."""
    from wakfu_server.achievements import mission_toolkit

    state, runtime = app.state, app.runtime
    target = (-64, -31, 0)
    if (
        state.character is None
        or not state.loaded
        or state.fight is not None
        or state.character.get("map_id") != 458
        or state.character.get("instance_id", 0) != 0
        or not event_window_open(int(runtime.STORE.now().timestamp() * 1000))
        or not any(
            (cell.get("x"), cell.get("y"), cell.get("z")) == target
            for cell in scene_path[1:]
        )
    ):
        return []
    character_id, account_id = state.character["id"], state.account_id
    packets = []
    with runtime.POSITIONS.account_barrier(account_id):
        runtime.flush_positions(
            account_id=account_id,
            generation=state.generation,
            character_id=character_id,
        )
        with runtime.STORE.connection() as db:
            db.execute(
                "SELECT id FROM accounts WHERE id=%s FOR UPDATE",
                (account_id,),
            )
            runtime.STORE.lock_character(
                db, account_id, state.generation, character_id, selected=True
            )
            current = runtime.STORE.character(account_id, character_id, db)
            if (
                current["map_id"],
                current.get("instance_id", 0),
                current["x"],
                current["y"],
                current["z"],
            ) != (
                458,
                0,
                scene_path[-1]["x"],
                scene_path[-1]["y"],
                scene_path[-1]["z"],
            ):
                raise ValueError(
                    "Madrague rescue checkpoint lost its committed position"
                )
            before = storage.load_locked(db, character_id)
            if QUEST_RESCUE not in before["running"] or 5989 in before["objectives"]:
                return []
            definition = _definitions(db)[QUEST_RESCUE]
            cycle = recurring_turnin._cycle(
                definition,
                int(runtime.STORE.now().timestamp() * 1000),
                CYCLE["cycle_policy"],
            )
            settled = mission_toolkit.settle(
                db,
                runtime.STORE,
                current,
                f"madrague-rescue-marker:{character_id}:{cycle}",
                "world_walk_checkpoint",
                OBJECTIVE_RESCUE,
                only_profile="madrague",
            )
            packets.extend(settled)
            after = storage.load_locked(db, character_id)
            if (
                QUEST_RESCUE in after["completed"]
                and QUEST_RESCUE not in before["completed"]
            ):
                packets.extend(
                    _accept_followups(
                        db,
                        runtime.STORE,
                        current,
                        _definitions(db),
                        [QUEST_RESCUE],
                        int(runtime.STORE.now().timestamp() * 1000),
                    )
                )
    return packets
