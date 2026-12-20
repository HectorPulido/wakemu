"""Native incantation and key gates in the walkable part of a private dungeon."""

from dataclasses import dataclass
from functools import lru_cache
import struct

from wakfu_server import dungeon_object_states, native_interactive_components


@dataclass(frozen=True)
class Gate:
    dungeon_id: int
    version: int
    map_id: int
    object_id: int
    descriptor: int
    item: int
    position: tuple
    approach: tuple
    shared_source: int | None = None
    consume: bool = True
    action: int = 0

    @property
    def receipt_id(self):
        return self.shared_source or self.object_id


# Installed clx 419, not IsHero(). Ordinary incantations consume one item.
# Only include verified cuts between the actual landing and the encounter.
GATES = {}
for _gate in (
    Gate(72, 1, 1399, 34824, 1523, 31218, (-8, -86, 0), (-8, -85, 0)),
    Gate(121, 4, 1129, 33339, 1481, 29718, (-33, -56, -4), (-33, -55, -4)),
    Gate(57, 4, 545, 33395, 1492, 29672, (-1, -32, 0), (-1, -31, 0)),
    # Inferred shared charge. These neighboring cells span one cut and
    # have the same descriptor, script 3380, item and non-hero condition.
    Gate(117, 4, 1092, 33398, 1494, 29675, (-25, 0, 40), (-24, 0, 40)),
    Gate(117, 4, 1092, 33399, 1494, 29675, (-25, 1, 40), (-24, 1, 40), 33398),
    # The original 3318 effect tests possession and has no group cost.
    Gate(
        181,
        4,
        1332,
        33179,
        1465,
        29549,
        (-19, 7, -4),
        (-18, 7, -3),
        consume=False,
        action=1,
    ),
):
    GATES.setdefault(_gate.map_id, {})[_gate.object_id] = _gate


@lru_cache(maxsize=64)
def _installed(gate):
    from wakfu_server import world_static

    source = next(
        (r for r in world_static.objects(gate.map_id) if r["id"] == gate.object_id),
        None,
    )
    if (
        not source
        or source["type"] != "GenericActivableInteractiveElement"
        or tuple(source[k] for k in "xyz") != gate.position
        or world_static.dynamic_state(gate.map_id, gate.object_id)
        != bytes.fromhex("01020000000602000101010001010000000000")
    ):
        raise ValueError("Dungeon gate does not match its installed source")
    body = native_interactive_components.components(
        bytes.fromhex(source["payload_hex"])
    )[1]
    _, start, end = native_interactive_components.parameter_bounds(body)
    if body[start:end] != str(gate.descriptor).encode("ascii"):
        raise ValueError("Dungeon gate does not match its installed descriptor")
    return gate


def _matches(gate, configuration):
    route = configuration.get("route", {})
    return (
        configuration.get("version") == gate.version
        and route.get("key") == f"native_dungeon_{gate.dungeon_id}"
        and route.get("definition_id") == gate.dungeon_id
        and configuration["topology"].get("asset_map_id") == gate.map_id
    )


def _release(gate):
    # Class bBH consumes the field-2 auxiliary collision bits after state.
    # Clear both, along with the interaction and graphic on the opened cut.
    payload = dungeon_object_states.state_payload(
        state_id=0, visible=False, usable=False
    )
    return 12344, struct.pack(">qH", gate.object_id, len(payload)) + payload


def _depth(gate, cell):
    # Positive on the encounter side. All reviewed cuts are cardinal.
    return sum(
        (p - a) * (c - p) for p, a, c in zip(gate.position[:2], gate.approach, cell)
    )


def packets(db, character, configuration):
    """Restore a paid passage after the normal installed scene snapshot."""
    from wakfu_server import dungeon_gate_payment

    result = []
    decisions = {}
    position = tuple(character[k] for k in "xyz")
    for gate in GATES.get(character["map_id"], {}).values():
        if not character.get("instance_id") or not _matches(gate, configuration):
            continue
        _installed(gate)
        if gate.receipt_id not in decisions:
            # Older clients could already be beyond the gate when this
            # feature was installed. Permit retreat without creating a receipt.
            decisions[gate.receipt_id] = _depth(
                gate, position
            ) >= 0 or dungeon_gate_payment.opened(db, character["instance_id"], gate)
        if decisions[gate.receipt_id]:
            result.append(_release(gate))
    return tuple(result)


def validate_movement(db, character, configuration, request):
    """Apply the extra collision to the exact cut, including intermediate steps."""
    gates = GATES.get(character["map_id"])
    if not gates or not character.get("instance_id"):
        return
    from wakfu_server import dungeon_gate_payment

    start = tuple(character[k] for k in "xyz")
    previous = tuple(request["start_position"][k] for k in "xyz")
    for step in request["steps"]:
        point = tuple(previous[i] + step["d" + k] for i, k in enumerate("xyz"))
        for gate in gates.values():
            if gate.position not in (previous, point) or not _matches(
                gate, configuration
            ):
                continue
            if _depth(gate, start) >= 0 and _depth(gate, previous) > _depth(
                gate, point
            ):
                continue
            if not dungeon_gate_payment.opened(
                db, character["instance_id"], _installed(gate)
            ):
                raise ValueError("Use the required item at the dungeon gate first")
        previous = point


def handle(session, object_id):
    """Settle only a native player action on this private instance's gate."""
    state, runtime = session.state, session.runtime
    character = state.character
    gates = GATES.get(character["map_id"], {})
    gate = gates.get(object_id)
    if gate is None or not runtime.is_dungeon_run(character.get("instance_id", 0)):
        return False
    if (
        not state.loaded
        or state.environment_ticket is not None
        or session.environment_blocked()
        or session.environment_actor_is_hero()
        or tuple(character[k] for k in "xyz") != gate.approach
    ):
        raise ValueError(
            "Stand in front of the gate and use the required item as the leader"
        )
    if state.body != struct.pack(">qHH", object_id, gate.action, 0):
        if not gate.consume and state.body == struct.pack(">qHH", object_id, 0, 0):
            from wakfu_server.ecology_feedback import information

            runtime.send(
                state.connection,
                state.service,
                *information("Bring Rushu's Palace Key to open this gate."),
            )
            return True
        raise ValueError("Invalid dungeon gate action")
    from wakfu_server import dungeon_gate_payment

    # Validate every native leaf before charging, including the opposite
    # half of a shared passage. Inventory updates belong to the payer only.
    opened = tuple(
        _release(_installed(g))
        for g in gates.values()
        if g.receipt_id == gate.receipt_id
    )
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=character["id"],
        )
        saved, items = dungeon_gate_payment.settle(
            runtime.STORE, character, gate, generation=state.generation
        )
        state.character = saved
    for packet in opened:
        runtime.WORLD.emit_location(gate.map_id, saved["instance_id"], *packet)
    if items:
        runtime.send_batch(state.connection, state.service, items)
    return True
