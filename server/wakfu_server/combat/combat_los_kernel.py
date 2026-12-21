"""Immutable topology registration and directed ray queries over the World ABI."""

from collections import OrderedDict
import json
from struct import Struct
from threading import Lock

from wakfu_server import spatial_native
from wakfu_server.native_source_singleflight import NativeSourceFlights

_REGISTER = 100
_QUERY = 101
_FORWARD = 102
_POINT = Struct("<iiI")
_SURFACE = Struct("<ii?")
_COUNT = Struct("<I")
_HANDLE = Struct("<q")
_PROBE = Struct("<ii")
_ENDPOINT = Struct("<iiii")
_handles = OrderedDict()
_lock = Lock()
_flights = NativeSourceFlights()


def _register(columns, program):
    if len(columns) > 1_000_000:
        return None
    points = bytearray()
    stacks = bytearray()
    indices = {}
    point = _POINT.pack
    for (x, y), surfaces in columns.items():
        # The sealed publication owns these tuples and shares common stacks.
        index = indices.get(id(surfaces))
        if index is None:
            index = indices[id(surfaces)] = len(indices)
            if len(stacks) + 4 + len(surfaces) * 9 > 16 * 1024 * 1024:
                return None
            stacks.extend(_COUNT.pack(len(surfaces)))
            for row in surfaces:
                stacks.extend(_SURFACE.pack(*row))
        points.extend(point(x, y, index))
    result = spatial_native.kernel_call(
        _REGISTER,
        buffers=(json.dumps(program).encode(), bytes(points), bytes(stacks)),
    )
    if result is None or len(result) != _HANDLE.size:
        return None
    handle = _HANDLE.unpack(result)[0]
    return handle if handle > 0 else None


def _lookup(token, columns, program):
    # Retain only generation tokens. A retired topology must remain collectible.
    with _lock:
        if token in _handles:
            _handles.move_to_end(token)
            return _handles[token]
    return _flights.run(token, lambda: _publish(token, columns, program))


def prewarm(token, columns, program):
    """Share registration with live queries without retaining a speculative miss."""
    _flights.run(token, lambda: _publish(token, columns, program, optional=True))


def _publish(token, columns, program, *, optional=False):
    with _lock:
        if token in _handles:
            return _handles[token]
    handle = _register(columns, program)
    if optional and handle is None:
        return None
    with _lock:
        _handles[token] = handle
        if len(_handles) > 4:
            _handles.popitem(last=False)
        return handle


def query(token, columns, program, source, target):
    """Return None on unsupported inputs, eviction, or any rejected projection."""
    handle = _lookup(token, columns, program)
    if handle is None:
        return None
    result = spatial_native.kernel_call(_QUERY, integers=(handle, *source, *target))
    if result == b"":
        with _lock:
            if _handles.get(token) == handle:
                del _handles[token]
        return None
    if not result or result[0] > 1 or (len(result) - 1) % _PROBE.size:
        return None
    return bool(result[0]), frozenset(_PROBE.iter_unpack(result[1:]))


def forward(token, columns, program, source, targets, terrain, blocked):
    """Read paired static rays with the current point blockers in one call."""
    handle = _lookup(token, columns, program)
    if handle is None:
        return None
    result = spatial_native.kernel_call(
        _FORWARD,
        integers=(handle, *source),
        buffers=(
            b"".join(_ENDPOINT.pack(*row) for row in targets),
            terrain,
            b"".join(_PROBE.pack(*xy) for xy in blocked),
        ),
    )
    if result == b"":
        with _lock:
            if _handles.get(token) == handle:
                del _handles[token]
        return None
    if not result or len(result) != len(targets) or max(result) > 1:
        return None
    return result
