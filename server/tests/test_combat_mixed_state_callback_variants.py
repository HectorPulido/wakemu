"""Mixed native states select callback alternatives, retaining independent roots."""
from collections import OrderedDict
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server.combat_published_catalogs import (
    POLICY,
    resolve_static_catalog_descriptor,
)
from wakfu_server.combat_state_variants import (
    paired_state_callback,
    state_child_variant_mode,
)


class MixedStateCallbackVariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Exact published native contracts; this pure policy test does not
        # need to initialize every class and the full combat runtime catalogue.
        fixture = Path(__file__).parent / "fixtures/rogue_mixed_callback_roots.json"
        cls.definitions = json.loads(fixture.read_text())["definitions"]

    def fixture(self):
        return SimpleNamespace(
            reference=7923, effect_ids=[358848, 358850, 416453, 416454]
        ), deepcopy(self.definitions)

    def published(self, rows, *, revision="a", fail_once=None):
        reads = []

        class Reader:
            representation = "native_json"
            descriptor = dict(
                policy=POLICY,
                revision=revision * 64,
                manifest_sha256=revision * 64,
                collection="mixed-callback/effects",
                count=len(rows),
                ordered_keys_sha256="c" * 64,
            )

            def record_bytes(self, key):
                reads.append(key)
                if key == fail_once and reads.count(key) == 1:
                    raise OSError("interrupted callback catalog read")
                return json.dumps(rows[key]).encode()

        with patch(
            "wakfu_server.native_compiled_catalog.published_collection",
            return_value=Reader(),
        ):
            return resolve_static_catalog_descriptor(Reader.descriptor), reads

    def mode(self, state, definitions, reference, critical):
        with patch(
            "wakfu_server.combat_state_variants.resolve_state_container",
            return_value=state,
        ):
            return state_child_variant_mode(
                SimpleNamespace(),
                19,
                effect_definitions=definitions,
                causing_critical=critical,
                effect_reference=reference,
            )

    def test_mixed_subscribed_pair_selects_actual_causing_branch(self):
        state, definitions = self.fixture()
        for reference in (358848, 358850):
            self.assertTrue(paired_state_callback(state, definitions, reference))
            self.assertEqual(
                self.mode(state, definitions, reference, False), "EFFECTS_ONLY"
            )
            self.assertEqual(
                self.mode(state, definitions, reference, True), "CRITICALS_ONLY"
            )

    @patch(
        "wakfu_server.combat_state_variants._PUBLISHED_PAIRS", new_callable=OrderedDict
    )
    def test_published_roots_read_once_but_critical_branch_is_per_call(self, _cache):
        state, rows = self.fixture()
        definitions, reads = self.published(rows)
        self.assertEqual(self.mode(state, definitions, 358848, False), "EFFECTS_ONLY")
        self.assertCountEqual(reads, map(str, state.effect_ids))
        self.assertEqual(self.mode(state, definitions, 358848, True), "CRITICALS_ONLY")
        self.assertEqual(self.mode(state, definitions, 358850, False), "EFFECTS_ONLY")
        with self.assertRaisesRegex(ValueError, "causing branch"):
            self.mode(state, definitions, 358850, None)
        for ref in (416453, 416454, 417862):
            self.assertEqual(self.mode(state, definitions, ref, True), "ALL")
        self.assertCountEqual(reads, map(str, state.effect_ids))

    @patch(
        "wakfu_server.combat_state_variants._PUBLISHED_PAIRS", new_callable=OrderedDict
    )
    def test_published_pairs_follow_the_complete_population_and_revision(self, _cache):
        state, rows = self.fixture()
        rows["999999"] = deepcopy(rows["358848"])
        definitions, reads = self.published(rows)
        self.assertEqual(self.mode(state, definitions, 358848, True), "CRITICALS_ONLY")
        state.effect_ids[-1] = 999999
        self.assertEqual(self.mode(state, definitions, 358848, True), "ALL")
        self.assertIn("999999", reads)
        state.effect_ids[-1] = 416454
        self.assertEqual(self.mode(state, definitions, 358848, True), "CRITICALS_ONLY")
        changed = deepcopy(rows)
        changed["358850"]["target_masks"][5] = [1001]
        other, other_reads = self.published(changed, revision="b")
        self.assertEqual(self.mode(state, other, 358848, True), "ALL")
        self.assertCountEqual(other_reads, map(str, state.effect_ids))

    @patch(
        "wakfu_server.combat_state_variants._PUBLISHED_PAIRS", new_callable=OrderedDict
    )
    def test_interrupted_population_read_retries_without_a_partial_result(self, _cache):
        state, rows = self.fixture()
        definitions, reads = self.published(rows, fail_once="416453")
        with self.assertRaisesRegex(OSError, "interrupted callback"):
            self.mode(state, definitions, 358848, False)
        before_retry = len(reads)
        self.assertEqual(self.mode(state, definitions, 358848, True), "CRITICALS_ONLY")
        self.assertEqual(self.mode(state, definitions, 358850, False), "EFFECTS_ONLY")
        self.assertCountEqual(reads[before_retry:], map(str, state.effect_ids))

    def test_mutable_callbacks_observe_in_place_subscription_changes(self):
        state, definitions = self.fixture()
        masks = definitions["358850"]["target_masks"]
        self.assertEqual(self.mode(state, definitions, 358848, True), "CRITICALS_ONLY")
        masks[5] = [1001]
        self.assertEqual(self.mode(state, definitions, 358848, True), "ALL")
        masks[5] = [1010]
        self.assertEqual(self.mode(state, definitions, 358848, False), "EFFECTS_ONLY")

    def test_independent_stat_roots_and_group_descendants_remain_all(self):
        state, definitions = self.fixture()
        for reference in (416453, 416454, 417862, 417863):
            self.assertEqual(self.mode(state, definitions, reference, True), "ALL")

    def test_subscription_mismatch_is_not_a_pair(self):
        state, definitions = self.fixture()
        masks = list(definitions["358850"]["target_masks"])
        masks[5] = [1001]
        definitions["358850"]["target_masks"] = masks
        self.assertEqual(self.mode(state, definitions, 358848, False), "ALL")

    def test_ambiguous_or_incomplete_population_does_not_select(self):
        state, definitions = self.fixture()
        state.effect_ids.append(999999)
        definitions["999999"] = deepcopy(definitions["358848"])
        self.assertEqual(self.mode(state, definitions, 358848, False), "ALL")
        state, definitions = self.fixture()
        del definitions["416453"]["criteria"]
        self.assertEqual(self.mode(state, definitions, 358848, True), "ALL")

    def test_paired_callback_requires_actual_causing_branch(self):
        state, definitions = self.fixture()
        with self.assertRaisesRegex(ValueError, "causing branch"):
            self.mode(state, definitions, 358848, None)
