"""Connect the completed owner rescue to the installed Srambad reunion."""

from psycopg.types.json import Jsonb

from . import mission_toolkit, srambad_eminence_encounter, storage
from .quest_source_receipts import SCHEMA, VICTORY_KINDS

PROFILE = "eliocalypse-chapter-two-srambad-reunion"
MAP = 843
SITE = (0, -4, 48)
HQ_EXIT = (848, 0, 22403, 1710)
ORIGINAL_TARGET = (MAP, 0, 177, 28, -53)
ACTOR_CELLS = ((-1, -3, 48), (2, -4, 48))
QUEST, OBJECTIVE = 4706, 9823
SCENARIO, OPEN, END = 2408, 20760, 20761


def at_site(owner):
    return (owner["map_id"], owner["instance_id"], *(owner[key] for key in "xyz")) == (
        MAP,
        0,
        *SITE,
    )


def qualified(db, owner, state):
    """Require the same companion lineage, branch win and current publication."""
    completed = set(state["completed"])
    if QUEST not in state["running"] or OBJECTIVE in state["objectives"]:
        return False
    if {2430, 4704} <= completed:
        branch = 4704
    elif 2430 not in completed and {2429, 4705} <= completed:
        branch = 4705
    else:
        return False
    source_id, _, rescue_goal = srambad_eminence_encounter.BRANCHES[branch]
    if rescue_goal not in state["objectives"]:
        return False
    victory = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s "
        "AND event_key=%s AND payload @> %s AND payload->'group_key'->0='848'::jsonb "
        "AND payload->'group_key'->1='0'::jsonb",
        (
            owner["id"],
            f"quest-source-victory:{srambad_eminence_encounter.OFFER}-{branch}",
            Jsonb(
                {
                    "schema": SCHEMA,
                    "owner": owner["id"],
                    "source_dialogue": {"id": source_id},
                }
            ),
        ),
    ).fetchone()
    if victory is None:
        return False
    # Both settlement paths complete the rescue. Preserve the recorded kind.
    evidence = victory["payload"]
    actors = evidence.get("original_actor_ids")
    if (
        evidence.get("kind") not in VICTORY_KINDS
        or type(evidence.get("fight_id")) is not int
        or evidence["fight_id"] <= 0
        or not isinstance(actors, list)
        or len(actors) != 1
        or type(actors[0]) is not int
        or not actors[0]
    ):
        return False
    event = dict(kind="scenario_completed", reference=END, quantity=1)
    reunion = {**owner, "map_id": MAP, "instance_id": 0}
    return any(
        profile["id"] == PROFILE
        for profile, _ in mission_toolkit._event_profiles(db, event, reunion, ())
    )


def hq_continuation(db, store, account, generation, owner, route):
    """Use the authenticated HQ exit to reach the reunion's installed floor."""
    from wakfu_server import resonance_scenes

    destination = route["destination"]
    if (
        owner["map_id"],
        owner["instance_id"],
        route.get("interactive_element_id"),
        route.get("destination_id"),
    ) != HQ_EXIT or tuple(
        destination[key] for key in ("map_id", "instance_id", "x", "y", "z")
    ) != ORIGINAL_TARGET:
        return route
    store.lock_character(db, account, generation, owner["id"], selected=True)
    actual = store.character(account, owner["id"], db)
    if not resonance_scenes.current_location(actual, owner):
        raise ValueError("Srambad reunion requires its authenticated headquarters exit")
    if not qualified(db, actual, storage.load_locked(db, owner["id"])):
        return route
    return dict(
        route, destination={**destination, **dict(zip("xyz", SITE, strict=True))}
    )
