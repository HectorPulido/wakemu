"""Publish spoken events only after a real, authenticated native NPC opening.

The reviewed source binds an exact actor, action, map and native objective.
The event reference is that objective's identity, never a client supplied ID.
The shared planner preserves its native prerequisites and ordinary progression.
"""

from uuid import uuid4

from . import conversation, mission_toolkit, storage
from .service import _owner
from wakfu_server.dungeon_achievement_authority import queries_from_state


def on_open(store, account_id, generation, character, row, action_id, session, digest):
    from wakfu_server import quest_npc

    if (
        getattr(session, "quest_publication_sha256", None) != digest
        or getattr(session, "quest_conversation_actor_id", None) != row["actor_id"]
        or session.speaker_id != row["actor_id"]
        or session.node_id is None
        or not session.authorize_speaker(session.speaker_id, session.node_id)
    ):
        raise ValueError(
            "NPC spoken source requires an authenticated open conversation"
        )
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        actual = store.character(account_id, character["id"], db)
        _owner(db, actual)
        published = quest_npc.publication(db)
        if published is None or conversation._digest(published[0]) != digest:
            raise ValueError("NPC spoken publication changed after opening")
        current, item = quest_npc._row(db, row["actor_id"], published)
        scene_row = current
        if "dungeon_scope" in item:
            from wakfu_server import quest_dungeon_scope

            instance = quest_dungeon_scope.qualified_instance(
                db, store, actual, item, lock=True
            )
            if instance is None or instance != session.quest_dungeon_instance:
                raise ValueError("Unavailable owned dungeon quest NPC")
            scene_row = dict(current, instance_id=instance)
        if (
            conversation.placement_signature(current)
            != conversation.placement_signature(row)
            or action_id not in current["action_ids"]
            or not quest_npc._nearby_placement(actual, scene_row, item)
        ):
            raise ValueError("NPC spoken source is no longer in the owned scene")
        return settle_locked(db, store, actual, current, item, action_id)


def settle_locked(db, store, actual, current, item, action_id, *, report=None):
    """Apply a validated opening or its single authenticated terminal report."""
    from wakfu_server import quest_npc

    state = storage.load_locked(db, actual["id"])
    authority = queries_from_state(state)
    packets = []
    for binding in item.get("spoken_objectives", []):
        if (
            report is not None
            and (binding["quest_id"], binding["objective_id"]) != report
        ):
            continue
        if (
            action_id not in binding["action_ids"]
            or binding["objective_id"] in state["objectives"]
        ):
            continue
        try:
            running = authority["IsAchievementRunning"](binding["quest_id"])
        except ValueError:
            # Missing native period authority cannot earn progress, but
            # must not make an unrelated ordinary greeting unusable.
            continue
        if not running:
            continue
        criterion = binding.get("criterion")
        if criterion and not quest_npc._criterion(store, actual, criterion, authority):
            continue
        if (binding["quest_id"], binding["objective_id"]) == (3878, 8268):
            from . import ouginak_certificate

            packets.extend(
                ouginak_certificate.settle(db, store, actual, state, current, action_id)
            )
            continue
        token = (
            f"native-npc-spoken-actor:{current['actor_id']}"
            if binding.get("distinct_actor")
            else "native-npc-spoken:" + uuid4().hex
        )
        packets.extend(
            mission_toolkit.settle(
                db,
                store,
                actual,
                token=token,
                kind="npc_spoken",
                reference=binding["objective_id"],
            )
        )
        text = binding.get("text")
        if text and (
            item.get("spoken_only")
            or binding["objective_id"]
            in storage.load_locked(db, actual["id"])["objectives"]
        ):
            from wakfu_server.ecology_feedback import information

            label = item.get("personal_offer", {}).get("label")
            packets.append(information(f"{label}: {text}" if label else text))
    return packets
