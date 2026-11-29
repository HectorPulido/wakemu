import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import wakfu_server
from wakfu_server.achievements import mission_toolkit, native_dungeon_entry_objectives


class NativeDungeonEntryObjectiveTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.store = Mock()
        self.owner = {"id": 27, "account_id": 12, "map_id": 1397, "instance_id": 123}
        self.entry = {
            "event_id": 789,
            "definition_id": 73,
            "entry_map_id": 1384,
            "entry_object_id": 34748,
            "entry_destination_id": 4634,
        }
        routes = {
            (1384, 34748, 4634): SimpleNamespace(definition_id=73, start_map_id=1397)
        }
        self.resolver = Mock(side_effect=lambda *route: routes.get(route))
        self.enterContext(
            patch.object(
                wakfu_server,
                "dungeon_instances",
                SimpleNamespace(route_for_entry=self.resolver),
                create=True,
            )
        )

    def test_native_private_entry_uses_a_stable_per_owner_outbox_receipt(self):
        self.db.execute.return_value.fetchone.return_value = self.entry
        with patch.object(
            mission_toolkit, "settle", return_value=[(1, b"")]
        ) as publish:
            result = native_dungeon_entry_objectives.settle(
                self.db, self.store, self.owner
            )
        self.assertEqual(result, [(1, b"")])
        publish.assert_called_once_with(
            self.db,
            self.store,
            self.owner,
            token="native-dungeon-admission:789",
            kind="dungeon_entered",
            reference=73,
        )
        self.assertEqual(self.db.execute.call_args.args[1], (123, 1397, 27))
        self.assertIn("o.transition_kind='enter'", self.db.execute.call_args.args[0])
        self.resolver.assert_called_once_with(1384, 34748, 4634)

    def test_public_location_unissued_receipt_and_wrong_route_grant_no_credit(self):
        with patch.object(mission_toolkit, "settle") as publish:
            for owner, receipt in (
                (dict(self.owner, instance_id=0), self.entry),
                (self.owner, None),
                (self.owner, dict(self.entry, entry_destination_id=4624)),
            ):
                with self.subTest(owner=owner, receipt=receipt):
                    self.db.execute.return_value.fetchone.return_value = receipt
                    self.assertEqual(
                        native_dungeon_entry_objectives.settle(
                            self.db, self.store, owner
                        ),
                        [],
                    )
        publish.assert_not_called()
