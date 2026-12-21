"""Immutable native byte hits reuse SHA proof; changed/custom reads revalidate."""
import hashlib
import unittest
from unittest.mock import patch

from wakfu_server import native_compiled_catalog as compiled
from wakfu_server import native_catalog_index as indexed


class CompiledByteProofTests(unittest.TestCase):
    def test_batch_timing_is_scoped_and_counts_only_misses_even_on_failure(self):
        backend = compiled.CompiledCatalogBackend(
            None, None, cache=indexed.BoundedByteCache()
        )
        descriptor = dict(revision="a" * 64, collection="fixture", count=3)
        hot = ({"1": b"10"}, [])
        cold = ({}, ["2"])
        with patch.object(
            backend, "_cached_bytes", side_effect=[hot, cold, cold, cold]
        ), patch.object(
            backend, "_many_bytes", side_effect=[{"2": b"20"}, OSError("failed"), {}]
        ), patch.object(
            compiled.time, "perf_counter", side_effect=[1, 1.5, 2, 2.25, 3, 4]
        ):
            with compiled.compiled_read_timing() as outer:
                self.assertEqual(backend.many_bytes(descriptor, [1]), {1: b"10"})
                self.assertEqual(backend.many_bytes(descriptor, [2]), {2: b"20"})
                with self.assertRaisesRegex(OSError, "failed"):
                    with compiled.compiled_read_timing() as inner:
                        backend.many_bytes(descriptor, [2])
                self.assertEqual(inner, {"batches": 1, "seconds": 0.25})
                self.assertEqual(backend.many_bytes(descriptor, [2]), {})
            self.assertEqual(outer, {"batches": 2, "seconds": 1.5})
            self.assertIsNone(compiled._READ_TIMING.get())

    def test_detailed_timing_keeps_only_positive_canonical_miss_references(self):
        backend = compiled.CompiledCatalogBackend(
            None, None, cache=indexed.BoundedByteCache()
        )
        descriptor = dict(revision="a" * 64, collection="effects", count=32)
        # A real cache hit appears alone, then alongside a partial miss.
        raw = b"42"
        checksum = hashlib.sha256(raw).hexdigest()
        backend.cache.put(
            backend._authority_key(descriptor, "42"),
            compiled.canonical_bytes([0, checksum, len(raw)]),
        )
        backend.cache.put(backend._raw_key(descriptor, "42", checksum), raw)
        with patch.object(
            backend, "_many_bytes", side_effect=[{"42": raw}, OSError("retry"), {}]
        ), patch.object(
            compiled.time, "perf_counter", side_effect=[1, 1.5, 2, 2.25, 3, 4]
        ):
            with compiled.compiled_read_timing(details=True) as outer:
                self.assertEqual(backend.many_bytes(descriptor, [42]), {42: raw})
                self.assertEqual(outer["collections"], {})
                backend.many_bytes(
                    descriptor,
                    [
                        42,
                        7,
                        "7",
                        "15",
                        "text",
                        -1,
                        "0",
                        0,
                        "+6",
                        "03",
                        " 2",
                        "4.0",
                        "５",
                    ],
                )
                with self.assertRaisesRegex(OSError, "retry"):
                    with compiled.compiled_read_timing(details=True) as inner:
                        backend.many_bytes(descriptor, [99])
                self.assertEqual(
                    inner["collections"]["effects"],
                    {
                        "batches": 1,
                        "seconds": 0.25,
                        "refs": [99],
                    },
                )
                backend.many_bytes(descriptor, [15, "9", "text"])
        self.assertEqual(
            outer,
            {
                "batches": 2,
                "seconds": 1.5,
                "collections": {
                    "effects": {"batches": 2, "seconds": 1.5, "refs": [7, 15, 9]},
                },
            },
        )
        self.assertIsNone(compiled._READ_TIMING.get())

    def test_detailed_timing_bounds_each_collection_without_losing_global_totals(self):
        backend = compiled.CompiledCatalogBackend(
            None, None, cache=indexed.BoundedByteCache()
        )
        descriptor = dict(revision="a" * 64, collection="effects", count=32)
        with (
            patch.object(backend, "_many_bytes", return_value={}),
            compiled.compiled_read_timing(details=True) as sample,
        ):
            backend.many_bytes(descriptor, range(1, 12))
            for index in range(12):
                backend.many_bytes(
                    dict(descriptor, collection=f"other-{index}"), ["17"]
                )
            backend.many_bytes(descriptor, [33])
        self.assertEqual(sample["batches"], 14)
        self.assertEqual(len(sample["collections"]), 12)
        effects = sample["collections"]["effects"]
        self.assertEqual(effects["batches"], 2)
        self.assertEqual(effects["refs"], list(range(1, 9)))
        for name, timing in sample["collections"].items():
            self.assertGreaterEqual(timing["seconds"], 0)
            if name != "effects":
                self.assertEqual(timing["refs"], [17])

    def test_first_validation_reuse_replacement_eviction_budget_and_custom_cache(self):
        raw = b'{"payload":"' + b"x" * 65536 + b'"}'
        sha = hashlib.sha256
        checksum = sha(raw).hexdigest()
        descriptor = dict(revision="a" * 64, collection="fixture", count=2)
        cache = indexed.BoundedByteCache()
        backend = compiled.CompiledCatalogBackend(None, None, cache=cache)
        authority_key = backend._authority_key(descriptor, "1")
        raw_key = backend._raw_key(descriptor, "1", checksum)
        authority = compiled.canonical_bytes([0, checksum, len(raw)])
        cache.put(authority_key, authority)
        cache.put(raw_key, raw)
        hashed = []

        def measured(value):
            if len(value) == len(raw):
                hashed.append(value)
            return sha(value)

        with patch.object(indexed.hashlib, "sha256", new=measured):
            for _ in range(4):
                found, pending = backend._cached_bytes(descriptor, ["1"])
                self.assertEqual(found, {"1": raw})
                self.assertEqual(pending, [])
            self.assertEqual(len(hashed), 1)
            # Same content in a newly admitted object has no inherited proof.
            replacement = bytes(bytearray(raw))
            self.assertIsNot(replacement, raw)
            cache.put(raw_key, replacement)
            self.assertEqual(backend._cached_bytes(descriptor, ["1"])[0], {"1": raw})
            self.assertEqual(len(hashed), 2)
            self.assertIsNone(cache.get_verified_sha256(raw_key, "0" * 64, len(raw)))
            self.assertEqual(len(hashed), 3)
            corrupt = b"!" + raw[1:]
            cache.put(raw_key, corrupt)
            self.assertEqual(backend._cached_bytes(descriptor, ["1"]), ({}, ["1"]))
            self.assertEqual(len(hashed), 4)
            cache.clear()
            self.assertEqual(cache.cache_info()["bytes"], 0)
            cache.put(raw_key, raw)
            self.assertIs(cache.get_verified_sha256(raw_key, checksum, len(raw)), raw)
            self.assertEqual(len(hashed), 5)

        # Proof bytes consume the same configured budget, and eviction never
        # leaves a separate byte-owning proof behind.
        bounded = indexed.BoundedByteCache(max_bytes=len(raw) + 1, max_entries=1)
        bounded.put("a", raw)
        self.assertIs(bounded.get_verified_sha256("a", checksum, len(raw)), raw)
        self.assertIsNone(bounded.get("a"))
        self.assertEqual(bounded.cache_info()["entries"], 0)
        self.assertEqual(bounded.cache_info()["bytes"], 0)
        cache = indexed.BoundedByteCache(max_entries=1)
        cache.put("a", raw)
        cache.get_verified_sha256("a", checksum, len(raw))
        cache.put("b", b"b")
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.cache_info()["bytes"], 2)

        class CustomCache(indexed.BoundedByteCache):
            def get(self, key):
                value = super().get(key)
                return self.mutable if key == raw_key and value is not None else value

        custom = CustomCache()
        custom.mutable = bytearray(raw)
        custom.put(authority_key, authority)
        custom.put(raw_key, raw)
        backend = compiled.CompiledCatalogBackend(None, None, cache=custom)
        self.assertEqual(backend._cached_bytes(descriptor, ["1"])[1], [])
        custom.mutable[0] = ord("!")
        self.assertEqual(backend._cached_bytes(descriptor, ["1"]), ({}, ["1"]))

    def test_replacement_during_hash_does_not_certify_the_replacement(self):
        raw, replacement = b'{"value":1}', b'{"value":2}'
        sha = hashlib.sha256
        checksum = sha(raw).hexdigest()
        descriptor = dict(revision="a" * 64, collection="fixture", count=2)
        cache = indexed.BoundedByteCache()
        backend = compiled.CompiledCatalogBackend(None, None, cache=cache)
        raw_key = backend._raw_key(descriptor, "1", checksum)
        cache.put(
            backend._authority_key(descriptor, "1"),
            compiled.canonical_bytes([0, checksum, len(raw)]),
        )
        cache.put(raw_key, raw)
        replaced = []

        def interleaved_hash(value):
            if value is raw:
                replaced.append(True)
                cache.put(raw_key, replacement)
            return sha(value)

        with patch.object(indexed.hashlib, "sha256", new=interleaved_hash):
            # The captured immutable bytes remain valid after eviction/replacement.
            self.assertEqual(backend._cached_bytes(descriptor, ["1"]), ({"1": raw}, []))
        self.assertEqual(replaced, [True])
        self.assertIs(cache.get(raw_key), replacement)
        # The original read must not publish its proof onto different bytes.
        self.assertEqual(backend._cached_bytes(descriptor, ["1"]), ({}, ["1"]))
