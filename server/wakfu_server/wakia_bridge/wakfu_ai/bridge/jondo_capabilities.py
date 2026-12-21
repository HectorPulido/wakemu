"""Bounded native support intents for advisory candidate generation only."""
from collections.abc import Mapping
from heapq import nsmallest

from ..native.native_deadline import check

MAX_NODES = 128
MAX_EMPTY_AIMS = 12


def rejected_self_cast(adapter, fight, actor, entry, rule, request_cache):
    """Prove a current zero-range selector mismatch without judging area victims."""
    if not rule or rule.get("maximum") != 0 or not rule.get("roots"):
        return None
    from types import SimpleNamespace
    from wakfu_server.combat_casting_context import NativeOwnedCastingContext
    from wakfu_server.combat_effect_targets import native_selector_policy

    try:
        scene = getattr(fight, "native_encounter_scene", None) or {}
        if scene.get("descriptor", {}).get("reviewed_cellless_casts"):
            return None
        cast = NativeOwnedCastingContext(
            adapter,
            fight,
            {"spell_id": entry["id"]},
            SimpleNamespace(caster_id=actor.id, cell=actor.position),
            None,
            rule,
        )
        # fcj accepts the first null selector or matching root. Never infer
        # casting eligibility from child effects or their recipients.
        for root in rule["roots"]:
            if not cast.root_has_selector(root):
                return None
            if "self" in native_selector_policy(cast.root_record(root))["relations"]:
                return None
        if "caster_is_first_target" not in request_cache:
            if not cast.cell_and_qi_present():
                return None
            cast.resolve_target_fighter()
            request_cache["caster_is_first_target"] = cast.target is actor
        if request_cache["caster_is_first_target"]:
            return dict(
                type="cast",
                spellId=entry["id"],
                level=entry["grade"],
                target=list(actor.position),
                targetId=actor.id,
            )
    except (AttributeError, LookupError, TypeError, ValueError):
        pass
    return None


def _occupied_anchor_candidates(actor, actors, support):
    for row in actors:
        if row["id"] == actor.id:
            continue
        if row["hp"] > 0:
            yield row["cell"], row["id"]
        else:
            # The planner treats these cells as empty. A visible OFF_PLAY
            # fighter can still be the first native QI target there. Check
            # only the actual empty aims offered by this support projection.
            for index in support.get("candidateCells", ())[:MAX_EMPTY_AIMS]:
                if index == row["cell"] or index in row.get("extraCells", ()):
                    yield index, row["id"]


def rejected_occupied_anchors(
    adapter, fight, actor, entry, rule, actors, cells, request_cache
):
    """A self-only root rejects a different QI fighter at the current aim."""
    if (
        not rule
        or not rule.get("roots")
        or entry.get("needsFreeCell")
        or not entry["nativeSupport"].get("castAnchorRequired")
    ):
        return []
    from types import SimpleNamespace
    from wakfu_server.combat_casting_context import NativeOwnedCastingContext
    from wakfu_server.combat_effect_targets import native_selector_policy
    from ..native.native_deadline import clock_now

    remaining = request_cache.get("criterion_seconds", 0.006)
    if remaining <= 0:
        return []
    started = clock_now()
    rejected = []
    try:
        scene = getattr(fight, "native_encounter_scene", None) or {}
        if scene.get("descriptor", {}).get("reviewed_cellless_casts"):
            return []
        cast = NativeOwnedCastingContext(
            adapter,
            fight,
            {"spell_id": entry["id"]},
            SimpleNamespace(caster_id=actor.id, cell=actor.position),
            None,
            rule,
        )
        if not cast.cell_and_qi_present():
            return []
        for root in rule["roots"]:
            if not cast.root_has_selector(root):
                return []
            if native_selector_policy(cast.root_record(root))["relations"] != {"self"}:
                return []

        # QI, including stacked fighters, decides which PV the cell selects.
        # Reuse its read-only registry for this spell and cache only identities
        # for other anchor checks against the same private snapshot.
        targets = request_cache.setdefault("first_anchor_fighters", {})
        inspected = 0
        for index, identity in _occupied_anchor_candidates(
            actor, actors, entry["nativeSupport"]
        ):
            if inspected >= MAX_EMPTY_AIMS or clock_now() - started >= remaining:
                break
            cell = cells[index]
            distance = abs(cell[0] - actor.position[0]) + abs(
                cell[1] - actor.position[1]
            )
            if not rule["minimum"] <= distance <= rule["maximum"]:
                continue
            check()
            inspected += 1
            if index not in targets:
                cast.cell = cell
                cast.resolve_target_fighter()
                targets[index] = None if cast.target is None else cast.target.id
            if targets[index] == identity:
                rejected.append(index)
    except (AttributeError, LookupError, TypeError, ValueError):
        pass
    finally:
        request_cache["criterion_seconds"] = remaining - (clock_now() - started)
    return rejected


