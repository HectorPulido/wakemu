"""The Lower Slope relic keeps native item and conversation prerequisites."""

import unittest
from types import SimpleNamespace

from postgres_case import PostgresCase
from wakfu_server import native_quest_complex_loot, native_scoped_quest_loot, quest_npc
from wakfu_server.achievements import completed_achievement_sets, conversation
from wakfu_server.wire import proto_field


OTOMAI = -2251799934994433


class ZinitKeldwaRelicTests(unittest.TestCase):
    def setUp(self):
        document = quest_npc._reviewed_source()
        self.document = document
        self.definitions, self.bindings = conversation.validate_rules(document)
        (self.placement,) = [
            row for row in document["placements"] if row["row"]["actor_id"] == OTOMAI
        ]
        self.state = dict(
            running=[3375],
            active=[3375],
            completed=[3278],
            objectives=[7107, 7108, 7109],
            tracking=[],
            variables={},
            completion_dates={},
            recent=[],
        )
        equipment = proto_field(10, proto_field(8, 71)).hex()
        self.character = dict(
            id=91,
            account_id=92,
            map_id=1120,
            instance_id=0,
            level=150,
            active_build_index=0,
            builds={0: {"equipment": ""}, 1: {"equipment": equipment}},
            inventory_items=[dict(uid=71, reference=20996, quantity=1)],
        )

    def test_weak_and_possession_rings_use_selected_equipment(self):
        ring_offer = self.placement["opening_quest_criteria"]["3278"]
        weakened = dict(
            self.character, inventory_items=[dict(uid=71, reference=21697, quantity=1)]
        )
        authority = quest_npc.queries_from_state(self.state)
        self.assertTrue(quest_npc._criterion(None, weakened, ring_offer, authority))
        self.assertFalse(
            quest_npc._criterion(
                None, dict(weakened, active_build_index=1), ring_offer, authority
            )
        )
        ending = (
            next(
                row["criterion"]
                for row in self.placement["choice_criteria"]
                if row["choice_id"] == 9804
            )
            + " and not IsHero()"
        )

        def allowed(character, state=self.state, *, hero=False):
            return quest_npc._criterion(
                None,
                character,
                ending,
                dict(quest_npc.queries_from_state(state), IsHero=lambda: hero),
            )

        self.assertTrue(allowed(self.character))
        self.assertFalse(allowed(self.character, hero=True))
        selected = dict(self.character, active_build_index=1)
        self.assertFalse(allowed(selected))
        second_copy = [
            *selected["inventory_items"],
            dict(uid=72, reference=20996, quantity=1),
        ]
        self.assertTrue(allowed(dict(selected, inventory_items=second_copy)))
        self.assertFalse(allowed(dict(self.character, inventory_items=[])))
        self.assertFalse(
            allowed(self.character, dict(self.state, running=[], active=[]))
        )
        for signal in self.state["objectives"]:
            state = dict(
                self.state,
                objectives=[o for o in self.state["objectives"] if o != signal],
            )
            self.assertFalse(allowed(self.character, state), signal)

    def test_native_terminal_reward_is_once_only_without_an_invented_debit(self):
        (payment,) = [
            row
            for row in self.document["turnins"]
            if row["reference_id"] == 4273 and row["choice_id"] in (9801, 9804)
        ]
        self.assertEqual(
            (payment["choice_id"], payment["item_reference"], payment["quantity"]),
            (9801, 21697, 1),
        )
        binding = self.bindings[4273, 851, 3880, 9804]
        fact = dict(
            kind="qualified_native_quest_conversation_v1",
            character_id=91,
            account_id=92,
            quest_id=3375,
            objective_id=binding.objective_id,
            native_definition_sha256=binding.native_definition_sha256,
        )
        args = dict(character=self.character, store=None, now_ms=100)
        after, rewards, objectives, complete = conversation.advance(
            self.state, fact, self.definitions[3375], **args
        )
        self.assertEqual((objectives, complete), ([7105], [3375]))
        self.assertEqual(
            [(identity, reward["d"], reward["ckl"]) for identity, reward in rewards],
            [(3375, 6396, [21548, 1])],
        )
        self.assertEqual(
            conversation.advance(after, fact, self.definitions[3375], **args),
            (after, [], [], []),
        )

    def test_existing_otomai_and_new_inhibitor_profiles_compose(self):
        sets = completed_achievement_sets
        hunter = sets.profile()["bindings"]
        combined = sets._active_profile()["bindings"]
        self.assertEqual(combined[: len(hunter)], hunter)
        self.assertTrue(all("native_visibility_gate" not in row for row in hunter))
        fire = [row for row in combined if row["achievement_id"] == 3705]
        self.assertEqual({row["objective_id"] for row in fire}, {7676, 7677})
        self.assertTrue(all("native_visibility_gate" not in row for row in fire))
        loot = [
            row
            for row in native_quest_complex_loot.contracts()
            if row["consumer"].get("kind") == native_scoped_quest_loot.KIND
        ]
        self.assertEqual(
            {row["monster_reference"] for row in loot}, {4269, 4292, 4293, 4296, 4297}
        )
        self.assertTrue(all(native_scoped_quest_loot.validates(row) for row in loot))

    def test_fire_set_can_earn_while_its_journal_entry_is_hidden(self):
        sets = completed_achievement_sets
        bindings = [
            row
            for row in sets._active_profile()["bindings"]
            if row["achievement_id"] == 3705
        ]
        definition = {
            "d": 3705,
            "aHe": "GetRealLevel() >= 25 and IsAchievementComplete(2192)",
            "cjI": "",
            "cjJ": [
                {"d": row["objective_id"], "ckc": "", "cke": ""} for row in bindings
            ],
        }
        for binding in bindings:
            state = dict(self.state, completed=binding["all_completed"])
            with self.subTest(objective=binding["objective_id"]):
                self.assertFalse(
                    quest_npc._criterion(
                        None,
                        self.character,
                        definition["aHe"],
                        quest_npc.queries_from_state(state),
                    )
                )
                self.assertTrue(
                    sets._eligible(
                        state,
                        definition,
                        binding,
                        character=self.character,
                        store=None,
                        now_ms=100,
                    )
                )


