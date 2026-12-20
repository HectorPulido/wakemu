"""eXs/Qe lifecycle delivery for the owned ordinary actor creation path.

Qe.d emits L1 before calculation; bbJ emits L2 after criteria/probability;
Qe.a emits L3/L4 after application. Ordinary actors have no carrier chain.
Global recipients require an audited native iterator order when more than one
manager has a matching global listener. No lifecycle event ID is synthesized.
"""

from dataclasses import replace
from contextvars import ContextVar
from .combat_native_actor_lookup import native_actor
from .combat_event_replay import (
    NativeEventSource,
    NativeCloneAuthority,
    HEALING_ELEMENT_EVENT_IDS,
)
from .combat_native_events import subscription_selection
from .combat_event_costs import source_cost_descriptor
from . import combat_state_managers as _area_managers
from . import combat_effect_area as _area_definitions
from . import combat_area_property as _area_properties
from . import combat_effect_area_geometry as _area_geometry
from . import combat_fake_fighter as _fake_fighters
from . import combat_summon_initialization as _summons

_PURE_AREA_SOURCES = (
    _area_managers.registered_area_pv,
    _area_definitions.native_effect_areas,
    _area_properties.area_properties,
    _area_geometry.refresh_area_geometry,
    _fake_fighters.verified_fake_fighter,
    _area_managers.retained_area_pv_row,
    _area_managers._dependency_module,
)


def _pure_area_recipient_read(fight, identity):
    """Recognize read-only PV lookups without retaining their live result."""
    current_sources = (
        _area_managers.registered_area_pv,
        _area_definitions.native_effect_areas,
        _area_properties.area_properties,
        _area_geometry.refresh_area_geometry,
        _fake_fighters.verified_fake_fighter,
        _area_managers.retained_area_pv_row,
        _area_managers._dependency_module,
    )
    if any(
        current is not original
        for current, original in zip(current_sources, _PURE_AREA_SOURCES)
    ):
        return False
    areas = getattr(fight, "native_effect_areas", {})
    retired = getattr(fight, "native_retired_area_managers", {})
    from .combat_retained_collections import (
        OwnedMap,
        bound_collections,
        bound_area_collections,
    )
    from .combat_area_membership import OwnedAreaRow

    native_rows = False
    if type(areas) is OwnedMap or type(retired) is OwnedMap:
        if type(areas) is not OwnedMap or type(retired) is not OwnedMap:
            return False
        from .combat_state import Fight

        if (
            type(fight) is not Fight
            or Fight.__getattribute__ is not object.__getattribute__
            or "__getattr__" in Fight.__dict__
        ):
            return False
        readers = ("get", "__getitem__", "__contains__", "__iter__", "__getattribute__")
        if (
            any(getattr(OwnedMap, name) is not getattr(dict, name) for name in readers)
            or any(name in vars(rows) for rows in (areas, retired) for name in readers)
            or any(
                getattr(OwnedAreaRow, name) is not getattr(dict, name)
                for name in readers
            )
        ):
            return False
        owner = bound_collections(vars(fight))
        if owner is None or not bound_area_collections(vars(fight), owner):
            return False
        native_rows = True
    elif type(areas) is not dict or type(retired) is not dict:
        return False
    if type(identity) is not int or identity in retired:
        return False
    row = areas.get(identity)
    if (
        (type(row) is not dict and not (native_rows and type(row) is OwnedAreaRow))
        or any(type(key) is not str for key in row)
        or type(row.get("reference")) is not int
        or type(row.get("uid")) is not int
        or row["uid"] != identity
        or type(row.get("native_area_contract")) is not str
        or row["native_area_contract"] not in ("faW", "faY")
    ):
        return False
    if (
        "native_faw_hp_constructor" in row
        or "native_faw_damage_only_constructor" in row
    ):
        return False
    if (
        type(row.get("cell")) not in (list, tuple)
        or any(type(value) is not int for value in row["cell"])
        or type(row.get("native_running_effect_manager")) is not bool
        or type(row.get("native_obstacle_id")) is not int
        or type(row.get("native_obstacle_source")) is not str
    ):
        return False
    from .combat_state_ledger import StateLedger

    if "state_ledger" in row and type(row["state_ledger"]) is not StateLedger:
        return False
    ledger = row.get("state_ledger")
    if row["native_running_effect_manager"]:
        if (
            type(ledger) is not StateLedger
            or type(ledger.actor_id) is not int
            or ledger.actor_id != identity
        ):
            return False
    elif ledger is not None:
        return False
    if row["native_area_contract"] == "faW":
        constructor = row.get("native_faw_constructor")
        if (
            type(constructor) is not dict
            or any(type(key) is not str for key in constructor)
            or row["native_running_effect_manager"] is not True
            or constructor.get("running_effect_manager") is not True
            or any(
                type(value) not in (int, bool, tuple)
                or (
                    type(value) is tuple
                    and any(type(item) is not int for item in value)
                )
                for value in constructor.values()
            )
        ):
            return False
        if (
            constructor.get("kind") == 4
            and type(row.get("native_microbot_network_source")) is not str
        ):
            return False
    definition = _area_definitions.native_effect_areas().get(str(row.get("reference")))
    return (
        type(definition) is dict
        and all(type(key) is str for key in definition)
        and type(definition.get("type")) is str
        and definition["type"]
        == ("FAKE_FIGHTER" if row["native_area_contract"] == "faW" else "GLYPH")
        and type(definition.get("native_class")) is str
        and type(definition.get("native_type_id")) is int
        and type(definition.get("raw_bdh")) in (list, tuple)
        and all(type(value) in (int, float) for value in definition["raw_bdh"])
        and type(definition.get("native_area_properties")) in (list, tuple)
        and all(type(value) is int for value in definition["native_area_properties"])
        and type(definition.get("entry_masks")) in (list, tuple)
        and all(type(value) is int for value in definition["entry_masks"])
        and type(row.get("native_current_area_properties", ())) in (list, tuple)
        and all(
            type(value) is int
            for value in row.get("native_current_area_properties", ())
        )
    )


