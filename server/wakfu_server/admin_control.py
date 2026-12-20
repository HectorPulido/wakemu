"""Private serialized Docker lifecycle broker; no client-supplied commands."""

import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import uuid

SERVICE_IMAGES = {
    "world": "WAKFU_WORLD_IMAGE",
    "ecology": "WAKFU_ECOLOGY_IMAGE",
    "web": "WAKFU_WEB_IMAGE",
    "wakia": "WAKIA_IMAGE",
    "profiler": "WAKFU_PROFILER_IMAGE",
}
SERVICES = tuple(SERVICE_IMAGES)


class DockerControl:
    def __init__(self, root, project, data_dir, runner=subprocess.run):
        self.root = Path(root).resolve()
        self.project = project
        self.data = Path(data_dir)
        self.runner = runner
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", project):
            raise ValueError("Invalid Compose project")
        if not (self.root / "compose.yaml").is_file():
            raise ValueError("Host Compose file must be mounted at its original path")
        self.env = dict(os.environ)
        self.env["COMPOSE_PROJECT_NAME"] = project
        self.env["PWD"] = str(self.root)
        self.compose = [
            "docker",
            "compose",
            "--project-name",
            project,
            "--project-directory",
            str(self.root),
            "-f",
            str(self.root / "compose.yaml"),
        ]
        if (self.root / "compose.profiler.yaml").is_file():
            self.compose += ["-f", str(self.root / "compose.profiler.yaml")]
        self.compose += ["--profile", "observability"]

    def run(self, args, timeout=600):
        result = self.runner(
            args,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            check=False,
        )
        if result.returncode:
            # Docker output can include environment interpolations; never return it.
            self.data.mkdir(parents=True, exist_ok=True)
            fd = os.open(
                self.data / "last-failure.log",
                os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                0o600,
            )
            with os.fdopen(fd, "w") as output:
                output.write(result.stdout[-131072:])
            raise RuntimeError("Docker command failed; private diagnostic log retained")
        return result.stdout

    def container(self, name):
        if name not in SERVICES:
            raise ValueError("Unsupported service")
        ids = self.run(
            [
                "docker",
                "ps",
                "-aq",
                "--filter",
                "label=com.docker.compose.project=" + self.project,
                "--filter",
                "label=com.docker.compose.service=" + name,
            ],
            timeout=20,
        ).split()
        if not ids:
            return None
        if len(ids) != 1:
            raise RuntimeError("Multiple managed containers for service")
        raw = self.run(
            [
                "docker",
                "inspect",
                "--format",
                "{{json .State}}|{{json .Config.Labels}}|{{json .Config.Image}}",
                ids[0],
            ],
            timeout=20,
        ).strip()
        state, labels, image = [json.loads(part) for part in raw.split("|", 2)]
        if (
            labels.get("com.docker.compose.project") != self.project
            or labels.get("com.docker.compose.service") != name
        ):
            raise RuntimeError("Container ownership changed")
        return dict(id=ids[0], state=state, image=image)

    def services(self):
        result = []
        for name in SERVICES:
            try:
                item = self.container(name)
                state = item["state"] if item else {}
                status = state.get("Health", {}).get(
                    "Status", state.get("Status", "missing")
                )
                result.append(
                    dict(
                        name=name,
                        status=status,
                        ok=status == "healthy",
                        restartable=item is not None,
                    )
                )
            except Exception:
                result.append(
                    dict(name=name, status="unavailable", ok=False, restartable=False)
                )
        return result

    def wait_healthy(self, name, container_id, timeout=240):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            item = self.container(name)
            if not item or item["id"] != container_id:
                raise RuntimeError("Managed container changed during restart")
            state = item["state"]
            if state.get("Status") in ("dead", "exited"):
                raise RuntimeError("Service exited during health verification")
            if state.get("Health", {}).get("Status") == "healthy":
                return
            time.sleep(2)
        raise RuntimeError("Service health deadline exceeded")

    def restart(self, name, phase):
        """Restart just the selected container with its existing mounts and image."""
        if name not in SERVICES:
            raise ValueError("Unsupported service")
        item = self.container(name)
        if item is None:
            raise ValueError("Managed service is unavailable")
        # Local Compose defaults can lag behind deployed image tags. A panel
        # restart must preserve the existing container, including bind mounts.
        self.env[SERVICE_IMAGES[name]] = item["image"]
        phase("restart_" + name)
        self.run(
            self.compose + ["restart", "--no-deps", "--timeout", "60", name],
            timeout=180,
        )
        phase("checking_health")
        self.wait_healthy(name, item["id"])
        phase("healthy")


