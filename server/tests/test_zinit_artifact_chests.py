"""The two Zinit artifact chests retain their installed effects and owner scope."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from tools import publish_native_generic_rewards
from wakfu_server import native_generic_reward_stages, native_generic_rewards

ROOT = Path(__file__).resolve().parents[1] / "wakfu_server"
HIDDEN = "01020000000602000100000001010000000000"


class ZinitArtifactChestTests(TestCase):
    def test_wand_uses_exact_running_quest_and_repeatable_absence_predicates(self):
        path = ROOT / "maps/native_generic_profiles/zinit-rikiki-wand.json"
        (entry,) = json.loads(path.read_text())["entries"]
        rule, effects, location, _ = publish_native_generic_rewards._records(entry)
        (effect,) = effects
        self.assertEqual(
            (rule["descriptor_id"], rule["wire_action"], rule["native_action_id"]),
            (1146, 0, 1433),
        )
        self.assertEqual((location["map_id"], location["object_id"]), (325, 27553))
        self.assertEqual(entry["approaches"], [[142, -59, 0]])
        self.assertEqual(
            (
                effect["effect_reference"],
                effect["item_reference"],
                effect["item_quantity"],
            ),
            (2795, 21598, 1),
        )
        self.assertEqual(
            effect["criterion"],
            "IsAchievementRunning(3277) and GetItemQuantity(21598) <= 0",
        )
        entry["program"]["groups"][0]["actions"][0]["effects"][0][
            "criterion"
        ] = "IsAchievementRunning(3277) or GetItemQuantity(21598) <= 0"
        with self.assertRaisesRegex(ValueError, "native inventory guard"):
            publish_native_generic_rewards._records(entry)

    def test_amulet_only_projects_for_current_member_of_native_route(self):
        db = Mock()
        sealed = SimpleNamespace(fetchone=lambda: {"state_payload_hex": HIDDEN})
        store = Mock()
        store.connection.return_value.__enter__ = Mock(return_value=db)
        store.connection.return_value.__exit__ = Mock(return_value=False)
        viewer = {"id": 11, "map_id": 554, "instance_id": 774}
        for member, running, is_interactable in (
            (None, {"running": True}, False),
            ({"member": True}, None, False),
            ({"member": True}, {"running": True}, True),
        ):
            db.reset_mock()
            rows = [{"id": 27669, "payload_hex": HIDDEN}]
            db.execute.side_effect = [
                sealed,
                SimpleNamespace(fetchone=lambda: member),
                SimpleNamespace(fetchone=lambda: running),
            ]
            native_generic_reward_stages.project_snapshot_rows(store, viewer, rows)
            shown = bytes.fromhex(rows[0]["payload_hex"])
            original = bytes.fromhex(HIDDEN)
            self.assertEqual(
                shown[9:11], bytes((1, 1)) if is_interactable else bytes((0, 0))
            )
            self.assertEqual(shown[:9] + shown[11:], original[:9] + original[11:])
            self.assertEqual(
                db.execute.call_args_list[1].args[1], (774, 11, 554, 553, 19586, 1291)
            )

        self.assertFalse(
            native_generic_reward_stages.active(db, {**viewer, "instance_id": 0}, 3229)
        )
        self.assertTrue(
            native_generic_rewards._positive_inventory_guard(
                "GetItemQuantity(21599) <= 0",
                21599,
            )
        )
