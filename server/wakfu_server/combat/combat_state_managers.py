"""Actual eHg/Qf state managers: fighters and registered faV areas.

An area is not a fighter and never receives invented HP, resources or turns.
The view is execution-local; only its owned StateLedger is checkpointed in Qq.
"""

from .combat_retained_collections import OwnedMap, TrackedRow
from types import SimpleNamespace
from functools import lru_cache
from importlib import import_module
from .combat_state_ledger import StateLedger
from .combat_area_contracts import AREA_CONTRACTS, SUPPORTED_AREA_CONTRACTS


from contextlib import contextmanager
from contextvars import ContextVar

_area_pv_scopes = ContextVar("native_area_pv_scopes", default=())
_prune_shadow_sources = ContextVar("native_prune_shadow_sources", default=())


@contextmanager
def qualified_prune_shadow(fight, owner):
    """Attest unchanged owner maps while validating an isolated Fight shadow."""
    token = _prune_shadow_sources.set((*_prune_shadow_sources.get(), (fight, owner)))
    try:
        yield
    finally:
        _prune_shadow_sources.reset(token)


def _shadow_prune_callbacks_known(fight):
    """Keep later pruning reads callback-free before trusting a source index."""
    from .combat_owned_container_row import OwnedContainerRow
    from .combat_retained_collections import TrackedRow

    fields = vars(fight)
    facts = fields.get("native_owned_state_containers", {})
    records = fields.get("native_retained_records", {})
    for row in dict.values(facts):
        if type(row) is dict:
            continue
        if (
            type(row) is not OwnedContainerRow
            or type(row).get is not dict.get
            or type(row).__getattribute__ is not dict.__getattribute__
            or "get" in vars(row)
        ):
            return False
    for row in dict.values(records):
        if type(row) is dict:
            continue
        if (
            type(row) is not TrackedRow
            or type(row).get is not dict.get
            or type(row).__getattribute__ is not dict.__getattribute__
            or "get" in vars(row)
        ):
            return False
    return True


@lru_cache(maxsize=16)
def _dependency_module(name):
    """Bind modules lazily for import cycles; never retain PVs or guard results."""
    return import_module("." + name, __package__)


@contextmanager
def removed_area_pv_scope(fight, row):
    """Keep actual Qe.bfs after Qs unregistration, without spatial membership."""
    if row.get("uid") in getattr(fight, "native_effect_areas", {}):
        raise ValueError("Removed area scope requires actual Qs unregistration")
    token = _area_pv_scopes.set(_area_pv_scopes.get() + ((fight, row),))
    try:
        yield
    finally:
        _area_pv_scopes.reset(token)


@contextmanager
def selected_area_pv_scope(fight, identities):
    """Hold actual selected PV pointers across ordered sibling unregistration."""
    from .combat_native_actor_lookup import native_actor

    rows = []
    for identity in dict.fromkeys(identities):
        if identity is None or native_actor(fight, identity) is not None:
            continue
        row = retained_area_pv_row(fight, identity)
        if row is None:
            raise ValueError("Unknown selected native area PV")
        if row.get("uid") != identity:
            raise ValueError("Selected native area PV identity mismatch")
        # Validate the original native prototype and manager before retaining.
        registered_area_pv(fight, identity)
        rows.append((fight, row))
    token = _area_pv_scopes.set(_area_pv_scopes.get() + tuple(rows))
    try:
        yield
    finally:
        _area_pv_scopes.reset(token)


def retained_area_pv_row(fight, identity):
    row = getattr(fight, "native_effect_areas", {}).get(identity)
    if row is None:
        row = getattr(fight, "native_retired_area_managers", {}).get(identity)
    if row is None:
        for owner, candidate in reversed(_area_pv_scopes.get()):
            if owner is fight and candidate.get("uid") == identity:
                return candidate
    return row


