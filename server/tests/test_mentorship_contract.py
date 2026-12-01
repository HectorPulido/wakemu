import json
from pathlib import Path
from copy import deepcopy
import unittest

from wakfu_server.achievements import mission_toolkit_contract
from wakfu_server.achievements import mission_toolkit_planner
from wakfu_server.achievements import mission_progress
from wakfu_server.maps import dungeon_criteria


PROFILE = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/achievements/mission_profiles/mentorship.json"
)


def native_definition(quest_id, objective_id, *, hidden, criterion):
    return {
        "d": quest_id,
        "native_class": "aJM",
        "aqb": hidden,
        "cjI": criterion,
        "cjJ": [
            {
                "d": objective_id,
                "ckb": True,
                "ckc": "",
                "ckd": [],
                "cke": "",
                "ckf": [],
                "native_class": "aJN",
            }
        ],
        "cjU": 0,
        "cjL": 0,
        "getDuration": 0,
        "cjK": [],
    }


class MentorshipContractTests(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads(PROFILE.read_text())
        self.definitions = {
            2964: native_definition(
                2964, 6201, hidden=True, criterion="not IsNewPlayer()"
            ),
            2965: native_definition(
                2965, 6202, hidden=True, criterion="not IsNewPlayer()"
            ),
            2966: native_definition(
                2966,
                6205,
                hidden=False,
                criterion="IsNewPlayer() and GetRealLevel() >= 30",
            ),
        }

    def test_profile_binds_only_native_mentor_milestones(self):
        validated = mission_toolkit_contract.validate(self.profile, self.definitions)
        self.assertEqual(
            {(2964, 6201, 30), (2965, 6202, 52), (2966, 6205, 52)},
            {
                (
                    row["quest_id"],
                    row["objective_id"],
                    row["event"]["reference"],
                )
                for row in validated["bindings"]
            },
        )

    def test_hidden_mentor_exception_is_exact_and_fail_closed(self):
        changed = deepcopy(self.definitions)
        changed[2964]["cjJ"][0]["d"] = 6203
        with self.assertRaises(ValueError):
            mission_toolkit_contract.validate(self.profile, changed)

    def test_native_new_player_predicate_requires_owned_context(self):
        newcomer = {
            "id": 1,
            "account_id": 1,
            "level": 30,
            "_native_is_new_player": True,
        }
        experienced = {**newcomer, "_native_is_new_player": False}
        self.assertTrue(
            dungeon_criteria.evaluate(
                None,
                "IsNewPlayer() and GetRealLevel() >= 30",
                character=newcomer,
            )
        )
        self.assertFalse(
            dungeon_criteria.evaluate(
                None,
                "IsNewPlayer() and GetRealLevel() >= 30",
                character=experienced,
            )
        )
        with self.assertRaisesRegex(ValueError, "Missing locally qualified"):
            dungeon_criteria.evaluate(None, "IsNewPlayer()", character={"level": 30})

    def test_counted_plan_completes_exact_hidden_mentor_and_rejects_other_hidden(self):
        character = {
            "id": 17,
            "account_id": 28,
            "map_id": 527,
            "instance_id": 0,
            "level": 52,
            "_native_is_new_player": False,
        }
        state = {
            "variables": {},
            "tracking": [],
            "recent": [],
            "completion_dates": {},
            "objectives": [],
            "running": [],
            "completed": [],
        }
        counts = {6201: 0, 6202: 0, 6205: 0}
        for milestone, quest, objective in ((30, 2964, 6201), (52, 2965, 6202)):
            planned = mission_toolkit_planner.plan_counted(
                state,
                self.definitions,
                self.profile,
                {
                    "kind": "mentor_newcomer_milestone",
                    "reference": milestone,
                    "quantity": 1,
                },
                character=character,
                store=None,
                now_ms=1_800_000_000_000,
                objective_counts=counts,
            )
            after, _, objectives, completed, counts = planned
            self.assertIn(objective, objectives)
            self.assertIn(quest, completed)
            self.assertIn(objective, after["objectives"])
            self.assertIn(quest, after["completed"])

        unrelated = native_definition(
            2999, 6299, hidden=True, criterion="not IsNewPlayer()"
        )
        unrelated_state = {**state, "running": [2999]}
        with self.assertRaisesRegex(
            ValueError, "Invalid native quest objective transition"
        ):
            mission_progress.advance_objective(
                unrelated_state,
                unrelated,
                6299,
                character=character,
                store=None,
                now_ms=1_800_000_000_000,
            )


if __name__ == "__main__":
    unittest.main()
