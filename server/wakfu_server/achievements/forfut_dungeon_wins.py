"""Credit the Old Belt from exact owned, at-level Stasis 5+ final rooms."""

from wakfu_server import dungeon_difficulty

from . import mission_toolkit
from .ogrest_wrath_dungeons import _final, _qualified

EVENT_KIND = "forfut_qualified_dungeon_completed"

# Definition: (journal objective, original interior, final boss).
FINALS = {
    49: (8883, 330, 1836),
    82: (8888, 795, 2827),
    85: (8889, 816, 3048),
}


def settle(db, store, character, fight, event, before):
    dungeon = event["completed_dungeon_id"]
    if dungeon not in FINALS or 4277 not in before["running"]:
        return []
    objective, map_id, boss = FINALS[dungeon]
    if (
        4262 not in before["completed"]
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
        5,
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
