"""Explicit reconstructed quest3797 duel: native loss is story continuation.

The local owned Well route uses the installed scene hooks 19114/19116/19123.
Only the second room may bind its actual original boss and causal KO.
"""
from copy import deepcopy
from .combat_quest_scene_authority import authenticated_quest_fact, canonical_digest

POLICY = "wakemu.aguabrial.earned_story_loss.v1"
SOURCE_PATHS = (
    "combat-state-definitions.json",
    "native-retained-effect-metadata.json",
    "native-npc-spell-effect-trees.json",
)

PEAK_ROUTE = "quest-npc-1303-4273-851-3966-12197"
PEAK_GUARDIAN = 1723
PEAK_DUEL_HP = 18_000
PEAK_DUEL_WATER_MASTERY = 3_000
PEAK_NATIVE_STATES = (1128, 1, 0, 1137, 1, 0, 7998, 1, 1)


def prepare_peak_duel(db, fight, character, monsters):
    """Set the opening of the authored solo duel in its admitted Peak room."""
    if character["map_id"] != 1303 or not character["instance_id"]:
        return None
    admitted = db.execute(
        "SELECT e.player_team FROM dungeon_room_encounters e "
        "JOIN dungeon_instances i ON i.instance_id=e.instance_id "
        "JOIN dungeon_instance_members m ON m.instance_id=i.instance_id "
        "WHERE e.fight_id=%s AND i.instance_id=%s AND i.context_route_key=%s "
        "AND e.room_order=1 AND e.encounter_scope='main' AND e.status='active' "
        "AND i.status='active' AND m.character_id=%s AND m.status='active'",
        (fight.id, character["instance_id"], PEAK_ROUTE, character["id"]),
    ).fetchone()
    if admitted is None:
        return None
    player = fight.actors.get(character["id"])
    if (
        fight.phase != "placement"
        or player is None
        or not player.controlled
        or player.owner_id != character["account_id"]
        or player.team != admitted["player_team"]
        or len(fight.actors) != 2
        or len(monsters) != 1
    ):
        raise ValueError("Peak duel requires the original solo encounter")
    identity, source = next(iter(monsters.items()))
    guardian = fight.actors.get(identity)
    if (
        source["ref"] != PEAK_GUARDIAN
        or source["map_id"] != character["map_id"]
        or source["instance_id"] != character["instance_id"]
        or guardian is None
        or guardian.controlled
        or guardian.team == player.team
        or guardian.hp != guardian.max_hp
        or guardian.effect_stats is not None
    ):
        raise ValueError("Peak duel requires its fresh native guardian")
    # The Peak is a damage race against the existing third-round finisher.
    # The challenger acts first and uses their own equipped deck.
    guardian.hp = guardian.max_hp = PEAK_DUEL_HP
    guardian.initiative = player.initiative - 1
    fight.native_peak_duel_guardian = identity
    return identity


def peak_duel_initial_states(fight, identity, reference, raw):
    if identity != getattr(fight, "native_peak_duel_guardian", None):
        return raw
    if reference != PEAK_GUARDIAN or tuple(raw) != PEAK_NATIVE_STATES:
        raise ValueError("Peak duel guardian's innate states changed")
    # The borrowed defeat encounter's HP floor cannot coexist with a duel
    # that requires the guardian's ordinary death. Keep its third-round clock.
    return raw[3:]


def finish_peak_duel_initialization(guardian):
    """Set Water mastery and retain the attack bonus from the omitted HP floor."""
    for characteristic, value in ((22, PEAK_DUEL_WATER_MASTERY), (48, 100)):
        if (
            not guardian.effect_minima[characteristic]
            <= value
            <= guardian.effect_maxima[characteristic]
        ):
            raise ValueError("Peak duel characteristic exceeds native bounds")
        guardian.effect_stats[characteristic] = value


def _well_admission(db, account_id, character_id, generation):
    return db.execute(
        "SELECT c.map_id FROM characters c "
        "JOIN dungeon_instance_members m ON m.character_id=c.id AND m.instance_id=c.instance_id "
        "JOIN dungeon_instances i ON i.instance_id=m.instance_id "
        "JOIN dungeon_room_runs r ON r.instance_id=i.instance_id "
        "WHERE c.id=%s AND c.account_id=%s AND c.map_id=1147 "
        "AND i.context_route_key='quest-generic-1147-28614-2994' "
        "AND i.status='active' AND m.status='active' AND m.session_generation=%s "
        "AND r.current_room=2 AND r.status='active'",
        (character_id, account_id, generation),
    ).fetchone()


