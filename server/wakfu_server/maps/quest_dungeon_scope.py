"""Project a signed quest NPC placement into an eligible owned dungeon."""


def validate(item, parse_criterion):
    scope = item["dungeon_scope"]
    if (
        not isinstance(scope, dict)
        or set(scope) - {"requires_completed_run"}
        != {"definition_id", "template_id", "criterion", "evidence"}
        or "requires_completed_run" in scope
        and scope["requires_completed_run"] is not True
        or any(
            type(scope[key]) is not int or scope[key] <= 0
            for key in ("definition_id", "template_id")
        )
        or any(
            not isinstance(scope[key], str) or not scope[key].strip()
            for key in ("criterion", "evidence")
        )
        or item["row"]["instance_id"] != 0
        or item["activation_policy"] != "already_running"
        or any(
            field in item
            for field in (
                "personal_offer",
                "existing_native_actor",
                "existing_dialogue_actor",
            )
        )
    ):
        raise ValueError("Invalid owned dungeon quest conversation scope")
    parse_criterion(scope["criterion"])


def qualified_instance(db, store, character, item, *, lock=False):
    """Return the live instance for the selected, eligible member."""
    if store is None or character is None:
        return None
    scope = item["dungeon_scope"]
    instance = character["instance_id"]
    map_id = item["row"]["map_id"]
    if instance <= 0 or character["map_id"] != map_id:
        return None
    completed_run_guard = (
        " AND EXISTS (SELECT 1 FROM dungeon_room_runs r "
        "JOIN dungeon_room_encounters e ON e.instance_id=r.instance_id "
        "AND e.room_order=r.current_room "
        "JOIN combat_fights f ON f.id=e.fight_id AND f.status='finished' "
        "JOIN combat_fight_participants p ON p.fight_id=f.id "
        "AND p.character_id=c.id AND p.account_id=c.account_id "
        "AND p.team=e.player_team "
        "WHERE r.instance_id=i.instance_id AND r.party_id=i.party_id "
        "AND r.status='completed' AND e.encounter_scope='main' "
        "AND e.status='victory' "
        """AND e.result @> '{"completed":true,"victory":true}'::jsonb)"""
        if scope.get("requires_completed_run")
        else ""
    )
    active = db.execute(
        "SELECT 1 FROM dungeon_instances i "
        "JOIN dungeon_instance_members m USING (instance_id,party_id) "
        "JOIN characters c ON c.id=m.character_id "
        "JOIN sessions s ON s.account_id=c.account_id AND s.character_id=c.id "
        "AND s.generation=m.session_generation "
        "WHERE i.instance_id=%s AND i.definition_id=%s AND i.template_id=%s "
        "AND i.status='active' AND m.status='active' AND c.id=%s "
        "AND c.account_id=%s AND c.deleted_at IS NULL AND c.map_id=%s "
        "AND c.instance_id=i.instance_id AND s.expires_at>%s"
        + completed_run_guard
        + (" FOR SHARE OF i,m NOWAIT" if lock else ""),
        (
            instance,
            scope["definition_id"],
            scope["template_id"],
            character["id"],
            character["account_id"],
            map_id,
            store.now(),
        ),
    ).fetchone()
    if active is None:
        return None
    from wakfu_server.quest_npc import personal_offer_visible

    return instance if personal_offer_visible(db, store, character, scope) else None


def placements(rows, published, db, store, character, instance_id):
    """Keep template placements off public maps and out of other runs."""
    scoped = (
        {
            item["row"]["actor_id"]: item
            for item in published[0]["placements"]
            if "dungeon_scope" in item
        }
        if published is not None
        else {}
    )
    for row in rows:
        item = scoped.get(row["actor_id"])
        if item is None:
            if row["instance_id"] == instance_id:
                yield row
        elif (
            instance_id > 0
            and row["instance_id"] == 0
            and qualified_instance(db, store, character, item) == instance_id
        ):
            from wakfu_server.quest_npc import qualified_placement

            if qualified_placement(row, published=published):
                yield dict(row, instance_id=instance_id)
