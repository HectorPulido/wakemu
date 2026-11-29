from contextlib import nullcontext
from pathlib import Path
import json
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import (
    dungeon_doors,
    dungeon_object_states,
    dungeon_side_detours,
    generic_transports,
)

CONFIG = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "wakfu_server/maps/owned_story_profiles/native-dungeon-48-wand-detour-v6.configuration.json"
    ).read_text()
)
TOPOLOGY = CONFIG["topology"]


def request(source, destination, *, flag=0, mode=2):
    return struct.pack(">qiBi", source, destination, flag, mode)


def player(identity, account, position):
    return dict(
        id=identity,
        account_id=account,
        map_id=325,
        instance_id=17,
        generation=f"session-{identity}",
        selected_character_id=identity,
        membership_generation=f"session-{identity}",
        expires_at=400,
        **dict(zip(("x", "y", "z"), position)),
    )


class NativeDetourTest(unittest.TestCase):
    def test_both_sources_are_reachable_only_after_room_two_and_before_completion(self):
        originals = [s for s in generic_transports._CATALOG if s["map_id"] == 325]

        def visible(frontier, complete):
            packets = dungeon_object_states.packets(
                TOPOLOGY,
                originals,
                map_id=325,
                instance_id=17,
                unlocked_room=frontier,
                completed=complete,
            )
            return {
                struct.unpack_from(">q", raw)[0]
                for _, raw in packets
                if raw[19:21] == b"\x01\x01"
            }

        self.assertEqual(visible(1, False), set())
        self.assertEqual(visible(2, False), {27552, 16126})
        self.assertEqual(visible(2, True), set())

    def test_original_roundtrip_rejects_wrong_room_source_mode_and_position(self):
        actor = player(5, 1, (203, 93, 0))
        progress = dict(status="active", current_room=2)
        forward = request(27552, 899)

        def resolve(body=forward, owner=actor, phase=progress, allow=True):
            row = dungeon_side_detours.resolve(
                TOPOLOGY,
                owner,
                body,
                phase,
                source_allowed=lambda _actor, _source: allow,
            )
            return tuple(row[axis] for axis in ("x", "y", "z"))

        self.assertEqual(resolve(), (144, -54, 0))
        self.assertEqual(
            resolve(request(16126, 900), player(5, 1, (144, -53, 0))),
            (203, 93, 0),
        )
        invalid = [
            dict(body=forward[:-1]),
            dict(body=request(27552, 900)),
            dict(body=request(27552, 899, flag=1)),
            dict(body=request(27552, 899, mode=1)),
            dict(body=request(16126, 900)),
            dict(body=request(14294, 703)),
            dict(phase=dict(status="active", current_room=1)),
            dict(phase=dict(status="completed", current_room=2)),
            dict(owner=dict(actor, map_id=323)),
            dict(owner=dict(actor, instance_id=0)),
            dict(owner=dict(actor, selected_character_id=6)),
            dict(allow=False),
        ]
        for case in invalid:
            with self.subTest(case=case), self.assertRaises(ValueError):
                resolve(**case)

    def test_only_requester_moves_with_owned_outbox_and_account_fence(self):
        actor = player(5, 1, (203, 93, 0))
        peer = player(6, 2, (208, 99, 0))
        run = dict(instance_id=17, party_id=25, status="active", revision=7)
        progress = dict(status="active", current_room=2)
        db, store, positions = Mock(), Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        store.now.return_value = 300
        positions._entry_snapshot.return_value = [
            ((1, actor["generation"], 5), dict(dirty=False)),
            ((2, peer["generation"], 6), dict(dirty=False)),
        ]
        positions.account_barrier.side_effect = lambda _account: nullcontext()
        positions.lease_active.return_value = True
        updates = []

        def result(*, row=None, rows=()):
            value = Mock()
            value.fetchone.return_value = row
            value.fetchall.return_value = list(rows)
            return value

        def execute(query, args):
            if "member.account_id" in query:
                raise AssertionError(query)
            if "SELECT c.account_id FROM dungeon_instance_members owner" in query:
                return result(rows=[dict(account_id=1), dict(account_id=2)])
            if query.startswith("SELECT instance_id,party_id"):
                return result(row=dict(instance_id=17, party_id=25))
            if query.startswith("SELECT character_id FROM dungeon_instance_members"):
                return result(rows=[dict(character_id=5), dict(character_id=6)])
            if query.startswith("SELECT pg_try_advisory"):
                return result(row=dict(locked=True))
            if query.startswith("SELECT DISTINCT account_id"):
                return result(rows=[dict(account_id=1), dict(account_id=2)])
            if query.startswith("SELECT c.id,c.account_id"):
                return result(rows=[actor, peer])
            if query.startswith("SELECT * FROM dungeon_instances"):
                return result(row=run)
            if query.startswith("SELECT * FROM dungeon_room_runs"):
                return result(row=progress)
            if query.startswith(("UPDATE", "INSERT")) and "FOR UPDATE" not in query:
                updates.append((query, args))
            return result()

        db.execute.side_effect = execute
        with (
            patch(
                "wakfu_server.dungeon_runtime.configuration_for_instance",
                return_value=(run, CONFIG),
            ),
            patch("wakfu_server.heroes.session_authorized", return_value=True),
        ):
            result = dungeon_doors.advance(
                store,
                1,
                actor["generation"],
                5,
                request(27552, 899),
                source_allowed=lambda _actor, _source: True,
                room_for_position=None,
                in_fight=lambda _identity: False,
                topology=TOPOLOGY,
                positions=positions,
                side_detour=True,
            )
        self.assertEqual(result["members"], (5,))
        self.assertEqual((result["x"], result["y"], result["z"]), (144, -54, 0))
        self.assertEqual(result["instance_id"], run["instance_id"])
        self.assertEqual(len(updates), 4)
        self.assertEqual(updates[0][1], (8, run["instance_id"]))
        self.assertEqual(updates[1][1], (325, 144, -54, 0, 5))
        self.assertEqual(updates[2][1], (300, 5))
        self.assertEqual(
            updates[3][1],
            (17, 25, 8, 5, "session-5", 325, 17, 203, 93, 0, 325, 17, 144, -54, 0),
        )
        self.assertEqual(
            [call.args for call in positions.account_barrier.call_args_list],
            [(1,), (2,)],
        )
        self.assertEqual(
            [call.args for call in positions.rebind_selected.call_args_list],
            [(1, "session-5", 5), (2, "session-6", 6)],
        )