def registered_area_pv(fight, identity):
    """Resolve an actual faV PV, independently of whether it has a Qf."""
    if identity in fight.actors:
        raise ValueError("Native area/fighter identity collision")
    active = getattr(fight, "native_effect_areas", {})
    retired = getattr(fight, "native_retired_area_managers", {})
    if identity in active and identity in retired:
        raise ValueError("Area PV is both active and retired")
    row = retained_area_pv_row(fight, identity)
    if row is None:
        return None
    definition = (
        _dependency_module("combat_effect_area")
        .native_effect_areas()
        .get(str(row.get("reference")))
    )
    if not isinstance(definition, dict):
        raise ValueError("Missing registered area native prototype")
    _dependency_module("combat_effect_area_geometry").refresh_area_geometry(fight, row)
    properties = _dependency_module("combat_area_property").area_properties(
        row, definition
    )
    entry_masks = definition.get("entry_masks")
    cell = row.get("cell")
    faw = None
    wall = None
    simple = None
    if definition.get("type") == "SIMPLE":
        simple = _dependency_module("combat_simple_area").verified_simple_area(
            row, definition
        )
    if definition.get("type") == "FAKE_FIGHTER":
        faw = _dependency_module("combat_fake_fighter").verified_fake_fighter(
            row, definition
        )
    if definition.get("type") == "ENUTROF_DEPOSIT":
        _dependency_module("combat_area_contracts").verified_deposit_grade(
            row, definition
        )
    if definition.get("type") == "WALL":
        wall = _dependency_module("combat_wall_area").verified_wall_constructor(
            row, definition, fight=fight
        )
    trap_stats = None
    if definition.get("type") == "TRAP":
        trap_stats = _dependency_module(
            "combat_trap_area"
        ).verified_trap_characteristics(row, definition)
    if (
        row.get("uid") != identity
        or definition.get("type") not in AREA_CONTRACTS
        or row.get("native_area_contract")
        != (AREA_CONTRACTS.get(definition.get("type")))
        or not isinstance(properties, (list, tuple, set, frozenset))
        or any(type(value) is not int for value in properties)
        or not isinstance(entry_masks, (list, tuple))
        or any(type(value) is not int for value in entry_masks)
        or not isinstance(cell, (list, tuple))
        or len(cell) != 3
        or any(type(value) is not int for value in cell)
        or type(row.get("native_running_effect_manager")) is not bool
        or row["native_running_effect_manager"]
        != (
            faw["running_effect_manager"]
            if faw is not None
            else (
                wall["running_effect_manager"] if wall is not None else 12 in properties
            )
        )
    ):
        raise ValueError("Incomplete registered area PV authority")
    ledger = row.get("state_ledger")
    if row["native_running_effect_manager"]:
        if not isinstance(ledger, StateLedger) or ledger.actor_id != identity:
            raise ValueError("Missing actual registered area state manager")
    elif ledger is not None:
        raise ValueError("Native null-Qf area has an invented ledger")
    return SimpleNamespace(
        id=identity,
        position=tuple(cell),
        native_is_area=True,
        # Native faV.rzt may contain FFE added by eXc in addition to prototype
        # FBO. Preserve their separate typed namespaces in condition queries.
        native_fight_properties=_dependency_module(
            "combat_area_property"
        ).area_fight_properties(row, definition),
        native_fight_affiliation=row.get("native_fight_affiliation"),
        native_running_effect_manager=row["native_running_effect_manager"],
        native_los_height=(
            faw["height"]
            if faw is not None
            else (
                wall["bcK_value"]
                if wall is not None
                else simple["bcK_value"] if simple is not None else 0
            )
        ),
        native_entry_masks=frozenset(entry_masks),
        state_ledger=ledger,
        native_characteristics=trap_stats,
    )


def selected_native_area_entity(fight, identity):
    """Validated Qq/eHg geometry, without fighter or invented Qf authority."""
    selected = registered_area_pv(fight, identity)
    if selected is None:
        return None
    row = retained_area_pv_row(fight, identity)
    # Qq.bcL is zero. eII.aT follows Qp.bch to its actual owner PV.
    return SimpleNamespace(
        id=identity,
        position=selected.position,
        physical_radius=0,
        owner_id=row.get("owner_id"),
        native_fight_affiliation=selected.native_fight_affiliation,
    )


