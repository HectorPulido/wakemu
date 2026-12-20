# Combat and AI

[Wiki home](README.md) · [Characters and items](characters-and-items.md) · [World and ecology](world-and-ecology.md)

## From the world to a fight

Select the sword on a wild group to approach it. The group can briefly pause its wandering while you close the distance. Choosing another destination cancels the approach. If the group becomes unavailable, select another target.

The server builds the arena from connected terrain and checks that each fighter fits without overlapping another. A bridge can support movement while excluding monster starting positions. If a wild group needs a larger arena, the server tries to keep the two sides close enough to engage. Story fights can reserve specific cells for actors or glyphs.

During placement, choose an available starting cell and select **Ready**. Some encounters begin when you walk into a trigger, finish a conversation or use an object. Follow the journal if the target has no usable sword.

## Taking a turn

Check the highlighted fighter and the available action points (AP) and movement points (MP). The server checks who controls that fighter, the cost, the movement path, range, target and line of sight. A spell that accepts an empty cell can spend AP even if it hits nobody. When models overlap, check the highlighted target before confirming the cast.

Quest fights sometimes change the controls for the duration of the encounter.

| Encounter | What to look for |
| --- | --- |
| Mount training | After Ready, use the trainer's temporary skills to capture the mount. Your usual spell deck returns after the fight. |
| Bilbyza DJ challenge | Look for two temporary bars with four commands each. Match the current sequence and the colored floor pads. If a new sequence appears, start at its first command. |
| Vertox | Hit a clock to create the timed zone. Start your turn inside the zone to gain Timely, then attack Vertox while the state is active. |

## Spells are shared building blocks

The server previews the main spell action on a copy of the fight. It checks costs and processes the effects in order. If a required effect cannot run, the server rejects the action without applying partial damage or charging part of the cost.

Players and monsters share rules for damage, healing, displacement, resource changes, states and summons. Effects can trigger on movement, damage or a turn boundary. This is why stepping on a trap and starting a turn on a glyph can have different results. Some encounters also let you target objects such as clocks and pillars directly.

## Monster decisions

The AI service uses combat previews to compare moves and spells within a time budget. The world server checks each proposed action against the current fight. Some monsters retreat at low health. Some boss abilities require a specific encounter event. For example, Vaal'Enthia's Disintegration depends on the corruption mechanic and cannot be freely chosen as an opening attack.

## Ending and recovering fights

The server waits for participating clients to confirm turn animations. A timer at zero can mean a previous turn is still finishing. If the game says it is waiting for **your client** to finish an enemy turn and the fight stays frozen, reconnect and select the same character. The server can restore an active fight from its saved state, including the current turn and surviving summons. The warning does not end the turn for you.

After the result, give the world scene time to load. A story may continue with a conversation or cinematic, even after a scripted defeat. Check the journal before leaving the room. Reconnecting does not grant a second set of rewards.
