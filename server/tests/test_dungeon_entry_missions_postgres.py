"""A paid solo entry retains earned packets until the actual owner sees the map."""

import struct
from unittest.mock import patch

from postgres_case import PostgresCase
import test_dungeon_entry_payment_postgres as payment
from wakfu_server import dungeon_instances, dungeon_transport
from wakfu_server.achievements import owned_quest_encounters


class EntryMissionPostgresTests(PostgresCase):
    player = payment.DungeonEntryPaymentPostgresTests.player
    install_context_policy = (
        payment.DungeonEntryPaymentPostgresTests.install_context_policy
    )
    grant = payment.DungeonEntryPaymentPostgresTests.grant
    quantities = payment.DungeonEntryPaymentPostgresTests.quantities

    def test_paid_entry_retains_packets_only_on_the_owners_live_event(self):
        self.store.clock = lambda: 2_000_000_000.0
        self.install_context_policy()
        player = self.player()
        owner = player["character"]["id"]
        self.grant(owner, 1)
        args = self.store, player["account"], player["generation"], owner
        route = dungeon_transport.resolve_request(
            527, struct.pack(">qiBi", 26842, 2504, 0, 2)
        )
        route["native_destination"] = dict(
            route["native_destination"], item_reference=15133, cyW=1
        )
        earned = [(13832, struct.pack(">qi", owner, 4286)), (13312, b"journal")]

        def initialize(db, session, resolved, *, store):
            session["entry_mission_packets"] = list(earned)

        with patch.object(owned_quest_encounters, "initialize", side_effect=initialize):
            session = dungeon_transport.enter_resolved(
                *args,
                route,
                source_allowed=lambda *_: True,
                criterion_allowed=lambda *_: True,
            )
        self.assertNotIn("entry_mission_packets", session)
        self.assertFalse(self.quantities())
        (pending,) = dungeon_instances.pending_transitions(*args)
        self.assertEqual(
            pending["mission_packets"], [[op, data.hex()] for op, data in earned]
        )
        self.assertEqual(pending["session_generation"], player["generation"])
        self.assertEqual(pending["destination_instance_id"], session["instance_id"])
        self.assertEqual(pending["character_id"], owner)
        with self.store.connection() as db:
            stale = dict(
                session, revision=session["revision"] + 1, entry_mission_packets=earned
            )
            with self.assertRaisesRegex(ValueError, "pending map transition"):
                dungeon_transport._attach_entry_missions(db, stale)
        self.assertEqual(dungeon_instances.pending_transitions(*args), (pending,))
        self.assertTrue(
            dungeon_instances.acknowledge_transition(*args, pending["event_id"])
        )
        self.assertFalse(dungeon_instances.pending_transitions(*args))
