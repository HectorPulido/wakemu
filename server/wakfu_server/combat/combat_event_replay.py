"""Executable native retained-group replay over one transaction preview.

Event production and clone guards/criteria are supplied by the authority for
an actual source running effect. This module never invents an event ID.
"""

from dataclasses import dataclass, asdict, replace
from contextvars import ContextVar
from contextlib import contextmanager
from concurrent.futures import CancelledError
from .combat_effect_dispatch import EffectInvocation
from .combat_native_events import (
    subscription_selection,
    subscription_actor_ids,
    activation_order_key,
)

# Only a source discriminator survives an event. No retained row, owner, Qf view
# or condition result is kept. Charge includes key strings and container overhead;
# this is a conservative retention budget, not a process-RSS measurement.
from collections import OrderedDict
from threading import RLock
from types import MappingProxyType
from sys import getsizeof

_SUBSCRIPTION_MAX_ENTRIES = 2048
_SUBSCRIPTION_MAX_BYTES = 1024 * 1024
_SUBSCRIPTION_CACHE = OrderedDict()
_SUBSCRIPTION_BYTES = 0
_SUBSCRIPTION_LOCK = RLock()
_SUBSCRIPTION_MISS = object()
# Synchronous scope metadata only; no state survives a read-pass exit.
_READ_PASS_CONTEXTS = ContextVar("native_event_read_pass_contexts", default=())
_SUBSCRIPTION_FALSE = MappingProxyType({"subscription": False})
_SUBSCRIPTION_TRUE = MappingProxyType({"subscription": True})
_GROUP_SUBSCRIPTION_FLAGS = {
    (global_flag, reverse_flag): MappingProxyType(
        dict(
            event_global_subscription=global_flag,
            event_reverse_subscription=reverse_flag,
        )
    )
    for global_flag in (False, True)
    for reverse_flag in (False, True)
}


def _subscription_key(descriptor, reference):
    return (
        descriptor["revision"],
        descriptor["manifest_sha256"],
        descriptor["collection"],
        "native_json",
        reference,
    )


def _subscription_value_get(key):
    with _SUBSCRIPTION_LOCK:
        cached = _SUBSCRIPTION_CACHE.get(key)
        if cached is None:
            return _SUBSCRIPTION_MISS
        _SUBSCRIPTION_CACHE.move_to_end(key)
        value = cached[0]
    return value


def _subscription_get(key):
    value = _subscription_value_get(key)
    if value is _SUBSCRIPTION_MISS:
        return value
    return (
        None
        if value is None
        else (_SUBSCRIPTION_TRUE if value else _SUBSCRIPTION_FALSE)
    )


def _subscription_put(key, row):
    if row is None:
        value = None
    elif type(row) is dict and type(row.get("subscription")) is bool:
        value = row["subscription"]
    else:
        # Preserve legacy malformed-row errors/truthiness at its consumption
        # position; never retain a mutable value as a static boolean.
        return
    _subscription_value_put(key, value)


def _subscription_value_put(key, value):
    global _SUBSCRIPTION_BYTES
    size = getsizeof(key) + sum(map(getsizeof, key)) + getsizeof(value) + 256
    if size > _SUBSCRIPTION_MAX_BYTES:
        return
    with _SUBSCRIPTION_LOCK:
        previous = _SUBSCRIPTION_CACHE.pop(key, None)
        if previous is not None:
            _SUBSCRIPTION_BYTES -= previous[1]
        _SUBSCRIPTION_CACHE[key] = (value, size)
        _SUBSCRIPTION_BYTES += size
        while (
            len(_SUBSCRIPTION_CACHE) > _SUBSCRIPTION_MAX_ENTRIES
            or _SUBSCRIPTION_BYTES > _SUBSCRIPTION_MAX_BYTES
        ):
            _, (_, charge) = _SUBSCRIPTION_CACHE.popitem(last=False)
            _SUBSCRIPTION_BYTES -= charge


def _prefetch_replay_bytes(catalog, keys):
    """Coalesce sealed source reads without retaining decoded listener state."""
    from wakfu_server.combat_published_catalogs import static_catalog_descriptor
    from wakfu_server.native_compiled_catalog import CompiledBatchLimit

    if static_catalog_descriptor(catalog) is None:
        return
    reader = catalog._reader
    limit = min(128, reader.backend.batch_size)

    def warm(batch):
        batch = catalog._cold_prefetch_keys(batch)
        if not batch:
            return
        try:
            reader.get_many_bytes(batch)
        except CompiledBatchLimit:
            if len(batch) <= 1:
                raise
            middle = len(batch) // 2
            warm(batch[:middle])
            warm(batch[middle:])

    try:
        batch, seen = [], set()
        for key in keys:
            if key in seen:
                continue
            seen.add(key)
            batch.append(key)
            if len(batch) == limit:
                warm(batch)
                batch.clear()
        if batch:
            warm(batch)
    except (TimeoutError, CancelledError, InterruptedError):
        raise
    except Exception:
        # Keep malformed/missing source and invocation failures at the original
        # sequential consumption boundary. Byte-cache hits still verify SHA.
        return


