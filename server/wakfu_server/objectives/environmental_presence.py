"""Gameplay requires live occupancy. Only terminal cleanup can run on vacancy.

Use World's existing occupancy episodes, not persisted character coordinates,
session expiry, database scans or a second simulation/presence registry.
"""

_world = None


def configure(world):
    if not callable(getattr(world, "scope_presence", None)):
        raise ValueError("Environmental execution requires live World presence")
    global _world
    _world = world


def capture(map_id, instance_id, *, world=None):
    authority = _world if world is None else world
    if authority is None:
        return None
    generation = authority.scope_presence(map_id, instance_id)
    return None if generation is None else (authority, generation)


def current(token, map_id, instance_id):
    return (
        token is not None and token[0].scope_presence(map_id, instance_id) == token[1]
    )


def capture_cleanup(map_id, instance_id, *, vacancy):
    """Vacancy is held across commit by World's scope barrier, never by a timer."""
    if vacancy is None:
        return capture(map_id, instance_id)
    if vacancy["map_id"] != map_id or vacancy["world_instance_id"] != instance_id:
        raise ValueError("Environmental cleanup crossed the reserved scope")
    if _world is None or _world.scope_presence(map_id, instance_id) is not None:
        return None
    return (_world, None)


def try_positions(token, map_id, instance_id):
    """Read native scoped XYZ without waiting behind an admitted SQL commit."""
    if token is None:
        return None
    return token[0].try_scope_positions(map_id, instance_id, token[1])