def verified_native_owner_root(fight, identity, actor_authority):
    """eII.aT: verified eGj.dpu or recursive Qp.bch, never UID inference."""
    from .combat_native_actor_lookup import native_actor

    visited = set()
    while identity is not None:
        if type(identity) is not int or identity in visited or len(visited) >= 128:
            raise ValueError("Invalid or recursive native owner chain")
        visited.add(identity)
        actor = native_actor(fight, identity)
        if actor is not None:
            controller = actor_authority(actor).native_controller_id
            if type(controller) is not int:
                raise ValueError("Missing verified native owner controller")
            if controller == identity:
                return identity
            identity = controller
        else:
            if registered_area_pv(fight, identity) is None:
                raise ValueError("Unknown native owner PV")
            identity = retained_area_pv_row(fight, identity).get("owner_id")
    return None


def registered_source_pv(fight, identity):
    """Resolve the actual source PV without requiring a target-side Qf.

    A neutral faY is a valid Qe caster even though PV.bax() returns null.
    Retired areas remain usable only through their real retained checkpoint;
    this lookup neither restores Qs membership nor manufactures a ledger.
    """
    if (
        type(identity) is not int
        or identity == 0
        or not -(1 << 63) <= identity < 1 << 63
    ):
        return None
    from .combat_native_actor_lookup import native_actor

    actor = native_actor(fight, identity)
    return actor if actor is not None else registered_area_pv(fight, identity)


def registered_fake_fighter_manager(fight, identity, *, retained=False):
    """Resolve a verified faW with its own Qf, outside the ordinary roster."""
    row = getattr(fight, "native_effect_areas", {}).get(identity)
    if row is None and retained:
        row = getattr(fight, "native_retired_area_managers", {}).get(identity)
    if row is None or row.get("native_area_contract") != "faW":
        return False
    pv = registered_area_pv(fight, identity)
    return pv is not None and pv.native_running_effect_manager


def state_manager(fight, identity):
    actor = fight.actors.get(identity)
    if actor is not None:
        return actor
    actor = _dependency_module("combat_summon_initialization").detached_actor(
        fight, identity
    )
    if actor is not None:
        return actor
    row = getattr(fight, "native_effect_areas", {}).get(identity)
    if row is None:
        row = getattr(fight, "native_retired_area_managers", {}).get(identity)
    if row is None:
        return None
    if row.get("native_area_contract") in ("faW", "faU", "fbd", "fbc", "fbb"):
        registered_area_pv(fight, identity)
    _dependency_module("combat_effect_area_geometry").refresh_area_geometry(fight, row)
    if row.get("native_running_effect_manager") is False:
        return None  # Original faV.bax falls through to PV null without fbo12.
    ledger = row.get("state_ledger")
    if (
        row.get("uid") != identity
        or row.get("native_area_contract") not in SUPPORTED_AREA_CONTRACTS
        or not isinstance(ledger, StateLedger)
        or ledger.actor_id != identity
    ):
        raise ValueError("Missing actual registered area state manager")
    return SimpleNamespace(
        id=identity,
        position=tuple(row["cell"]),
        state_ledger=ledger,
        native_is_area=True,
    )


def state_managers(fight):
    yield from fight.actors.values()
    from .combat_summon_initialization import detached_actors

    yield from detached_actors(fight)
    active = getattr(fight, "native_effect_areas", {})
    retired = getattr(fight, "native_retired_area_managers", {})
    if set(active) & set(retired):
        raise ValueError("Area manager is both active and retired")
    for identity, row in tuple(active.items()) + tuple(retired.items()):
        if "state_ledger" not in row:
            continue  # Legacy/null Qf snapshots have no state manager.
        if identity in fight.actors:
            raise ValueError("Native area/fighter identity collision")
        yield state_manager(fight, identity)


def _retained_manager_users(records, *, _native_owned=False):
    """Index plain native references for this one callback-free prune pass.

    Custom mappings and unusual identity values retain the equality-based
    per-manager scan. This index never certifies ownership or survives a call.
    """
    if type(records) is not dict and type(records) is not OwnedMap:
        return None
    users = set()
    for record in records.values():
        if type(record) is not dict and type(record) is not TrackedRow:
            return None
        if (
            _native_owned
            and type(record) is TrackedRow
            and (type(record).get is not dict.get or "get" in vars(record))
        ):
            return None
        manager, caster = record.get("manager_id"), record.get("caster_id")
        kind = record.get("container_kind")
        if (
            manager is not None
            and type(manager) is not int
            or caster is not None
            and type(caster) is not int
            or kind is not None
            and type(kind) is not str
        ):
            return None
        users.add(manager)
        users.add(caster)
        if kind == "effect_area":
            container = record.get("container_id")
            if container is not None and type(container) is not int:
                return None
            users.add(container)
    return users


