"""The cemetery reward requires the exact paid and completed owner operation."""

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from tools.install_mission_bundle import load_bundle
from tools.publish_native_generic_rewards import install as install_native
from wakfu_server import native_generic_rewards, npc_dialogue, quest_npc
from wakfu_server import pandalucia_ghost_capture as capture
from wakfu_server.achievements import (
    conversation,
    conversation_turnin,
    mission_toolkit,
    rewards,
    storage,
)


class GhostCaptureTests(TestCase):
    def setUp(self):
        self.owner = dict(
            id=31, account_id=5, map_id=1252, instance_id=0, x=61, y=-232, z=-72
        )
        self.rule = dict(
            map_id=1252,
            object_id=32118,
            descriptor_id=1421,
            group_id=1723,
            native_action_id=1773,
            wire_action=0,
            group_cog=5000,
            group_cod=0,
            group_coe=0,
            group_cof=False,
            x=62,
            y=-232,
            z=-72,
            action_criterion="",
            lifecycle_mode="ONCE_PER_CHARACTER_RECONSTRUCTED",
            approaches=[[61, -232, -72]],
            effects=[
                dict(
                    effect_reference=3222,
                    effect_type=1,
                    criterion="IsAchievementRunning(4673)\r\nand IsAchievementObjectiveComplete(9663)"
                    "\r\nand not IsAchievementObjectiveComplete(9664)",
                    parameters=[],
                    item_reference=None,
                    item_quantity=None,
                    loot_list_id=None,
                )
            ],
        )
        self.generation = "test-session"
        self.finish = native_generic_rewards._operation_identity(
            self.rule,
            self.owner,
            self.owner["account_id"],
            self.generation,
            capture.BODY,
        )
        token = "a" * 32
        self.ticket = dict(self.finish, token=token, due_ms=5000)
        self.start_key = "native-generic-reward-start:" + token
        self.finish_key = "native-generic-reward-finish:" + token
        self.payment_key = "native-quest-delivery:4673:9663"
        self.rows = {
            self.start_key: copy.deepcopy(self.ticket),
            self.finish_key: self.finish,
            self.payment_key: dict(
                kind="qualified_native_quest_conversation_v1",
                character_id=31,
                account_id=5,
                quest_id=4673,
                objective_id=9663,
                reference_id=5082,
                action_id=1105,
                node_id=4647,
                choice_id=11535,
                items=[
                    dict(item_reference=24029, quantity=500),
                    dict(item_reference=27050, quantity=30),
                    dict(item_reference=27051, quantity=5),
                ],
            ),
        }
        self.state = dict(running=[4673], objectives=[9663])
        self.db = Mock()
        self.db.execute.side_effect = self.read
        loaded = patch.object(storage, "load_locked", side_effect=lambda *_: self.state)
        self.addCleanup(loaded.stop)
        loaded.start()

    def read(self, sql, args):
        self.assertIn("character_achievement_events", sql)
        self.assertEqual(args[0], self.owner["id"])
        result = self.rows.get(args[1])
        return Mock(
            fetchone=Mock(return_value=None if result is None else {"payload": result})
        )

    def products(self, *, owner=None, generation=None):
        return capture.products(
            self.db,
            self.owner if owner is None else owner,
            self.rule,
            self.ticket,
            generation=self.generation if generation is None else generation,
        )

    def test_exact_paid_finished_owner_earns_one_existing_item(self):
        self.assertEqual(self.products(), {27061: 1})
        with self.assertRaisesRegex(ValueError, "configured objective"):
            capture.confirm_credit(self.db, self.owner)
        self.state["objectives"].append(9664)
        capture.confirm_credit(self.db, self.owner)
        with self.assertRaisesRegex(ValueError, "pending paid"):
            self.products()

    def test_start_without_finish_and_wrong_generation_never_grant(self):
        with self.assertRaisesRegex(ValueError, "completed owner occupation"):
            self.products(generation="reselected")
        self.rows.pop(self.finish_key)
        with self.assertRaisesRegex(ValueError, "completed owner occupation"):
            self.products()

    def test_place_lease_and_packet_cannot_substitute_for_native_capture(self):
        for owner in (dict(self.owner, instance_id=10), dict(self.owner, x=62)):
            with self.subTest(owner=owner), self.assertRaisesRegex(
                ValueError, "public approach"
            ):
                self.products(owner=owner)
        with self.assertRaisesRegex(ValueError, "completed owner occupation"):
            self.products(owner=dict(self.owner, account_id=7))
        self.ticket["body_hex"] = "00" * 12
        with self.assertRaisesRegex(ValueError, "completed owner occupation"):
            self.products()

    def test_basket_proof_is_required_even_if_progress_contains_payment(self):
        self.rows[self.payment_key]["items"][0]["quantity"] = 499
        with self.assertRaisesRegex(ValueError, "Lab Elfive material payment"):
            self.products()
        self.state["objectives"].clear()
        with self.assertRaisesRegex(ValueError, "pending paid"):
            self.products()

    def test_other_action_or_product_cannot_enter_the_authored_callback(self):
        self.assertTrue(capture.is_callback(1252, 32118, 3222, []))
        self.assertFalse(capture.is_callback(1252, 32118, 3222, ["false"]))
        self.assertFalse(capture.is_callback(1257, 32118, 3222, []))
        self.rule["effects"][0]["item_reference"] = 27061
        with self.assertRaisesRegex(ValueError, "installed ritual source"):
            self.products()

    def test_ordinary_timer_still_rejects_early_finish(self):
        store = Mock(
            now=Mock(return_value=datetime.fromtimestamp(4.999, tz=timezone.utc))
        )
        with self.assertRaisesRegex(ValueError, "completed original occupation"):
            native_generic_rewards._settle_operation(
                self.db,
                store,
                self.owner,
                self.owner["account_id"],
                self.generation,
                capture.BODY,
                self.rule,
                self.ticket,
            )


