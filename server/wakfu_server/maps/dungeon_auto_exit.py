"""Return the complete owned party after a committed final dungeon victory.

Call after every fight participant has returned to exploration. Existing durable
transition delivery owns network hydration; this module sends no client packets.
"""

from collections import defaultdict

from psycopg.types.json import Jsonb
from wakfu_server import mission_transport, player_parties


def completion_destination(result, topology):
    """Allow local automatic exterior return only for a final victory."""
    if result.get("encounter_scope", "main") == "optional":
        return None
    if topology.get("policy") != "local_accessible_anchor_policy":
        return None
    if result.get("victory") is not True or result.get("completed") is not True:
        raise ValueError("Automatic exit requires committed final victory")
    destination = topology.get("completion_destination")
    if (
        not isinstance(destination, dict)
        or destination.get("provenance", {}).get("policy")
        != "native_entry_approved_walkable_approach"
    ):
        raise ValueError("Automatic exterior destination lacks native provenance")
    if any(type(destination.get(key)) is not int for key in ("map_id", "x", "y", "z")):
        raise ValueError(
            "Automatic exterior destination must be integral native terrain"
        )
    return {key: destination[key] for key in ("map_id", "x", "y", "z")}


def complete(store, instance_id, fight_id, *, topology, in_fight):
    """Atomically relocate all active run members, exactly once per victory.

    A participant still in combat causes a deferred result, never a partial
    party move. Caller invokes this after combat return has committed for all.
    """
    if not callable(in_fight):
        raise ValueError("Authoritative combat check is required")
    with store.connection() as db:
        member_ids = [
            row["character_id"]
            for row in db.execute(
                "SELECT character_id FROM dungeon_instance_members WHERE instance_id=%s "
                "AND status='active' ORDER BY character_id",
                (instance_id,),
            ).fetchall()
        ]

        player_parties._lock_members(db, member_ids)
        if member_ids:
            db.execute(
                "SELECT a.id FROM accounts a WHERE EXISTS "
                "(SELECT 1 FROM characters c WHERE c.account_id=a.id AND c.id=ANY(%s)) "
                "ORDER BY a.id FOR UPDATE OF a",
                (member_ids,),
            )
        from wakfu_server.achievements.astrub_cat_story import defer_auto_exit

        if defer_auto_exit(db, instance_id):
            return None
        from wakfu_server.achievements.source_quest_encounters import (
            defer_dungeon_completion,
        )

        if defer_dungeon_completion(db, store, instance_id):
            return None
        members = db.execute(
            "SELECT c.id,c.account_id,c.map_id,c.instance_id,c.x,c.y,c.z,"
            "s.generation,s.character_id AS selected_character_id,s.expires_at,"
            "m.session_generation AS membership_generation "
            "FROM dungeon_instance_members m JOIN characters c ON c.id=m.character_id "
            "JOIN sessions s ON s.account_id=c.account_id "
            "WHERE m.instance_id=%s AND m.status='active' AND c.deleted_at IS NULL "
            "ORDER BY c.id FOR UPDATE OF s,c",
            (instance_id,),
        ).fetchall()
        initial = db.execute(
            "SELECT party_id FROM dungeon_instances WHERE instance_id=%s",
            (instance_id,),
        ).fetchone()
        if initial is None:
            raise ValueError("Unknown dungeon instance")
        db.execute(
            "SELECT id FROM player_parties WHERE id=%s FOR UPDATE",
            (initial["party_id"],),
        ).fetchone()
        run = db.execute(
            "SELECT * FROM dungeon_instances WHERE instance_id=%s FOR UPDATE",
            (instance_id,),
        ).fetchone()
        progress = db.execute(
            "SELECT * FROM dungeon_room_runs WHERE instance_id=%s FOR UPDATE",
            (instance_id,),
        ).fetchone()
        encounter = db.execute(
            "SELECT * FROM dungeon_room_encounters WHERE fight_id=%s FOR UPDATE",
            (fight_id,),
        ).fetchone()
        if (
            encounter is None
            or encounter["instance_id"] != instance_id
            or encounter["status"] != "victory"
        ):
            raise ValueError("Missing committed dungeon victory")
        result = encounter["result"]
        destination = completion_destination(result, topology)
        if destination is None:
            return None
        if destination["map_id"] != run["entry_map_id"]:
            raise ValueError("Automatic exit does not match the owned native entry map")
        if result.get("auto_exit_revision") is not None and not member_ids:
            return dict(
                destination,
                instance_id=0,
                revision=result["auto_exit_revision"],
                members=tuple(member_ids),
                replay=True,
            )
        if (
            run["status"] not in ("active", "completed")
            or progress is None
            or progress["status"] != "completed"
            or progress["party_id"] != run["party_id"]
            or progress["current_room"] != len(progress["rooms"])
            or progress["current_room"] != result["current_room"]
            or encounter["room_order"] != result["current_room"]
            or progress["revision"] != result["revision"]
        ):
            raise ValueError("Dungeon victory no longer owns the completed run")
        if not member_ids or [member["id"] for member in members] != member_ids:
            return dict(
                deferred=True, reason="member_unavailable", instance_id=instance_id
            )
        from wakfu_server.characters.heroes import session_authorized

        now = store.now()
        for member in members:
            if (
                not session_authorized(db, member)
                or member["expires_at"] <= now
                or member["membership_generation"] != member["generation"]
                or member["instance_id"] != instance_id
                or member["map_id"] != topology["asset_map_id"]
                or in_fight(member["id"]) is not False
            ):
                return dict(
                    deferred=True, reason="members_not_ready", instance_id=instance_id
                )
        revision = run["revision"] + 1
        db.execute(
            "UPDATE dungeon_instances SET revision=%s,status='closed',ended_at=%s WHERE instance_id=%s",
            (revision, now, instance_id),
        )
        arrivals = []
        for member in members:
            saved = db.execute(
                "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s "
                "RETURNING id,account_id,level,map_id,instance_id,x,y,z",
                (
                    destination["map_id"],
                    destination["x"],
                    destination["y"],
                    destination["z"],
                    member["id"],
                ),
            ).fetchone()
            arrivals.append((member, saved))
            db.execute(
                "UPDATE dungeon_instance_members SET status='returned',ended_at=%s WHERE instance_id=%s AND character_id=%s",
                (now, instance_id, member["id"]),
            )
            db.execute(
                "UPDATE dungeon_transition_outbox SET status='superseded',superseded_at=%s "
                "WHERE character_id=%s AND status='pending'",
                (now, member["id"]),
            )
        from wakfu_server.characters.dungeon_modulation_health import reconcile

        reconcile(store, db, member_ids)
        packets_by_selected = defaultdict(list)
        for member, saved in arrivals:
            packets_by_selected[member["selected_character_id"]].extend(
                mission_transport.dungeon_exit_arrival_packets(
                    db, store, member, saved, revision
                )
            )
        for member in members:
            if member["selected_character_id"] != member["id"]:
                continue
            db.execute(
                "INSERT INTO dungeon_transition_outbox(instance_id,party_id,transition_revision,character_id,"
                "session_generation,source_map_id,source_instance_id,source_x,source_y,source_z,"
                "destination_map_id,destination_instance_id,destination_x,destination_y,destination_z,transition_kind,"
                "mission_packets) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'exit',%s)",
                (
                    instance_id,
                    run["party_id"],
                    revision,
                    member["id"],
                    member["generation"],
                    member["map_id"],
                    member["instance_id"],
                    member["x"],
                    member["y"],
                    member["z"],
                    destination["map_id"],
                    0,
                    destination["x"],
                    destination["y"],
                    destination["z"],
                    Jsonb(packets_by_selected[member["id"]]),
                ),
            )
        party_change = player_parties.cleanup_dungeon_solo(db, run["party_id"])
        saved = dict(result, auto_exit_revision=revision)
        db.execute(
            "UPDATE dungeon_room_encounters SET result=%s WHERE fight_id=%s",
            (Jsonb(saved), fight_id),
        )
        return dict(
            destination,
            instance_id=0,
            revision=revision,
            members=tuple(member_ids),
            replay=False,
            party_change=party_change,
        )


