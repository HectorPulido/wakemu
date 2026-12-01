"""Timed memorials keep their owner, position and native deadline."""

from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import native_generic_rewards, pandalucia_library
from wakfu_server.achievements import storage


class NativeGenericRewardOccupationTests(unittest.TestCase):
    def test_wild_beach_inspections_require_the_owners_six_second_action(self):
        service = native_generic_rewards
        cases = (
            (27557, 2798, 3280, 6900),
            (27584, 2802, 3281, 6905),
            (27645, 2806, 3282, 6909),
        )
        for object_id, effect_id, quest_id, objective_id in cases:
            with self.subTest(source=object_id):
                action = service._timed_quest_action(1118, object_id)
                self.assertEqual(action.quest_id, quest_id)
                self.assertEqual(action.objective_id, objective_id)
                effects = [(effect_id, 1, ["true"])]
                self.assertTrue(
                    service.timed_fixed_source(1118, object_id, 6000, effects)
                )
                self.assertFalse(
                    service.timed_fixed_source(1118, object_id, 5999, effects)
                )
                self.assertFalse(
                    service.timed_fixed_source(1119, object_id, 6000, effects)
                )
                owner = dict(id=7, map_id=1118, instance_id=0)
                progress = dict(running=[], objectives=[])
                with patch.object(storage, "load_locked", return_value=progress):
                    with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                        service._timed_stage_ready(None, owner, object_id, "lease")
                    progress["running"] = [quest_id]
                    service._timed_stage_ready(None, owner, object_id, "lease")
                    with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                        service._timed_stage_ready(
                            None, dict(owner, instance_id=10), object_id, "lease"
                        )
                    progress["objectives"] = [objective_id]
                    with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                        service._timed_stage_ready(None, owner, object_id, "lease")

    def test_void_spiral_inspections_require_the_original_hold_and_visual_lanes(self):
        service = native_generic_rewards
        for object_id, descriptor, group, action, goal, effects in (
            (33180, 1466, 1810, 1861, 10215, [(3325, 1, ["false"]), (3326, 1, [])]),
            (33181, 1467, 1809, 1860, 10216, [(3323, 1, ["false"]), (3324, 1, [])]),
        ):
            with self.subTest(pillar=object_id):
                identity = service.void_pillar_action(1309, object_id, descriptor)
                self.assertIsNone(
                    service.void_pillar_action(1309, object_id, descriptor + 1)
                )
                self.assertEqual(identity[:2], (group, action))
                inspection = identity[2]
                self.assertEqual(
                    (inspection.wire_action, inspection.objective_id), (1, goal)
                )
                self.assertEqual(inspection.effects, effects)
                self.assertTrue(
                    service.timed_fixed_source(1309, object_id, 5000, effects)
                )
                self.assertFalse(
                    service.timed_fixed_source(1309, object_id, 5000, effects[:1])
                )
                self.assertFalse(
                    service.timed_fixed_source(1309, object_id, 4999, effects)
                )

    def test_pandalucia_library_settles_only_the_book_selected_for_the_full_hold(self):
        service = native_generic_rewards
        store, db = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        owner = dict(id=7, account_id=2, map_id=516, instance_id=17, x=7, y=-361, z=0)
        store.character.return_value = owner
        start = datetime(2026, 11, 25, tzinfo=timezone.utc)
        store.now.return_value = start
        progress = dict(running=[4661], completed=[], objectives=[])
        rule = dict(
            policy_id=100,
            map_id=516,
            descriptor_id=1406,
            object_id=31934,
            wire_action=0,
            action_criterion="",
            group_cog=3000,
            group_cod=0,
            group_coe=0,
            lifecycle_mode="NATIVE_INVENTORY_GUARD",
            approaches=[[7, -361, 0]],
            effects=[
                dict(
                    effect_reference=reference,
                    effect_type=kind,
                    parameters=parameters,
                    criterion="",
                )
                for reference, kind, parameters in pandalucia_library.EFFECTS
            ],
        )
        receipts = {}
        tower_member = False

        def record_event(_db, _owner, key, payload):
            if key in receipts:
                return False
            receipts[key] = payload
            return True

        def execute(query, args=()):
            if "FROM dungeon_instances" in query:
                self.assertEqual(args, (17, 7, "lease", "native_dungeon_10"))
                return Mock(fetchone=lambda: {"member": True} if tower_member else None)
            payload = (
                receipts.get(args[1])
                if "character_achievement_events" in query
                else None
            )
            return Mock(fetchone=lambda: {"payload": payload} if payload else None)

        db.execute.side_effect = execute

        def begin(book):
            return service.begin_operation(
                store,
                2,
                "lease",
                owner,
                struct.pack(">qHH", 31934, book, 0),
                loaded=True,
                blocked=False,
            )

        def claim(book, ticket):
            return service.claim(
                store,
                2,
                "lease",
                owner,
                struct.pack(">qHH", 31934, book, 0),
                loaded=True,
                operation_ticket=ticket,
            )

        with ExitStack() as stack:
            for mocked in (
                patch.object(service, "_rule", return_value=rule),
                patch.object(service, "_source"),
                patch.object(service, "external_quest_scripts", return_value=set()),
                patch("wakfu_server.paid_containers._leased_owner"),
                patch("wakfu_server.simple_item_actions._idle"),
                patch(
                    "wakfu_server.dungeon_optional_votes.reward_scope",
                    return_value=None,
                ),
                patch(
                    "wakfu_server.achievements.chest_scripts.packets",
                    side_effect=lambda rule, *_args, **_kwargs: [
                        (script["effect_reference"], b"") for script in rule["scripts"]
                    ],
                ),
                patch.object(storage, "load_locked", return_value=progress),
                patch.object(storage, "record_event", side_effect=record_event),
            ):
                stack.enter_context(mocked)
            settle = stack.enter_context(
                patch(
                    "wakfu_server.achievements.mission_toolkit.settle", return_value=[]
                )
            )
            with self.assertRaises(ValueError):
                begin(1)
            progress["objectives"].append(9582)
            with self.assertRaisesRegex(ValueError, "unfinished tower objective"):
                begin(1)
            tower_member = True
            wrong = begin(1)
            store.now.return_value = start + timedelta(milliseconds=2999)
            with self.assertRaisesRegex(ValueError, "original occupation"):
                claim(1, wrong)
            store.now.return_value = start + timedelta(seconds=3)
            with self.assertRaisesRegex(ValueError, "original occupation"):
                claim(2, wrong)
            self.assertEqual(claim(1, wrong)["visual_packets"], [(3202, b"")])
            settle.assert_not_called()
            correct = begin(2)
            store.now.return_value = start + timedelta(seconds=6)
            self.assertEqual(claim(2, correct)["visual_packets"], [(3206, b"")])
            with self.assertRaisesRegex(ValueError, "already completed"):
                claim(2, correct)
            settle.assert_called_once()
            self.assertEqual(
                settle.call_args.args[-2:], ("generic_action_completed", 31934)
            )

    def test_memorial_requires_arrival_and_unchanged_pose_until_deadline(self):
        service = native_generic_rewards
        store, db = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        owner = dict(id=7, account_id=2, map_id=507, instance_id=0, x=18, y=10, z=0)
        current = dict(owner)
        store.character.side_effect = lambda *_: dict(current)
        started = datetime(2026, 11, 23, tzinfo=timezone.utc)
        store.now.return_value = started
        progress = dict(running=[3095], completed=[], objectives=[])
        body = struct.pack(">qHH", 27670, 0, 0)
        rule = dict(
            policy_id=100,
            map_id=507,
            object_id=27670,
            descriptor_id=1164,
            wire_action=0,
            group_cog=2000,
            group_cod=0,
            group_coe=0,
            action_criterion="True",
            lifecycle_mode="ONCE_PER_CHARACTER_RECONSTRUCTED",
            approaches=[[18, 10, 0], [17, 9, 1]],
            effects=[
                dict(
                    effect_reference=2820,
                    effect_type=12,
                    item_reference=21602,
                    item_quantity=1,
                    parameters=["21602", "1"],
                    criterion="True",
                )
            ],
        )
        receipts = {}

        def record_event(_db, _owner, key, payload):
            if key in receipts:
                return False
            receipts[key] = dict(payload)
            return True

        def execute(query, args=()):
            payload = (
                receipts.get(args[1])
                if "character_achievement_events" in query
                else None
            )
            return Mock(fetchone=lambda: {"payload": payload} if payload else None)

        db.execute.side_effect = execute

        def begin():
            return service.begin_operation(
                store, 2, "lease", current, body, loaded=True, blocked=False
            )

        def claim(ticket):
            return service.claim(
                store, 2, "lease", current, body, loaded=True, operation_ticket=ticket
            )

        grants = Mock(return_value=[])
        settle = Mock(return_value=[])
        patches = (
            patch.object(service, "_rule", return_value=rule),
            patch.object(service, "_source"),
            patch.object(service, "external_quest_scripts", return_value=set()),
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch(
                "wakfu_server.dungeon_optional_votes.reward_scope", return_value=None
            ),
            patch("wakfu_server.achievements.chest_scripts.packets", return_value=[]),
            patch("wakfu_server.dungeon_criteria.evaluate", return_value=True),
            patch.object(storage, "load_locked", return_value=progress),
            patch.object(storage, "record_event", side_effect=record_event),
            patch("wakfu_server.achievements.rewards._item", grants),
            patch("wakfu_server.achievements.mission_toolkit.settle", settle),
        )
        with ExitStack() as stack:
            for mocked in patches:
                stack.enter_context(mocked)
            with self.assertRaisesRegex(ValueError, "village arrival"):
                begin()
            progress["objectives"].append(6932)
            ticket = begin()
            self.assertEqual(ticket["due_ms"], int(started.timestamp() * 1000) + 2000)
            for rejected in (None, ticket):
                store.now.return_value = started + timedelta(milliseconds=1999)
                with self.assertRaisesRegex(ValueError, "original occupation"):
                    claim(rejected)
            store.now.return_value = started + timedelta(seconds=2)
            current.update(x=17, y=9, z=1)
            with self.assertRaisesRegex(ValueError, "original occupation"):
                claim(ticket)
            grants.assert_not_called()
            settle.assert_not_called()
            current.update(owner)
            self.assertEqual(
                claim(ticket)["granted"],
                [dict(effect_reference=2820, reference=21602, quantity=1)],
            )
            with self.assertRaisesRegex(ValueError, "already completed"):
                claim(ticket)
        self.assertEqual(grants.call_count, 1)
        self.assertEqual(grants.call_args.args[-2:], (21602, 1))
        self.assertEqual(settle.call_count, 1)
        self.assertEqual(settle.call_args.args[-2:], ("generic_item_acquired", 27670))
        self.assertEqual(settle.call_args.kwargs["quantity"], 1)

    def test_pandalucia_trap_only_credits_the_completed_native_occupation(self):
        service = native_generic_rewards
        store, db = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        owner = dict(
            id=7,
            account_id=2,
            map_id=1252,
            instance_id=0,
            x=57,
            y=-84,
            z=-80,
            level=141,
        )
        store.character.return_value = owner
        start = datetime(2026, 11, 25, tzinfo=timezone.utc)
        store.now.return_value = start
        progress = dict(running=[4663], completed=[], objectives=[])
        body = struct.pack(">qHH", 32069, 0, 0)
        criterion = (
            "IsAchievementRunning(4663)\r\n"
            "and IsAchievementObjectiveComplete(9600)\r\n"
            "and not IsAchievementObjectiveComplete(9602)"
        )
        rule = dict(
            policy_id=100,
            map_id=1252,
            object_id=32069,
            descriptor_id=1408,
            wire_action=0,
            group_cog=5000,
            group_cod=0,
            group_coe=0,
            action_criterion="",
            lifecycle_mode="NATIVE_INVENTORY_GUARD",
            approaches=[[57, -84, -80]],
            effects=[
                dict(
                    effect_reference=3208,
                    effect_type=1,
                    parameters=[],
                    criterion=criterion,
                )
            ],
        )
        self.assertTrue(
            service.timed_fixed_source(
                1252, 32068, 5000, [(3207, 1, []), (3211, 1, [])]
            )
        )
        self.assertFalse(service.timed_fixed_source(1252, 32068, 5000, [(3211, 1, [])]))
        self.assertFalse(service.timed_fixed_source(1252, 32069, 5000, [(3209, 1, [])]))
        self.assertTrue(
            service.timed_fixed_source(1252, 32122, 5000, [(3223, 1, ["true"])])
        )
        for invalid in (
            dict(rule, group_cog=0),
            dict(rule, effects=[dict(rule["effects"][0], criterion="")]),
        ):
            with self.assertRaisesRegex(ValueError, "native quest stage"):
                service._timed(invalid)

        receipts = {}

        def record_event(_db, _owner, key, payload):
            if key in receipts:
                return False
            receipts[key] = dict(payload)
            return True

        def execute(query, args=()):
            payload = (
                receipts.get(args[1])
                if "character_achievement_events" in query
                else None
            )
            return Mock(fetchone=lambda: {"payload": payload} if payload else None)

        db.execute.side_effect = execute

        def begin():
            return service.begin_operation(
                store, 2, "lease", owner, body, loaded=True, blocked=False
            )

        def claim(ticket):
            return service.claim(
                store, 2, "lease", owner, body, loaded=True, operation_ticket=ticket
            )

        grants = Mock(return_value=[])
        settle = Mock(return_value=[])
        patches = (
            patch.object(service, "_rule", return_value=rule),
            patch.object(service, "_source"),
            patch.object(service, "external_quest_scripts", return_value=set()),
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch(
                "wakfu_server.dungeon_optional_votes.reward_scope", return_value=None
            ),
            patch(
                "wakfu_server.achievements.chest_scripts.packets",
                return_value=[(3208, b"")],
            ),
            patch.object(storage, "load_locked", return_value=progress),
            patch.object(storage, "record_event", side_effect=record_event),
            patch("wakfu_server.achievements.rewards._item", grants),
            patch("wakfu_server.achievements.mission_toolkit.settle", settle),
        )
        with ExitStack() as stack:
            for mocked in patches:
                stack.enter_context(mocked)
            with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                begin()
            progress["objectives"].append(9600)
            ticket = begin()
            self.assertEqual(ticket["due_ms"], int(start.timestamp() * 1000) + 5000)
            store.now.return_value = start + timedelta(milliseconds=4999)
            with self.assertRaisesRegex(ValueError, "original occupation"):
                claim(ticket)
            settle.assert_not_called()
            store.now.return_value = start + timedelta(milliseconds=5000)
            self.assertEqual(claim(ticket)["visual_packets"], [(3208, b"")])
            with self.assertRaisesRegex(ValueError, "already completed"):
                claim(ticket)
            missing_visual = begin()
            store.now.return_value = start + timedelta(seconds=10)
            with patch(
                "wakfu_server.achievements.chest_scripts.packets", return_value=[]
            ):
                self.assertEqual(claim(missing_visual)["visual_packets"], [])
            progress["objectives"].append(9602)
            with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                begin()
        grants.assert_not_called()
        settle.assert_called_once()
        self.assertEqual(
            settle.call_args.args[-2:], ("generic_action_completed", 32069)
        )
