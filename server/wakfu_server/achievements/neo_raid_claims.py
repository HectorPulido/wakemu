"""Authenticated Neo Jonk progression for the source-attested raid journal."""

from copy import deepcopy
from dataclasses import dataclass

from . import lifecycle, neo_raid_scope, storage, wire
from . import neo_raid_contracts as neo

MAP = 1464
# The native objective marks (0,2,0), which is disconnected from the HQ floor.
# The installed actor meets players on the adjacent reachable cell.
POSITION = (1, 2, 0)
ACTOR = -2251799813693820
PLACEMENT = dict(
    actor_id=ACTOR,
    reference_id=neo.JONK_REFERENCE,
    map_id=MAP,
    instance_id=0,
    x=POSITION[0],
    y=POSITION[1],
    z=POSITION[2],
    direction=3,
    interaction_range=2,
    dialogue_root=neo.JONK_ROOT,
    action_ids=(neo.JONK_ACTION,),
    provenance="local_neo_jonk_meeting_v1",
)


@dataclass(frozen=True)
class WinningRaid:
    dungeon: int
    fight_id: int
    route_key: str
    version: int
    plan_hash: str
    at_level: bool


def winning_raid(db, character, fight, event, *, scoped_routes):
    """Reattest an owned original final under its pinned Neo raid route.

    The caller provides only trusted source-qualified route/version pins from
    the actor's scoped raid policy. There is no generic Neo flag override.
    """
    from wakfu_server import dungeon_difficulty, dungeon_entry_paths, dungeon_runtime
    from wakfu_server.achievements.service import _event

    raid = neo.BY_DUNGEON.get(event.get("completed_dungeon_id"))
    if (
        raid is None
        or raid.dungeon not in scoped_routes
        or event.get("fight_id") != fight.id
    ):
        return None
    configuration = getattr(fight, "native_system_configuration", {})
    if configuration.get("wakemu_neo_mode") != {
        "version": 1,
        "is_neo_server": True,
    } or (configuration.get("overrides", {}).get("server.group.isneo") is not True):
        return None
    retained = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], f"fight:{fight.id}"),
    ).fetchone()
    originals = event.get("original_monsters", ())
    if (
        retained is None
        or retained["payload"] != event
        or _event(
            db,
            character,
            fight,
            [dict(id=actor, ref=ref) for actor, ref in originals],
        )
        != event
    ):
        raise ValueError("Neo raid requires its owned original winning fight receipt")
    run = db.execute(
        "SELECT i.instance_id,i.context_route_key,i.context_policy_version,r.catalog_hash,r.rooms,e.room_order "
        "FROM dungeon_room_encounters e JOIN dungeon_room_runs r ON r.instance_id=e.instance_id "
        "JOIN dungeon_instances i ON i.instance_id=e.instance_id "
        "WHERE e.fight_id=%s AND e.status='victory' AND r.status='completed' AND i.definition_id=%s",
        (fight.id, raid.dungeon),
    ).fetchone()
    if run is None or (
        run["context_route_key"],
        run["context_policy_version"],
    ) != tuple(scoped_routes[raid.dungeon]):
        return None
    _, pinned = dungeon_runtime.configuration_for_instance(db, run["instance_id"])
    plan = pinned["compiled_plan"]
    rooms = dungeon_entry_paths.frozen_rooms(pinned)
    if (
        plan["definition_id"] != raid.dungeon
        or plan["document_sha256"] != run["catalog_hash"]
        or not rooms
        or rooms != run["rooms"]
    ):
        return None
    final = max(rooms, key=lambda room: room["order"])
    if final["order"] != run["room_order"]:
        return None
    if raid.dungeon == 219:
        from wakfu_server.neo_d219_challenge import qualifies

        if not qualifies(db, run["instance_id"], character["id"], fight):
            return None
    elif not neo.qualifying_originals(raid, final, originals):
        return None
    actor = fight.actors[character["id"]]
    # Use the actual frozen competitive modulation rule for the local "at
    # level" daily/weekly policy. Neither quest display level nor real level
    # can stand in for native encounter-owned effective level.
    effective_level = getattr(actor, "level", None)
    context = (
        dungeon_difficulty.encounter_context(
            db, fight.id, effective_level=effective_level
        )
        if type(effective_level) is int and effective_level > 0
        else None
    )
    return WinningRaid(
        raid.dungeon,
        fight.id,
        run["context_route_key"],
        run["context_policy_version"],
        run["catalog_hash"],
        context is not None and context["downscaled"],
    )