_SOURCE_AREA_READ = _pure_area_recipient_read
_SOURCE_ACTOR_LOOKUP = native_actor
_SOURCE_DETACHED_LOOKUP = _summons.detached_actor
_SOURCE_CONSTRUCTION = _summons._construction


def _plain_actor_lookup(fight):
    """Only a plain roster probe may separate two reads of one area proof."""
    from .combat_retained_collections import OwnedMap
    from .combat_state import Fight

    if (
        _pure_area_recipient_read is not _SOURCE_AREA_READ
        or native_actor is not _SOURCE_ACTOR_LOOKUP
        or _summons.detached_actor is not _SOURCE_DETACHED_LOOKUP
        or _summons._construction is not _SOURCE_CONSTRUCTION
        or _SOURCE_CONSTRUCTION.get()
        or type(fight) is not Fight
        or Fight.__getattribute__ is not object.__getattribute__
        or "__getattr__" in Fight.__dict__
        or "actors" in Fight.__dict__
    ):
        return False
    actors = vars(fight).get("actors")
    if type(actors) is OwnedMap:
        for name in ("get", "__contains__", "__iter__", "__getattribute__"):
            if getattr(OwnedMap, name) is not getattr(dict, name) or name in vars(
                actors
            ):
                return False
    elif type(actors) is not dict:
        return False
    return all(type(key) is int for key in actors)


_PHASE_READ_PASS = object()
_PHASE_READ_SCOPES = ContextVar("ordinary_phase_read_scopes", default=())


def _native_phase_replay_source(events):
    # Resolve the exact cost class only after both modules finished importing.
    from .combat_cost_payment_events import (
        NativeCostPaymentEvents,
        _SOURCE_COST_REPLAY_SOURCE,
    )

    if type(events) not in (
        OrdinaryHealingEvents,
        OrdinaryDamageEvents,
        OrdinaryResourceLossEvents,
        OrdinaryArmorEvents,
        OrdinaryDisplacementEvents,
        NativeCostPaymentEvents,
    ):
        return False
    expected = (
        _SOURCE_COST_REPLAY_SOURCE
        if type(events) is NativeCostPaymentEvents
        else _SOURCE_ORDINARY_REPLAY_SOURCE
    )
    method = events._replay_source
    return (
        getattr(method, "__self__", None) is events
        and getattr(method, "__func__", None) is expected
    )


def _owns_phase_read_pass(events):
    from .combat_event_replay import NativeEventReplay

    if (
        not _native_phase_replay_source(events)
        or type(events.replay) is not NativeEventReplay
    ):
        return False
    current = events.replay._read_pass
    return (
        type(current) is dict
        and current.get("ordinary_phase_token") is _PHASE_READ_PASS
        and current.get("ordinary_phase_owner") is events
        and current.get("fight") is events.preview
        and current.get("retention") is events.retention
    )


def _ordinary_phase_facts(preview, *, authority=None):
    """Common roster facts only inside the existing certified read scope."""
    from .combat_ordinary_authority import (
        OrdinaryActorAuthority,
        _immutable_property_catalog,
    )
    from .combat_summon import RegisteredSummonAuthority
    from .combat_npc_spellbook import ordinary_npc_spellbook
    from .combat_summon_initialization import detached_actors

    for replay, scope in reversed(_PHASE_READ_SCOPES.get()):
        if (
            replay._read_pass is not scope
            or scope.get("ordinary_phase_token") is not _PHASE_READ_PASS
        ):
            continue
        owner = scope.get("ordinary_phase_owner")
        if (
            not _owns_phase_read_pass(owner)
            or owner.replay is not replay
            or owner.adapter is not scope.get("ordinary_phase_adapter")
            or replay.retention is not scope["retention"]
            or replay.retention.fight is not scope["fight"]
            or detached_actors(scope["fight"])
        ):
            scope.pop("ordinary_facts", None)
            continue
        provider = owner.adapter.actor_authority
        if type(provider) is RegisteredSummonAuthority:
            provider = provider.ordinary
        if (
            type(provider) is not OrdinaryActorAuthority
            or provider.catalog is not _immutable_property_catalog()
            or (
                provider.npc_spellbook is not None
                and provider.npc_spellbook is not ordinary_npc_spellbook
            )
        ):
            scope.pop("ordinary_facts", None)
            continue
        if authority is not None and provider is not authority:
            continue
        facts = scope.get("ordinary_facts")
        if facts is not None and facts["provider"] is not provider:
            scope.pop("ordinary_facts", None)
            facts = None
        if scope["fight"] is preview:
            if facts is None:
                facts = scope["ordinary_facts"] = {
                    "provider": provider,
                    "views": {},
                    "populations": {},
                }
            return facts
        if facts is not None and any(
            view is preview for view in facts["views"].values()
        ):
            return facts
    return None


