"""Persisted central fresh-cast retention registry, including native groups."""

from .combat_owned_container_facts import OwnedContainerFacts
from .combat_owned_container_row import OwnedContainerRow

from .combat_source_parent_index import OwnedStateSourceRow, SOURCE_MAPS

from .combat_retained_collections import OwnedMap, OwnedOrder, TrackedRow
from .combat_state_parameters import pack_state_identity

from wakfu_server.character_levels import MAX_CHARACTER_LEVEL
from wakfu_server import native_catalog as protocol_catalog
from .combat_damage_healing import DAMAGE_FAMILIES
from .combat_state_managers import state_manager, state_managers
from dataclasses import asdict
from contextlib import contextmanager
from .combat_native_container import (
    state_container_scope,
    resolve_state_container,
    capture_owned_state_container,
    owned_container_users,
)
from functools import lru_cache
from operator import is_
from types import MappingProxyType
from weakref import WeakKeyDictionary
import json
import struct
from wakfu_server.paths import DATA_ROOT
from .combat_parameters import _float32
from .combat_running_context import running_context_payload
from .combat_effects import _integer, _varint
from .combat_native_timing_context import native_definition_timing
from .combat_retained_effects import (
    RetainedEffect,
    _RetainedManagerPass,
    NativeRetainedEffectView,
    NativeRetainedRemoval,
    register_owned_removals,
)
from .combat_effect_removal import running_effect_removal, _identity_fields
from .combat_stat_effects import owned_effect_delivery
from .combat_pending_state import pending_state_registration, pending_state_uids
from .combat_area_membership import OwnedAreaRow
from .combat_execution_count import native_execution_count
from .combat_subscription_runners import (
    SUBSCRIPTION_FAMILIES,
    GROUP_SUBSCRIPTION_FAMILIES,
    DEFERRED_RUNNERS,
    deferred_payload,
)


def _set_current_families():
    from .combat_set_current_characteristic import FAMILIES

    return FAMILIES


@lru_cache(maxsize=1)
def native_retained_metadata():
    from wakfu_server.combat_published_catalogs import compilation_mode
    from wakfu_server.native_catalog_document import load_published_document

    if not compilation_mode():
        return load_published_document("native-retained-effect-metadata.json")

    return protocol_catalog.load(DATA_ROOT / "native-retained-effect-metadata.json")


def _blob(field, data):
    return _varint(field << 3 | 2) + _varint(len(data)) + data


@lru_cache(maxsize=8192, typed=True)
def _cached_retained_record(**record):
    # Every caller certifies exact bounded primitives before the LRU lookup.
    # A check inside this body alone cannot protect hits from custom hashes
    # or metaclass equality masquerading as a canonical scalar type.
    entry = RetainedEffect(**record)
    # Python creates this kwargs dict for this call. Its certified scalars
    # are immutable; the proxy prevents consumers from changing shared rows.
    return (
        MappingProxyType(record),
        (tuple(record), tuple(map(type, record.values()))),
        entry,
    )


def _retained_record(record):
    """Reuse frozen metadata by content; never cache fight ownership or views."""
    if not _cacheable_retained_record(record):
        return RetainedEffect(**record)
    return _cached_retained_record(**record)[2]


_STR_KEY_TYPES = tuple((str,) * count for count in range(18))


def _same_retained_record(record, cached):
    keys, types = cached[1]
    if len(record) != len(keys):
        return False
    # Cached rows are private detached copies of certified bounded scalars.
    # Identical key/value objects prove their exact types and content without
    # invoking equality or repeating type extraction for an unchanged row.
    previous = cached[0]
    if (
        (type(record) is dict or type(record) is TrackedRow)
        and (type(previous) is dict or type(previous) is MappingProxyType)
        and all(map(is_, record, keys))
        and all(map(is_, record.values(), previous.values()))
    ):
        return True
    if not all(map(is_, map(type, record), _STR_KEY_TYPES[len(keys)])):
        return False
    if tuple(record) == keys:
        same_types = all(map(is_, map(type, record.values()), types))
    else:
        # Mapping order is not semantic. Keep the original per-key type check
        # for the uncommon case where an equal record was rebuilt differently.
        by_key = dict(zip(keys, types))
        same_types = all(
            type(value) is by_key.get(key) for key, value in record.items()
        )
    return same_types and cached[0] == record


_RETAINED_POPULATIONS = WeakKeyDictionary()
_RETAINED_WIRE_POPULATIONS = WeakKeyDictionary()


def _cacheable_retained_record(record):
    """Recognize detached bounded scalar rows without repeated type calls."""
    if (type(record) is not dict and type(record) is not TrackedRow) or len(
        record
    ) > 17:
        return False
    for key, value in record.items():
        value_type = type(value)
        if (
            type(key) is not str
            or len(key) > 64
            or not (
                value_type is int
                or value_type is bool
                or value_type is str
                or value is None
            )
            or (value_type is str and len(value) > 128)
            or (value_type is int and value.bit_length() > 64)
        ):
            return False
    return True


def _retained_population(owner, records, order):
    """Reuse value records for one weak owner's current population.

    The weak owner never enters the values. No cache is attached to a native
    object graph, serialized, or carried into a combat transaction clone.
    Full view authority checks still run after these frozen values are built.
    """
    previous = _RETAINED_POPULATIONS.get(owner, {})
    current, entries = {}, []
    for uid in order:
        record = records[uid]
        cached = (
            previous.get(uid)
            if type(uid) is int and (type(record) is dict or type(record) is TrackedRow)
            else None
        )
        if cached is not None and _same_retained_record(record, cached):
            current[uid] = cached
            entries.append(cached[2])
            continue
        cacheable = type(uid) is int and _cacheable_retained_record(record)
        if not cacheable:
            entries.append(_retained_record(record))
            continue
        # Dict equality alone aliases True and 1; the hit guard also checks
        # every value type against this detached, previously verified copy.
        cached = _cached_retained_record(**record)
        current[uid] = cached
        entries.append(cached[2])
    _RETAINED_POPULATIONS[owner] = current
    return entries


def _retained_read_population(fight, *, runtime=None):
    """Share frozen values only; every caller still validates live ownership."""
    from .combat_state import Fight

    if (
        type(fight) is Fight
        and Fight.__getattribute__ is object.__getattribute__
        and "native_retained_records" not in Fight.__dict__
        and "native_retained_order" not in Fight.__dict__
    ):
        fields = vars(fight)
        records, order = fields.get("native_retained_records"), fields.get(
            "native_retained_order"
        )
        if (type(records) is dict or type(records) is OwnedMap) and (
            type(order) is list or type(order) is OwnedOrder
        ):
            return _retained_population(fight, records, order)
    # Do not pre-read custom attributes: condition's original comprehension
    # retrieves the record mapping separately for every UID in the order.
    if runtime is not None:
        return _retained_population(
            runtime, fight.native_retained_records, fight.native_retained_order
        )
    return [
        _retained_record(fight.native_retained_records[uid])
        for uid in fight.native_retained_order
    ]


def native_retained_condition_reader(fight, *, _fallback=None):
    """Return one lazy read snapshot for a pure condition projection/query.

    The caller discards this reader when the query returns. It must never be
    stored on Fight or reused across an effect, mutation or another query.
    """
    population = None
    from .combat_retained_query import LocalQueries

    local = LocalQueries(fight)

    def read(actor_id):
        nonlocal population
        if (
            fight.native_retained_tracking is not True
            or state_manager(fight, actor_id) is None
        ):
            raise ValueError("Unverified native retained condition population")
        # A legacy fallback owns one immutable full-query projection. Custom
        # callbacks during its construction must not re-enter old local routing.
        if population is not None:
            return population.get(actor_id, ())
        selected = local.for_manager(actor_id)
        if selected is not None:
            return tuple(
                (entry.generic_effect, entry.effect_class, entry.uid)
                for entry in selected.entries
            )
        if population is None:
            if _fallback is not None:
                _fallback.append(True)
            population = _native_retained_condition_population(fight)
        return population.get(actor_id, ())

    return read


_SOURCE_CONDITION_READER = native_retained_condition_reader


def native_retained_condition_effects(fight, actor_id):
    """Read current Qf authority without reusing a previous query snapshot."""
    return native_retained_condition_reader(fight)(actor_id)


def _native_retained_condition_population(fight):
    # This construction is a pure read: share the verified managers with the
    # complete view instead of resolving all area geometry a second time.
    managers = _RetainedManagerPass(fight)
    live = set(fight.owned_stat_effects)
    live.update(
        fight.state_wire_payloads,
        fight.native_owned_group_effects,
        getattr(fight, "native_owned_area_effects", {}),
        getattr(fight, "native_owned_spatial_effects", {}),
    )
    live.update(e.uid for a in managers.managers for e in a.state_ledger.entries)
    live.difference_update(pending_state_uids(fight))
    if (
        live != set(fight.native_retained_records)
        or live != set(fight.native_retained_order)
        or len(live) != len(fight.native_retained_order)
    ):
        raise ValueError("Incomplete native retained condition population")
    view = NativeRetainedEffectView(
        fight,
        _retained_read_population(fight),
        population_verified_complete=True,
        _manager_pass=managers,
    )
    population = {}
    for entry in view.entries:
        population.setdefault(entry.manager_id, []).append(
            (entry.generic_effect, entry.effect_class, entry.uid)
        )
    return {identity: tuple(rows) for identity, rows in population.items()}


