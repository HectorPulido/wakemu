import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import misty_isle_forest_orb as orb
from wakfu_server import quest_inventory
from wakfu_server.achievements import storage


class MistyIsleForestOrbTests(unittest.TestCase):
    owner = dict(id=7, map_id=1436, instance_id=0)
    qualified = dict(completed=[5340], objectives=[11299, 11300])

    def test_exact_filed_report_grants_one_personal_orb_and_native_packet(self):
        db = Mock()
        awarded = dict(character_id=7, reference=32420, quantity=1)
        db.execute.return_value.fetchone.side_effect = [
            {"report": True},
            awarded,
            {"report": True},
        ]
        with (
            patch.object(storage, "load_locked", return_value=self.qualified),
            patch.object(storage, "record_event", side_effect=(True, False)) as receipt,
            patch.object(quest_inventory, "load", side_effect=([], [], [awarded])),
        ):
            expected = [(13879, struct.pack(">qBih", 7, 0, 32420, 1))]
            self.assertEqual(orb.grant_for_report(db, self.owner), expected)
            self.assertEqual(orb.grant_for_report(db, self.owner), [])
        query, evidence = db.execute.call_args_list[0].args
        self.assertIn("payload @>", query)
        self.assertEqual(evidence[:2], (self.owner["id"], orb.REPORT_KEY))
        self.assertEqual(evidence[2].obj, orb.REPORT_FACTS)
        receipt.assert_called_with(
            db,
            self.owner["id"],
            orb.ENTITLEMENT_KEY,
            {"kind": "misty_isle_forest_orb_report", "reference": 32420, "quantity": 1},
        )
        self.assertEqual(db.execute.call_args_list[1].args[1], (7, 32420, 1))

    def test_missing_prerequisites_or_already_used_orb_do_not_emit_credit(self):
        for owner, journal in (
            (dict(self.owner, map_id=1401), self.qualified),
            (dict(self.owner, instance_id=25), self.qualified),
            (self.owner, dict(completed=[], objectives=[11299, 11300])),
            (self.owner, dict(completed=[5340], objectives=[11300])),
            (self.owner, dict(completed=[5340], objectives=[11299])),
            (self.owner, dict(completed=[5340], objectives=[11299, 11300, 11203])),
        ):
            with self.subTest(owner=owner, journal=journal):
                db = Mock()
                with (
                    patch.object(storage, "load_locked", return_value=journal),
                    patch.object(storage, "record_event") as receipt,
                    patch.object(quest_inventory, "grant") as grant,
                ):
                    self.assertEqual(orb.grant_for_report(db, owner), [])
                db.execute.assert_not_called()
                receipt.assert_not_called()
                grant.assert_not_called()

    def test_progress_alone_is_insufficient_and_held_orb_is_not_duplicated(self):
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [None, {"report": True}]
        with (
            patch.object(storage, "load_locked", return_value=self.qualified),
            patch.object(storage, "record_event", return_value=True) as receipt,
            patch.object(
                quest_inventory,
                "load",
                return_value=[dict(character_id=7, reference=32420, quantity=1)],
            ),
            patch.object(quest_inventory, "grant") as grant,
        ):
            self.assertEqual(orb.grant_for_report(db, self.owner), [])
            receipt.assert_not_called()
            self.assertEqual(orb.grant_for_report(db, self.owner), [])
            receipt.assert_called_once()
            grant.assert_not_called()
