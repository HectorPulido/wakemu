"""Exercise the west doorway on map 301 with a competing session lock."""

from contextlib import ExitStack
from unittest.mock import patch

from dungeon_physical_choice_fixture import PhysicalChoiceFixture
from postgres_case import PostgresCase
from wakfu_server import dungeon_entry_paths, dungeon_physical_choice


class PhysicalChoicePreflightTests(PhysicalChoiceFixture, PostgresCase):
    def test_only_transient_owner_contention_retries_the_west_step(self):
        self.build_choice_fixture()
        witness = self.input_fixture["physical_selection_witnesses"][0]
        self.assertEqual(witness["path_key"], "west")
        movement = witness["movement"]
        movement["steps"] = movement["steps"][:1]
        movement["end_position"] = dict(x=-8, y=-36, z=0)
        busy = dungeon_entry_paths.DungeonOwnerBusy

        with ExitStack() as blocker:
            db = blocker.enter_context(self.store.connection())
            db.execute(
                "SELECT * FROM sessions WHERE account_id=%s FOR UPDATE",
                (self.members[0]["account"],),
            )
            delays = []

            def pause(delay):
                # The competing transaction can itself take the run lock
                # during backoff. It releases it before the next attempt.
                with self.store.connection() as probe:
                    probe.execute(
                        "SELECT * FROM dungeon_room_runs WHERE instance_id=%s FOR UPDATE NOWAIT",
                        (self.instance_id,),
                    )
                delays.append(delay)

            with patch.object(dungeon_physical_choice, "sleep", pause):
                with self.assertRaisesRegex(busy, "participant is busy"):
                    self.move_choice()
            self.assertEqual(delays, [0.020, 0.050])
            self.assertEqual(self.choice_snapshot(), self.before_choice)

            with patch.object(
                dungeon_physical_choice, "sleep", side_effect=lambda _: blocker.close()
            ) as wait:
                result = self.move_choice()
            wait.assert_called_once_with(0.020)
            self.assertEqual(result["branch_key"], "west")
            self.assertFalse(result["group_receipt"]["replay"])
            self.assertEqual(result["character"]["x"], -8)
            self.assertEqual(len(self.choice_snapshot()["receipts"]), 2)