def group_payload(
    *,
    uid,
    base_uid,
    generic_effect,
    caster_id,
    target_id,
    cell,
    container_type,
    container_id,
    timing_payload,
    context_payload=None,
    initial_value=0,
):
    if base_uid is None:
        base_uid = uid
    if (
        type(uid) is not int
        or not 0 < uid < (1 << 63)
        or type(base_uid) is not int
        or not 0 <= base_uid < (1 << 63)
    ):
        raise ValueError("Invalid retained group UID")
    if any(
        type(v) is not int or v == 0 or not -(1 << 63) <= v < (1 << 63)
        for v in ((caster_id,) if target_id is None else (caster_id, target_id))
    ):
        raise ValueError("Invalid retained group actors")
    if not isinstance(timing_payload, bytes):
        raise ValueError("Missing native group TimeDatas")
    # Qe.a(iP) only sets fields9/10 when its actual PL/bfq is non-null.
    # Lifecycle event copies can legitimately have no container. Preserve
    # that absence; neither zero IDs nor a guessed parent encode the same fact.
    if container_type is None and container_id is None:
        container_payload = b""
    elif (
        type(container_type) is not int
        or type(container_id) is not int
        or not -(1 << 31) <= container_type < (1 << 31)
        or not -(1 << 63) <= container_id < (1 << 63)
    ):
        raise ValueError("Missing paired native group container kind/identity")
    else:
        container_payload = _integer(9, container_type) + _integer(10, container_id)
    position = b"".join(_integer(k, v) for k, v in enumerate(cell, 1))
    return (
        b"".join(
            _integer(k, v)
            for k, v in (
                (1, uid),
                (2, base_uid),
                (3, generic_effect),
                (4, initial_value),
            )
        )
        + _blob(5, position)
        + _integer(6, caster_id)
        + (b"" if target_id is None else _integer(7, target_id))
        + container_payload
        + _blob(11, timing_payload)
        + running_context_payload(context_payload=context_payload)
    )


def _retained_definition_sequence(value):
    """Share scalar definition sequences without changing custom iteration."""
    if type(value) in (list, tuple) and all(type(item) is int for item in value):
        return tuple(value)
    return list(value)


def _spell_container_row(rows, key):
    """Reuse only the published protection flag or proven absence of this spell."""
    from .combat_published_catalogs import PublishedStaticMapping, static_row_scalar

    if type(rows) is PublishedStaticMapping and rows.representation == "native_json":
        # Ellipsis cannot be a JSON value. An absent row permits the casting
        # fallback, whereas a present row without a valid flag must still fail.
        protected = static_row_scalar(rows, key, "protected", default=...)
        if protected is ...:
            return None
        if type(protected) is bool:
            return {"protected": protected}
    return rows.get(key)


