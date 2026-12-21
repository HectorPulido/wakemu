"""Fast NPC presentation must preserve the committed native action and state."""

from copy import deepcopy
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.combat_movement import movement
from wakfu_server.wakia_bridge.wakfu_ai.bridge import npc_playback


def cast_pair(fight=85, actor=-9, action=8, spell=3093, target=(2, 3, 1), increment=1):
    header = struct.pack(">iiiq", fight, action, -1, actor)
    notification = struct.pack(">iiiq", fight, action + increment, -1, actor)
    yy = struct.pack(">qih", spell, spell, 113)
    cell = struct.pack(">iih", *target)
    return (
        (12588, header + yy + struct.pack(">iBB", 0, 0, 0) + cell),
        (12678, notification + struct.pack(">iBB", spell, 0, 0) + yy + cell),
    )


class NpcPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.actor = SimpleNamespace(
            id=-9,
            controlled=False,
            direction=3,
            hp=500,
            position=(2, 4, 1),
            native_world_property_counts={7: 2, 14: -1, 19: 0},
            native_world_properties=frozenset((7, 14)),
        )
        self.fight = SimpleNamespace(id=85, current=self.actor, actors={-9: self.actor})
        self.factory = SimpleNamespace(characters={}, monsters={-9: {"ref": 2142}})
        self.native = SimpleNamespace(
            fight=self.fight, action_id=8, expiration_runtime_factory=self.factory
        )
        self.fence = (13420, struct.pack(">i", 85))
        self.walk = movement(85, 8, -9, [(2, 3, 1), self.actor.position], 3)
        self.pair = cast_pair()

    def project(self, packets):
        return npc_playback.project_packets(self.native, -9, packets)

    def project_walk(self, packets):
        return tuple(npc_playback.project_walk(self.native, -9, packets))

    def assert_unchanged(self):
        self.assertEqual(self.project(self.pair), self.pair)
        walk = (self.walk, self.fence)
        self.assertEqual(self.project_walk(walk), walk)

    def test_full_signed_world_counters_precede_cast_and_do_not_mutate_source(self):
        original = deepcopy(self.native)
        packets = (self.fence, *self.pair, (12613, b"effect"), self.fence)
        # Format 27, present manager, four signed property/count pairs.
        refresh = (
            13046,
            struct.pack(">qhBBH8b", -9, 12, 27, 1, 4, 7, 2, 14, -1, 19, 0, 87, 1),
        )
        self.assertEqual(self.project(packets), (self.fence, refresh, *packets[1:]))
        self.assertEqual(self.native, original)
        self.assertEqual(len(packets), 5)

    def test_self_sacrifice_uses_the_verified_caster_before_retirement(self):
        after = deepcopy(self.native)
        after.fight.current = None
        after.fight.actors[-9].hp = 0
        after.expiration_runtime_factory.monsters.clear()
        packets = (*self.pair, self.fence, (12502, b"end"))
        original = deepcopy(self.native)
        self.assertEqual(
            npc_playback.project_packets(after, -9, packets, before=self.native),
            self.project(packets),
        )
        self.assertEqual(self.native, original)
        for foreign in (False, True):
            before = deepcopy(self.native)
            if foreign:
                before.fight.id += 1
            else:
                before.fight.current.controlled = True
            self.assertEqual(
                npc_playback.project_packets(after, -9, packets, before=before), packets
            )

    def test_pending_start_refresh_cannot_erase_the_cast_or_its_fight_properties(self):
        from wakfu_server.combat_wire import actor_state

        self.actor.native_fight_property_counts = {51: 2, 28: 1, 87: -1}
        after = deepcopy(self.native)
        after.fight.current = None
        after.fight.actors[-9].native_fight_property_counts.clear()
        world = struct.pack(">BH8b", 1, 4, 7, 2, 14, -1, 19, 0, 87, 1)
        fight = struct.pack(">BH6b", 1, 3, 28, 1, 51, 2, 87, -1)
        refresh = (12873, actor_state(12873, 85, -9, b"\x1a" + world + fight))
        for prefix in (
            (),
            ((13494, struct.pack(">iiiqB", 85, 7, -1, -9, 3)), self.fence),
        ):
            packets = (*prefix, *self.pair, self.fence)
            self.assertEqual(
                npc_playback.project_packets(after, -9, packets, before=self.native),
                (*prefix, refresh, self.fence, *self.pair, self.fence),
            )
        # An open group must not gain a new queue boundary.
        packets = (self.walk, *self.pair, self.fence)
        self.assertEqual(
            npc_playback.project_packets(after, -9, packets, before=self.native),
            self.project(packets),
        )

    def test_summon_and_existing_gesture_property_keep_their_real_counters(self):
        self.factory.monsters.clear()
        self.actor.native_summon_source = {"ref": 2102, "caster_id": -7}
        self.actor.native_world_property_counts = {87: 3}
        self.actor.native_world_properties = frozenset((87,))
        refresh = (13046, struct.pack(">qhBBHbb", -9, 6, 27, 1, 1, 87, 3))
        self.assertEqual(self.project(self.pair), (refresh, *self.pair))

    def test_queued_format_26_keeps_both_maps_and_only_marks_the_acting_monster(self):
        from wakfu_server.combat_wire import actor_state

        world = struct.pack(">BH6b", 1, 3, 7, 2, 14, -1, 19, 0)
        fast = struct.pack(">BH8b", 1, 4, 7, 2, 14, -1, 19, 0, 87, 1)
        fight = struct.pack(">BH6b", 1, 3, 51, 1, 87, -4, 28, 0)

        def queued(first=world, second=fight, *, fid=85, actor=-9):
            return 12873, actor_state(12873, fid, actor, b"\x1a" + first + second)

        duplicate = struct.pack(">BH4b", 1, 2, 7, 1, 7, 2)
        unchanged = (
            queued(fid=86),
            queued(actor=-8),
            queued(struct.pack(">BH2b", 1, 1, 87, -3)),
            queued(duplicate),
            queued(second=duplicate),
            queued(world[:-1]),
            queued(second=fight[:-1]),
            (12873, queued()[1][:-1]),
        )
        original = deepcopy(self.native)
        for prefix in (self.pair, (self.walk,)):
            with self.subTest(first=prefix[0][0]):
                tail = (self.fence, queued(), *unchanged, self.fence)
                projected = self.project(prefix + tail)
                self.assertEqual(
                    projected[-len(tail) :],
                    (self.fence, queued(fast), *unchanged, self.fence),
                )
                self.assertEqual(self.native, original)
        self.assertEqual(self.project((queued(),)), (queued(),))

    def test_legacy_source_counts_repeated_properties_and_falls_back_on_disagreement(
        self,
    ):
        del self.actor.native_world_property_counts
        self.actor.native_world_properties = frozenset((7,))
        catalog = {"npc": {"2142": {"world_properties": [7, 7]}}}
        authority = SimpleNamespace(native_property_catalog=Mock(return_value=catalog))
        with patch.dict(
            sys.modules, {"wakfu_server.combat_ordinary_authority": authority}
        ):
            refresh = (13046, struct.pack(">qhBBH4b", -9, 8, 27, 1, 2, 7, 2, 87, 1))
            self.assertEqual(self.project(self.pair), (refresh, *self.pair))
            self.actor.native_world_properties = frozenset((7, 12))
            self.assertEqual(self.project(self.pair), self.pair)
            self.factory.monsters[-9]["ref"] = 999
            self.assertEqual(self.project(self.pair), self.pair)

    def _walk_bystander(self):
        from wakfu_server.combat_movement_runtime import movement_stats_snapshots

        other = deepcopy(self.actor)
        other.id = -10
        other.native_fight_property_counts = {51: 1}
        stats = b"\x02" + bytes(30) + struct.pack(">HBHBbh", 0, 1, 1, 51, 1, 2142)
        snapshots = movement_stats_snapshots(
            stats, stats, actor=other, position_owned=False
        )
        return other, stats, snapshots

    @staticmethod
    def _walk_refresh(uid, snapshots):
        from wakfu_server.combat_wire import actor_state

        return tuple((12873, actor_state(12873, 85, uid, blob)) for blob in snapshots)

    def test_plain_walk_omits_only_verified_unchanged_bystander_pairs(self):
        other, stats, snapshots = self._walk_bystander()
        before = deepcopy(other)

        def same(previous=before, old=stats):
            return npc_playback.unchanged_bystander(
                other, previous, stats, old, snapshots
            )

        self.assertTrue(same())
        self.assertFalse(same(old=stats[:-1] + b"\x00"))
        for name, value in (
            ("controlled", True),
            ("hp", 0),
            ("id", -11),
            ("native_world_property_counts", {7: 1, 14: -1, 19: 0}),
            ("native_fight_property_counts", {51: 2}),
            ("native_world_properties", frozenset()),
        ):
            with self.subTest(name=name), patch.object(before, name, value):
                self.assertFalse(same())

        own = self._walk_refresh(-9, snapshots)
        observer = self._walk_refresh(-10, snapshots)
        packets = (self.walk, self.fence, *observer, *own, self.fence)
        self.assertEqual(
            npc_playback.project_walk(self.native, -9, packets, redundant={2, 3}),
            self.project_walk((self.walk, self.fence, *own, self.fence)),
        )
        with patch.object(self.actor, "controlled", True):
            self.assertEqual(
                npc_playback.project_walk(self.native, -9, packets, redundant={2, 3}),
                packets,
            )
        callback = (12613, struct.pack(">iii", 85, 8, -1))
        with_effect = (self.walk, callback, *packets[1:])
        self.assertEqual(
            npc_playback.project_walk(self.native, -9, with_effect, redundant={3, 4}),
            self.project_walk(with_effect),
        )

    def _border_marker_walk(self, reference=46, *, fields=None):
        from wakfu_server.combat_border_policy import VERIFIED
        from wakfu_server.combat_execution_context import _integer

        self.native.action_id = 9
        uid, area_uid, marker = 91, 73, VERIFIED[reference][2]
        values = {
            1: uid,
            2: uid,
            3: marker,
            4: 0,
            6: area_uid,
            7: -9,
            9: 3,
            10: area_uid,
        }
        values.update(fields or {})
        payload = b"".join(_integer(key, value) for key, value in values.items())
        self.fight.owned_stat_effects = {
            uid: dict(
                uid=uid,
                effect_class=400,
                family="eXE",
                caster_id=area_uid,
                target_id=-9,
                actual=0,
                stat_id=None,
                payload=payload.hex(),
            )
        }
        self.fight.native_retained_records = {
            uid: dict(
                uid=uid,
                container_kind="effect_area",
                container_id=area_uid,
                manager_id=-9,
                target_id=-9,
                effect_class=400,
                generic_effect=marker,
            )
        }
        self.fight.native_effect_areas = {
            area_uid: dict(
                uid=area_uid,
                reference=reference,
                native_area_contract="faP",
                child_effect_uids={"-9": [uid]},
            )
        }
        callback = (
            12613,
            struct.pack(">iiiBih", 85, 9, -1, 0, 400, len(payload)) + payload,
        )
        return [self.walk, callback, self.fence]

    def test_border_marker_walk_omits_only_the_verified_observer_after_the_fence(self):
        other, stats, snapshots = self._walk_bystander()
        self.assertTrue(
            npc_playback.unchanged_bystander(
                other, deepcopy(other), stats, stats, snapshots
            )
        )
        observer = self._walk_refresh(other.id, snapshots)
        own = self._walk_refresh(self.actor.id, snapshots)
        fast = (13624, self.walk[1][:21] + b"\x01" + self.walk[1][22:])
        facing = (13494, struct.pack(">iiiqB", 85, 8, -1, -9, 3))
        arrival = (
            13624,
            struct.pack(">iiiqBBiih", 85, 8, -1, -9, 3, 0, *self.actor.position),
        )
        for reference, locked in ((46, False), (48, False), (46, True)):
            with self.subTest(reference=reference, locked=locked):
                self.actor.native_fight_property_counts = {51: 1} if locked else {}
                group = self._border_marker_walk(reference)
                original = deepcopy(self.native)
                self.assertTrue(
                    npc_playback.can_compare_walk_bystanders(self.native, -9, group)
                )
                packets = [*group, *observer, *own, self.fence]
                expected = (
                    (fast, self.fence, arrival, group[1], self.fence)
                    if locked
                    else (fast, group[1], self.fence, facing, self.fence)
                )
                self.assertEqual(
                    self.project_walk(packets), (*expected, *observer, *own, self.fence)
                )
                for redundant in ({3, 4}, {0, 1, 2, 3, 4}):
                    projected = npc_playback.project_walk(
                        self.native, -9, packets, redundant=redundant
                    )
                    self.assertEqual(tuple(projected), (*expected, *own, self.fence))
                self.assertEqual(original, self.native)

    def _assert_border_refresh_required(self, group, observer):
        self.assertFalse(
            npc_playback.can_compare_walk_bystanders(self.native, -9, group)
        )
        packets = [*group, *observer, self.fence]
        redundant = {len(group), len(group) + 1}
        result = tuple(
            npc_playback.project_walk(self.native, -9, packets, redundant=redundant)
        )
        self.assertEqual(result, self.project_walk(packets))
        self.assertEqual(result[-3:], (*observer, self.fence))

    def test_border_marker_walk_rechecks_the_live_effect_and_its_owner_after_comparison(
        self,
    ):
        observer = self._walk_refresh(-10, self._walk_bystander()[2])
        group = self._border_marker_walk()
        self.assertTrue(
            npc_playback.can_compare_walk_bystanders(self.native, -9, group)
        )
        for name, uid, changes in (
            (
                "owned_stat_effects",
                91,
                dict(
                    uid=92,
                    effect_class=48,
                    family="eVZ",
                    caster_id=74,
                    target_id=-10,
                    actual=1,
                    stat_id=3,
                    payload="00",
                ),
            ),
            (
                "native_retained_records",
                91,
                dict(
                    uid=92,
                    container_kind="state",
                    container_id=74,
                    manager_id=-10,
                    target_id=-10,
                    effect_class=48,
                    generic_effect=3641,
                ),
            ),
            (
                "native_effect_areas",
                73,
                dict(
                    uid=74,
                    reference=48,
                    native_area_contract="faN",
                    child_effect_uids={"-10": [91]},
                ),
            ),
        ):
            records = getattr(self.fight, name)
            with self.subTest(missing=name), patch.dict(records, {}, clear=True):
                self._assert_border_refresh_required(group, observer)
            for field, value in changes.items():
                with self.subTest(name=name, field=field), patch.dict(
                    records[uid], {field: value}
                ):
                    self._assert_border_refresh_required(group, observer)

    def test_unverified_border_callback_layout_keeps_observer_refreshes(self):
        observer = self._walk_refresh(-10, self._walk_bystander()[2])
        walk, callback, fence = self._border_marker_walk()
        body = callback[1]
        for group in (
            [walk, callback],
            [walk, callback, callback, fence],
            [walk, callback, (13420, struct.pack(">i", 86))],
            [(13624, walk[1][:12]), callback, fence],
            [
                (13624, struct.pack(">iiiq", 85, 8, -1, -10) + walk[1][20:]),
                callback,
                fence,
            ],
            [(13624, struct.pack(">ii", 85, 7) + walk[1][8:]), callback, fence],
            [walk, (12613, body[:12]), fence],
            [walk, (12613, body[:-1]), fence],
            [walk, (12613, body + b"\x00"), fence],
            [walk, (13560, body), fence],
            [walk, (12613, body[:17] + b"\x00\x01\x80"), fence],
        ):
            with self.subTest(opcodes=[op for op, _ in group], size=len(group[1][1])):
                self._assert_border_refresh_required(group, observer)
        for header in (
            (86, 9, -1, 0, 400),
            (85, 8, -1, 0, 400),
            (85, 9, 0, 0, 400),
            (85, 9, -1, 1, 400),
            (85, 9, -1, 0, 48),
        ):
            invalid = (12613, struct.pack(">iiiBi", *header) + body[17:])
            with self.subTest(header=header):
                self._assert_border_refresh_required([walk, invalid, fence], observer)
        # Even an exact copy of the packet in the row cannot authorize a different runner.
        for field, value in (
            (2, 92),
            (3, 3641),
            (4, 1),
            (6, 74),
            (7, -10),
            (9, 1),
            (10, 74),
        ):
            with self.subTest(field=field):
                self._assert_border_refresh_required(
                    self._border_marker_walk(fields={field: value}), observer
                )

    def test_control_and_source_are_required_for_both_types_of_action(self):
        with patch.object(
            npc_playback, "effective_server_controlled", return_value=False
        ):
            self.assert_unchanged()
        for owner, name, value in (
            (self.actor, "controlled", True),
            (self.fight, "current", deepcopy(self.actor)),
            (self.fight, "actors", {}),
            (self.factory, "characters", {-9: {"id": -9}}),
            (self.factory, "monsters", {}),
            (self.factory, "monsters", {-9: {"ref": True}}),
        ):
            with self.subTest(name=name, value=value), patch.object(owner, name, value):
                self.assert_unchanged()
        del self.native.expiration_runtime_factory
        self.assert_unchanged()

    def test_unpaired_truncated_or_foreign_cast_packets_remain_intact(self):
        animation, notice = self.pair
        for packets in (
            (animation,),
            (notice,),
            (animation, self.fence, notice),
            cast_pair(actor=-8),
            cast_pair(fight=84),
            cast_pair(increment=0),
            (animation, cast_pair(action=9)[1]),
            (animation, cast_pair(spell=3050)[1]),
            (animation, cast_pair(target=(2, 4, 1))[1]),
            ((12588, animation[1][:-1]), notice),
            (animation, (12678, notice[1][:20])),
        ):
            with self.subTest(packets=packets):
                self.assertEqual(self.project(packets), packets)

    def test_hidden_actor_is_skipped_for_both_property_representations(self):
        for prop in (5, 18):
            with self.subTest(prop=prop):
                self.actor.native_fight_properties = frozenset((prop,))
                self.assert_unchanged()
                del self.actor.native_fight_properties
                self.actor.native_fight_property_counts = {prop: 1}
                self.assert_unchanged()
                del self.actor.native_fight_property_counts

    def test_only_matching_movement_fence_is_projected_before_delivery(self):
        walk = (self.walk, self.fence)
        self.assertEqual(
            [op for op, _ in self.project_walk(walk)], [13624, 13420, 13494, 13420]
        )
        self.assertEqual(self.project(walk), walk)
        self.assertEqual(self.project_walk(self.pair), self.pair)
        for packets in (
            (self.walk,),
            (self.walk, (13420, struct.pack(">i", 86))),
            (*self.pair, self.walk, self.fence),
        ):
            self.assertEqual(self.project_walk(packets), packets)

    def test_walk_callbacks_stay_with_the_arrival_before_its_fence(self):
        from wakfu_server.combat_effect_removal import running_effect_removal
        from wakfu_server.combat_effects import mp_loss

        self.native.action_id = 9
        loss = mp_loss(85, 9, uid=11, caster_id=7, target_id=-9, amount=1)
        remove = running_effect_removal(
            85,
            9,
            effect_class=48,
            target_id=-9,
            uid=11,
            running_effect_payload=loss[19:],
        )
        path = [(1, 3, 0), (2, 3, 1), self.actor.position]
        walk = movement(85, 8, -9, path, 3)
        facing = (13494, struct.pack(">iiiqB", 85, 8, -1, -9, 3))
        tail = (self.fence, *self.pair, self.fence)
        for aura in (True, False):
            self.fight.native_effect_areas = (
                {1: dict(native_area_contract="faN", owner_id=-9)} if aura else {}
            )
            original = deepcopy(self.native)
            prefix = movement(85, 8, -9, path, 3)[1]
            arrival = (13624, struct.pack(">iiiqBBiih", 85, 8, -1, -9, 3, 0, *path[-1]))
            fast = (13624, prefix[:21] + b"\x01" + prefix[22:])
            aura_exit = (
                13497,
                struct.pack(">iiiih", 85, 9, -1, 316, len(loss[19:])) + loss[19:],
            )
            for effects in (
                ((12613, loss),),
                ((13560, remove),),
                ((12613, loss), (13560, remove)),
                (aura_exit, aura_exit),
                ((13560, remove), (12613, loss), aura_exit),
            ):
                with self.subTest(aura=aura, callbacks=[op for op, _ in effects]):
                    packets = (walk, *effects, *tail)
                    expected = (
                        (fast, self.fence, arrival, *effects, *tail)
                        if aura
                        else (fast, *effects, self.fence, facing, *tail)
                    )
                    self.assertEqual(self.project_walk(packets), expected)
                    self.assertEqual(self.native, original)
                    if aura:
                        single = (self.walk, *effects, *tail)
                        body = self.walk[1]
                        self.assertEqual(
                            self.project_walk(single),
                            (
                                (13624, body[:21] + b"\x01" + body[22:]),
                                self.fence,
                                arrival,
                                *effects,
                                *tail,
                            ),
                        )

    def _retained_walk_observation(self):
        from wakfu_server.combat_retained_runtime import group_payload
        from wakfu_server.combat_state_parameters import pack_state_identity

        self.native.action_id = 9
        uid, state_uid, reference = 901, 800, 350552
        payload = group_payload(
            uid=uid,
            base_uid=None,
            generic_effect=reference,
            caster_id=7,
            target_id=-9,
            cell=self.actor.position,
            container_type=1,
            container_id=pack_state_identity(9315, 1),
            timing_payload=b"\x08\x00",
        )
        row = dict(
            uid=uid,
            effect_class=330,
            state_uid=state_uid,
            payload=payload.hex(),
            invocation=dict(reference=reference),
        )
        record = dict(
            uid=uid,
            owner_uid=state_uid,
            effect_class=330,
            generic_effect=reference,
            container_kind="state",
        )
        self.fight.native_owned_group_effects = {uid: row}
        self.fight.native_retained_records = {uid: record}
        return 13497, struct.pack(">iiiih", 85, 9, -1, 330, len(payload)) + payload

    def test_retained_group_walk_applies_facing_before_all_callbacks_with_or_without_aura(
        self,
    ):
        from wakfu_server.combat_effects import mp_loss

        observation = self._retained_walk_observation()
        callbacks = (
            (12613, mp_loss(85, 9, uid=11, caster_id=7, target_id=-9, amount=1)),
            observation,
            (12613, mp_loss(85, 9, uid=12, caster_id=7, target_id=-9, amount=0)),
        )
        tail = (self.fence, *self.pair, self.fence)
        fast = (13624, self.walk[1][:21] + b"\x01" + self.walk[1][22:])
        arrival = (
            13624,
            struct.pack(">iiiqBBiih", 85, 8, -1, -9, 3, 0, *self.actor.position),
        )
        for aura in (False, True):
            with self.subTest(aura=aura):
                self.fight.native_effect_areas = (
                    {1: dict(native_area_contract="faN", owner_id=-9)} if aura else {}
                )
                original = deepcopy(self.native)
                self.assertEqual(
                    self.project_walk((self.walk, *callbacks, *tail)),
                    (fast, self.fence, arrival, *callbacks, *tail),
                )
                self.assertEqual(self.native, original)

    def test_unverified_retained_walk_preserves_the_entire_original_group(self):
        opcode, body = self._retained_walk_observation()
        row = self.fight.native_owned_group_effects[901]
        record = self.fight.native_retained_records[901]
        for packet in (body[:-1], body[:16] + b"\x00\x01\x80"):
            packets = (self.walk, (opcode, packet), self.fence)
            self.assertEqual(self.project_walk(packets), packets)
        packets = (self.walk, (opcode, body), self.fence, *self.pair, self.fence)
        for source, change in (
            (row, dict(payload=(body[18:-1] + b"\x01").hex())),
            (row, dict(uid=902)),
            (row, dict(state_uid=0)),
            (row, dict(effect_class=316)),
            (row, dict(invocation=dict(reference=350553))),
            (record, dict(uid=902)),
            (record, dict(owner_uid=799)),
            (record, dict(effect_class=316)),
            (record, dict(generic_effect=350553)),
            (record, dict(container_kind="spell")),
        ):
            with self.subTest(change=change), patch.dict(source, change):
                self.assertEqual(self.project_walk(packets), packets)
        self.fight.native_retained_records.clear()
        self.assertEqual(self.project_walk(packets), packets)

    def _walk_area_removal(
        self, *, area_uid=901, caster_id=-9, target_id=-9, keep_after=False
    ):
        from wakfu_server.combat_effect_area_codec import area_payload

        uid = 902
        payload = area_payload(
            uid=uid,
            base_uid=None,
            effect_reference=160582,
            area_reference=778,
            area_uid=area_uid,
            level=113,
            keep_after=keep_after,
            direction=3,
            caster_id=caster_id,
            target_id=target_id,
            cell=self.actor.position,
            timing_payload=b"\x08\x01",
        )
        header = struct.pack(">iiiih", 85, 9, -1, 314, len(payload))
        return 13560, header + payload + struct.pack(">qq", -9, uid)

    def test_retired_mover_area_preserves_all_callbacks_after_standard_arrival(self):
        from wakfu_server.combat_effect_area_codec import area_retirement
        from wakfu_server.combat_effects import mp_loss

        self.native.action_id = 9
        self.fight.native_effect_areas = {}
        self.fight.native_retained_records = {}
        callbacks = (
            (12613, mp_loss(85, 9, uid=11, caster_id=7, target_id=-9, amount=1)),
            area_retirement(85, 9, 901),
            self._walk_area_removal(),
            (12613, mp_loss(85, 9, uid=12, caster_id=7, target_id=-9, amount=0)),
        )
        tail = (self.fence, *self.pair, self.fence)
        fast = (13624, self.walk[1][:21] + b"\x01" + self.walk[1][22:])
        arrival = (
            13624,
            struct.pack(">iiiqBBiih", 85, 8, -1, -9, 3, 0, *self.actor.position),
        )
        for retained in (False, True):
            with self.subTest(retained=retained):
                effects = (
                    (*callbacks, self._retained_walk_observation())
                    if retained
                    else callbacks
                )
                original = deepcopy(self.native)
                self.assertEqual(
                    self.project_walk((self.walk, *effects, *tail)),
                    (fast, self.fence, arrival, *effects, *tail),
                )
                self.assertEqual(self.native, original)

    def test_unverified_area_retirement_keeps_original_walk_and_siblings(self):
        from wakfu_server.combat_effect_area_codec import area_retirement
        from wakfu_server.combat_effects import mp_loss

        self.native.action_id = 9
        self.fight.native_effect_areas = {}
        self.fight.native_retained_records = {}
        retire = area_retirement(85, 9, 901)
        remove = self._walk_area_removal()
        body = remove[1]
        loss = (12613, mp_loss(85, 9, uid=11, caster_id=7, target_id=-9, amount=1))
        self.assertEqual(self.project_walk((self.walk, retire)), (self.walk, retire))
        for reason, callbacks in (
            ("missing", (retire,)),
            ("intervening callback", (retire, loss, remove)),
            ("short retirement", ((13726, retire[1][:-1]), remove)),
            ("invalid area", ((13726, struct.pack(">iiiq", 85, 9, -1, 0)), remove)),
            ("other fight", (area_retirement(86, 9, 901), remove)),
            ("other action", (area_retirement(85, 8, 901), remove)),
            ("other area", (retire, self._walk_area_removal(area_uid=903))),
            ("keep after", (retire, self._walk_area_removal(keep_after=True))),
            ("other caster", (retire, self._walk_area_removal(caster_id=7))),
            ("other target", (retire, self._walk_area_removal(target_id=7))),
            ("missing target", (retire, self._walk_area_removal(target_id=None))),
            ("short removal", (retire, (13560, body[:-1]))),
            (
                "other group",
                (retire, (13560, struct.pack(">iii", 85, 8, -1) + body[12:])),
            ),
            (
                "other family",
                (retire, (13560, body[:12] + struct.pack(">i", 315) + body[16:])),
            ),
            ("bad length", (retire, (13560, body[:16] + b"\x00\x01" + body[18:]))),
            ("bad proto", (retire, (13560, body[:16] + b"\x00\x01\x80" + body[-16:]))),
            (
                "other manager",
                (retire, (13560, body[:-16] + struct.pack(">qq", 7, 902))),
            ),
            ("invalid runner", (retire, (13560, body[:-8] + struct.pack(">q", 0)))),
            ("other runner", (retire, (13560, body[:-8] + struct.pack(">q", 903)))),
        ):
            with self.subTest(reason=reason):
                packets = (self.walk, *callbacks, self.fence, *self.pair, self.fence)
                self.assertEqual(self.project_walk(packets), packets)
        self.fight.native_effect_areas[901] = dict(
            native_area_contract="faN", owner_id=-9
        )
        packets = (self.walk, retire, remove, self.fence)
        self.assertEqual(self.project_walk(packets), packets)

    def test_interrupted_or_ambiguous_walk_keeps_original_effect_group(self):
        from wakfu_server.combat_effects import mp_loss

        self.native.action_id = 9
        loss = mp_loss(85, 9, uid=11, caster_id=7, target_id=-9, amount=1)
        effect = (12613, loss)
        for header in (
            (85, 9, -1, 307, 1),
            (85, 9, 1, 316, 1),
            (86, 9, -1, 316, 1),
            (85, 9, -1, 316, 2),
            (85, 8, -1, 316, 1),
        ):
            packets = (
                self.walk,
                (13497, struct.pack(">iiiih", *header) + b"x"),
                self.fence,
            )
            self.assertEqual(self.project_walk(packets), packets)
        gap = movement(85, 8, -9, [(2, 1, 1), self.actor.position], 3)
        interrupted = movement(85, 8, -9, [(2, 2, 1), (2, 3, 1)], 3)
        for packets in (
            (self.walk, effect, self.walk, self.fence),
            (self.walk, effect, *self.pair, self.fence),
            (self.walk, (12613, loss[:11]), self.fence),
            (self.walk, (12613, struct.pack(">i", 86) + loss[4:]), self.fence),
            (self.walk, effect),
            (self.walk, effect, (13420, struct.pack(">i", 86))),
            (interrupted, effect, self.fence),
            (gap, effect, self.fence),
        ):
            with self.subTest(packets=packets):
                self.assertEqual(self.project_walk(packets), packets)
        self.native.action_id = 10
        packets = (self.walk, effect, self.fence)
        self.assertEqual(self.project_walk(packets), packets)

    def test_native_delivery_allocates_walk_facing_and_paired_cast_in_wire_order(self):
        from wakfu_server.combat_native_action_ids import prepare_native_delivery

        walk = self.project_walk((self.walk, self.fence))
        delivery, last = prepare_native_delivery(walk, fight_id=85, previous_id=71)
        self.assertEqual(last, 73)
        self.assertEqual([op for op, _ in delivery], [13624, 13420, 13494, 13420])
        self.assertEqual(struct.unpack_from(">i", delivery[0][1], 4)[0], 72)
        self.assertEqual(delivery[2][1], struct.pack(">iiiqB", 85, 73, -1, -9, 3))
        self.assertEqual(self.project(tuple(delivery)), tuple(delivery))

        logical = cast_pair(action=9, increment=0)
        delivery, last = prepare_native_delivery(logical, fight_id=85, previous_id=last)
        self.assertEqual(last, 75)
        self.assertEqual(tuple(delivery), cast_pair(action=74))
        published = self.project(tuple(delivery))
        self.assertEqual([op for op, _ in published], [13046, 12588, 12678])
        self.assertEqual(published[1:], tuple(delivery))