@dataclass(frozen=True)
class NativeEventSource:
    uid: int
    generic_effect: int
    value: int
    caster_id: int | None
    target_id: int | None
    cell: tuple[int, int, int]
    event_ids: tuple[int, ...]
    channel: int
    manager_actor_id: int
    source_parent_uid: int | None
    suppresses_level_one: bool
    suppresses_all: bool
    suppressed: bool
    native_events_verified: bool
    cost_source: dict | None = None
    native_container: dict | None = None
    effect_action_id: int | None = None
    zone_trigger_policy: dict | None = None
    effect_flags: tuple[int, ...] | None = None  # Actual source PK/eVn REP flags.
    native_definition_present: bool | None = None
    native_definition_variant: int | None = None  # Actual PK.dd(1) source value.
    native_execution_status: int | None = None  # Actual eZR.cYh when observed.
    native_execution_blocked: bool | None = None  # Proven cYh()==7 predicate.
    final_modifier: object = (
        None  # Transient live faq accumulator; never retained on Fight.
    )
    runner_modifier: object = (
        None  # Transient live Qe amount, excluded from descriptors.
    )

    def validate(self):
        from .combat_movement_payment_events import valid_movement_descriptor

        movement_payment = valid_movement_descriptor(
            self.cost_source, caster_id=self.caster_id, target_id=self.target_id
        )
        if movement_payment:
            costs = self.cost_source["action_costs"]
            hour_wp = (
                self.cost_source["movement_payment_policy"].get("payment_phase")
                == "hour_wp"
            )
            identifiers = (
                (0, 60, 2263)
                if hour_wp
                else tuple(
                    sorted(
                        {0, 74}
                        | ({65} if costs["mp"] else set())
                        | ({55} if costs["ap"] else set())
                        | ({60} if costs["wp"] else set())
                    )
                )
            )
            if (
                self.event_ids != identifiers
                or self.value != costs["ap"] | (costs["mp"] << 8) | (costs["wp"] << 16)
                or self.channel not in (3, 4, 30, 40, 31, 41)
            ):
                raise ValueError("Movement eWf source differs from its payment")
        synthetic_payment = (
            self.uid == -1
            and self.generic_effect == -1
            and self.native_definition_present is False
            and self.native_container == {"present": False}
            and self.effect_action_id is None
            and self.effect_flags is None
            and self.native_execution_status == -1
            and isinstance(self.cost_source, dict)
            and self.cost_source.get("runner_class") == "eWf"
            and self.cost_source.get("spell_context") == {"present": False}
            and (
                (
                    self.cost_source.get("paid_ability_policy") is None
                    and self.cost_source.get("movement_payment_policy") is None
                )
                or movement_payment
                or self.cost_source.get("paid_ability_policy")
                == {"payer_id": self.caster_id, "mi": True, "mh": False}
                and self.cost_source.get("movement_payment_policy") is None
                and self.caster_id == self.target_id
            )
            and isinstance(self.cost_source.get("action_costs"), dict)
            and set(self.cost_source["action_costs"]) == {"ap", "mp", "wp"}
            and all(
                type(v) is int and -128 <= v <= 127
                for v in self.cost_source["action_costs"].values()
            )
        )
        from .combat_breeze_payment_events import valid_fad_source

        synthetic_breeze = (
            self.uid == -1
            and self.generic_effect == -1
            and self.native_definition_present is False
            and self.native_container == {"present": False}
            and self.effect_action_id is None
            and self.effect_flags is None
            and self.native_execution_status == -1
            and valid_fad_source(self.cost_source)
            and self.caster_id == self.target_id == self.cost_source["payer_id"]
            and self.value == self.cost_source["requested_delta"]
            and tuple(self.event_ids) == (0, 2246)
        )
        if (
            self.native_events_verified is not True
            or type(self.uid) is not int
            or not (0 < self.uid < (1 << 63) or synthetic_payment or synthetic_breeze)
        ):
            raise ValueError("Verified native running-effect event source required")
        if (
            type(self.generic_effect) is not int
            or len(self.cell) != 3
            or any(type(v) is not int for v in self.cell)
        ):
            raise ValueError("Native source identity and cell required")
        if type(self.value) is not int or not -(1 << 31) <= self.value < (1 << 31):
            raise ValueError("Native source running-effect value required")
        if type(self.manager_actor_id) is not int or self.manager_actor_id == 0:
            raise ValueError("Actual native recipient manager actor required")
        if any(
            type(v) is not bool
            for v in (self.suppresses_level_one, self.suppresses_all, self.suppressed)
        ):
            raise ValueError("Native source suppression flags required")
        if not isinstance(self.event_ids, tuple) or any(
            type(v) is not int or v < 0 for v in self.event_ids
        ):
            raise ValueError("Native source event IDs required")

        for observed in (self.native_definition_present, self.native_execution_blocked):
            if observed is not None and type(observed) is not bool:
                raise ValueError("Invalid native source predicate observation")
        if self.native_definition_variant is not None and (
            type(self.native_definition_variant) is not int
            or not -(1 << 63) <= self.native_definition_variant < (1 << 63)
        ):
            raise ValueError("Invalid native source PK variant")
        if self.native_execution_status is not None and (
            type(self.native_execution_status) is not int
            or not -128 <= self.native_execution_status <= 127
        ):
            raise ValueError("Invalid native source execution status")
        if (
            self.native_execution_status is not None
            and self.native_execution_blocked is not None
            and self.native_execution_blocked != (self.native_execution_status == 7)
        ):
            raise ValueError("Inconsistent native source blocked observation")

        if self.final_modifier is not None:
            from .combat_final_modifier import NativeFinalModifier

            if not isinstance(self.final_modifier, NativeFinalModifier):
                raise ValueError("Missing native faq source descriptor")
            self.final_modifier.validate()
            if (
                self.final_modifier.uid != self.uid
                or self.final_modifier.family != self.effect_action_id
            ):
                raise ValueError("Native faq source descriptor identity mismatch")


