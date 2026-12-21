"""Bounded persistent TCP request frames; no planner or game rules live here."""
import json
import math
import socket
import struct
import threading
import time

MAX_FRAME = 4 * 1024 * 1024


def _constant(value):
    raise ValueError("Non-finite JSON number")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def encode_frame(value, *, maximum=MAX_FRAME):
    body = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
    if not 0 < len(body) <= maximum:
        raise ValueError("Invalid AI frame size")
    return struct.pack("!I", len(body)) + body


def _request_frame(identity, endpoint, payload, *, maximum):
    """Encode the payload once and retain its exact size for transport metrics."""
    body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
    header = json.dumps(
        dict(id=identity, endpoint=endpoint), separators=(",", ":"), allow_nan=False
    ).encode()
    size = len(header) + len(b',"payload":') + len(body)
    if not 0 < size <= maximum:
        raise ValueError("Invalid AI frame size")
    return struct.pack("!I", size) + header[:-1] + b',"payload":' + body + b"}", len(
        body
    )


def _timeout(peer, deadline):
    timeout = deadline - time.monotonic()
    if timeout <= 0:
        raise TimeoutError("AI frame deadline reached")
    peer.settimeout(timeout)


def _read(peer, size, deadline):
    chunks = []
    while size:
        _timeout(peer, deadline)
        chunk = peer.recv(min(size, 65536))
        if not chunk:
            raise ConnectionError("Incomplete AI frame")
        chunks.append(chunk)
        size -= len(chunk)
    return b"".join(chunks)


def read_frame(peer, deadline, *, maximum=MAX_FRAME, timing=None):
    if timing is not None:
        started = time.perf_counter()
    size = struct.unpack("!I", _read(peer, 4, deadline))[0]
    if not 0 < size <= maximum:
        raise ValueError("Invalid AI frame size")
    if timing is not None:
        header = time.perf_counter()
    raw = _read(peer, size, deadline)
    if timing is not None:
        body = time.perf_counter()
    result = json.loads(raw, parse_constant=_constant, object_pairs_hook=_object)
    if timing is not None:
        timing.update(
            headerMs=(header - started) * 1000,
            bodyMs=(body - header) * 1000,
            decodeMs=(time.perf_counter() - body) * 1000,
        )
    return result


def write_frame(peer, value, deadline, *, maximum=MAX_FRAME):
    frame = encode_frame(value, maximum=maximum)
    _timeout(peer, deadline)
    peer.sendall(frame)
    if time.monotonic() >= deadline:
        raise TimeoutError("AI frame deadline reached")
    return len(frame)


