"""Artifact chests and reports must distinguish travel access from earned items."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wakfu_server import exploration_secrets, native_generic_reward_stages
from wakfu_server.intergame_codec import varint


class ArtifactInventoryTests(unittest.TestCase):
    visits = (
        ((325, 323, 14294, 703), 3277, 21598),
        ((554, 553, 19586, 1291), 3229, 21599),
    )
    reports = (
        (1118, -2251799934993220, 834, 3277, 21598, "Rikiki Wand", "Sliptorium"),
        (1119, -2251799934994305, 848, 3229, 21599, "Luminescent Amulet", "Bilbyza"),
    )

    def setUp(self):
        self.owned = []
        self.admissions = []
        self.membership = None
        self.running = None
        self.db = Mock()
        self.db.execute.side_effect = self.query
        self.runtime = Mock()
        self.runtime.STORE.connection.return_value = nullcontext(self.db)
        self.owner = dict(id=7, account_id=3, map_id=527, instance_id=0)
        state = SimpleNamespace(
            character=self.owner, account_id=3, connection=object(), service="world"
        )
        self.session = SimpleNamespace(state=state, runtime=self.runtime)

    def query(self, sql, params):
        if "FROM dungeon_instances" in sql:
            self.assertIn("m.status='active'", sql)
            row = {"active": True} if params == self.membership else None
        elif "FROM character_achievement_progress" in sql:
            self.assertIn("state->'running'", sql)
            self.assertIn("NOT (state->'completed'", sql)
            row = (
                {"running": True} if params == (7, self.running, self.running) else None
            )
        elif "FROM settings" in sql:
            self.assertEqual(params, (exploration_secrets.SETTING,))
            row = {"value": {"version": 1, "unlock_all": True}}
        elif "FROM paid_public_transport_admissions" in sql:
            self.assertEqual(params, (3, 458))
            return self.admissions
        elif "SELECT 1 FROM account_quest_items" in sql:
            self.assertIn("quantity>0", sql)
            row = next(
                (
                    item
                    for item in self.owned
                    if (item["account_id"], item["reference"]) == params
                    and item["quantity"] > 0
                ),
                None,
            )
        else:
            self.assertIn("FROM account_quest_items", sql)
            self.assertEqual(params, (3,))
            return self.owned
        return SimpleNamespace(fetchone=lambda: row)

    def assert_inventory(self, packet, expected):
        opcode, body = packet
        self.assertEqual(opcode, 13873)
        self.assertEqual(struct.unpack_from(">III", body), (1, 4, len(body) - 12))
        entries = []
        for ref, count in expected.items():
            item = b"\x08" + varint(ref) + b"\x10" + varint(count)
            entries.append(b"\x0a" + varint(len(item)) + item)
        self.assertEqual(len(body) - 12, sum(map(len, entries)))
        for entry in entries:
            self.assertEqual(body[12:].count(entry), 1)

    def sync(self, expected):
        self.runtime.send.reset_mock()
        native_generic_reward_stages.sync_artifact_inventory(self.session)
        self.runtime.send.assert_called_once()
        connection, service, *packet = self.runtime.send.call_args.args
        self.assertEqual(
            (connection, service), (self.session.state.connection, "world")
        )
        self.assert_inventory(packet, expected)

    def test_running_owner_omits_only_the_chest_projection_until_abandonment(self):
        full = dict.fromkeys(exploration_secrets.ITEM_REFS, 1)
        for visit, quest, item in self.visits:
            with self.subTest(map_id=visit[0]):
                self.owner.update(map_id=visit[0], instance_id=99)
                self.membership = (99, 7, *visit)
                self.running = quest
                self.sync({ref: 1 for ref in full if ref != item})
                self.runtime.STORE.connection.reset_mock()
                native_generic_reward_stages.sync_artifact_inventory(self.session)
                self.runtime.STORE.connection.assert_not_called()
                self.runtime.send.assert_called_once()
                self.owner.update(map_id=527, instance_id=0)
                self.sync(full)

    def test_inactive_quest_or_foreign_visit_retains_the_complete_inventory(self):
        for visit, quest, _ in self.visits:
            for instance, running, owner in ((99, None, 7), (100, quest, 8)):
                with self.subTest(map_id=visit[0], running=running, owner=owner):
                    self.owner.update(map_id=visit[0], instance_id=instance)
                    self.membership = (instance, owner, *visit)
                    self.running = running
                    self.sync(dict.fromkeys(exploration_secrets.ITEM_REFS, 1))

    def test_omitted_travel_artifact_keeps_its_earned_quantity(self):
        for _, _, item in self.visits:
            with self.subTest(item=item):
                self.owned = [dict(account_id=3, reference=item, quantity=2)]
                expected = dict.fromkeys(exploration_secrets.ITEM_REFS, 1)
                expected[item] = 2
                self.assert_inventory(
                    exploration_secrets.account_packet(self.db, 3, omit_projected=item),
                    expected,
                )

    def test_unrelated_maps_and_public_visits_never_query_inventory(self):
        for map_id, instance in (
            (527, 0),
            (325, 0),
            (554, 0),
            (535, 99),
            (807, 99),
            (458, 99),
        ):
            self.owner.update(map_id=map_id, instance_id=instance)
            native_generic_reward_stages.sync_artifact_inventory(self.session)
        self.runtime.STORE.connection.assert_not_called()
        self.runtime.send.assert_not_called()

    def test_bilbyza_pass_is_visible_only_during_a_paid_public_gate_visit(self):
        full = dict.fromkeys(exploration_secrets.ITEM_REFS, 1)
        receipt = dict(
            source_id=18986,
            destination_id=1194,
            destination_map_id=553,
            item_reference=16834,
        )
        self.admissions = [dict(receipt, destination_id=1195)]
        self.owner.update(map_id=458)
        self.sync(full)
        self.owner.update(map_id=553)
        self.sync(full)

        self.admissions = [receipt]
        self.owner.update(map_id=458)
        self.sync({**full, 16834: 1})
        self.runtime.STORE.connection.reset_mock()
        native_generic_reward_stages.sync_artifact_inventory(self.session)
        self.runtime.STORE.connection.assert_not_called()
        self.runtime.send.assert_called_once()
        self.owner.update(map_id=553)
        self.sync(full)
        self.owner.update(map_id=527)
        self.runtime.STORE.connection.reset_mock()
        native_generic_reward_stages.sync_artifact_inventory(self.session)
        self.runtime.STORE.connection.assert_not_called()
        self.runtime.send.assert_called_once()

    def test_mishell_report_hides_only_unearned_artifact_before_open_until_next_sync(
        self,
    ):
        full = dict.fromkeys(exploration_secrets.ITEM_REFS, 1)
        for map_id, actor, action, quest, item, name, destination in self.reports:
            with self.subTest(quest=quest):
                self.owner.update(map_id=map_id)
                self.running = quest
                opening = (12969, b"native dialogue")
                packets = [opening]
                native_generic_reward_stages.prepare_artifact_report(
                    self.session, actor, action, packets
                )
                inventory, (opcode, hint), dialogue = packets
                self.assert_inventory(
                    inventory, {ref: 1 for ref in full if ref != item}
                )
                self.assertEqual(opcode, 349)
                self.assertEqual(struct.unpack_from(">hh", hint), (4, len(hint) - 4))
                self.assertIn(name, hint[4:].decode())
                self.assertIn(destination, hint[4:].decode())
                self.assertEqual(dialogue, opening)
                self.sync(full)
                native_generic_reward_stages.sync_artifact_inventory(self.session)
                self.runtime.send.assert_called_once()

    def test_mishell_report_leaves_owned_inactive_and_unrelated_dialogues_unchanged(
        self,
    ):
        for map_id, actor, action, quest, item, *_ in self.reports:
            for scene, instance, speaker, choice, running, owned in (
                (map_id, 0, actor, action, quest, True),
                (map_id, 0, actor, action, None, False),
                (map_id, 0, actor, action + 1, quest, False),
                (map_id, 0, actor + 1, action, quest, False),
                (map_id, 99, actor, action, quest, False),
                (527, 0, actor, action, quest, False),
            ):
                with self.subTest(
                    quest=quest,
                    scene=scene,
                    instance=instance,
                    speaker=speaker,
                    choice=choice,
                    running=running,
                    owned=owned,
                ):
                    self.owner.update(map_id=scene, instance_id=instance)
                    self.owned = (
                        [dict(account_id=3, reference=item, quantity=2)]
                        if owned
                        else []
                    )
                    self.running = running
                    self.runtime.STORE.connection.reset_mock()
                    packets = [(12969, b"native dialogue")]
                    native_generic_reward_stages.prepare_artifact_report(
                        self.session, speaker, choice, packets
                    )
                    self.assertEqual(packets, [(12969, b"native dialogue")])
                    if not owned and running:
                        self.runtime.STORE.connection.assert_not_called()
                    native_generic_reward_stages.sync_artifact_inventory(self.session)
                    self.runtime.send.assert_not_called()