@dataclass(frozen=True)
class NativeExternalEvent:
    """Server external delivery with native null source; no running-effect UID."""

    manager_actor_id: int
    event_ids: tuple[int, ...]
    channel: int
    # These fields let native selection reuse its source-absent branch.
    uid: None = None
    source_parent_uid: None = None
    caster_id: None = None
    target_id: None = None
    suppresses_level_one: bool = False
    suppresses_all: bool = False
    suppressed: bool = False
    cast_boundary_context: dict | None = None
    turn_boundary_context: dict | None = None
    movement_boundary_context: dict | None = None

    def validate(self):
        if self.movement_boundary_context is not None:
            from .combat_external_movement_recipient import (
                validate_movement_boundary_context,
            )

            validate_movement_boundary_context(self.movement_boundary_context)
            if (
                self.event_ids != (1005,)
                or self.turn_boundary_context is not None
                or self.cast_boundary_context is not None
            ):
                raise ValueError(
                    "Movement facts require one matching external boundary"
                )
        if self.turn_boundary_context is not None:
            from .combat_turn_events import validate_turn_boundary_context

            validate_turn_boundary_context(self.turn_boundary_context)
            if self.event_ids != (self.turn_boundary_context["event_id"],):
                raise ValueError("Turn boundary facts require matching external event")
            if self.cast_boundary_context is not None:
                raise ValueError("External event cannot combine cast and turn facts")
        if self.cast_boundary_context is not None:
            from .combat_cast_events import validate_cast_boundary_context

            validate_cast_boundary_context(self.cast_boundary_context)
            if self.event_ids not in ((1024,), (1025,)):
                raise ValueError("Cast boundary facts require external cast event")
        if (
            type(self.manager_actor_id) is not int
            or self.manager_actor_id == 0
            or type(self.channel) is not int
            or not isinstance(self.event_ids, tuple)
            or any(type(v) is not int or v < 0 for v in self.event_ids)
            or any(
                getattr(self, name) is not None
                for name in ("uid", "source_parent_uid", "caster_id", "target_id")
            )
            or self.suppresses_level_one
            or self.suppresses_all
            or self.suppressed
        ):
            raise ValueError("Native external null-source event required")


@dataclass(frozen=True)
class NativeCloneAuthority:
    def __getattribute__(self, name):
        value = object.__getattribute__(self, name)
        if name in ("executable", "condition_context"):
            from .combat_runtime_backrefs import FactoryMethod

            if type(value) is FactoryMethod:
                owner = value.owner.get()
                return value.function.__get__(owner, type(owner))
        return value

    executable: (
        object  # (effect, invocation, source) -> bool; eZR.i corpse/context guards
    )
    condition_context: (
        object  # (effect, invocation, source) -> current native criterion context
    )


_ACTIVE_TRIGGER_KEYS = ContextVar("native_qj_active_trigger_keys", default=frozenset())


class NativeTriggerHistory:
    """Qj.b/a/bcm tracks active (generic,caster,target) triples, not all past executions."""

    @property
    def active(self):
        # Qj is thread-local, shared by nested runtime/replay instances.
        # Immutable values also isolate copied asynchronous contexts.
        return set(_ACTIVE_TRIGGER_KEYS.get())

    def enter(self, generic, caster, target):
        key = (
            generic,
            0 if caster is None else caster,
            0 if target is None else target,
        )
        if key in self.active:
            return None
        _ACTIVE_TRIGGER_KEYS.set(_ACTIVE_TRIGGER_KEYS.get() | {key})
        return key

    def leave(self, key):
        active = _ACTIVE_TRIGGER_KEYS.get()
        if key not in active:
            raise ValueError("Native trigger history scope is not active")
        _ACTIVE_TRIGGER_KEYS.set(active - {key})


