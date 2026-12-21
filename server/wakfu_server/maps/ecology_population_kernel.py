"""Batch counts of admitted ecology entities without transferring World policy."""

from collections import Counter
import struct

from wakfu_server import spatial_native


_AGGREGATE = 140
_KINDS = ("plant", "monster")
_MINIMUM_ROWS = 512
MAX_ROWS = 4096
_RESULT = struct.Struct("<II")


def _counts(regions, region):
    counts = regions.get(region)
    if counts is None:
        counts = regions[region] = {"plant": Counter(), "monster": Counter()}
    return counts


def _native_counts(rows):
    """Return ordered (first input index, count) pairs or request local counting."""
    size = len(rows) // 3
    if not _MINIMUM_ROWS <= size <= MAX_ROWS or not spatial_native.KERNELS_ENABLED:
        return None
    # Region and kind are already certified by the caller. Keep non-integer
    # catalog family keys in Python without coercing them through __index__.
    if any(type(family) is not int for family in rows[2::3]):
        return None
    try:
        payload = struct.pack(f"<{len(rows)}q", *rows)
    except (struct.error, OverflowError):
        return None
    data = spatial_native.kernel_call(_AGGREGATE, buffers=(payload,))
    if not data or len(data) > size * _RESULT.size or len(data) % _RESULT.size:
        return None
    result = []
    seen = set()
    total, previous = 0, -1
    for index, count in _RESULT.iter_unpack(data):
        if (
            not previous < index < size
            or index > total
            or not 0 < count <= size - index
        ):
            return None
        offset = 3 * index
        key = (rows[offset], rows[offset + 1], rows[offset + 2])
        if key in seen:
            return None
        seen.add(key)
        result.append((key, count))
        total += count
        previous = index
    return result if total == size else None


def accumulate(regions, rows):
    """Apply a complete batch once. Incomplete replies never mutate counters."""
    if not rows:
        return
    counts = _native_counts(rows)
    if counts is None:
        fields = iter(rows)
        for region, kind, family in zip(fields, fields, fields):
            _counts(regions, region)[_KINDS[kind]][family] += 1
    else:
        for (region, kind, family), count in counts:
            _counts(regions, region)[_KINDS[kind]][family] += count
