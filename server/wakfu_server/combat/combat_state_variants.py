"""Native guW selection and explicit Wakemu paired-state variant policy.

ExportStateDecurseRules exhaustively exports states for which guW is true.
For the others eZk iterates every child, even during a critical spell. Selective
states use the carrier's actual rHA (Additional19), never the outer cast flag.
Wakemu additionally partitions structurally paired normal/critical root groups
by the actual causing execution branch. This is server policy, not a recovered
original fyW.ox caller. Unique subscribed pairs inside mixed states use the
causing branch too; unrelated roots and group descendants preserve native ALL.
"""
from collections import OrderedDict
from collections.abc import Mapping
from threading import Lock

from .combat_state_decurse import RULES
from .combat_native_container import resolve_state_container, resolve_state_wire_payload
from .combat_effect_removal import _identity_fields


_PAIR_CONTRACT_FIELDS = (
    "effect_class",
    "criteria",
    "parameters",
    "parameter_count",
    "target_masks",
    "native_target_selector",
    "native_effect_flags",
    "native_execution_mode",
    "native_timing_definition",
    "area_class",
    "area_native",
    "probability_base",
    "probability_per_level",
    "minimum_level",
    "maximum_level",
    "application_flag",
    "removal_flag",
    "native_localization_enabled",
    "native_hmi_actions",
)


def paired_state_variants(state, definitions):
    """Recognize unambiguous equivalent family330/999 normal/critical root pairs."""
    roots = getattr(state, "effect_ids", None)
    if (
        not isinstance(definitions, Mapping)
        or not isinstance(roots, (list, tuple))
        or not roots
        or len(roots) % 2
        or len(set(roots)) != len(roots)
    ):
        return False
    rows = [definitions.get(str(reference)) for reference in roots]
    if any(not isinstance(row, dict) for row in rows):
        return False
    variants = [row.get("variant") for row in rows]
    if any(
        type(variant) is not int or variant not in (0, 1) for variant in variants
    ) or set(variants) != {0, 1}:
        return False
    fields = _PAIR_CONTRACT_FIELDS
    if any(any(field not in row for field in fields) for row in rows):
        return False
    # Matching complete contracts distinguish alternatives from independent
    # cumulative roots. Multiple pairs may combine selection and cleanup.
    # Family999 has an ordered calculation group followed by the same cleanup
    # structure; it is not restricted to one eYg330 pair per state.
    if any(
        row["effect_class"] not in (330, 999)
        or not isinstance(row.get("children"), (list, tuple))
        or not row["children"]
        or any(type(child) is not int or child <= 0 for child in row["children"])
        for row in rows
    ):
        return False
    remaining = list(rows)
    while remaining:
        row = remaining.pop(0)
        matches = [
            index
            for index, candidate in enumerate(remaining)
            if candidate["variant"] != row["variant"]
            and all(row[field] == candidate[field] for field in fields)
        ]
        if len(matches) != 1:
            return False
        remaining.pop(matches[0])
    return True


def paired_state_callback(state, definitions, effect_reference):
    """Select a unique subscribed root pair without filtering unrelated roots.

    A mixed state may contain independent stat/instant roots alongside paired
    event listeners. Full-contract equality and reciprocal uniqueness establish
    alternatives only for this callback, never for the state's descendants.
    """
    roots = getattr(state, "effect_ids", None)
    if (
        not isinstance(definitions, Mapping)
        or not isinstance(roots, (list, tuple))
        or effect_reference not in roots
        or len(set(roots)) != len(roots)
    ):
        return False
    rows = [definitions.get(str(reference)) for reference in roots]
    if any(
        not isinstance(row, dict)
        or any(field not in row for field in _PAIR_CONTRACT_FIELDS)
        for row in rows
    ):
        return False  # An incomplete population cannot prove a unique pair.
    root = definitions[str(effect_reference)]
    masks = root["target_masks"]
    if (
        root["effect_class"] not in (330, 999)
        or type(root.get("variant")) is not int
        or root["variant"] not in (0, 1)
        or not isinstance(masks, (list, tuple))
        or len(masks) != 7
        or not any(masks[:6])
        or not isinstance(root.get("children"), (list, tuple))
        or not root["children"]
    ):
        return False
    equivalents = [
        row
        for row in rows
        if all(row[field] == root[field] for field in _PAIR_CONTRACT_FIELDS)
    ]
    return (
        len(equivalents) == 2
        and all(
            type(row.get("variant")) is int
            and row["variant"] in (0, 1)
            and isinstance(row.get("children"), (list, tuple))
            and row["children"]
            and all(type(child) is int and child > 0 for child in row["children"])
            for row in equivalents
        )
        and {row["variant"] for row in equivalents} == {0, 1}
    )