class NativeRetainedRuntime:
    @property
    def stat_handler(self):
        from .combat_runtime_backrefs import resolved_owner

        return resolved_owner(self._stat_handler_owner)

    @stat_handler.setter
    def stat_handler(self, value):
        self._stat_handler_owner = value

    def __init__(
        self, fight, packets, *, plan, state_catalog, action_id, timing, metadata=None
    ):
        self.fight, self.packets, self.plan, self.states = (
            fight,
            packets,
            plan,
            state_catalog,
        )
        self.action_id, self.timing = action_id, timing
        self.metadata = native_retained_metadata() if metadata is None else metadata
        self.stat_handler = None
        self._carrier_parents = []
        self._container_scopes = []
        if fight.native_retained_tracking is not True:
            raise ValueError(
                "Native retained population has an untracked execution history"
            )
        self.synchronize()
        if set(self._live()) != set(fight.native_retained_records):
            raise ValueError("Native retained population contains unregistered effects")
        self.container(None)

    def _live(self, *, _manager_pass=None, _carrier_index=None):
        live = set(self.fight.owned_stat_effects)
        live.update(
            self.fight.state_wire_payloads,
            self.fight.native_owned_group_effects,
            getattr(self.fight, "native_owned_area_effects", {}),
            getattr(self.fight, "native_owned_spatial_effects", {}),
        )
        managers = (
            state_managers(self.fight)
            if _manager_pass is None
            else _manager_pass.managers
        )
        if _carrier_index is None:
            live.update(e.uid for actor in managers for e in actor.state_ledger.entries)
        else:
            for actor in managers:
                for state in actor.state_ledger.entries:
                    live.add(state.uid)
                    _carrier_index.capture_carrier(actor, state)
        live.difference_update(pending_state_uids(self.fight))
        return live

    def synchronize(self, *, _manager_pass=None, _uid_index=None):
        from .combat_retained_registration_scope import native_membership_owner
        from .combat_retained_reconciliation import reconcile_registered_uids
        from . import combat_state_managers as manager_source

        owner = None
        if (
            _manager_pass is None
            and _uid_index is None
            and type(self) is NativeRetainedRuntime
            and state_managers is _SOURCE_STATE_MANAGERS
            and manager_source.state_managers is _SOURCE_STATE_MANAGERS
            and getattr(self._live, "__func__", None) is _SOURCE_LIVE
        ):
            owner = native_membership_owner(self.fight)
        reconciled = owner is not None and reconcile_registered_uids(
            owner, pending_state_uids(self.fight)
        )
        if not reconciled:
            live = self._live(_manager_pass=_manager_pass)
            for uid in tuple(self.fight.native_retained_records):
                if uid not in live:
                    del self.fight.native_retained_records[uid]
            if _uid_index is None:
                self.fight.native_retained_order[:] = [
                    uid for uid in self.fight.native_retained_order if uid in live
                ]
            else:
                order = []
                for uid in self.fight.native_retained_order:
                    if uid in live:
                        order.append(uid)
                        _uid_index.append(uid, self.fight.native_retained_records[uid])
                self.fight.native_retained_order[:] = order
        facts = getattr(self.fight, "native_owned_state_containers", {})
        from .combat_retained_collections import bound_collections

        source_owner = bound_collections(vars(self.fight))
        facts_pruned = (
            source_owner is not None
            and source_owner.source_parents.prune_facts(
                facts, {name: getattr(self.fight, name, None) for name in SOURCE_MAPS}
            )
        )
        if not facts_pruned:
            users = set()
            unhashable_users = []
            indexed_users = None
            if facts:
                from .combat_retained_collections import bound_collections

                owner = bound_collections(vars(self.fight))
                if owner is not None:
                    indexed_users = owner.source_parents.parents(
                        {name: getattr(self.fight, name, None) for name in SOURCE_MAPS}
                    )
            if indexed_users is not None:
                users = indexed_users
            elif facts:
                # These are fresh operation-local facts, not a retained cache.
                # Scan owned children once instead of once per carrier snapshot.
                for collection in (
                    self.fight.owned_stat_effects,
                    self.fight.native_owned_group_effects,
                    getattr(self.fight, "native_owned_area_effects", {}),
                    getattr(self.fight, "native_owned_spatial_effects", {}),
                ):
                    for row in collection.values():
                        state_uid = row.get("state_uid")
                        try:
                            users.add(state_uid)
                        except TypeError:
                            # Preserve legacy equality semantics for malformed
                            # unhashable values; authority validation is separate.
                            unhashable_users.append(state_uid)
            for uid in tuple(facts):
                if uid not in users and not any(
                    value == uid for value in unhashable_users
                ):
                    del facts[uid]
        from .combat_state_managers import prune_retired_state_managers

        prune_retired_state_managers(self.fight)

    def container(self, invocation):
        if invocation is not None and invocation.state_uid is not None:
            state = resolve_state_container(self.fight, invocation.state_uid)
            return (
                dict(
                    container_present=True,
                    container_type=1,
                    container_id=pack_state_identity(state.reference, state.level),
                    container_kind="state",
                    container_is_spell=False,
                    spell_protected=None,
                ),
                pack_state_identity(state.reference, state.level),
            )
        direct = None if invocation is None else invocation.native_retained_container
        if direct is None:
            direct = self.plan.get("native_retained_container")
        if direct is not None:
            if type(direct.get("present")) is not bool:
                raise ValueError("Native direct container presence required")
            if not direct["present"]:
                return (
                    dict(
                        container_present=False,
                        container_type=None,
                        container_is_spell=None,
                        spell_protected=None,
                    ),
                    None,
                )
            kind, identity = direct.get("type"), direct.get("id")
            if (
                type(kind) is not int
                or type(identity) is not int
                or not -(1 << 63) <= identity < (1 << 63)
                or type(direct.get("is_spell")) is not bool
            ):
                raise ValueError("Native direct container identity/kind required")
            if direct["is_spell"] and type(direct.get("protected")) is not bool:
                raise ValueError("Native direct spell protection required")
            return (
                dict(
                    container_present=True,
                    container_type=kind,
                    container_id=identity,
                    container_kind=direct.get("native_kind"),
                    container_is_spell=direct["is_spell"],
                    spell_protected=direct.get("protected"),
                ),
                identity,
            )
        spell = self.plan.get("spell_id")
        level = self.plan.get("evaluation_level")
        row = _spell_container_row(self.metadata.get("spells", {}), str(spell))
        if row is None:
            # Same installed fyF.elO used by the class inventory; granted aliases
            # are native spells too, with the same fyG/QF container semantics.
            from .combat_native_spell_casting import catalog as casting_catalog

            row = _spell_container_row(casting_catalog(), str(spell))
        if row is None or type(level) is not int or not 0 <= level <= 32767:
            raise ValueError("Missing native spell container metadata")
        protected = row["protected"]
        if type(protected) is not bool:
            raise ValueError("Missing native fyF.elO")
        identity = (spell << 16) + (level & 255)
        return (
            dict(
                container_present=True,
                container_type=25 if protected else 11,
                container_id=identity,
                container_is_spell=True,
                spell_protected=protected,
            ),
            identity,
        )

    @contextmanager
    def applied_state_scope(self, entry):
        """Bind the fyW just constructed by StateHandler for its full iterator.

        Includes non-retained instant carriers; this trusted entry comes from
        Fight.apply_state, never an event's unresolved external UID.
        """
        from .combat_state_ledger import RunningState

        if not isinstance(entry, RunningState):
            raise ValueError("Missing authoritative applied state container")
        parents = getattr(self, "_carrier_parents", ())
        parent = parents[-1] if parents else None
        if entry.retained and parent is None:
            raise ValueError("Missing native applying carrier parent authority")
        if entry.retained:
            self.synchronize()  # Replacement removed old Qf carriers before iteration.
        if parent is not None:
            from .combat_retained_source_provenance import capture_state_source

            container, _ = self.container(parent)
            # Capture exact applying UID before nested children register. This
            # is provenance only; native Qf insertion still occurs afterward.
            capture_state_source(self.fight, entry, parent, container)
        self._container_scopes.append({entry.uid: entry})
        try:
            with pending_state_registration(self.fight, entry):
                with state_container_scope(self.fight, self._container_scopes[-1]):
                    yield
            # Qe.d registers after eZk.c finishes its child iterator. Nested
            # outer carriers remain pending, and are not inserted here.
            if entry.retained:
                self.synchronize()
            if (
                entry.retained
                and entry.uid in self.fight.state_wire_payloads
                and entry.uid not in self.fight.native_retained_records
            ):
                self._record_carrier(entry.uid, parent)
        finally:
            self._container_scopes.pop()

    @contextmanager
    def container_scope(self, invocation):
        """Qe receives the actual fyW object, even if a child replaces its state.

        Resolve only a live or already executing container. The snapshot expires
        with the synchronous call; a stale UID in a later event still rejects.
        """
        scope = {}
        if invocation is not None and invocation.state_uid is not None:
            uid = invocation.state_uid
            state = resolve_state_container(self.fight, uid)
            scope[uid] = state
        self._container_scopes.append(scope)
        try:
            from .combat_running_container import running_container_scope

            with state_container_scope(self.fight, self._container_scopes[-1]):
                container, identity = self.container(invocation)
                with running_container_scope(container, identity):
                    yield
        finally:
            self._container_scopes.pop()

    def definition(self, effect, invocation):
        row = self.metadata["effects"].get(str(invocation.reference))
        if row is None:
            raise ValueError("Missing native retained definition metadata")
        for name in ("effect_class", "variant", "minimum_level", "maximum_level"):
            if row[name] != effect.get(name):
                raise ValueError(
                    "Native retained definition identity differs from execution catalog"
                )
        if list(map(_float32, row["parameters"])) != list(
            map(_float32, effect["parameters"])
        ):
            raise ValueError(
                "Native retained definition parameters differ from execution catalog"
            )
        if row["definition_type"] != effect.get("native_execution_mode"):
            raise ValueError("Native retained definition mode differs from catalog")
        return row

    def record(self, entry):
        uid = entry.uid
        if entry.owner_uid is not None:
            capture_owned_state_container(self.fight, entry.owner_uid)
        if uid in self.fight.native_retained_records:
            raise ValueError("Native effect already registered")
        from .combat_retained_collections import OwnedMap

        records = self.fight.native_retained_records
        if type(records) is OwnedMap and records is records.owner.records:
            records.install_owned(uid, asdict(entry))
        else:
            records[uid] = asdict(entry)
        self.fight.native_retained_order.append(uid)

    def _record_stat(self, uid, effect, invocation):
        row = self.fight.owned_stat_effects[uid]
        definition = self.definition(effect, invocation)
        container, _ = self.container(invocation)
        self.record(
            RetainedEffect(
                uid,
                row["target_id"],
                row["effect_class"],
                invocation.reference,
                owner_uid=row.get("state_uid"),
                manager_id=(
                    row["caster_id"]
                    if definition["owner_on_caster"]
                    else row["target_id"]
                ),
                definition_type=definition["definition_type"],
                definition_dispellable=definition["definition_dispellable"],
                **container,
            )
        )

    def register_applied_summon(
        self, effect, invocation, *, uid, actor_id, payload, context
    ):
        """eZl.c calls eZR.d after creating PV; effect removal never undoes PV."""
        from .combat_stat_handler import StatExecutionContext

        messages = {}
        fields = _identity_fields(payload, messages=messages)
        from .combat_retained_summon import retained_summon_actor

        native_actor_id = retained_summon_actor(payload)
        registration = getattr(self.fight, "native_summon_registrations", {}).get(
            actor_id
        )
        definition = self.definition(effect, invocation)
        if (
            effect["effect_class"] != 307
            or invocation.target_id is not None
            or not isinstance(context, StatExecutionContext)
            or context.retained is not True
            or context.source_guards_verified is not True
            or native_definition_timing(effect, invocation.level)["retained"]
            is not True
            or definition["subscription"] is not False
            or registration is None
            or registration.get("actor_id") != actor_id
            or registration.get("caster_id") != invocation.caster_id
            or native_actor_id != actor_id
            or fields.get(1) != uid
            or fields.get(3) != invocation.reference
            or fields.get(6) != invocation.caster_id & ((1 << 64) - 1)
            or 7 in fields
            or uid in self._live()
        ):
            raise ValueError("Missing exact native retained summon creation authority")
        container, _ = self.container(invocation)
        self.fight.native_owned_group_effects[uid] = OwnedStateSourceRow(
            uid=uid,
            target_id=None,
            effect_class=307,
            state_uid=invocation.state_uid,
            payload=payload.hex(),
            timer=None if context.timer is None else dict(vars(context.timer)),
            invocation=dict(
                vars(invocation),
                native_value_scope=None,
                native_cast_boundary_context=None,
            ),
            execution_count=-1,
            native_subscription_masks=[
                None if mask is None else list(mask) for mask in effect["target_masks"]
            ],
            native_effect_flags=list(effect["native_effect_flags"]),
            native_summon_actor_id=actor_id,
            native_creation_source="eZl.c/eZR.d",
        )
        self.record(
            RetainedEffect(
                uid,
                None,
                307,
                invocation.reference,
                owner_uid=invocation.state_uid,
                manager_id=invocation.caster_id,
                definition_type=definition["definition_type"],
                definition_dispellable=definition["definition_dispellable"],
                **container,
            )
        )

    def register_applied_stat(self, effect, invocation, uid):
        """Qe.a/PT inserts this exact applied effect before L3/L4 replay."""
        row = self.fight.owned_stat_effects.get(uid)
        if (
            row is None
            or row.get("uid") != uid
            or row.get("effect_class") != effect["effect_class"]
            or row.get("target_id") != invocation.target_id
        ):
            raise ValueError(
                "Missing exact owned stat application for native registration"
            )
        if uid in self.fight.native_retained_records:
            raise ValueError("Applied native stat effect already registered")
        self._record_stat(uid, effect, invocation)

    def register_applied_target_aura(self, effect, invocation, uid):
        """Register the actual eYJ Qf owner before Qs creation callbacks."""
        row = getattr(self.fight, "native_owned_area_effects", {}).get(uid)
        definition = self.definition(effect, invocation)
        if (
            effect.get("effect_class") != 338
            or row is None
            or row.get("uid") != uid
            or row.get("effect_class") != 338
            or row.get("target_id") != invocation.target_id
            or type(definition.get("owner_on_caster")) is not bool
            or invocation.target_id is None
        ):
            raise ValueError("Missing exact owned native eYJ application")
        if uid in self.fight.native_retained_records:
            raise ValueError("Applied native target aura already registered")
        container, _ = self.container(invocation)
        row["native_manager_id"] = (
            invocation.caster_id
            if definition["owner_on_caster"]
            else invocation.target_id
        )
        row["native_manager_source"] = "eYJ.PK.owner_on_caster"
        self.record(
            RetainedEffect(
                uid,
                row["target_id"],
                338,
                invocation.reference,
                owner_uid=row.get("state_uid"),
                manager_id=row["native_manager_id"],
                definition_type=definition["definition_type"],
                definition_dispellable=definition["definition_dispellable"],
                **container,
            )
        )

    def _record_carrier(self, uid, invocation):
        state = next(
            e
            for a in state_managers(self.fight)
            for e in a.state_ledger.entries
            if e.uid == uid
        )
        flags = self.metadata["states"].get(str(state.reference))
        if flags is None:
            raise ValueError("Missing native fyW removal metadata")
        parent = self._carrier_parents[-1] if self._carrier_parents else invocation
        container, _ = self.container(parent)
        from .combat_retained_source_provenance import capture_state_source

        provenance = getattr(self.fight, "native_state_source_provenance", None)
        if provenance is None:
            provenance = {}
        if str(uid) in provenance.get("entries", {}) or any(
            uid in scope for scope in self._container_scopes
        ):
            capture_state_source(self.fight, state, parent, container)
        # Legacy untracked registrations have no authentic applying-state UID.
        # Preserve their native registration; never invent a source edge from
        # whichever unrelated invocation happens to flush the old carrier.
        self.record(
            RetainedEffect(
                uid,
                state.target_id,
                310,
                -1,
                manager_id=state.target_id,
                definition_type=0,
                state_unremovable=(
                    flags["unremovable"] if state.protected is None else state.protected
                ),
                state_dispellable=flags["dispellable"],
                **container,
            )
        )

    def open_state(self, invocation):
        self._carrier_parents.append(invocation)

    def close_state(self, invocation):
        if not self._carrier_parents or self._carrier_parents[-1] != invocation:
            raise ValueError("Native state registration scope mismatch")
        try:
            self.synchronize()
            for uid in self.fight.state_wire_payloads:
                if (
                    uid not in self.fight.native_retained_records
                    and uid not in pending_state_uids(self.fight)
                ):
                    self._record_carrier(uid, invocation)
        finally:
            self._carrier_parents.pop()

    def apply_state_reference(
        self,
        handler,
        invocation,
        reference,
        level,
        *,
        carrier_context,
        protected=None,
        applying_effect=None,
    ):
        if handler.fight is not self.fight:
            raise ValueError("Direct native state handler belongs to another preview")
        # Direct constructor applications bypass wrap(). Establish their own
        # PL scope so a nested summon constructor cannot inherit the spawning
        # spell's container while registering an explicitly null PL.
        with self.container_scope(invocation):
            self.open_state(invocation)
            try:
                result = handler.apply_reference(
                    applying_effect,
                    invocation,
                    reference,
                    level,
                    carrier_context=carrier_context,
                    protected=protected,
                )
            except BaseException:
                self._carrier_parents.pop()
                raise
            self.close_state(invocation)
            return result

    def probability_bypassed(self, invocation):
        if invocation.native_context_hex is None:
            return False
        fields = _identity_fields(
            bytes.fromhex(invocation.native_context_hex),
            integer_fields=(1, 2, 4, 5, 6, 7, 8, 9),
        )
        if any(fields.get(key) not in (0, 1) for key in (1, 2, 5, 7, 8)):
            raise ValueError("Invalid native eVt probability context")
        return fields[1] == 1

    def wrap(self, handler, *, state=False):
        def execute_scoped(
            effect, values, invocation, journal=None, indexed_owner=None
        ):
            self.synchronize()
            before = self._live() if journal is None else journal

            def candidates(name):
                from .combat_retained_collections import bound_collections

                if (
                    indexed_owner is not None
                    and indexed_owner.valid
                    and bound_collections(vars(self.fight)) is indexed_owner
                ):
                    from .combat_retained_registration_scope import (
                        registration_candidates,
                    )

                    return registration_candidates(indexed_owner, name)
                return getattr(self.fight, name, {})

            post_registration = getattr(handler, "on_post_retention_registration", None)
            previous_area_uids = (
                frozenset(getattr(self.fight, "native_effect_areas", {}))
                if callable(post_registration)
                else frozenset()
            )
            first_packet = len(self.packets)
            definition = self.definition(effect, invocation)
            if not state:
                native = native_definition_timing(effect, invocation.level)
                if native["retained"] and not (
                    effect["effect_class"]
                    in (
                        20,
                        21,  # eWO_HP owns its applied PA delta and native removal.
                        250,  # eWM owns its applied HP maximum and native removal.
                        272,  # eYP retains the actual MP delta through eWQ/PA.oo.
                        28,
                        31,
                        41,
                        47,
                        48,
                        55,
                        56,
                        57,
                        191,
                        991,  # eWN owns the retained maximum and native removal.
                        192,
                        196,
                        808,
                        300,  # eXD owns retained push/pull payloads; removal does not reverse movement.
                        301,
                        303,
                        308,
                        307,
                        321,
                        325,
                        207,
                        332,
                        314,
                        315,
                        316,
                        338,
                        339,
                        402,
                        421,
                        426,
                        430,
                        446,
                        320,
                        309,
                        447,
                        449,  # eWw owns distinct world-property counters and native removal.
                        451,
                        649,
                        667,
                        666,
                        668,
                        802,
                        877,
                        1003,
                        923,  # eXm always cancels itself; synthetic eWf30 is non-retained.
                        982,
                        983,  # eYP retains the actual AP delta through eWQ/PA.oo.
                        1031,  # eXY force-removes PL12 using central owned callbacks.
                        1033,  # eXY force-removes PL36 using central owned callbacks.
                        327,
                        328,
                        342,
                        986,
                        1001,
                        1000,
                        401,
                        933,
                        934,
                        937,
                        1008,
                        1013,
                        1038,
                        1070,
                        1030,
                        1065,
                        1066,
                        1099,
                        1093,  # eZJ retains its own row; faq mutation is execution-local.
                        1201,
                        1202,
                        2000,  # eXx/eXy own additive profession-manager entries.
                        2001,
                        2002,
                        2003,
                        2004,
                        2005,
                        2006,
                        2007,
                        2008,
                    )
                    or (
                        effect["effect_class"] == 1
                        and invocation.native_running_uid is not None
                        and invocation.base_uid is not None
                        and isinstance(invocation.native_trigger_context, dict)
                        and any(
                            effect.get("target_masks", ())[i] for i in (0, 1, 3, 4, 5)
                        )
                    )
                    or effect["effect_class"] in _set_current_families()
                    or (
                        getattr(handler, "retention", None) is self
                        and effect["effect_class"] in DAMAGE_FAMILIES + (25,)
                    )
                    or str(effect["effect_class"]) in self.stat_handler.registry
                ):
                    raise ValueError(
                        "Retained native effect family lacks central ownership machinery "
                        f"(effect={invocation.reference}, family={effect['effect_class']}, "
                        f"uid={invocation.native_running_uid})"
                    )
            if state:
                self._carrier_parents.append(invocation)
            try:
                result = handler(effect, values, invocation)
            finally:
                if state:
                    self._carrier_parents.pop()
            # Register only finished carriers; native Qe.d inserts a carrier
            # after its eZk child iterator, not during that iterator.
            self.synchronize()
            for uid in candidates("state_wire_payloads"):
                if (
                    uid not in self.fight.native_retained_records
                    and uid not in pending_state_uids(self.fight)
                ):
                    self._record_carrier(uid, invocation)
            for uid in candidates("owned_stat_effects"):
                if uid not in self.fight.native_retained_records:
                    if uid not in before:
                        self._record_stat(uid, effect, invocation)
                    else:
                        raise ValueError(
                            "Previously unregistered retained native stat effect"
                        )
            for uid in candidates("native_owned_area_effects"):
                row = self.fight.native_owned_area_effects[uid]
                if uid not in self.fight.native_retained_records:
                    if uid in before:
                        raise ValueError("Previously unregistered retained area effect")
                    container, _ = self.container(invocation)
                    self.record(
                        RetainedEffect(
                            uid,
                            row["target_id"],
                            row["effect_class"],
                            invocation.reference,
                            owner_uid=row.get("state_uid"),
                            manager_id=row["caster_id"],
                            definition_type=definition["definition_type"],
                            definition_dispellable=definition["definition_dispellable"],
                            **container,
                        )
                    )
            self.normalize_owned_delivery(effect, invocation, first_packet)
            if callable(post_registration):
                # This reconstructed publisher must see the complete Qf
                # population, including the parent315 just registered above.
                areas = getattr(self.fight, "native_effect_areas", {})
                created = tuple(
                    row
                    for uid, row in areas.items()
                    if uid not in previous_area_uids
                    and row.get("effect_reference") == invocation.reference
                )
                for row in created:
                    if (
                        getattr(self.fight, "native_effect_areas", {}).get(row["uid"])
                        is row
                    ):
                        post_registration(row)
            return result

        def execute(effect, values, invocation):
            with self.container_scope(invocation):
                from .combat_retained_registration_scope import (
                    live_registration_scope,
                    registration_owner,
                )
                from . import combat_state_managers as manager_source

                owner = None
                if (
                    type(self) is NativeRetainedRuntime
                    and state_managers is _SOURCE_STATE_MANAGERS
                    and manager_source.state_managers is _SOURCE_STATE_MANAGERS
                    and getattr(self._live, "__func__", None) is _SOURCE_LIVE
                    and getattr(self.synchronize, "__func__", None)
                    is _SOURCE_SYNCHRONIZE
                ):
                    owner = registration_owner(self.fight, handler)
                if owner is None:
                    return execute_scoped(effect, values, invocation)
                with live_registration_scope(
                    owner, pending_state_uids(self.fight)
                ) as journal:
                    return execute_scoped(effect, values, invocation, journal, owner)

        execute.native_runner_value_verified = getattr(
            handler, "native_runner_value_verified", False
        )
        # Generic equipment route verification must distinguish the exact
        # runner being wrapped from this transaction-scoped adapter callable.
        # The dispatcher and its RuntimeOperationBinding still point at this
        # wrapper; this identity is only used to validate the declared runner
        # class before any owned source is applied.
        execute.native_wrapped_handler = handler
        execute.native_retention_owner = self
        eligibility = getattr(handler, "native_eligibility", None)
        if callable(eligibility):
            execute.native_eligibility = eligibility
        prepare = getattr(handler, "prepare", None)
        if callable(prepare):
            # Runtime preparation can address the registered wrapper after
            # handler installation. Preserve the original runner owner.
            execute.prepare = prepare
        prepare_delayed = getattr(handler, "prepare_delayed", None)
        if callable(prepare_delayed):
            execute.prepare_delayed = prepare_delayed
        prepare_activation = getattr(handler, "prepare_activation", None)
        if callable(prepare_activation):
            execute.prepare_activation = prepare_activation
        cancel = getattr(handler, "cancel_prepared", None)
        if callable(cancel):
            # Dispatcher rejection happens before execute() is called. Keep
            # cleanup attached to the registered wrapper, not only its owner.
            execute.cancel_prepared = cancel
        collection_scope = getattr(handler, "native_collection_scope", None)
        if callable(collection_scope):
            execute.native_collection_scope = collection_scope
        return execute

    def is_subscription(self, effect, invocation):
        if effect["effect_class"] not in SUBSCRIPTION_FAMILIES:
            return False
        row = self.definition(effect, invocation)
        expected = any(effect["target_masks"][index] for index in (0, 1, 3, 4, 5))
        if row["subscription"] is not expected:
            raise ValueError("Native subscription metadata differs from catalog masks")
        return expected

    def container_level(self, invocation):
        """The actual PL/eVo level; never infer it from child evaluation level."""
        if invocation.state_uid is not None:
            return True, resolve_state_container(self.fight, invocation.state_uid).level
        direct = None if invocation is None else invocation.native_retained_container
        if direct is None:
            direct = self.plan.get("native_retained_container")
        if direct is not None:
            present = direct.get("present")
            if type(present) is not bool:
                raise ValueError("Explicit native container presence required")
            return present, direct.get("level") if present else None
        # This is the explicit fyF instance level constructed by the spell plan.
        self.container(invocation)  # Validate identity and native spell metadata.
        return True, self.plan.get("evaluation_level")

    def replay_container(self, row, entry, invocation):
        """Validate and return the PL snapshot required by an event clone.

        A checkpoint predating the snapshot is reconstructed only from its
        serialized native PL, original parent-root invocation and matching
        native spell tree. Otherwise replay fails closed; it never borrows a
        level from its generic dispatcher or guesses from a child/container ID.
        """
        if invocation.state_uid is not None:
            if row.get("native_retained_container") is not None:
                raise ValueError("State-owned listener has an unexpected PL snapshot")
            return None
        context = row.get("native_retained_container")
        if context is None:
            if entry.container_present is False:
                return {"present": False}
            if entry.container_present is True:
                context = self._legacy_spell_container(row, entry, invocation)
            if context is not None:
                return self._validate_replay_container(
                    context, entry, allow_missing_id=True
                )
            raise ValueError("Missing retained PL snapshot for event replay")
        return self._validate_replay_container(context, entry)

    @staticmethod
    def _validate_replay_container(context, entry, *, allow_missing_id=False):
        if not isinstance(context, dict) or type(context.get("present")) is not bool:
            raise ValueError("Malformed retained PL snapshot")
        if context["present"] is not entry.container_present:
            raise ValueError("Retained PL snapshot differs from registered container")
        if not context["present"]:
            return {"present": False}
        if (
            type(context.get("type")) is not int
            or not -(1 << 31) <= context["type"] < (1 << 31)
            or type(context.get("id")) is not int
            or not -(1 << 63) <= context["id"] < (1 << 63)
            or type(context.get("is_spell")) is not bool
            or type(entry.container_is_spell) is not bool
            or (entry.container_is_spell and type(context.get("protected")) is not bool)
        ):
            raise ValueError("Malformed retained PL identity types")
        for key, value in (
            ("type", entry.container_type),
            ("id", entry.container_id),
            ("is_spell", entry.container_is_spell),
            ("protected", entry.spell_protected),
        ):
            if key == "id" and value is None and allow_missing_id:
                continue
            if context.get(key) != value:
                raise ValueError("Retained PL snapshot identity mismatch")
        if entry.container_kind is not None and context.get("native_kind") not in (
            None,
            entry.container_kind,
        ):
            raise ValueError("Retained PL snapshot kind mismatch")
        if entry.container_is_spell:
            spell, level = context.get("spell_id"), context.get("level")
            identity = context.get("id")
            if (
                type(spell) is not int
                or spell <= 0
                or type(level) is not int
                or not 0 <= level <= 32767
                or type(identity) is not int
                or identity != (spell << 16) | (level & 0xFF)
                or entry.container_id not in (None, identity)
            ):
                raise ValueError("Invalid retained spell PL level authority")
        elif "level" in context and (
            type(context["level"]) is not int or not -32768 <= context["level"] <= 32767
        ):
            raise ValueError("Invalid retained direct PL level")
        return dict(context)

    def _legacy_spell_container(self, row, entry, invocation):
        """Migrate a trusted older group checkpoint from its native PL bytes.

        The spell identity comes from Qe's serialized container fields. The
        level comes from the stored *parent root invocation*, and is accepted
        only when its exact identity formula and native spell-effect tree agree.
        A child level or the container ID's low byte is never used as a source.
        """
        if entry.container_is_spell is not True or entry.container_type not in (11, 25):
            return None
        try:
            payload = bytes.fromhex(row["payload"])
            fields = _identity_fields(payload, integer_fields=(9, 10))
        except (KeyError, TypeError, ValueError):
            return None
        if 9 not in fields or 10 not in fields:
            return None
        container_type, identity = fields[9], fields[10]
        if (
            container_type != entry.container_type
            or entry.container_id not in (None, identity)
            or type(identity) is not int
            or identity <= 0
        ):
            return None
        spell = identity >> 16
        level = invocation.level
        if (
            type(spell) is not int
            or spell <= 0
            or type(level) is not int
            or not 1 <= level <= MAX_CHARACTER_LEVEL
            or identity != (spell << 16) | (level & 0xFF)
        ):
            return None
        owner = self.fight.actors.get(invocation.caster_id)
        if owner is None or owner.effective_level < level:
            return None
        from wakfu_server.spell_audit import catalog as spell_catalog
        from .combat_native_spell_casting import catalog as casting_catalog

        tree = spell_catalog()
        spell_tree = tree["spells"].get(str(spell))
        casting = casting_catalog().get(str(spell))
        if spell_tree is None or casting is None or level > len(spell_tree["levels"]):
            return None
        protected = casting.get("protected")
        if type(protected) is not bool or entry.container_type != (
            25 if protected else 11
        ):
            return None
        roots = spell_tree["levels"][level - 1][2]
        pending = list(roots)
        visited = set()
        while pending:
            reference = pending.pop()
            if reference == invocation.reference:
                return {
                    "present": True,
                    "type": container_type,
                    "id": identity,
                    "is_spell": True,
                    "protected": protected,
                    "spell_id": spell,
                    "level": level,
                }
            if reference in visited:
                continue
            visited.add(reference)
            effect = tree["effects"].get(str(reference))
            if effect is not None:
                pending.extend(effect.get("children", ()))
        return None

    def transmit_child_override(self, effect, invocation, override):
        from .combat_group_level_transmission import transmitted_child_override

        flags = effect["native_effect_flags"]
        if 16 not in flags or override != -1:
            return override
        parent = None
        if invocation.native_context_hex is not None:
            fields = _identity_fields(
                bytes.fromhex(invocation.native_context_hex), integer_fields=(4,)
            )
            if 4 not in fields:
                raise ValueError("Missing native parent eVt level override")
            raw = fields[4]
            parent = raw & 0xFFFFFFFF
            if parent >= (1 << 31):
                parent -= 1 << 32
        # fRR returns immediately for a non-sentinel parent override.
        present, level = (
            (None, None)
            if parent not in (None, -1)
            else self.container_level(invocation)
        )
        return transmitted_child_override(
            flags=flags,
            child_override=override,
            parent_override=parent,
            container_present=present,
            container_level=level,
        )

    def child_level_context(
        self,
        effect,
        values,
        invocation,
        *,
        default_level,
        event_activation=False,
        native_override=None,
    ):
        """One native SP for both child evaluation and serialized eVt.

        Shared by eYg and eZM; family-specific overrides are calculated first.
        """
        context = self.child_context(
            effect,
            values,
            invocation,
            event_activation=event_activation,
            native_override=native_override,
        )
        raw = _identity_fields(context, integer_fields=(4,))[4]
        override = raw & 0xFFFFFFFF
        if override >= (1 << 31):
            override -= 1 << 32
        # A new PS resets SP unless the group explicitly writes/transmits it.
        # Parent evaluation/default_level may itself be a previous SP override.
        # With the sentinel the child reads its actual PL instead of inheriting
        # that previous runner's evaluation level.
        from .combat_group_level_transmission import child_evaluation_level

        present, level = (
            self.container_level(invocation) if override == -1 else (None, None)
        )
        return (
            child_evaluation_level(
                override=override, container_present=present, container_level=level
            ),
            context,
        )

    def child_context(
        self,
        effect,
        values,
        invocation,
        *,
        event_activation=False,
        native_override=None,
    ):
        from .combat_state_level_group import runtime_child_level
        from .combat_level_group import level_group_override

        override = -1
        if effect["effect_class"] in (1076, 1080):
            if type(native_override) is not int:
                raise ValueError("Native eYx child context requires calculated value")
            override = native_override
        elif effect["effect_class"] == 1101:
            from .combat_polynomial_level_group import (
                runtime_child_level as polynomial_level,
            )

            override = polynomial_level(
                effect, values, invocation, return_native_override=True
            )
        elif effect["effect_class"] == 1100:
            from .combat_instance_level_group import (
                runtime_child_level as instance_level,
            )

            override = instance_level(
                effect, values, invocation, self.fight, return_native_override=True
            )
        elif effect["effect_class"] == 844:
            override = runtime_child_level(
                effect,
                values,
                invocation,
                self.fight,
                return_native_override=True,
            )
        elif effect["effect_class"] == 999:
            parameters = values["parameters"]
            caster, target = invocation.caster_id, invocation.target_id
            rebind = ((parameters[5] + 128) % 256) - 128
            if rebind == 1 and target is not None:
                caster = target
            elif rebind == 2 and target is not None:
                caster, target = target, caster
            identity = caster if parameters[6] == 1 else target
            from .combat_group_pv import resolve_group_level_pv

            actor = resolve_group_level_pv(self.fight, identity)
            if actor is not None and not getattr(actor, "native_is_area", False):
                override = level_group_override(
                    effect,
                    invocation.level,
                    actor.effective_level,
                    return_native_override=True,
                )
            # eYm.d returns the parent-produced context unchanged for null
            # or non-eGj PV. Preserve SP=-1 and the common flag16 transmission.

        elif effect["effect_class"] == 1047:
            from .combat_hp_level_group import runtime_group_level

            from .combat_group_pv import scoped_group_actors, group_pa

            override = runtime_group_level(
                effect,
                values,
                invocation,
                scoped_group_actors(self.fight),
                return_native_override=True,
                resolve_pa=lambda identity, stat: group_pa(self.fight, identity, stat),
            )
        elif effect["effect_class"] == 913:
            from .combat_characteristic_level_group import runtime_group_level

            from .combat_group_pv import scoped_group_actors, group_pa

            override = runtime_group_level(
                effect,
                values,
                invocation,
                scoped_group_actors(self.fight),
                return_native_override=True,
                resolve_pa=lambda identity, stat: group_pa(self.fight, identity, stat),
            )
        elif effect["effect_class"] in (910, 912):
            from .combat_cost_level_group import runtime_group_level

            override = runtime_group_level(
                effect,
                values,
                invocation,
                self.fight.actors,
                return_native_override=True,
                cost_resolver=getattr(self, "cost_resolver", None),
            )
        elif effect["effect_class"] == 1020:
            from .combat_trigger_level_group import runtime_group_level

            override = runtime_group_level(
                effect,
                values,
                invocation,
                self.fight.actors,
                return_native_override=True,
            )
        if effect["effect_class"] not in (1076, 1080):
            override = self.transmit_child_override(effect, invocation, override)
        # eYg.d(nonrelative) native eVt: flags false, SP default-1,
        # mb(false), count0, origin kindiu0. fLP is not serialized here.
        context = b"".join(
            _integer(k, v)
            for k, v in (
                (
                    1,
                    int(
                        event_activation
                        and effect["effect_class"] not in (345, 349, 1076, 1080)
                    ),
                ),
                (2, 0),
                (4, override),
                (5, int(effect["effect_class"] in (1076, 1080))),
                (6, 0),
                (7, 0),
                (8, 0),
                (9, 0),
            )
        )
        if effect["effect_class"] == 1103:
            from .combat_trigger_value_group import trigger_value_context

            context = trigger_value_context(effect, invocation, context)
        return context

    def begin_damage(self, effect, values, invocation, *, initial_value):
        from .combat_damage_healing import DAMAGE_FAMILIES

        if (
            effect.get("effect_class") not in DAMAGE_FAMILIES
            or type(invocation.native_running_uid) is not int
            or invocation.native_running_uid <= 0
            or type(initial_value) is not int
            or initial_value < 0
        ):
            raise ValueError("Missing actual applied native damage runner")
        return self.begin_group(
            effect,
            values,
            invocation,
            initial_value=initial_value,
            _damage_uid=invocation.native_running_uid,
        )

    def begin_healing(self, effect, values, invocation, *, initial_value):
        if (
            effect.get("effect_class") != 25
            or type(invocation.native_running_uid) is not int
            or invocation.native_running_uid <= 0
            or type(initial_value) is not int
            or initial_value < 0
        ):
            raise ValueError("Missing actual applied native healing runner")
        return self.begin_group(
            effect,
            values,
            invocation,
            initial_value=initial_value,
            _healing_uid=invocation.native_running_uid,
        )

    def begin_group(
        self,
        effect,
        values,
        invocation,
        *,
        initial_value=0,
        _damage_uid=None,
        _healing_uid=None,
    ):
        definition = self.definition(effect, invocation)
        for uid in self.fight.state_wire_payloads:
            if (
                uid not in self.fight.native_retained_records
                and uid not in pending_state_uids(self.fight)
            ):
                self._record_carrier(uid, invocation)
        native = native_definition_timing(effect, invocation.level)
        # This entry is a fresh cast/application. Event copies use Qe.bbL and
        # must provide a separate suppression context before reuse.
        from .combat_native_events import validate_group_registration_flags

        from .combat_summon_initialization import detached_actor

        constructor = detached_actor(self.fight, invocation.caster_id)
        from .combat_scene_controlled_states import placement_stat_context

        controlled_placement = placement_stat_context(self.fight, invocation)
        if _damage_uid is None and _healing_uid is None:
            validate_group_registration_flags(
                effect["native_effect_flags"],
                effect=effect,
                reference=invocation.reference,
                active=self.fight.phase == "active",
                constructor=(
                    constructor is not None
                    and invocation.target_id
                    in (
                        None,
                        constructor.id,
                    )
                )
                or controlled_placement,
            )
        if not native["retained"]:
            return None
        if (
            invocation.target_id is None
            and effect["effect_class"] not in GROUP_SUBSCRIPTION_FAMILIES
        ):
            raise ValueError("Unaudited target-less retained native runner")
        manager_id = (
            invocation.caster_id
            if invocation.target_id is None or definition["owner_on_caster"]
            else invocation.target_id
        )
        if state_manager(self.fight, manager_id) is None:
            from .combat_state_managers import registered_area_pv

            manager = registered_area_pv(self.fight, manager_id)
            if (
                manager is None
                or manager.native_running_effect_manager is not False
                or definition.get("subscription") is not True
            ):
                raise ValueError("Missing actual retained group manager")
            # Qe.d(Collection), 284..289/486..642/759..795: a subscribed
            # clone skips n(); null bax() enters release rather than Qf.p/PR.
            return {
                "native_null_qf": True,
                "uid": self.fight.allocate_effect_uid(),
            }
        container, identity = self.container(invocation)
        replay_container = None
        if invocation.state_uid is None:
            # Event replay uses a fight-scoped dispatcher, whose plan has no
            # relation to the spell that registered this listener. Preserve
            # the exact PL authority at registration so the replayed clone can
            # construct children with the same parent container level.
            direct = invocation.native_retained_container
            if direct is None:
                direct = self.plan.get("native_retained_container")
            if direct is not None:
                replay_container = dict(direct)
            elif container["container_present"]:
                spell = self.plan.get("spell_id")
                level = self.plan.get("evaluation_level")
                if (
                    type(spell) is not int
                    or spell <= 0
                    or type(level) is not int
                    or not 0 <= level <= 32767
                    or container["container_is_spell"] is not True
                ):
                    raise ValueError(
                        "Missing authoritative retained spell container level"
                    )
                replay_container = {
                    "present": True,
                    "type": container["container_type"],
                    "id": identity,
                    "is_spell": True,
                    "protected": container["spell_protected"],
                    "spell_id": spell,
                    "level": level,
                }
            else:
                replay_container = {"present": False}
        context = self.timing.stat(self.fight, self.plan, effect, invocation)
        uid = (
            _healing_uid
            if _healing_uid is not None
            else (
                _damage_uid
                if _damage_uid is not None
                else (
                    invocation.native_delayed_uid
                    if invocation.native_delayed_uid is not None
                    else (
                        invocation.native_running_uid
                        if effect["effect_class"] == 1080
                        and invocation.native_running_uid is not None
                        else self.fight.allocate_effect_uid()
                    )
                )
            )
        )
        payload = group_payload(
            uid=uid,
            base_uid=invocation.base_uid,
            generic_effect=invocation.reference,
            caster_id=invocation.caster_id,
            target_id=invocation.target_id,
            cell=invocation.cell,
            container_type=container["container_type"],
            container_id=identity,
            # Applied eXs QH carries status0/executedtrue; a deferred eXs
            # remains the original status-1/unexecuted base payload below.
            timing_payload=(
                context.timing_payload + _integer(2, 0) + _integer(5, 1)
                if _healing_uid is not None
                else context.timing_payload
            ),
            initial_value=initial_value,
            context_payload=(
                None
                if invocation.native_context_hex is None
                else bytes.fromhex(invocation.native_context_hex)
            ),
        )
        if (
            effect["effect_class"] in DEFERRED_RUNNERS
            and _healing_uid is None
            and _damage_uid is None
            and not (
                effect["effect_class"] == 321
                and invocation.native_delayed_uid is not None
                and invocation.native_running_uid == invocation.native_delayed_uid
            )
        ):
            payload = deferred_payload(
                family=effect["effect_class"],
                uid=uid,
                base_uid=invocation.base_uid,
                generic_effect=invocation.reference,
                caster_id=invocation.caster_id,
                target_id=invocation.target_id,
                cell=invocation.cell,
                timing_payload=context.timing_payload,
                container_type=container["container_type"],
                container_id=identity,
                context_payload=(
                    None
                    if invocation.native_context_hex is None
                    else bytes.fromhex(invocation.native_context_hex)
                ),
            )
        record = RetainedEffect(
            uid,
            invocation.target_id,
            effect["effect_class"],
            invocation.reference,
            owner_uid=invocation.state_uid,
            manager_id=manager_id,
            definition_type=definition["definition_type"],
            definition_dispellable=definition["definition_dispellable"],
            **container,
        )
        return dict(
            _delivery_effect=effect,
            _delivery_invocation=invocation,
            execution_count=native_execution_count(
                definition.get("event_execution_count"),
                definition.get("event_execution_count_per_level"),
                invocation.level,
            ),
            uid=uid,
            target_id=invocation.target_id,
            effect_class=effect["effect_class"],
            state_uid=invocation.state_uid,
            native_retained_container=replay_container,
            payload=payload.hex(),
            timer=None if context.timer is None else dict(vars(context.timer)),
            invocation=dict(
                vars(invocation),
                native_value_scope=None,
                native_cast_boundary_context=None,
            ),
            native_subscription_masks=effect["target_masks"],
            native_selector=effect["native_target_selector"],
            native_effect_flags=_retained_definition_sequence(
                effect["native_effect_flags"]
            ),
            children=_retained_definition_sequence(effect["children"]),
            variant=effect["variant"],
            record=record,
        )

    def normalize_owned_delivery(self, effect, invocation, first_packet):
        """Match already evaluated owned UIDs to the original aTR/aVo guards."""
        from .combat_effect_removal import _identity_fields
        from .combat_observation_delivery import (
            choose_delivery,
            evaluated_application_from_observation,
        )
        from .combat_effect_groups import native_group_route
        from .combat_delivery_owners import native_owner_flags

        definition = self.definition(effect, invocation)
        for index in range(first_packet, len(self.packets)):
            opcode, body = self.packets[index]
            if opcode != 13497 or not isinstance(body, bytes) or len(body) < 18:
                continue
            family = struct.unpack_from(">i", body, 12)[0]
            length = struct.unpack_from(">h", body, 16)[0]
            if (
                family != effect["effect_class"]
                or length < 0
                or len(body) != 18 + length
            ):
                continue
            fields = _identity_fields(body[18:], integer_fields=(1, 3))
            if fields.get(3) != invocation.reference:
                continue  # A nested child has its own PK and wrapper.
            record = self.fight.native_retained_records.get(fields.get(1))
            if record is None:
                continue  # Ty=false runners must not be forced into Qf.
            manager = record["manager_id"]
            if state_manager(self.fight, manager) is None:
                raise ValueError(
                    "Missing actual retained delivery manager "
                    f"(uid={fields.get(1)}, manager={manager!r}, "
                    f"reference={invocation.reference})"
                )
            caster, target = invocation.caster_id, invocation.target_id
            if definition["owner_on_caster"] or caster == target:
                observation_owner = full_owner = caster
            else:
                actor_mode, cell_mode = native_owner_flags(effect)
                observation_owner = caster if cell_mode else target
                full_owner = caster if cell_mode and not actor_mode else target
            native = native_definition_timing(effect, invocation.level)
            if native["retained"] is not True:
                # Arithmetic ownership is not native Ty; preserve observation.
                continue
            # Current verified timing rejects scheduled positive-delay execution;
            # eo below retains the native negative/nonzero bbW distinction.
            delayed = False
            if record["container_present"] and effect["native_execution_mode"] == 2:
                from .combat_delivery_owners import native_delay_nonzero

                delayed = native_delay_nonzero(effect, invocation.level)
            chosen = choose_delivery(
                native_ty=True,
                subscribed=definition["subscription"],
                native_delayed=delayed,
                manager_id=manager,
                observation_owner=observation_owner,
                full_owner=full_owner,
            )
            if chosen == 12613:
                self.packets[index] = (
                    12613,
                    evaluated_application_from_observation(body),
                )

    def finish_group(self, pending, *, notify=True):
        if type(notify) is not bool:
            raise ValueError("Explicit native group PR notification decision required")
        if pending is None:
            return
        if pending.get("native_null_qf") is True:
            return
        row = OwnedStateSourceRow(pending)
        record = row.pop("record")
        effect = row.pop("_delivery_effect")
        invocation = row.pop("_delivery_invocation")
        first_packet = len(self.packets)
        uid = row["uid"]
        self.fight.native_owned_group_effects[uid] = row
        self.record(record)  # Native Qf.p happens AFTER the group's child calls.
        from .combat_periodic_aptitude import remember_periodic_aptitude

        remember_periodic_aptitude(
            self.fight, row, effect, self.definition(effect, invocation)
        )
        if not notify:
            return  # eYC.c fRS: Qf ownership survives, its own PR does not fire.
        self.packets.append(
            owned_effect_delivery(
                self.fight.id,
                self.action_id,
                effect_class=row["effect_class"],
                target_id=(
                    record.manager_id if row["target_id"] is None else row["target_id"]
                ),
                uid=uid,
                running_effect_payload=bytes.fromhex(row["payload"]),
            )
        )

        self.normalize_owned_delivery(effect, invocation, first_packet)

    def _pure_view_manager_pass(self):
        """Share physical proofs only through this callback-free synchronize.

        Custom containers keep their original read and validation order. Live
        ledgers and PVs are never stored on the retention service or Fight.
        """
        from .combat_state import Actor
        from .combat_state_ledger import StateLedger
        from .combat_summon_initialization import detached_actors
        from . import combat_state_managers as manager_source
        from . import combat_retained_effects as view_source
        from types import FunctionType

        if (
            manager_source.state_managers is not state_managers
            or manager_source.state_manager is not state_manager
            or view_source.state_managers is not state_managers
            or view_source.state_manager is not state_manager
            or getattr(self.synchronize, "__func__", None) is not _SOURCE_SYNCHRONIZE
        ):
            return None
        # A replaced lookup may have observable callbacks. Its original
        # traversal frequency remains part of the legacy fallback contract.
        lookup = manager_source.registered_area_pv
        if (
            type(lookup) is not FunctionType
            or lookup.__module__ != manager_source.__name__
            or not lookup.__code__.co_filename.endswith("/combat_state_managers.py")
        ):
            return None
        prune = manager_source.prune_retired_state_managers
        if (
            type(prune) is not FunctionType
            or prune.__module__ != manager_source.__name__
            or not prune.__code__.co_filename.endswith("/combat_state_managers.py")
        ):
            return None
        getter = manager_source._dependency_module(
            "combat_effect_area"
        ).native_effect_areas
        original_getter = getattr(getter, "__wrapped__", None)
        if type(
            original_getter
        ) is not FunctionType or not original_getter.__code__.co_filename.endswith(
            "/combat_effect_area.py"
        ):
            return None

        fight = self.fight
        if (type(fight.actors) is not dict and type(fight.actors) is not OwnedMap) or (
            type(fight.native_retained_order) is not list
            and type(fight.native_retained_order) is not OwnedOrder
        ):
            return None
        for actor in (*fight.actors.values(), *detached_actors(fight)):
            if type(actor) is not Actor or type(actor.state_ledger) is not StateLedger:
                return None
        for name in (
            "owned_stat_effects",
            "native_owned_group_effects",
            "native_owned_area_effects",
            "native_owned_spatial_effects",
            "native_owned_state_containers",
            "native_retained_records",
            "native_effect_areas",
            "native_retired_area_managers",
        ):
            rows = getattr(fight, name, {})
            if (
                type(rows) is not dict
                and type(rows) is not OwnedMap
                and not (
                    name == "native_owned_state_containers"
                    and type(rows) is OwnedContainerFacts
                )
            ):
                return None
            for row in rows.values():
                if (
                    type(row) is dict
                    or type(row) is TrackedRow
                    or type(row) is OwnedAreaRow
                ):
                    continue
                native_source = (
                    name in SOURCE_MAPS and type(row) is OwnedStateSourceRow
                ) or (
                    name == "native_owned_state_containers"
                    and type(row) is OwnedContainerRow
                )
                if not native_source:
                    return None
                # Only the exact native mapping's ordinary reads are pure.
                # Mutators notify indexes, but do not run during this view.
                if any(
                    getattr(type(row), method) is not getattr(dict, method)
                    or method in vars(row)
                    for method in (
                        "get",
                        "items",
                        "keys",
                        "values",
                        "__iter__",
                        "__getitem__",
                        "__contains__",
                        "__len__",
                    )
                ):
                    return None
        for rows in (
            getattr(fight, "native_effect_areas", {}),
            getattr(fight, "native_retired_area_managers", {}),
        ):
            if any(
                "state_ledger" in row and type(row["state_ledger"]) is not StateLedger
                for row in rows.values()
            ):
                return None
        return _RetainedManagerPass(fight)

    def view(self):
        managers = self._pure_view_manager_pass()
        wire_pass = None
        if managers is not None and type(self) is NativeRetainedRuntime:
            from .combat_retained_effects import _RetainedWirePass

            wire_pass = _RetainedWirePass(_RETAINED_WIRE_POPULATIONS.get(self, {}))

        def bindings():
            return tuple(
                tuple((identity, id(row)) for identity, row in rows.items())
                for rows in (
                    self.fight.actors,
                    getattr(self.fight, "native_effect_areas", {}),
                    getattr(self.fight, "native_retired_area_managers", {}),
                )
            )

        before = bindings() if managers is not None else None
        if managers is None:
            self.synchronize()
        else:
            self.synchronize(_manager_pass=managers)
        # Pruning may remove a Qq. Such a pass must be discarded: its former
        # target is no longer a valid PV even when its ledger was empty.
        if managers is None or bindings() != before:
            managers = _RetainedManagerPass(self.fight)
        records = set(self.fight.native_retained_records)
        if self._live(_manager_pass=managers) != records:
            raise ValueError(
                "Unregistered native retained effects prevent complete view"
            )
        ordered = set(self.fight.native_retained_order)
        if ordered != records or len(self.fight.native_retained_order) != len(ordered):
            raise ValueError("Native retained insertion order is inconsistent")
        view = NativeRetainedEffectView(
            self.fight,
            (
                _retained_read_population(self.fight, runtime=self)
                if type(self) is NativeRetainedRuntime
                else [
                    _retained_record(self.fight.native_retained_records[uid])
                    for uid in self.fight.native_retained_order
                ]
            ),
            population_verified_complete=self.fight.native_retained_tracking,
            _manager_pass=managers,
            _wire_pass=wire_pass,
        )
        if wire_pass is not None:
            _RETAINED_WIRE_POPULATIONS[self] = wire_pass.current
        return view

    def event_population(self):
        from .combat_structural_qf_scope import event_frame
        from .combat_structural_event_view import NativeRetainedEventPopulation
        from .combat_structural_uid_index import UidIndex

        frame = event_frame(self)
        if frame is None:
            return self.view()
        managers = self._pure_view_manager_pass()
        if managers is None:
            # Opaque storage/lookup providers retain the complete legacy path,
            # without index traversal or a second preliminary synchronize.
            return self.view()
        index = UidIndex(self.fight)

        def bindings():
            return tuple(
                tuple((identity, id(row)) for identity, row in rows.items())
                for rows in (
                    self.fight.actors,
                    getattr(self.fight, "native_effect_areas", {}),
                    getattr(self.fight, "native_retired_area_managers", {}),
                )
            )

        before = bindings()
        self.synchronize(_manager_pass=managers, _uid_index=index)
        # Pruning may remove a Qq. Such a pass must be discarded: its former
        # target is no longer a valid PV even when its ledger was empty.
        if bindings() != before:
            managers = _RetainedManagerPass(self.fight)
        records = set(self.fight.native_retained_records)
        if self._live(_manager_pass=managers, _carrier_index=index) != records:
            raise ValueError(
                "Unregistered native retained effects prevent complete view"
            )
        ordered = set(self.fight.native_retained_order)
        if ordered != records or len(self.fight.native_retained_order) != len(ordered):
            raise ValueError("Native retained insertion order is inconsistent")
        if not index.valid:
            frame.counts["index_shape_fallbacks"] += 1
            return self.view()
        return NativeRetainedEventPopulation(self, index, managers, frame)

    def condition_effects(self, actor_id):
        """Qf-ordered (generic definition ID, action class, running UID) for one actor.

        Completeness is checked against this preview's tracked central population,
        never attested by an external condition caller. Ownership follows the Qf
        manager actor rather than the serialized effect target.
        """
        self.synchronize()
        return native_retained_condition_effects(self.fight, actor_id)

    def remove_group(self, uid):
        remove_owned_group(self.fight, self.packets, action_id=self.action_id, uid=uid)
        self.synchronize()

    def removal(self, view, *, _fixed_view=False):
        from .combat_structural_event_view import NativeRetainedEventView

        if type(view) is NativeRetainedEventView:
            view = self.view()
        from .combat_retained_removal_query import NativeRetainedRemovalView

        selected_entries = (
            view.entries if type(view) is NativeRetainedRemovalView else None
        )
        removal = NativeRetainedRemoval(view)
        register_owned_removals(
            removal,
            stat_handler=self.stat_handler,
            packets=self.packets,
            action_id=self.action_id,
            area_events=getattr(self, "area_events", None),
            _selected_entries=selected_entries,
            _fixed_view=_fixed_view,
        )
        from .combat_subscription_runners import SUBSCRIPTION_FAMILIES

        from .combat_damage_healing import DAMAGE_FAMILIES

        for family in dict.fromkeys(SUBSCRIPTION_FAMILIES + (307,) + DAMAGE_FAMILIES):
            previous = removal.families.pop(family, None)

            def validate(entry):
                row = self.fight.native_owned_group_effects[entry.uid]
                running_effect_removal(
                    self.fight.id,
                    self.action_id,
                    effect_class=row["effect_class"],
                    target_id=(
                        entry.manager_id
                        if row["target_id"] is None
                        else row["target_id"]
                    ),
                    uid=entry.uid,
                    running_effect_payload=bytes.fromhex(row["payload"]),
                )

            removal.register(
                family,
                exists=lambda uid, old=previous: uid
                in self.fight.native_owned_group_effects
                or (old is not None and old[0](uid)),
                remove=lambda uid, old=previous: (
                    self.remove_group(uid)
                    if uid in self.fight.native_owned_group_effects
                    else old[1](uid)
                ),
                validate=lambda entry, old=previous, group_validate=validate: (
                    group_validate(entry)
                    if entry.uid in self.fight.native_owned_group_effects
                    else old[2](entry)
                ),
            )
        return removal