class NativeEventReplay:
    @property
    def dispatcher(self):
        from .combat_runtime_backrefs import resolved_owner

        return resolved_owner(self._dispatcher_owner)

    @dispatcher.setter
    def dispatcher(self, value):
        self._dispatcher_owner = value

    def __init__(self, dispatcher, retention):
        self.dispatcher, self.retention = dispatcher, retention
        self.history = NativeTriggerHistory()
        self._read_pass = None

    @contextmanager
    def read_pass(self):
        """Share a complete view only across adjacent callback-free deliveries.

        The caller owns this callback-free scope. Selected callbacks suspend
        inherited same-fight scopes and may open fresh callback-free scopes.
        No view survives on Fight, across operations, or a nested scope exit.
        """
        previous = self._read_pass
        if previous is not None:
            previous["view"] = None
            previous.pop("ordinary_facts", None)
        current = {
            "retention": self.retention,
            "fight": self.retention.fight,
            "view": None,
        }
        self._read_pass = current
        token = _READ_PASS_CONTEXTS.set((*_READ_PASS_CONTEXTS.get(), (self, current)))
        try:
            yield
        finally:
            try:
                current["view"] = None
                current.pop("ordinary_facts", None)
                if previous is not None:
                    previous["view"] = None
                    previous.pop("ordinary_facts", None)
                self._read_pass = previous
            finally:
                _READ_PASS_CONTEXTS.reset(token)

    def invalidate_read_pass(self):
        if self._read_pass is not None:
            self._read_pass["view"] = None
            self._read_pass.pop("ordinary_facts", None)

    @contextmanager
    def _callback_read_boundary(self, view=None):
        from .combat_structural_qf_scope import callback_projection_boundary

        with callback_projection_boundary(self.retention):
            with self._legacy_callback_read_boundary(view):
                yield

    @contextmanager
    def _legacy_callback_read_boundary(self, view=None):
        """Callbacks inherit no same-fight read snapshot, even within one call.

        A callback may open a fresh explicit callback-free read pass. Suspend
        only existing contexts and restore their exact pointers, cleared.
        """
        active = _READ_PASS_CONTEXTS.get()
        previous = self._read_pass
        if previous is None and not active:
            yield
            return
        from .combat_retained_effects import NativeRetainedEffectView

        # Real views carry their already validated fight. Custom views are not
        # queried for new properties; their own retention scope still clears.
        native_view = type(view) is NativeRetainedEffectView
        known_fight = native_view or (
            type(previous) is dict and previous.get("retention") is self.retention
        )
        fight = (
            view.fight if native_view else (previous["fight"] if known_fight else None)
        )
        if not known_fight:
            # A different replay can enter this boundary without its own pass.
            # Read only exact native retention storage, never a PV getter or a
            # newly imported catalog/provider while handling custom callbacks.
            from sys import modules

            module = modules.get(__package__ + ".combat_retained_runtime")
            native_type = (
                None if module is None else module.__dict__.get("NativeRetainedRuntime")
            )
            if native_type is not None and type(self.retention) is native_type:
                storage = native_type.__dict__["__dict__"].__get__(self.retention)
                if "fight" in storage:
                    fight = dict.get(storage, "fight")
                    known_fight = True
        relevant = []
        suspended = []
        visited = set()
        try:
            for replay, scope in active:
                matches = (
                    scope["fight"] is fight
                    if known_fight
                    else scope["retention"] is self.retention
                )
                if not matches:
                    continue
                relevant.append(scope)
                scope["view"] = None
                scope.pop("ordinary_facts", None)
                if replay._read_pass is scope and id(replay) not in visited:
                    visited.add(id(replay))
                    suspended.append((replay, scope))
                    replay._read_pass = None
            # Also preserve callers that supplied a pre-existing current scope.
            if previous is not None and id(self) not in visited:
                previous["view"] = None
                previous.pop("ordinary_facts", None)
                suspended.append((self, previous))
                self._read_pass = None
            yield
        finally:
            for scope in relevant:
                scope["view"] = None
                scope.pop("ordinary_facts", None)
            for replay, scope in reversed(suspended):
                scope["view"] = None
                scope.pop("ordinary_facts", None)
                replay._read_pass = scope

    def _current_view(self, manager_id=None):
        from .combat_structural_qf_scope import event_frame
        from .combat_structural_event_view import NativeRetainedEventPopulation
        from .combat_retained_query import ReplayQueries, replay_queries

        def build():
            if manager_id is not None:
                indexed = replay_queries(self.retention, indexed_only=True)
                if indexed is not None:
                    return indexed
            if manager_id is not None and event_frame(self.retention) is not None:
                return self.retention.event_population()
            if manager_id is not None:
                local = replay_queries(self.retention)
                if local is not None:
                    return local
            return self.retention.view()

        def selected(value):
            if type(value) is ReplayQueries:
                return (
                    value.full_view()
                    if manager_id is None
                    else value.for_manager(manager_id)
                )
            if type(value) is NativeRetainedEventPopulation:
                if manager_id is None:
                    return self.retention.view()
                return value.for_manager(manager_id)
            return value

        current = self._read_pass
        if current is None:
            return selected(build())
        if (
            current["retention"] is not self.retention
            or current["fight"] is not self.retention.fight
        ):
            current["view"] = None
            current.pop("ordinary_facts", None)
            return selected(build())
        if current["view"] is None:
            current["view"] = build()
            if type(current["view"]) is ReplayQueries:
                current["view"].enable_read_pass_cache()
        return selected(current["view"])

    def __call__(self, source, *, authority, eligible_uids=None):
        if not isinstance(
            source, (NativeEventSource, NativeExternalEvent)
        ) or not isinstance(authority, NativeCloneAuthority):
            raise ValueError("Native event source and clone authority required")
        source.validate()
        if eligible_uids is not None and (
            not isinstance(eligible_uids, frozenset)
            or any(type(uid) is not int or uid <= 0 for uid in eligible_uids)
        ):
            raise ValueError("Explicit retained UID scope required")
        if not callable(authority.executable) or not callable(
            authority.condition_context
        ):
            raise ValueError("Native clone callbacks required")
        from .combat_structural_qf_scope import qualify_replay

        qualify_replay(self.dispatcher, self.retention, authority)
        view = self._current_view(source.manager_actor_id)
        from .combat_retained_effects import NativeRetainedEffectView

        entries = (
            view.manager_entries(source.manager_actor_id)
            if type(view) is NativeRetainedEffectView
            else view.entries
        )
        from wakfu_server.combat_published_catalogs import static_catalog_descriptor

        group_metadata = self.retention.metadata["effects"]
        group_descriptor = static_catalog_descriptor(group_metadata)
        if (
            group_descriptor is not None
            and group_metadata.representation != "native_json"
        ):
            group_descriptor = None

        def group_key(reference):
            return _subscription_key(group_descriptor, reference) + ("group_flags",)

        def group_cached(reference):
            if group_descriptor is None:
                return _SUBSCRIPTION_MISS
            return _subscription_value_get(group_key(reference))

        def group_definition(reference):
            cached = group_cached(reference)
            if cached is not _SUBSCRIPTION_MISS:
                return _GROUP_SUBSCRIPTION_FLAGS[cached], None
            definition = group_metadata[reference]
            # Invalid rows retain their original indexing/error order below.
            if group_descriptor is not None and type(definition) is dict:
                flags = tuple(
                    definition.get(field)
                    for field in (
                        "event_global_subscription",
                        "event_reverse_subscription",
                    )
                )
                if all(type(flag) is bool for flag in flags):
                    _subscription_value_put(group_key(reference), flags)
            return definition, definition

        _prefetch_replay_bytes(
            group_metadata,
            (
                str(row["invocation"]["reference"])
                for entry in entries
                if (eligible_uids is None or entry.uid in eligible_uids)
                and entry.manager_id == source.manager_actor_id
                and (
                    row := self.retention.fight.native_owned_group_effects.get(
                        entry.uid
                    )
                )
                is not None
                and group_cached(str(row["invocation"]["reference"]))
                is _SUBSCRIPTION_MISS
            ),
        )
        if source.channel in (4, 40, 41):
            _prefetch_replay_bytes(
                self.dispatcher.effects,
                (
                    str(entry.generic_effect)
                    for entry in entries
                    if (eligible_uids is None or entry.uid in eligible_uids)
                    and entry.manager_id == source.manager_actor_id
                    and self.retention.fight.native_owned_group_effects.get(entry.uid)
                    is None
                    and entry.uid
                    in getattr(self.retention.fight, "owned_stat_effects", {})
                ),
            )
        queued = []
        remove = []
        applied_scalar_removal = False
        metadata_window = {}
        metadata_window_end = 0
        metadata_window_source = None
        sequential_metadata = False

        def non_group_definition(index, entry):
            nonlocal metadata_window, metadata_window_end
            nonlocal metadata_window_source, sequential_metadata
            effects = self.retention.metadata["effects"]
            key = str(entry.generic_effect)
            if not sequential_metadata:
                from wakfu_server.combat_published_catalogs import (
                    static_catalog_descriptor,
                )

                descriptor = static_catalog_descriptor(effects)
                if descriptor is None or effects.representation != "native_json":
                    return effects.get(key)
                cached = _subscription_get(_subscription_key(descriptor, key))
                if cached is not _SUBSCRIPTION_MISS:
                    return cached
                if (
                    index >= metadata_window_end
                    or metadata_window_source is not effects
                ):
                    metadata_window = {}
                    metadata_window_source = None
                    # A pure current-view window only: no listener activation,
                    # fight/owner result or cross-operation metadata is cached.
                    reader = effects._reader
                    limit = min(128, reader.backend.batch_size)
                    keys, positions, seen = [], [], set()
                    metadata_window_end = index
                    for following in range(index, len(entries)):
                        candidate = entries[following]
                        metadata_window_end = following + 1
                        if (
                            eligible_uids is not None
                            and candidate.uid not in eligible_uids
                            or candidate.manager_id != source.manager_actor_id
                            or self.retention.fight.native_owned_group_effects.get(
                                candidate.uid
                            )
                            is not None
                        ):
                            continue
                        candidate_key = str(candidate.generic_effect)
                        if candidate_key not in seen:
                            seen.add(candidate_key)
                            keys.append(candidate_key)
                            positions.append(following)
                        if len(keys) == limit:
                            break

                    try:
                        from wakfu_server.native_compiled_catalog import (
                            CompiledBatchLimit,
                        )

                        while True:
                            try:
                                metadata_window = reader.get_many(keys)
                                # A successful sealed batch authenticates both
                                # returned records and absent original keys.
                                for reference in keys:
                                    _subscription_put(
                                        _subscription_key(descriptor, reference),
                                        metadata_window.get(reference),
                                    )
                                break
                            except CompiledBatchLimit:
                                if len(keys) <= 1:
                                    raise
                                # Shrink this window rather than retaining both
                                # halves beyond the reader's aggregate byte cap.
                                keys = keys[: len(keys) // 2]
                                metadata_window_end = positions[len(keys) - 1] + 1
                        metadata_window_source = effects
                    except (TimeoutError, CancelledError, InterruptedError):
                        raise
                    except Exception:
                        # A later corrupt/malformed record must not precede
                        # the original first entry's guard or error. Re-read
                        # sequentially; its unchanged reader still fails closed.
                        metadata_window = {}
                        metadata_window_source = None
                        sequential_metadata = True
                if not sequential_metadata:
                    return metadata_window.get(key)
            return effects.get(key)

        for index, entry in enumerate(entries):
            if eligible_uids is not None and entry.uid not in eligible_uids:
                continue
            if entry.manager_id != source.manager_actor_id:
                continue
            row = self.retention.fight.native_owned_group_effects.get(entry.uid)
            if row is None:
                definition = non_group_definition(index, entry)
                if definition is not None and definition["subscription"]:
                    raise ValueError(
                        "Subscribed retained family has no native replay runner "
                        f"(uid={entry.uid}, reference={entry.generic_effect}, "
                        f"family={entry.effect_class}, manager={entry.manager_id})"
                    )
                if source.channel in (4, 40, 41):
                    from .combat_external_event_removal import applied_removal_contract

                    contract = applied_removal_contract(
                        self.dispatcher, self.retention, entry
                    )
                    if contract is not None:
                        masks, flags, definition = contract
                        action = subscription_selection(
                            masks=masks,
                            event_ids=source.event_ids,
                            channel=source.channel,
                            global_subscription=definition["event_global_subscription"],
                            reversed_subscription=definition[
                                "event_reverse_subscription"
                            ],
                            flags=flags,
                            source_present=isinstance(source, NativeEventSource),
                            source_suppresses_level_one=source.suppresses_level_one,
                            source_suppresses_all=source.suppresses_all,
                            source_suppressed=source.suppressed,
                            source_is_self=source.uid == entry.uid,
                            source_parent_is_self=source.source_parent_uid == entry.uid,
                        )
                        if action == "remove":
                            remove.append(entry.uid)
                            applied_scalar_removal = True
                continue
            reference = str(row["invocation"]["reference"])
            definition, complete_definition = group_definition(reference)
            action = subscription_selection(
                masks=row["native_subscription_masks"],
                event_ids=source.event_ids,
                channel=source.channel,
                global_subscription=definition["event_global_subscription"],
                reversed_subscription=definition["event_reverse_subscription"],
                flags=row["native_effect_flags"],
                source_present=isinstance(source, NativeEventSource),
                source_suppresses_level_one=source.suppresses_level_one,
                source_suppresses_all=source.suppresses_all,
                source_suppressed=source.suppressed,
                source_is_self=source.uid == entry.uid,
                source_parent_is_self=source.source_parent_uid == entry.uid,
            )
            if action == "remove":
                remove.append(entry.uid)
            elif action == "activate":
                if complete_definition is None:
                    complete_definition = group_metadata[reference]
                definition = complete_definition
                queued.append((entry, row, definition))
        if remove or queued:
            # Even a denied, exhausted or already removed listener can reach
            # authority callbacks. Later managers must see their current state.
            self.invalidate_read_pass()
        # Native eZX.a removes queued listeners before sorting/activating survivors.
        if remove:
            with self._callback_read_boundary(view):
                from .combat_retained_runtime import remove_now

                remove_now(self.retention, view, remove)
                if applied_scalar_removal:
                    # Concrete scalar handlers reverse and publish their owned
                    # effect; their central records normally prune lazily on the
                    # next view. This event can execute queued criteria first, so
                    # reconcile the actual removal at this mutation boundary.
                    self.retention.synchronize()
        queued.sort(
            key=lambda item: activation_order_key(
                priority=item[2]["event_priority"],
                generic_effect=item[0].generic_effect,
                uid=item[0].uid,
            )
        )
        _prefetch_replay_bytes(
            self.dispatcher.effects,
            (str(row["invocation"]["reference"]) for _, row, _ in queued),
        )
        outcomes = []
        for entry, row, definition in queued:
            with self._callback_read_boundary(view):
                if (
                    isinstance(source, NativeEventSource)
                    and source.runner_modifier is not None
                ):
                    from .combat_trigger_value_modifier import NativeRunnerAmount

                    runner = source.runner_modifier
                    if (
                        not isinstance(runner, NativeRunnerAmount)
                        or runner.uid != source.uid
                        or runner.family != source.effect_action_id
                    ):
                        raise ValueError(
                            "Native source runner amount identity mismatch"
                        )
                    from .combat_runner_target import current_runner_target

                    source = replace(
                        source,
                        value=runner.value,
                        target_id=current_runner_target(runner, source.target_id),
                    )
                if entry.uid not in self.retention.fight.native_owned_group_effects:
                    continue
                count = row.get("execution_count")
                if type(count) is not int or not -2147483648 <= count <= 2147483647:
                    raise ValueError("Missing native retained listener execution count")
                original = EffectInvocation(
                    **dict(
                        row["invocation"],
                        cell=tuple(row["invocation"]["cell"]),
                        native_value_scope=None,
                    )
                )
                retained_container = self.retention.replay_container(
                    row, entry, original
                )
                if retained_container is not None:
                    # Replay runs under a fight-scoped dispatcher, not the
                    # original spell's runtime plan. Restore the exact container
                    # snapshot captured when this listener was registered.
                    original = replace(
                        original,
                        native_retained_container=dict(retained_container),
                    )
                caster, target = subscription_actor_ids(
                    target_code=definition["event_target_code"],
                    caster_code=definition["event_caster_code"],
                    original_caster=original.caster_id,
                    original_target=original.target_id,
                    manager_actor=entry.manager_id,
                    source_caster=source.caster_id,
                    source_target=source.target_id,
                    source_present=isinstance(source, NativeEventSource),
                )
                # The reviewed NPC table publisher owns its manager and the
                # live area that installed this listener. Resolve manager /
                # original-caster operands without manufacturing a source Qe.
                if (
                    isinstance(source, NativeExternalEvent)
                    and source.event_ids == (1003,)
                    and source.channel == 61
                    and definition["event_caster_code"] == 2
                    and definition["event_target_code"] == 3
                ):
                    fight = self.retention.fight
                    area = getattr(fight, "native_effect_areas", {}).get(
                        original.caster_id
                    )
                    if area is not None and area["owner_id"] == entry.manager_id:
                        record = getattr(
                            fight, "native_encounter_scene_round_starts", {}
                        ).get(str(fight.native_timeline_round), {})
                        if any(
                            delivery["actor_id"] == entry.manager_id
                            and entry.uid in delivery["eligible_uids"]
                            for delivery in record.get("deliveries", ())
                        ):
                            caster, target = entry.manager_id, original.caster_id
                from .combat_encounter_scene_external_participant import (
                    replay_external_participant,
                )

                scene_caster = replay_external_participant(
                    self.dispatcher,
                    source,
                    entry=entry,
                    original=original,
                )
                if scene_caster is not None:
                    caster = scene_caster
                from .rii_lesson_start_source import start_caster as rii_start_caster

                lesson_caster = rii_start_caster(
                    self.retention.fight,
                    source,
                    entry=entry,
                    original=original,
                )
                if lesson_caster is not None:
                    caster = lesson_caster
                from .combat_encounter_owned_start_binding import owned_start_caster

                reconstructed_caster = owned_start_caster(
                    self.retention.fight,
                    source,
                    entry=entry,
                    original=original,
                    definition=definition,
                    effect=self.dispatcher.effects[str(original.reference)],
                )
                if reconstructed_caster is not None:
                    caster = reconstructed_caster
                from .combat_encounter_movement_binding import movement_caster

                committed_caster = movement_caster(
                    self.retention.fight,
                    source,
                    entry=entry,
                    original=original,
                    definition=definition,
                    effect=self.dispatcher.effects[str(original.reference)],
                )
                if committed_caster is not None:
                    caster = committed_caster
                from .combat_encounter_npc_start_binding import npc_start_caster

                npc_caster = npc_start_caster(
                    self.retention.fight,
                    source,
                    entry=entry,
                    original=original,
                    definition=definition,
                    effect=self.dispatcher.effects[str(original.reference)],
                )
                if npc_caster is not None:
                    caster = npc_caster
                if original.reference == 240522:
                    from .combat_samarilion_link_start import samarilion_start_caster

                    summon_caster = samarilion_start_caster(
                        self.retention.fight,
                        source,
                        entry=entry,
                        original=original,
                        definition=definition,
                        effect=self.dispatcher.effects[str(original.reference)],
                    )
                    if summon_caster is not None:
                        caster = summon_caster
                from .combat_external_turn_recipient import (
                    external_turn_recipient,
                    external_turn_caster,
                    owned_turn_state_pair,
                )

                state_pair = owned_turn_state_pair(
                    self.retention.fight,
                    source,
                    entry=entry,
                    original=original,
                    definition=definition,
                )
                if state_pair is not None:
                    caster, target = state_pair
                    recipient = self.retention.fight.actors.get(target)
                    if recipient is None or recipient.hp <= 0:
                        continue
                caster = external_turn_caster(
                    self.retention.fight,
                    source,
                    caster_code=definition["event_caster_code"],
                    original_caster=caster,
                )
                target = external_turn_recipient(
                    self.retention.fight,
                    source,
                    target_code=definition["event_target_code"],
                    original_target=target,
                )
                from .combat_external_turn_recipient import external_movement_recipient

                target = external_movement_recipient(
                    self.retention.fight,
                    source,
                    target_code=definition["event_target_code"],
                    original_target=target,
                )
                if caster is None:
                    raise ValueError("Native group clone requires caster actor")
                from .combat_state_managers import registered_area_pv

                target_manager = (
                    (
                        self.retention.fight.actors.get(target)
                        or registered_area_pv(self.retention.fight, target)
                    )
                    if target is not None
                    else None
                )
                if target is not None and target_manager is None:
                    raise ValueError("Native group clone target manager absent")
                cell = (
                    target_manager.position
                    if target is not None
                    else (
                        source.cell
                        if isinstance(source, NativeEventSource)
                        else original.cell
                    )
                )
                if (
                    target is None
                    and isinstance(source, NativeExternalEvent)
                    and source.cast_boundary_context is not None
                ):
                    # Wakemu cast policy supplies the validated cast anchor for
                    # null-PV cell groups. It does not fabricate a native Qe source
                    # or replace an explicitly selected actor recipient.
                    from .combat_cast_events import validate_cast_boundary_context

                    context = validate_cast_boundary_context(
                        source.cast_boundary_context
                    )
                    cell = tuple(context["target_cell"])
                source_context = (
                    asdict(replace(source, final_modifier=None, runner_modifier=None))
                    if isinstance(source, NativeEventSource)
                    else None
                )
                if source_context is not None:
                    from .combat_state_runner import NativeRunnerStateLevel

                    if isinstance(source.runner_modifier, NativeRunnerStateLevel):
                        source_context[
                            "native_apply_state_reference"
                        ] = source.runner_modifier.reference
                        source_context["native_source_is_eWu"] = True
                    elif source.runner_modifier is not None:
                        source_context["native_source_is_eWu"] = False
                    source_context.pop("final_modifier", None)
                    source_context.pop("runner_modifier", None)
                invocation = replace(
                    original,
                    caster_id=caster,
                    target_id=target,
                    cell=cell,
                    base_uid=entry.uid,
                    # A retained spell listener already selected its variant
                    # on cast. Its children run inside a later turn dispatcher.
                    native_replayed_spell_variant=(
                        self.dispatcher.effects[str(original.reference)]["variant"]
                        if isinstance(source, NativeExternalEvent)
                        and source.turn_boundary_context is not None
                        and retained_container is not None
                        and retained_container.get("is_spell") is True
                        and original.state_uid is None
                        else None
                    ),
                    wakemu_fresh_child_selection=False,
                    native_trigger_context=(source_context),
                    native_turn_boundary_context=(
                        source.turn_boundary_context
                        if isinstance(source, NativeExternalEvent)
                        else None
                    ),
                    native_movement_boundary_context=(
                        source.movement_boundary_context
                        if isinstance(source, NativeExternalEvent)
                        else None
                    ),
                    native_cast_boundary_context=(
                        source.cast_boundary_context
                        if isinstance(source, NativeExternalEvent)
                        else None
                    ),
                )
                if invocation.reference in (217198, 188141) and isinstance(
                    source, NativeExternalEvent
                ):
                    from .combat_sanctuary_exposure import bind_exposure_start

                    invocation = bind_exposure_start(
                        self.retention.fight, invocation, source, definition
                    )
                if invocation.reference == 238484 and isinstance(
                    source, NativeExternalEvent
                ):
                    from .combat_ogrest_phase_controller import (
                        bind_ochre_turn_recipient,
                    )

                    invocation = bind_ochre_turn_recipient(
                        self.retention.fight, invocation, source, definition
                    )
                    target = invocation.target_id
                key = self.history.enter(
                    entry.generic_effect, invocation.caster_id, target
                )
                if key is None:
                    continue
                try:
                    effect = self.dispatcher.effects[str(invocation.reference)]
                    with self._callback_read_boundary(view):
                        executable = authority.executable(effect, invocation, source)
                    accepted = False

                    def allocate_clone():
                        nonlocal accepted
                        uid = self.retention.fight.allocate_effect_uid()
                        accepted = True
                        return uid

                    from .combat_final_modifier import final_modifier_source

                    from contextlib import nullcontext

                    # Native clones keep their actual PL pointer for all children,
                    # including siblings after another child removes its Qf carrier.
                    # Scope ends with this activation; it does not revive the state.
                    owner_scope = nullcontext()
                    if original.state_uid is not None:
                        owner_scope = self.retention.container_scope(original)
                    from .rift_ko_cleanup import cleanup_scope
                    from .combat_retained_departure_source import (
                        retained_activation_scope,
                    )

                    with retained_activation_scope(
                        self.retention.fight, self.dispatcher, invocation
                    ), final_modifier_source(source), owner_scope, cleanup_scope(
                        self.retention,
                        self.dispatcher,
                        source,
                        entry=entry,
                        original=original,
                        effect=self.dispatcher.effects[str(original.reference)],
                        definition=definition,
                    ):
                        with self._callback_read_boundary(view):
                            outcomes.append(
                                self.dispatcher.execute_activation(
                                    invocation,
                                    source=source,
                                    condition_context=authority.condition_context,
                                    executable=executable,
                                    allocate_uid=allocate_clone,
                                )
                            )
                    # Qe.k decrements the original listener after an accepted clone,
                    # independently of whether any child reported success.
                    if (
                        accepted
                        and entry.uid in self.retention.fight.native_owned_group_effects
                        and count >= 0
                    ):
                        count = max(0, count - 1)
                        row["execution_count"] = count
                        if count == 0:
                            self.retention.remove_group(entry.uid)
                finally:
                    self.history.leave(key)
        return tuple(outcomes)


HEALING_ELEMENT_EVENT_IDS = {25: 17, 251: 16, 253: 15, 258: 13, 259: 14, 1084: 30}


def healing_event_source(
    effect,
    invocation,
    packet,
    *,
    channel,
    manager_actor_id,
    source_suppressed,
    definition_suppresses_level_one,
    extra_dynamic_event_ids,
):
    """Build source from an actual eXs application packet and audited event production.

    eXs.bbx emits0/1; eZR.bby emits the registry's element event. Extra runtime
    events must be supplied explicitly (empty when authoritatively absent).
    """
    import struct
    from .combat_effect_removal import _identity_fields

    if not isinstance(packet, bytes) or len(packet) < 19:
        raise ValueError("Owned native healing packet required")
    fight, action, sequence, reserved, kind, size = struct.unpack(
        ">iiiBih", packet[:19]
    )
    if (
        kind != effect["effect_class"]
        or kind not in HEALING_ELEMENT_EVENT_IDS
        or len(packet) != 19 + size
    ):
        raise ValueError("Native healing source packet family/size mismatch")
    fields = _identity_fields(packet[19:])
    expected = (invocation.reference, invocation.caster_id, invocation.target_id)
    signed = lambda v: v - (1 << 64) if v >= (1 << 63) else v
    if (fields.get(3), signed(fields.get(6, 0)), signed(fields.get(7, 0))) != expected:
        raise ValueError("Native healing source identity mismatch")
    if (
        type(source_suppressed) is not bool
        or type(definition_suppresses_level_one) is not bool
    ):
        raise ValueError("Explicit native source suppression required")
    if not isinstance(extra_dynamic_event_ids, tuple) or any(
        type(v) is not int or v < 0 for v in extra_dynamic_event_ids
    ):
        raise ValueError("Explicit native dynamic event IDs required")
    masks = effect["target_masks"]
    flags = effect["native_effect_flags"]
    emitted = {
        0,
        1,
        HEALING_ELEMENT_EVENT_IDS[kind],
        *(masks[6] or ()),
        *extra_dynamic_event_ids,
    }
    parent = (
        None
        if invocation.native_trigger_context is None
        else invocation.native_trigger_context["uid"]
    )
    return NativeEventSource(
        fields[1],
        invocation.reference,
        signed(fields.get(4, 0)),
        invocation.caster_id,
        invocation.target_id,
        invocation.cell,
        tuple(sorted(emitted)),
        channel,
        manager_actor_id,
        parent,
        source_suppressed or definition_suppresses_level_one or 5 in flags,
        6 in flags,
        source_suppressed,
        True,
    )


@dataclass(frozen=True)
class NativeHealingEventAuthority:
    """Authority returns ordered real Qf deliveries for this source application.

    sources(preview, plan, effect, invocation, packet) must return validated
    NativeEventSource objects. It owns Qe.a routing (caster30, target3, globals31),
    suppression and dynamic events; they cannot be inferred from a heal packet.
    """

    sources: object
    clone: NativeCloneAuthority


class NativeHealingEventEmitter:
    def __init__(self, replay, authority, *, preview, plan):
        if not isinstance(authority, NativeHealingEventAuthority) or not callable(
            authority.sources
        ):
            raise ValueError("Authoritative native healing deliveries required")
        if not isinstance(authority.clone, NativeCloneAuthority):
            raise ValueError("Authoritative native clone context required")
        self.replay, self.authority, self.preview, self.plan = (
            replay,
            authority,
            preview,
            plan,
        )

    def __call__(self, effect, invocation, packet):
        # Materialize/validate all routes before replay mutates the same preview.
        sources = tuple(
            self.authority.sources(self.preview, self.plan, effect, invocation, packet)
        )
        from .combat_effect_removal import _identity_fields
        import struct

        fight, action = struct.unpack(">ii", packet[:8])
        fields = _identity_fields(packet[19:])
        if fight != self.preview.id:
            raise ValueError("Native healing event belongs to a different fight")
        for source in sources:
            if not isinstance(source, (NativeEventSource, NativeExternalEvent)):
                raise ValueError("Native healing event source required")
            source.validate()
            if (
                source.uid,
                source.generic_effect,
                source.value,
                source.caster_id,
                source.target_id,
            ) != (
                fields[1],
                invocation.reference,
                fields.get(4, 0),
                invocation.caster_id,
                invocation.target_id,
            ):
                raise ValueError(
                    "Native delivery does not belong to the applied healing effect"
                )
            if source.manager_actor_id not in self.preview.actors:
                raise ValueError("Native event recipient is absent from this preview")
        return tuple(
            self.replay(source, authority=self.authority.clone) for source in sources
        )


# Original native consumers of a stored listener invocation.
_GROUP_HISTORY_METHODS = tuple(
    (NativeEventReplay, name, getattr(NativeEventReplay, name))
    for name in ("__init__", "__call__", "__getattribute__")
)
