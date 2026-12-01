# Limitations and useful next steps

[Wiki home](README.md) · Related: [Contributing](contributing.md)

Wakemu is an experiment, not a complete replacement for the official game. Source implementation, automated verification, deployed images, and manual acceptance are separate milestones. This page describes broad gaps rather than keeping a release-by-release issue ledger.

## Areas that need work

- **Reproducible installation:** world still depends on ordered bootstrap records and separately prepared runtime inputs; current source loads those records from PostgreSQL, while older image/configuration paths use a private capture file.
- **Combat completeness:** shared effects, class mechanics, summons, and monster abilities need broader end-to-end validation; unsupported behavior must remain explicit.
- **Performance:** fight startup, tactical search, spell handling, and client synchronization still need measurement and refinement.
- **Dungeons and rewards:** supported encounter and reward paths do not establish complete dungeon, boss, difficulty, or loot coverage.
- **NPCs and quests:** some definitions still lack the NPCs, dialogue, objectives, or rewards needed to play them through. See [Quests](TODOs/quests.md) for playable routes and pending checks.
- **Social and item systems:** specialized channels, duels, personal spaces, and advanced item behavior have uneven coverage and remaining acceptance work.
- **Client compatibility:** Wakfu **1.93.1+79** has full client compatibility with the features implemented by Wakemu; this does not imply that every feature of the official game is implemented. **1.93.1+81** has partial, unverified compatibility. Launcher and protocol checks passed, but complete gameplay, all classes, victory rewards, version-specific planting/dungeon agents, and changed spell, effect, recipe, and loot data have not been fully validated with +81. Other client versions are unsupported.
- **Portable testing:** some historical integration and research checks still require private inputs or an explicitly configured test database.

## High-value contributions

A reliable first-run path, synthetic protocol fixtures, reusable missing combat operations, and complete gameplay regression journeys would make the project easier for others to use. Bug reports are most useful when they include the client version, reproduction steps, expected behavior, and sanitized logs.

Internal issue records and detailed evidence remain in `agents_docs/`; they may include historical or source-only work. Check current code and image contents before treating an old report as a description of the running server.
