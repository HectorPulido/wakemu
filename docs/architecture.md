# Architecture

[Wiki home](README.md) · Related: [Administration](administration.md)

## The main path

The supplied client connects to Wakemu through project-written launch and compatibility tools. The world server receives binary game messages, validates requests, changes game state, and sends the responses the client expects.

`server/local_game_server.py` connects protocol handling to the domain modules in `server/wakfu_server/`. Combat, maps, items, characters, and storage are separated by responsibility. Those folders also extend the Python package search path, so an import such as `wakfu_server.native_catalog` can refer to a module in `storage/`.

## Services

| Service | Responsibility |
| --- | --- |
| `world` | Native game, dispatcher and chat connections, gameplay sessions and internal World operations. |
| `postgres` | Durable accounts, characters, catalogs, settings, and gameplay records. |
| `redis` | Versioned catalog caching and the movement position journal. |
| `wakia` | WakIA tactical planning for monsters. |
| `ecology` | Background planning for resource, population, and weather changes. |
| `web` | Account and launcher APIs, Adventures, administration, the objectives worker and the in-game shop. |
| `admin-control` | Private broker for service status and restarts requested through the panel. |

The optional profiler is configured separately. Compose publishes local endpoints on loopback by default and keeps worker communication on internal networks.

## Web and launcher connections

The desktop launcher uses `web` for registration and login. The game client then connects directly to `world` over the dispatcher, game and chat ports. In the default Compose installation, `web` waits for World, PostgreSQL and Redis to be healthy. Its HTTP listeners and objectives worker share one process and one application database pool.

| Host port | What connects here |
| --- | --- |
| `18081` | The local launcher uses the account API and exchanges a short-lived launch token for player access to Adventures. The health endpoint checks PostgreSQL and World. |
| `18083` and `18080` | Both reach the same in-game shop API. |
| `18086` | The browser portal serves Adventures at `/player/` and Administration at `/admin/`. |

A direct browser login can grant both views to an administrator. The panel checks the account's current permissions on each request and requires a CSRF token for changes. Launches from the desktop or game grant player access only. The private `admin-control` container holds the Docker socket and limits restart requests to managed services. See [Administration](administration.md) for sign-in and service checks.

## Who owns the truth?

World decides whether gameplay actions can commit. AI proposes actions; ecology prepares changes that world validates before applying. Neither worker can bypass the relevant gameplay checks.

For the transport and message-level view, read [Protocol and server internals](protocol/README.md).

PostgreSQL owns durable data. Catalogs are published as complete revisions, and processes pin their catalog revision to avoid mixing incompatible definitions. Redis accelerates reads; it is not an alternative source for missing catalogs.

Movement is buffered and journaled with session ownership checks, then written to PostgreSQL in batches and at lifecycle boundaries. This avoids a database write for every step while preventing an old connection from overwriting a newer character session.
