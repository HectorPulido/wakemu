import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import generic_transports, misty_isle_assault, misty_isle_secret
from wakfu_server.achievements import mission_toolkit, native_transport_objectives


class MistyIsleAssaultReceiptTests(unittest.TestCase):
    def setUp(self):
        self.origin = dict(
            id=7, account_id=17, map_id=1448, instance_id=0, x=178, y=192, z=0
        )
        self.receipt = {
            "schema": "owned-quest-source-encounters-v1",
            "kind": "administrative_original_encounter_victory",
            "owner": 7,
            "source_object": 35256,
            "group_key": [1448, 0, 99],
            "fight_id": 31,
            "original_actor_ids": [-21],
        }

    def test_ordinary_victory_records_only_same_owner_native_arena_return(self):
        db = Mock()
        route = generic_transports.resolve(
            self.origin,
            struct.pack(">qiBi", 35258, 4699, 0, 2),
            source_allowed=lambda character, source: character == self.origin,
        )
        saved = self.origin | dict(map_id=1423, x=0, y=0, z=0)
        db.execute.return_value.fetchone.return_value = {"payload": self.receipt}
        store = Mock()
        transition = native_transport_objectives.on_transition
        with (
            patch.object(mission_toolkit, "settle", return_value=[]),
            patch.object(misty_isle_assault.storage, "record_event") as record,
        ):
            transition(
                db, store, self.origin, saved, route | {"interactive_element_id": 35257}
            )
            transition(db, store, self.origin, saved | {"x": 1}, route)
            transition(db, store, self.origin, saved | {"account_id": 18}, route)
            db.execute.assert_not_called()

            db.execute.return_value.fetchone.return_value = {
                "payload": self.receipt | {"owner": 8}
            }
            transition(db, store, self.origin, saved, route)
            record.assert_not_called()

            db.execute.return_value.fetchone.return_value = {"payload": self.receipt}
            transition(db, store, self.origin, saved, route)
            record.assert_called_once_with(
                db,
                7,
                misty_isle_assault.RETURN,
                {
                    "source_map": 1448,
                    "source": 35258,
                    "destination": 4699,
                    "destination_map": 1423,
                },
            )

    def test_secret_report_requires_same_finished_fight_and_exact_roster(self):
        db = Mock()
        fetch = db.execute.return_value.fetchone
        fetch.side_effect = [{"payload": self.receipt}, {"exists": True}]
        self.assertEqual(misty_isle_secret._nox_victory(db, self.origin), 31)
        receipt_query, fight_query = db.execute.call_args_list
        owner, key, scope = receipt_query.args[1]
        self.assertEqual((owner, key), (7, misty_isle_assault.VICTORY_RECEIPT))
        self.assertEqual(
            scope.obj,
            {
                "schema": "owned-quest-source-encounters-v1",
                "owner": 7,
                "source_object": 35256,
            },
        )
        group, fight, character, account, roster = fight_query.args[1]
        self.assertEqual((group, fight, character, account), (99, 31, 7, 17))
        self.assertEqual(roster.obj, [{"id": -21, "ref": 5718}])
        self.assertIn("f.status='finished'", fight_query.args[0])
        self.assertIn("g.status='defeated'", fight_query.args[0])

        fetch.side_effect = [{"payload": self.receipt}, None]
        self.assertIsNone(misty_isle_secret._nox_victory(db, self.origin))

        for wrong_receipt in (
            self.receipt | {"kind": "administrative_outcome"},
            self.receipt | {"group_key": [1435, 0, 99]},
        ):
            with self.subTest(receipt=wrong_receipt):
                db.execute.reset_mock()
                fetch.side_effect = [{"payload": wrong_receipt}]
                self.assertIsNone(misty_isle_secret._nox_victory(db, self.origin))
                db.execute.assert_called_once()
