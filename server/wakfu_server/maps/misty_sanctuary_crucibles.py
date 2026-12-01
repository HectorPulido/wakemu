"""Shared, persistent contribution windows for the five Misty Isle crucibles."""

from dataclasses import dataclass
from datetime import timedelta
import struct

from psycopg.types.json import Jsonb

from wakfu_server import dungeon_entry_payment


MAP_ID = 1409
OPEN_DURATION = timedelta(hours=1)
CONTENTS_OPCODE = 13854


@dataclass(frozen=True)
class Crucible:
    object_id: int
    template_id: int
    position: tuple
    requirements: tuple
    approaches: frozenset


# Original map 1409 Collector objects and installed aKG/aKI contribution rows.
CRUCIBLES = {
    row.object_id: row
    for row in (
        Crucible(
            35125,
            388,
            (199, -161, 0),
            (
                (31827, 100),
                (31809, 100),
                (31760, 50),
                (31765, 100),
                (31808, 100),
                (31764, 5),
            ),
            frozenset(((199, -160, 0), (200, -161, 0))),
        ),
        Crucible(
            35126,
            389,
            (13, 5, 53),
            (
                (31819, 100),
                (31824, 100),
                (31766, 50),
                (31771, 100),
                (31808, 100),
                (31770, 5),
            ),
            frozenset(((13, 6, 53), (14, 5, 53))),
        ),
        Crucible(
            35127,
            390,
            (559, 544, 0),
            (
                (31830, 100),
                (31811, 100),
                (31772, 50),
                (31777, 100),
                (31808, 100),
                (31776, 5),
            ),
            frozenset(((559, 545, 0), (560, 544, 0))),
        ),
        Crucible(
            35128,
            391,
            (290, 310, 0),
            (
                (31833, 100),
                (31814, 100),
                (31784, 50),
                (31789, 100),
                (31808, 100),
                (31788, 5),
            ),
            frozenset(((290, 311, 0), (291, 310, 0))),
        ),
        Crucible(
            35129,
            392,
            (548, 65, 12),
            (
                (31821, 100),
                (31817, 100),
                (31778, 50),
                (31783, 100),
                (31808, 100),
                (31782, 5),
            ),
            frozenset(((548, 66, 12), (549, 65, 12))),
        ),
    )
}


def read_deposit(crucible, body):
    """Decode crq 13856 after the session resolves its currently browsed object."""
    if not 16 <= len(body) <= 8 + 8 * len(crucible.requirements) or len(body) % 8:
        raise ValueError("Invalid crucible contribution")
    if struct.unpack_from(">q", body)[0] != 0:
        raise ValueError("This crucible does not accept kamas")
    requirements = dict(crucible.requirements)
    contribution = {}
    for reference, quantity in struct.iter_unpack(">ii", body[8:]):
        if reference in contribution or not 1 <= quantity <= requirements.get(
            reference, 0
        ):
            raise ValueError("Invalid crucible material or quantity")
        contribution[reference] = quantity
    return contribution


def contents_packet(crucible, contributions):
    """Encode ctY 13854 and the locked collector's bnb contents."""
    rows = sorted(contributions.items())
    return CONTENTS_OPCODE, struct.pack(
        ">qqh", crucible.object_id, 0, len(rows)
    ) + b"".join(
        struct.pack(">ii", reference, quantity) for reference, quantity in rows
    )


def _current(crucible, row, now):
    if row is None:
        raise ValueError("Crucible state is unavailable")
    opened_at = row["opened_at"]
    if opened_at is not None and now >= opened_at + OPEN_DURATION:
        return None, {}
    contributions = {
        reference: row["contributions"].get(str(reference), 0)
        for reference, _ in crucible.requirements
    }
    return opened_at, {
        reference: quantity for reference, quantity in contributions.items() if quantity
    }


def state(db, crucible, *, now):
    """Return the shared opening and contributed counts at the caller's time."""
    row = db.execute(
        "SELECT * FROM misty_sanctuary_crucibles WHERE object_id=%s",
        (crucible.object_id,),
    ).fetchone()
    opened_at, contributions = _current(crucible, row, now)
    return row["opening_id"], opened_at, contributions


def deposit(db, crucible, character_id, body, *, clock, expected_opening_id):
    """Settle an authenticated browse deposit inside the caller's transaction.

    The session must hold the account barrier and current owner's character lock
    and verify approach and browse scope before calling. The crucible lock keeps
    competing contributions and the first opening atomic with item consumption.
    """
    requested = read_deposit(crucible, body)
    row = db.execute(
        "SELECT * FROM misty_sanctuary_crucibles WHERE object_id=%s FOR UPDATE",
        (crucible.object_id,),
    ).fetchone()
    now = clock()
    opened_at, contributions = _current(crucible, row, now)
    if row["opening_id"] != expected_opening_id:
        raise ValueError("Reopen the crucible to see its current contents")
    if opened_at is not None:
        raise ValueError("The sanctuary is already open")
    for reference, goal in crucible.requirements:
        if requested.get(reference, 0) > goal - contributions.get(reference, 0):
            raise ValueError("The requested materials exceed what the crucible needs")
    inventory_packets = []
    for reference, quantity in sorted(requested.items()):
        debits = dungeon_entry_payment.consume(db, (character_id,), reference, quantity)
        inventory_packets.extend(
            (12470, struct.pack(">qh", debit["uid"], -debit["consumed"]))
            for debit in debits
        )
        contributions[reference] = contributions.get(reference, 0) + quantity
    opening_id = row["opening_id"]
    if all(
        contributions.get(reference, 0) == goal
        for reference, goal in crucible.requirements
    ):
        opening_id += 1
        opened_at = now
    db.execute(
        "UPDATE misty_sanctuary_crucibles SET contributions=%s, opening_id=%s, "
        "opened_at=%s WHERE object_id=%s",
        (
            Jsonb(
                {
                    str(reference): quantity
                    for reference, quantity in contributions.items()
                }
            ),
            opening_id,
            opened_at,
            crucible.object_id,
        ),
    )
    return opening_id, opened_at, contributions, inventory_packets
