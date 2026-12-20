"""Only reviewed Kelba contracts can replace legacy victory acceptance."""

import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from tools.install_combat_mission_bindings import prepare
from wakfu_server.achievements import combat_missions


class KelbaBoardUpgradeTests(unittest.TestCase):
    def test_only_reviewed_legacy_rows_move_to_board_acceptance(self):
        profiles = Path(combat_missions.__file__).parent / "combat_mission_profiles"
        legacy = json.loads((profiles / "one-shot-native-targets.json").read_bytes())
        board = json.loads((profiles / "kelba-mercenary-finals.json").read_bytes())
        previous = {r["objective_id"]: r for r in legacy["bindings"]}
        updates = {r["objective_id"]: r for r in board["bindings"]}
        self.assertEqual(set(updates), {5059, 5283})
        self.assertTrue(updates.keys() <= previous.keys())
        definitions = {}
        for row in previous.values():
            quest = row["quest_id"]
            native = definitions.setdefault(
                quest,
                dict(
                    d=quest,
                    native_class="aJM",
                    aqb=False,
                    cjU=0,
                    cjL=0,
                    getDuration=0,
                    cjJ=[],
                ),
            )
            native["cjJ"].append({"d": row["objective_id"]})
        db = Mock()
        db.execute.return_value.fetchall.return_value = [
            dict(definition_id=quest, data={"native": native})
            for quest, native in definitions.items()
        ]
        merged = prepare(db, board, legacy)
        expected = previous | updates
        self.assertEqual(
            merged["bindings"], [expected[key] for key in sorted(expected)]
        )
        self.assertEqual(prepare(db, board, merged), merged)
        for objective in updates:
            self.assertEqual(updates[objective]["acceptance"], "explicit")
            self.assertNotIn("acceptance", previous[objective])

        def changed(document, objective, **fields):
            return dict(
                document,
                bindings=[
                    dict(row, **fields) if row["objective_id"] == objective else row
                    for row in document["bindings"]
                ],
            )

        other = next(key for key in previous if key not in updates)
        for name, existing, incoming in (
            ("altered predecessor", changed(legacy, 5059, evidence="custom"), board),
            ("altered boss", legacy, changed(board, 5283, dungeon_id=100)),
            (
                "unrelated contract",
                legacy,
                changed(legacy, other, acceptance="explicit"),
            ),
            ("downgrade", merged, legacy),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(
                ValueError, "Conflicting existing"
            ):
                prepare(db, incoming, existing)
