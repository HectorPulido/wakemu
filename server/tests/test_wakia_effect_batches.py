import json
from types import SimpleNamespace
import unittest
from uuid import uuid4

from wakfu_server.combat_published_catalogs import PublishedStaticMapping, _SEAL
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import utility_targets


def effect(mask=8, **overrides):
    return (
        dict(variant=0, native_target_selector={"class": "fcE", "mask": mask})
        | overrides
    )


class EffectBatchTests(unittest.TestCase):
    def source(self, rows, *, failure=None):
        self.reads = []
        self.batches = []

        def read(key):
            self.reads.append(key)
            return json.dumps(rows[key]).encode()

        def batch(keys):
            self.batches.append(tuple(keys))
            if failure:
                raise failure
            return {key: json.dumps(rows[key]).encode() for key in keys if key in rows}

        reader = SimpleNamespace(
            representation="frozen_effect", record_bytes=read, get_many_bytes=batch
        )
        return SimpleNamespace(
            effects=PublishedStaticMapping(
                dict(revision=uuid4().hex, collection="effects", count=len(rows)),
                reader,
                _seal=_SEAL,
            )
        )

    def test_sibling_batches_preserve_levels_variants_cycles_and_empty_aim(self):
        rows = {
            "1": effect(2, variant=1),
            "2": effect(4, minimum_level=11),
            "3": effect(children=[3, 4, 5]),
            "4": effect(),
            "5": effect(),
        }
        source = self.source(rows)
        for level, rule in ((10, None), (11, {"maximum": 0})):
            expected = utility_targets(
                SimpleNamespace(effects=rows), [1, 2, 3], level, rule=rule
            )
            self.assertEqual(
                utility_targets(source, [1, 2, 3], level, rule=rule), expected
            )
        self.assertEqual(self.batches, [("3", "2", "1"), ("5", "4")])
        self.assertEqual(self.reads, [])

    def test_sparse_or_unsupported_batch_keeps_individual_missing_semantics(self):
        rows = {"2": effect()}
        for failure in (None, ValueError("unsupported")):
            with self.subTest(failure=failure):
                source = self.source(rows, failure=failure)
                result = utility_targets(source, [1, 2], 10)
                self.assertEqual(
                    result, utility_targets(SimpleNamespace(effects=rows), [1, 2], 10)
                )
                self.assertTrue(result["utilityTargetUnknown"])
                self.assertFalse(result["utilityOnEnemies"])
        source = self.source(rows, failure=ValueError("unsupported"))
        with self.assertRaisesRegex(OSError, "unavailable"):

            def fail(key):
                raise OSError("unavailable")

            source.effects._reader.record_bytes = fail
            utility_targets(source, [1, 2], 10)

    def test_walk_cap_and_read_order_survive_batching(self):
        rows = {str(i): effect() for i in range(1, 131)}
        rows["1"] = effect(2)
        source = self.source(rows)
        result = utility_targets(source, range(1, 131), 10)
        self.assertTrue(result["utilityTargetUnknown"])
        self.assertEqual(result["utilityEffectRelations"], ["enemy"])
        self.assertEqual([len(batch) for batch in self.batches], [32] * 4)
        self.assertEqual(
            [int(k) for batch in self.batches for k in batch], list(range(130, 2, -1))
        )

    def test_mutable_inputs_keep_individual_lookups(self):
        seen = []

        class Rows(dict):
            def get(self, key):
                seen.append(key)
                return super().get(key)

        source = SimpleNamespace(effects=Rows({"1": effect(), "2": effect()}))
        self.assertTrue(utility_targets(source, [1, 2], 10)["utilityOnEnemies"])
        source.effects["2"] = effect(2)
        self.assertFalse(utility_targets(source, [1, 2], 10)["utilityOnEnemies"])
        self.assertEqual(seen, ["2", "1", "2", "1"])
