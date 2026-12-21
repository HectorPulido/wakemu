"""Original Sf integer raster and ordered Vz topology, with no per-ray Java.

The narrowly validated program is exported from the installed Sf.bfZ class.
Only its integer/local/field/control operations and m/bfX hooks are supported.
Static results are cached; live actor blockers are evaluated by the caller.
"""
from wakfu_server import native_catalog as protocol_catalog
from wakfu_server import spatial_native
from functools import lru_cache
import json
import hashlib
from wakfu_server.paths import DATA_ROOT
from .combat_parameters import _float32
from .combat_los_runtime_seal import (
    _SealedColumns,
    _publish_owned_columns,
    _publish_owned_program,
    _generation,
)
from wakfu_server.prepared_los import published_columns as _ORIGINAL_PREPARED_COLUMNS

_ORIGINAL_CATALOG_LOAD = protocol_catalog.load
_ORIGINAL_CATALOG_READ_BYTES = protocol_catalog.read_published_bytes


def _verified_source(name):
    """Decode a privately owned source once; never certify shared JSON aliases."""
    if protocol_catalog.load is not _ORIGINAL_CATALOG_LOAD:
        return None
    release = protocol_catalog.release()
    raw = protocol_catalog.read_published_bytes(name)
    if protocol_catalog.release() != release:
        raise ValueError("Native LOS publication release changed during read")
    return json.loads(raw), release, hashlib.sha256(raw).hexdigest()


def _sealed_inputs(map_id):
    from . import combat_input_observation as observation

    if (
        observation._active.get() is not None
        or observation._replaying.get() is not None
        or type(map_id) is not int
        or map_id <= 0
    ):
        return None, None, None
    columns, program = topology_columns(map_id), ray_program()
    token = _generation(map_id, protocol_catalog.release(), columns, program)
    return token, columns, program


def sealed_generation(map_id):
    """Opaque static-advisory proof, or None for custom/captured inputs.

    Hot admission checks identities and pinned release only. Complete topology
    and program validation belongs to their once-per-publication loaders.
    """
    return _sealed_inputs(map_id)[0]


def prewarm_topology(map_id):
    """Register the exact sealed inputs without casting a ray or reading actors."""
    if spatial_native.KERNELS_ENABLED:
        from .combat_los_kernel import prewarm

        token, columns, program = _sealed_inputs(map_id)
        if token is not None:
            prewarm(token, columns, program)


def _i32(value):
    return ((value + (1 << 31)) % (1 << 32)) - (1 << 31)


def _short(value):
    return ((value + 32768) % 65536) - 32768


@lru_cache(maxsize=1)
def ray_program():
    source = _verified_source("native-los-ray-program.json")
    data = (
        protocol_catalog.load(DATA_ROOT / "native-los-ray-program.json")
        if source is None
        else source[0]
    )
    if data.get("schema") != "native-Sf-bfZ-int-v1":
        raise ValueError("Unsupported native LOS raster program")
    program = tuple(tuple(row) for row in data["instructions"])
    if source is not None:
        _publish_owned_program(program, release=source[1], source_sha=source[2])
    return program


@lru_cache(maxsize=4)
def topology_columns(map_id):
    from wakfu_server.prepared_los import published_columns

    from . import combat_input_observation as observation

    if (
        protocol_catalog.load is _ORIGINAL_CATALOG_LOAD
        and protocol_catalog.read_published_bytes is _ORIGINAL_CATALOG_READ_BYTES
        and published_columns is _ORIGINAL_PREPARED_COLUMNS
        and observation._active.get() is None
        and observation._replaying.get() is None
    ):
        from wakfu_server.prepared_los_compiled import (
            published_columns as compiled_columns,
        )

        derivative = compiled_columns(map_id)
        if derivative is not None:
            columns, release, digest = derivative
            projection = _publish_owned_columns(
                columns, map_id=map_id, release=release, source_sha=digest
            )
            if projection is not None:
                return projection
    prepared = published_columns(map_id)
    if prepared is not None:
        # The trusted artifact loader owns its unmarshalled dictionary. Copy
        # its mapping once so no foreign backing-store alias can be exposed.
        if published_columns is _ORIGINAL_PREPARED_COLUMNS:
            from wakfu_server.prepared_los import _inventory

            release = protocol_catalog.release()
            digest = _inventory(release).get(f"native-los-topology/{map_id}.json")
            projection = _publish_owned_columns(
                dict(prepared), map_id=map_id, release=release, source_sha=digest
            )
            if projection is not None:
                return projection
        return prepared
    path = DATA_ROOT / "native-los-topology" / f"{map_id}.json"
    if not protocol_catalog.exists(path):
        raise ValueError("Missing native LOS topology columns for this map")
    source = _verified_source(f"native-los-topology/{map_id}.json")
    data = protocol_catalog.load(path) if source is None else source[0]
    columns = prepare_columns(data, map_id)
    if source is not None:
        projection = _publish_owned_columns(
            columns, map_id=map_id, release=source[1], source_sha=source[2]
        )
        if projection is not None:
            return projection
    return columns


