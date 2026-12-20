"""Only manual, fully blocked private encounters need an attack-menu update."""

from copy import deepcopy
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from wakfu_server import monsters, owned_story_attack_menu as menu
from wakfu_server import owned_story_controller

PROFILES = Path(__file__).parents[1] / "wakfu_server/maps/owned_story_profiles"


class OwnedStoryAttackMenuTests(unittest.TestCase):
    def setUp(self):
        config = json.loads(
            (PROFILES / "astrub-crypt-889.configuration.json").read_text()
        )
        self.members = (
            self.actor(3261, -71, 9),
            self.actor(3263, -72, 8),
        )
        self.room = dict(
            route_key=config["route"]["key"],
            room_order=2,
            controller=owned_story_controller.policy(config),
            members=deepcopy(list(self.members)),
        )
        self.runtime = SimpleNamespace(
            owned_scene_spawn_group=Mock(return_value=b"spawn")
        )

    @staticmethod
    def actor(reference, identity, x):
        return monsters.owned_instance(
            reference,
            monsters.reference(reference)["min_level"],
            identity,
            map_id=889,
            instance_id=501,
            x=x,
            y=-39,
            z=-12,
        )

    def packets(self, members, room):
        self.runtime.owned_scene_spawn_group.reset_mock()
        with patch.object(menu, "_active_room", return_value=room):
            packets = menu.group_packets(self.runtime, members, group_id=701)
        self.runtime.owned_scene_spawn_group.assert_called_once_with(
            members, group_id=701
        )
        return packets

    def test_crypt_spawn_precedes_one_attack_menu_update_per_blocked_actor(self):
        original = deepcopy(self.members)
        self.assertEqual(
            self.packets(self.members, self.room),
            (
                (12608, b"spawn"),
                (12447, struct.pack(">qBBB", -71, 0, 13, 2)),
                (12447, struct.pack(">qBBB", -72, 0, 13, 2)),
            ),
        )
        self.assertEqual(self.members, original)

    def test_vault_guard_keeps_only_its_native_sword(self):
        config = json.loads(
            (PROFILES / "harebourg-guard-697.configuration.json").read_text()
        )
        guard = monsters.owned_instance(
            2647,
            145,
            -71,
            map_id=697,
            instance_id=501,
            x=-1,
            y=-23,
            z=0,
        )
        room = dict(
            route_key=config["route"]["key"],
            room_order=1,
            controller=owned_story_controller.policy(config),
            members=[guard],
        )
        self.assertTrue(menu.manual_attack_updates((guard,)))
        self.assertEqual(self.packets((guard,), room), ((12608, b"spawn"),))

    def test_ferry_ambush_is_attackable_on_reply_and_owner_group_replay(self):
        from wakfu_server.achievements import kelba_mercenary_smuggler as ferry
        from wakfu_server.achievements import source_quest_encounters as source
        from wakfu_server.application import source_quest_encounter_dispatch as dispatch

        members = [
            monsters.owned_instance(
                ref,
                70,
                -71 - index,
                map_id=943,
                instance_id=0,
                x=x,
                y=y,
                z=-50,
            )
            for index, (ref, x, y) in enumerate(
                ((3595, -101, 89), (3596, -100, 88), (3597, -99, 89))
            )
        ]
        row = next(
            item for item in source._all_bindings() if item["id"] == ferry.BINDING
        )
        receipt = dict(
            group_key=[943, 0, 701],
            schema=source.SCHEMA,
            owner=51,
            source_sha256=source._source_digest(row),
            binding=ferry.BINDING,
            members=members,
        )
        result = source._encounter_result({"id": 51}, row, receipt, members)
        state = SimpleNamespace(
            connection=object(), service="world", pending_guardian_attack=None
        )
        self.runtime.send = Mock()
        dispatch._apply(
            SimpleNamespace(runtime=self.runtime, state=state),
            dict(result, manual_attack=True),
        )
        updates = tuple(
            (12447, struct.pack(">qBBB", i, 0, 13, 2)) for i in (-71, -72, -73)
        )
        self.assertEqual(
            tuple(call.args[2:] for call in self.runtime.send.call_args_list),
            (result["scene_packet"], *updates),
        )
        self.assertIsNone(state.pending_guardian_attack)

        members = tuple(members)
        self.runtime.STORE = MagicMock()
        db = self.runtime.STORE.connection.return_value.__enter__.return_value
        saved = db.execute.return_value.fetchone
        with patch.object(source, "_publication", return_value={"enabled": True}):
            saved.return_value = dict(character_id=51, payload=receipt)
            self.assertEqual(self.packets(members, None), ((12608, b"spawn"), *updates))
            for mismatch in (
                dict(owner=99),
                dict(group_key=[943, 0, 702]),
                dict(members=[]),
            ):
                saved.return_value = dict(
                    character_id=51, payload=dict(receipt, **mismatch)
                )
                self.assertEqual(self.packets(members, None), ((12608, b"spawn"),))
            saved.return_value = None
            self.assertEqual(self.packets(members, None), ((12608, b"spawn"),))

    def test_public_mixed_dead_or_environmental_groups_keep_only_the_spawn(self):
        first, second = self.members
        ordinary = self.actor(5525, -73, 8)
        for reason, members in (
            ("public", tuple(dict(row, instance_id=0) for row in self.members)),
            ("unblocked", (ordinary,)),
            ("mixed", (first, ordinary)),
            ("positive actor", (first, dict(second, id=72))),
            ("dead", (first, dict(second, dead=True))),
            (
                "environmental",
                (first, dict(second, environmental_world_action_only=True)),
            ),
        ):
            with self.subTest(reason=reason):
                room = dict(self.room, members=list(members))
                self.assertEqual(self.packets(members, room), ((12608, b"spawn"),))

    def test_missing_mismatched_scripted_and_action_bound_rooms_keep_the_spawn(self):
        # Keep the fully blocked pair identical so each admission guard matters.
        platform = json.loads(
            (PROFILES / "huppermage-platform-1030.configuration.json").read_text()
        )
        for reason, room in (
            ("inactive", None),
            ("unowned", dict(self.room, controller=None)),
            ("missing member", dict(self.room, members=[self.members[0]])),
            ("unlisted room", dict(self.room, room_order=4)),
            (
                "action 13222",
                dict(self.room, route_key="quest-generic-1099-27263-2657"),
            ),
            (
                "automatic",
                dict(
                    self.room,
                    room_order=1,
                    controller=owned_story_controller.policy(platform),
                ),
            ),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(self.packets(self.members, room), ((12608, b"spawn"),))