def _fallback_phase_read_pass(events):
    """Suspend only our operation scopes, including opaque replay forwarders."""
    from contextlib import contextmanager, nullcontext

    owned_scopes = _PHASE_READ_SCOPES.get()
    if not owned_scopes:
        return nullcontext()

    @contextmanager
    def fallback():
        suspended = []
        visited = set()
        for replay, scope in owned_scopes:
            scope["view"] = None
            scope.pop("ordinary_facts", None)
            if id(replay) in visited:
                continue
            visited.add(id(replay))
            current = replay._read_pass
            if (
                type(current) is dict
                and current.get("ordinary_phase_token") is _PHASE_READ_PASS
            ):
                suspended.append((replay, current))
                replay._read_pass = None
        try:
            yield
        finally:
            for _, scope in owned_scopes:
                scope["view"] = None
                scope.pop("ordinary_facts", None)
            for replay, previous in reversed(suspended):
                previous["view"] = None
                previous.pop("ordinary_facts", None)
                replay._read_pass = previous

    return fallback()


def _phase_read_pass(events, invocation):
    """Broaden only the existing exact ordinary, registered delivery scope."""
    from contextlib import contextmanager, nullcontext
    from .combat_event_replay import NativeEventReplay
    from .combat_retained_runtime import NativeRetainedRuntime
    from .combat_ordinary_authority import (
        OrdinaryActorAuthority,
        _immutable_property_catalog,
    )
    from .combat_summon import RegisteredSummonAuthority
    from .combat_npc_spellbook import ordinary_npc_spellbook
    from .combat_summon_initialization import detached_actors

    from .combat_runtime_adapter import NativeServerRuntimeAdapter
    from .combat_state import Fight

    # Reject custom providers before reading their attributes or descriptors.
    if not (
        _native_phase_replay_source(events)
        and type(events.replay) is NativeEventReplay
        and type(events.retention) is NativeRetainedRuntime
        and type(events.adapter) is NativeServerRuntimeAdapter
        and type(events.preview) is Fight
    ):
        return _fallback_phase_read_pass(events)
    authority = events.adapter.actor_authority
    if type(authority) is RegisteredSummonAuthority:
        authority = authority.ordinary
    if not (
        events.replay.retention is events.retention
        and events.retention.fight is events.preview
        and type(authority) is OrdinaryActorAuthority
        and authority.catalog is _immutable_property_catalog()
        and (
            authority.npc_spellbook is None
            or authority.npc_spellbook is ordinary_npc_spellbook
        )
        and hasattr(events.preview, "native_global_pv_collections")
        and not detached_actors(events.preview)
    ):
        return _fallback_phase_read_pass(events)

    @contextmanager
    def scope():
        with events.replay.read_pass():
            current = events.replay._read_pass
            current["ordinary_phase_token"] = _PHASE_READ_PASS
            current["ordinary_phase_owner"] = events
            current["ordinary_phase_adapter"] = events.adapter
            token = _PHASE_READ_SCOPES.set(
                (*_PHASE_READ_SCOPES.get(), (events.replay, current))
            )
            try:
                yield
            finally:
                _PHASE_READ_SCOPES.reset(token)

    return scope()