def authorize_aguabrial_scene(
    store, db, fight, *, account_id, generation, character_id, monster_references
):
    if tuple(monster_references) != (1723,):
        return None
    if fight.phase != "placement":
        raise ValueError("Aguabrial story requires actual placement admission")
    fact = authenticated_quest_fact(
        store,
        db,
        account_id=account_id,
        generation=generation,
        character_id=character_id,
        quest_id=3797,
        objective_id=7835,
        required_completed_objectives=(7834,),
    )
    if fact is None:
        return None
    actor = fight.actors.get(character_id)
    if (
        actor is None
        or not actor.controlled
        or actor.owner_id != account_id
        or getattr(actor, "pve_withdrawn", False)
    ):
        raise ValueError("Aguabrial challenger lacks actual player ownership")
    row = _well_admission(db, account_id, character_id, generation)
    if row is None:
        return None
    from wakfu_server import native_catalog
    from .combat_encounter_actor_contract import (
        ActorRoleSpec,
        EncounterActorContract,
        freeze_actor_contract,
    )

    contract = freeze_actor_contract(
        fight,
        EncounterActorContract(
            policy=POLICY,
            version=1,
            authority="authorized_wakemu_native_content_reconstruction",
            map_id=row["map_id"],
            initial_references=(1723,),
            catalog_revision=native_catalog.release(),
            source_paths=SOURCE_PATHS,
            roles=(ActorRoleSpec("boss", 1723, required_initial_states=(1128, 1137)),),
            terminal_policies=(POLICY,),
        ),
        map_id=row["map_id"],
        initial_references=(1723,),
    )
    source = dict(
        policy=POLICY,
        authority="explicit_source_backed_reconstruction",
        original_server_map="unrecovered",
        frozen_entry_map=row["map_id"],
        fight_id=fight.id,
        participant_id=character_id,
        participant_team=actor.team,
        quest=fact.record(),
        scenario_id=2307,
        fight_start_event=19114,
        story_ko_event=19116,
        story_exit_event=19123,
        lethal_effect=240347,
        admission_digest=contract["admission_digest"],
    )
    receipt = dict(source=source, source_digest=canonical_digest(source))
    existing = getattr(fight, "native_aguabrial_story_admission", None)
    if existing is not None and existing != receipt:
        raise ValueError("Cannot replace frozen Aguabrial story admission")
    fight.native_aguabrial_story_admission = receipt
    return deepcopy(receipt)


def story_admission(fight):
    receipt = getattr(fight, "native_aguabrial_story_admission", None)
    if receipt is None:
        return None
    from .combat_encounter_actor_contract import actor_contract_admission_digest

    if (
        not isinstance(receipt, dict)
        or set(receipt) != {"source", "source_digest"}
        or receipt["source_digest"] != canonical_digest(receipt["source"])
        or receipt["source"].get("policy") != POLICY
        or receipt["source"].get("fight_id") != fight.id
        or receipt["source"].get("admission_digest")
        != actor_contract_admission_digest(fight)
    ):
        raise ValueError("Frozen Aguabrial story admission changed")
    return receipt


def bind_aguabrial_start(fight):
    if story_admission(fight) is None:
        return False
    if fight.phase != "active":
        raise ValueError("Story birth requires actual native initialization")
    candidates = [
        identity
        for identity, row in getattr(
            fight, "native_npc_initialization_receipts", {}
        ).items()
        if row.get("ref") == 1723
    ]
    if len(candidates) != 1:
        raise ValueError("Aguabrial story native actor birth is ambiguous")
    from .combat_encounter_actor_contract import bind_actor_role

    bind_actor_role(fight, "boss", candidates[0])
    return True


def _story_kill(event, boss, actor):
    return (
        event.get("kind") == "kill_hp_minimum_update"
        and event.get("effect_class") == 28
        and event.get("generic_effect") == 240347
        and event.get("source_id") == boss.id
        and event.get("target_id") == actor.id
        and type(event.get("uid")) is int
        and event["uid"] > 0
        and type(event.get("hp_before")) is int
        and event.get("hp") == 0
        and event.get("minimum") == 0
    )


