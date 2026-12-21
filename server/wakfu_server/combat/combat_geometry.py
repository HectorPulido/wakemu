"""Immutable validated native geometry shared across encounter selections."""

from collections import OrderedDict, deque
from dataclasses import dataclass, field, replace
from functools import lru_cache
import json
from types import MappingProxyType
from threading import RLock

from wakfu_server import native_catalog as protocol_catalog
from wakfu_server.native_source_singleflight import NativeSourceFlights
from wakfu_server.paths import DATA_ROOT

_PUBLISHED_ROOT = DATA_ROOT
_PUBLISHED_READ = protocol_catalog.read_bytes


def coordinate(value):
    if isinstance(value, dict):
        value = value.get("position", (value.get("x"), value.get("y"), value.get("z")))
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("Invalid arena participant or topology coordinate")
    x, y, z = value
    if (
        type(x) is not int
        or type(y) is not int
        or type(z) is not int
        or not -(1 << 31) <= x < (1 << 31)
        or not -(1 << 31) <= y < (1 << 31)
        or not -(1 << 15) <= z < (1 << 15)
    ):
        raise ValueError("Arena coordinate is outside native bounds")
    return x, y, z


@dataclass(frozen=True, slots=True)
class PreparedGeometry:
    map_id: int
    cells: frozenset
    edges: frozenset
    outgoing: object
    incoming: object
    # In particular, dataclasses.replace must not propagate publication
    # authority to a derived graph with different vertices or edges.
    _encounter_source: object = field(
        default=None, init=False, repr=False, compare=False
    )


def prepare_geometry(data):
    """Snapshot mutable callers afresh; only explicit prepared values are reused."""
    if isinstance(data, PreparedGeometry):
        return data
    if not isinstance(data, dict) or type(data.get("map_id")) is not int:
        raise ValueError("Arena requires exported map metadata")
    cells = frozenset(coordinate(cell) for cell in data["cells"])
    # Reuse the validated cell triples in both directions and every edge.
    # Validate endpoints before lookup so bool and float aliases cannot match.
    canonical = {cell: cell for cell in cells}
    edges = set()
    outgoing, incoming = {}, {}
    for edge in data["edges"]:
        if not isinstance(edge, (list, tuple)) or len(edge) != 2:
            raise ValueError("Invalid native topology edge")
        start = canonical.get(coordinate(edge[0]))
        end = canonical.get(coordinate(edge[1]))
        if (
            start is None
            or end is None
            or abs(start[0] - end[0]) + abs(start[1] - end[1]) != 1
        ):
            raise ValueError("Native topology edge is missing or nonadjacent")
        pair = (start, end)
        if pair not in edges:
            edges.add(pair)
            outgoing.setdefault(start, []).append(end)
            incoming.setdefault(end, []).append(start)
    for cell, values in outgoing.items():
        outgoing[cell] = tuple(sorted(values))
    for cell, values in incoming.items():
        neighbors = tuple(sorted(values))
        forward = outgoing.get(cell)
        incoming[cell] = forward if neighbors == forward else neighbors
    return PreparedGeometry(
        data["map_id"],
        cells,
        frozenset(edges),
        MappingProxyType(outgoing),
        MappingProxyType(incoming),
    )


def with_toggled_edges(geometry, changes):
    """Apply a symmetric difference of canonical edges, sharing unchanged tuples."""
    if not changes:
        return geometry
    outgoing = geometry.outgoing.copy()
    incoming = geometry.incoming.copy()
    edges = geometry.edges.symmetric_difference(changes)
    for start, end in changes:
        for adjacency, cell, target in ((outgoing, start, end), (incoming, end, start)):
            if (start, end) in edges:
                adjacency[cell] = tuple(sorted((*adjacency.get(cell, ()), target)))
                continue
            remaining = tuple(point for point in adjacency[cell] if point != target)
            if remaining:
                adjacency[cell] = remaining
            else:
                del adjacency[cell]
    return PreparedGeometry(
        geometry.map_id,
        geometry.cells,
        edges,
        MappingProxyType(outgoing),
        MappingProxyType(incoming),
    )


def reachable(origin, cells, adjacency):
    """Traverse an induced native subgraph without rebuilding map adjacency."""
    reached = {origin}
    pending = deque([origin])
    while pending:
        current = pending.popleft()
        if current not in cells:
            continue
        for target in adjacency.get(current, ()):
            if target in cells and target not in reached:
                reached.add(target)
                pending.append(target)
    return reached


# Keys use identity, not map IDs: distinct exports may share a map ID. Each
# entry retains the immutable geometry, preventing identity reuse while cached.
_ENCOUNTER_COMPONENT_LIMIT = 32
_encounter_components = OrderedDict()
_encounter_components_lock = RLock()


