"""Award the Forest resonance orb from the filed Egg Cavern victory report."""

from psycopg.types.json import Jsonb

from wakfu_server import quest_inventory
from wakfu_server.achievements import storage

MAP = 1436
QUEST, VICTORY, REPORT = 5340, 11299, 11300
GENERATOR_OBJECTIVE = 11203
ORB = 32420
REPORT_KEY = f"misty-isle-egg-cavern:{REPORT}"
ENTITLEMENT_KEY = f"misty-isle-forest-orb:{REPORT}:{ORB}"
REPORT_FACTS = {
    "quest_id": QUEST,
    "objective_id": REPORT,
    "map_id": MAP,
    "action": "dungeon-report",
    "completed_prerequisite": VICTORY,
}


def grant_for_report(db, owner):
    """The cavern caller owns the selected position, character lock and transaction."""
    if (owner["map_id"], owner["instance_id"]) != (MAP, 0):
        return []
    actor_id = owner["id"]
    journal = storage.load_locked(db, actor_id)
    objectives = set(journal["objectives"])
    if (
        QUEST not in journal["completed"]
        or not {VICTORY, REPORT} <= objectives
        or GENERATOR_OBJECTIVE in objectives
    ):
        return []
    report = db.execute(
        "SELECT 1 FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s AND payload @> %s",
        (actor_id, REPORT_KEY, Jsonb(REPORT_FACTS)),
    ).fetchone()
    if report is None or not storage.record_event(
        db,
        actor_id,
        ENTITLEMENT_KEY,
        dict(kind="misty_isle_forest_orb_report", reference=ORB, quantity=1),
    ):
        return []
    if any(row["reference"] == ORB for row in quest_inventory.load(db, actor_id)):
        return []
    item = quest_inventory.grant(db, actor_id, ORB, 1)
    return [item["quest_packet"]]
