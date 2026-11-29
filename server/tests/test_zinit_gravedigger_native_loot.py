"""The fourth Tear requires the exact native victory and the paid Otomai branch."""

from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import combat_drops, native_quest_complex_loot as loot, quest_npc
from wakfu_server.achievements import conversation

MAPS = Path(__file__).resolve().parents[1] / "wakfu_server/maps"
row = next(
    value
    for value in loot.contracts()
    if value["id"] == "zinit-gravedigger-fourth-tear-v1"
)
configuration = json.loads(
    (
        MAPS / "owned_story_profiles/zinit-gravedigger-1140.configuration.json"
    ).read_text()
)
publication = json.loads(
    (MAPS / "native_quest_conversation_contracts.json").read_text()
)


class GravediggerNativeLootTests(unittest.TestCase):
    def setUp(self):
        self.original = [{"id": -15, "ref": 4308}]
        self.owner = 29
        self.encounter = dict(
            fight_id=113,
            instance_id=56,
            party_id=73,
            context_route_key=row["dungeon_final"]["route_key"],
            context_policy_version=1,
            start_map_id=1140,
            definition_id=configuration["route"]["definition_id"],
            template_id=configuration["route"]["template_id"],
            room_order=1,
            encounter_scope="main",
            player_team=0,
            team=0,
        )
        self.state = dict(
            running=[3095], completed=[], objectives=[6933, 6934, 6935], active=[3095]
        )
        self.fight = SimpleNamespace(
            id=113,
            phase="finished",
            winner=0,
            actors={
                self.owner: SimpleNamespace(team=0, hp=1, controlled=True),
                -15: SimpleNamespace(team=1, hp=0, controlled=False),
            },
            events=[{"kind": "death", "actor_id": -15}],
        )
        self.document = deepcopy(publication)
        self.db = Mock()
        self.db.execute.side_effect = self.execute

    def execute(self, query, params):
        if "combat_fight_participants" in query:
            record = self.encounter
        elif "character_achievement_authority" in query:
            record = {"snapshot": self.state}
        elif "dungeon_room_spawn_receipts" in query:
            record = {"members": self.original}
        elif "fight_reward_policy_receipts" in query:
            record = {"snapshot": {"context": {"winner_team": 0}}}
        elif "FROM settings" in query and params == (quest_npc.SETTING,):
            record = {"value": self.document}
        else:
            raise AssertionError(query)
        return Mock(fetchone=lambda: record)

    def permission(self, fight=None):
        with (
            patch(
                "wakfu_server.dungeon_runtime_config.pinned_configuration",
                return_value=configuration,
            ),
            patch.object(
                quest_npc,
                "source_contract_digest",
                return_value=conversation._digest(self.document),
            ),
        ):
            return loot.permission(
                self.db,
                113,
                self.owner,
                fight=fight,
                original_monsters=self.original if fight is not None else None,
            )

    def test_exact_active_final_and_durable_reconstruction(self):
        outcome = self.permission(self.fight)
        self.assertEqual(outcome, self.permission())
        (selected,) = outcome["rows"]
        self.assertEqual(
            (selected["item_reference"], selected["monster_reference"]), (21602, 4308)
        )
        actual_rows = combat_drops.native_drop_catalog()["monsters"][4308]
        (native_tear,) = [r for r in actual_rows if r["reference_id"] == 21602]
        self.assertTrue(loot.row_allowed(native_tear, 4308, outcome))
        self.assertEqual(
            (
                native_tear["probability"],
                native_tear["quantity_min"],
                native_tear["quantity_max"],
            ),
            (1.0, 1, 1),
        )

    def test_missing_memorials_inactive_replay_and_administrative_terminal(self):
        for missing in (6933, 6934, 6935):
            with self.subTest(missing=missing):
                self.state["objectives"] = [
                    r for r in (6933, 6934, 6935) if r != missing
                ]
                self.assertIsNone(self.permission(self.fight))
        self.state["objectives"] = [6933, 6934, 6935]
        self.state["running"] = self.state["active"] = []
        self.assertIsNone(self.permission(self.fight))
        self.state["running"] = self.state["active"] = [3095]
        self.state["objectives"].append(6936)
        self.assertIsNone(self.permission(self.fight))
        self.state["objectives"].pop()
        self.fight.events.append({"kind": "administrative_outcome"})
        self.assertIsNone(self.permission(self.fight))
        self.fight.events.clear()
        self.assertIsNone(self.permission(self.fight))
        self.fight.events.append({"kind": "death", "actor_id": -15})
        self.fight.actors[self.owner].hp = 0
        self.assertIsNone(self.permission(self.fight))

    def test_four_item_payment_must_be_canonical_and_literal(self):
        (debit,) = [x for x in self.document["turnins"] if x["node_id"] == 3850]
        debit["quantity"] = 3
        with self.assertRaisesRegex(
            ValueError, "item 21602 lost its exact dialogue debit"
        ):
            self.permission(self.fight)
        debit["quantity"] = 4
        (actor,) = [
            p
            for p in self.document["placements"]
            if p["row"]["actor_id"]
            == row["consumer"]["reviewed_public_payment"]["actor_id"]
        ]
        (guard,) = [
            entry for entry in actor["choice_criteria"] if entry["node_id"] == 3850
        ]
        guard["criterion"] = guard["criterion"].replace(">= 4", ">= 3")
        with self.assertRaisesRegex(ValueError, "original source and guard"):
            self.permission(self.fight)