class OperationManager:
    def __init__(self, control, data_dir, start_worker=True):
        self.control = control
        self.root = Path(data_dir) / "operations"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        self.lock = threading.RLock()
        self.operations = {}
        self.requests = {}
        self.queue = queue.Queue(maxsize=100)
        for path in self.root.glob("*.json"):
            operation = json.loads(path.read_text())
            if operation["status"] == "running":
                operation.update(
                    status="failed",
                    phase="interrupted",
                    error="Broker restarted during operation; inspect service state before retrying",
                )
                self.persist(operation)
            self.operations[operation["handle"]] = operation
            self.requests[operation["request_id"]] = operation["handle"]
            if operation["status"] == "queued":
                self.queue.put_nowait(operation["handle"])
        if start_worker:
            threading.Thread(target=self.worker, daemon=True).start()

    def persist(self, operation):
        temporary = self.root / (operation["handle"] + ".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump(operation, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, self.root / (operation["handle"] + ".json"))

    def submit(self, data):
        if not isinstance(data, dict) or set(data) != {"service", "request_id"}:
            raise ValueError("Service and request_id are required")
        name, request = data["service"], data["request_id"]
        if (
            name not in SERVICES
            or not isinstance(request, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", request)
        ):
            raise ValueError("Invalid service or request identifier")
        with self.lock:
            if request in self.requests:
                operation = self.operations[self.requests[request]]
                if operation["service"] != name:
                    raise ValueError(
                        "Request identifier already belongs to another service"
                    )
                return dict(operation)
            if self.queue.full():
                raise ValueError("Restart queue is full")
            request_hash = hashlib.sha256(
                json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            operation = dict(
                handle=uuid.uuid4().hex,
                request_id=request,
                request_hash=request_hash,
                service=name,
                status="queued",
                phase="queued",
                error=None,
                created_at=time.time(),
            )
            self.persist(operation)
            self.operations[operation["handle"]] = operation
            self.requests[request] = operation["handle"]
            self.queue.put_nowait(operation["handle"])
            return dict(operation)

    def get(self, handle):
        with self.lock:
            if handle not in self.operations:
                raise LookupError("Operation not found")
            return dict(self.operations[handle])

    def update(self, handle, **values):
        with self.lock:
            self.operations[handle].update(values)
            self.persist(self.operations[handle])

    def worker(self):
        while True:
            handle = self.queue.get()
            self.update(handle, status="running", phase="prepare")
            try:
                self.control.restart(
                    self.get(handle)["service"],
                    lambda value: self.update(handle, phase=value),
                )
                self.update(
                    handle,
                    status="completed",
                    phase="healthy",
                    error=None,
                    completed_at=time.time(),
                )
            except Exception as error:
                # Only our bounded messages cross the trust boundary.
                safe = (
                    str(error)
                    if type(error) in (ValueError, RuntimeError)
                    else "Lifecycle operation failed"
                )
                self.update(
                    handle, status="failed", error=safe[:300], completed_at=time.time()
                )
            finally:
                self.queue.task_done()


def make_server(manager, token, host="0.0.0.0", port=18085):
    if not isinstance(token, str) or len(token) < 32:
        raise ValueError("Control token must contain at least 32 characters")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, data):
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def route(self):
            try:
                if not hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + token
                ):
                    self.reply(401, dict(error="Authentication required"))
                    return
                if self.command == "GET" and self.path == "/services":
                    result = dict(items=manager.control.services())
                elif self.command == "GET" and re.fullmatch(
                    r"/operations/[a-f0-9]{32}", self.path
                ):
                    result = manager.get(self.path.rsplit("/", 1)[1])
                elif self.command == "POST" and self.path == "/restart":
                    length = int(self.headers.get("Content-Length", "0"))
                    if (
                        not 1 <= length <= 4096
                        or self.headers.get_content_type() != "application/json"
                    ):
                        raise ValueError("Bounded JSON body required")
                    result = manager.submit(json.loads(self.rfile.read(length)))
                else:
                    raise LookupError("Route not found")
                self.reply(200, result)
            except LookupError as error:
                self.reply(404, dict(error=str(error)))
            except (ValueError, TypeError) as error:
                self.reply(400, dict(error=str(error)))
            except Exception:
                self.reply(503, dict(error="Lifecycle control unavailable"))

        do_GET = route
        do_POST = route

    return ThreadingHTTPServer((host, port), Handler)
