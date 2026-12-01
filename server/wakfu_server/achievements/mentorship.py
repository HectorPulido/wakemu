"""Authenticated, consent-based newcomer mentoring milestones.

Pairing uses the existing accepted player party. Newcomer state is account
scoped and survives the exact level-52 crossing long enough to settle the
native self objective. Mentor rewards are queued in the learner transaction
and delivered only to the mentor's own selected character.
"""

import shlex

from . import mission_toolkit

NEWCOMER_LEVEL = 52
MILESTONES = (30, 52)
PROFILE = "mentorship"


class _PendingMilestone(Exception):
    pass


def _require_published(db):
    if not _published(db):
        raise ValueError("Mentorship is not published on this World yet")


def _published(db):
    return (
        db.execute(
            "SELECT 1 FROM mission_toolkit_active WHERE profile_id=%s",
            (PROFILE,),
        ).fetchone()
        is not None
    )


def _owned_selected(store, db, account_id, generation, character_id):
    store.lock_character(db, account_id, generation, character_id)
    current = store.character(account_id, character_id, db)
    if current is None or current.get("id") != character_id:
        raise ValueError("Selected character ownership changed")
    return current


def _selected_live(db, character_id, account_id):
    return (
        db.execute(
            "SELECT 1 FROM sessions WHERE character_id=%s AND account_id=%s "
            "AND expires_at>CURRENT_TIMESTAMP",
            (character_id, account_id),
        ).fetchone()
        is not None
    )


def _party_ids(db, character_id):
    row = db.execute(
        "SELECT party_id FROM player_party_members WHERE character_id=%s",
        (character_id,),
    ).fetchone()
    return None if row is None else row["party_id"]


def _require_same_live_party(db, actor, target):
    if actor["account_id"] == target["account_id"]:
        raise ValueError("Mentor and newcomer must use separate accounts")
    if not _selected_live(db, actor["id"], actor["account_id"]) or not _selected_live(
        db, target["id"], target["account_id"]
    ):
        raise ValueError("Both selected characters must be online")
    actor_party = _party_ids(db, actor["id"])
    if actor_party is None or actor_party != _party_ids(db, target["id"]):
        raise ValueError("Mentor and newcomer must share an accepted player party")


def _has_level_52_history(db, account_id):
    return (
        db.execute(
            "SELECT 1 FROM characters WHERE account_id=%s AND level >= %s LIMIT 1",
            (account_id, NEWCOMER_LEVEL),
        ).fetchone()
        is not None
    )


def _qualify_newcomer(db, character, previous_level=None):
    account_id, character_id, level = (
        character.get("account_id"),
        character.get("id"),
        character.get("level"),
    )
    if any(
        type(value) is not int or value <= 0
        for value in (account_id, character_id, level)
    ):
        raise ValueError("Missing persisted newcomer identity or real level")
    if previous_level is not None and (
        type(previous_level) is not int or previous_level <= 0
    ):
        raise ValueError("Missing prior real newcomer level")
    account = db.execute(
        "SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,)
    ).fetchone()
    if account is None:
        raise ValueError("Missing newcomer account")
    existing = db.execute(
        "SELECT character_id,status FROM mentorship_newcomers WHERE account_id=%s FOR UPDATE",
        (account_id,),
    ).fetchone()
    if existing is not None:
        return existing["character_id"] == character_id
    legitimate_level = level < NEWCOMER_LEVEL or (
        previous_level is not None and previous_level < NEWCOMER_LEVEL <= level
    )
    if not legitimate_level:
        return False
    if db.execute(
        "SELECT 1 FROM characters WHERE account_id=%s AND id<>%s AND level >= %s LIMIT 1",
        (account_id, character_id, NEWCOMER_LEVEL),
    ).fetchone():
        return False
    row = db.execute(
        "INSERT INTO mentorship_newcomers(account_id,character_id,status) "
        "VALUES(%s,%s,'active') ON CONFLICT(account_id) DO NOTHING "
        "RETURNING character_id",
        (account_id, character_id),
    ).fetchone()
    if row is not None:
        return True
    existing = db.execute(
        "SELECT character_id FROM mentorship_newcomers WHERE account_id=%s",
        (account_id,),
    ).fetchone()
    return existing is not None and existing["character_id"] == character_id


def _newcomer_context(character, active):
    return dict(character, _native_is_new_player=bool(active))


