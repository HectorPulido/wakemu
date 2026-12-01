"""Exact Plantala source and original personal encounter progression."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import pandalucia_plantala_encounter as plantala
from wakfu_server.achievements import source_quest_encounters as source


class PlantalaLureTests(unittest.TestCase):
    def setUp(self):
        path = source.SOURCE.with_name("pandalucia-plantala-lure.v1.json")
        self.profile = source._read_document(path)
        (self.binding,) = self.profile["bindings"]
        (self.definition,) = self.profile["definitions"]
        documents = patch.object(
            source, "registered_documents", return_value=(self.profile,)
        )
        documents.start()
        self.addCleanup(documents.stop)
        self.addCleanup(source._references.cache_clear)
        source._references.cache_clear()
        self.owner = dict(
            id=7,
            account_id=2,
            map_id=1252,
            instance_id=0,
            x=2,
            y=-58,
            z=-80,
            level=141,
        )
        self.members = [dict(id=-501, ref=5035), dict(id=-502, ref=5036)]
        self.group_key = (1252, 0, 55)
        self.receipt = dict(
            schema=source.SCHEMA,
            binding=plantala.BINDING,
            owner=7,
            source_sha256=source.digest(self.profile),
            group_key=list(self.group_key),
            members=self.members,
        )
        self.body = source._source_body(self.binding)
        self.db = Mock()
        self.store = Mock()
        self.store.connection.side_effect = lambda: nullcontext(self.db)
        self.store.character.return_value = self.owner
        self.groups = SimpleNamespace(lock=nullcontext())

    def test_installed_dual_effects_require_placement_before_lure(self):
        self.assertTrue(source.recognizes(1252, self.body))
        state = dict(
            running=[4663, 4664], objectives=[9600, 9610], variables={}, completed=[]
        )
        self.assertFalse(plantala.lure_ready(state, is_hero=False))
        state["objectives"].append(9601)
        self.assertTrue(plantala.lure_ready(state, is_hero=False))
        self.assertFalse(plantala.lure_ready(state, is_hero=True))
        state["objectives"].extend([9611, 9612])
        self.assertTrue(plantala.lure_ready(state, is_hero=False))
        state["objectives"].append(9613)
        self.assertFalse(plantala.lure_ready(state, is_hero=False))
        mutated = deepcopy(self.binding)
        mutated["action"]["effects"][1]["criterion"] = ""
        with self.assertRaisesRegex(ValueError, "reviewed dual callback"):
            plantala.validate_binding(mutated)

    def test_source_defers_placement_then_reserves_exact_five_second_lure(self):
        now = [100]
        self.store.now.side_effect = lambda: datetime.fromtimestamp(
            now[0], timezone.utc
        )
        state = dict(
            running=[4663, 4664], objectives=[9600, 9610], variables={}, completed=[]
        )
        saved = {}

        def execute(sql, params):
            if "native_quest_metadata_definitions" in sql:
                row = {"data": {"native": self.definition}}
            elif "account_hero_rosters" in sql:
                row = None
            else:
                payload = saved.get(params[1])
                row = None if payload is None else {"payload": payload}
            return SimpleNamespace(fetchone=lambda: row)

        def record(_db, _character_id, key, value):
            saved[key] = value
            return True

        self.db.execute.side_effect = execute
        with (
            patch.object(source.storage, "load_locked", return_value=state),
            patch.object(source.storage, "record_event", side_effect=record),
            patch.object(source, "_owner"),
            patch.object(source, "_source_position"),
            patch.object(source, "_publication", return_value=True),
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch.object(plantala, "retained_group", return_value=None),
            patch.object(source, "_spawn", return_value=self.receipt) as spawn,
            patch.dict(
                sys.modules,
                {
                    "wakfu_server.combat_monster_world": SimpleNamespace(
                        spawn_group=Mock(return_value=b"group")
                    )
                },
            ),
        ):
            interaction = source.interact(
                self.store,
                self.groups,
                2,
                4,
                self.owner,
                self.body,
                loaded=True,
                blocked=False,
            )
            self.assertFalse(interaction["handled"])
            state["objectives"].append(9601)
            start = source.interact(
                self.store,
                self.groups,
                2,
                4,
                self.owner,
                self.body,
                loaded=True,
                blocked=False,
            )
            ticket = start["ticket"]
            self.assertEqual(ticket["due_ms"], 105_000)
            early = source.complete_operation(
                self.store,
                self.groups,
                2,
                4,
                self.owner,
                ticket,
                loaded=True,
                blocked=False,
            )
            self.assertEqual(early["ticket"], ticket)
            spawn.assert_not_called()
            now[0] += 5
            finished = source.complete_operation(
                self.store,
                self.groups,
                2,
                4,
                self.owner,
                ticket,
                loaded=True,
                blocked=False,
            )
            self.assertEqual(finished["target"], self.members[0])
            self.assertEqual(finished["scene_packet"], (12608, b"group"))
            self.assertTrue(
                spawn.call_args.kwargs["spawn_key"].endswith(ticket["token"])
            )
            replay = source.complete_operation(
                self.store,
                self.groups,
                2,
                4,
                self.owner,
                ticket,
                loaded=True,
                blocked=False,
            )
            self.assertIsNone(replay["target"])
            spawn.assert_called_once()

    def test_personal_group_stays_owned_and_victory_retry_can_create_a_new_group(self):
        selected = dict(key=self.group_key, members=self.members)
        self.db.execute.return_value.fetchall.return_value = [
            dict(
                character_id=7,
                event_key="quest-source-actor:501",
                payload=self.receipt,
            )
        ]
        self.assertEqual(source.visible_groups(self.db, [selected], 7), [selected])
        self.assertEqual(source.visible_groups(self.db, [selected], 8), [])
        with self.assertRaisesRegex(ValueError, "another character"):
            source.admit(self.db, dict(self.owner, id=8), self.members, self.group_key)

        self.db.execute.return_value.fetchone.return_value = {"payload": self.receipt}
        self.assertTrue(
            plantala.owns_group(self.db, self.owner, self.members, self.group_key)
        )
        for status in ("available", "defeated"):
            with self.subTest(status=status):
                self.db.execute.return_value.fetchone.side_effect = [
                    {"payload": self.receipt},
                    dict(status=status, members=self.members),
                ]
                retained = plantala.retained_group(self.db, self.owner, self.binding)
                self.assertEqual(
                    retained, self.receipt if status == "available" else None
                )

    def test_durable_win_credits_victory_and_requires_actual_owner_damage(self):
        owner = SimpleNamespace(controlled=True, owner_id=2, team=0)
        enemy = SimpleNamespace(controlled=False, team=1, hp=0)
        deaths = [dict(kind="death", actor_id=row["id"]) for row in self.members]
        events = deaths + [
            dict(kind="damage", source_id=7, target_id=-501, amount=32, sequence=5),
            dict(kind="damage", source_id=-502, target_id=7, amount=0, sequence=6),
            dict(kind="damage", source_id=8, target_id=-501, amount=21, sequence=7),
            dict(kind="damage", source_id=-909, target_id=7, amount=22, sequence=8),
        ]
        fight = SimpleNamespace(
            id=123,
            phase="finished",
            winner=0,
            events=events,
            actors={7: owner, -501: enemy, -502: enemy},
        )
        saved = {"payload": dict(self.receipt, fight_id=123)}
        settled = dict(status="defeated", members=self.members)
        participant = dict(status="finished", team=0)
        with patch.object(source, "_advance", return_value=[]) as advance:
            self.db.execute.return_value.fetchone.side_effect = [
                saved,
                settled,
                participant,
            ]
            source.settle(self.db, self.store, self.owner, fight, self.members)
            self.assertEqual(
                [call.args[3]["objective_id"] for call in advance.call_args_list],
                [9611, 9612],
            )
            advance.reset_mock()
            fight.events = events + [
                dict(kind="damage", source_id=-502, target_id=7, amount=2, sequence=9)
            ]
            self.db.execute.return_value.fetchone.side_effect = [
                saved,
                settled,
                participant,
            ]
            source.settle(self.db, self.store, self.owner, fight, self.members)
            self.assertEqual(
                [call.args[3]["objective_id"] for call in advance.call_args_list],
                [9611, 9612, 9613],
            )
            self.assertEqual(
                advance.call_args.kwargs["evidence"]["damage"]["sequence"], 9
            )
            advance.reset_mock()
            fight.events = [
                dict(
                    kind="administrative_outcome",
                    command="!winfight",
                    winner=0,
                    account_id=2,
                    character_id=7,
                )
            ]
            self.db.execute.return_value.fetchone.side_effect = [
                saved,
                settled,
                participant,
            ]
            source.settle(self.db, self.store, self.owner, fight, self.members)
            self.assertEqual(
                [call.args[3]["objective_id"] for call in advance.call_args_list],
                [9611],
            )
