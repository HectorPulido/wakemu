"""Representative DJ setup boundaries, without a synthetic played encounter."""

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server import combat_native_dj_dance as dj
from wakfu_server.combat_effect_dispatch import EffectInvocation
from wakfu_server.combat_npc_area_preflight import qualified_roots, eligible_recipients
from wakfu_server.combat_state_ledger import RunningState


class BilbyzaDjSetupTests(unittest.TestCase):
    def test_every_dj_command_has_a_visible_temporary_shortcut(self):
        self.assertEqual(
            list(dj._control_shortcuts(dj.CONTROL_BOOK_SPELLS)),
            [(2, slot, 3713 + slot) for slot in range(4)]
            + [(3, slot, 3701 + slot) for slot in range(4)],
        )

    def test_real_source_global_ordered_apply_remove_group_qualifies_without_changing_children(
        self,
    ):
        # Versioned native fixture stores the original minigame prototype
        # identities; exact root/children are the small reviewed test input.
        root = dict(
            effect_class=330,
            parameter_count=1,
            parameters=[0.0, 0.0],
            children=list(range(2, 11)),
            criteria="",
            area_class="anA",
            area_native="empty",
            native_target_selector={"class": "fcE", "mask": (1 << 47) | 8},
            application_flag="NONE",
            removal_flag="NONE",
        )
        effects = {"1": root}
        for identity in root["children"]:
            effects[str(identity)] = dict(
                effect_class=304 if identity == 2 else 321,
                children=[],
                criteria="",
                area_class="anD",
                area_native="point",
                target_masks=[None] * 7,
                native_target_selector={"class": "fcE", "mask": 1},
                application_flag="NONE",
                removal_flag="NONE",
            )
        original = deepcopy(effects)
        caster = SimpleNamespace(
            id=202, controlled=False, hp=1825, position=(0, 0, 0), direction=0
        )
        owner = SimpleNamespace(id=101, hp=1825)
        fight = SimpleNamespace(actors={202: caster, 101: owner})
        self.assertEqual(
            qualified_roots(
                fight,
                dict(actor_id=202, target=caster.position),
                dict(minimum=0, maximum=0, roots=[1]),
                effects,
            ),
            {1: root},
        )
        invocation = EffectInvocation(1, 100, 202, 202, caster.position)
        dispatcher = SimpleNamespace(
            effects=effects,
            handlers={304: object(), 321: object()},
            resolve=lambda *_: (EffectInvocation(1, 100, 202, 101, caster.position),),
            condition_context=lambda *_: None,
        )
        with patch(
            "wakfu_server.combat_conditions.evaluate_condition", return_value=True
        ):
            self.assertEqual(
                eligible_recipients(dispatcher, root, invocation, fight), (101,)
            )
        self.assertEqual(effects, original)
        compiled_effects = {
            key: (
                dict(row, target_masks=tuple(row["target_masks"]))
                if "target_masks" in row
                else row
            )
            for key, row in effects.items()
        }
        self.assertEqual(
            qualified_roots(
                fight,
                dict(actor_id=202, target=caster.position),
                dict(minimum=0, maximum=0, roots=[1]),
                compiled_effects,
            ),
            {1: root},
        )
        effects["11"] = dict(root, parameter_count=6, criteria="False")
        self.assertEqual(
            qualified_roots(
                fight,
                dict(actor_id=202, target=caster.position),
                dict(minimum=0, maximum=0, roots=[11, 1]),
                effects,
            ),
            {1: root},
        )
        effects["2"]["target_masks"][5] = [1001]
        self.assertIsNone(
            qualified_roots(
                fight,
                dict(actor_id=202, target=caster.position),
                dict(minimum=0, maximum=0, roots=[1]),
                effects,
            )
        )

    def test_setup_waits_for_native_order_after_1941_and_survives_json_checkpoint(self):
        self.check_setup_order(native_spell_continues=False)

    def test_actual_dj_setup_accepts_order_states_from_its_remaining_spell_roots(self):
        self.check_setup_order(native_spell_continues=True)

    def test_retry_replaces_the_partial_order_without_regranting(self):
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_state import Fight

        # 3350 timed out after a single red beatbox. Only the four colors
        # changed on the next DJ turn. The challenge and shortcuts survived.
        def state(uid, reference, level, caster=-202):
            return RunningState(
                uid, reference, level, caster, 101, 0, "none", False, (), 0, False, None
            )

        challenge = state(55, 1941, 1)
        owner = SimpleNamespace(
            id=101,
            owner_id=42,
            controlled=True,
            team=0,
            position=(-20, -16, 3),
            state_ledger=SimpleNamespace(entries=[challenge]),
        )
        fight = Fight.__new__(Fight)
        fight.actors = {101: owner, -202: SimpleNamespace(id=-202, team=1)}
        fight.phase, fight.winner, fight.id = "active", None, 88
        fight.events, fight.sequence, fight.native_active_spell_id = [], 0, 3700
        handler = SimpleNamespace(
            fight=fight, packets=[], action_id=1, allocate_uid=lambda: 30
        )

        def observe(row):
            return dj.observe_native_state(
                handler,
                {"effect_class": 304},
                EffectInvocation(
                    95845 if row is challenge else 94813,
                    1,
                    row.caster_id,
                    101,
                    owner.position,
                ),
                row,
                actor_reference=lambda actor: 2502 if actor.id == -202 else None,
                actor_real_level=lambda actor: 120,
                active_roots=dj.SETUP_SPELL_ROOTS,
            )

        def command(action, spell, area):
            with patch(
                "wakfu_server.combat_effect_area_queries.cell_contains_specific",
                side_effect=lambda _fight, *, cell, reference: reference == area,
            ):
                return dj.record_committed_cast(
                    fight,
                    dict(
                        actor_id=101,
                        target_id=101,
                        target=owner.position,
                        spell_id=spell,
                    ),
                    action_id=action,
                )

        with patch.object(dj, "install_control_book") as grant:
            observe(challenge)
            for level, ref in enumerate((1942, 1944, 1933, 1935), 1):
                row = state(65 + level * 3, ref, level)
                owner.state_ledger.entries.append(row)
                observe(row)
            original = fight.native_dj_dance
            original.update(
                control_book_spells=list(dj.CONTROL_BOOK_SPELLS),
                grant_uids=list(range(79, 87)),
            )
            original["source_sha256"] = dj.digest(
                {k: v for k, v in original.items() if k != "source_sha256"}
            )
            first = command(14, 3713, 527)
            self.assertEqual(fight.native_dj_dance["index"], 1)
            owner.state_ledger.entries = [challenge]
            for row in (state(139, 1942, 1), state(142, 1943, 4), state(145, 1934, 2)):
                owner.state_ledger.entries.append(row)
                self.assertIsNone(observe(row))
            owner.state_ledger.entries.append(state(148, 1945, 3, caster=101))
            self.assertIsNone(observe(owner.state_ledger.entries[-1]))
            self.assertEqual(fight.native_dj_dance["index"], 1)
            owner.state_ledger.entries[-1] = state(148, 1945, 3)
            fresh = observe(owner.state_ledger.entries[-1])
            grant.assert_called_once()
        self.assertEqual(
            [r["reference"] for r in fresh["expected"]], [1942, 1934, 1945, 1943]
        )
        self.assertEqual(
            (fresh["index"], fresh["accepted"], fresh["grant_uids"]),
            (0, [], original["grant_uids"]),
        )
        self.assertIsNone(observe(owner.state_ledger.entries[-1]))
        runtime = RuntimeMessages(fight)
        for index, (spell, area) in enumerate(
            ((3713, 527), (3703, 529), (3716, 530), (3714, 528))
        ):
            command(30 + index, spell, area)
            self.assertEqual(dj.finish_challenge(fight, runtime), index == 3)
        self.assertIs(fight.events[0], first)
        self.assertEqual(dj.validate_fight(fight)["terminal"]["inputs"], [2, 3, 4, 5])
        self.assertEqual(fight.winner, 0)

    def check_setup_order(self, *, native_spell_continues):
        caster_id = -202 if native_spell_continues else 202

        def state(uid, reference, level, caster=caster_id):
            return RunningState(
                uid, reference, level, caster, 101, 0, "none", False, (), 0, False, None
            )

        challenge = state(20, 1941, 1)
        owner = SimpleNamespace(
            id=101,
            owner_id=42,
            controlled=True,
            team=0,
            state_ledger=SimpleNamespace(entries=[challenge]),
        )
        caster = SimpleNamespace(id=caster_id, team=1)
        fight = SimpleNamespace(
            actors={101: owner, caster_id: caster}, native_active_spell_id=3700
        )
        handler = SimpleNamespace(
            fight=fight, packets=[], action_id=1, allocate_uid=lambda: 30
        )
        options = dict(
            actor_reference=lambda actor: 2502 if actor is caster else None,
            actor_real_level=lambda actor: 85 if actor is owner else 100,
            active_roots=dj.SETUP_SPELL_ROOTS if native_spell_continues else (95219,),
        )
        with patch.object(dj, "install_control_book", return_value=()) as grant:
            self.assertIsNone(
                dj.observe_native_state(
                    handler,
                    {"effect_class": 304},
                    EffectInvocation(95845, 1, caster_id, 101, (0, 0, 0)),
                    challenge,
                    **options
                )
            )
            grant.assert_not_called()
            fight.native_dj_setup_pending = json.loads(
                json.dumps(fight.native_dj_setup_pending)
            )
            if not native_spell_continues:
                fight.native_active_spell_id = None
            state_caster = caster_id if native_spell_continues else 101
            for index, reference in enumerate([1932, 1943, 1934, 1945]):
                entry = state(31 + index, reference, 1 + index, caster=state_caster)
                owner.state_ledger.entries.append(entry)
                result = dj.observe_native_state(
                    handler,
                    {"effect_class": 304},
                    EffectInvocation(93252, 1, state_caster, 101, (0, 0, 0)),
                    entry,
                    **options
                )
                if index < 3:
                    self.assertIsNone(result)
                    grant.assert_not_called()
            self.assertEqual(result["index"], 0)
            self.assertEqual([row["level"] for row in result["expected"]], [1, 2, 3, 4])
            self.assertIsNone(fight.native_dj_setup_pending)
            grant.assert_called_once()


if __name__ == "__main__":
    unittest.main()
