import struct
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import percedal_training_dialogue as dialogue, percedal_whistle

from .test_percedal_training import NOW, PERIOD, native_definitions, starting_state


class PercedalTrainingDialogueTests(TestCase):
    def setUp(self):
        self.owner = {
            "id": 10,
            "account_id": 11,
            "level": 24,
            "map_id": 527,
            "instance_id": 0,
            "x": 11,
            "y": 155,
            "z": 0,
            "inventory_items": [],
        }
        self.actor = self.owner | {"interaction_range": 2}
        self.store = MagicMock()
        self.db = self.store.connection.return_value.__enter__.return_value
        self.definitions = native_definitions()
        self.state = starting_state()

    def test_native_offer_scope_keeps_original_level_and_category_rules(self):
        offer = dialogue._offered_edges
        self.assertEqual(offer(self.owner, self.state, {}, 0), dialogue.INITIAL)
        self.assertEqual(offer(self.owner | {"level": 8}, self.state, {}, 0), ())
        self.assertEqual(offer(self.owner, self.state | {"running": [5568]}, {}, 0), ())
        self.assertEqual(offer(self.owner, self.state | {"active": [4015]}, {}, 0), ())
        self.assertEqual(
            offer(self.owner, self.state | {"completed": [4221]}, {}, 0), ()
        )
        self.assertEqual(
            offer(self.owner, self.state | {"completed": [4024]}, {}, 0), ()
        )
        prior = dict.fromkeys(self.definitions, 0)
        active = self.state | {"running": list(prior)}
        self.assertEqual(offer(self.owner, active, prior, 0), dialogue.RECOVERY)
        expired = self.state | {"completed": [4024]}
        self.assertEqual(offer(self.owner, expired, prior, 1), dialogue.INITIAL)
        unfinished = self.state | {"running": [4025, 4026], "active": [4025, 4026]}
        self.assertEqual(offer(self.owner, unfinished, prior, 1), dialogue.INITIAL)
        self.assertEqual(offer(self.owner, unfinished, {}, 1), ())
        self.assertEqual(
            offer(self.owner, unfinished | {"completed": [4221]}, prior, 1), ()
        )

    def test_warrior_dialogue_does_not_enroll_or_grant_a_whistle(self):
        context = self.owner, self.actor, self.state, self.definitions, {}, NOW, 0
        with (
            patch.object(dialogue, "_enabled", return_value=True),
            patch.object(dialogue, "_live_context", return_value=context),
            patch.object(dialogue.dungeon_criteria, "evaluate", return_value=True),
            patch.object(dialogue.npc_world, "nearby", return_value=True),
            patch.object(dialogue, "_accept") as accept,
            patch.object(dialogue, "_grant_whistle") as whistle,
        ):
            session, _ = dialogue.try_begin(
                self.store,
                11,
                "generation",
                self.owner,
                dialogue.ACTOR,
                dialogue.ACTION,
                character_provider=lambda: self.owner,
            )
            self.assertEqual(session.percedal_training_branch, dialogue.INITIAL)
            for node, choice, target in dialogue.WARRIOR_DIALOGUE:
                self.assertEqual(
                    dialogue.choose(
                        self.store,
                        11,
                        "generation",
                        self.owner,
                        session,
                        struct.pack(">ii", node, choice),
                    ),
                    [(12218, struct.pack(">i", target))],
                )
            accept.assert_not_called()
            whistle.assert_not_called()

    def test_native_self_use_binds_only_the_matching_leased_public_encounter(self):
        generation = "a" * 32
        item = dict(
            uid=805,
            reference=25012,
            quantity=1,
            binding_type=4,
            bound=True,
            character_id=10,
        )
        owner = self.owner | {"inventory_items": [item], "hp": 50, "health_dead": False}
        self.store.now.return_value = datetime.fromtimestamp(NOW / 1000, timezone.utc)
        self.store.character.return_value = owner
        prior = dict.fromkeys(self.definitions, 0)
        state = self.state | {"running": list(prior)}
        group = [dict(id=-31, ref=2616, map_id=527, instance_id=0)]
        with (
            patch.object(dialogue, "_enabled", return_value=True),
            patch.object(dialogue, "_definitions", return_value=self.definitions),
            patch.object(dialogue, "_prior_cycles", return_value=prior),
            patch.object(dialogue.storage, "load_locked", return_value=state),
            patch.object(dialogue.storage, "record_event", return_value=True) as record,
            patch.object(dialogue.dungeon_criteria, "evaluate", return_value=True),
            patch.object(percedal_whistle, "_idle"),
        ):
            whistle = percedal_whistle.arm(
                self.store,
                11,
                generation,
                10,
                struct.pack(">qB", 805, 0),
                in_fight=False,
            )
            with self.assertRaises(ValueError):
                percedal_whistle.arm(
                    self.store,
                    11,
                    generation,
                    10,
                    struct.pack(">qBiih", 805, 1, 11, 155, 0),
                    in_fight=False,
                )
            for key, model in (((527, 9, 40), 2), ((527, 0, 40), 1)):
                self.assertIsNone(
                    percedal_whistle.bind(
                        self.db, self.store, whistle, generation, 44, key, model, group
                    )
                )
            record.assert_not_called()
            bound = percedal_whistle.bind(
                self.db, self.store, whistle, generation, 44, (527, 0, 40), 2, group
            )
            self.assertEqual(bound["quest_id"], 4024)
            record.assert_called_once_with(
                self.db,
                10,
                "percedal-training:fight:44:admission",
                {"kind": "percedal_training_fight_admission", "admission": bound},
            )

    def test_actual_native_dialogue_rejects_forged_and_stale_terminal(self):
        context = self.owner, self.actor, self.state, self.definitions, {}, NOW, 0
        with (
            patch.object(dialogue, "_enabled", return_value=True),
            patch.object(dialogue, "_live_context", return_value=context),
            patch.object(dialogue.dungeon_criteria, "evaluate", return_value=True),
            patch.object(dialogue.npc_world, "nearby", return_value=True),
            patch.object(
                dialogue, "_accept", return_value=[(12471, b"item")]
            ) as accept,
        ):
            session, packets = dialogue.try_begin(
                self.store,
                11,
                "lease",
                self.owner,
                dialogue.ACTOR,
                dialogue.ACTION,
                character_provider=lambda: self.owner,
            )
            self.assertEqual(
                packets[0][1], struct.pack(">ibq", 4149, 2, dialogue.ACTOR)
            )

            def choose(node, choice, generation="lease"):
                return dialogue.choose(
                    self.store,
                    11,
                    generation,
                    self.owner,
                    session,
                    struct.pack(">ii", node, choice),
                )

            with self.assertRaisesRegex(ValueError, "another selection"):
                choose(4149, 10352, generation="wrong")
            with self.assertRaisesRegex(ValueError, "Stale or unsolicited"):
                choose(4152, 10354)
            with self.assertRaisesRegex(ValueError, "was not offered"):
                choose(4149, 10355)
            accept.assert_not_called()
            self.assertEqual(choose(4149, 10352)[0][1], struct.pack(">i", 4151))
            self.assertEqual(choose(4151, 10353)[0][1], struct.pack(">i", 4152))
            self.assertEqual(
                choose(4152, 10354),
                [(12471, b"item"), (dialogue.npc_dialogue.NODE_RESPONSE, b"\0" * 4)],
            )
            with self.assertRaisesRegex(ValueError, "Stale or unsolicited"):
                choose(4152, 10354)
            accept.assert_called_once_with(
                self.db, self.store, self.owner, self.state, self.definitions, {}, NOW
            )

    def test_grant_uses_one_ordinary_native_unit_and_reuses_valid_inventory(self):
        self.db.execute.return_value.fetchone.return_value = None
        with patch.object(
            dialogue.rewards, "_item", return_value=[(12471, b"item")]
        ) as grant:
            self.assertEqual(
                dialogue._grant_whistle(self.db, self.store, self.owner),
                [(12471, b"item")],
            )
            grant.assert_called_once_with(self.db, self.store, self.owner, 25012, 1)
            held = {
                "uid": 805,
                "character_id": 10,
                "reference": 25012,
                "quantity": 1,
                "bound": True,
                "binding_type": 4,
            }
            self.owner["inventory_items"] = [held]
            self.assertEqual(
                dialogue._grant_whistle(self.db, self.store, self.owner), []
            )
            held["bound"] = False
            with self.assertRaisesRegex(ValueError, "Invalid owned training whistle"):
                dialogue._grant_whistle(self.db, self.store, self.owner)
            self.owner["inventory_items"] = []
            self.db.execute.return_value.fetchone.return_value = {"?column?": 1}
            with self.assertRaisesRegex(ValueError, "ya tiene tu cuenta"):
                dialogue._grant_whistle(self.db, self.store, self.owner)
            self.assertEqual(grant.call_count, 1)

    def test_acceptance_persists_three_owned_native_cycles_and_one_whistle(self):
        prior = dict.fromkeys(self.definitions, 0)
        self.state["completed"] = [4024]
        self.state["objectives"] = [8509]
        with (
            patch.object(
                dialogue, "_grant_whistle", return_value=[(12471, b"item")]
            ) as grant,
            patch.object(dialogue.storage, "record_event", return_value=True) as record,
            patch.object(dialogue.storage, "store") as persist,
        ):
            packets = dialogue._accept(
                self.db,
                self.store,
                self.owner,
                self.state,
                self.definitions,
                prior,
                NOW + PERIOD,
            )
            grant.assert_called_once_with(self.db, self.store, self.owner)
            actual = persist.call_args.args[2]
            self.assertEqual(actual["running"], [4024, 4025, 4026])
            self.assertEqual(actual["completed"], [])
            self.assertEqual(actual["objectives"], [])
            self.assertEqual(
                [call.args[1] for call in self.db.execute.call_args_list],
                [(10, identity, 1, NOW + PERIOD) for identity in self.definitions],
            )
            self.assertEqual(
                [call.args[2] for call in record.call_args_list],
                [
                    f"percedal-training:{identity}:1:accept"
                    for identity in self.definitions
                ],
            )
            self.assertEqual([op for op, _ in packets].count(13205), 3)

    def test_exact_goultard_interaction_adds_missing_assignments_without_reset_or_grant(
        self,
    ):
        definitions = native_definitions(dialogue.training.ASSIGNMENTS)
        self.owner["level"] = 12
        self.owner["inventory_items"] = [
            {"character_id": 10, "reference": 25012, "quantity": 1}
        ]
        self.state.update(completed=[4024], objectives=[8509], running=[4025, 4026])
        prior = dict.fromkeys(dialogue.training.LOW_TIER, 0)
        self.db.execute.return_value.fetchone.return_value = {"?column?": 1}
        with (
            patch.object(dialogue, "_enabled", return_value=True),
            patch.object(
                dialogue,
                "_live_context",
                return_value=(
                    self.owner,
                    self.actor,
                    self.state,
                    definitions,
                    prior,
                    NOW,
                    0,
                ),
            ) as context,
            patch.object(dialogue.dungeon_criteria, "evaluate", return_value=True),
            patch.object(dialogue, "_grant_whistle") as grant,
            patch.object(
                dialogue.storage, "record_event", return_value=True
            ) as receipt,
            patch.object(dialogue.storage, "store") as store,
        ):
            self.assertIsNone(
                dialogue.try_begin(
                    self.store,
                    11,
                    "lease",
                    self.owner,
                    dialogue.ACTOR,
                    970,
                    character_provider=lambda: self.owner,
                )
            )
            context.assert_not_called()
            session, packets = dialogue.try_begin(
                self.store,
                11,
                "lease",
                self.owner,
                dialogue.ACTOR,
                dialogue.ACTION,
                character_provider=lambda: self.owner,
            )
            self.assertIsNone(session)
            resets = {
                struct.unpack(">qi", payload)[1]
                for opcode, payload in packets
                if opcode == 13205
            }
            self.assertTrue(resets.isdisjoint(prior))
            self.assertIn(b"added new training assignments", packets[-1][1])
            self.assertEqual(receipt.call_count, 14)
            self.assertTrue(
                all(
                    call.args[-1]["kind"] == "percedal_training_supplement"
                    for call in receipt.call_args_list
                )
            )
            written = store.call_args.args[2]
            self.assertEqual(written["completed"], [4024])
            self.assertEqual(written["objectives"], [8509])
            self.assertEqual(len(written["running"]), 16)
            grant.assert_not_called()
            after_prior = dict.fromkeys(written["running"] + written["completed"], 0)
            context.return_value = (
                self.owner,
                self.actor,
                written,
                definitions,
                after_prior,
                NOW,
                0,
            )
            self.assertIsNone(
                dialogue.try_begin(
                    self.store,
                    11,
                    "lease",
                    self.owner,
                    dialogue.ACTOR,
                    dialogue.ACTION,
                    character_provider=lambda: self.owner,
                )
            )
            store.assert_called_once()
