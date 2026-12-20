# Class testing checklist

**Local review · December 20, 2026** · All 18 required A scenarios and all 11 listed B scenarios passed. A checkmark records a successful A run, including victory and a playable return. Each note gives the local fight numbers. The checks cover the behaviors below. Other spell effects can still be incomplete.

There were 29 victories and two defeats in 31 fights. The assisted finish in 3816 was repeated without assistance in 3817. Anutrof and Tymador lost in 3832 and 3837 and won their next fights. These results span successive server fixes.

## Repeat the review

1. Use disposable local characters. Start without equipment or optional passives unless a step specifies one. If necessary, use `!nivel 200` and sign back in. This permanently raises the selected character's level. Equip the named attacks and check the extra action bar for granted spells. Names below match the Spanish client.
2. In exploration use `!tp 527 -26 122 0` in Astrub. With local test permissions, use `!mob 1152 69 1` for one durable Cuerbok. Where the steps call for Tofu, use `!mob 4 8 1` for one or `!mob 4 8 3` for three. Right-click the intended enemy, choose the sword and click Ready. Leave room to move and avoid penalty tiles.
3. Play A, then B where listed. Start a fresh fight when indicated. Compare the acting fighter's AP, MP, WP and class resources before and after each action. Check the target, timing, next turn and control of any summoned fighter. Damage and healing values below are examples from the recorded fights. Compare against current stats and tooltips.
4. Win using normal actions, close Victory, walk at least two cells and check the exploration bar. Do not inject combat resources or states. For a failure record the class, scenario, turn, spell, target, time and first unexpected result. Keep a stuck fight open if possible. Record an unavailable setup as **not run** and tick a class only after A succeeds.

## Classes

- [x] **Cra (Ocra)** — Beacons and ranged control. **Result** · 3812 · One 49 HP reaction. Desbalizaje cost 1 AP and the same cell accepted another beacon. Enemy MP went 5 → 3 → 5.

  **A** · Use "Flecha de Retroceso" to open a lane. Place "Baliza de Destrucción" beside the enemy and hit the beacon with "Flecha Fulminante". Expect one reaction against the eligible enemy. Use "Desbalizaje" and place another beacon on the same cell. Check that turns continue.

  **B** · Use "Flecha Azotadora". Actual MP loss must survive the enemy's upcoming turn start, then expire after that turn. Maximum MP stays unchanged.

- [x] **Iop (Yopuka)** — Ordered combos and Preparation. **Result** · 3813–3814 · A spent 1 + 1 + 2 AP. Fresh B spent 2 MP, 1 WP and 3 AP. See the separate threshold case below.

  **A** · With two clear cells behind a living target, use "Ráfaga" → "Ráfaga" → "Bofetada" in one turn. Expect the completed combo's two-cell push, normal costs and no stalled turn.

  **B** · In a fresh fight starting without Preparation, use "Borrasca" → "Borrasca" → "Uppercut" → "Jabs". Preparation rises by 20 before "Jabs", then is consumed.

- [x] **Sacrier (Sacrógrito)** — Self-damage storage, healing and armor. **Result** · 3815 · The pair spent 4 AP and 1 WP. HP went 2447 → 2305 → 2447 and armor rose from 0 to 207. An empty repeat restored no HP.

  **A** · Note HP/armor, use "Sangre a Sangre" beside a durable enemy, then "Corazón Sanguíneo" on yourself while storage is available. Expect enemy/self damage, then stored-damage restoration and native armor. Repeat without fresh self-damage and check that the old reserve gives no healing.

