"""Owner-scoped native Read affordance and Pandora mission producer."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import pandora_research_ledger as ledger


class PandoraResearchLedgerTests(unittest.TestCase):
    def setUp(self):
        self.character = dict(
            id=369,
            account_id=293,
            map_id=839,
            instance_id=0,
            **dict(zip("xyz", ledger.APPROACH)),
        )
        self.journal = dict(running=[1954], objectives=[3967])
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = {"state": self.journal}
        self.store = SimpleNamespace(
            connection=lambda: nullcontext(self.db),
            character=Mock(return_value=dict(self.character)),
        )
        self.request = struct.pack(">qHH", ledger.OBJECT_ID, 0, 0)

    def test_native_read_and_book_visual_are_owner_phase_only(self):
        ((opcode, body),) = ledger.scene_packets(self.db, self.character)
        self.assertEqual((opcode, struct.unpack_from(">h", body)[0]), (13664, 2))
        visual, visual_template, definition_bytes = struct.unpack_from(">qqH", body, 2)
        self.assertEqual((visual, visual_template), (ledger.VISUAL_ID, 33110))
        offset = 2 + 18 + definition_bytes + 8
        action, action_template, action_bytes = struct.unpack_from(">qqH", body, offset)
        self.assertEqual((action, action_template), (ledger.OBJECT_ID, 19825))
        self.assertIn(
            b"{1;desc.mru.read}", body[offset + 18 : offset + 18 + action_bytes]
        )
        for unavailable in (
            dict(running=[], objectives=[3967]),
            dict(running=[1954], objectives=[]),
            dict(running=[1954], objectives=[3967, 3968]),
        ):
            self.db.execute.return_value.fetchone.return_value = {"state": unavailable}
            self.assertEqual(ledger.scene_packets(self.db, self.character), ())
        for foreign in (
            dict(self.character, map_id=838),
            dict(self.character, instance_id=7),
        ):
            self.assertEqual(ledger.scene_packets(self.db, foreign), ())
        self.assertEqual(
            ledger.remove_packets(),
            ((13082, struct.pack(">hqq", 2, ledger.OBJECT_ID, ledger.VISUAL_ID)),),
        )

    def test_only_exact_current_leased_pose_reaches_toolkit(self):
        with (
            patch.object(ledger, "_guard"),
            patch.object(ledger.storage, "load_locked") as progress,
            patch.object(
                ledger.mission_toolkit, "settle", return_value=[(13832, b"done")]
            ) as settle,
        ):
            for wrong in (
                struct.pack(">qHH", ledger.OBJECT_ID, 1, 0),
                struct.pack(">qHH", ledger.OBJECT_ID, 0, 1),
                struct.pack(">qHH", ledger.VISUAL_ID, 23, 0),
            ):
                self.assertTrue(ledger.recognizes(wrong))
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    ledger.read(
                        self.store,
                        293,
                        "A",
                        self.character,
                        wrong,
                        loaded=True,
                        blocked=False,
                    )
            self.assertFalse(ledger.recognizes(struct.pack(">qHH", 22339, 0, 0)))
            with self.assertRaisesRegex(ValueError, "Foreign"):
                ledger.read(
                    self.store,
                    294,
                    "A",
                    self.character,
                    self.request,
                    loaded=True,
                    blocked=False,
                )
            with patch.object(ledger, "_leased_owner") as owner:
                self.store.character.return_value = dict(self.character, x=0)
                with self.assertRaisesRegex(ValueError, "Stand beside"):
                    ledger.read(
                        self.store,
                        293,
                        "A",
                        self.character,
                        self.request,
                        loaded=True,
                        blocked=False,
                    )
                self.store.character.return_value = dict(self.character, instance_id=10)
                with self.assertRaisesRegex(ValueError, "Stand beside"):
                    ledger.read(
                        self.store,
                        293,
                        "A",
                        self.character,
                        self.request,
                        loaded=True,
                        blocked=False,
                    )
                settle.assert_not_called()
                self.store.character.return_value = dict(self.character)
                progress.side_effect = [
                    self.journal,
                    dict(running=[], objectives=[3967, 3968]),
                ]
                self.assertEqual(
                    ledger.read(
                        self.store,
                        293,
                        "A",
                        self.character,
                        self.request,
                        loaded=True,
                        blocked=False,
                    ),
                    [(13832, b"done")],
                )
                self.assertEqual(owner.call_args.args[-2:], ("A", self.character))
                settle.assert_called_once_with(
                    self.db,
                    self.store,
                    self.character,
                    "pandora-research-ledger:369",
                    "generic_action_completed",
                    ledger.OBJECT_ID,
                )


if __name__ == "__main__":
    unittest.main()
