"""Drive ordinary TLS combat on the local concurrency benchmark accounts."""

import asyncio
import struct
import time


def _query(store, sql, parameters):
    with store.connection() as db:
        return db.execute(sql, parameters).fetchone()


async def _checkpoint(store, fight_id, predicate, *, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        row = await asyncio.to_thread(
            _query,
            store,
            "SELECT snapshot FROM fight_checkpoints WHERE fight_id=%s",
            (fight_id,),
        )
        if row is not None and predicate(row["snapshot"]):
            return row["snapshot"]
        await asyncio.sleep(0.08)
    raise TimeoutError(f"Combat checkpoint did not settle for fight {fight_id}")


async def _wait_pair(players, opcodes, *, since, predicate=None, timeout=30):
    return await asyncio.gather(
        *(
            player.peer.wait(opcodes, timeout=timeout, since=since, predicate=predicate)
            for player in players
        )
    )


async def _cast_outcome(store, fight_id, player, target, hp_before, cast_time):
    from candidate_shared_combat_three_peer_smoke import command_text

    def console_notice(_opcode, body):
        return bool(body) and body[1 : 1 + body[0]] == b"Consola local"

    committed = asyncio.create_task(
        _checkpoint(
            store,
            fight_id,
            lambda state: state.get("phase") == "finished"
            or state["actors"][str(target)]["hp"] < hp_before,
        )
    )
    rejected = asyncio.create_task(
        player.peer.wait({674}, since=cast_time, predicate=console_notice, timeout=16)
    )
    try:
        done, _ = await asyncio.wait(
            (committed, rejected), return_when=asyncio.FIRST_COMPLETED
        )
        if rejected in done:
            return None, command_text(rejected.result()[1])
        return committed.result(), None
    finally:
        for task in (committed, rejected):
            task.cancel()
        await asyncio.gather(committed, rejected, return_exceptions=True)


def _choose_cast_cells(map_id, layout):
    from wakfu_server.combat_los import static_visible

    placements = layout["placement"]
    for left in map(tuple, placements["0"]):
        for right in map(tuple, placements["1"]):
            dx, dy = abs(left[0] - right[0]), abs(left[1] - right[1])
            if (
                left[2] == right[2]
                and (dx == 0 or dy == 0)
                and 1 <= dx + dy <= 3
                and static_visible(map_id, left, right)
            ):
                return left, right
    return None


async def _play_duel(store, players, map_id, deadline, result):
    from candidate_friendly_duel_socket_smoke import challenge_body, placement
    from dungeon_combat_harness import (
        acknowledged_turn_for_boundary,
        checkpoint_turn_ready,
        decode_turn_boundary,
    )

    starter, recipient = players
    owners = {player.character_id: player for player in players}
    started = await starter.peer.send(
        12117, challenge_body(recipient.character_id, recipient.position)
    )
    result["stage"] = "invitation_sent"
    invitation = await recipient.peer.wait(
        {13179},
        timeout=20,
        since=started,
        predicate=lambda _, body: body == struct.pack(">qB", starter.character_id, 1),
    )
    result["invitation_ms"] = round((invitation[2] - started) * 1000, 3)
    accepted = await recipient.peer.send(
        13520, struct.pack(">qBB", starter.character_id, 1, 0)
    )
    result["stage"] = "acceptance_sent"
    placements = await _wait_pair(players, {13652}, since=accepted)
    first_fight, first_roster = placement(placements[0][1])
    second_fight, second_roster = placement(placements[1][1])
    if (
        first_fight != second_fight
        or set(first_roster) != set(owners)
        or first_roster != second_roster
    ):
        raise ValueError("Duel players received different placement rosters")
    result["fight_id"] = fight_id = first_fight
    result["stage"] = "placement_confirmed"
    result["placement_ms"] = round(
        (max(row[2] for row in placements) - started) * 1000, 3
    )

    def same_fight(_opcode, body):
        return len(body) >= 4 and struct.unpack_from(">i", body)[0] == fight_id

    row = await asyncio.to_thread(
        _query,
        store,
        "SELECT layout FROM fight_placement_layouts WHERE fight_id=%s",
        (fight_id,),
    )
    cast_cells = await asyncio.to_thread(_choose_cast_cells, map_id, row["layout"])
    if cast_cells is not None:
        for player, cell in zip(players, cast_cells):
            if first_roster[player.character_id] == cell:
                continue
            sent = await player.peer.send(
                12806, struct.pack(">qiih", player.character_id, *cell)
            )
            frames = await _wait_pair(
                players, {13652}, since=sent, predicate=same_fight
            )
            if any(
                placement(frame[1])[1][player.character_id] != cell for frame in frames
            ):
                raise ValueError("Duel placement did not reach selected tile")

    began = time.monotonic()
    await asyncio.gather(*(player.peer.send(12523, b"\x01") for player in players))
    result["stage"] = "ready_sent"
    turns = await _wait_pair(players, {13482}, since=began, predicate=same_fight)
    result["started"] = True
    result["stage"] = "active_confirmed"
    result["ready_ms"] = round((max(row[2] for row in turns) - began) * 1000, 3)
    result["cast_layout"] = cast_cells is not None
    while time.monotonic() < deadline:
        actors = {struct.unpack_from(">q", row[1], 12)[0] for row in turns}
        if len(actors) != 1 or not actors <= owners.keys():
            raise ValueError("Duel players disagree on active actor")
        actor = actors.pop()
        enemy = next(identity for identity in owners if identity != actor)
        player = owners[actor]
        snapshot = await _checkpoint(
            store, fight_id, lambda state: checkpoint_turn_ready(state, actor)
        )
        owner_state = snapshot["actors"][str(actor)]
        enemy_state = snapshot["actors"][str(enemy)]
        owner_cell = owner_state["position"]
        enemy_cell = enemy_state["position"]
        dx, dy = abs(owner_cell[0] - enemy_cell[0]), abs(owner_cell[1] - enemy_cell[1])
        if (dx == 0 or dy == 0) and 1 <= dx + dy <= 3 and owner_state["ap"] >= 4:
            cast_time = await player.peer.send(
                13260, struct.pack(">qqiih", actor, (actor << 32) | 6266, *enemy_cell)
            )
            result["casts_sent"] += 1
            committed, rejection = await _cast_outcome(
                store, fight_id, player, enemy, enemy_state["hp"], cast_time
            )
            if committed is None:
                result["cast_rejections"].append(rejection)
            else:
                snapshot = committed
                hp_after = snapshot["actors"][str(enemy)]["hp"]
                result["damage"] += max(0, enemy_state["hp"] - hp_after)
                result["cast_ms"].append(
                    round((time.monotonic() - cast_time) * 1000, 3)
                )
            if snapshot.get("phase") == "finished":
                result["outcome"] = "victory"
                await _wait_pair(
                    players, {12755}, since=cast_time, predicate=same_fight
                )
                break

        turn_sent = await player.peer.send(
            12403, struct.pack(">qh", actor, snapshot["native_timeline_round"])
        )
        result["turn_ends_sent"] += 1
        boundaries = await _wait_pair(
            players, {12502}, since=turn_sent, predicate=same_fight
        )
        ended = decode_turn_boundary(boundaries[0][1], fight_id)
        if boundaries[0][1] != boundaries[1][1] or ended["actor_id"] != actor:
            raise ValueError("Duel players disagree on turn boundary")
        result["turn_boundaries_confirmed"] += 1
        pending = await _checkpoint(
            store,
            fight_id,
            lambda state: state["runtime"].get("awaiting_ack") is not None,
        )
        ack_turn = acknowledged_turn_for_boundary(pending, ended)
        acked = time.monotonic()
        await asyncio.gather(
            *(owner.peer.send(13510, struct.pack(">i", ack_turn)) for owner in players)
        )
        turns = await _wait_pair(players, {13482}, since=acked, predicate=same_fight)
        result["turn_ms"].append(
            round((max(row[2] for row in turns) - turn_sent) * 1000, 3)
        )
        await asyncio.sleep(min(0.75, max(0, deadline - time.monotonic())))

    if "outcome" not in result:
        await starter.peer.send(13952)
        await _checkpoint(
            store, fight_id, lambda state: state.get("phase") == "finished"
        )
        result["outcome"] = "timed_forfeit"
    return_sent = time.monotonic()
    await asyncio.gather(
        *(owner.peer.send(12925, struct.pack(">iB", fight_id, 0)) for owner in players)
    )
    result["stage"] = "return_sent"

    def same_map(_opcode, body):
        entity = ">BqBqiihqBBiihq"
        return (
            len(body) >= 2 + struct.calcsize(entity)
            and struct.unpack_from(">H", body)[0] == struct.calcsize(entity)
            and struct.unpack_from(entity, body, 2)[7] == map_id
        )

    returned = await _wait_pair(players, {13974}, since=return_sent, predicate=same_map)
    result["return_ms"] = round(
        (max(frame[2] for frame in returned) - return_sent) * 1000, 3
    )
    result["returned"] = True
    result["stage"] = "return_confirmed"


async def run_fights(players, duration, *, store, map_id, evidence=None):
    """Run simultaneous native friendly duels and retain partial evidence."""
    deadline = time.monotonic() + duration

    async def run_pair(pair, result):
        try:
            await _play_duel(store, pair, map_id, deadline, result)
        except asyncio.CancelledError:
            result["interrupted"] = True
            raise
        except Exception as error:
            result["error"] = f"{type(error).__name__}: {error}"

    pairs = [players[index : index + 2] for index in range(0, len(players) - 1, 2)]
    evidence = {"kind": "native_duel"} if evidence is None else evidence
    evidence["duels"] = [
        {
            "player_ids": [player.character_id for player in pair],
            "stage": "scheduled",
            "casts_sent": 0,
            "damage": 0,
            "cast_ms": [],
            "cast_rejections": [],
            "turn_ends_sent": 0,
            "turn_boundaries_confirmed": 0,
            "turn_ms": [],
        }
        for pair in pairs
    ]
    await asyncio.gather(
        *(run_pair(pair, row) for pair, row in zip(pairs, evidence["duels"]))
    )
    return evidence


def run_dungeon(store, route_key, phase):
    """Exercise the ordinary two-player private instance of the native route."""
    from candidate_dungeon_socket_smoke import run_native_dungeon

    started = time.monotonic()
    evidence = run_native_dungeon(store, route_key, phase)
    evidence["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
    return evidence


def main():
    import argparse
    import json
    import os

    from psycopg.conninfo import conninfo_to_dict
    from wakfu_server.store import Store

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dungeon", required=True)
    parser.add_argument("--phase", choices=("entry", "full"), default="full")
    args = parser.parse_args()
    dsn = os.environ["WAKFU_DATABASE_URL"]
    database = conninfo_to_dict(dsn)
    if database.get("host") not in {"postgres", "127.0.0.1", "localhost"} or not (
        database.get("dbname", "").startswith("wakemu_candidate_smoke_")
        or database.get("dbname") == os.environ.get("WAKFU_CONCURRENCY_LOCAL_DATABASE")
    ):
        raise ValueError("Set the explicitly selected local concurrency database")
    store = Store(dsn, password_file=os.environ["WAKFU_DATABASE_PASSWORD_FILE"])
    try:
        print(json.dumps(run_dungeon(store, args.dungeon, args.phase)), flush=True)
    finally:
        store.close()


if __name__ == "__main__":
    main()
