"""The Bwork hut and Swamp finale share a map and use different commands."""

from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import misty_isle_swamp_finale, misty_isle_swamp_hut
from wakfu_server.application import misty_isle_supplies_dispatch


class MistyIsleSuppliesDispatchTests(TestCase):
    def test_hut_materials_and_explicit_swamp_report_reach_their_receivers(self):
        session = Mock()
        session.state.character = {"id": 19, "map_id": 1431}
        session.state.position = {"x": -2, "y": -42, "z": 0, "instance_id": 0}
        session.state.loaded = True
        session.state.environment_ticket = None
        session.environment_blocked.return_value = False
        session.runtime.POSITIONS.account_barrier.side_effect = lambda _: nullcontext()

        with (
            patch.object(misty_isle_swamp_hut, "receive", return_value=([], [])) as hut,
            patch.object(
                misty_isle_swamp_finale, "receive", return_value=([], [])
            ) as finale,
        ):
            for text in ("!supplies", "!supplies deliver 1", "!supplies report"):
                misty_isle_supplies_dispatch.handle(session, text)
            misty_isle_supplies_dispatch.handle(session, "!supplies swamp report")

        self.assertEqual(
            [call.args[-1] for call in hut.call_args_list],
            ["!supplies", "!supplies deliver 1", "!supplies report"],
        )
        self.assertEqual(finale.call_args.args[-1], "!supplies swamp report")
        finale.assert_called_once()
