"""Native-target projection for real Miluba and Minilubo spell rows."""
import unittest

from wakfu_server import native_catalog
from wakfu_server.paths import DATA_ROOT
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_native_amount import (
    immediate_group_damage_area,
    immediate_transfer_damage,
    project_native_amount,
    self_group_damage,
)


class JondoNativeSpellTargetProjectionTests(unittest.TestCase):
    path = DATA_ROOT / "native-npc-spell-effect-trees.json"

    @classmethod
    def setUpClass(cls):
        cls.effects = {}

    def effect(self, reference):
        key = str(reference)
        if key not in self.effects:
            self.effects[key] = native_catalog.record(self.path, "effects", reference)
        self.assertIsNotNone(self.effects[key], f"missing native effect {reference}")
        return self.effects[key]

    def test_miluba_6867_projects_its_cross_damage_from_the_selected_target(self):
        # At level 74 this is the real 6867 group and first damage child.
        group = self.effect(293143)
        child = self.effect(293144)
        self.assertEqual(group["children"][0], 293144)
        projected = immediate_group_damage_area(group, {"293144": child}, 74)
        self.assertIsNotNone(projected)
        child_reference, area = projected
        self.assertEqual(child_reference, 293144)
        self.assertEqual(
            area["fixedCells"],
            [[-1, 0], [0, -1], [0, 0], [0, 1], [1, 0]],
        )
        amount = project_native_amount(child, 74, source_binding_known=True)
        self.assertEqual(amount["nativeBase"]["value"], 25)
        self.assertTrue(amount["nativeBase"]["sourceBindingKnown"])

    def test_excarnus_7486_projects_its_own_center_and_summon_filters(self):
        roots = [332100, 332105]
        effects = {str(root): self.effect(root) for root in roots}
        effects.update(
            {str(child): self.effect(child) for child in effects["332100"]["children"]}
        )
        damage = self_group_damage(effects, roots, 80)
        self.assertEqual(set(damage), {332092, 332101})
        for ref, summon in ((332092, False), (332101, True)):
            geometry, target_summon = damage[ref]
            self.assertIs(target_summon, summon)
            self.assertTrue(geometry["nativeGroupCenterOnCaster"])
            self.assertTrue(geometry["nativeAreaUseTargetRadius"])
            self.assertEqual(len(geometry["fixedCells"]), 41)
        other_root = dict(
            effects["332105"], native_target_selector={"class": "fcE", "mask": 9}
        )
        self.assertEqual(
            self_group_damage({**effects, "332105": other_root}, roots, 80), {}
        )

    def test_minilubo_7498_preserves_normal_and_summon_target_filters(self):
        # 7498 has two native eYy roots: one excludes summons, the other
        # selects summons. Keep the actual child binding and target policy.
        for root_id, expected_summon_target in ((332460, False), (332462, True)):
            with self.subTest(root=root_id):
                root = self.effect(root_id)
                effects = {str(root_id): root}
                effects.update(
                    {str(child): self.effect(child) for child in root["children"]}
                )
                transfer = immediate_transfer_damage(root, effects, 95)
                self.assertIsNotNone(transfer)
                self.assertEqual(transfer[0], root["children"][0])
                self.assertIs(transfer[2], expected_summon_target)


if __name__ == "__main__":
    unittest.main()
