# Administration and troubleshooting

[Wiki home](README.md) · Related guides include [Getting started](getting-started.md) and [Architecture](architecture.md).

## Sign in to the portal

1. Open `http://127.0.0.1:18086/player/` in a browser on the server machine. Sign in with a Wakemu game account. The standard Compose installation uses one login for Adventures and Administration.
2. If the account has administrator permissions, choose **Administration** in Adventures. An administrator without a character goes straight to the panel. A regular player needs a character to open Adventures.
3. On a fresh installation, the [clean seed](getting-started.md) supplies the administrator account `admin` with password `admin`. Under **Accounts**, open `admin`, set **New password**, keep **Administrator permissions** selected and save. Sign in again with the new password. Change this default before sharing access.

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
