# Administration and troubleshooting

[Wiki home](README.md) · Related guides include [Getting started](getting-started.md) and [Architecture](architecture.md).

## First login after a clean restore

Skip this step for an existing installation. The [clean seed](getting-started.md) includes a five-character temporary password. The browser requires 8–256 characters. Once `web` is healthy and before exposing any service, run this command from the repository root in an interactive terminal. It verifies the seed credential and prompts privately for its replacement. Keep the account disconnected from the game.

```sh
docker compose exec web python3 -c '
import os
from getpass import getpass
from wakfu_server.admin_domain import AdminService
from wakfu_server.storage.store import Store

store = Store(os.environ["WAKFU_DATABASE_URL"])
try:
    account = store.authenticate("admin", "admin")
    password = getpass("New administrator password: ")
    if password != getpass("Confirm password: "):
        raise SystemExit("Passwords differ")
    AdminService(store).update_account(account["id"], {"password": password}, "local-setup")
    print("Administrator password updated")
finally:
    store.close()
'
```

If the seed credential has already changed, use the existing administrator password. This procedure does not reset a previously secured account.

## Sign in to the portal

1. Open `http://127.0.0.1:18086/player/` in a browser on the server machine. Sign in with a Wakemu game account. The standard Compose installation uses one login for Adventures and Administration.
2. If the account has administrator permissions, choose **Administration** in Adventures. An administrator without a character goes straight to the panel. A regular player needs a character to open Adventures.
3. For subsequent password changes, open **Accounts**, select the account, enter **New password**, keep its existing permissions and save. Sign in again with the new password.

Use the same browser tab and host name when switching views. The portal keeps the session in tab storage. Opening `http://127.0.0.1:18086/admin/` without a valid administrator session takes you back to Adventures. The launcher and in-game views grant player access only. To administer the server, sign in directly in the browser. Signing out of the panel ends the shared portal session.

## Local interfaces

| Default address | Purpose |
| --- | --- |
| `http://127.0.0.1:18086/player/` | Adventures and browser sign-in |
| `http://127.0.0.1:18086/admin/` | Administrator panel |
| `http://127.0.0.1:18081` | Account API and local launcher's Adventures connection |
| `http://127.0.0.1:18083` | In-game shop API, also available on port `18080` |
| `127.0.0.1:15432` | PostgreSQL |

The `web` service handles all four HTTP ports. Retire bookmarks to port `18084` and sign in with the game account. The shared panel no longer reads a separate `admin-credentials.json` file. Open the shop inside the game or edit its catalog in Administration.

If the web container reports a permission error reading a secret, check that `WAKFU_SERVICE_UID` and `WAKFU_SERVICE_GID` in `.env` match the credential owner. Keep the files private. After correcting those values, recreate just the web service with `docker compose up -d --no-deps web`.

## Manage players and services

Use the panel to inspect accounts, character inventories, sessions and maps, edit the shop catalog and settings, and review the audit history. Disconnect an account from the game before editing its credentials or permissions.

**Deliver an item** and **Teleport character** appear only for online characters when the operator has configured a World API token. Compose mounts the host file `.database/secrets/admin/world-api-token` at the path specified by `WAKFU_ADMIN_WORLD_TOKEN_FILE`. The setup script leaves this optional token unconfigured. World validates each action against the active character session. Wait for a completed or failed receipt before retrying a pending action.

Settings are stored in PostgreSQL. Follow the editor's indication of when each change takes effect. Existing fights or dungeon instances may retain their starting configuration.

The private `admin-control` service can restart existing containers for `world`, `ecology`, `web`, `wakia` and the optional `profiler`. Restarting World disconnects players. Restarting Web briefly interrupts sign-in, the shop and both portal views. Refresh the panel after Web returns. A restart keeps the current image. If only web code changed and the dependencies are healthy, rebuild and recreate just that service with `docker compose up -d --build --no-deps web`.

## Storage

Back up the PostgreSQL and Redis volumes, `.env`, `.database/secrets/` and the configured World data directory together. The [clean backup](../database/README.md) initializes an empty PostgreSQL volume only. It cannot recover later player progress. See [Keep the installation data](getting-started.md#4-keep-the-installation-data) for default paths.

## Troubleshooting

Run these commands from the repository root.

```sh
docker compose ps
docker compose logs --tail=100 web admin-control world wakia ecology postgres
curl --fail http://127.0.0.1:18081/health
curl --fail http://127.0.0.1:18083/health
curl --fail http://127.0.0.1:18086/admin/health
```

- **Web is waiting for World.** Inspect PostgreSQL restore and migration logs, secret mounts and catalog publication. The first health check above depends on PostgreSQL and World. The other two check the shop and panel.
- **Administration is missing.** Check the game account's administrator permission, enable browser session storage and sign in again at the browser address above.
- **Client cannot connect.** Check the selected server, client version and advertised World address. On macOS or Linux, `bash client-tools/client.sh check` prepares local agents and checks network isolation without opening the game.
- **Monsters or resources stop updating.** Inspect `wakia` and `world` logs for combat decisions, and `ecology` and `world` logs for population changes.
- **Progress appears missing.** Verify the active PostgreSQL volume and inspect session ownership and save errors before attempting a restore.

Detailed World events appear in `.local-state/wakemu/world/logs/game-server.jsonl` by default. Remove credentials and player or session details before sharing logs.
