"""Process-wide generation thresholds during overlapping background turns."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import combat_gc_window as window
from wakfu_server.combat_turn_guard import run_shared_npc_attempt
from wakfu_server.wakia_bridge.wakfu_ai.bridge.world_background import BackgroundTurn


class TurnCollectionTests(TestCase):
    def setUp(self):
        self.thresholds = (700, 10, 10)
        self.collector = Mock()
        self.collector.isenabled.return_value = True
        self.collector.get_count.return_value = (56, 3, 24)
        self.collector.get_stats.return_value = [
            {},
            {"collections": 120},
            {"collections": 12},
        ]
        self.collector.get_threshold.side_effect = lambda: self.thresholds
        self.collector.set_threshold.side_effect = self.set_threshold
        self.enterContext(patch.object(window, "gc", self.collector))
        self.enterContext(patch.object(window, "_SUPPORTED", True))
        self.scope = window.TurnCollectionWindow()
        self.enterContext(patch.object(window, "AI_TURN_COLLECTION", self.scope))

    def set_threshold(self, *thresholds):
        self.thresholds = thresholds

    def tearDown(self):
        self.collector.disable.assert_not_called()
        self.collector.collect.assert_not_called()
        self.collector.freeze.assert_not_called()

    def shared_turn(self):
        return SimpleNamespace(
            lock=RLock(),
            fight=SimpleNamespace(
                phase="active",
                current=SimpleNamespace(id=-7, controlled=False),
                turn_id=3,
            ),
            runtime=SimpleNamespace(awaiting_ack=None, pending=[]),
        )

    def test_only_admitted_preparation_enters_and_failure_restores_before_reporting(
        self,
    ):
        shared = self.shared_turn()
        observed = []

        def prepare():
            observed.append(("preparation", self.thresholds))
            raise ValueError("invalid turn")

        def report(identity, error):
            observed.append((identity, type(error), self.thresholds))

        def attempt():
            return run_shared_npc_attempt(shared, prepare, report, clock=lambda: 10.0)

        shared.runtime.awaiting_ack = 3
        self.assertFalse(attempt())
        self.collector.set_threshold.assert_not_called()
        shared.runtime.awaiting_ack = None
        self.assertFalse(attempt())
        self.assertFalse(attempt())  # Retry backoff is still active.
        self.assertEqual(
            observed,
            [
                ("preparation", (700, 10, 72)),
                ((-7, 3), ValueError, (700, 10, 10)),
            ],
        )
        self.assertEqual(self.collector.set_threshold.call_count, 2)
        self.assertEqual(self.thresholds, (700, 10, 10))

    def test_preparation_hands_the_same_collection_window_to_the_worker(self):
        job = BackgroundTurn.__new__(BackgroundTurn)
        job.signal = Mock()
        entered, release = Event(), Event()

        def execute():
            entered.set()
            self.assertTrue(release.wait(5))

        job._execute = execute
        failed = Mock()
        with ThreadPoolExecutor(max_workers=1) as executor:
            worker = None

            def prepare():
                nonlocal worker
                self.assertEqual(self.thresholds, (700, 10, 72))
                self.collector.get_count.return_value = (40, 1, 45)
                worker = executor.submit(job)
                self.assertTrue(entered.wait(5))

            try:
                self.assertTrue(
                    run_shared_npc_attempt(self.shared_turn(), prepare, failed)
                )
                self.assertEqual(self.thresholds, (700, 10, 72))
                self.collector.set_threshold.assert_called_once_with(700, 10, 72)
            finally:
                release.set()
            worker.result()
        failed.assert_not_called()
        self.assertEqual(self.thresholds, (700, 10, 10))
        self.assertEqual(self.collector.set_threshold.call_count, 2)

    def test_overlapping_turns_share_one_ceiling_and_restore_on_failure(self):
        job = BackgroundTurn.__new__(BackgroundTurn)
        job.signal = Mock()

        def fail():
            self.assertEqual(self.thresholds, (700, 10, 72))
            self.collector.get_count.return_value = (40, 1, 45)
            with self.scope:
                self.assertEqual(self.thresholds, (700, 10, 72))
            self.collector.set_threshold.assert_called_once_with(700, 10, 72)
            raise ValueError("Rejected turn")

        job._execute = fail
        with self.assertRaisesRegex(ValueError, "Rejected turn"):
            job()
        self.assertEqual(self.thresholds, (700, 10, 10))
        job.signal.close.assert_called_once()
        self.assertEqual(self.collector.set_threshold.call_count, 2)

    def test_external_tuning_is_preserved(self):
        with self.scope:
            self.thresholds = (1200, 14, 72)
        self.assertEqual(self.thresholds, (1200, 14, 10))
        self.thresholds = (700, 10, 10)
        with self.scope:
            self.thresholds = (700, 10, 17)
        self.assertEqual(self.thresholds, (700, 10, 17))

    def test_first_worker_can_exit_before_the_second(self):
        entered, release = Event(), Event()

        def second_turn():
            with self.scope:
                entered.set()
                self.assertTrue(release.wait(5))

        with ThreadPoolExecutor(max_workers=1) as executor:
            try:
                with self.scope:
                    second = executor.submit(second_turn)
                    self.assertTrue(entered.wait(5))
                self.assertEqual(self.thresholds, (700, 10, 72))
            finally:
                release.set()
            second.result()
        self.assertEqual(self.thresholds, (700, 10, 10))
        self.assertEqual(self.collector.set_threshold.call_count, 2)

    def test_warm_turns_share_grace_until_an_actual_full_collection(self):
        for count, ceiling in ((83, 131), (110, 131), (131, 10), (138, 10)):
            self.collector.get_count.return_value = (40, 1, count)
            with self.scope:
                self.assertEqual(self.thresholds, (700, 10, ceiling))
            self.assertEqual(self.thresholds, (700, 10, 10))
        # A collection can happen between jobs even when the observed
        # count has already grown higher than the previous observation.
        self.collector.get_stats.return_value[2]["collections"] += 1
        self.collector.get_count.return_value = (40, 1, 140)
        with self.scope:
            self.assertEqual(self.thresholds, (700, 10, 188))
        self.assertEqual(self.thresholds, (700, 10, 10))

    def test_absolute_ceiling_limits_late_entry(self):
        self.collector.get_count.return_value = (40, 1, 250)
        with self.scope:
            self.assertEqual(self.thresholds, (700, 10, 256))
        self.collector.get_count.return_value = (40, 1, 256)
        with self.scope:
            self.assertEqual(self.thresholds, (700, 10, 10))
        self.assertEqual(self.collector.set_threshold.call_count, 2)

    def test_only_normal_collection_intervals_outside_workers_renew_grace(self):
        middle = self.collector.get_stats.return_value[1]
        with self.scope:
            middle["collections"] += 49
        self.collector.get_count.return_value = (0, 0, 73)
        with self.scope:
            self.assertEqual(self.thresholds, (700, 10, 10))
        middle["collections"] += 10
        self.collector.get_count.return_value = (0, 0, 83)
        with self.scope:
            self.assertEqual(self.thresholds, (700, 10, 131))
        middle["collections"] += 180
        self.collector.get_count.return_value = (0, 0, 263)
        with self.scope:
            self.assertEqual(self.thresholds, (700, 10, 10))

    def test_disabled_nondefault_unsupported_or_exhausted_collector_is_untouched(self):
        with patch.object(window, "_SUPPORTED", False), self.scope:
            pass
        self.thresholds = (400, 10, 10)
        with self.scope:
            pass
        self.thresholds = (700, 10, 10)
        self.collector.isenabled.return_value = False
        with self.scope:
            pass
        self.collector.isenabled.return_value = True
        self.collector.get_count.return_value = (15, 0, 300)
        with self.scope:
            pass
        self.collector.set_threshold.assert_not_called()