class OrdinaryHealingEvents:
    def __init__(self, *, adapter, preview, plan, replay, retention):
        from .combat_ordinary_authority import OrdinaryActorAuthority

        from .combat_summon import ordinary_roster_authority

        if not ordinary_roster_authority(adapter.actor_authority):
            raise ValueError(
                "Ordinary native event production requires exact creation authority"
            )
        self.adapter, self.preview, self.plan, self.replay, self.retention = (
            adapter,
            preview,
            plan,
            replay,
            retention,
        )
        self.authority = NativeCloneAuthority(self.executable, self.conditions)

    def _replay_source(self, source, *, authority):
        return self.replay(source, authority=authority)

    def _event_delivery_replay(self):
        return self.replay

    def register_applied(self, effect, invocation, uid):
        self.retention.register_applied_stat(effect, invocation, uid)

    def death(self, actor_id, *, effect, invocation, uid, value):
        from .combat_death_events import deliver_owned_death

        definition = self.definition(effect, invocation)
        flags = effect["native_effect_flags"]
        parent = (
            None
            if invocation.native_trigger_context is None
            else invocation.native_trigger_context["uid"]
        )
        source = NativeEventSource(
            uid,
            invocation.reference,
            value,
            invocation.caster_id,
            actor_id,
            invocation.cell,
            (1013,),
            6,
            actor_id,
            parent,
            definition["event_suppresses_level_one"] or 5 in flags,
            6 in flags,
            False,
            True,
            cost_source=source_cost_descriptor(self.retention, invocation),
            **self.identifiers(effect, invocation),
        )
        return deliver_owned_death(
            self.preview,
            actor_id,
            source=source,
            replay=self._event_delivery_replay(),
            authority=self.authority,
            retention=self.retention,
            finisher_cleanup=self._queue_finisher_cleanup,
        )

    def area_death(self, area_id, *, effect, invocation, uid, value):
        """Wakemu local1033 policy for a lethally damaged HP-owning area.

        The native6197/1033 consumer is source-backed; the original server
        producer is absent. Deliver before Qq.b completes the actual PV, so
        existing native corpse guards remain unchanged.
        """
        from .combat_state_managers import registered_area_pv

        if (
            area_id != invocation.target_id
            or registered_area_pv(self.preview, area_id) is None
        ):
            raise ValueError("Area death requires its actual lethal Qq source")
        definition = self.definition(effect, invocation)
        flags = effect["native_effect_flags"]
        parent = (
            None
            if invocation.native_trigger_context is None
            else invocation.native_trigger_context["uid"]
        )
        source = NativeEventSource(
            uid,
            invocation.reference,
            value,
            invocation.caster_id,
            area_id,
            invocation.cell,
            (1033,),
            6,
            area_id,
            parent,
            definition["event_suppresses_level_one"] or 5 in flags,
            6 in flags,
            False,
            True,
            cost_source=source_cost_descriptor(self.retention, invocation),
            **self.identifiers(effect, invocation),
        )
        return self._replay_source(source, authority=self.authority)

    def _queue_finisher_cleanup(self, source):
        pending = getattr(self, "_pending_finisher_cleanup", None)
        if pending is None:
            pending = {}
            self._pending_finisher_cleanup = pending
        pending.setdefault(source.uid, []).append(source)

    def _finish_finisher_cleanup(self, uid):
        from .combat_finisher_events import finish_owned_finisher

        pending = getattr(self, "_pending_finisher_cleanup", {})
        for source in pending.pop(uid, ()):
            packets = self.retention.packets
            start = len(packets)
            finish_owned_finisher(
                source, replay=self._event_delivery_replay(), authority=self.authority
            )
            cleanup = packets[start:]
            del packets[start:]
            # The native death action reads PI after lethal damage. Preserve
            # the evaluated cleanup bytes until that action has been emitted.
            queued = getattr(self.preview, "native_finisher_after_death_packets", {})
            key = str(source.target_id)
            queued[key] = list(queued.get(key, ())) + [
                [opcode, payload.hex()] for opcode, payload in cleanup
            ]
            self.preview.native_finisher_after_death_packets = queued

    def executable(self, effect, invocation, source):
        from .combat_external_read_pass import external_read_pass
        from .combat_event_replay import NativeEventReplay
        from contextlib import nullcontext

        callback_boundary = (
            self.replay._callback_read_boundary
            if type(self.replay) is NativeEventReplay
            else nullcontext
        )

        # The replay suspends its caller scope before invoking this consumer.
        # Start a fresh native read scope; opaque callbacks keep the old path.
        with external_read_pass(
            self.preview, self.replay, self.authority, self.retention
        ):
            from .combat_state_managers import registered_area_pv
            from .combat_area_authority import area_guards
            from .combat_summon import authority_without_summon_counts

            def require_area(identity):
                with callback_boundary():
                    area = registered_area_pv(self.preview, identity)
                if area is None:
                    raise ValueError("Native clone PV absent from preview")
                return area

            if effect["effect_class"] == 400:
                # eXE.bcd() is always true: both native corpse gates are bypassed.
                for identity in (invocation.caster_id, invocation.target_id):
                    if identity is not None and identity not in self.preview.actors:
                        require_area(identity)
                return True
            from .combat_ordinary_death import (
                corpse_gate_bypassed,
            )

            for identity in (invocation.caster_id, invocation.target_id):
                if identity is None:
                    continue
                from .combat_native_actor_lookup import native_actor

                actor = native_actor(self.preview, identity)
                if actor is None:
                    require_area(identity)
                    continue  # PV exists; fighter HP/death authority does not apply.
                authority = (
                    self.adapter.retained_source_actor(self.preview, actor, invocation)
                    if identity == invocation.caster_id
                    and getattr(actor, "pve_withdrawn", False)
                    else authority_without_summon_counts(
                        self.adapter.actor_authority, self.preview, actor
                    )
                )
                if (
                    type(authority.targeting.get("baG")) is not bool
                    or type(authority.targeting.get("baK")) is not bool
                ):
                    raise ValueError(
                        "Native clone corpse/wrapped guards are not ordinary"
                    )
            # eZR.i tests the retained ORIGINAL target's baG before I(source).
            with callback_boundary():
                row = self.preview.native_owned_group_effects.get(invocation.base_uid)
            if row is None:
                raise ValueError("Missing original native listener for clone guard")
            original_target = row["invocation"]["target_id"]
            if original_target is not None:
                actor = native_actor(self.preview, original_target)
                if actor is None:
                    require_area(original_target)
                    with callback_boundary():
                        original_guards = area_guards(self.preview, original_target)
                    if original_guards["baG"]:
                        return corpse_gate_bypassed(
                            effect, fight=self.preview, invocation=invocation
                        )
                    return True
                authority = authority_without_summon_counts(
                    self.adapter.actor_authority, self.preview, actor
                )
                if type(authority.targeting.get("baG")) is not bool:
                    raise ValueError("Unknown original listener native corpse guard")
                if authority.targeting["baG"]:
                    if not corpse_gate_bypassed(
                        effect, fight=self.preview, invocation=invocation
                    ):
                        return False
            return True

    def conditions(self, effect, invocation, source):
        # eZR.I rebinds criterion actors but eKc reads this.bbc (the retained
        # listener), not those arguments or its rIV triggering source.
        row = self.preview.native_owned_group_effects.get(invocation.base_uid)
        if (
            row is None
            or not {"target_id", "caster_id"} <= row.get("invocation", {}).keys()
        ):
            raise ValueError("Missing original native listener target for criteria")
        return self.adapter.condition(
            self.preview,
            self.plan,
            effect,
            invocation,
            native_original_target_id=row["invocation"]["target_id"],
            native_original_caster_id=row["invocation"]["caster_id"],
        )

    def definition(self, effect, invocation):
        return self.retention.definition(effect, invocation)

    def identifiers(self, effect, invocation):
        from .combat_trigger_identifiers import source_identifiers

        return source_identifiers(self.retention, effect, invocation)

    def phase(
        self,
        effect,
        invocation,
        *,
        uid,
        value,
        channel,
        _event_ids=None,
        final_modifier=None,
        runner_modifier=None,
        _nullable_target=False,
        _execution_blocked=None,
        _execution_status=None,
        _cost_source=None,
    ):
        if channel not in (1, 2, 3, 4):
            raise ValueError("Unknown native healing lifecycle phase")
        if (
            _event_ids is None
            and effect["effect_class"] != 24
            and effect["effect_class"] not in HEALING_ELEMENT_EVENT_IDS
        ):
            raise ValueError("Native source is not eXs")
        from .combat_state_managers import registered_area_pv

        def verify_recipient(identity, *, retained_source=False, checked_area=False):
            actor = native_actor(self.preview, identity)
            if actor is not None:
                if (
                    retained_source
                    and identity == invocation.caster_id
                    and getattr(actor, "pve_withdrawn", False)
                ):
                    # Qe.L still forwards the attested source-local event to Qf.
                    # This does not grant active casting/targeting authority.
                    self.adapter.retained_source_actor(self.preview, actor, invocation)
                    return actor
                # eGj forwards local events to its own Qf, including summons.
                # The registered authority validates current controller, master,
                # carry relations and snapshots; never redirect to the master.
                from .combat_summon import verify_event_recipient

                verify_event_recipient(
                    self.adapter.actor_authority, self.preview, actor
                )
                return actor
            # Qe.L delivers through PV.a; faV/Qq forwards to its actual Qf.
            # Explicit generic state/stat events may address a registered area.
            # Healing/eXs still requires a fighter and its characteristics.
            from contextlib import nullcontext

            guarded_area = (
                _owns_phase_read_pass(self)
                and not checked_area
                and not _pure_area_recipient_read(self.preview, identity)
            )
            boundary = (
                self.replay._callback_read_boundary() if guarded_area else nullcontext()
            )
            with boundary:
                manager = registered_area_pv(self.preview, identity)
                if (
                    manager is None
                    or getattr(manager, "native_is_area", False) is not True
                ):
                    raise ValueError(
                        f"Ordinary event recipient absent: identity={identity}, phase={channel}, family={effect['effect_class']}"
                    )
                return manager

        for identity in (invocation.caster_id, invocation.target_id):
            if identity is None and _nullable_target:
                continue
            actor = native_actor(self.preview, identity)
            if (
                identity == invocation.caster_id
                and actor is not None
                and getattr(actor, "pve_withdrawn", False)
            ):
                # Validate the retained source descriptor without promoting
                # it to active actor authority; local delivery reattests the source.
                self.adapter.retained_source_actor(self.preview, actor, invocation)
                continue
            verify_recipient(identity)
        definition = self.definition(effect, invocation)
        suppressed = definition.get("event_suppresses_level_one")
        if type(suppressed) is not bool:
            raise ValueError("Native PK.aZB metadata required")
        # Qe.aWr clears bfQ; ordinary registry eXs fresh prototypes have bfQ=false.
        # This path exposes no mutator of a source running effect's bfQ/bfA.
        flags = effect["native_effect_flags"]
        # eXs.bbw returns shared EMPTY BitSet for sdQ(undead), even flag33.
        undead = (
            _event_ids is None
            and invocation.target_id in self.preview.actors
            and 20
            in self.adapter.actor_authority.properties(
                self.preview, self.preview.actors[invocation.target_id]
            )
        )
        if _event_ids is None and effect["effect_class"] == 24:
            from .combat_life_steal import life_steal_event_ids

            _event_ids = (
                ()
                if undead
                else tuple(
                    sorted(
                        set(life_steal_event_ids(self.retention, invocation))
                        | set(effect["target_masks"][6] or ())
                    )
                )
            )
        event_ids = (
            _event_ids
            if _event_ids is not None
            else (
                ()
                if undead
                else tuple(
                    sorted(
                        {
                            0,
                            1,
                            HEALING_ELEMENT_EVENT_IDS[effect["effect_class"]],
                            *(effect["target_masks"][6] or ()),
                        }
                    )
                )
            )
        )
        parent = (
            None
            if invocation.native_trigger_context is None
            else invocation.native_trigger_context["uid"]
        )
        base = NativeEventSource(
            uid,
            invocation.reference,
            value,
            invocation.caster_id,
            invocation.target_id,
            invocation.cell,
            event_ids,
            channel,
            (
                invocation.target_id
                if invocation.target_id is not None
                else invocation.caster_id
            ),
            parent,
            suppressed or 5 in flags,
            6 in flags,
            False,
            True,
            final_modifier=final_modifier,
            runner_modifier=runner_modifier,
            native_execution_blocked=_execution_blocked,
            native_execution_status=_execution_status,
            cost_source=(
                source_cost_descriptor(self.retention, invocation)
                if _cost_source is None
                else _cost_source
            ),
            **self.identifiers(effect, invocation),
        )
        base.validate()
        # Qe.L routes caster first (reversed), target second; same actor receives both.
        sources = []
        if invocation.caster_id is not None:
            sources.append(
                replace(
                    base, channel=channel * 10, manager_actor_id=invocation.caster_id
                )
            )
        if invocation.target_id is not None:
            sources.append(base)

        def deliver():
            outcomes = []
            for source in sources:
                recipient = verify_recipient(
                    source.manager_actor_id,
                    retained_source=source.channel == channel * 10,
                )
                if getattr(recipient, "native_is_area", False):
                    from contextlib import nullcontext

                    boundary = (
                        self.replay._callback_read_boundary()
                        if _owns_phase_read_pass(self)
                        else nullcontext()
                    )
                    with boundary:
                        # Area row/definition lookups and Qq callbacks can run hooks.
                        # Do not carry a fighter delivery view across this boundary.
                        if _owns_phase_read_pass(self):
                            self.replay.invalidate_read_pass()
                        # Keep the actual Qq object across reactions that unregister it.
                        from .combat_state_managers import retained_area_pv_row

                        area_row = retained_area_pv_row(
                            self.preview, source.manager_actor_id
                        )
                        if recipient.native_running_effect_manager:
                            outcomes.append(
                                self._replay_source(source, authority=self.authority)
                            )
                        if source.channel == 1:
                            callbacks = getattr(self.retention, "area_events", None)
                            from .combat_effect_area import native_effect_areas

                            area_definition = native_effect_areas()[
                                str(area_row["reference"])
                            ]
                            masks = (
                                set(recipient.native_entry_masks)
                                | set(area_definition.get("exit_masks", ()))
                                | set(area_row.get("native_removal_masks", ()))
                            )
                            if callbacks is None and masks.intersection(event_ids):
                                raise ValueError(
                                    "Missing native area lifecycle callback authority"
                                )
                            if callbacks is not None:
                                guarded_callback = _owns_phase_read_pass(self)
                                if guarded_callback:
                                    self.replay.invalidate_read_pass()
                                try:
                                    outcomes.extend(
                                        callbacks.running_source(
                                            effect,
                                            invocation,
                                            uid=uid,
                                            value=value,
                                            channel=1,
                                            source=source,
                                            area_row=area_row,
                                            qf_delivered=True,
                                        )
                                    )
                                finally:
                                    if guarded_callback:
                                        self.replay.invalidate_read_pass()
                        if _owns_phase_read_pass(self):
                            self.replay.invalidate_read_pass()
                        continue  # Actual null bax skips Qf, never its own Qq callbacks.
                outcomes.append(self._replay_source(source, authority=self.authority))
            # eZR.L invokes PN.bab().m(caster) AFTER local deliveries. Determine whether
            # any complete tracked manager can observe it before requiring roster order.
            global_channel = channel * 10 + 1
            from .combat_summon_initialization import detached_actor

            construction = detached_actor(self.preview, invocation.caster_id)
            if construction is not None:
                # Actual fresh eZQ/PO.bab().m: constructor's beg contains SELF.
                # Do not substitute fcb's battle-wide registered PV iterator.
                verify_recipient(construction.id)
                outcomes.append(
                    self._replay_source(
                        replace(
                            base,
                            channel=global_channel,
                            manager_actor_id=construction.id,
                        ),
                        authority=self.authority,
                    )
                )
                return tuple(outcomes)
            if hasattr(self.preview, "native_global_pv_collections"):
                from .combat_global_pv_collections import global_pv_iterator
                from .combat_event_replay import NativeEventReplay
                from .combat_retained_runtime import NativeRetainedRuntime
                from .combat_ordinary_authority import (
                    OrdinaryActorAuthority,
                    _immutable_property_catalog,
                )
                from .combat_summon import RegisteredSummonAuthority
                from .combat_npc_spellbook import ordinary_npc_spellbook
                from contextlib import nullcontext

                authority = self.adapter.actor_authority
                if type(authority) is RegisteredSummonAuthority:
                    authority = authority.ordinary
                pure_reads = (
                    _native_phase_replay_source(self)
                    and type(self.replay) is NativeEventReplay
                    and type(self.replay.retention) is NativeRetainedRuntime
                    and type(authority) is OrdinaryActorAuthority
                    and authority.catalog is _immutable_property_catalog()
                    and (
                        authority.npc_spellbook is None
                        or authority.npc_spellbook is ordinary_npc_spellbook
                    )
                )
                read_pass = (
                    self.replay.read_pass()
                    if pure_reads and not _owns_phase_read_pass(self)
                    else nullcontext()
                )

                # Native m(caster) constructs its iterator after local delivery.
                # Visit every eligible PV, not a cached set of matching listeners:
                # earlier reactions can register subscriptions on later managers.
                with read_pass:
                    for identity in global_pv_iterator(
                        self.preview, caster_id=invocation.caster_id
                    ):
                        # Anchored/custom PV lookups can refresh geometry or run
                        # callbacks. Plain nonanchored area queries are read-only;
                        # replay still invalidates before any selected activation.
                        pure_area = (
                            pure_reads
                            and identity not in self.preview.actors
                            and _pure_area_recipient_read(self.preview, identity)
                        )
                        # The next lookup still resolves the live recipient.
                        # Pass only this proof, never a manager or a result
                        # across another recipient, source or callback.
                        checked_area = pure_area and _plain_actor_lookup(self.preview)
                        if (
                            pure_reads
                            and identity not in self.preview.actors
                            and not pure_area
                        ):
                            self.replay.invalidate_read_pass()
                        recipient = verify_recipient(
                            identity, checked_area=checked_area
                        )
                        if (
                            getattr(recipient, "native_is_area", False)
                            and not recipient.native_running_effect_manager
                        ):
                            continue  # Qq forwards to its actual nullable Qf.
                        outcomes.append(
                            self._replay_source(
                                replace(
                                    base,
                                    channel=global_channel,
                                    manager_actor_id=identity,
                                ),
                                authority=self.authority,
                            )
                        )
                        if (
                            pure_reads
                            and getattr(recipient, "native_is_area", False)
                            and not pure_area
                        ):
                            self.replay.invalidate_read_pass()
                return tuple(outcomes)
            relevant = set()
            for entry in self.retention.view().entries:
                row = self.preview.native_owned_group_effects.get(entry.uid)
                if row is None:
                    continue
                meta = self.retention.metadata["effects"][str(entry.generic_effect)]
                if not meta["event_global_subscription"]:
                    continue
                if subscription_selection(
                    masks=row["native_subscription_masks"],
                    event_ids=event_ids,
                    channel=global_channel,
                    global_subscription=True,
                    reversed_subscription=meta["event_reverse_subscription"],
                    flags=row["native_effect_flags"],
                    source_present=True,
                    source_suppresses_level_one=base.suppresses_level_one,
                    source_suppresses_all=base.suppresses_all,
                    source_suppressed=False,
                    source_is_self=uid == entry.uid,
                    source_parent_is_self=parent == entry.uid,
                ):
                    relevant.add(entry.manager_id)
            if len(relevant) > 1:
                if any(identity not in self.preview.actors for identity in relevant):
                    raise ValueError(
                        "Global native event requires audited fighter/area iterator order"
                    )
                order = getattr(self.preview, "native_event_actor_order", None)
                if (
                    not isinstance(order, tuple)
                    or len(order) != len(set(order))
                    or set(order) != set(self.preview.actors)
                ):
                    raise ValueError(
                        "Global native event requires audited fcb.m actor iterator order"
                    )
                relevant = [identity for identity in order if identity in relevant]
            for identity in relevant:
                recipient = verify_recipient(identity)
                if (
                    getattr(recipient, "native_is_area", False)
                    and not recipient.native_running_effect_manager
                ):
                    raise ValueError("Global listener belongs to a native null-Qf area")
                outcomes.append(
                    self._replay_source(
                        replace(
                            base, channel=global_channel, manager_actor_id=identity
                        ),
                        authority=self.authority,
                    )
                )
            return tuple(outcomes)

        with _phase_read_pass(self, invocation):
            outcomes = deliver()
        if channel == 3:
            # Cleanup may mutate managers; it never inherits the delivery view.
            self._finish_finisher_cleanup(uid)
        return outcomes


