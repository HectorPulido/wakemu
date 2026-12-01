import struct
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from wakfu_server import misty_sanctuary_crucibles as crucibles


def deposit_body(*rows, kamas=0):
    return struct.pack(">q", kamas) + b"".join(
        struct.pack(">ii", reference, quantity) for reference, quantity in rows
    )


class MistySanctuaryCrucibleTest(unittest.TestCase):
    def setUp(self):
        self.forest = crucibles.CRUCIBLES[35125]
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        self.row = {"opening_id": 0, "opened_at": None, "contributions": {}}
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = self.row

    def deposit(self, body, *, clock=None, expected_opening_id=None):
        return crucibles.deposit(
            self.db,
            self.forest,
            10,
            body,
            clock=clock or (lambda: self.now),
            expected_opening_id=self.row["opening_id"]
            if expected_opening_id is None
            else expected_opening_id,
        )

    def test_locked_collector_wire(self):
        request = deposit_body((31827, 23), (31764, 2))
        contributions = crucibles.read_deposit(self.forest, request)
        self.assertEqual(contributions, {31827: 23, 31764: 2})
        self.assertEqual(
            crucibles.contents_packet(self.forest, contributions),
            (13854, struct.pack(">qqhiiii", 35125, 0, 2, 31764, 2, 31827, 23)),
        )

    def test_rejects_malformed_or_foreign_contributions_before_locking_or_debit(self):
        for body in (
            b"",
            b"\x00" * 15,
            deposit_body((31827, 0)),
            deposit_body((31827, -1)),
            deposit_body((31827, 101)),
            deposit_body((31819, 1)),
            deposit_body((31827, 1), (31827, 1)),
            deposit_body((31827, 1), kamas=1),
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.deposit(body)
        self.db.execute.assert_not_called()

    @patch.object(crucibles.dungeon_entry_payment, "consume")
    def test_final_partial_contribution_opens_the_shared_cycle_once(self, consume):
        consume.return_value = ({"uid": 24, "consumed": 1},)
        self.row["contributions"] = {
            str(reference): goal for reference, goal in self.forest.requirements
        }
        self.row["contributions"]["31764"] = 4
        self.assertEqual(
            self.deposit(deposit_body((31764, 1))),
            (
                1,
                self.now,
                dict(self.forest.requirements),
                [(12470, struct.pack(">qh", 24, -1))],
            ),
        )
        self.assertIn("FOR UPDATE", self.db.execute.call_args_list[0].args[0])
        consume.assert_called_once_with(self.db, (10,), 31764, 1)
        self.assertEqual(self.db.execute.call_args.args[1][1:], (1, self.now, 35125))
        self.row.update(opening_id=1, opened_at=self.now)
        with self.assertRaisesRegex(ValueError, "already open"):
            self.deposit(deposit_body((31764, 1)))
        self.assertEqual(consume.call_count, 1)

    @patch.object(crucibles.dungeon_entry_payment, "consume")
    def test_excess_and_unavailable_items_never_write_collector_state(self, consume):
        self.row["contributions"] = {"31827": 99}
        with self.assertRaisesRegex(ValueError, "exceed"):
            self.deposit(deposit_body((31827, 2), (31764, 1)))
        consume.assert_not_called()
        consume.side_effect = ValueError("Item unavailable")
        with self.assertRaisesRegex(ValueError, "Item unavailable"):
            self.deposit(deposit_body((31764, 1)))
        self.assertTrue(
            all("FOR UPDATE" in call.args[0] for call in self.db.execute.call_args_list)
        )

    @patch.object(crucibles.dungeon_entry_payment, "consume")
    def test_exact_expiry_resets_counts_but_retains_opening_identity(self, consume):
        consume.return_value = ({"uid": 24, "consumed": 1},)
        self.row.update(
            opening_id=2,
            opened_at=self.now - timedelta(hours=1),
            contributions={
                str(reference): goal for reference, goal in self.forest.requirements
            },
        )
        active_at = self.now - timedelta(milliseconds=1)
        self.assertEqual(
            crucibles.state(self.db, self.forest, now=active_at),
            (2, self.row["opened_at"], dict(self.forest.requirements)),
        )
        self.assertEqual(
            crucibles.state(self.db, self.forest, now=self.now), (2, None, {})
        )
        self.assertEqual(
            self.deposit(deposit_body((31827, 1))),
            (2, None, {31827: 1}, [(12470, struct.pack(">qh", 24, -1))]),
        )
        consume.assert_called_once_with(self.db, (10,), 31827, 1)

    @patch.object(crucibles.dungeon_entry_payment, "consume")
    def test_stale_browse_cannot_contribute_to_the_next_cycle(self, consume):
        self.row.update(opening_id=2, opened_at=self.now - timedelta(hours=1))
        with self.assertRaisesRegex(ValueError, "Reopen"):
            self.deposit(deposit_body((31827, 1)), expected_opening_id=1)
        consume.assert_not_called()
