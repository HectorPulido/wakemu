"""World membership broadcasts during overlapping disconnects."""

import errno
import socket
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.application.session import Session
from wakfu_server.application.transport import Connection
from wakfu_server.world import World


class WorldDepartureTests(unittest.TestCase):
    def setUp(self):
        self.writes = []
        self.failure = Mock()
        self.world = World(
            lambda actor: b"spawn",
            lambda identity: bytes([identity]),
            lambda peer, opcode, data: self.writes.append((peer, opcode, data)),
            delivery_failure=self.failure,
        )
        self.join(1, object())

    def join(self, identity, peer):
        actor = dict(
            id=identity,
            account_id=identity,
            map_id=4,
            instance_id=5,
            x=0,
            y=0,
            z=0,
            direction=0,
        )
        self.world.join(str(identity), peer, actor)

    def test_socket_exit_precedes_logout_barriers_and_other_players_still_receive(self):
        raw, remote = socket.socketpair()
        self.addCleanup(raw.close)
        self.addCleanup(remote.close)
        runtime = SimpleNamespace(world_static=Mock(), CONNECTIONS=Mock())
        runtime.CONNECTIONS.register.return_value = False
        closing = Connection(raw, runtime=runtime)
        runtime.Connection = lambda sock: closing
        survivor = object()
        self.join(2, closing)
        self.join(3, survivor)
        self.writes.clear()

        session = object.__new__(Session)
        session.runtime = runtime
        session.state = SimpleNamespace(
            service="world",
            connection_trace_id="exiting",
            raw=raw,
            context=SimpleNamespace(wrap_socket=lambda sock, **kwargs: sock),
        )
        # Pause logout after the socket context exits but before WORLD.leave.
        session.close = Mock()
        with patch("wakfu_server.custom_tasks.external.enabled", return_value=False):
            session.run()
        runtime.CONNECTIONS.register.assert_called_once()
        self.assertEqual(raw.fileno(), -1)
        self.assertIn(2, self.world.players)
        self.assertTrue(self.world.leave(1, "1"))
        self.assertEqual(self.writes, [(survivor, 12304, b"\x01")])
        self.failure.assert_not_called()

    def test_replacement_while_waiting_for_socket_gate_invalidates_capture(self):
        peer = SimpleNamespace(write_lock=RLock())
        self.join(2, peer)
        self.writes.clear()

        class Rejoin:
            def __enter__(gate):
                peer.write_lock = RLock()
                self.world.leave(2, "2")
                self.join(2, peer)

            def __exit__(gate, *args):
                pass

        peer.write_lock = Rejoin()
        self.assertTrue(self.world.leave(1, "1"))
        self.assertEqual(self.writes, [])
        self.assertIn(2, self.world.players)

    def test_active_recipient_bad_descriptor_still_reports_failure_and_shuts_down(self):
        peer = SimpleNamespace(write_lock=RLock(), shutdown=Mock())
        self.join(2, peer)
        error = OSError(errno.EBADF, "bad descriptor")
        self.world.deliver = Mock(side_effect=error)
        self.assertTrue(self.world.leave(1, "1"))
        self.failure.assert_called_once_with(peer, 12304, error)
        peer.shutdown.assert_called_once_with(2)