def _native_prune_owner(fight):
    """Certify current native map bindings without traversing retained rows."""
    from .combat_state import Fight
    from .combat_retained_collections import bound_collections, bound_area_collections

    if (
        type(fight) is not Fight
        or Fight.__getattribute__ is not object.__getattribute__
    ):
        return None
    fields = vars(fight)
    owner = bound_collections(fields)
    if owner is None or not owner.valid or not bound_area_collections(fields, owner):
        return None
    if any(
        type(rows).values is not dict.values or "values" in vars(rows)
        for rows in (owner.records, *owner.sources.values())
    ):
        return None
    return owner


def _owned_container_state_users(fight):
    """Index PL users only for this callback-free manager-pruning pass."""
    from .combat_source_parent_index import OwnedStateSourceRow
    from .combat_pointer_qi_spatialowned import NativeSpatialRecord

    owner = _native_prune_owner(fight)
    shadow_owner = next(
        (
            source_owner
            for shadow, source_owner in reversed(_prune_shadow_sources.get())
            if shadow is fight
        ),
        None,
    )
    from .combat_retained_collections import RetainedCollections

    shadow_owner_fields = (
        vars(shadow_owner)
        if (
            type(shadow_owner) is RetainedCollections
            and RetainedCollections.__getattribute__ is object.__getattribute__
            and "__getattr__" not in RetainedCollections.__dict__
        )
        else {}
    )
    users = set()
    names = (
        "owned_stat_effects",
        "native_owned_group_effects",
        "native_owned_area_effects",
        "native_owned_spatial_effects",
    )
    if shadow_owner is not None:
        fields = vars(fight)
        collections = tuple(fields.get(name, {}) for name in names)
    else:
        collections = (
            fight.owned_stat_effects,
            fight.native_owned_group_effects,
            getattr(fight, "native_owned_area_effects", {}),
            getattr(fight, "native_owned_spatial_effects", {}),
        )
    if (
        owner is None
        and shadow_owner is not None
        and shadow_owner_fields.get("valid") is True
        and _shadow_prune_callbacks_known(fight)
    ):
        # _full_check shadows replace registry maps, but these source maps are
        # unchanged. Trust them only under the narrow scope established from a
        # currently bound source Fight, and only while each exact map/row uses
        # its original builtin readers. Unknown/custom data keeps legacy scans.
        owner_fields = shadow_owner_fields
        source_maps = owner_fields.get("sources")
        if type(source_maps) is not dict:
            return None
        for name, collection in zip(names, collections):
            collection_fields = vars(collection) if type(collection) is OwnedMap else {}
            if (
                type(collection) is not OwnedMap
                or collection_fields.get("name") != name
                or dict.get(source_maps, name) is not collection
                or type(collection).values is not dict.values
                or type(collection).__getattribute__ is not dict.__getattribute__
                or "values" in vars(collection)
            ):
                return None
        from .combat_source_parent_index import SOURCE_MAPS, SourceParentIndex
        from .combat_native_container_query import _SOURCE_PARENTS

        index = owner_fields.get("source_parents")
        if (
            type(index) is not SourceParentIndex
            or SourceParentIndex.parents is not _SOURCE_PARENTS
            or SourceParentIndex.__getattribute__ is not object.__getattribute__
            or "__getattr__" in SourceParentIndex.__dict__
            or "parents" in vars(index)
        ):
            return None
        indexed = index.parents(
            {name: dict.__getitem__(source_maps, name) for name in SOURCE_MAPS}
        )
        return None if indexed is None else set(indexed)
    for name, collection in zip(names, collections):
        if type(collection) is not dict and type(collection) is not OwnedMap:
            return None
        for row in collection.values():
            if type(row) is not dict:
                if (
                    owner is None
                    or collection is not owner.sources[name]
                    or not (
                        type(row) is OwnedStateSourceRow
                        or type(row) is NativeSpatialRecord
                    )
                    or type(row).get is not dict.get
                    or "get" in vars(row)
                    or any(type(key) is not str for key in row)
                ):
                    return None
            identity = row.get("state_uid")
            if identity is not None and type(identity) is not int:
                return None
            users.add(identity)
    return users


