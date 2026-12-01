"""Test the exact native issuer and durable hunt certificate boundary."""

from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.achievements import ouginak_certificate as certificate


class OuginakCertificateTest(TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.transaction.side_effect = nullcontext
        self.store = Mock()
        self.character = {"account_id": 31, "id": 18, "map_id": 711}
        self.actor = {"map_id": 711, "reference_id": 2786}
        self.before = {"running": [3878], "objectives": [8274]}
        self.proof = self.enterContext(patch.object(certificate, "earned"))
        self.progress = self.enterContext(
            patch.object(certificate.mission_toolkit, "settle", return_value=[])
        )
        self.state = self.enterContext(
            patch.object(
                certificate.storage,
                "load_locked",
                return_value={"objectives": [8274, 8268]},
            )
        )
        self.grant = self.enterContext(
            patch.object(certificate.rewards, "_item", return_value=["item"])
        )

    def settle(self, action=432):
        return certificate.settle(
            self.db, self.store, self.character, self.before, self.actor, action
        )

    def test_claim_requires_hunt_proof_and_actual_native_issuer(self):
        self.proof.return_value = False
        self.assertEqual(self.settle(action=1464), [])
        self.proof.assert_not_called()
        self.assertTrue(self.settle())
        self.proof.assert_called_once_with(self.db, self.character)
        self.progress.assert_not_called()
        self.grant.assert_not_called()

    def test_payment_or_progress_cannot_be_replayed(self):
        self.proof.return_value = True
        self.assertEqual(self.settle(), ["item"])
        self.grant.assert_called_once_with(
            self.db, self.store, self.character, 24202, 1
        )
        self.before["objectives"].append(8268)
        self.assertEqual(self.settle(), [])
        self.grant.assert_called_once()

    def test_no_item_when_objective_does_not_settle(self):
        self.proof.return_value = True
        self.state.return_value = {"objectives": [8274]}
        self.assertEqual(self.settle(), [])
        self.grant.assert_not_called()
