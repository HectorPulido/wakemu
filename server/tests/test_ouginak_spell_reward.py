"""The original Marrow Bone reward has a retained account entitlement."""

import struct
import unittest
from unittest.mock import Mock, patch


class OuginakSpellRewardTests(unittest.TestCase):
    def test_reward_requires_original_outbox_and_keeps_scroll(self):
        from wakfu_server import combat_common_spell_catalog, spells
        from wakfu_server.achievements import rewards

        reward = dict(d=6908, aeV=16, ckk=False, ckl=[6327])
        entitlement = dict(
            achievement_id=3886, cycle_key="once", reward_key="6908", payload=reward
        )
        scroll = dict(account_id=3, reference=26348, quantity=1)
        character = dict(
            id=7, account_id=3, breed=8, level=56, account_quest_items=[scroll]
        )
        database = Mock()
        receipt = dict(payload=reward, delivered_at=None)
        database.execute.return_value.fetchone.return_value = receipt

        self.assertEqual(rewards.validate(reward), (16, (6327,)))
        with self.assertRaises(ValueError):
            rewards.validate(dict(reward, d=4382))
        with patch.object(
            spells, "published_item_spell_references", return_value=frozenset()
        ):
            with self.assertRaisesRegex(ValueError, "domain is not published"):
                rewards._spell(database, character, reward, entitlement)
            database.execute.assert_not_called()

        with (
            patch.object(
                spells,
                "published_item_spell_references",
                return_value=frozenset({6327}),
            ),
            patch.object(
                combat_common_spell_catalog,
                "effects",
                return_value={"spell_references": [6327]},
            ),
        ):
            with self.assertRaisesRegex(ValueError, "earned outbox entitlement"):
                rewards._spell(
                    database, character, reward, dict(entitlement, achievement_id=3885)
                )
            database.execute.assert_not_called()

            packets = rewards._spell(database, character, reward, entitlement)
            self.assertEqual(
                packets, [(12503, struct.pack(">qiqh", 7, 6327, (7 << 32) | 6327, 56))]
            )
            self.assertEqual(
                database.execute.call_args.args[1], (7, 3886, "once", "6908")
            )
            receipt["delivered_at"] = "already granted"
            self.assertEqual(
                rewards._spell(database, character, reward, entitlement), []
            )

            deck = spells.encode_deck((6327,))
            self.assertEqual(
                spells.validate_deck(deck, 8, 56, character=character)["active"], [6327]
            )
            for changed in (
                dict(character, level=55),
                dict(character, account_quest_items=[dict(scroll, account_id=4)]),
            ):
                self.assertNotIn(
                    6327, {row[1] for row in spells.owned_spell_records(changed)}
                )
            self.assertEqual(character["account_quest_items"], [scroll])
