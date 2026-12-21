"""Compact, source-bound advisory facts for the separate Jondo selector."""

from collections import deque
from collections.abc import Mapping
from copy import copy
import ast
import os
import random
import uuid

from ..native.native_control import effective_affiliation, trap_hidden_from
from ..native.native_deadline import check, clock_now

_MECHANIC_MONSTERS = frozenset(
    (2431, 2448, 2977, 3022, 3870, 4251, 4280, 5039, 5040, 5500, 5664)
)
_MECHANIC_AREAS = frozenset((655, 1085, 1086, 1173))


def mechanic_areas(fight, actor, indices, *, hidden=(), visible=()):
    """Project installed, visible mechanic areas without refreshing live rows."""
    from wakfu_server.combat_area_authority import area_guards
    from wakfu_server.combat_effect_area_geometry import (
        contains_area_actor,
        refresh_area_geometry,
    )

    result = []
    for identity, row in getattr(fight, "native_effect_areas", {}).items():
        check()
        if (
            not isinstance(row, dict)
            or row.get("reference") not in _MECHANIC_AREAS
            or row.get("uid") != identity
            or row.get("remaining_activations", -1) == 0
            or row.get("executing", False)
            or row.get("hidden", False)
            or row.get("native_hidden", False)
            or row.get("owner_id") in hidden
        ):
            continue
        try:
            if area_guards(fight, identity) != dict(baG=False, baK=False, baF=True):
                continue
            private = dict(row)
            refresh_area_geometry(fight, private)
            anchor = indices.get(tuple(private["cell"]))
            if anchor is None:
                continue
            prisoner = row["reference"] == 1173
            radius = 0 if prisoner else actor.physical_radius
            overlap = [
                index
                for cell, index in indices.items()
                if contains_area_actor(private, cell, radius)
            ]
            coverage = {}
            if prisoner:
                # The entrant's body determines whether the transformation
                # fires. A large caster does not expand its own glyph.
                coverage["coveredPlayerIds"] = [
                    target.id
                    for target in visible
                    if target.hp > 0
                    and target.controlled
                    and target.id not in hidden
                    and contains_area_actor(
                        private, target.position, target.physical_radius
                    )
                ]
        except (ValueError, TypeError, KeyError):
            # Missing constructor/geometry authority is not a guessed area.
            continue
        result.append(
            dict(
                reference=row["reference"],
                cell=anchor,
                cells=overlap,
                ownerId=row.get("owner_id"),
                **coverage,
            )
        )
    return result


def special_aim_cells(actor, indices, visible, spells):
    """Bound empty-cell suggestions around observed actors, never native previews."""
    from wakfu_server.combat_obstacle_condition import footprint

    if not any(
        spell.get("needsFreeCell") and spell.get("needsLineOfSight") for spell in spells
    ):
        return []
    anchors = [tuple(actor.position)]
    anchors.extend(
        tuple(candidate.position)
        for candidate in visible
        if candidate.hp > 0 and candidate.controlled
    )
    occupied = {
        point
        for candidate in visible
        if candidate.hp > 0
        for point in footprint(candidate.position, candidate.physical_radius)
    }
    candidates = set()
    for x, y, z in anchors:
        for dx, dy in (
            (1, 0),
            (-1, 0),
            (0, 1),
            (0, -1),
            (2, 0),
            (-2, 0),
            (0, 2),
            (0, -2),
            (1, 1),
            (1, -1),
            (-1, 1),
            (-1, -1),
        ):
            cell = x + dx, y + dy, z
            if cell in indices and cell[:2] not in occupied:
                candidates.add(cell)
    origin = tuple(actor.position)
    distance = lambda a, b: abs(a[0] - b[0]) + abs(a[1] - b[1])
    ordered = sorted(
        candidates,
        key=lambda cell: (
            min(distance(cell, anchor) for anchor in anchors),
            distance(cell, origin),
            indices[cell],
        ),
    )
    return [indices[cell] for cell in ordered[:16]]


def nox_calendar_managed(fight):
    """Read only the already frozen Nox event policy, preserving explicit absence."""
    if hasattr(fight, "native_encounter_table_listener_policy"):
        policy = fight.native_encounter_table_listener_policy
    else:
        profile = getattr(fight, "boss_score_profile", None)
        policy = (
            profile.get("table_listener_policy")
            if isinstance(profile, Mapping)
            else None
        )
    if (
        not isinstance(policy, Mapping)
        or policy.get("policy") != "wakemu-nox-owned-boundaries-v4"
        or policy.get("map_id") != 1435
        or policy.get("boss_reference") != 5664
        or not isinstance(policy.get("monster_references"), (tuple, list))
        or 5664 not in policy["monster_references"]
    ):
        return False
    callbacks = policy.get("callbacks")
    if not isinstance(callbacks, (tuple, list)):
        return False
    return all(
        any(
            isinstance(row, Mapping)
            and row.get("effect_reference") == effect
            and row.get("owner_reference") == 5664
            and row.get("owner_state") == state
            and row.get("forbidden_state") == forbidden
            and row.get("timing") == "owned_boss_post_start"
            and row.get("event_id") == 1005
            and row.get("channel") == 60
            for row in callbacks
        )
        for effect, state, forbidden in ((401544, 8978, 8979), (401749, 8979, 9031))
    )


def source(oracle):
    fight = oracle.runtime.fight
    actor = fight.current
    from wakfu_server import native_catalog

    return dict(
        fightInstanceId=oracle.runtime.tactical_encounter_id,
        fightId=fight.id,
        actorId=actor.id,
        turnId=fight.turn_id,
        stateRevision=fight.sequence,
        actionId=oracle.runtime.action_id,
        catalogRevision=native_catalog.release(),
        nativeIdentity=oracle.state_identity(oracle.runtime),
    )


def _position_view(fight, actor, position):
    # Native LOS/tackle readers require the actual caster to occupy the queried
    # origin. A shallow read-only view changes no live actor or QI registration.
    private = copy(fight)
    private.actors = dict(fight.actors)
    traveler = copy(actor)
    traveler.position = tuple(position)
    private.actors[actor.id] = traveler
    if (
        actor.position != traveler.position
        and getattr(actor, "native_carried_actor_id", None) is not None
    ):
        from dataclasses import replace
        from wakfu_server.combat_carrying import carrying_relations

        # Validate the original relation first. A hypothetical move relocates
        # both members and the private pair, never the live QI registration.
        carrying_relations(fight, actor)
        pair = fight.native_carry_pairs[actor.id]
        passenger = copy(fight.actors[pair.carried_id])
        passenger.position = traveler.position
        private.actors[passenger.id] = passenger
        private.native_carry_pairs = dict(fight.native_carry_pairs)
        private.native_carry_pairs[actor.id] = replace(pair, position=traveler.position)
    return private, traveler


def _reachable(
    fight,
    actor,
    portals=(),
    *,
    geometry=None,
    columns_observer=None,
    include_movement_blocked=False,
    dynamic_actor_ids=None,
):
    portals = tuple(portals)
    if geometry is None:
        adjacency = {}
        for start, end in fight.edges or ():
            adjacency.setdefault(tuple(start), []).append(tuple(end))
    elif not portals:
        adjacency = geometry.adjacency
    else:
        adjacency = {
            cell: list(destinations)
            for cell, destinations in geometry.adjacency.items()
        }
    for start, end in portals:
        adjacency.setdefault(tuple(start), []).append(tuple(end))
    from wakfu_server.combat_walk_surface_policy import native_npc_walk_blocked_cells
    from wakfu_server.combat_ground_support import fight_supported

    code = getattr(native_npc_walk_blocked_cells, "__code__", None)
    supports_observer = (
        code is not None
        and "columns_observer"
        in code.co_varnames[: code.co_argcount + code.co_kwonlyargcount]
    )
    candidates = fight.walkable - {actor.position}
    if columns_observer is not None and supports_observer:
        movement_blocked = native_npc_walk_blocked_cells(
            fight,
            actor,
            candidates,
            columns_observer=columns_observer,
        )
    else:
        movement_blocked = native_npc_walk_blocked_cells(fight, actor, candidates)
    from wakfu_server.combat_qi_movement import planner_static_blocked_cells

    movement_blocked = set(movement_blocked) | planner_static_blocked_cells(
        fight,
        actor,
        candidates,
        dynamic_actor_ids=dynamic_actor_ids,
    )
    if getattr(actor, "native_carrier_id", None) is not None:
        from wakfu_server.combat_carrying import carrying_relations

        if carrying_relations(fight, actor)["is_carried"]:
            movement_blocked.update(candidates)
    occupied = {
        tuple(a.position)
        for a in fight.actors.values()
        if a.hp > 0 and a.id != actor.id
    }
    origin = tuple(actor.position)
    distances, pending = {origin: 0}, deque([origin])
    while pending:
        check()
        here = pending.popleft()
        if distances[here] >= actor.mp:
            continue
        for cell in adjacency.get(here, ()):
            if (
                cell not in occupied
                and cell not in movement_blocked
                and cell not in distances
            ):
                distances[cell] = distances[here] + 1
                pending.append(cell)
    reachable = {
        cell: distance
        for cell, distance in distances.items()
        if cell == origin or actor.physical_radius != 0 or fight_supported(fight, cell)
    }
    if include_movement_blocked:
        return reachable, adjacency, movement_blocked
    return reachable, adjacency