def _settle_milestone(db, store, character, milestone, *, token):
    return mission_toolkit.settle(
        db,
        store,
        character,
        token,
        "mentor_newcomer_milestone",
        milestone,
        only_profile=PROFILE,
    )


def level_changed(db, store, character, previous_level):
    """Record only genuine persisted real-level crossings from lifecycle hooks."""
    if (
        db.execute(
            "SELECT 1 FROM mission_toolkit_active WHERE profile_id=%s", (PROFILE,)
        ).fetchone()
        is None
    ):
        return []
    if not _qualify_newcomer(db, character, previous_level):
        return []
    packets = []
    crossing = [
        milestone
        for milestone in MILESTONES
        if previous_level < milestone <= character["level"]
    ]
    for milestone in crossing:
        link = db.execute(
            "SELECT mentor_account_id,mentor_character_id,accepted_level "
            "FROM mentorship_links WHERE learner_account_id=%s "
            "AND learner_character_id=%s AND status='active' FOR UPDATE",
            (character["account_id"], character["id"]),
        ).fetchone()
        continuing_party = (
            link is not None
            and link["accepted_level"] < milestone
            and db.execute(
                "SELECT 1 FROM player_party_members learner "
                "JOIN player_party_members mentor USING(party_id) "
                "WHERE learner.character_id=%s AND mentor.character_id=%s",
                (character["id"], link["mentor_character_id"]),
            ).fetchone()
            is not None
        )
        if continuing_party:
            db.execute(
                "INSERT INTO mentorship_milestone_outbox "
                "(learner_account_id,milestone_level,mentor_account_id,mentor_character_id) "
                "VALUES(%s,%s,%s,%s) ON CONFLICT(learner_account_id,milestone_level) DO NOTHING",
                (
                    character["account_id"],
                    milestone,
                    link["mentor_account_id"],
                    link["mentor_character_id"],
                ),
            )
        packets.extend(
            _settle_milestone(
                db,
                store,
                _newcomer_context(character, True),
                milestone,
                token=f"mentorship-newcomer:{character['account_id']}:{milestone}",
            )
        )
    if character["level"] >= NEWCOMER_LEVEL:
        progress = db.execute(
            "SELECT state FROM character_achievement_progress WHERE character_id=%s",
            (character["id"],),
        ).fetchone()
        if progress is not None and 2966 in progress["state"].get("completed", ()):
            db.execute(
                "UPDATE mentorship_newcomers SET status='graduated',graduated_at=CURRENT_TIMESTAMP "
                "WHERE account_id=%s AND character_id=%s AND status='active'",
                (character["account_id"], character["id"]),
            )
    return packets


def ready(db, store, character):
    """Mark a first under-52 account character and admit its native level-30 quest."""
    if (
        db.execute(
            "SELECT 1 FROM mission_toolkit_active WHERE profile_id=%s", (PROFILE,)
        ).fetchone()
        is None
    ):
        return []
    if not _qualify_newcomer(db, character):
        return []
    row = db.execute(
        "SELECT status FROM mentorship_newcomers WHERE account_id=%s AND character_id=%s",
        (character["account_id"], character["id"]),
    ).fetchone()
    active = row is not None and row["status"] == "active"
    if active and character["level"] >= 30:
        packets = _settle_milestone(
            db,
            store,
            _newcomer_context(character, True),
            30,
            token=f"mentorship-newcomer-ready:{character['account_id']}:30",
        )
        # A character selected after reaching52 still gets to reconcile the
        # stored crossing; normal lifecycle already recorded the active marker.
        if character["level"] >= NEWCOMER_LEVEL:
            progress = db.execute(
                "SELECT state FROM character_achievement_progress WHERE character_id=%s",
                (character["id"],),
            ).fetchone()
            if progress is not None and 2966 in progress["state"].get("completed", ()):
                db.execute(
                    "UPDATE mentorship_newcomers SET status='graduated',graduated_at=CURRENT_TIMESTAMP "
                    "WHERE account_id=%s AND character_id=%s AND status='active'",
                    (character["account_id"], character["id"]),
                )
        return packets
    return []


