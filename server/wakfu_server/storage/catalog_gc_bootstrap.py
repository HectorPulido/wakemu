"""Freeze only the pre-world startup heap; leave gameplay cyclic GC enabled.

CPython cannot freeze selected objects. This module must therefore run before
the world module is imported, before listeners, live registries or workers.
The pinned catalogue generation is intentionally retained until process exit.
"""

import gc
import json
import os
import runpy
import sys
import threading
import time
from pathlib import Path

_completed = False
_LIVE_TYPES = frozenset(
    {
        "Fight",
        "RuntimeMessages",
        "World",
        "Harvests",
        "Plantings",
        "Store",
        "CombatGroups",
        "Groups",
        "SharedCombat",
        "SharedFight",
        "EcologyWorldBridge",
    }
)


def _assert_startup():
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Catalogue heap freeze requires the startup main thread")
    if any(
        name == "local_game_server"
        or name.endswith(".local_game_server")
        or name == "wakfu_server.application.bootstrap"
        for name in sys.modules
    ):
        raise RuntimeError("World was imported before catalogue heap freeze")
    if any(thread is not threading.main_thread() for thread in threading.enumerate()):
        raise RuntimeError("Workers exist before catalogue heap freeze")
    if not gc.isenabled():
        raise RuntimeError("Catalogue heap freeze requires cyclic GC enabled")
    for value in gc.get_objects():
        kind = type(value)
        module = getattr(kind, "__module__", None)
        if (
            isinstance(module, str)
            and module.startswith("wakfu_server")
            and (
                kind.__name__ in _LIVE_TYPES
                or (
                    kind.__module__ == "wakfu_server.combat_shared"
                    and kind.__name__ in {"Registry", "Session"}
                )
            )
        ):
            raise RuntimeError("Live game state exists before catalogue heap freeze")


def freeze_startup_heap(prewarm, cleanup):
    """Warm static authority, release I/O roots, collect, then seal startup GC.

    Callbacks are supplied to allow isolated subprocess regression tests.
    Cleanup must close and discard every temporary database/Redis singleton.
    A failed guard aborts startup; it never freezes an already-running world.
    """
    global _completed
    if _completed:
        raise RuntimeError("Catalogue heap freeze already completed")
    _assert_startup()
    started = time.monotonic()
    gc.disable()
    try:
        details = prewarm()
    finally:
        gc.enable()
        cleanup()
    _assert_startup()
    collected = gc.collect()
    _assert_startup()
    gc.freeze()
    _completed = True
    return dict(
        details=details,
        collected=collected,
        frozen_objects=gc.get_freeze_count(),
        elapsed_ms=round((time.monotonic() - started) * 1000, 3),
        gc_enabled=gc.isenabled(),
    )


def _prewarm():
    from wakfu_server import native_catalog
    from wakfu_server.compact_catalog import monster_fields
    from wakfu_server.combat_module_loading import preload_combat_modules
    from wakfu_server.combat_server_spell import prewarm_runtime_catalogs
    from wakfu_server.combat_ground_support import _catalog as ground_catalog
    from wakfu_server.rii_lesson_spell_catalog import catalog as lesson_catalog

    details = dict(**preload_combat_modules(), **prewarm_runtime_catalogs())
    # Rii formation reads these effects inside group and character locks.
    # Resolve the small verified closure before accepting any session.
    lesson_catalog()
    # The shared floor publication retains all maps' coordinate lists. Keep
    # them in the static heap. Per-map revision checks still run on demand.
    ground_catalog()
    # The first map transition always reads territories. Freeze the shared
    # projection, including drop rows, while the heap contains no sessions.
    monster_fields(native_catalog.load)
    return details


def _cleanup():
    from wakfu_server import native_catalog

    if native_catalog._database.cache_info().currsize:
        database = native_catalog._database()
        try:
            database.close()
        finally:
            native_catalog._database.cache_clear()
    if native_catalog._redis.cache_info().currsize:
        client = native_catalog._redis()
        try:
            client.close()
        finally:
            native_catalog._redis.cache_clear()
    if native_catalog.indexed_backend.cache_info().currsize:
        # Legacy indexed mappings hold a resolved Database, unlike published
        # readers' provider functions. Do not freeze a closed client graph.
        raise RuntimeError("Legacy indexed backend exists at catalogue freeze boundary")


def main():
    startup_globals = {}
    if os.environ.get("WAKFU_ENABLE_COMBAT_TEST") == "1":
        # Warm the same published/static sources used by World before its
        # imports create stores, registries or workers. No eager compiler runs.
        result = freeze_startup_heap(_prewarm, _cleanup)
        startup_globals["_COMBAT_STARTUP_PREWARM"] = result
        print(json.dumps(dict(event="catalog_heap_frozen", **result)), flush=True)
    # Prewarm deliberately closes its temporary database sessions. Reacquire
    # lifetime pins after that cleanup and before World consumes frozen readers.
    from wakfu_server import native_catalog

    database = native_catalog._database()
    database.pin_native_revision(native_catalog.release())
    generation = os.environ.get("WAKFU_COMPILED_CATALOG_GENERATION")
    if generation:
        database.pin_compiled_generation(generation)
    world = Path(__file__).resolve().parents[2] / "local_game_server.py"
    runpy.run_path(str(world), run_name="__main__", init_globals=startup_globals)


if __name__ == "__main__":
    main()
