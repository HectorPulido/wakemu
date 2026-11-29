"""Original owner-scoped portrait work in the current Kelba shop."""

from wakfu_server.achievements import (
    mission_dependencies,
    mission_progress,
    mission_toolkit,
    storage,
)
from wakfu_server.simple_item_actions import _idle

COMMAND = "!supplies portrait"
MAP, APPROACH = 944, (2, 1, 0)
MIRANDA, ACTION = -2251799934950944, 674
QUEST, BRIEFING, DRAWING, REPORT = 5714, 11696, 11697, 11698
STEPS = {
    "inspect": "The outline calls for a raised collar. Fit it with !supplies portrait fit collar.",
    "fit collar": "The collar matches the outline. Ask Miranda to sketch with !supplies portrait sketch.",
    "sketch": "Miranda finished the portrait. Take it to a capital's guard headquarters.",
}
ORDER = tuple(STEPS)


def _at_desk(owner):
    return (
        owner is not None
        and (owner["map_id"], owner["instance_id"]) == (MAP, 0)
        and tuple(owner[axis] for axis in "xyz") == APPROACH
    )


def _ready(character, journal):
    return (
        character["level"] >= 156
        and 5713 in journal["completed"]
        and QUEST in journal["running"]
        and BRIEFING in journal["objectives"]
        and REPORT not in journal["objectives"]
    )


def guidance(store, character, actor_id, action_id):
    """Offer instructions after the player's normal valid Talk with shop Miranda."""
    if (actor_id, action_id, character["map_id"], character["instance_id"]) != (
        MIRANDA,
        ACTION,
        MAP,
        0,
    ):
        return []
    with store.connection() as db:
        journal = storage.load_locked(db, character["id"])
        if DRAWING in journal["objectives"] or not _ready(character, journal):
            return []
    from wakfu_server.ecology_feedback import information

    return [
        information(
            "Miranda: My portrait desk is at (2, 1). Close this dialogue, stand by the desk, "
            "and use !supplies portrait to see the next step."
        )
    ]


def _event_name(operation):
    return f"crimson-portrait:{operation}"


def _facts(operation):
    return dict(
        kind="crimson_portrait_work",
        operation=operation,
        map_id=MAP,
        pose=list(APPROACH),
        actor_id=MIRANDA,
        action_id=ACTION,
        quest_id=QUEST,
    )


def _verify_desk(db):
    if (
        db.execute(
            "SELECT 1 FROM world_dialogue_npcs WHERE actor_id=%s AND reference_id=3581 "
            "AND map_id=%s AND instance_id=0 AND x=3 AND y=1 AND z=0 AND enabled "
            "AND action_ids @> '[674]'::jsonb",
            (MIRANDA, MAP),
        ).fetchone()
        is None
    ):
        raise ValueError("Miranda's portrait desk is unavailable.")


def _finish(db, store, owner, before, now_ms):
    definitions = mission_toolkit.definitions(db, {"bindings": [{"quest_id": QUEST}]})
    planned = mission_progress.advance_objective(
        before,
        definitions[QUEST],
        DRAWING,
        character=owner,
        store=store,
        now_ms=now_ms,
    )
    if planned[2] != [DRAWING]:
        raise ValueError("Miranda could not record the portrait.")
    return mission_dependencies.settle(
        db,
        store,
        owner,
        before,
        planned,
        definitions,
        (),
        now_ms=now_ms,
    )["packets"]


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    words = text.lower().split()
    if words[:2] != COMMAND.split():
        raise ValueError(f"Use {COMMAND} for help at Miranda's desk.")
    operation = " ".join(words[2:])
    hint = "Stand by Miranda's desk at (2, 1) inside her shop."
    if not loaded or blocked or not _at_desk(character):
        raise ValueError(hint)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _at_desk(owner):
            raise ValueError(hint)
        _verify_desk(db)
        owner_id = owner["id"]
        journal = storage.load_locked(db, owner_id)
        if DRAWING in journal["objectives"]:
            return [], [STEPS["sketch"]]
        if not _ready(owner, journal):
            raise ValueError(
                "Ask Miranda about the portrait before working at her desk."
            )
        prior = {}
        for row in db.execute(
            "SELECT event_key,payload FROM character_achievement_events "
            "WHERE character_id=%s AND event_key=ANY(%s)",
            (owner_id, [_event_name(step) for step in ORDER]),
        ).fetchall():
            prior[row["event_key"]] = row["payload"]
        next_step = next(
            (step for step in ORDER if prior.get(_event_name(step)) != _facts(step)),
            None,
        )
        if next_step is None:
            raise ValueError("The portrait work is already recorded.")
        if not operation:
            return [], [f"Continue with {COMMAND} {next_step}."]
        if operation != next_step:
            if operation == "fit cloak" and next_step == "fit collar":
                raise ValueError("A cloak would cover the detail that Miranda needs.")
            raise ValueError(f"Continue with {COMMAND} {next_step}.")
        now = store.now()
        _idle(db, owner_id, now)
        if not storage.record_event(
            db, owner_id, _event_name(operation), _facts(operation)
        ):
            raise ValueError("The portrait work has already been recorded.")
        packets = (
            _finish(db, store, owner, journal, int(now.timestamp() * 1000))
            if operation == "sketch"
            else []
        )
        return packets, [STEPS[operation]]
