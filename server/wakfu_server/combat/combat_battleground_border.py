"""Native faP bootstrap PV and its QI.P shape, independent of fighter owners."""

from functools import lru_cache

POLICY = "wakemu.compact-cardinal-perimeter-v1"
RECONSTRUCTED_POLICY = "wakemu.reconstructed-native-cardinal-perimeter-v1"
DECLARED_COMPONENT_POLICY = "wakemu.reconstructed-native-component-perimeter-v1"
SUPPORTED_POLICIES = frozenset(
    (POLICY, RECONSTRUCTED_POLICY, DECLARED_COMPONENT_POLICY)
)
SOURCE = "buS.cvb.fbm_null_owner.faP_h.Qs_a"


def registered_border_kill_source(fight, event):
    """Authenticate an actual faP root as the source of native effect28 death.

    The bootstrap border is a neutral PV, not a fighter. Its constructor and
    original QI.P shape remain the authority if Qs has since retired the area.
    This does not admit arbitrary area UIDs or ordinary damage sources.
    """
    identity = event.get("source_id")
    constructor = getattr(fight, "native_border_constructor", None)
    if (
        event.get("kind") != "kill_hp_minimum_update"
        or event.get("effect_class") != 28
        or not isinstance(constructor, dict)
        or constructor.get("identity") != identity
    ):
        return False
    from .combat_state_managers import retained_area_pv_row, registered_area_pv
    from .combat_effect_area import native_effect_areas

    row = retained_area_pv_row(fight, identity)
    if row is None or row.get("reference") != constructor.get("reference"):
        return False
    verify_battleground_border(fight, row)
    definition = native_effect_areas().get(str(row["reference"]), {})
    return (
        definition.get("type") == "BATTLEGROUND_BORDER"
        and event.get("generic_effect") in definition.get("effect_ids", ())
        and registered_area_pv(fight, identity) is not None
    )


def validate_border_component(cells, edges, scope):
    """Require a whole native terrain component, preserving isolated platforms."""
    cells = set(cells)
    scope = frozenset(tuple(cell) for cell in scope)
    if not scope or not scope <= cells:
        raise ValueError("Declared border scope leaves native terrain")
    adjacency = {}
    for start, end in edges:
        adjacency.setdefault(start, set()).add(end)
        adjacency.setdefault(end, set()).add(start)
    connected = set()
    pending = [min(scope)]
    while pending:
        cell = pending.pop()
        if cell not in connected:
            connected.add(cell)
            pending.extend(adjacency.get(cell, set()) - connected)
    if connected != scope:
        raise ValueError("Declared border scope is not a complete native component")
    return scope


def _scan_border(qi):
    return frozenset(
        (x, y)
        for y in range(qi.y, qi.y + qi.height)
        for x in range(qi.x, qi.x + qi.width)
        if qi.P(x, y)
    )


@lru_cache(maxsize=8)
def _cached_border(x, y, width, height, masks):
    from .combat_qi_snapshot import NativeQISnapshot

    return _scan_border(
        NativeQISnapshot(dict(x=x, y=y, width=width, height=height, cell_masks=masks))
    )


def _border_columns(qi):
    # NativeQISnapshot validates the rectangle and freezes the current mask
    # values. Never retain a fight, an area row or a mutable terrain record.
    if len(qi.masks) > 4096:
        return _scan_border(qi)
    return _cached_border(qi.x, qi.y, qi.width, qi.height, qi.masks)


def verify_battleground_border(fight, row):
    from .combat_qi_snapshot import NativeQISnapshot

    if (
        row.get("native_border_source") != SOURCE
        or row.get("native_border_policy") not in SUPPORTED_POLICIES
        or row.get("owner_id") is not None
        or row.get("level") != 0
        or row.get("direction") != -1
        or row.get("native_geometry_reference_source") != "faP.h.fbg.QI_P"
    ):
        raise ValueError("Missing native faP bootstrap provenance")
    qi = NativeQISnapshot(fight.native_qi_snapshot)
    actual = _border_columns(qi)
    cells = row.get("native_cells_xy")
    if (
        not isinstance(cells, (tuple, list))
        or any(
            not isinstance(cell, (tuple, list))
            or len(cell) != 2
            or any(type(v) is not int for v in cell)
            for cell in cells
        )
        or {tuple(cell) for cell in cells} != actual
    ):
        raise ValueError("Registered faP shape disagrees with native QI.P")


def ensure_battleground_border(fight):
    source = getattr(fight, "native_border_constructor", None)
    if source is None:
        return
    if not isinstance(source, dict) or set(source) != {
        "reference",
        "identity",
        "arena",
    }:
        raise ValueError("Missing battleground bootstrap constructor")
    existing = fight.native_effect_areas.get(source["identity"])
    retired = getattr(fight, "native_border_retired_identity", None)
    if retired is not None:
        if (
            retired != source["identity"]
            or existing is not None
            or not getattr(fight, "native_border_installed", False)
        ):
            raise ValueError("Invalid battleground PV retirement")
        return
    if existing is None and getattr(fight, "native_border_installed", False):
        if source["identity"] in getattr(fight, "native_retired_area_managers", {}):
            return  # Actual Qs removal must not recreate the bootstrap object.
        raise ValueError("Missing previously registered battleground PV")
    if existing is not None:
        if (
            existing.get("native_border_source") != SOURCE
            or existing.get("reference") != source["reference"]
            or existing.get("native_border_policy")
            != source["arena"].get("native_border_policy")
        ):
            raise ValueError("Battleground constructor identity collision")
        verify_battleground_border(fight, existing)
        return
    install_battleground_border(
        fight,
        source["arena"],
        reference=source["reference"],
        identity=source["identity"],
    )


