import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wakfu_server.application.session_admin import AdminSessionMixin
from wakfu_server.combat_hp_raw import SOURCE, hp_raw_current, hp_shift_result
from wakfu_server.combat_test_adjustments import (
    cap_monster_mastery,
    inspect_monsters,
    lower_monster_hp,
    weaken_monster,
)


class Fight(SimpleNamespace):
    def _event(self, kind, **values):
        self.sequence += 1
        self.events.append(dict(sequence=self.sequence, kind=kind, **values))


class CombatTestAdjustmentsTests(unittest.TestCase):
    def setUp(self):
        self.fight = Fight(
            id=123,
            phase="active",
            sequence=0,
            events=[],
            actors={
                1: SimpleNamespace(
                    id=1,
                    team=0,
                    controlled=True,
                    owner_id=10,
                    pve_withdrawn=False,
                    hp=80,
                    max_hp=100,
                ),
                -2: SimpleNamespace(
                    id=-2,
                    team=1,
                    controlled=False,
                    owner_id=None,
                    pve_withdrawn=False,
                    hp=90,
                    max_hp=200,
                    effect_stats={1: 90, 28: 100, 29: 110, 30: 120, 31: 130},
                ),
                -3: SimpleNamespace(
                    id=-3,
                    team=1,
                    controlled=False,
                    owner_id=None,
                    pve_withdrawn=False,
                    hp=10,
                    max_hp=100,
                    effect_stats={1: 10, 28: 40, 29: 50, 30: 60, 31: 70},
                ),
                2: SimpleNamespace(
                    id=2,
                    team=0,
                    controlled=True,
                    owner_id=10,
                    pve_withdrawn=False,
                    hp=60,
                    max_hp=60,
                ),
            },
        )
        self.runtime = SimpleNamespace(
            fight=self.fight,
            stats_serializer=lambda actor: bytes((actor.hp & 255,)),
        )

    def test_hp_lowers_only_living_enemy_npcs_and_never_heals(self):
        result = lower_monster_hp(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            percentage=25,
        )
        self.assertEqual(result.fight.actors[-2].hp, 50)
        self.assertEqual(result.fight.actors[-3].hp, 10)
        self.assertEqual(result.fight.actors[1].hp, 80)
        self.assertIs(result.fight.actors[-2].effect_stats[1], 50)
        self.assertEqual(result.fight.events[-1]["command"], "!mobhp")
        self.assertEqual(self.fight.actors[-2].hp, 90)
        self.assertEqual([packet[0] for packet in result.packets], [12873])

    def test_weaken_all_elements_records_native_stat_changes(self):
        result = weaken_monster(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            target="all",
            element="fire",
            points=25,
        )
        self.assertEqual(result.fight.actors[-2].effect_stats[28], 75)
        self.assertEqual(result.fight.actors[-3].effect_stats[28], 15)
        self.assertEqual(result.fight.actors[-2].effect_stats[29], 110)
        changes = result.fight.events[-1]["changes"]
        self.assertEqual({row["actor_id"] for row in changes}, {-2, -3})
        self.assertEqual({row["stat_id"] for row in changes}, {28})

    def test_mastery_cap_only_lowers_selected_enemy_stats_and_publishes_changes(self):
        # Elemental mastery uses the native characteristic IDs 21 through 24.
        self.fight.actors[-2].effect_stats.update({21: 120, 22: 80, 23: 40, 24: 10})
        self.fight.actors[-3].effect_stats.update({21: 30, 22: 90, 23: 0, 24: 70})
        result = cap_monster_mastery(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            target="all",
            element="fire",
            maximum=50,
        )
        self.assertEqual(result.fight.actors[-2].effect_stats[21], 50)
        self.assertEqual(result.fight.actors[-3].effect_stats[21], 30)
        self.assertEqual(result.fight.actors[-2].effect_stats[22], 80)
        changes = result.fight.events[-1]["changes"]
        self.assertEqual(
            changes,
            (
                {
                    "actor_id": -2,
                    "stat_id": 21,
                    "element": "fire",
                    "before": 120,
                    "after": 50,
                },
            ),
        )
        self.assertEqual(result.fight.events[-1]["command"], "!mobpower")
        self.assertEqual([packet[0] for packet in result.packets], [12873])
        self.assertEqual(self.fight.actors[-2].effect_stats[21], 120)

    def test_mastery_cap_all_elements_accepts_zero_and_noop_never_raises(self):
        self.fight.actors[-2].effect_stats.update({21: 12, 22: 0, 23: 5, 24: 3})
        result = cap_monster_mastery(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            target=-2,
            element="all",
            maximum=0,
        )
        self.assertEqual(
            [result.fight.actors[-2].effect_stats[stat] for stat in (21, 22, 23, 24)],
            [0, 0, 0, 0],
        )
        self.assertEqual(
            {row["stat_id"] for row in result.fight.events[-1]["changes"]},
            {21, 23, 24},
        )
        unchanged = cap_monster_mastery(
            result.fight,
            result.runtime,
            account_id=10,
            character_id=1,
            target=-2,
            element="all",
            maximum=0,
        )
        self.assertIs(unchanged.fight, result.fight)
        self.assertEqual(unchanged.packets, ())

    def test_mastery_cap_rejects_allied_and_invalid_targets_or_limits(self):
        for target in (1, 2):
            with self.subTest(target=target), self.assertRaises(ValueError):
                cap_monster_mastery(
                    self.fight,
                    self.runtime,
                    account_id=10,
                    character_id=1,
                    target=target,
                    element="fire",
                    maximum=10,
                )
        for element, maximum in (("void", 10), ("fire", -1), ("fire", 1.5)):
            with (
                self.subTest(element=element, maximum=maximum),
                self.assertRaises(ValueError),
            ):
                cap_monster_mastery(
                    self.fight,
                    self.runtime,
                    account_id=10,
                    character_id=1,
                    target="all",
                    element=element,
                    maximum=maximum,
                )

    def _summon(self, identity, *, caster_id=-2, team=1, hp=90):
        source = dict(
            native_relation_source="big.new_bje.fdt_initial_registration",
            ref=840,
            level=115,
            caster_id=caster_id,
            controller_id=identity,
        )
        actor = SimpleNamespace(
            id=identity,
            team=team,
            controlled=False,
            owner_id=None,
            hp=hp,
            max_hp=100,
            effect_stats={28: 100},
            native_summon_source=source,
        )
        self.fight.actors[identity] = actor
        if not hasattr(self.fight, "native_summon_registrations"):
            self.fight.native_summon_registrations = {}
        self.fight.native_summon_registrations[identity] = dict(
            actor_id=identity,
            caster_id=caster_id,
            controller_id=identity,
            authority=dict(
                is_summon=True, is_player=False, breed_id=840, native_real_level=115
            ),
        )
        return actor

    def _weaken(self, target):
        return weaken_monster(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            target=target,
            element="fire",
            points=500,
        )

    def test_explicit_hostile_summon_changes_only_its_resistance(self):
        ancestor = self._summon(5, hp=0)
        self.fight.native_summon_registrations[ancestor.id]["retired"] = True
        copy = self._summon(6, caster_id=ancestor.id)
        other = self._summon(7)
        group = self._weaken("all")
        self.assertEqual(group.fight.actors[copy.id].effect_stats[28], 100)
        result = self._weaken(copy.id)
        self.assertEqual(result.fight.actors[copy.id].effect_stats[28], -400)
        self.assertEqual(result.fight.actors[copy.id].hp, copy.hp)
        self.assertEqual(result.fight.actors[other.id].effect_stats[28], 100)
        self.assertEqual(result.fight.actors[-2].effect_stats[28], 100)
        self.assertEqual(copy.effect_stats[28], 100)
        self.assertEqual(
            [row["actor_id"] for row in result.fight.events[-1]["changes"]], [6]
        )
        self.assertEqual([packet[0] for packet in result.packets], [12873])

    def test_inspection_lists_eligible_targets_and_targeted_hp_changes_only_one(self):
        copy = self._summon(5)
        self._summon(6, caster_id=1)
        self._summon(7, hp=0)
        owner = dict(account_id=10, character_id=1)
        eligible = inspect_monsters(self.fight, **owner)
        self.assertEqual([actor.id for actor in eligible], [-2, -3, 5])
        self.assertEqual(self.fight.events, [])
        with self.assertRaises(ValueError):
            inspect_monsters(self.fight, account_id=99, character_id=1)

        for target, after in ((-2, 2), (5, 1)):
            with self.subTest(target=target):
                result = lower_monster_hp(
                    self.fight, self.runtime, percentage=1, target=target, **owner
                )
                self.assertEqual(result.fight.actors[target].hp, after)
                self.assertEqual(
                    {row["actor_id"] for row in result.fight.events[-1]["changes"]},
                    {target},
                )
                self.assertEqual([packet[0] for packet in result.packets], [12873])
        with self.assertRaises(ValueError):
            lower_monster_hp(self.fight, self.runtime, percentage=1, target=6, **owner)
        self.assertEqual(copy.hp, 90)

    def test_chat_dispatch_lists_targets_and_accepts_a_negative_actor_id(self):
        self.fight.actors[-2].effect_stats[21] = 6666
        session = AdminSessionMixin()
        session.state = SimpleNamespace(
            account_id=10,
            character={"id": 1},
            fight=self.fight,
            fight_messages=self.runtime,
            combat_session=None,
            connection=object(),
            service=object(),
            information=lambda answer: (349, answer),
        )
        session.runtime = Mock()
        session.checkpoint_fight = Mock()
        with (
            patch("wakfu_server.command_permissions.authorize_command") as authorize,
            patch("wakfu_server.custom_tasks.external.enabled", return_value=False),
        ):
            result = session.execute_test_command("!mobinfo")
            self.assertIn("-2 · 90/200 HP", result["message"])
            session.checkpoint_fight.assert_not_called()
            session.execute_test_command("!mobhp 1 -2")
            session.execute_test_command("!mobpower -2 fire 255")
        self.assertEqual(authorize.call_count, 3)
        self.assertEqual(session.state.fight.actors[-2].hp, 2)
        self.assertEqual(session.state.fight.actors[-2].effect_stats[21], 255)
        self.assertEqual(session.state.fight.actors[-3].hp, 10)
        self.assertEqual(session.checkpoint_fight.call_count, 2)

    def test_rejects_dead_allied_player_owned_and_unregistered_summons(self):
        self._summon(5, hp=0)
        self._summon(6, caster_id=1, team=0)
        self._summon(7, caster_id=1)
        self._summon(8)
        del self.fight.native_summon_registrations[8]
        spoof = self._summon(9)
        spoof.native_summon_source["caster_id"] = -3
        for identity in (5, 6, 7, 8, 9):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self._weaken(identity)

    def test_rejects_current_allied_control_and_duel(self):
        from wakfu_server.combat_controller_registry import (
            initialize_controller_registry,
            register_native_controller,
            transfer_native_controller,
        )

        selected = self._summon(5)
        initialize_controller_registry(self.fight)
        for identity, actor in self.fight.actors.items():
            register_native_controller(
                self.fight, identity, team=actor.team, controller_id=identity
            )
        transfer_native_controller(self.fight, selected.id, 1)
        with self.assertRaises(ValueError):
            self._weaken(selected.id)
        transfer_native_controller(self.fight, selected.id, -2)
        self.fight.is_duel = True
        with self.assertRaisesRegex(ValueError, "PvE"):
            self._weaken(selected.id)

    def test_hp_adjustment_keeps_the_native_raw_pool_valid_for_the_next_hit(self):
        actor = self.fight.actors[-2]
        actor.native_hp_raw_current_source = SOURCE
        actor.effect_hp_raw_current = actor.hp
        actor.effect_frozen = frozenset()
        actor.effect_minima = {1: 0}
        actor.effect_maxima = {1: actor.max_hp}
        result = lower_monster_hp(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            percentage=25,
        )
        adjusted = result.fight.actors[-2]
        self.assertEqual(hp_raw_current(adjusted), 50)
        self.assertEqual(hp_shift_result(adjusted, 8, subtract=True), (42, 42, 8))

    def test_noop_keeps_live_state_and_weakness_is_bounded_for_native_damage(self):
        from wakfu_server.equipment_damage import resistance_multiplier

        result = lower_monster_hp(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            percentage=100,
        )
        self.assertIs(result.fight, self.fight)
        self.assertEqual(result.packets, ())
        result = weaken_monster(
            self.fight,
            self.runtime,
            account_id=10,
            character_id=1,
            target=-2,
            element="all",
            points=2**31,
        )
        for stat in (28, 29, 30, 31):
            value = result.fight.actors[-2].effect_stats[stat]
            self.assertEqual(value, -1000)
            self.assertLess(resistance_multiplier(value), 10)

    def test_rejects_player_target_and_foreign_owner(self):
        with self.assertRaises(ValueError):
            weaken_monster(
                self.fight,
                self.runtime,
                account_id=10,
                character_id=1,
                target=2,
                element="all",
                points=1,
            )
        with self.assertRaises(ValueError):
            lower_monster_hp(
                self.fight,
                self.runtime,
                account_id=99,
                character_id=1,
                percentage=10,
            )

    def test_rejects_finished_fight_and_invalid_adjustments(self):
        self.fight.phase = "placement"
        with self.assertRaisesRegex(ValueError, "Wait for the first turn"):
            lower_monster_hp(
                self.fight,
                self.runtime,
                account_id=10,
                character_id=1,
                percentage=1,
            )
        self.fight.phase = "finished"
        with self.assertRaises(ValueError):
            lower_monster_hp(
                self.fight,
                self.runtime,
                account_id=10,
                character_id=1,
                percentage=10,
            )
        self.fight.phase = "active"
        with self.assertRaises(ValueError):
            weaken_monster(
                self.fight,
                self.runtime,
                account_id=10,
                character_id=1,
                target="all",
                element="void",
                points=1,
            )


if __name__ == "__main__":
    unittest.main()