class OrdinaryDamageEvents(OrdinaryHealingEvents):
    @classmethod
    def from_healing(cls, healing):
        return cls(
            adapter=healing.adapter,
            preview=healing.preview,
            plan=healing.plan,
            replay=healing.replay,
            retention=healing.retention,
        )

    def phase(
        self,
        effect,
        invocation,
        *,
        uid,
        value,
        channel,
        blocked,
        localization,
        final_modifier=None,
        runner_modifier=None,
    ):
        from .combat_damage_events import damage_event_ids
        from .combat_ordinary_authority import (
            ordinary_container_type,
            native_facing,
            native_damage_target,
        )

        # fOF uses actual Sl.o even when definition arithmetic localization is disabled.
        target = native_damage_target(self.preview, invocation.target_id)
        if target is None:
            raise ValueError("Missing native eXt actor or fbd PV event target")
        from .combat_native_actor_lookup import native_actor, detached_authority

        from .combat_damage_source import native_damage_source

        caster = native_damage_source(self.preview, invocation.caster_id)
        actual_location = native_facing(caster, target)
        from .combat_area_damage_guard import area_damage_has_no_resources

        calculation_skipped = area_damage_has_no_resources(
            self.preview, invocation.target_id
        )
        events = damage_event_ids(
            effect,
            container_type=ordinary_container_type(self.preview, self.plan, invocation),
            phase=channel,
            blocked=blocked,
            localization=actual_location,
            # Detached initial children receive eZQ/PO, not eVw. eXt's
            # blocked2233 branch tests the real PN type, even with a battle
            # preview available around that independent constructor context.
            context_is_native_fight=detached_authority(self.preview, caster) is None,
            calculation_skipped=calculation_skipped,
        )
        return super().phase(
            effect,
            invocation,
            uid=uid,
            value=value,
            channel=channel,
            _event_ids=events,
            final_modifier=final_modifier,
            runner_modifier=runner_modifier,
            _execution_blocked=False if channel == 1 else blocked,
        )


