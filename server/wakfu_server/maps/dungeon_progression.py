"""Durable dungeon progression; callers share combat settlement transactions."""
import json


def initialize_run(db, instance_id, party_id, plan, *, first_room=1):
    if type(first_room) is not int or not 1 <= first_room <= len(plan.rooms):
        raise ValueError("Dungeon initial room is outside its frozen roster")
    if not plan.roster_ready:
        raise ValueError("Dungeon roster is not ready")
    instance = db.execute(
        "SELECT party_id,status FROM dungeon_instances WHERE instance_id=%s FOR UPDATE",
        (instance_id,),
    ).fetchone()
    if (
        instance is None
        or instance["party_id"] != party_id
        or instance["status"] != "active"
    ):
        raise ValueError("Dungeon party does not own an active instance")
    rooms = json.dumps(
        [
            dict(
                order=room.order,
                monsters=[
                    dict(
                        ref_id=m.ref_id,
                        count=m.count,
                        min_level=m.native_min_level,
                        max_level=m.native_max_level,
                        role=m.role,
                    )
                    for m in room.monsters
                ],
            )
            for room in plan.rooms
        ]
    )
    db.execute(
        "INSERT INTO dungeon_room_runs(instance_id,party_id,catalog_hash,rooms,current_room) "
        "VALUES(%s,%s,%s,%s::jsonb,%s) ON CONFLICT(instance_id) DO NOTHING",
        (instance_id, party_id, plan.document_sha256, rooms, first_room),
    )
    row = db.execute(
        "SELECT * FROM dungeon_room_runs WHERE instance_id=%s", (instance_id,)
    ).fetchone()
    if row["catalog_hash"] != plan.document_sha256 or row["party_id"] != party_id:
        raise ValueError("Dungeon run already freezes a different catalog")
    return row


def bind_encounter(
    db,
    instance_id,
    party_id,
    character_id,
    fight_id,
    *,
    player_team,
    expected_selection_revision=None
):
    if type(player_team) is not int or player_team not in (0, 1):
        raise ValueError("Invalid player team")
    run = db.execute(
        "SELECT * FROM dungeon_room_runs WHERE instance_id=%s FOR UPDATE",
        (instance_id,),
    ).fetchone()
    if run is None or run["party_id"] != party_id or run["status"] != "active":
        raise ValueError("Dungeon run is not active or owned")
    member = db.execute(
        "SELECT 1 FROM dungeon_instance_members WHERE instance_id=%s "
        "AND party_id=%s AND character_id=%s AND status='active'",
        (instance_id, party_id, character_id),
    ).fetchone()
    participant = db.execute(
        "SELECT team FROM combat_fight_participants WHERE fight_id=%s AND character_id=%s",
        (fight_id, character_id),
    ).fetchone()
    if member is None or participant is None or participant["team"] != player_team:
        raise ValueError("Encounter actor is not an authorized dungeon participant")
    old = db.execute(
        "SELECT * FROM dungeon_room_encounters WHERE fight_id=%s", (fight_id,)
    ).fetchone()
    if old is not None:
        if (
            old["instance_id"] != instance_id
            or old["room_order"] != run["current_room"]
            or old["player_team"] != player_team
        ):
            raise ValueError("Fight is already bound to another encounter")
        return old
    db.execute(
        "INSERT INTO dungeon_room_encounters(fight_id,instance_id,room_order,player_team) VALUES(%s,%s,%s,%s)",
        (fight_id, instance_id, run["current_room"], player_team),
    )
    from wakfu_server import dungeon_difficulty

    dungeon_difficulty.freeze_encounter(
        db,
        instance_id,
        fight_id,
        expected_selection_revision=expected_selection_revision,
    )
    return db.execute(
        "SELECT * FROM dungeon_room_encounters WHERE fight_id=%s", (fight_id,)
    ).fetchone()