def _area_or_state_effect(effects, states, key):
    """Remember only verified gaps when a glyph follows a state effect tree."""
    from wakfu_server import combat_input_observation as observation
    from wakfu_server.combat_ai_capability_projection import (
        forest_prepared,
        mark_forest_prepared,
    )
    from wakfu_server.combat_published_catalogs import static_catalog_descriptor

    # A state child can also exist in the area publication, which has priority.
    # Repeated misses there otherwise open a DB query for every visited child.
    marker = None
    source = static_catalog_descriptor(effects)
    if (
        source is not None
        and source["revision"] != "0" * 64
        and observation._active.get() is None
        and observation._replaying.get() is None
    ):
        marker = ("absent_area_effect", source["revision"], source["collection"], key)
    if marker is None or not forest_prepared(marker):
        effect = effects.get(key)
        if effect is not None:
            return effect
        if marker is not None:
            mark_forest_prepared(marker)
    return states.get("effects", {}).get(key)


def _area_harmful(fight, actor, row, definition, effects, registry):
    """Bounded semantic classification, preserving native recipient relations.

    This is advisory risk, not a second effect interpreter. Conditional damage
    remains possible risk; native preparation still decides actual execution.
    """
    from wakfu_server.combat_ai_capabilities import classify_roots
    from wakfu_server.combat_effect_targets import native_selector_policy

    owner = getattr(fight, "actors", {}).get(row.get("owner_id"))
    area_source = (
        row.get("owner_id") is None or row.get("native_area_contract") == "fbc"
    )
    caster_id = row.get("uid") if area_source else row.get("owner_id")
    team = (
        row.get("native_fight_affiliation", -1)
        if area_source or owner is None
        else effective_affiliation(fight, owner)
    )
    relation = (
        "self"
        if actor.id == caster_id
        else "ally"
        if effective_affiliation(fight, actor) == team
        else "enemy"
    )
    state_catalog = None

    def states():
        nonlocal state_catalog
        if state_catalog is None:
            from wakfu_server.combat_npc_attack import npc_runtime_catalog

            state_catalog = npc_runtime_catalog(imported=True).source_states
        return state_catalog

    class StateView(Mapping):
        def __getitem__(self, key):
            return states()[key]

        def __iter__(self):
            return iter(("states", "effects"))

        def __len__(self):
            return 2

    class RecipientEffects:
        def get(self, key, default=None):
            check()
            effect = (
                effects.get(key)
                if state_catalog is None
                else _area_or_state_effect(effects, state_catalog, key)
            )
            if effect is None:
                return default
            level = row.get("level", 0)
            if (
                not effect.get("minimum_level", -32768)
                <= level
                <= effect.get("maximum_level", 32767)
            ):
                return default
            try:
                if relation not in native_selector_policy(effect)["relations"]:
                    return default
            except (ValueError, KeyError, TypeError):
                # Unknown selectors cannot certify safety. Preserve potential
                # harm while the native engine remains execution authority.
                pass
            return effect

    semantic = classify_roots(
        definition.get("effect_ids", ()),
        RecipientEffects(),
        states=StateView(),
        registry=registry,
        level=row.get("level", 0),
        max_nodes=128,
    )
    return bool({"damage", "control", "debuff"}.intersection(semantic["tags"]))


def movement_danger(fight, actor, indices):
    """Soft costs for active harmful areas; costs never consume real MP.

    Inspect only installed prototypes and their bounded effect closures. Native
    XY/radius geometry and recipient relations are retained. Pure buffs, heals,
    portals and mechanically inert areas do not become hazards merely by type.
    """
    from wakfu_server.combat_battleground_border import verify_battleground_border
    from wakfu_server.combat_effect_area_geometry import (
        contains_area_actor,
        refresh_area_geometry,
    )

    raw = [
        row
        for row in getattr(fight, "native_effect_areas", {}).values()
        if isinstance(row, dict)
        and row.get("remaining_activations", -1) != 0
        and not row.get("executing", False)
    ]
    hazards, definitions, effects, registry = [], None, None, None
    for row in raw:
        check()
        if row.get("native_area_contract") == "faP":
            verify_battleground_border(fight, row)
            hazards.append(row)
            continue
        if "reference" not in row:
            continue
        if definitions is None:
            from wakfu_server.combat_effect_area import native_effect_areas

            definitions = native_effect_areas()
        definition = definitions.get(str(row["reference"]))
        if not isinstance(definition, Mapping):
            continue
        kind = definition.get("type")
        if (
            kind in ("SIMPLE", "WALL", "FAKE_FIGHTER", "PORTAL")
            or row.get("native_type_id") == 19
        ):
            continue
        masks = set(definition.get("entry_masks", ()))
        if not masks.intersection((10001, 10008, 10000, 2243)):
            continue
        if kind == "HOUR" and actor.id != row.get("owner_id"):
            continue
        if row.get("native_area_contract") == "faN" and actor.id == row.get("owner_id"):
            continue
        if row.get("native_area_contract") == "fbc":
            from wakfu_server.combat_trap_area import trap_owner_movement_allowed

            if not trap_owner_movement_allowed(
                row,
                definition,
                target_id=actor.id,
                current_id=actor.id,
                event_ids=(10001, 10008),
            ):
                continue
            # The movement guard verified the fbc constructor. Do not reveal
            # an unseen trap's footprint through the planner's route costs.
            if trap_hidden_from(fight, actor, row):
                continue
        if effects is None:
            from wakfu_server.combat_effect_area_catalog import area_effect_catalog
            from wakfu_server.combat_static_catalogs import characteristic_registry

            effects = area_effect_catalog()["effects"]
            registry = characteristic_registry().get("effects", {})
        from wakfu_server.combat_area_property import area_properties

        if 1 in area_properties(row, definition):
            if row.get("native_fight_affiliation") == effective_affiliation(
                fight, actor
            ):
                from wakfu_server.combat_area_contact_policy import (
                    permits_ally_contact_consumption,
                )

                if not permits_ally_contact_consumption(row, definition, effects):
                    continue
        if _area_harmful(fight, actor, row, definition, effects, registry):
            private = dict(row)
            refresh_area_geometry(fight, private)
            hazards.append(private)
    result = []
    for cell, index in indices.items() if hazards else ():
        check()
        cost = 3 * sum(
            contains_area_actor(row, cell, actor.physical_radius) for row in hazards
        )
        if cost:
            result.append(dict(cell=index, cost=cost))
    return result


def portal_edges(oracle, indices, properties):
    """Observed native gate pairs, explicitly labelled as one-MP travel.

    Walking onto an entry does not teleport. These labels must be translated
    into portal_travel actions, never ordinary nonadjacent movement packets.
    """
    fight, actor = oracle.runtime.fight, oracle.runtime.fight.current
    raw = getattr(fight, "native_effect_areas", {})
    if (
        actor.mp < 1
        or properties.intersection({3, 88, 105})
        or not any(
            isinstance(row, dict) and row.get("native_type_id") == 19
            for row in raw.values()
        )
    ):
        return []
    from wakfu_server.combat_carrying import carrying_relations
    from wakfu_server.combat_effect_area_geometry import contains_area_cell
    from wakfu_server.combat_portal_travel import portal_network_pair
    from ..native.native_portal_travel import _visible_gates

    if carrying_relations(fight, actor)["is_carried"]:
        return []
    # The native area reader may refresh geometry. Keep it private exactly as
    # the existing native gate certification does, preserving the live source.
    private = oracle.fork(runtime=oracle.runtime)
    gates = _visible_gates(oracle, private)
    cells = {
        cell: tuple(row for row in gates if contains_area_cell(row, cell))
        for cell in indices
    }
    endpoints = {cell: rows for cell, rows in cells.items() if rows}
    result = []
    for origin, entries in endpoints.items():
        check()
        for destination, exits in endpoints.items():
            if origin == destination:
                continue
            pair = portal_network_pair(entries, exits)
            if pair is not None:
                result.append(
                    dict(
                        fromCell=indices[origin],
                        toCell=indices[destination],
                        entryUid=pair[0],
                        exitUid=pair[1],
                    )
                )
    return result