def prepare_columns(data, map_id):
    """Preserve original column overwrite, surface order and value sharing."""
    if data.get("map_id") != map_id or data.get("schema") != "native-Sf-Vz-columns-v1":
        raise ValueError("Native LOS topology identity mismatch")
    shared = {}
    columns = {}
    for x, y, values in data["columns"]:
        surfaces = tuple(map(tuple, values))
        columns[x, y] = shared.setdefault(surfaces, surfaces)
    return columns


def _coordinate(cell):
    if (
        not isinstance(cell, tuple)
        or len(cell) != 3
        or any(type(value) is not int for value in cell)
        or any(not -(1 << 31) <= value < (1 << 31) for value in cell[:2])
        or not -32768 <= cell[2] < 32768
    ):
        raise ValueError("Invalid native LOS coordinate")


@lru_cache(maxsize=8192)
def static_ray(map_id, source, target):
    """Sf.bfZ/bfX/m against complete original static Vz columns."""
    _coordinate(source)
    _coordinate(target)
    columns = topology_columns(map_id)
    program = ray_program()
    if spatial_native.KERNELS_ENABLED and type(columns) is _SealedColumns:
        from . import combat_input_observation as observation
        from .combat_los_kernel import query

        if (
            observation._active.get() is None
            and observation._replaying.get() is None
            and type(map_id) is int
            and map_id > 0
            and type(source) is tuple
            and type(target) is tuple
        ):
            token = _generation(map_id, protocol_catalog.release(), columns, program)
            if token is not None:
                result = query(token, columns, program, source, target)
                if result is not None:
                    return result
    return _python_ray(columns, program, source, target)