def progression_result(current_room, total_rooms, player_team, winner):
    if type(winner) is not int or winner not in (0, 1):
        raise ValueError("Missing authoritative winner")
    if (
        type(current_room) is not int
        or type(total_rooms) is not int
        or type(player_team) is not int
        or not 1 <= current_room <= total_rooms
        or player_team not in (0, 1)
    ):
        raise ValueError("Invalid dungeon room state")
    victory = winner == player_team
    completed = victory and current_room == total_rooms
    return dict(
        victory=victory,
        completed=completed,
        current_room=current_room + int(victory and not completed),
    )


def lock_encounter_run(db, fight_id):
    """Lock an existing dungeon binding before its group settlement starts.

    Room hydration owns the run before population and group locks. Settlement
    must follow that order too; taking its group lock first can deadlock with
    a reconnect replaying the current room. Ordinary fights have no binding.
    This reserves ownership only; authoritative progression still waits for
    the successfully settled group in the caller's reward transaction.
    """
    encounter = db.execute(
        "SELECT instance_id FROM dungeon_room_encounters WHERE fight_id=%s",
        (fight_id,),
    ).fetchone()
    if encounter is None:
        return None
    run = db.execute(
        "SELECT instance_id FROM dungeon_room_runs WHERE instance_id=%s FOR UPDATE",
        (encounter["instance_id"],),
    ).fetchone()
    if run is None:
        raise ValueError("Dungeon encounter has no owned room progression")
    return run["instance_id"]


def settle_encounter(db, fight):
    """Apply an authoritative finished result once, inside reward settlement.

    Normal fights return None. Aborted or unfinished fights cannot advance.
    Transport and next-room spawning happen after this transaction commits.
    """
    encounter = db.execute(
        "SELECT * FROM dungeon_room_encounters WHERE fight_id=%s", (fight.id,)
    ).fetchone()
    if encounter is None:
        return None
    if fight.phase != "finished":
        raise ValueError("Dungeon settlement requires a finished fight")
    run = db.execute(
        "SELECT * FROM dungeon_room_runs WHERE instance_id=%s FOR UPDATE",
        (encounter["instance_id"],),
    ).fetchone()
    encounter = db.execute(
        "SELECT * FROM dungeon_room_encounters WHERE fight_id=%s FOR UPDATE",
        (fight.id,),
    ).fetchone()
    if type(fight.winner) is not int or fight.winner not in (0, 1):
        raise ValueError("Missing authoritative winner")
    expected_status = (
        "victory" if fight.winner == encounter["player_team"] else "defeat"
    )
    if encounter["status"] != "active":
        if encounter["status"] != expected_status:
            raise ValueError("Conflicting replayed dungeon fight result")
        return dict(encounter["result"], replay=True)
    if encounter.get("encounter_scope", "main") == "postboss":
        from wakfu_server import dungeon_postboss_nodes

        return dungeon_postboss_nodes.settle(db, run, encounter, fight)
    if encounter.get("encounter_scope", "main") == "optional":
        from wakfu_server import dungeon_optional_encounters

        return dungeon_optional_encounters.settle(db, run, encounter, fight)
    if run["status"] != "active" or run["current_room"] != encounter["room_order"]:
        raise ValueError("Encounter does not belong to the current dungeon room")
    result = progression_result(
        run["current_room"], len(run["rooms"]), encounter["player_team"], fight.winner
    )
    if result["victory"] and not _qualified_story_victory(db, fight, run, encounter):
        result.update(
            victory=False,
            native_victory=True,
            qualified=False,
            completed=False,
            current_room=run["current_room"],
        )
    revision = run["revision"] + 1
    db.execute(
        "UPDATE dungeon_room_runs SET current_room=%s,status=%s,revision=%s WHERE instance_id=%s",
        (
            result["current_room"],
            "completed" if result["completed"] else "active",
            revision,
            run["instance_id"],
        ),
    )
    receipt = dict(
        instance_id=run["instance_id"],
        current_room=result["current_room"],
        completed=result["completed"],
        revision=revision,
        victory=result["victory"],
    )
    if result.get("qualified") is False:
        receipt.update(native_victory=True, qualified=False)
    db.execute(
        "UPDATE dungeon_room_encounters SET status=%s,result_revision=%s,result=%s::jsonb WHERE fight_id=%s",
        (expected_status, revision, json.dumps(receipt), fight.id),
    )
    from wakfu_server import dungeon_optional_votes

    if (
        dungeon_optional_votes.scene_enabled(getattr(fight, "map_id", None))
        or getattr(fight, "native_optional_ballot_challenge", None) is not None
    ):
        from psycopg import Error as OptionalEvidenceDatabaseError

        for observe in (
            dungeon_optional_votes.queue_checkpoint,
            dungeon_optional_votes.record_victory,
        ):
            try:
                with db.transaction():
                    observe(db, run, encounter, fight)
            except (
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                OptionalEvidenceDatabaseError,
            ) as error:
                # Individual ballot failure cannot revoke main or council access.
                receipt.setdefault("optional_ballot_qualification", {})[
                    observe.__name__
                ] = type(error).__name__
                db.execute(
                    "UPDATE dungeon_room_encounters SET result=%s::jsonb WHERE fight_id=%s",
                    (json.dumps(receipt), fight.id),
                )
    return dict(receipt, replay=False)


