import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server import combat_published_catalogs as published
from wakfu_server.rii_lesson_spell_catalog import (
    SPELL_ROOTS,
    GRANT_EFFECT,
    catalog,
    select,
)
from wakfu_server.combat_effect_runtime import _merge_effects


class RiiLessonCatalogTests(unittest.TestCase):
    def fixture(self):
        roots = {ref for pair in SPELL_ROOTS.values() for ref in pair}
        effects = {str(ref): {"effect_class": 2, "children": []} for ref in roots}
        effects[str(GRANT_EFFECT)] = {"effect_class": 649, "children": []}
        return {
            "spells": {
                str(spell): {"level_zero_roots": list(pair)}
                for spell, pair in SPELL_ROOTS.items()
            },
            "effects": effects,
        }

    def test_only_training_closure_is_added_without_authorization(self):
        source = self.fixture()
        source["effects"]["999999"] = {"effect_class": 2, "children": []}
        selected = select(source)
        self.assertEqual(
            set(selected["effects"]),
            {str(ref) for pair in SPELL_ROOTS.values() for ref in pair}
            | {str(GRANT_EFFECT)},
        )
        existing = {"123": {"effect_class": 1, "children": []}}
        merged = _merge_effects(existing, selected)
        self.assertEqual(merged["123"], existing["123"])
        self.assertNotIn("999999", merged)

    def test_missing_or_changed_native_root_rejected(self):
        source = self.fixture()
        del source["effects"]["361189"]
        with self.assertRaises(ValueError):
            select(source)
        source = self.fixture()
        source["spells"]["7963"]["level_zero_roots"] = [361190]
        with self.assertRaises(ValueError):
            select(source)

    def test_runtime_batches_only_native_roots_and_follows_transitive_children(self):
        source = self.fixture()
        source["effects"]["361189"]["children"] = [123]
        source["effects"]["123"] = {"effect_class": 2, "children": []}
        source["effects"]["999"] = {"effect_class": 2, "children": []}
        batches, singles = [], []

        def sealed(name, rows):
            descriptor = dict(
                policy=published.POLICY,
                revision="a" * 64,
                manifest_sha256="a" * 64,
                collection=name,
                count=len(rows),
                ordered_keys_sha256="b" * 64,
            )

            def batch(keys):
                batches.append((name, tuple(keys)))
                return {key: json.dumps(rows[key]).encode() for key in keys}

            def single(key):
                singles.append((name, key))
                return json.dumps(rows[key]).encode()

            reader = SimpleNamespace(
                representation="native_json",
                descriptor=descriptor,
                get_many_bytes=batch,
                record_bytes=single,
            )
            with patch(
                "wakfu_server.native_compiled_catalog.published_collection",
                return_value=reader,
            ):
                return published.resolve_static_catalog_descriptor(descriptor)

        document = {name: sealed(name, rows) for name, rows in source.items()}
        catalog.cache_clear()
        self.addCleanup(catalog.cache_clear)
        with (
            patch.object(published, "compilation_mode", return_value=False),
            patch(
                "wakfu_server.native_catalog_document.load_published_document",
                return_value=document,
            ) as resolve,
            patch(
                "wakfu_server.native_catalog.load",
                side_effect=AssertionError("whole NPC tree"),
            ),
        ):
            selected = catalog()
            self.assertEqual(selected, select(source))
            self.assertIs(catalog(), selected)
            resolve.assert_called_once_with("native-npc-spell-effect-trees.json")
        self.assertEqual(
            [(name, len(keys)) for name, keys in batches],
            [("spells", 13), ("effects", 20)],
        )
        self.assertEqual(singles, [("effects", "123")])


if __name__ == "__main__":
    unittest.main()
