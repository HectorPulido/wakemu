# Wakemu — a Wakfu experiment

A personal experiment in understanding game protocols and building a Python server emulator. This is a work in progress; implemented systems have varying levels of coverage and testing.

## Features

- **Accounts and characters:** local login, character creation, saved progression, and multiple client profiles.
- **World exploration:** map movement, interactive objects, and transport between supported locations.
- **Turn-based combat:** placement, movement, spells, states, summons, and [WakIA monster AI](server/ai-jondo-service/README.md).
- **Multiplayer:** player groups, trading, joining fights, and combat spectating.
- **Inventory and builds:** bags, equipment, spell decks, and saved build selection.
- **Professions:** harvesting, planting, crafting, and profession experience.
- **Ecology:** plant growth, monster maturation and reproduction, and Wakfu/Stasis progression.
- **Progression and rewards:** combat experience, leveling, and supported loot and currency rules.
- **Web portal** with Adventures for players and a shared sign-in for administrators managing accounts, maps, sessions, settings and the shop.
- **Developer tools:** protocol inspection, client diagnostics, automated tests, and Docker services.

## Screenshots

**Combat with heroes**

<a href="screenshots/combatwithheroes.jpg"><img src="screenshots/combatwithheroes.jpg" alt="Turn-based combat with heroes" width="720"></a>

**Planting**

<a href="screenshots/planting.jpg"><img src="screenshots/planting.jpg" alt="Planting resources in the world" width="720"></a>

**Shop**

<a href="screenshots/shop.jpg"><img src="screenshots/shop.jpg" alt="Local shop interface" width="720"></a>

## What's missing

- **Combat coverage:** validate all classes, spells, summons, and monster mechanics through complete gameplay tests.
- **Dungeons and rewards:** finish compatibility and verify encounter rules, difficulty, drops, and currency end to end.
- **NPCs and quests:** expand playable dialogue, story progression, and quest rewards beyond supported interactions.
- **Social features:** finish validation of duels, private messaging, and specialized chat channels.
- **Performance and reliability:** reduce combat latency and resolve remaining synchronization and client presentation issues.
- **Fresh-clone setup:** replace private capture dependencies and automate the remaining runtime preparation.
- **Broader compatibility:** Wakfu **1.93.1+79** has full client compatibility with the features implemented by Wakemu. **1.93.1+81** has partial, unverified compatibility; complete gameplay compatibility is not established.

Developers and testers are welcome—report reproducible bugs, contribute fixes, or help make a fresh clone easier to run.

For more information, explore the [documentation](docs/README.md): follow the [setup guide](docs/getting-started.md), learn about the [architecture](docs/architecture.md), [protocol and server internals](docs/protocol/README.md), [combat and AI](docs/combat-and-ai.md), [world and ecology](docs/world-and-ecology.md), and [characters and items](docs/characters-and-items.md), or read about [administration](docs/administration.md), [known limitations](docs/limitations.md), and [contributing](docs/contributing.md).

## Run locally

Follow [Getting started](docs/getting-started.md) to prepare the host and download the clean PostgreSQL backup with Git LFS. The server can start without the game client. For a **new installation** with the backup in place, run these commands from the repository root.

```sh
cp .env.example .env
python3 tools/prepare-local-runtime.py --runtime-root .local-state/wakemu/world
docker compose up -d --build
docker compose ps
```

For an [existing installation](docs/getting-started.md#existing-installations), preserve your configuration, secrets and database volumes. Start existing images with `docker compose up -d`. Inspect startup with `docker compose logs --tail=100 postgres world web`.

When `web` is healthy, open `http://127.0.0.1:18086/player/`. The clean seed account `admin` with password `admin` goes directly to [Administration](docs/administration.md) until it has a character. Change the default password before sharing access.

To play, supply your own legally obtained **Wakfu 1.93.1+79** client. **1.93.1+81** has partial, unverified compatibility. See [launcher requirements and client placement](docs/getting-started.md#5-optional-install-and-launch-the-client). Start the launcher with `python3 client-tools/desktop-launcher.py` on macOS or Linux, or `py -3 client-tools/desktop-launcher.py` on Windows. Select **Wakemu Local** and use **Register** to create a player account or **Play** to sign in. After creating a character, choose **Achievements and dungeons → Open achievements** for Adventures.

## Client and third-party material

This is an independent educational experiment, unaffiliated with Ankama. I have no interest in distributing the official client or its assets; users must supply their own copy. The entire `client/`, private `.database/`, and generated `.runtime/` directories are excluded through [`.gitignore`](.gitignore). Wakfu and related marks belong to their respective owners.

My goal is to learn and experiment, with respect for Ankama's work and intellectual property—not to infringe anyone's rights or compete with the official game. If a rights holder has concerns, please open an issue so I can address them promptly. Please contribute original code and synthetic tests; do not submit client binaries or game assets.

### Mission authoring

Use the generic native-backed authoring CLI to inspect mission coverage, scaffold producer bindings, validate evidence, and publish locally: [mission toolkit workflow](agents_docs/reports/mission-toolkit/README.md).
