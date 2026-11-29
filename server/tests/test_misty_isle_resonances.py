from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
from struct import pack
import unittest
from unittest.mock import Mock, patch

from tools.install_quest_interactions import validate_manifest
from wakfu_server import (
    environment_interactions,
    native_catalog,
    native_generic_rewards,
    owned_story_generic_entry,
    paid_containers,
    world_static,
)
from wakfu_server.achievements import (
    interactive_missions,
    mission_dependencies,
    storage,
)


class MistyIsleResonancesTest(unittest.TestCase):
    def test_each_native_pull_requires_its_regional_quest_and_the_solved_puzzle(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/achievements/quest_interactions/misty-isle-resonances-5333.json"
        )
        document = json.loads(path.read_text())
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            native = db.execute(
                "SELECT revision,data FROM native_quest_metadata_definitions "
                "WHERE definition_id=5333 AND revision=(SELECT revision "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1)"
            ).fetchone()
        rows = validate_manifest(document, native["revision"])
        side_quests = {11203: 5340, 11204: 5344, 11205: 5342, 11206: 5346, 11207: 5348}
        self.assertEqual({row["objective_id"] for row in rows}, side_quests.keys())
        self.assertEqual(len(rows), 5)
        sources = {row["id"]: row for row in world_static.objects(1427)}
        for index, rule in enumerate(rows):
            objective = rule["objective_id"]
            with self.subTest(objective=objective):
                self.assertEqual(rule["object_id"], 35068 + index)
                self.assertEqual(rule["action_id"], 4)
                self.assertEqual(
                    owned_story_generic_entry.validate_approaches(
                        sources[rule["object_id"]], [rule["approach_cells"]]
                    ),
                    {tuple(rule["approach_cells"])},
                )
                actor = dict(
                    id=385,
                    account_id=311,
                    level=230,
                    map_id=1427,
                    instance_id=0,
                    **dict(zip("xyz", rule["approach_cells"])),
                )
                body = pack(">qHH", rule["object_id"], 4, 0)
                self.assertEqual(
                    world_static.interaction(actor, body)["action"], "PULL"
                )
                db = Mock()
                db.execute.return_value.fetchone.return_value = dict(
                    rule, data=native["data"]
                )
                store = Mock()
                store.connection.side_effect = lambda: nullcontext(db)
                store.character.return_value = actor
                store.now.return_value = datetime(2026, 11, 26, tzinfo=timezone.utc)
                state = dict(
                    running=[5333],
                    objectives=[],
                    completed=[side_quests[objective]],
                    tracking=[],
                    recent=[],
                    variables={},
                    completion_dates={},
                )
                with (
                    patch.object(paid_containers, "_leased_owner"),
                    patch.object(environment_interactions, "_guard"),
                    patch.object(interactive_missions, "_owner"),
                    patch.object(storage, "load_locked", return_value=state),
                    patch.object(storage, "record_event", return_value=True) as receipt,
                    patch.object(
                        native_generic_rewards, "_payment", return_value=(actor, [], 0)
                    ),
                    patch.object(
                        mission_dependencies,
                        "settle",
                        return_value=dict(completed=[], packets=[]),
                    ) as settled,
                ):

                    def interact():
                        return interactive_missions.interact(
                            store,
                            311,
                            "test-lease",
                            actor,
                            body,
                            loaded=True,
                            blocked=False,
                        )

                    with self.assertRaisesRegex(ValueError, "objective prerequisite"):
                        interact()
                    state["objectives"] = [11267]
                    state["completed"] = []
                    self.assertFalse(interact()["applied"])
                    receipt.assert_not_called()
                    settled.assert_not_called()

                    state["completed"] = [side_quests[objective]]
                    self.assertTrue(interact()["applied"])
                    self.assertEqual(settled.call_args.args[4][2:], ([objective], []))
                    self.assertEqual(
                        receipt.call_args.args[2], f"quest-interactive:5333:{objective}"
                    )
                    state["objectives"].append(objective)
                    self.assertFalse(interact()["applied"])
                    receipt.assert_called_once()
