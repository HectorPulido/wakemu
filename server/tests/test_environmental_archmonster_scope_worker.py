"""Archmonster publication is one World-owned pass per populated scope."""

from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.objectives import environmental_archmonster_runtime as runtime


class ArchmonsterScopeWorkerTests(TestCase):
    def test_collocated_players_share_scope_and_failed_scope_does_not_starve_others(
        self,
    ):
        groups = SimpleNamespace(lock=RLock())
        occupants = [
            *[dict(map_id=1384, instance_id=0, x=i, y=0) for i in range(36)],
            dict(map_id=1384, instance_id=0, x=1, y=21),
            dict(map_id=1384, instance_id=4, x=1, y=0),
            dict(map_id=527, instance_id=0, x=1, y=0),
        ]
        world = SimpleNamespace(ecology_snapshot=lambda: occupants)
        report = Mock()
        store = object()
        busy = OSError("slow peer")

        def region_at(map_id, x, y):
            if map_id == 527:
                raise ValueError("unknown")
            return 17 if y == 0 else 18

        with (
            patch("wakfu_server.territory_cells.region_at", side_effect=region_at),
            patch.object(runtime, "poll", side_effect=[busy, (), ()]) as poll,
        ):
            runtime.poll_occupied_scopes(
                store, world, groups, now_ms=123, on_error=report
            )
        self.assertEqual(
            [call.kwargs["location"] for call in poll.call_args_list],
            [
                dict(map_id=1384, instance_id=0, region_id=17),
                dict(map_id=1384, instance_id=0, region_id=18),
                dict(map_id=1384, instance_id=4, region_id=17),
            ],
        )
        report.assert_called_once_with(
            dict(map_id=1384, instance_id=0, region_id=17), busy
        )

    def test_busy_group_lock_does_not_run_database_poll(self):
        groups = SimpleNamespace(lock=Mock())
        groups.lock.acquire.return_value = False
        world = SimpleNamespace(
            ecology_snapshot=lambda: [dict(map_id=1384, instance_id=0, x=3, y=0)]
        )
        with (
            patch("wakfu_server.territory_cells.region_at", return_value=17),
            patch.object(runtime, "poll") as poll,
        ):
            runtime.poll_occupied_scopes(
                object(), world, groups, now_ms=123, on_error=Mock()
            )
        groups.lock.acquire.assert_called_once_with(blocking=False)
        groups.lock.release.assert_not_called()
        poll.assert_not_called()
