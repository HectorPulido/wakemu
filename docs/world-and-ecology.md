# World and ecology

[Wiki home](README.md) · [Combat and AI](combat-and-ai.md) · [Quests](TODOs/quests.md) · [Dungeons](TODOs/dungeons.md)

## Maps and interactions

Maps combine terrain with live players, monsters, resources and interactive objects. The server checks the route and the destination, including height. If two objects overlap on screen, approach the one you need on its own floor.

Transports can require discovery, a fare or a particular story step. Use the indicated boat, door or portal when the journal asks you to travel. A quest can check how you arrived as well as where you are. Wait for the destination scene to load before interacting again.

## Resources and professions

Planting checks the seed, cell, profession requirements and chance of success. Resources progress through growth stages. Harvesting can grant products and profession experience. Depleted fishing and mining locations have their own recovery rules.

Weather and territory can affect planting. The percentage shown by the client can differ from the chance the server applies.

## Finding monsters for a quest

Check the journal for the species, region and type of encounter. A hunt in a public habitat, an ambush triggered by bait and a dungeon objective can involve the same species but have different requirements.

- **Wild populations** wander, mature and reproduce. Removing a wild group can change the region's population and your Wakfu or Stasis according to local conditions.
- **Quest encounters** created specifically for a character, such as a bait ambush, have their own targets. Defeating them can grant quest progress and combat rewards without reducing the wild population or changing your ecological alignment.
- **Scarce quest targets** can recover in an occupied public region. For eligible renewable species, the server counts living and already reserved monsters and aims for three of each required form. It adds up to four monsters per check, subject to the region's capacity, available space and population settings.

If a habitat looks empty, stay in the correct region and check nearby groups again after a short wait. Checks are spaced at least 30 seconds apart per region. A recent administrative clear gives the area a five-minute pause. Recovery creates new groups on suitable ground, away from occupied cells and surfaces where monsters cannot start a fight. It excludes bosses, one-off story actors and special event groups.

## The ecology worker

The ecology service plans changes to plants, monsters, population and weather in the background. The world server checks that each proposal still matches the current map before applying it. For example, a group that has entered combat can no longer follow an earlier wandering plan.

The world server also checks for shortages in occupied quest habitats. It verifies space again before saving a group and showing it to players. A check can wait until the next cycle if the map is busy.

## Quest encounters and retries

Follow the current journal step before attacking. A dialogue choice, object or walk trigger can start a fight for the character who activated it. In a private ambush that offers a rest after defeat, let your character recover. If the same group is still beside you, select its sword to retry or step away and walk back. If a speaker started the encounter, you may need to speak to them again.

Two reconstructed quest steps have specific rules.

| Quest | How to progress | After defeat |
| --- | --- | --- |
| Amakna contest (4252) | Sign up for the contest. A Moogrr battle replaces the beauty minigame. Win and report to Old Joe. | Sign up again. |
| Xelorium Observatory (2497) | Activate the same device for three separate battles against one, two and then three machines. Use it again after each of the first two wins. The third win completes the objective. | Use the device to restart at wave one. |

## Dungeons and steles

Each dungeon visit tracks the party, difficulty, current room and encounter results. Finish the room objective and check the journal before taking the exit. Some routes require a conversation, a pickup or an interaction inside the cleared room.

At a stele, agree on the difficulty choices and extra rewards before confirming. Each stele charges its base activation cost **once per visit**, even when you select multiple difficulties. Extra paid reward choices can still cost more. The selection is shared by the party and locked for that visit. Reopening the panel shows the saved selection without charging again.
