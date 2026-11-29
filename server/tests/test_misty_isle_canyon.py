import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from struct import pack
from unittest import TestCase
from unittest.mock import MagicMock, patch

from tools.install_quest_interactions import validate_manifest
from wakfu_server import misty_isle_canyon as canyon
from wakfu_server import native_catalog, owned_story_generic_entry, world_static
from wakfu_server.achievements import mission_progress, mission_toolkit_contract
from wakfu_server.achievements import mission_toolkit_planner
from wakfu_server.achievements import source_quest_encounters
from wakfu_server.combat_geometry import published_geometry, reachable


class MistyIsleCanyonTest(TestCase):
    @classmethod
    def setUpClass(cls):
        sources = Path(__file__).resolve().parents[1] / "wakfu_server/achievements"
        profile = json.loads(
            (sources / "mission_profiles/misty-isle-canyon-opening.json").read_text()
        )
        dig = json.loads(
            (sources / "quest_interactions/misty-isle-canyon-dig-5343.json").read_text()
        )
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            rows = db.execute(
                "SELECT definition_id,revision,data FROM native_quest_metadata_definitions "
                "WHERE definition_id IN (5332,5343) AND revision=(SELECT revision "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1)"
            ).fetchall()
        cls.definitions = {row["definition_id"]: row["data"]["native"] for row in rows}
        cls.inspections = validate_manifest(dig, rows[0]["revision"])
        cls.profile = mission_toolkit_contract.validate(profile, cls.definitions)

    def test_native_inspection_contacts_share_an_objective_and_require_the_report(self):
        geometry = published_geometry(1421)
        floor = reachable((0, 0, 0), geometry.cells, geometry.outgoing)
        camp = published_geometry(1401)
        camp_floor = reachable((-137, -154, 12), camp.cells, camp.outgoing)
        self.assertLessEqual(canyon.WORK_AREA, camp_floor)
        sources = {row["id"]: row for row in world_static.objects(1421)}
        actor = dict(id=7, map_id=1421, instance_id=0, level=230)
        state = dict(
            running=[5343],
            completed=[5332],
            objectives=sorted(canyon.ALL_DELIVERIES),
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        for rule in self.inspections:
            with self.subTest(object_id=rule["object_id"]):
                coords = rule["approach_cells"]
                poses = [coords[i : i + 3] for i in range(0, len(coords), 3)]
                native = owned_story_generic_entry.validate_approaches(
                    sources[rule["object_id"]], poses
                )
                self.assertLessEqual(native, floor)
                interaction = world_static.interaction(
                    actor, pack(">qHH", rule["object_id"], 0, 0)
                )
                self.assertEqual(interaction["type"], rule["object_type"])
                self.assertEqual(rule["objective_id"], 11304)
                with self.assertRaisesRegex(ValueError, "prerequisite"):
                    mission_progress.advance_objective(
                        state,
                        self.definitions[5343],
                        11304,
                        character=actor,
                        store=None,
                        now_ms=1,
                    )
        state["objectives"].append(11303)
        observed, _, added, _ = mission_progress.advance_objective(
            state, self.definitions[5343], 11304, character=actor, store=None, now_ms=1
        )
        self.assertEqual(added, [11304])
        self.assertIn(11304, observed["objectives"])
        self.assertNotIn(11340, observed["objectives"])

    def test_camp_offer_inventory_debits_and_check_in_use_native_order(self):
        owner = dict(
            id=7,
            account_id=9,
            map_id=1401,
            instance_id=0,
            x=-126,
            y=-100,
            z=12,
            level=229,
        )
        store = MagicMock()
        store.character.return_value = owner
        state = dict(
            running=[],
            completed=[],
            objectives=[],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        ledger = dict.fromkeys((31819, 31766, 31824, 31827), 25)

        def plan(_db, _store, actor, _token, kind, event):
            after, _, added, _ = mission_toolkit_planner.plan(
                state,
                self.definitions,
                self.profile,
                dict(kind=kind, reference=event, quantity=1),
                character=actor,
                store=None,
                now_ms=1,
            )
            state.update(after)
            return added

        def pay(_db, _store, actor, rule):
            reference, quantity = rule["group_cod"], rule["group_coe"]
            if ledger[reference] < quantity:
                raise ValueError("Not enough items")
            ledger[reference] -= quantity
            return actor, [], [{"consumed": quantity}]

        def receive(command, **changes):
            return canyon.receive(
                store,
                9,
                "selected",
                dict(owner, **changes),
                command,
                loaded=True,
                blocked=False,
            )

        with (
            patch.object(canyon, "_idle"),
            patch.object(canyon, "_payment", side_effect=pay) as payment,
            patch.object(canyon.storage, "load_locked", return_value=state),
            patch.object(canyon.storage, "record_event", return_value=True) as receipt,
            patch.object(canyon.mission_toolkit, "settle", side_effect=plan),
        ):
            with self.assertRaisesRegex(ValueError, "headquarters"):
                receive("!supplies start")
            state["completed"].append(5332)
            with self.assertRaisesRegex(ValueError, "level 230"):
                receive("!supplies start")
            owner["level"] = 230
            with self.assertRaisesRegex(ValueError, "camp"):
                receive("!supplies start", x=-125, y=-101)
            self.assertFalse(receive("!supplies deliver 1")[0])
            payment.assert_not_called()
            receive("!supplies start")
            self.assertIn(5343, state["running"])
            with self.assertRaisesRegex(ValueError, "four material lists"):
                receive("!supplies report")
            ledger[31819] = 24
            with self.assertRaisesRegex(ValueError, "Not enough items"):
                receive("!supplies deliver 1")
            self.assertNotIn(11062, state["objectives"])
            ledger[31819] = 25
            for number, objective in (
                ("2", 11074),
                ("4", 11076),
                ("3", 11075),
                ("1", 11062),
            ):
                self.assertEqual(receive(f"!supplies deliver {number}")[0], [objective])
                self.assertFalse(receive(f"!supplies deliver {number}")[0])
            self.assertEqual(payment.call_count, 5)
            self.assertEqual(ledger, {31819: 0, 31766: 15, 31824: 10, 31827: 10})
            self.assertEqual(receive("!supplies report")[0], [11303])
            self.assertFalse(receive("!supplies report")[0])
            self.assertNotIn(11304, state["objectives"])
            self.assertEqual(receipt.call_count, 6)

            with self.assertRaisesRegex(ValueError, "Finish the excavation"):
                receive("!supplies close")
            owner.update(map_id=1421, x=-1, y=-21, z=0)
            self.assertFalse(receive("!supplies report")[0])
            state["objectives"].append(11304)
            self.assertEqual(receive("!supplies report")[0], [11340])
            self.assertFalse(receive("!supplies report")[0])
            state["objectives"].append(11305)
            with self.assertRaisesRegex(ValueError, "at this marker"):
                receive("!supplies close")
            owner.update(map_id=1401, x=-126, y=-100, z=12)
            self.assertEqual(receive("!supplies close")[0], [11306])
            self.assertIn(5343, state["completed"])
            self.assertFalse(receive("!supplies close")[0])
            self.assertEqual(receipt.call_count, 8)

    def test_native_excavation_uses_five_seconds_and_keeps_the_held_pick(self):
        source = source_quest_encounters
        actor = dict(
            id=7,
            account_id=9,
            map_id=1421,
            instance_id=0,
            level=230,
            x=-1,
            y=-21,
            z=0,
            inventory_items=[],
        )
        state = dict(
            running=[5343],
            completed=[5332],
            objectives=[11304, 11340],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        native = self.definitions[5343]
        groups, store = MagicMock(), MagicMock()
        store.character.return_value = actor
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        store.now.return_value = now
        db = store.connection.return_value.__enter__.return_value
        events = {}

        def query(sql, operands):
            result = MagicMock()
            if "native_quest_metadata_definitions" in sql:
                result.fetchone.return_value = {"data": {"native": native}}
            elif "character_achievement_events" in sql and operands[-1] in events:
                result.fetchone.return_value = {"payload": events[operands[-1]]}
            else:
                result.fetchone.return_value = None
            return result

        def record(_db, _owner, key, value):
            events[key] = value
            return True

        db.execute.side_effect = query
        body = pack(">qHH", 35153, 1, 0)
        self.assertTrue(source.recognizes(1421, body))
        self.assertFalse(source.recognizes(1421, pack(">qHH", 35153, 0, 0)))

        def interact():
            return source.interact(
                store,
                groups,
                9,
                "selected",
                actor,
                body,
                loaded=True,
                blocked=False,
            )

        def complete(ticket):
            return source.complete_operation(
                store,
                groups,
                9,
                "selected",
                actor,
                ticket,
                loaded=True,
                blocked=False,
            )

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch.object(source, "_owner"),
            patch.object(source, "_publication", return_value=True),
            patch.object(source.storage, "load_locked", return_value=state),
            patch.object(source.storage, "record_event", side_effect=record),
            patch.object(source, "_advance", return_value=[11305]) as grant,
            patch("wakfu_server.native_generic_rewards._payment") as payment,
        ):
            self.assertNotIn("ticket", interact())
            pick = {"uid": 46, "reference": 10611, "quantity": 1}
            actor["inventory_items"] = [pick]
            ticket = interact()["ticket"]
            self.assertEqual(ticket["due_ms"], int(now.timestamp() * 1000) + 5000)
            store.now.return_value = now + timedelta(milliseconds=4999)
            self.assertEqual(complete(ticket)["ticket"], ticket)
            grant.assert_not_called()
            store.now.return_value = now + timedelta(seconds=5)
            actor["inventory_items"] = []
            self.assertFalse(complete(ticket)["packets"])
            grant.assert_not_called()
            actor["inventory_items"] = [pick]
            ticket = interact()["ticket"]
            store.now.return_value = now + timedelta(seconds=10)
            self.assertEqual(complete(ticket)["packets"], [11305])
            self.assertFalse(complete(ticket)["packets"])
            grant.assert_called_once()
            payment.assert_not_called()
            self.assertEqual(actor["inventory_items"], [pick])