def _first_key(dungeon):
    return f"local-neo-raid:{dungeon}:first-win"


def _lifetime(db, owner):
    rows = db.execute(
        "SELECT event_key,payload FROM character_achievement_events "
        "WHERE character_id=%s AND starts_with(event_key,'local-neo-raid:') "
        "AND right(event_key,10)=':first-win'",
        (owner,),
    ).fetchall()
    first_wins = set()
    for row in rows:
        fact = row["payload"]
        dungeon = fact.get("dungeon")
        if (
            dungeon not in neo.BY_DUNGEON
            or row["event_key"] != _first_key(dungeon)
            or (fact.get("kind"), fact.get("owner"))
            != ("local_neo_raid_first_win_v1", owner)
        ):
            raise ValueError("Neo lifetime victory receipt is inconsistent")
        first_wins.add(dungeon)
    return first_wins


def _complete(state, native, objective, now_ms):
    """Apply one already qualified hidden native objective."""
    identity = native["d"]
    if identity in state["completed"] or objective in state["objectives"]:
        return [], []
    if identity not in state["running"]:
        state["running"] = sorted((*state["running"], identity))
    lifecycle.retain_activation(state)
    state["objectives"] = sorted((*state["objectives"], objective))
    if not {row["d"] for row in native["cjJ"]} <= set(state["objectives"]):
        return [objective], []
    state["running"].remove(identity)
    state["completed"] = sorted((*state["completed"], identity))
    state["completion_dates"][str(identity)] = now_ms
    state["recent"] = (state["recent"] + [dict(id=identity, date_ms=now_ms)])[-255:]
    state["tracking"] = [quest for quest in state["tracking"] if quest != identity]
    return [objective], [identity]


def _apply(
    db, store, character, before, after, objectives, completed, definitions, now_ms
):
    from .service import drain_rewards

    owner = character["id"]
    for identity in completed:
        for reward in definitions[identity]["cjK"]:
            if not storage.claim_reward(
                db, owner, identity, "once", reward["d"], reward
            ):
                raise ValueError(
                    "Neo Jonk reward already exists without matching progress"
                )
    storage.store(db, owner, after)
    return wire.changes(
        owner,
        before,
        after,
        objectives,
        completed,
        now_ms,
        definitions=definitions,
    ) + (drain_rewards(db, store, character) if completed else [])


def record_victory(db, store, character, fight, event):
    """Derive lifetime neo defeat count from distinct owned raid finals."""
    scope = neo_raid_scope.for_owner(db, character)
    if scope is None:
        return None, []
    before = storage.load_locked(db, character["id"])
    if neo.INTRODUCTION not in before["completed"]:
        return None, []
    victory = winning_raid(
        db, character, fight, event, scoped_routes=scope.route_pins()
    )
    if victory is None:
        return None, []
    owner = character["id"]
    defeats = _lifetime(db, owner)
    if victory.dungeon in defeats:
        return victory, []
    if not storage.record_event(
        db,
        owner,
        _first_key(victory.dungeon),
        dict(
            kind="local_neo_raid_first_win_v1",
            owner=owner,
            dungeon=victory.dungeon,
            fight_id=victory.fight_id,
            route_key=victory.route_key,
            version=victory.version,
            plan_hash=victory.plan_hash,
        ),
    ):
        raise ValueError("Neo raid first-victory receipt already exists")
    after = deepcopy(before)
    after["variables"]["826"] = len(defeats) + 1
    native = neo.definition(db, neo.MILESTONE, scope.revision)
    if neo.MILESTONE not in (*after["completed"], *after["running"]):
        after["running"] = sorted((*after["running"], neo.MILESTONE))
    now_ms = int(store.now().timestamp() * 1000)
    objectives, completed = (
        _complete(after, native, 11566, now_ms) if len(defeats) == 12 else ([], [])
    )
    return victory, _apply(
        db,
        store,
        character,
        before,
        after,
        objectives,
        completed,
        {neo.MILESTONE: native},
        now_ms,
    )