def _python_ray(columns, program, source, target):
    fields = dict(zip(("bnO", "bnP", "bnQ", "bnR", "bnS", "bnT"), source + target))
    probes = set()

    def check():
        x, y = fields["bnU"], fields["bnV"]
        surfaces = columns.get((x, y))
        if not surfaces:
            return False
        # Sf.bfX bypasses VE.h only on source/target XY, not all ray cells.
        if (x, y) not in (source[:2], target[:2]):
            probes.add((x, y))
        low, high = fields["bnW"], fields["bnX"]
        for index, (altitude, height, transparent) in enumerate(surfaces):
            if altitude <= low:
                continue
            if altitude - height >= high:
                return index > 0
            if high > altitude - height and low < altitude and not transparent:
                return False
        return True

    def step(x, y, z):
        if fields["bnU"] == (1 << 31) - 1:
            fields.update(bnU=x, bnV=y, bnW=z, bnX=z)
            return True
        if (x, y) == (fields["bnU"], fields["bnV"]):
            fields["bnW"] = min(z, fields["bnW"])
            fields["bnX"] = max(z, fields["bnX"])
            return True
        if not check():
            return False
        fields.update(bnU=x, bnV=y, bnW=z, bnX=z)
        return True

    local = [0] * 21
    local[0] = fields
    stack = []
    cursor = 0
    binary = {
        "iadd": lambda a, b: _i32(a + b),
        "isub": lambda a, b: _i32(a - b),
        "imul": lambda a, b: _i32(a * b),
        "ishl": lambda a, b: _i32(a << (b & 31)),
        "iushr": lambda a, b: (a & 0xFFFFFFFF) >> (b & 31),
    }
    comparisons = {
        "eq": lambda a, b: a == b,
        "ne": lambda a, b: a != b,
        "lt": lambda a, b: a < b,
        "le": lambda a, b: a <= b,
        "gt": lambda a, b: a > b,
        "ge": lambda a, b: a >= b,
    }
    for _ in range(2000000):
        instruction = program[cursor]
        op = instruction[0]
        cursor += 1
        if op == "constant":
            stack.append(instruction[1])
        elif op in ("aload", "iload"):
            stack.append(local[instruction[1]])
        elif op == "istore":
            local[instruction[1]] = stack.pop()
        elif op == "getfield":
            stack.append(stack.pop()[instruction[1]])
        elif op == "putfield":
            value = stack.pop()
            stack.pop()[instruction[1]] = value
        elif op in binary:
            b = stack.pop()
            a = stack.pop()
            stack.append(binary[op](a, b))
        elif op == "ineg":
            stack.append(_i32(-stack.pop()))
        elif op == "i2s":
            stack.append(_short(stack.pop()))
        elif op == "iinc":
            local[instruction[1]] = _i32(local[instruction[1]] + instruction[2])
        elif op == "goto":
            cursor = instruction[1]
        elif op.startswith("if_icmp"):
            b = stack.pop()
            a = stack.pop()
            if comparisons[op[7:]](a, b):
                cursor = instruction[1]
        elif op.startswith("if"):
            if comparisons[op[2:]](stack.pop(), 0):
                cursor = instruction[1]
        elif op == "invokevirtual":
            if instruction[1] == "m":
                z, y, x = stack.pop(), stack.pop(), stack.pop()
                stack.pop()
                stack.append(int(step(x, y, z)))
            elif instruction[1] == "bfX":
                stack.pop()
                stack.append(int(check()))
            else:
                raise ValueError("Unaudited native LOS method")
        elif op == "ireturn":
            return bool(stack.pop()), frozenset(probes)
        else:
            raise ValueError("Unaudited native LOS arithmetic opcode")
    raise ValueError("Native LOS ray exceeds bounded runtime work")


def forward_points(map_id, generation, origin, height, targets, terrain, blocked):
    """Use the same fcr endpoint elevations for a sealed point-actor view."""
    if (
        not spatial_native.KERNELS_ENABLED
        or not 1 <= len(targets) <= 64
        or type(height) is not int
        or not -128 <= height < 128
    ):
        return None
    token, columns, program = _sealed_inputs(map_id)
    if token is None or token is not generation:
        return None
    from .combat_los_kernel import forward

    offset = _short(int(_float32(_float32(height) * _float32(0.8))))
    if offset < 0:
        return None
    source = (*origin[:2], _short(origin[2] + offset))
    endpoints = []
    for (x, y, z), target_height in targets.items():
        if type(target_height) is not int or not -128 <= target_height < 128:
            return None
        offset = max(6, int(_float32(_float32(target_height) * _float32(0.8))))
        endpoints.append((x, y, z, _short(z + offset)))
    result = forward(token, columns, program, source, endpoints, terrain, blocked)
    if result is not None:
        return dict(zip(targets, map(bool, result)))
    return None


def cast_rays(map_id, source, target, *, source_height, target_height):
    """fcr.a: first raised-source/base-target ray, then raised-target ray.

    Heights are actual signed-byte amP.bcK, not invented actor defaults.
    """
    if any(
        type(v) is not int or not -128 <= v < 128
        for v in (source_height, target_height)
    ):
        raise ValueError("Missing authoritative native actor LOS height")
    offset = _short(int(_float32(_float32(source_height) * _float32(0.8))))
    if offset < 0:
        return ((True, frozenset()),)
    raised = tuple(source[:2]) + (_short(source[2] + offset),)
    target_offset = max(6, int(_float32(_float32(target_height) * _float32(0.8))))
    higher = tuple(target[:2]) + (_short(target[2] + target_offset),)
    return (
        static_ray(map_id, raised, tuple(target)),
        static_ray(map_id, raised, higher),
    )
