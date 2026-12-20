"""Durable dungeon broadcasts use the real World gates and native bindings."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wakfu_server.dungeon_optional_encounters import publish_native_scene
from wakfu_server.world import World


class DungeonSceneDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.writes = []
        self.world = World(
            lambda actor: b"actor",
            lambda identity: b"remove",
            lambda peer, opcode, data: self.writes.append((peer, opcode, data)),
        )
        self.peer = SimpleNamespace(write_lock=RLock(), shutdown=Mock())
        self.actor = dict(
            id=10,
            account_id=1,
            map_id=1134,
            instance_id=11,
            x=1,
            y=1,
            z=0,
            direction=2,
        )
        self.world.join("current", self.peer, self.actor)

    def publish(self):
        return publish_native_scene(self.world, 1134, 11, 12608, b"scene")

    def test_peer_gate_wait_does_not_block_ordinary_route_or_membership(self):
        # A different joining peer makes the ordinary route consult World.lock.
        self.world._bind_peer({"binding_id": 999}, object())
        waiting = Event()
        gate = self.peer.write_lock

        class ObservedGate:
            def __enter__(self):
                waiting.set()
                if not gate.acquire(timeout=2):
                    raise TimeoutError("Peer gate remained blocked")

            def __exit__(self, *args):
                gate.release()

        self.peer.write_lock = ObservedGate()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with gate:
                scene = pool.submit(self.publish)
                self.assertTrue(waiting.wait(1))
                self.assertTrue(self.world._send(self.peer, 3, b"ordinary"))
            self.assertTrue(scene.result(2))
        self.assertEqual(
            self.writes, [(self.peer, 3, b"ordinary"), (self.peer, 12608, b"scene")]
        )

    def test_rejoin_same_socket_and_lease_invalidates_old_capture(self):
        # A fresh binding can reuse all of the apparent routing fields.
        class Rejoin:
            def __enter__(gate):
                self.peer.write_lock = RLock()
                self.world.leave(10, "current")
                self.world.join("current", self.peer, self.actor)

            def __exit__(gate, *args):
                pass

        self.peer.write_lock = Rejoin()
        self.assertFalse(self.publish())
        self.assertFalse(self.writes)
        self.assertTrue(self.publish())
        self.assertEqual(self.writes, [(self.peer, 12608, b"scene")])

    def test_empty_or_joining_scene_waits_for_commit_and_retry(self):
        self.world.leave(10, "current")
        self.assertFalse(self.publish())
        prepared = self.world.native.call(
            "world.join_prepare",
            generation="next",
            peer_id=id(self.peer),
            character=self.actor,
        )
        self.world._bind_peer(prepared["row"], self.peer)
        self.world.native.call("world.join_ready", token=prepared["token"])
        binding = prepared["row"]["binding_id"]
        self.assertFalse(self.publish())
        self.assertEqual(self.world._pending_output[binding], [[], 0, False])
        self.assertFalse(self.writes)
        self.world.native.call("world.join_commit", token=prepared["token"])
        self.world._pending_output.pop(binding)
        self.assertTrue(self.publish())
        self.assertEqual(self.writes, [(self.peer, 12608, b"scene")])

    def test_failure_retains_event_and_other_recipients_are_attempted(self):
        second = SimpleNamespace(write_lock=RLock())
        self.world.join("b", second, dict(self.actor, id=11, account_id=2))
        self.world.join(
            "c", object(), dict(self.actor, id=12, account_id=3, instance_id=12)
        )
        self.writes.clear()

        def send(peer, opcode, data):
            if peer is self.peer:
                raise BrokenPipeError()
            self.writes.append((peer, opcode, data))

        self.world.deliver = send
        self.assertFalse(self.publish())
        self.peer.shutdown.assert_called_once_with(2)
        self.assertEqual(self.writes, [(second, 12608, b"scene")])