def prune_retired_state_managers(fight):
    """Release removed Qq objects only after their actual Qf/PL users vanish."""
    retired = getattr(fight, "native_retired_area_managers", {})
    if not retired:
        return
    from .combat_retired_area_tracking import prune_indexed_retired

    if prune_indexed_retired(fight):
        return
    records = getattr(fight, "native_retained_records", {})
    facts = getattr(fight, "native_owned_state_containers", {})
    from .combat_summon_initialization import detached_actors

    # Read actual ledgers, not the spatial/geometry projections of every Qq.
    # Most installed areas have null Qf and cannot hold a state carrier.
    ledgers = [
        (actor.id, getattr(actor, "state_ledger", None))
        for actor in (*fight.actors.values(), *detached_actors(fight))
    ]
    ledgers.extend(
        (identity, row.get("state_ledger"))
        for identity, row in (
            *getattr(fight, "native_effect_areas", {}).items(),
            *retired.items(),
        )
    )
    source_ids = set()
    for identity, ledger in ledgers:
        if ledger is None:
            continue
        if not isinstance(ledger, StateLedger) or ledger.actor_id != identity:
            raise ValueError("Missing actual state carrier ledger authority")
        source_ids.update(entry.caster_id for entry in ledger.entries)
    native_owner = _native_prune_owner(fight)
    manager_users = (
        _retained_manager_users(records, _native_owned=type(retired) is OwnedMap)
        if (
            type(retired) is dict
            or (
                native_owner is not None
                and retired is native_owner.area_sources["native_retired_area_managers"]
            )
        )
        and len(retired) > 1
        and all(type(identity) is int for identity in retired)
        else None
    )
    # faV.j(PV) owns the actual source pointer, independently of Qs spatial
    # registration. A live child Qq therefore keeps its removed parent alive.
    # Start only at externally owned objects; unreachable retired cycles must
    # not keep themselves alive merely by naming each other.
    areas = getattr(fight, "native_effect_areas", {})
    pointer_roots = set(areas) | source_ids
    for record in records.values():
        for key in ("manager_id", "caster_id"):
            if type(record.get(key)) is int:
                pointer_roots.add(record[key])
        if (
            record.get("container_kind") == "effect_area"
            and type(record.get("container_id")) is int
        ):
            pointer_roots.add(record["container_id"])
    for identity, row in retired.items():
        ledger = row.get("state_ledger")
        if (
            row.get("executing")
            or row.get("removing")
            or (ledger is not None and ledger.entries)
        ):
            pointer_roots.add(identity)
    from .combat_native_container import owned_container_users

    container_users = _owned_container_state_users(fight) if facts else set()

    def container_is_owned(uid):
        if container_users is not None and (uid is None or type(uid) is int):
            return uid in container_users
        return bool(owned_container_users(fight, uid))

    for state in facts.values():
        if container_is_owned(state.get("uid")):
            pointer_roots.update(
                value
                for value in (state.get("target_id"), state.get("caster_id"))
                if type(value) is int
            )
    pending = list(pointer_roots)
    while pending:
        identity = pending.pop()
        row = areas.get(identity, retired.get(identity))
        if row is None:
            continue
        owner = row.get("owner_id")
        if type(owner) is int and owner not in pointer_roots:
            pointer_roots.add(owner)
            pending.append(owner)
    source_ids.update(pointer_roots)
    for identity, row in tuple(retired.items()):
        if row.get("executing") or row.get("removing"):
            continue  # The actual Qq is still owned by a synchronous stack.
        ledger = row.get("state_ledger")
        if ledger is not None and ledger.entries:
            continue
        if identity in source_ids:
            continue  # A live state carrier still holds this actual source PV.
        if (
            identity in manager_users
            if manager_users is not None
            else any(
                record.get("manager_id") == identity
                or record.get("caster_id") == identity
                or (
                    record.get("container_kind") == "effect_area"
                    and record.get("container_id") == identity
                )
                for record in records.values()
            )
        ):
            continue
        if any(
            (state.get("target_id") == identity or state.get("caster_id") == identity)
            and container_is_owned(state.get("uid"))
            for state in facts.values()
        ):
            continue
        del retired[identity]
