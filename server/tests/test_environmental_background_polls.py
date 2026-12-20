from concurrent.futures import Future
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wakfu_server.application.environmental_polls import EnvironmentalPolls
from wakfu_server.application.session_objectives import ObjectivesSessionMixin
from wakfu_server.objectives.environmental_world import (
    EnvironmentalRefresh,
    SelectedEnvironmentalEvents,
)


class EnvironmentalBackgroundPollTests(unittest.TestCase):
    def test_shared_map_waits_outside_sql_and_another_map_can_progress(self):
        release = Event()
        entered = Event()
        polls = EnvironmentalPolls(workers=2, capacity=3)
        try:
            first = polls.submit(release.wait, scope=(527, 0))
            queued = polls.submit(entered.set, scope=(527, 0))
            independent = polls.submit(lambda: "ready", scope=(527, 3))
            self.assertEqual(independent.result(timeout=2), "ready")
            self.assertFalse(entered.is_set())
            self.assertTrue(queued.cancel())
            next_job = polls.submit(entered.set, scope=(527, 0))
            self.assertFalse(entered.is_set())
            release.set()
            self.assertTrue(first.result(timeout=2))
            next_job.result(timeout=2)
            self.assertTrue(entered.is_set())
        finally:
            release.set()
            polls.shutdown()
        self.assertEqual(polls._scopes, {})
        self.assertEqual(polls._load, [0, 0])

    def test_busy_worker_keeps_socket_free_and_bounds_submissions(self):
        release = Event()
        polls = EnvironmentalPolls(workers=1, capacity=1)
        try:
            job = polls.submit(release.wait)
            self.assertIsNone(polls.submit(lambda: None))
            state = SimpleNamespace(
                account_id=1,
                generation="lease",
                character={"id": 7},
                environmental_events=Mock(),
                environmental_poll_pending=((1, "lease", 7), (527, 0, 12), job),
            )
            session = SimpleNamespace(state=state)
            location = dict(map_id=527, instance_id=0, region_id=12)
            self.assertFalse(
                ObjectivesSessionMixin.publish_environmental_poll(
                    session, polls, location
                )
            )
            state.environmental_events.publish_prepared.assert_not_called()
        finally:
            release.set()
            polls.shutdown()

    def test_changed_region_does_not_publish_prepared_result(self):
        result = Future()
        result.set_result(object())
        events = Mock()
        jobs = Mock()
        jobs.submit.return_value = None
        state = SimpleNamespace(
            account_id=1,
            generation="lease",
            character={"id": 7},
            environmental_events=events,
            environmental_poll_pending=((1, "lease", 7), (527, 0, 12), result),
        )
        location = dict(map_id=527, instance_id=0, region_id=19)
        session = SimpleNamespace(runtime=object(), state=state)
        self.assertFalse(
            ObjectivesSessionMixin.publish_environmental_poll(session, jobs, location)
        )
        events.publish_prepared.assert_not_called()
        jobs.submit.assert_called_once()
        self.assertEqual(jobs.submit.call_args.kwargs["scope"], (527, 0))

    def test_prepared_snapshot_cannot_publish_after_scope_reopens(self):
        world = Mock()
        world.scope_presence.return_value = "new"
        store = Mock()
        location = dict(map_id=527, instance_id=0, region_id=12)
        identity = (1, "lease", 7)
        prepared = EnvironmentalRefresh(identity, (527, 0, 12), (world, "old"), {})
        cursor = SelectedEnvironmentalEvents()
        self.assertFalse(
            cursor.publish_prepared(store, world, identity, location, prepared)
        )
        world.send_batch_to.assert_not_called()
        store.current_character_session.assert_not_called()
