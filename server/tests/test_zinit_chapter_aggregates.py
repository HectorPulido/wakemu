"""Zinit summaries earn from the exact chapter terminal independently of visibility."""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from wakfu_server.achievements import completed_achievement_sets as sets


CHAPTERS = {
    5497: (3243, 11381, 126, 32523),
    5498: (3619, 11382, 186, 32528),
    5499: (3696, 11383, 186, 32530),
    5500: (3873, 11384, 200, 32531),
}


def native_definition(
    identity, *, objective, achievement=False, visibility="", item=None
):
    return dict(
        d=identity,
        native_class="aJM",
        aqb=achievement,
        aHe=visibility,
        cjI="",
        cjU=0,
        cjL=0,
        getDuration=0,
        cjJ=[dict(d=objective, ckc="", cke="", ckf=[])],
        cjK=[] if item is None else [dict(d=30, aeV=5, ckk=False, ckl=[item, 1])],
    )


class ZinitChapterAggregateTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.store = SimpleNamespace(
            now=lambda: datetime(2026, 11, 24, tzinfo=timezone.utc)
        )
        self.state = dict(
            running=[],
            completed=[],
            objectives=[],
            completion_dates={},
            recent=[],
            tracking=[],
        )
        self.plans = []
        self.definitions = {}
        for identity, (terminal, objective, minimum, item) in CHAPTERS.items():
            gate = f"IsAchievementComplete(5165)\r\nand GetRealLevel() >= {minimum}"
            self.definitions[terminal] = native_definition(terminal, objective=999)
            self.definitions[identity] = native_definition(
                identity,
                objective=objective,
                achievement=True,
                visibility=gate,
                item=item,
            )

        def execute(query, parameters=None):
            if "FROM native_quest_metadata_releases" in query:
                return SimpleNamespace(
                    fetchone=lambda: {"revision": sets.profile()["native_revision"]}
                )
            if "FROM native_quest_metadata_definitions" in query:
                return SimpleNamespace(
                    fetchall=lambda: [
                        {"definition_id": i, "data": {"native": self.definitions[i]}}
                        for i in parameters[1]
                    ]
                )
            raise AssertionError(query)

        def settle(_db, _store, _character, _before, planned, *_args, **_kwargs):
            self.state = deepcopy(planned[0])
            self.plans.append(planned)
            return {"packets": [object()]}

        self.db.execute.side_effect = execute
        for name, options in (
            ("service._owner", {}),
            ("storage.load_locked", {"side_effect": lambda *_: deepcopy(self.state)}),
            ("mission_dependencies.settle", {"side_effect": settle}),
        ):
            substitute = patch(f"wakfu_server.achievements.{name}", **options)
            substitute.start()
            self.addCleanup(substitute.stop)

    def test_exact_terminal_earns_once_while_summary_is_hidden(self):
        for identity, (terminal, objective, minimum, item) in CHAPTERS.items():
            with self.subTest(chapter=identity):
                character = dict(id=7, level=minimum, effective_level=230)
                self.state["completed"] = [5165]
                self.assertEqual(sets.recover(self.db, self.store, character), [])
                self.state["completed"] = [terminal]
                hidden = dict(character, level=minimum - 1)
                self.assertEqual(len(sets.recover(self.db, self.store, hidden)), 1)
                self.assertEqual(sets.recover(self.db, self.store, character), [])
                self.assertEqual(self.plans[-1][2:], ([objective], [identity]))
                [(awarded_id, reward)] = self.plans[-1][1]
                self.assertEqual((awarded_id, reward["ckl"]), (identity, [item, 1]))

    def test_native_earning_criterion_still_defers_aggregate(self):
        self.state["completed"] = [3696]
        self.definitions[5499]["cjI"] = "GetRealLevel() >= 186"
        self.assertEqual(
            sets.settle(self.db, self.store, {"id": 7, "level": 185}, completed=[3696]),
            [],
        )
        self.assertEqual(self.plans, [])

    def test_native_completion_producer_without_legacy_reselect(self):
        self.state["completed"] = [5165, 3873]
        character = dict(id=7, level=200)
        self.assertEqual(
            sets.settle(self.db, self.store, character, completed=[3788]), []
        )
        self.db.execute.assert_not_called()
        self.assertEqual(
            len(sets.settle(self.db, self.store, character, completed=[3873])), 1
        )
        self.assertIn(5500, self.state["completed"])
