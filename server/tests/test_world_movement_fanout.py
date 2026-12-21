import unittest
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, call

from wakfu_server.spatial_native import NativeSpatialError
from wakfu_server.world import World


class WorldMovementFanoutTests(unittest.TestCase):
    def setUp(self):
        self.character = dict(
            id=9, account_id=1, map_id=527, instance_id=0, x=5, y=6, z=0, direction=2
        )
        self.peers = tuple(SimpleNamespace(write_lock=Lock()) for _ in range(3))
        self.rows = tuple(dict(binding_id=index) for index in range(3))
        self.events = []
        self.body = b"native movement"
        self.enqueue = Mock(side_effect=self.queue_fanout)
        native = SimpleNamespace(
            call=Mock(side_effect=self.native_call), bind_character=Mock()
        )
        self.world = World(
            None, None, self.deliver, queue_movement_fanout=self.enqueue, native=native
        )
        self.world.lock = Lock()
        for row, peer in zip(self.rows, self.peers):
            self.world._bind_peer(row, peer)
        self.world._pending_output.clear()

    def native_call(self, operation, **parameters):
        if operation == "world.get":
            return None
        if operation == "world.scope_acquire":
            return {"token": "scope"}
        if operation == "world.scope_release":
            self.events.append(("release",))
            return None
        if operation == "world.update":
            self.assertTrue(self.world.lock.locked())
            self.events.append(("update",))
            return {"account_id": 1, "character_id": 9, "generation": "lease"}
        if operation == "world.capture_bindings":
            self.assertTrue(self.world.lock.locked())
            self.assertEqual(
                parameters, dict(map_id=527, instance_id=0, exclude_character_id=9)
            )
            self.events.append(("capture",))
            return [row["binding_id"] for row in self.rows]
        if operation == "world.delivery_state":
            return {"pending": True}
        self.fail(f"Unexpected native operation {operation}")

    def queue_fanout(self, recipients, body):
        self.assertTrue(self.world.lock.locked())
        self.world.native.bind_character.assert_called_once_with(
            (1, "lease", 9), self.character, domain="world"
        )
        self.events.append(("enqueue", recipients, body))
        return recipients[1:]

    def deliver(self, peer, opcode, body):
        self.assertFalse(self.world.lock.locked())
        self.assertTrue(peer.write_lock.locked())
        self.events.append(("send", peer, opcode, body))

    def update(self, opcode=13852):
        self.world.update(
            "lease", self.character, opcode, self.body, include_sender=False
        )

    def test_movement_enqueues_captured_recipients_before_releasing_native_scope(self):
        self.update()

        self.enqueue.assert_called_once_with(self.peers, self.body)
        self.assertEqual(
            self.events,
            [
                ("update",),
                ("capture",),
                ("enqueue", self.peers, self.body),
                ("release",),
                *(("send", peer, 13852, self.body) for peer in self.peers[1:]),
            ],
        )

    def test_pending_peer_keeps_replay_while_committed_peers_use_bulk_enqueue(self):
        binding = self.rows[0]["binding_id"]
        self.world._pending_output[binding] = [[], 0, False]

        self.update()

        self.enqueue.assert_called_once_with(self.peers[1:], self.body)
        self.assertEqual(
            self.world._pending_output[binding],
            [[(((13852, self.body),), True)], len(self.body), False],
        )
        self.assertEqual(
            self.events,
            [
                ("update",),
                ("capture",),
                ("enqueue", self.peers[1:], self.body),
                ("release",),
                ("send", self.peers[2], 13852, self.body),
            ],
        )

    def test_draining_and_rejected_peers_keep_captured_fallback_order(self):
        self.world._draining.add(id(self.peers[1]))
        self.enqueue.side_effect = None
        self.enqueue.return_value = (self.peers[0], self.peers[2])

        self.update()

        self.enqueue.assert_called_once_with((self.peers[0], self.peers[2]), self.body)
        self.assertEqual(
            self.events,
            [
                ("update",),
                ("capture",),
                ("release",),
                *(("send", peer, 13852, self.body) for peer in self.peers),
            ],
        )

    def test_uncaptured_pending_peer_does_not_change_committed_fanout(self):
        self.world._bind_peer({"binding_id": 40}, object())

        self.update()

        self.enqueue.assert_called_once_with(self.peers, self.body)
        self.assertEqual(self.events[-1], ("send", self.peers[2], 13852, self.body))

    def test_other_opcodes_skip_bulk_enqueue(self):
        self.update(12847)

        self.enqueue.assert_not_called()
        self.assertEqual(
            self.events,
            [
                ("update",),
                ("capture",),
                ("release",),
                *(("send", peer, 12847, self.body) for peer in self.peers),
            ],
        )

    def test_only_missing_operation_on_older_native_engines_uses_rows(self):
        query = self.world.native.call
        query.side_effect = [
            NativeSpatialError("invalid", "Invalid spatial scope"),
            NativeSpatialError(
                "invalid", "Unknown native world operation: world.capture_bindings"
            ),
            self.rows,
            self.rows[::-1],
        ]
        params = dict(map_id=527, instance_id=0, exclude_sessions=[[7, "lease"]])
        with self.world.lock:
            with self.assertRaisesRegex(NativeSpatialError, "Invalid spatial scope"):
                self.world._capture_peers(**params)
            self.assertEqual(self.world._capture_peers(**params), self.peers)
            self.assertEqual(self.world._capture_peers(**params), self.peers[::-1])
        self.assertEqual(
            query.call_args_list,
            [
                call("world.capture_bindings", **params),
                call("world.capture_bindings", **params),
                call("world.capture", **params),
                call("world.capture", **params),
            ],
        )