- [x] **Eniripsa (Aniripsa)** — Healing summons and resurrection. **Result** · 3816–3817 and 3842 · The round display now advances after the summon retires. Both revived heroes cast again. Each later KO played once.

  **A** · Equip "Súper Cunejo II", stay outside "Contra Natura" and summon "Cunejo". Expect exactly one super summon with its own usable turn/bar. Against one Tofu use "Abnegación" on the owner from the summon bar. Resummon on its retirement cell when legal, then repeat. Confirm one live slot and an advancing round counter.

  **B** · Bring a level 200 Uginak and a low-level Ocra against Cuerbok. Keep a third fighter alive when an ally falls. Use "Anisurrección" on the fallen ally for 2 AP and 1 WP. Check the returning model and turn. Move out of tackle and cast. Let that ally fall again and watch for a single KO. In 3842 the Uginak was tackled but cast Disturbio. The revived Ocra walked two cells and cast Flecha Azotadora.

- [x] **Osamodas** — Persistent captures and controlled creatures. **Result** · 3818–3819 · One Tofu persisted through reconnect and victory. It walked two cells and used Piquito de Tofu for 1 WP. Both form changes updated the portrait and model.

  **A** · Start with an empty roster. Cast "Invocación" on a living Tofu from `!mob 4 8 1` and defeat it for one capture. Reconnect to confirm persistence. Against three new Tofus, summon it on a free cell and use its own movement/action on its turn. Capture remains after victory without duplication.

  **B** · Without "Trascendencia Dracónica", enter "Forma Dracónica" and use "Pesante" on yourself with an adjacent enemy. Expect area damage. Transform back and enter dragon form again when legal. Check both the model and portrait after each change.

- [x] **Ouginak (Uginak)** — Prey ownership and "Wauwau" control. **Result** · 3820 and 3841 · Presa cost 1 WP. Wauwau spent its own 6 AP. With Cubil (6271) the pair swapped at owner turn end and swapped back after a stationary dog turn.

  **A** · Fight three Tofus. Mark an enemy with "Presa", summon "Wauwau" and play a legal move/action on its genuine turn. Expect the correct marked enemy, one summon/timeline slot and its own resources. Continue another owner turn without a bar swap or zero-second deadlock.

- [x] **Masqueraider (Zobal)** — Controlled copy and cleanup. **Result** · 3821–3823 · After fixes, the copy paid 1 WP for Entrechoque and Señales healed an ally and damaged an enemy. Cleanup passed. Lethal damage transfer remains open.

  **A** · Use "Espíritu Enmascarado" on a free adjacent cell. On the copy’s turn use "Entrechoque" on an enemy and "Señales" on a wounded ally, then on an enemy when in range. Let the copy die while combat continues, finish and start another fight. Expect appropriate copied spells, independent payment, correct death identity and no stale copy/bar/timeline entry. Respect recast restrictions.

- [x] **Huppermage (Hipermago)** — Runes and Quadramental Breeze. **Result** · 3824 · With the fire rune, the arrow used 6 AP and 200 Brisa. MP stayed at 2 and Brisa went 500 → 300 → 500. Victory and walking worked.

  **A** · Choose multiple enemies and a straight shot two to five cells long. Without optional passives, use "Flujo de Energía" then "Flecha de Luz" with enough Breeze. Expect a fire rune, damage and one advertised Breeze payment. Check end-turn recovery against the cap and verify AP and MP separately.

- [x] **Sram** — Invisibility and enemy-triggered traps. **Result** · 3825–3826 and 3831 · The AI no longer sees hidden traps in its movement costs. Repulsión pushed once. After the Hemofilia fix, Estafa followed by Invisibilidad caused a single 309 HP tick without freezing the turn.

  **A** · Use "Invisibilidad", move two cells without attacking and end your turn. Enemies must not track the hidden location directly. Incidental area hits remain legal. While still invisible next turn, attack with "Estafa" and check the reveal, damage and continued control. Teammate translucency is expected.

  **B** · Use "Miedo" to open a lane. Place "Trampa de Repulsión" three cells away in the enemy path with knockback space. Let an enemy enter during its AI turn. Enemy moves, Sram stays put and the exhausted trap disappears. Watch the enemy cross the same cell again without obstruction or a second activation.

