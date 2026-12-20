"""Bilbyza regional story declarations remain tied to native sources."""

import gzip
import json
import os
from pathlib import Path
import unittest

from wakfu_server import generic_transports, npc_dialogue, quest_npc
from wakfu_server.achievements import (
    conversation,
    conversation_story_authoring,
    mission_toolkit_contract,
    mission_toolkit_planner,
)
from test_mission_toolkit_core import state
from wakfu_server.combat_geometry import published_geometry
from wakfu_server.dungeon_achievement_authority import queries_from_state
from wakfu_server import monsters
from wakfu_server.owned_story_configuration import compile_story
from wakfu_server.storage.postgres import Database

ROOT = Path(__file__).resolve().parents[1]
MAPS = ROOT / "wakfu_server/maps/owned_story_profiles"
ACHIEVEMENTS = ROOT / "wakfu_server/achievements"


def load(path):
    return json.loads(path.read_text())


class BilbyzaStoryProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get("WAKFU_DATABASE_URL")
        if not dsn:
            raise RuntimeError(
                "WAKFU_DATABASE_URL is required for native-source validation"
            )
        database = Database(
            dsn,
            password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
            min_size=1,
            max_size=1,
        )
        try:
            with database.connection() as db:
                revision = db.execute(
                    "SELECT revision FROM native_quest_metadata_releases "
                    "ORDER BY imported_at DESC LIMIT 1"
                ).fetchone()["revision"]
                rows = db.execute(
                    "SELECT definition_id,data FROM native_quest_metadata_definitions "
                    "WHERE revision=%s AND definition_id=ANY(%s)",
                    (
                        revision,
                        [
                            1260,
                            1261,
                            1262,
                            1263,
                            1264,
                            1266,
                            1267,
                            1268,
                            1269,
                            1270,
                            1471,
                            1472,
                        ],
                    ),
                ).fetchall()
            cls.native = {row["definition_id"]: row["data"]["native"] for row in rows}
        finally:
            database.close()

    def test_native_mission_and_kiosk_contracts_preserve_finite_progression(self):
        profile = load(ACHIEVEMENTS / "mission_profiles/bilbyza-85-introduction.json")
        mission_toolkit_contract.validate(profile, self.native)
        self.assertEqual(
            [row["quest_id"] for row in profile["activations"]],
            [1260, 1260, 1261, 1262, 1263],
        )
        self.assertFalse(any(row["quest_id"] == 1264 for row in profile["activations"]))
        self.assertTrue(
            all(row["event"]["kind"] == "monster_defeat" for row in profile["bindings"])
        )
        self.assertEqual(
            [
                (row["quest_id"], row["event"]["reference"])
                for row in profile["activations"]
                if row["event"]["kind"] == "quest_completed"
            ],
            [(1261, 1260), (1262, 1261), (1263, 1262)],
        )

        native_kiosk = load(ACHIEVEMENTS / "quest_interactions/bilbyza-kiosk.json")
        kiosk = native_kiosk["bindings"][0]
        self.assertEqual(
            (
                kiosk["map_id"],
                kiosk["object_id"],
                kiosk["quest_id"],
                kiosk["objective_id"],
            ),
            (458, 18974, 1260, 2389),
        )
        self.assertEqual(kiosk["native_effect_reference"], 2537)
        self.assertEqual(
            kiosk["native_criterion"],
            "GetRealLevel()>=85 && GetItemQuantity(17515) == 0 && not IsAchievementComplete(1260)",
        )
        generic = load(
            ROOT / "wakfu_server/maps/native_generic_profiles/bilbyza-kiosk.json"
        )
        effects = generic["entries"][0]["program"]["groups"][0]["actions"][0]["effects"]
        by_effect = {row["action_reference"]: row for row in effects}
        self.assertEqual(set(by_effect), {359, 369, 492, 2537})
        self.assertEqual(by_effect[492]["parameters"], ["2316"])
        self.assertEqual(
            by_effect[492]["criterion"],
            "GetRealLevel()>=85 && GetItemQuantity(17515) == 0 && IsAchievementComplete(1260)",
        )

    def test_dance_activation_recovers_earned_public_arrival(self):
        profile = load(ACHIEVEMENTS / "mission_profiles/bilbyza-dj-challenge.json")
        mission_toolkit_contract.validate(profile, self.native)

        def running(completed, map_id, level=85):
            planned, *_ = mission_toolkit_planner.plan(
                state(completed=completed),
                self.native,
                profile,
                dict(kind="character_ready", reference=0, quantity=1),
                character=dict(
                    id=7, account_id=2, map_id=map_id, instance_id=0, level=level
                ),
                store=object(),
                now_ms=123456,
            )
            return planned["running"]

        self.assertEqual(running([1263], 458), [1264])
        self.assertEqual(running([], 458), [])
        self.assertEqual(running([1263], 557), [])
        self.assertEqual(running([1263], 458, level=84), [])
        self.assertEqual(running([1263, 1264], 458), [])

    def test_totem_followups_require_earned_predecessors_and_either_dimension(self):
        profile = load(
            ACHIEVEMENTS
            / "mission_profiles/bilbyza-earned-totem-followups-candidate.json"
        )

        def plan(current, kind, reference, *, level=85):
            return mission_toolkit_planner.plan(
                current,
                self.native,
                profile,
                dict(kind=kind, reference=reference, quantity=1),
                character=dict(
                    id=7, account_id=2, map_id=458, instance_id=0, level=level
                ),
                store=object(),
                now_ms=123456,
            )

        for predecessor, successor in ((1266, 1267), (1267, 1268), (1269, 1270)):
            with self.subTest(predecessor=predecessor, successor=successor):
                rejected, *changes = plan(state(), "quest_completed", predecessor)
                self.assertEqual((rejected["running"], changes), ([], [[], [], []]))
                accepted, *changes = plan(
                    state(completed=[predecessor]), "quest_completed", predecessor
                )
                self.assertEqual(
                    (accepted["running"], changes), ([successor], [[], [], []])
                )
                self.assertEqual(
                    plan(accepted, "quest_completed", predecessor),
                    (accepted, [], [], []),
                )
        below_level, *_ = plan(
            state(completed=[1269]), "quest_completed", 1269, level=84
        )
        self.assertEqual(below_level["running"], [])
        invitation = state(completed=[1269])
        self.assertEqual(plan(invitation, "map_enter", 553), (invitation, [], [], []))

        current = state(running=[1268], completed=[1267])
        self.assertEqual(plan(current, "map_enter", 458), (current, [], [], []))
        self.assertEqual(plan(current, "quest_completed", 1471), (current, [], [], []))
        for dimension in (1471, 1472):
            with self.subTest(dimension=dimension):
                after, rewards, objectives, completed = plan(
                    state(running=[1268], completed=[1267, dimension]),
                    "quest_completed",
                    dimension,
                )
                self.assertEqual(after["running"], [1269])
                self.assertEqual((objectives, completed), ([2398], [1268]))
                self.assertEqual(
                    {(quest, row["d"]) for quest, row in rewards},
                    {(1268, 2569), (1268, 7338)},
                )
                self.assertEqual(
                    plan(after, "quest_completed", dimension), (after, [], [], [])
                )

    def test_totem_handoff_requires_the_exact_running_dialogue_branch(self):
        source = load(
            ROOT / "wakfu_server/maps/native_quest_conversation_contracts.json"
        )
        declaration = load(
            ACHIEVEMENTS
            / "conversation_archetypes/bilbyza_totem_handoff_candidate.json"
        )
        catalog = npc_dialogue.catalog()
        nodes = catalog["node_index"]
        extended = conversation_story_authoring.extend(
            source,
            self.native,
            nodes,
            {row["ref"]: row for row in catalog["speakers"]},
            declaration,
        )
        definitions, bindings = conversation.validate_rules(extended)
        actor_id = declaration["speakers"][0]["actor_id"]
        item = next(
            p for p in extended["placements"] if p["row"]["actor_id"] == actor_id
        )
        row = item["row"]
        marker = tuple(row[k] for k in ("x", "y", "z"))
        approach = tuple(item["interaction_anchor"][k] for k in ("x", "y", "z"))
        geometry = published_geometry(458)
        self.assertIn(marker, geometry.outgoing[approach])
        self.assertIn(approach, geometry.outgoing[marker])
        self.assertEqual(item["activation_policy"], "already_running")
        self.assertFalse(item.get("available_quests_on_open"))

        character = dict(
            id=7,
            account_id=2,
            map_id=458,
            instance_id=0,
            level=85,
            **item["interaction_anchor"],
        )
        graph = {(node, choice): target for node, choice, target in item["graph"]}
        guards = {
            entry["choice_id"]: entry["criterion"] for entry in item["choice_criteria"]
        }
        binding = bindings[2472, 325, 2081, 4898]
        self.assertEqual((binding.quest_id, binding.objective_id), (1267, 2397))
        for running in ((), (1267,), (1268,)):
            with self.subTest(running=running):
                journal = state(running=running)
                authority = queries_from_state(journal)

                def authorize(choice):
                    return all(
                        quest_npc._criterion(None, character, criterion, authority)
                        for criterion in (
                            choice["criteria"],
                            guards.get(choice["id"], ""),
                        )
                    )

                session = npc_dialogue.DialogueSession(
                    nodes, graph, authorize_choice=authorize
                )
                session.open(
                    2081,
                    actor_id,
                    lambda actor, node: (actor, node) == (actor_id, 2081),
                )
                if running != (1267,):
                    with self.assertRaisesRegex(ValueError, "choice was not offered"):
                        session.choose(2081, 4898)
                    self.assertEqual(
                        session.choose(2081, 5304),
                        (npc_dialogue.NODE_RESPONSE, bytes(4)),
                    )
                    continue
                fact = conversation.authorize_fact(
                    character,
                    row,
                    session,
                    binding,
                    definitions[1267],
                    node_id=2081,
                    choice_id=4898,
                )
                after, rewards, objectives, completed = conversation.advance(
                    journal,
                    fact,
                    definitions[1267],
                    character=character,
                    store=None,
                    now_ms=123456,
                )
                self.assertEqual(
                    (after["running"], objectives, completed), ([], [2397], [1267])
                )
                self.assertEqual(
                    [(quest, reward["d"]) for quest, reward in rewards], [(1267, 2568)]
                )
                self.assertEqual(
                    session.choose(2081, 4898), (npc_dialogue.NODE_RESPONSE, bytes(4))
                )

    def test_king_admission_requires_earned_party_completion(self):
        profile = load(ACHIEVEMENTS / "mission_profiles/bilbyza-85-introduction.json")
        for completed in ([1260], [1260, 1261]):
            with self.subTest(completed=completed):
                after, rewards, objectives, finished = mission_toolkit_planner.plan(
                    state(completed=completed),
                    self.native,
                    profile,
                    dict(kind="quest_completed", reference=1261, quantity=1),
                    character=dict(
                        id=7, account_id=2, map_id=560, instance_id=42, level=85
                    ),
                    store=object(),
                    now_ms=123456,
                )
                self.assertEqual(after["running"], [1262] if 1261 in completed else [])
                self.assertEqual((rewards, objectives, finished), ([], [], []))

    def test_king_followups_extend_existing_actor_and_preserve_intro(self):
        source = load(
            ROOT / "wakfu_server/maps/native_quest_conversation_contracts.json"
        )
        declaration = load(
            ACHIEVEMENTS
            / "conversation_archetypes/bilbyza_king_followups_candidate.json"
        )
        with gzip.open(
            ROOT.parent / "database/protocol/npc-dialogues.json.gz"
        ) as catalog:
            dialogue = json.load(catalog)
        actor = declaration["speakers"][0]["actor_id"]
        updated = next(p for p in source["placements"] if p["row"]["actor_id"] == actor)
        self.assertEqual(
            {tuple(edge) for edge in updated["graph"]},
            {
                (2080, 5043, 0),
                (2080, 5042, 0),
                (2080, 4895, 0),
                (2080, 4894, 2163),
                (2163, 5195, 2164),
                (2164, 5196, 2165),
                (2165, 5197, 0),
            },
        )
        for native in (1266, 1269):
            self.assertIn(self.native[native], source["definitions"])
        published_node = next(row for row in dialogue["nodes"] if row["id"] == 2080)
        self.assertEqual(
            {row["id"]: row["criteria"] for row in published_node["choices"]},
            {
                5043: "IsAchievementRunning(1262)",
                4894: "IsAchievementRunning(1266)",
                4895: "IsAchievementRunning(1269)",
                5042: "",
            },
        )
        self.assertEqual(
            {
                (row["quest_id"], row["objective_id"])
                for row in source["bindings"]
                if row["reference_id"] == 2470
            },
            {(1262, 2391), (1266, 2396), (1269, 2399)},
        )
        self.assertEqual(updated["activation_policy"], "already_running")
        self.assertFalse(updated.get("available_quests_on_open"))
        nodes = {row["id"]: row for row in dialogue["nodes"]}
        graph = {(n, choice): target for n, choice, target in updated["graph"]}
        character = dict(id=7, account_id=2, map_id=458, instance_id=0, level=85)
        for running in (1512, 1260, 1261, 1262, 1266):
            with self.subTest(running=running):
                authority = queries_from_state(state(running=[running]))
                session = npc_dialogue.DialogueSession(
                    nodes,
                    graph,
                    authorize_choice=lambda choice: quest_npc._criterion(
                        None, character, choice["criteria"], authority
                    ),
                )
                session.open(2080, actor, lambda a, n: a == actor)
                if running == 1262:
                    reply = session.choose(2080, 5043)
                elif running == 1266:
                    session.choose(2080, 4894)
                    session.choose(2163, 5195)
                    session.choose(2164, 5196)
                    reply = session.choose(2165, 5197)
                else:
                    with self.assertRaisesRegex(ValueError, "choice was not offered"):
                        session.choose(2080, 5043)
                    reply = session.choose(2080, 5042)
                self.assertEqual(reply, (npc_dialogue.NODE_RESPONSE, bytes(4)))

    def test_party_and_raft_compile_against_original_geometry_transports_and_monsters(
        self,
    ):
        sources = {
            (row["map_id"], row["id"]): row for row in generic_transports._CATALOG
        }
        manifest = load(MAPS / "bilbyza-party-560.instance.json")
        controller = load(MAPS / manifest["controller_file"])
        encounters = load(MAPS / manifest["encounters_file"])
        exploration = load(MAPS / manifest["exploration_file"])
        compiled = compile_story(
            manifest,
            controller=controller,
            encounters=encounters,
            geometry=published_geometry(560),
            exploration=exploration,
            sources=sources,
            monster=monsters.reference,
        )
        self.assertEqual(compiled, load(MAPS / "bilbyza-party-560.configuration.json"))
        self.assertEqual(
            (
                compiled["route"]["entry_map_id"],
                compiled["route"]["entry_object_id"],
                compiled["route"]["destination_id"],
            ),
            (458, 19114, 1227),
        )
        roster = compiled["compiled_plan"]["rooms"][0]["monsters"]
        self.assertEqual(
            [(row["ref_id"], row["count"]) for row in roster],
            [(2519, 1), (2520, 1), (2521, 1), (2648, 2)],
        )
        self.assertTrue(
            all(row["native_min_level"] == row["native_max_level"] for row in roster)
        )
        self.assertEqual(compiled["topology"]["physical_exit_objects"], [])
        self.assertEqual(
            [
                (row["source_id"], row["destination_id"])
                for row in compiled["topology"]["native_story_exits"]
            ],
            [(19115, 1226)],
        )

        repaired_manifest = load(MAPS / "bilbyza-party-560.instance.v2.json")
        repaired_controller = load(MAPS / repaired_manifest["controller_file"])
        repaired = compile_story(
            repaired_manifest,
            controller=repaired_controller,
            encounters=encounters,
            geometry=published_geometry(560),
            exploration=exploration,
            sources=sources,
            monster=monsters.reference,
        )
        self.assertEqual(
            repaired, load(MAPS / "bilbyza-party-560.configuration.v2.json")
        )
        self.assertEqual(repaired["route"], compiled["route"])
        self.assertEqual(
            repaired["compiled_plan"]["rooms"], compiled["compiled_plan"]["rooms"]
        )
        ready, victory = repaired["topology"]["owned_story_controller"]["steps"]
        self.assertEqual(
            (ready["kind"], ready["reference"], ready["effects"]),
            (
                "world_ready",
                560,
                [{"kind": "quest_objective", "quest_id": 1261, "objective_id": 2390}],
            ),
        )
        self.assertEqual(victory["effects"], [])

        raft_manifest = load(MAPS / "bilbyza-raft-557.instance.json")
        raft_controller = load(MAPS / raft_manifest["controller_file"])
        raft_exploration = load(MAPS / raft_manifest["exploration_file"])
        raft = compile_story(
            raft_manifest,
            controller=raft_controller,
            encounters=None,
            geometry=published_geometry(557),
            exploration=raft_exploration,
            sources=sources,
            monster=None,
        )
        self.assertEqual(raft, load(MAPS / "bilbyza-raft-557.configuration.json"))
        self.assertEqual(
            (
                raft["route"]["entry_map_id"],
                raft["route"]["entry_object_id"],
                raft["route"]["destination_id"],
            ),
            (458, 18981, 1289),
        )
        self.assertEqual(raft["compiled_plan"]["rooms"], [])
        self.assertEqual(
            [
                (row["source_id"], row["destination_id"])
                for row in raft["topology"]["native_story_exits"]
            ],
            [(18984, 1290)],
        )
        arrival_manifest = load(MAPS / "bilbyza-raft-557.instance.arrival-v2.json")
        arrival_controller = load(MAPS / arrival_manifest["controller_file"])
        arrival = compile_story(
            arrival_manifest,
            controller=arrival_controller,
            encounters=None,
            geometry=published_geometry(557),
            exploration=raft_exploration,
            sources=sources,
            monster=None,
        )
        self.assertEqual(
            arrival, load(MAPS / "bilbyza-raft-557.configuration.arrival-v2.json")
        )
        self.assertEqual(arrival["route"], raft["route"])
        self.assertEqual(arrival["compiled_plan"]["rooms"], [])
        ready = arrival["topology"]["owned_story_controller"]["steps"][0]
        self.assertEqual(
            (ready["kind"], ready["reference"], ready["effects"]),
            (
                "world_ready",
                557,
                [{"kind": "quest_objective", "quest_id": 1263, "objective_id": 2392}],
            ),
        )


if __name__ == "__main__":
    unittest.main()
