"""Local 5337 briefing, attendance, and return around the installed Nox arena."""

from wakfu_server import mission_transport
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.achievements.quest_source_receipts import VICTORY_KINDS
from wakfu_server.paid_containers import _leased_owner
from wakfu_server.simple_item_actions import _idle

QUEST = 5337
BRIEFED, AUDIENCE, VICTORY, REGROUPED = 11465, 11466, 11467, 11468
HQ = (1423, 22, 8, -19)
THEATER = (1448, 157, -153, 0)
CUBE = (1448, 176, 172, 0)
LANDING = dict(begin=(1448, 161, -153, 0, 5), arena=(1448, 176, 178, 0, 7))
RETURN = "misty-isle-assault:arena-return"
VICTORY_RECEIPT = "quest-source-victory:misty-isle-5337-nox"


def at_site(character, site):
    return (
        character is not None
        and character.get("instance_id") == 0
        and tuple(character[key] for key in ("map_id", "x", "y", "z")) == site
    )


def _fact(db, owner, token):
    return db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner, token),
    ).fetchone()


def has_victory(db, character):
    row = _fact(db, character["id"], VICTORY_RECEIPT)
    if row is None:
        return False
    fact = row["payload"]
    key = fact.get("group_key", ())
    return (
        fact.get("kind") in VICTORY_KINDS
        and fact.get("owner") == character["id"]
        and tuple(key[:2]) == (1448, 0)
        and fact.get("source_object") == 35256
        and type(fact.get("fight_id")) is int
        and fact["fight_id"] > 0
        and len(fact.get("original_actor_ids", ())) == 1
    )


def record_arena_return(db, character):
    """Called only after native return35258/4699 passed committed-source validation."""
    if has_victory(db, character):
        storage.record_event(
            db,
            character["id"],
            RETURN,
            {
                "source_map": 1448,
                "source": 35258,
                "destination": 4699,
                "destination_map": 1423,
            },
        )


def _settle(db, store, owner, objective):
    packets = mission_toolkit.settle(
        db,
        store,
        owner,
        f"misty-isle-assault:{objective}",
        "generic_action_completed",
        objective,
    )
    state = storage.load_locked(db, owner["id"])
    if objective not in state["objectives"] or (
        objective == REGROUPED and QUEST not in state["completed"]
    ):
        raise ValueError("The assault action could not be recorded.")
    return packets


def perform(store, account_id, generation, location, action):
    site = HQ if action in ("begin", "regroup") else THEATER
    if action not in ("begin", "meet", "regroup") or not at_site(location, site):
        raise ValueError("Use that action at the appropriate command post or theater.")
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        owner = store.character(account_id, location["id"], db)
        if not at_site(owner, site):
            raise ValueError("Your position changed before the assault action.")
        journal = storage.load_locked(db, owner["id"])
        if QUEST in journal["completed"]:
            return [], None, "The assault has already been recorded."
        if QUEST not in journal["running"] or 5336 not in journal["completed"]:
            raise ValueError("Finish the countermeasure operation before leaving.")
        objectives = set(journal["objectives"])
        won = has_victory(db, owner)
        _idle(db, owner["id"], store.now())
        if action == "regroup":
            if (
                VICTORY not in objectives
                or not won
                or _fact(db, owner["id"], RETURN) is None
            ):
                raise ValueError(
                    "Defeat the clockmaker and use the arena's return passage first."
                )
            return (
                _settle(db, store, owner, REGROUPED),
                None,
                "The expedition has regrouped.",
            )

        if action == "meet" and BRIEFED not in objectives:
            raise ValueError("Complete the headquarters briefing first.")
        objective = BRIEFED if action == "begin" else AUDIENCE
        packets = (
            [] if objective in objectives else _settle(db, store, owner, objective)
        )
        # A loss or retreat can return by a native exit. Re-enter the reached area.
        endpoint = (
            "begin" if action == "begin" and AUDIENCE not in objectives else "arena"
        )
        if won and (
            action != "begin"
            or VICTORY not in objectives
            or _fact(db, owner["id"], RETURN) is not None
        ):
            raise ValueError(
                "The assault has already been won. Regroup at headquarters."
            )
        map_id, x, y, z, direction = LANDING[endpoint]
        destination = dict(map_id=map_id, instance_id=0, x=x, y=y, z=z)
        saved, travel_packets = mission_transport.public_transition_locked(
            db, store, account_id, generation, owner, destination
        )
        notice = (
            "Approach the theater platform at (157,-153) and use !assault meet."
            if endpoint == "begin"
            else (
                "Take the arena return passage at (178,192)."
                if won
                else "Approach the cube at (176,172) and use !assault challenge."
            )
        )
        return packets + travel_packets, (saved, direction), notice
