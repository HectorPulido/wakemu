"""Public seasonal entry pays only with a committed authoritative transition."""

from unittest.mock import patch

from postgres_case import PostgresCase
from wakfu_server import seasonal_transport


class SeasonalTransportPostgresTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.account = self.store.register("seasonal-owner", "test-password")["id"]
        self.actor = self.store.create_character(self.account, "Seasonal Main")
        self.generation = self.store.begin_session(self.account, ttl=7200)
        self.store.select_character(self.account, self.generation, self.actor["id"])
        with self.store.connection() as db:
            from wakfu_server.items.account_quest_inventory import grant

            grant(db, self.account, 33075, 2)
        self.actor = self.store.character(self.account, self.actor["id"])
        self.route = dict(
            criterion="",
            item_payment=dict(reference=33075, quantity=1),
            destination=dict(map_id=146, instance_id=0, x=0, y=0, z=9),
        )

    def quantity(self):
        with self.store.connection() as db:
            row = db.execute(
                "SELECT quantity FROM account_quest_items WHERE account_id=%s AND reference=33075",
                (self.account,),
            ).fetchone()
            return row["quantity"] if row else 0

    def enter(self):
        return seasonal_transport.transition(
            self.store, self.account, self.generation, self.actor, self.route
        )

    def complete(self, actor, completed):
        from wakfu_server.achievements import storage

        with self.store.connection() as db:
            state = storage.load_locked(db, actor["id"])
            state["completed"] = completed
            storage.store(db, actor["id"], state)

    def test_owned_achievement_gate_preserves_calendar_level_and_owner(self):
        import struct

        from wakfu_server import generic_transports
        from wakfu_server import seasonal_access

        other = self.store.create_character(self.account, "Seasonal Other")
        self.complete(other, [2689])
        actor = dict(self.actor, level=51)
        expression = (
            "(" + seasonal_access.EVENT_WINDOWS[146] + ") and "
            "GetRealLevel() >= 51 and IsAchievementComplete(2689)"
        )
        with patch.object(self.store, "clock", return_value=1893456000):
            allowed = seasonal_transport.evaluator(self.store, actor)
            self.assertFalse(allowed(expression, actor, 146))
            source_actor = dict(actor, map_id=986, instance_id=0)
            for source, destination in ((27538, 2599), (27539, 2598)):
                with self.subTest(source=source, completed=False):
                    route = generic_transports.resolve(
                        source_actor,
                        struct.pack(">qiBi", source, destination, 0, 2),
                        source_allowed=lambda *_: True,
                        criterion_evaluator=allowed,
                    )
                    self.assertEqual(route["criterion"], "")
            self.complete(actor, [2689])
            self.assertFalse(allowed(expression, actor, 146))
            allowed = seasonal_transport.evaluator(self.store, actor)
            self.assertTrue(allowed(expression, actor, 146))
            for source, destination in ((27538, 2599), (27539, 2598)):
                with self.subTest(source=source, completed=True):
                    route = generic_transports.resolve(
                        source_actor,
                        struct.pack(">qiBi", source, destination, 0, 2),
                        source_allowed=lambda *_: True,
                        criterion_evaluator=allowed,
                    )
                    self.assertEqual(route["destination"]["instance_id"], 0)
            self.assertFalse(allowed(expression, dict(actor, level=50), 146))
            self.assertFalse(allowed(expression, actor, 147))
            with self.assertRaisesRegex(ValueError, "owner changed"):
                allowed(expression, other, 146)

    def test_payment_rechecks_current_achievement_and_never_uses_preview_snapshot(self):
        self.route["criterion"] = "IsAchievementComplete(2689)"
        self.complete(self.actor, [2689])
        preview = seasonal_transport.evaluator(self.store, self.actor)
        self.assertTrue(preview(self.route["criterion"], self.actor, 146))
        self.complete(self.actor, [])
        self.assertTrue(preview(self.route["criterion"], self.actor, 146))
        with patch.object(self.store, "transition_map_in_transaction") as move:
            with self.assertRaisesRegex(ValueError, "criterion is not met"):
                self.enter()
            move.assert_not_called()
        self.assertEqual(self.quantity(), 2)
        current = self.store.character(self.account, self.actor["id"])
        for key in ("map_id", "instance_id", "x", "y", "z"):
            self.assertEqual(current[key], self.actor[key])
        self.complete(self.actor, [2689])
        self.assertEqual(self.enter()["map_id"], 146)
        self.assertEqual(self.quantity(), 1)

    def test_missing_achievement_authority_rejects_before_payment_and_movement(self):
        self.route["criterion"] = "IsAchievementComplete(2689)"
        with self.store.connection() as db:
            db.execute(
                "DELETE FROM character_achievement_authority WHERE character_id=%s",
                (self.actor["id"],),
            )
        with self.assertRaisesRegex(ValueError, "authority"):
            self.enter()
        self.assertEqual(self.quantity(), 2)
        with self.store.connection() as db:
            current = db.execute(
                "SELECT map_id, instance_id, x, y, z FROM characters WHERE id=%s",
                (self.actor["id"],),
            ).fetchone()
        for key in ("map_id", "instance_id", "x", "y", "z"):
            self.assertEqual(current[key], self.actor[key])

    def test_success_and_stale_origin_replay_never_double_charge(self):
        self.assertEqual(self.enter()["map_id"], 146)
        self.assertEqual(self.quantity(), 1)
        with self.assertRaisesRegex(ValueError, "origin is desynchronized"):
            self.enter()
        self.assertEqual(self.quantity(), 1)

    def test_failed_map_transition_rolls_back_payment(self):
        with patch.object(
            self.store,
            "transition_map_in_transaction",
            side_effect=ValueError("failed map"),
        ):
            with self.assertRaisesRegex(ValueError, "failed map"):
                self.enter()
        self.assertEqual(self.quantity(), 2)
        self.assertEqual(
            self.store.character(self.account, self.actor["id"])["map_id"],
            self.actor["map_id"],
        )

    def test_paid_frigost_library_settles_native_objective_with_entry(self):
        import struct

        from wakfu_server import generic_transports, quest_inventory
        from wakfu_server.achievements import mission_toolkit

        native = generic_transports.source(507, 18284)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=507,x=%s,y=%s,z=%s WHERE id=%s",
                (native["x"], native["y"], native["z"], self.actor["id"]),
            )
            quest_inventory.grant(db, self.actor["id"], 16105, 2)
        self.actor = self.store.character(self.account, self.actor["id"])
        route = generic_transports.resolve(
            self.actor,
            struct.pack(">qiBi", 18284, 1142, 0, 2),
            source_allowed=lambda *_: True,
            allow_item_payment=True,
        )

        def enter():
            return seasonal_transport.transition_with_objectives(
                self.store, self.account, self.generation, self.actor, route
            )

        packets = [(13832, b"earned")]

        def tokens(db):
            return db.execute(
                "SELECT quantity FROM character_quest_items "
                "WHERE character_id=%s AND reference=16105",
                (self.actor["id"],),
            ).fetchone()["quantity"]

        def settle(db, store, saved, *, token, kind, reference):
            self.assertEqual((kind, reference), ("transport_entered", 1142))
            self.assertEqual(saved["map_id"], 535)
            self.assertEqual(tokens(db), 1)
            return packets

        with patch.object(
            mission_toolkit, "settle", side_effect=ValueError("failed objective")
        ):
            with self.assertRaisesRegex(ValueError, "failed objective"):
                enter()
        with self.store.connection() as db:
            self.assertEqual(tokens(db), 2)
        self.assertEqual(
            self.store.character(self.account, self.actor["id"])["map_id"], 507
        )
        with patch.object(mission_toolkit, "settle", side_effect=settle) as settled:
            saved, returned = enter()
            self.assertEqual((saved["map_id"], returned), (535, packets))
            with self.assertRaisesRegex(ValueError, "origin is desynchronized"):
                enter()
            settled.assert_called_once()
        with self.store.connection() as db:
            self.assertEqual(tokens(db), 1)

    def test_frigost_clinic_requires_current_owned_key(self):
        import struct

        from wakfu_server import generic_transports, quest_inventory
        from wakfu_server.achievements import mission_toolkit

        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=507,x=17,y=-15,z=0 WHERE id=%s",
                (self.actor["id"],),
            )

        def resolve(actor):
            return generic_transports.resolve(
                actor,
                struct.pack(">qiBi", 18255, 1136, 0, 2),
                criterion_evaluator=seasonal_transport.evaluator(self.store, actor),
                source_allowed=lambda *_: True,
                allow_item_payment=True,
            )

        self.actor = self.store.character(self.account, self.actor["id"])
        with self.assertRaisesRegex(ValueError, "criterion is not met"):
            resolve(self.actor)
        with self.store.connection() as db:
            quest_inventory.grant(db, self.actor["id"], 16102, 1)
        self.actor = self.store.character(self.account, self.actor["id"])
        self.route = resolve(self.actor)
        with self.store.connection() as db:
            db.execute(
                "DELETE FROM character_quest_items WHERE character_id=%s AND reference=16102",
                (self.actor["id"],),
            )
        with self.assertRaisesRegex(ValueError, "criterion is not met"):
            self.enter()
        with self.store.connection() as db:
            quest_inventory.grant(db, self.actor["id"], 16102, 1)
        with patch.object(mission_toolkit, "settle", return_value=[]) as settled:
            saved = self.enter()
        self.assertEqual(saved["map_id"], 533)
        self.assertEqual(saved["quest_items"], [])
        self.assertEqual(settled.call_args.kwargs["reference"], 1136)

    def test_paid_frigost_library_reentry_requires_own_arrival_and_running_followup(
        self,
    ):
        import struct

        from wakfu_server import generic_transports, quest_inventory
        from wakfu_server.achievements import mission_toolkit, storage

        owner = self.actor["id"]
        origin = dict(map_id=507, instance_id=0, x=28, y=-20, z=0)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=507,x=28,y=-20,z=0 WHERE id=%s", (owner,)
            )
        self.actor = self.store.character(self.account, owner)
        self.route = generic_transports.resolve(
            self.actor,
            struct.pack(">qiBi", 18284, 1142, 0, 2),
            source_allowed=lambda *_: True,
            allow_item_payment=True,
        )

        def progress(db, running, objectives):
            state = storage.load_locked(db, owner)
            state.update(completed=[1236], running=running, objectives=objectives)
            storage.store(db, owner, state)

        def leave(db, saved):
            self.store.transition_map_in_transaction(
                db, self.account, self.generation, owner, saved, origin
            )

        paid_receipt = dict(
            kind="transport_entered", map_id=535, reference=1142, quantity=1
        )

        def settle(db, store, saved, *, token, kind, reference):
            storage.record_event(
                db, owner, "mission-toolkit:transport_entered:1142:paid", paid_receipt
            )
            return []

        with self.store.connection() as db:
            storage.record_event(
                db,
                owner,
                "mission-toolkit:transport_entered:1142:wrong-map",
                dict(paid_receipt, map_id=533),
            )
            progress(db, [1237], [2209, 2225])
        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()
        with self.store.connection() as db:
            quest_inventory.grant(db, owner, 16105, 1)
        with patch.object(mission_toolkit, "settle", side_effect=settle):
            saved = self.enter()
        self.assertEqual(saved["map_id"], 535)
        self.assertEqual(saved["quest_items"], [])
        with self.store.connection() as db:
            leave(db, saved)
            progress(db, [], [2209, 2225])
        self.actor = self.store.character(self.account, owner)
        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()
        with patch.object(mission_toolkit, "settle", return_value=[]):
            for quest in (1237, 1244):
                with self.subTest(running=quest):
                    with self.store.connection() as db:
                        progress(db, [quest], [2209, 2225])
                    saved = self.enter()
                    self.assertEqual((saved["map_id"], saved["quest_items"]), (535, []))
                    with self.store.connection() as db:
                        leave(db, saved)

    def test_changed_level_criterion_rejects_before_payment(self):
        self.route["criterion"] = "GetRealLevel() >= 200"
        with self.assertRaisesRegex(ValueError, "criterion is not met"):
            self.enter()
        self.assertEqual(self.quantity(), 2)

    def test_paid_gallery_reentry_requires_the_owners_earned_arrival(self):
        import struct

        from wakfu_server import generic_transports, quest_inventory
        from wakfu_server.achievements import mission_toolkit, storage

        owner = self.actor["id"]
        other = self.store.create_character(self.account, "Other Gallery Visitor")
        origin = dict(map_id=1384, instance_id=0, x=-55, y=-85, z=0)
        receipt = dict(kind="transport_entered", map_id=601, reference=1259)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=1384,x=-55,y=-85,z=0 WHERE id=%s",
                (owner,),
            )
            state = storage.load_locked(db, owner)
            state.update(completed=[1419], objectives=[2609])
            storage.store(db, owner, state)
            storage.record_event(
                db, other["id"], "mission-toolkit:transport_entered:1259:other", receipt
            )
        self.actor = self.store.character(self.account, owner)
        self.route = generic_transports.resolve(
            self.actor,
            struct.pack(">qiBi", 19414, 1259, 0, 2),
            source_allowed=lambda *_: True,
            allow_item_payment=True,
        )

        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()
        with self.store.connection() as db:
            quest_inventory.grant(db, owner, 17435, 1)

        def settle(db, store, saved, *, token, kind, reference):
            self.assertEqual((kind, reference), ("transport_entered", 1259))
            self.assertEqual(saved["quest_items"], [])
            storage.record_event(
                db, owner, "mission-toolkit:transport_entered:1259:paid", receipt
            )
            return []

        with patch.object(mission_toolkit, "settle", side_effect=settle):
            saved = self.enter()
        with self.store.connection() as db:
            self.store.transition_map_in_transaction(
                db, self.account, self.generation, owner, saved, origin
            )
        self.actor = self.store.character(self.account, owner)

        with patch.object(mission_toolkit, "settle", return_value=[]):
            saved = self.enter()
        self.assertEqual(saved["map_id"], 601)
        self.assertEqual(saved["quest_items"], [])

    def test_missing_native_item_does_not_move(self):
        self.route["item_payment"]["reference"] = 15133
        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()
        self.assertEqual(self.quantity(), 2)
        self.assertEqual(
            self.store.character(self.account, self.actor["id"])["map_id"],
            self.actor["map_id"],
        )

    def test_paid_ohwymi_reentry_requires_receipt_and_running_survey(self):
        import struct

        from wakfu_server import generic_transports, quest_inventory
        from wakfu_server.achievements import mission_toolkit, storage

        owner = self.actor["id"]
        origin = dict(map_id=792, instance_id=0, x=-112, y=-42, z=-80)
        receipt = dict(kind="transport_entered", map_id=815, reference=1594)
        with self.store.connection() as db:
            self.store.transition_map_in_transaction(
                db, self.account, self.generation, owner, self.actor, origin
            )
            state = storage.load_locked(db, owner)
            state.update(completed=[1749], running=[1846], objectives=[3848])
            storage.store(db, owner, state)
        self.actor = self.store.character(self.account, owner)
        self.route = generic_transports.resolve(
            self.actor,
            struct.pack(">qiBi", 21917, 1594, 0, 2),
            source_allowed=lambda *_: True,
            allow_item_payment=True,
        )

        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()
        with self.store.connection() as db:
            quest_inventory.grant(db, owner, 18193, 1)

        def settle(db, store, saved, *, token, kind, reference):
            self.assertEqual((kind, reference), ("transport_entered", 1594))
            self.assertEqual(saved["quest_items"], [])
            storage.record_event(
                db, owner, "mission-toolkit:transport_entered:1594:paid", receipt
            )
            return []

        native_event = patch.object(mission_toolkit, "settle", side_effect=settle)
        with native_event:
            visited = self.enter()
        with self.store.connection() as db:
            self.store.transition_map_in_transaction(
                db, self.account, self.generation, owner, visited, origin
            )
        self.actor = self.store.character(self.account, owner)

        with patch.object(mission_toolkit, "settle", return_value=[]):
            visited = self.enter()
        self.assertEqual(visited["map_id"], 815)
        self.assertEqual(visited["quest_items"], [])

        with self.store.connection() as db:
            self.store.transition_map_in_transaction(
                db, self.account, self.generation, owner, visited, origin
            )
            state = storage.load_locked(db, owner)
            state["running"].remove(1846)
            state["completed"].append(1846)
            storage.store(db, owner, state)
        self.actor = self.store.character(self.account, owner)
        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()

    def test_wabbit_tunnel_reentry_uses_its_own_committed_debit(self):
        import struct

        from wakfu_server import generic_transports, quest_inventory
        from wakfu_server.achievements import mission_toolkit, storage

        owner = self.actor["id"]
        origin = dict(map_id=1390, instance_id=0, x=-33, y=-38, z=-8)
        with self.store.connection() as db:
            self.store.transition_map_in_transaction(
                db, self.account, self.generation, owner, self.actor, origin
            )
            state = storage.load_locked(db, owner)
            state.update(completed=[5168], running=[5169], objectives=[10646])
            storage.store(db, owner, state)
        self.actor = self.store.character(self.account, owner)
        self.route = generic_transports.resolve(
            self.actor,
            struct.pack(">qiBi", 19891, 1370, 0, 2),
            source_allowed=lambda *_: True,
            allow_item_payment=True,
        )

        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()
        with self.store.connection() as db:
            quest_inventory.grant(db, owner, 17538, 1)
        with patch.object(mission_toolkit, "settle", return_value=[]):
            visited = self.enter()
            self.assertEqual(visited["map_id"], 591)
            self.assertEqual(quest_inventory.quantity(visited, [17538]), 0)
            with self.store.connection() as db:
                self.store.transition_map_in_transaction(
                    db, self.account, self.generation, owner, visited, origin
                )
            self.actor = self.store.character(self.account, owner)
            visited = self.enter()
        self.assertEqual(visited["map_id"], 591)
        self.assertEqual(quest_inventory.quantity(visited, [17538]), 0)
        with self.store.connection() as db:
            row = db.execute(
                "SELECT payload FROM character_achievement_events "
                "WHERE character_id=%s AND event_key='paid-public-story:1249:1370'",
                (owner,),
            ).fetchone()
        self.assertEqual(row["payload"], {"source": [1390, 19891, 1370, 591, 17538, 1]})

    def test_bilbyza_show_admission_survives_return_after_one_ticket(self):
        import struct

        from wakfu_server import exploration_secrets, generic_transports
        from wakfu_server.intergame_codec import varint
        from wakfu_server.items.account_quest_inventory import grant, payment

        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=458,x=2,y=-251,z=84 WHERE id=%s",
                (self.actor["id"],),
            )
        self.actor = self.store.character(self.account, self.actor["id"])
        self.route = generic_transports.resolve(
            self.actor,
            struct.pack(">qiBi", 18986, 1194, 0, 2),
            source_allowed=lambda *_: True,
            allow_item_payment=True,
        )

        def admission_count():
            with self.store.connection() as db:
                return db.execute(
                    "SELECT count(*) AS n FROM paid_public_transport_admissions "
                    "WHERE account_id=%s",
                    (self.account,),
                ).fetchone()["n"]

        with self.assertRaisesRegex(ValueError, "entrance item"):
            self.enter()
        self.assertEqual(admission_count(), 0)
        with self.store.connection() as db:
            grant(db, self.account, 16834, 1)
        with patch.object(
            self.store,
            "transition_map_in_transaction",
            side_effect=ValueError("failed map"),
        ):
            with self.assertRaisesRegex(ValueError, "failed map"):
                self.enter()
        self.assertEqual(admission_count(), 0)
        with self.store.connection() as db:
            self.assertIsNotNone(payment(db, self.account, 16834, 1))

        arrived = self.enter()
        self.assertEqual(arrived["map_id"], 553)
        with self.store.connection() as db:
            self.assertIsNone(payment(db, self.account, 16834, 1))
            self.assertEqual(
                seasonal_transport.paid_passes(db, self.account, 458), {16834: 1}
            )
            self.assertEqual(
                seasonal_transport.paid_passes(db, self.account + 1, 458), {}
            )
            self.assertEqual(seasonal_transport.paid_passes(db, self.account, 553), {})
            with db.transaction(force_rollback=True):
                db.execute(
                    "UPDATE paid_public_transport_admissions SET destination_map_id=554 "
                    "WHERE account_id=%s AND source_map_id=458",
                    (self.account,),
                )
                self.assertEqual(
                    seasonal_transport.paid_passes(db, self.account, 458), {}
                )
            self.store.transition_map_in_transaction(
                db,
                self.account,
                self.generation,
                self.actor["id"],
                arrived,
                dict(map_id=458, instance_id=0, x=2, y=-251, z=84),
            )
            opcode, body = exploration_secrets.account_packet(
                db, self.account, admission_map=458
            )
            self.assertEqual(opcode, 13873)
            item = b"\x08" + varint(16834) + b"\x10\x01"
            self.assertEqual(body[12:].count(b"\x0a" + varint(len(item)) + item), 1)
            self.assertIsNone(payment(db, self.account, 16834, 1))
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM inventory_items WHERE character_id=%s AND reference=16834",
                    (self.actor["id"],),
                ).fetchone()
            )
        self.assertEqual(self.enter()["map_id"], 553)
        self.assertEqual(admission_count(), 1)

    def test_normal_grant_routes_account_items_without_physical_bag_units(self):
        from wakfu_server.inventory_items import grant, insertion

        item = grant(
            self.store,
            self.account,
            self.generation,
            self.actor["id"],
            reference=33075,
            quantity=1,
            container=0,
            slot=0,
            allowed_references={33075},
        )
        self.assertEqual(self.quantity(), 3)
        self.assertEqual(insertion(item)[0], 13873)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM inventory_items WHERE character_id=%s AND reference=33075",
                    (self.actor["id"],),
                ).fetchone()["n"],
                0,
            )

    def test_console_can_grant_account_and_personal_quest_items(self):
        from wakfu_server.test_console import execute
        from wakfu_server.command_permissions import set_admin
        from wakfu_server.combat_groups import Groups

        set_admin(self.store, self.account, True, operator="test", reason="fixture")
        result = execute(
            self.store,
            Groups(),
            self.account,
            self.generation,
            self.actor,
            "!item 33075 1",
        )
        self.assertEqual(self.quantity(), 3)
        self.assertTrue(result["item"]["account_quest_item"])
        self.assertIn(13873, [opcode for opcode, _ in result["packets"]])
        result = execute(
            self.store,
            Groups(),
            self.account,
            self.generation,
            self.actor,
            "!item 20389 1",
        )
        self.assertEqual(result["character"]["quest_items"][0]["reference"], 20389)
        self.assertIn(13879, [opcode for opcode, _ in result["packets"]])
