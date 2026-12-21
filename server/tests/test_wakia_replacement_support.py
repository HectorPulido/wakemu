import unittest

from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_capabilities import (
    _replacement_breed,
)


class ReplacementSupportTests(unittest.TestCase):
    def test_only_point_replacement_with_independent_self_cleanse_qualifies(self):
        point = dict(
            area_class="anD",
            area_native="point",
            native_execution_mode=2,
            native_target_selector={"class": "fcE", "mask": 1},
        )
        group = dict(
            point,
            effect_class=330,
            parameter_count=1,
            children=(2, 3),
            criteria='IsBreedId("target", 2094)',
        )
        catalog = {
            "1": group,
            "2": dict(point, effect_class=28),
            "3": dict(point, effect_class=307),
        }
        cleanse = dict(
            nativeReference=4, kind="remove_state", targets=["self"], inArea=False
        )
        births = [dict(nativeReference=3)]
        self.assertEqual(_replacement_breed((1,), catalog, [], births), 2094)
        self.assertEqual(_replacement_breed((4, 1), catalog, [cleanse], births), 2094)
        self.assertIsNone(_replacement_breed((4, 1, 5), catalog, [cleanse], births))
        self.assertIsNone(
            _replacement_breed(
                (4, 1), catalog, [dict(cleanse, targets=["ally"])], births
            )
        )
        for change in (
            dict(criteria='IsBreedId("caster", 2094)'),
            dict(criteria='IsBreedId("target", 2094) or True'),
            dict(children=(3, 2)),
            dict(parameter_count=3),
            dict(area_native="circle"),
            dict(native_target_selector={"class": "fcE", "mask": 2}),
        ):
            with self.subTest(change=change):
                altered = {**catalog, "1": dict(group, **change)}
                self.assertIsNone(_replacement_breed((1,), altered, [], births))
