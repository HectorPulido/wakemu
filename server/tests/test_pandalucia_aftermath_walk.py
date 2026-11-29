"""Check day/night, phase and committed ownership for one native statue edge."""

from contextlib import nullcontext
import unittest
from unittest.mock import Mock, patch

from wakfu_server import pandalucia_aftermath_walk as statue, world_clock


class StatueWalkTest(unittest.TestCase):
    def setUp(self):
        self.before, self.inside, self.other_inside = ((1, 1, 0), (2, 1, 0), (3, 1, 0))
        footprint = patch.object(
            statue, "footprint", return_value={self.inside, self.other_inside}
        )
        footprint.start()
        self.addCleanup(footprint.stop)

    def test_exact_geometry_edge(self):
        self.assertIsNone(statue.ending([self.inside]))
        self.assertIsNone(statue.ending([self.inside, self.other_inside]))
        self.assertIsNone(statue.ending([self.inside, self.before]))
        self.assertEqual(statue.ending([self.before, self.inside]), self.inside)

    def test_crossing_can_finish_beyond_the_footprint(self):
        self.assertEqual(
            statue.ending([self.before, self.inside, self.before]), self.before
        )

    def test_clock_gate_and_replay(self):
        store, db = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        owner = dict(
            id=369, map_id=1252, instance_id=0, **dict(zip("xyz", self.inside))
        )
        phase = dict(running={4662}, objectives={9590})
        store.character.return_value = owner.copy()
        with (
            patch.object(statue, "_idle"),
            patch.object(statue.storage, "load_locked", return_value=phase),
            patch.object(
                statue.mission_toolkit, "settle", return_value=["settled"]
            ) as event,
            patch.object(
                world_clock, "current_time_ms", return_value=3_000_000
            ) as time,
        ):
            self.assertTrue(statue.settle(store, 1, 2, owner, self.inside))
            event.assert_not_called()
            time.return_value = 6_000_000
            phase["objectives"].clear()
            self.assertFalse(statue.settle(store, 1, 2, owner, self.inside))
            phase["objectives"].add(9590)
            store.character.return_value["instance_id"] = 99
            self.assertFalse(statue.settle(store, 1, 2, owner, self.inside))
            store.character.return_value["instance_id"] = 0
            self.assertFalse(statue.settle(store, 1, 2, owner, self.before))
            event.assert_not_called()
            self.assertEqual(
                statue.settle(store, 1, 2, owner, self.inside), ["settled"]
            )
            self.assertEqual(event.call_args.kwargs["kind"], "world_walk_checkpoint")
            self.assertEqual(event.call_args.kwargs["reference"], 32119)
            phase["objectives"].add(9597)
            self.assertFalse(statue.settle(store, 1, 2, owner, self.inside))
            event.assert_called_once()


if __name__ == "__main__":
    unittest.main()
