"""Owned 5057 control transfer using the real native Flex combat actor."""
from .combat_mission_allies import EREBORIA_FLEX_POLICY
from .combat_quest_scene_authority import canonical_digest

FLEX = 5400
SCHEMA = "wakemu.owned.ereboria-5057.flex-possession.v1"


def _source(fight):
    manifest = getattr(fight, "native_scene_helper_manifest", None)
    if (
        manifest is None
        or manifest.get("source", {}).get("policy") != EREBORIA_FLEX_POLICY
    ):
        return None
    from .combat_encounter_scene_helpers import validated_manifest

    return validated_manifest(manifest)


def _identity(fight, source):
    (helper,) = source["helpers"]
    return dict(
        schema=SCHEMA,
        fight_id=fight.id,
        manifest_digest=fight.native_scene_helper_manifest["source_digest"],
        instance_id=source["instance_id"],
        room=source["mission_admission"]["room"],
        principal_id=source["principal_id"],
        account_id=source["account_id"],
        flex_id=helper["actor_id"],
    )


def bind_placement(fight):
    from .combat_encounter_scene_helpers import bind_scene_helper_controls

    source = _source(fight)
    if source is None:
        return
    if fight.phase != "placement" or hasattr(fight, "native_flex_possession"):
        raise ValueError("Flex can only bind the original owned placement")
    identity = _identity(fight, source)
    records = bind_scene_helper_controls(
        fight,
        source_policy=EREBORIA_FLEX_POLICY,
        source_digest=identity["manifest_digest"],
    )
    if len(records) != 1 or records[0]["actor_id"] != identity["flex_id"]:
        raise ValueError("The owned 5057 room did not register its real Flex actor")
    fight.native_flex_possession = identity


def _admission(fight):
    source = _source(fight)
    identity = getattr(fight, "native_flex_possession", None)
    if source is None or identity != _identity(fight, source):
        raise ValueError("Flex lost the original owned story admission")
    return identity


def verifies_exclusion(fight, actor, row):
    identity = _admission(fight)
    return (
        actor is not None
        and actor.id == identity["principal_id"] == row.get("actor_id")
        and actor.owner_id == identity["account_id"]
        and actor.controlled is True
        and not getattr(actor, "pve_withdrawn", False)
        and row.get("admission_digest") == canonical_digest(identity)
        and type(row.get("hp_before")) is int
        and row["hp_before"] > 0
        and actor.hp == row["hp_before"]
    )


def _controlled_actor(fight, identity):
    from .combat_effective_control import effective_input_owner
    from .combat_controller_registry import current_native_controller

    actor = fight.actors[identity["flex_id"]]
    receipt = getattr(fight, "native_npc_initialization_receipts", {}).get(actor.id)
    if (
        actor.controlled
        or actor.hp <= 0
        or actor.team != fight.actors[identity["principal_id"]].team
        or current_native_controller(fight, actor.id) != identity["principal_id"]
        or effective_input_owner(fight, actor) != identity["account_id"]
        or not isinstance(receipt, dict)
        or receipt.get("initialized") is not True
        or receipt.get("ref") != FLEX
    ):
        raise ValueError("Flex lacks its actual owned NPC control")
    return actor


def finish_placement(fight):
    from .combat_forced_retirement import exclude_initial_scene_principal

    identity = _admission(fight)
    _controlled_actor(fight, identity)
    principal = fight.actors[identity["principal_id"]]
    exclude_initial_scene_principal(fight, principal, canonical_digest(identity))
    fight._event(
        "ereboria_flex_placement_ended",
        principal_id=principal.id,
        actor_id=identity["flex_id"],
        room=identity["room"],
    )
    return principal.id


def excluded_principal_record(fight):
    """Publish actual fdy OUT_OF_PLAY while the original placement actor exists."""
    from .combat_controller_registry import _row
    from .combat_forced_retirement import retired_forced_fighter_ids
    from .combat_scene_controller_snapshot import NativeControllerRecord

    identity = _admission(fight)
    principal_id = identity["principal_id"]
    if principal_id not in retired_forced_fighter_ids(fight):
        raise ValueError("Missing placement exclusion for Flex")
    row = _row(fight, principal_id)
    return NativeControllerRecord(
        actor_id=principal_id,
        status="OUT_OF_PLAY",
        current_team=row["current_team"],
        original_team=row["original_team"],
        is_summon=False,
        original_controller_id=row["original_controller"],
        is_team_leader=True,
        current_controller_id=row["current_controller"],
    )


def initialize_start(fight, actor, factory, *, fight_start, before_fight_start):
    """Initial NPC state subscriptions run without reapplying player innates."""
    from .combat_forced_retirement import retired_forced_fighter_ids
    from .combat_npc_phase_controller import install_npc_phase_score
    from .combat_start_events import deliver_fight_start

    principal_id = _admission(fight)["principal_id"]
    if (
        type(fight_start) is not bool
        or actor.id != principal_id
        or principal_id not in retired_forced_fighter_ids(fight)
    ):
        raise ValueError("Flex startup requires the excluded journal owner")
    if before_fight_start is not None:
        before_fight_start(fight)
    if not fight_start:
        return fight, ()
    dispatcher, outbox = factory(
        fight, {"native_retained_container": {"present": False}}
    )
    with fight.effect_resolution():
        deliver_fight_start(
            dispatcher,
            initialized_actor_ids=tuple(
                identity for identity in fight.actors if identity != principal_id
            ),
        )
        install_npc_phase_score(dispatcher)
    return fight, tuple(outbox)


def observe_cast(fight, actor_id, uid, reference):
    """The actual successful owner-cast transaction owns this durable witness."""
    from .combat_forced_retirement import retired_forced_fighter_ids
    from wakfu_server.monsters import native_abilities

    identity = _admission(fight)
    actor = _controlled_actor(fight, identity)
    if (
        actor_id != actor.id
        or uid != reference
        or identity["principal_id"] not in retired_forced_fighter_ids(fight)
        or not any(
            row["spell_id"] == reference
            for row in native_abilities(FLEX, actor.effective_level)
        )
    ):
        raise ValueError("The 5057 room only accepts real Flex inputs")
    fight._event("ereboria_flex_cast", actor_id=actor.id, spell_id=reference)


def qualified_victory(fight, principal_id, room_order, original_monsters):
    from .combat_forced_retirement import retired_forced_fighter_ids

    if getattr(fight, "native_flex_possession", None) is None:
        return False
    try:
        identity = _admission(fight)
        actor = _controlled_actor(fight, identity)
        principal = fight.actors[identity["principal_id"]]
        source = _source(fight)
        excluded = retired_forced_fighter_ids(fight)
    except (KeyError, ValueError):
        return False
    original = {(row["id"], row["reference"]) for row in source["originals"]}
    witnessed_cast = any(
        event.get("kind") == "ereboria_flex_cast" and event.get("actor_id") == actor.id
        for event in fight.events
    )
    deaths = {
        event.get("actor_id") for event in fight.events if event.get("kind") == "death"
    }
    return (
        principal_id == principal.id
        and room_order == identity["room"]
        and principal.id in excluded
        and principal.id not in fight.order
        and not principal.turn_count
        and fight.phase == "finished"
        and fight.winner == actor.team
        and witnessed_cast
        and not any(
            event.get("kind") == "administrative_outcome" for event in fight.events
        )
        and original == {(row["id"], row["ref"]) for row in original_monsters}
        and {identity for identity, _ in original} <= deaths
    )
