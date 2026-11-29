from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wakfu_server.combat_aguabrial_scene import (
    PEAK_NATIVE_STATES,
    PEAK_ROUTE,
    finish_peak_duel_initialization,
    peak_duel_initial_states,
    prepare_peak_duel,
)
from wakfu_server.combat_state import Actor


class PeakDuelTests(unittest.TestCase):
    def setUp(self):
        self.player = Actor(385, 0, (0, 0, 0), 32_000, 16, 8, 80, 230, 311, True)
        self.guardian = Actor(-9, 1, (-8, 5, 0), 3_000_000, 12, 0, 400, 215)
        self.fight = SimpleNamespace(
            id=1868, phase="placement", actors={385: self.player, -9: self.guardian}
        )
        self.character = {
            "id": 385,
            "account_id": 311,
            "map_id": 1303,
            "instance_id": 7,
        }
        self.monsters = {-9: {"ref": 1723, "map_id": 1303, "instance_id": 7}}
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = {"player_team": 0}

    def test_admitted_peak_sets_guardian_opening_and_preserves_the_players_sheet(self):
        self.assertEqual(
            prepare_peak_duel(self.db, self.fight, self.character, self.monsters), -9
        )
        self.assertEqual(self.db.execute.call_args.args[1], (1868, 7, PEAK_ROUTE, 385))
        self.assertEqual((self.guardian.hp, self.guardian.max_hp), (18_000, 18_000))
        self.assertEqual((self.guardian.initiative, self.guardian.ap), (79, 12))
        self.assertEqual((self.player.hp, self.player.initiative), (32_000, 80))
        self.assertEqual(
            peak_duel_initial_states(self.fight, -9, 1723, PEAK_NATIVE_STATES),
            (1137, 1, 0, 7998, 1, 1),
        )

        self.guardian.effect_stats = {22: 12_000, 48: 0}
        self.guardian.effect_minima = {22: -50_000, 48: -100}
        self.guardian.effect_maxima = {22: 50_000, 48: 200}
        finish_peak_duel_initialization(self.guardian)
        self.assertEqual(self.guardian.effect_stats, {22: 3_000, 48: 100})

    def test_same_guardian_in_the_well_or_without_peak_admission_is_unchanged(self):
        self.assertIsNone(
            prepare_peak_duel(
                self.db, self.fight, dict(self.character, map_id=1147), self.monsters
            )
        )
        self.db.execute.assert_not_called()
        self.db.execute.return_value.fetchone.return_value = None
        self.assertIsNone(
            prepare_peak_duel(self.db, self.fight, self.character, self.monsters)
        )
        self.assertEqual((self.guardian.hp, self.guardian.initiative), (3_000_000, 400))
        self.assertEqual(
            peak_duel_initial_states(self.fight, -9, 1723, PEAK_NATIVE_STATES),
            PEAK_NATIVE_STATES,
        )
