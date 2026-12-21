"""Only final NPC summon removals may skip the intermediate KO gesture."""

from copy import deepcopy
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server.wakia_bridge.wakfu_ai.bridge import npc_retirement


def state(action, status, identity=89, fight=3889):
    return 12727, struct.pack(">iiiqB", fight, action, -1, identity, status)


class NpcRetirementTests(unittest.TestCase):
    def setUp(self):
        self.actor = SimpleNamespace(
            id=89,
            controlled=False,
            hp=0,
            native_world_property_counts={47: 1},
            native_world_properties=frozenset({47}),
            native_fight_property_counts={3: 2, 51: -1, 19: 0},
            native_fight_properties=frozenset({3, 51}),
            native_death_status=dict(
                source="fresh.bjm.constructor",
                actor_kind="bje",
                mwD=True,
                dtM_status=None,
                last_writer="owned.aTS.F.type2",
            ),
        )
        self.native = SimpleNamespace(
            fight=SimpleNamespace(id=3889, actors={89: self.actor}),
            _reported_deaths={89},
            native_action_id=129,
            awaiting_ack=3,
        )
        self.flush = (13420, struct.pack(">i", 3889))
        self.pair = (state(128, 0), state(129, 2), self.flush)

    def test_brackets_state_zero_in_fifo_and_restores_before_final_removal(self):
        before = deepcopy(self.native)
        preceding = ((12613, b"effect"), self.flush)
        tail = ((12502, b"end"), self.flush)
        packets = (*preceding, *self.pair, *tail)
        with patch.object(
            npc_retirement, "retired_summon_actor", return_value=True
        ) as proof:
            projected = npc_retirement.project_retirements(self.native, packets)
        proof.assert_called_once_with(self.native.fight, 89)

        def frame(count):
            # Format 26 includes world then fight. Only fight 19 is NO_KO.
            body = struct.pack(
                ">BBHbbBH6b", 26, 1, 1, 47, 1, 1, 3, 3, 2, 19, count, 51, -1
            )
            return 12873, struct.pack(">iqh", 3889, 89, len(body)) + body

        self.assertEqual(
            projected,
            (
                *preceding,
                frame(1),
                self.pair[0],
                frame(0),
                *self.pair[1:],
                *tail,
            ),
        )
        self.assertEqual(self.native, before)

    def test_no_ordinary_corpse_or_unconfirmed_receipt(self):
        self.assertEqual(
            npc_retirement.project_retirements(self.native, self.pair), self.pair
        )
        with patch.object(
            npc_retirement, "retired_summon_actor", side_effect=ValueError
        ):
            self.assertEqual(
                npc_retirement.project_retirements(self.native, self.pair), self.pair
            )

    def test_no_living_owned_reversible_or_unverified_actor(self):
        with patch.object(npc_retirement, "retired_summon_actor", return_value=True):
            for changes in (
                dict(hp=1),
                dict(controlled=True),
                dict(native_world_property_counts=None),
                dict(native_fight_property_counts={3: 2}),
                dict(
                    native_death_status={
                        **self.actor.native_death_status,
                        "pending_restoration": True,
                    }
                ),
                dict(
                    native_death_status={**self.actor.native_death_status, "mwD": False}
                ),
                dict(
                    native_death_status={
                        **self.actor.native_death_status,
                        "last_writer": "owned.aTS.F.type0",
                    }
                ),
            ):
                with self.subTest(changes=changes):
                    native = deepcopy(self.native)
                    vars(native.fight.actors[89]).update(changes)
                    self.assertEqual(
                        npc_retirement.project_retirements(native, self.pair), self.pair
                    )
            with patch.object(
                npc_retirement, "pending_restoration_uids", return_value=(1,)
            ):
                self.assertEqual(
                    npc_retirement.project_retirements(self.native, self.pair),
                    self.pair,
                )

    def test_requires_unambiguous_contiguous_final_pair(self):
        ko, death, fence = self.pair
        with patch.object(npc_retirement, "retired_summon_actor") as proof:
            for packets in (
                (ko, fence),
                (death, fence),
                (ko, death),
                (ko, (12613, b"effect"), death, fence),
                (ko, state(129, 2, identity=90), fence),
                (ko, state(130, 2), fence),
                (ko, state(129, 2, fight=4), fence),
                (ko, death, fence, state(130, 1)),
                (ko, (12727, death[1][:-1]), fence),
                (ko, death, (13420, b"")),
            ):
                with self.subTest(packets=packets):
                    self.assertEqual(
                        npc_retirement.project_retirements(self.native, packets),
                        packets,
                    )
        proof.assert_not_called()
