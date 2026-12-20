"""Local account API; no upstream game calls."""

from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime
import json
import os
import re
from urllib.parse import urlsplit
from wakfu_server.command_permissions import authorize_command, is_admin
from wakfu_server.combat_admin_recovery import CombatRecoveryRejected


def character_json(character):
    """Project the one native-only binary character section for the JSON API.

    Keep Store/native protocol values unchanged. Hex is explicit and reversible,
    like other serialized character components; unexpected binary fields still
    fail normal JSON validation instead of being silently coerced or dropped.
    """
    result = dict(character)
    section = result.get("achievement_section")
    if section is not None:
        if type(section) is not bytes:
            raise TypeError("Invalid native character achievement section")
        result["achievement_section"] = section.hex()
    return result


class AuthenticationError(ValueError):
    pass


_TEST_GET = re.compile(
    r"/test/(?:tasks|sessions|admin-sessions|command/[A-Za-z0-9_-]{1,128})"
)
_TEST_POST = re.compile(
    r"/test/(?:command|admin-command|admin/combat-recovery|tasks/[A-Za-z0-9_-]{1,128})"
)
_MAX_WORLD_RESPONSE = 1024 * 1024


def _world_request(origin, method, path, *, token=None, body=None):
    """Use only the configured internal origin. Never follow redirects or retry writes."""
    health = path == "/health"
    connection = HTTPConnection(
        origin.hostname, origin.port, timeout=2 if health else 10
    )
    headers = {"Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.request(method, path, body=body, headers=headers)
        with connection.getresponse() as response:
            size = response.length
            if (
                300 <= response.status < 400
                or response.headers.get_content_type() != "application/json"
                or size is None
                or not 0 < size <= _MAX_WORLD_RESPONSE
            ):
                raise ValueError("Invalid World response")
            return response.status, json.loads(response.read())
    finally:
        connection.close()


def make_api_server(
    store,
    host="127.0.0.1",
    port=18081,
    world_url=None,
    *,
    live_console=None,
    test_tasks=None,
    global_tasks=None,
    ecology_bridge=None,
    combat_recovery=None,
    bots_bridge=None,
    launcher_routes=None,
):
    """Bind an account API, an internal World listener, or the combined standalone API."""
    origin = urlsplit(world_url) if world_url is not None else None
    if origin is not None and (
        origin.scheme != "http"
        or not origin.hostname
        or origin.username is not None
        or origin.port == 0
        or origin.path not in ("", "/")
        or origin.query
        or origin.fragment
    ):
        raise ValueError("Expected an internal World HTTP origin")
    internal_only = origin is None and os.environ.get("WAKFU_WEB_EXTERNAL") == "1"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Never log passwords, authorization headers or tokens.

        def reply(self, status, value):
            def encode(value):
                if isinstance(value, datetime):
                    return value.isoformat()
                raise TypeError("Unsupported API response value")

            body = json.dumps(value, default=encode).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            try:
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionError, TimeoutError):
                # The client may already have timed out or rejected the body.
                # Never attempt a second HTTP response after a partial write.
                self.close_connection = True

        def token_access(self, token, kind):
            """Translate only token-shape/lookup failures to authentication errors."""
            if not isinstance(token, str) or not token:
                raise AuthenticationError("Acceso inválido o caducado")
            try:
                return store.token(token, kind)
            except ValueError:
                raise AuthenticationError("Acceso inválido o caducado") from None

        def test_access(self):
            header = self.headers.get("Authorization", "")
            if not header.startswith("Bearer ") or not header[7:]:
                raise AuthenticationError("Acceso inválido o caducado")
            token = header[7:]
            try:
                access = self.token_access(token, "api")
            except AuthenticationError:
                try:
                    access = self.token_access(token, "scheduler")
                except AuthenticationError:
                    raise AuthenticationError("Acceso inválido o caducado") from None
            if access["kind"] != "scheduler" and not is_admin(
                store, access["account_id"]
            ):
                raise PermissionError("Esta API requiere un administrador")
            return token, access

        def submit_command(
            self, token, access, character_id, command, request_id, *, administer=False
        ):
            if access["kind"] == "scheduler":
                raise PermissionError(
                    "El scheduler solo puede ejecutar tareas globales"
                )

            def authorize():
                current = self.token_access(token, "api")
                if not is_admin(store, current["account_id"]):
                    raise PermissionError("Permiso administrativo revocado")
                if type(character_id) is not int:
                    raise ValueError("Personaje inválido")
                # Ownership is enforced separately from the administrative role.
                with store.connection() as db:
                    owner = db.execute(
                        "SELECT account_id FROM characters WHERE id=%s AND deleted_at IS NULL",
                        (character_id,),
                    ).fetchone()
                if owner is None or (
                    not administer and owner["account_id"] != current["account_id"]
                ):
                    raise PermissionError("El personaje pertenece a otra cuenta")
                if administer:
                    # The panel can delegate only these two owned operations.
                    fields = command.split() if isinstance(command, str) else []
                    arity = {"!item": 3, "!tp": 5}.get(fields[0] if fields else "")
                    if arity is None or len(fields) != arity:
                        raise ValueError("Unsupported administration command")
                    for value in fields[1:]:
                        int(value)
                authorize_command(store, current["account_id"], command)

            authorize()
            return live_console.submit(
                character_id,
                command,
                request_id=request_id,
                requester_account_id=access["account_id"],
                authorize=authorize,
                delegated_by=access["account_id"] if administer else None,
            )

        def do_POST(self):
            if launcher_routes and launcher_routes(self):
                return
            if origin is not None and self.path.startswith("/internal/"):
                return self.reply(404, {"error": "Ruta desconocida."})
            if self.path.startswith("/internal/bots/"):
                return self.bots_request(post=True)
            if self.path.startswith("/internal/ecology/"):
                return self.ecology_request(post=True)
            test = self.path.startswith("/test/")
            if (internal_only and not test) or (
                origin is not None and test and not _TEST_POST.fullmatch(self.path)
            ):
                return self.reply(404, {"error": "Ruta desconocida."})
            try:
                token, access = self.test_access() if test else (None, None)
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 8192:
                    raise ValueError("Petición inválida.")
                self.connection.settimeout(5)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("Incomplete API body")
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("Objeto JSON requerido")
                if test and origin is not None:
                    return self.forward_test(token, raw)
                if (
                    self.path == "/test/admin/combat-recovery"
                    and combat_recovery is not None
                ):
                    if access["kind"] == "scheduler":
                        raise PermissionError(
                            "La recuperación no pertenece al scheduler"
                        )
                    current = self.token_access(token, "api")
                    if not is_admin(store, current["account_id"]):
                        raise PermissionError("Permiso administrativo revocado")
                    return self.reply(
                        200, combat_recovery.execute(current["account_id"], body)
                    )
                if self.path.startswith("/test/tasks/") and global_tasks is not None:
                    name = self.path.rsplit("/", 1)[1]
                    if name in global_tasks.names():
                        return self.reply(
                            200, global_tasks.run(name, body.get("request_id"))
                        )
                if (
                    self.path.startswith("/test/tasks/")
                    and test_tasks is not None
                    and live_console is not None
                ):
                    if access["kind"] == "scheduler":
                        raise PermissionError("Tarea fuera del scope del scheduler")
                    task = test_tasks[self.path.rsplit("/", 1)[1]]
                    # Registry entries enqueue session-owned commands, never execute game actions here.
                    result = self.submit_command(
                        token,
                        access,
                        task["character_id"],
                        task["command"],
                        body.get("request_id"),
                    )
                    return self.reply(
                        202 if result["status"] in ("pending", "running") else 200,
                        result,
                    )
                if (
                    self.path in ("/test/command", "/test/admin-command")
                    and live_console is not None
                ):
                    result = self.submit_command(
                        token,
                        access,
                        body["character_id"],
                        body["command"],
                        body.get("request_id"),
                        administer=self.path == "/test/admin-command",
                    )
                    return self.reply(
                        202 if result["status"] in ("pending", "running") else 200,
                        result,
                    )
                if test:
                    return self.reply(404, {"error": "Ruta desconocida."})
                if self.path == "/register":
                    return self.reply(
                        201, store.register(body["username"], body["password"])
                    )
                if self.path == "/login":
                    username, password = body["username"], body["password"]
                    if not isinstance(username, str) or not isinstance(password, str):
                        raise ValueError("Credenciales inválidas.")
                    try:
                        account = store.authenticate(username, password)
                    except ValueError:
                        raise AuthenticationError(
                            "Usuario o contraseña incorrectos."
                        ) from None
                elif self.path == "/remember":
                    previous = self.token_access(body["remember_token"], "remember")
                    account = {
                        "id": previous["account_id"],
                        "username": previous["username"],
                    }
                else:
                    token = self.headers.get("Authorization", "").removeprefix(
                        "Bearer "
                    )
                    access = self.token_access(token, "api")
                    if self.path == "/characters":
                        return self.reply(
                            201,
                            character_json(
                                store.create_character(access["account_id"], **body)
                            ),
                        )
                    if self.path == "/game-token":
                        return self.reply(
                            200,
                            {
                                "game_token": store.issue_token(
                                    access["account_id"], "game"
                                )
                            },
                        )
                    if self.path == "/logout":
                        store.revoke_token(token)
                        if body.get("remember_token"):
                            store.revoke_token(body["remember_token"])
                        return self.reply(200, {"ok": True})
                    return self.reply(404, {"error": "Ruta desconocida."})
                result = {
                    "account": account,
                    "game_token": store.issue_token(account["id"], "game", ttl=300),
                    "api_token": store.issue_token(account["id"], "api", ttl=3600),
                }
                if body.get("remember"):
                    result["remember_token"] = store.issue_token(
                        account["id"], "remember", ttl=30 * 86400
                    )
                self.reply(200, result)
            except AuthenticationError:
                self.reply(401, {"error": "Acceso inválido o caducado."})
            except PermissionError:
                self.reply(403, {"error": "Operación no autorizada."})
            except CombatRecoveryRejected as error:
                self.reply(409, {"error": str(error)})
            except (ValueError, KeyError, TypeError):
                self.reply(400, {"error": "Datos o acceso inválidos."})
            except Exception:
                self.reply(
                    503, {"error": "La tarea o almacenamiento no está disponible."}
                )

        def forward_test(self, token, body=None):
            # World checks the same live credential, task scope and character ownership.
            try:
                status, value = _world_request(
                    origin, self.command, self.path, token=token, body=body
                )
            except (HTTPException, OSError, ValueError):
                return self.reply(503, {"error": "World no disponible."})
            return self.reply(status, value)

        def get_test(self, access):
            if self.path == "/test/tasks" and (
                test_tasks is not None or global_tasks is not None
            ):
                return self.reply(
                    200,
                    [
                        {"name": name, "character_id": task["character_id"]}
                        for name, task in (test_tasks or {}).items()
                        if access["kind"] != "scheduler"
                    ]
                    + [
                        dict(name=name, scope="global")
                        for name in (
                            global_tasks.names() if global_tasks is not None else []
                        )
                    ],
                )
            if (
                self.path in ("/test/sessions", "/test/admin-sessions")
                and live_console is not None
            ):
                if access["kind"] == "scheduler":
                    raise PermissionError("Scope no autorizado")
                return self.reply(
                    200,
                    [
                        session
                        for session in live_console.list_sessions()
                        if self.path == "/test/admin-sessions"
                        or session["account_id"] == access["account_id"]
                    ],
                )
            if self.path.startswith("/test/command/") and live_console is not None:
                if access["kind"] == "scheduler":
                    raise PermissionError("Scope no autorizado")
                try:
                    receipt = live_console.poll(self.path.rsplit("/", 1)[1])
                    if receipt.get("requester_account_id") != access["account_id"]:
                        raise PermissionError("Resultado de otra cuenta")
                    return self.reply(200, receipt)
                except ValueError as error:
                    return self.reply(404, {"error": str(error)})
            return self.reply(404, {"error": "Ruta desconocida."})

        def do_GET(self):
            if launcher_routes and launcher_routes(self):
                return
            if origin is not None and self.path.startswith("/internal/"):
                return self.reply(404, {"error": "Ruta desconocida."})
            if self.path.startswith("/internal/bots/"):
                return self.bots_request(post=False)
            if self.path.startswith("/internal/ecology/"):
                return self.ecology_request(post=False)
            if self.path.startswith("/test/"):
                if origin is not None and not _TEST_GET.fullmatch(self.path):
                    return self.reply(404, {"error": "Ruta desconocida."})
                try:
                    token, access = self.test_access()
                    if origin is not None:
                        return self.forward_test(token)
                    return self.get_test(access)
                except AuthenticationError:
                    return self.reply(401, {"error": "Acceso inválido o caducado."})
                except PermissionError:
                    return self.reply(403, {"error": "Operación no autorizada."})
                except Exception:
                    return self.reply(503, {"error": "Almacenamiento no disponible."})
            if self.path == "/health":
                try:
                    with store.connection() as db:
                        db.execute("SET LOCAL statement_timeout = '1s'")
                        db.execute("SELECT 1 AS healthy").fetchone()
                except Exception:
                    return self.reply(503, {"ok": False, "storage": "postgresql"})
                if origin is not None:
                    try:
                        status, value = _world_request(origin, "GET", "/health")
                        if (
                            status != 200
                            or not isinstance(value, dict)
                            or value.get("ok") is not True
                        ):
                            return self.reply(503, {"ok": False, "world": False})
                    except (HTTPException, OSError, ValueError):
                        return self.reply(503, {"ok": False, "world": False})
                return self.reply(
                    200,
                    {
                        "ok": True,
                        "storage": "postgresql",
                        "protocol": "local prototype",
                    },
                )
            if internal_only:
                return self.reply(404, {"error": "Ruta desconocida."})
            try:
                access = self.token_access(
                    self.headers.get("Authorization", "").removeprefix("Bearer "), "api"
                )
                if self.path == "/characters":
                    return self.reply(
                        200,
                        [
                            character_json(row)
                            for row in store.characters(access["account_id"])
                        ],
                    )
                self.reply(404, {"error": "Ruta desconocida."})
            except AuthenticationError:
                self.reply(401, {"error": "Acceso inválido o caducado."})

        def bots_request(self, *, post):
            from wakfu_server.bots.bridge import BotBusy, BotConflict, MAX_BODY_BYTES

            if bots_bridge is None:
                return self.reply(404, {"error": "Bot bridge is disabled"})
            if not bots_bridge.authorized(self.headers.get("Authorization", "")):
                return self.reply(401, {"error": "Invalid bot credential"})
            try:
                body = None
                if post:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= MAX_BODY_BYTES:
                        return self.reply(413, {"error": "Invalid bot body length"})
                    self.connection.settimeout(5)
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError("Incomplete bot body")
                    body = json.loads(
                        raw,
                        parse_constant=lambda value: (_ for _ in ()).throw(
                            ValueError(value)
                        ),
                    )
                    if type(body) is not dict:
                        raise ValueError("Object body required")
                return self.reply(
                    200, bots_bridge.request("POST" if post else "GET", self.path, body)
                )
            except BotConflict as error:
                return self.reply(409, {"error": str(error)})
            except PermissionError:
                return self.reply(403, {"error": "Bot capability is not enabled"})
            except LookupError:
                return self.reply(404, {"error": "Unknown bot endpoint"})
            except (ValueError, TypeError, UnicodeError, OverflowError):
                return self.reply(400, {"error": "Invalid bot request"})
            except BotBusy:
                return self.reply(503, {"error": "Bot bridge is busy"})
            except Exception:
                return self.reply(503, {"error": "Bot bridge unavailable"})

        def ecology_request(self, *, post):
            from wakfu_server.ecology.protocol import MAX_BODY_BYTES, bounded_json
            from wakfu_server.ecology.world_bridge import EcologyBusy

            if ecology_bridge is None:
                return self.reply(404, {"error": "Ecology bridge is disabled"})
            if not ecology_bridge.authorized(self.headers.get("Authorization", "")):
                return self.reply(401, {"error": "Invalid ecology credential"})
            try:
                if not post and self.path == "/internal/ecology/snapshot":
                    return self.reply(200, ecology_bridge.snapshot())
                if post and self.path == "/internal/ecology/apply":
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= MAX_BODY_BYTES:
                        return self.reply(413, {"error": "Invalid ecology body length"})
                    self.connection.settimeout(5)
                    body = bounded_json(self.rfile.read(length))
                    return self.reply(200, ecology_bridge.apply(body))
                return self.reply(404, {"error": "Unknown ecology route"})
            except (ValueError, TypeError, KeyError):
                return self.reply(400, {"error": "Invalid ecology request"})
            except EcologyBusy:
                return self.reply(503, {"error": "Ecology bridge is busy"})
            except Exception:
                return self.reply(503, {"error": "Ecology bridge unavailable"})

    return ThreadingHTTPServer((host, port), Handler)


def serve_api(store, host="127.0.0.1", port=18081, *, on_ready=None, **options):
    """Blocking World/standalone entry point with the existing readiness callback."""
    server = make_api_server(store, host, port, **options)
    if on_ready is not None:
        on_ready(server)
    server.serve_forever()
