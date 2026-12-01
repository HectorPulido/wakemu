"""Wakemu sanctuary alignment on existing public rooms and normal PVE fights."""

from dataclasses import dataclass
from datetime import timedelta
import secrets

from psycopg.types.json import Jsonb

from wakfu_server import misty_sanctuary_crucibles as crucibles


SETTING = "misty_sanctuary_events_v1"
ALIGNMENT_DURATION = timedelta(seconds=90)
GOLEM_LEVEL = 245
OPENING_QUEST = 5332
ALIGNED_ELEMENTAL_MASTERY = 1500


@dataclass(frozen=True)
class Chamber:
    monster_reference: int
    stations: tuple
    enemy_position: tuple


# Local alignment locations use existing walkable cells beyond the native doors.
CHAMBERS = {
    35125: Chamber(
        5663, ((208, -184, 0), (206, -188, 0), (211, -189, 0)), (209, -188, 0)
    ),
    35126: Chamber(5753, ((0, 12, 53), (-5, 14, 53), (-9, 16, 53)), (-7, 14, 53)),
    35127: Chamber(5754, ((546, 551, 0), (540, 553, 0), (536, 555, 0)), (539, 552, 0)),
    35128: Chamber(5755, ((299, 292, 0), (297, 287, 0), (300, 283, 0)), (297, 283, 0)),
    35129: Chamber(5756, ((535, 51, 12), (531, 47, 12), (538, 46, 12)), (535, 47, 12)),
}


def enabled(db):
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    return row is not None and row["value"] is True


def chamber_at(character, object_id):
    """Use the regional floor, not a client-supplied sanctuary or item ID."""
    if (character["map_id"], character["instance_id"]) != (crucibles.MAP_ID, 0):
        return False
    x, y, z = (character[axis] for axis in ("x", "y", "z"))
    return any(
        z == floor and abs(cx - x) + abs(cy - y) <= 38
        for cx, cy, floor in (
            crucibles.CRUCIBLES[object_id].position,
            *CHAMBERS[object_id].stations,
        )
    )


def _opening(db, object_id, now, *, lock=False):
    row = db.execute(
        "SELECT opening_id, opened_at FROM misty_sanctuary_crucibles WHERE object_id=%s"
        + (" FOR UPDATE" if lock else ""),
        (object_id,),
    ).fetchone()
    if row is None or row["opened_at"] is None:
        return None
    if not row["opened_at"] <= now < row["opened_at"] + crucibles.OPEN_DURATION:
        return None
    return row


def _binding(db, group_key, *, lock=False):
    if tuple(group_key[:2]) != (crucibles.MAP_ID, 0):
        return None
    return db.execute(
        "SELECT * FROM misty_sanctuary_battles WHERE group_id=%s"
        + (" FOR UPDATE" if lock else ""),
        (group_key[2],),
    ).fetchone()


def is_source_group(db, group_key, members):
    """Keep the placed sanctuary actor on its chamber's original terrain."""
    battle = _binding(db, group_key)
    return battle is not None and battle["roster"] == list(members)


def _active_stage(progress, opening_id, now):
    if (
        progress is None
        or progress["opening_id"] != opening_id
        or now >= progress["started_at"] + ALIGNMENT_DURATION
    ):
        return 0
    return progress["next_station"]


def _spawn(db, groups, character, object_id, opening_id, now):
    from wakfu_server import monsters
    from wakfu_server.npc_actor_identity import allocate_block

    chamber = CHAMBERS[object_id]
    group_id = secrets.randbits(51) + 1
    actor_id = -allocate_block(db, 1)
    cell = chamber.enemy_position
    members = [
        monsters.owned_instance(
            chamber.monster_reference,
            GOLEM_LEVEL,
            actor_id,
            map_id=crucibles.MAP_ID,
            x=cell[0],
            y=cell[1],
            z=cell[2],
        )
    ]
    key = groups.register_transaction(db, crucibles.MAP_ID, 0, group_id, members)
    db.execute(
        "INSERT INTO misty_sanctuary_battles "
        "(group_id,object_id,opening_id,leader_id,actor_id,monster_reference,roster,created_at) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            group_id,
            object_id,
            opening_id,
            character["id"],
            actor_id,
            chamber.monster_reference,
            Jsonb(members),
            now,
        ),
    )
    return key, members


