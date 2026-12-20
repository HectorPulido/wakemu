"""The Crow book can follow unrelated publications without changing class books."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from wakfu_server import combat_morph_spellbook as morph
from wakfu_server import native_catalog_compatibility as compatibility
from wakfu_server.paths import DATA_ROOT


class MorphCatalogInheritanceTests(unittest.TestCase):
    def test_unlisted_release_inherits_crow_only_with_both_original_sources(self):
        base = morph._native_class_morph_document()
        before = deepcopy(base)
        self.assertNotIn("1982", before["profiles"])
        path = DATA_ROOT / "combat-state-definitions.json"
        effect = morph.protocol_catalog.record(path, "effects", 67443)
        original = morph.protocol_catalog.document_hashes()
        self.addCleanup(morph.native_morph_profiles.cache_clear)

        for index, changed in enumerate(
            (None, "native-class-morph-profiles.json", "combat-state-definitions.json")
        ):
            revision = str(index + 1) * 64
            published = dict(original)
            if changed:
                published[changed] = "0" * 64
            with (
                self.subTest(changed=changed),
                patch.object(morph.protocol_catalog, "release", return_value=revision),
                patch.object(
                    compatibility, "_current_documents", return_value=published
                ),
                patch.object(
                    morph.protocol_catalog, "record", return_value=effect
                ) as record,
            ):
                morph.native_morph_profiles.cache_clear()
                profiles = morph.native_morph_profiles()
                if changed:
                    record.assert_not_called()
                    self.assertEqual(profiles, before["profiles"])
                else:
                    record.assert_called_once_with(path, "effects", 67443)
                    self.assertEqual(set(profiles), set(before["profiles"]) | {"1982"})
                    for key, profile in before["profiles"].items():
                        self.assertEqual(profiles[key], profile)
                    self.assertEqual(
                        list(morph.build_morph_book(profiles["1982"], 1)),
                        [2918, 2919, 2921, 2920, 2922],
                    )
                self.assertEqual(base, before)
