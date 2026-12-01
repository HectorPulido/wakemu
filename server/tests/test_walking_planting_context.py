"""Only repeated exploration steps may reuse recent territory publication."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.application import ecology_publication


class WalkingPlantingContextTests(unittest.TestCase):
    def test_same_region_reuse_keeps_boundaries_and_explicit_refreshes(self):
        character = dict(id=1, map_id=527, instance_id=0, x=3, y=7, z=0)
        peer = object()
        runtime = SimpleNamespace(
            STORE=object(),
            OPEN_PLANTING=False,
            send=Mock(),
            record=Mock(),
            send_native_planting_bonus=Mock(),
            WORLD=SimpleNamespace(
                players={1: ("lease", peer, character)},
                update_territory_projection=Mock(return_value=True),
            ),
            REGIONAL_BONUSES=SimpleNamespace(
                mark_context_refreshed=Mock(),
                unchanged_walk_projection=Mock(return_value=False),
            ),
        )
        publication = ecology_publication.EcologyPublication(runtime)
        send_context = publication.send_planting_context

        def refresh(store, actor, *, generation):
            self.assertEqual(generation, "lease")
            actor.update(
                hp=42,
                territory_state_id=1916,
                territory_stat_bonuses={1: 12},
                _published_territory_state_id=1916,
                _published_territory_stat_bonuses={1: 12},
            )
            return [(15548, b"characteristics")]

        def region_at(map_id, x, y):
            if x < 0:
                raise ValueError("Unknown region")
            return 10 if x < 18 else 11

        weather = Mock(
            return_value={
                "region_id": 11,
                "native_payload": b"weather",
                "forecast_payload": b"forecast",
            }
        )
        modules = {
            "wakfu_server.territory_cells": SimpleNamespace(region_at=region_at),
            "wakfu_server.ecology_context": SimpleNamespace(
                packet=Mock(return_value=(12789, b"ecology"))
            ),
            "wakfu_server.territory_bonuses": SimpleNamespace(
                refresh_world=Mock(side_effect=refresh)
            ),
            "wakfu_server.territory_weather": SimpleNamespace(context=weather),
            "wakfu_server.territory_weather_forecast": SimpleNamespace(
                packet_for_territory=Mock()
            ),
        }
        now = [10.0]
        with (
            patch.dict("sys.modules", modules),
            patch.object(
                ecology_publication.time, "monotonic", side_effect=lambda: now[0]
            ),
        ):
            send_context(peer, character, movement_from={"x": 2, "y": 7})
            self.assertEqual(character["hp"], 42)
            self.assertEqual(runtime.send.call_count, 2)

            character["x"], now[0] = 4, 12.0
            send_context(peer, character, movement_from={"x": 3, "y": 7})
            self.assertEqual(runtime.send.call_count, 2)
            self.assertEqual(runtime.send_native_planting_bonus.call_count, 2)

            now[0] = 13.0
            runtime.REGIONAL_BONUSES.unchanged_walk_projection.return_value = True
            send_context(peer, character, movement_from={"x": 3, "y": 7})
            self.assertEqual(runtime.send.call_count, 3)

            character["x"] = 18
            send_context(peer, character, movement_from={"x": 17, "y": 7})
            self.assertEqual(runtime.send.call_count, 7)
            weather.assert_called_once()

            character["x"] = -1
            send_context(peer, character, movement_from={"x": 18, "y": 7})
            self.assertEqual(runtime.send.call_count, 9)
            weather.assert_called_once()

            character["x"] = -2
            send_context(peer, character, movement_from={"x": -1, "y": 7})
            self.assertEqual(runtime.send.call_count, 9)

            send_context(peer, character, include_weather=False)
            self.assertEqual(runtime.send.call_count, 11)
            self.assertEqual(
                runtime.REGIONAL_BONUSES.mark_context_refreshed.call_count, 4
            )
            self.assertEqual(
                runtime.REGIONAL_BONUSES.unchanged_walk_projection.call_count, 2
            )

            character["x"] = -3
            send_context(peer, character, movement_from={"x": -2, "y": 7})
            self.assertEqual(runtime.send.call_count, 11)
