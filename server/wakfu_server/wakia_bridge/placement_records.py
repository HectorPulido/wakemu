"""Warm published NPC records and walk surfaces after placement delivery."""
from functools import partial
from itertools import islice
from time import monotonic

from wakfu_server.combat_background_work import BackgroundWork

# Separate from turn workers so an optional read cannot claim their last slot.
_WORK = BackgroundWork(max_jobs=3, max_workers=1)
_MAX_BOOKS = 6
_MAX_SPELLS = 20
_MAX_TRIGGERS = 4
_MAX_EFFECTS = 96
_MAX_STATES = 16
_MAX_BREEDS = 8


def schedule(fight, monsters):
    """Detach a confirmed roster and publication key, never live actors."""
    if fight.phase != "placement":
        return
    books = {}
    walking = False
    for identity, row in islice(monsters.items(), 32):
        actor = fight.actors.get(identity)
        if actor is None or actor.controlled or row.get("id") != identity:
            continue
        ref, level = row.get("ref"), actor.effective_level
        if type(ref) is int and type(level) is int and ref > 0 and 0 < level <= 32767:
            books[ref, level] = None
            if getattr(actor, "physical_radius", None) == 0 and actor.max_mp > 0:
                walking = True
            if len(books) == _MAX_BOOKS:
                break
    if books:
        roster = tuple(books)
        until = monotonic() + 0.75
        provenance = getattr(fight, "native_qi_surface_provenance", None)
        key = tuple(sorted(roster))
        if walking and isinstance(provenance, dict):
            map_id, source = provenance.get("map_id"), provenance.get("source_sha256")
            if (
                type(map_id) is int
                and map_id > 0
                and type(source) is str
                and len(source) == 64
            ):
                operation = partial(_prepare_walking, roster, until, map_id, source)
                return _WORK.submit((key, map_id, source), operation)
        return _WORK.submit(key, partial(_prepare, roster, until))


def _prepare_walking(books, until, map_id, source):
    _prepare(books, until)
    # A roster marker can outlive or span several maps. Use the native
    # single-flight and revision-aware LRU even for an already warm roster.
    if monotonic() < until:
        from wakfu_server.combat_qi_surface_catalog import native_qi_surface_provenance
        from wakfu_server.combat_sn_path import NativeSnColumns

        if native_qi_surface_provenance(map_id)["source_sha256"] == source:
            NativeSnColumns.from_published(map_id)
            if monotonic() < until:
                from wakfu_server.combat_native_los_ray import prewarm_topology

                prewarm_topology(map_id)


def _collect(
    books,
    roots,
    *,
    profiles,
    effect_rows,
    state_rows,
    area,
    summons=None,
    triggered=None,
    prior=None
):
    """Follow only fixed references. No conditions, target resolution or RNG."""
    effects, states, breeds, state_effects = prior or ({}, {}, {}, {})
    installed = set(states)
    pending = dict.fromkeys(islice(roots, _MAX_EFFECTS - len(effects)))

    def add(refs, target, limit):
        for ref in islice(refs, max(0, limit - len(target))):
            if type(ref) is int and 0 < ref < 2**31:
                target[ref] = None

    def innate(ref, *, summoned=False):
        profile = summons.get(str(ref)) if summoned and summons else None
        if profile is None:
            profile = profiles.get(str(ref), {})
        triples = profile.get("initial_state_triples", ())
        add(triples[: 3 * _MAX_STATES : 3], states, _MAX_STATES)

    for ref, _ in books:
        innate(ref)
    # A summon can install a state whose effect group contains a triggered
    # spell. Stop at that child even if it points to another effect group.
    for _ in range(5):
        fresh = tuple(ref for ref in states if ref not in installed)
        for state in state_rows(fresh):
            add(state["effect_ids"], pending, _MAX_EFFECTS - len(effects))
            add(state["effect_ids"], state_effects, _MAX_EFFECTS)
        installed.update(fresh)
        for ref in effects:
            pending.pop(ref, None)
        if not pending:
            break
        current, pending = pending, {}
        effects.update(current)
        # Published batches yield records in requested order. Classifying a
        # state follows its children in shared.state_effects, a separate
        # collection from the NPC runtime, even for identical references.
        for parent, effect in zip(current, effect_rows(current)):
            available = _MAX_EFFECTS - len(effects) - len(pending)
            for child in islice(effect.get("children", ()), available):
                if (
                    type(child) is not int
                    or not 0 < child < 2**31
                    or child in effects
                ):
                    continue
                pending[child] = None
                if parent in state_effects and len(state_effects) < _MAX_EFFECTS:
                    state_effects[child] = None
            params = effect.get("parameters", ())
            if len(params) < 2 or params[1] != 0:
                continue
            ref = params[0]
            if not (type(ref) in (int, float) and 0 < ref <= 32767 and ref == int(ref)):
                continue
            ref = int(ref)
            family = effect["effect_class"]
            if family == 304:
                add((ref,), states, _MAX_STATES)
            elif family == 307:
                if ref not in breeds and len(breeds) < _MAX_BREEDS:
                    breeds[ref] = None
                    innate(ref, summoned=True)
            elif family == 426 and triggered is not None and len(params) % 2 == 0:
                add((ref,), triggered, _MAX_TRIGGERS)
            else:
                add(area(family, ref), pending, _MAX_EFFECTS - len(effects))
    return effects, states, breeds, state_effects


