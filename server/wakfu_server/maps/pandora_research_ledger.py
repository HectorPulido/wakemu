"""Owner-only research ledger for the public Temple of Scriptures."""

from functools import lru_cache
import struct

from wakfu_server import seasonal_native_gateway
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.environment_interactions import _guard
from wakfu_server.haven_bag_furniture_world import _record
from wakfu_server.paid_containers import _leased_owner

MAP_ID = 839
OBJECT_ID = 195403968
VISUAL_ID = 195403969
APPROACH = (-8, 5, 0)
POSITION = (-9, 5, 0)
_REQUEST = struct.pack(">qHH", OBJECT_ID, 0, 0)


def public_temple(character):
    return character.get("map_id") == MAP_ID and character.get("instance_id") == 0


def _eligible(journal):
    return (
        journal is not None
        and 1954 in journal["running"]
        and 3967 in journal["objectives"]
        and 3968 not in journal["objectives"]
    )


def recognizes(body):
    return len(body) >= 8 and struct.unpack_from(">q", body)[0] in (
        OBJECT_ID,
        VISUAL_ID,
    )


@lru_cache(maxsize=1)
def _read_activation():
    """Use the repository's bBH projection with a separate local scene UID."""
    from wakfu_server import world_static

    native = next(row for row in world_static.objects(MAP_ID) if row["id"] == 22339)
    parts = seasonal_native_gateway._parts(bytes.fromhex(native["payload_hex"]))
    base = parts[1]
    expected = struct.pack(">BHiih", 1, MAP_ID, -10, 6, 0)
    if not base.startswith(expected):
        raise ValueError("Unexpected Temple generic activation layout")
    parts[1] = struct.pack(">BHiih", 1, MAP_ID, *POSITION) + base[len(expected) :]
    row = dict(
        native,
        id=OBJECT_ID,
        payload_hex=seasonal_native_gateway._encode_parts(parts).hex(),
        **dict(zip("xyz", POSITION)),
    )
    _, payload = seasonal_native_gateway.projected_attachment(
        row,
        dict(
            source=dict(row, native_type=row["type"], native_parameters="388"),
            activation_parameters=b"{1;desc.mru.read}",
        ),
    )
    return payload[2:]  # The first native cwG field is its record count.


def scene_packets(db, character):
    """Project furniture and its Read action only for the eligible owner."""
    if not public_temple(character):
        return ()
    row = db.execute(
        "SELECT state FROM character_achievement_progress WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    if row is None or not _eligible(row["state"]):
        return ()
    visual = dict(
        item_ref=28960,
        template_id=33110,
        item_uid=VISUAL_ID,
        direction=0,
        virtual=True,
        **dict(zip("xyz", POSITION)),
    )
    return (
        (
            13664,
            struct.pack(">h", 2)
            + _record(character["id"], visual, ranch=True)
            + _read_activation(),
        ),
    )


def remove_packets():
    return ((13082, struct.pack(">hqq", 2, OBJECT_ID, VISUAL_ID)),)


def read(store, account_id, generation, character, body, *, loaded, blocked):
    """Settle the existing journal event only from a leased, nearby Read."""
    if body != _REQUEST or not loaded or blocked or not public_temple(character):
        raise ValueError("The research ledger is unavailable.")
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, character)
        _guard(db, character["id"])
        current = store.character(account_id, character["id"], db)
        if (
            not public_temple(current)
            or tuple(current[key] for key in "xyz") != APPROACH
        ):
            raise ValueError("Stand beside the research ledger to read it.")
        if not _eligible(storage.load_locked(db, current["id"])):
            raise ValueError("The research ledger is unavailable.")
        packets = mission_toolkit.settle(
            db,
            store,
            current,
            f"pandora-research-ledger:{current['id']}",
            "generic_action_completed",
            OBJECT_ID,
        )
        if 3968 not in storage.load_locked(db, current["id"])["objectives"]:
            raise ValueError("The research ledger is temporarily unavailable.")
        return packets