_PUBLISHED_PAIRS = OrderedDict()
_PAIR_LOCK = Lock()


def _published_pair_membership(state, definitions, reference):
    """Reuse structural pairing only. The causing branch belongs to each cast."""
    from .combat_published_catalogs import static_catalog_descriptor

    roots = getattr(state, "effect_ids", None)
    if (
        type(reference) is not int
        or type(roots) not in (list, tuple)
        or not 1 <= len(roots) <= 64
        or any(type(root) is not int or not 0 < root < 2**31 for root in roots)
        or len(set(roots)) != len(roots)
    ):
        return None
    descriptor = static_catalog_descriptor(definitions)
    if descriptor is None or definitions.representation != "native_json":
        return None
    roots = tuple(roots)
    key = (tuple(sorted(descriptor.items())), roots)
    with _PAIR_LOCK:
        members = _PUBLISHED_PAIRS.get(key)
        if members is not None:
            _PUBLISHED_PAIRS.move_to_end(key)
            return reference in members

    # Published JSON reads return fresh, private rows. Resolve the population
    # once, outside the lock. Never keep a decoded row or a live state.
    rows = {str(root): definitions.get(str(root)) for root in roots}
    if any(row is None for row in rows.values()):
        return False
    if paired_state_variants(state, rows):
        members = frozenset(roots)
    else:
        members = frozenset(
            root for root in roots if paired_state_callback(state, rows, root)
        )
    with _PAIR_LOCK:
        _PUBLISHED_PAIRS[key] = members
        _PUBLISHED_PAIRS.move_to_end(key)
        if len(_PUBLISHED_PAIRS) > 512:
            _PUBLISHED_PAIRS.popitem(last=False)
    return reference in members


def state_child_variant_mode(
    fight,
    state_uid,
    *,
    effect_definitions=None,
    causing_critical=None,
    effect_reference=None
):
    state = resolve_state_container(fight, state_uid)
    # Variant selection belongs to the state root iterator, not group descendants.
    if effect_reference is not None and effect_reference not in state.effect_ids:
        return "ALL"
    if state.reference not in RULES["selective_child_states"]:
        paired = _published_pair_membership(state, effect_definitions, effect_reference)
        if paired is None:
            paired = paired_state_variants(
                state, effect_definitions
            ) or paired_state_callback(state, effect_definitions, effect_reference)
        if not paired:
            return "ALL"
        if type(causing_critical) is not bool:
            raise ValueError("Missing actual causing branch for paired state variants")
        return "CRITICALS_ONLY" if causing_critical else "EFFECTS_ONLY"
    payload = resolve_state_wire_payload(fight, state_uid)
    if not isinstance(payload, str):
        raise ValueError("Missing selective state carrier critical authority")
    messages = {}
    _identity_fields(bytes.fromhex(payload), messages=messages)
    flags = _identity_fields(messages.get(8, b""), integer_fields=(19,))
    if flags.get(19) not in (0, 1):
        raise ValueError("Missing native state rHA critical flag")
    return "CRITICALS_ONLY" if flags[19] else "EFFECTS_ONLY"
