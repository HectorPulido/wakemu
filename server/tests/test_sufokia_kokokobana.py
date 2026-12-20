"""Native Kokokobana producer plans against the read-only quest catalog."""

import json
from types import SimpleNamespace
import unittest

from wakfu_server import native_catalog
from wakfu_server.achievements import (
    mission_branches,
    mission_dependencies,
    mission_progress,
    mission_toolkit,
    mission_toolkit_planner,
    source_quest_encounters,
)


class KokokobanaTests(unittest.TestCase):
    def test_both_confirmed_teams_require_their_own_report_delivery_and_dungeon(self):
        profile = json.loads(
            mission_toolkit.RII_PROFILE.with_name(
                "sufokia-kokokobana-4280.json"
            ).read_text()
        )
        links = ((4280, 8907, 4281), (4280, 8909, 4294))
        owner = dict(id=1, map_id=1135, instance_id=0, level=51)
        context = dict(character=owner, store=None, now_ms=1000)
        with native_catalog._database().connection() as db:
            native = mission_toolkit.definitions(db, profile)
            for reply, flag, report, delivery, achievement, reward in (
                (10827, 8924, 8908, 8932, 4293, 26350),
                (10828, 8922, 8927, 8934, 4292, 26351),
            ):
                with self.subTest(reply=reply):
                    state = dict(
                        running=[4280, 4281],
                        objectives=[8905, 8906, 8913, 8914, 8915],
                        completed=[],
                        recent=[],
                        variables={},
                        tracking=[],
                        completion_dates={},
                    )
                    session = SimpleNamespace(
                        previous_choice_id=reply, graph={(4426, reply): 4427}
                    )
                    choice = dict(
                        reference_id=4861, action_id=1046, node_id=4427, choice_id=10830
                    )
                    confirm = mission_progress.advance_objective(
                        state, native[4281], 8926, **context
                    )
                    with self.assertRaises(ValueError):
                        mission_branches.apply_team_choice(
                            db,
                            None,
                            owner,
                            SimpleNamespace(previous_choice_id=reply, graph={}),
                            native[4281],
                            choice,
                            confirm,
                            1000,
                        )
                    state, _, earned, completed = mission_branches.apply_team_choice(
                        db,
                        None,
                        owner,
                        session,
                        native[4281],
                        choice,
                        confirm,
                        1000,
                    )
                    self.assertEqual((earned, completed), ([8926, flag], [4281]))
                    state, _, earned, _ = mission_dependencies.reconcile(
                        state, native, links, **context
                    )
                    self.assertEqual(earned, [8907])
                    other = 8927 if report == 8908 else 8908
                    with self.assertRaises(
                        mission_progress.ObjectivePrerequisiteUnavailable
                    ):
                        mission_progress.advance_objective(
                            state, native[4280], other, **context
                        )
                    state = mission_progress.advance_objective(
                        state, native[4280], report, **context
                    )[0]
                    state["running"].append(4294)
                    with self.assertRaises(
                        mission_progress.ObjectivePrerequisiteUnavailable
                    ):
                        mission_progress.advance_objective(
                            state, native[4294], delivery, **context
                        )
                    for step in (8929, 8930, 8931, delivery):
                        state = mission_progress.advance_objective(
                            state, native[4294], step, **context
                        )[0]
                    self.assertNotIn(
                        8934 if delivery == 8932 else 8932, state["objectives"]
                    )
                    state, _, earned, _ = mission_dependencies.reconcile(
                        state, native, links, **context
                    )
                    self.assertEqual(earned, [8909])
                    with self.assertRaises(
                        mission_progress.ObjectivePrerequisiteUnavailable
                    ):
                        mission_progress.advance_objective(
                            state, native[4280], 8911, **context
                        )
                    event = dict(kind="dungeon_completed", reference=141, quantity=1)
                    state, _, earned, _ = mission_toolkit_planner.plan(
                        state,
                        native,
                        profile,
                        event,
                        character=dict(owner, map_id=295, instance_id=9),
                        store=None,
                        now_ms=1000,
                    )
                    self.assertEqual(earned, [8910])
                    state = mission_progress.advance_objective(
                        state, native[4280], 8911, **context
                    )[0]
                    final = mission_progress.advance_objective(
                        state, native[4280], 8912, **context
                    )
                    handoff = dict(
                        reference_id=4746, action_id=986, node_id=4444, choice_id=10852
                    )
                    state, intents, _, completed = mission_branches.apply_team_choice(
                        db,
                        None,
                        owner,
                        session,
                        native[4280],
                        handoff,
                        final,
                        1000,
                    )
                    self.assertEqual(completed, [4280, achievement])
                    self.assertEqual(intents[-1][1]["ckl"], [reward, 1])
                    self.assertNotIn(other, state["objectives"])
                    self.assertEqual(
                        mission_progress.advance_objective(
                            state, native[4280], 8912, **context
                        )[1:],
                        ([], [], []),
                    )

    def test_gathers_and_branch_declarations_are_exact(self):
        rows = source_quest_encounters._read_document(
            source_quest_encounters.SOURCE.with_name("sufokia-kokokobana-4294.v1.json")
        )
        self.assertEqual(
            [
                (r["source"]["id"], r["objective_id"], r["native_occupation_ms"])
                for r in rows["bindings"]
            ],
            [(31111, 8929, 3000), (31113, 8930, 3000), (31112, 8931, 3000)],
        )
        (native,) = rows["definitions"]
        for declaration, flags in (
            (native, [8922, 8924]),
            (native, []),
            (dict(native, cjK=[]), [8924]),
        ):
            with self.assertRaises(ValueError):
                mission_branches.required(declaration, dict(objectives=flags), set())