- [x] **Feca** — Glyph timing and expiration. **Result** · 3827 · The enemy kept 778 HP through placement, lost 187 at turn start and took no later glyph damage. Entry timing was also checked on the server.

  **A** · Without optional passives, cast "Fecalistófedes" on an empty cell beside an enemy for 5 AP and 2 WP. Expect a five-cell cross, no immediate creation/entry damage, one pulse at enemy turn start and removal at the next Feca turn start. No later ghost pulses.

- [x] **Pandawa** — Carry, movement and throw. **Result** · 3828 · Carry and throw each spent 1 AP. The empty throw was disabled at 4 AP and sent no request. The server also rejected a direct attempt.

  **A** · Use "Karcham" on an adjacent eligible, non-stabilized character, move a cell and "Chamrak" onto a free legal cell. Check the target follows, lands once and leaves the old cell free. A second throw without carrying rejects without payment and subsequent actions work.

- [x] **Ecaflip (Zurcarák)** — Card grants and recovery. **Result** · 3829–3830 · Los Dados Caprichosos (7943) returned once. Two empty attempts left 6 AP and 6 WP. The revised rejection message and isolation of another hand were checked on the server only.

  **A** · Inspect granted cards, play a legal card, then cast "Mala Suerte" on yourself. Targeting an enemy selects the damage effect. Recover a played card with no duplicate grants or changes to another player's hand. In a fresh fight, "Mala Suerte" before any card was played rejects without payment or a stalled turn.

- [x] **Enutrof (Anutrof)** — Transformation and companion lifecycle. **Result** · 3832–3834 · After leaving form at 3 AP and 0 MP the next turn began at 6 AP and 3 MP. The replacement used Excavación de Rubí for 3 AP.

  **A** · Fight one Tofu. Note AP/MP, enter "Perfórserker", move and exit when legal. At the following owner turn, temporary exit-related MP consumption expires. Walk and attack again. Forms/resources remain coherent in both directions.

  **B** · Equip Herencia (8280) for a new fight against one Tofu. Use Excavación de Rubí and end a companion turn beside the enemy to trigger death. Cast "Llamada del Compañero" on the vacated cell for 3 AP. Check the old portrait disappears and only one replacement gets a usable book and turn.

- [x] **Foggernaut (Steamer)** — Microbots, transfers and turret resources. **Result** · 3835 · Both transfers kept the owner still. Sobretensión took PS from 3 to 1 and WP from 0 to 2. The owner walked onto the turret cell for 1 MP.

  **A** · Bring a level 1 Ocra against one Tofu. Place a "Microbot" and use "Transición" on the ally. Only the ally transfers. Each action costs 1 AP and 1 WP. Place a turret, move the ally off the first Microbot and place a second Microbot beside the turret. Target the second Microbot with "Transición". Only the existing turret should move.

  **B** · With sufficient PS and WP below maximum, use "Sobretensión" on an owned turret (baseline 3 AP/2 PS). The turret disappears and restores up to 2 WP. Check the cell is free and no turret turn remains.

- [x] **Sadida** — Doll creation, targeting and owned resources. **Result** · 3836 · Two Glotonería hits cost the doll 3 AP each. Of a 297 hit on the owner, armor absorbed 103 and HP fell by 194. The initial doll damage remains open.

  **A** · Place "Semilla" and cast "Vaporizar" on it. On the doll's genuine turn, use its ranged attack against an aligned enemy two or three cells away. Expect damage and doll AP payment, unchanged owner/other-player bars, then another normal round.

  **B** · Summon "La Vudul" and create a tree with "Semilla" → "Semilla" on the same seed. Stand the owner next to the tree. On Vudul's turn use "Ritual Totémico" (8140) on the tree. Check only nearby allies receive armor and verify absorption with a real hit.

- [x] **Rogue (Tymador)** — Bomb improvement and final detonation. **Result** · 3837–3838 · One blast hit Cuerbok for 28 and a new bomb used the same cell. In the winning repeat, Sobrecarga spent 1 robot AP and raised bomb HP from 82 to 246.

  **A** · Against one Tofu, use "Dinamita" and summon "Tymobot" with a clear line to it. On the robot's turn use "Sobrecarga" (6520). Check that the same bomb improves, the robot pays its own AP and the owner receives a normal turn with the correct bar.

  **B** · Against Cuerbok use "Golpe Rápido" to place a bomb beside it and cast "Detonación". Expect one explosion/damage application and removal. Place another bomb on its old cell and check for a single live bomb without another explosion.

