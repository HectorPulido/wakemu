"""Focused equivalence and retention checks for compact startup catalogs."""

from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import Mock

from wakfu_server.compact_catalog import ReferenceIndex, monster_fields


class CompactCatalogTests(unittest.TestCase):
    def test_lookup_and_eviction_keep_original_rows_without_source_io(self):
        rows = [
            dict(ref=i, name="étoile", nested=[None, True, 9.0, {"values": [i]}])
            for i in range(700)
        ]
        loader = Mock(return_value={"sample": rows})
        index = ReferenceIndex(loader, "fixture", "sample", "ref")
        self.assertEqual(list(index), list(range(len(rows))))
        self.assertIs(index[0], index.get(0))
        self.assertEqual(list(index.values()), rows)
        self.assertLess(index._row.cache_info().currsize, len(rows))
        self.assertEqual(index[0], rows[0])
        self.assertIs(type(index[0]["nested"][2]), float)
        self.assertIsNone(index.get(701))
        with self.assertRaises(KeyError):
            index[701]
        loader.assert_called_once_with("fixture")

    def test_keeps_only_used_monster_fields_and_coalesces_reads(self):
        row = dict(ref=2, collect_actions=[{"d": 7}], combat_drops=[{"odds": 0.01}])
        source = dict(
            schema_version=1,
            territories=[{"territory_id": 41}],
            monsters=[dict(row, raw_native={"unused": []})],
        )
        loader = Mock(return_value=source)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(monster_fields, [loader] * 12))
        loader.assert_called_once()
        self.assertEqual(results[0], dict(source, monsters=[row]))
        self.assertTrue(all(d is results[0] for d in results))
        self.assertIsNot(results[0]["territories"], source["territories"])
        with self.assertRaises(ValueError):
            monster_fields(Mock(return_value={"monsters": ["bad"]}))
