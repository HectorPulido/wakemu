import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from wakfu_server import dungeon_entry_payment, quest_inventory
from wakfu_server.achievements import source_quest_encounters as source
from wakfu_server.achievements import zwombbit_encounters as encounters

TOKEN = UUID("1e327684-5167-404f-aafd-0d93cfae1b89")
DOCUMENT = source.SOURCE.with_name("zwombbit-laboratory.v1.json")
OWNER = 42
ACCOUNT = 19
PRODUCT = 17582


class ZwombbitEncounterTests(unittest.TestCase):
    def setUp(self):
        document = json.loads(Path(DOCUMENT).read_text())
        self.row = next(
            row for row in document["bindings"] if row["source"]["id"] == 3425
        )
        # Unit scope includes the sealed source while the shared registration
        # is integrated independently from this component.
        declaration = patch.object(source, "_document_for", return_value=document)
        declaration.start()
        self.addCleanup(declaration.stop)
        self.db = Mock()
        self.character = {
            "id": OWNER,
            "account_id": ACCOUNT,
            "map_id": 593,
            "instance_id": 0,
            **dict(zip(("x", "y", "z"), encounters.APPROACH)),
        }
        self.item = dict(character_id=OWNER, reference=PRODUCT, quantity=1)
        self.character["quest_items"] = [self.item]
        self.occupation = dict(
            token=TOKEN,
            recipe_id=3425,
            batch_count=1,
            consumed_items=[{"uid": 1, "quantity": 12}, {"uid": 2, "quantity": 8}],
            products=[{"reference": PRODUCT, "quantity": 1, "quest_item": True}],
        )
        self.proof = {
            "token": str(TOKEN),
            "recipe_id": 3425,
            "product_reference": PRODUCT,
            "batch_count": 1,
        }
        self.receipt = dict(
            schema=source.SCHEMA,
            owner=OWNER,
            binding=self.row["id"],
            source_sha256=source._source_digest(self.row),
            group_key=[593, 0, 69],
            members=[dict(id=-152, ref=2691)],
            craft_receipt=self.proof,
        )

    def test_recipe_product_must_come_from_a_paid_completed_craft(self):
        encounters.validate_binding(self.row)
        self.assertEqual(
            encounters._craft_proof(self.occupation, 3425, PRODUCT), self.proof
        )
        for overrides in (
            {"recipe_id": 3428},
            {"products": [{"reference": PRODUCT, "quantity": 1}]},
            {"consumed_items": [{"uid": 1, "quantity": 12}]},
            {"consumed_items": [{"uid": 1, "quantity": 12}, {"uid": 1, "quantity": 8}]},
        ):
            with self.subTest(overrides=overrides):
                self.assertIsNone(
                    encounters._craft_proof(
                        dict(self.occupation, **overrides), 3425, PRODUCT
                    )
                )

    def test_owned_receipt_matches_current_scene_completed_craft_and_personal_item(
        self,
    ):
        self.db.execute.return_value.fetchall.return_value = [self.occupation]
        with patch.object(quest_inventory, "load", return_value=[self.item]):
            self.assertEqual(
                encounters.validate_retained_craft(
                    self.db, self.character, self.row, self.receipt
                ),
                self.proof,
            )
        sql, params = self.db.execute.call_args.args
        self.assertIn("state='completed'", sql)
        self.assertEqual(params, (OWNER, ACCOUNT, 593, 148, 82, [3425], TOKEN))
        with self.assertRaisesRegex(ValueError, "another craft or scene"):
            encounters.validate_retained_craft(
                self.db, self.character, self.row, dict(self.receipt, owner=OWNER + 1)
            )
        with (
            patch.object(quest_inventory, "load", return_value=[]),
            self.assertRaisesRegex(ValueError, "lost its personal product"),
        ):
            encounters.validate_retained_craft(
                self.db, self.character, self.row, self.receipt
            )

    def test_source_only_spawns_an_owner_target_and_reuses_the_retained_group(self):
        self.db.execute.return_value.fetchone.return_value = None
        self.db.execute.return_value.fetchall.return_value = [self.occupation]
        with (
            patch.object(encounters, "validate_native_source"),
            patch("wakfu_server.world_static.interaction"),
            patch("wakfu_server.combat_geometry.published_geometry") as geometry,
            patch.object(
                encounters.storage,
                "load_locked",
                return_value=dict(running=[1567], objectives=[2947]),
            ),
            patch.object(source, "_all_bindings", return_value=[self.row]),
            patch.object(source, "_publication", return_value=True),
            patch.object(source, "_hero", return_value=False),
            patch.object(source, "_eligible", return_value=True),
            patch.object(source, "_spawn", return_value=self.receipt) as spawn,
            patch.object(
                source,
                "_encounter_result",
                return_value={"packets": [], "handled": True},
            ),
            patch.object(
                source, "_finish_action", return_value={"packets": []}
            ) as retry,
            patch.object(quest_inventory, "load", return_value=[self.item]),
        ):
            geometry.return_value.cells = {encounters.APPROACH}
            result = encounters.interact(
                self.db, Mock(), Mock(), self.character, encounters.BODY
            )
            self.assertTrue(result["manual_attack"])
            self.assertEqual(spawn.call_args.kwargs["craft_receipt"], self.proof)
            retry.assert_not_called()

            self.db.execute.return_value.fetchone.return_value = {
                "event_key": source._spawn_key(self.row),
                "payload": self.receipt,
            }
            saved = encounters.interact(
                self.db, Mock(), Mock(), self.character, encounters.BODY
            )
            self.assertTrue(saved["manual_attack"])
            self.assertEqual(spawn.call_count, 1)
            retry.assert_called_once()

    def test_new_experiments_use_the_open_aisle_east_of_womewo(self):
        from wakfu_server import actor_approach, combat_actor_snapshot, combat_geometry

        groups = Mock()
        groups.available.return_value = []
        rows = json.loads(DOCUMENT.read_text())["bindings"]
        self.assertEqual({r["id"] for r in rows}, set(encounters.BINDINGS))
        geometry = combat_geometry.published_geometry(593)
        profiles = combat_actor_snapshot.native_actor_catalog()

        def spawn(row):
            receipt = source._spawn(self.db, Mock(), groups, self.character, row)
            (member,) = receipt["members"]
            self.assertEqual(member["ref"], encounters.CREATURES[row["source"]["id"]])
            return member

        with (
            patch("wakfu_server.npc_actor_identity.allocate_block", return_value=153),
            patch.object(source.storage, "record_event", return_value=True),
        ):
            for row in rows:
                with self.subTest(recipe=row["source"]["id"]):
                    member = spawn(row)
                    self.assertEqual(tuple(member[k] for k in "xyz"), (-3, 16, 0))
                    approaches, _ = actor_approach.combat_approach(
                        geometry, [member], member["id"], profiles
                    )
                    self.assertIn((-4, 16, 0), approaches)
            groups.available.return_value = [dict(members=[member])]
            alternate = spawn(self.row)
            self.assertEqual(tuple(alternate[k] for k in "xyz"), (-3, 17, 0))

    def test_victory_consumes_exactly_one_personal_product_only_when_settled(self):
        with (
            patch.object(
                encounters, "validate_retained_craft", return_value=self.proof
            ),
            patch.object(
                source, "_advance", side_effect=[[(1, b"objective")], []]
            ) as advance,
            patch.object(quest_inventory, "load", side_effect=[[self.item], []]),
            patch.object(dungeon_entry_payment, "consume") as consume,
        ):
            args = (
                self.db,
                Mock(),
                self.character,
                self.row,
                SimpleNamespace(id=15),
                self.receipt,
                {-152},
            )
            packets = encounters.settle(*args, operator_victory=False)
            self.assertEqual([opcode for opcode, _ in packets], [1, 13879])
            self.assertEqual(encounters.settle(*args, operator_victory=False), [])
        consume.assert_called_once_with(self.db, (OWNER,), PRODUCT, 1)
        evidence = advance.call_args.kwargs["evidence"]
        self.assertEqual(evidence["craft_receipt"], self.proof)
        self.assertEqual(evidence["original_actor_ids"], [-152])
