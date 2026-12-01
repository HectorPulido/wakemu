"""Run the classic supreme boss combat witnesses sequentially in local World."""
import argparse
import json
import os
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tarfile

CASES = {
    "crow": (
        363,
        "test_crow_paid_jondo_terminal_postgres.CrowPaidJondoTerminalTests.test_paid_jondo_native_terminal",
    ),
    "magmog": (
        None,
        "test_ultimate_surviving_lifecycle.UltimateSurvivingLifecycleTests.test_native_magmog_fifth_counter_reaches_7515_through_owned_end",
    ),
    "dragon-pig": (
        545,
        "test_dragon_pig_native_provocation_pipeline.DragonPigNativeProvocationPipelineTests.test_paid_native_action_earns_provocation_on_original_arena",
    ),
}
FIXTURES = (
    "postgres_case.py",
    "native_paid_party_fixture.py",
    "native_recorded_instance_fixture.py",
    "native_tank_witness_fixture.py",
    "native_witness_fixture.py",
    "test_ultimate_encounter_scene_recipes.py",
    "test_ultimate_surviving_lifecycle.py",
    "test_combat_npc_event_controller.py",
    "test_crow_paid_jondo_terminal_postgres.py",
    "test_dragon_pig_native_provocation_pipeline.py",
    "fixtures/ultimate_encounter_scene_recipes.json",
)
ROOT = Path(__file__).resolve().parents[2]


def witness_bundle():
    stream = BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name in FIXTURES:
            path = Path("server/tests") / name
            archive.add(ROOT / path, arcname=str(path))
        name = "server/tools/review_classic_supremes.py"
        archive.add(ROOT / name, arcname=name)
    return stream.getvalue()


def run_inside_world(boss):
    import unittest
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    sys.path[:0] = [str(ROOT / "server/tests"), "/app/tools"]
    os.environ["WAKFU_MIGRATIONS_TEST_DIR"] = "/app/migrations"
    runtime = conninfo_to_dict(os.environ["WAKFU_DATABASE_URL"])
    os.environ["WAKFU_POSTGRES_TEST_URL"] = make_conninfo(
        **dict(runtime, dbname="wakemu_migration_test")
    )
    runtime["options"] = (
        runtime.get("options", "") + " -c default_transaction_read_only=on"
    ).strip()
    os.environ["WAKFU_DATABASE_URL"] = make_conninfo(**runtime)

    from wakfu_server.combat_terrain import map_geometry

    map_id, case = CASES[boss]
    output = ROOT / ".runtime"
    scenes = output / "ultimate-scenes-20261021"
    scenes.mkdir(parents=True)
    (output / "parallel-readiness-20261021").mkdir()
    if map_id:
        (scenes / f"map-{map_id}.json").write_text(json.dumps(map_geometry(map_id)))
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromName(case)
    )
    for path in output.rglob("*.json"):
        if path.name.startswith("map-"):
            continue
        receipt = json.loads(path.read_text())
        for field in ("status", "terminal", "scope", "before", "after"):
            if field in receipt:
                print(field, receipt[field])
        if receipt.get("progress"):
            progress = receipt["progress"]
            print("last checkpoint", progress.get("stage"), progress.get("turn"))
    return not result.wasSuccessful() or bool(result.skipped)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inside-world", choices=CASES, help=argparse.SUPPRESS)
    parser.add_argument("bosses", nargs="*", help="crow, magmog, dragon-pig")
    args = parser.parse_args()
    if args.inside_world:
        return run_inside_world(args.inside_world)
    selected = args.bosses or list(CASES)
    if any(boss not in CASES for boss in selected):
        parser.error("unknown boss")
    bundle = witness_bundle()
    shell = """
        work=$(mktemp -d)
        trap 'rm -rf "$work"' EXIT
        tar -xz -C "$work"
        python "$work/server/tools/review_classic_supremes.py" --inside-world "$1"
    """
    world = "wakfu-local-world-1"
    metadata = json.loads(subprocess.check_output(["docker", "inspect", world]))[0]
    # Each witness is only a Python process. Recreating the game server during
    # a long boss fight must not kill it or change its image and mounted inputs.
    env = dict(os.environ)
    keys = []
    for setting in metadata["Config"]["Env"]:
        key, _, value = setting.partition("=")
        if key.startswith(("WAKFU_", "WAKIA_")):
            env[key] = value
            keys.extend(["-e", key])
    failures = []
    for boss in selected:
        print(f"Running {boss}", flush=True)
        status = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-i",
                "--network",
                "wakfu-local_isolated",
                "--volumes-from",
                world + ":ro",
                "--mount",
                f"type=bind,source={ROOT / 'server/wakfu_server'},target=/app/wakfu_server,readonly",
                "-e",
                "PYTHONPATH=/app:/app/tools",
                *keys,
                "--entrypoint",
                "sh",
                metadata["Image"],
                "-ec",
                shell,
                "review",
                boss,
            ],
            input=bundle,
            env=env,
        ).returncode
        print(f"{boss} exit {status}", flush=True)
        if status:
            failures.append(boss)
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