def rejected_support_cells(
    adapter,
    fight,
    actor,
    entry,
    rule,
    actors,
    cells,
    request_cache,
    *,
    caster_context=None,
):
    """Bounded negative evidence from fcj's current-cell criterion only."""
    if not rule or rule.get("cast_criterion_native_present") is not True:
        return []
    support = entry["nativeSupport"]
    if not (support["effects"] or support["summons"] or support["castAnchorRequired"]):
        return []
    raw = rule.get("cast_criterion_raw")
    if not isinstance(raw, str) or not raw or len(raw) > 2048:
        return []
    import ast
    from wakfu_server.combat_conditions import _condition_root, evaluate_condition
    from wakfu_server.combat_casting_context import cast_cell_condition
    from wakfu_server.combat_condition_selection_scope import (
        condition_actor_selection_scope,
    )
    from ..native.native_deadline import clock_now

    # Limit all support criterion work together. Unsupported predicates and
    # unmeasured cells retain their original native validation opportunity.
    remaining = request_cache.get("criterion_seconds", 0.006)
    if remaining <= 0:
        return []
    started = clock_now()
    try:
        root = _condition_root(raw.strip())
        caster_only = True
        for node in ast.walk(root):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name):
                return []
            if node.func.id == "HasState":
                # Only the acting fighter's own explicitly selected state.
                # Other selectors may depend on unseen fighters or owners.
                if (
                    len(node.args) != 2
                    or node.keywords
                    or not isinstance(node.args[0], ast.Constant)
                    or type(node.args[0].value) is not int
                    or not isinstance(node.args[1], ast.Constant)
                    or node.args[1].value != "caster"
                ):
                    return []
            elif node.func.id not in {
                "IsChallenger",
                "IsBreedId",
                "IsSummon",
                "IsEnemy",
                "IsEnnemy",
                "CellContainsEffectAreaType",
            }:
                return []
            elif not (
                node.func.id == "IsSummon"
                and len(node.args) == 1
                and not node.keywords
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "caster"
            ):
                caster_only = False
        # Area lookups refresh anchored auras in place. Never refresh live
        # geometry here or disclose hidden trap presence through a rejection.
        if any(
            area.get("native_area_contract") == "faN"
            or area.get("native_trap_constructor")
            or area.get("hidden")
            or area.get("native_hidden")
            for area in getattr(fight, "native_effect_areas", {}).values()
        ):
            return []
        if caster_only and caster_context is not None:
            # The cost projection already resolved this caster. A positive
            # actor-only predicate provides no evidence against any cell.
            try:
                if evaluate_condition(raw, caster_context) is True:
                    return []
            except (AttributeError, LookupError, TypeError, ValueError):
                pass
        candidates = dict.fromkeys(support["candidateCells"])
        for row in actors:
            if row["hp"] > 0:
                candidates[row["cell"]] = None
        rejected = []
        checked = 0
        with condition_actor_selection_scope():
            for index in candidates:
                check()
                if checked >= 12 or clock_now() - started >= remaining:
                    break
                cell = cells[index]
                distance = abs(cell[0] - actor.position[0]) + abs(
                    cell[1] - actor.position[1]
                )
                if not rule["minimum"] <= distance <= rule["maximum"]:
                    continue
                checked += 1
                plan = dict(
                    actor_id=actor.id,
                    spell_uid=entry["id"],
                    spell_id=entry["id"],
                    evaluation_level=entry["grade"],
                    target=cell,
                )
                try:
                    context = cast_cell_condition(adapter, fight, plan, actor.id, cell)
                    accepted = evaluate_condition(raw, context)
                    if accepted is False:
                        rejected.append(index)
                    elif accepted is True and caster_only:
                        # A positive caster-only check cannot exclude other
                        # aims. Never extend a negative result to unseen cells.
                        break
                except (AttributeError, KeyError, IndexError, TypeError, ValueError):
                    continue
        return rejected
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, SyntaxError):
        return []
    finally:
        request_cache["criterion_seconds"] = remaining - (clock_now() - started)


