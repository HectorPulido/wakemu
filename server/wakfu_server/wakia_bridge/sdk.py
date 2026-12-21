"""Shared loader for placement hints and the authoritative World turn."""
import hashlib
import importlib
import sys
import types
from functools import lru_cache
from pathlib import Path


def load_entry(directory):
    # Live calls must still check the SDK source version after hot reloads.
    path = directory / "world_loader.py"
    source = path.read_bytes()
    name = "_wakfu_world_ai_loader_" + hashlib.sha256(source).hexdigest()
    loader = sys.modules.get(name)
    if loader is None:
        candidate = types.ModuleType(name)
        candidate.__file__ = str(path)
        exec(compile(source, str(path), "exec"), candidate.__dict__)
        loader = sys.modules.setdefault(name, candidate)
    return loader.load_entry(directory)


@lru_cache(maxsize=1)
def warm_initial_entry():
    """Compile the initial bridge once without pinning future turn versions."""
    entry = load_entry(Path(__file__).resolve().parent)
    package, _, module = entry.__module__.rpartition(".")
    if module == "world_entry" and package.endswith(".wakfu_ai.bridge"):
        for name in (
            "world_host",
            "world_background",
            "jondo_entry",
            "world_shared",
            "npc_playback",
            "jondo_los",
            "jondo_los_cache",
            "jondo_geometry",
            "jondo_native_hp",
            "jondo_ground",
            "jondo_aoe_los",
            "jondo_summon_estimate",
            "jondo_capabilities",
            "npc_retirement",
        ):
            importlib.import_module(f"{package}.{name}")
        ai = package.rpartition(".")[0]
        for name in ("planning.team_blackboard", "native.native_damage_observer"):
            importlib.import_module(f"{ai}.{name}")


def try_warm_initial_entry():
    """An unavailable optional SDK must not block startup or roster hints."""
    try:
        warm_initial_entry()
    except Exception:
        # lru_cache does not cache failures. Placement may retry the import.
        return False
    return True
