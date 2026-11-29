"""Reserve barrel trial tests through the owned object reducer and routed profile."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

from wakfu_server import owned_object_trials, owned_world_barrel_trial


PROFILE = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/maps/owned_object_trial_profiles"
    / "pandalucia-reserve-barrels-1261.configuration.json"
)
WITNESS = [
    [-2, -3, 0],
    [-3, -3, 0],
    [-3, -4, 0],
    [-3, -5, 0],
    [-4, -5, 0],
    [-3, -5, 0],
    [-3, -6, 0],
    [-4, -6, 0],
    [-5, -6, 0],
    [-4, -6, 0],
    [-4, -5, 0],
    [-5, -5, 0],
    [-6, -5, 0],
    [-6, -6, 0],
]
AWARD = {"kind": "quest_objective", "quest_id": 4660, "objective_id": 9576}


class PandaluciaReserveBarrelsTests(unittest.TestCase):
    def setUp(self):
        self.route = json.loads(PROFILE.read_bytes())
        self.policy = owned_object_trials.policy(self.route)
        (self.trial,) = self.policy["trials"]
        self.board = self.trial["program"]

    def movement(self, state, cells):
        return owned_object_trials.reduce(
            self.policy, state, {"kind": "movement", "cells": cells}
        )

    def test_exact_owned_portal_and_attested_board(self):
        self.assertEqual(
            owned_object_trials.optional_entry_phase(self.policy), (4660, 9574)
        )
        self.assertEqual(
            self.policy["entry_effects"][0], {**AWARD, "objective_id": 9575}
        )
        self.assertEqual(self.route["route"]["key"], "quest-map-1261-32005-4098")
        self.assertEqual(self.policy["maximum_members"], 1)
        actual = self.route["topology"]["exploration_geometry"]["edges"]
        self.assertTrue(all(edge in actual for edge in self.board["edges"]))
        self.assertEqual(self.route["compiled_plan"]["rooms"], [])

    def test_multiple_real_pushes_then_single_objective(self):
        initial = owned_object_trials.initial_state(self.policy)
        first = self.movement(initial, WITNESS[:-1])
        self.assertTrue(first["changed"])
        self.assertNotIn(AWARD, first["effects"])
        self.assertEqual(initial["trials"], {})
        complete = self.movement(first["state"], WITNESS[-2:])
        self.assertEqual(complete["effects"].count(AWARD), 1)
        final = complete["state"]["trials"][self.trial["id"]]
        self.assertTrue(final["complete"])
        self.assertCountEqual(final["program"]["barrels"], self.board["goals"])
        replay = self.movement(complete["state"], WITNESS)
        self.assertFalse(replay["changed"])
        self.assertEqual(replay["effects"], [])

    def test_blocked_push_and_leaving_board_never_complete(self):
        initial = owned_object_trials.initial_state(self.policy)
        blocked = self.movement(
            initial,
            WITNESS[:5] + [[-4, -6, 0], [-4, -7, 0]],
        )
        self.assertNotIn(AWARD, blocked["effects"])
        program = blocked["state"]["trials"][self.trial["id"]]["program"]
        self.assertEqual((program["stage"], program["reason"]), ("failed", "blocked"))
        cancelled = self.movement(initial, [WITNESS[0], [-2, -2, 0]])
        state = cancelled["state"]["trials"][self.trial["id"]]["program"]
        self.assertEqual(state["stage"], "declined")
        restart = self.movement(cancelled["state"], [[-2, -2, 0], WITNESS[0]])
        state = restart["state"]["trials"][self.trial["id"]]["program"]
        self.assertEqual(state["attempt"], 2)
        self.assertEqual(state["barrels"], self.board["barrels"])

    def test_untrusted_event_and_mutated_board_are_rejected(self):
        initial = owned_object_trials.initial_state(self.policy)
        with self.assertRaisesRegex(ValueError, "Unknown object trial event"):
            owned_object_trials.reduce(self.policy, initial, {"kind": "success"})
        state = owned_world_barrel_trial.begin(self.board, WITNESS[0])
        altered = deepcopy(self.board)
        altered["goals"].reverse()
        with self.assertRaisesRegex(ValueError, "pinned board"):
            owned_world_barrel_trial.advance(
                altered, state, {"kind": "move", "from": WITNESS[0], "to": WITNESS[1]}
            )
        rejected = self.movement(initial, [WITNESS[0], [-3, -4, 0]])
        self.assertNotIn(AWARD, rejected["effects"])
        self.assertEqual(
            rejected["state"]["trials"][self.trial["id"]]["program"]["reason"],
            "diagonal",
        )


if __name__ == "__main__":
    unittest.main()