def native_completed_return(
    store, character, body, *, topology, source_allowed, in_fight, positions
):
    """Resume ordinary party return from an authenticated native exterior exit."""
    from wakfu_server import dungeon_exit
    from wakfu_server.dungeon_position_barrier import run_auto_transition

    with store.connection() as db:
        final = db.execute(
            "SELECT e.fight_id,i.entry_map_id FROM dungeon_instances i "
            "JOIN dungeon_instance_members m USING(instance_id) "
            "JOIN dungeon_room_runs r USING(instance_id) "
            "JOIN dungeon_room_encounters e ON e.instance_id=r.instance_id "
            "AND e.room_order=r.current_room AND e.result_revision=r.revision "
            "WHERE i.instance_id=%s AND m.character_id=%s AND m.status='active' "
            "AND i.status IN ('active','completed') AND r.status='completed' "
            "AND e.status='victory' AND e.encounter_scope='main' "
            "AND COALESCE((e.result->>'completed')::boolean,false)",
            (character["instance_id"], character["id"]),
        ).fetchone()
    if final is None or character["map_id"] != topology.get("asset_map_id"):
        raise ValueError("Automatic party return requires its completed owned run")
    dungeon_exit.resolve(
        character,
        body,
        entry_map_id=final["entry_map_id"],
        source_allowed=source_allowed,
        topology=topology,
    )
    result = run_auto_transition(
        store,
        positions,
        character["instance_id"],
        final["fight_id"],
        transition=complete,
        topology=topology,
        in_fight=in_fight,
    )
    if result is None or result.get("deferred"):
        raise ValueError("Complete the pending native source before party return")
    return result
