"""Local crossing for the installed pit escape switch with an unavailable action script."""

from hashlib import sha256
import struct

from wakfu_server import mission_transport, world_static
from wakfu_server.achievements import storage
from wakfu_server.combat_geometry import published_geometry
from wakfu_server.paid_containers import _leased_owner
from wakfu_server.simple_item_actions import _idle

MAP = 1427
SOURCE = 35075
APPROACH = (295, 242, 0)
LANDING = (300, 255, 0)
SOURCE_SHA256 = "f9fa6a0c55cd74dd6c94259e7b3388e4a8cbf9bf455f2585629a8de2d6b128c8"
REQUEST = struct.pack(">qHH", SOURCE, 0, 0)


def requested(character, body):
    return (
        character is not None
        and (character["map_id"], character["instance_id"]) == (MAP, 0)
        and body == REQUEST
    )


def cross(store, account_id, generation, character):
    """Move across the actual floor boundary and leave the journal exit pending."""
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, character)
        actual = store.character(account_id, character["id"], db)
        if (
            not requested(actual, REQUEST)
            or tuple(actual[key] for key in "xyz") != APPROACH
            or tuple(character[key] for key in "xyz") != APPROACH
        ):
            raise ValueError("Stand at the escape mechanism at (295,242).")
        journal = storage.load_locked(db, actual["id"])
        if (
            5348 not in journal["running"]
            or not {11288, 11289} <= set(journal["objectives"])
            or 11290 in journal["objectives"]
        ):
            raise ValueError("Ask for help before using the escape mechanism.")
        _idle(db, actual["id"], store.now())
        installed = next(
            row for row in world_static.objects(MAP) if row["id"] == SOURCE
        )
        if (
            installed is None
            or installed["type"] != "GenericActivableInteractiveElement"
            or sha256(bytes.fromhex(installed["payload_hex"])).hexdigest()
            != SOURCE_SHA256
            or LANDING not in published_geometry(MAP).cells
        ):
            raise ValueError("The marked escape mechanism is unavailable.")
        route = dict(
            direction=-1,
            destination=dict(map_id=MAP, instance_id=0, **dict(zip("xyz", LANDING))),
        )
        saved, packets = mission_transport.public_transition_locked(
            db, store, account_id, generation, actual, route["destination"]
        )
        return route, saved, packets