def _fixed_roots(records, effects):
    """The triggered caster's grade is unknown. Only warm invariant roots."""
    try:
        records = tuple(islice(records, _MAX_TRIGGERS))
    except ValueError:
        # An optional trigger may lack a positive-grade casting table.
        # Keep the original hints and leave validation to the native cast.
        return {}
    extra = {}
    for record in records:
        levels = record.get("levels") if isinstance(record, dict) else None
        if not isinstance(levels, list) or not 0 < len(levels) <= 256:
            continue
        if not all(isinstance(row, list) and len(row) >= 3 for row in levels):
            continue
        roots = levels[0][2]
        if not isinstance(roots, list) or not 0 < len(roots) <= _MAX_EFFECTS:
            continue
        if not all(row[2] == roots for row in levels):
            continue
        for ref in roots:
            if len(effects) + len(extra) >= _MAX_EFFECTS:
                return extra
            if type(ref) is int and 0 < ref < 2**31 and ref not in effects:
                extra[ref] = None
    return extra


def schedule_births(before, after):
    """Pass only the new NPCs' actual spell IDs and grades to the reader."""
    spells = {}
    for identity in after.actors:
        if identity in before.actors:
            continue
        actor = after.actors[identity]
        book = getattr(actor, "native_summon_action_book", None)
        if (
            actor.controlled
            or actor.hp <= 0
            or not isinstance(book, dict)
            or book.get("producer") != "big.new_bje.bz.aQc.bPD"
        ):
            continue
        for row in islice(book["actions"], _MAX_SPELLS):
            spell, grade = row["reference"], row["level"]
            if (
                type(spell) is int
                and type(grade) is int
                and spell > 0
                and 0 < grade <= 32767
            ):
                spells[spell, grade] = None
            if len(spells) == _MAX_SPELLS:
                break
        if len(spells) == _MAX_SPELLS:
            break
    if spells:
        hints = tuple(sorted(spells))
        return _WORK.submit(
            ("birth", hints), partial(_prepare, (), monotonic() + 0.2, hints)
        )


def schedule_opening(fight):
    """Ready installs player listeners and active areas outside the NPC books."""
    if fight.phase != "active" or fight.turn_id != 1:
        return
    groups, areas = set(), set()
    for row in islice(fight.native_owned_group_effects.values(), _MAX_EFFECTS):
        masks = row.get("native_subscription_masks")
        if not masks or not any(mask and 1001 in mask for mask in masks):
            continue
        ref = row["invocation"]["reference"]
        if type(ref) is int and 0 < ref < 2**31:
            groups.add(ref)
        if len(groups) == 24:
            break
    for row in islice(getattr(fight, "native_effect_areas", {}).values(), 8):
        ref = row.get("reference")
        if type(ref) is int and 0 < ref < 2**31:
            areas.add(ref)
    if groups or areas:
        hints = tuple(sorted(groups)), tuple(sorted(areas))
        return _WORK.submit(
            ("opening", hints), partial(_prepare, (), monotonic() + 0.2, opening=hints)
        )


