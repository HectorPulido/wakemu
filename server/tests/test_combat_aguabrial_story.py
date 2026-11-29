"""Source-backed reconstruction guards; actual native kill runner and storage API."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from wakfu_server.combat_aguabrial_scene import (
    authorize_aguabrial_scene,
    bind_aguabrial_start,
    earned_story_continuation,
)
from wakfu_server.combat_aguabrial_story import settle_aguabrial_story
from wakfu_server.combat_quest_scene_authority import AuthenticatedQuestFact

SCENE = "wakfu_server.combat_aguabrial_scene"
STORY = "wakfu_server.combat_aguabrial_story"


class Database:
    def __init__(self):
        self.result = None

    def execute(self, sql, args):
        if "JOIN dungeon_instance_members" in sql:
            self.result = dict(map_id=1147)
        elif "combat_fight_participants" in sql:
            self.result = dict(team=0, status="finished", fight_kind="pve")
        else:
            self.result = None
        return self

    def fetchone(self):
        return self.result


class AguabrialStoryTests(unittest.TestCase):
    def fixture(self):
        from test_combat_forced_retirement import ForcedRetirementTests
        from test_combat_kill import NativeKillTests

        fight, player, boss, _, _, _, _ = ForcedRetirementTests().fixture()
        # Borrow characteristic shape from an existing real native kill fixture.
        _, stats, _, _, _, _, _ = NativeKillTests().fixture(1)
        for name in (
            "effect_stats",
            "effect_minima",
            "effect_maxima",
            "effect_base_minima",
            "effect_base_maxima",
            "effect_percentages",
            "effect_frozen",
        ):
            setattr(player, name, deepcopy(getattr(stats, name)))
        player.hp, player.owner_id = 80, 7
        player.team = 0
        boss.team = 1
        fact = AuthenticatedQuestFact(
            7, player.id, "A", 3797, 7835, (7834,), 9, "b" * 64, 1, ""
        )
        admission = SimpleNamespace(id=fight.id, phase="placement", actors=fight.actors)
        with patch(SCENE + ".authenticated_quest_fact", return_value=fact), patch(
            "wakfu_server.native_catalog.release", return_value="a" * 64
        ), patch(
            "wakfu_server.combat_encounter_source_revision.source_revision_matches",
            return_value=True,
        ):
            authorize_aguabrial_scene(
                None,
                Database(),
                admission,
                account_id=7,
                generation="A",
                character_id=player.id,
                monster_references=(1723,),
            )
        fight.native_encounter_actor_contract = (
            admission.native_encounter_actor_contract
        )
        fight.native_aguabrial_story_admission = (
            admission.native_aguabrial_story_admission
        )
        fight.native_npc_initialization_receipts = {
            boss.id: dict(
                ref=1723,
                descriptor_level=boss.effective_level,
                raw_triples=[],
                resolved_states=[dict(state_id=1128), dict(state_id=1137)],
                applications=[],
                initialized=True,
            ),
        }
        bind_aguabrial_start(fight)
        return fight, player, boss, fact

    def kill(self, fight, player, boss):
        from wakfu_server.combat_kill import NativeKillHandler
        from wakfu_server.combat_effect_dispatch import EffectInvocation
        from wakfu_server.combat_stat_handler import StatExecutionContext

        handler = NativeKillHandler(
            fight,
            [],
            action_id=5,
            allocate_uid=lambda: 1001,
            context=lambda *args: StatExecutionContext(
                True, True, None, True, b"", None
            ),
            rng=lambda: 0,
            authority=SimpleNamespace(property_counts=lambda p, a: {}),
        )
        effect = dict(
            effect_class=28,
            parameter_count=1,
            parameters=[1, 0],
            target_masks=[[] for _ in range(7)],
        )
        invocation = EffectInvocation(240347, 215, boss.id, player.id, player.position)
        handler(effect, {}, handler.prepare(effect, {}, invocation))
        death = next(
            row
            for row in reversed(fight.events)
            if row["kind"] == "death" and row["actor_id"] == player.id
        )
        # Death-boundary production is qualified independently by its real suite.
        fight.native_death_event_deliveries = {
            str(death["sequence"]): dict(
                actor_id=player.id,
                event_id=1013,
                channel=6,
                policy="wakemu.owned-ko-and-death-v3",
            ),
        }

    def test_ordinary_fights_and_unearned_quest_do_not_admit(self):
        fight = SimpleNamespace(id=1, phase="placement", actors={})
        self.assertIsNone(
            authorize_aguabrial_scene(
                None,
                None,
                fight,
                account_id=7,
                generation="A",
                character_id=19,
                monster_references=(5165,),
            )
        )
        with patch(SCENE + ".authenticated_quest_fact", return_value=None):
            self.assertIsNone(
                authorize_aguabrial_scene(
                    None,
                    None,
                    fight,
                    account_id=7,
                    generation="A",
                    character_id=19,
                    monster_references=(1723,),
                )
            )
        self.assertFalse(bind_aguabrial_start(fight))
        self.assertFalse(hasattr(fight, "native_encounter_actor_contract"))

    def test_real_native_kill_earns_continuation_not_combat_victory(self):
        fight, player, boss, _ = self.fixture()
        self.assertIsNone(earned_story_continuation(fight))
        self.kill(fight, player, boss)
        receipt = earned_story_continuation(fight)
        self.assertEqual(receipt["generic_effect"], 240347)
        self.assertEqual(receipt["story_exit_event"], 19123)
        self.assertFalse(receipt["combat_victory"])
        self.assertEqual(fight.winner, boss.team)
        self.assertGreater(boss.hp, 0)

    def test_wrong_cause_missing_death_delivery_and_withdrawal_cannot_earn(self):
        fight, player, boss, _ = self.fixture()
        self.kill(fight, player, boss)
        index = next(
            i
            for i, row in enumerate(fight.events)
            if row["kind"] == "kill_hp_minimum_update"
        )
        for field, value in (("generic_effect", 112822), ("source_id", player.id)):
            other = deepcopy(fight)
            other.events[index][field] = value
            self.assertIsNone(earned_story_continuation(other))
        other = deepcopy(fight)
        other.native_death_event_deliveries = {}
        self.assertIsNone(earned_story_continuation(other))
        player.pve_withdrawn = True
        self.assertIsNone(earned_story_continuation(fight))

    def ordered_story_loss(self):
        fight, player, boss, _ = self.fixture()
        fight.native_table_turn = 3
        fight.turn_id = 5
        fight._event("turn_started", actor_id=boss.id, actor_turn=3, turn_id=5)
        turn_key = f"5:{boss.id}:start"
        fight.native_turn_event_deliveries = {
            turn_key: dict(
                phase="start",
                turn_id=5,
                actor_id=boss.id,
                event_id=1001,
                suppressed=False,
            ),
        }
        with fight.effect_resolution():
            fight.apply_effect_damage(boss.id, player.id, player.hp)
            self.kill(fight, player, boss)
        index = next(i for i, row in enumerate(fight.events) if row["kind"] == "death")
        delivery = fight.native_death_event_deliveries[
            str(fight.events[index]["sequence"])
        ]
        delivery.update(
            source_id=boss.id, effect_class=4, generic_effect=53285, ko_event_id=1010
        )
        return fight, player, boss, index, delivery

    def test_lethal_first_child_of_native_2604_earns_story_loss(self):
        fight, player, boss, index, _ = self.ordered_story_loss()
        self.assertEqual(fight.events[index + 1]["hp_before"], 0)
        receipt = earned_story_continuation(fight)
        self.assertEqual(receipt["generic_effect"], 240347)
        self.assertEqual(receipt["native_lethal_effect"], 53285)
        self.assertEqual(receipt["death_sequence"], fight.events[index]["sequence"])
        self.assertEqual(receipt["participant_id"], player.id)
        self.assertEqual(fight.winner, boss.team)

    def test_ordinary_damage_and_unrelated_zero_hp_confirmation_cannot_earn(self):
        for lethal_effect in (53279, 53278, 53283, 53281):
            with self.subTest(lethal_effect=lethal_effect):
                fight, _, _, _, delivery = self.ordered_story_loss()
                delivery["generic_effect"] = lethal_effect
                self.assertIsNone(earned_story_continuation(fight))
        for mutation in (
            "earlier_death",
            "removed_confirmation",
            "wrong_turn",
            "wrong_actor_turn",
            "no_native_turn",
            "wrong_winner",
            "foreign_damage_source",
            "foreign_confirmation",
        ):
            with self.subTest(mutation=mutation):
                fight, player, boss, index, delivery = self.ordered_story_loss()
                if mutation == "earlier_death":
                    fight.events.insert(index + 1, {"kind": "turn_ended"})
                elif mutation == "removed_confirmation":
                    fight.events.pop(index + 1)
                elif mutation == "wrong_turn":
                    fight.native_table_turn = 2
                elif mutation == "wrong_actor_turn":
                    fight.events[index - 2]["actor_turn"] = 2
                elif mutation == "no_native_turn":
                    fight.native_turn_event_deliveries.clear()
                elif mutation == "wrong_winner":
                    fight.winner = player.team
                elif mutation == "foreign_damage_source":
                    delivery["source_id"] = player.id
                else:
                    fight.events[index + 1]["source_id"] = player.id
                self.assertIsNone(earned_story_continuation(fight))

    def test_durable_losing_participant_records_the_causal_witness(self):
        fight, player, boss, fact = self.fixture()
        self.kill(fight, player, boss)
        self.assertEqual((fight.phase, fight.winner), ("finished", boss.team))
        members = [dict(account_id=7, character_id=player.id, session_generation="A")]
        with patch(
            STORY + ".authenticated_quest_fact", return_value=fact
        ) as auth, patch(
            "wakfu_server.achievements.storage.record_event", return_value=True
        ) as reserve, patch(
            "wakfu_server.achievements.storage.store"
        ) as persist:
            self.assertEqual(
                settle_aguabrial_story(None, Database(), fight, members), {}
            )
            _, identity, key, event = reserve.call_args.args
            self.assertEqual(
                (identity, key), (player.id, f"aguabrial-story:{fight.id}:{player.id}")
            )
            self.assertEqual(event["generic_effect"], 240347)
            self.assertEqual(event["objective_id"], 7835)
            self.assertNotIn("native_lethal_effect", event)
            auth.assert_called_once()
            persist.assert_not_called()
        self.assertEqual(fight.winner, boss.team)


if __name__ == "__main__":
    unittest.main()
