"""Bounded public population recovery and durable publication contracts."""

from collections import Counter
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from postgres_case import PostgresCase
from wakfu_server import mission_population as population


class MissionPopulationTests(TestCase):
    def test_replenished_point_group_avoids_the_unfightable_bridge(self):
        import random
        from wakfu_server import combat_terrain, ecology_admin_planner as planner

        bridge = {
            (x, y, 14 if y == -163 else 10 if y == -150 else 12)
            for x in range(-9, -6)
            for y in range(-163, -149)
        }
        ordinary = planner.prepare(1333, 91801)
        self.assertTrue(bridge.intersection(ordinary["anchors"]))
        native = planner.prepare(1333, 91801, point_npcs=True)
        self.assertTrue(bridge.isdisjoint(native["cells"]))
        self.assertTrue(bridge.isdisjoint(native["anchors"]))
        self.assertTrue(
            all(bridge.isdisjoint(row) for row in native["adjacency"].values())
        )
        family, forms = next(
            (family, {r["reference"]: r for r in rows})
            for family, rows in native["all_candidates"].items()
            if any(r["reference"] == 5293 for r in rows)
        )
        wanted = [forms[ref] for ref in (5293, 5292, 5293, 5294)]
        (group,) = planner.plan_groups(
            1333,
            91801,
            {},
            set(),
            group_counts={},
            capacity=4,
            max_groups=1,
            member_budget=4,
            member_target=4,
            max_members=4,
            prepared=dict(native, all_candidates={family: wanted}),
            rng=random.Random(1),
        )
        members = [population._position(m) for m in group]
        self.assertEqual(len(set(members)), 4)
        start = next(
            p for m in members for p in native["adjacency"][m] if p not in members
        )
        arena = combat_terrain.local_arena(
            1333,
            1830,
            start,
            members,
            variation_seed=0,
            automatic_cell_budget=1500,
            ordinary_npc_placement=True,
            ordinary_generated_placement=True,
            wild_origin=lambda: True,
        )
        self.assertEqual(len({p for _, p in arena["participant_positions"]}), 4)

    def test_active_public_loot_replenishes_only_the_native_bignald_habitat(self):
        from wakfu_server import percedal_training_dialogue
        from wakfu_server.achievements import latatouille

        counter = latatouille.COUNTER
        payment = dict(latatouille.PAYMENT, bindings=[counter])
        binding = dict(counter)
        db = Mock()

        def query(sql):
            if "FROM mission_toolkit_profiles" in sql:
                self.assertIn("'combat_loot'", sql)
                return [{"b": binding, "activation": False}]
            if "JOIN quest_interactive_bindings" in sql:
                return Mock(fetchone=lambda: payment)
            self.assertIn("FROM objectives_definitions", sql)
            return []

        db.execute.side_effect = query
        with (
            patch.object(population, "_published_turnins", return_value={}),
            patch.object(
                population, "_encounter_roles", return_value=(set(), set())
            ) as roles,
            patch.object(percedal_training_dialogue, "_enabled", return_value=False),
        ):
            # 2561 also carries 17540 but has a world property and no wild habitat.
            self.assertEqual(population.targets(db), {(1384, 93301): {546: {2553}}})
            roles.return_value = (set(), {2553})
            self.assertEqual(population.targets(db), {})
            roles.return_value = (set(), set())
            for change in (
                dict(instances=[1]),
                dict(owned_route="private"),
                dict(maps=[527]),
                dict(quest_id=1),
                dict(objective_id=1),
                dict(event=dict(kind="combat_loot", reference=22121)),
            ):
                binding = dict(counter, **change)
                self.assertEqual(population.targets(db), {}, change)
            binding = counter
            payment = None
            self.assertEqual(population.targets(db), {})

    def test_public_loot_starts_and_contract_scoped_counters_restore_only_wild_forms(
        self,
    ):
        import json
        from pathlib import Path
        from wakfu_server import native_quest_complex_loot, percedal_training_dialogue
        from wakfu_server.achievements import mission_toolkit

        profiles = Path(mission_toolkit.__file__).with_name("mission_profiles")
        moon = json.loads((profiles / "moon-nyl-journal-opening.json").read_text())
        zinit = json.loads(
            (profiles / "zinit-summit-sadida-through-lair.json").read_text()
        )
        start = next(b for b in moon["activations"] if b["quest_id"] == 2895)
        counters = [
            b for b in zinit["bindings"] if b["objective_id"] in (7656, 7657, 7658)
        ]
        events = [{"b": start, "activation": True}]
        events.extend({"b": b, "activation": False} for b in counters)
        db = Mock()

        def query(sql):
            if "FROM mission_toolkit_profiles" in sql:
                self.assertIn("document->'activations'", sql)
                return events
            self.assertIn("FROM objectives_definitions", sql)
            return []

        db.execute.side_effect = query
        with (
            patch.object(population, "_published_turnins", return_value={}),
            patch.object(population, "_encounter_roles", return_value=(set(), set())),
            patch.object(percedal_training_dialogue, "_enabled", return_value=False),
            patch.object(
                native_quest_complex_loot, "validate_reviewed_public_payment"
            ) as payment,
        ):
            self.assertEqual(
                population.targets(db),
                {
                    (999, 82201): {811: {3968, 3969, 3970}},
                    (1124, 81101): {891: {4258, 4259}},
                },
            )
            self.assertEqual(payment.call_count, 2)
            events[0]["b"] = dict(start, instances=[1])
            payment.side_effect = ValueError("Missing reviewed public consumer")
            self.assertEqual(population.targets(db), {})
            payment.side_effect = None
            for change in (
                dict(maps=[527], instances=[0]),
                dict(instances=[1]),
                dict(owned_route="private"),
                dict(quest_id=1),
                dict(objective_id=1),
            ):
                events[:] = [
                    {"b": dict(b, **change), "activation": False} for b in counters
                ]
                self.assertEqual(population.targets(db), {}, change)

    def test_optional_dungeon_actor_does_not_become_a_wild_payment_source(self):
        from wakfu_server.dungeon_optional_rooms import POLICY

        policy = dict(policy=POLICY, optional_rooms=[dict(order=5)])
        # 141 admits Old Binson only through its council, but Grokoko
        # appears alongside him as well as in the ordinary rooms.
        rows = [
            dict(breed=1751, boss=False, room_order=5, policy=policy),
            dict(breed=4728, boss=False, room_order=5, policy=policy),
            dict(breed=4728, boss=False, room_order=1, policy=policy),
            dict(breed=4729, boss=False, room_order=3, policy=policy),
            dict(breed=4730, boss=False, room_order=4, policy=policy),
            dict(breed=4731, boss=True, room_order=4, policy=None),
        ]
        providers = {1751, 4728, 4729, 4730}
        blocked, optional = population._classify_roles(rows)
        self.assertEqual(blocked, {4731})
        self.assertEqual(optional, {1751})
        self.assertEqual(providers - optional, {4728, 4729, 4730})

    def test_renewable_turnins_require_published_public_speaker_and_direct_loot(self):
        from wakfu_server import quest_npc

        source = quest_npc._reviewed_source()
        db = Mock()
        db.execute.return_value.fetchone.side_effect = (
            dict(revision="A", value=source),
            dict(revision="A", value=None),
            dict(revision="B", value=dict(source, turnins=[])),
            None,
        )
        with patch.object(population, "_turnin_cache", (None, {})):
            items = population._published_turnins(db)
            self.assertIn(26410, items[1135])
            self.assertIs(population._published_turnins(db), items)
            self.assertEqual(population._published_turnins(db), {})
            self.assertEqual(population._published_turnins(db), {})

        captains = {4854, 4857}
        private = dict(
            source,
            placements=[
                (
                    dict(p, row=dict(p["row"], instance_id=8))
                    if p["row"]["reference_id"] in captains
                    else p
                )
                for p in source["placements"]
            ],
        )
        self.assertNotIn(26410, population._public_turnins(private).get(1135, ()))
        direct = dict(
            reference_id=26410,
            probability=0.25,
            conditions=[],
            complex_criteria=False,
            is_loot_table=False,
            native_csF=0,
        )
        drops = {
            4728: [direct],
            4729: [dict(direct, conditions=[{}])],
            4730: [dict(direct, is_loot_table=True)],
            1751: [dict(direct, complex_criteria=True)],
            1753: [dict(direct, probability=0)],
            4731: [direct],
        }
        self.assertEqual(
            population._delivery_forms(set(drops) - {4731}, items[1135], drops),
            {4728},
        )

    def test_special_forms_and_finite_families_are_ineligible(self):
        forms = [
            dict(reference=ref, boss_classification=kind, world_properties=props)
            for ref, kind, props in [
                (1, "regular", []),
                (2, "regular", [115]),
                (3, "regular", [7]),
                (44, "boss", [43]),
                (4086, "arch", []),
                (1816, "regular", []),
                (5403, "regular", []),
            ]
        ]
        family = dict(tiers=[dict(candidates=forms)])
        self.assertFalse(population._ordinary(family, set()))
        family["resource_references"] = [192]
        self.assertEqual(population._ordinary(family, {1816}), {1})

    def test_poll_budgets_regions_and_ignores_private_instances(self):
        worker = population.MissionPopulation()
        worker.next_refresh = float("inf")
        worker.habitats = {(527, r): {68: {1}} for r in (1, 2, 3)}
        world = Mock()
        world.ecology_snapshot.return_value = [
            dict(map_id=527, instance_id=instance, r=r)
            for r, instance in ((1, 0), (1, 0), (2, 0), (3, 999))
        ]
        with (
            patch.object(population, "_region", side_effect=lambda _, p: p["r"]),
            patch.object(population, "replenish") as replenish,
            patch.object(population, "monotonic", side_effect=[1, 2, 3, 31]),
        ):
            for _ in range(4):
                worker.poll(None, world, None)
        self.assertEqual([call.args[4] for call in replenish.call_args_list], [1, 2, 1])


