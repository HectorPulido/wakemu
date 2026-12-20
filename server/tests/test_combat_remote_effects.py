import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server.combat_remote_effects import (
    RemoteRunningEffect,
    decode_remote_effects,
    encode_remote_effects,
    initial_controlled_scene_effects,
)


class RemoteEffectTests(unittest.TestCase):
    def test_crow_placement_and_first_turn_require_the_capped_self_carrier(self):
        from wakfu_server import combat_encounter_scene_policy, combat_remote_effects
        from wakfu_server.combat_definitions import state_profile
        from wakfu_server.combat_server_spell import states_catalog

        profiles = Path(__file__).parents[1] / "wakfu_server/maps/owned_story_profiles"
        room = json.loads((profiles / "kelba-finale-954.encounters.json").read_text())[
            "rooms"
        ][0]
        scene = room["encounter_scene"]
        (program,) = scene["controlled_state_programs"]
        self.assertEqual((program["state_id"], program["level"]), (1347, 100))
        grade = state_profile(states_catalog(), 1347, 100)["level"]
        self.assertEqual(grade, 1)
        state = SimpleNamespace(
            reference=1347, level=grade, uid=91, caster_id=7, target_id=7
        )
        actor = SimpleNamespace(
            controlled=True, state_ledger=SimpleNamespace(entries=[state])
        )
        receipt = dict(
            source="wakemu.reviewed_controlled_scene_state.v1",
            actor_id=7,
            scene_sha256="a" * 64,
            programs=[dict(program)],
            state_uids=[91],
        )
        fight = SimpleNamespace(
            actors={7: actor},
            native_controlled_scene_state_receipt=receipt,
            native_encounter_scene={"sha256": receipt["scene_sha256"]},
        )
        with (
            patch.object(
                combat_encounter_scene_policy, "frozen_scene", return_value=scene
            ),
            patch.object(
                combat_remote_effects, "_live_actor_effects", return_value=b"live"
            ) as live,
        ):
            for fight.phase, fight.turn_id in (("placement", 0), ("active", 1)):
                with self.subTest(phase=fight.phase):
                    self.assertEqual(
                        initial_controlled_scene_effects(fight, 7), b"live"
                    )
            for field, value in (
                ("uid", 92),
                ("caster_id", 8),
                ("target_id", 8),
                ("level", 100),
            ):
                with self.subTest(field=field), patch.object(state, field, value):
                    with self.assertRaisesRegex(ValueError, "state carrier"):
                        initial_controlled_scene_effects(fight, 7)
            with patch.dict(receipt, source="unverified"):
                with self.assertRaisesRegex(ValueError, "effect authority"):
                    initial_controlled_scene_effects(fight, 7)
            fight.turn_id = 2
            with self.assertRaisesRegex(ValueError, "effect authority"):
                initial_controlled_scene_effects(fight, 7)
            self.assertEqual(live.call_count, 2)

    def test_state_carrier_and_grant_order_and_payload_are_preserved(self):
        records = (
            RemoteRunningEffect(310, b"state"),
            RemoteRunningEffect(649, b"grant", 125),
        )
        expected = (
            b"\x00\x02"
            + struct.pack(">ih", 310, 5)
            + b"state"
            + bytes(4)
            + struct.pack(">ih", 649, 5)
            + b"grant"
            + struct.pack(">i", 125)
        )
        self.assertEqual(encode_remote_effects(records), expected)
        self.assertEqual(decode_remote_effects(expected), records)

    def test_native_oversize_fallback_is_empty_population(self):
        records = (RemoteRunningEffect(649, bytes(25000)),) * 2
        self.assertEqual(encode_remote_effects(records), bytes(2))

    def test_truncated_negative_and_trailing_envelopes_are_rejected(self):
        for body in (
            b"",
            b"\xff\xff",
            b"\x00\x01",
            b"\x00\x00x",
            b"\x00\x01" + struct.pack(">ih", 649, -1),
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                decode_remote_effects(body)

    def test_codec_requires_attested_typed_records(self):
        with self.assertRaises(ValueError):
            encode_remote_effects((dict(effect_class=649, payload=b""),))
        with self.assertRaises(ValueError):
            RemoteRunningEffect(649, b"", 1 << 31)


if __name__ == "__main__":
    unittest.main()
