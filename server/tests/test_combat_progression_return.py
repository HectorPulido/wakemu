"""Progression wire delivery is fenced by the authenticated fight return."""

import struct
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

from wakfu_server.combat_lifecycle import return_to_world
from wakfu_server.combat_progression_delivery import defer
from wakfu_server.combat_xp_gain import notification
from wakfu_server.health import maximum


class CombatProgressionReturnTests(unittest.TestCase):
    def test_airyna_return_delivers_quest_and_absolute_xp_once(self):
        fight_id, account_id, generation, character_id = 611, 260, 7, 328
        fight = SimpleNamespace(
            id=fight_id,
            phase="finished",
            actors={
                character_id: SimpleNamespace(
                    id=character_id, controlled=True, owner_id=account_id
                )
            },
        )
        deferred = (
            (13832, struct.pack(">qi", character_id, 10611)),
            (13422, struct.pack(">qiq", character_id, 5143, 123)),
            (13832, struct.pack(">qi", character_id, 10616)),
            (13371, struct.pack(">qiB", character_id, 5160, 1)),
        )
        xp_gain = notification(
            character_id,
            {
                "character": {"id": character_id},
                "awarded": True,
                "xp": 10_000,
                "xp_info": {
                    "won_xp": 10_000,
                    "end_xp": 12_891,
                    "start_level": 5,
                    "end_level": 8,
                },
            },
        )
        defer(fight, account_id, generation, character_id, (*deferred, xp_gain))
        runtime = SimpleNamespace(fight=fight)
        store = SimpleNamespace(connection=lambda: nullcontext(object()))
        character = {
            "id": character_id,
            "account_id": account_id,
            "breed": 14,
            "level": 8,
            "xp": 12_891,
            "x": 0,
            "y": -10,
            "z": 0,
            "map_id": 1388,
            "hp": 42,
            "max_hp": maximum(14, 8),
            "kamas": 8,
        }
        persisted = {"character": character, "coefficient": 1.0, "applied": True}
        duplicate = {"character": character, "coefficient": 1.0, "applied": False}

        with (
            patch(
                "wakfu_server.combat_health.persist_owned",
                side_effect=[persisted, duplicate],
            ) as persist,
            patch("wakfu_server.combat_results.continuation"),
            patch(
                "wakfu_server.combat_lifecycle.health.packet",
                return_value=b"health",
            ),
            patch(
                "wakfu_server.combat_lifecycle.wire.account_kamas",
                return_value=b"wallet",
            ),
        ):
            result = return_to_world(
                store,
                account_id,
                generation,
                character,
                runtime,
                struct.pack(">iB", fight_id, 0),
                wp=6,
            )
            repeated = return_to_world(
                store,
                account_id,
                generation,
                character,
                runtime,
                struct.pack(">iB", fight_id, 0),
                wp=6,
            )

        self.assertTrue(result["applied"])
        clear_fight = (13046, struct.pack(">qhBi", character_id, 5, 17, -1))
        self.assertEqual(result["packets"][0], clear_fight)
        self.assertEqual(result["packets"][1:5], list(deferred))
        self.assertNotIn(13613, [opcode for opcode, _ in result["packets"]])
        opcode, snapshot = result["packets"][5]
        self.assertEqual(opcode, 13046)
        self.assertEqual(struct.unpack_from(">Bq", snapshot, 10), (3, 12_891))
        self.assertEqual(struct.unpack(">h", snapshot[-2:])[0], 8)
        self.assertFalse(repeated["applied"])
        self.assertEqual(repeated["packets"], [])
        self.assertEqual(persist.call_count, 2)


if __name__ == "__main__":
    unittest.main()
