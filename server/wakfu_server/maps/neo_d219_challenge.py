"""Original local D219 challenge built around the installed key and two actions."""

import struct

from psycopg.types.json import Jsonb

DUNGEON = 219
MAP = 1446
TEMPLATE = 1001446
ROUTE = "native_neo_raid_219"
POLICY = "wakemu_neo_d219_challenge_v1"
SOURCE = 35345
APPROACH = (58, -34, 0)
KEY = 29616
BOSS = 5806
ROUNDS = 4
MINIMUM = 10000
BRANCHES = {0: ("practice", 3348), 1: ("scored", 3349)}
BINDING = {"policy": POLICY, "source": SOURCE}


def configured(topology):
    selected = topology.get("local_neo_d219_challenge")
    if selected is None:
        return False
    if selected != BINDING or topology.get("asset_map_id") != MAP:
        raise ValueError("Invalid local D219 challenge topology")
    return True


def branch(action, key_quantity):
    if type(key_quantity) is not int or key_quantity < 0:
        raise ValueError("Invalid D219 challenge key custody")
    if action != int(key_quantity > 0):
        raise ValueError("This D219 challenge action does not match your key")
    mode, effect = BRANCHES[action]
    return dict(mode=mode, action=action, effect=effect)


def receipt(db, instance_id):
    from wakfu_server.native_scene_start import digest

    row = db.execute(
        "SELECT * FROM native_scene_start_receipts WHERE instance_id=%s AND source_id=%s",
        (instance_id, SOURCE),
    ).fetchone()
    if row is not None and (
        row["policy_id"] != POLICY
        or row["map_id"] != MAP
        or row["policy"] != BINDING
        or row["policy_sha256"] != digest(BINDING)
        or row["payment"] != []
        or row["profile"] not in (branch(0, 0), branch(1, 1))
    ):
        raise ValueError("Invalid immutable local D219 challenge receipt")
    return row


def project(db, run, config):
    if (run["definition_id"], run["template_id"], run["context_route_key"]) != (
        DUNGEON,
        TEMPLATE,
        ROUTE,
    ):
        raise ValueError("The local challenge only belongs to its D219 route")
    return dict(
        config,
        topology=dict(
            config["topology"],
            _local_neo_d219_started=receipt(db, run["instance_id"]) is not None,
        ),
    )


def handles(character, body):
    return (
        character.get("map_id") == MAP
        and character.get("instance_id", 0) > 0
        and len(body) == 12
        and struct.unpack_from(">q", body)[0] == SOURCE
    )


def start(db, store, account, generation, current, run, request, groups, geometry):
    from wakfu_server import dungeon_runtime
    from wakfu_server.achievements import neo_raid_scope
    from wakfu_server.combat_inventory_date_conditions import (
        complete_owned_item_quantity,
    )
    from wakfu_server.native_scene_start import digest

    source, action, parameter = request
    scope = neo_raid_scope.for_owner(db, current)
    if (
        source != SOURCE
        or action not in BRANCHES
        or parameter != 0
        or run["status"] != "active"
        or run["created_by_character_id"] != current["id"]
        or current["map_id"] != MAP
        or tuple(current[key] for key in ("x", "y", "z")) != APPROACH
        or scope is None
        or scope.route_pins().get(DUNGEON) != (ROUTE, run["context_policy_version"])
    ):
        raise ValueError("Unqualified local D219 challenge action")
    member = db.execute(
        "SELECT 1 FROM dungeon_instance_members "
        "WHERE instance_id=%s AND character_id=%s AND session_generation=%s AND status='active'",
        (run["instance_id"], current["id"], generation),
    ).fetchone()
    progress = db.execute(
        "SELECT status FROM dungeon_room_runs WHERE instance_id=%s FOR UPDATE",
        (run["instance_id"],),
    ).fetchone()
    if member is None or progress is None or progress["status"] != "active":
        raise ValueError("This D219 challenge requires your active dungeon run")
    existing = receipt(db, run["instance_id"])
    profile = branch(action, complete_owned_item_quantity(current, (KEY,)))
    if existing is None:
        db.execute(
            "INSERT INTO native_scene_start_receipts "
            "(instance_id,source_id,map_id,policy_id,policy_sha256,policy,account_id,"
            "character_id,session_generation,payment,profile) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                run["instance_id"],
                SOURCE,
                MAP,
                POLICY,
                digest(BINDING),
                Jsonb(BINDING),
                account,
                current["id"],
                generation,
                Jsonb([]),
                Jsonb(profile),
            ),
        )
    elif (existing["account_id"], existing["character_id"]) != (
        account,
        current["id"],
    ) or existing["profile"] != profile:
        raise ValueError("This D219 challenge already has a different start receipt")
    group = dungeon_runtime.ensure_current_room(
        db, groups, run["instance_id"], geometry
    )
    from wakfu_server.native_scene_start import packets

    _, projected = dungeon_runtime.configuration_for_instance(db, run["instance_id"])
    return dict(
        replay=existing is not None,
        profile=profile,
        payment=[],
        group=group,
        character=store.character(account, current["id"], db),
        packets=packets(projected["topology"]),
        message=(
            f"Local scored challenge. Survive {ROUNDS} rounds and score {MINIMUM:,} "
            "damage. Your key is kept."
            if profile["mode"] == "scored"
            else f"Local practice challenge. Survive {ROUNDS} rounds to review your score."
        ),
    )


