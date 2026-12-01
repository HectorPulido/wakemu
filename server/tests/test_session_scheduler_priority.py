"""The owning socket gives ready input a bounded turn ahead of idle work."""

from threading import Event
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from psycopg_pool import PoolTimeout

from wakfu_server.application import session_scheduler
from wakfu_server.application.session_objectives import ObjectivesSessionMixin
from wakfu_server.national_publication import SelectedNationalProgression


class SessionSchedulerPriorityTests(TestCase):
    def setUp(self):
        self.scheduler = session_scheduler.SessionSchedulerMixin()
        self.scheduler.state = SimpleNamespace(
            service="world",
            loaded=True,
            connection=Mock(),
            session_idle_due=10.0,
            session_health_due=10.0,
            last_session_renewal=5.0,
            account_id=7,
            generation="current",
            character=None,
            fight=None,
        )
        self.scheduler.runtime = SimpleNamespace(
            STOPPING=Event(),
            STORE=Mock(),
            CHECKPOINT_WRITER=Mock(),
            record=Mock(),
        )
        self.scheduler.idle = Mock(return_value=True)
        self.clock = 10.0
        mock_clock = patch.object(
            session_scheduler.time, "monotonic", side_effect=lambda: self.clock
        )
        mock_clock.start()
        self.addCleanup(mock_clock.stop)

    def test_buffered_input_goes_first_but_does_not_starve_idle(self):
        self.scheduler.state.connection.pending.return_value = 1
        self.assertTrue(self.scheduler.poll_idle_before_input())
        self.scheduler.idle.assert_not_called()

        self.clock = 11.0
        self.assertTrue(self.scheduler.poll_idle_before_input())
        self.scheduler.idle.assert_called_once_with()
        self.assertTrue(self.scheduler.poll_session_idle())
        self.scheduler.idle.assert_called_once_with()

    def test_idle_and_transport_wakeups_share_one_budget(self):
        self.scheduler.state.connection.pending.return_value = 0
        with patch.object(
            session_scheduler.select, "select", return_value=([], [], [])
        ):
            self.assertTrue(self.scheduler.poll_idle_before_input())
        self.scheduler.idle.assert_called_once_with()
        self.assertTrue(self.scheduler.poll_session_idle())
        self.scheduler.idle.assert_called_once_with()
        self.clock = 10.5
        self.assertTrue(self.scheduler.poll_session_idle())
        self.assertEqual(self.scheduler.idle.call_count, 2)

    def test_health_window_preserves_renewal_and_detects_replacement(self):
        health = self.scheduler.runtime.STORE.session_health
        health.side_effect = [
            {"valid": True},
            {"valid": True, "renewed_until": "fresh"},
            {"valid": False, "reason": "replaced"},
        ]
        observer = self.scheduler._observe_session_health
        self.scheduler.runtime.CHECKPOINT_WRITER.observe_database_health.return_value = {
            "resumed": False
        }
        self.assertTrue(observer(self.clock))
        health.assert_called_once_with(7, "current", renew=False)

        self.clock = 10.5
        self.assertTrue(observer(self.clock))
        health.assert_called_once()

        self.clock = 15.0
        self.assertTrue(observer(self.clock))
        health.assert_called_with(7, "current", renew=True)
        self.scheduler.runtime.CHECKPOINT_WRITER.observe_database_health.assert_called_once_with(
            7, "current", renewed_until="fresh"
        )

        self.clock = 16.0
        self.assertFalse(observer(self.clock))
        self.scheduler.runtime.record.assert_called_once()

    def test_optional_poll_retries_only_database_pool_contention(self):
        retry = Mock()
        poll = Mock(side_effect=[PoolTimeout("busy"), ("ready",), OSError("socket")])
        run = self.scheduler._poll_optional
        self.assertIsNone(run("scene", poll, on_deferred=retry))
        retry.assert_called_once_with()
        self.assertEqual(run("scene", poll, on_deferred=retry), ("ready",))
        with self.assertRaises(OSError):
            run("scene", poll, on_deferred=retry)
        retry.assert_called_once()

    def test_national_poll_reuses_only_fresh_published_selected_token(self):
        scheduler = self.scheduler
        state, store = scheduler.state, scheduler.runtime.STORE
        state.character = {"id": 13}
        state.combat_session = (
            state.spectator_session
        ) = state.hero_switch_pending = None
        state.national_poll_at = 0.0
        state.national_publication = SelectedNationalProgression()
        state.national_publication.published = (7, "current", 13, 2, 30)
        scheduler.publish_nation_character = Mock(return_value=True)
        store.session_health.return_value = {
            "valid": True,
            "national_observation": (13, 2, 30),
        }
        self.assertTrue(scheduler._observe_session_health(self.clock))
        store.session_health.assert_called_once_with(
            7, "current", renew=False, include_national=True
        )
        poll = ObjectivesSessionMixin.poll_national_progression
        poll(scheduler)
        store.connection.assert_not_called()
        scheduler.publish_nation_character.assert_not_called()

        db = Mock()
        db.execute.return_value.fetchone.return_value = {"revision": 3, "nation_id": 30}
        store.connection.return_value = nullcontext(db)
        store.current_character_session.return_value = True
        self.clock = 11.0
        store.session_health.return_value = {
            "valid": True,
            "national_observation": (13, 3, 30),
        }
        self.assertTrue(scheduler._observe_session_health(self.clock))
        poll(scheduler)
        store.character.assert_called_once_with(7, 13, db)
        store.current_character_session.assert_called_once_with(7, "current", 13)
        scheduler.publish_nation_character.assert_called_once_with(
            store.character.return_value
        )

        self.clock = 12.0
        state.character = {"id": 14}
        db.execute.return_value.fetchone.return_value = None
        with self.assertRaisesRegex(ValueError, "replaced session"):
            poll(scheduler)