def _benefit(tags):
    good = bool({"heal", "buff", "armor"}.intersection(tags))
    bad = bool({"damage", "control", "debuff"}.intersection(tags))
    if "unknown" in tags or good == bad:
        return "unknown"
    return "beneficial" if good else "harmful"


def _stat_benefit(name, operation, amount):
    # Only named, monotone combat characteristics establish a benefit. Native
    # characteristic numbers remain data, never guessed Dofus properties.
    useful = name in {
        "AP",
        "MP",
        "WP",
        "HP",
        "RANGE",
        "DMG_IN_PERCENT",
        "CRITICAL_HIT",
        "LOCK",
        "DODGE",
        "ARMOR",
    } or (
        isinstance(name, str)
        and name.startswith(("RES_", "DMG_"))
        and "RECEIVED" not in name
    )
    if not useful or amount < 0:
        return "unknown"
    return "beneficial" if operation == "gain_current" else "harmful"


def _facts(fight, actor, context, actors):
    native = getattr(context, "actors", {}).get("caster")
    characteristics = getattr(native, "characteristics", None) or {}
    leadership = characteristics.get("LEADERSHIP")
    count = getattr(native, "summon_count", None)
    counts = getattr(native, "summon_counts_by_breed", None)
    return dict(
        leadership=leadership if type(leadership) is int else None,
        summonCount=count if type(count) is int else None,
        summonCountsByBreed={str(key): value for key, value in counts.items()}
        if isinstance(counts, Mapping)
        else None,
        summonCountsComplete=getattr(native, "summon_counts_complete", False) is True,
        # Observed ownership is not a uniqueness restriction or weighted cap.
        ownedLiving=[
            dict(
                id=row["id"],
                reference=row.get("monsterRef", 0),
                level=row.get("level", 0),
            )
            for row in actors
            if row.get("hp", 0) > 0
            and row.get("registeredSummon") is True
            and row.get("summonerId") == actor.id
        ],
    )


def state_increases(
    fight, actors, catalog, reference, requested_level, *, request_cache=None
):
    """Use the actual native pure application plan for existing state carriers."""
    from wakfu_server.combat_state_application import (
        existing_state_from_definition,
        plan_state_application,
    )

    cache_key = "state_increases", reference, requested_level
    if request_cache is not None and cache_key in request_cache:
        cached = request_cache[cache_key]
        return dict(increaseOn=list(cached[0]), increaseTo=dict(cached[1]))
    definition = catalog.get("states", {}).get(str(reference))
    increases = {}
    if not isinstance(definition, Mapping):
        return dict(increaseOn=[], increaseTo={})
    for observed in actors:
        check()
        target = getattr(fight, "actors", {}).get(observed["id"])
        ledger = getattr(target, "state_ledger", None)
        entries = [
            entry
            for entry in getattr(ledger, "entries", ())
            if entry.reference == reference
        ]
        if not entries:
            continue
        try:
            policies = [
                existing_state_from_definition(
                    dict(
                        maximum_level=definition["maximum_level"],
                        additive=definition["additive"],
                        replace=definition["replace"],
                        refresh=definition["refresh"],
                        protected=definition["protected"]
                        if entry.protected is None
                        else entry.protected,
                    ),
                    entry.level,
                )
                for entry in entries
            ]
            plan = plan_state_application(
                requested_level, definition["maximum_level"], policies
            )
            if plan.accepted and plan.level > sum(entry.level for entry in entries):
                increases[str(observed["id"])] = plan.level
        except (AttributeError, KeyError, TypeError, ValueError):
            # Missing actual instance flags cannot prove increased benefit.
            continue
    identities = [int(identity) for identity in increases]
    if request_cache is not None:
        request_cache[cache_key] = tuple(identities), tuple(increases.items())
    return dict(increaseOn=identities, increaseTo=increases)


