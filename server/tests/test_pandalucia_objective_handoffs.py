"""Public Pandalucia objectives unlock the next chapter before dungeon entry."""

from datetime import datetime, timezone
import json
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from test_mission_toolkit_core import objective, quest, state
from wakfu_server.achievements import (
    conversation,
    conversation_turnin,
    mission_toolkit,
    pandalucia_ghost_ambush,
    service,
    source_quest_encounters,
    storage,
)


class PandaluciaHandoffTests(TestCase):
    def setUp(self):
        self.db = Mock()
        self.store = SimpleNamespace(
            now=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc)
        )
        self.character = dict(id=7, account_id=5, level=186, instance_id=0, map_id=1135)
        self.start_patch = lambda *args, **kw: self.enterContext(
            patch.object(*args, **kw)
        )
        self.start_patch(service, "_owner")
        self.start_patch(service, "drain_rewards", return_value=[])
        self.record = self.start_patch(storage, "record_event", return_value=True)
        self.save = self.start_patch(storage, "store")
        self.load = self.start_patch(mission_toolkit, "_load")

    def publication(self, filename, target, gate):
        path = Path(mission_toolkit.__file__).with_name("mission_profiles") / filename
        doc = json.loads(path.read_text())
        self.db.execute.return_value.fetchone.return_value = dict(profile_id=doc["id"])
        native = quest(
            target,
            [objective(9651 if target == 4671 else 9670)],
            criteria=f"GetRealLevel() >= 186 and IsAchievementObjectiveComplete({gate})",
        )
        self.load.return_value = dict(
            activations={("character_ready", 0): doc["activations"]},
            native={target: native},
        )

    def check_result(self, packets, parent, earned, target):
        self.record.assert_called_once()
        self.save.assert_called_once()
        saved = self.save.call_args.args[2]
        self.assertEqual(saved["running"], [parent, target])
        self.assertEqual(saved["tracking"], [target])
        self.assertIn(earned, saved["objectives"])
        self.assertEqual(saved["completed"], [])
        changed = [
            (op, struct.unpack_from(">i", body, 8)[0])
            for op, body in packets
            if op in (13832, 13312)
        ]
        self.assertEqual(changed, [(13832, earned), (13312, target)])
        self.assertEqual(
            mission_toolkit.activate_earned_successor(
                self.db, self.store, self.character, saved, parent, earned, 1
            ),
            {},
        )
        self.load.assert_called_once()

    def test_full_synosore_payment_starts_canyon_before_entry(self):
        self.publication("pandalucia-forest-visit.json", 4671, 9649)
        native = dict(
            quest(4670, [objective(9649), objective(9650)]), cjU=0, cjL=0, getDuration=0
        )
        self.start_patch(storage, "load_locked", return_value=state(running=[4670]))
        self.start_patch(
            conversation,
            "authorize_fact",
            return_value=dict(
                kind="qualified_native_quest_conversation_v1",
                character_id=7,
                account_id=5,
                native_definition_sha256=conversation._digest(native),
                quest_id=4670,
                objective_id=9649,
            ),
        )
        self.start_patch(mission_toolkit, "settle", return_value=[])
        payment = self.enterContext(
            patch(
                "wakfu_server.native_generic_rewards._payment",
                return_value=(self.character, [], []),
            )
        )
        basket = tuple(
            conversation_turnin.TurnInRequirement(ref, qty)
            for ref, qty in ((23685, 4), (27093, 1000), (21669, 4))
        )
        result = conversation_turnin.settle(
            self.db,
            self.store,
            self.character,
            object(),
            SimpleNamespace(quest_id=4670, objective_id=9649),
            native,
            basket,
            speaker_row={},
            node_id=4480,
            choice_id=11560,
        )
        self.assertEqual(payment.call_count, 3)
        self.check_result(result["packets"], 4670, 9649, 4671)

    def test_ghost_victory_starts_tomb_before_reporting(self):
        self.publication("pandalucia-tomb-and-summary.json", 4674, 9667)
        self.character["map_id"] = 1252
        native = quest(4673, [objective(9667), objective(9680)])
        self.start_patch(
            source_quest_encounters,
            "_eligible",
            return_value=(state(running=[4673]), native),
        )
        row = dict(id=pandalucia_ghost_ambush.BINDING, quest_id=4673, objective_id=9667)
        packets = source_quest_encounters._advance(
            self.db,
            self.store,
            self.character,
            row,
            event_key="quest-source-victory:" + row["id"],
            evidence=dict(owner=7),
        )
        self.check_result(packets, 4673, 9667, 4674)

    def test_publication_native_criterion_and_real_level_are_required(self):
        self.publication("pandalucia-forest-visit.json", 4671, 9649)
        for level, instance, earned in (
            (185, 0, [9649]),
            (186, 1, [9649]),
            (186, 0, []),
            (186, 0, [9649]),
        ):
            current = state(running=[4670], objectives=earned)
            if level == 186 and instance == 0 and earned:
                self.load.return_value["native"][4671][
                    "cjI"
                ] = "IsAchievementObjectiveComplete(9999)"
            self.assertEqual(
                mission_toolkit.activate_earned_successor(
                    self.db,
                    self.store,
                    dict(self.character, level=level, instance_id=instance),
                    current,
                    4670,
                    9649,
                    1,
                ),
                {},
            )
            self.assertEqual(current["running"], [4670])
        self.db.execute.return_value.fetchone.return_value = None
        self.assertEqual(
            mission_toolkit.activate_earned_successor(
                self.db,
                self.store,
                self.character,
                state(objectives=[9649]),
                4670,
                9649,
                1,
            ),
            {},
        )