class FramedClient:
    """One serial channel per owner; failures close it without replaying work."""

    def __init__(self, host, port, *, timeout=10, maximum=MAX_FRAME):
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 120
            or type(maximum) is not int
            or not 1 <= maximum <= MAX_FRAME
        ):
            raise ValueError("Invalid AI channel limits")
        self.address = (host, port)
        self.timeout, self.maximum = timeout, maximum
        self._peer = None
        self._sequence = 0
        self._lock = threading.Lock()
        self.tcp_opens = 0
        self.sent_payload_bytes = 0
        self.last_payload_bytes = 0
        self.last_geometry_reused = False
        self.last_timing = None
        self._geometry = None
        self._last_reply = 0.0

    def close(self):
        self._geometry = None
        self.last_timing = None
        peer, self._peer = self._peer, None
        if peer is not None:
            peer.close()

    def _with_geometry(self, payload, geometry):
        """Bind immutable topology to one acknowledged frame on this socket."""
        board, source = payload["board"], payload["source"]
        if board.get("portalEdges") or any(
            k in board for k in ("cells", "edges", "geometryRef", "rememberGeometry")
        ):
            raise ValueError("Ambiguous AI board geometry")
        matches = [
            row["cell"] for row in board["actors"] if row["id"] == source["actorId"]
        ]
        if (
            len(matches) != 1
            or type(matches[0]) is not int
            or not 0 <= matches[0] < len(geometry.cells)
        ):
            raise ValueError("Missing AI geometry origin")
        origin_z = geometry.cells[matches[0]][2]
        scope = (
            source["fightInstanceId"],
            source["fightId"],
            source["turnId"],
            source["actorId"],
            source["catalogRevision"],
            origin_z,
        )
        # The projection cache compares full terrain contents and directed
        # edges. A strong identity match never relies on a map ID or a hash.
        prior = self._geometry
        if prior is not None and prior[0] is geometry and prior[1] == scope:
            return dict(payload, board=dict(board, geometryRef=prior[2])), None
        self._geometry = None
        full = dict(
            board,
            cells=[dict(id=i, xyz=cell) for i, cell in enumerate(geometry.cells)],
            edges=geometry.encoded_edges,
            rememberGeometry=True,
        )
        return dict(payload, board=full), scope

    def request(self, endpoint, payload, *, deadline=None, geometry=None):
        if deadline is not None and (
            type(deadline) not in (int, float) or not math.isfinite(deadline)
        ):
            raise ValueError("Invalid AI channel deadline")
        deadline = min(
            float("inf") if deadline is None else deadline,
            time.monotonic() + self.timeout,
        )
        started = time.perf_counter()
        available = deadline - time.monotonic()
        if available <= 0 or not self._lock.acquire(timeout=available):
            raise TimeoutError("AI channel deadline reached")
        try:
            try:
                acquired = time.perf_counter()
                # The host expires an idle stream after fifteen seconds.
                if self._peer is not None and time.monotonic() - self._last_reply > 12:
                    self.close()
                if self._peer is None:
                    available = deadline - time.monotonic()
                    if available <= 0:
                        raise TimeoutError("AI channel deadline reached")
                    peer = socket.create_connection(self.address, timeout=available)
                    peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    self._peer = peer
                    self.tcp_opens += 1
                connected = time.perf_counter()
                self._sequence += 1
                identity = self._sequence
                scope = None
                if geometry is not None:
                    payload, scope = self._with_geometry(payload, geometry)
                else:
                    self._geometry = None
                frame, payload_size = _request_frame(
                    identity, endpoint, payload, maximum=self.maximum
                )
                self.last_geometry_reused = geometry is not None and scope is None
                self.last_payload_bytes = payload_size
                self.sent_payload_bytes += payload_size
                encoded = time.perf_counter()
                _timeout(self._peer, deadline)
                self._peer.sendall(frame)
                sent = time.perf_counter()
                if time.monotonic() >= deadline:
                    raise TimeoutError("AI frame deadline reached")
                timing = dict(
                    lockMs=(acquired - started) * 1000,
                    connectMs=(connected - acquired) * 1000,
                    encodeMs=(encoded - connected) * 1000,
                    sendMs=(sent - encoded) * 1000,
                )
                reply = read_frame(
                    self._peer, deadline, maximum=self.maximum, timing=timing
                )
                if time.monotonic() >= deadline:
                    raise TimeoutError("AI channel deadline reached")
                if (
                    not isinstance(reply, dict)
                    or set(reply) != {"id", "status", "payload"}
                    or type(reply["id"]) is not int
                    or reply["id"] != identity
                    or type(reply["status"]) is not int
                    or not 100 <= reply["status"] <= 599
                ):
                    raise ValueError("Foreign or malformed AI channel response")
                self._last_reply = time.monotonic()
                if reply["status"] == 200 and scope is not None:
                    body = reply["payload"]
                    receipt = body.get("geometryId") if isinstance(body, dict) else None
                    if type(receipt) is int and receipt == identity:
                        self._geometry = (geometry, scope, receipt)
                self.last_timing = timing
                return reply["status"], reply["payload"]
            except BaseException:
                self.close()
                raise
        finally:
            self._lock.release()
