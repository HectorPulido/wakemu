import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server.combat_published_catalogs import (
    PublishedStaticMapping,
    _SEAL,
    prefetch_static_scalars,
    static_row_scalar,
)
from wakfu_server.combat_retained_runtime import NativeRetainedRuntime


class RetainedSpellContainerLookupTests(unittest.TestCase):
    def setUp(self):
        static_row_scalar.cache_clear()
        self.addCleanup(static_row_scalar.cache_clear)
        self.reads = []
        self.batches = []
        self.runtime = object.__new__(NativeRetainedRuntime)
        self.runtime.plan = {"spell_id": 6507, "evaluation_level": 93}
        self.runtime.metadata = {}

    def published(self, name, rows, revision="a"):
        def read(key):
            self.reads.append((revision, name, key))
            return json.dumps(rows[key]).encode()

        def batch(keys):
            self.batches.append((revision, name, tuple(keys)))
            return {key: json.dumps(rows[key]).encode() for key in keys if key in rows}

        return PublishedStaticMapping(
            dict(revision=revision, collection=name, count=len(rows)),
            SimpleNamespace(
                representation="native_json", record_bytes=read, get_many_bytes=batch
            ),
            _seal=_SEAL,
        )

    def test_sparse_prefetch_distinguishes_false_from_absence_per_revision(self):
        aliases = self.published("retained", {"6507": {"protected": False}})
        self.runtime.metadata["spells"] = aliases
        casting = self.published("casting", {"6012": {"protected": True}})
        prefetch_static_scalars(aliases, iter(["6012", "6507", "6012"]), "protected")
        prefetch_static_scalars(aliases, ["6507", "6012"], "protected")
        self.assertEqual(self.batches, [("a", "retained", ("6012", "6507"))])
        with patch(
            "wakfu_server.combat_native_spell_casting.catalog", return_value=casting
        ) as load:
            self.assertIs(self.runtime.container(None)[0]["spell_protected"], False)
            self.runtime.plan["spell_id"] = 6012
            self.assertIs(self.runtime.container(None)[0]["spell_protected"], True)
            self.assertEqual(self.reads, [("a", "casting", "6012")])
            changed = self.published("retained", {"6012": {"protected": False}}, "b")
            self.runtime.metadata["spells"] = changed
            prefetch_static_scalars(changed, ["6012"], "protected")
            self.assertEqual(self.batches[-1], ("b", "retained", ("6012",)))
            self.assertIs(self.runtime.container(None)[0]["spell_protected"], False)
            load.assert_called_once_with()
            self.assertEqual(self.reads, [("a", "casting", "6012")])

    def test_failed_prefetch_cannot_turn_a_present_row_into_a_missing_alias(self):
        aliases = self.published("retained", {"6507": {"protected": True}})
        self.runtime.metadata["spells"] = aliases
        with patch.object(
            aliases._reader, "get_many_bytes", side_effect=OSError("offline")
        ):
            with self.assertRaisesRegex(OSError, "offline"):
                prefetch_static_scalars(aliases, ["3027", "6507"], "protected")
        with patch("wakfu_server.combat_native_spell_casting.catalog") as casting:
            self.assertTrue(self.runtime.container(None)[0]["spell_protected"])
            casting.assert_not_called()
        self.assertEqual(self.reads, [("a", "retained", "6507")])
        prefetch_static_scalars(aliases, ["3027", "6507"], "protected")
        self.assertEqual(self.batches, [("a", "retained", ("3027",))])

    def test_missing_alias_and_casting_flag_are_pinned_but_container_is_fresh(self):
        self.runtime.metadata["spells"] = self.published("retained", {})
        casting = self.published("casting", {"6507": {"protected": False}})
        with patch(
            "wakfu_server.combat_native_spell_casting.catalog", return_value=casting
        ):
            first, uid = self.runtime.container(None)
            first["spell_protected"] = True
            self.runtime.plan["evaluation_level"] = 94
            second, next_uid = self.runtime.container(None)
            self.assertIs(second["spell_protected"], False)
            self.assertEqual((second["container_type"], next_uid - uid), (11, 1))
            self.assertEqual(
                self.reads, [("a", "retained", "6507"), ("a", "casting", "6507")]
            )
            self.runtime.metadata["spells"] = self.published(
                "retained", {"6507": {"protected": True}}, "b"
            )
            third, _ = self.runtime.container(None)
            self.assertEqual(third["container_type"], 25)
            self.assertEqual(len(self.reads), 3)

    def test_invalid_published_flag_never_falls_back(self):
        with patch("wakfu_server.combat_native_spell_casting.catalog") as casting:
            for revision, value, error in (
                ("a", {}, KeyError),
                ("b", {"protected": 0}, ValueError),
                ("c", {"protected": None}, ValueError),
            ):
                self.runtime.metadata["spells"] = self.published(
                    "retained", {"6507": value}, revision
                )
                with self.assertRaises(error):
                    self.runtime.container(None)
            casting.assert_not_called()

    def test_reader_failure_does_not_poison_next_lookup(self):
        rows = self.published("retained", {})
        self.runtime.metadata["spells"] = rows
        with patch.object(
            rows._reader,
            "record_bytes",
            side_effect=[OSError("unavailable"), b'{"protected":true}'],
        ):
            with self.assertRaises(OSError):
                self.runtime.container(None)
            self.assertTrue(self.runtime.container(None)[0]["spell_protected"])

    def test_mutable_sources_and_levels_are_rechecked(self):
        row = {"protected": True}
        self.runtime.metadata["spells"] = {"6507": row}
        prefetch_static_scalars(self.runtime.metadata["spells"], ["6507"], "protected")
        self.assertEqual(self.runtime.container(None)[0]["container_type"], 25)
        row["protected"] = False
        self.assertEqual(self.runtime.container(None)[0]["container_type"], 11)
        self.runtime.plan["evaluation_level"] = True
        with self.assertRaisesRegex(ValueError, "Missing native spell container"):
            self.runtime.container(None)
