"""The shared publisher discovers and retries occupied outboxes per scope."""

from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import territory_cells
from wakfu_server.objectives import environmental_outbox
from wakfu_server.world import WorldBatchDeliveryDeferred


class EnvironmentalOutboxTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.store = SimpleNamespace(
            connection=Mock(side_effect=lambda: nullcontext(self.db)),
            now=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        self.world = SimpleNamespace(ecology_snapshot=Mock())
        self.groups = object()

    def test_empty_world_avoids_database_access(self):
        self.world.ecology_snapshot.return_value = []
        self.assertEqual(
            environmental_outbox.publish_pending_scopes(
                self.store, self.world, self.groups
            ),
            0,
        )
        self.store.connection.assert_not_called()

    def test_hundred_players_poll_each_outbox_once_and_keep_partial_delivery_pending(
        self,
    ):
        self.world.ecology_snapshot.return_value = [
            dict(map_id=1384, instance_id=0, x=0, y=0) for _ in range(100)
        ] + [dict(map_id=1384, instance_id=7)]
        self.db.execute.return_value.fetchall.return_value = [
            dict(map_id=1384, instance_id=0, destroy_pending=True, group_pending=True),
            dict(map_id=1384, instance_id=7, destroy_pending=False, group_pending=True),
        ]
        with (
            patch.object(territory_cells, "region_at", return_value=90001),
            patch.object(
                environmental_outbox.environmental_destroy_publication,
                "publish",
                side_effect=WorldBatchDeliveryDeferred(delivered=99, expected=100),
            ) as destroy,
            patch.object(
                environmental_outbox.environmental_group_publication,
                "publish",
                return_value=1,
            ) as groups,
        ):
            sent = environmental_outbox.publish_pending_scopes(
                self.store, self.world, self.groups
            )
        self.assertEqual(sent, 2)
        self.world.ecology_snapshot.assert_called_once()
        self.db.execute.assert_called_once()
        self.assertEqual(self.db.execute.call_args.args[1], ([1384, 1384], [0, 7]))
        self.assertEqual(
            [call.kwargs["instance_id"] for call in destroy.call_args_list], [0]
        )
        self.assertEqual(
            [call.kwargs["instance_id"] for call in groups.call_args_list], [0, 7]
        )

    def test_expedition_recovery_uses_occupied_public_regions_and_runs_before_discovery(
        self,
    ):
        self.world.ecology_snapshot.return_value = [
            dict(map_id=1384, instance_id=0, x=1, y=0),
            dict(map_id=1384, instance_id=0, x=2, y=0),
            dict(map_id=1384, instance_id=0, x=3, y=0),
            dict(map_id=1384, instance_id=7, x=4, y=0),
        ]
        self.db.execute.return_value.fetchall.return_value = []

        def recover(*args):
            self.db.execute.assert_not_called()

        with (
            patch.object(
                territory_cells, "region_at", side_effect=[93801, 93801, 91201]
            ) as territory,
            patch.object(
                environmental_outbox.lenaldix_expedition, "poll", side_effect=recover
            ) as poll,
        ):
            self.assertEqual(
                environmental_outbox.publish_pending_scopes(
                    self.store, self.world, self.groups
                ),
                0,
            )
        self.assertEqual(territory.call_count, 3)
        poll.assert_called_once_with(
            self.store,
            self.world,
            self.groups,
            dict(map_id=1384, instance_id=0, region_id=93801),
        )