def _compute_encounter_component(geometry, origin):
    if origin not in geometry.cells:
        raise ValueError("Player is outside native encounter terrain")
    selected = reachable(origin, geometry.cells, geometry.outgoing) & reachable(
        origin, geometry.cells, geometry.incoming
    )
    columns = set()
    ambiguous = set()
    for cell in selected:
        xy = cell[:2]
        if xy in columns:
            ambiguous.add(xy)
        else:
            columns.add(xy)
    if origin[:2] in ambiguous:
        raise ValueError("Player occupies ambiguous native encounter surface")
    if ambiguous:
        selected = {cell for cell in selected if cell[:2] not in ambiguous}
        selected = reachable(origin, selected, geometry.outgoing) & reachable(
            origin, selected, geometry.incoming
        )
    return frozenset(selected), frozenset(ambiguous)


def encounter_component(data, origin, *, memoize=True):
    """Return independent, mutable sets for callers that modify the component."""
    cells, ambiguous = frozen_encounter_component(data, origin, memoize=memoize)
    return set(cells), set(ambiguous)


def frozen_encounter_component(data, origin, *, memoize=True):
    """Reuse a mutually reachable component only after pruning stacked floors."""
    prepared = memoize and isinstance(data, PreparedGeometry)
    geometry = prepare_geometry(data)
    key = (id(geometry), origin)
    if prepared:
        with _encounter_components_lock:
            # Each surviving origin has the same original strong component,
            # ambiguous XYs and post-pruning strong component. A one-way
            # neighbor or a cell across a removed bridge cannot hit this entry.
            for old_key in reversed(_encounter_components):
                if old_key[0] != id(geometry):
                    continue
                owner, cells, ambiguous = _encounter_components[old_key]
                if owner is geometry and origin in cells:
                    _encounter_components.move_to_end(old_key)
                    return cells, ambiguous
    result = None
    if type(geometry) is PreparedGeometry and geometry._encounter_source is not None:
        from .combat_encounter_native import component

        result = component(geometry, origin)
    selected, ambiguous = (
        _compute_encounter_component(geometry, origin) if result is None else result
    )
    if prepared:
        with _encounter_components_lock:
            _encounter_components[key] = (geometry, selected, ambiguous)
            _encounter_components.move_to_end(key)
            while len(_encounter_components) > _ENCOUNTER_COMPONENT_LIMIT:
                _encounter_components.popitem(last=False)
    return selected, ambiguous


def edges_within(cells, adjacency):
    return {
        (start, end)
        for start in cells
        for end in adjacency.get(start, ())
        if end in cells
    }


_geometry_flights = NativeSourceFlights("catalog.geometry.singleflight_wait")


@lru_cache(maxsize=16)
def _published_geometry(revision, map_id):
    return _geometry_flights.run((revision, map_id), lambda: _load_geometry(map_id))


def _load_geometry(map_id):
    # The revision is pinned by native_catalog. Mutable dictionaries from
    # map_geometry callers are never keys or sources of this reusable cache.
    from wakfu_server.prepared_geometry import PreparedArtifact, published_artifact
    from wakfu_server.haven_world_terrain import TEMPLATE_MAP_ID, geometry

    if map_id == TEMPLATE_MAP_ID:
        if protocol_catalog.exists(DATA_ROOT / "combat-maps" / f"{map_id}.json"):
            raise ValueError("Internal Haven World geometry namespace collision")
        return prepare_geometry(geometry())
    artifact = published_artifact(map_id)
    if artifact is not None:
        if (
            type(artifact) is PreparedArtifact
            and type(artifact.geometry) is PreparedGeometry
        ):
            from .combat_encounter_native import bind

            return bind(
                replace(artifact.geometry),
                bytes.fromhex(artifact.scope[3]),
                sidecar=artifact.encounter,
            )
        return artifact.geometry
    path = DATA_ROOT / "combat-maps" / f"{map_id}.json"
    if not protocol_catalog.exists(path):
        raise ValueError("No installed-client geometry export for this map")
    # This loader already deduplicates vertices and caches the finished graph
    # by revision. Keep its temporary JSON lists out of the shared document LRU.
    raw = protocol_catalog.read_bytes(path)
    data = json.loads(raw)
    if data.get("map_id") != map_id:
        raise ValueError("Combat map export identity mismatch")
    prepared = prepare_geometry(data)
    if DATA_ROOT is _PUBLISHED_ROOT and protocol_catalog.read_bytes is _PUBLISHED_READ:
        from hashlib import sha256
        from .combat_encounter_native import bind

        del data
        return bind(prepared, sha256(raw).digest(), raw=raw)
    return prepared


def published_geometry(map_id):
    if type(map_id) is not int or map_id <= 0:
        raise ValueError("Invalid combat map identity")
    return _published_geometry(protocol_catalog.release(), map_id)
