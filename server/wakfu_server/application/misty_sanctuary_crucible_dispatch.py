"""Authenticate native Misty Isle collector browsing and contributions."""

from dataclasses import dataclass
import struct

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import misty_sanctuary_crucibles as crucibles
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy


INTERACT = 12870
DEPOSIT = 13856
START_BROWSING = 12
STOP_BROWSING = 13


@dataclass(frozen=True)
class Browse:
    owner: tuple
    position: tuple
    object_id: int
    opening_id: int
    opened: bool


def _owner(state):
    return state.account_id, state.generation, state.character["id"]


def _position(character):
    return tuple(character[field] for field in ("x", "y", "z"))


def _public_sanctuary(character):
    return character is not None and (
        character["map_id"],
        character["instance_id"],
    ) == (crucibles.MAP_ID, 0)


def _respond(app, message):
    state = app.state
    app.runtime.send(state.connection, state.service, *information(message))


def selection(state):
    """Resolve only the installed collectors and established native actions."""
    if (
        state.opcode != INTERACT
        or len(state.body) != 12
        or not _public_sanctuary(state.character)
    ):
        return None
    identity, action, parameter = struct.unpack(">qHH", state.body)
    crucible = crucibles.CRUCIBLES.get(identity)
    if crucible and action in (START_BROWSING, STOP_BROWSING):
        return crucible, action, parameter
    return None


def handle(app):
    state, runtime = app.state, app.runtime
    if not state.loaded or state.character is None:
        return False
    browse = getattr(state, "misty_crucible_browse", None)
    if browse is not None and (
        browse.owner != _owner(state)
        or not _public_sanctuary(state.character)
        or _position(state.character) != browse.position
        or state.opcode in (12921, 13331, 13488, 22870, 23664)
    ):
        state.misty_crucible_browse = browse = None
    selected = selection(state)
    depositing = state.opcode == DEPOSIT
    if selected is None and (not depositing or not _public_sanctuary(state.character)):
        return False

    try:
        if depositing:
            if browse is None:
                raise ValueError("Open the crucible before contributing")
            if browse.opened:
                raise ValueError("Reopen the crucible when the sanctuary closes")
            crucible = crucibles.CRUCIBLES[browse.object_id]
        else:
            crucible, action, parameter = selected
            if parameter:
                raise ValueError("Invalid crucible interaction")
            if action == STOP_BROWSING:
                if browse is not None and browse.object_id == crucible.object_id:
                    state.misty_crucible_browse = None
                return True
            state.misty_crucible_browse = None

        if (
            _position(state.character) not in crucible.approaches
            or state.environment_ticket is not None
            or app.environment_blocked()
        ):
            raise ValueError("Stand beside the crucible to contribute")

        from wakfu_server import misty_sanctuary_controller

        with runtime.POSITIONS.account_barrier(state.account_id):
            account, generation, character_id = _owner(state)
            runtime.flush_positions(
                account_id=account, generation=generation, character_id=character_id
            )
            store = runtime.STORE
            with store.connection() as db:
                if not misty_sanctuary_controller.enabled(db):
                    raise ValueError("The sanctuary crucible is unavailable")
                db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
                store.lock_character(
                    db, account, generation, character_id, selected=True
                )
                current = store.character(account, character_id, db)
                if (
                    not _public_sanctuary(current)
                    or _position(current) not in crucible.approaches
                    or _position(current) != _position(state.character)
                ):
                    raise ValueError("Your crucible position changed")
                if depositing:
                    opening_id, opened_at, contents, packets = crucibles.deposit(
                        db,
                        crucible,
                        character_id,
                        state.body,
                        clock=store.now,
                        expected_opening_id=browse.opening_id,
                    )
                    current = store.character(account, character_id, db)
                else:
                    opening_id, opened_at, contents = crucibles.state(
                        db, crucible, now=store.now()
                    )
                    packets = []

            state.misty_crucible_browse = Browse(
                _owner(state),
                _position(current),
                crucible.object_id,
                opening_id,
                opened_at is not None,
            )
            if depositing:
                state.character = current
                runtime.POSITIONS.merge(account, generation, current)
            packets.append(crucibles.contents_packet(crucible, contents))
            if opened_at is not None:
                packets.append(
                    information(
                        "The sanctuary is open. Cross the barrier and enter "
                        "!sanctuary to find the first tuning station."
                    )
                )
            runtime.send_batch(state.connection, state.service, packets)
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        _respond(app, "The crucible is temporarily unavailable")
    except ValueError as error:
        _respond(app, str(error))
    return True
