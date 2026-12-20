"""Regional journals consume a real, owned environmental success."""

from copy import deepcopy
from hashlib import sha256
import struct
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import json

from wakfu_server.achievements import mission_toolkit_contract, mission_toolkit_planner
from wakfu_server.objectives import mine_environmental_mission as producer


class MineEnvironmentalMissionTest(TestCase):
    def setUp(self):
        self.location = dict(map_id=1210, instance_id=0, region_id=84001)
        self.character = dict(id=369, account_id=293, level=90, **self.location)
        self.event = dict(
            instance_id=815, map_id=1210, world_instance_id=0, region_id=84001
        )
        self.participant = dict(
            instance_id=815,
            account_id=293,
            character_id=369,
            joined_at_ms=80,
            completed_at_ms=100,
            eligible=True,
        )
        self.delivery = dict(
            kind="completed",
            instance_id=815,
            account_id=293,
            character_id=369,
            created_at_ms=100,
        )
        self.state = dict(
            active=[4288, 4697],
            running=[4288, 4697],
            completed=[4696],
            objectives=[9730],
            completion_dates={"4696": 90},
            variables={},
            tracking=[],
            recent=[],
        )
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = {
            "entitlement_id": 917,
            "scheduled": True,
        }
        self.store = SimpleNamespace(character=Mock(return_value=self.character))

    def apply(self, **kwargs):
        args = dict(
            event=self.event,
            participant=self.participant,
            delivery=self.delivery,
            location=self.location,
        )
        args.update(kwargs)
        return producer.settle(self.db, self.store, **args)

    def test_owned_success_and_native_journal(self):
        with (
            patch.object(producer.storage, "load_locked", return_value=self.state),
            patch.object(
                producer.mission_toolkit, "settle", return_value=[(1, b"update")]
            ) as settle,
        ):
            self.assertEqual(self.apply(), [(1, b"update")])
        self.assertEqual(
            self.db.execute.call_args.args[1], (815, 293, 369, 100, 1210, 84001)
        )
        settle.assert_called_once_with(
            self.db,
            self.store,
            self.character,
            "environmental-entitlement:917",
            "environmental_completed",
            84001,
        )
        defs = {
            4697: dict(
                native_class="aJM",
                aqb=False,
                d=4697,
                cjI="IsAchievementRunning(4288) and IsAchievementObjectiveComplete(9730)",
                cjJ=[
                    dict(d=9741, ckb=True, ckc="", cke="", ckf=[]),
                    dict(
                        d=9742,
                        ckb=True,
                        ckc="IsAchievementObjectiveComplete(9741)",
                        cke="",
                        ckf=[],
                    ),
                ],
                cjK=[],
            )
        }
        profile = json.loads(
            (
                Path(producer.__file__).parents[1]
                / "achievements"
                / "mission_profiles"
                / "brakmar-mine-environment.json"
            ).read_text()
        )
        mission_toolkit_contract.validate(profile, defs)
        event = dict(kind="environmental_completed", reference=84001, quantity=1)
        after, rewards, objectives, finished = mission_toolkit_planner.plan(
            self.state,
            defs,
            profile,
            event,
            character=self.character,
            store=None,
            now_ms=102,
        )
        self.assertEqual((objectives, rewards, finished), ([9741], [], []))
        self.assertEqual(after["running"], [4288, 4697])
        self.assertEqual(after["objectives"], [9730, 9741])

    def test_riktus_plain_requires_the_actual_didi_assignment_and_fresh_success(self):
        self.location.update(map_id=1134, region_id=79001)
        self.character.update(self.location)
        self.event.update(map_id=1134, region_id=79001)
        self.state.update(running=[4257, 4258], objectives=[8787], completed=[])
        payload = dict(
            kind="qualified_native_conversation_activation_v1",
            speaker_id=-2251799934994792,
            quest_id=4258,
            native_definition_sha256=producer._DIDI_DEFINITION,
        )
        entitlement = dict(entitlement_id=917, scheduled=True)
        activation = dict(payload=payload, accepted=90)
        with (
            patch.object(producer.storage, "load_locked", return_value=self.state),
            patch.object(
                producer.mission_toolkit, "settle", return_value=[(1, b"update")]
            ) as settle,
        ):
            self.assertEqual(
                self.apply(location=dict(self.location, region_id=79101)), []
            )
            self.db.execute.assert_not_called()
            self.db.execute.return_value.fetchone.side_effect = [
                None,
                dict(activation, accepted=101),
                dict(activation, payload=dict(payload, speaker_id=-1)),
                activation,
                dict(entitlement, scheduled=False),
                activation,
                entitlement,
            ]
            for _ in range(4):
                self.assertEqual(self.apply(), [])
            settle.assert_not_called()
            self.assertEqual(self.apply(), [(1, b"update")])
            settle.assert_called_once_with(
                self.db,
                self.store,
                self.character,
                "environmental-entitlement:917",
                "environmental_completed",
                79001,
            )
            self.state["objectives"].append(8818)
            self.db.execute.return_value.fetchone.side_effect = [
                entitlement,
                {
                    "payload": dict(
                        kind="environmental_completed",
                        reference=79001,
                        map_id=1134,
                        quantity=1,
                    )
                },
            ]
            self.assertEqual(self.apply(), [(13832, struct.pack(">qi", 369, 8818))])
            self.assertEqual(settle.call_count, 1)

    def test_scope_non_winner_stale_missing_and_duplicate_are_inert(self):
        with (
            patch.object(producer.storage, "load_locked", return_value=self.state),
            patch.object(producer.mission_toolkit, "settle") as settle,
        ):
            wrong_facts = (
                dict(event=dict(self.event, region_id=86901)),
                dict(event=dict(self.event, world_instance_id=42)),
                dict(location=dict(self.location, region_id=86901)),
                dict(event=dict(self.event, map_id=1137)),
                dict(participant=dict(self.participant, account_id=70)),
                dict(participant=dict(self.participant, character_id=370)),
                dict(participant=dict(self.participant, completed_at_ms=None)),
                dict(participant=dict(self.participant, eligible=False)),
                dict(delivery=dict(self.delivery, kind="progress")),
                dict(delivery=dict(self.delivery, created_at_ms=101)),
                dict(
                    participant=dict(self.participant, completed_at_ms=89),
                    delivery=dict(self.delivery, created_at_ms=89),
                ),
            )
            for data in wrong_facts:
                with self.subTest(**data):
                    self.assertEqual(self.apply(**data), [])
            self.assertFalse(self.db.execute.called)
            self.db.execute.return_value.fetchone.return_value = None
            self.assertEqual(self.apply(), [])
            self.db.execute.return_value.fetchone.return_value = {
                "entitlement_id": 917,
                "scheduled": False,
            }
            self.assertEqual(self.apply(), [])
            self.db.reset_mock()
            for changes in (
                dict(running=[4288]),
                dict(completed=[]),
            ):
                previous = deepcopy(self.state)
                self.state.update(changes)
                self.assertEqual(self.apply(), [])
                self.state.update(previous)
            self.assertFalse(self.db.execute.called)
            settle.assert_not_called()

    def test_retry_replays_the_same_absolute_objective_for_an_unacknowledged_result(
        self,
    ):
        self.state["objectives"].append(9741)
        expected_payload = dict(
            kind="environmental_completed", reference=84001, map_id=1210, quantity=1
        )
        self.db.execute.return_value.fetchone.side_effect = [
            {"entitlement_id": 917, "scheduled": False},
            {"payload": expected_payload},
        ]
        with (
            patch.object(producer.storage, "load_locked", return_value=self.state),
            patch.object(producer.mission_toolkit, "settle") as settle,
        ):
            self.assertEqual(self.apply(), [(13832, struct.pack(">qi", 369, 9741))])
            token_digest = sha256(b"environmental-entitlement:917").hexdigest()
            params = self.db.execute.call_args.args[1]
            self.assertEqual(
                params,
                (369, f"mission-toolkit:environmental_completed:84001:{token_digest}"),
            )
            self.db.reset_mock()
            self.assertEqual(
                self.apply(delivery=dict(self.delivery, acknowledged_at_ms=101)), []
            )
            self.db.execute.assert_not_called()
            settle.assert_not_called()
