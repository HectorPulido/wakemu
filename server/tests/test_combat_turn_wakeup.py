"""The AI worker can wake one socket reader without touching game frames."""

import socket
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.application.network_delivery import CombatWakeup, NetworkDelivery
from wakfu_server.application.session_scheduler import SessionSchedulerMixin
from wakfu_server.combat_background_work import NATIVE_WORK, BackgroundDiagnostics
from wakfu_server.wakia_bridge.wakfu_ai.bridge import world_background


class CombatTurnWakeupTests(unittest.TestCase):
    def setUp(self):
        self.owner = SimpleNamespace(account_id=5, generation="lease", character_id=8)
        fight = SimpleNamespace(
            id=10, phase="active", current=SimpleNamespace(id=-2), turn_id=4
        )
        self.shared = SimpleNamespace(
            lock=threading.RLock(),
            sequence=13,
            fight=fight,
            runtime=SimpleNamespace(fight=fight, awaiting_ack=None, pending=False),
        )
        self.registry = SimpleNamespace(
            _member=Mock(), lookup=Mock(return_value=self.shared)
        )
        self.adapter = SimpleNamespace(registry=self.registry)
        self.wakeup = CombatWakeup(Mock())
        self.addCleanup(self.wakeup.close)
        self.delivery = NetworkDelivery(SimpleNamespace())
        self.addCleanup(self.delivery.close)

    def submit(self, result):
        jobs = []

        def submit(key, job):
            jobs.append(job)
            return result

        with patch.object(
            world_background, "effective_server_controlled", return_value=True
        ), patch.object(NATIVE_WORK, "status", return_value=None), patch.object(
            NATIVE_WORK, "submit", side_effect=submit
        ):
            status = world_background.schedule(
                self.shared,
                self.adapter,
                self.owner,
                None,
                None,
                {},
                {},
                BackgroundDiagnostics(),
                wakeup=self.wakeup,
            )
        self.assertEqual(status, result)
        return jobs[0]

    def test_partial_frame_completes_after_background_signal_without_idle(self):
        job = self.submit("submitted")
        sock, peer = socket.socketpair()
        self.addCleanup(sock.close)
        self.addCleanup(peer.close)
        sock.settimeout(1)
        peer.sendall(b"ab")
        seen = []

        def recv(size):
            data = sock.recv(size)
            seen.append(data)
            if len(seen) == 1:
                with patch.object(
                    world_background, "run_shared_turn", return_value=iter(())
                ):
                    job()
            return data

        self.wakeup.deliver.side_effect = lambda *_: peer.sendall(b"cd")
        conn = SimpleNamespace(
            fileno=sock.fileno,
            pending=lambda: False,
            combat_wakeup=self.wakeup,
            recv=recv,
        )
        idle = Mock(side_effect=AssertionError("unexpected idle"))
        self.assertEqual(self.delivery.receive(conn, 4, idle), b"abcd")
        self.assertEqual(seen, [b"ab", b"cd"])
        self.wakeup.deliver.assert_called_once_with(self.owner, self.shared)
        self.assertIsNone(self.wakeup.reader)
        self.assertTrue(job.signal.fileno() < 0)
        self.assertEqual(sock.gettimeout(), 1)

    def test_capacity_cancellation_and_decrypted_tls_bytes(self):
        self.submit("capacity")
        self.assertIsNone(self.wakeup.reader)
        job = self.submit("submitted")
        job.cancel()
        conn = SimpleNamespace(
            pending=lambda: True, combat_wakeup=self.wakeup, recv=lambda size: b"data"
        )
        self.assertEqual(self.delivery.receive(conn, 4), b"data")
        self.wakeup.deliver.assert_not_called()
        self.assertLess(job.signal.fileno(), 0)

    def test_progress_wakes_reader_before_completion_and_coalesces_pending_hints(self):
        job = self.submit("submitted")
        self.assertFalse(job.signal.getblocking())
        sock, peer = socket.socketpair()
        self.addCleanup(sock.close)
        self.addCleanup(peer.close)
        conn = SimpleNamespace(
            fileno=sock.fileno,
            pending=lambda: False,
            combat_wakeup=self.wakeup,
            recv=sock.recv,
        )
        first = threading.Event()
        delivered = []

        def publish(*args, notify_progress, **kwargs):
            yield [], {"action": {"type": "move"}}
            notify_progress()
            if not first.wait(3):
                return
            yield [], {"action": {"type": "cast"}}
            notify_progress()
            notify_progress()
            yield [], {"action": {"type": "end_turn"}}

        def drain(owner, shared):
            self.assertIs(owner, self.owner)
            self.assertIs(shared, self.shared)
            delivered.append(self.wakeup.reader is None)
            if len(delivered) == 1:
                first.set()
                worker.join(3)  # Let both hints and EOF arrive before reading.
                self.assertFalse(worker.is_alive())
            else:
                peer.sendall(b"ok")

        self.wakeup.deliver.side_effect = drain
        worker = threading.Thread(target=job)
        with patch.object(world_background, "run_shared_turn", side_effect=publish):
            worker.start()
            try:
                idle = Mock(side_effect=AssertionError("unexpected idle"))
                self.assertEqual(self.delivery.receive(conn, 2, idle), b"ok")
            finally:
                first.set()
                worker.join(3)
        self.assertEqual(delivered, [False, True])
        self.assertLess(job.signal.fileno(), 0)

    def test_rearmed_reader_ignores_late_worker_without_losing_new_signal(self):
        old = self.submit("submitted")
        self.addCleanup(old.signal.close)
        current = self.submit("submitted")
        self.addCleanup(current.signal.close)
        old.notify_progress()
        old.signal.close()
        with self.assertRaises(BlockingIOError):
            self.wakeup.reader.recv(1)
        current.notify_progress()
        self.wakeup.consume()
        self.wakeup.deliver.assert_called_once_with(self.owner, self.shared)
        self.assertIsNotNone(self.wakeup.reader)

    def test_only_current_owner_can_drain_and_never_advance_a_turn(self):
        session = SessionSchedulerMixin()
        session.runtime = SimpleNamespace(
            STOPPING=threading.Event(), COMBAT_SESSIONS=self.adapter
        )
        session.state = SimpleNamespace(
            account_id=5,
            generation="lease",
            character={"id": 8},
            loaded=True,
            combat_session=self.owner,
            fight=self.shared.fight,
            connection=SimpleNamespace(),
        )
        session.refresh_shared_combat = Mock(return_value=self.shared)
        session.drain_shared_combat = Mock()
        self.shared.runtime.awaiting_ack = 4
        session.state.generation = "other"
        session.deliver_background_turn(self.owner, self.shared)
        session.state.generation = "lease"
        self.registry._member.side_effect = ValueError("stale")
        session.deliver_background_turn(self.owner, self.shared)
        self.registry._member.side_effect = None
        self.registry.lookup.return_value = SimpleNamespace()
        session.deliver_background_turn(self.owner, self.shared)
        session.refresh_shared_combat.assert_not_called()
        self.registry.lookup.return_value = self.shared
        session.refresh_shared_combat.return_value = False
        session.deliver_background_turn(self.owner, self.shared)
        session.drain_shared_combat.assert_not_called()
        session.refresh_shared_combat.return_value = self.shared
        session.deliver_background_turn(self.owner, self.shared)
        session.drain_shared_combat.assert_called_once_with(blocking=False)
        self.assertEqual(self.shared.runtime.awaiting_ack, 4)
