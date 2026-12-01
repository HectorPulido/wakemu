"""Original Misty Isle survey acknowledgements and authenticated final victories."""

from wakfu_server import dungeon_difficulty
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.achievements.ogrest_wrath_dungeons import _final, _qualified
from wakfu_server.combat_boss_score_policy import NOX_SCORE, native_score_policy
from wakfu_server.combat_test_commands import winning_team_administrative_victory
from wakfu_server.paid_containers import _leased_owner
from wakfu_server.simple_item_actions import _idle

# (quest, objective, preceding objective, public/owned native visit, original marker)
SURVEY = {
    1423: ((5553, 11470, None, 0, (20, 6, -19)), (5555, 11481, None, 0, (20, 6, -19))),
    1416: ((5553, 11471, 11470, 197, (-12, -14, -8)),),
    1422: ((5553, 11472, 11471, 199, (-7, -3, 0)),),
    1431: ((5553, 11473, 11472, 0, (-5, -12, 0)),),
    1407: ((5553, 11474, 11473, 0, (142, -122, 0)),),
}

# (final interior, defeated original boss, required objective)
FINALS = {
    197: (1416, 5626, 11476),
    198: (1415, 5632, 11477),
    199: (1422, 5638, 11478),
    200: (1419, 5644, 11479),
    201: (1418, 5718, 11480),
    203: (1435, NOX_SCORE.reference, 11482),
}


def _survey_visit(db, character, generation, dungeon):
    instance = character["instance_id"]
    if not dungeon:
        return instance == 0
    if instance <= 0:
        return False
    return (
        db.execute(
            "SELECT 1 FROM dungeon_instances i "
            "JOIN dungeon_instance_members m USING(instance_id,party_id) "
            "JOIN dungeon_transition_outbox o USING(instance_id,character_id) "
            "WHERE i.instance_id=%s AND m.character_id=%s AND m.session_generation=%s "
            "AND i.definition_id=%s AND i.context_route_key=%s AND i.start_map_id=%s "
            "AND i.status='active' AND m.status='active' "
            "AND o.source_map_id=i.entry_map_id AND o.source_instance_id=0 "
            "AND o.destination_instance_id=i.instance_id AND o.destination_map_id=i.start_map_id "
            "AND o.transition_kind='enter'",
            (
                instance,
                character["id"],
                generation,
                dungeon,
                f"native_dungeon_{dungeon}",
                character["map_id"],
            ),
        ).fetchone()
        is not None
    )


def _survey_step(character, journal):
    objectives = set(journal["objectives"])
    cell = tuple(character[k] for k in "xyz")
    return next(
        (
            (objective, dungeon)
            for quest, objective, previous, dungeon, marker in SURVEY.get(
                character["map_id"], ()
            )
            if cell == marker
            and quest in journal["running"]
            and objective not in objectives
            and (previous is None or previous in objectives)
        ),
        None,
    )


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    if (
        text.lower().split() != ["!supplies", "ebony", "survey"]
        or not loaded
        or blocked
    ):
        raise ValueError("Use !supplies ebony survey at the current journal marker.")
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, character)
        owner = store.character(account_id, character["id"], db)
        journal = storage.load_locked(db, owner["id"])
        step = _survey_step(owner, journal)
        if step is None:
            return [], ["No investigation is pending at this location."]
        objective, dungeon = step
        if not _survey_visit(db, owner, generation, dungeon):
            raise ValueError(
                "Enter the native visit before recording this investigation."
            )
        _idle(db, owner["id"], store.now())
        packets = mission_toolkit.settle(
            db,
            store,
            owner,
            f"ebony-survey:{objective}",
            "generic_action_completed",
            objective,
        )
        if not packets:
            raise ValueError("This investigation could not be recorded.")
        return packets, [
            "Investigation recorded. See the quest journal for the next location."
        ]


def _qualified_nox(db, character, fight):
    profile = getattr(fight, "boss_score_profile", None)
    if native_score_policy(profile) != NOX_SCORE:
        return False
    row = db.execute(
        """SELECT t.score,t.snapshot AS terminal,e.snapshot AS profile
        FROM boss_score_terminal_receipts t
        JOIN boss_score_encounters e USING(fight_id)
        JOIN combat_fights f ON f.id=t.fight_id
        JOIN combat_fight_participants p ON p.fight_id=f.id
        JOIN dungeon_room_encounters d ON d.fight_id=f.id AND d.player_team=p.team
        JOIN dungeon_room_runs r ON r.instance_id=d.instance_id
        JOIN dungeon_instances i ON i.instance_id=d.instance_id
        JOIN dungeon_instance_members m ON m.instance_id=i.instance_id
          AND m.party_id=i.party_id AND m.character_id=p.character_id
        WHERE t.fight_id=%s AND p.character_id=%s AND p.account_id=%s AND p.team=%s
          AND i.instance_id=%s AND i.context_route_key='native_dungeon_203'
          AND (i.definition_id,i.template_id,i.start_map_id)=(203,195,1435)
          AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(1430,35050,4716)
          AND f.status='finished' AND f.fight_kind='pve'
          AND d.encounter_scope='main' AND d.status='victory' AND r.status='completed'
          AND d.room_order=jsonb_array_length(r.rooms)
          AND d.result @> '{"victory":true,"completed":true}'::jsonb
          AND d.result->'qualified' IS DISTINCT FROM 'false'::jsonb""",
        (
            fight.id,
            character["id"],
            character["account_id"],
            fight.winner,
            character["instance_id"],
        ),
    ).fetchone()
    if row is None or row["profile"] != profile:
        return False
    terminal, score = row["terminal"], row["score"]
    return (
        profile["player_team"] == fight.winner
        and character["id"] in profile["player_ids"]
        and type(score) is int
        and score >= 5_000_000
        and terminal.get("score") == score
        and terminal.get("eligible") is True
        and terminal.get("survived") is True
        and terminal.get("boss_defeated") is True
        and terminal.get("winning_team") == fight.winner
        and terminal.get("encounter_controller") == NOX_SCORE.name
    )


def settle(db, store, character, fight, event, before):
    dungeon = event["completed_dungeon_id"]
    final = FINALS.get(dungeon)
    if final is None:
        return []
    map_id, boss, objective = final
    quest = 5555 if dungeon == 203 else 5554
    if (
        quest not in before["running"]
        or objective in before["objectives"]
        or (dungeon == 203 and 11481 not in before["objectives"])
        or character["map_id"] != map_id
        or character["instance_id"] <= 0
        or fight.id != event["fight_id"]
        or fight.phase != "finished"
        or type(fight.winner) is not int
        or fight.winner not in (0, 1)
        or event["original_breeds"].count(boss) != 1
        or (
            any(row.get("kind") == "administrative_outcome" for row in fight.events)
            and not winning_team_administrative_victory(fight)
        )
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
    if dungeon == 203:
        qualified = _qualified_nox(db, character, fight)
    else:
        row = _final(db, character, fight.id, dungeon)
        qualified = row is not None and _qualified(
            row, dungeon_difficulty.definition(db, dungeon), actor.effective_level, 3
        )
    if not qualified:
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        f"ebony-final:{fight.id}",
        "generic_action_completed",
        objective,
    )
