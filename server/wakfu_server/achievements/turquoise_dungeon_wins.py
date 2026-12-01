"""Credit Juspark's strength challenge from owned, at-level dungeon finals."""

from wakfu_server import dungeon_difficulty

from . import mission_toolkit
from .ogrest_wrath_dungeons import _final, _qualified

EVENT_KIND = "turquoise_qualified_dungeon_completed"
QUEST = 4881
PREREQUISITE = 4830
MINIMUM_STASIS = 3

# Dungeon definition: (journal objective, interior map, original final boss).
FINALS = {
    161: (10110, 1281, 5176),
    163: (10111, 1283, 5188),
    155: (10112, 1256, 5046),
    159: (10113, 1271, 5137),
    166: (10119, 1296, 5241),
}


def settle(db, store, character, fight, event, before):
    dungeon = event["completed_dungeon_id"]
    if dungeon not in FINALS:
        return []
    objective, map_id, boss = FINALS[dungeon]
    if (
        QUEST not in before["running"]
        or PREREQUISITE not in before["completed"]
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