def _ordered_story_damage(fight, index, boss, actor, native):
    # Native spell 2604 executes 53285 and then 240347 inside group 240364.
    # The first child can kill before the original minimum-HP effect runs.
    if (
        getattr(fight, "native_table_turn", None) != 3
        or fight.phase != "finished"
        or fight.winner != boss.team
        or index + 1 >= len(fight.events)
        or native.get("source_id") != boss.id
        or native.get("effect_class") != 4
        or native.get("generic_effect") != 53285
        or native.get("ko_event_id") != 1010
    ):
        return None
    damage, death, kill = fight.events[index - 1 : index + 2]
    if (
        damage.get("kind") != "damage"
        or damage.get("source_id") != boss.id
        or damage.get("target_id") != actor.id
        or damage.get("hp") != 0
        or type(damage.get("amount")) is not int
        or damage["amount"] <= 0
        or not _story_kill(kill, boss, actor)
        or kill["hp_before"] != 0
        or type(death.get("sequence")) is not int
        or damage.get("sequence") != death["sequence"] - 1
        or kill.get("sequence") != death["sequence"] + 1
    ):
        return None
    turn = next(
        (
            event
            for event in reversed(fight.events[: index - 1])
            if event.get("kind") in ("turn_started", "turn_ended")
        ),
        {},
    )
    turn_id = turn.get("turn_id")
    delivered = getattr(fight, "native_turn_event_deliveries", {}).get(
        f"{turn_id}:{boss.id}:start", {}
    )
    if (
        turn.get("kind") != "turn_started"
        or turn.get("actor_id") != boss.id
        or turn.get("actor_turn") != 3
        or type(turn_id) is not int
        or turn_id != fight.turn_id
        or delivered
        != dict(
            phase="start",
            turn_id=turn_id,
            actor_id=boss.id,
            event_id=1001,
            suppressed=False,
        )
    ):
        return None
    return kill


def earned_story_continuation(fight):
    """Qualify the native Well defeat from the actual ordered spell outcomes."""
    admission = story_admission(fight)
    if admission is None:
        return None
    from .combat_encounter_actor_contract import validate_actor_bindings

    bindings = validate_actor_bindings(fight)
    if "boss" not in bindings:
        raise ValueError("Story boss was not bound at its actual native birth")
    source = admission["source"]
    boss = fight.actors[bindings["boss"]["actor_id"]]
    actor = fight.actors.get(source["participant_id"])
    if (
        actor is None
        or not actor.controlled
        or actor.owner_id != source["quest"]["account_id"]
        or actor.team != source["participant_team"]
        or actor.team == boss.team
        or getattr(actor, "pve_withdrawn", False)
    ):
        return None
    from .combat_ordinary_death import registered_ordinary_death

    if actor.hp != 0 or not registered_ordinary_death(fight, actor):
        return None
    for index, event in enumerate(fight.events):
        if (
            event.get("kind") != "death"
            or event.get("actor_id") != actor.id
            or index == 0
        ):
            continue
        native = getattr(fight, "native_death_event_deliveries", {}).get(
            str(event.get("sequence"))
        )
        if (
            not isinstance(native, dict)
            or native.get("actor_id") != actor.id
            or native.get("policy") != "wakemu.owned-ko-and-death-v3"
            or native.get("event_id") != 1013
            or native.get("channel") != 6
        ):
            continue
        cause = fight.events[index - 1]
        lethal_effect = 240347
        if not (_story_kill(cause, boss, actor) and cause["hp_before"] > 0):
            cause = _ordered_story_damage(fight, index, boss, actor, native)
            if cause is None:
                continue
            lethal_effect = 53285
        receipt = dict(
            policy=POLICY,
            fight_id=fight.id,
            admission_digest=source["admission_digest"],
            participant_id=actor.id,
            account_id=actor.owner_id,
            boss_actor_id=boss.id,
            boss_reference=1723,
            death_sequence=event["sequence"],
            native_running_uid=cause["uid"],
            generic_effect=240347,
            scenario_id=2307,
            story_ko_event=19116,
            story_exit_event=19123,
            result="story_continuation_after_native_loss",
            combat_victory=False,
        )
        if lethal_effect != 240347:
            receipt["native_lethal_effect"] = lethal_effect
        return receipt
    return None