def drain_pending(db, store, mentor):
    """Deliver durable mentor receipts to this mentor's own character only."""
    if not _published(db):
        return []
    if not _has_level_52_history(db, mentor["account_id"]):
        raise ValueError("A mentor must have reached real level 52")
    rows = db.execute(
        "SELECT learner_account_id,milestone_level FROM mentorship_milestone_outbox "
        "WHERE mentor_account_id=%s AND mentor_character_id=%s AND delivered_at IS NULL "
        "ORDER BY recorded_at,milestone_level FOR UPDATE SKIP LOCKED",
        (mentor["account_id"], mentor["id"]),
    ).fetchall()
    packets = []
    context = _newcomer_context(mentor, False)
    for row in rows:
        quest_id = 2964 if row["milestone_level"] == 30 else 2965
        try:
            with db.transaction():
                settled_packets = _settle_milestone(
                    db,
                    store,
                    context,
                    row["milestone_level"],
                    token=(
                        f"mentorship-mentor:{row['learner_account_id']}"
                        f":{row['milestone_level']}"
                    ),
                )
                state = db.execute(
                    "SELECT state FROM character_achievement_progress WHERE character_id=%s",
                    (mentor["id"],),
                ).fetchone()
                if state is None or quest_id not in state["state"].get("completed", ()):
                    raise _PendingMilestone("Mentor milestone is not complete yet")
        except _PendingMilestone:
            continue
        packets.extend(settled_packets)
        db.execute(
            "UPDATE mentorship_milestone_outbox SET delivered_at=CURRENT_TIMESTAMP "
            "WHERE learner_account_id=%s AND milestone_level=%s AND delivered_at IS NULL",
            (row["learner_account_id"], row["milestone_level"]),
        )
    return packets


