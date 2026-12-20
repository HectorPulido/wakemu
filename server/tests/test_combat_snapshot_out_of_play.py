"""Native OUT_OF_PLAY NPCs never reappear; reversible OFF_PLAY remains visible."""

import unittest

from test_combat_spectator_snapshot import shared_fixture, actor_payload
from wakfu_server.combat_state import Actor
from wakfu_server.combat_global_pv_collections import (
    initialize_global_pv_collections,
    set_global_fighter_status,
)
from wakfu_server.combat_reconnect_snapshot import owned_snapshot
from wakfu_server.combat_ordinary_qi_retirement import complete_ordinary_qi_death
from wakfu_server.combat_qi_fight import (
    install_fresh_actor_slots,
    prepare_fresh_actor_slots,
)
from wakfu_server.combat_spectator_snapshot import current_snapshot
from wakfu_server.combat_spectator_wire import decode_spectator_bootstrap
from wakfu_server.combat_wire import decode_bootstrap
from wakfu_server.combat_shared import Session
from wakfu_server.fight_checkpoint_store import snapshot


class SnapshotOutOfPlayTests(unittest.TestCase):
    def fixture(self, *, controlled=False):
        victim = Actor(
            6 if controlled else -1125899922923521,
            1,
            (2, 0, 0),
            20,
            4,
            2,
            9,
            1,
            owner_id=2 if controlled else None,
            controlled=controlled,
        )
        fight, shared = shared_fixture(victim)
        initialize_global_pv_collections(fight, tuple(fight.actors))
        fight.native_qi_snapshot = dict(x=0, y=0, width=3, height=1, cell_masks=[0] * 3)
        for actor in fight.actors.values():
            actor.physical_radius = 0
            actor.native_fight_property_counts = {}
        registry = prepare_fresh_actor_slots(
            fight, physical_radii={identity: 0 for identity in fight.actors}
        )
        install_fresh_actor_slots(fight, registry)
        fight.ready(1)
        if controlled:
            fight.ready(2)
        fight.apply_damage(5, victim.id, 20)
        self.assertEqual(fight.phase, "active")
        self.assertEqual(fight.actors[victim.id].hp, 0)
        shared.runtime.turn_deadline = None
        shared.runtime.awaiting_ack = None
        shared.ack = None
        return fight, shared, victim.id

    def test_owned_and_spectator_exclude_irreversible_npc_without_hiding_off_play(self):
        cases = (
            ("OFF_PLAY", True),
            ("OFF_PLAY", False),
            ("IN_PLAY", False),
            ("OUT_OF_PLAY", False),
        )
        for status, controlled in cases:
            with self.subTest(status=status, controlled=controlled):
                fight, shared, identity = self.fixture(controlled=controlled)
                expected = {5: 1, -200: 1}
                if status == "OUT_OF_PLAY":
                    self.assertTrue(
                        complete_ordinary_qi_death(fight, fight.actors[identity])
                    )
                elif status == "IN_PLAY":
                    # HP alone must never be used to infer a fighter's status.
                    set_global_fighter_status(fight, identity, status)
                    expected[identity] = 1
                else:
                    expected[identity] = 2
                before = snapshot(fight)
                serialized = []

                def owned_payload(current, actor, session):
                    serialized.append(actor.id)
                    return actor_payload(current, actor)

                packets = owned_snapshot(
                    fight,
                    shared,
                    Session(1, 5, "reconnect", 1134, 0),
                    actor_payload=owned_payload,
                )
                roster = {
                    row["actor_id"]: row["myC"]
                    for row in decode_bootstrap(packets[0][1])["participants"]
                }
                self.assertEqual(roster, expected)
                self.assertCountEqual(serialized, expected)
                spectator = current_snapshot(
                    fight, shared, actor_payload=actor_payload, deadline_ms=123456
                )
                observed = {
                    row["actor_id"]: row["myC"]
                    for row in decode_spectator_bootstrap(spectator[0][1])[
                        "participants"
                    ]
                }
                self.assertEqual(observed, roster)
                self.assertEqual(snapshot(fight), before)

    def test_unverified_out_of_play_is_not_a_retirement_receipt(self):
        fight, shared, identity = self.fixture()
        set_global_fighter_status(fight, identity, "OUT_OF_PLAY")
        with self.assertRaisesRegex(ValueError, "Unverified native snapshot"):
            current_snapshot(fight, shared, actor_payload=actor_payload)
        with self.assertRaisesRegex(ValueError, "Unverified native snapshot"):
            owned_snapshot(
                fight,
                shared,
                Session(1, 5, "reconnect", 1134, 0),
                actor_payload=lambda current, actor, session: actor_payload(
                    current, actor
                ),
            )

    def test_missing_native_fighter_status_rejects_instead_of_using_hp(self):
        fight, shared, identity = self.fixture()
        del fight.native_global_pv_collections["fighter_status"][str(identity)]
        with self.assertRaisesRegex(ValueError, "fighter status"):
            current_snapshot(
                fight, shared, actor_payload=actor_payload, deadline_ms=123456
            )
