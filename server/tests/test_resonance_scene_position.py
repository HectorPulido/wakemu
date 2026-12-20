"""World cinematics must not leave a local walk as the next movement origin."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from protocol_codec import decode_body
from wakfu_server import resonance_scenes as scenes
from wakfu_server.application import resonance_scene_dispatch as dispatch


class ResonancePositionTests(unittest.TestCase):
    def setUp(self):
        self.app = MagicMock()
        self.app.environment_blocked.return_value = False
        self.owner = dict(
            id=1830,
            account_id=7,
            map_id=1081,
            instance_id=0,
            x=8,
            y=-1,
            z=0,
            direction=5,
        )
        self.app.state = SimpleNamespace(
            loaded=True,
            character=self.owner,
            account_id=7,
            generation="selected",
            connection=SimpleNamespace(),
        )
        self.store = self.app.runtime.STORE
        self.store.character.side_effect = lambda *_: dict(self.owner)
        for name in ("_leased_owner", "_idle", "_eligible_scene", "office_arrival"):
            self.enterContext(patch.object(scenes, name, return_value=True))
        self.credit = self.enterContext(
            patch.object(
                scenes.mission_toolkit, "settle", return_value=[(13832, b"credit")]
            )
        )

    def arm(self, scene=scenes.OFFICE):
        self.owner["map_id"] = scene.map_id
        _, pending = scenes.start(None, self.store, 7, "selected", self.owner, scene)
        self.app.state.connection.pending_resonance_scene = pending
        return pending

    def defense_site(self):
        from wakfu_server.achievements import resonance_defense as defense

        self.owner.update(map_id=defense.MAP, **dict(zip("xyz", defense.SITE)))
        self.app.state.service = "world"
        self.enterContext(patch.object(defense, "departed_hq", return_value=True))
        self.enterContext(
            patch.object(defense, "_row", return_value={"id": defense.BINDING})
        )
        self.enterContext(patch.object(defense.source, "_publication", return_value={}))
        self.enterContext(patch.object(defense.source, "_eligible", return_value=True))
        return self.enterContext(patch.object(defense, "victory", return_value=None))

    def poll_defense(self):
        self.app.state.resonance_defense_poll_at = 0
        dispatch.poll_defense(self.app)
        return getattr(self.app.state.connection, "pending_resonance_scene", None)

    def test_defense_queued_attack_cannot_reopen_prelude_and_loss_can_retry(self):
        from wakfu_server.achievements import resonance_defense as defense

        victory = self.defense_site()
        first = self.poll_defense()
        self.assertEqual(first.event, 20711)
        self.assertIs(self.poll_defense(), first)
        self.app.publish_settled_quest_packets.assert_called_once()
        result = dict(
            character=self.owner,
            packets=[],
            scene_packet=(12608, b"group"),
            target=dict(id=-10, x=-77, y=-48, z=-40),
        )
        with patch.object(
            defense.source, "_finish_action", return_value=result
        ) as spawn:
            dispatch.callback(self.app, 20711)
            dispatch.callback(self.app, 20711)
            spawn.assert_called_once()
        self.assertIsNotNone(self.app.state.pending_guardian_attack)
        # The real session runs this poll before dispatching its queued 13130.
        victory.reset_mock()
        self.assertIsNone(self.poll_defense())
        victory.assert_not_called()
        self.app.state.pending_guardian_attack = None
        self.app.environment_blocked.return_value = True
        self.assertIsNone(self.poll_defense())
        self.assertEqual(self.app.publish_settled_quest_packets.call_count, 2)
        self.app.environment_blocked.return_value = False
        retry = self.poll_defense()
        self.assertEqual(retry.event, 20711)
        self.assertNotEqual(first.token, retry.token)
        self.credit.assert_not_called()

    def test_defense_verified_victory_supersedes_stale_prelude_only_once(self):
        victory = self.defense_site()
        prelude = self.poll_defense()
        dispatch.callback(self.app, 20728)
        self.assertIs(self.poll_defense(), prelude)
        victory.return_value = dict(fight_id=3481)
        aftermath = self.poll_defense()
        self.assertEqual(aftermath.event, 20728)
        self.app.publish_settled_quest_packets.assert_called_with(
            (scenes.packet(scenes.AFTER_BATTLE, (20728, 4), (0, 0, 0, 3481)),)
        )
        dispatch.callback(self.app, 20711)
        self.assertIs(self.poll_defense(), aftermath)
        self.assertEqual(self.app.publish_settled_quest_packets.call_count, 2)
        self.credit.assert_not_called()
        # An offered scene alone is insufficient at callback time.
        victory.return_value = None
        dispatch.callback(self.app, 20728)
        self.credit.assert_not_called()
        victory.return_value = dict(fight_id=3481)
        self.assertEqual(self.poll_defense().event, 20728)
        dispatch.callback(self.app, 20728)
        dispatch.callback(self.app, 20728)
        self.credit.assert_called_once()
        self.assertEqual(self.credit.call_args.kwargs["reference"], 20729)

    def test_office_handback_corrects_local_walk_once_without_changing_authority(self):
        def start(body):
            return decode_body("out", 13331, bytes.fromhex(body))["start_position"]

        # 2397/20662 walks only the client to (5,2). The approved position
        # still matches the second click after the original rejection.
        rejected = start("000000010000000500000002000005a0a0a0c0c0")
        accepted = start("0000000100000008ffffffff000008a0a0a0a0a0a0a080")
        self.assertEqual(rejected, dict(x=5, y=2, z=0))
        self.assertNotEqual(accepted, rejected)
        self.arm()
        before = dict(self.owner)
        self.assertTrue(dispatch.callback(self.app, 20662))
        self.assertTrue(dispatch.callback(self.app, 20662))
        self.app.publish_settled_quest_packets.assert_called_once()
        packets = self.app.publish_settled_quest_packets.call_args.args[0]
        self.assertEqual(packets[0], scenes.packet(scenes.OFFICE, (20663, 0)))
        self.assertEqual([op for op, _ in packets], [13411, 13832, 13530])
        restored = decode_body("in", *packets[-1])
        self.assertEqual({axis: restored[axis] for axis in "xyz"}, accepted)
        self.assertEqual(
            (restored["actor_id"], restored["direction"], restored["mode_id"]),
            (1830, 5, -1),
        )
        self.assertEqual(self.owner, before)
        self.credit.assert_called_once()
        self.app.runtime.POSITIONS.move.assert_not_called()
        self.app.runtime.POSITIONS.rebind_selected.assert_not_called()

    def test_intermediate_phases_late_callbacks_and_transitions_do_not_snap(self):
        pending = self.arm(scenes.NIGHT)
        dispatch.callback(self.app, pending.event)
        publish = self.app.publish_settled_quest_packets
        publish.assert_called_once_with(
            (scenes.packet(scenes.NIGHT, (20648, 1), (0,)),)
        )
        publish.reset_mock()
        pending = self.arm()
        for stale in (dict(generation="old"), dict(deadline=0), dict(instance=12)):
            self.app.state.connection.pending_resonance_scene = replace(
                pending, **stale
            )
            dispatch.callback(self.app, pending.event)
        self.app.state.connection.pending_resonance_scene = pending
        self.app.environment_blocked.return_value = True
        dispatch.callback(self.app, pending.event)
        publish.assert_not_called()
        self.credit.assert_not_called()
        self.app.environment_blocked.return_value = False
        self.owner["x"] += 1
        dispatch.callback(self.app, pending.event)
        self.assertEqual([op for op, _ in publish.call_args.args[0]], [13411, 13832])
        pending = self.arm()
        self.credit.return_value = [(13974, b"transition")]
        dispatch.callback(self.app, pending.event)
        self.assertEqual([op for op, _ in publish.call_args.args[0]], [13411, 13974])