def semantic_rows(compiled, roots, level):
    """Project named semantics only; native effect IDs never become Dofus IDs.

    These are advisory summaries, not an alternate interpreter. Missing or
    conditional semantics remain explicit and do not remove the owned spell.
    """
    from wakfu_server.combat_definitions import effect_profile
    from .jondo_native_amount import (
        project_native_amount,
        project_group_children,
        immediate_transfer_damage,
        immediate_group_damage_area,
        self_group_damage,
        protect_health_geometry,
        source_binding_proof,
        health_eligibility_proof,
        legacy_heal_fallback,
    )
    from wakfu_server.combat_damage_contracts import DAMAGE_FAMILIES, HEAL_ELEMENTS
    from wakfu_server.combat_effect_targets import native_selector_policy
    from .jondo_area import area_projection
    from wakfu_server.combat_static_catalogs import characteristic_registry
    from wakfu_server.combat_current_stat_parameters import stat_parameters
    from wakfu_server.combat_effect_resolver import variant_accepts

    registry = characteristic_registry().get("effects", {})
    rows, unknown, seen = [], [], set()
    source_bindings = source_binding_proof(compiled.effects, roots, level)
    eligibility = health_eligibility_proof(
        compiled.effects, roots, level, source_bindings
    )
    centered_damage = self_group_damage(compiled.effects, roots, level)
    inherited_damage_areas = {}
    pending = [(reference, False) for reference in roots]
    while pending and len(seen) < 128:
        check()
        reference, inherited_condition = pending.pop()
        if reference in seen:
            continue
        seen.add(reference)
        effect = compiled.effects.get(str(reference))
        if not isinstance(effect, Mapping):
            unknown.append("missing_effect:" + str(reference))
            continue
        try:
            if (
                not effect.get("minimum_level", -32768)
                <= level
                <= effect.get("maximum_level", 32767)
            ):
                continue
            # The native AI cast entry explicitly uses critical=False. Both
            # normal and critical roots exist in the native casting table;
            # select through the same resolver before following child roots.
            if not variant_accepts(effect, "EFFECTS_ONLY"):
                continue
            conditional = (
                inherited_condition
                or bool(effect.get("criteria"))
                or effect["effect_class"] == 349
            )
            children = effect.get("children", ())
            if effect["effect_class"] == 330:
                root = reference in roots
                # A call prefix does not certify the parent's entire target
                # population or establish the absence of a possible self-heal.
                unknown.append("unsupported_semantic_family:330")
                _, children, uncertainty = project_group_children(
                    effect, effect_profile(effect, level), compiled.effects, root=root
                )
                if uncertainty:
                    unknown.append(f"{uncertainty}:{reference}")
                if root and children:
                    inherited = immediate_group_damage_area(
                        effect, compiled.effects, level
                    )
                    if inherited:
                        inherited_damage_areas[inherited[0]] = inherited[1]
                # Select the prefix before filtering any child. The stack
                # then visits it in the same order as native dispatch.
                pending.extend((child, conditional) for child in reversed(children))
                continue
            transfer = (
                immediate_transfer_damage(effect, compiled.effects, level)
                if effect["effect_class"] == 865 and reference in roots
                else None
            )
            if transfer is not None:
                # The first runner receives the parent's selected actor explicitly.
                # The second runner consumes its actual result during execution.
                pending.append((children[1], True))
                reference, effect, target_summon = transfer
            else:
                pending.extend((child, conditional) for child in children)
            family = effect["effect_class"]
            profile = effect_profile(effect, level)
            policy = native_selector_policy(effect)
            relations = sorted(policy["relations"])
            # Preserve exact native XY footprints rather than rounding cones,
            # rings and crosses into a guessed circular Jondo zone.
            area = inherited_damage_areas.get(reference) or area_projection(effect)
            if reference in centered_damage:
                area, target_summon = centered_damage[reference]
                conditional = inherited_condition
            kind, amount, element = None, None, "physical"
            native_amount = {}
            row_in_area = policy["in_area"]
            if family in DAMAGE_FAMILIES or family in HEAL_ELEMENTS:
                kind = "damage" if family in DAMAGE_FAMILIES else "heal"
                binding = (
                    transfer is not None
                    or reference in centered_damage
                    or reference in inherited_damage_areas
                    or source_bindings.get(reference, False)
                )
                native_amount = project_native_amount(
                    effect, level, source_binding_known=binding
                )
                if (
                    transfer is not None or reference in centered_damage
                ) and target_summon is not None:
                    native_amount["nativeTargetSummon"] = target_summon
                legacy_heal = legacy_heal_fallback(
                    effect,
                    native_amount,
                    source_known=binding,
                    conditional=conditional,
                    eligibility=eligibility.get(reference, False),
                )
                if eligibility.get(reference):
                    native_amount["nativeHealthEligibility"] = dict(
                        version=1, targetNotCarried=True
                    )
                if not binding and not legacy_heal:
                    conditional = True
                    unknown.append("native_source_binding_unproven:" + str(reference))
                amount = native_amount.pop("amount")
                if legacy_heal:
                    amount = native_amount["nativeBase"]["value"]
                    native_amount = {}
                if not legacy_heal and (
                    "nativeHealing" in native_amount
                    or native_amount["nativeBase"]["kind"]
                ):
                    area = protect_health_geometry(area, row_in_area)
                    row_in_area = True
                element = (
                    {
                        1: "physical",
                        2: "fire",
                        3: "earth",
                        4: "water",
                        5: "air",
                        6: "light",
                    }.get(HEAL_ELEMENTS[family], "physical")
                    if kind == "heal" and not legacy_heal
                    else {
                        2: "fire",
                        3: "earth",
                        4: "water",
                        5: "air",
                        917: "stasis",
                        1083: "light",
                    }.get(family, "physical")
                )
            else:
                metadata = registry.get(str(family), {})
                statistic, operation = metadata.get("fixed_stat_id"), metadata.get(
                    "operation"
                )
                kind = {
                    (2, "gain_current"): "gain_ap",
                    (3, "gain_current"): "gain_mp",
                    (2, "lose_current"): "remove_ap",
                    (3, "lose_current"): "remove_mp",
                }.get((statistic, operation))
                if kind is not None and profile["parameters"]:
                    values = stat_parameters(
                        effect["parameters"],
                        level,
                        registered_stat_id=statistic,
                        percent_default=bool(metadata.get("percent_default", False)),
                        trigger_value=None,
                    )
                    if values["percent"]:
                        raise ValueError("percent_stat_requires_native_target_context")
                    amount = values["requested"]
            if kind is None or type(amount) is not int:
                raise ValueError("unsupported_semantic_family:" + str(family))
            if conditional:
                unknown.append("conditional_effect:" + str(reference))
            for relation in relations:
                rows.append(
                    dict(
                        kind=kind,
                        amount=amount,
                        target=relation,
                        element=element,
                        zoneRadius=0,
                        **area,
                        probability=profile["probability"],
                        conditional=conditional,
                        nativeInArea=row_in_area,
                        confidence=(
                            "conditional"
                            if conditional or profile["probability"] < 100
                            else "known"
                        ),
                        nativeReference=reference,
                        **native_amount,
                    )
                )
        except (ValueError, TypeError, KeyError, IndexError) as error:
            unknown.append(str(error))
    if pending:
        unknown.append("semantic_projection_node_limit")
    return rows, sorted(set(unknown))


def direct_los_rule(table):
    """Certify direct LOS only when every selectable branch requires it."""
    return (
        table.get("line_of_sight") is True
        and isinstance(table.get("conditional"), (list, tuple))
        and isinstance(table.get("categories"), (list, tuple))
        and not table["categories"]
        and all(
            isinstance(branch, dict) and branch.get("line_of_sight") is True
            for branch in table["conditional"]
        )
    )


def direct_alignment_diagonal(table):
    """Return the diagonal flag only for a target-invariant casting rule."""
    if (
        not isinstance(table, dict)
        or type(table.get("linear")) is not bool
        or type(table.get("diagonal")) is not bool
        or not isinstance(table.get("conditional"), (list, tuple))
        or table["conditional"]
        or not isinstance(table.get("categories"), (list, tuple))
        or table["categories"]
    ):
        return None
    return table["diagonal"]


def direct_linear_path_rule(table):
    """Certify only the unambiguous, static physical Sn branch."""
    return (
        isinstance(table, dict)
        and table.get("linear") is True
        and table.get("diagonal") is False
        and table.get("linear_path") is True
        and table.get("path_option") is False
        and isinstance(table.get("conditional"), (list, tuple))
        and not table["conditional"]
        and isinstance(table.get("categories"), (list, tuple))
        and not table["categories"]
    )


def native_linear_path_blocked_receipts(
    columns, actor, visible, indices, native_instance, map_id
):
    """Bounded static rejection evidence from columns already used by snapshot."""
    from wakfu_server.combat_sn_path import NativeSnColumns, NativeSnPathAuthority
    from wakfu_server.combat_conditions import UnknownCondition

    source = getattr(actor, "native_physical_position", None)
    origin = getattr(actor, "position", None)
    if (
        type(columns) is not NativeSnColumns
        or type(columns.chunks) is not tuple
        or len(columns.chunks) > 256
        or type(native_instance) is not int
        or native_instance != map_id
        or columns.map_id != map_id
        or not isinstance(source, (tuple, list))
        or not isinstance(origin, (tuple, list))
        or len(source) != 3
        or tuple(source) != tuple(origin)
        or tuple(origin) not in indices
        or getattr(actor, "physical_radius", None) != 0
    ):
        return []
    result, attempts = [], 0
    for reviewed, target in enumerate(visible):
        if reviewed >= 64 or attempts >= 8:
            break
        check()
        if target.id == actor.id or target.hp <= 0:
            continue
        point = tuple(target.position)
        if len(point) != 3 or point not in indices:
            continue
        dx, dy = abs(point[0] - origin[0]), abs(point[1] - origin[1])
        if dx and dy or not 1 <= dx + dy <= 8:
            continue
        attempts += 1
        try:
            path = NativeSnPathAuthority(
                source=tuple(source),
                target=point,
                height=actor.native_los_height,
                radius=actor.physical_radius,
                jump=actor.native_jump_height,
                physical_column=columns.column,
                is_qi=True,
                target_obstacle_present=False,
            )
            if path(False) is False:
                result.append([indices[tuple(origin)], indices[point], target.id])
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            UnknownCondition,
        ):
            continue
    return result