# Preserve the original function identity even if a caller replaces the class
# attribute with a synchronization callback during an operation.
_SOURCE_SYNCHRONIZE = NativeRetainedRuntime.synchronize


def remove_owned_group(fight, packets, *, action_id, uid):
    """Retire an owned group through the shared native mutation boundary."""

    from .combat_retained_mutation import retire_group

    return retire_group(fight, packets, action_id=action_id, uid=uid)


def remove_owned_stat(handler, uid):
    """Retire native stat ownership while retaining its manager delivery."""

    from .combat_retained_mutation import retire_stat

    return retire_stat(handler, uid)


_SOURCE_VIEW = NativeRetainedRuntime.view
_SOURCE_LIVE = NativeRetainedRuntime._live

_SOURCE_STATE_MANAGERS = state_managers

_SOURCE_SYNCHRONIZE = NativeRetainedRuntime.synchronize

_SOURCE_REMOVAL = NativeRetainedRuntime.removal
_SOURCE_REGISTER_OWNED_REMOVALS = register_owned_removals


_UNSET_REMOVAL_PROVIDER = object()


def remove_now(
    retention, view, uids, *, _snapshot_uids=False, _provider=_UNSET_REMOVAL_PROVIDER
):
    """Consume a private native removal handle without changing the public API."""
    from types import MethodType
    from .combat_structural_event_view import NativeRetainedEventView
    from .combat_retained_removal_query import NativeRetainedRemovalView
    from .combat_retained_effects import (
        _SOURCE_REMOVAL_PLAN,
        _SOURCE_REMOVAL_REMOVE,
        _SOURCE_REMOVAL_INIT,
        _SOURCE_REMOVAL_REGISTER,
    )
    from . import combat_pointer_qi_spatialowned as spatial

    native = (
        type(retention) is NativeRetainedRuntime
        and NativeRetainedRuntime.__getattribute__ is object.__getattribute__
        and type(view)
        in (
            NativeRetainedEffectView,
            NativeRetainedEventView,
            NativeRetainedRemovalView,
        )
        and NativeRetainedRemoval.plan is _SOURCE_REMOVAL_PLAN
        and NativeRetainedRemoval.remove is _SOURCE_REMOVAL_REMOVE
        and NativeRetainedRemoval.__init__ is _SOURCE_REMOVAL_INIT
        and NativeRetainedRemoval.register is _SOURCE_REMOVAL_REGISTER
        and register_owned_removals is _SOURCE_REGISTER_OWNED_REMOVALS
        and spatial.register_spatial_removals
        is spatial._SOURCE_REGISTER_SPATIAL_REMOVALS
    )
    provider = retention.removal if _provider is _UNSET_REMOVAL_PROVIDER else _provider
    native = (
        native
        and type(provider) is MethodType
        and provider.__self__ is retention
        and provider.__func__ is _SOURCE_REMOVAL
    )
    removal = provider(view, _fixed_view=True) if native else provider(view)
    return removal.remove(tuple(uids) if _snapshot_uids else uids)


# Original native consumers of a stored listener invocation.
_GROUP_HISTORY_METHODS = tuple(
    (NativeRetainedRuntime, name, getattr(NativeRetainedRuntime, name))
    for name in (
        "__init__",
        "__getattribute__",
        "replay_container",
        "_legacy_spell_container",
        "_validate_replay_container",
        "container_scope",
        "container",
    )
)
