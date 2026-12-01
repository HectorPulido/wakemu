from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from wakfu_server.achievements import percedal_training as training

NOW = 86400000
PERIOD = 345600000
GENERATION = "9" * 32
UID = 550
OWNER = (10, 11)
PARTY = (OWNER, (20, 21))


def native_definitions(scope=training.LOW_TIER):
    return {
        quest: {
            "d": quest,
            "aqb": False,
            "native_class": "aJM",
            "cjG": 682,
            "cjP": assignment.level,
            "cjN": True,
            "cjT": NOW,
            "cjU": PERIOD // 1000,
            "cjI": 'not GetBooleanSystemConfiguration("beta.mode")',
            "cjJ": [{"d": assignment.objective, "ckf": []}],
            "cjK": [
                {"d": identity, "aeV": kind, "ckl": amounts, "ckk": scoped}
                for identity, kind, amounts, scoped in assignment.reward_signature()
            ],
        }
        for quest, assignment in training.ASSIGNMENTS.items()
        if quest in scope
    }


def starting_state():
    return {
        "variables": {},
        "objectives": [],
        "running": [],
        "completed": [],
        "tracking": [],
        "recent": [],
        "completion_dates": {},
    }


class PercedalTrainingTests(TestCase):
    def setUp(self):
        self.character = {
            "id": OWNER[0],
            "account_id": OWNER[1],
            "level": 9,
            "map_id": 527,
            "instance_id": 0,
            "inventory_items": [
                {
                    "uid": UID,
                    "character_id": OWNER[0],
                    "reference": 25012,
                    "quantity": 1,
                    "binding_type": 4,
                    "bound": True,
                }
            ],
        }
        self.definitions = native_definitions()
        self.definition = self.definitions[4024]
        self.state, self.cycles = training.enroll(
            self.character,
            starting_state(),
            self.definitions,
            {},
            now_ms=NOW,
            beta_mode=False,
        )
        self.whistle = training.arm(
            self.character,
            self.state,
            self.definition,
            self.cycles,
            generation=GENERATION,
            item_uid=UID,
            now_ms=NOW,
            beta_mode=False,
            in_fight=False,
        )
        self.group = [
            {"id": -31, "ref": 2616, "map_id": 527, "instance_id": 0},
            {"id": -32, "ref": 2617, "map_id": 527, "instance_id": 0},
        ]
        self.admission = self.admit()
        self.event = {"fight_id": 44, "original_monsters": [[-31, 2616], [-32, 2617]]}
        self.summon = training.OpeningSummon(44, OWNER[0], 31, 1028, 5381, 254537)
        self.fight = SimpleNamespace(
            id=44,
            phase="finished",
            winner=0,
            actors={
                31: SimpleNamespace(
                    team=0, native_summon_source={"ref": 4691, "caster_id": OWNER[0]}
                )
            },
            native_summon_registrations={
                31: {
                    "actor_id": 31,
                    "caster_id": OWNER[0],
                    "authority": {"breed_id": 4691},
                }
            },
        )

    def admit(self, **changes):
        args = {
            "whistle": self.whistle,
            "character": self.character,
            "state": self.state,
            "active_cycles": self.cycles,
            "generation": GENERATION,
            "group_id": 40,
            "fight_model": 2,
            "members": self.group,
            "party": PARTY,
            "now_ms": NOW,
        }
        return training.admit(**(args | changes))

    def finish(self, **changes):
        args = {
            "admission": self.admission,
            "stored_admission": self.admission.record(),
            "character": self.character,
            "state": self.state,
            "definition": self.definition,
            "fight": self.fight,
            "event": self.event,
            "party": PARTY,
            "opening_summon": self.summon,
            "now_ms": NOW,
        }
        return training.finish(**(args | changes))

    def test_expanded_offer_uses_only_native_level_eligibility_and_reuses_cycles(self):
        definitions = native_definitions(training.ASSIGNMENTS)
        for level, count in ((9, 3), (11, 3), (12, 17), (20, 17), (21, 29), (245, 29)):
            with self.subTest(level=level):
                state, accepted = training.enroll(
                    self.character | {"level": level},
                    starting_state(),
                    definitions,
                    {},
                    now_ms=NOW,
                    beta_mode=False,
                )
                self.assertEqual(len(accepted), count)
                self.assertEqual(set(state["running"]), set(accepted))
        state, _, _ = self.finish()
        after, added = training.enroll(
            self.character | {"level": 21},
            state,
            definitions,
            self.cycles,
            now_ms=NOW,
            beta_mode=False,
            add_only=True,
        )
        self.assertEqual(len(added), 26)
        self.assertTrue(set(added).isdisjoint(self.cycles))
        self.assertEqual(after["completed"], [4024])
        self.assertEqual(after["objectives"], [8509])
        self.assertEqual(set(after["running"]) - set(added), {4025, 4026})
        same, duplicate = training.enroll(
            self.character | {"level": 21},
            after,
            definitions,
            self.cycles | added,
            now_ms=NOW,
            beta_mode=False,
            add_only=True,
        )
        self.assertEqual(same, after)
        self.assertFalse(duplicate)

    def test_mixed_sewer_larvae_require_original_public_habitat(self):
        state = self.state | {"running": [4033, 4034, 4040]}
        members = [
            {"id": -61, "ref": 735, "map_id": 546, "instance_id": 0},
            {"id": -62, "ref": 123, "map_id": 546, "instance_id": 0},
            {"id": -63, "ref": 90, "map_id": 546, "instance_id": 0},
        ]
        self.assertEqual(
            self.admit(
                character=self.character | {"map_id": 546, "level": 21},
                state=state,
                active_cycles={4033: 0, 4034: 0, 4040: 0},
                members=members,
            ).qualified_quest_ids,
            (4033, 4034),
        )
        self.assertIsNone(
            self.admit(
                character=self.character | {"map_id": 527, "level": 12},
                state=state,
                active_cycles={4033: 0, 4034: 0},
                members=[row | {"map_id": 527} for row in members],
            )
        )

    def test_scope_accepts_three_exact_assignments_and_waits_four_days(self):
        self.assertEqual(self.state["running"], [4024, 4025, 4026])
        same, earned = training.enroll(
            self.character,
            self.state,
            self.definitions,
            self.cycles,
            now_ms=NOW + PERIOD - 1,
            beta_mode=False,
        )
        self.assertEqual((same, earned), (self.state, {}))
        completed, _, _ = self.finish()
        reset, earned = training.enroll(
            self.character,
            completed,
            self.definitions,
            self.cycles,
            now_ms=NOW + PERIOD,
            beta_mode=False,
        )
        self.assertEqual(earned, {4024: 1, 4025: 1, 4026: 1})
        self.assertNotIn(8509, reset["objectives"])
        self.assertEqual(reset["running"], [4024, 4025, 4026])

    def test_offer_and_whistle_require_real_eligibility_and_bound_item(self):
        for character in (
            self.character | {"level": 8},
            self.character | {"map_id": 500},
            self.character | {"instance_id": 8},
        ):
            with self.subTest(character=character), self.assertRaises(ValueError):
                training.enroll(
                    character,
                    starting_state(),
                    self.definitions,
                    {},
                    now_ms=NOW,
                    beta_mode=False,
                )
        with self.assertRaises(ValueError):
            training.arm(
                self.character,
                self.state,
                self.definition,
                self.cycles,
                generation=GENERATION,
                item_uid=UID + 1,
                now_ms=NOW,
                beta_mode=False,
                in_fight=False,
            )
        with self.assertRaises(ValueError):
            training.arm(
                self.character,
                self.state,
                self.definition,
                self.cycles,
                generation=GENERATION,
                item_uid=UID,
                now_ms=NOW,
                beta_mode=False,
                in_fight=True,
            )
        self.assertIsNone(
            self.admit(character=self.character | {"inventory_items": []})
        )

    def test_group_scope_checks_owner_generation_model_and_lease_roster(self):
        self.assertEqual(self.admission.quest_id, 4024)
        self.assertEqual(self.admission.qualified_quest_ids, (4024, 4026))
        self.assertEqual(
            training.Admission.from_record(self.admission.record()),
            self.admission,
        )
        legacy = self.admission.record()
        del legacy["matching_quest_ids"]
        restored = training.Admission.from_record(legacy)
        self.assertEqual(restored.record(), legacy)
        self.assertEqual(restored.qualified_quest_ids, (4024,))
        self.assertEqual(
            self.admit(active_cycles={4026: 0}).qualified_quest_ids, (4026,)
        )
        with self.assertRaises(ValueError):
            training.Admission.from_record(self.admission.record() | {"group_id": 0})
        with self.assertRaises(ValueError):
            training.Admission.from_record(
                legacy | {"matching_quest_ids": [4024, 4025]}
            )
        for changes in (
            {"generation": "8" * 32},
            {"fight_model": 1},
            {"group_id": 0},
            {"now_ms": NOW + PERIOD},
            {"party": ((20, 21),)},
            {"party": (OWNER, OWNER)},
            {"members": [self.group[0] | {"ref": 4689}]},
            {"members": [self.group[0] | {"instance_id": 5}]},
            {"whistle": replace(self.whistle, account_id=21)},
        ):
            with self.subTest(changes=changes):
                self.assertIsNone(self.admit(**changes))

    def test_win_requires_authenticated_native_opening_summon_and_admitted_party(self):
        for changes in (
            {"opening_summon": None},
            {"opening_summon": replace(self.summon, event_id=1003)},
            {"opening_summon": replace(self.summon, effect_id=254598, owner_id=20)},
            {"opening_summon": replace(self.summon, state_id=2)},
            {"party": (OWNER,)},
            {"event": self.event | {"original_monsters": [[-32, 2617]]}},
            {"event": self.event | {"original_monsters": [[-42, 2616]]}},
            {"event": self.event | {"original_monsters": [[-31, 2616]] * 2}},
            {"stored_admission": self.admission.record() | {"group_id": 41}},
            {"now_ms": NOW + PERIOD},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.finish(**changes), (self.state, [], False))
        self.fight.native_summon_registrations[31]["authority"]["breed_id"] = 4687
        self.assertEqual(self.finish(), (self.state, [], False))

    def test_exact_win_settles_one_objective_once_using_existing_cycle(self):
        completed, rewards, changed = self.finish(
            opening_summon=replace(self.summon, effect_id=254598),
            party=(*PARTY, (84, 85)),
        )
        self.assertTrue(changed)
        self.assertEqual(completed["completed"], [4024])
        self.assertEqual(completed["objectives"], [8509])
        self.assertEqual(completed["running"], [4025, 4026])
        self.assertEqual([r["d"] for r in rewards], [7149, 7150])
        self.assertEqual(self.finish(state=completed), (completed, [], False))

    def test_opening_witness_reads_the_native_family_307_creation_packet(self):
        from wakfu_server import combat_percedal_start
        from wakfu_server.combat_entity_creation_delivery import (
            immediate_entity_creation,
        )

        def creation(source):
            # Native ProtoRunningEffect's uid, definition, value, and caster.
            effect = bytes.fromhex("082118" + source + "20d324300a")
            opcode, payload = immediate_entity_creation(44, 1, 307, effect)
            return {"opcode": opcode, "payload_hex": payload.hex()}

        self.fight.native_start_event_delivered = True
        self.fight.native_summon_creation_deliveries = {31: creation("c9c40f")}
        self.assertEqual(
            combat_percedal_start.witness(self.fight, self.admission), self.summon
        )
        self.fight.native_summon_creation_deliveries = {31: creation("cbc40f")}
        self.assertIsNone(combat_percedal_start.witness(self.fight, self.admission))