class OrdinaryResourceLossEvents(OrdinaryHealingEvents):
    """eWR/eVZ characteristic masks; no elemental healing events."""

    synthetic_authority = None

    def definition(self, effect, invocation):
        if self.synthetic_authority is None:
            return self.retention.definition(effect, invocation)
        from .combat_collision_source import NativeCollisionSourceAuthority

        if type(self.synthetic_authority) is not NativeCollisionSourceAuthority:
            raise ValueError("Unverified native synthetic lifecycle authority")
        return self.synthetic_authority.definition(effect, invocation)

    def identifiers(self, effect, invocation):
        from .combat_trigger_identifiers import source_identifiers

        return source_identifiers(
            self.retention,
            effect,
            invocation,
            synthetic_authority=self.synthetic_authority,
        )

    @classmethod
    def from_healing(cls, healing):
        return cls(
            adapter=healing.adapter,
            preview=healing.preview,
            plan=healing.plan,
            replay=healing.replay,
            retention=healing.retention,
        )

    def events(self, effect, channel, plan, invocation=None):
        from .combat_resource_loss import resource_loss_event_ids

        stat = {48: 3, 55: 2}[effect["effect_class"]]
        extra = tuple(effect["target_masks"][6] or ())
        if self.synthetic_authority is not None:
            extra += self.synthetic_authority.runtime_events(effect, invocation)
        if plan is None:
            if channel != 1:
                raise ValueError("Native eVZ calculation required after L1")
            return tuple(sorted({0, 79 if stat == 3 else 77, *extra}))
        return resource_loss_event_ids(
            stat_id=stat, phase=channel, plan=plan, extra_event_ids=extra
        )

    def source(self, effect, invocation, *, uid, value, channel, plan):
        from .combat_trigger_identifiers import source_identifiers

        definition = self.definition(effect, invocation)
        suppressed = definition.get("event_suppresses_level_one")
        if type(suppressed) is not bool:
            raise ValueError("Native eVZ source suppression metadata required")
        flags = effect["native_effect_flags"]
        source = NativeEventSource(
            uid,
            invocation.reference,
            value,
            invocation.caster_id,
            invocation.target_id,
            invocation.cell,
            self.events(effect, channel, plan, invocation),
            channel,
            invocation.target_id,
            (
                None
                if invocation.native_trigger_context is None
                else invocation.native_trigger_context["uid"]
            ),
            suppressed or 5 in flags,
            6 in flags,
            False,
            True,
            cost_source=source_cost_descriptor(self.retention, invocation),
            **self.identifiers(effect, invocation),
        )
        source.validate()
        return source

    def phase(
        self, effect, invocation, *, uid, value, channel, plan, runner_modifier=None
    ):
        return super().phase(
            effect,
            invocation,
            uid=uid,
            value=value,
            channel=channel,
            _event_ids=self.events(effect, channel, plan, invocation),
            runner_modifier=runner_modifier,
        )