def direct_allow_self(table):
    """Read the self-range exception only for a target-invariant rule."""
    if (
        not isinstance(table, dict)
        or type(table.get("allow_self")) is not bool
        or not isinstance(table.get("conditional"), (list, tuple))
        or table["conditional"]
        or not isinstance(table.get("categories"), (list, tuple))
        or table["categories"]
    ):
        return None
    return table["allow_self"]


def invariant_summon_casting(table, rule, costs, ranges):
    """Only reuse a prior projection with unchanged native costs and range."""
    return (
        not table.get("conditional")
        and not table.get("categories")
        and table.get("range_modifiable") is False
        and tuple(rule["costs"].get(key) for key in ("ap", "mp", "wp"))
        == tuple(costs[:3])
        and rule["minimum"] == ranges[0]
        and rule["maximum"] == ranges[1]
    )


def native_static_los_target(
    enabled,
    native_instance,
    map_id,
    actor_id,
    actor_position,
    origin,
    ray_origin,
    ray_target,
    candidate,
):
    """Select only the original actor/target context for a static LOS receipt."""
    height = getattr(candidate, "native_los_height", None)
    identity = getattr(candidate, "id", None)
    if (
        enabled is not True
        or type(native_instance) is not int
        or type(map_id) is not int
        or native_instance != map_id
        or tuple(origin) != tuple(actor_position)
        or tuple(ray_origin) != tuple(origin)
        or type(identity) is not int
        or identity == actor_id
        or tuple(getattr(candidate, "position", ())) != tuple(ray_target)
        or abs(ray_origin[0] - ray_target[0]) + abs(ray_origin[1] - ray_target[1]) != 1
        or type(height) is not int
        or not -128 <= height <= 8
    ):
        return None
    return identity


def native_static_los_receipt(indices, origin, target, identity, visible, observations):
    """Emit only an observed two-ray static failure; cache hits stay unknown."""
    if (
        identity is None
        or visible is not False
        or len(observations) != 1
        or len(observations[0]) != 2
        or any(clear for clear, _ in observations[0])
    ):
        return None
    return [indices[origin], indices[target], identity]


def projected_no_self_heal(rows, unknown):
    """Certify recipient absence only when all other projections are accounted for."""
    healing = [row for row in rows if row.get("kind") == "heal"]
    if any(row.get("target") not in ("ally", "enemy") for row in healing):
        return False
    references = {str(row.get("nativeReference")) for row in rows}
    return all(
        isinstance(reason, str)
        and reason.startswith("conditional_effect:")
        and reason.removeprefix("conditional_effect:") in references
        for reason in unknown
    )


def direct_health_order(compiled, roots, rows, unknown, level):
    """Prove a direct projected health-only root sequence, or leave it unknown."""
    if (
        unknown
        or len(roots) < 2
        or len(set(roots)) != len(roots)
        or len(rows) != len(roots)
    ):
        return rows, False
    by_reference = {row.get("nativeReference"): row for row in rows}
    if len(by_reference) != len(rows) or set(by_reference) != set(roots):
        return rows, False
    ordered = [by_reference[reference] for reference in roots]
    if {row.get("kind") for row in ordered} != {"damage", "heal"} or any(
        row.get("target") != "enemy"
        or row.get("conditional") is not False
        or row.get("probability") != 100
        or "nativeBase" not in row
        for row in ordered
    ):
        return rows, False
    for reference in roots:
        effect = compiled.effects.get(str(reference))
        if (
            not isinstance(effect, Mapping)
            or not isinstance(effect.get("children"), (list, tuple))
            or effect["children"]
            or "criteria" not in effect
            or effect["criteria"] not in (None, "")
            or type(effect.get("variant")) is not int
            or effect["variant"] != 0
        ):
            return rows, False
        masks = effect.get("target_masks")
        if (
            not isinstance(masks, (list, tuple))
            or len(masks) != 7
            or any(
                mask is not None
                and (not isinstance(mask, (list, tuple, set, frozenset)) or mask)
                for mask in masks
            )
        ):
            return rows, False
        # The native eVy/eVI timing calculation is identically zero at every
        # level when all four coefficients are zero. Reject every other timing
        # rather than importing runtime catalogs or assuming no delay.
        timing = effect.get("native_timing_definition")
        if (
            type(effect.get("native_execution_mode")) is not int
            or effect["native_execution_mode"] != 2
            or effect.get("native_definition_class") not in ("eVy", "eVI")
            or not isinstance(timing, Mapping)
            or any(
                type(timing.get(key)) not in (int, float) or timing[key] != 0
                for key in ("ryE", "ryF", "ryH", "ryI")
            )
        ):
            return rows, False
    return ordered, True


def summarize(rows, unknown):
    values = dict(
        damage=0,
        heal=0,
        removal=0,
        buff=0,
        utility=0,
        summons=False,
        element="physical",
        hurtsAllies=False,
    )
    seen = set()
    for row in rows:
        values["hurtsAllies"] |= row["kind"] == "damage" and row["target"] in (
            "self",
            "ally",
        )
        identity = row["nativeReference"], row["kind"]
        if identity in seen:
            continue
        seen.add(identity)
        field = {
            "damage": "damage",
            "heal": "heal",
            "gain_ap": "buff",
            "gain_mp": "buff",
            "remove_ap": "removal",
            "remove_mp": "removal",
        }.get(row["kind"])
        if field is not None:
            values[field] += max(0, row["amount"])
        if row["kind"] == "damage":
            values["element"] = row["element"]
    if unknown and not any(
        values[name] for name in ("damage", "heal", "removal", "buff")
    ):
        # Match Jondo's pure-mechanics exploration category without pretending
        # this is native damage or a qualified effect forecast.
        values["utility"] = 1
    return values


def utility_targets(compiled, roots, level, *, rule=None):
    """Describe actual native recipient relations without inventing a benefit.

    Cast aim and effect recipient are distinct: a zero-range hostile aura is
    aimed at self even though its native selector affects enemies only.
    """
    from wakfu_server.combat_effect_resolver import variant_accepts
    from wakfu_server.combat_effect_targets import native_selector_policy
    from wakfu_server.combat_published_catalogs import pending_effect

    relations, seen, pending, unknown = set(), set(), list(roots), False
    while pending and len(seen) < 128:
        check()
        reference = pending.pop()
        if reference in seen:
            continue
        seen.add(reference)
        effect = pending_effect(
            compiled.effects, str(reference), pending, 128 - len(seen)
        )
        if not isinstance(effect, Mapping):
            unknown = True
            continue
        try:
            if (
                not effect.get("minimum_level", -32768)
                <= level
                <= effect.get("maximum_level", 32767)
            ):
                continue
            if not variant_accepts(effect, "EFFECTS_ONLY"):
                continue
            relations.update(native_selector_policy(effect)["relations"])
            pending.extend(effect.get("children", ()))
        except (ValueError, TypeError, KeyError):
            unknown = True
    unknown = unknown or bool(pending)
    aims = set(relations)
    basis = "mixed_or_unknown"
    if rule is not None and rule["maximum"] <= 0:
        aims, basis = {"self"}, "self_aim_zero_range"
    elif rule is not None and rule.get("allow_self") is False:
        aims.discard("self")
    enemy_only = aims == {"enemy"} and not unknown
    if enemy_only:
        basis = "exclusive_enemy"
    elif aims == {"self"} and not unknown and basis != "self_aim_zero_range":
        basis = "exclusive_self"
    elif aims == {"ally"} and not unknown:
        basis = "exclusive_ally"
    return dict(
        utilityOnEnemies=enemy_only,
        utilityTargets=sorted(aims),
        utilityEffectRelations=sorted(relations),
        utilityTargetBasis=basis,
        utilityTargetUnknown=unknown,
    )


def _remaining_cooldown(fight, state, spell):
    last = state.get("last", {}).get(str(spell["id"]))
    interval = spell.get("interval", 0)
    if last is None or interval == 0:
        return 0
    if interval < 0:
        return 2**30
    return max(0, interval - (fight.native_table_turn - last))


def _support_spent(fight, actor, spell):
    """Only prune support work the host skips before looking at any aim."""
    state = getattr(fight, "native_spell_usage", {}).get(str(actor.id), {})
    if _remaining_cooldown(fight, state, spell):
        return True
    limit = spell.get("perTurn", 0)
    return (
        limit > 0
        and state.get("turn") == actor.turn_count
        and state.get("casts", {}).get(str(spell["id"]), 0) >= limit
    )


