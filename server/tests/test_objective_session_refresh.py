"""Exercise the live socket-owner methods with isolated grant and SQL boundaries."""

from concurrent.futures import Future
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from psycopg.errors import LockNotAvailable

from wakfu_server import territory_cells
from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_actor_approach import ActorApproachMixin
from wakfu_server.application.session_objectives import ObjectivesSessionMixin
from wakfu_server.application.session_private_scenes import PrivateScenesMixin
from wakfu_server.custom_tasks import exploration, external, player_actions, service
from wakfu_server.objectives import notices


class Reader(ActorApproachMixin, ObjectivesSessionMixin, PrivateScenesMixin):
    def __init__(self):
        self.runtime = MagicMock()
        self.runtime.rich_inventory_packet.return_value = (2, b"inventory")
        self.runtime.wire.refresh_player.return_value = (15548, b"player")
        self.prepare_request = Mock(return_value=DispatchResult.FALLTHROUGH)
        self.dispatch_request = Mock()
        self.publish_custom_task_cards = Mock()
        self.state = SimpleNamespace(
            account_id=1,
            generation="g",
            service="world",
            character=dict(
                id=10,
                account_id=1,
                map_id=527,
                instance_id=0,
                x=7,
                y=48,
                z=0,
                direction=5,
                level=1,
            ),
            position=dict(x=7, y=48, z=0),
            connection=SimpleNamespace(
                objectives_updates=SimpleNamespace(dirty=Event())
            ),
            loaded=True,
            fight=None,
            combat_session=None,
            spectator_session=None,
            hero_switch_pending=None,
            bag_session=None,
            ranch_session=None,
            pending_travel_resume=None,
            static_sync_pending=False,
            world_snapshot_pending=False,
            objectives_poll_at=0.0,
            objectives_projection=None,
            custom_task_cards=Mock(),
            environmental_events=Mock(),
            opcode=33,
            body=b"",
        )