def _qualified_story_victory(db, fight, run, encounter):
    """Keep a failed native mechanic retryable without rewriting its fight win."""
    authority = db.execute(
        "SELECT i.created_by_character_id,q.configuration->'topology'->'owned_story_controller' AS controller "
        "FROM dungeon_instances i JOIN dungeon_runtime_configurations q "
        "ON q.route_key=i.context_route_key AND q.policy_version=i.context_policy_version "
        "WHERE i.instance_id=%s",
        (run["instance_id"],),
    ).fetchone()
    selected = None if authority is None else authority["controller"]
    if selected is None or not selected.get("victory_qualification"):
        return True
    from wakfu_server import owned_story_victory_qualification
    from wakfu_server.achievements.owned_quest_encounters import qualified_roster

    rules = owned_story_victory_qualification.policy(selected)
    if not any(rule["room_order"] == encounter["room_order"] for rule in rules):
        return True
    source = db.execute(
        "SELECT s.asset_map_id,s.group_id,g.members,g.status,g.fight_id "
        "FROM dungeon_room_spawn_receipts s JOIN combat_groups g "
        "ON g.map_id=s.asset_map_id AND g.instance_id=s.instance_id AND g.group_id=s.group_id "
        "WHERE s.instance_id=%s AND s.room_order=%s FOR UPDATE OF g",
        (run["instance_id"], encounter["room_order"]),
    ).fetchone()
    roster = {
        "roster": [
            dict(reference=m["ref_id"], count=m["count"])
            for m in run["rooms"][encounter["room_order"] - 1]["monsters"]
        ]
    }
    if (
        source is None
        or source["status"] != "defeated"
        or source["fight_id"] is not None
        or not qualified_roster(fight, source["members"], roster)
    ):
        raise ValueError("Native trial retry lacks its settled original formation")
    if owned_story_victory_qualification.qualified(
        selected,
        fight,
        authority["created_by_character_id"],
        source["members"],
        encounter["room_order"],
    ):
        return True
    # finish_world_group already cleared the claim in this same transaction.
    # Retain the original constructor receipt, identities and actual win history.
    rearmed = db.execute(
        "UPDATE combat_groups SET status='available',generation=NULL,fight_id=NULL,"
        "defeated_at=NULL,revision=revision+1 WHERE map_id=%s AND instance_id=%s "
        "AND group_id=%s AND status='defeated' AND fight_id IS NULL RETURNING group_id",
        (source["asset_map_id"], run["instance_id"], source["group_id"]),
    ).fetchone()
    if rearmed is None:
        raise ValueError("Native trial retry lost its settled group")
    return False
