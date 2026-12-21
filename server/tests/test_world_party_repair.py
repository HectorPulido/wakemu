"""Only successfully delivered rosters suppress periodic repairs."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from wakfu_server import party_wire
from wakfu_server.world import World


class WorldPartyRepairTests(unittest.TestCase):
    def test_partial_removal_and_periodic_roster_retry_send_each_departure_once(self):
        actor = dict(
            id=21,
            account_id=5,
            name="QA",
            map_id=527,
            instance_id=0,
            x=0,
            y=0,
            z=0,
            direction=0,
        )
        peer = SimpleNamespace(write_lock=threading.RLock(), shutdown=Mock())
        writer = Mock()
        world = World(lambda _: b"", lambda _: b"", writer)
        world.join("lease", peer, actor)
        party = (1 << 56) + 8
        version = (party, 4)
        members = [
            dict(
                id=i,
                name=f"QA{i}",
                association_id=i - 16,
                breed=8,
                portrait_variant=0,
                native_identity_flag=False,
                level=1,
                effective_level=1,
                hp=50,
                max_hp=50,
                dead=False,
                in_fight=False,
            )
            for i in range(21, 25)
        ]
        initial = party_wire.roster(party, 21, members)
        current = party_wire.roster(party, 21, members[:2])
        explicit = party_wire.removed(party, [24])
        missing = party_wire.removed(party, [23])

        def repair():
            return world.send_to(
                21, "lease", *current, periodic_party=True, party_version=version
            )

        self.assertTrue(world.send_to(21, "lease", *initial, party_version=version))
        self.assertTrue(world.send_to(21, "lease", *explicit))
        writer.side_effect = [None, BrokenPipeError()]
        self.assertFalse(repair())
        self.assertFalse(world.party_roster_delivered(21, "lease", version))
        writer.side_effect = None
        self.assertTrue(repair())
        self.assertTrue(world.party_roster_delivered(21, "lease", version))
        self.assertTrue(repair())
        self.assertEqual(
            writer.call_args_list,
            [
                call(peer, *initial),
                call(peer, *explicit),
                call(peer, *missing),
                call(peer, *current),
                call(peer, *current),
            ],
        )

    def test_binding_replaced_during_roster_write_cannot_acknowledge_delivery(self):
        actor = dict(
            id=21,
            account_id=5,
            name="QA",
            map_id=527,
            instance_id=0,
            x=0,
            y=0,
            z=0,
            direction=0,
        )
        peer = SimpleNamespace(write_lock=threading.RLock(), shutdown=Mock())
        replacement = SimpleNamespace(write_lock=threading.RLock(), shutdown=Mock())

        def write(recipient, opcode, body):
            if recipient is peer and opcode == 1184:
                world.join("lease", replacement, actor)

        world = World(lambda _: b"", lambda _: b"", write)
        world.join("lease", peer, actor)
        self.assertFalse(
            world.send_to(21, "lease", 1184, b"roster", party_version=(8, 1))
        )
        self.assertFalse(world.party_roster_delivered(21, "lease", (8, 1)))
        self.assertTrue(
            world.send_to(21, "lease", 1184, b"roster", party_version=(8, 1))
        )
        self.assertTrue(world.party_roster_delivered(21, "lease", (8, 1)))

    def test_late_bootstrap_requires_the_current_revision_and_successful_live_binding(
        self,
    ):
        actor = dict(
            id=21,
            account_id=5,
            name="QA",
            map_id=527,
            instance_id=0,
            x=0,
            y=0,
            z=0,
            direction=0,
        )
        peer = SimpleNamespace(write_lock=threading.RLock(), shutdown=Mock())
        writer = Mock()
        world = World(lambda _: b"", lambda _: b"", writer)
        world.join("lease", peer, actor)

        def delivered(revision):
            return world.party_roster_delivered(21, "lease", (8, revision))

        def send(revision, *, periodic=False):
            return world.send_to(
                21,
                "lease",
                1184,
                b"same",
                periodic_party=periodic,
                party_version=(8, revision),
            )

        self.assertTrue(send(1))
        self.assertTrue(delivered(1))
        self.assertFalse(delivered(2))
        self.assertFalse(world.party_roster_delivered(21, "lease", (9, 1)))
        self.assertTrue(send(2, periodic=True))
        writer.assert_called_once_with(peer, 1184, b"same")
        self.assertFalse(delivered(1))
        self.assertTrue(delivered(2))
        writer.side_effect = BrokenPipeError()
        self.assertFalse(send(3))
        self.assertFalse(delivered(2))
        self.assertFalse(delivered(3))
        writer.side_effect = None
        self.assertTrue(send(3))
        self.assertTrue(delivered(3))
        replacement = SimpleNamespace(write_lock=threading.RLock(), shutdown=Mock())
        world.join("lease", replacement, actor)
        self.assertFalse(delivered(3))
        self.assertTrue(send(3, periodic=True))
        writer.assert_called_with(replacement, 1184, b"same")
        self.assertTrue(delivered(3))

    def test_periodic_deduplication_is_scoped_to_the_live_binding(self):
        actor = dict(
            id=21,
            account_id=5,
            name="QA",
            map_id=527,
            instance_id=0,
            x=0,
            y=0,
            z=0,
            direction=0,
        )
        peer = SimpleNamespace(write_lock=threading.RLock(), shutdown=Mock())
        writer = Mock()
        world = World(lambda _: b"", lambda _: b"", writer)
        world.join("lease", peer, actor)

        def repair(body=b"one"):
            return world.send_to(21, "lease", 1184, body, periodic_party=True)

        self.assertTrue(world.send_to(21, "lease", 1184, b"one"))
        for _ in range(11):
            self.assertTrue(repair())
        writer.assert_called_once_with(peer, 1184, b"one")
        self.assertTrue(world.send_to(21, "lease", 1184, b"one"))
        self.assertTrue(repair(b"two"))
        self.assertTrue(repair(b"two"))
        self.assertEqual(writer.call_count, 3)
        self.assertTrue(world.send_to(21, "lease", 1049, b"removed"))
        self.assertTrue(repair(b"two"))
        self.assertEqual(writer.call_count, 5)

        # A failed explicit write must not leave an older success cached.
        writer.side_effect = BrokenPipeError()
        self.assertFalse(world.send_to(21, "lease", 1184, b"two"))
        writer.side_effect = None
        self.assertTrue(repair(b"two"))
        self.assertEqual(writer.call_count, 7)
        self.assertTrue(world.leave(21, "lease"))
        self.assertFalse(world._party_rosters)
        world.join("lease", peer, actor)
        self.assertTrue(repair(b"two"))
        self.assertEqual(writer.call_count, 8)
        replacement = SimpleNamespace(write_lock=threading.RLock(), shutdown=Mock())
        world.join("fresh", replacement, actor)
        self.assertFalse(repair(b"two"))
        self.assertTrue(world.send_to(21, "fresh", 1184, b"two", periodic_party=True))
        writer.assert_called_with(replacement, 1184, b"two")
