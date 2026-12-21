"""Native turn messages and explicit interrupted-fight cleanup.

No spell effects, AI, rewards or ordinary victory-result protobuf are invented.
"""

from .combat_effective_control import effective_server_controlled, effective_input_owner
import struct
import time
from copy import deepcopy
from .combat_wire import actor_state
from .combat_area_boundary import atomic_area_turn, adopt_fight
from .combat_native_action_ids import native_delivery_boundary
from .combat_additional_turn import timeline_round
from .combat_input_observation import observe_clock, wall_time


class RuntimeMessages:
    def __deepcopy__(self, memo):
        """Clone transaction state without cloning service callback owners.

        These providers receive the candidate fight explicitly. They are
        injected services, not owned combat state; copying bound methods also
        copies their entire service/catalog graph. All other fields, including
        future mutable runtime fields, remain isolated through the shared memo.
        """
        clone = type(self).__new__(type(self))
        memo[id(self)] = clone
        providers = {
            "stats_serializer",
            "runtime_stats_serializer",
            "turn_end_provider",
            "turn_start_provider",
            "expiration_runtime_factory",
            "clock",
        }
        for name, value in vars(self).items():
            setattr(clone, name, value if name in providers else deepcopy(value, memo))
        return clone

    def __init__(
        self,
        fight,
        turn_duration_ms=60000,
        *,
        stats_serializer=None,
        runtime_stats_serializer=None,
        turn_end_provider=None,
        turn_start_provider=None,
        expiration_runtime_factory=None,
        clock=time.monotonic,
    ):
        if type(turn_duration_ms) is not int or not 0 < turn_duration_ms < 2**63:
            raise ValueError("Invalid turn duration")
        if stats_serializer is not None and not callable(stats_serializer):
            raise ValueError("Stats serializer must be callable")
        if runtime_stats_serializer is not None and not callable(
            runtime_stats_serializer
        ):
            raise ValueError("Runtime stats serializer must be callable")
        if turn_end_provider is not None and not callable(turn_end_provider):
            raise ValueError("Turn-end provider must be callable")
        if turn_start_provider is not None and not callable(turn_start_provider):
            raise ValueError("Turn-start provider must be callable")
        if expiration_runtime_factory is not None and not callable(
            expiration_runtime_factory
        ):
            raise ValueError("Expiration runtime factory must be callable")
        self.expiration_runtime_factory = expiration_runtime_factory
        self.turn_start_provider = turn_start_provider
        self.area_started_turn = None
        self.turn_end_provider = turn_end_provider
        self.stats_serializer = stats_serializer
        self.runtime_stats_serializer = runtime_stats_serializer
        self.fight = fight
        self.duration = turn_duration_ms
        self.action_id = 0
        self.native_action_id = 0
        self.last_native_delivery = ()
        self.awaiting_ack = None
        self.pending = []
        self.round = 0
        self.clock = clock
        self.turn_deadline = None
        self.deadline_turn = None

    def prepare_delivery(self, packets):
        """Prepare new native actions without renumbering an owned prefix."""
        from .combat_native_action_ids import NativeDelivery, prepare_native_delivery
        from .combat_pending_restoration import settle_pending_restoration_deaths

        prepared = isinstance(packets, NativeDelivery)
        if prepared:
            # Validate ownership/counter before any lifecycle work. A previous
            # owned prefix remains legal after this allocator has advanced.
            prepare_native_delivery(
                packets, fight_id=self.fight.id, previous_id=self.native_action_id
            )
        else:
            packets = tuple(packets)
        pending = any(
            isinstance(getattr(actor, "native_death_status", None), dict)
            and actor.native_death_status.get("pending_restoration") is not None
            for actor in self.fight.actors.values()
        )
        if pending:
            from .combat_area_boundary import adopt_runtime

            candidate = deepcopy(self)
            tail = settle_pending_restoration_deaths(candidate)
            if prepared and not tail:
                # Positive-HP marker cleanup can mutate state with no packets.
                # Adopt that cleanup while retaining the exact sealed batch.
                adopt_runtime(self, candidate)
                return packets
            fresh, last = prepare_native_delivery(
                tail if prepared else packets + tail,
                fight_id=candidate.fight.id,
                previous_id=candidate.native_action_id,
            )
            delivery = (
                NativeDelivery(
                    tuple(packets) + tuple(fresh),
                    fight_id=candidate.fight.id,
                    actions=packets.native_actions + fresh.native_actions,
                )
                if prepared
                else fresh
            )
            candidate.native_action_id = last
            candidate.last_native_delivery = delivery.native_actions
            candidate._record_prepared_revivals(fresh)
            adopt_runtime(self, candidate)
            return delivery
        if prepared:
            return packets
        # Preserve ordinary raw preparation, including restoration validation.
        packets = packets + settle_pending_restoration_deaths(self)
        delivery, last = prepare_native_delivery(
            packets, fight_id=self.fight.id, previous_id=self.native_action_id
        )
        self.native_action_id = last
        self.last_native_delivery = delivery.native_actions
        self._record_prepared_revivals(delivery)
        return delivery

    def prepare_fight_delivery(self, packets, fight, *, action_id, operation):
        """Prepare and adopt one preview without discarding lifecycle cleanup.

        The caller has validated and serialized this preview. Delivery may
        finalize pending deaths, so it must use the same fight that is adopted.
        Keep both the source and the supplied preview unchanged on rejection.
        """
        from .combat_area_boundary import adopt_fight
        from .combat_invariant_observation import observe_prepared_boundary

        if fight.id != self.fight.id:
            raise ValueError("Delivery preview belongs to another fight")
        from .combat_owned_spell_delivery import owns_spell_delivery

        if owns_spell_delivery(self, fight, action_id, operation):
            self.fight = fight
            self.action_id = action_id
            delivery = self.prepare_delivery(packets)
            observe_prepared_boundary(self.fight, self, operation=operation)
            # Preserve all preflight/owner checks, including pending-restoration
            # adoption, without replacing this already private preview graph.
            adopt_fight(fight, self.fight)
            self.fight = fight
            return delivery
        from .combat_preview_copy import scalar_actor_memo

        candidate_fight = deepcopy(fight, scalar_actor_memo(fight))
        candidate = deepcopy(self, {id(self.fight): candidate_fight})
        candidate.fight = candidate_fight
        candidate.action_id = action_id
        delivery = candidate.prepare_delivery(packets)
        observe_prepared_boundary(candidate.fight, candidate, operation=operation)
        # Preserve the caller's preview identity, including existing actors.
        # adopt_fight performs pointer/characteristic preflight before mutation.
        adopt_fight(fight, candidate.fight)
        candidate.fight = fight
        self.__dict__.clear()
        self.__dict__.update(candidate.__dict__)
        return delivery

    def _record_prepared_revivals(self, delivery):
        # aTS1 revives the same identity; a subsequent real death must be
        # delivered again instead of being suppressed by its previous report.
        for opcode, payload in delivery:
            if opcode == 12727 and len(payload) == 21 and payload[-1] == 1:
                identity = struct.unpack_from(">q", payload, 12)[0]
                self._reported_deaths = getattr(self, "_reported_deaths", set()) - {
                    identity
                }
            elif (
                opcode == 12727
                and len(payload) == 21
                and payload[-1] == 2
                and self.fight.phase == "active"
            ):
                # aTS can finish after the turn ACK even for a death delivered
                # by an earlier cast, before the ACK barrier exists. Accumulate
                # these markers until the first live timeline handoff.
                identity = struct.unpack_from(">q", payload, 12)[0]
                if identity in getattr(self.fight, "native_summon_retirements", {}):
                    self._pending_summon_animations = getattr(
                        self, "_pending_summon_animations", frozenset()
                    ) | {identity}

    def _arm_turn(self):
        from .combat_turn_duration import current_turn_duration

        self.deadline_turn = self.fight.turn_id
        self.turn_deadline = (
            observe_clock("runtime.arm_turn.monotonic", self.clock())
            + current_turn_duration(self.fight, self.duration) / 1000
        )

    def expiration_due(self):
        """Read the same owned turn/deadline gate without copying or mutation."""
        actor = self.fight.current
        return not (
            self.fight.phase != "active"
            or actor is None
            or effective_input_owner(self.fight, actor) is None
            or actor.hp <= 0
            or self.awaiting_ack is not None
            or self.turn_deadline is None
            or self.deadline_turn != self.fight.turn_id
            or observe_clock("runtime.expire_turn.monotonic", self.clock())
            < self.turn_deadline
        )

    def expire_current_once(self):
        """Expire a delivered controlled turn without synthesizing its ACK."""
        if not self.expiration_due():
            return []
        actor = self.fight.current
        from .combat_timeline_snapshot import current_wire_turn

        return self.end_turn(
            effective_input_owner(self.fight, actor),
            actor.id,
            current_wire_turn(self.fight),
        )

    def expire_current_or_recover(self, owner_id, *, now_ms):
        """Keep the world socket and owned turn when an end reaction rejects.

        Recovery publishes the unchanged current timeline and rearms its clock;
        no end event, turn advance or reward is fabricated after a rejection.
        """
        try:
            return self.expire_current_once(), None
        except ValueError as error:
            packets = self.recover(
                owner_id, struct.pack(">i", self.fight.id), now_ms=now_ms
            )
            return packets, str(error)

    def _prefix(self):
        self.action_id += 1
        if self.action_id >= 2**31:
            raise ValueError("Fight action sequence exhausted")
        return struct.pack(">iii", self.fight.id, self.action_id, -1)

    def _flush(self):
        return (13420, struct.pack(">i", self.fight.id))

    def _round_advance(self, round_number):
        return (13477, self._prefix() + struct.pack(">h", round_number)), self._flush()

    def _changed_stat_packets(self, before, *, state=None, exclude=()):
        from .combat_characteristic_reconciliation import changed_characteristic_packets

        serialize = self.runtime_stats_serializer
        if serialize is None and self.stats_serializer is not None:
            serialize = lambda actor, fight: self.stats_serializer(actor)
        return changed_characteristic_packets(
            self.fight if state is None else state,
            before,
            serialize,
            exclude=exclude,
        )

    def _expire_owned(self, *, actor_id, round_number, phase, round_cleanup=False):
        from .combat_state_managers import state_managers

        if not (
            bool(getattr(self.fight, "native_delay_queue", {}).get("entries"))
            or any(
                entry.timer is not None
                for actor in state_managers(self.fight)
                for entry in actor.state_ledger.entries
            )
            or any(
                entry.get("timer") is not None
                for entry in self.fight.owned_stat_effects.values()
            )
            or any(
                entry.get("timer") is not None
                for entry in self.fight.native_owned_group_effects.values()
            )
            or any(
                entry.get("timer") is not None
                for entry in getattr(
                    self.fight, "native_owned_area_effects", {}
                ).values()
            )
        ):
            return []
        from .combat_timed_expiration import expire_timed_effects
        from .combat_characteristic_reconciliation import _capture_characteristics

        before = _capture_characteristics(self.fight)
        next_action = self.action_id + 1
        if next_action >= 2**31:
            raise ValueError("Fight action sequence exhausted")
        packets = expire_timed_effects(
            self.fight,
            actor_id=actor_id,
            round_number=round_number,
            phase=phase,
            round_cleanup=round_cleanup,
            action_id=next_action,
            runtime_factory=self.expiration_runtime_factory,
            _owned_runtime=self,
        )
        packets = list(packets) + self._changed_stat_packets(before)
        if packets:
            self.action_id = next_action
        return packets + ([self._flush()] if packets else [])

    def _end_owned(self, actor):
        if self.turn_end_provider is None:
            return self._expire_owned(
                actor_id=actor.id, round_number=timeline_round(self.fight), phase="end"
            )
        from .combat_timed_expiration import prepare_timed_expiration
        from .combat_characteristic_reconciliation import _capture_characteristics

        before = _capture_characteristics(self.fight)
        next_action = self.action_id + 1
        previous_ids = set(self.fight.actors)
        candidate, events = self.turn_end_provider(
            self.fight, actor_id=actor.id, action_id=next_action
        )
        # Keep event reactions and expiration in one unpublished transaction.
        expiry = ()
        if candidate.phase == "active":
            candidate, expiry = prepare_timed_expiration(
                candidate,
                actor_id=actor.id,
                round_number=timeline_round(candidate),
                phase="end",
                action_id=next_action,
                runtime_factory=self.expiration_runtime_factory,
                _owned_runtime=self,
            )
        candidate_ids = set(candidate.actors)
        if previous_ids - candidate_ids:
            raise ValueError("Turn-end policy removed an actor")
        # Native end callbacks may summon a replacement. Accept only births
        # registered by the native factory and introduced in this transaction;
        # arbitrary provider roster edits must still fail before publication.
        deliveries = getattr(candidate, "native_summon_creation_deliveries", {})
        registrations = getattr(candidate, "native_summon_registrations", {})
        packets = list(events) + list(expiry)
        for identity in candidate_ids - previous_ids:
            evidence = deliveries.get(identity)
            if (
                identity not in registrations
                or not isinstance(evidence, dict)
                or type(evidence.get("opcode")) is not int
                or not isinstance(evidence.get("payload_hex"), str)
            ):
                raise ValueError("Missing native turn-end actor creation delivery")
            try:
                packet = (evidence["opcode"], bytes.fromhex(evidence["payload_hex"]))
            except ValueError as error:
                raise ValueError(
                    "Malformed native turn-end actor creation delivery"
                ) from error
            if packet not in packets:
                raise ValueError("Missing native turn-end actor creation delivery")
        from .combat_area_boundary import adopt_fight

        packets.extend(self._changed_stat_packets(before, state=candidate))
        adopt_fight(self.fight, candidate)
        self.action_id = next_action
        return packets + ([self._flush()] if packets else [])

    @native_delivery_boundary
    @atomic_area_turn
    def turn_started(self, *, arm_deadline=True):
        actor = self.fight.current
        if actor is None:
            raise ValueError("No active actor turn")
        if self.awaiting_ack is not None:
            raise ValueError("Waiting for previous turn synchronization")
        boundary = (self.fight.turn_id, actor.id)
        if self.turn_start_provider is not None and self.area_started_turn == boundary:
            return []  # Already committed: neither timers nor callbacks repeat.
        packets = []
        restore_initial = getattr(
            self, "native_initial_timeline_restore_pending", False
        )
        initial_recovery = restore_initial and self.fight.turn_id == 1
        initial_actors = set(self.fight.actors) if initial_recovery else set()
        previous_round = self.round
        first_turn_id = self.fight.turn_id
        # A lethal START can pick a successor before a playable turn has been
        # published. Prepare that successor in the same transaction, including
        # its completed-round delivery when the native timeline has wrapped.
        while (actor := self.fight.current) is not None:
            boundary = (self.fight.turn_id, actor.id)
            current_round = timeline_round(self.fight)
            if current_round > self.round:
                if current_round >= 2**15:
                    raise ValueError("Round sequence exhausted")
                packets.extend(
                    self._expire_owned(
                        actor_id=actor.id,
                        round_number=current_round,
                        phase="start",
                        round_cleanup=True,
                    )
                )
                self.round = current_round
            self.fight.native_table_turn = self.round
            if self.fight.turn_id != boundary[0] or self.fight.current is None:
                continue
            packets.extend(
                self._expire_owned(
                    actor_id=actor.id, round_number=current_round, phase="start"
                )
            )
            if self.fight.turn_id != boundary[0] or self.fight.current is None:
                continue
            if (
                self.turn_start_provider is not None
                and self.area_started_turn != boundary
            ):
                from .combat_characteristic_reconciliation import (
                    _capture_characteristics,
                )

                before_callbacks = _capture_characteristics(self.fight)
                action_id = self.action_id + 1
                candidate, callbacks = self.turn_start_provider(
                    self.fight, actor_id=actor.id, action_id=action_id
                )
                adopt_fight(self.fight, candidate)
                self.area_started_turn = boundary
                self.action_id = action_id
                packets.extend(callbacks)
                # The actual successor receives its full snapshot below.
                successor = self.fight.current
                callbacks_sync = self._changed_stat_packets(
                    before_callbacks,
                    exclude=() if successor is None else (successor.id,),
                )
                packets.extend(callbacks_sync)
                if callbacks or callbacks_sync:
                    packets.append(self._flush())
            if self.fight.turn_id == boundary[0] and self.fight.current is not None:
                actor = self.fight.current
                break
        else:
            self.turn_deadline = self.deadline_turn = None
            return packets
        new_round = self.round > previous_round
        if getattr(self.fight, "rii_element_lesson_contract", None) is not None:
            from wakfu_server.achievements.rii_element_contract import begin_turn

            if begin_turn(self.fight):
                lesson_target = self.fight.actors[
                    self.fight.rii_element_lesson_contract["target"]
                ]
                if self.runtime_stats_serializer is not None:
                    lesson_stats = self.runtime_stats_serializer(
                        lesson_target, self.fight
                    )
                elif self.stats_serializer is not None:
                    lesson_stats = self.stats_serializer(lesson_target)
                else:
                    raise ValueError(
                        "Missing elemental lesson characteristic serializer"
                    )
                packets.append(
                    (
                        12873,
                        actor_state(
                            12873, self.fight.id, lesson_target.id, lesson_stats
                        ),
                    )
                )
        states = getattr(self.fight, "rii_states_lesson_contract", None)
        if isinstance(states, dict) and states.get("owner") == actor.id:
            from wakfu_server.achievements.rii_states_contract import announce

            announce(self.fight, packets, action_id=self.action_id + 1)
        from .combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

        if (
            self.stats_serializer is not None
            or self.runtime_stats_serializer is not None
        ) and actor.id not in hidden_snapshot_actor_ids(self.fight):
            stats = (
                self.runtime_stats_serializer(actor, self.fight)
                if self.runtime_stats_serializer is not None
                else self.stats_serializer(actor)
            )
            packets.append((12873, actor_state(12873, self.fight.id, actor.id, stats)))
        removed = getattr(self.fight, "native_timeline_removed", ())
        delivered_count = getattr(self, "native_timeline_removal_delivery_count", 0)
        restore = len(removed) > delivered_count or restore_initial
        start_births = (
            self._unpublished_start_births(packets)
            if restore and not initial_recovery
            else ()
        )
        # Never queue an advance before 12053. Its asynchronous bhO could
        # otherwise run against the replacement timeline.
        if new_round and not restore:
            packets.extend(self._round_advance(current_round))
        if restore:
            # Native aTS overlaps death animation: its queue resumes after
            # 250ms, while SU removal waits for the full animation callback.
            # Restore the authoritative current SU instead of incrementing a
            # client timeline that may still contain those defeated actors.
            from .combat_recovery import can_restore_round_boundary, recovery_packet
            from .combat_turn_duration import current_turn_duration

            advance_after_restore = (
                not restore_initial
                and not start_births
                and current_round == previous_round + 1
                and self.fight.turn_id == first_turn_id
                and can_restore_round_boundary(self.fight)
            )
            excluded = start_births
            if initial_recovery:
                # Ready replays initialization and first-START callbacks after
                # this baseline. Each native creation inserts its actor into SU.
                start_births = self.fight.actors.keys() - initial_actors
                self._require_initial_birth_packets(start_births, packets)
                excluded = start_births.union(
                    getattr(
                        self, "native_initial_timeline_restore_excluded_actor_ids", ()
                    )
                )
            # cjv applies 12053 immediately and clears queued aVo actions.
            # The client's 307 must execute against a baseline without its
            # newborn. Prepare the current fighter before Tc inserts the
            # newborn, exactly as at Ready. Keep START callbacks in order.
            callbacks = []
            if excluded and not initial_recovery:
                callbacks, packets = packets, []
            packets.extend(
                [
                    recovery_packet(
                        self.fight,
                        struct.pack(">i", self.fight.id),
                        deadline_ms=int(wall_time("runtime.turn_started.wall") * 1000)
                        + current_turn_duration(self.fight, self.duration),
                        new_turn=True,
                        before_round_advance=advance_after_restore,
                        excluded_actor_ids=excluded,
                        pending_start_packets=callbacks,
                    ),
                ]
            )
            if initial_recovery:
                from .combat_phase import action_transition
                from .combat_encounter_scene_helpers import (
                    scene_helper_controller_records,
                )

                packets.append(
                    action_transition(
                        self.fight.id,
                        controller_records=scene_helper_controller_records(
                            self.fight, include_excluded_principal=True
                        ),
                    )
                )
            # Original cvn restores SU and retains ACTION/controller objects.
            # Reentering ACTION during an ongoing fight repeats ckv.eDR's649
            # shortcut insertion. Only initial placement needs that transition.
            packets.append(self._flush())
            if advance_after_restore:
                packets.extend(self._round_advance(current_round))
            # A replacement born during the lethal START must exist before
            # its own preparation. Other START callbacks keep their normal
            # position after preparation, including initial Ready births.
            if actor.id in excluded:
                packets.extend(callbacks)
                packets.append(self._flush())
                callbacks = []
            # Recovery restores BETWEEN immediately before the successor.
            # Preparation advances the native cursor and hands off its selected
            # fighter/controller; begin resets native per-turn counters once.
            # Server callbacks above have already committed and are not rerun.
            packets.extend(
                [
                    (
                        13337,
                        self._prefix()
                        + struct.pack(
                            ">qq",
                            actor.id,
                            current_turn_duration(self.fight, self.duration),
                        ),
                    ),
                    self._flush(),
                    *callbacks,
                    (
                        13482,
                        self._prefix()
                        + struct.pack(
                            ">qq",
                            actor.id,
                            current_turn_duration(self.fight, self.duration),
                        ),
                    ),
                    self._flush(),
                ]
            )
            self.native_timeline_removal_delivery_count = len(removed)
            self.native_initial_timeline_restore_pending = False
            self.native_initial_timeline_restore_excluded_actor_ids = ()
            if not arm_deadline:
                self.native_timeline_restore_pending_turn = self.fight.turn_id
            if arm_deadline:
                from .combat_skip_turn import skip_turn_packets

                skipped = skip_turn_packets(self)
                if skipped is not None:
                    return packets + skipped
                self._arm_turn()
            return packets
        for opcode in (13337, 13482):
            from .combat_turn_duration import current_turn_duration

            packets.append(
                (
                    opcode,
                    self._prefix()
                    + struct.pack(
                        ">qq",
                        actor.id,
                        current_turn_duration(self.fight, self.duration),
                    ),
                )
            )
            packets.append(self._flush())
        if arm_deadline:
            from .combat_skip_turn import skip_turn_packets

            skipped = skip_turn_packets(self)
            if skipped is not None:
                return packets + skipped
            self._arm_turn()
        return packets

    def _unpublished_start_births(self, packets):
        """Project only registered creations still in this unnumbered batch."""
        deliveries = getattr(self.fight, "native_summon_creation_deliveries", {})
        if not deliveries:
            return ()
        births = {
            body.hex()
            for opcode, body in packets
            if opcode == 12613 and body[13:17] == b"\x00\x00\x01\x33"  # 307
        }
        if not births:
            return ()
        return tuple(
            identity
            for identity, row in deliveries.items()
            if isinstance(row, dict)
            and row.get("opcode") == 12613
            and isinstance(row.get("payload_hex"), str)
            and row.get("payload_hex") in births
        )

    def _require_initial_birth_packets(self, identities, packets):
        deliveries = getattr(self.fight, "native_summon_creation_deliveries", {})
        registrations = getattr(self.fight, "native_summon_registrations", {})
        for identity in identities:
            evidence = deliveries.get(identity)
            if (
                not isinstance(evidence, dict)
                or type(evidence.get("opcode")) is not int
                or not isinstance(evidence.get("payload_hex"), str)
            ):
                raise ValueError("Missing native initial actor creation delivery")
            try:
                packet = (evidence["opcode"], bytes.fromhex(evidence["payload_hex"]))
            except ValueError as error:
                raise ValueError(
                    "Malformed native initial actor creation delivery"
                ) from error
            if identity not in registrations or packet not in packets:
                raise ValueError("Missing native initial actor creation delivery")

    @native_delivery_boundary
    def combat_started(
        self, actor_payloads, *, initialization_packets=(), setup_reordered=False
    ):
        """Own stats/effects, end placement12233, then native ACTION12514."""
        if (
            self.fight.phase != "active"
            or self.fight.turn_id != 1
            or not set(actor_payloads).issubset(self.fight.actors)
        ):
            raise ValueError("Invalid initial combat state")
        lesson = getattr(self.fight, "rii_element_lesson_contract", None)
        if isinstance(lesson, dict) and lesson.get("initialized") is True:
            target = self.fight.actors.get(lesson.get("target"))
            if target is None:
                raise ValueError("Missing initialized elemental lesson target")
            if self.runtime_stats_serializer is not None:
                stats = self.runtime_stats_serializer(target, self.fight)
            elif self.stats_serializer is not None:
                stats = self.stats_serializer(target)
            else:
                raise ValueError("Missing elemental lesson characteristic serializer")
            initialization_packets = tuple(initialization_packets) + (
                (12873, actor_state(12873, self.fight.id, target.id, stats)),
            )
        # Innates execute after baseline capture and may create actual summons.
        # Only their exact registered 307 delivery can account for added PVs;
        # arbitrary missing actor snapshots remain an invalid initial state.
        added = set(self.fight.actors) - set(actor_payloads)
        self._require_initial_birth_packets(added, initialization_packets)
        packets = []
        for identity, (stats, effects) in actor_payloads.items():
            packets.extend(
                [
                    (13912, actor_state(13912, self.fight.id, identity, effects)),
                    # big.a(buH,stats,effects) applies effects before stats:
                    # dU/13912 resets frm before replay, including gear RANGE.
                    (12873, actor_state(12873, self.fight.id, identity, stats)),
                ]
            )
        packets.append((12233, struct.pack(">i", self.fight.id)))
        from .combat_phase import action_transition
        from .combat_encounter_scene_helpers import scene_helper_controller_records

        packets.append(
            action_transition(
                self.fight.id,
                controller_records=scene_helper_controller_records(
                    self.fight, include_excluded_principal=True
                ),
            )
        )
        # Setup INIT can change even a solo team's starter. SU may still
        # promote its placement order on the first 13477 despite displaying
        # the updated characteristics. Install Ready order before preparation,
        # as for joining players with equal INIT and different effective levels.
        # Recovery/ACTION restores the existing turn, never begins another one.
        baseline_players = {
            actor.id
            for actor in self.fight.actors.values()
            if actor.controlled
            and actor.id in actor_payloads
            and not getattr(actor, "native_summon_source", None)
        }
        self.native_initial_timeline_restore_pending = (
            setup_reordered
            or len(baseline_players) > 1
            or getattr(self.fight, "native_flex_possession", None) is not None
        )
        self.native_initial_timeline_restore_excluded_actor_ids = (
            tuple(sorted(added)) if self.native_initial_timeline_restore_pending else ()
        )
        if self.native_initial_timeline_restore_pending:
            # 12053 must install the baseline before client-side 307 creation
            # observers enroll these newborn actors in Tc/SU. Its projection
            # excludes only the exact registered initial birth deliveries.
            turn_packets = tuple(self.turn_started())
            recovery_indices = [
                index
                for index, (opcode, _) in enumerate(turn_packets)
                if opcode == 12053
            ]
            if self.fight.phase == "finished" and not recovery_indices:
                # START reactions may settle the fight before any turn opens.
                self._close_terminal_turn()
                self.native_initial_timeline_restore_pending = False
                self.native_initial_timeline_restore_excluded_actor_ids = ()
                if initialization_packets:
                    packets.extend(initialization_packets)
                    packets.append(self._flush())
                packets.extend(turn_packets)
                return packets
            if len(recovery_indices) != 1:
                raise ValueError("Initial timeline restore did not emit one recovery")
            recovery_index = recovery_indices[0]
            action_index = next(
                (
                    index
                    for index in range(recovery_index + 1, len(turn_packets))
                    if turn_packets[index][0] == 12514
                ),
                None,
            )
            if action_index is None:
                raise ValueError(
                    "Initial timeline restore omitted its native action barrier"
                )
            flush_index = next(
                (
                    index
                    for index in range(action_index + 1, len(turn_packets))
                    if turn_packets[index][0] == 13420
                ),
                None,
            )
            if flush_index is None:
                raise ValueError(
                    "Initial timeline restore omitted its native action barrier"
                )
            if action_index != recovery_index + 1 or flush_index != action_index + 1:
                raise ValueError(
                    "Initial timeline restore changed its native action barrier"
                )
            # Prepare the baseline's actual current actor before newborns are
            # inserted. Tc insertion preserves the selected occurrence, but
            # cannot preserve an unprepared *next* actor: an insertion directly
            # before it would otherwise become the next actor itself.
            preparation_end = flush_index + 3
            if (
                preparation_end > len(turn_packets)
                or turn_packets[flush_index + 1][0] != 13337
                or turn_packets[flush_index + 2][0] != 13420
            ):
                raise ValueError("Initial timeline restore omitted native preparation")
            # Restore the baseline and ACTION controller before publishing
            # initialization. Native ckv.eDR replays every non-owner controlled
            # actor's retained649 on ACTION, even if its shortcut already exists.
            # Publishing grants before this barrier therefore inserts them twice.
            # Keep SU/ACTION/preparation before307 and actual begin afterward;
            # no grant, callback, clock or spellbook is removed or regenerated.
            packets.extend(turn_packets[recovery_index:preparation_end])
            if initialization_packets:
                packets.extend(initialization_packets)
                packets.append(self._flush())
            packets.extend(turn_packets[:recovery_index])
            packets.extend(turn_packets[preparation_end:])
        else:
            if initialization_packets:
                packets.extend(initialization_packets)
                packets.append(self._flush())
            packets.extend(self.turn_started())
        return packets

    def _synchronize_pre_end_death(self, actor_id, previous_turn):
        """End callbacks may already settle the current actor and advance once."""
        current = self.fight.current
        if (
            current is not None
            and current.id == actor_id
            and self.fight.turn_id == previous_turn
        ):
            return None
        actor = self.fight.actors.get(actor_id)
        if (
            actor is None
            or actor.hp != 0
            or self.fight._in_play(actor)
            or self.fight.turn_id != previous_turn + 1
        ):
            raise ValueError("Unsupported turn transition during end callbacks")
        return self.synchronize_defeated_turn(actor_id, previous_turn)

    def _close_terminal_turn(self):
        """A completed fight owns no subsequent START or turn-ACK barrier."""
        if self.fight.phase != "finished":
            return False
        self.pending = []
        self.awaiting_ack = None
        self.turn_deadline = self.deadline_turn = None
        self.native_timeline_restore_pending_turn = None
        self.__dict__.pop("_pending_summon_animations", None)
        from .rift_publication_fence import birth_fence

        fence = birth_fence(self.fight)
        if fence is not None:
            # Preserve the publication evidence without claiming a client ACK.
            self.fight.native_rift_terminal_birth_fence = dict(
                fence,
                outcome="fight_finished",
            )
            self.fight.native_rift_birth_fence = None
        return True

    @native_delivery_boundary
    @atomic_area_turn
    def end_turn(self, owner_id, actor_id, actor_turn):
        """12502 client aUM ends actor, then emits13510 global turn ACK."""
        if self.awaiting_ack is not None:
            raise ValueError("Turn synchronization pending")
        actor = self.fight._current_owned(owner_id, actor_id)
        from .combat_timeline_snapshot import current_wire_turn

        if actor_turn != current_wire_turn(self.fight):
            raise ValueError("Stale turn identifier")
        previous = self.fight.turn_id
        expiry = self._end_owned(actor)
        if self.fight.phase != "active":
            self._close_terminal_turn()
            self.turn_deadline = self.deadline_turn = None
            return expiry
        synchronized = self._synchronize_pre_end_death(actor_id, previous)
        if synchronized is not None:
            return expiry + synchronized
        states = getattr(self.fight, "rii_states_lesson_contract", None)
        state_hits = states.get("hits") if isinstance(states, dict) else None
        self.fight.end_turn(owner_id, actor_id, actor.turn_count)
        state_packets = []
        if isinstance(states, dict) and states.get("hits") != state_hits:
            target = self.fight.actors.get(states.get("target"))
            if target is None:
                raise ValueError("Missing state lesson target after turn")
            if self.runtime_stats_serializer is not None:
                stats = self.runtime_stats_serializer(target, self.fight)
            elif self.stats_serializer is not None:
                stats = self.stats_serializer(target)
            else:
                raise ValueError("Missing state lesson characteristic serializer")
            state_packets.append(
                (12873, actor_state(12873, self.fight.id, target.id, stats))
            )
        packets = (
            expiry
            + state_packets
            + [
                (12502, self._prefix() + struct.pack(">qii", actor_id, -1, 0)),
                self._flush(),
            ]
        )
        if self._close_terminal_turn():
            return packets
        self.pending = self.turn_started(arm_deadline=False)
        self.turn_deadline = self.deadline_turn = None
        self.awaiting_ack = previous
        return packets

    @native_delivery_boundary
    @atomic_area_turn
    def synchronize_defeated_turn(self, actor_id, global_turn):
        """Close an already advanced lethal action before publishing its successor."""
        actor = self.fight.actors.get(actor_id)
        if (
            self.fight.phase != "active"
            or actor is None
            or actor.hp > 0
            or self.fight.current is None
            or self.fight.current.id == actor_id
            or self.fight.turn_id <= global_turn
            or self.awaiting_ack is not None
            or self.pending
        ):
            raise ValueError("Invalid defeated current turn synchronization")
        # The authoritative lethal action already ran death/turn lifecycle.
        # Do not end or advance that actor again. The client must finish its
        # existing actor turn before either a successor action or AI can run.
        packets = [
            (12502, self._prefix() + struct.pack(">qii", actor_id, -1, 0)),
            self._flush(),
        ]
        self.pending = self.turn_started(arm_deadline=False)
        self.turn_deadline = self.deadline_turn = None
        self.awaiting_ack = global_turn
        return packets

    @native_delivery_boundary
    @atomic_area_turn
    def end_server_turn(self, actor_id, global_turn, *, defensive_facing=None):
        return self._end_server_boundary(
            actor_id, global_turn, defensive_facing=defensive_facing, automatic=False
        )

    @native_delivery_boundary
    @atomic_area_turn
    def end_automatic_npc_turn(self, actor_id, global_turn):
        packets = []
        if getattr(self.fight, "native_order_movement_policy", None) is not None:
            from .native_order_trial_movement import move_current, area_provider

            if (
                self.fight.current is None
                or self.fight.current.id != actor_id
                or self.fight.turn_id != global_turn
                or self.awaiting_ack is not None
                or self.pending
            ):
                raise ValueError("Stale native order turn")
            packets = move_current(self, area_provider=area_provider(self))
            if self.fight.phase != "active":
                self._close_terminal_turn()
                return packets
            if (
                self.fight.current is None
                or self.fight.current.id != actor_id
                or self.fight.turn_id != global_turn
            ):
                return packets
        return packets + self._end_server_boundary(
            actor_id, global_turn, defensive_facing=None, automatic=True
        )

    def _end_server_boundary(
        self, actor_id, global_turn, *, defensive_facing, automatic
    ):
        if self.awaiting_ack is not None:
            raise ValueError("Turn synchronization pending")
        actor = self.fight.current
        from .combat_automatic_npc_turn import requires_automatic_npc_turn_end

        if (
            actor is None
            or actor.id != actor_id
            or not (
                requires_automatic_npc_turn_end(self.fight, actor)
                if automatic
                else effective_server_controlled(self.fight, actor)
            )
            or automatic
            and self.pending
            or global_turn != self.fight.turn_id
        ):
            raise ValueError("Invalid server controlled turn")
        previous = self.fight.turn_id
        facing_boundary = (self.fight.sequence, self.action_id)
        expiry = self._end_owned(actor)
        if self.fight.phase != "active":
            self._close_terminal_turn()
            self.turn_deadline = self.deadline_turn = None
            return expiry
        synchronized = self._synchronize_pre_end_death(actor_id, previous)
        if synchronized is not None:
            return expiry + synchronized
        from .combat_ai_facing import PendingFacing, apply as defensive_orientation

        if type(defensive_facing) is PendingFacing:
            # Mandatory END callbacks can outlast the planner. In that case
            # use the same fresh orientation as a direct timeout fallback.
            defensive_facing = defensive_facing.resolve()
        if isinstance(defensive_facing, dict) and facing_boundary != (
            self.fight.sequence,
            self.action_id,
        ):
            # Callback providers may adopt changed characteristics without a
            # fight event. Their action boundary also invalidates forecasts;
            # retain observer visibility and rank fresh offensive stats.
            defensive_facing = dict(
                defensive_facing,
                rivals=[],
                forecastInvalidated="native_end_turn_boundary_changed",
            )
        # End effects may move/retire opponents. Choose against this final
        # registered state and publish voluntary facing before the turn ACK.
        facing_packets = (
            []
            if automatic
            else defensive_orientation(
                self, self.fight.actors[actor_id], defensive_facing
            )
        )
        if automatic:
            self.fight.end_automatic_npc_turn(actor_id, global_turn)
        elif (
            actor.controlled
            and (owner := effective_input_owner(self.fight, self.fight.current))
            is not None
        ):
            # A transfer can expire during END. The server already owned this
            # boundary and the actor/turn check above ruled out advancement.
            # Finish through the restored owner without replaying END effects.
            self.fight.end_turn(owner, actor_id, actor.turn_count)
        else:
            self.fight.end_server_turn(actor_id, global_turn)
        packets = (
            expiry
            + facing_packets
            + [
                (12502, self._prefix() + struct.pack(">qii", actor_id, -1, 0)),
                self._flush(),
            ]
        )
        if self._close_terminal_turn():
            return packets
        self.pending = self.turn_started(arm_deadline=False)
        self.turn_deadline = self.deadline_turn = None
        self.awaiting_ack = global_turn
        return packets

    @native_delivery_boundary
    def acknowledge_turn(self, body):
        if (
            len(body) != 4
            or self.awaiting_ack is None
            or struct.unpack(">i", body)[0] != self.awaiting_ack
        ):
            raise ValueError("Invalid or stale turn synchronization")
        from .rift_publication_fence import release_birth_fence

        release_birth_fence(self, struct.unpack(">i", body)[0])
        self.awaiting_ack = None
        packets = self.pending
        self.pending = []
        # Start-of-turn reactions can finish the fight behind this ACK.
        # Deliver their committed packets without restoring/arming a turn
        # that no longer has an authoritative owner.
        if self.fight.phase != "active" or self.fight.current is None:
            self.native_timeline_restore_pending_turn = None
            self.__dict__.pop("_pending_summon_animations", None)
            self.turn_deadline = self.deadline_turn = None
            return packets
        if (
            getattr(self, "native_timeline_restore_pending_turn", None)
            == self.fight.turn_id
        ):
            from .combat_recovery import recovery_packet
            from .combat_turn_duration import current_turn_duration

            # Refresh the deadline and removal markers without consuming
            # the queued round advance. A birth fence can replace both frames.
            boundaries = [op for op, _ in packets if op in (12053, 13477)]
            restored = recovery_packet(
                self.fight,
                struct.pack(">i", self.fight.id),
                deadline_ms=int(wall_time("runtime.acknowledge_turn.wall") * 1000)
                + current_turn_duration(self.fight, self.duration),
                new_turn=True,
                before_round_advance=boundaries == [12053, 13477],
                excluded_actor_ids=self._unpublished_start_births(packets),
                pending_start_packets=packets,
                pending_summon_animations=getattr(
                    self, "_pending_summon_animations", ()
                ),
            )
            packets = [
                restored if opcode == 12053 else (opcode, payload)
                for opcode, payload in packets
            ]
            self.native_timeline_restore_pending_turn = None
        self.__dict__.pop("_pending_summon_animations", None)
        from .combat_skip_turn import skip_turn_packets

        skipped = skip_turn_packets(self)
        if skipped is not None:
            return packets + skipped
        self._arm_turn()
        return packets

    @native_delivery_boundary
    def recover(self, owner_id, body, *, now_ms, preserve_armed_deadline=False):
        """Native full recovery, optionally retaining an already armed shared clock.

        Standalone recovery retains its fresh-deadline policy. Shared callers
        preserve an armed deadline and publish the replacement to every owner.
        TURN_END still checks the authoritative turn's exact sequence number.
        """
        if not any(
            a.controlled and a.owner_id == owner_id for a in self.fight.actors.values()
        ):
            raise ValueError("Account does not participate in this fight")
        if len(body) != 4 or struct.unpack(">i", body)[0] != self.fight.id:
            raise ValueError("Recovery request belongs to another fight")
        # A delayed coX can cross placement or the terminal notification. Neither
        # phase owns an active SU/deadline. Preserve its existing presentation
        # and ACK queue instead of constructing an invalid active-turn recovery.
        if self.fight.phase in ("placement", "finished"):
            return []
        from .rift_publication_fence import birth_fence

        if birth_fence(self.fight) is not None:
            # coX is a recovery request, not proof that queued aVH births ran.
            # The mandatory replacement is delivered after the existing real
            # end-turn ACK; this request must not destroy their queue meanwhile.
            return []
        from .combat_recovery import recovery_packet

        from .combat_turn_duration import current_turn_duration

        if type(preserve_armed_deadline) is not bool:
            raise ValueError("Invalid recovery clock policy")
        duration = current_turn_duration(self.fight, self.duration)
        preserve_clock = (
            preserve_armed_deadline
            and self.turn_deadline is not None
            and self.deadline_turn == self.fight.turn_id
        )
        if preserve_clock:
            import math

            remaining = max(0, math.ceil((self.turn_deadline - self.clock()) * 1000))
            deadline_ms = now_ms + remaining
        else:
            deadline_ms = now_ms + duration
        pending_begins = [
            packet
            for packet in self.pending
            if packet[0] == 13482
            and len(packet[1]) == 28
            and struct.unpack_from(">q", packet[1], 12)[0] == self.fight.current.id
        ]
        if len(pending_begins) > 1:
            raise ValueError("Duplicate unpublished native turn begin")
        first_begin = self.awaiting_ack is not None and bool(pending_begins)
        pending_preparations = [
            packet
            for packet in self.pending
            if packet[0] == 13337
            and len(packet[1]) == 28
            and struct.unpack_from(">q", packet[1], 12)[0] == self.fight.current.id
        ]
        if len(pending_preparations) > 1:
            raise ValueError("Duplicate unpublished native turn preparation")
        start_births = (
            self._unpublished_start_births(self.pending) if first_begin else ()
        )
        packet = recovery_packet(
            self.fight,
            body,
            deadline_ms=deadline_ms,
            new_turn=first_begin,
            excluded_actor_ids=start_births,
            pending_start_packets=self.pending,
            pending_summon_animations=getattr(self, "_pending_summon_animations", ()),
        )
        stats = (
            None
            if self.stats_serializer is None and self.runtime_stats_serializer is None
            else (
                self.runtime_stats_serializer(self.fight.current, self.fight)
                if self.runtime_stats_serializer is not None
                else self.stats_serializer(self.fight.current)
            )
        )
        # Successor callbacks have already committed before the prior turn ACK.
        # Their native effects/creations/retirements are still unpublished here.
        # Replace only the obsolete SU/phase/round/input boundaries; replaying
        # callbacks would apply gameplay twice, while dropping them leaves ghosts.
        superseded_turn_frames = {12053, 12514, 13337, 13482, 13477}
        pending_effects = [
            (opcode, payload)
            for opcode, payload in self.pending
            if opcode not in superseded_turn_frames
        ]
        self.awaiting_ack = None
        self.pending = []
        self.round = timeline_round(self.fight)
        self.fight.native_table_turn = self.round
        if not preserve_clock:
            self._arm_turn()
        # Shared recovery broadcasts this replacement to every owner. Only an
        # actual unpublished successor begin is retained; recovering a turn
        # already delivered must never reset its remaining casts or targets.
        packets = [packet] if start_births else pending_effects + [packet]
        if first_begin and self.fight.current.id in start_births:
            # During an intervening recovery the birth also precedes the
            # current actor's stats, and must never be replayed a second time.
            packets.extend([self._flush(), *pending_effects, self._flush()])
            pending_effects = []
        if stats is not None:
            actor = self.fight.current
            packets.append((12873, actor_state(12873, self.fight.id, actor.id, stats)))
            packets.append(self._flush())
        # Original cjv/cvn restores SU in place and keeps the existing ACTION,
        # actor controller, granted book and shortcut objects. Reentering that
        # phase would replay nonowner649 over their already present shortcuts.
        packets.append(self._flush())
        if first_begin:
            # Preserve the original preparation if it was already pending.
            # Older pending snapshots may contain only begin; its replacement
            # still needs the native selected-fighter/controller handoff.
            preparations = pending_preparations or [
                (
                    13337,
                    self._prefix()
                    + struct.pack(">qq", self.fight.current.id, duration),
                )
            ]
            packets.extend([*preparations, self._flush()])
            if start_births:
                # A recovery request can arrive while the same START batch is
                # still unpublished. Do not let cvn discard those births either.
                packets.extend(pending_effects)
            packets.extend([*pending_begins, self._flush()])
        self.native_timeline_removal_delivery_count = len(
            getattr(self.fight, "native_timeline_removed", ())
        )
        self.native_timeline_restore_pending_turn = None
        self.__dict__.pop("_pending_summon_animations", None)
        return packets

    @native_delivery_boundary
    def interrupted_cleanup(self, player_id):
        """12238 huN=true executes aUH cleanup directly, no false victory result.

        Follow with own player's format17 outside-fight update. Caller restores
        world state and may resend own13974 map data after these notifications.
        """
        actor = self.fight.actors.get(player_id)
        if actor is None or not actor.controlled:
            raise ValueError("Player is not a fight participant")
        self.awaiting_ack = None
        self.pending = []
        self.turn_deadline = self.deadline_turn = None
        self.fight.phase = "finished"
        self.fight.winner = None
        from .combat_world_refresh import actor_refresh

        return [
            (12238, self._prefix() + b"\x01"),
            self._flush(),
            actor_refresh(player_id, b"\x11" + struct.pack(">i", -1)),
        ]
