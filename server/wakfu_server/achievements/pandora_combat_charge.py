"""Count genuine native monster deaths for Pandora's Wakfu Harvester."""

import logging

from . import enurado_combat_charge, mission_toolkit

QUEST = 1957
OBJECTIVE = 3972
LEVELS = range(130, 151)


def settle(db, store, character, fight, original_monsters, before):
    """Submit the quantity after the PvE adapter verifies the winner and roster."""
    if QUEST not in before["running"] or OBJECTIVE in before["objectives"]:
        return []
    kills = enurado_combat_charge.qualifying_kills(
        fight, original_monsters, levels=LEVELS
    )
    if not kills:
        return []
    try:
        with db.transaction():
            return mission_toolkit.settle(
                db,
                store,
                character,
                token=f"fight:{fight.id}",
                kind=enurado_combat_charge.EVENT_KIND,
                reference=QUEST,
                quantity=len(kills),
            )
    except Exception:
        logging.getLogger(__name__).exception(
            "Pandora combat charge failed for character %s fight %s",
            character["id"],
            fight.id,
        )
        return []
