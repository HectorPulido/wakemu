"""Private original Brakmar defense receipt and ordinary Mecha encounter."""

from wakfu_server import resonance_scenes as scenes
from . import source_quest_encounters as source
from . import storage

BINDING = "resonance-brakmar-mecha-defense"
MAP = 1137
SOURCE = 31324
SITE = (-77, -49, -40)
ROSTER = [dict(reference=ref, count=1) for ref in (2350, 2351, 2352, 2353)]
CRITERION = "IsAchievementRunning(4702) and IsAchievementObjectiveComplete(9765) and not IsAchievementObjectiveComplete(9766) and not IsHero()"
VICTORY = "resonance-brakmar-mecha-real-victory"


def validate_binding(row):
    entry = row["source"]
    if (
        (row["id"], row["quest_id"], row["objective_id"]) != (BINDING, 4702, 9766)
        or (entry["map_id"], entry["id"], entry["type"]) != (MAP, SOURCE, "Teleporter")
        or (entry["x"], entry["y"], entry["z"]) != (-77, -51, -40)
        or row["mode"] != "encounter"
        or row["approaches"] != [list(SITE)]
        or row["native_occupation_ms"] != 0
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or row["scenario"] is not None
        or row["roster"] != ROSTER
    ):
        raise ValueError(
            "Brakmar defense differs from its reviewed local battle source"
        )


def near_site(owner):
    return (
        owner["map_id"] == MAP
        and not owner["instance_id"]
        and owner["z"] == SITE[2]
        and abs(owner["x"] - SITE[0]) + abs(owner["y"] - SITE[1]) <= 12
    )


def at_site(owner):
    return near_site(owner) and (owner["x"], owner["y"], owner["z"]) == SITE


def _row():
    return next((row for row in source._all_bindings() if row["id"] == BINDING), None)


def offer(store, account, generation, owner, *, aftermath_only=False):
    """Arm only this owner's original battle scene or verified aftermath."""
    if not near_site(owner):
        return None, ()
    with store.connection() as db:
        if not departed_hq(db, owner):
            return None, ()
        receipt = victory(db, owner)
        scene = scenes.AFTER_BATTLE if receipt is not None else scenes.DEFENSE
        if scene == scenes.DEFENSE and (aftermath_only or not at_site(owner)):
            return None, ()
        row = _row()
        actual, pending = scenes.start(db, store, account, generation, owner, scene)
        if pending is None or row is None or source._publication(db, row) is None:
            return None, ()
        if source._eligible(db, store, actual, row) is None:
            return None, ()
    if scene == scenes.DEFENSE:
        return pending, (
            scenes.packet(scene, (20704, 0)),
            scenes.packet(scene, scene.phases[0], (0, 0, 0)),
        )
    return pending, (
        scenes.packet(scene, scene.phases[0], (0, 0, 0, receipt["fight_id"])),
    )


def admit(store, groups, account, generation, owner, pending, callback):
    """Acknowledge the offered native prelude, then enter normal real combat."""
    if (
        pending.scene != scenes.DEFENSE
        or callback != pending.event
        or not at_site(owner)
        or not scenes.accepts(pending, account, generation, owner)
    ):
        return None
    row = _row()
    with groups.lock, store.connection() as db:
        actual, current = scenes.start(
            db, store, account, generation, owner, scenes.DEFENSE
        )
        if (
            current is None
            or row is None
            or source._publication(db, row) is None
            or source._eligible(db, store, actual, row) is None
            or victory(db, actual) is not None
            or not departed_hq(db, actual)
        ):
            return None
        return source._finish_action(db, store, groups, actual, row)


def owns_group(db, owner, members, group_key):
    if group_key[:2] != (MAP, 0) or owner["map_id"] != MAP:
        return False
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner["id"], source._spawn_key({"id": BINDING})),
    ).fetchone()
    if saved is None:
        return False
    receipt = saved["payload"]
    return (
        receipt.get("schema") == source.SCHEMA
        and receipt.get("binding") == BINDING
        and receipt.get("owner") == owner["id"]
        and receipt.get("group_key") == list(group_key)
        and receipt.get("members") == list(members)
    )


def requires_normal_victory(db, character_id, fight_id):
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s "
            "AND payload->>'schema'=%s AND payload->>'binding'=%s",
            (character_id, f"quest-source-fight:{fight_id}", source.SCHEMA, BINDING),
        ).fetchone()
        is not None
    )


def mark_victory(db, owner, fight, payload, originals):
    """Called only after the shared original-roster and durable-win checks."""
    storage.record_event(
        db,
        owner["id"],
        VICTORY,
        dict(
            owner=owner["id"],
            account=owner["account_id"],
            fight_id=fight.id,
            group_key=payload["group_key"],
            original_actor_ids=sorted(originals),
        ),
    )
    return []


def victory(db, owner):
    row = db.execute(
        "SELECT e.payload FROM character_achievement_events e "
        "JOIN combat_fights f ON f.id=(e.payload->>'fight_id')::int "
        "JOIN combat_fight_participants p ON p.fight_id=f.id AND p.character_id=e.character_id "
        "WHERE e.character_id=%s AND e.event_key=%s AND p.account_id=%s AND f.status='finished' "
        "AND e.payload->'owner'=to_jsonb(p.character_id) AND e.payload->'account'=to_jsonb(p.account_id) "
        "AND e.payload->'group_key'->0='1137'::jsonb AND e.payload->'group_key'->1='0'::jsonb",
        (owner["id"], VICTORY, owner["account_id"]),
    ).fetchone()
    return None if row is None else row["payload"]


def started_packet(fight_id):
    return scenes.packet(scenes.DEFENSE, (20727, 1), (fight_id,))


HQ_EXIT = "resonance-4702-defense-hq-exit"


def hq_continuation(db, store, account, generation, owner, route):
    """Offer authored deployment at the original battle site after actual HQ muster."""
    destination = route["destination"]
    if (
        owner["map_id"],
        owner["instance_id"],
        route.get("interactive_element_id"),
        route.get("destination_id"),
    ) != (1242, 0, 31066, 3811) or tuple(
        destination[k] for k in ("map_id", "instance_id", "x", "y", "z")
    ) != (
        MAP,
        0,
        -30,
        -128,
        48,
    ):
        return route
    store.lock_character(db, account, generation, owner["id"], selected=True)
    actual = store.character(account, owner["id"], db)
    if not scenes.current_location(actual, owner):
        raise ValueError("Brakmar deployment requires its authenticated HQ exit")
    if not scenes.eligible(scenes.DEFENSE, storage.load_locked(db, owner["id"])):
        return route
    from wakfu_server.combat_geometry import published_geometry

    if SITE not in published_geometry(MAP).cells:
        raise ValueError("Brakmar defense lacks its native staging position")
    storage.record_event(
        db,
        owner["id"],
        HQ_EXIT,
        dict(
            owner=owner["id"],
            account=account,
            source=31066,
            transport=3811,
            original_map=1242,
            target=[MAP, 0, *SITE],
        ),
    )
    return dict(
        route,
        destination=dict(
            zip(("map_id", "instance_id", "x", "y", "z"), (MAP, 0, *SITE))
        ),
    )


def departed_hq(db, owner):
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s "
            "AND payload->'owner'=to_jsonb(%s::bigint) AND payload->'account'=to_jsonb(%s::bigint) "
            "AND payload->'source'='31066'::jsonb AND payload->'transport'='3811'::jsonb",
            (owner["id"], HQ_EXIT, owner["id"], owner["account_id"]),
        ).fetchone()
        is not None
    )
