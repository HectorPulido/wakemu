import struct
import unittest
from unittest.mock import patch

from wakfu_server import owned_story_controller as controller
from wakfu_server import owned_story_generic_transfer as transfer


class SourceTransaction:
    def __init__(self, exit_row, receipt):
        self.exit_row = exit_row
        self.receipt = receipt
        self.result = None

    def execute(self, statement, parameters):
        if "dungeon_transition_outbox" in statement:
            self.result = self.exit_row
        elif "character_achievement_events" in statement:
            self.result = {"payload": self.receipt} if self.receipt else None
        else:
            raise AssertionError(statement)
        return self

    def fetchone(self):
        return self.result


class OwnedGenericTransferSourceTests(unittest.TestCase):
    def setUp(self):
        self.instance = 911
        self.character = {
            "id": 241,
            "map_id": 602,
            "instance_id": 0,
            "x": 6,
            "y": -90,
            "z": 0,
        }
        self.target = {
            "key": "quest-generic-697-20088-400",
            "destination_id": 400,
            "native_generic_entry": {
                "private_source": {
                    "controller_id": "harebourg-excavation-602",
                    "handoff_step": "wobot-escape",
                    "phase_quests": [1424],
                }
            },
        }
        self.entry = struct.pack(">qHH", 20088, 0, 0)
        self.source = {
            "schema": controller.SCHEMA,
            "id": "harebourg-excavation-602",
            "map_id": 602,
            "maximum_members": 1,
            "provenance": "Authenticated controlled source fixture.",
            "admission": {
                "quest_id": 1421,
                "objective_id": 2613,
                "continuation_quest_id": 1492,
            },
            "steps": [
                {
                    "id": "wobot-calibrated",
                    "kind": "interactive",
                    "reference": 20146,
                    "requires": [],
                    "effects": [],
                    "evidence": "Scoped source calibration.",
                },
                {
                    "id": "wobot-escape",
                    "kind": "interactive",
                    "reference": 20088,
                    "requires": ["wobot-calibrated"],
                    "effects": [],
                    "evidence": "Scoped handoff.",
                },
            ],
            "generic_transfers": [
                {
                    "schema": transfer.SCHEMA,
                    "source_id": 20088,
                    "effect_reference": 400,
                    "target_route_key": self.target["key"],
                    "requires": ["wobot-calibrated"],
                    "evidence": "Exact native handoff.",
                }
            ],
        }
        self.db = SourceTransaction(
            {"context_route_key": "private-source", "context_policy_version": 2},
            {
                "schema": controller.SCHEMA,
                "profile_sha256": controller._digest(self.source),
                "owner": self.character["id"],
                "instance_id": self.instance,
                "step": "wobot-escape",
                "evidence": {"object_id": 20088, "action": 0, "parameter": 0},
            },
        )
        self.permit = transfer._PrivateSourcePermit(self.db, self.instance)

    def authorize(self, *, permit=None, body=None):
        with patch(
            "wakfu_server.dungeon_runtime_config.pinned_configuration",
            return_value={"topology": {"owned_story_controller": self.source}},
        ):
            return transfer.authorized_source(
                self.db,
                self.character,
                self.target,
                self.entry if body is None else body,
                permit,
            )

    def test_exact_private_handoff_requires_same_transaction_and_pending_exit(self):
        self.assertTrue(self.authorize(permit=self.permit))
        self.assertFalse(self.authorize())
        self.assertFalse(
            self.authorize(
                permit=transfer._PrivateSourcePermit(object(), self.instance)
            )
        )
        self.db.exit_row = None
        self.assertFalse(self.authorize(permit=self.permit))

    def test_exact_private_handoff_rejects_foreign_receipt_and_source(self):
        self.assertFalse(
            self.authorize(permit=self.permit, body=struct.pack(">qHH", 20146, 0, 0))
        )
        self.db.receipt["owner"] += 1
        self.assertFalse(self.authorize(permit=self.permit))