class ObjectiveSessionRefreshTests(unittest.TestCase):
    def test_bag_notice_once_per_blockage_after_bootstrap(self):
        reader = Reader()
        state = reader.state
        db = reader.runtime.STORE.connection.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = None
        grant = Mock()
        pending = dict(
            character=state.character.copy(),
            packets=[],
            delivered=[],
            capacity_pending=[("dungeon", "once", 3)],
            objective_bag_pending=True,
        )
        grant.return_value = pending
        send = reader.runtime.send
        with patch.dict(
            "sys.modules",
            {
                "wakfu_server.custom_tasks.reward_delivery": SimpleNamespace(
                    deliver=grant
                )
            },
        ):
            reader.deliver_custom_task_rewards(bootstrap=True)
            send.assert_not_called()
            reader.deliver_custom_task_rewards()
            reader.deliver_custom_task_rewards()
            send.assert_called_once()
            connection, service, opcode, body = send.call_args.args
            self.assertEqual(
                (connection, service, opcode), (state.connection, "world", 349)
            )
            self.assertIn(b"Inventory full.", body)
            self.assertIn(b"objective rewards automatically", body)

            # Lock deferrals are not a successful delivery or a new blockage.
            grant.side_effect = LockNotAvailable()
            reader.deliver_custom_task_rewards()
            grant.side_effect = None
            reader.deliver_custom_task_rewards()
            self.assertEqual(send.call_count, 1)

            # A quest inventory limit is unrelated to ordinary bag capacity.
            grant.return_value = dict(pending, objective_bag_pending=False)
            reader.deliver_custom_task_rewards()
            self.assertEqual(send.call_count, 1)
            grant.return_value = pending
            reader.deliver_custom_task_rewards()
            self.assertEqual(send.call_count, 2)
            state.generation = "new"
            reader.deliver_custom_task_rewards()
            reader.deliver_custom_task_rewards()
            self.assertEqual(send.call_count, 3)

    def test_grant_during_approach_preserves_live_position_even_after_level_reload(
        self,
    ):
        for level, redirect in ((1, False), (2, False), (2, True)):
            with self.subTest(level=level, redirect=redirect):
                reader = Reader()
                state = reader.state
                state.pending_actor_approach = dict(
                    generation="g",
                    identity=(10, 527, 0),
                    position=(7, 48, 0),
                    opcode=13222,
                    body=b"npc",
                    due=0,
                )
                saved = dict(
                    state.character, x=9, y=46, direction=1, items=[123], level=level
                )
                result = dict(character=saved, packets=[(3, b"reward")], delivered=[1])
                grant = Mock(return_value=result)
                reader.runtime.health_store.initialize.return_value = dict(saved, hp=70)
                with patch.dict(
                    "sys.modules",
                    {
                        "wakfu_server.custom_tasks.reward_delivery": SimpleNamespace(
                            deliver=grant
                        ),
                        "wakfu_server.combat_lifecycle": SimpleNamespace(
                            outside_progression=lambda *_a, **_k: (1, b"stats")
                        ),
                        "wakfu_server.level_publication": SimpleNamespace(
                            refresh=lambda *_a, **_k: []
                        ),
                    },
                ):
                    reader.deliver_custom_task_rewards()
                grant.assert_called_once_with(reader.runtime.STORE, 1, "g", 10)
                self.assertEqual(state.character["items"], [123])
                self.assertEqual(state.character["direction"], 5)
                self.assertEqual({k: state.character[k] for k in "xyz"}, state.position)
                self.assertEqual(saved["x"], 9)
                if level == 2:
                    self.assertEqual(state.character["hp"], 70)
                    self.assertEqual(
                        reader.runtime.WORLD.update.call_args.args[1]["x"], 7
                    )
                if redirect:
                    state.character["x"] = 8
                reader.resume_actor_approach()
                reader.resume_actor_approach()
                self.assertEqual(reader.dispatch_request.call_count, int(not redirect))
                self.assertIsNone(state.pending_actor_approach)
                self.assertEqual((state.opcode, state.body), (33, b""))

    def test_quiet_scene_actions_notifications_and_recovery(self):
        reader = Reader()
        state = reader.state
        db = reader.runtime.STORE.connection.return_value.__enter__.return_value
        row = dict(state.character, actions=False, rewards=False)
        db.execute.return_value.fetchone.return_value = row
        dirty = state.connection.objectives_updates.dirty
        reader.deliver_custom_task_rewards = Mock()
        with (
            patch.object(external, "enabled", return_value=True),
            patch.object(external, "pending_rewards", return_value=False),
            patch.object(territory_cells, "region_at", return_value=12),
            patch.object(player_actions, "claim", return_value=None) as claim,
            patch.object(exploration, "observe") as visit,
            patch.object(service, "snapshot", return_value=[]),
            patch.object(notices, "deliver"),
            patch.dict(
                "sys.modules",
                {
                    "wakfu_server.objectives.progression": SimpleNamespace(
                        observe=Mock()
                    )
                },
            ),
        ):
            reader.poll_external_objectives()
            visit.assert_called_once()
            state.objectives_poll_at = 0
            db.execute.reset_mock()
            reader.poll_external_objectives()
            db.execute.assert_called_once()
            self.assertNotIn("FOR UPDATE", db.execute.call_args.args[0])
            visit.assert_called_once()
            claim.assert_not_called()
            row["rewards"] = True
            state.objectives_poll_at = 0
            reader.poll_external_objectives()
            reader.deliver_custom_task_rewards.assert_called_once()
            row.update(rewards=False, actions=True)
            busy = Future()
            busy.set_running_or_notify_cancel()
            state.environmental_poll_pending = ((1, "g", 10), (527, 0, 12), busy)
            dirty.set()
            reader.poll_external_objectives()
            self.assertTrue(dirty.is_set())
            claim.assert_not_called()
            busy.set_result(None)
            reader.poll_external_objectives()
            self.assertFalse(dirty.is_set())
            claim.assert_called_once()
            self.assertEqual(visit.call_count, 2)
            row.update(actions=False, map_id=528)
            state.objectives_poll_at = 0
            reader.poll_external_objectives()
            self.assertEqual(visit.call_count, 3)
            state.objectives_refresh_at = state.objectives_poll_at = 0
            reader.poll_external_objectives()
            self.assertEqual(visit.call_count, 4)

    def test_failed_environmental_poll_keeps_error_and_recovers(self):
        reader = Reader()
        state = reader.state
        location = dict(map_id=527, instance_id=0, region_id=12)
        for success in (False, True):
            job = Future()
            if success:
                job.set_result(SimpleNamespace(snapshot={}))
            else:
                job.set_exception(LockNotAvailable())
            state.environmental_poll_pending = ((1, "g", 10), (527, 0, 12), job)
            self.assertEqual(
                reader.publish_environmental_poll(Mock(), location), success
            )
            self.assertIsNone(state.environmental_poll_pending)
        self.assertEqual(
            [call.kwargs["event"] for call in reader.runtime.record.call_args_list],
            ["environmental_poll_retry", "environmental_poll_prepared"],
        )
        state.environmental_events.publish_prepared.assert_called_once()
