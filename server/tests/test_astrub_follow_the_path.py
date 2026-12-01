"""Exercise the level-25 audience and its authenticated port continuation."""

from contextlib import nullcontext
import sys
import unittest
from unittest.mock import Mock, patch

from wakfu_server import astrub_port_walk, quest_npc
from wakfu_server.achievements import conversation


class AstrubFollowThePathTest(unittest.TestCase):
    def test_bossowl_preserves_both_stages_and_original_continuation(self):
        document = quest_npc._reviewed_source()
        definitions, bindings = conversation.validate_rules(document)
        actor = next(
            item
            for item in document["placements"]
            if item["row"]["reference_id"] == 1709
        )
        state = {
            "running": [1676, 2676],
            "completed": [],
            "active": [1676, 2676],
            "active_periods": {},
            "active_unknown": [],
            "objectives": [],
        }
        for level, objectives, root in (
            (24, [], 2437),
            (25, [], 4125),
            (25, [3103], 2437),
            (25, [3103, 8330], 4131),
        ):
            with self.subTest(level=level, objectives=objectives):
                state["objectives"] = objectives
                self.assertEqual(
                    quest_npc._running_root(None, {"level": level}, actor, state), root
                )
        graph = {(node, choice): target for node, choice, target in actor["graph"]}
        self.assertEqual(graph[(4125, 10304)], 4126)
        self.assertEqual(graph[(4126, 10306)], 4127)
        self.assertEqual(graph[(4127, 10307)], 0)
        self.assertEqual(bindings[(1709, 149, 4125, 10304)].objective_id, 3103)
        self.assertEqual(definitions[1676]["cjK"][0]["ckl"], [4500])

    def test_port_approach_requires_a_real_crossing_at_the_deck_elevation(self):
        self.assertTrue(astrub_port_walk.entered_port([(96, 6, 3), (95, 6, 6)]))
        self.assertFalse(astrub_port_walk.entered_port([(95, 6, 6)]))
        self.assertFalse(astrub_port_walk.entered_port([(96, 5, -2), (95, 5, 6)]))
        self.assertFalse(astrub_port_walk.entered_port([(95, 6, 0), (95, 5, 0)]))

    def test_only_owned_committed_pending_objective_settles_once(self):
        store, db = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        owner = dict(id=391, map_id=527, instance_id=0, level=25, x=95, y=6, z=6)
        store.character.return_value = owner
        phase = dict(running=[1676], objectives=[])
        target = (95, 6, 6)
        settle = astrub_port_walk.settle
        with (
            patch.dict(sys.modules, {"wakfu_server.simple_item_actions": Mock()}),
            patch.object(astrub_port_walk.storage, "load_locked", return_value=phase),
            patch.object(
                astrub_port_walk.mission_toolkit, "settle", return_value=[b"journal"]
            ) as event,
        ):
            self.assertEqual(settle(store, 318, 1, 391, target), [])
            phase["objectives"].append(3103)
            self.assertEqual(settle(store, 318, 1, 391, (95, 4, 6)), [])
            owner["instance_id"] = 500
            self.assertEqual(settle(store, 318, 1, 391, target), [])
            owner["instance_id"] = 0
            owner["level"] = 24
            self.assertEqual(settle(store, 318, 1, 391, target), [])
            owner["level"] = 25
            self.assertEqual(settle(store, 318, 1, 391, target), [b"journal"])
            phase["objectives"].append(9406)
            self.assertEqual(settle(store, 318, 1, 391, target), [])
            event.assert_called_once_with(
                db,
                store,
                owner,
                token="astrub-port-walk:9406",
                kind="world_walk_checkpoint",
                reference=9406,
            )
            store.lock_character.assert_called_with(db, 318, 1, 391, selected=True)
