"""Qualify Crimson Dofus journal wins from the owner's original dungeon finals."""

from wakfu_server import dungeon_difficulty

from . import mission_toolkit
from .ogrest_wrath_dungeons import _final, _qualified

EVENT_KIND = "crimson_qualified_dungeon_completed"
QUEST = 5718
PREDECESSOR = 5717
MINIMUM_STASIS = 5

# Dungeon definition: (native objective, interior map, original final boss).
FINALS = {
    149: (11712, 456, 4924),
    144: (11713, 1250, 2018),
    153: (11714, 963, 4923),
    139: (11715, 301, 4538),
}


def settle(db, store, character, fight, event, before):
    """Credit only the owned, at-level, Stasis 5+ final of each exact dungeon."""
    dungeon = event["completed_dungeon_id"]
    if dungeon not in FINALS:
        return []
    objective, map_id, boss = FINALS[dungeon]
    if (
        QUEST not in before["running"]
        or PREDECESSOR not in before["completed"]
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
    final = _final(db, character, fight.id, dungeon)
    if final is None or not _qualified(
        final,
        dungeon_difficulty.definition(db, dungeon),
        actor.effective_level,
        MINIMUM_STASIS,
    ):
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind=EVENT_KIND,
        reference=dungeon,
    )
