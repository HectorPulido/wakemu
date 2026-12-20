"""Preserve native extra-turn occurrences during ordinary death settlement."""

from types import SimpleNamespace
import unittest

from wakfu_server.combat_additional_turn import additional_turn_insertion
from wakfu_server.combat_death_reconciliation import (
    apply_death_reconciliation,
    prepare_death_reconciliation,
)


class DeathReconciliationOccurrenceTests(unittest.TestCase):
    def test_pve_mutual_wipe_reports_defeat_for_either_player_side(self):
        from encounter_role_fixture import role_database_fixture
        from wakfu_server.combat_encounter_roles import role_assignment
        from wakfu_server.combat_results import finish_messages
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_state import Actor, Fight
        from wakfu_server.combat_terminal_retry import pending_terminal_settlement
        from wakfu_server.dungeon_progression import progression_result
        from wakfu_server.wire import proto_fields

        with role_database_fixture():
            for map_id, ref, player_team in ((527, 5525, 0), (1435, 5664, 1)):
                with self.subTest(player_team=player_team):
                    roles = role_assignment(map_id, (ref,))
                    self.assertEqual(roles.player_team, player_team)
                    player = Actor(7, player_team, (0, 0, 0), 53, 6, 3, 10, 1, 1, True)
                    npc = Actor(-8, roles.npc_team, (1, 0, 0), 487, 6, 3, 100, 1)
                    fight = Fight(
                        12,
                        [player, npc],
                        [player.position, npc.position],
                        roles.placement_cells({player.position}, {npc.position}),
                    )
                    fight.native_encounter_roles = roles.record()
                    fight.ready(1)
                    runtime = RuntimeMessages(fight)
                    with fight.effect_resolution():
                        fight.apply_effect_damage(npc.id, player.id, 53)
                        fight.apply_effect_damage(npc.id, npc.id, 487)
                    self.assertEqual((fight.phase, fight.order), ("finished", []))
                    self.assertEqual(fight.winner, roles.npc_team)
                    self.assertEqual(
                        [e["winner"] for e in fight.events if e["kind"] == "finished"],
                        [roles.npc_team],
                    )
                    shared = SimpleNamespace(fight=fight, runtime=runtime)
                    self.assertTrue(pending_terminal_settlement(shared))
                    outcome = progression_result(3, 4, player_team, fight.winner)
                    self.assertEqual(
                        outcome, dict(victory=False, completed=False, current_room=3)
                    )
                    packets = finish_messages(
                        runtime,
                        {
                            player.id: dict(
                                kind="player",
                                account_id=1,
                                name="Owner",
                                breed=19,
                                is_male=True,
                            ),
                            npc.id: dict(kind="monster", ref=ref),
                        },
                        duration_ms=1000,
                        fight_instance_id=9,
                        initiator_id=player.id,
                    )
                    self.assertEqual([op for op, _ in packets], [12755, 12238])
                    self.assertEqual(
                        dict(proto_fields(packets[0][1][12:]))[32], roles.npc_team
                    )

    def test_unbound_mutual_wipe_does_not_infer_a_winning_side(self):
        fight = self.fight([7, -200], 0, retired=(7, -200))
        self.settle(fight)
        self.assertEqual((fight.phase, fight.winner), ("finished", None))

    def fight(self, order, current, *, retired=()):
        actors = {
            identity: SimpleNamespace(id=identity, team=0 if identity == 7 else 1)
            for identity in order
        }
        fight = SimpleNamespace(
            order=list(order),
            turn_index=current,
            actors=actors,
            rift_wave_state=None,
            turn_id=10,
            phase="active",
            winner=None,
            native_base_turn_order=list(dict.fromkeys(order)),
            native_timeline_round=1,
            begins=0,
        )
        fight._in_play = lambda actor: actor.id not in retired

        def begin():
            fight.begins += 1

        fight._begin_turn = begin
        fight._event = lambda *args, **kwargs: None
        return fight

    def settle(self, fight):
        plan = prepare_death_reconciliation(fight)
        apply_death_reconciliation(fight, plan)
        return plan

    def test_no_deaths_preserves_each_repeated_current_occurrence(self):
        order = [7, -200, 7, 65, 7]
        for index in range(len(order)):
            with self.subTest(index=index):
                fight = self.fight(order, index)
                self.settle(fight)
                self.assertEqual(fight.order, order)
                self.assertEqual(fight.turn_index, index)
                self.assertEqual(fight.turn_id, 10)
                self.assertEqual(fight.begins, 0)

    def test_retirement_before_current_preserves_filtered_occurrence(self):
        fight = self.fight([52, 7, -200, 7, 65], 3, retired=(52,))
        base = list(fight.native_base_turn_order)
        self.settle(fight)
        self.assertEqual(fight.order, [7, -200, 7, 65])
        self.assertEqual(fight.turn_index, 2)
        self.assertEqual(fight.native_base_turn_order, base)
        self.assertEqual(fight.begins, 0)

    def test_retirement_after_current_does_not_move_cursor(self):
        fight = self.fight([7, -200, 7, 65], 2, retired=(65,))
        self.settle(fight)
        self.assertEqual(fight.order, [7, -200, 7])
        self.assertEqual(fight.turn_index, 2)

    def test_retired_repeated_current_selects_successor_after_actual_occurrence(self):
        # Actor65 preserves the opposing team while retired7 leaves players52.
        fight = self.fight([7, 52, 7, -200, 52, 65], 2, retired=(7,))
        fight.actors[52].team = 0
        self.settle(fight)
        self.assertEqual(fight.order, [52, -200, 52, 65])
        self.assertEqual(fight.turn_index, 1)
        self.assertEqual(fight.order[fight.turn_index], -200)
        self.assertEqual(fight.turn_id, 11)
        self.assertEqual(fight.begins, 1)

    def test_retired_current_wraps_to_existing_first_survivor(self):
        fight = self.fight([52, 7, -200, 7], 3, retired=(7,))
        fight.actors[52].team = 0
        self.settle(fight)
        self.assertEqual(fight.order, [52, -200])
        self.assertEqual(fight.turn_index, 0)
        self.assertEqual(fight.turn_id, 11)
        self.assertEqual(fight.begins, 1)

    def test_real_additional_turn_insertion_survives_repeated_settlement(self):
        insertion = additional_turn_insertion(
            [7, -200, 65],
            0,
            mode=0,
            offset=2,
            caster_id=7,
            target_id=7,
        )
        self.assertTrue(insertion["applied"])
        fight = self.fight(insertion["order"], insertion["insertion"])
        base = [7, -200, 65]
        fight.native_base_turn_order = list(base)
        for _ in range(3):
            self.settle(fight)
        self.assertEqual(fight.turn_index, insertion["insertion"])
        self.assertEqual(fight.order, insertion["order"])
        self.assertEqual(fight.native_base_turn_order, base)

    def test_terminal_team_settlement_still_finishes_without_successor(self):
        fight = self.fight([7, -200, 7], 2, retired=(-200,))
        self.settle(fight)
        self.assertEqual(fight.phase, "finished")
        self.assertEqual(fight.winner, 0)
        self.assertEqual(fight.begins, 0)
