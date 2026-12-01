"""Run authenticated, headless player load against the loopback Wakemu World."""

import argparse
import asyncio
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import random
import re
import secrets
import ssl
import stat
import string
import struct
import time

from protocol_codec import DIRECTIONS

LOOPBACK = "127.0.0.1"
HELD_OPCODES = {
    23,
    400,
    453,
    466,
    472,
    630,
    674,
    711,
    1072,
    12436,
    12502,
    12608,
    12613,
    12755,
    12847,
    13179,
    13482,
    13530,
    13652,
    13873,
    13974,
}
MAP_ANCHORS = {
    1384: (-99, -121, 0),  # Wabbit bridge approach
    527: (0, 32, 0),  # Astrub
    458: (0, 0, 0),  # Wild Estate
}
TLS = ssl.create_default_context()
TLS.check_hostname = False
TLS.verify_mode = ssl.CERT_NONE


def emit(kind, **data):
    print(json.dumps({"kind": kind, "at": time.time(), **data}), flush=True)


def native_text(value):
    raw = value.encode()
    return struct.pack(">I", len(raw)) + raw


class Peer:
    """Drain every TLS frame, retaining only relevant messages for scripted requests."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.history = defaultdict(lambda: deque(maxlen=64))
        self.waiters = []
        self.traffic = Counter()
        self.failure = None
        self.task = asyncio.create_task(self._read())

    @classmethod
    async def open(cls, port):
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(
                LOOPBACK, port, ssl=TLS, server_hostname="localhost"
            ),
            timeout=20,
        )
        return cls(reader, writer)

    async def _read(self):
        try:
            while True:
                size, opcode = struct.unpack(">IH", await self.reader.readexactly(6))
                if not 6 <= size <= 327670:
                    raise ValueError("Invalid server frame length")
                body = await self.reader.readexactly(size - 6)
                received = time.monotonic()
                self.traffic["frames"] += 1
                self.traffic["bytes"] += size
                frame = (opcode, body, received)
                for wanted, since, match, future in self.waiters:
                    if (
                        not future.done()
                        and opcode in wanted
                        and received >= since
                        and match(opcode, body)
                    ):
                        future.set_result(frame)
                        break
                else:
                    if opcode in HELD_OPCODES:
                        self.history[opcode].append(frame)
                # readexactly may return from an already-filled stream buffer.
                if self.traffic["frames"] % 64 == 0:
                    await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.failure = error
            for _, _, _, future in self.waiters:
                if not future.done():
                    future.set_exception(error)

    async def send(self, opcode, body=b""):
        if self.failure is not None:
            raise self.failure
        self.writer.write(struct.pack(">IBH", 7 + len(body), 3, opcode) + body)
        sent = time.monotonic()
        await self.writer.drain()
        return sent

    def receive(self, opcodes, *, since=None, predicate=None):
        wanted = {opcodes} if isinstance(opcodes, int) else frozenset(opcodes)
        since = float("-inf") if since is None else since
        match = predicate or (lambda opcode, body: True)
        future = asyncio.get_running_loop().create_future()
        if self.failure is not None:
            future.set_exception(self.failure)
            return future
        existing = sorted(
            (frame for opcode in wanted for frame in self.history.get(opcode, ())),
            key=lambda frame: frame[2],
        )
        for frame in existing:
            if frame[2] >= since and match(frame[0], frame[1]):
                self.history[frame[0]].remove(frame)
                future.set_result(frame)
                return future
        entry = (wanted, since, match, future)
        self.waiters.append(entry)
        future.add_done_callback(lambda _: self.waiters.remove(entry))
        return future

    async def wait(self, opcodes, timeout=25, *, since=None, predicate=None):
        future = self.receive(opcodes, since=since, predicate=predicate)
        try:
            return await asyncio.wait_for(future, timeout)
        except TimeoutError as error:
            raise TimeoutError(f"Missing native opcode {opcodes}") from error

    async def close(self):
        self.task.cancel()
        self.writer.close()
        try:
            await asyncio.wait_for(self.writer.wait_closed(), 2)
        except (OSError, TimeoutError):
            pass
        await asyncio.gather(self.task, return_exceptions=True)


def http_post(port, path, body):
    import urllib.request

    request = urllib.request.Request(
        f"http://{LOOPBACK}:{port}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


async def issue_ticket(port, token):
    from cryptography.hazmat.primitives.serialization import load_der_public_key
    from cryptography.hazmat.primitives.asymmetric.padding import PKCS1v15

    peer = await Peer.open(port)
    try:
        await peer.send(574)
        _, public, _ = await peer.wait(400)
        clear = public[:8] + bytes([len(token)]) + token.encode()
        encrypted = load_der_public_key(public[8:]).encrypt(clear, PKCS1v15())
        await peer.send(584, struct.pack(">I", len(encrypted)) + encrypted)
        await peer.wait(472)
        await peer.send(402)
        await peer.wait(453)
        await peer.send(575, struct.pack(">iB", 10, 0))
        _, body, _ = await peer.wait(466)
        if not body or body[0] != 0:
            raise ValueError("Dispatcher rejected realm selection")
        size = struct.unpack_from(">I", body, 1)[0]
        return body[5 : 5 + size].decode()
    finally:
        await peer.close()


@dataclass
class Player:
    index: int
    account_id: int
    character_id: int
    character_name: str
    username: str
    password: str = field(repr=False)
    position: tuple | None = None
    peer: Peer | None = None


def bootstrap_matches(body, player, map_id):
    entity = ">BqBqiihqBBiihq"
    if len(body) < 2 + struct.calcsize(entity):
        return False
    size = struct.unpack_from(">H", body)[0]
    if size != struct.calcsize(entity):
        return False
    row = struct.unpack_from(entity, body, 2)
    return row[7] == map_id and tuple(row[4:7]) == player.position


def starts_with_actor(body, identity):
    return len(body) >= 8 and struct.unpack_from(">q", body)[0] == identity


async def connect(args, player, map_id):
    started = time.monotonic()
    login = await asyncio.to_thread(
        http_post,
        args.http_port,
        "/login",
        {"username": player.username, "password": player.password},
    )
    if login["account"]["id"] != player.account_id:
        raise ValueError("Login returned a different owned account")
    ticket = await issue_ticket(args.dispatcher_port, login["game_token"])
    peer = await Peer.open(args.world_port)
    player.peer = peer
    try:
        await peer.send(426, native_text(ticket) + native_text("local-load-fixture"))
        await peer.wait(13873, timeout=60)
        await peer.send(
            23664,
            struct.pack(">q", player.character_id) + native_text(player.character_name),
        )
        await peer.wait(630, timeout=60)
        await peer.wait(711, timeout=60)
        since = time.monotonic()
        await peer.send(14689)
        await peer.wait(
            13974,
            timeout=60,
            predicate=lambda _, body: bootstrap_matches(body, player, map_id),
        )
        await peer.wait(
            12436,
            timeout=60,
            since=since,
            predicate=lambda _, body: starts_with_actor(body, player.character_id),
        )
        health_ready = time.monotonic()
        if args.readiness == "scene":
            # World handles a connection's requests in wire order. Its native
            # pong confirms 14689 returned and the preceding output was drained.
            nonce = secrets.token_bytes(8)
            ping_sent = await peer.send(33, nonce)
            await peer.wait(
                23,
                timeout=60,
                since=ping_sent,
                predicate=lambda _, body: body == b"\x01" + nonce,
            )
    except BaseException:
        await peer.close()
        player.peer = None
        raise
    return {
        "login_ms": (time.monotonic() - started) * 1000,
        "health_ms": (health_ready - started) * 1000,
    }


def name_suffix(number):
    return string.ascii_lowercase[number // 26] + string.ascii_lowercase[number % 26]


def provision(store, run_id, count):
    players = []
    for index in range(count):
        username = f"worldbench_{run_id}_{index:03d}"
        password = secrets.token_urlsafe(24)
        account = store.register(username, password)
        character = store.create_character(
            account["id"],
            f"Load {run_id} {name_suffix(index)}",
            breed=15,
            tutorial=False,
        )
        player = Player(
            index, account["id"], character["id"], character["name"], username, password
        )
        players.append(player)
        if len(players) in (1, 10, 25, 50, 75, 100):
            emit("provision", run_id=run_id, characters=len(players))
    return players


def _cohort_credentials(path, store, count, new_id):
    if path is None:
        return new_id, provision(store, new_id, count)
    private_root = (Path(__file__).resolve().parents[2] / ".runtime").resolve()
    path = path.absolute()
    if not path.parent.resolve().is_relative_to(private_root):
        raise ValueError("Benchmark credentials must be stored under .runtime")

    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not path.parent.resolve().is_relative_to(private_root):
            raise ValueError("Benchmark credentials must be stored under .runtime")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w") as target:
                players = provision(store, new_id, count)
                json.dump(
                    {
                        "cohort_id": new_id,
                        "owners": [
                            {
                                key: getattr(player, key)
                                for key in (
                                    "index",
                                    "account_id",
                                    "character_id",
                                    "character_name",
                                    "username",
                                    "password",
                                )
                            }
                            for player in players
                        ],
                    },
                    target,
                )
        except BaseException:
            path.unlink()
            raise
        return new_id, players

    with os.fdopen(fd) as source:
        info = os.fstat(source.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
            or info.st_size > 64 * 1024
        ):
            raise ValueError("Expected a private benchmark cohort file")
        saved = json.load(source)
    cohort_id = saved.get("cohort_id", "")
    if not re.fullmatch(r"[a-z]{8}", cohort_id):
        raise ValueError("Invalid benchmark cohort identity")
    players = [Player(**row) for row in saved["owners"][:count]]
    if len(players) != count or any(
        (player.index, player.username)
        != (index, f"worldbench_{cohort_id}_{index:03d}")
        for index, player in enumerate(players)
    ):
        raise ValueError("Invalid or undersized benchmark cohort")
    with store.connection() as db:
        owned = {
            (row["account_id"], row["character_id"], row["username"], row["name"])
            for row in db.execute(
                "SELECT a.id AS account_id,c.id AS character_id,a.username,c.name "
                "FROM accounts a JOIN characters c ON c.account_id=a.id "
                "WHERE a.id=ANY(%s) AND c.deleted_at IS NULL",
                ([player.account_id for player in players],),
            )
        }
        expected = {
            (
                player.account_id,
                player.character_id,
                player.username,
                player.character_name,
            )
            for player in players
        }
        if len(expected) != count or owned != expected:
            raise ValueError("Benchmark accounts no longer match their private cohort")
    return cohort_id, players


def exploration_route(map_id):
    from wakfu_server.combat_terrain import map_geometry

    geometry = map_geometry(map_id)
    directions = {(dx, dy): opcode for opcode, (_, dx, dy) in DIRECTIONS.items()}
    edges = {
        (tuple(start), tuple(end))
        for start, end in geometry["edges"]
        if (end[0] - start[0], end[1] - start[1]) in directions
        and -15 <= end[2] - start[2] <= 15
    }
    neighbors = defaultdict(list)
    for start, end in edges:
        if (end, start) in edges:
            neighbors[start].append(end)

    anchor = MAP_ANCHORS.get(map_id, (0, 0, 0))
    candidates = sorted(
        neighbors,
        key=lambda cell: (sum(abs(a - b) for a, b in zip(cell, anchor)), cell),
    )[:32]
    for start in candidates:
        previous, pending = {start: None}, deque([(start, 0)])
        fallback = None
        while pending:
            cell, depth = pending.popleft()
            if 8 <= depth <= 16:
                fallback = cell
                if (cell[0] // 18, cell[1] // 18) != (start[0] // 18, start[1] // 18):
                    break
            if depth < 16:
                for step in sorted(neighbors[cell]):
                    if step not in previous:
                        pending.append((step, depth + 1))
                        previous[step] = cell
        if fallback is not None:
            route = [fallback]
            while previous[route[-1]] is not None:
                route.append(previous[route[-1]])
            return tuple(reversed(route))
    raise ValueError(f"Map {map_id} has no suitable reversible route")


def place(store, run_id, players, map_id, route):
    with store.connection() as db:
        for pair in range(0, len(players), 2):
            for player, position in zip(players[pair : pair + 2], route[:2]):
                result = db.execute(
                    "UPDATE characters c SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s "
                    "FROM accounts a WHERE c.id=%s AND c.account_id=a.id AND a.id=%s "
                    "AND a.username=%s AND a.username LIKE %s RETURNING c.id",
                    (
                        map_id,
                        *position,
                        player.character_id,
                        player.account_id,
                        player.username,
                        f"worldbench_{run_id}_%",
                    ),
                ).fetchone()
                if result is None:
                    raise ValueError(
                        "Refusing to re-position a non-benchmark character"
                    )
                player.position = position


def current_scopes(store, players):
    with store.connection() as db:
        grouped = db.execute(
            "SELECT c.map_id,c.instance_id,count(*) AS peers FROM sessions s "
            "JOIN characters c ON c.id=s.character_id AND c.account_id=s.account_id "
            "WHERE s.account_id=ANY(%s) AND s.expires_at>clock_timestamp() "
            "GROUP BY c.map_id,c.instance_id ORDER BY c.map_id,c.instance_id",
            ([p.account_id for p in players],),
        ).fetchall()
    return [dict(row) for row in grouped]


async def wait_logout(store, players, run_id):
    deadline = time.monotonic() + 45
    while active := await asyncio.to_thread(current_scopes, store, players):
        if time.monotonic() >= deadline:
            emit("logout_timeout", run_id=run_id, scopes=active)
            raise TimeoutError("Benchmark sessions did not finish World logout")
        await asyncio.sleep(0.25)


def movement_body(start, steps):
    directions = {(dx, dy): identity for identity, (_, dx, dy) in DIRECTIONS.items()}
    packed = bytearray()
    x, y, z = start
    for xx, yy, zz in steps:
        packed.append((directions[xx - x, yy - y] << 5) | ((zz - z) & 31))
        x, y, z = xx, yy, zz
    return struct.pack(">iiihB", 0, *start, len(steps)) + packed


async def walk(player, observer, route, deadline, cadence, grace, result):
    randomizer = random.Random(player.index)
    await asyncio.sleep(randomizer.uniform(0, cadence))
    index = route.index(player.position)
    direction = 1
    while time.monotonic() < deadline and not player.peer.failure:
        start = time.monotonic()
        last = (len(route) - 1) if direction == 1 else 0
        stop = index + direction * min(abs(last - index), 4 + randomizer.randrange(3))
        if index == stop:
            direction *= -1
            continue
        steps = tuple(
            route[step]
            for step in range(index + direction, stop + direction, direction)
        )
        body = movement_body(route[index], steps)
        path = struct.pack(">q", player.character_id) + body[4:]
        seen = observer.peer.receive(
            13852, since=start, predicate=lambda _, raw: raw == path
        )
        rejected = player.peer.receive(
            13530,
            since=start,
            predicate=lambda _, raw: starts_with_actor(raw, player.character_id),
        )
        try:
            await player.peer.send(13331, body)
            result["sent"] += 1
            completed, _ = await asyncio.wait(
                (seen, rejected), timeout=5, return_when=asyncio.FIRST_COMPLETED
            )
            if not completed:
                result["deadline_misses"] += 1
                completed, _ = await asyncio.wait(
                    (seen, rejected), timeout=grace, return_when=asyncio.FIRST_COMPLETED
                )
            if seen in completed:
                _, _, received = seen.result()
                result["latencies"].append((received - start) * 1000)
                result["confirmed_after_window"] += received > deadline
                index, player.position = stop, route[stop]
            elif rejected in completed:
                _, response, _ = rejected.result()
                result["corrected"] += 1
                actual = struct.unpack_from(">iih", response, 8)
                if actual not in route:
                    break
                index, player.position = route.index(actual), actual
                direction = -direction
            else:
                # Unknown acceptance means the next start cannot be chosen
                # safely. Avoid retransmitting or inventing a new position.
                result["timeouts"] += 1
                break
        finally:
            for future in (seen, rejected):
                if not future.done():
                    future.cancel()
        next_move = min(deadline, start + cadence * randomizer.uniform(0.8, 1.2))
        await asyncio.sleep(max(0, next_move - time.monotonic()))


def sample(values):
    values = sorted(values)
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "p50_ms": round(values[math.ceil(len(values) * 0.50) - 1], 3),
        "p95_ms": round(values[math.ceil(len(values) * 0.95) - 1], 3),
        "p99_ms": round(values[math.ceil(len(values) * 0.99) - 1], 3),
        "max_ms": round(values[-1], 3),
    }


async def phase(args, store, run_id, cohort_id, players, map_id, route):
    if args.combat_fraction:
        from world_concurrency_fights import run_fights

    await wait_logout(store, players, run_id)
    emit("login_start", run_id=run_id, map_id=map_id, planned=len(players))
    await asyncio.to_thread(place, store, cohort_id, players, map_id, route)
    limit = asyncio.Semaphore(args.login_parallel)

    async def login(player):
        async with limit:
            return await connect(args, player, map_id)

    try:
        results = await asyncio.gather(
            *(login(player) for player in players), return_exceptions=True
        )
        connected = [
            player
            for player, result in zip(players, results)
            if not isinstance(result, BaseException)
        ]
        failed = Counter(
            f"{type(result).__name__}: {result}"
            for result in results
            if isinstance(result, BaseException)
        )
        ready = [result for result in results if not isinstance(result, BaseException)]
        metadata = {
            "run_id": run_id,
            "cohort_id": cohort_id,
            "map_id": map_id,
            "planned": len(players),
            "connected": len(connected),
            "character_ids": [p.character_id for p in connected],
        }
        if len(connected) < 2:
            emit("phase_skipped", **metadata, login_failures=dict(failed))
            return False
        if args.settle_seconds:
            emit("settle_start", **metadata, seconds=args.settle_seconds)
            await asyncio.sleep(args.settle_seconds)
        scopes_start = await asyncio.to_thread(current_scopes, store, connected)
        expected_scope = [{"map_id": map_id, "instance_id": 0, "peers": len(connected)}]
        if scopes_start != expected_scope:
            emit("phase_skipped", **metadata, scopes_start=scopes_start)
            return False
        fight_count = min(
            len(connected) - 2, max(2, int(len(connected) * args.combat_fraction))
        )
        fight_count -= fight_count % 2
        fighting = connected[:fight_count] if args.combat_fraction else []
        moving = connected[len(fighting) :]
        before = {p.character_id: p.peer.traffic.copy() for p in connected}
        emit(
            "phase_start",
            **metadata,
            login_ms=sample(result["login_ms"] for result in ready),
            health_ms=sample(result["health_ms"] for result in ready),
            readiness=args.readiness,
            login_failures=dict(failed),
            moving=len(moving),
            fighting=len(fighting),
            route=[route[0], route[-1]],
            route_cells=len(route),
            scopes_start=scopes_start,
        )
        deadline = time.monotonic() + args.seconds
        workload_deadline_at = time.time() + args.seconds
        combat = {"kind": "native_duel", "duels": []} if fighting else None
        fights = (
            asyncio.create_task(
                run_fights(
                    fighting, args.seconds, store=store, map_id=map_id, evidence=combat
                )
            )
            if fighting
            else None
        )
        movement = [
            {
                "sent": 0,
                "corrected": 0,
                "timeouts": 0,
                "deadline_misses": 0,
                "confirmed_after_window": 0,
                "latencies": [],
            }
            for _ in moving
        ]
        movement_outcomes = await asyncio.gather(
            *(
                walk(
                    p,
                    moving[(i + 1) % len(moving)],
                    route,
                    deadline,
                    args.cadence,
                    args.movement_grace,
                    movement[i],
                )
                for i, p in enumerate(moving)
            ),
            return_exceptions=True,
        )
        movement_stopped_at = time.time()
        if fights is not None:
            try:
                await asyncio.wait_for(
                    asyncio.shield(fights),
                    timeout=max(0, deadline + args.fight_grace - time.monotonic()),
                )
            except Exception as error:
                combat["error"] = (
                    "Combat observation grace expired"
                    if isinstance(error, TimeoutError)
                    else f"{type(error).__name__}: {error}"
                )
                fights.cancel()
                await asyncio.gather(fights, return_exceptions=True)
        movements = [latency for row in movement for latency in row["latencies"]]
        mover_results = [
            {
                "character_id": player.character_id,
                "sent": row["sent"],
                "confirmed": len(row["latencies"]),
                "corrected": row["corrected"],
                "unconfirmed": row["sent"] - len(row["latencies"]) - row["corrected"],
            }
            for player, row in zip(moving, movement)
        ]
        totals = Counter()
        for player in connected:
            totals.update(player.peer.traffic - before[player.character_id])
        scopes_end = await asyncio.to_thread(current_scopes, store, connected)
        peer_failures = sum(player.peer.failure is not None for player in connected)
        duels = combat["duels"] if combat is not None else ()
        complete_gameplay = (
            len(connected) == len(players)
            and scopes_end == expected_scope
            and not peer_failures
            and all(row["latencies"] for row in movement)
            and len(duels) == len(fighting) // 2
            and all(
                duel.get("started")
                and duel.get("damage", 0) > 0
                and duel.get("returned")
                for duel in duels
            )
        )
        emit(
            "phase_end",
            **metadata,
            mover_sessions=len(moving),
            mover_actors_confirmed=sum(row["confirmed"] > 0 for row in mover_results),
            mover_results=mover_results,
            fight_sessions=len(fighting),
            movement_ms=sample(movements),
            sent=sum(row["sent"] for row in movement),
            confirmed=len(movements),
            corrected=sum(row["corrected"] for row in movement),
            timeouts=sum(row["timeouts"] for row in movement),
            deadline_misses=sum(row["deadline_misses"] for row in movement),
            confirmed_after_window=sum(
                row["confirmed_after_window"] for row in movement
            ),
            movement_errors=[
                str(row) for row in movement_outcomes if isinstance(row, BaseException)
            ],
            peer_failures=peer_failures,
            complete_gameplay=complete_gameplay,
            movement_stopped_at=movement_stopped_at,
            workload_deadline_at=workload_deadline_at,
            scopes_end=scopes_end,
            **dict(totals),
            combat=combat,
        )
        return (
            complete_gameplay
            if args.require_complete_gameplay
            else (
                len(connected) == len(players)
                and bool(movements)
                and scopes_end == expected_scope
            )
        )
    finally:
        await asyncio.gather(
            *(player.peer.close() for player in players if player.peer is not None),
            return_exceptions=True,
        )
        for player in players:
            player.peer = None
        await wait_logout(store, players, run_id)


def parse_int_list(value):
    values = tuple(int(item) for item in value.split(","))
    if not values or len(values) != len(set(values)) or min(values) <= 0:
        raise argparse.ArgumentTypeError("Expected distinct positive integers")
    return values


async def run(args, store):
    run_id = "".join(secrets.choice(string.ascii_lowercase) for _ in range(8))
    emit(
        "run_start",
        run_id=run_id,
        ramps=args.ramps,
        maps=args.maps,
        seconds=args.seconds,
    )
    routes = {map_id: exploration_route(map_id) for map_id in args.maps}
    cohort_id, players = await asyncio.to_thread(
        _cohort_credentials, args.cohort_file, store, max(args.ramps), run_id
    )
    emit("cohort_ready", run_id=run_id, cohort_id=cohort_id, characters=len(players))
    successful = 0
    for map_id in args.maps:
        for count in args.ramps:
            successful += await phase(
                args, store, run_id, cohort_id, players[:count], map_id, routes[map_id]
            )
    expected = len(args.maps) * len(args.ramps)
    emit(
        "run_end", run_id=run_id, successful_phases=successful, expected_phases=expected
    )
    return successful == expected


def main():
    from wakfu_server.store import Store

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ramps", type=parse_int_list, default=(10, 25, 50, 100))
    parser.add_argument("--require-complete-gameplay", action="store_true")
    parser.add_argument("--maps", type=parse_int_list, default=(1384, 527, 458))
    parser.add_argument("--seconds", type=float, default=20)
    parser.add_argument("--settle-seconds", type=float, default=0)
    parser.add_argument("--readiness", choices=("scene", "health"), default="scene")
    parser.add_argument("--cohort-file", type=Path)
    parser.add_argument("--movement-grace", type=float, default=15)
    parser.add_argument("--fight-grace", type=float, default=25)
    parser.add_argument("--cadence", type=float, default=1.5)
    parser.add_argument("--combat-fraction", type=float, default=0.22)
    parser.add_argument("--login-parallel", type=int, default=8)
    parser.add_argument("--http-port", type=int, default=18081)
    parser.add_argument("--dispatcher-port", type=int, default=15558)
    parser.add_argument("--world-port", type=int, default=15556)
    parser.add_argument("--db-port", type=int, default=15432)
    parser.add_argument(
        "--password-file",
        type=Path,
        default=Path(".database/secrets/postgres-password"),
    )
    args = parser.parse_args()
    if (
        not 2 <= min(args.ramps) <= max(args.ramps) <= 100
        or not 2 <= args.seconds <= 120
        or not 0 <= args.settle_seconds <= 120
        or not 0 <= args.movement_grace <= 120
        or not 0 <= args.fight_grace <= 120
        or not 0.5 <= args.cadence <= args.seconds
        or not 0 <= args.combat_fraction <= 0.8
        or not 1 <= args.login_parallel <= 16
    ):
        parser.error("Invalid local benchmark bounds")
    database = f"host={LOOPBACK} port={args.db_port} dbname=wakemu_runtime user=wakemu"
    os.environ["WAKFU_DATABASE_URL"] = database
    os.environ["WAKFU_DATABASE_PASSWORD_FILE"] = str(args.password_file.resolve())
    store = Store(database, password_file=str(args.password_file))
    try:
        return 0 if asyncio.run(run(args, store)) else 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
