"""Optional compact terrain projection over a validated published graph.

Keep immutable binary inputs only. All component identities, memoization and
the uncached fallback remain with combat_geometry.
"""

from collections import OrderedDict
from hashlib import sha256
from struct import Struct
from threading import Lock

from wakfu_server import spatial_native
from wakfu_server.native_source_singleflight import NativeSourceFlights
from wakfu_server.spatial_native import kernel_call


_LIMIT = 8 * 1024 * 1024
_HEADER = Struct(">4s32siII")
_CELL = Struct(">iih")
_COLUMN = Struct(">ii")
_RESULT = Struct(">BII")
_SELECTED = 0
_EXCLUDED = 3
_packed = OrderedDict()
_lock = Lock()
_flights = NativeSourceFlights()


def _valid(packed, digest, geometry):
    if type(packed) is not bytes or not _HEADER.size <= len(packed) <= _LIMIT:
        return False
    magic, source, map_id, vertices, edges = _HEADER.unpack_from(packed)
    return (
        magic == b"EC01"
        and source == digest
        and map_id == geometry.map_id
        and vertices == len(geometry.cells)
        and edges >= len(geometry.edges)
        and len(packed)
        == _HEADER.size + vertices * _CELL.size + 8 * (vertices + 1 + edges)
    )


def pack(geometry, digest, raw=None):
    buffers = (digest,) if raw is None else (digest, raw)
    packed = kernel_call(110, buffers=buffers, integers=(geometry.map_id,))
    return packed if _valid(packed, digest, geometry) else None


def _load(geometry, digest, sidecar, raw):
    if sidecar is not None:
        path, expected = sidecar
        try:
            with path.open("rb") as stream:
                packed = stream.read(_LIMIT + 1)
            if (
                _valid(packed, digest, geometry)
                and sha256(packed).hexdigest() == expected
            ):
                return packed
        except OSError:
            pass
    # Older artifacts can reuse the resident spatial graph. A miss must not
    # cause another database read, graph conversion or per-edge FFI calls.
    return pack(geometry, digest, raw)


def _projection(geometry, digest, sidecar, raw=None):
    key = (geometry.map_id, digest)
    with _lock:
        if key in _packed:
            _packed.move_to_end(key)
            return _packed[key]
    packed = _flights.run(key, lambda: _load(geometry, digest, sidecar, raw))
    if packed is not None:
        with _lock:
            _packed[key] = packed
            _packed.move_to_end(key)
            while len(_packed) > 4:
                _packed.popitem(last=False)
    return packed


def bind(geometry, digest, *, sidecar=None, raw=None):
    """Bind only at publication. New, cropped or toggled graphs start unbound."""
    if not spatial_native.KERNELS_ENABLED:
        return geometry
    object.__setattr__(geometry, "_encounter_source", (digest, sidecar))
    if raw is not None:
        _projection(geometry, digest, sidecar, raw)
    return geometry


def component(geometry, origin):
    if (
        not spatial_native.KERNELS_ENABLED
        or type(origin) is not tuple
        or len(origin) != 3
        or any(type(value) is not int for value in origin)
    ):
        return None
    if origin not in geometry.cells:
        raise ValueError("Player is outside native encounter terrain")
    digest, sidecar = geometry._encounter_source
    packed = _projection(geometry, digest, sidecar)
    if packed is None:
        return None
    result = kernel_call(
        111, buffers=(digest, packed), integers=(geometry.map_id, *origin)
    )
    if result == b"\x02":
        raise ValueError("Player occupies ambiguous native encounter surface")
    if type(result) is not bytes or len(result) < _RESULT.size:
        return None
    mode, count, columns = _RESULT.unpack_from(result)
    size = len(geometry.cells)
    if not 0 < count <= size or mode != (_EXCLUDED if count > size // 2 else _SELECTED):
        return None
    boundary = _RESULT.size + columns * _COLUMN.size
    emitted = min(count, size - count)
    if len(result) != boundary + emitted * _CELL.size:
        return None
    view = memoryview(result)
    ambiguous = frozenset(_COLUMN.iter_unpack(view[_RESULT.size : boundary]))
    points = _CELL.iter_unpack(view[boundary:])
    if mode == _EXCLUDED:
        selected = geometry.cells.difference(points) if emitted else geometry.cells
    else:
        selected = frozenset(points)
        if not selected.issubset(geometry.cells):
            return None
    if (
        len(ambiguous) != columns
        or len(selected) != count
        or origin not in selected
        or origin[:2] in ambiguous
    ):
        return None
    return selected, ambiguous
