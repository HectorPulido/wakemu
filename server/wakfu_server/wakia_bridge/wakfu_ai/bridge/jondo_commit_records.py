"""Prime verified publication bytes for one selected native NPC cast.

Only immutable keys come from the advisory request. Actual dispatch still reads
each record and decides recipients, conditions, variants and execution order.
"""
from concurrent.futures import CancelledError
from itertools import islice
import time

_MAX_EFFECTS = 32
_MAX_STATES = 8


def _state_hints(support):
    for row in islice(support.get("effects", ()), 32):
        if (
            row.get("kind") == "add_state"
            and not row.get("triggered")
            and not row.get("fromState")
        ):
            yield row["stateId"], row["stateLevel"]
    if not support.get("summons"):
        return
    from wakfu_server.combat_summon_initial_states import (
        initial_state_plan,
        native_initial_states,
    )

    # Never load the full breed profile document speculatively.
    if not native_initial_states.cache_info().currsize:
        return
    profiles = native_initial_states()
    for summon in islice(support["summons"], 2):
        if summon.get("triggered") or summon.get("fromState"):
            continue
        profile = profiles.get(str(summon["reference"]))
        if profile and len(profile["initial_state_triples"]) <= 3 * _MAX_STATES:
            for item in initial_state_plan(
                profile["initial_state_triples"], summon["level"]
            ):
                yield item.state_id, item.level


def _prime(spell, until):
    from wakfu_server.combat_ai_capability_projection import (
        forest_prepared,
        mark_forest_prepared,
        selected_state_roots,
    )
    from wakfu_server.combat_casting_context import casting_root_catalog
    from wakfu_server.combat_direct_target import native_direct_target_policies
    from wakfu_server.combat_event_replay import _prefetch_replay_bytes
    from wakfu_server.combat_native_spell_casting import selected_casting_projection
    from wakfu_server.combat_npc_attack import npc_runtime_catalog
    from wakfu_server.combat_published_catalogs import static_catalog_descriptor
    from wakfu_server.combat_retained_runtime import native_retained_metadata
    from wakfu_server.combat_trigger_identifiers import zone_trigger_policies

    def warm(source, refs):
        if len(refs) > 1 and time.monotonic() < until:
            _prefetch_replay_bytes(source, map(str, refs))

    compiled = npc_runtime_catalog(imported=True)
    pin = static_catalog_descriptor(compiled.effects)
    if pin is None or pin["revision"] == "0" * 64:
        return
    # This bounded marker skips redundant hints, never a native record read.
    # If the byte cache has evicted a row, dispatch still fetches it normally.
    marker = (
        "npc_commit_bytes",
        pin["revision"],
        pin["collection"],
        spell["id"],
        spell["grade"],
    )
    if forest_prepared(marker):
        return
    casting = selected_casting_projection(spell["id"], spell["grade"])
    roots = tuple(dict.fromkeys(casting.roots[:_MAX_EFFECTS]))
    warm(casting_root_catalog()["roots"], roots)
    # Snapshot construction has already visited these immutable roots. Stop
    # at the first group layer, before any reactive or recursive descendants.
    direct = dict.fromkeys(roots)
    for key in roots:
        if len(direct) >= _MAX_EFFECTS or time.monotonic() >= until:
            break
        children = compiled.effects[str(key)].get("children", ())
        direct.update(dict.fromkeys(children[: _MAX_EFFECTS - len(direct)]))
    warm(native_direct_target_policies(), direct)

    retained = native_retained_metadata()
    effects = direct.copy()
    hints = tuple(
        dict.fromkeys(islice(_state_hints(spell.get("nativeSupport", {})), _MAX_STATES))
    )
    if hints and time.monotonic() < until:
        states = compiled.source_states
        ids = dict.fromkeys(ref for ref, _ in hints)
        warm(states["states"], ids)
        warm(retained["states"], ids)
        for ref, level in hints:
            if time.monotonic() >= until:
                break
            definition = states["states"].get(str(ref))
            if definition and len(definition["effect_ids"]) <= _MAX_EFFECTS - len(
                effects
            ):
                effects.update(dict.fromkeys(selected_state_roots(states, ref, level)))
        warm(compiled.effects, effects.keys() - direct.keys())
    warm(retained["effects"], effects)
    warm(zone_trigger_policies(), effects)
    if time.monotonic() < until:
        mark_forest_prepared(marker)


def prime_cast_records(action, spells, deadline):
    """Keep optional reads within the existing action budget and timing."""
    spell_id, level = action.get("spellId"), action.get("level")
    until = min(deadline - 0.1, time.monotonic() + 0.05)
    if type(level) is not int or level <= 0 or time.monotonic() >= until:
        return
    try:
        for spell in spells:
            if spell["id"] == spell_id and spell["grade"] == level:
                _prime(spell, until)
                return
    except (TimeoutError, CancelledError, InterruptedError):
        raise
    except Exception:
        # Only the original native read can reject a missing or invalid row.
        return
