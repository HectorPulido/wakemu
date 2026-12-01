from contextlib import nullcontext
from datetime import datetime, timezone
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import wakfu_server
from wakfu_server import misty_sanctuary_crucibles as crucibles
from wakfu_server.application import misty_sanctuary_crucible_dispatch as dispatch


class MistySanctuaryCrucibleDispatchTest(unittest.TestCase):
    def setUp(self):
        self.character = {
            "id": 10,
            "map_id": 1409,
            "instance_id": 0,
            "x": 200,
            "y": -161,
            "z": 0,
        }
        self.state = SimpleNamespace(
            loaded=True,
            character=self.character,
            account_id=9,
            generation=3,
            environment_ticket=None,
            connection=object(),
            service="world",
        )
        self.app = SimpleNamespace(
            state=self.state,
            runtime=Mock(),
            environment_blocked=Mock(return_value=False),
        )
        self.db = Mock()
        self.runtime = self.app.runtime
        self.runtime.POSITIONS.account_barrier.side_effect = lambda _: nullcontext()
        self.runtime.STORE.connection.side_effect = lambda: nullcontext(self.db)
        self.runtime.STORE.character.return_value = self.character
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        self.runtime.STORE.now.return_value = self.now
        self.controller = SimpleNamespace(enabled=Mock(return_value=True))
        self.enterContext(
            patch.object(
                wakfu_server, "misty_sanctuary_controller", self.controller, create=True
            )
        )
        self.peek = self.enterContext(
            patch.object(crucibles, "state", return_value=(4, None, {31827: 3}))
        )
        self.deposit = self.enterContext(
            patch.object(
                crucibles,
                "deposit",
                return_value=(4, None, {31827: 4}, [(12470, b"debit")]),
            )
        )
        self.body = struct.pack(">qii", 0, 31827, 1)

    def send(self, opcode, body=b""):
        self.state.opcode, self.state.body = opcode, body
        return dispatch.handle(self.app)

    def browse(self, action=12, identity=35125, parameter=0):
        return self.send(12870, struct.pack(">qHH", identity, action, parameter))

    def test_browse_and_deposit_use_same_locked_owner_then_send_private_inventory_delta(
        self,
    ):
        self.assertTrue(self.browse())
        self.runtime.STORE.lock_character.assert_called_once_with(
            self.db, 9, 3, 10, selected=True
        )
        self.assertEqual(self.state.misty_crucible_browse.opening_id, 4)
        self.assertTrue(self.send(13856, self.body))
        self.deposit.assert_called_once_with(
            self.db,
            crucibles.CRUCIBLES[35125],
            10,
            self.body,
            clock=self.runtime.STORE.now,
            expected_opening_id=4,
        )
        packets = self.runtime.send_batch.call_args.args[2]
        self.assertEqual(packets[0], (12470, b"debit"))
        self.assertEqual(
            packets[1],
            crucibles.contents_packet(crucibles.CRUCIBLES[35125], {31827: 4}),
        )

    def test_disabled_or_changed_owner_cannot_contribute(self):
        self.assertTrue(self.browse())
        self.controller.enabled.return_value = False
        self.assertTrue(self.send(13856, self.body))
        self.controller.enabled.return_value = True
        self.state.generation += 1
        self.assertTrue(self.send(13856, self.body))
        self.deposit.assert_not_called()
        self.assertIsNone(self.state.misty_crucible_browse)

    def test_stop_and_movement_revoke_browse_even_if_client_returns_to_same_cell(self):
        self.assertTrue(self.browse())
        self.assertTrue(self.browse(13, 35126))
        self.assertIsNotNone(self.state.misty_crucible_browse)
        self.assertTrue(self.browse(13))
        self.assertIsNone(self.state.misty_crucible_browse)
        self.assertTrue(self.browse())
        self.assertFalse(self.send(13331))
        self.assertTrue(self.send(13856, self.body))
        self.deposit.assert_not_called()

    def test_wrong_map_parameter_or_saved_position_cannot_create_a_browse(self):
        self.assertTrue(self.browse(parameter=1))
        self.state.character = dict(self.character, map_id=1401)
        self.assertFalse(self.browse())
        self.state.character = self.character
        self.runtime.STORE.character.return_value = dict(self.character, x=201)
        self.assertTrue(self.browse())
        self.peek.assert_not_called()
        self.deposit.assert_not_called()
        self.assertIsNone(self.state.misty_crucible_browse)
