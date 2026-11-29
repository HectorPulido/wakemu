"""Pandalucia credits only qualified native final wins after the Mecha stage."""

from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.achievements import pandalucia_dungeon_wins as wins


class PandaluciaDungeonWinTests(TestCase):
    def fixture(self, dungeon=143, *, level=200, stasis=3):
        _, interior, boss = wins.FINALS[dungeon]
        character = dict(id=10, account_id=20, map_id=interior, instance_id=123)
        owner = SimpleNamespace(
            controlled=True, owner_id=20, team=0, effective_level=level
        )
        fight = SimpleNamespace(id=225, phase="finished", winner=0, actors={10: owner})
        event = dict(fight_id=225, completed_dungeon_id=dungeon, original_breeds=[boss])
        native = dict(
            native_level={143: 111, 147: 66}[dungeon],
            difficulty_available=True,
            profile_key=f"verified-{dungeon}",
            minimum_stasis=1,
        )
        receipt = dict(
            instance_id=123,
            selection_revision=1,
            snapshot=dict(
                schema_version=1,
                instance_id=123,
                selection_revision=1,
                profile_key=native["profile_key"],
                stasis_level=stasis,
            ),
        )
        state = dict(running=[4661], objectives=[9584])
        return character, fight, event, state, receipt, native

    def test_at_level_and_stasis_are_independent_on_both_native_finals(self):
        for dungeon, ceiling in ((143, 125), (147, 80)):
            for level, stasis in ((ceiling, 1), (ceiling + 1, 3), (230, 10)):
                with self.subTest(dungeon=dungeon, level=level, stasis=stasis):
                    char, fight, event, state, receipt, native = self.fixture(
                        dungeon, level=level, stasis=stasis
                    )
                    db, store = Mock(), Mock()
                    db.execute.return_value.fetchone.return_value = receipt
                    with (
                        patch.object(
                            wins.dungeon_difficulty, "definition", return_value=native
                        ),
                        patch.object(
                            wins.mission_toolkit, "settle", return_value=["earned"]
                        ) as settle,
                    ):
                        self.assertEqual(
                            wins.settle(db, store, char, fight, event, state),
                            ["earned"],
                        )
                    settle.assert_called_once_with(
                        db,
                        store,
                        char,
                        token="fight:225",
                        kind=wins.EVENT_KIND,
                        reference=dungeon,
                    )
                    self.assertEqual(
                        db.execute.call_args.args[1],
                        (
                            10,
                            20,
                            225,
                            123,
                            dungeon,
                            f"native_dungeon_{dungeon}",
                            char["map_id"],
                        ),
                    )

    def test_nonqualifying_level_state_roster_or_frozen_receipt_never_emit(self):
        cases = (
            "under_stasis_at_high_level",
            "wrong_mode",
            "wrong_map",
            "no_owned_instance",
            "missing_original_boss",
            "duplicate_original_boss",
            "not_yet_mechas",
            "already_earned",
            "not_running",
            "loss",
            "wrong_fight",
            "wrong_owner",
            "withdrawn",
            "missing_final_receipt",
            "unavailable_difficulty",
            "foreign_snapshot",
            "wrong_profile",
            "wrong_revision",
        )
        original = self.fixture()
        for case in cases:
            with self.subTest(case=case):
                char, fight, event, state, receipt, native = deepcopy(original)
                snapshot = receipt["snapshot"]
                if case == "under_stasis_at_high_level":
                    snapshot["stasis_level"] = 2
                elif case == "wrong_mode":
                    event["completed_dungeon_id"] = 144
                elif case == "wrong_map":
                    char["map_id"] = 165
                elif case == "no_owned_instance":
                    char["instance_id"] = 0
                elif case == "missing_original_boss":
                    event["original_breeds"] = [4918]
                elif case == "duplicate_original_boss":
                    event["original_breeds"].append(4727)
                elif case == "not_yet_mechas":
                    state["objectives"] = []
                elif case == "already_earned":
                    state["objectives"].append(9585)
                elif case == "not_running":
                    state["running"] = []
                elif case == "loss":
                    fight.winner = 1
                elif case == "wrong_fight":
                    event["fight_id"] = 224
                elif case == "wrong_owner":
                    fight.actors[10].owner_id = 21
                elif case == "withdrawn":
                    fight.actors[10].pve_withdrawn = True
                elif case == "missing_final_receipt":
                    receipt = None
                elif case == "unavailable_difficulty":
                    native["difficulty_available"] = False
                elif case == "foreign_snapshot":
                    snapshot["instance_id"] = 124
                elif case == "wrong_profile":
                    snapshot["profile_key"] = "other-profile"
                elif case == "wrong_revision":
                    snapshot["selection_revision"] = 2
                db = Mock()
                db.execute.return_value.fetchone.return_value = receipt
                with (
                    patch.object(
                        wins.dungeon_difficulty, "definition", return_value=native
                    ),
                    patch.object(wins.mission_toolkit, "settle") as settle,
                ):
                    self.assertEqual(
                        wins.settle(db, None, char, fight, event, state), []
                    )
                settle.assert_not_called()