def record_battleground_retirement(fight, row):
    constructor = getattr(fight, "native_border_constructor", None)
    if constructor is None:
        return
    if (
        row["uid"] != constructor["identity"]
        or row["reference"] != constructor["reference"]
        or not getattr(fight, "native_border_installed", False)
    ):
        raise ValueError("Battleground PV retirement differs from its constructor")
    verify_battleground_border(fight, row)
    # Qs releases its object after the last Qf user. Remember that this original
    # bootstrap was retired even after its spatial row and manager are gone.
    fight.native_border_retired_identity = row["uid"]


def install_battleground_border(fight, arena, *, reference, identity):
    """Mirror the faP clone constructed by buS from cvb.myo/myp.

    Perimeter selection is Wakemu policy. Prototype, null owner, level zero,
    direction NONE and shape membership follow the original client constructor.
    """
    if arena.get("native_border_policy") is None:
        return None
    if arena.get("native_border_policy") not in SUPPORTED_POLICIES:
        raise ValueError("Unknown battleground perimeter policy")
    from .combat_effect_area import native_effect_areas
    from .combat_qi_snapshot import NativeQISnapshot

    definition = native_effect_areas().get(str(reference))
    if (
        not isinstance(definition, dict)
        or definition.get("type") != "BATTLEGROUND_BORDER"
        or definition.get("native_class") != "bcF"
        or definition.get("raw_bdh") != []
    ):
        raise ValueError("Missing native nonblocking faP constructor")
    if type(identity) is not int or identity in fight.actors:
        raise ValueError("Battleground PV identity collides with fighter")
    supplied = arena.get("native_border_cells")
    if not isinstance(supplied, (set, frozenset, list, tuple)):
        raise ValueError("Missing selected battleground perimeter")
    cells = frozenset(tuple(cell) for cell in supplied)
    if any(len(cell) != 3 or any(type(v) is not int for v in cell) for cell in cells):
        raise ValueError("Invalid battleground perimeter coordinates")
    if arena["native_border_policy"] == RECONSTRUCTED_POLICY:
        from .combat_arena_selection import cardinal_border_cells

        if cells != cardinal_border_cells(fight.walkable):
            raise ValueError(
                "Reconstructed border differs from native room cardinal perimeter"
            )
    if arena["native_border_policy"] == DECLARED_COMPONENT_POLICY:
        from .combat_arena_selection import cardinal_border_cells

        scope = validate_border_component(
            fight.walkable,
            fight.edges,
            arena.get("native_border_scope_cells", ()),
        )
        if cells != cardinal_border_cells(scope):
            raise ValueError("Declared border differs from native component perimeter")
    qi = NativeQISnapshot(fight.native_qi_snapshot)
    actual = _border_columns(qi)
    if actual != {cell[:2] for cell in cells} or not cells <= fight.walkable:
        raise ValueError("Battleground perimeter disagrees with native QI.P")
    areas = fight.native_effect_areas
    if identity in areas:
        raise ValueError("Battleground border already registered")
    from .combat_area_membership import OwnedAreaRow

    row = OwnedAreaRow(
        uid=identity,
        reference=reference,
        level=0,
        cell=(qi.x, qi.y, arena["min_z"]),
        owner_id=None,
        direction=-1,
        keep_after=False,
        native_hour_contract=False,
        native_area_contract="faP",
        native_qq_bhi=False,
        native_qq_guard_source="Qq.constructor",
        native_obstacle_id=-1,
        native_obstacle_source="fbm.constructor",
        native_type_id=definition["native_type_id"],
        native_removal_masks=(),
        native_cells_xy=tuple(sorted(actual)),
        native_geometry_reference=None,
        native_geometry_reference_source="faP.h.fbg.QI_P",
        remaining_activations=definition["raw_bde"],
        native_running_effect_manager=False,
        child_effect_uids={},
        executing=False,
        native_fight_affiliation=-1,
        native_fight_affiliation_source="faV.constructor.null_owner",
        native_border_source=SOURCE,
        native_border_policy=arena["native_border_policy"],
    )
    # faP inherits faV.bax: FBO12 owns an eZV/Qf; other prototypes
    # retain Qq's null manager. Preserve the actual neutral area identity.
    from .combat_area_property import area_properties
    from .combat_state_ledger import StateLedger

    row["native_running_effect_manager"] = 12 in area_properties(row, definition)
    if row["native_running_effect_manager"]:
        row["state_ledger"] = StateLedger(identity)
    areas[identity] = row
    from .combat_global_pv_collections import register_global_area

    register_global_area(fight, identity)
    fight.native_border_cells = tuple(sorted(cells))
    fight.native_border_policy = arena["native_border_policy"]
    fight.native_border_installed = True
    return row