def score_snapshot(db, fight_id, *, monsters, player_ids, player_team):
    from wakfu_server.maps.boss_score import POLICY as SCORE_POLICY

    run = db.execute(
        "SELECT i.instance_id FROM dungeon_room_encounters e "
        "JOIN dungeon_instances i USING(instance_id) "
        "WHERE e.fight_id=%s AND i.definition_id=%s AND i.context_route_key=%s",
        (fight_id, DUNGEON, ROUTE),
    ).fetchone()
    if run is None:
        return None
    from wakfu_server import dungeon_runtime

    _, config = dungeon_runtime.configuration_for_instance(db, run["instance_id"])
    if not configured(config["topology"]):
        return None
    started = receipt(db, run["instance_id"])
    if started is None or started["character_id"] not in player_ids:
        raise ValueError("D219 combat requires its original challenge owner")
    if len(monsters) != 1:
        raise ValueError("D219 scoring requires its single original boss")
    ((boss_id, boss),) = monsters.items()
    if (boss["ref"], boss["team"]) != (BOSS, 1 - player_team):
        raise ValueError("D219 scoring requires its original opposing boss")
    players = sorted(set(player_ids))
    participants = db.execute(
        "SELECT character_id FROM combat_fight_participants WHERE fight_id=%s AND team=%s",
        (fight_id, player_team),
    ).fetchall()
    if not set(players) <= {row["character_id"] for row in participants}:
        raise ValueError("D219 scoring requires original durable participants")
    return dict(
        policy=SCORE_POLICY,
        bosses={
            str(boss_id): dict(
                reference=BOSS, round_limit=ROUNDS, allow_early_boss_defeat=False
            )
        },
        player_ids=players,
        round_limit=ROUNDS,
        player_team=player_team,
        includes_armor=True,
        includes_owned_summons=True,
        allow_early_boss_defeat=False,
        local_d219_challenge=dict(
            mode=started["profile"]["mode"],
            owner=started["character_id"],
            instance_id=run["instance_id"],
        ),
    )


def qualifies(db, instance_id, character_id, fight):
    """Tie journal credit to the exact scored owner and durable damage result."""
    started = receipt(db, instance_id)
    if (
        started is None
        or started["character_id"] != character_id
        or started["profile"] != branch(1, 1)
        or not real_round_victory(fight)
    ):
        return False
    row = db.execute(
        "SELECT snapshot,score FROM boss_score_terminal_receipts WHERE fight_id=%s",
        (fight.id,),
    ).fetchone()
    return (
        row is not None
        and row["snapshot"].get("local_d219_challenge")
        == dict(mode="scored", owner=character_id, instance_id=instance_id)
        and row["snapshot"].get("eligible") is True
        and row["snapshot"].get("local_d219_round_boundary") is True
        and row["snapshot"].get("completed_rounds") == ROUNDS
        and row["snapshot"].get("score") == row["score"]
        and row["score"] >= MINIMUM
    )


def real_round_victory(fight):
    return any(
        event.get("kind") == "finished"
        and event.get("reason") == "local_boss_round_budget"
        and event.get("winner") == fight.winner
        for event in fight.events
    ) and not any(
        event.get("kind") == "administrative_outcome" for event in fight.events
    )


def terminal_packet(db, fight):
    profile = getattr(fight, "boss_score_profile", None) or {}
    challenge = profile.get("local_d219_challenge")
    if challenge is None:
        return None
    row = db.execute(
        "SELECT snapshot,score FROM boss_score_terminal_receipts WHERE fight_id=%s",
        (fight.id,),
    ).fetchone()
    if row is None or row["snapshot"].get("local_d219_challenge") != challenge:
        return None
    from wakfu_server.ecology_feedback import information

    result = row["snapshot"]
    text = (
        f"Local {challenge['mode']} challenge ended. Score: {row['score']:,}. "
        f"Rounds completed: {result['completed_rounds']}/{ROUNDS}."
    )
    if result["eligible"]:
        text += " Scored challenge passed."
    return challenge["owner"], information(text)