- [x] **Eliotrope (Selotrop)** — "Portal" routes and mutually exclusive modes. **Result** · 3839 · At six cells the route enabled one hit for 2 AP. Both out-of-range clicks sent no request. The server separately rejected direct attempts. Both mode changes and a later attack worked.

  **A** · Confirm "Pulsación" rejects an enemy outside direct range. Place one "Portal" near yourself and another near the target. Attack through them and check for one hit and payment. Remove one by recasting "Portal" on it. Retry beyond direct range and check that the attack is unavailable and costs nothing.

  **B** · Use "Exaltación", then again on the next permitted turn. Expect Sereno → Exaltado → Sereno. No simultaneous modes, missing model/bar or broken subsequent attack.

- [x] **Xelor** — AP-loss duration and dial lifecycle. **Result** · 3840 · Tofu began consecutive turns at 5 then 6 AP. One WP advanced the dial from 12 to 1. The server briefly sent 13 within that action. The old center accepted a normal step.

  **A** · Against one Tofu, without "Mago de Combate" or "Marchitación", use "Ralentización" and note actual AP loss. It survives the upcoming enemy turn start, then expires after that turn; maximum AP remains unchanged. A popup alone is insufficient.

  **B** · Combine with A by placing "Esfera" (5345) for 2 AP before "Ralentización" (1 AP and 1 WP). Expect one advance from 12 to 1. Replace the dial on round two. Check the old hours disappear, the new dial starts at 12 and the old center is walkable.

## What remains open

- **Yopuka** · Repeat B after A with 95 Concentration just before Jabs. Jabs used Preparation 20 and raised Concentration to 120. The local rules added a new 40 to the original 20, leaving 60 for the next attack. The fresh combo consumed 20 normally. Independent evidence is still needed to decide whether crossing the threshold should leave 40 or 60.
- **Zobal** · In 3821 the killing hit on the copy also cost the owner 297 HP. The description excludes that hit, while the local effect rules transfer it. Keep this separate from control and cleanup.
- **Sadida** · In 3836 Vaporizar also took 60 HP from the newly created doll. The local targeting rules explain the hit. Reference behavior for this and the Zobal discrepancy remains unconfirmed.
- **Passive effects** · Treta (5126), Asalto Letal (8511) and Celada (4687) changed only the recorded effect sequence. Marcaje Preciso (644), Estrella de Sur (7339), Protección Stasiada (6939) and Explobomba (7065) showed no measurable difference under the tested conditions. These seven need a more specific trigger or comparison.

## Spell coverage

The local register covers 853 distinct IDs. The client requested 156 different spell IDs, including rejected attempts. Counting four passive observations, 153 entries showed the recorded behavior, seven had partial evidence and 693 still lack a client observation. The seven partial entries are Corte, Súper Cunejo II, Espíritu Enmascarado, Engaño, Contacto Letal, Onda and All In.

Server simulations committed at least one legal cast for each of 383 class actives and 85 granted actions. Of 339 class passives, 332 produced a measurable difference. The remaining entries cover 35 summon actions and 11 shared spells. Focused server tests verified additional fixes. Tiro Divergente now keeps its target marker through the hit. Carnaval applies a shared four-turn delay to the masks. Magnetismo pushes around the shielded ally. Armor gains trigger the affected Feca and Zobal passives. Hueso con Tuétano now damages the bone and heals fighters beside it. One successful setup cannot establish every effect, level or client animation.

A separate Osamodas sample checked targeting for 181 actions across 33 capture profiles, including four Tofu IDs already counted above. Fifteen actions had no accepted target in either controlled or wild play. The local review notes in `agents_docs/reports/class-review/` include the nine paired guides, the per-ID register in `spells.md` and the server checks.
