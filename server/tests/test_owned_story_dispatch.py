"""Dispatcher hooks keep optional companion rescue separate from room receipts."""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import owned_companion_rescue
from wakfu_server.application import owned_story_dispatch
from wakfu_server import owned_story_controller
from wakfu_server import owned_story_mechanics


PROFILE = (
    Path(__file__).parents[1]
    / "wakfu_server/maps/owned_story_profiles/astrub-temple-887.json"
)


class OwnedStoryDispatchTests(unittest.TestCase):
    def test_temple_zone_boundary_packets_do_not_settle_or_show_an_error(self):
        selected = json.loads(PROFILE.read_text())
        character = dict(
            id=7, account_id=3, map_id=887, instance_id=99, x=0, y=-64, z=13
        )
        store = SimpleNamespace(
            connection=lambda: nullcontext(object()),
            character=lambda *_: character,
            now=lambda: datetime(2026, 11, 17, tzinfo=timezone.utc),
        )

        def activate(object_id, action, parameter=0):
            return owned_story_dispatch.interact(
                store,
                3,
                "lease",
                character,
                struct.pack(">qHH", object_id, action, parameter),
                loaded=True,
                blocked=False,
            )

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, set())
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(owned_story_controller, "interact") as settle,
            patch.object(owned_story_controller, "on_zone_trigger") as trigger,
            patch.object(owned_companion_rescue, "admit", return_value=[]),
        ):
            for action in (9, 10):
                self.assertIsNone(activate(23540, action))
            for request in ((23540, 10, 1), (23540, 0, 0), (23583, 9, 0)):
                with self.subTest(request=request):
                    with self.assertRaisesRegex(
                        ValueError, "no unique native descriptor"
                    ):
                        activate(*request)
            settle.assert_not_called()
            trigger.assert_not_called()

    def test_nileza_chest_reaches_the_published_generic_reward_handler(self):
        configuration = {
            "topology": {"owned_story_controller": {"id": "frigost-nileza-vault"}},
        }
        state = SimpleNamespace(
            opcode=12870,
            character={"map_id": 524, "instance_id": 99},
            body=struct.pack(">qHH", 18088, 0, 0),
            connection=SimpleNamespace(),
        )
        runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=lambda: nullcontext(object())),
        )
        session = SimpleNamespace(state=state, runtime=runtime)
        with patch.object(
            owned_story_dispatch, "_configuration", return_value=configuration
        ):
            self.assertFalse(owned_story_dispatch.handle_interaction(session))

    def test_literal_prison_door_requires_native_open_victory_and_key(self):
        from wakfu_server import world_static
        from wakfu_server.achievements import storage

        profiles = PROFILE.parent
        selected = json.loads((profiles / "whisper-prison-1299.json").read_text())
        native = json.loads(
            (profiles / "whisper-prison-1299.native.v1.json").read_text()
        )
        character = dict(
            id=7,
            account_id=3,
            map_id=1299,
            instance_id=99,
            x=-15,
            y=0,
            z=0,
            inventory_items=[],
        )
        completed = {"prison-arrival"}
        db = object()
        store = SimpleNamespace(
            connection=lambda: nullcontext(db),
            character=lambda *_: character,
            now=lambda: datetime(2026, 11, 17, tzinfo=timezone.utc),
        )

        def activate(action):
            return owned_story_dispatch.interact(
                store,
                3,
                "lease",
                character,
                struct.pack(">qHH", 16328, action, 0),
                loaded=True,
                blocked=False,
            )

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, completed)
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(world_static, "objects", return_value=native["objects"]),
            patch.object(owned_story_mechanics, "sources", return_value=native),
            patch.object(storage, "record_event", return_value=True) as receipt,
        ):
            result = activate(17)
            self.assertFalse(result["applied"])
            self.assertEqual(
                result["packets"],
                [
                    (13411, struct.pack(">BiiB", 0, 11274, 1450, 0)),
                ],
            )

            character["quest_items"] = [
                dict(character_id=7, reference=14553, quantity=1)
            ]
            with self.assertRaisesRegex(ValueError, "Complete the current room"):
                activate(17)
            receipt.assert_not_called()

            completed.add("prison-general-victory")
            with self.assertRaises(ValueError):
                activate(18)
            self.assertTrue(activate(17)["applied"])
            receipt.assert_called_once()
            self.assertEqual(
                receipt.call_args.args[2],
                "owned-story:whisper-prison-1299:99:prison-door-open",
            )
            self.assertEqual(character["quest_items"][0]["quantity"], 1)

    def test_school_dresser_uses_verified_clue_descriptor_and_qualifies_room_start(
        self,
    ):
        selected = json.loads(
            (
                Path(__file__).parents[1]
                / "wakfu_server/maps/owned_story_profiles/huppermage-store-1024.json"
            ).read_text()
        )
        native = json.loads(
            (
                Path(__file__).parents[1]
                / "wakfu_server/maps/owned_story_profiles/huppermage-store-1024.native.v1.json"
            ).read_text()
        )
        character = dict(
            id=7, account_id=3, map_id=1024, instance_id=99, x=-1, y=-10, z=0
        )
        db = object()
        completed = set()
        store = SimpleNamespace(
            connection=lambda: nullcontext(db),
            character=Mock(return_value=character),
            now=lambda: datetime(2026, 11, 17, tzinfo=timezone.utc),
        )
        from wakfu_server import world_static
        from wakfu_server.achievements import storage, owned_quest_encounters

        def record_event(_db, _owner, _key, payload):
            completed.add(payload["step"])
            return True

        source = native["reviewed_clue_source"]["source"]
        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller,
                "_scope",
                side_effect=[
                    (selected, set()),
                    (selected, set()),
                    (selected, set()),
                    (selected, completed),
                ],
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(world_static, "objects", return_value=native["objects"]),
            patch.object(storage, "record_event", side_effect=record_event),
            patch.object(
                storage,
                "load_locked",
                return_value={"running": [2784], "completed": []},
            ),
            patch.object(
                owned_quest_encounters,
                "_advance",
                return_value=[(12345, b"objective 5616")],
            ) as advance,
            patch.object(owned_story_mechanics, "allowed", return_value=True),
            patch.object(
                owned_story_mechanics, "_presentation_claim", return_value=True
            ),
            patch.object(
                owned_story_mechanics,
                "authorize_action",
                wraps=owned_story_mechanics.authorize_action,
            ) as authorize,
        ):
            result = owned_story_dispatch.interact(
                store,
                account_id=3,
                generation="generation",
                location=character,
                body=struct.pack(">qHH", 26251, 0, 0),
                loaded=True,
                blocked=False,
            )

        self.assertEqual(source["id"], 26251)
        self.assertEqual(result["step"], "store-clue-inspected")
        self.assertTrue(result["handled"])
        self.assertEqual(result["packets"][0], (12345, b"objective 5616"))
        self.assertEqual(result["packets"][1][0], 13411)
        self.assertEqual(completed, {"store-clue-inspected"})
        self.assertIn(
            "store-clue-inspected", selected["automatic_room_start"]["requires"]
        )
        authorize.assert_called_once()
        self.assertEqual(authorize.call_args.args[4:], (26251, 0))
        advance.assert_called_once()
        self.assertEqual(advance.call_args.args[4], 5616)

    def test_result_reloads_the_committed_position_before_projecting_scene_state(self):
        old = dict(id=7, account_id=3, instance_id=99, map_id=887, x=4, y=2, z=0)
        fresh = dict(old, x=-15, y=-21)
        selected = {"id": "temple"}
        store = SimpleNamespace(character=Mock(return_value=fresh))
        outcome = dict(applied=True, packets=[(13530, b"moved")])
        with patch.object(
            owned_story_controller, "_scope", return_value=(selected, {"done"})
        ) as scope, patch.object(
            owned_story_controller, "pending_scene", return_value=(99, 14265)
        ):
            result = owned_story_dispatch._result(object(), store, old, outcome)

        store.character.assert_called_once_with(3, 7, unittest.mock.ANY)
        self.assertIs(result["character"], fresh)
        self.assertEqual(result["pending_scene"], (99, 14265))
        scope.assert_called_once()
        self.assertEqual(scope.call_args.args[2], fresh)

    def test_cage_visuals_precede_rescue_and_rescue_ignores_completed_room_step(self):
        selected = json.loads(PROFILE.read_text())
        rescue_policy = owned_companion_rescue.policy(selected)
        completed = {"knight-cage"}
        character = dict(
            id=7,
            account_id=3,
            map_id=887,
            instance_id=99,
            x=5,
            y=-59,
            z=12,
        )
        db = object()
        store = SimpleNamespace(
            connection=lambda: nullcontext(db),
            character=Mock(return_value=character),
            now=lambda: datetime(2026, 11, 15, tzinfo=timezone.utc),
        )
        events = []
        admitted = [(12344, b"admitted")]
        visuals = [(13411, b"native cage visuals")]
        rescued = [(13832, b"rescue completion")]

        def record_admit(*args):
            events.append("admit")
            return admitted

        def record_visuals(*args):
            events.append("visuals")
            return visuals

        def record_rescue(*args):
            events.append("rescue")
            return rescued

        def record_controller(*args, **kwargs):
            events.append("room controller")
            return dict(applied=False, packets=[], step=None)

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller,
                "_scope",
                return_value=(selected, completed),
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(owned_companion_rescue, "policy", return_value=rescue_policy),
            patch.object(
                owned_companion_rescue, "admit", side_effect=record_admit
            ) as admit,
            patch.object(
                owned_story_mechanics, "object_visuals", side_effect=record_visuals
            ),
            patch.object(
                owned_companion_rescue, "interact", side_effect=record_rescue
            ) as rescue,
            patch.object(
                owned_story_controller, "interact", side_effect=record_controller
            ),
        ):
            result = owned_story_dispatch.interact(
                store,
                account_id=3,
                generation="generation",
                location=character,
                body=struct.pack(">qHH", 23583, 0, 0),
                loaded=True,
                blocked=False,
            )

        self.assertEqual(events, ["admit", "visuals", "rescue", "room controller"])
        admit.assert_called_once()
        rescue.assert_called_once()
        self.assertEqual(result["packets"], visuals + admitted + rescued)
        self.assertTrue(result["handled"])


if __name__ == "__main__":
    unittest.main()
