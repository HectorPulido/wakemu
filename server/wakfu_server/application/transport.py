"""Socket publication ordering and native write acknowledgements."""

import threading


class AbortedNativeReturn:
    def __init__(self, owner, shared):
        self.owner, self.shared = owner, shared
        self.acknowledged = self.world_returned = False
        self.command = self.callback_flag = None

    def require(self, account_id, generation, character_id):
        owner = self.owner
        if (
            (owner.account_id, owner.generation, owner.character_id)
            != (account_id, generation, character_id)
            or self.shared.participants.get(account_id) != owner
            or character_id
            not in (getattr(self.shared, "publication_recovery_aborted", None) or {})
        ):
            raise ValueError("Aborted native return lost its selected owner")

    def packets(self):
        from copy import copy
        from wakfu_server.combat_abandon import _terminal_packets, placement_runtime

        actor = self.shared.fight.actors.get(self.owner.character_id)
        if (
            actor is None
            or not actor.controlled
            or actor.owner_id != self.owner.account_id
        ):
            raise ValueError("Aborted native return has no owned participant")
        runtime = copy(placement_runtime(self.shared.fight, self.shared.runtime))
        # This codec only reads the original roster/counters. Durable abort,
        # health, grants and the authoritative winner are never changed here.
        if getattr(self.shared, "settlement_ready", False):
            from wakfu_server.combat_results import terminal_event

            packets = [terminal_event(runtime), runtime._flush()]
        else:
            packets = _terminal_packets(runtime, actor.team)
        # Original cvF.eIl -> buH.W -> kv selects the second UID list;
        # aUH emits its negated membership flag for the actual local actor.
        # Company members on the same native team have the same membership.
        import struct

        body = packets[0][1]
        second = 14 + 8 * body[13]
        count = body[second]
        ids = struct.unpack_from(">" + "q" * count, body, second + 1)
        self.callback_flag = self.owner.character_id not in ids
        return packets

    def acknowledge(self, body):
        from wakfu_server.combat_results import continuation

        if (
            self.callback_flag is None
            or continuation(self.shared.fight.id, body) != self.callback_flag
        ):
            raise ValueError("Aborted native return has a foreign native callback flag")
        self.acknowledged = True


RESOURCE_OPCODES = frozenset({13135, 12782})
MAX_PENDING_MOVEMENTS = 256


def written_fight_id(data, fight_id, *, resource_counts=None):
    """Observe the frames that survived publication and reached the socket."""
    import struct

    offset = 0
    while offset < len(data):
        length, opcode = struct.unpack_from(">IH", data, offset)
        if length < 6 or offset + length > len(data):
            raise ValueError("Invalid actually written combat frame")
        if opcode == 12847:
            fight_id = struct.unpack_from(">i", data, offset + 6)[0]
        elif resource_counts is not None and opcode in (13135, 12782):
            resource_counts[opcode] = resource_counts.get(opcode, 0) + 1
            resource_counts["bytes"] = resource_counts.get("bytes", 0) + length - 6
        offset += length
    return fight_id


class Connection:
    """Serialize frames sent by the receiver and other players' workers."""

    def __init__(self, socket, *, runtime):
        self.runtime = runtime
        self.socket = socket
        self.write_lock = threading.RLock()
        self.world_disconnected = False
        self.item_spell_uids = set()
        from wakfu_server.combat_instance_publication import InstancePublicationTracker
        from wakfu_server.combat_external_markers import MarkerPublications

        self.instance_publications = InstancePublicationTracker()
        self.native_fight_id = None
        self.marker_publications = MarkerPublications()
        self.native_instance_scope = lambda: None
        self.interactive_publication = None
        self.interactive_scope = lambda: None
        self.interactive_trace = []
        self.ranch_scene_refresh = None
        self._movement_inbox_lock = threading.Lock()
        self._pending_movements = []
        self._movement_scheduled = False

    def __getattr__(self, name):
        return getattr(self.socket, name)

    def end_world_delivery(self):
        # Fence the TLS close against an in-flight World membership write.
        with self.write_lock:
            self.world_disconnected = True

    def queue_movement(self, frame, schedule, on_sent):
        """Keep the exact movement in the socket's ordered outgoing stream."""
        if self.try_queue_movement(frame, schedule, on_sent):
            return
        self.sendall(b"")
        if not self.try_queue_movement(frame, schedule, on_sent):
            self.sendall(frame)
            on_sent()

    def try_queue_movement(self, frame, schedule, on_sent):
        """Enqueue without taking the socket write gate or doing network I/O."""
        with self._movement_inbox_lock:
            if len(self._pending_movements) >= MAX_PENDING_MOVEMENTS:
                return False
            self._pending_movements.append((frame, on_sent))
            if self._movement_scheduled:
                return True
            self._movement_scheduled = True
            try:
                schedule(self._drain_movements)
            except RuntimeError:
                self._pending_movements.pop()
                self._movement_scheduled = False
                return False
            return True

    def _drain_movements(self):
        try:
            self.sendall(b"", _movement_drain=True)
        except OSError as error:
            self.runtime.record(
                event="world_movement_delivery_failed",
                target_connection_id=getattr(self, "trace_id", None),
                reason=type(error).__name__,
            )
            try:
                self.shutdown(2)
            except OSError:
                pass

    def sendall(self, data, *, _movement_drain=False):
        resources = {}
        with self.runtime.PROFILER.span("network.send_lock"):
            self.write_lock.acquire()
        try:
            with self._movement_inbox_lock:
                if _movement_drain:
                    self._movement_scheduled = False
                    if not self._pending_movements:
                        return
                movements, self._pending_movements = self._pending_movements, []
            if movements:
                data = b"".join(frame for frame, _ in movements) + data
            publication_scope = self.native_instance_scope()
            if self.interactive_publication is not None:
                self.interactive_trace.clear()
                data = self.interactive_publication.transform(
                    data, self.interactive_scope()
                )
            with self.runtime.PROFILER.span("network.send"):
                if data:
                    self.socket.sendall(data)
            self.instance_publications.after_write(data, publication_scope)
            self.marker_publications.after_write(data, publication_scope)
            self.native_fight_id = written_fight_id(
                data, self.native_fight_id, resource_counts=resources
            )
            for event in self.interactive_trace:
                self.runtime.record(event="interactive_wire_publication", **event)
        except BaseException:
            self.instance_publications.invalidate()
            self.marker_publications.reset(None)
            if self.interactive_publication is not None:
                self.interactive_publication.clear()
            raise
        finally:
            self.interactive_trace.clear()
            self.write_lock.release()
        for _, on_sent in movements:
            on_sent()
        if resources:
            self.runtime.record(
                event="resource_wire_write",
                service="world",
                direction="out",
                target_connection_id=getattr(self, "trace_id", None),
                appearances=resources.get(13135, 0),
                stages=resources.get(12782, 0),
                bytes=resources["bytes"],
            )