class OrdinaryArmorEvents(OrdinaryDamageEvents):
    """eWx inherits eWQ.bbx for ARMOR, even when PK.aZO is empty."""

    def phase(
        self,
        effect,
        invocation,
        *,
        uid,
        value,
        channel,
        final_modifier=None,
        runner_modifier=None,
    ):
        from .combat_current_stat_consumer import current_stat_source_events

        if effect["effect_class"] != 1013:
            raise ValueError("Native armor source requires eWx")
        events = current_stat_source_events(effect, runner="eWx")
        if channel == 1 and value == 0 and 2235 not in (effect["target_masks"][6] or ()):
            from .combat_armor import player_armor_full

            # Wakemu policy: an already full player cannot gain armor. eWW.bbH
            # would skip L3/L4, leaving temporary L1 modifiers on the fighters.
            # Keep event 0 and all explicit PK.aZO events, including 2235.
            target = native_actor(self.preview, invocation.target_id)
            if (
                target is not None
                and self.adapter.actor_authority(self.preview, target).is_player
                and player_armor_full(target, effect, invocation.level)
            ):
                events.discard(2235)
        return OrdinaryHealingEvents.phase(
            self,
            effect,
            invocation,
            uid=uid,
            value=value,
            channel=channel,
            _event_ids=tuple(sorted(events)),
            final_modifier=final_modifier,
            runner_modifier=runner_modifier,
        )


