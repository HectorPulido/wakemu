"""An old generation collection is eligible only after a quiet TLS lifecycle."""

from contextlib import nullcontext
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock, patch

from wakfu_server import idle_collection
from wakfu_server.shutdown import Connections


class IdleCollectionTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.stopping = threading.Event()
        self.registry = Connections()
        self.profiler = Mock(span=Mock(return_value=nullcontext()))
        self.collector = Mock()
        self.collector.isenabled.return_value = True
        self.collector.get_threshold.return_value = (700, 10, 10)
        self.collector.get_count.return_value = (1, 0, 11)
        self.stats = [{}, {}, {"collections": 3}]
        self.collector.get_stats.return_value = self.stats
        self.enterContext(patch.object(idle_collection, "gc", self.collector))
        self.enterContext(
            patch(
                "wakfu_server.shutdown.time",
                SimpleNamespace(monotonic=lambda: self.now),
            )
        )
        self.maintenance = idle_collection.IdleCollection(
            self.registry, clock=lambda: self.now
        )

    def poll(self, now):
        self.now = now
        self.maintenance.poll(self.profiler, self.stopping)

    def disconnect(self):
        peer = object()
        self.registry.register(peer, None)
        self.registry.unregister(peer)

    def test_last_disconnect_quiet_period_cooldown_and_single_pass(self):
        self.poll(500)
        peer = object()
        self.registry.register(peer, None)
        self.disconnect()
        self.poll(600)
        self.registry.unregister(peer)
        self.poll(659)
        self.collector.collect.assert_not_called()
        self.poll(660)
        self.poll(670)
        self.disconnect()
        self.poll(959)
        self.collector.collect.assert_called_once_with(2)
        self.poll(960)
        self.poll(1800)
        self.assertEqual(self.collector.collect.call_count, 2)
        self.profiler.span.assert_called_with("maintenance.idle_gc")
        self.collector.disable.assert_not_called()
        self.collector.freeze.assert_not_called()

    def test_recent_automatic_collection_low_pressure_and_shutdown_defer(self):
        self.disconnect()
        self.stats[2]["collections"] += 1
        self.poll(70)
        self.poll(369)
        self.collector.get_count.return_value = (1, 10, 9)
        self.poll(370)
        self.collector.get_count.return_value = (1, 10, 11)
        self.collector.isenabled.return_value = False
        self.poll(400)
        self.collector.isenabled.return_value = True
        self.stopping.set()
        self.poll(450)
        self.stopping.clear()
        self.registry.drain()
        self.poll(500)
        self.collector.collect.assert_not_called()

    def test_handshake_cleanup_and_racing_reconnect_block_collection(self):
        self.disconnect()
        with patch.object(
            idle_collection.threading,
            "enumerate",
            return_value=[SimpleNamespace(name="wakfu-client-session")],
        ):
            self.poll(75)

        def reconnect():
            self.disconnect()
            return []

        with patch.object(
            idle_collection.threading, "enumerate", side_effect=reconnect
        ):
            self.poll(90)
        self.poll(149)
        self.collector.collect.assert_not_called()
        self.poll(150)
        self.collector.collect.assert_called_once_with(2)