def usage_rows(fight, actor, spells):
    state = getattr(fight, "native_spell_usage", {}).get(str(actor.id), {})
    current = state.get("turn") == actor.turn_count
    result = []
    # Native counters intentionally omit spells without enabled per-turn
    # limits. Successful NPC events provide the complete observed turn count
    # needed by Jondo's once-per-turn support policy without changing limits.
    observed = {}
    for event in getattr(fight, "events", ()):
        if (
            event.get("kind") == "npc_cast"
            and event.get("actor_id") == actor.id
            and event.get("turn_id") == fight.turn_id
        ):
            key = str(event["spell_id"])
            observed[key] = observed.get(key, 0) + 1
    for spell in spells:
        reference = str(spell["id"])
        record = dict(
            spellId=spell["id"],
            count=max(
                observed.get(reference, 0),
                state.get("casts", {}).get(reference, 0) if current else 0,
            ),
            remainingCooldown=_remaining_cooldown(fight, state, spell),
        )
        result.append(record)
        if not current:
            continue
        for target, count in state.get("targets", {}).get(reference, {}).items():
            try:
                identity = ast.literal_eval(target)
            except (ValueError, SyntaxError, TypeError):
                continue
            if type(identity) is int:
                target_id = identity
            elif (
                isinstance(identity, tuple)
                and len(identity) == 2
                and identity[0] == "actor"
                and type(identity[1]) is int
            ):
                target_id = identity[1]
            else:
                continue
            result.append(dict(record, targetId=target_id, targetCount=count))
    return result


def _coordination_projection(runtime, actor, visible_ids, indices):
    """Project only confirmed, currently visible team facts as advisory IDs."""
    from ..planning.team_blackboard import team_context

    fight = runtime.fight
    team = effective_affiliation(fight, actor)
    empty = dict(
        actorId=actor.id,
        team=team,
        focusId=None,
        actorBlocksNativeLos=None,
        corridors=[],
    )
    ignored = getattr(fight, "native_los_ignored_affiliations", frozenset())
    obstacle = getattr(actor, "native_obstacle_id", None)
    if (
        isinstance(ignored, frozenset)
        and all(type(value) is int and -128 <= value <= 127 for value in ignored)
        and type(obstacle) is int
    ):
        empty["actorBlocksNativeLos"] = obstacle not in ignored
    try:
        context = team_context(fight, runtime.tactical_encounter_id, actor.id)
        focus = context.get("focusId")
        if type(focus) is int and focus in visible_ids:
            empty["focusId"] = focus
        for row in context.get("corridors", ())[:64]:
            if (
                row.get("ownerId") not in visible_ids
                or row.get("targetId") not in visible_ids
            ):
                continue
            cells = [indices.get(tuple(cell)) for cell in row["cells"]]
            if any(cell is None for cell in cells):
                continue
            empty["corridors"].append(
                dict(ownerId=row["ownerId"], targetId=row["targetId"], cells=cells)
            )
    except (AttributeError, KeyError, TypeError, ValueError):
        # Missing optional team advice never prevents a native turn.
        empty["focusId"], empty["corridors"] = None, []
    return empty


def _potential_tacklers(fight, actor, actor_contexts, authority):
    """Narrow the contact scan using the same master team as native tackle."""
    from wakfu_server.combat_ordinary_authority import pure_ordinary_callback
    from wakfu_server.combat_summon import RegisteredSummonAuthority

    others = [other for other in fight.actors.values() if other.id != actor.id]
    if (
        type(authority) is not RegisteredSummonAuthority
        or "condition_projection" in vars(authority)
        or not pure_ordinary_callback(authority.ordinary, authority.ordinary)
    ):
        return others

    def team(candidate):
        # The projected actors belong to this one snapshot. Changing an origin
        # changes contact and facing, but does not change the native master.
        context = actor_contexts.get(candidate.id)
        if context is None:
            return None
        targeting = context[0].targeting
        if "dpu_id" not in targeting:
            return None
        master = targeting["dpu_id"]
        owner = fight.actors.get(candidate.id if master is None else master)
        return owner.team if owner is not None and type(owner.team) is int else None

    own = team(actor)
    if own is None:
        return others
    return [other for other in others if team(other) != own]


def _point_tackle_costs(fight, actor, reachable, adjacency, others, provider):
    """Read independent point departures in one native capture per snapshot."""
    from wakfu_server.combat_tackle_movement import (
        _contact,
        can_capture_departures,
        movement_tackle_cost,
    )

    # Only positive radii consume a tackler for later departures. Carrying
    # relocates a second actor, so it still needs each private origin view.
    if (
        not 2 <= len(reachable) <= 256
        or any(a.physical_radius != 0 for a in fight.actors.values())
        or getattr(actor, "native_carried_actor_id", None) is not None
        or getattr(actor, "native_carrier_id", None) is not None
    ):
        return {}
    private = copy(fight)
    private.native_rail_movement_authority = provider
    if not can_capture_departures(private):
        return {}
    origins = [
        cell
        for cell in reachable
        if adjacency.get(cell)
        and any(_contact(other.position, cell, 0, 0) for other in others)
    ]
    if len(origins) < 2:
        return {}
    private.actors = dict(fight.actors)
    traveler = copy(actor)
    traveler.position = origins[0]
    private.actors[actor.id] = traveler
    # fei evaluates the starting cell and each subsequent departure. Only
    # the independent from-cell costs are used, never the aggregate or path.
    departures = []
    movement_tackle_cost(
        private,
        traveler,
        [*origins[1:], adjacency[origins[-1]][0]],
        capture=departures,
    )
    return {row["from_cell"]: (row["ap"], row["mp"]) for row in departures}


def _tackle_departure(fight, traveler, neighbor, cell, contact_bits, remaining):
    """Project native loss after prior large-body contacts on the same walk."""
    from wakfu_server.combat_tackle_movement import (
        movement_tackle_cost,
        native_tackle_loss,
    )

    if not contact_bits or remaining <= 0:
        ap, mp = movement_tackle_cost(fight, traveler, [neighbor])
        return dict(cell=cell, ap=ap, mp=mp)
    capture = []
    ap, mp = movement_tackle_cost(fight, traveler, [neighbor], capture=capture)
    row = dict(cell=cell, ap=ap, mp=mp)
    if not capture:
        return row
    identities = capture[0]["causer_ids"]
    mask = 0
    for identity in identities:
        mask |= contact_bits.get(identity, 0)
    # Keep the ordinary aggregate on crowded cells or exhausted snapshots.
    # At most seven extra costs per cell, regardless of the encounter size.
    if not mask or mask.bit_count() > 3 or (1 << mask.bit_count()) - 1 > remaining:
        return row
    if len(identities) == 1:
        return dict(row, once=mask, after=[[mask, 0, 0]])

    from wakfu_server.combat_ordinary_authority import native_facing

    contacts = [
        (
            contact_bits.get(i, 0),
            fight.actors[i].effect_stats[7],
            native_facing(traveler, fight.actors[i]),
        )
        for i in identities
    ]
    # Native lock weights and the strongest facing both change when a
    # contact drops out. Subtracting its individual AP/MP would be incorrect.
    after = []
    paid = mask
    while paid:
        locks, facings = [], set()
        for bit, lock, facing in contacts:
            if not paid & bit:
                locks.append(lock)
                facings.add(facing)
        heading = (
            "FRONT" if "FRONT" in facings else "SIDE" if "SIDE" in facings else "BACK"
        )
        loss = native_tackle_loss(
            locks, traveler.effect_stats[8], traveler.effective_level, heading
        )
        after.append([paid, *loss])
        paid = (paid - 1) & mask
    return dict(row, once=mask, after=after)


def _self_cost_context(adapter, fight, actor, spell, level, table, cache):
    """Share only caster facts for unconditional tables within one snapshot."""
    from wakfu_server.combat_runtime_adapter import NativeServerRuntimeAdapter

    key = ("self_cost_caster", actor.id, tuple(actor.position))
    if key in cache and level > 0 and table.get("conditional") == []:
        from wakfu_server.combat_spell_usage import native_limits

        usage = native_limits().get(str(spell))
        if isinstance(usage, Mapping) and usage.get("conditional") == []:
            return cache[key]
    context = adapter.cast_condition(
        fight, dict(actor_id=actor.id, spell_uid=spell, target=tuple(actor.position))
    )
    if key in cache or type(adapter) is not NativeServerRuntimeAdapter:
        return context
    from wakfu_server import combat_input_observation as observation
    from wakfu_server.combat_conditions import ConditionContext
    from wakfu_server.combat_ordinary_authority import (
        OrdinaryConditionCellQuery,
        ordinary_cast_authority,
    )
    from wakfu_server.combat_summon import pure_movement_authority

    query = getattr(adapter.cast, "condition_cell_query", None)
    if (
        type(query) is OrdinaryConditionCellQuery
        and query.admitted(adapter)
        and query.created_by is ordinary_cast_authority
        and not {"cast_condition", "condition", "_actor"}.intersection(vars(adapter))
        and pure_movement_authority(adapter.actor_authority)
        and observation._active.get() is None
        and observation._replaying.get() is None
        and type(context) is ConditionContext
        and getattr(context.actors.get("caster"), "is_native_ehg", None) is True
    ):
        # Never share a target or a callback bound to the previous spell.
        # This projection only supplies range, summon and caster facts.
        cache[key] = ConditionContext(actors={"caster": context.actors["caster"]})
    return context


