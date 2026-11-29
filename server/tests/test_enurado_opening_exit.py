"""Check the phase and movement guards for the local Enurado opening return."""

import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import mission_transport
from wakfu_server.achievements import storage

from wakfu_server import enurado_opening_exit as route

HERE = Path(__file__).resolve().parent


class ExitTests(TestCase):
    def setUp(self):
        self.store = MagicMock()
        self.current = dict(id=369, map_id=840, instance_id=0, x=-4, y=0, z=0)
        self.store.character.side_effect = lambda *_: dict(self.current)
        idle = patch("wakfu_server.simple_item_actions._idle")
        idle.start()
        self.addCleanup(idle.stop)

    def test_requires_both_real_trophy_receipt_and_1954(self):
        with (
            patch.object(storage, "load_locked") as journal,
            patch.object(mission_transport, "public_transition_locked") as transition,
        ):
            for objectives, running, completed in (
                ([], [1954], []),
                ([3965], [], []),
            ):
                journal.return_value = dict(
                    objectives=objectives, running=running, completed=completed
                )
                self.assertIsNone(route.settle(self.store, 293, 1, 369))
            journal.return_value = dict(objectives=[3965], running=[1954], completed=[])
            self.current["x"] = -3
            self.assertIsNone(route.settle(self.store, 293, 1, 369))
            self.current.update(x=-4, instance_id=321)
            self.assertIsNone(route.settle(self.store, 293, 1, 369))
            transition.assert_not_called()

    def test_transition_is_single_and_original_corridor_portal_is_untouched(self):
        def cross(_db, _store, _account, _generation, _source, destination):
            self.current.update(destination)
            return dict(self.current), []

        with (
            patch.object(
                storage,
                "load_locked",
                return_value=dict(objectives=[3965], running=[], completed=[1954]),
            ),
            patch.object(
                mission_transport, "public_transition_locked", side_effect=cross
            ) as transition,
        ):
            result = route.settle(self.store, 293, 1, 369)
            self.assertEqual(
                result[0],
                dict(id=369, map_id=838, instance_id=0, x=0, y=-1, z=0, direction=3),
            )
            self.assertIsNone(route.settle(self.store, 293, 1, 369))
            transition.assert_called_once()
        sources = (
            HERE.parent
            / "wakfu_server/maps/owned_story_profiles"
            / "pandora-frigost-approach-840.native.v1.json"
        )
        portal = json.loads(sources.read_text())["teleporters"]["22388"]
        self.assertEqual(
            [(row["destination_id"], row["map_id"]) for row in portal["destinations"]],
            [(1684, 841)],
        )