class ZinitWaterInhibitorPostgresTests(PostgresCase):
    def test_moved_owned_invasion_group_keeps_its_loot_permission(self):
        contract = next(
            row
            for row in native_quest_complex_loot.contracts()
            if row["monster_reference"] == 4296 and row["item_reference"] == 22122
        )
        with self.store.connection() as db:
            now = db.execute(
                "SELECT floor(extract(epoch FROM transaction_timestamp())*1000)::bigint AS ms"
            ).fetchone()["ms"]
            db.execute(
                """INSERT INTO environmental_runtime_profiles
                  (profile_key,version,native_scenario_id,family,mode,map_id,region_id,
                   duration_ms,anchor_ms,level_min,level_max,authority,source_sha256,catalog_revision)
                  VALUES ('group-native-1053-1120-80601',1,-1053,'monster_defeat',
                          'collaborative',1120,80601,120000,0,1,250,'fixture',repeat('a',64),repeat('b',64))"""
            )
            instance = db.execute(
                """INSERT INTO environmental_event_instances
                  (profile_key,version,map_id,world_instance_id,region_id,cycle_key,started_at_ms,deadline_ms)
                  VALUES ('group-native-1053-1120-80601',1,1120,0,80601,1,%s,%s) RETURNING instance_id""",
                (now - 60000, now + 60000),
            ).fetchone()["instance_id"]
            db.execute(
                """INSERT INTO environmental_event_memberships
                  (instance_id,entity_kind,entity_id,source_key,spawn_owned)
                  VALUES (%s,'group',17,'original-invaders',true)""",
                (instance,),
            )
            db.execute(
                "INSERT INTO environmental_event_groups(instance_id,group_id,admitted_revision) VALUES (%s,17,3)",
                (instance,),
            )
            db.execute(
                "INSERT INTO environmental_event_group_members VALUES (%s,17,-19,4296),(%s,17,-20,4297)",
                (instance, instance),
            )
            db.execute(
                """INSERT INTO environmental_owned_groups
                  (instance_id,group_ordinal,group_id,map_id,world_instance_id,
                   group_reference,source_key,roster_sha256,spawned_at_ms)
                  VALUES (%s,0,17,1120,0,1,'original-invaders',repeat('c',64),%s)""",
                (instance, now - 60000),
            )
            moved = {"map_id": 1120, "group_id": 17, "revision": 24}
            roster = {-19: 4296, -20: 4297}
            fight = SimpleNamespace(events=[])

            def qualifies(group=moved, members=roster, result=fight):
                return native_scoped_quest_loot.qualifies(
                    db, contract, group, members, fight=result
                )

            self.assertTrue(qualifies(dict(moved, revision=4)))
            self.assertTrue(qualifies())
            self.assertFalse(qualifies(dict(moved, revision=3)))
            self.assertFalse(qualifies(members={-19: 4296, -99: 4297}))
            administrative = SimpleNamespace(
                events=[{"kind": "administrative_outcome"}]
            )
            self.assertFalse(qualifies(result=administrative))
            db.execute(
                "UPDATE environmental_owned_groups SET retired_at_ms=%s WHERE instance_id=%s",
                (now - 1, instance),
            )
            self.assertFalse(qualifies())
            db.execute(
                "UPDATE environmental_owned_groups SET retired_at_ms=NULL WHERE instance_id=%s",
                (instance,),
            )
            db.execute(
                "UPDATE environmental_event_instances SET deadline_ms=%s WHERE instance_id=%s",
                (now, instance),
            )
            self.assertFalse(qualifies())
