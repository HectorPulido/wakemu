"""Sequential owner-bound battles triggered by a reviewed quest interaction."""

from psycopg.types.json import Jsonb

from wakfu_server.ecology_feedback import information
from . import storage

XEL_BINDING = "xel-2497-25063"
XEL_WAVES = [
    [{"reference": reference, "count": 1} for reference in (3539, 3538, 3537)[:size]]
    for size in (1, 2, 3)
]


def candidate(monsters):
    return bool(monsters) and monsters[0]["ref"] == XEL_WAVES[0][0]["reference"]


def _prefix(row):
    return f"quest-wave-result:{row['id']}:"


def current(db, owner, row):
    """Serialize with the owner's existing quest lock. Never infer a win from a spawn."""
    storage._lock(db, owner)
    prefix = _prefix(row)
    last = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s "
        "AND event_key BETWEEN %s AND %s ORDER BY event_key DESC LIMIT 1",
        (owner, prefix + "000000000000", prefix + "999999999999"),
    ).fetchone()
    if last is None:
        return [1, 1]
    result = last["payload"]
    return [result["sequence"] + 1, result["wave"] + 1 if result["won"] else 1]


def roster(row, stage):
    if (
        type(stage) is not list
        or len(stage) != 2
        or any(type(v) is not int or v < 1 for v in stage)
        or stage[1] > len(row["waves"])
    ):
        raise ValueError("The wave challenge has no active round")
    return row["waves"][stage[1] - 1]


def check_group(row, payload, character):
    if (
        (character["map_id"], character["instance_id"]) != (row["source"]["map_id"], 0)
        or payload["group_key"][:2] != [character["map_id"], 0]
        or [member["ref"] for member in payload["members"]]
        != [
            entry["reference"]
            for entry in roster(row, payload["stage"])
            for _ in range(entry["count"])
        ]
    ):
        raise ValueError("Wave encounter lost its original scene or roster")


def announce(row, stage):
    return information(
        f"This local reconstruction starts wave {stage[1]} of {len(row['waves'])}. "
        "Use the same device after each victory. Defeat resets the challenge to wave 1."
    )


def record(db, owner, row, payload, *, won):
    sequence, wave = payload["stage"]
    if not storage.record_event(
        db,
        owner,
        _prefix(row) + f"{sequence:012d}",
        dict(
            binding=row["id"],
            sequence=sequence,
            wave=wave,
            won=won,
            fight_id=payload["fight_id"],
            group_key=payload["group_key"],
            source_sha256=payload["source_sha256"],
        ),
    ):
        raise ValueError("Wave result already committed")
    if not won:
        return [
            information("Challenge reset. Use the same device to restart at wave 1.")
        ]
    if wave < len(row["waves"]):
        return [
            information(
                f"Wave {wave} cleared. Use the same device to start wave {wave + 1} "
                f"of {len(row['waves'])}."
            )
        ]
    return []


def reset_loss(db, character, row, payload, actor):
    """Retire only the released group of the defeated owner, in the settlement transaction."""
    participant = db.execute(
        "SELECT p.team FROM combat_fight_participants p JOIN combat_fights f ON f.id=p.fight_id "
        "WHERE f.id=%s AND f.status='finished' AND p.character_id=%s AND p.account_id=%s",
        (payload["fight_id"], character["id"], character["account_id"]),
    ).fetchone()
    if participant is None or participant["team"] != actor.team:
        raise ValueError("Wave loss has no finished owner participation")
    removed = db.execute(
        "DELETE FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s "
        "AND status='available' AND members=%s",
        (*payload["group_key"], Jsonb(payload["members"])),
    )
    if removed.rowcount != 1:
        raise ValueError("Wave loss requires its own released group")
    return record(db, character["id"], row, payload, won=False)
