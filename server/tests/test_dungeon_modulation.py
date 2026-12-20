import unittest

from wakfu_server.characters import dungeon_modulation


class DungeonModulationContextTests(unittest.TestCase):
    class Database:
        def __init__(self, row):
            self.row = row
            self.calls = []

        def execute(self, query, values):
            self.calls.append((query, values))
            return self

        def fetchone(self):
            return self.row

    def test_context_reads_current_active_membership_without_selection_writes(self):
        db = self.Database(
            dict(instance_id=91, competitive=True, competitive_max_level=50, revision=4)
        )
        character = dict(id=3, instance_id=91, level=200)
        context = dungeon_modulation.load_context(db, character)
        self.assertEqual(
            context,
            dict(
                instance_id=91, competitive=True, maximum_level=50, selection_revision=4
            ),
        )
        query, values = db.calls[0]
        self.assertEqual(values, (91, 3))
        self.assertIn("i.status IN ('active','completed')", query)
        self.assertIn("m.status='active'", query)
        self.assertNotIn("FOR UPDATE", query)
        self.assertEqual(character, dict(id=3, instance_id=91, level=200))

    def test_no_context_outside_instance_or_after_membership_ends(self):
        db = self.Database(None)
        self.assertIsNone(
            dungeon_modulation.load_context(db, dict(id=3, instance_id=0))
        )
        self.assertEqual(db.calls, [])
        self.assertIsNone(
            dungeon_modulation.load_context(db, dict(id=3, instance_id=91))
        )
        missing = self.Database(
            dict(
                instance_id=91,
                competitive=None,
                competitive_max_level=None,
                revision=None,
            )
        )
        self.assertIsNone(
            dungeon_modulation.load_context(missing, dict(id=3, instance_id=91))
        )

    def test_missing_or_invalid_authority_fails_closed(self):
        base = dict(
            instance_id=91, competitive=True, competitive_max_level=50, revision=4
        )
        for change in (
            dict(competitive="true"),
            dict(competitive_max_level=49),
            dict(competitive_max_level=True),
            dict(revision=-1),
            dict(competitive=False),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                dungeon_modulation.load_context(
                    self.Database(dict(base, **change)), dict(id=3, instance_id=91)
                )

    def test_all_native_bands_bound_without_upscaling_or_replacing_owned_level(self):
        for cap in dungeon_modulation.NATIVE_BANDS:
            context = dict(competitive=True, maximum_level=cap)
            for level in (1, 49, 50, 51, 200):
                self.assertEqual(
                    dungeon_modulation.capped_level(level, context), min(level, cap)
                )
        self.assertEqual(dungeon_modulation.capped_level(51, None), 51)
        self.assertEqual(
            dungeon_modulation.capped_level(51, dict(competitive=False)), 51
        )

    def test_above_band_native_ceiling_reads_and_retains_owned_build_level(self):
        db = self.Database(
            dict(
                instance_id=91, competitive=True, competitive_max_level=245, revision=4
            )
        )
        context = dungeon_modulation.load_context(db, dict(id=3, instance_id=91))
        self.assertEqual(context["maximum_level"], 245)
        self.assertEqual(dungeon_modulation.capped_level(231, context), 231)
        self.assertEqual(dungeon_modulation.capped_level(245, context), 245)


class DungeonAutomaticProfileTests(unittest.TestCase):
    def character(self):
        from wakfu_server.wire import proto_field
        from wakfu_server.spells import available_spells, encode_deck
        from wakfu_server.health import maximum
        from wakfu_server.progression import level_xp

        spells = available_spells(8, 200)
        deck = encode_deck(
            [row["id"] for row in spells if row["kind"] == "active"][:12],
            [row["id"] for row in spells if row["kind"] == "passive"][:6],
        )
        return dict(
            id=31,
            account_id=9,
            breed=8,
            level=200,
            effective_level=200,
            active_build_index=1,
            build_selection_revision=7,
            hp=maximum(8, 200) - 17,
            max_hp=maximum(8, 200),
            hp_damage=17,
            health_dead=False,
            x=0,
            y=0,
            z=0,
            direction=0,
            map_id=1134,
            instance_id=91,
            xp=level_xp(200),
            inventory_items=[],
            builds={
                1: dict(
                    sheet=b"".join(
                        proto_field(tag, value)
                        for tag, value in (
                            (8, 1),
                            (18, b"Original"),
                            (24, (1 << 64) - 1),
                            (56, 1),
                            (64, 0),
                        )
                    ).hex(),
                    equipment="",
                    deck=deck.hex(),
                    aptitudes="",
                )
            },
        )

    def projected(self, level=50):
        return dungeon_modulation.project(
            self.character(),
            dict(
                instance_id=91,
                competitive=True,
                maximum_level=level,
                selection_revision=3,
            ),
            dungeon_modulation.DEFAULT_POLICY,
        )

    def test_matching_current_level_build_retains_owned_sheet_and_aptitudes(self):
        from wakfu_server.wire import proto_field

        character = self.character()
        owned = character["builds"][1]
        owned["aptitudes"] = proto_field(24, 199).hex()
        context = dict(
            instance_id=91, competitive=True, maximum_level=245, selection_revision=3
        )

        projected = dungeon_modulation.project(
            character, context, dungeon_modulation.DEFAULT_POLICY
        )
        self.assertEqual(projected["active_build_index"], 1)
        self.assertEqual(projected["dungeon_modulation"]["stats"], {})
        self.assertEqual(projected["builds"], {1: owned})

        context["maximum_level"] = 185
        capped = dungeon_modulation.project(
            character, context, dungeon_modulation.DEFAULT_POLICY
        )
        self.assertEqual(capped["effective_level"], 185)
        self.assertNotEqual(capped["active_build_index"], 1)

    def test_projection_preserves_owned_metadata_and_publishes_native_auto_sheet(self):
        import copy
        from wakfu_server import builds
        from wakfu_server.wire import proto_fields
        from wakfu_server.spells import validate_deck

        original = self.character()
        before = copy.deepcopy(original)
        context = dict(
            instance_id=91, competitive=True, maximum_level=50, selection_revision=3
        )
        projected = dungeon_modulation.project(
            original, context, dungeon_modulation.DEFAULT_POLICY
        )
        self.assertEqual(original, before)
        self.assertEqual(projected["builds"][1], before["builds"][1])
        self.assertEqual(
            (
                projected["level"],
                projected["effective_level"],
                projected["active_build_index"],
            ),
            (200, 50, 127),
        )
        self.assertEqual(projected["build_selection_revision"], 7)
        auto = projected["builds"][127]
        sheet = dict(proto_fields(bytes.fromhex(auto["sheet"])))
        self.assertEqual((sheet[24], sheet[56], sheet[64]), (50, 0, 1))
        self.assertEqual(
            list(proto_fields(bytes.fromhex(auto["equipment"]))), [(424, 50)]
        )
        self.assertEqual(
            list(proto_fields(bytes.fromhex(auto["aptitudes"]))), [(24, 50)]
        )
        decoded = validate_deck(bytes.fromhex(auto["deck"]), 8, 50)
        self.assertEqual(decoded["level_cap"], 50)
        self.assertTrue(any(spell == 0 for spell in decoded["active"][10:]))
        published = dict(proto_fields(builds.build_set(projected, b"")))
        self.assertEqual(published[8], 127)
        self.assertIn(127, builds.catalog_indices(projected))
        self.assertEqual(builds.effective_sheet_level(projected, 1), 200)

    def test_equipped_projection_trims_only_over_budget_aptitude_categories(self):
        from copy import deepcopy
        from unittest.mock import Mock
        from wakfu_server import aptitudes
        from wakfu_server.wire import proto_field

        def allocations(pairs):
            return b"".join(
                proto_field(34, proto_field(8, bonus) + proto_field(16, count))
                for bonus, count in pairs
            )

        def hydrate(character):
            db = Mock()
            db.execute.return_value.fetchone.side_effect = (
                dict(
                    instance_id=91,
                    competitive=True,
                    competitive_max_level=185,
                    revision=3,
                ),
                dict(value=dungeon_modulation.DEFAULT_POLICY),
            )
            return dungeon_modulation.hydrate(db, character)

        original = self.character()
        original["inventory_items"] = [
            dict(uid=111, reference=2026, character_id=31, quantity=1)
        ]
        sheet = original["builds"][1]
        sheet["equipment"] = proto_field(
            10, proto_field(8, 111) + proto_field(16, 0)
        ).hex()
        empty = hydrate(original)
        # Retained level 199 on a current-level sheet. Both strength entries
        # have half-point remainders, and the smaller ID comes last on wire.
        pairs = [(31, 36), (23, 12), (16, 10), (1, 40), (18, 3), (2, 1)]
        sheet["aptitudes"] = (proto_field(24, 199) + allocations(pairs)).hex()
        saved = deepcopy(original)
        projected = hydrate(original)
        self.assertEqual(original, saved)
        self.assertEqual(projected["builds"][1], saved["builds"][1])
        temporary = projected["builds"][projected["active_build_index"]]
        parsed = aptitudes.validate_owned_sheet(
            projected, bytes.fromhex(temporary["aptitudes"])
        )
        self.assertEqual(parsed["sheet_level"], 185)
        self.assertEqual(
            parsed["allocations"], {31: 34, 23: 12, 16: 9, 1: 37, 18: 3, 2: 1}
        )
        self.assertEqual(aptitudes.bonuses(projected)["stats"][27], 90)
        self.assertGreater(projected["max_hp"], empty["max_hp"])
        self.assertEqual(projected["hp"], projected["max_hp"] - 17)
        self.assertEqual(projected["hp_damage"], 17)

        cap = proto_field(24, 185)
        legal = allocations([(31, 12), (1, 4)])
        for source, expected in (
            (proto_field(24, 199) + legal, cap + legal),
            (proto_field(24, 199) + allocations([(1, 51)]), cap),
            (proto_field(24, 201) + legal, cap),
            (proto_field(24, 199) + legal + legal, cap),
        ):
            with self.subTest(source=source):
                sheet["aptitudes"] = source.hex()
                self.assertEqual(
                    dungeon_modulation._aptitudes_at_cap(original, sheet, 185), expected
                )

    def test_equipment_zero_only_survives_a_cap_covered_by_the_saved_wound(self):
        from unittest.mock import Mock

        character = self.character()
        character.update(hp=0, hp_zero_valid=True, hp_damage=character["max_hp"])
        for level in (50, 185):
            db = Mock()
            db.execute.return_value.fetchone.side_effect = (
                dict(
                    instance_id=91,
                    competitive=True,
                    competitive_max_level=level,
                    revision=3,
                ),
                dict(value=dungeon_modulation.DEFAULT_POLICY),
            )
            capped = dungeon_modulation.hydrate(db, character)
            self.assertEqual(capped["hp_zero_valid"], level == 50)
            self.assertEqual(capped["hp_damage"], character["hp_damage"])
            self.assertEqual(
                capped["hp"], max(0, capped["max_hp"] - character["hp_damage"])
            )
        self.assertTrue(character["hp_zero_valid"])

    def test_free_slot_does_not_replace_owned_high_index_and_projection_is_single_use(
        self,
    ):
        character = self.character()
        character["builds"][127] = dict(character["builds"][1])
        projected = dungeon_modulation.project(
            character,
            dict(
                instance_id=91, competitive=True, maximum_level=35, selection_revision=3
            ),
            dungeon_modulation.DEFAULT_POLICY,
        )
        self.assertEqual(projected["active_build_index"], 126)
        self.assertEqual(projected["builds"][127], character["builds"][127])
        with self.assertRaisesRegex(ValueError, "twice"):
            dungeon_modulation.project(
                projected,
                projected["dungeon_modulation"],
                dungeon_modulation.DEFAULT_POLICY,
            )

    def test_custom_policy_is_validated_and_resources_change_at_defined_thresholds(
        self,
    ):
        import copy

        policy = dungeon_modulation.DEFAULT_POLICY
        for level, ap, mp in (
            (20, 0, 0),
            (49, 0, 0),
            (50, 1, 0),
            (79, 1, 0),
            (80, 1, 1),
            (124, 1, 1),
            (125, 2, 1),
            (200, 2, 1),
        ):
            stats = dungeon_modulation.profile_stats(level, policy)
            self.assertEqual((stats[2], stats[3]), (ap, mp))
            self.assertEqual(
                (stats[1], stats[21], stats[28]), (10 * level, 4 * level, level // 2)
            )
        for change in (
            dict(version=True),
            dict(hp_per_level=-1),
            dict(resistance_divisor=0),
            dict(ap_thresholds=[50, 50]),
            dict(mp_thresholds=[True]),
            dict(extra=0),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                dungeon_modulation.validate_policy(
                    dict(copy.deepcopy(policy), **change)
                )
        self.assertEqual(
            dungeon_modulation.project(self.character(), None, policy), self.character()
        )

    def test_world_characteristics_and_actual_combat_snapshot_use_identical_profile(
        self,
    ):
        import struct
        from wakfu_server.equipment_stats import (
            effective_character,
            combat_resources,
            bonuses,
        )
        from wakfu_server.combat_state import Actor
        from wakfu_server.combat_actor_snapshot import build_player_snapshot
        from wakfu_server.wire import owned_public_characteristics

        character = effective_character(self.projected())
        resources = combat_resources(character)
        self.assertEqual(bonuses(character)["equipped_uids"], [])
        self.assertEqual(bonuses(character, build_index=1)["stats"], {})
        actor = Actor(
            31,
            0,
            (0, 0, 0),
            character["hp"],
            resources["ap"],
            resources["mp"],
            resources["initiative"],
            50,
            owner_id=9,
            controlled=True,
            max_hp=character["max_hp"],
        )
        snapshot = build_player_snapshot(
            character,
            actor,
            wp_current=resources["wp"],
            wp_maximum=resources["wp"],
            running_effects=(),
        )
        snapshot.install(actor)
        public = owned_public_characteristics(character)
        count = struct.unpack_from(">H", public)[0]
        rows = {
            row[0]: row
            for row in (
                struct.unpack_from(">Biiii", public, 2 + 17 * index)
                for index in range(count)
            )
        }
        for identity in (1, 2, 3, 9, 21, 22, 23, 24, 28, 29, 30, 31, 35):
            self.assertEqual(rows[identity][1], actor.effect_stats[identity])
        self.assertEqual(
            (actor.effective_level, actor.max_ap, actor.max_mp),
            (50, resources["ap"], resources["mp"]),
        )
        self.assertEqual(
            dungeon_modulation.effective_health_max(character), actor.max_hp
        )


from postgres_case import PostgresCase
import test_dungeon_progression as dungeon_fixture


class DungeonAutomaticProfilePostgresTests(PostgresCase):
    install_context_policy = (
        dungeon_fixture.DungeonProgressionPostgresTests.install_context_policy
    )
    player = dungeon_fixture.DungeonProgressionPostgresTests.player
    party = dungeon_fixture.DungeonProgressionPostgresTests.party
    create = dungeon_fixture.DungeonProgressionPostgresTests.create

    def setUp(self):
        super().setUp()
        self.store.clock = lambda: 2_000_000_000.0
        self.install_context_policy()
        self.members, self.party_id = self.party(2)
        self.instance_id = self.create(self.members[0])["instance_id"]
        from wakfu_server.wire import proto_field
        from wakfu_server.spells import default_deck
        from wakfu_server.health import maximum
        from wakfu_server.progression import level_xp

        self.original_builds = {}
        for member in self.members:
            identity = member["character"]["id"]
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET level=200,hp=%s,max_hp=%s,hp_damage=17 WHERE id=%s",
                    (
                        maximum(member["character"]["breed"], 200) - 17,
                        maximum(member["character"]["breed"], 200),
                        identity,
                    ),
                )
                db.execute(
                    "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                    (level_xp(200), identity),
                )
            owned = self.store.character(member["account"], identity)
            blobs = dict(
                sheet=b"".join(
                    proto_field(tag, value)
                    for tag, value in (
                        (8, 1),
                        (18, b"Personal"),
                        (24, (1 << 64) - 1),
                        (56, 1),
                        (64, 0),
                    )
                ),
                equipment=b"",
                aptitudes=b"",
                deck=default_deck(owned),
            )
            self.store.save_build(
                member["account"], member["generation"], identity, 1, blobs
            )
            character = self.store.activate_build(
                member["account"], member["generation"], identity, 1, in_fight=False
            )
            self.original_builds[identity] = character["builds"]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO dungeon_difficulty_selections(instance_id,stasis_level,competitive,competitive_max_level) VALUES(%s,2,true,50) ON CONFLICT(instance_id) DO UPDATE SET competitive=true,competitive_max_level=50",
                (self.instance_id,),
            )
            db.execute(
                "UPDATE characters SET instance_id=%s WHERE id=ANY(%s)",
                (
                    self.instance_id,
                    [member["character"]["id"] for member in self.members],
                ),
            )

    def test_all_participants_reopen_auto_profile_and_exit_restores_owned_selection_wounds(
        self,
    ):
        from wakfu_server import health_policy
        from wakfu_server.equipment_stats import bonuses, effective_character

        reopened = self.reopen()
        for member in self.members:
            identity = member["character"]["id"]
            character = reopened.character(member["account"], identity)
            self.assertEqual(
                (character["level"], character["effective_level"]), (200, 50)
            )
            self.assertEqual(
                character["dungeon_modulation"]["owned_active_build_index"], 1
            )
            maximum = dungeon_modulation.effective_health_max(character)
            self.assertEqual(
                (character["max_hp"], character["hp"]), (maximum, maximum - 17)
            )
            with self.store.connection() as db:
                persisted = db.execute(
                    "SELECT active_index FROM character_build_selection WHERE character_id=%s",
                    (identity,),
                ).fetchone()
                self.assertEqual(persisted["active_index"], 1)
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) AS count FROM character_builds WHERE character_id=%s",
                        (identity,),
                    ).fetchone()["count"],
                    1,
                )
                health_policy.reconfigure(db, character, maximum)
                db.execute(
                    "UPDATE characters SET instance_id=0 WHERE id=%s", (identity,)
                )
                restored = self.store.character(member["account"], identity, db)
                restored_max = effective_character(restored)["max_hp"]
                health_policy.reconfigure(db, restored, restored_max)
            restored = reopened.character(member["account"], identity)
            self.assertNotIn("dungeon_modulation", restored)
            self.assertEqual(
                (restored["active_build_index"], restored["effective_level"]), (1, 200)
            )
            self.assertEqual(restored["builds"], self.original_builds[identity])
            self.assertEqual(
                (restored["hp_damage"], restored["hp"]), (17, restored["max_hp"] - 17)
            )

    def test_temporary_sheet_cannot_be_persisted_activated_or_deleted(self):
        member = self.members[0]
        identity = member["character"]["id"]
        character = self.store.character(member["account"], identity)
        auto_index = character["active_build_index"]
        auto = {
            key: bytes.fromhex(value)
            for key, value in character["builds"][auto_index].items()
        }
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.store.save_build(
                member["account"], member["generation"], identity, auto_index, auto
            )
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.store.activate_build(
                member["account"], member["generation"], identity, 1, in_fight=False
            )
        with self.assertRaisesRegex(ValueError, "modulation"):
            self.store.delete_build(
                member["account"], member["generation"], identity, 1, in_fight=False
            )
        # An ordinary owned sheet can still be edited without altering selection.
        owned = {
            key: bytes.fromhex(value) for key, value in character["builds"][1].items()
        }
        updated = self.store.save_build(
            member["account"], member["generation"], identity, 1, owned
        )
        self.assertEqual(updated["active_build_index"], auto_index)
        self.assertEqual(updated["dungeon_modulation"]["owned_active_build_index"], 1)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS count FROM character_builds WHERE character_id=%s",
                    (identity,),
                ).fetchone()["count"],
                1,
            )

    def test_overcap_equipped_build_projects_real_gear_and_owned_sets_switch_in_instance(
        self,
    ):
        """Entry, set switches, combat guard and exit preserve owned gear/builds."""
        from wakfu_server import inventory_items
        from wakfu_server.builds import effective_sheet_level
        from wakfu_server.equipment_stats import bonuses, effective_character
        from wakfu_server.progression import level_xp
        from wakfu_server.wire import proto_field, proto_fields

        member = self.members[0]
        identity = member["character"]["id"]
        account, generation = member["account"], member["generation"]
        refs_and_slots = ((2026, 0), (2044, 3), (8247, 12))
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET level=129,instance_id=0 WHERE id=%s", (identity,)
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (level_xp(129), identity),
            )
        character = self.store.character(account, identity)
        owned_items = []
        for slot, (reference, _) in enumerate(refs_and_slots):
            owned_items.append(
                inventory_items.grant(
                    self.store,
                    account,
                    generation,
                    identity,
                    reference=reference,
                    quantity=1,
                    container=character["inventory_containers"][0]["uid"],
                    slot=slot,
                    allowed_references={reference},
                )
            )

        def blobs(index, level, equipped):
            sheet = b"".join(
                proto_field(tag, value)
                for tag, value in (
                    (8, index),
                    (18, f"Set {level}".encode()),
                    (24, level),
                    (56, 0),
                    (64, 0),
                )
            )
            equipment = b"".join(
                proto_field(
                    10,
                    proto_field(8, item["uid"])
                    + proto_field(16, refs_and_slots[pos][1]),
                )
                for pos, item in enumerate(owned_items)
                if pos in equipped
            )
            return dict(sheet=sheet, equipment=equipment, deck=b"", aptitudes=b"")

        # Index 1 is level 129 and owns two cap-eligible items plus one over-cap item.
        self.store.save_build(
            account, generation, identity, 1, blobs(1, 129, {0, 1, 2})
        )
        self.store.save_build(account, generation, identity, 2, blobs(2, 95, {0, 1}))
        self.store.save_build(account, generation, identity, 3, blobs(3, 65, {0}))
        self.store.save_build(account, generation, identity, 4, blobs(4, 129, set()))
        self.store.activate_build(account, generation, identity, 1, in_fight=False)
        with self.store.connection() as db:
            db.execute(
                "UPDATE dungeon_difficulty_selections SET competitive_max_level=95 WHERE instance_id=%s",
                (self.instance_id,),
            )
            db.execute(
                "UPDATE characters SET instance_id=%s WHERE id=%s",
                (self.instance_id, identity),
            )

        reopened = self.reopen()
        projected = reopened.character(account, identity)
        self.assertEqual((projected["level"], projected["effective_level"]), (129, 95))
        self.assertTrue(projected["dungeon_modulation"]["automatic"])
        virtual_index = projected["active_build_index"]
        projected_equipment = bytes.fromhex(
            projected["builds"][virtual_index]["equipment"]
        )
        projected_uids = [
            dict(proto_fields(value))[8]
            for tag, value in proto_fields(projected_equipment)
            if tag == 10
        ]
        self.assertEqual(projected_uids, [owned_items[0]["uid"], owned_items[1]["uid"]])
        self.assertEqual(dungeon_modulation.bonus_stats(projected, virtual_index), {})
        self.assertEqual(effective_sheet_level(projected, virtual_index), 95)
        projected_bonuses = bonuses(projected)
        self.assertEqual(
            projected_bonuses["equipped_uids"],
            [owned_items[0]["uid"], owned_items[1]["uid"]],
        )
        self.assertTrue(projected_bonuses["stats"] or projected_bonuses["percentages"])
        self.assertGreater(effective_character(projected)["max_hp"], 0)

        selected95 = reopened.activate_build(
            account, generation, identity, 2, in_fight=False
        )
        self.assertEqual(
            (selected95["active_build_index"], selected95["effective_level"]), (2, 95)
        )
        selected65 = reopened.activate_build(
            account, generation, identity, 3, in_fight=False
        )
        self.assertEqual(
            (selected65["active_build_index"], selected65["effective_level"]), (3, 65)
        )
        selected_original = reopened.activate_build(
            account, generation, identity, 1, in_fight=False
        )
        self.assertEqual(
            selected_original["dungeon_modulation"]["owned_active_build_index"], 1
        )
        self.assertEqual(selected_original["effective_level"], 95)
        original_projection = selected_original["builds"][
            selected_original["active_build_index"]
        ]
        original_uids = [
            dict(proto_fields(value))[8]
            for tag, value in proto_fields(
                bytes.fromhex(original_projection["equipment"])
            )
            if tag == 10
        ]
        self.assertEqual(original_uids, [owned_items[0]["uid"], owned_items[1]["uid"]])
        with self.assertRaisesRegex(ValueError, "level cap"):
            reopened.activate_build(account, generation, identity, 4, in_fight=False)
        with self.assertRaisesRegex(ValueError, "outside-combat"):
            reopened.activate_build(account, generation, identity, 2, in_fight=True)

        with self.store.connection() as db:
            db.execute("UPDATE characters SET instance_id=0 WHERE id=%s", (identity,))
        restored = reopened.character(account, identity)
        self.assertEqual(
            (restored["active_build_index"], restored["effective_level"]), (1, 129)
        )
        self.assertEqual(
            restored["builds"][1]["equipment"],
            blobs(1, 129, {0, 1, 2})["equipment"].hex(),
        )
        self.assertEqual(
            restored["builds"][2]["equipment"], blobs(2, 95, {0, 1})["equipment"].hex()
        )
        self.assertEqual(
            restored["builds"][3]["equipment"], blobs(3, 65, {0})["equipment"].hex()
        )
        self.assertEqual(
            {item["uid"] for item in restored["inventory_items"]},
            {item["uid"] for item in owned_items},
        )
