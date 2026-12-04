"""Accredited original NPC positions, independent of dialogue availability.

These actors have no combat registration. Actions remain disabled until an
authorized provider exists for the receiving character's scene.
"""

import re
import struct


def validate(row, *, allow_level_zero=False):
    integers = (
        "actor_id",
        "reference_id",
        "map_id",
        "instance_id",
        "x",
        "y",
        "z",
        "direction",
        "level",
        "visual_id",
    )
    if any(type(row.get(key)) is not int for key in integers):
        raise ValueError("Invalid native NPC position fields")
    if not (
        -9007199254740991 <= row["actor_id"] < 0
        and 0 < row["reference_id"] < 32768
        and 0 < row["map_id"] < 2**31
        and row["instance_id"] == 0
        and all(-(2**31) <= row[k] < 2**31 for k in ("x", "y"))
        and -32768 <= row["z"] < 32768
        and 0 <= row["direction"] < 8
        and (0 if allow_level_zero else 1) <= row["level"] < 32768
        and row["visual_id"] > 0
    ):
        raise ValueError("Invalid native NPC position contract")
    if not isinstance(row.get("source_sha256"), str) or not re.fullmatch(
        r"[a-f0-9]{64}", row["source_sha256"]
    ):
        raise ValueError("Missing native NPC source authority")
    name = row.get("name_es")
    if not isinstance(name, str) or not name or len(name.encode("utf-8")) > 65535:
        raise ValueError("Invalid original NPC name")
    actions = row.get("native_action_ids")
    if (
        not isinstance(actions, list)
        or len(actions) > 65535
        or any(type(a) is not int or not 0 < a < 2**31 for a in actions)
        or len(set(actions)) != len(actions)
    ):
        raise ValueError("Invalid native NPC action mask")
    return row


def _overlay_actions(db, rows, character):
    """Read the receiving owner's native NPC dialogue capabilities."""
    from wakfu_server import quest_npc
    from wakfu_server.dungeon_achievement_authority import queries_from_snapshot

    actors = {row["actor_id"]: row for row in rows}
    if not any(
        "existing_native_actor" in item and item["row"]["actor_id"] in actors
        for item in quest_npc._reviewed_source()["placements"]
    ):
        return {}
    published = quest_npc.scene_publication(db)
    if published is None:
        return {}
    state = db.execute(
        "SELECT a.snapshot FROM character_achievement_authority a "
        "JOIN characters c ON c.id=a.character_id "
        "WHERE c.id=%s AND c.account_id=%s AND c.deleted_at IS NULL",
        (character["id"], character["account_id"]),
    ).fetchone()
    if state is None:
        return {}
    authority = queries_from_snapshot(state["snapshot"])
    result = {}
    for item in published[0]["placements"]:
        proof = item.get("existing_native_actor")
        placed = item["row"]
        actor = actors.get(placed["actor_id"])
        if (
            proof is not None
            and actor is not None
            and matches_overlay(actor, item)
            and sum(
                authority["IsAchievementRunning"](identity)
                for identity in proof["quest_ids"]
            )
            == 1
        ):
            result[actor["actor_id"]] = placed["action_ids"]
    return result


def matches_overlay(native, item):
    """Qualify the published overlay against this accredited physical actor."""
    placed = item["row"]
    return (
        native["source_sha256"] == item["existing_native_actor"]["source_sha256"]
        and all(
            native[field] == placed[field]
            for field in (
                "actor_id",
                "reference_id",
                "map_id",
                "instance_id",
                "x",
                "y",
                "z",
                "direction",
            )
        )
        and set(placed["action_ids"]) <= set(native["native_action_ids"])
    )


def load_scene(db, map_id, instance_id, *, character=None):
    if instance_id != 0:
        return ()
    rows = db.execute(
        "SELECT npc.* FROM world_native_npc_placements npc "
        "WHERE npc.enabled AND npc.map_id=%s AND npc.instance_id=%s "
        "AND NOT EXISTS (SELECT 1 FROM world_dialogue_npcs dialog WHERE dialog.actor_id=npc.actor_id) "
        "ORDER BY npc.actor_id",
        (map_id, instance_id),
    ).fetchall()
    from wakfu_server.weekly_hunter_npc import ACTOR, enabled

    published = enabled(db) if any(row["actor_id"] == ACTOR for row in rows) else False
    actions = (
        _overlay_actions(db, rows, character)
        if rows
        and character is not None
        and (character["map_id"], character.get("instance_id", 0))
        == (map_id, instance_id)
        else {}
    )
    return tuple(
        validate(
            dict(
                row,
                weekly_hunter_enabled=published and row["actor_id"] == ACTOR,
                quest_dialogue_enabled_actions=actions.get(row["actor_id"], ()),
            )
        )
        for row in rows
    )


def spawn(row):
    """Publish native format11 with only qualified provider actions unmasked."""
    validate(row)
    return _spawn(row)


def spawn_owned(row, *, character):
    """Share the render-only native encoder after owned story qualification.

    Instance membership and source prototypes belong to the caller's locked
    controller scope. The wire model has no world-instance field; transport
    delivery still stays on that authenticated owner's private scene.
    """
    if (
        type(character.get("instance_id")) is not int
        or character["instance_id"] <= 0
        or row.get("instance_id") != character["instance_id"]
        or row.get("map_id") != character.get("map_id")
        or row.get("owner_id") != character.get("id")
        or row.get("native_action_ids") != []
    ):
        raise ValueError("Render-only actor lost its authenticated private scope")
    # The caller has already checked the native prototype, which can declare
    # level zero for a render-only model such as the Fort crossbow.
    validate(dict(row, instance_id=0), allow_level_zero=True)
    return _spawn(row)


def _spawn(row):
    name = row["name_es"].encode("utf-8")
    out = (
        b"\x0b"
        + struct.pack(">qBqH", row["actor_id"], 1, -1, len(name))
        + name
        + struct.pack(">h", row["reference_id"])
    )
    out += struct.pack(
        ">iihqBB", row["x"], row["y"], row["z"], row["map_id"], row["direction"], 0
    )
    out += b"\x01" + struct.pack(">hH", row["level"], 0)
    out += b"\x00" + struct.pack(">iBBBBbB", -1, 0, 0, 0, 0, -1, 0)
    out += b"\x00" + struct.pack(
        ">qHhh", -row["actor_id"], 1, row["reference_id"], row["level"]
    )
    enabled_actions = set(row.get("quest_dialogue_enabled_actions", ()))
    if row.get("weekly_hunter_enabled"):
        from wakfu_server.weekly_hunter_npc import ACTION

        enabled_actions.add(ACTION)
    actions = [
        action for action in row["native_action_ids"] if action not in enabled_actions
    ]
    out += struct.pack(">hhH", -1, -1, len(actions)) + b"".join(
        struct.pack(">i", action) for action in actions
    )
    out += bytes(2) + bytes(16) + bytes(3)
    return 12608, b"\x00\x01" + struct.pack(">BqH", 1, row["actor_id"], len(out)) + out