def align(store, groups, account_id, generation, location, command):
    """Commit the three exact station interactions in the same shared opening."""
    from wakfu_server import paid_containers
    from wakfu_server.achievements import storage

    sites = [object_id for object_id in CHAMBERS if chamber_at(location, object_id)]
    if len(sites) != 1:
        raise ValueError("Use this command inside a Misty Isle sanctuary.")
    object_id = sites[0]
    stations = CHAMBERS[object_id].stations
    current_cell = tuple(location[axis] for axis in ("x", "y", "z"))
    with store.connection() as db:
        paid_containers._leased_owner(store, db, account_id, generation, location)
        character = store.character(account_id, location["id"], db)
        if any(
            character[field] != location[field]
            for field in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError("Finish moving before tuning a station.")
        if not enabled(db):
            raise ValueError("The sanctuary circuit is unavailable.")
        if OPENING_QUEST not in storage.load_locked(db, character["id"])["completed"]:
            raise ValueError("Complete the Misty Isle opening mission before tuning.")
        now = store.now()
        opening = _opening(db, object_id, now, lock=True)
        if opening is None:
            raise ValueError("The crucible must be filled to open this sanctuary.")
        opening_id = opening["opening_id"]
        battle = db.execute(
            "SELECT b.group_id,g.status FROM misty_sanctuary_battles b "
            "JOIN combat_groups g ON (g.map_id,g.instance_id,g.group_id)=(%s,0,b.group_id) "
            "WHERE b.object_id=%s AND b.opening_id=%s AND b.leader_id=%s",
            (crucibles.MAP_ID, object_id, opening_id, character["id"]),
        ).fetchone()
        if battle is not None:
            if battle["status"] == "defeated":
                return "You cleared this sanctuary opening.", None
            return "The golem is awake. Challenge it with your party.", None
        progress = db.execute(
            "SELECT * FROM misty_sanctuary_alignments WHERE object_id=%s AND leader_id=%s",
            (object_id, character["id"]),
        ).fetchone()
        stage = _active_stage(progress, opening_id, now)
        if command == "reset":
            db.execute(
                "DELETE FROM misty_sanctuary_alignments WHERE object_id=%s AND leader_id=%s",
                (object_id, character["id"]),
            )
            stage = 0
        target = stations[stage]
        hint = f"Stand at {target} and enter !sanctuary tune. Station {stage + 1}/3."
        if command != "tune" or current_cell != target:
            return hint, None
        if stage == len(stations) - 1:
            result = _spawn(db, groups, character, object_id, opening_id, now)
            return "The golem is awake. Challenge it with your party.", result
        db.execute(
            "INSERT INTO misty_sanctuary_alignments(object_id,leader_id,opening_id,started_at,next_station) "
            "VALUES(%s,%s,%s,%s,%s) ON CONFLICT(object_id,leader_id) DO UPDATE SET "
            "opening_id=EXCLUDED.opening_id, started_at=EXCLUDED.started_at, next_station=EXCLUDED.next_station",
            (
                object_id,
                character["id"],
                opening_id,
                progress["started_at"] if stage else now,
                stage + 1,
            ),
        )
        return f"Station tuned. Next: {stations[stage + 1]}.", None


def bind_fight(db, store, character, fight_id, monsters, group_key):
    """Pin the ordinary fight to its authorized actor and current opening."""
    battle = _binding(db, group_key)
    if battle is None:
        return None
    if (
        not enabled(db)
        or character["id"] != battle["leader_id"]
        or not chamber_at(character, battle["object_id"])
        or list(monsters) != battle["roster"]
    ):
        raise ValueError("This golem belongs to another sanctuary challenge.")
    opening = _opening(db, battle["object_id"], store.now(), lock=True)
    if opening is None or opening["opening_id"] != battle["opening_id"]:
        raise ValueError("The sanctuary opening has expired.")
    battle = _binding(db, group_key, lock=True)
    if battle["fight_id"] is not None:
        previous = db.execute(
            "SELECT status FROM combat_fights WHERE id=%s", (battle["fight_id"],)
        ).fetchone()
        if previous is None or previous["status"] not in ("aborted", "finished"):
            raise ValueError("The golem is already in a fight.")

    from wakfu_server.achievements import misty_sanctuary_missions

    packets = misty_sanctuary_missions.admit(
        db, store, character, battle["object_id"], battle["opening_id"]
    )
    db.execute(
        "UPDATE misty_sanctuary_battles SET fight_id=%s WHERE group_id=%s",
        (fight_id, battle["group_id"]),
    )
    return dict(
        packets=packets,
        fight_id=fight_id,
        actor_id=battle["actor_id"],
        object_id=battle["object_id"],
    )


def _aligned_golem(fight, monster):
    context = getattr(fight, "misty_sanctuary_alignment", None)
    if context is None or context["actor_id"] != monster["id"]:
        return None
    chamber = CHAMBERS[context["object_id"]]
    if (
        context["fight_id"] != fight.id
        or monster["ref"] != chamber.monster_reference
        or (monster["map_id"], monster["instance_id"]) != (crucibles.MAP_ID, 0)
    ):
        raise ValueError("Sanctuary alignment does not belong to this fight")
    return context


def dampen_mastery(fight, monster, values):
    """Apply the alignment result to only its authorized local golem snapshot."""
    if _aligned_golem(fight, monster) is None:
        return
    for elemental_mastery in (21, 22, 23, 24):
        value = values[elemental_mastery]
        if not value["minimum"] <= ALIGNED_ELEMENTAL_MASTERY <= value["maximum"]:
            raise ValueError("Sanctuary mastery leaves native characteristic bounds")
        value["current"] = min(value["current"], ALIGNED_ELEMENTAL_MASTERY)


def release_shell(fight, monster, dispatcher):
    """Resolve the earned regional circuit through native state unapplication."""
    context = _aligned_golem(fight, monster)
    if context is None:
        return

    from wakfu_server.combat_state_cleanup import RetainedCleanupAuthority

    actor_id = context["actor_id"]
    actor = fight.actors[actor_id]
    receipt = fight.native_npc_initialization_receipts[actor_id]
    shells = [state for state in actor.state_ledger.entries if state.reference == 8822]
    if (
        fight.phase != "placement"
        or actor.controlled
        or receipt["ref"] != monster["ref"]
        or {"state_id": 8822, "level": 3, "applied": True}
        not in receipt["applications"]
        or len(shells) != 1
        or shells[0].level != 3
        or shells[0].caster_id != actor_id
        or shells[0].target_id != actor_id
    ):
        raise ValueError("Sanctuary alignment requires the original installed shell")
    retention = dispatcher.native_retention
    carrier = retention.view().by_uid.get(shells[0].uid)
    if (
        retention.fight is not fight
        or carrier is None
        or carrier.effect_class != 310
        or carrier.target_id != actor_id
    ):
        raise ValueError("Sanctuary shell has no native retained carrier")
    RetainedCleanupAuthority(retention, actor_id)._remove_state(carrier, forced=True)
    if any(state.reference == 8822 for state in actor.state_ledger.entries):
        raise ValueError("Native sanctuary shell unapplication did not settle")
    fight._event(
        "misty_sanctuary_shell_released",
        actor_id=actor_id,
        object_id=context["object_id"],
        shell_uid=carrier.uid,
    )


def active_groups(db, groups, *, now):
    candidates = [group["key"][2] for group in groups]
    if not candidates:
        return groups
    rows = db.execute(
        "SELECT b.group_id,b.opening_id,c.opening_id AS current_opening,c.opened_at "
        "FROM misty_sanctuary_battles b JOIN misty_sanctuary_crucibles c USING(object_id) "
        "WHERE b.group_id=ANY(%s)",
        (candidates,),
    ).fetchall()
    if not rows:
        return groups
    open_now = enabled(db)
    hidden = {
        row["group_id"]
        for row in rows
        if not open_now
        or row["opening_id"] != row["current_opening"]
        or row["opened_at"] is None
        or now >= row["opened_at"] + crucibles.OPEN_DURATION
    }
    return [group for group in groups if group["key"][2] not in hidden]


def requires_normal_victory(db, character_id, fight_id):
    return (
        db.execute(
            "SELECT 1 FROM misty_sanctuary_battles WHERE fight_id=%s", (fight_id,)
        ).fetchone()
        is not None
    )
