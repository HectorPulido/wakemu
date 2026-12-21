"""Application domain helpers extracted from the World bootstrap."""

import select
import socket
import time
import struct
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from .transport import Connection, RESOURCE_OPCODES


class PendingSessionWork(Exception):
    """Yield an untouched frame boundary to already queued server work."""


class CombatWakeup:
    """A worker hints at progress with bytes and signals completion with EOF."""

    def __init__(self, deliver):
        self.deliver = deliver
        self.reader = self.owner = self.shared = None

    def arm(self, owner, shared):
        self.close()
        writer = None
        try:
            self.reader, writer = socket.socketpair()
            self.reader.setblocking(False)
            writer.setblocking(False)
        except OSError:
            # Ordinary idle delivery remains available under descriptor pressure.
            self.close()
            if writer is not None:
                writer.close()
            return None
        self.owner, self.shared = owner, shared
        return writer

    def consume(self):
        owner, shared = self.owner, self.shared
        # One drain handles all currently queued batches. Keep listening for
        # later publications until the worker closes this particular writer.
        try:
            while self.reader.recv(256):
                pass
        except BlockingIOError:
            pass
        except OSError:
            self.close()
        else:
            self.close()
        self.deliver(owner, shared)

    def close(self):
        if self.reader is not None:
            self.reader.close()
        self.reader = self.owner = self.shared = None


class NetworkDelivery:
    def __init__(self, runtime):
        self.runtime = runtime
        self._movement_workers = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="wakfu-movement"
        )

    def close(self):
        self._movement_workers.shutdown()

    def receive(self, connection, count, on_idle=None, *, pending_work=None):
        data = bytearray()
        idle_deadline = None
        while len(data) < count:
            # Only the next frame header opts in. Once any bytes have arrived,
            # finish that frame normally so queued actions cannot discard bytes.
            if not data and pending_work is not None and pending_work():
                raise PendingSessionWork()
            objectives_updates = getattr(connection, "objectives_updates", None)
            wakeup = getattr(connection, "combat_wakeup", None)
            signal = wakeup.reader if isinstance(wakeup, CombatWakeup) else None
            if (
                objectives_updates is not None
                or signal is not None
                or idle_deadline is not None
            ) and not connection.pending():
                readers = [connection]
                if objectives_updates is not None:
                    readers.append(objectives_updates.reader)
                if signal is not None:
                    readers.append(signal)
                    if idle_deadline is None:
                        idle_deadline = time.monotonic() + 1.0
                timeout = (
                    1.0
                    if idle_deadline is None
                    else max(0.0, idle_deadline - time.monotonic())
                )
                readable, _, _ = select.select(readers, (), (), timeout)
                if signal is not None and signal in readable:
                    wakeup.consume()
                dirty = (
                    objectives_updates is not None
                    and objectives_updates.reader in readable
                )
                if dirty:
                    objectives_updates.drain()
                if dirty or not readable:
                    idle_deadline = None
                    if on_idle is not None and not on_idle():
                        raise ValueError("Session expired or replaced")
                if connection not in readable:
                    continue
            idle_deadline = None
            try:
                chunk = connection.recv(count - len(data))
            except socket.timeout:
                if on_idle is None or not on_idle():
                    raise ValueError("Session expired or replaced")
                continue
            if not chunk:
                raise EOFError()
            data.extend(chunk)
        return bytes(data)

    def record_combat_wire_effect(self, connection, service, opcode, body):
        """Optionally log safe identity fields for outgoing native 12613 packets."""
        if not self.runtime.COMBAT_WIRE_TRACE or service != "world" or opcode != 12613:
            return
        try:
            from wakfu_server.combat_wire_diagnostics import (
                effect_application_metadata,
            )

            metadata = effect_application_metadata(opcode, body)
            if metadata is None:
                return
            self.runtime.record(
                event="combat_effect_wire",
                service=service,
                direction="out",
                target_connection_id=getattr(connection, "trace_id", None),
                **metadata,
            )
        except Exception:
            # Diagnostics run after the successful write and must never affect it.
            return

    def publish_item_spell_updates(self, connection, service, opcode, body):
        """Remember delivered native item spell additions."""
        if service != "world":
            return
        if opcode == 12503 and len(body) >= 8 and (len(body) - 8) % 14 == 0:
            seen = getattr(connection, "item_spell_uids", None)
            if seen is not None:
                for offset in range(8, len(body), 14):
                    seen.add(struct.unpack_from(">q", body, offset + 4)[0])
        if opcode == 13873 and len(body) >= 12 and body[:8] == struct.pack(">II", 1, 4):
            callback = getattr(connection, "account_item_spell_update", None)
            if callback is not None:
                callback()

    def record_delivery(self, connection, service, opcode, body, **trace):
        if opcode in RESOURCE_OPCODES and isinstance(connection, Connection):
            # The connection counts the successful post-publication frames.
            return
        self.runtime.record(
            service=service,
            direction="out",
            opcode=opcode,
            bytes=len(body),
            target_connection_id=getattr(connection, "trace_id", None),
            **trace,
        )
        self.runtime.record_combat_wire_effect(connection, service, opcode, body)
        self.runtime.publish_item_spell_updates(connection, service, opcode, body)

    def _movement_trace(self):
        trace = dict(
            request_id=None,
            connection_id=None,
            request_opcode=None,
            request_action=None,
        )
        trace.update(self.runtime.request_context())
        return trace

    def queue_movement_fanout(self, peers, body):
        """Buffer a single framed path for committed peers and return any fallbacks."""
        frame = struct.pack(">IH", 6 + len(body), 13852) + body
        trace = self._movement_trace()
        schedule = self._movement_workers.submit
        fallback = []
        for peer in peers:
            if not isinstance(peer, Connection) or not peer.try_queue_movement(
                frame,
                schedule,
                partial(self.record_delivery, peer, "world", 13852, body, **trace),
            ):
                fallback.append(peer)
        return tuple(fallback)

    def send(self, connection, service, opcode, body):
        if getattr(connection, "is_bot_peer", False):
            return
        frame = struct.pack(">IH", 6 + len(body), opcode) + body
        if (
            service == "world"
            and opcode == 13852
            and isinstance(connection, Connection)
        ):
            connection.queue_movement(
                frame,
                self._movement_workers.submit,
                partial(
                    self.record_delivery,
                    connection,
                    service,
                    opcode,
                    body,
                    **self._movement_trace(),
                ),
            )
            return
        write = lambda: connection.sendall(frame)
        if service == "world" and self.runtime.NATIVE_PLANTING_BONUS:
            self.runtime.PLANTING_BONUSES.deliver(connection, ((opcode, body),), write)
        else:
            write()
        self.record_delivery(connection, service, opcode, body)

    def send_batch(self, connection, service, packets):
        if getattr(connection, "is_bot_peer", False):
            return
        packets = tuple(packets)
        if not packets:
            return
        frames = []
        for opcode, body in packets:
            if type(opcode) is not int or not 0 <= opcode <= 0xFFFF:
                raise ValueError("Invalid pushed packet opcode")
            if not isinstance(body, bytes) or len(body) > 327670 - 6:
                raise ValueError("Invalid pushed packet body")
            frames.append(struct.pack(">IH", 6 + len(body), opcode) + body)
        # Connection.sendall holds one write lock for the entire ordered batch.
        write = lambda: connection.sendall(b"".join(frames))
        if service == "world" and self.runtime.NATIVE_PLANTING_BONUS:
            self.runtime.PLANTING_BONUSES.deliver(connection, packets, write)
        else:
            write()
        for opcode, body in packets:
            self.record_delivery(connection, service, opcode, body)
