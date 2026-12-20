"""Scoped advisory phase policy; actual native AI execution is qualified separately."""

from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server import combat_ai_callback_spells as callbacks


class ScriptedPhaseOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(
            policy="reviewed-test-phase",
            map_id=363,
            layout_policy="reviewed-test-layout",
            layout_authority="reviewed-test-authority",
            actor_reference=1988,
            initial_state=7325,
            spell_reference=7508,
            source_effect_path=[332478, 332536, 332566, 332725],
            native_revision="a" * 64,
            source_closure_sha256="b" * 64,
            authority="authorized_wakemu_native_content_reconstruction",
        )
        self.actor = SimpleNamespace(id=-200, controlled=False, effective_level=110)
        self.fight = SimpleNamespace(
            current=self.actor,
            native_encounter_scene_layout=dict(
                policy=self.row["layout_policy"],
                authority=self.row["layout_authority"],
                map_id=363,
                original_world_coordinates=False,
            ),
            native_npc_initialization_receipts={
                -200: dict(
                    ref=1988,
                    descriptor_level=110,
                    initialized=True,
                    raw_triples=[7325, 1, 1],
                )
            },
        )
        self.monsters = {-200: dict(id=-200, ref=1988)}
        self.owned = {7503: 100, 7508: 100}
        self.enterContext(
            patch.object(callbacks, "_layout_declarations", return_value=(self.row,))
        )
        self.qualified = self.enterContext(
            patch.object(callbacks, "_qualified", return_value={7508})
        )
        self.enterContext(
            patch(
                "wakfu_server.combat_npc_attack.npc_spell_catalog",
                return_value={
                    "activation_policy": {
                        "enabled_monsters": {
                            "1988": {
                                "initial_state_triples": [7325, 1, 1],
                            }
                        }
                    },
                },
            )
        )
        self.enterContext(
            patch("wakfu_server.native_catalog.release", return_value="a" * 64)
        )
        self.enterContext(
            patch(
                "wakfu_server.combat_encounter_scene_policy.frozen_scene",
                return_value=None,
            )
        )

    def test_advice_excludes_scripted_phase_and_preserves_original_book_and_source_path(
        self,
    ):
        before = deepcopy(self.owned)
        self.assertEqual(
            callbacks.deliberate_spells(self.fight, self.owned, self.monsters),
            {7503: 100},
        )
        self.assertEqual(self.owned, before)
        import json

        record = json.loads(self.qualified.call_args.args[0])
        self.assertEqual(
            record["paths"],
            [
                [
                    ["state", 7325],
                    ["effect", 332478],
                    ["effect", 332536],
                    ["effect", 332566],
                    ["effect", 332725],
                    ["spell", 7508],
                ]
            ],
        )

    def test_active_compatible_binding_changes_only_the_qualified_revision(self):
        import json

        callbacks.deliberate_spells(self.fight, self.owned, self.monsters)
        baseline = json.loads(self.qualified.call_args.args[0])
        self.row["compatible_revision"] = "c" * 64

        with patch("wakfu_server.native_catalog.release", return_value="c" * 64):
            callbacks.deliberate_spells(self.fight, self.owned, self.monsters)

        raw, revision = self.qualified.call_args.args
        self.assertEqual(json.loads(raw), dict(baseline, native_revision="c" * 64))
        self.assertEqual(revision, "c" * 64)

    def test_different_map_and_original_ground_or_neo_forms_do_not_inherit_policy(self):
        for reference, map_id in ((1988, 959), (1989, 363), (5798, 363), (5825, 363)):
            with self.subTest(reference=reference, map_id=map_id):
                self.monsters[-200]["ref"] = reference
                self.fight.native_encounter_scene_layout["map_id"] = map_id
                self.assertEqual(
                    callbacks.deliberate_spells(self.fight, self.owned, self.monsters),
                    self.owned,
                )
        self.qualified.assert_not_called()

    def test_same_reference_summon_does_not_inherit_original_constructor_policy(self):
        self.actor.native_summon_source = dict(ref=1988)
        self.assertEqual(
            callbacks.deliberate_spells(self.fight, self.owned, self.monsters),
            self.owned,
        )
        self.qualified.assert_not_called()

    def test_missing_or_changed_constructor_receipt_is_not_treated_as_verified(self):
        original = deepcopy(self.fight.native_npc_initialization_receipts[-200])
        for change in (
            None,
            dict(initialized=False),
            dict(raw_triples=[7325, 2, 1]),
            dict(ref=1989),
            dict(descriptor_level=111),
        ):
            with self.subTest(change=change):
                self.fight.native_npc_initialization_receipts = (
                    {} if change is None else {-200: dict(original, **change)}
                )
                with self.assertRaisesRegex(
                    ValueError, "actual original scene constructor"
                ):
                    callbacks.deliberate_spells(self.fight, self.owned, self.monsters)
        self.qualified.assert_not_called()

    def test_phase_declaration_cannot_fabricate_an_owned_ability(self):
        with self.assertRaisesRegex(ValueError, "missing from actual owned book"):
            callbacks.deliberate_spells(self.fight, {7503: 100}, self.monsters)