def removable_state_levels(fight, actors, catalog, reference, amount=None):
    """Return instances for which native decurse proves a reduction."""
    import sys

    definition = catalog.get("states", {}).get(str(reference))
    if not isinstance(definition, Mapping):
        return []
    module = sys.modules.get("wakfu_server.combat_state_decurse")
    rules = getattr(module, "RULES", {})
    whitelist = (
        rules.get("protected_whitelist", ()) if isinstance(rules, Mapping) else ()
    )
    selective = (
        rules.get("selective_child_states") if isinstance(rules, Mapping) else None
    )
    result = []
    for observed in actors:
        check()
        target = getattr(fight, "actors", {}).get(observed["id"])
        ledger = getattr(target, "state_ledger", None)
        eligible = []
        for entry in getattr(ledger, "entries", ()):
            if entry.reference != reference:
                continue
            protected = entry.protected
            if protected is None:
                protected = definition.get("protected")
            if protected is False or protected is True and reference in whitelist:
                eligible.append(entry)
        if not eligible:
            continue
        # eZi321 removes all eligible instances, then reapplies the last one
        # at this signed-short level. Equal or higher reapplication does not
        # prove a useful reduction; callbacks may still have other effects.
        remainder = 0 if amount is None else eligible[-1].level - amount
        remainder = ((remainder + 32768) % 65536) - 32768
        if remainder > 0 and (
            remainder >= eligible[-1].level
            or selective is None
            or reference in selective
        ):
            continue
        result.extend((observed["id"], entry.level) for entry in eligible)
    return result