def begin(
    db,
    store,
    account,
    generation,
    owner,
    row,
    *,
    revision,
    scoped_access,
    character_provider,
):
    """Open the exact authored HQ seat using a selected, explicitly scoped owner."""
    from wakfu_server import npc_dialogue, npc_world

    store.lock_character(db, account, generation, owner, selected=True)
    character = store.character(account, owner, db)
    if (
        not scoped_access(db, character)
        or row != PLACEMENT
        or not npc_world.nearby(character, row)
    ):
        raise ValueError("Approach Neo Jonk in the headquarters")
    journal = storage.load_locked(db, owner)
    if neo.INTRODUCTION not in journal["completed"]:
        raise ValueError("Finish the Neo Raid introduction first")
    claim = neo.next_claim(_lifetime(db, owner), journal["completed"])
    nodes = neo.native_claim_dialogue()
    graph = {(neo.JONK_ROOT, 15316): None}
    if claim is not None:
        graph[(neo.JONK_ROOT, claim.branch)] = claim.node
        graph[(claim.node, claim.terminal)] = None
    session = npc_dialogue.DialogueSession(
        nodes,
        graph,
        authorize_node=lambda row: True,
        authorize_choice=lambda row: any(choice == row["id"] for _, choice in graph),
    )
    session.neo_jonk = (owner, account, generation, revision)

    def authorize(speaker, node):
        visible = character_provider()
        return (
            speaker == ACTOR
            and (node == neo.JONK_ROOT or claim is not None and node == claim.node)
            and (visible["id"], visible["account_id"]) == (owner, account)
            and npc_world.nearby(visible, PLACEMENT)
        )

    return session, session.open(neo.JONK_ROOT, ACTOR, authorize)


def claim(
    db, store, account, generation, owner, session, request, *, revision, scoped_access
):
    """Settle only the offered terminal choice and preserve native gift rewards."""
    from wakfu_server import npc_world
    from wakfu_server.achievements.service import _owner

    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
    store.lock_character(db, account, generation, owner, selected=True)
    character = store.character(account, owner, db)
    if (
        getattr(session, "neo_jonk", None) != (owner, account, generation, revision)
        or session.speaker_id != ACTOR
        or session.node_id != request["node_id"]
        or not scoped_access(db, character)
        or not npc_world.nearby(character, PLACEMENT)
        or not session.authorize_speaker(ACTOR, request["node_id"])
    ):
        raise ValueError("Neo Jonk claim is not offered to this selected owner")
    _owner(db, character)
    before = storage.load_locked(db, owner)
    if neo.INTRODUCTION not in before["completed"]:
        raise ValueError("Neo Jonk requires the finished introduction")
    pending = neo.next_claim(_lifetime(db, owner), before["completed"])
    edge = request["node_id"], request["choice_id"]
    if (
        pending is None
        or edge != (pending.node, pending.terminal)
        or edge not in session.graph
    ):
        raise ValueError("Neo Jonk reward is not available")
    native = neo.definition(db, pending.quest, revision)
    milestone = neo.definition(db, neo.MILESTONE, revision)
    after = deepcopy(before)
    now_ms = int(store.now().timestamp() * 1000)
    objectives, completed = _complete(after, native, pending.objective, now_ms)
    if not completed or not storage.record_event(
        db,
        owner,
        f"local-neo-raid:jonk:{pending.tier}",
        dict(
            kind="local_neo_jonk_claim_v1",
            npc_reference=neo.JONK_REFERENCE,
            actor_id=ACTOR,
            action_id=neo.JONK_ACTION,
            node_id=pending.node,
            choice_id=pending.terminal,
            quest=pending.quest,
            owner=owner,
        ),
    ):
        raise ValueError("Neo Jonk claim lacks a matching once-only receipt")
    after["variables"]["827"] = pending.tier
    if pending.tier == 13:
        final_objectives, final_completed = _complete(after, milestone, 11567, now_ms)
        objectives.extend(final_objectives)
        completed.extend(final_completed)
    return _apply(
        db,
        store,
        character,
        before,
        after,
        objectives,
        completed,
        {pending.quest: native, neo.MILESTONE: milestone},
        now_ms,
    )