def build_snapshot(oracle, *, excluded_actions=(), budget_ms=500, geometry_sink=None):
    from wakfu_server.combat_source_parent_index import read_only_source_parents

    with read_only_source_parents(oracle.runtime.fight):
        return _build_snapshot(
            oracle,
            excluded_actions=excluded_actions,
            budget_ms=budget_ms,
            geometry_sink=geometry_sink,
        )


def _build_snapshot(oracle, *, excluded_actions, budget_ms, geometry_sink=None):
    from .jondo_native_hp import readonly_hp_projection, readonly_healing_projection
    from wakfu_server.combat_spell_usage import limits
    from wakfu_server.combat_native_spell_casting import (
        definition,
        native_casting_table,
    )
    from wakfu_server.combat_casting_range import resolve_range
    from wakfu_server.combat_tackle_movement import movement_tackle_cost
    from .jondo_los import casting_visible
    from wakfu_server.combat_los_geometry import prepare_los_geometry
    from wakfu_server.combat_obstacle_condition import footprint
    from wakfu_server.combat_carrying import carrying_relations

    runtime, fight = oracle.runtime, oracle.runtime.fight
    actor = fight.current
    baseline = source(oracle)
    from .jondo_los_cache import cache_for_oracle, forward_visibility

    advisory_cache = cache_for_oracle(oracle, baseline)
    if advisory_cache is not None:
        advisory_cache = advisory_cache.snapshot_session()
    cache_kwargs = (
        dict(advisory_cache=advisory_cache) if advisory_cache is not None else {}
    )
    from .jondo_geometry import geometry_projection, body_extra_cells

    geometry = geometry_projection(fight, catalog_revision=baseline["catalogRevision"])
    cells, indices = geometry.cells, geometry.indices
    from wakfu_server.combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

    retired = hidden_snapshot_actor_ids(fight)
    presented_actors = tuple(a for a in fight.actors.values() if a.id not in retired)
    factory, adapter = oracle.factory(fight, runtime.action_id + 1, random.Random(0))
    properties, actor_contexts = {}, {}
    project_condition = getattr(adapter.actor_authority, "condition_projection", None)
    for candidate in presented_actors:
        if candidate.hp <= 0:
            continue
        if callable(project_condition):
            try:
                metadata, world, fight_properties = project_condition(fight, candidate)
                if isinstance(fight_properties, (set, frozenset)):
                    properties[candidate.id] = fight_properties
                    actor_contexts[candidate.id] = metadata, world
                    continue
            except (ValueError, TypeError, KeyError, AttributeError):
                # Optional world-property evidence must not block an actor
                # whose existing ordinary fight-property reader still works.
                pass
        properties[candidate.id] = adapter.actor_authority.properties(fight, candidate)
    hidden = {
        a.id
        for a in presented_actors
        if a.hp > 0
        and effective_affiliation(fight, a) != effective_affiliation(fight, actor)
        and {5, 18}.intersection(properties.get(a.id) or ())
    }
    visible = [a for a in presented_actors if a.id not in hidden]
    hp_definition = None
    if any(
        isinstance(getattr(a, "effect_minima", None), dict) and 1 in a.effect_minima
        for a in visible
    ):
        from wakfu_server.combat_character_copy_metadata import (
            native_copy_characteristics,
        )

        try:
            hp_definition = native_copy_characteristics()["fresh_characteristics"]["1"]
        except (ValueError, KeyError, TypeError):
            # Missing optional bounds never become a guessed floor or raw HP.
            pass
    prisoner_mechanic = oracle.descriptor(fight, actor).get("ref", 0) in (4251, 4280)
    actors = []
    for candidate in visible:
        if tuple(candidate.position) not in indices:
            if candidate.hp <= 0:
                continue
            raise ValueError("Jondo actor lies outside authoritative XYZ geometry")
        registration = getattr(fight, "native_summon_registrations", {}).get(
            candidate.id, {}
        )
        companion = getattr(fight, "native_companion_sources", {}).get(
            str(candidate.id), {}
        )
        descriptor = oracle.descriptor(fight, candidate)
        native_hp = readonly_hp_projection(candidate, hp_definition=hp_definition)
        native_footprint = frozenset(
            footprint(candidate.position, candidate.physical_radius)
        )
        extra_cells = body_extra_cells(geometry, candidate.position, native_footprint)
        # Omit ordinary defaults to keep legacy snapshots compact.
        resource_bounds = {}
        minima = getattr(candidate, "effect_minima", None)
        frozen = getattr(candidate, "effect_frozen", None)
        for stat, name in ((2, "Ap"), (3, "Mp")):
            minimum = minima.get(stat) if isinstance(minima, dict) else None
            if type(minimum) is int and minimum > 0:
                resource_bounds[f"native{name}Minimum"] = minimum
            if isinstance(frozen, (set, frozenset, list, tuple)) and stat in frozen:
                resource_bounds[f"native{name}Frozen"] = True
        actors.append(
            dict(
                id=candidate.id,
                team=effective_affiliation(fight, candidate),
                cell=indices[tuple(candidate.position)],
                hp=candidate.hp,
                maxHp=candidate.max_hp,
                ap=candidate.ap,
                mp=candidate.mp,
                maxAp=candidate.max_ap,
                maxMp=candidate.max_mp,
                **resource_bounds,
                wp=candidate.effect_stats[4],
                maxWp=candidate.effect_maxima[4],
                virtualHpMax=candidate.effect_maxima[92],
                armor=candidate.effect_stats[97],
                extraCells=extra_cells,
                physicalRadius=candidate.physical_radius,
                level=candidate.effective_level,
                direction=candidate.direction,
                registeredSummon=candidate.id
                in getattr(fight, "native_summon_registrations", {}),
                isPlayer=candidate.controlled,
                monsterRef=descriptor.get("ref", 0),
                breed=descriptor.get("breed", 0) if candidate.controlled else 0,
                summonerId=registration.get(
                    "caster_id", companion.get("owner_character_id")
                ),
                isCompanion=bool(companion),
                **(
                    dict(isCarrying=carrying_relations(fight, candidate)["is_carrying"])
                    if prisoner_mechanic
                    else {}
                ),
                states=[
                    dict(
                        reference=entry.reference,
                        level=entry.level,
                        duration=entry.duration,
                        casterId=entry.caster_id,
                    )
                    for entry in candidate.state_ledger.entries
                ],
                hidden=False,
                stats={
                    str(key): value for key, value in candidate.effect_stats.items()
                },
            )
        )
        if native_hp is not None:
            actors[-1]["nativeHp"] = native_hp
        if isinstance(properties.get(candidate.id), (set, frozenset)):
            actors[-1]["nativeUndead"] = 20 in properties[candidate.id]
            if 75 in properties[candidate.id]:
                actors[-1]["nativeProperty75"] = True
        metadata, world = actor_contexts.get(candidate.id, (None, None))
        actors[-1].update(
            readonly_healing_projection(
                candidate, metadata=metadata, world_properties=world
            )
        )
    from wakfu_server.combat_ai_callback_spells import deliberate_spells

    owned_actual = oracle.owned_spells(fight)
    owned = deliberate_spells(fight, owned_actual, oracle.monsters)
    spells, errors, summon_static_casting = [], [], set()
    trap_job = trap_entry = trap_worker = None
    trap_experiment = os.environ.get("WAKIA_EXPERIMENTAL_TRAP_FORECAST") == "1"
    # Dynamic support work is shared only inside this guarded snapshot.
    support_request_cache = {}
    exclusions = list(excluded_actions)
    # Resolve only the current actor's owned book. No opponent book export,
    # all-catalog publication, runtime graph or remote native query session.
    for spell, level in sorted(owned.items()):
        check()
        compiled, support_roots, support_rule, context = None, (), None, None
        entry = dict(
            id=spell,
            grade=level,
            rows=[],
            unknownProjection=[],
            utilityOnEnemies=False,
            utilityTargets=[],
            utilityEffectRelations=[],
            utilityTargetBasis="mixed_or_unknown",
            utilityTargetUnknown=True,
        )
        try:
            table, index = native_casting_table(spell, level)
            entry["nativeDirectLosRule"] = direct_los_rule(table)
            from wakfu_server.combat_npc_attack import npc_runtime_catalog

            compiled = npc_runtime_catalog(imported=True)
            support_roots = table["levels"][index][2]
            entry.update(utility_targets(compiled, support_roots, level))
            costs, ranges = table["costs"][index], table["levels"][index][:2]
            adjustment = sum(
                actor.spell_ap_cost_modifiers.get(category, 0)
                for category in table["categories"]
            )
            entry.update(
                cost=max(0, costs[0] + adjustment),
                nativeCosts=dict(
                    ap=max(0, costs[0] + adjustment),
                    mp=max(0, costs[1]),
                    wp=max(0, costs[2]),
                ),
                minRange=ranges[0],
                maxRange=ranges[1],
                needsLineOfSight=table["line_of_sight"],
                inLine=table["linear"],
                needsFreeCell=table["free_cell"],
                rangeBoostable=table["range_modifiable"],
                perTurn=0,
                perTarget=0,
                interval=0,
            )
            if direct_linear_path_rule(table):
                entry["nativeLinearPathRule"] = True
            diagonal = direct_alignment_diagonal(table)
            if diagonal is not None:
                entry["nativeDiagonal"] = diagonal
            allow_self = direct_allow_self(table)
            if allow_self is True:
                entry["nativeAllowSelf"] = True
            context = _self_cost_context(
                adapter, fight, actor, spell, level, table, support_request_cache
            )
            rule = definition(spell, level, context, actor.spell_ap_cost_modifiers)
            rule = resolve_range(rule, actor, context)
            support_roots, support_rule = rule["roots"], rule
            usage = limits(spell, level, context)
            rows, unknown = semantic_rows(compiled, rule["roots"], level)
            entry["nativeNoSelfHeal"] = projected_no_self_heal(rows, unknown)
            rows, direct_health_sequence = direct_health_order(
                compiled, rule["roots"], rows, unknown, level
            )
            entry["nativeDirectHealthSequence"] = direct_health_sequence
            entry.update(utility_targets(compiled, rule["roots"], level, rule=rule))
            entry.update(
                cost=rule["costs"]["ap"],
                nativeCosts=rule["costs"],
                minRange=rule["minimum"],
                maxRange=rule["maximum"],
                needsLineOfSight=rule["line_of_sight"],
                inLine=rule["linear"],
                needsFreeCell=rule["free_cell"]
                or (
                    rule["minimum"] > 0
                    and rule.get("allow_self") is False
                    and any(row.get("nativeGroupCenterOnCaster") for row in rows)
                ),
                rangeBoostable=False,
                perTurn=usage["per_turn"],
                perTarget=usage["per_target"],
                interval=usage["interval"],
                rows=rows,
                unknownProjection=unknown,
                selectedAt="current_caster_self_target",
                **summarize(rows, unknown),
            )
            if invariant_summon_casting(table, rule, costs, ranges):
                summon_static_casting.add((spell, level))
        except (ValueError, TypeError, KeyError, IndexError) as error:
            # Keep ownership explicit when advisory conditional evaluation is
            # unavailable; native chosen-action preparation remains decisive.
            entry.setdefault("cost", 0)
            entry.setdefault("minRange", 0)
            entry.setdefault("maxRange", 0)
            entry.update(unknownProjection=[str(error)], **summarize([], [str(error)]))
            errors.append(dict(spellId=spell, detail=str(error)))
        if compiled is not None and support_roots:
            from .jondo_capabilities import (
                project_support,
                rejected_self_cast,
                rejected_support_cells,
            )

            if not hidden and not retired:
                rejected_cast = rejected_self_cast(
                    adapter, fight, actor, entry, support_rule, support_request_cache
                )
                if rejected_cast is not None:
                    exclusions.append(rejected_cast)
                    # A zero-range root selector that rejects the caster still
                    # rejects it after walking. Do not score a global ally buff
                    # as a reason to walk toward an impossible self cast. Keep
                    # the spell, numeric rows and native usage for other readers.
                    if not any(carrying_relations(fight, actor).values()):
                        spells.append(entry)
                        continue
            if _support_spent(fight, actor, entry):
                # Keep all regular rows and usage. A future action gets a new
                # snapshot, so a cooldown reset immediately restores support.
                spells.append(entry)
                continue
            trap_roots = [] if trap_experiment else None
            entry["nativeSupport"] = project_support(
                compiled,
                support_roots,
                level,
                fight=fight,
                actor=actor,
                rule=support_rule
                or dict(
                    maximum=entry["maxRange"],
                    minimum=entry["minRange"],
                    free_cell=entry.get("needsFreeCell", False),
                ),
                context=context,
                indices=indices,
                geometry=geometry,
                actors=actors,
                request_cache=support_request_cache,
                trap_candidate_roots=trap_roots,
            )
            if not hidden:
                rejected_cells = rejected_support_cells(
                    adapter,
                    fight,
                    actor,
                    entry,
                    support_rule,
                    actors,
                    cells,
                    support_request_cache,
                    caster_context=context,
                )
                if not retired and entry["nativeSupport"].get("castAnchorRequired"):
                    from .jondo_capabilities import rejected_occupied_anchors

                    occupied = rejected_occupied_anchors(
                        adapter,
                        fight,
                        actor,
                        entry,
                        support_rule,
                        actors,
                        cells,
                        support_request_cache,
                    )
                    if occupied:
                        rejected_cells = list(
                            dict.fromkeys((*rejected_cells, *occupied))
                        )[:12]
                if rejected_cells:
                    entry["nativeSupport"]["rejectedCurrentCells"] = rejected_cells
            if trap_experiment and trap_job is None:
                # Both workers are started by the canonical World startup;
                # never start a thread or load a catalogue from an actor turn.
                import sys

                worker = sys.modules.get(
                    "wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_trap_forecast"
                )
                if worker is not None:
                    try:
                        from .jondo_trap_candidates import candidate as trap_candidate

                        job = trap_candidate(
                            oracle,
                            baseline,
                            geometry,
                            actor,
                            visible,
                            entry,
                            compiled,
                            trap_roots,
                            level,
                        )
                        if job is not None:
                            trap_job, trap_entry, trap_worker = job, entry, worker
                            ready = worker.get_or_schedule(oracle, job)
                            if ready is not None:
                                entry["nativeSupport"]["trapForecasts"] = [ready]
                    except Exception:
                        # Optional forecast must not change native fight behavior.
                        pass
        spells.append(entry)
    portals = portal_edges(oracle, indices, properties[actor.id])
    captured_sn_columns = []
    wants_sn = any(spell.get("nativeLinearPathRule") is True for spell in spells)
    # Keep the same actor's walk policy for both reachability and export.
    # The source-identity check below rejects a changed fight before publication.
    reachable, adjacency, movement_blocked = _reachable(
        fight,
        actor,
        ((cells[row["fromCell"]], cells[row["toCell"]]) for row in portals),
        geometry=geometry,
        columns_observer=captured_sn_columns.append if wants_sn else None,
        include_movement_blocked=True,
        dynamic_actor_ids=(candidate.id for candidate in visible if candidate.hp > 0),
    )
    descriptor = oracle.descriptor(fight, actor)
    # All origin views share this immutable terrain snapshot. The full source
    # identity guard still runs before any advisory observations are published.
    terrain = frozenset(fight.walkable)
    prepared_visibility = prepare_los_geometry(descriptor["map_id"], terrain)
    actor_reference = descriptor.get("ref", 0)
    special = actor_reference in _MECHANIC_MONSTERS
    aim_cells = special_aim_cells(actor, indices, visible, spells) if special else []
    areas = (
        mechanic_areas(fight, actor, indices, hidden=hidden, visible=visible)
        if special
        else []
    )
    los, tackle, static_los_blocked = [], [], []
    approach_los_blocked = []
    approach_budget = 8
    # Mask bits are opaque within one decision. Legacy planners read ap/mp.
    large = [
        a.id for a in visible if a.id != actor.id and a.hp > 0 and a.physical_radius > 0
    ]
    contact_bits = {identity: 1 << i for i, identity in enumerate(large[:31])}
    remaining_costs = 256
    has_direct_los = any(spell.get("nativeDirectLosRule") is True for spell in spells)
    actual_origin = tuple(actor.position)
    source_metadata = actor_contexts.get(actor.id, (None, None))[0]
    native_instance = getattr(source_metadata, "native_instance_id", None)
    visible_at = {
        tuple(candidate.position): candidate
        for candidate in visible
        if candidate.hp > 0
    }
    targets = {tuple(a.position) for a in visible if a.hp > 0}
    # Reuse the observed body cells already projected above. These are bounded
    # actor aims, not all board cells; own side cells are not cast origins.
    for candidate in actors:
        if candidate["hp"] > 0 and candidate["id"] != actor.id:
            targets.update(cells[index] for index in candidate["extraCells"])
    targets.update(cells[index] for index in aim_cells)
    targets.update(
        cells[index]
        for spell in spells
        for index in spell.get("nativeSupport", {}).get("candidateCells", ())
    )
    threats = {
        tuple(a.position)
        for a in visible
        if a.hp > 0
        and effective_affiliation(fight, a) != effective_affiliation(fight, actor)
    }
    from wakfu_server.combat_tackle_movement import _contact

    bodies = {
        a.id: footprint(a.position, a.physical_radius)
        for a in fight.actors.values()
        if a.hp > 0
    }
    passenger_id = getattr(actor, "native_carried_actor_id", None)

    def origin_view(origin):
        private, traveler = _position_view(fight, actor, origin)
        private.walkable = terrain
        private.native_rail_movement_authority = factory.native_rail_movement_authority
        footprints = bodies.copy()
        footprints[actor.id] = footprint(origin, actor.physical_radius)
        if passenger_id in bodies:
            passenger = private.actors[passenger_id]
            footprints[passenger_id] = footprint(
                passenger.position, passenger.physical_radius
            )
        return private, traveler, footprints

    # Keep hidden opponents and unknown affiliations. Any possible tackle
    # still uses the native authority, including all large-body payments.
    provider = factory.native_rail_movement_authority
    others = _potential_tacklers(
        fight,
        actor,
        actor_contexts,
        provider if provider is adapter.actor_authority else None,
    )
    departure_costs = _point_tackle_costs(
        fight, actor, reachable, adjacency, others, provider
    )
    for origin in reachable:
        check()
        private, traveler, footprints = origin_view(origin)
        # Cast selection asks candidate->occupied rays; repositioning also
        # asks enemy->candidate. Native heights and endpoint probes can differ
        # by direction, so measure both against this same relocated actor view.
        rays = [(origin, target) for target in targets]
        rays.extend((enemy, origin) for enemy in threats)
        first_ray = len(los)
        forward, reverse = {}, {}
        if origin != actual_origin and advisory_cache is not None:
            forward = forward_visibility(
                advisory_cache,
                descriptor["map_id"],
                origin,
                targets,
                private,
                footprints,
                prepared_visibility,
                threats=threats,
                reachable=reachable,
                reverse=reverse,
            )
        measured = set()
        for ray_origin, ray_target in rays:
            check()
            pair = ray_origin, ray_target
            if pair in measured:
                continue
            if ray_target == origin and ray_origin in reverse:
                los.append(
                    [indices[ray_origin], indices[ray_target], reverse[ray_origin]]
                )
                measured.add(pair)
                continue
            if ray_origin == origin and ray_target in forward:
                value = forward[ray_target]
                if value is not None:
                    los.append([indices[ray_origin], indices[ray_target], value])
                    measured.add(pair)
                continue
            try:
                candidate = visible_at.get(ray_target)
                evidence = []
                target_identity = native_static_los_target(
                    has_direct_los,
                    native_instance,
                    descriptor.get("map_id"),
                    actor.id,
                    actual_origin,
                    origin,
                    ray_origin,
                    ray_target,
                    candidate,
                )
                observation = (
                    {"static_rays_observer": evidence.append}
                    if target_identity is not None
                    else {}
                )
                value = casting_visible(
                    descriptor["map_id"],
                    ray_origin,
                    ray_target,
                    private,
                    blocking_footprints=footprints,
                    prepared_geometry=prepared_visibility,
                    **observation,
                    **cache_kwargs,
                )
                los.append([indices[ray_origin], indices[ray_target], value])
                receipt = native_static_los_receipt(
                    indices, ray_origin, ray_target, target_identity, value, evidence
                )
                if receipt is not None:
                    static_los_blocked.append(receipt)
                measured.add(pair)
            except (ValueError, TypeError, KeyError):
                # An unmeasured ray is never represented as a measured false.
                continue
        # A false cached ray alone cannot rule out a melee approach. Verify
        # only adjacent false readings in the relocated view. These forecasts
        # are separate from the actual caster's eligibility evidence.
        if (
            approach_budget
            and has_direct_los
            and origin != actual_origin
            and not portals
            and passenger_id is None
            and actor.physical_radius == 0
        ):
            source_index = indices[origin]
            for i in range(first_ray, len(los)):
                start, end, visible_ray = los[i]
                if start != source_index or visible_ray is not False:
                    continue
                target = cells[end]
                identity = native_static_los_target(
                    has_direct_los,
                    native_instance,
                    descriptor.get("map_id"),
                    actor.id,
                    traveler.position,
                    origin,
                    origin,
                    target,
                    visible_at.get(target),
                )
                if identity is None:
                    continue
                check()
                approach_budget -= 1
                evidence = []
                try:
                    confirmed = casting_visible(
                        descriptor["map_id"],
                        origin,
                        target,
                        private,
                        blocking_footprints=footprints,
                        prepared_geometry=prepared_visibility,
                        static_rays_observer=evidence.append,
                    )
                except (ValueError, TypeError, KeyError):
                    confirmed = None
                receipt = native_static_los_receipt(
                    indices, origin, target, identity, confirmed, evidence
                )
                if receipt is not None:
                    approach_los_blocked.append(receipt)
                if not approach_budget:
                    break
        neighbors = adjacency.get(origin, ())
        if neighbors:
            if origin in departure_costs:
                ap, mp = departure_costs[origin]
                tackle.append(dict(cell=indices[origin], ap=ap, mp=mp))
            elif not any(
                _contact(
                    other.position, origin, other.physical_radius, actor.physical_radius
                )
                for other in others
            ):
                tackle.append(dict(cell=indices[origin], ap=0, mp=0))
            elif contact_bits and remaining_costs:
                departure = _tackle_departure(
                    private,
                    traveler,
                    neighbors[0],
                    indices[origin],
                    contact_bits,
                    remaining_costs,
                )
                tackle.append(departure)
                remaining_costs -= len(departure.get("after", ()))
            else:
                ap, mp = movement_tackle_cost(private, traveler, [neighbors[0]])
                tackle.append(dict(cell=indices[origin], ap=ap, mp=mp))
    # Preserve all established rays/tackle observations before optional empty
    # AoE centers. Missing or expired supplemental evidence remains unknown.
    from .jondo_aoe_los import inverse_aoe_pairs

    supplemental_deadline = clock_now() + min(50, max(0, budget_ms) / 10) / 1000
    supplemental = inverse_aoe_pairs(
        spells,
        actors,
        cells,
        indices,
        reachable,
        targets,
        actor_id=actor.id,
        deadline=supplemental_deadline,
        xy_indices=geometry.xy_indices,
    )
    last_origin = None
    for origin, target in supplemental:
        check()
        if clock_now() >= supplemental_deadline:
            break
        if origin != last_origin:
            private, traveler, footprints = origin_view(origin)
            last_origin = origin
        try:
            value = casting_visible(
                descriptor["map_id"],
                origin,
                target,
                private,
                blocking_footprints=footprints,
                prepared_geometry=prepared_visibility,
                **cache_kwargs,
            )
            los.append([indices[origin], indices[target], value])
        except (ValueError, TypeError, KeyError):
            continue
    from .jondo_ground import unsupported_ground

    movement_goal_blocked = (
        unsupported_ground(fight, catalog_revision=baseline["catalogRevision"])
        if actor.physical_radius == 0
        else set()
    )
    native_linear_path_blocked = []
    if len(captured_sn_columns) == 1:
        native_linear_path_blocked = native_linear_path_blocked_receipts(
            captured_sn_columns[0],
            actor,
            visible,
            indices,
            native_instance,
            descriptor["map_id"],
        )
    danger = movement_danger(fight, actor, indices)
    coordination = _coordination_projection(
        runtime, actor, {candidate.id for candidate in visible}, indices
    )
    from .jondo_summon_estimate import estimates, remember

    try:
        summon_estimates = estimates(oracle, fight, actor, visible, baseline)
    except (ValueError, TypeError, KeyError, AttributeError):
        summon_estimates = []
    if oracle.state_identity(runtime) != baseline["nativeIdentity"]:
        raise ValueError("Native source changed while preparing Jondo snapshot")
    if trap_job is not None and "trapForecasts" not in trap_entry["nativeSupport"]:
        try:
            wait_ms = min(
                50, max(0, int(os.environ.get("WAKIA_TRAP_FORECAST_WAIT_MS", "0")))
            )
            ready = trap_worker.get_ready(trap_job, wait_ms=wait_ms)
            if ready is not None:
                trap_entry["nativeSupport"]["trapForecasts"] = [ready]
        except Exception:
            pass
    try:
        remember(
            oracle, fight, actor, baseline, owned_actual, spells, summon_static_casting
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    if advisory_cache is not None:
        advisory_cache.publish()
    # Only the framed transport can separate immutable topology from live
    # state. Custom transports and tools keep the complete JSON snapshot.
    if geometry_sink is not None and not portals:
        geometry_sink.append(geometry)
        topology = {}
    else:
        topology = dict(
            cells=[dict(id=index, xyz=list(cell)) for index, cell in enumerate(cells)],
            edges=[list(edge) for edge in geometry.encoded_edges],
        )
    return dict(
        protocol=1,
        requestId=uuid.uuid4().hex,
        source=baseline,
        board=dict(
            **topology,
            actors=actors,
            round=getattr(fight, "native_table_turn", 0),
            lineOfSight=los,
            nativeStaticLosBlocked=static_los_blocked,
            nativeApproachLosBlocked=approach_los_blocked,
            nativeLinearPathBlocked=native_linear_path_blocked,
            tackle=tackle,
            portalEdges=portals,
            movementDanger=danger,
            coordination=coordination,
            movementPermissions=dict(
                actorId=actor.id,
                blockedAnchors=sorted(indices[cell] for cell in movement_blocked),
                blockedGoals=sorted(indices[cell] for cell in movement_goal_blocked),
            ),
            mechanicAreas=areas,
        ),
        spells=spells,
        native=dict(
            estimatedSummonBooks=summon_estimates,
            usage=usage_rows(fight, actor, spells),
            unknownProjection=errors,
            specialAimCells=aim_cells,
            turnActions=[],
            noxCalendarManaged=(
                actor_reference == 5664 and nox_calendar_managed(fight)
            ),
        ),
        excludedActions=exclusions,
        limits=dict(budgetMs=budget_ms, maxActions=1),
    )
