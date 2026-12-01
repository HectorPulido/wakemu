from datetime import datetime, timezone
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import ruel_hunt_npc
from wakfu_server.achievements import (
    ruel_hunts,
    ruel_red_makhar,
    source_quest_encounters,
)


class LocalRedMakharTests(unittest.TestCase):
    def setUp(self):
        self.document = next(
            doc
            for doc in source_quest_encounters.registered_documents()
            if doc["definitions"][0]["d"] == ruel_red_makhar.QUEST
        )
        self.row = self.document["bindings"][0]
        self.character = {
            "id": 7,
            "account_id": 8,
            "level": 65,
            "map_id": 527,
            "instance_id": 0,
            "x": -22,
            "y": 3,
            "z": 0,
        }
        self.state = {
            "running": [],
            "completed": [3974],
            "completion_dates": {},
            "tracking": [],
            "recent": [],
            "objectives": [],
            "variables": {"693": 4},
        }
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.store = SimpleNamespace(now=lambda: self.now)

    def test_opt_in_uses_existing_daily_fence_and_stays_out_of_rotation(self):
        now_ms = int(self.now.timestamp() * 1000)
        ordinary = ruel_hunts.load_catalog()
        self.assertNotIn(3984, {item["quest_id"] for item in ordinary})
        self.assertTrue(
            ruel_red_makhar._eligible_offer(self.state, self.character, now_ms)
        )
        for state, level in (
            (self.state, 64),
            (dict(self.state, running=[3983]), 65),
            (dict(self.state, running=[3984]), 65),
            (dict(self.state, completed=[]), 65),
            (dict(self.state, completed=[3974, 3984]), 65),
            (
                dict(
                    self.state,
                    completed=[3974, 3983],
                    completion_dates={"3983": now_ms},
                ),
                65,
            ),
        ):
            with self.subTest(
                running=state["running"], completed=state["completed"], level=level
            ):
                self.assertFalse(
                    ruel_red_makhar._eligible_offer(
                        state, dict(self.character, level=level), now_ms
                    )
                )
        with patch.object(ruel_red_makhar, "_published", return_value=None):
            self.assertFalse(
                ruel_red_makhar.offer(None, self.state, self.character, now_ms)
            )

    def test_assignment_requires_live_owner_dialogue_and_writes_only_active_objective(
        self,
    ):
        session = SimpleNamespace(
            ruel_red_makhar=(7, 8),
            node_id=4146,
            speaker_id=ruel_hunt_npc.ACTOR,
            authorize_speaker=lambda actor, node: True,
        )
        db = Mock()
        with (
            patch(
                "wakfu_server.hunter_rotation.effective_ms",
                side_effect=lambda _db, now: now,
            ),
            patch.object(ruel_hunt_npc, "_enabled", return_value=True),
            patch.object(source_quest_encounters, "_hero", return_value=False),
            patch.object(
                ruel_red_makhar.storage, "load_locked", return_value=self.state
            ),
            patch.object(
                ruel_red_makhar.storage, "record_event", return_value=True
            ) as record,
            patch.object(ruel_red_makhar.storage, "store") as save,
        ):
            for invalid in (None, SimpleNamespace(ruel_red_makhar=(9, 8))):
                with self.assertRaisesRegex(ValueError, "Speak to Ruel"):
                    ruel_red_makhar._accept(
                        db, self.store, self.character, invalid, self.row
                    )
            with self.assertRaisesRegex(ValueError, "Speak to Ruel"):
                ruel_red_makhar._accept(
                    db, self.store, dict(self.character, x=90), session, self.row
                )
            record.assert_not_called()
            packets = ruel_red_makhar._accept(
                db, self.store, self.character, session, self.row
            )
            self.assertTrue(packets)
            persisted = save.call_args.args[2]
            self.assertEqual(persisted["running"], [3984])
            self.assertEqual(persisted["tracking"], [3984])
            self.assertFalse(persisted["objectives"])
            self.assertEqual(persisted["variables"], {"693": 4})
            self.assertEqual(record.call_args.args[2], "ruel-assign:3984")
            fact = record.call_args.args[3]
            self.assertEqual((fact["owner"], fact["account"]), (7, 8))
            self.assertEqual(
                fact["source_sha256"], source_quest_encounters._source_digest(self.row)
            )

    def test_tracking_uses_exact_walked_field_and_existing_manual_combat(self):
        x, y, z = ruel_red_makhar.POSITION
        location = dict(self.character, map_id=711, x=x, y=y, z=z)
        db, groups = Mock(), Mock()
        with (
            patch.object(
                source_quest_encounters, "_eligible", return_value=None
            ) as eligible,
            patch.object(
                source_quest_encounters, "_finish_action", return_value={"target": 2768}
            ) as finish,
        ):
            for wrong in (dict(location, instance_id=1), dict(location, z=z + 1)):
                with self.assertRaises(ValueError):
                    ruel_red_makhar._track(db, self.store, groups, wrong, self.row)
            eligible.assert_not_called()
            with self.assertRaisesRegex(ValueError, "Ruel must assign"):
                ruel_red_makhar._track(db, self.store, groups, location, self.row)
            finish.assert_not_called()
            eligible.return_value = self.state, self.document["definitions"][0]
            result = ruel_red_makhar._track(db, self.store, groups, location, self.row)
            self.assertEqual(result, {"target": 2768, "manual_attack": True})
            finish.assert_called_once_with(db, self.store, groups, location, self.row)

    def test_unpublished_command_reports_unavailable_and_keeps_ruel_open(self):
        from wakfu_server.ecology_feedback import information

        dialogue = Mock()
        state = SimpleNamespace(
            loaded=True,
            environment_ticket=None,
            account_id=8,
            generation=1,
            character=self.character,
            position={axis: self.character[axis] for axis in "xyz"},
            npc_dialogue_session=dialogue,
            connection=1,
            service=2,
        )
        runtime = SimpleNamespace(
            COMBAT_GROUPS=Mock(),
            POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
            STORE=SimpleNamespace(
                connection=lambda: nullcontext(),
                character=lambda *_: self.character,
            ),
            flush_positions=Mock(),
            send=Mock(),
        )
        app = SimpleNamespace(
            state=state,
            runtime=runtime,
            environment_blocked=lambda: False,
            publish_settled_quest_packets=Mock(),
        )
        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch.object(ruel_red_makhar, "_published", return_value=None),
        ):
            ruel_red_makhar.handle(app, "!redmakhar accept")
        runtime.send.assert_called_once_with(
            1, 2, *information("The optional local Red Makhar hunt is unavailable.")
        )
        dialogue.close.assert_not_called()
        app.publish_settled_quest_packets.assert_not_called()

    def test_exact_completion_adds_native_rewards_and_counter_once(self):
        state = dict(self.state, running=[3984], tracking=[3984])
        definition = self.document["definitions"][0]
        db = Mock()
        args = db, self.store, self.character, self.row
        kwargs = {
            "event_key": "quest-source-victory:ruel-wild-estate-3984",
            "evidence": {},
        }
        with (
            patch(
                "wakfu_server.hunter_rotation.effective_ms",
                side_effect=lambda _db, now: now,
            ),
            patch.object(
                source_quest_encounters, "_eligible", return_value=(state, definition)
            ) as eligible,
            patch.object(
                ruel_red_makhar.storage, "record_event", return_value=True
            ) as record,
            patch.object(
                source_quest_encounters.mission_dependencies,
                "settle",
                return_value={"packets": [(1, b"")]},
            ) as settle,
        ):
            self.assertEqual(
                source_quest_encounters._advance(*args, **kwargs), [(1, b"")]
            )
            after, intents, objectives, completed = settle.call_args.args[4]
            self.assertEqual((objectives, completed), ([8469], [3984]))
            self.assertEqual(after["variables"], {"693": 5})
            self.assertEqual(
                [(reward["d"], reward["ckl"]) for _, reward in intents],
                [(7060, [102041]), (7099, [21001, 10])],
            )
            eligible.return_value = None
            self.assertEqual(source_quest_encounters._advance(*args, **kwargs), [])
            record.assert_called_once()
            settle.assert_called_once()