def _lookup_target(db, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Character name is required")
    row = db.execute(
        "SELECT c.id,c.account_id,c.name,c.level FROM characters c "
        "WHERE c.name_key=%s",
        (name.strip().casefold(),),
    ).fetchone()
    if row is None:
        raise ValueError("No character has that name")
    return dict(row)


def _offer(store, account_id, generation, character_id, target_name):
    with store.connection() as db:
        _require_published(db)
        actor = _owned_selected(store, db, account_id, generation, character_id)
        target = _lookup_target(db, target_name)
        _require_same_live_party(db, actor, target)
        if not _has_level_52_history(db, actor["account_id"]):
            raise ValueError("A mentor must have reached real level 52")
        if target["level"] >= NEWCOMER_LEVEL or _has_level_52_history(
            db, target["account_id"]
        ):
            raise ValueError("The selected account is not an eligible newcomer")
        if not _qualify_newcomer(db, target):
            raise ValueError("This account already has a newcomer or level-52 history")
        existing = db.execute(
            "SELECT mentor_account_id,mentor_character_id,status "
            "FROM mentorship_links WHERE learner_account_id=%s FOR UPDATE",
            (target["account_id"],),
        ).fetchone()
        if existing is not None and existing["status"] in ("pending", "active"):
            if (
                existing["mentor_account_id"] != account_id
                or existing["mentor_character_id"] != character_id
            ):
                raise ValueError("This newcomer already has an active mentor offer")
            return (
                f"Mentor link is already {existing['status']} with {target['name']}."
                if existing["status"] == "active"
                else f"Mentor offer is already waiting for {target['name']}."
            )
        db.execute(
            "INSERT INTO mentorship_links "
            "(learner_account_id,learner_character_id,mentor_account_id,mentor_character_id,status,offered_level) "
            "VALUES(%s,%s,%s,%s,'pending',%s) "
            "ON CONFLICT(learner_account_id) DO UPDATE SET "
            "learner_character_id=EXCLUDED.learner_character_id,"
            "mentor_account_id=EXCLUDED.mentor_account_id,"
            "mentor_character_id=EXCLUDED.mentor_character_id,status='pending',"
            "offered_level=EXCLUDED.offered_level,accepted_level=NULL,accepted_at=NULL,"
            "offered_at=CURRENT_TIMESTAMP",
            (
                target["account_id"],
                target["id"],
                account_id,
                character_id,
                target["level"],
            ),
        )
    return (
        f"Mentor offer sent to {target['name']}. They can accept with "
        f"!mentor accept {shlex.quote(actor['name'])}."
    )


def _accept(store, account_id, generation, character_id, mentor_name):
    with store.connection() as db:
        _require_published(db)
        learner = _owned_selected(store, db, account_id, generation, character_id)
        mentor = _lookup_target(db, mentor_name)
        _require_same_live_party(db, learner, mentor)
        if learner["level"] >= NEWCOMER_LEVEL or _has_level_52_history(db, account_id):
            raise ValueError("The selected account is not an eligible newcomer")
        if not _qualify_newcomer(db, learner):
            raise ValueError("This account already has a newcomer or level-52 history")
        if not _has_level_52_history(db, mentor["account_id"]):
            raise ValueError("A mentor must have reached real level 52")
        offer = db.execute(
            "SELECT * FROM mentorship_links WHERE learner_account_id=%s FOR UPDATE",
            (account_id,),
        ).fetchone()
        if (
            offer is None
            or offer["status"] != "pending"
            or offer["mentor_account_id"] != mentor["account_id"]
            or offer["mentor_character_id"] != mentor["id"]
            or offer["learner_character_id"] != character_id
        ):
            raise ValueError("No matching mentor offer is waiting")
        db.execute(
            "UPDATE mentorship_links SET status='active',accepted_level=%s,"
            "accepted_at=CURRENT_TIMESTAMP WHERE learner_account_id=%s",
            (learner["level"], account_id),
        )
    return f"Mentor link accepted with {mentor['name']}. Milestones count from this level onward."


def _status_or_leave(
    store, account_id, generation, character_id, leave=False, target_name=None
):
    with store.connection() as db:
        _require_published(db)
        actor = _owned_selected(store, db, account_id, generation, character_id)
        rows = db.execute(
            "SELECT learner_account_id,learner_character_id,mentor_account_id,"
            "mentor_character_id,status,accepted_level FROM mentorship_links "
            "WHERE (learner_account_id=%s AND learner_character_id=%s) "
            "OR (mentor_account_id=%s AND mentor_character_id=%s) FOR UPDATE",
            (account_id, character_id, account_id, character_id),
        ).fetchall()
        row = None
        if target_name is not None:
            target = _lookup_target(db, target_name)
            row = next(
                (
                    candidate
                    for candidate in rows
                    if (
                        candidate["learner_account_id"] == account_id
                        and candidate["mentor_character_id"] == target["id"]
                    )
                    or (
                        candidate["mentor_account_id"] == account_id
                        and candidate["learner_character_id"] == target["id"]
                    )
                ),
                None,
            )
            if row is None:
                raise ValueError("No mentorship link matches that character")
        elif len(rows) == 1:
            row = rows[0]
        elif len(rows) > 1 and leave:
            raise ValueError("Usage: !mentor leave <linked character name>")
        packets = (
            drain_pending(db, store, actor)
            if not leave and _has_level_52_history(db, account_id)
            else []
        )
        if row is None and rows and not leave:
            links = ", ".join(
                f"{item['status']} with character "
                f"{item['learner_character_id'] if item['mentor_account_id'] == account_id else item['mentor_character_id']}"
                for item in rows
            )
            message = "Mentorship links: " + links
        elif row is None:
            message = "No mentor link is active."
        elif leave:
            db.execute(
                "UPDATE mentorship_links SET status='revoked' "
                "WHERE learner_account_id=%s AND status IN ('pending','active')",
                (row["learner_account_id"],),
            )
            message = "Mentor link revoked. Earned milestones remain recorded."
        else:
            role = "newcomer" if row["learner_account_id"] == account_id else "mentor"
            message = (
                f"Mentorship status: {row['status']} ({role}); "
                f"newcomer accepted at level {row['accepted_level']}."
            )
    return message, packets


def handle(store, account_id, generation, character_id, text):
    """Execute a normal-player local chat command; return message and packets."""
    try:
        fields = shlex.split(text)
    except ValueError as error:
        raise ValueError(
            "Usage: !mentor offer|accept <character name>|status|leave"
        ) from error
    if not fields or fields[0].lower() != "!mentor":
        raise ValueError("Usage: !mentor offer|accept <character name>|status|leave")
    if len(fields) == 2 and fields[1].lower() == "status":
        message, packets = _status_or_leave(store, account_id, generation, character_id)
        return message, packets
    if len(fields) >= 3 and fields[1].lower() == "leave":
        message, packets = _status_or_leave(
            store,
            account_id,
            generation,
            character_id,
            leave=True,
            target_name=" ".join(fields[2:]),
        )
        return message, packets
    if len(fields) == 3 and fields[1].lower() in ("offer", "accept"):
        message = (
            _offer(store, account_id, generation, character_id, fields[2])
            if fields[1].lower() == "offer"
            else _accept(store, account_id, generation, character_id, fields[2])
        )
        return message, []
    raise ValueError(
        "Usage: !mentor offer|accept <character name> | !mentor status | !mentor leave <linked character name>"
    )
