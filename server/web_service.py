"""One process and application database pool for Wakemu's web endpoints."""

from contextlib import ExitStack
from importlib import import_module
import logging
import os
from pathlib import Path
import signal
import threading
from urllib.parse import urlsplit

from wakfu_server.admin_domain import AdminService
from wakfu_server.admin_http import make_handler as admin_handler
from wakfu_server.api import make_api_server
from wakfu_server.objectives import player_http
from wakfu_server.shop_cache import PublicCatalogCache, redis_from_environment
from wakfu_server.shop_domain import ShopService
from wakfu_server.storage.store import Store

shop = import_module("shop-service.readiness")
objectives = import_module("objectives-service.service")
ROOT = Path(__file__).resolve().parent


def portal_handler(store):
    admin = admin_handler(
        AdminService(store), static_dir=ROOT / "admin-service" / "static", portal=True
    )

    class Portal(admin, objectives.Handler):
        """Serve both interfaces on the player origin with distinct API guards."""

        def route(self):
            path = urlsplit(self.path).path
            if path == "/admin" and self.command == "GET":
                self.send_response(308)
                self.send_header("Location", "admin/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path.startswith("/admin/"):
                self.path = self.path[len("/admin") :]
                if self.command == "OPTIONS":
                    return self.respond(405, {"error": "Method not allowed"})
                return admin.handle_request(self)
            if self.command not in ("GET", "POST", "PUT", "OPTIONS"):
                return self.respond(405, {"error": "Method not allowed"})
            return objectives.Handler.handle_request(
                self, self.command in ("POST", "PUT")
            )

        do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = do_OPTIONS = route

    return Portal


def make_servers(stack, store, host="0.0.0.0"):
    """Keep native compatibility endpoints alongside one browser origin."""
    domain = ShopService(store)
    domain.public_cache = PublicCatalogCache(
        domain.load_public_catalog,
        domain.catalog_revision,
        redis_client=redis_from_environment(),
    )
    servers = {}
    servers["portal"] = portal = stack.enter_context(
        objectives.make_server(host, 8094, store=store, handler=portal_handler(store))
    )

    def launcher_routes(handler):
        # Desktop embeds Adventures on its authentication origin.
        if not player_http.is_player_route(urlsplit(handler.path).path):
            return False
        player_http.dispatch(
            handler,
            portal.connection,
            ROOT / "objectives-service" / "static",
            launcher_portal=portal,
        )
        return True

    servers["accounts"] = stack.enter_context(
        make_api_server(
            store,
            host,
            18081,
            world_url=os.environ.get("WAKFU_WORLD_URL", "http://world:18081"),
            launcher_routes=launcher_routes,
        )
    )
    servers["shop"] = stack.enter_context(shop.make_ready_server(domain, host, 18083))
    return servers


def main():
    logging.basicConfig(level=logging.INFO)
    stopping = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopping.set())

    with ExitStack() as stack:
        store = Store(os.environ["WAKFU_DATABASE_URL"])
        stack.callback(store.close)
        servers = make_servers(stack, store)
        worker = threading.Thread(
            target=objectives.worker,
            name="objectives",
            kwargs={"stop": stopping, "connection": store.database.pool.connection},
            daemon=True,
        )
        worker.start()
        stack.callback(worker.join, 5)
        stack.callback(stopping.set)
        threads = [worker]
        for name, server in servers.items():
            thread = threading.Thread(
                target=server.serve_forever, name=name, daemon=True
            )
            thread.start()
            stack.callback(server.shutdown)
            threads.append(thread)
        while not stopping.wait(1):
            for thread in threads:
                if not thread.is_alive():
                    raise RuntimeError(
                        f"Web component stopped unexpectedly: {thread.name}"
                    )


if __name__ == "__main__":
    main()
