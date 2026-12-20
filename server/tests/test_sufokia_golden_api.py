"""Only a genuine eligible 4230 harvest can replace an ordinary Api."""

from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import quest_inventory, resource_collect
from wakfu_server.achievements import sufokia_golden_api as api
from wakfu_server.random_item_actions import PrivateDraw


class GoldenApiTests(TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = {"secret": b"x" * 32}
        self.owner = dict(id=19, account_id=44, map_id=1135, instance_id=0)
        self.tree = dict(
            resource_uid=9981, map_id=1135, instance_id=0, resource_reference=6, stage=5
        )
        self.action = resource_collect.action(6, 5, 1645)
        self.state = dict(running={4230}, objectives={8732})
        self.profile = dict(
            id="sufokia-golden-api-4230",
            bindings=[dict(quest_id=4230, objective_id=8733)],
        )
        self.locked = self.enterContext(
            patch.object(api.storage, "load_locked", return_value=self.state)
        )
        self.active = self.enterContext(
            patch.object(
                api.mission_toolkit,
                "_event_profiles",
                return_value=[(self.profile, {})],
            )
        )

    def draw(self, token="same-occupation"):
        return api.selected(self.db, self.owner, self.tree, self.action, token)

    def test_weighted_quest_item_requires_real_eligible_ownership_and_publication(self):
        self.assertIn(api.GOLDEN_API, quest_inventory.REFERENCES)
        with patch.object(PrivateDraw, "randbelow", return_value=0) as draw:
            for row, key, value in (
                (self.tree, "map_id", 1134),
                (self.tree, "instance_id", 91),
                (self.tree, "resource_reference", 7),
                (self.tree, "stage", 3),
                (self.owner, "map_id", 1134),
                (self.owner, "instance_id", 91),
                (self.action, "action_id", 0),
                (self.action, "product_references", [1734]),
            ):
                with self.subTest(key=key), patch.dict(row, {key: value}):
                    self.assertFalse(self.draw())
            self.locked.assert_not_called()
            for running, objectives in (
                (set(), {8732}),
                ({4230}, set()),
                ({4230}, {8732, 8733}),
            ):
                with patch.dict(self.state, running=running, objectives=objectives):
                    self.assertFalse(self.draw())
            self.active.assert_not_called()
            with patch.dict(
                self.profile, bindings=[dict(quest_id=4230, objective_id=8734)]
            ):
                self.assertFalse(self.draw())
            draw.assert_not_called()
            self.assertTrue(self.draw())
            draw.assert_called_once_with(11)
            draw.return_value = 1
            self.assertFalse(self.draw())

    def test_private_draw_is_stable_on_rollback(self):
        attempts = [f"server-occupation-{i}" for i in range(48)]
        draws = [self.draw(token) for token in attempts]
        self.assertEqual({False, True}, set(draws))
        self.assertEqual(draws, [self.draw(token) for token in attempts])
