"""Astrub city mercenary acceptance, source ownership and native settlement."""

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import mercenary_boards
from wakfu_server.achievements import mission_progress, mission_toolkit_planner
from wakfu_server.achievements import source_quest_encounters as sources


def journal(completed=(), running=()):
    return dict(
        completed=list(completed),
        running=list(running),
        tracking=[],
        recent=[],
        objectives=[],
        variables={},
        completion_dates={},
    )


class AstrubCityContractsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        doc = json.loads(mercenary_boards.SOURCE.read_text())
        board = next(b for b in doc["boards"] if b["source"]["id"] == 23865)
        cls.definitions = {
            r["d"]: r for r in doc["definitions"] if r["d"] in board["playable_quests"]
        }
        cls.character = dict(
            id=7, account_id=3, map_id=527, instance_id=0, level=52, effective_level=21
        )

    def test_two_lower_ranks_and_effective_level_are_required(self):
        self.assertEqual(set(self.definitions), {2135, 2140, 2141, 2142, 2137})
        for quest, required in (
            (2141, [2135, 2140]),
            (2142, [2135, 2140]),
            (2137, [2135, 2140, 2141, 2142]),
        ):

            def offered(state, level=21):
                return mercenary_boards._eligible(
                    None,
                    dict(self.character, effective_level=level),
                    state,
                    self.definitions[quest],
                )

            self.assertTrue(offered(journal(required)))
            self.assertFalse(offered(journal(required), 20))
            self.assertFalse(offered(journal(required, [quest])))
            for missing in required:
                self.assertFalse(offered(journal(set(required) - {missing})))

    def test_six_distinct_graves_include_three_source_qualified_battles(self):
        state = journal([2135, 2140], [2142])
        rows = [r for r in sources._all_bindings() if r["quest_id"] == 2142]
        expected = {
            23927: (4236, None),
            23912: (4237, 3265),
            23929: (4238, None),
            23913: (4239, 3264),
            23931: (4240, None),
            23914: (4241, 3266),
        }
        self.assertCountEqual([r["source"]["id"] for r in rows], expected)
        rewards = []
        for row in rows:
            objective, ref = expected[row["source"]["id"]]
            self.assertEqual(row["objective_id"], objective)
            self.assertEqual(
                sources._document_for(row)["definitions"], [self.definitions[2142]]
            )
            self.assertEqual(row["native_occupation_ms"], 1000)
            self.assertTrue(sources.recognizes(527, sources._source_body(row)))
            self.assertFalse(sources.recognizes(527, sources._source_body(row)[:-1]))
            criterion = row["action"]["effects"][0]["criterion"]
            self.assertTrue(sources.source_guard(criterion, state, is_hero=False))
            if ref is None:
                self.assertEqual((row["mode"], row["roster"]), ("gather", []))
            else:
                self.assertEqual(row["mode"], "encounter")
                self.assertEqual(row["roster"], [dict(reference=ref, count=1)])
                self.assertFalse(sources.source_guard(criterion, state, is_hero=True))
            state, intents, added, _ = mission_progress.advance_objective(
                state,
                self.definitions[2142],
                objective,
                character=self.character,
                store=None,
                now_ms=150,
            )
            self.assertEqual(added, [objective])
            self.assertFalse(sources.source_guard(criterion, state, is_hero=False))
            rewards.extend(r["d"] for _, r in intents)
        self.assertIn(2142, state["completed"])
        self.assertEqual(rewards, [3683, 4652])

    def test_general_needs_the_actual_defeated_group_and_owner(self):
        row = next(r for r in sources._all_bindings() if r["source"]["id"] == 23912)
        members = [dict(id=-91, ref=3265)]
        fight = SimpleNamespace(
            id=42,
            phase="finished",
            winner=0,
            actors={
                7: SimpleNamespace(owner_id=3, controlled=True, team=0),
                -91: SimpleNamespace(controlled=False, team=1, hp=0),
            },
            events=[],
        )
        payload = dict(
            schema=sources.SCHEMA,
            binding=row["id"],
            owner=7,
            source_sha256=sources._source_digest(row),
            members=members,
            fight_id=42,
            group_key=[527, 0, 20],
        )
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [
            None,
            dict(payload=payload),
            dict(payload=payload),
            dict(status="defeated", members=members),
            dict(status="finished", team=0),
        ]
        with patch.object(
            sources, "_advance", return_value=[(13832, b"objective")]
        ) as advance:
            self.assertEqual(
                sources.settle(db, None, self.character, fight, members), []
            )
            with self.assertRaisesRegex(ValueError, "original enemy deaths"):
                sources.settle(db, None, self.character, fight, members)
            advance.assert_not_called()
            fight.events.append(dict(kind="death", actor_id=-91))
            packets = sources.settle(db, None, self.character, fight, members)
            self.assertEqual([op for op, _ in packets], [13411, 13832])
            advance.assert_called_once()
            self.assertEqual(advance.call_args.args[3]["objective_id"], 4237)

    def test_morfor_requires_the_completed_vault_on_its_actual_map(self):
        profile = json.loads(
            (
                Path(sources.__file__).parent
                / "mission_profiles/astrub-city-2137-morfor.json"
            ).read_text()
        )
        start = journal([2135, 2140, 2141, 2142], [2137])

        def plan(state, kind="dungeon_completed", reference=89, map_id=901):
            return mission_toolkit_planner.plan(
                state,
                {2137: self.definitions[2137]},
                profile,
                dict(kind=kind, reference=reference, quantity=1),
                character=dict(self.character, map_id=map_id, instance_id=71),
                store=None,
                now_ms=150,
            )

        for event in (
            dict(kind="dungeon_entered"),
            dict(reference=90),
            dict(map_id=527),
            dict(kind="monster_defeat", reference=3216),
        ):
            self.assertEqual(plan(start, **event)[1:], ([], [], []))
        state, rewards, added, completed = plan(start)
        self.assertEqual((added, completed), ([4229], [2137]))
        self.assertEqual([r["d"] for _, r in rewards], [3684, 4653, 7199])
        self.assertEqual(plan(state)[1:], ([], [], []))
