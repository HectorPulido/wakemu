"""Keep the Despair book and private challenges on their original action lanes."""

import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import source_quest_encounters as encounters


class DespairQuestSourcesTests(unittest.TestCase):
    def setUp(self):
        profile = Path(encounters.__file__).parent / "quest_source_profiles"
        self.crypt, self.meeting = json.loads(
            (profile / "kingdom-of-despair-4952.v1.json").read_text()
        )["bindings"]

    def test_book_request_cannot_launch_the_crypt_combat(self):
        with patch.object(
            encounters, "_all_bindings", return_value=(self.crypt, self.meeting)
        ):
            self.assertTrue(
                encounters.recognizes(1350, struct.pack(">qHH", 33237, 0, 0))
            )
            self.assertFalse(
                encounters.recognizes(1350, struct.pack(">qHH", 33237, 1, 0))
            )
            self.assertFalse(
                encounters.recognizes(1351, struct.pack(">qHH", 33237, 0, 0))
            )

    def test_book_accepts_only_the_original_extra_stair_used_for_the_ambush(self):
        from wakfu_server import native_generic_rewards as rewards

        source = self.crypt["source"]
        rule = dict(
            map_id=1350,
            object_id=33237,
            descriptor_id=1469,
            wire_action=1,
            payload_hex=source["payload_hex"],
            x=-24,
            y=-1,
            z=4,
            approach_policy="wakemu.reconstructed-cardinal-native-walkable.v1",
            approaches=self.crypt["approaches"],
        )
        owner = dict(id=1830, map_id=1350, instance_id=0, x=-23, y=-1, z=2)
        encounters._source_position(owner, self.crypt, struct.pack(">qHH", 33237, 0, 0))
        book = struct.pack(">qHH", 33237, 1, 0)
        store, db = Mock(), Mock()
        db.execute.return_value.fetchone.return_value = None
        store.character.return_value = owner
        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(rewards, "_rule", return_value=rule),
            patch.object(rewards, "_source") as attest,
        ):
            self.assertEqual(
                rewards._target(store, db, 1, 2, owner, book), (owner, rule, 33237)
            )
            attest.assert_called_once_with(rule)
            with self.assertRaisesRegex(ValueError, "owned current approach"):
                rewards._target(store, db, 1, 2, dict(owner, z=4), book)
        for cell in rule["approaches"]:
            self.assertTrue(
                rewards._reward_approach(dict(owner, **dict(zip("xyz", cell))), rule)
            )
        for change in (
            dict(z=4),
            dict(z=0),
            dict(x=-22),
            dict(x=-25),
            dict(y=-2),
            dict(instance_id=9),
        ):
            self.assertFalse(rewards._reward_approach(dict(owner, **change), rule))
        for mask in (0, 2, 3, 256):
            payload = bytearray.fromhex(rule["payload_hex"])
            struct.pack_into(">H", payload, 31, mask)
            self.assertFalse(
                rewards._reward_approach(owner, dict(rule, payload_hex=payload.hex()))
            )
        self.assertEqual(rule["approaches"], [[-24, -2, 4], [-24, 0, 4]])

    def test_full_bag_rejection_explains_retry_only_to_the_interacting_owner(self):
        from wakfu_server.achievements import rewards
        from wakfu_server.application.session_private_scenes import (
            _world_interaction_rejected,
        )
        from wakfu_server.ecology_feedback import information

        session = Mock()
        session.state.character = dict(id=1830)
        with self.assertRaises(rewards.BagRewardCapacity) as rejected:
            rewards._plan_item_capacity(
                [dict(uid=9, capacity=1)], [dict(container=9, slot=0)], [], 1, 1
            )
        _world_interaction_rejected(session, rejected.exception)
        reason = str(rejected.exception)
        session.runtime.record.assert_called_once_with(
            event="transport_registration_rejected", actor_id=1830, reason=reason
        )
        session.runtime.send.assert_called_once_with(
            session.state.connection,
            session.state.service,
            *information(
                "Inventory full. Make room in a regular bag and try the interaction again."
            ),
        )
        session.runtime.WORLD.emit_location.assert_not_called()
        session.runtime.send.reset_mock()
        for other in (rewards.RewardCapacity(reason), ValueError(reason)):
            _world_interaction_rejected(session, other)
        session.runtime.send.assert_not_called()

    def test_owner_roster_and_exact_fight_are_required(self):
        db = Mock()
        key = (1350, 0, 22)
        members = [{"id": -100}]
        db.execute.return_value.fetchone.return_value = {
            "payload": dict(
                owner=385,
                binding=self.crypt["id"],
                group_key=list(key),
                members=members,
                fight_id=42,
            )
        }
        self.assertTrue(encounters.despair_private_group(db, {"id": 385}, members, key))
        self.assertFalse(
            encounters.despair_private_group(db, {"id": 386}, members, key)
        )
        self.assertFalse(
            encounters.despair_private_group(db, {"id": 385}, [{"id": -101}], key)
        )
        self.assertTrue(encounters.requires_normal_victory(db, 385, 42))
        self.assertFalse(encounters.requires_normal_victory(db, 385, 43))
