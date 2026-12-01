from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import wabbit_royal_survey as survey
from wakfu_server.actor_approach import approach_path


class WabbitRoyalSurveyTests(TestCase):
    def setUp(self):
        self.geometry, exact = survey.exploration_geometry(survey.MAP)
        self.assertTrue(exact)
        self.first, self.second, self.third = survey.CHECKPOINTS
        self.receipts = {}
        self.journal = {"running": [], "completed": []}
        self.active = True
        self.owner = dict(map_id=survey.MAP, instance_id=0, level=120)
        self.db = Mock()
        self.db.execute.side_effect = self.query
        self.store = Mock()
        self.store.connection.side_effect = lambda: nullcontext(self.db)
        self.store.character.return_value = self.owner

    def query(self, statement, _parameters):
        one = (1,) if self.active else None
        rows = [
            {"event_key": key, "payload": payload}
            for key, payload in self.receipts.items()
        ]
        return SimpleNamespace(fetchone=lambda: one, fetchall=lambda: rows)

    def record(self, _db, owner, key, payload):
        self.assertEqual(owner, 31)
        self.assertEqual(payload["map_id"], survey.MAP)
        self.receipts[key] = payload
        return True

    def settle(self, _db, _store, _actual, reference):
        if reference == survey.PREDECESSOR:
            self.journal["running"] = [survey.QUEST]
        else:
            self.assertEqual(reference, survey.OBJECTIVE)
            self.journal["running"] = []
            self.journal["completed"] = [survey.QUEST]
        return [(-1, b"test")]

    def step(self, position, *, generation="current"):
        self.owner.update(zip("xyz", position))
        origin = self.geometry.incoming[position][0]
        return survey.record_landing(self.store, 7, generation, 31, (origin, position))

    def test_movement_off_survey_route_skips_occupation_queries(self):
        session = SimpleNamespace(
            state=SimpleNamespace(character=self.owner),
            runtime=Mock(),
            environment_blocked=Mock(return_value=True),
        )
        start = dict(zip("xyz", (-99, -121, 0)))
        outside = dict(zip("xyz", (-99, -122, 0)))
        survey.handle(session, [start, outside])
        session.environment_blocked.assert_not_called()
        landing = dict(zip("xyz", self.first))
        survey.handle(session, [start, landing])
        session.environment_blocked.assert_called_once_with()
        session.runtime.flush_positions.assert_not_called()

    def test_ordered_walk_records_each_stop_once_across_selection(self):
        for start, target in zip(survey.CHECKPOINTS, survey.CHECKPOINTS[1:]):
            path = approach_path(self.geometry, start, {target}.__contains__)
            self.assertLessEqual(len(path), 12)

        with (
            patch.object(survey, "_idle"),
            patch.object(survey.storage, "load_locked", return_value=self.journal),
            patch.object(survey.storage, "record_event", side_effect=self.record),
            patch.object(survey, "_settle", side_effect=self.settle),
        ):
            self.assertEqual(self.step(survey.REGISTRY), [])
            self.assertEqual(self.step(self.third), [])
            self.assertTrue(self.step(self.first))
            self.assertEqual(self.step(self.first), [])
            self.assertEqual(self.step(self.third), [])
            self.assertTrue(self.step(self.second, generation="reselected"))
            self.assertTrue(self.step(self.third, generation="reselected"))
            self.assertEqual(self.step(self.third, generation="reselected"), [])
            self.assertTrue(self.step(survey.REGISTRY, generation="reselected"))
            self.assertEqual(self.step(survey.REGISTRY, generation="reselected"), [])
            self.store.lock_character.assert_called_with(
                self.db, 7, "reselected", 31, selected=True
            )
        self.assertEqual(list(self.receipts), list(survey.RECEIPTS))

    def test_only_enabled_public_eligible_owner_at_landing_qualifies(self):
        self.active = False
        self.assertEqual(self.step(self.first), [])
        self.store.lock_character.assert_not_called()
        self.active = True
        with (
            patch.object(survey, "_idle"),
            patch.object(survey.storage, "load_locked", return_value=self.journal),
            patch.object(survey.storage, "record_event", side_effect=self.record),
        ):
            for change in ({"instance_id": 72}, {"map_id": 1393}, {"level": 119}):
                previous = self.owner.copy()
                self.owner.update(change)
                self.assertEqual(self.step(self.first), [])
                self.owner.clear()
                self.owner.update(previous)
            self.owner.update(zip("xyz", self.second))
            self.assertEqual(
                survey.record_landing(
                    self.store,
                    7,
                    "current",
                    31,
                    (self.geometry.incoming[self.first][0], self.first),
                ),
                [],
            )
        self.assertEqual(self.receipts, {})

    def test_attestation_requires_exact_receipts_and_terminal_location(self):
        self.owner.update(zip("xyz", survey.REGISTRY))
        self.owner["id"] = 31
        event = dict(
            kind="world_walk_checkpoint", reference=survey.OBJECTIVE, quantity=1
        )
        with self.assertRaises(ValueError):
            survey.attest(self.db, self.owner, event)
        for key, cell in zip(survey.RECEIPTS, survey.CHECKPOINTS):
            self.record(self.db, 31, key, {"map_id": survey.MAP, "cell": list(cell)})
        qualified = survey.attest(self.db, self.owner, event)
        self.assertTrue(survey.attested(qualified))
        self.assertFalse(survey.attested(dict(qualified, id=32)))
        self.assertFalse(survey.attested(dict(self.owner, _wabbit_royal_survey=True)))
        self.assertNotIn("_wabbit_royal_survey", self.owner)
        self.owner["x"] += 1
        with self.assertRaises(ValueError):
            survey.attest(self.db, self.owner, event)

    def test_traversable_landing_does_not_excuse_an_earlier_blocked_edge(self):
        origin, low_ceiling = (-55, -50, 6), (-56, -50, 6)
        suffix = approach_path(self.geometry, low_ceiling, {self.first}.__contains__)
        self.assertNotIn(low_ceiling, self.geometry.outgoing.get(origin, ()))
        self.assertIn(self.first, self.geometry.outgoing[suffix[-2]])
        self.assertEqual(
            survey.record_landing(self.store, 7, "current", 31, (origin, *suffix)), []
        )
        self.store.connection.assert_not_called()

    def test_native_client_diagonals_qualify_without_cutting_a_blocked_corner(self):
        for origin, target in (
            (self.first, (-61, -50, 6)),
            (self.second, (-62, -50, 6)),
            ((-63, -56, 6), self.third),
        ):
            self.assertNotIn(target, self.geometry.outgoing[origin])
            self.assertTrue(survey._walk_edge(self.geometry, origin, target))
        origin, target = self.first, (-61, -50, 6)
        outgoing = {
            **self.geometry.outgoing,
            origin: ((-61, -51, 6),),
        }
        self.assertFalse(
            survey._walk_edge(SimpleNamespace(outgoing=outgoing), origin, target)
        )
