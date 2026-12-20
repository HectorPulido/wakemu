"""Execute the production 12804 rejection handler with isolated boundaries."""

from contextlib import nullcontext
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.application.session_inventory import InventorySessionMixin
from wakfu_server.inventory_move import EquippedTransferError, STACKS, transfer


class InventoryMoveDispatchTests(unittest.TestCase):
    def test_instance_tool_stays_with_its_owner_on_transfer_or_swap(self):
        source = dict(uid=40, character_id=7, kind=0, capacity=30)
        destination = dict(uid=50, character_id=8, kind=0, capacity=30)
        item = dict(uid=101, character_id=7, container=40, reference=20485, quantity=1)
        peer = dict(uid=102, character_id=8, container=50, reference=20485, quantity=1)
        store = Mock()
        store.character.return_value = dict(builds={})
        body = struct.pack(">qqqhB", 101, 50, 40, 1, 0)
        for tagged in (item, peer):
            with self.subTest(owner=tagged["character_id"]):
                db = Mock()
                store.connection.return_value = nullcontext(db)

                def query(sql, params):
                    self.assertTrue(sql.startswith("SELECT"))
                    if "FROM inventory_items WHERE uid=" in sql:
                        row = item
                    elif "FROM inventory_containers" in sql:
                        row = source if params[0] == 40 else destination
                    elif "FROM account_hero_slots" in sql:
                        return [dict(character_id=8)]
                    elif "FROM characters" in sql:
                        row = dict(id=params[0])
                    elif "FROM player_exchange_items" in sql:
                        row = None
                    elif "FROM inventory_items WHERE container=" in sql:
                        row = peer
                    else:
                        self.fail(sql)
                    return Mock(fetchone=Mock(return_value=row))

                db.execute.side_effect = query
                with (
                    patch.dict(tagged, instance_custody_id=90),
                    patch.dict(STACKS, {20485: dict(maximum=1)}),
                    patch.dict(sys.modules, {"wakfu_server.wire": Mock()}),
                    patch("wakfu_server.inventory_move._lease"),
                    self.assertRaisesRegex(ValueError, "Temporary dungeon tools"),
                ):
                    transfer(store, 5, 11, 7, body)

    def test_equipped_transfer_sends_spanish_notice_and_keeps_selected_main(self):
        main = dict(
            id=7,
            inventory_items=[dict(uid=101, quantity=1)],
            inventory_containers=[],
            quest_items=[],
        )
        session = InventorySessionMixin()
        session.state = SimpleNamespace(
            account_id=5,
            generation=11,
            character=main,
            body=b"request",
            connection=object(),
            service="world",
        )
        session.active_private_session = lambda: None
        runtime = session.runtime = Mock()
        runtime.STORE.connection.return_value = nullcontext(Mock())
        error = EquippedTransferError(
            "Desequip the selected unit before transferring ownership"
        )
        with (
            patch(
                "wakfu_server.inventory_move.transfer", side_effect=error
            ) as transfer,
            patch(
                "wakfu_server.heroes.load_roster",
                return_value=dict(leader=main, heroes=[dict(id=8)]),
            ),
            patch(
                "wakfu_server.hero_wire.refresh", return_value=(13046, b"hero-public")
            ),
            patch(
                "wakfu_server.inventory_items.equipment_inventory",
                return_value=(13078, b"hero-equipment"),
            ),
            patch(
                "wakfu_server.inventory_move.synchronization",
                return_value=(13713, b"main-bags"),
            ),
        ):
            session.handle_equipment_action()

        transfer.assert_called_once_with(runtime.STORE, 5, 11, 7, b"request")
        self.assertEqual(session.state.character, main)
        self.assertEqual(main["inventory_items"], [{"uid": 101, "quantity": 1}])
        sent = [call.args[2:] for call in runtime.send.call_args_list]
        notices = [body for opcode, body in sent if opcode == 349]
        self.assertEqual(len(notices), 1)
        subtype, size = struct.unpack(">hh", notices[0][:4])
        self.assertEqual((subtype, size), (4, len(notices[0][4:])))
        text = notices[0][4:].decode("utf-8")
        self.assertIn("equipado", text)
        self.assertIn("guarda", text)
        self.assertIn("bolsas", text)
        self.assertNotIn("Desequip the selected", text)
        self.assertIn((13713, b"main-bags"), sent)
        self.assertIn((13046, b"hero-public"), sent)
        self.assertIn((13078, b"hero-equipment"), sent)
        self.assertEqual(
            runtime.record.call_args.kwargs["event"], "inventory_move_rejected"
        )
        self.assertEqual(runtime.record.call_args.kwargs["actor_id"], 7)


if __name__ == "__main__":
    unittest.main()
