"""Qualify regional story dungeon victories from owned final receipts."""

from wakfu_server import dungeon_difficulty

from . import mission_toolkit
from .ogrest_wrath_dungeons import _final


EVENT_KIND = "pandalucia_qualified_dungeon_completed"
QUEST = 4661
MECHAS_DEFEATED = 9584

# Native dungeon: (objective, interior map, original boss).
FINALS = {47: (9814, 1266, 5114), 143: (9585, 912, 4727), 147: (9586, 165, 4918)}


def _qualified(row, native, level):
    if not native.get("difficulty_available", False):
        return False
    snapshot = row["snapshot"]
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("schema_version") != 1
        or snapshot.get("instance_id") != row["instance_id"]
        or snapshot.get("selection_revision") != row["selection_revision"]
        or snapshot.get("profile_key") != native["profile_key"]
    ):
        return False
    stasis = snapshot.get("stasis_level")
    if (
        type(stasis) is not int
        or not native["minimum_stasis"] <= stasis <= 10
        or type(level) is not int
        or level <= 0
    ):
        return False
    return stasis >= 3 or level <= dungeon_difficulty.ceiling_band(
        native["native_level"]
    )


def settle(db, store, character, fight, event, before):
    """Emit only for the original boss in the owner's completed main dungeon."""
    dungeon = event["completed_dungeon_id"]
    if type(dungeon) is not int or dungeon not in FINALS:
        return []
    objective, map_id, boss = FINALS[dungeon]
    quest, prerequisites, kind = (
        (4721, {9812, 9813}, "sadida_qualified_dungeon_completed")
        if dungeon == 47
        else (QUEST, {MECHAS_DEFEATED}, EVENT_KIND)
    )
    if (
        quest not in before["running"]
        or not prerequisites <= set(before["objectives"])
        or objective in before["objectives"]
        or character["map_id"] != map_id
        or character.get("instance_id", 0) <= 0
        or fight.id != event["fight_id"]
        or fight.phase != "finished"
        or type(fight.winner) is not int
        or fight.winner not in (0, 1)
        or event["original_breeds"].count(boss) != 1
    ):
        return []
    actor = fight.actors.get(character["id"])
    if (
        actor is None
        or actor.controlled is not True
        or actor.owner_id != character["account_id"]
        or actor.team != fight.winner
        or getattr(actor, "pve_withdrawn", False)
    ):
        return []
    receipt = _final(db, character, fight.id, dungeon)
    if receipt is None or not _qualified(
        receipt, dungeon_difficulty.definition(db, dungeon), actor.effective_level
    ):
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind=kind,
        reference=dungeon,
    )
