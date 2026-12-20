"""Public event transport criteria with reviewed year-round date windows."""

from psycopg.types.json import Jsonb

from wakfu_server.achievements import native_transport_objectives, storage

from . import seasonal_access, transport_criteria

_REUSABLE_PAID_ADMISSIONS = frozenset(
    {(458, 18986, 1194, 553, 16834, 1)}  # The one-time Bilbyza show pass.
)
REUSABLE_ADMISSION_MAPS = frozenset(route[0] for route in _REUSABLE_PAID_ADMISSIONS)
_STORY_PAID_ADMISSIONS = {
    (507, 18284, 1142, 535, 16105, 1): (1025, (0, 0, 0), 1236, 2209, (1237, 1244)),
    (1384, 19414, 1259, 601, 17435, 1): (1138, (0, 0, 9), 1419, 2609, ()),
    (792, 21917, 1594, 815, 18193, 1): (1448, (-11, -43, 0), 1749, 3848, (1846,)),
    (1390, 19891, 1370, 591, 17538, 1): (1249, (-6, 1, 0), 5168, 10646, (5169,)),
}


def paid_passes(db, account_id, map_id):
    """Expose an exact paid admission to the client-side ticket check only."""
    if map_id not in REUSABLE_ADMISSION_MAPS:
        return {}
    rows = db.execute(
        "SELECT source_id,destination_id,destination_map_id,item_reference "
        "FROM paid_public_transport_admissions WHERE account_id=%s AND source_map_id=%s",
        (account_id, map_id),
    )
    receipts = {
        (
            map_id,
            row["source_id"],
            row["destination_id"],
            row["destination_map_id"],
            row["item_reference"],
        )
        for row in rows
    }
    return {
        route[4]: route[5]
        for route in _REUSABLE_PAID_ADMISSIONS
        if route[:-1] in receipts
    }


def evaluate(
    expression,
    character,
    destination_map_id,
    *,
    now_ms,
    achievement_complete=None,
    achievement_active=None,
    achievement_running=None,
    objective_complete=None,
):
    expression = seasonal_access.open_event_calendar(
        expression, destination_map_id=destination_map_id
    )
    return transport_criteria.evaluate(
        expression,
        character,
        now_ms=now_ms,
        achievement_complete=achievement_complete,
        achievement_active=achievement_active,
        achievement_running=achievement_running,
        objective_complete=objective_complete,
    )


def evaluator(store, character):
    """Preserve seasonal calendar policy and the requesting owner's ledger."""
    owned = transport_criteria.evaluator(store, character)

    def allowed(expression, actor, destination_map_id):
        expression = seasonal_access.open_event_calendar(
            expression, destination_map_id=destination_map_id
        )
        return owned(expression, actor)

    return allowed


def transition(store, account_id, generation, character, route):
    """Return the committed character for callers outside world dispatch."""
    saved, _ = transition_with_objectives(
        store, account_id, generation, character, route
    )
    return saved


def transition_with_objectives(store, account_id, generation, character, route):
    """Settle payment, movement and native objectives in one transaction."""
    from .dungeon_entry_payment import consume

    price = route["item_payment"]
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        current = store.character(account_id, character["id"], db)
        authority = None

        def owned_query(name, identity):
            nonlocal authority
            if authority is None:
                from .dungeon_achievement_authority import queries_from_snapshot

                row = db.execute(
                    "SELECT snapshot FROM character_achievement_authority "
                    "WHERE character_id=%s FOR SHARE",
                    (current["id"],),
                ).fetchone()
                authority = queries_from_snapshot(
                    None if row is None else row["snapshot"]
                )
            return authority[name](identity)

        if (
            evaluate(
                route["criterion"],
                current,
                route["destination"]["map_id"],
                now_ms=int(store.clock() * 1000),
                achievement_complete=lambda identity: owned_query(
                    "IsAchievementComplete", identity
                ),
                achievement_active=lambda identity: owned_query(
                    "IsAchievementActive", identity
                ),
                achievement_running=lambda identity: owned_query(
                    "IsAchievementRunning", identity
                ),
                objective_complete=lambda identity: owned_query(
                    "IsAchievementObjectiveComplete", identity
                ),
            )
            is not True
        ):
            raise ValueError("Native teleporter access criterion is not met")
        admission = (
            route.get("source_map"),
            route.get("interactive_element_id"),
            route.get("destination_id"),
            route["destination"]["map_id"],
            price["reference"],
            price["quantity"],
        )
        should_debit = True
        paid_story_receipt = None
        if admission in _REUSABLE_PAID_ADMISSIONS:
            # The account lock serializes admission with the account-item debit.
            should_debit = (
                db.execute(
                    "INSERT INTO paid_public_transport_admissions "
                    "(account_id,source_map_id,source_id,destination_id,destination_map_id,item_reference) "
                    "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING 1",
                    (account_id, *admission[:-1]),
                ).fetchone()
                is not None
            )
        elif admission in _STORY_PAID_ADMISSIONS:
            definition, point, quest, objective, followups = _STORY_PAID_ADMISSIONS[
                admission
            ]
            source_map, _, destination_id, destination_map, _, _ = admission
            destination = route["destination"]
            if (
                route.get("native_definition_id") == definition
                and current["map_id"] == source_map
                and current.get("instance_id", 0) == destination.get("instance_id") == 0
                and tuple(destination.get(axis) for axis in "xyz") == point
                and owned_query("IsAchievementComplete", quest)
                and owned_query("IsAchievementObjectiveComplete", objective)
                and (
                    not followups
                    or any(
                        owned_query("IsAchievementRunning", stage)
                        for stage in followups
                    )
                )
            ):
                paid_story_receipt = f"paid-public-story:{definition}:{destination_id}"
                should_debit = (
                    db.execute(
                        "SELECT 1 FROM character_achievement_events WHERE character_id=%s "
                        "AND ((starts_with(event_key, %s) AND payload @> %s) "
                        "OR (event_key=%s AND payload @> %s)) LIMIT 1",
                        (
                            current["id"],
                            f"mission-toolkit:transport_entered:{destination_id}:",
                            Jsonb(
                                {
                                    "kind": "transport_entered",
                                    "map_id": destination_map,
                                    "reference": destination_id,
                                }
                            ),
                            paid_story_receipt,
                            Jsonb({"source": list(admission)}),
                        ),
                    ).fetchone()
                    is None
                )
        if should_debit:
            consume(db, (character["id"],), price["reference"], price["quantity"])
        saved = store.transition_map_in_transaction(
            db, account_id, generation, character["id"], character, route["destination"]
        )
        if should_debit and paid_story_receipt is not None:
            storage.record_event(
                db, current["id"], paid_story_receipt, {"source": list(admission)}
            )
        packets = native_transport_objectives.on_transition(
            db, store, current, saved, route
        )
        if packets:
            saved = store.character(account_id, saved["id"], db)
        return saved, packets
