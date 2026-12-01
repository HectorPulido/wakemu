import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from wakfu_server import neo_d219_challenge as challenge, native_scene_start
from wakfu_server.maps import boss_score, boss_score_runtime


class NeoD219ChallengeTests(unittest.TestCase):
    def ready(self, mode, damage, *, owner_alive=True):
        owner = SimpleNamespace(id=1, team=0, hp=int(owner_alive))
        ally = SimpleNamespace(id=2, team=0, hp=10)
        boss = SimpleNamespace(id=-11, team=1, hp=50000000)
        fight = SimpleNamespace(
            id=4,
            phase="placement",
            actors={1: owner, 2: ally, -11: boss},
            events=[],
            native_timeline_round=challenge.ROUNDS,
            _in_play=lambda actor: actor.hp > 0,
        )
        fight._event = lambda kind, **kwargs: fight.events.append(
            dict(kind=kind, **kwargs)
        )
        boss_score_runtime.install(
            fight,
            dict(
                policy=boss_score.POLICY,
                bosses={"-11": {"reference": challenge.BOSS}},
                player_team=0,
                player_ids=[1, 2],
                round_limit=challenge.ROUNDS,
                local_d219_challenge={"mode": mode, "owner": 1, "instance_id": 100},
            ),
        )
        fight.phase = "active"
        boss_score_runtime.stage_damage(
            fight,
            action_id=1,
            runner_uid=20,
            source=ally,
            target=boss,
            result=dict(hp_requested=damage, virtual_hp_absorbed=0, armor_absorbed=0),
        )
        return fight

    def test_exact_native_key_branches_and_start_gating(self):
        self.assertEqual(
            {"mode": "practice", "action": 0, "effect": 3348}, challenge.branch(0, 0)
        )
        self.assertEqual(
            {"mode": "scored", "action": 1, "effect": 3349}, challenge.branch(1, 1)
        )
        for action, quantity in ((0, 1), (1, 0), (2, 1), (1, -1)):
            with self.subTest(action=action, quantity=quantity), self.assertRaises(
                ValueError
            ):
                challenge.branch(action, quantity)
        topology = dict(asset_map_id=1446, local_neo_d219_challenge=challenge.BINDING)
        self.assertFalse(native_scene_start.can_spawn(topology))
        self.assertTrue(
            native_scene_start.can_spawn(dict(topology, _local_neo_d219_started=True))
        )
        with self.assertRaises(ValueError):
            challenge.configured(dict(topology, asset_map_id=1156))

    def test_round_budget_needs_real_damage_and_scorer_alive(self):
        for mode, damage, survives, winner in (
            ("scored", challenge.MINIMUM, True, 0),
            ("scored", challenge.MINIMUM - 1, True, 1),
            ("scored", challenge.MINIMUM, False, 1),
            ("practice", 0, True, 0),
        ):
            with self.subTest(mode=mode, damage=damage, survives=survives):
                fight = self.ready(mode, damage, owner_alive=survives)
                self.assertFalse(boss_score_runtime.finish_survival(fight))
                fight.native_timeline_round += 1
                self.assertTrue(boss_score_runtime.finish_survival(fight))
                self.assertEqual(winner, fight.winner)
                self.assertEqual(50000000, fight.actors[-11].hp)

    def test_qualification_rejects_practice_foreign_owner_and_operator_victory(self):
        terminal = dict(
            score=challenge.MINIMUM,
            snapshot=dict(
                eligible=True,
                local_d219_challenge={"mode": "scored", "owner": 1, "instance_id": 100},
                local_d219_round_boundary=True,
                completed_rounds=challenge.ROUNDS,
                score=challenge.MINIMUM,
            ),
        )
        scored = dict(
            account_id=7,
            character_id=1,
            policy_id=challenge.POLICY,
            policy_sha256=native_scene_start.digest(challenge.BINDING),
            policy=challenge.BINDING,
            map_id=1446,
            payment=[],
            profile=challenge.branch(1, 1),
        )
        fight = self.ready("scored", challenge.MINIMUM)
        fight.native_timeline_round += 1
        boss_score_runtime.finish_survival(fight)
        with self.subTest("original scored round winner"):
            db = Mock()
            db.execute.return_value.fetchone.side_effect = (scored, terminal)
            self.assertTrue(challenge.qualifies(db, 100, 1, fight))
        with self.subTest("other participant"):
            db = Mock()
            db.execute.return_value.fetchone.return_value = scored
            self.assertFalse(challenge.qualifies(db, 100, 2, fight))
        with self.subTest("practice"):
            db = Mock()
            db.execute.return_value.fetchone.return_value = dict(
                scored, profile=challenge.branch(0, 0)
            )
            self.assertFalse(challenge.qualifies(db, 100, 1, fight))
        with self.subTest("administrative outcome"):
            fight.events.append(
                dict(kind="administrative_outcome", command="!winfight")
            )
            db = Mock()
            db.execute.return_value.fetchone.return_value = scored
            self.assertFalse(challenge.qualifies(db, 100, 1, fight))


if __name__ == "__main__":
    unittest.main()
