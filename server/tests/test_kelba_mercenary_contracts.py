"""Kelba-owned timed sources, native choice and explicit dungeon results."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import kelba_mercenary_occupations
from wakfu_server.achievements import combat_mission_activation
from wakfu_server.achievements import kelba_mercenary_smuggler as ferry
from wakfu_server.npc_dialogue import NODE_RESPONSE


class KelbaMercenaryContractsTests(unittest.TestCase):
    def test_bridge_fight_omits_only_the_owned_bandits_initial_immunity(self):
        from wakfu_server.achievements import source_quest_encounters as source
        from wakfu_server.combat_actor_snapshot import initialize_fight_snapshots
        from wakfu_server.combat_npc_initialization import initial_plans
        from wakfu_server.combat_state import Actor, Fight
        from wakfu_server.equipment_stats import effective_character
        from wakfu_server.monsters import owned_instance

        hero = dict(
            id=7,
            account_id=9,
            breed=19,
            level=70,
            hp=60,
            max_hp=60,
            builds={},
            inventory_items=[],
            map_id=943,
            instance_id=0,
            x=-99,
            y=79,
            z=-50,
            active_build_index=0,
        )
        hero["max_hp"] = effective_character(hero)["max_hp"]
        members = [
            owned_instance(ref, 70, -i, map_id=943, x=x, y=y, z=-50)
            for i, (ref, x, y) in enumerate(
                ((3595, -98, 79), (3596, -100, 79), (3597, -99, 81)), 100
            )
        ]
        monsters = {m["id"]: m for m in members}
        key = (943, 0, 81)
        row = next(r for r in source._all_bindings() if r["id"] == ferry.BINDING)
        payload = dict(
            schema=source.SCHEMA,
            owner=7,
            binding=ferry.BINDING,
            source_sha256=source._source_digest(row),
            group_key=list(key),
            members=members,
        )
        db = Mock()
        db.execute.return_value.fetchall.return_value = [
            dict(
                character_id=7,
                event_key=f"quest-source-actor:{-m['id']}",
                payload=payload,
            )
            for m in members
        ]
        db.execute.return_value.fetchone.return_value = dict(payload=payload)
        with patch.object(source, "_publication", return_value=row), patch.object(
            source, "_eligible", return_value=({}, {})
        ) as eligible, patch.object(
            source.storage, "record_event", return_value=True
        ) as record:
            with self.assertRaisesRegex(ValueError, "another character"):
                source.bind_fight(db, None, dict(hero, id=8), 77, members, key)
            eligible.return_value = None
            with self.assertRaisesRegex(ValueError, "active objective"):
                source.bind_fight(db, None, hero, 77, members, key)
            record.assert_not_called()
            eligible.return_value = ({}, {})
            admission = source.bind_fight(db, None, hero, 77, members, key)
            record.return_value = False
            with self.assertRaisesRegex(ValueError, "already admitted"):
                source.bind_fight(db, None, hero, 77, members, key)

        player = Actor(
            7,
            0,
            (-99, 79, -50),
            60,
            6,
            3,
            0,
            70,
            owner_id=9,
            controlled=True,
            max_hp=hero["max_hp"],
        )
        foes = [
            Actor(
                m["id"],
                1,
                (m["x"], m["y"], m["z"]),
                m["hp"],
                m["ap"],
                m["mp"],
                m["initiative"],
                70,
                max_hp=m["max_hp"],
            )
            for m in members
        ]
        cells = {0: {player.position}, 1: {actor.position for actor in foes}}
        fight = Fight(77, [player, *foes], cells[0] | cells[1], cells)
        ordinary = initial_plans(fight, monsters)
        self.assertEqual(
            {identity: plan[:2] for identity, plan in ordinary.items()},
            {m["id"]: (m["ref"], (3523, 1, 0)) for m in members},
        )
        changed = dict(ordinary)
        changed[-100] = (3595, (3523, 1, 0, 1137, 1, 0), ())
        with self.assertRaisesRegex(ValueError, "innate states changed"):
            admission.placement_plans(fight, monsters, changed)
        args = dict(
            characters={7: hero},
            monsters=monsters,
            wp_resources={7: (6, 6), **{m["id"]: (m["wp"], m["wp"]) for m in members}},
            running_effects={identity: () for identity in fight.actors},
            initial_effect_uid=1,
            quest_source_admission=admission,
        )
        initialize_fight_snapshots(fight, **args)
        for actor in foes:
            self.assertEqual(actor.state_ledger.entries, ())
            self.assertTrue(actor.native_controlled_by_ai)
            self.assertEqual(actor.hp, monsters[actor.id]["hp"])
        self.assertEqual(fight.native_effect_uid_next, 1)
        with self.assertRaisesRegex(ValueError, "uninitialized placement"):
            initialize_fight_snapshots(fight, **args)

    def test_occupations_are_exact_map_and_original_effects(self):
        cargo = kelba_mercenary_occupations.occupation(943, 25169)
        self.assertEqual(cargo.duration_ms, 3000)
        self.assertEqual(cargo.effects, [(2239, 1, []), (2240, 4, ["2479"])])
        prayer = kelba_mercenary_occupations.occupation(943, 25255)
        self.assertEqual(
            (prayer.duration_ms, prayer.effects), (5000, [(2269, 1, ["true"])])
        )
        self.assertIsNone(kelba_mercenary_occupations.occupation(949, 25169))

    def test_only_accepted_owner_bridge_reply_unlocks_source(self):
        session = SimpleNamespace(quest_conversation_actor_id=ferry.ACTOR, node_id=None)
        owner = dict(map_id=943, instance_id=0)
        packets = [(NODE_RESPONSE, struct.pack(">i", 0))]
        self.assertTrue(ferry.accepted(session, owner, ferry.CHOICE_BODY, packets))
        self.assertFalse(ferry.accepted(session, owner, ferry.CHOICE_BODY, []))
        self.assertFalse(
            ferry.accepted(
                session, dict(owner, instance_id=1), ferry.CHOICE_BODY, packets
            )
        )
        self.assertFalse(
            ferry.accepted(session, owner, struct.pack(">ii", 3142, 7915), packets)
        )
        session.quest_conversation_actor_id += 1
        self.assertFalse(ferry.accepted(session, owner, ferry.CHOICE_BODY, packets))

    def test_finals_match_only_declared_terminals_and_never_autoaccept(self):
        profile_path = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/achievements"
            / "combat_mission_profiles/kelba-mercenary-finals.json"
        )
        d88, d99 = json.loads(profile_path.read_text())["bindings"]
        cases = (
            (d88, dict(completed_dungeon_id=88, original_breeds=[3696])),
            (d99, dict(completed_dungeon_id=99, original_breeds=[3587])),
        )
        state = dict(running=[], completed=[], objectives=[])
        for rule, event in cases:
            with self.subTest(quest=rule["quest_id"]):
                self.assertTrue(combat_mission_activation._matches(rule, event))
                self.assertFalse(
                    combat_mission_activation._matches(
                        rule, dict(event, completed_dungeon_id=None)
                    )
                )
                self.assertEqual(
                    combat_mission_activation.auto_accept(
                        state,
                        event,
                        [rule],
                        {},
                        character=dict(level=66),
                        store=None,
                        now_ms=0,
                    ),
                    (state, []),
                )
        self.assertFalse(
            combat_mission_activation._matches(
                d99, dict(completed_dungeon_id=99, original_breeds=[3568])
            )
        )

    def test_bridge_spawn_origin_is_pinned_and_requires_walkable_route(self):
        bridge = (-100, 101, -50)
        clearing = ferry.FIGHT_APPROACH
        geometry = SimpleNamespace(
            cells={bridge, clearing}, outgoing={bridge: (clearing,)}
        )
        self.assertEqual(ferry.spawn_origin(geometry, bridge), clearing)
        self.assertEqual(ferry.spawn_origin(geometry, clearing), clearing)
        geometry.outgoing = {}
        with self.assertRaisesRegex(ValueError, "open route"):
            ferry.spawn_origin(geometry, bridge)