def _prepare(books, until, newborn=(), *, opening=None):
    if monotonic() >= until:
        return
    if not newborn and not opening:
        from .sdk import try_warm_initial_entry

        try_warm_initial_entry()
    from wakfu_server import monsters
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_ai_capability_projection import (
        forest_prepared,
        mark_forest_prepared,
    )
    from wakfu_server.combat_casting_context import casting_root_catalog
    from wakfu_server.combat_delivery_owners import owner_catalog
    from wakfu_server.combat_direct_target import native_direct_target_policies
    from wakfu_server.combat_effect_area import native_effect_areas
    from wakfu_server.combat_event_replay import _prefetch_replay_bytes
    from wakfu_server.combat_native_spell_casting import (
        catalog,
        selected_casting_projection,
    )
    from wakfu_server.combat_npc_attack import npc_runtime_catalog, npc_spell_catalog
    from wakfu_server.combat_published_catalogs import (
        prefetch_static_scalars,
        static_catalog_descriptor,
    )
    from wakfu_server.combat_retained_runtime import native_retained_metadata
    from wakfu_server.combat_summon_initial_states import native_initial_states
    from wakfu_server.combat_trigger_identifiers import zone_trigger_policies
    from wakfu_server.native_cache_fill_batch import verified_cache_fill_scope

    if monotonic() >= until:
        return
    casting = catalog()
    pin = static_catalog_descriptor(casting)
    if not pin or pin["revision"] == "0" * 64:
        return
    key = ("placement_bytes", pin["revision"], books, newborn, opening)
    if forest_prepared(key):
        return

    def current(source):
        descriptor = static_catalog_descriptor(source)
        return (
            descriptor
            and descriptor["revision"] == pin["revision"]
            and monotonic() < until
        )

    def warm(source, refs):
        if refs and current(source):
            _prefetch_replay_bytes(source, map(str, refs))

    def rows(source, refs):
        if refs and current(source):
            for _, row in source._batch_items(tuple(map(str, refs))):
                yield row

    # World startup owns these documents. A private reader must never cause
    # a whole document to load just to look ahead for a possible area.
    owners = owner_catalog()["effects"] if owner_catalog.cache_info().currsize else {}
    areas = native_effect_areas() if native_effect_areas.cache_info().currsize else {}
    summons = (
        native_initial_states() if native_initial_states.cache_info().currsize else {}
    )

    def area(family, ref):
        if owners.get(str(family), {}).get("runner") in (
            "eYQ",
            "eYS",
            "eYU",
            "eYJ",
            "eYW",
        ):
            return areas.get(str(ref), {}).get("effect_ids", ())
        return ()

    compiled = npc_runtime_catalog(imported=True)
    if opening:
        # The first NPC can hand off to a player inside its END commit.
        # Read only one layer below installed listeners and active areas.
        # The live dispatcher still selects and executes every reaction.
        groups, active_areas = opening
        from wakfu_server.combat_effect_area_catalog import area_effect_catalog

        area_refs = {}
        for ref in active_areas:
            ids = areas.get(str(ref), {}).get("effect_ids", ())
            area_refs.update(
                dict.fromkeys(islice(ids, 32 - len(groups) - len(area_refs)))
            )
        roots = dict.fromkeys(groups) | area_refs
        with verified_cache_fill_scope():
            refs = roots.copy()
            for parent, row in zip(roots, rows(compiled.effects, roots)):
                children = dict.fromkeys(
                    islice(row.get("children", ()), 64 - len(refs))
                )
                refs.update(children)
                if parent in area_refs:
                    area_refs.update(children)
            if area_refs and area_effect_catalog.cache_info().currsize:
                warm(area_effect_catalog()["effects"], area_refs)
            warm(compiled.effects, refs.keys() - roots.keys())
            warm(native_retained_metadata()["effects"], refs)
            warm(native_direct_target_policies(), refs)
            warm(zone_trigger_policies(), refs)
        if monotonic() < until:
            mark_forest_prepared(key)
        return
    states = compiled.source_states
    # Ready reads this same published header. Spell and effect collections
    # remain external. The world monster index has no passive state triples.
    profiles = npc_spell_catalog()["activation_policy"]["enabled_monsters"]
    with verified_cache_fill_scope():
        spells = dict.fromkeys(newborn)
        for ref, level in books:
            if len(spells) >= _MAX_SPELLS or monotonic() >= until:
                break
            if len(monsters.reference(ref)["native_abilities"]) > _MAX_SPELLS:
                continue
            for ability in monsters.native_abilities(ref, level):
                spell, grade = ability["spell_id"], ability["spell_level"]
                if grade <= 0 or (spell, grade) in spells:
                    continue
                spells[spell, grade] = None
                if len(spells) >= _MAX_SPELLS or monotonic() >= until:
                    break
        roots = {}
        for spell, grade in spells:
            if monotonic() >= until:
                return
            selected = selected_casting_projection(spell, grade, casting=casting)
            roots.update(dict.fromkeys(selected.roots[: _MAX_EFFECTS - len(roots)]))
        warm(casting_root_catalog()["roots"], roots)
        triggered = {}
        sources = dict(
            profiles=profiles,
            effect_rows=partial(rows, compiled.effects),
            state_rows=partial(rows, states["states"]),
            area=area,
            summons=summons,
        )
        collected = _collect(books, roots, triggered=triggered, **sources)
        effects, state_refs, breeds, state_effects = collected
        for spell, _ in spells:
            triggered.pop(spell, None)
        remaining = tuple(islice(triggered, max(0, _MAX_SPELLS - len(spells))))
        if remaining and len(effects) < _MAX_EFFECTS:
            extra = _fixed_roots(rows(casting, remaining), effects)
            if extra:
                # A fixed triggered root may itself own a summon and its
                # initial states. Share all limits and never chase a second
                # spell trigger from this pass.
                _collect((), extra, prior=collected, **sources)
        retained = native_retained_metadata()
        warm(retained["effects"], effects)
        warm(retained["states"], state_refs)
        warm(states["effects"], state_effects)
        warm(native_direct_target_policies(), effects)
        warm(zone_trigger_policies(), effects)
        warm(native_actor_catalog()["npc_profiles"], breeds)
        if current(retained["spells"]):
            references = [spell for spell, _ in spells]
            references.extend(remaining)
            prefetch_static_scalars(
                retained["spells"], map(str, references), "protected"
            )
    if monotonic() < until:
        mark_forest_prepared(key)
