"""Retained library lead, private Mecha admission and original combat proof."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import pandalucia_meka_encounter as mekas
from wakfu_server.achievements import source_quest_encounters as source
from wakfu_server.combat_group_store import PersistentGroups


class PandaluciaMekaEncounterTests(unittest.TestCase):
    def setUp(self):
        self.binding = next(
            row for row in source._all_bindings() if row["id"] == mekas.BINDING
        )
        self.definition = source._document_for(self.binding)["definitions"][0]
        self.owner = dict(
            id=7, account_id=2, map_id=516, instance_id=80, x=7, y=-361, z=0, level=126
        )
        self.members = [dict(id=-501, ref=2350), dict(id=-502, ref=2351)]
        self.receipt = dict(
            schema=source.SCHEMA,
            binding=mekas.BINDING,
            source_sha256=source._source_digest(self.binding),
            owner=7,
            group_key=[516, 80, 55],
            members=self.members,
            fight_id=123,
        )

    def test_real_library_lead_and_exact_private_approach_gate_owner_spawn_once(self):
        self.assertFalse(source.recognizes(516, struct.pack(">qHH", 31934, 2, 0)))
        store, db = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        store.character.return_value = self.owner
        db.transaction.return_value = nullcontext()
        groups = SimpleNamespace(lock=nullcontext())
        actual_execute = db.execute

        def execute(sql, parameters):
            result = Mock()
            if "native_quest_metadata_definitions" in sql:
                result.fetchone.return_value = {"data": {"native": self.definition}}
            elif "dungeon_instances" in sql:
                result.fetchone.return_value = {"member": 1} if membership else None
            elif "character_achievement_events" in sql:
                result.fetchone.return_value = prior
            else:
                result.fetchone.return_value = None
            return result

        actual_execute.side_effect = execute
        progress = dict(
            running=[4661], completed=[1423], objectives=[9579], variables={}
        )
        prior = None
        membership = True
        with (
            patch.object(source.storage, "load_locked", return_value=progress),
            patch.object(source, "_publication", return_value=True),
            patch.object(source, "_spawn", return_value=self.receipt) as spawn,
            patch("wakfu_server.paid_containers._leased_owner") as lease,
            patch("wakfu_server.guild_haven_world.scene_context", return_value={}),
            patch(
                "wakfu_server.combat_monster_world.spawn_group", return_value=b"group"
            ),
        ):
            self.assertEqual(mekas.poll(store, groups, 2, 4, self.owner), ())
            spawn.assert_not_called()
            progress["objectives"].append(9583)
            self.assertEqual(
                mekas.poll(store, groups, 2, 4, dict(self.owner, instance_id=0)), ()
            )
            membership = False
            self.assertEqual(mekas.poll(store, groups, 2, 4, self.owner), ())
            membership = True
            self.assertEqual(mekas.poll(store, groups, 2, 4, dict(self.owner, x=9)), ())
            self.assertEqual(
                mekas.poll(store, groups, 2, 4, self.owner), ((12608, b"group"),)
            )
            lease.assert_called_with(store, db, 2, 4, self.owner)
            prior = {"present": 1}
            self.assertEqual(mekas.poll(store, groups, 2, 4, self.owner), ())
            spawn.assert_called_once_with(db, store, groups, self.owner, self.binding)

    def test_personal_group_is_hidden_and_inaccessible_to_other_characters(self):
        group = dict(key=(516, 80, 55), members=self.members)
        db = Mock()
        db.execute.return_value.fetchall.return_value = [
            dict(
                character_id=7, event_key="quest-source-actor:501", payload=self.receipt
            )
        ]
        self.assertEqual(source.visible_groups(db, [group], 7), [group])
        self.assertEqual(source.visible_groups(db, [group], 8), [])
        self.assertTrue(source.admit(db, self.owner, self.members, group["key"]))
        with self.assertRaisesRegex(ValueError, "another character"):
            source.admit(db, dict(self.owner, id=8), self.members, group["key"])

    def test_only_the_private_spawn_receipt_skips_normal_tower_rooms(self):
        db = Mock()
        group = (516, 80, 55)
        db.execute.return_value.fetchone.side_effect = [
            {"payload": self.receipt},
            {"member": 1},
        ]
        self.assertTrue(mekas.owner_group(db, self.owner, "gen", self.members, group))
        self.assertEqual(
            db.execute.call_args.args[1], (80, 7, "gen", "native_dungeon_10")
        )
        self.assertFalse(
            mekas.owner_group(db, self.owner, "gen", self.members, (516, 81, 55))
        )
        db.execute.return_value.fetchone.side_effect = [{"payload": self.receipt}]
        self.assertFalse(
            mekas.owner_group(db, self.owner, "gen", self.members, (516, 80, 56))
        )
        db.execute.return_value.fetchone.side_effect = [{"payload": self.receipt}, None]
        with self.assertRaisesRegex(ValueError, "original owned Tower group"):
            mekas.owner_group(db, self.owner, "stale", self.members, group)

    def test_private_group_projects_beside_ordinary_room_once(self):
        db, store = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        instance = self.owner["instance_id"]
        native = dict(
            map_id=516, instance_id=instance, group_id=54, members=[dict(ref=2353)]
        )
        private = dict(native, group_id=55, members=self.members)
        db.execute.return_value.__iter__ = Mock(return_value=iter([native]))
        db.execute.return_value.fetchall.return_value = [private]
        groups = PersistentGroups(store)
        with patch("wakfu_server.owned_quest_pools.available", return_value=[]):
            self.assertEqual(
                groups.available(516, instance),
                [
                    dict(key=(516, instance, 54), members=tuple(native["members"])),
                    dict(key=(516, instance, 55), members=tuple(self.members)),
                ],
            )
        query, parameters = db.execute.call_args.args
        self.assertIn("e.payload->'members'=g.members", query)
        self.assertIn("m.status='active'", query)
        self.assertEqual(
            parameters,
            (
                516,
                instance,
                "native_dungeon_10",
                source._spawn_key(self.binding, instance),
                source.SCHEMA,
                mekas.BINDING,
            ),
        )

    def test_only_a_complete_owned_victory_settles_the_library_fight(self):
        db = Mock()
        participant = dict(team=0, status="finished")
        defeated = dict(members=self.members, status="defeated")
        administrative = dict(
            kind="administrative_outcome",
            command="!winfight",
            account_id=2,
            character_id=7,
            winner=0,
        )
        deaths = [dict(kind="death", actor_id=enemy["id"]) for enemy in self.members]
        fight = SimpleNamespace(
            id=123,
            phase="finished",
            winner=0,
            actors={
                7: SimpleNamespace(controlled=True, owner_id=2, team=0),
                -501: SimpleNamespace(controlled=False, team=1, hp=0),
                -502: SimpleNamespace(controlled=False, team=1, hp=0),
            },
            events=[administrative],
        )
        with patch.object(
            source, "_advance", return_value=[(13832, b"objective")]
        ) as advance:
            fight.events = deaths[:1]
            db.execute.return_value.fetchone.side_effect = [dict(payload=self.receipt)]
            with self.assertRaisesRegex(ValueError, "real original enemy deaths"):
                source.settle(db, object(), self.owner, fight, self.members)
            fight.events = deaths
            db.execute.return_value.fetchone.side_effect = [
                dict(payload=self.receipt),
                dict(defeated, status="available"),
                participant,
            ]
            with self.assertRaisesRegex(ValueError, "normal durable settlement"):
                source.settle(db, object(), self.owner, fight, self.members)
            advance.assert_not_called()
            db.execute.return_value.fetchone.side_effect = [
                dict(payload=self.receipt),
                defeated,
                participant,
            ]
            self.assertEqual(
                source.settle(db, object(), self.owner, fight, self.members),
                [(13832, b"objective")],
            )
            receipt = advance.call_args.kwargs["evidence"]
            self.assertEqual(advance.call_args.args[3]["objective_id"], 9584)
            self.assertEqual(receipt["kind"], "genuine_original_encounter_victory")
            self.assertEqual(receipt["original_actor_ids"], [-502, -501])
            fight.events = [administrative]
            db.execute.return_value.fetchone.side_effect = [
                dict(payload=self.receipt),
                defeated,
                participant,
            ]
            self.assertEqual(
                source.settle(db, object(), self.owner, fight, self.members),
                [(13832, b"objective")],
            )
            self.assertEqual(
                advance.call_args.kwargs["evidence"]["kind"],
                "administrative_original_encounter_victory",
            )