def empty_aim_cells(fight, actor, indices, actors, *, geometry=None):
    """Bounded empty aims; a sole exit for an ally receives a soft penalty."""
    occupied = {row["cell"] for row in actors if row.get("hp", 0) > 0}
    for row in actors:
        if row.get("hp", 0) > 0:
            occupied.update(row.get("extraCells", ()))
    cells = geometry.cells if geometry is not None else tuple(indices)
    origin = indices[tuple(actor.position)]
    own = next((row for row in actors if row["id"] == actor.id), None)
    if own is None:
        return []
    team = own["team"]
    enemies = [
        row["cell"] for row in actors if row.get("hp", 0) > 0 and row["team"] != team
    ]
    exits = {
        row["cell"]: set()
        for row in actors
        if row.get("hp", 0) > 0 and row["team"] == team and row["id"] != actor.id
    }
    if geometry is not None:
        for index, destinations in exits.items():
            destinations.update(
                indices[end] for end in geometry.adjacency.get(cells[index], ())
            )
    elif exits:
        for start, end in getattr(fight, "edges", ()) or ():
            index = indices.get(tuple(start))
            if index in exits and tuple(end) in indices:
                exits[index].add(indices[tuple(end)])
    reserved = set()
    for destinations in exits.values():
        free = destinations - occupied
        if len(free) == 1:
            reserved.update(free)

    def distance(a, b):
        return abs(cells[a][0] - cells[b][0]) + abs(cells[a][1] - cells[b][1])

    # The final tie breaker is the cell index. Only the first twelve forward
    # cells can survive the stable union, even when every near cell overlaps.
    ranked = [
        (index in reserved, distance(origin, index), index)
        for index in indices.values()
        if index not in occupied
    ]
    if not enemies:
        return [cell for _, _, cell in nsmallest(MAX_EMPTY_AIMS, ranked)]
    near = nsmallest(MAX_EMPTY_AIMS // 2, ranked)

    def forward_key(item):
        penalty, steps, cell = item
        closest = (
            distance(cell, enemies[0])
            if len(enemies) == 1
            else min(distance(cell, enemy) for enemy in enemies)
        )
        return penalty, closest, steps, cell

    forward = nsmallest(MAX_EMPTY_AIMS, ranked, key=forward_key)
    return list(dict.fromkeys(cell for _, _, cell in near + forward))[:MAX_EMPTY_AIMS]


def _replacement_breed(roots, catalog, effects, summons):
    """Recognize one targeted kill/birth group with optional self cleanses.

    The condition scopes only the group's value. It is never a cast rule.
    Leave unrelated siblings and ambiguous target bindings unclassified.
    """
    if len(summons) != 1 or len(roots) != len(effects) + 1:
        return None
    import re

    cleanses = {
        row["nativeReference"]
        for row in effects
        if row["kind"] == "remove_state"
        and row["targets"] == ["self"]
        and row.get("inArea") is False
    }
    if (
        len(cleanses) != len(effects)
        or not cleanses.issubset(roots)
        or len(set(roots)) != len(roots)
    ):
        return None
    group = catalog.get(str(next(root for root in roots if root not in cleanses)))
    if (
        not group
        or group.get("effect_class") != 330
        or group.get("parameter_count") != 1
    ):
        return None
    children = group.get("children") or ()
    if len(children) != 2 or children[1] != summons[0]["nativeReference"]:
        return None
    kill, birth = (catalog.get(str(child)) for child in children)
    if (
        not kill
        or kill.get("effect_class") != 28
        or not birth
        or birth.get("effect_class") != 307
    ):
        return None
    for row in (group, kill, birth):
        if (
            (row.get("area_class"), row.get("area_native")) != ("anD", "point")
            or row.get("native_target_selector") != {"class": "fcE", "mask": 1}
            or row.get("native_execution_mode") != 2
            or any(row.get("target_masks", ()))
        ):
            return None
    match = re.fullmatch(
        r'IsBreedId\("target",\s*([0-9]{1,5})\)', group.get("criteria") or ""
    )
    if match and 0 < (breed := int(match[1])) <= 32767:
        return breed
    return None


def project_support(
    compiled,
    roots,
    level,
    *,
    fight,
    actor,
    rule=None,
    context=None,
    indices=None,
    geometry=None,
    actors=(),
    request_cache=None,
    trap_candidate_roots=None,
):
    """Read the owned native closure; never construct a hypothetical creature.

    Conditional groups and state consequences retain uncertainty. These facts
    cannot authorize a cast, assert a summon capacity, or mutate native state.
    """
    from wakfu_server.combat_ai_capabilities import classify_roots
    from wakfu_server.combat_ai_capability_projection import selected_state_roots
    from wakfu_server.combat_definitions import effect_profile
    from wakfu_server.combat_effect_resolver import variant_accepts
    from wakfu_server.combat_effect_targets import native_selector_policy
    from wakfu_server.combat_effect_groups import native_group_route
    from .jondo_area import area_projection
    from .jondo_native_amount import (
        project_native_amount,
        project_group_children,
        protect_health_geometry,
        source_binding_proof,
        health_eligibility_proof,
        legacy_heal_fallback,
    )
    from wakfu_server.combat_static_catalogs import characteristic_registry
    from wakfu_server.combat_current_stat_parameters import stat_parameters
    from wakfu_server.combat_damage_contracts import HEAL_ELEMENTS
    from wakfu_server.combat_summon import summon_specification
    from wakfu_server.combat_state_parameters import interpret_state_parameters
    from wakfu_server.combat_state_decurse_parameters import state_decurse_parameters
    from wakfu_server.monsters import reference as monster_reference

    registry = characteristic_registry().get("effects", {})
    effects, summons, unknown, intents, aims = [], [], set(), set(), set()
    global_self_effect = False
    pending = [
        (reference, level, False, 100.0, None, None, None) for reference in roots
    ]
    seen = set()
    classification_budget = MAX_NODES
    source_bindings = source_binding_proof(compiled.effects, roots, level)
    health_eligibility = health_eligibility_proof(
        compiled.effects, roots, level, source_bindings
    )

    def state_consequences(selected, state_level):
        nonlocal classification_budget
        limit = min(32, classification_budget)
        if limit <= 0:
            unknown.add("state_consequence_node_limit")
            return ["unknown"]
        classification_budget -= limit
        return classify_roots(
            selected,
            compiled.source_states.get("effects", {}),
            states=compiled.source_states,
            registry=registry,
            level=state_level,
            max_nodes=limit,
        )["tags"]

    while pending and len(seen) < MAX_NODES:
        check()
        (
            reference,
            current_level,
            inherited,
            chance,
            state,
            value_basis,
            recipient_parent,
        ) = pending.pop()
        identity = reference, current_level, state, recipient_parent
        if identity in seen:
            continue
        seen.add(identity)
        effect = compiled.effects.get(str(reference))
        if effect is None and state is not None:
            effect = compiled.source_states.get("effects", {}).get(str(reference))
        if not isinstance(effect, Mapping):
            unknown.add("missing_effect:" + str(reference))
            continue
        if (
            not effect.get("minimum_level", -32768)
            <= current_level
            <= effect.get("maximum_level", 32767)
        ):
            continue
        if not variant_accepts(effect, "EFFECTS_ONLY"):
            continue
        family = effect.get("effect_class")
        conditional = inherited or bool(effect.get("criteria")) or family in (349, 865)
        source_binding = state is None and source_bindings.get(reference, False)
        try:
            profile = effect_profile(effect, current_level)
            probability = (
                min(100.0, max(0.0, float(profile["probability"]))) * chance / 100.0
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            unknown.add("unknown_effect_profile:" + str(reference))
            profile, probability, conditional = None, chance, True
        if probability <= 0:
            continue
        if (
            trap_candidate_roots is not None
            and len(roots) == 1
            and reference == roots[0]
            and family == 308
            and not conditional
            and probability == 100
            and profile is not None
            and effect.get("children") in ([], ())
        ):
            trap_candidate_roots.append(tuple(profile["parameters"]))
        # eYg's actor branch passes its chosen PV to mask0 leaves. Qe.g(PV)
        # then uses that recipient, not every actor admitted by a standalone
        # mask0 selector. Preserve the parent's geometry in advisory scoring.
        selector = effect.get("native_target_selector")
        recipient_effect = effect
        if (
            recipient_parent is not None
            and isinstance(selector, Mapping)
            and selector.get("class") == "fcE"
            and selector.get("mask") == 0
        ):
            recipient_effect = compiled.effects[str(recipient_parent)]
        child_recipient_parent = None
        children = effect.get("children", ())
        if family == 330:
            if profile is None:
                continue
            try:
                mode, children, uncertainty = project_group_children(
                    effect, profile, compiled.effects, root=reference in roots
                )
                if uncertainty:
                    unknown.add(f"{uncertainty}:{reference}")
                if mode.on_target and mode.transmit_target and mode.actor_rebind == 0:
                    child_recipient_parent = (
                        recipient_parent
                        if recipient_effect is not effect
                        else reference
                    )
            except (ValueError, TypeError, KeyError, IndexError):
                unknown.add("unknown_group_mode:" + str(reference))
                continue
            children = reversed(children)
        pending.extend(
            (
                child,
                current_level,
                conditional,
                probability,
                state,
                "native_runner_callback"
                if family == 865 and index == 1
                else value_basis,
                child_recipient_parent,
            )
            for index, child in enumerate(children)
        )
        selection_effect = effect
        try:
            # Only explicit mask0 leaf recipients inherit this scope. Other
            # selectors and group modes still perform their own native query.
            scoped_leaf = (
                recipient_effect is not effect and native_group_route(effect) is None
            )
            selection_effect = recipient_effect if scoped_leaf else effect
            policy = native_selector_policy(selection_effect)
            targets = sorted(policy["relations"])
            in_area = policy["in_area"]
        except (ValueError, KeyError, TypeError):
            unknown.add("unknown_selector:" + str(reference))
            targets, conditional, in_area = [], True, None
        masks = effect.get("target_masks", ())
        # Channel6 is a produced-event mask; removal-only index2 does not
        # postpone a fresh state child. Match NativeStateHandler installation.
        triggered = any(masks[index] for index in (0, 1, 3, 4, 5) if index < len(masks))
        try:
            area = area_projection(selection_effect)
        except (ValueError, KeyError, TypeError):
            # Unknown shape never falls through to a guessed point recipient.
            if family in HEAL_ELEMENTS:
                unknown.add("unknown_healing_area:" + str(reference))
                continue
            area, conditional = dict(fixedCells=[]), True
        common = dict(
            nativeReference=reference,
            targets=targets,
            probability=probability,
            conditional=conditional,
            confidence="conditional" if conditional or probability < 100 else "known",
            fromState=state is not None,
            triggered=triggered,
        )
        if type(in_area) is bool:
            common["inArea"] = in_area
        common.update(area)
        if state is not None:
            common["stateContainer"] = state
        if family in HEAL_ELEMENTS:
            global_self_effect |= in_area is False and "self" in targets
            intents.add("heal")
            aims.update(set(targets).intersection(("self", "ally")))
        if profile is None:
            continue
        try:
            if family == 307:
                parameters = profile["parameters"]
                if not parameters or type(parameters[0]) is not int:
                    raise ValueError("unknown_summon_reference")
                target_reference = ((parameters[0] + 32768) % 65536) - 32768
                native = monster_reference(target_reference)
                spec = summon_specification(
                    effect,
                    profile,
                    evaluation_level=current_level,
                    container_present=True,
                    caster_level=actor.effective_level,
                    caster_team=next(
                        (row["team"] for row in actors if row["id"] == actor.id),
                        actor.team,
                    ),
                    caster_direction=actor.direction,
                    native_minimum_level=native["min_level"],
                )
                friendly = spec.team == next(
                    (row["team"] for row in actors if row["id"] == actor.id), actor.team
                )
                summons.append(
                    dict(
                        reference=spec.reference,
                        level=spec.level,
                        team=spec.team,
                        selfControlled=spec.self_controlled,
                        friendly=friendly,
                        benefit="beneficial" if friendly else "harmful",
                        **common,
                    )
                )
                intents.add("summon")
                aims.add("emptyCell")
            elif family in HEAL_ELEMENTS:
                amount_projection = project_native_amount(
                    effect, current_level, source_binding_known=source_binding
                )
                if legacy_heal_fallback(
                    effect,
                    amount_projection,
                    source_known=source_binding,
                    conditional=conditional,
                    eligibility=state is None
                    and health_eligibility.get(reference, False),
                ):
                    # The original support branch supplied intent, not a numeric effect.
                    continue
                healing_common = {
                    key: value for key, value in common.items() if key not in area
                }
                healing_common.update(protect_health_geometry(area, in_area))
                healing_common["inArea"] = True
                if not source_binding:
                    healing_common.update(conditional=True, confidence="conditional")
                    unknown.add("native_source_binding_unproven:" + str(reference))
                if state is None and health_eligibility.get(reference):
                    healing_common["nativeHealthEligibility"] = dict(
                        version=1, targetNotCarried=True
                    )
                effects.append(
                    dict(
                        kind="heal",
                        benefit="beneficial",
                        **amount_projection,
                        **healing_common,
                    )
                )
            elif family == 304:
                if value_basis is not None:
                    raise ValueError("state_requires_native_runner_callback")
                parsed = interpret_state_parameters(profile["parameters"])
                state_roots = selected_state_roots(
                    compiled.source_states, parsed["reference"], parsed["level"]
                )
                consequence = state_consequences(state_roots, parsed["level"])
                effects.append(
                    dict(
                        kind="add_state",
                        stateId=parsed["reference"],
                        stateLevel=parsed["level"],
                        benefit=_benefit(consequence),
                        consequences=consequence,
                        **state_increases(
                            fight,
                            actors,
                            compiled.source_states,
                            parsed["reference"],
                            parsed["level"],
                            request_cache=request_cache,
                        ),
                        **common,
                    )
                )
                global_self_effect |= in_area is False and "self" in targets
                intents.add("state")
                aims.update(targets)
                # State-owned callbacks describe consequences, not extra
                # direct casts or cast-aim choices for this owned spell.
            elif family == 321:
                parameters = state_decurse_parameters(effect, profile)
                reference_to_remove = parameters[0]
                if reference_to_remove <= 0:
                    raise ValueError("decurse_requires_specific_native_state")
                present = [
                    (row["id"], entry["level"])
                    for row in actors
                    for entry in row.get("states", ())
                    if entry["reference"] == reference_to_remove
                ]
                removable = removable_state_levels(
                    fight,
                    actors,
                    compiled.source_states,
                    reference_to_remove,
                    parameters[1] if len(parameters) > 1 else None,
                )
                benefits = set()
                for state_level in dict.fromkeys(value for _, value in removable):
                    selected = selected_state_roots(
                        compiled.source_states, reference_to_remove, state_level
                    )
                    tags = state_consequences(selected, state_level)
                    benefits.add(
                        {
                            "beneficial": "harmful",
                            "harmful": "beneficial",
                            "unknown": "unknown",
                        }[_benefit(tags)]
                    )
                effects.append(
                    dict(
                        kind="remove_state",
                        stateId=reference_to_remove,
                        amount=parameters[1] if len(parameters) > 1 else None,
                        presentOn=[identity for identity, _ in present],
                        removableOn=[identity for identity, _ in removable],
                        benefit=next(iter(benefits))
                        if len(benefits) == 1
                        else "unknown",
                        **common,
                    )
                )
                global_self_effect |= in_area is False and "self" in targets
                intents.add("state")
                aims.update(targets)
            else:
                metadata = registry.get(str(family), {})
                operation = metadata.get("operation")
                if operation not in ("gain_current", "lose_current"):
                    continue
                parsed = stat_parameters(
                    effect["parameters"],
                    current_level,
                    registered_stat_id=metadata.get("fixed_stat_id"),
                    percent_default=bool(metadata.get("percent_default", False)),
                    trigger_value=None,
                )
                name = metadata.get("fixed_stat_name", "")
                effects.append(
                    dict(
                        kind="stat_gain"
                        if operation == "gain_current"
                        else "stat_loss",
                        statId=parsed["stat_id"],
                        statName=name,
                        amount=parsed["requested"],
                        percent=parsed["percent"],
                        amountKnown=value_basis is None,
                        valueBasis=value_basis or "native_parameters",
                        benefit=_stat_benefit(name, operation, parsed["requested"]),
                        **common,
                    )
                )
                global_self_effect |= in_area is False and "self" in targets
                intents.add("stat")
                aims.update(
                    set(targets).intersection(
                        ("self", "ally") if operation == "gain_current" else ("enemy",)
                    )
                )
        except (KeyError, TypeError, ValueError, IndexError, OverflowError) as error:
            unknown.add(str(error))
    if pending:
        unknown.add("support_projection_node_limit")
    replacement = None
    if summons and not unknown and rule and not rule.get("free_cell"):
        replacement = _replacement_breed(roots, compiled.effects, effects, summons)
    anchor_required = bool(
        global_self_effect and rule is not None and rule.get("minimum", 0) > 0
    )
    if anchor_required:
        aims.add("emptyCell")
    if rule is not None:
        if rule.get("free_cell") and intents:
            aims.add("emptyCell")
        if rule.get("maximum", 1) <= 0:
            aims = {"self"} if aims or intents else set()
        elif rule.get("allow_self") is False:
            aims.discard("self")
    from wakfu_server.combat_npc_consumption_preflight import (
        required_recipient_requirements,
    )

    operands = required_recipient_requirements(
        {"evaluation_level": level}, roots, compiled.effects
    )
    recipient_required = bool(operands)
    if recipient_required:
        # Birth roots may replace an occupied recipient. Their empty-cell
        # advice must not hide the actual guaranteed consumption operand.
        aims = set.intersection(
            *(
                set(
                    native_selector_policy(
                        compiled.effects[str(operand.effect_reference)]
                    )["relations"]
                )
                for operand in operands
            )
        )
        anchor_required = False
        if rule is not None:
            if rule.get("free_cell"):
                aims.clear()
                unknown.add("native_required_recipient_conflicts_with_free_cell")
            elif rule.get("maximum", 1) <= 0:
                aims.intersection_update(("self",))
            elif rule.get("allow_self") is False:
                aims.discard("self")
    candidates = []
    if "emptyCell" in aims and indices is not None:
        if request_cache is not None:
            if "empty_aim_cells" not in request_cache:
                request_cache["empty_aim_cells"] = tuple(
                    empty_aim_cells(fight, actor, indices, actors, geometry=geometry)
                )
            candidates = list(request_cache["empty_aim_cells"])
        else:
            candidates = empty_aim_cells(
                fight, actor, indices, actors, geometry=geometry
            )
    return dict(
        version=1,
        aimKinds=sorted(aims),
        intents=sorted(intents),
        castAnchorRequired=anchor_required,
        requiresNativeRecipient=recipient_required,
        effects=effects,
        summons=summons,
        unknown=sorted(unknown),
        facts=_facts(fight, actor, context, actors),
        candidateCells=candidates,
        **({"replacementTargetBreed": replacement} if replacement is not None else {}),
    )
