"""Process-local indexes for read-only native JSON rows.

Decoded JSON dictionaries and their many small lists cost much more than the
source data. Keep the whole index local so misses never acquire a DB connection.
Only Python values decoded from JSON enter the private buffer. No marshal bytes
are ever read from a file, cache, socket or database.
"""

from array import array
from collections.abc import Mapping
from functools import lru_cache
import marshal

from wakfu_server.paths import DATA_ROOT
from wakfu_server.native_source_singleflight import NativeSourceFlights


class ReferenceIndex(Mapping):
    """Integer reference lookup preserving row order, types and nested values."""

    def __init__(self, loader, path, collection, field):
        data, offsets = _pack_rows(loader(path)[collection], field)
        self._data = memoryview(data).toreadonly()
        self._offsets = {
            offsets[i]: (offsets[i + 1], offsets[i + 2])
            for i in range(0, len(offsets), 3)
        }
        self._row = lru_cache(maxsize=512)(self._decode)

    def _decode(self, reference):
        start, end = self._offsets[reference]
        return marshal.loads(self._data[start:end])

    def __getitem__(self, reference):
        return self._row(reference)

    def __contains__(self, reference):
        return reference in self._offsets

    def __iter__(self):
        return iter(self._offsets)

    def __len__(self):
        return len(self._offsets)


def _pack_rows(rows, field):
    # A contiguous builder keeps the cold row bytes out of the small-object
    # arenas occupied by the temporary JSON tree. Build the dict after release.
    data = bytearray()
    offsets = array("q")
    for row in rows:
        reference = row[field]
        if type(reference) is not int:
            raise ValueError("Expected integer native reference")
        start = len(data)
        data.extend(marshal.dumps(row))
        offsets.extend((reference, start, len(data)))
    return data, offsets


_encyclopedia_flights = NativeSourceFlights()


def monster_fields(loader):
    """Share the exact columns needed by territory, harvesting and loot readers."""
    return _encyclopedia_flights.run(loader, lambda: _monster_fields(loader))


@lru_cache(maxsize=1)
def _monster_fields(loader):
    source = loader(DATA_ROOT / "monster-encyclopedia.json")
    if not isinstance(source, dict):
        raise ValueError("Unsupported native monster catalog")
    result = {k: source[k] for k in ("schema_version", "territories") if k in source}
    if "monsters" in source:
        rows = source["monsters"]
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError("Native monster rows are malformed")
        result["monsters"] = [
            {k: row[k] for k in ("ref", "collect_actions", "combat_drops") if k in row}
            for row in rows
        ]
        del rows
    # Detach the projection from the arenas holding the full encyclopedia.
    packed = marshal.dumps(result)
    del source, result
    return marshal.loads(packed)
