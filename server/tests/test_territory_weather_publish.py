import struct
import unittest
import ast
import json
from types import SimpleNamespace
from source_view import WorldSourcePath as Path
from unittest.mock import Mock, patch

from wakfu_server.global_tasks import GlobalTasks
from wakfu_server.territory_weather import presentation_payload, publish_to_world


class TerritoryWeatherPublicationTests(unittest.TestCase):
    @staticmethod
    def payload(weather_id):
        return struct.pack(
            ">qb6fi", 123456789, -7, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, weather_id
        )

    def test_office_door_clears_snow_without_changing_forecast_or_simulation(self):
        from wakfu_server.application.ecology_publication import EcologyPublication
        from wakfu_server.territory_cells import region_at

        owner = dict(
            id=1830,
            map_id=1081,
            instance_id=42,
            x=0,
            y=0,
            z=0,
            territory_stat_bonuses={},
            _published_territory_stat_bonuses={},
            territory_state_id=0,
            _published_territory_state_id=0,
        )
        self.assertEqual(region_at(1081, 0, 0), 75301)
        snow = struct.pack(">qb6fi", 75301, -1, 0.65, -4, 2, 0, 0.65, 0, 2)
        weather = dict(
            region_id=75301, native_payload=snow, forecast_payload=b"forecast"
        )
        runtime = Mock(OPEN_PLANTING=False, WORLD=SimpleNamespace(players={}))
        with (
            patch(
                "wakfu_server.ecology_context.packet", return_value=(12789, b"flora")
            ),
            patch("wakfu_server.territory_bonuses.refresh_world", return_value=[]),
            patch("wakfu_server.territory_weather.context", return_value=weather),
        ):
            EcologyPublication(runtime).send_planting_context("door", owner)
        self.assertEqual(
            [call.args[2:] for call in runtime.send.call_args_list],
            [(12789, b"flora"), (13948, snow[:-4] + bytes(4)), (13895, b"forecast")],
        )
        self.assertIs(weather["native_payload"], snow)
        for location in ((1081, 73901), (1063, 75301), (999999, 75301)):
            self.assertIs(presentation_payload(*location, snow), snow)

    def test_factory_periodic_weather_keeps_rain_off_after_door_arrival(self):
        owner = dict(id=1830, map_id=1063, instance_id=42, x=0, y=0)
        world = Mock()
        world.snapshot.return_value = [owner, dict(owner, id=2, instance_id=0)]
        world.live_identity.return_value = (7, owner)
        world.send_to.return_value = True
        # The opaque native identity need not match either map or territory.
        rain = self.payload(1)
        event = dict(
            map_id=1063,
            instance_id=42,
            region_id=73901,
            revision=2,
            weather="LIGHT",
            native_payload=rain,
        )
        self.assertEqual(publish_to_world(world, event), 1)
        world.send_to.assert_called_once_with(1830, 7, 13948, self.payload(0))
        self.assertEqual(event["weather"], "LIGHT")
        self.assertIs(event["native_payload"], rain)

    def test_routes_only_to_the_exact_native_map_instance_and_region(self):
        # Native grid cells in map 1134: (-4,-7) belongs to 79201 and
        # (-3,3) belongs to 79001. Same-map sessions in another territory
        # must not receive this weather snapshot.
        players = [
            {"id": 1, "map_id": 1134, "instance_id": 17, "x": -72, "y": -126},
            {"id": 2, "map_id": 1134, "instance_id": 17, "x": -54, "y": 54},
            {"id": 3, "map_id": 1134, "instance_id": 18, "x": -72, "y": -126},
            {"id": 4, "map_id": 1135, "instance_id": 17, "x": -72, "y": -126},
            {"id": 5, "map_id": 1134, "instance_id": 17, "x": 10000, "y": 10000},
        ]

        class FakeWorld:
            def __init__(self):
                self.sent = []

            def snapshot(self):
                return [dict(player) for player in players]

            def live_identity(self, *, character_id):
                player = next((p for p in players if p["id"] == character_id), None)
                return None if player is None else (character_id + 100, dict(player))

            def send_to(self, character_id, generation, opcode, body):
                self.sent.append((character_id, generation, opcode, body))
                return True

        world = FakeWorld()
        payload = self.payload(3)
        event = dict(
            map_id=1134,
            instance_id=17,
            region_id=79201,
            revision=2,
            weather="STORM",
            native_payload=payload,
        )
        self.assertEqual(publish_to_world(world, event), 1)
        self.assertEqual(world.sent, [(1, 101, 13948, payload)])

    def test_rechecks_live_position_after_snapshot_and_does_not_send_stale_region(self):
        player = {
            "id": 1,
            "map_id": 1134,
            "instance_id": 17,
            "x": -72,
            "y": -126,
        }

        class MovingWorld:
            def __init__(self):
                self.sent = []

            def snapshot(self):
                return [dict(player)]

            def live_identity(self, *, character_id):
                # The session crossed the native territory boundary after the
                # membership snapshot but before publication.
                return 9, dict(player, x=-54, y=54)

            def send_to(self, *args):
                self.sent.append(args)
                return True

        world = MovingWorld()
        event = dict(
            map_id=1134,
            instance_id=17,
            region_id=79201,
            revision=2,
            weather="STORM",
            native_payload=self.payload(3),
        )
        self.assertEqual(publish_to_world(world, event), 0)
        self.assertEqual(world.sent, [])

    def test_current_session_send_failure_raises_for_durable_outbox_retry(self):
        player = {
            "id": 1,
            "map_id": 1134,
            "instance_id": 17,
            "x": -72,
            "y": -126,
        }

        class FailedWorld:
            def snapshot(self):
                return [dict(player)]

            def live_identity(self, *, character_id):
                return 9, dict(player)

            def send_to(self, *_args):
                return False

        with self.assertRaisesRegex(OSError, "current session"):
            publish_to_world(
                FailedWorld(),
                dict(
                    map_id=1134,
                    instance_id=17,
                    region_id=79201,
                    revision=2,
                    weather="STORM",
                    native_payload=self.payload(3),
                ),
            )

    def test_rejects_event_with_payload_enum_mismatch(self):
        event = dict(
            map_id=1134,
            instance_id=17,
            region_id=79201,
            revision=2,
            weather="LIGHT",
            native_payload=self.payload(3),
        )
        with self.assertRaisesRegex(ValueError, "Inconsistent"):
            publish_to_world(object(), event)

    def test_global_scheduler_allows_weather_tick_with_occurrence_deduplication(self):
        calls = []
        tasks = GlobalTasks({"territory_weather_tick": lambda: calls.append("tick")})
        first = tasks.run("territory_weather_tick", "territory_weather_tick:minute-1")
        replay = tasks.run("territory_weather_tick", "territory_weather_tick:minute-1")
        self.assertFalse(first["deduplicated"])
        self.assertTrue(replay["deduplicated"])
        self.assertEqual(calls, ["tick"])
        with self.assertRaises(ValueError):
            GlobalTasks({"arbitrary_weather": lambda: None})

    def test_world_does_not_register_a_competing_weather_producer(self):
        server_root = Path(__file__).resolve().parents[1]
        source = ast.parse(
            (server_root / "wakfu_server/application/bootstrap.py").read_text()
        )
        main = next(
            node
            for node in source.body
            if isinstance(node, ast.FunctionDef) and node.name == "main"
        )
        registration = next(
            node
            for node in main.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "callbacks"
                for target in node.targets
            )
        )
        keys = [key.value for key in registration.value.keys]
        self.assertEqual(keys, ["positions_flush"])
        seed = (server_root / "migrations/151_cron_scheduler_policy.sql").read_text()
        task = json.loads(seed.split("$cron_policy$")[1])["tasks"][
            "territory_weather_tick"
        ]
        self.assertFalse(task["enabled"])
        self.assertEqual(
            task["url"], "http://world:18081/test/tasks/territory_weather_tick"
        )

    def test_validated_same_map_movement_rebootstraps_weather_only_on_region_change(
        self,
    ):
        from wakfu_server.application.ecology_publication import EcologyPublication

        region_changed = EcologyPublication(None).territory_weather_region_changed
        old_position = {"x": -72, "y": -126}
        same_region = {"x": -71, "y": -125}
        adjacent_region = {"x": -54, "y": 54}
        self.assertFalse(region_changed(1134, old_position, same_region))
        self.assertTrue(region_changed(1134, old_position, adjacent_region))
        # Unknown cells must not cause a guessed weather update.
        self.assertFalse(region_changed(1134, old_position, {"x": 10000, "y": 10000}))


if __name__ == "__main__":
    unittest.main()
