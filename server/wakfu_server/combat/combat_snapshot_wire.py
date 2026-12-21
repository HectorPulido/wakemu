"""tA/tB characteristics from installed native snapshots, without gear replay.

Native tB order: PC byte, raw current, raw minimum, raw maximum, maximum
percentage modifier. Server snapshots use effective maxima; fresh initialization
preserves percentage/raw-maximum metadata for the owned HP percentage source.
"""
import struct
from .combat_actor_snapshot import (
    _int32,
    native_actor_catalog,
    native_characteristic_definitions,
)
from .combat_published_catalogs import static_catalog_descriptor


def snapshot_characteristics(actor):
    from .combat_hud_resource import sync_actor_hud_resource

    sync_actor_hud_resource(actor)
    mappings = [
        actor.effect_stats,
        actor.effect_minima,
        actor.effect_maxima,
        getattr(actor, "effect_percentages", None),
        getattr(actor, "effect_base_maxima", None),
    ]
    if any(not isinstance(v, dict) for v in mappings):
        raise ValueError("Missing native wire characteristic metadata")
    stats, minima, maxima, percentages, bases = mappings
    keys = set(stats)
    if not stats or len(stats) > 65535 or any(set(v) != keys for v in mappings[1:]):
        raise ValueError("Incomplete native wire characteristic metadata")
    for identity, live in (
        (1, actor.hp),
        (2, actor.ap),
        (3, actor.mp),
        (35, actor.initiative),
    ):
        if stats.get(identity) != live:
            raise ValueError("Characteristic snapshot disagrees with live actor")
    for identity, live in ((1, actor.max_hp), (2, actor.max_ap), (3, actor.max_mp)):
        if maxima.get(identity) != live:
            raise ValueError("Characteristic maximum disagrees with live actor")
    catalog = native_actor_catalog()
    definitions = catalog["characteristics"]
    # Reuse the generation-pinned index from actor creation. Custom catalogs
    # can be sparse and mutable, and retain their original string keys.
    indexed = (
        static_catalog_descriptor(definitions) is not None
        and definitions.representation == "native_json"
    )
    if indexed:
        definitions = native_characteristic_definitions(catalog)
    out = []
    for identity, current in sorted(stats.items()):
        pct = percentages[identity]
        # Preserve raw PA maxima/minima even when percentage is zero; eWO can
        # move raw bounds below hard minimum while effective bounds stay zero.
        maximum = bases[identity]
        raw_minima = getattr(actor, "effect_base_minima", None)
        if not isinstance(raw_minima, dict) or identity not in raw_minima:
            raise ValueError("Missing native raw minimum snapshot")
        minimum = raw_minima[identity]
        if type(identity) is not int:
            raise ValueError("Invalid native wire characteristic")
        key = identity if indexed else str(identity)
        if (
            key not in definitions
            or type(current) is not int
            or not -(1 << 31) <= current < (1 << 31)
            or type(minimum) is not int
            or not -(1 << 31) <= minimum < (1 << 31)
            or type(maximum) is not int
            or not -(1 << 31) <= maximum < (1 << 31)
            or type(pct) is not int
            or not -(1 << 31) <= pct < (1 << 31)
        ):
            raise ValueError("Invalid native wire characteristic")
        # The common unmodified maximum already fits a signed native int.
        adjusted = maximum
        if pct:
            product = _int32(maximum * pct)
            adjustment = abs(product) // 100 * (1 if product >= 0 else -1)
            adjusted = _int32(maximum + adjustment)
        row = definitions[key]
        effective = min(row["hard_maximum"], max(row["hard_minimum"], adjusted))
        effective_minimum = max(row["hard_minimum"], min(row["hard_maximum"], minimum))
        if (
            effective != maxima[identity]
            or minima[identity] != effective_minimum
            or not effective_minimum <= current
            or (identity != 1 and current > maxima[identity])
        ):
            raise ValueError("Unknown native percentage/bound mutation")
        wire_current = current
        if getattr(actor, "native_copy_pa_source", None) is not None:
            from .combat_copied_pa import copied_raw_current

            wire_current = copied_raw_current(actor, identity)
        elif (
            identity == 1
            and getattr(actor, "native_hp_raw_current_source", None) is not None
        ):
            from .combat_hp_raw import hp_raw_current

            wire_current = hp_raw_current(actor)
        elif (
            identity in (2, 3)
            and getattr(actor, "effect_resource_raw_currents", None) is not None
        ):
            from .combat_resource_pa_notifications import resource_raw_current

            wire_current = resource_raw_current(actor, identity)
            if max(effective_minimum, min(effective, wire_current)) != current:
                raise ValueError(
                    "Native wire raw/effective current disagreement: "
                    f"actor={actor.id} PC={identity} raw={wire_current} "
                    f"effective={current} minimum={effective_minimum} maximum={effective}"
                )
        out.append(struct.pack(">Biiii", identity, wire_current, minimum, maximum, pct))
    from .combat_characteristic_order import health_dependency_order

    return health_dependency_order(struct.pack(">H", len(out)) + b"".join(out))
