"""Receipt-based Last Glimmer settlement and Spirit leader provenance."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import combat_encounter_objective as terminal
from wakfu_server.achievements import spirit_glimmer_mission as mission
from wakfu_server.combat_encounter_objective_facts import objective_result_payload
from wakfu_server.combat_encounter_objective_policy import bound_objective_policy
from wakfu_server.combat_equipment_external_events import ROUND_POLICY


class SpiritGlimmerMissionTests(TestCase):
    def setUp(self):
        self.owner = {"id": 70, "account_id": 39}
        self.policy = bound_objective_policy(5848, 1476)
        self.boundary = {
            "policy": ROUND_POLICY,
            "completed_round": 13,
            "delivered": True,
        }
        self.receipt = terminal.SceneTerminalEventReceipt(
            schema=terminal.RECEIPT_SCHEMA,
            policy=mission.SPIRIT_POLICY,
            version=1,
            fight_id=17,
            map_id=1476,
            boss_actor_id=-8,
            boss_reference=5848,
            objective_key="spirit-native-result",
            boundary_actor_id=70,
            boundary="completed_round",
            table=13,
            score=201_000,
            terminal_kind="native_boss_defeated",
            terminal_root=411013,
            result="success",
            source="actual_completed_objective_round",
            scene_contract_policy=mission.SPIRIT_SCENE,
            admission_digest="a" * 64,
            catalog_revision="b" * 64,
            boundary_receipt_digest=terminal._digest(self.boundary),
        )
        self.fight = SimpleNamespace(
            id=17,
            phase="finished",
            winner=0,
            events=[],
            actors={70: object()},
            _in_play=lambda actor: True,
            native_equipment_completed_rounds={"13": self.boundary},
            native_encounter_objective_policy=self.policy.record(),
            native_encounter_objective_results={
                mission.SPIRIT_POLICY: self.receipt.to_record()
            },
            native_spirit_result_leadership={"actor_id": 70},
            native_encounter_objective_markers={
                mission.SPIRIT_POLICY: {
                    "marker": 9178,
                    "source": "actual_owned_paid_score_boundary",
                    "minimum_score": 200_000,
                    "score": 201_000,
                    "actor_id": 70,
                }
            },
        )

    def test_completed_round_receipt_only_applies_to_first_start(self):
        receipt = {
            "policy": ROUND_POLICY,
            "completed_round": 1,
            "ending_turn": 6,
            "ending_actor": 70,
            "delivered": True,
        }
        self.fight.native_equipment_completed_rounds = {"1": receipt}
        self.fight.native_timeline_round = 2
        self.fight.turn_id = 7
        self.assertEqual(terminal._completed_round(self.fight), 1)

        self.fight.turn_id = 8
        self.assertIsNone(terminal._completed_round(self.fight))

        receipt["ending_turn"] = 8
        with self.assertRaisesRegex(
            ValueError, "actual delivered completed-round receipt"
        ):
            terminal._completed_round(self.fight)

        receipt.update(ending_turn=7, delivered=False)
        with self.assertRaisesRegex(
            ValueError, "actual delivered completed-round receipt"
        ):
            terminal._completed_round(self.fight)

    def test_terminal_verifier_uses_retained_spirit_leader(self):
        profile = {"player_ids": [70], "player_team": 0}
        with (
            patch.object(
                terminal,
                "_admission",
                return_value=(mission.SPIRIT_SCENE, "a" * 64, "b" * 64),
            ),
            patch.object(
                terminal,
                "_score_scope",
                return_value=(profile, SimpleNamespace(id=-8, hp=0)),
            ),
            patch(
                "wakfu_server.maps.boss_score_runtime.staged_score",
                return_value=201_000,
            ),
        ):
            self.assertEqual(
                terminal.verify_scene_terminal_intent(self.fight, self.receipt),
                self.receipt,
            )
            self.fight.native_spirit_result_leadership = {"actor_id": 71}
            with self.assertRaisesRegex(ValueError, "native producer marker"):
                terminal.verify_scene_terminal_intent(self.fight, self.receipt)

    def test_only_matching_owner_receipt_advances_the_running_investigated_quest(self):
        db, store = Mock(), Mock()
        event = {"payload": objective_result_payload(self.receipt)}
        db.execute.return_value.fetchone.return_value = event
        state = {"running": [5697], "objectives": [11662]}
        admission = {
            "status": "cleaned",
            "source": {
                "map_id": 1476,
                "scenario_id": 2710,
                "participant_id": 70,
                "account_id": 39,
                "admission_digest": self.receipt.admission_digest,
                "original_actor_id": -8,
            },
        }
        with (
            patch.object(mission, "spirit_admission", return_value=admission),
            patch.object(mission.storage, "load_locked", return_value=state),
            patch.object(mission, "_advance", return_value=[(100, b"x")]) as advance,
            patch.object(mission.storage, "enqueue_notifications") as notify,
        ):
            self.assertIsNone(
                mission.settle(db, store, {**self.owner, "id": 71}, self.fight)
            )
            state["objectives"].clear()
            self.assertIsNone(mission.settle(db, store, self.owner, self.fight))
            state["objectives"].append(11662)
            db.execute.return_value.fetchone.return_value = None
            self.assertIsNone(mission.settle(db, store, self.owner, self.fight))
            db.execute.return_value.fetchone.return_value = {
                "payload": {**event["payload"], "score": 202_000}
            }
            self.assertIsNone(mission.settle(db, store, self.owner, self.fight))
            db.execute.return_value.fetchone.return_value = event
            outcomes = self.fight.native_encounter_objective_results
            outcomes[mission.SPIRIT_POLICY] = replace(
                self.receipt, table=12
            ).to_record()
            self.assertIsNone(mission.settle(db, store, self.owner, self.fight))
            advance.assert_not_called()
            outcomes[mission.SPIRIT_POLICY] = self.receipt.to_record()

            result = mission.settle(db, store, self.owner, self.fight)
            self.assertEqual(
                result,
                {
                    "packets": [(100, b"x")],
                    "notification_key": "last-glimmer-spirit:17",
                },
            )
            self.assertEqual(
                advance.call_args.args[3:6],
                ({"quest_id": 5697}, 11663, "last-glimmer-spirit:17"),
            )
            notify.assert_called_once_with(
                db, 70, "last-glimmer-spirit:17", [{"opcode": 100, "payload_hex": "78"}]
            )
            state["objectives"].append(11663)
            self.assertIsNone(mission.settle(db, store, self.owner, self.fight))
            advance.assert_called_once()