class GhostCapturePostgresTests(PostgresCase):
    def test_paid_capture_publishes_one_real_essence_and_rolls_back_without_credit(
        self,
    ):
        bundle = load_bundle(
            Path(__file__).resolve().parents[1]
            / "wakfu_server/achievements/mission_batches/line24-pandalucia-ghost-capture.json"
        )
        documents = {entry["kind"]: entry["document"] for entry in bundle["entries"]}
        revision = bundle["native_metadata_revision"]
        objective_order = (9663, 9664, 9665, 9666, 9667, 9680)
        native = dict(
            d=4673,
            native_class="aJM",
            aqb=False,
            cjI="GetRealLevel() >= 186 and IsAchievementObjectiveComplete(9662)",
            cjU=0,
            cjL=0,
            getDuration=0,
            cjK=[],
            cjJ=[
                dict(
                    d=identity,
                    ckb=True,
                    ckc=f"IsAchievementObjectiveComplete({objective_order[index-1]})"
                    if index
                    else "",
                    cke="",
                    ckf=[],
                )
                for index, identity in enumerate(objective_order)
            ],
        )
        account = self.store.register("ghost-capture", "test-fixture-password")["id"]
        owner = self.store.create_character(account, "Ghost Capture")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET level=186,map_id=1252,instance_id=0,x=70,y=-264,z=-72 WHERE id=%s",
                (owner,),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,1)",
                (revision, Jsonb({}), b"ghost-capture-metadata-fixture"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                "VALUES (%s,4673,%s)",
                (revision, Jsonb({"native": native})),
            )
            state = storage.load_locked(db, owner)
            state.update(running=[4673], active=[4673], objectives=[9662])
            storage.store(db, owner, state)
            current = self.store.character(account, owner, db)
            cost = ((24029, 500), (27050, 30), (27051, 5))
            for reference, quantity in cost:
                rewards._item(db, self.store, current, reference, quantity)
            speaker = dict(
                actor_id=-2251799935305082,
                reference_id=5082,
                map_id=1252,
                instance_id=0,
                x=70,
                y=-265,
                z=-68,
                direction=1,
                dialogue_root=4647,
                action_ids=[1105],
                interaction_range=1,
                enabled=True,
            )
            placement = dict(interaction_anchor=dict(x=70, y=-264, z=-72))
            session = npc_dialogue.DialogueSession(
                graph={(4647, 11535): 4683},
                authorize_choice=lambda choice: choice["id"] == 11535,
            )
            session.open(4647, speaker["actor_id"], lambda *_: True)
            session.quest_nearby = lambda character, row: quest_npc._nearby_placement(
                character, row, placement
            )
            outcome = conversation_turnin.settle(
                db,
                self.store,
                self.store.character(account, owner, db),
                session,
                conversation.QualifiedConversation(
                    4673,
                    9663,
                    5082,
                    1105,
                    4647,
                    11535,
                    conversation.placement_signature(speaker),
                    conversation._digest(native),
                ),
                native,
                tuple(conversation_turnin.TurnInRequirement(*item) for item in cost),
                node_id=4647,
                choice_id=11535,
                speaker_row=speaker,
            )
            self.assertTrue(outcome["applied"])
            self.assertFalse(
                db.execute(
                    "SELECT 1 FROM inventory_items "
                    "WHERE character_id=%s AND reference=ANY(%s)",
                    (owner, [reference for reference, _ in cost]),
                ).fetchone()
            )
            db.execute(
                "UPDATE characters SET x=61,y=-232,z=-72 WHERE id=%s",
                (owner,),
            )
            install_native(db, documents["native_generic"])
        character = self.store.character(account, owner)
        start = datetime.now(timezone.utc)
        with patch.object(self.store, "now", return_value=start) as clock:
            ticket = native_generic_rewards.begin_operation(
                self.store,
                account,
                generation,
                character,
                capture.BODY,
                loaded=True,
                blocked=False,
            )
            clock.return_value = start + timedelta(seconds=5)
            with self.assertRaisesRegex(ValueError, "configured objective"):
                native_generic_rewards.claim(
                    self.store,
                    account,
                    generation,
                    character,
                    capture.BODY,
                    loaded=True,
                    operation_ticket=ticket,
                )
            with self.store.connection() as db:
                self.assertIsNone(
                    db.execute(
                        "SELECT 1 FROM character_achievement_events "
                        "WHERE character_id=%s AND event_key=%s",
                        (owner, "native-generic-reward-finish:" + ticket["token"]),
                    ).fetchone()
                )
                mission_toolkit.install(db, documents["toolkit"], activate=True)
            result = native_generic_rewards.claim(
                self.store,
                account,
                generation,
                character,
                capture.BODY,
                loaded=True,
                operation_ticket=ticket,
            )
            self.assertFalse(result["visual_packets"])
            self.assertTrue(result["packets"])
            with self.assertRaises(ValueError):
                native_generic_rewards.claim(
                    self.store,
                    account,
                    generation,
                    character,
                    capture.BODY,
                    loaded=True,
                    operation_ticket=ticket,
                )
        with self.store.connection() as db:
            self.assertIn(9664, storage.load_locked(db, owner)["objectives"])
            attempts = db.execute(
                "SELECT granted FROM native_generic_reward_attempts WHERE character_id=%s",
                (owner,),
            ).fetchall()
            self.assertEqual(
                attempts,
                [
                    {
                        "granted": [
                            dict(effect_reference=3222, reference=27061, quantity=1)
                        ]
                    }
                ],
            )
            self.assertEqual(
                db.execute(
                    "SELECT sum(quantity) AS total FROM inventory_items "
                    "WHERE character_id=%s AND reference=27061",
                    (owner,),
                ).fetchone()["total"],
                1,
            )