class OrdinaryDisplacementEvents(OrdinaryDamageEvents):
    """Qe.L routes original running caster/target, not the displaced substitute."""

    def phase(self, effect, invocation, *, uid, value, channel):
        from .combat_displacement_events import displacement_event_ids

        return OrdinaryHealingEvents.phase(
            self,
            effect,
            invocation,
            uid=uid,
            value=value,
            channel=channel,
            _event_ids=displacement_event_ids(effect),
            _nullable_target=True,
        )

    def displacement_completed(self, effect, invocation, *, uid, value, moved):
        """Do not invent events in addition to native displacement reactions.

        Original caster listener 416001 observes eVi phase3 and executes
        null runner416114, whose published emission mask contains2128.
        Shared cast boundaries now install that listener before the roots.
        The former synthetic2128 fallback duplicated its actual delivery.
        """
        return ()


_SOURCE_ORDINARY_REPLAY_SOURCE = OrdinaryHealingEvents._replay_source


_FACTORY_EVENT_TYPES = (
    OrdinaryHealingEvents,
    OrdinaryDamageEvents,
    OrdinaryResourceLossEvents,
    OrdinaryArmorEvents,
    OrdinaryDisplacementEvents,
)
_FACTORY_EVENT_EXECUTABLE = OrdinaryHealingEvents.executable
_FACTORY_EVENT_CONDITIONS = OrdinaryHealingEvents.conditions


def bind_factory_event_authority(events):
    """Make the native factory-owned lifecycle authority a non-owning edge.

    Directly constructed/custom authorities keep their original strong methods.
    Public reads still resolve the exact bound methods and stable authority.
    """
    from types import MethodType
    from .combat_runtime_backrefs import FactoryMethod
    from .combat_cost_payment_events import NativeCostPaymentEvents
    from .combat_breeze_payment_events import NativeBreezePaymentEvents

    if type(events) not in (
        *_FACTORY_EVENT_TYPES,
        NativeCostPaymentEvents,
        NativeBreezePaymentEvents,
    ):
        return events
    authority = events.authority
    if type(authority) is not NativeCloneAuthority:
        return events
    executable, condition = authority.executable, authority.condition_context
    if not (
        type(executable) is MethodType
        and executable.__self__ is events
        and executable.__func__ is _FACTORY_EVENT_EXECUTABLE
        and type(condition) is MethodType
        and condition.__self__ is events
        and condition.__func__ is _FACTORY_EVENT_CONDITIONS
    ):
        return events
    object.__setattr__(authority, "executable", FactoryMethod(executable))
    object.__setattr__(authority, "condition_context", FactoryMethod(condition))
    return events