class DespairPhaseOwnershipTests(unittest.TestCase):
    def test_disintegration_is_owned_but_only_the_corruption_callback_can_cast_it(self):
        from wakfu_server import combat_encounter_roles, combat_tactical_ai, monsters
        from wakfu_server.wakia_bridge.wakfu_ai.native.native_oracle import NativeOracle

        # D176 final room, including the original constructor from fight 3781.
        boss = SimpleNamespace(
            id=-200, team=1, controlled=False, hp=297865, effective_level=238
        )
        refs = (5274, 5274, 5275, 5275, 5276, 5276, 5276, 5277)
        receipt = dict(
            initialized=True,
            ref=5277,
            descriptor_level=238,
            raw_triples=[6952, 1, 1, 5596, 1, 1],
        )
        fight = SimpleNamespace(
            current=boss,
            phase="active",
            native_npc_initialization_receipts={-200: receipt},
            native_encounter_roles=combat_encounter_roles._ordinary(
                1308, refs
            ).record(),
        )
        sources = {-200: dict(id=-200, ref=5277)}
        book = {
            a["spell_id"]: a["spell_level"]
            for a in monsters.native_abilities(5277, 238)
        }
        advice = callbacks.deliberate_spells(fight, book, sources)
        self.assertEqual(book, {7234: 200, 7235: 200, 7265: 200})
        self.assertEqual(advice, {7234: 200, 7235: 200})
        for spell in advice:
            callbacks.check_deliberate_cast(fight, sources, spell)

        action = dict(
            type="cast", spellId=7265, level=200, targetId=-200, target=[-23, -76, 36]
        )
        oracle = SimpleNamespace(
            owned_spells=lambda _: book, characters={}, monsters=sources
        )
        with self.assertRaisesRegex(ValueError, "native corruption callback"):
            NativeOracle.cast(
                oracle, SimpleNamespace(fight=fight), action, forecast=False
            )
        provider = combat_tactical_ai.NativeProvider({}, sources, b"")
        with patch.object(combat_tactical_ai, "state_key", return_value="test"):
            with self.assertRaisesRegex(ValueError, "native corruption callback"):
                provider.preview(fight, action, 5, forecast=False)

        with patch.dict(receipt, initialized=False):
            with self.assertRaisesRegex(ValueError, "original boss role"):
                callbacks.deliberate_spells(fight, book, sources)
        with patch.object(boss, "native_summon_source", {}, create=True):
            self.assertEqual(callbacks.deliberate_spells(fight, book, sources), book)
        with patch.dict(fight.native_encounter_roles, map_id=552):
            self.assertEqual(callbacks.deliberate_spells(fight, book, sources), book)
            callbacks.check_deliberate_cast(fight, sources, 7265)


class SpiritPhaseOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.boss = SimpleNamespace(id=-200, controlled=False, effective_level=200)
        self.fight = SimpleNamespace(current=self.boss)
        self.monsters = {-200: {"id": -200, "ref": 5848}}
        self.scripted = {8496, 8497, 8498, 8499, 8500}
        self.owned = {spell: 200 for spell in self.scripted}
        self.source = dict(map_id=1476, original_actor_id=-200, original_reference=5848)
        self.admission = self.enterContext(
            patch(
                "wakfu_server.combat_encounter_objective_spirit.spirit_admission",
                return_value={"source": self.source},
            )
        )
        self.enterContext(
            patch(
                "wakfu_server.combat_encounter_actor_contract.validate_actor_bindings",
                return_value={"boss": {"actor_id": -200}},
            )
        )
        self.constructor = self.enterContext(
            patch.object(callbacks, "_original_constructor", return_value=True)
        )
        self.qualify = self.enterContext(
            patch.object(
                callbacks, "_qualified_spirit_callbacks", return_value=self.scripted
            )
        )
        self.enterContext(
            patch("wakfu_server.native_catalog.release", return_value="a" * 64)
        )

    def test_admitted_boss_keeps_owned_callbacks_but_cannot_recommend_them(self):
        self.fight.native_spirit_scene_admission = {"source": self.source}
        before = self.owned.copy()
        self.assertEqual(
            callbacks.deliberate_spells(self.fight, self.owned, self.monsters), {}
        )
        self.assertEqual(self.owned, before)
        self.qualify.assert_called_once_with("a" * 64)

    def test_unqualified_spirit_and_other_map_keep_their_normal_advice(self):
        self.assertEqual(
            callbacks.deliberate_spells(self.fight, self.owned, self.monsters),
            self.owned,
        )
        self.admission.assert_not_called()

        self.fight.native_spirit_scene_admission = {"source": self.source}
        self.source["map_id"] = 999
        self.assertEqual(
            callbacks.deliberate_spells(self.fight, self.owned, self.monsters),
            self.owned,
        )
        self.qualify.assert_not_called()

    def test_admitted_spirit_cannot_filter_without_its_exact_constructor(self):
        self.fight.native_spirit_scene_admission = {"source": self.source}
        self.constructor.return_value = False
        with self.assertRaisesRegex(ValueError, "original boss constructor"):
            callbacks.deliberate_spells(self.fight, self.owned, self.monsters)
        self.qualify.assert_not_called()


if __name__ == "__main__":
    unittest.main()