class MissionPopulationPostgresTests(PostgresCase):
    def test_roles_reuse_one_publication_and_refresh_archmonsters_and_providers(self):
        from psycopg.types.json import Jsonb
        from wakfu_server.dungeon_optional_rooms import POLICY

        def configuration(boss):
            return Jsonb(
                dict(
                    compiled_plan=dict(
                        rooms=[
                            dict(
                                order=5,
                                monsters=[
                                    dict(ref_id=boss, role="boss"),
                                    dict(ref_id=1751, role="ordinary"),
                                ],
                            )
                        ]
                    ),
                    topology=dict(
                        optional_room_policy=dict(
                            policy=POLICY, optional_rooms=[dict(order=5)]
                        )
                    ),
                )
            )

        with (
            self.store.connection() as db,
            patch.object(
                population, "_encounter_cache", (None, None, frozenset(), frozenset())
            ),
            patch.object(
                population, "_classify_roles", wraps=population._classify_roles
            ) as classify,
        ):
            db.execute(
                "CREATE TEMP TABLE dungeon_runtime_active_configurations "
                "(route_key text, policy_version int) ON COMMIT DROP"
            )
            db.execute(
                "CREATE TEMP TABLE dungeon_runtime_configurations "
                "(route_key text, policy_version int, configuration jsonb) ON COMMIT DROP"
            )
            db.execute(
                "CREATE TEMP TABLE archmonster_spawn_sources (monster_reference int) ON COMMIT DROP"
            )
            db.execute(
                "INSERT INTO pg_temp.dungeon_runtime_active_configurations VALUES ('trial', 1)"
            )
            db.execute(
                "INSERT INTO pg_temp.dungeon_runtime_configurations VALUES "
                "('trial',1,%s),('trial',2,%s)",
                (configuration(4731), configuration(4741)),
            )
            providers = {1751}
            self.assertEqual(
                population._encounter_roles(db, providers), ({4731}, {1751})
            )
            db.execute("INSERT INTO pg_temp.archmonster_spawn_sources VALUES (4737)")
            self.assertEqual(
                population._encounter_roles(db, providers), ({4731, 4737}, {1751})
            )
            self.assertEqual(classify.call_count, 1)
            providers.clear()
            self.assertEqual(
                population._encounter_roles(db, providers), ({4731, 4737}, set())
            )
            db.execute(
                "UPDATE pg_temp.dungeon_runtime_active_configurations SET policy_version=2"
            )
            self.assertEqual(
                population._encounter_roles(db, providers), ({4741, 4737}, set())
            )
            # Same route, version and transaction. The configuration tuple alone
            # changes while the active pointer stays in place.
            db.execute(
                "UPDATE pg_temp.dungeon_runtime_configurations SET configuration=%s "
                "WHERE policy_version=2",
                (configuration(4751),),
            )
            self.assertEqual(
                population._encounter_roles(db, providers), ({4751, 4737}, set())
            )
            self.assertEqual(classify.call_count, 4)

    def test_fresh_groups_respect_clear_grace_commit_capacity_and_repeated_forms(self):
        from wakfu_server import ecology_admin_planner as planner
        from wakfu_server.combat_group_store import PersistentGroups

        groups = PersistentGroups(self.store)
        native = planner.prepare(1358, 92201)
        x, y, z = native["anchors"][0]
        world = Mock()
        world.ecology_snapshot.return_value = [
            dict(map_id=1358, instance_id=0, x=x, y=y, z=z)
        ]
        wanted = {1098: {5373, 5374, 5375}}

        def run():
            return population.replenish(self.store, world, groups, 1358, 92201, wanted)

        def committed(m, instance, packets):
            self.assertFalse(groups.lock._is_owned())
            self.assertEqual((m, instance, packets[0][0]), (1358, 0, 12608))
            with self.store.connection() as db:
                rows = db.execute(
                    "SELECT members FROM combat_groups JOIN monster_group_birth_homes "
                    "USING(map_id,instance_id,group_id) WHERE status='available' AND region_id=92201"
                ).fetchall()
                self.assertEqual(len(rows), world.emit_location_batch.call_count)
                members = [a for r in rows for a in r["members"]]
                self.assertTrue(
                    all(population._position(a) != (x, y, z) for a in members)
                )
                self.assertEqual(len({a["id"] for a in members}), len(members))

        world.emit_location_batch.side_effect = committed
        self.assertEqual(run(), 0)
        account = self.store.register("mission-population", "test-password")["id"]
        with self.store.connection() as db:
            actor = db.execute(
                "INSERT INTO characters(account_id,name,name_key,breed,sex,face,hair,colors,appearance,hp,max_hp) "
                "VALUES(%s,'Test','test',1,false,0,0,'[]','{}',100,100) RETURNING id",
                (account,),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO monster_initial_population VALUES(1358,0,92201,1,1,'[]')"
            )
            db.execute(
                """INSERT INTO combat_groups(map_id,instance_id,group_id,members,status,ecology_admin_removed_ids)
             VALUES(1358,0,1,'[{"id":-111,"ref":5373}]','defeated','[-111]')"""
            )
            db.execute(
                """INSERT INTO ecology_admin_operations(account_id,character_id,command,outcome)
             VALUES(%s,%s,'!nuke-all','{"scopes":[[1358,0,null]]}')""",
                (account, actor),
            )
        self.assertEqual(run(), 0)
        with self.store.connection() as db:
            db.execute(
                "UPDATE ecology_admin_operations SET created_at=now()-interval '10 minutes'"
            )
            db.execute(
                """UPDATE settings SET value=value||'{"max_zone_members":4}'::jsonb WHERE name='monster_reproduction'"""
            )
        self.assertEqual(run(), 4)
        self.assertEqual(run(), 0)
        with self.store.connection() as db:
            db.execute(
                """UPDATE settings SET value=value||'{"max_zone_members":50}'::jsonb WHERE name='monster_reproduction'"""
            )
        self.assertEqual([run(), run(), run()], [4, 1, 0])
        with self.store.connection() as db:
            groups = db.execute(
                "SELECT status,members,ecology_admin_removed_ids FROM combat_groups ORDER BY group_id"
            ).fetchall()
            self.assertEqual(groups[0]["status"], "defeated")
            self.assertEqual(groups[0]["ecology_admin_removed_ids"], [-111])
            self.assertEqual(
                Counter(m["ref"] for g in groups[1:] for m in g["members"]),
                {5373: 3, 5374: 3, 5375: 3},
            )
