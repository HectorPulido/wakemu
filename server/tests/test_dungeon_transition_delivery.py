import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from wakfu_server import dungeon_entry_payment, dungeon_instances, quest_inventory
from wakfu_server import dungeon_transition_delivery as delivery
from wakfu_server.achievements import native_dungeon_entry_objectives
from wakfu_server.application.session_combat import CombatSessionMixin
from wakfu_server.application.session_travel import TravelSessionMixin
from wakfu_server.dungeon_transition_recovery import DungeonHydrationDeferred
from wakfu_server.position_buffer import PositionOwnerBusy


class TravelWorker(TravelSessionMixin, CombatSessionMixin):
    """Exercise the real worker and inventory publisher without a socket."""


class DungeonTransitionDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.event = {
            "event_id": 4,
            "character_id": 27,
            "session_generation": "lease-a",
            "source_map_id": 527,
            "source_instance_id": 0,
            "source_x": -245,
            "source_y": -90,
            "source_z": 2,
            "destination_map_id": 1086,
            "destination_instance_id": 144115188075855873,
            "destination_x": 4,
            "destination_y": -12,
            "destination_z": 0,
        }
        self.source = {
            "map_id": 527,
            "instance_id": 0,
            "x": -245,
            "y": -90,
            "z": 2,
        }
        self.destination = {
            "map_id": 1086,
            "instance_id": 144115188075855873,
            "x": 4,
            "y": -12,
            "z": 0,
        }
        self.store = object()

    def invoke(self, **overrides):
        values = {
            "worker_generation": "lease-a",
            "current_location": lambda: dict(self.source),
            "in_fight": lambda: False,
            "bootstrap": lambda _event: True,
        }
        values.update(overrides)
        return delivery.deliver_pending_transitions(
            self.store,
            9,
            "lease-a",
            27,
            **values,
        )

    def worker(self, source, destination):
        session = TravelWorker()
        session.state = SimpleNamespace(
            character=source,
            selected=True,
            loaded=True,
            account_id=9,
            generation="lease-a",
            fight=None,
            combat_session=None,
            last_dungeon_transition_report=None,
            connection=object(),
            service="world",
        )
        session.poll_astrub_cat_story = Mock(return_value=None)
        session.cancel_crafting = Mock()
        session.mark_static_sync_pending = Mock()
        runtime = session.runtime = MagicMock()
        runtime.DUNGEON_ROOM_RUNTIME_AVAILABLE = False
        runtime.dungeon_transition_delivery = delivery
        runtime.dungeon_hydration.prepare_transition.return_value = SimpleNamespace(
            character=destination, packets=()
        )
        runtime.rich_inventory_packet.return_value = (13078, b"rich")
        return session

    def test_paid_entry_refreshes_before_ack_and_retry_never_recharges(self):
        reference = 16833  # Bilbyza VIP pass, removed before destination hydration.
        self.assertIn(reference, quest_inventory.REFERENCES)
        key = dict(character_id=27, reference=reference, quantity=1)
        session = self.worker(
            dict(self.source, id=27, quest_items=[key]),
            dict(self.destination, id=27, quest_items=[]),
        )
        event = dict(self.event, transition_kind="enter")
        hydrated = [(13046, b"format 10 without pass"), (13974, b"destination")]
        plan = session.runtime.dungeon_hydration.prepare_transition.return_value
        plan.packets = hydrated
        sent = []
        session.runtime.send.side_effect = lambda _, service, *packet: sent.append(
            packet
        )

        def acknowledge(*args):
            sent.append("ack")
            if sent.count("ack") == 1:
                raise PositionOwnerBusy("retry")
            return True

        with (
            patch.object(
                dungeon_instances,
                "pending_transitions",
                side_effect=[
                    (event,),
                    (event,),
                    (),
                ],
            ),
            patch.object(
                dungeon_instances, "acknowledge_transition", side_effect=acknowledge
            ),
            patch.object(
                native_dungeon_entry_objectives, "from_worker", return_value=[]
            ),
            patch.object(dungeon_entry_payment, "consume") as consume,
            patch.dict(
                sys.modules,
                {
                    "wakfu_server.inventory_move": SimpleNamespace(
                        synchronization=lambda actor: (13713, b"bags")
                    )
                },
            ),
            patch(
                "wakfu_server.exploration_secrets.account_packet",
                return_value=(13873, b"account"),
            ),
        ):
            for state in ("transition_owner_busy", "delivered", "idle"):
                result = session.deliver_dungeon_transitions(before_action=True)
                self.assertEqual(result["state"], state)
            consume.assert_not_called()
        bags = [(13713, b"bags"), (13078, b"rich")]
        tail = [(13873, b"account"), "ack"]
        self.assertEqual(sent, (hydrated + bags + tail) * 2)

    def test_public_identity_only_travel_keeps_personal_and_account_updates(self):
        from wakfu_server.items import account_quest_inventory

        self.assertIn(17538, quest_inventory.REFERENCES)
        self.assertIn(16834, account_quest_inventory.REFERENCES)
        for reference, destination in ((17538, 591), (16834, 553)):
            with self.subTest(reference=reference):
                keys, deltas = [], []
                if reference == 17538:
                    keys = [dict(character_id=27, reference=reference, quantity=1)]
                    deltas = [(13879, struct.pack(">qBi", 27, 1, reference))]
                saved = dict(
                    self.destination,
                    id=27,
                    map_id=destination,
                    instance_id=0,
                    quest_items=[],
                )
                session = self.worker(dict(self.source, id=27, quest_items=keys), saved)
                bootstrap = [(13256, b""), (13974, b"identity")]
                session.runtime.owned_native_bootstrap.return_value = bootstrap
                sent = []
                session.runtime.send.side_effect = lambda _, service, *p: sent.append(p)
                with (
                    patch.dict(
                        sys.modules,
                        {
                            "wakfu_server.inventory_move": SimpleNamespace(
                                synchronization=lambda actor: (13713, b"bags")
                            )
                        },
                    ),
                    patch(
                        "wakfu_server.exploration_secrets.account_packet",
                        return_value=(13873, b"account"),
                    ),
                ):
                    session.publish_public_transport(
                        dict(
                            direction=-1,
                            item_payment=dict(reference=reference, quantity=1),
                        ),
                        saved,
                        generic_route=True,
                    )
                self.assertEqual(
                    sent,
                    bootstrap
                    + [(13713, b"bags"), (13078, b"rich")]
                    + deltas
                    + [(13873, b"account")],
                )

    def test_entry_objective_follows_bootstrap_and_precedes_ack(self):
        session = self.worker(dict(self.source, id=27), dict(self.destination, id=27))
        payload = struct.pack(">qi", 27, 4286)
        event = dict(
            self.event,
            transition_kind="enter",
            mission_packets=[[13832, payload.hex()]],
        )
        sent = []
        session.runtime.dungeon_hydration.prepare_transition.return_value.packets = [
            (13974, b"destination")
        ]
        session.runtime.send.side_effect = lambda _, service, *packet: sent.append(
            packet
        )
        session.publish_entry_inventory = Mock()
        session.publish_settled_quest_packets = sent.extend
        with (
            patch.object(
                dungeon_instances, "pending_transitions", return_value=(event,)
            ),
            patch.object(
                dungeon_instances,
                "acknowledge_transition",
                side_effect=lambda *args: sent.append("ack") or True,
            ),
            patch.object(
                native_dungeon_entry_objectives, "from_worker", return_value=[]
            ),
        ):
            result = session.deliver_dungeon_transitions(before_action=True)
        self.assertEqual(result["state"], "delivered")
        self.assertEqual(sent, [(13974, b"destination"), (13832, payload), "ack"])

    def test_owned_transfer_keeps_quest_summary_without_queued_second_xp_gain(self):
        from wakfu_server.application import owned_story_generic_entry_dispatch

        # Nemotilus boarding. Native 13613 runs after format10 on the UI queue.
        session = self.worker(
            dict(self.source, id=27, map_id=1096, instance_id=42),
            dict(self.destination, id=27, map_id=1098, xp=17_730_191),
        )
        event = dict(
            self.event,
            transition_kind="enter",
            source_map_id=1096,
            source_instance_id=42,
            destination_map_id=1098,
        )
        delta = (13613, struct.pack(">BBqqhB", 1, 1, 27, 1_800_000, 1, 0))
        completed = (13422, struct.pack(">qiq", 27, 3010, 123))
        wallet = (12753, struct.pack(">q", 23140))
        next_quest = (13205, struct.pack(">qi", 27, 3011))
        source = [completed, delta, wallet, next_quest]
        snapshot = (13046, b"absolute XP")
        session.runtime.dungeon_hydration.prepare_transition.return_value.packets = [
            snapshot
        ]
        sent = []
        session.runtime.send_batch.side_effect = (
            lambda _, service, packets: sent.extend(packets)
        )
        session.runtime.send.side_effect = lambda _, service, *packet: sent.append(
            packet
        )
        session.publish_entry_inventory = Mock()
        with (
            patch(
                "wakfu_server.dungeon_position_barrier.run_party_entry",
                return_value={"source_packets": source},
            ),
            patch.object(
                dungeon_instances, "pending_transitions", return_value=(event,)
            ),
            patch.object(
                dungeon_instances,
                "acknowledge_transition",
                side_effect=lambda *args: sent.append("ack") or True,
            ),
            patch.object(
                native_dungeon_entry_objectives, "from_worker", return_value=[]
            ),
        ):
            owned_story_generic_entry_dispatch._transition(
                session, {}, struct.pack(">qHH", 27261, 0, 0), owned=True
            )
        self.assertEqual(sent, [completed, wallet, next_quest, snapshot, "ack"])
        self.assertEqual(source, [completed, delta, wallet, next_quest])

    def test_hydration_covers_outbox_and_arrival_xp_but_not_new_rewards(self):
        session = self.worker(dict(self.source, id=27), dict(self.destination, id=27))
        delta = (13613, struct.pack(">BBqqhB", 1, 1, 27, 900, 0, 0))
        progress = (13832, struct.pack(">qi", 27, 4286))
        arrival = (13832, struct.pack(">qi", 27, 4287))
        event = dict(
            self.event,
            transition_kind="enter",
            mission_packets=[[op, data.hex()] for op, data in (progress, delta)],
        )
        session.queue_dungeon_entry_missions(
            dict(
                instance_id=self.destination["instance_id"],
                entry_mission_packets=[arrival, delta],
            )
        )
        sent = []
        session.publish_entry_inventory = Mock()
        session.publish_settled_quest_packets = sent.extend
        with (
            patch.object(
                dungeon_instances, "pending_transitions", return_value=(event,)
            ),
            patch.object(
                dungeon_instances, "acknowledge_transition", return_value=True
            ),
            patch.object(
                native_dungeon_entry_objectives, "from_worker", return_value=[delta]
            ),
        ):
            result = session.deliver_dungeon_transitions(before_action=True)
        self.assertEqual(result["state"], "delivered")
        self.assertEqual(sent, [progress, arrival, delta])
        self.assertIsNone(session.state.owned_entry_quest_packets)

    def test_free_entry_doors_and_exit_use_their_own_publications(self):
        for kind, map_id, inventory, objectives in (
            ("enter", 527, 1, 1),
            ("door", 1086, 0, 0),
            ("exit", 1086, 0, 0),
            ("exit", 1075, 1, 0),
        ):
            with self.subTest(kind=kind, map_id=map_id):
                source = dict(
                    self.source if kind == "enter" else self.destination, map_id=map_id
                )
                destination = self.source if kind == "exit" else self.destination
                session = self.worker(dict(source, id=27), dict(destination, id=27))
                session.publish_entry_inventory = Mock()
                event = dict(self.event, transition_kind=kind)
                event.update({f"source_{k}": v for k, v in source.items()})
                event.update({f"destination_{k}": v for k, v in destination.items()})
                with (
                    patch.object(
                        dungeon_instances, "pending_transitions", return_value=(event,)
                    ),
                    patch.object(
                        dungeon_instances, "acknowledge_transition", return_value=True
                    ),
                    patch.object(
                        native_dungeon_entry_objectives, "from_worker", return_value=[]
                    ) as settle,
                ):
                    result = session.deliver_dungeon_transitions(before_action=True)
                self.assertEqual(result["state"], "delivered")
                self.assertEqual(session.publish_entry_inventory.call_count, inventory)
                self.assertEqual(settle.call_count, objectives)
                if inventory:
                    session.publish_entry_inventory.assert_called_once_with(
                        dict(source, id=27), personal_quests_loaded=True
                    )

    def test_delivery_uses_the_canonical_dynamic_instance_registry(self):
        self.assertIs(delivery.dungeon_instances, dungeon_instances)
        with (
            patch.object(
                dungeon_instances, "pending_transitions", return_value=(self.event,)
            ) as pending,
            patch.object(
                dungeon_instances, "acknowledge_transition", return_value=True
            ) as acknowledge,
        ):
            result = self.invoke()
        self.assertEqual(result["state"], "delivered")
        pending.assert_called_once_with(self.store, 9, "lease-a", 27)
        acknowledge.assert_called_once_with(self.store, 9, "lease-a", 27, 4)

    def test_party_companion_can_walk_before_its_entry_is_delivered(self):
        with (
            patch.object(
                delivery.dungeon_instances,
                "pending_transitions",
                return_value=(self.event,),
            ),
            patch.object(
                delivery.dungeon_instances, "acknowledge_transition", return_value=True
            ) as ack,
        ):
            result = self.invoke(
                current_location=lambda: {
                    **self.source,
                    "x": self.source["x"] + 3,
                    "y": self.source["y"] - 2,
                }
            )
        self.assertEqual(result["state"], "delivered")
        ack.assert_called_once()

    def test_stale_worker_generation_does_not_query_or_send(self):
        with patch.object(delivery.dungeon_instances, "pending_transitions") as pending:
            result = self.invoke(worker_generation="lease-old")
        self.assertEqual(result["state"], "stale_generation")
        pending.assert_not_called()

    def test_combat_defers_without_bootstrap_or_ack(self):
        with (
            patch.object(
                delivery.dungeon_instances,
                "pending_transitions",
                return_value=(self.event,),
            ),
            patch.object(delivery.dungeon_instances, "acknowledge_transition") as ack,
        ):
            bootstrap = Mock(return_value=True)
            result = self.invoke(in_fight=lambda: True, bootstrap=bootstrap)
        self.assertEqual(result["state"], "deferred_combat")
        self.assertEqual(result["pending_event_ids"], (4,))
        bootstrap.assert_not_called()
        ack.assert_not_called()

    def test_stale_worker_scene_recovers_from_authoritative_pending_destination(self):
        unrelated = {**self.destination, "map_id": 527}
        with (
            patch.object(
                delivery.dungeon_instances,
                "pending_transitions",
                return_value=(self.event,),
            ),
            patch.object(
                delivery.dungeon_instances, "acknowledge_transition", return_value=True
            ) as ack,
        ):
            bootstrap = Mock(return_value=True)
            result = self.invoke(
                current_location=lambda: unrelated, bootstrap=bootstrap
            )
        self.assertEqual(result["state"], "delivered")
        bootstrap.assert_called_once_with(self.event)
        ack.assert_called_once_with(self.store, 9, "lease-a", 27, 4)

    def test_destination_change_during_preparation_retries_without_ack(self):
        with (
            patch.object(
                delivery.dungeon_instances,
                "pending_transitions",
                return_value=(self.event,),
            ),
            patch.object(delivery.dungeon_instances, "acknowledge_transition") as ack,
        ):
            result = self.invoke(
                bootstrap=Mock(
                    side_effect=DungeonHydrationDeferred("destination changed")
                )
            )
        self.assertEqual(result["state"], "session_or_destination_changed")
        self.assertEqual(result["pending_event_ids"], (4,))
        ack.assert_not_called()

    def test_partial_bootstrap_keeps_event_pending_then_retry_acks(self):
        with (
            patch.object(
                delivery.dungeon_instances,
                "pending_transitions",
                return_value=(self.event,),
            ),
            patch.object(
                delivery.dungeon_instances,
                "acknowledge_transition",
                return_value=True,
            ) as ack,
        ):
            partial = self.invoke(bootstrap=lambda _event: False)
            ack.assert_not_called()
            retried = self.invoke(bootstrap=lambda _event: True)
        self.assertEqual(partial["state"], "bootstrap_incomplete")
        self.assertEqual(partial["pending_event_ids"], (4,))
        self.assertEqual(retried["state"], "delivered")
        ack.assert_called_once_with(self.store, 9, "lease-a", 27, 4)

    def test_generation_change_during_bootstrap_does_not_ack(self):
        with (
            patch.object(
                delivery.dungeon_instances,
                "pending_transitions",
                return_value=(self.event,),
            ),
            patch.object(
                delivery.dungeon_instances,
                "acknowledge_transition",
                side_effect=ValueError("session replaced"),
            ) as ack,
        ):
            result = self.invoke()
        self.assertEqual(result["state"], "session_or_destination_changed")
        self.assertEqual(result["pending_event_ids"], (4,))
        ack.assert_called_once()

    def test_rejects_ambiguous_worker_combat_state(self):
        with patch.object(
            delivery.dungeon_instances,
            "pending_transitions",
            return_value=(self.event,),
        ):
            with self.assertRaisesRegex(ValueError, "combat state must be boolean"):
                self.invoke(in_fight=lambda: None)


if __name__ == "__main__":
    unittest.main()
