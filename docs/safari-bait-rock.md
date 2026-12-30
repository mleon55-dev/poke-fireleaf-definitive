# Kanto Safari Zone bait and rocks

Investigated 2026-12-29 on `main` at `d7d3d5000`.

## Result

No defect was confirmed in a supported FireLeaf Definitive build. Bait and rocks behave as in retail English FireRed and LeafGreen, so no game code changed.

The open checklist line ("verify language and revision applicability") names no symptom. The one release-dependent bait or rock behavior found is in the **Japanese** releases, where bait and rocks change the catch factor but leave the flee rate alone. FireLeaf Definitive is built from English 1.1 and does change the flee rate.

## Rules

Code: `HandleAction_ThrowBait`, `HandleAction_ThrowRock`, `HandleAction_WatchesCarefully` (`src/battle_main.c`), `Cmd_if_random_safari_flee` (`src/battle_ai_script_commands.c`), `Cmd_handleballthrow` (`src/battle_script_commands.c`).

State, set at battle start:

- catch factor = `catchRate * 100 / 1275`
- escape factor = `safariZoneFleeRate * 100 / 1275`, raised to 2 if 1 or less
- rock counter and bait counter = 0

| Action | Counters | Catch factor | `Random()` calls |
| --- | --- | --- | --- |
| Bait | bait += 2 to 6, at most 6; rock = 0 | halved; 3 if the result is 2 or less | 1 |
| Rock | rock += 2 to 6, at most 6; bait = 0 | doubled, at most 20 | 1 |
| Safari Ball | none | read as `factor * 1275 / 100`, Safari Ball ×1.5 | 1 to 4 (stops at the first failed shake) |

After the player's action the wild Pokémon "watches" (no `Random()` call). If the rock counter is above 0 it drops by 1, and on reaching 0 the catch factor returns to the species value. Otherwise, if the bait counter is above 0 it drops by 1, and **the catch factor is not restored**.

The flee check is made while the turn's action is being selected, so it uses the state from before that action:

| State | Flee chance |
| --- | --- |
| Rock counter above 0 | `min(escape * 2, 20) * 5` % |
| Bait counter above 0 | `max(escape / 4, 1) * 5` % |
| Neither | `escape * 5` % |

The check is `Random() % 100 < chance`. From source, opponent selection also makes 4 `Random()` calls in `BattleAI_SetupAIData` before the flee roll, each turn draws one for `gRandomTurnNumber`, and VBlank draws one per frame.

Consequences shared by all four English retail builds:

- The bait penalty outlasts the eating. Only a rock that later wears off restores the species value.
- The floor of 3 makes bait **raise** Chansey's catch factor (2 to 3), and costs nothing at factor 3 (Tauros, Kangaskhan, Scyther, Pinsir, Dratini, Dragonair).
- A throw affects the flee chance from the next turn. A counter of N covers N - 1 further turns.

These are how the English games work, not a fault introduced by Definitive. They are left alone to keep retail rates.

## Applicability

| Release | Bait/rock change flee chance | Evidence |
| --- | --- | --- |
| English FireRed 1.0, 1.1 | Yes | checksum-matching builds, mGBA |
| English LeafGreen 1.0, 1.1 | Yes | checksum-matching builds, mGBA |
| Definitive FireRed, LeafGreen (1.1 base) | Yes | mGBA |
| English Switch revision | Yes | source only: no revision condition on these paths; not built or run |
| German, French, Italian, Spanish | Yes | third-party report only |
| Japanese | **No** | third-party reports only |

Third-party sources, neither checked against a Japanese ROM here:

- [Exeggscape research notes](https://github.com/PretendPassing/Exeggscape/blob/HEAD/docs/RESEARCH.md): Japanese bait and rock keep the base escape factor. Its Chansey catch thresholds (30840, 34952) match the ones computed here.
- [Bulbapedia, Kanto Safari Zone](https://bulbapedia.bulbagarden.net/wiki/Kanto_Safari_Zone): read only as a search-result summary, because the site refused the fetch.

## Verification

```powershell
# in an MSYS2 UCRT64 shell, with tools/agbcc installed
make compare_firered compare_leafgreen compare_firered_rev1 compare_leafgreen_rev1
make fireleafdefinitive_firered
make fireleafdefinitive_leafgreen
# build/mgba: a copy of mGBA 0.11.0 with an empty portable.ini
python -B tests/safari/run.py --timeout 900
```

All four retail builds reported `OK`. Compiled `HandleAction_WatchesCarefully`, `HandleAction_SafariZoneBallThrow`, `HandleAction_ThrowBait`, `HandleAction_ThrowRock`, `Cmd_if_random_safari_flee` and `Cmd_handleballthrow` have the same instructions in all six ROMs once addresses are masked.

mGBA: 17 cases on each of the 6 ROMs (102 results) passed, with identical traces across ROMs. There is no pre-fix and fixed pair because there is no fix.

| Case | Species | Checked |
| --- | --- | --- |
| `control_catch_edge` | Venonat | no bait or rock: first roll 52428 fails, 52427 catches |
| `control_flee_edge` | Venonat | base 15%: roll 15 stays, 14 flees |
| `control_run` | Venonat | Run ends the battle |
| `bait_expiry_keeps_catch_penalty` | Venonat | factor 14 to 7, still 7 after eating ends; roll 43690 fails |
| `bait_flee_edge` | Venonat | eating 5%: roll 4 flees |
| `bait_expired_flee_back_to_base` | Venonat | roll 14 flees once eating ends |
| `rock_expiry_restores_catch` | Venonat | 20 back to 14; angry 30%: roll 30 stays; roll 15 stays afterwards |
| `rock_raises_catch` | Venonat | roll 52428 catches at factor 20 |
| `rock_flee_starts_next_turn` | Venonat | roll 29 stays on the throw's turn, flees the next |
| `caps_and_switching` | Venonat | counter cap 6, factor cap 20, rock/bait switching |
| `bait_then_rock` | Venonat | 14, 7, 14; restored when the rock wears off |
| `rock_then_bait` | Venonat | 14, 20, 10; stays 10 |
| `two_baits_then_rock_expiry` | Venonat | stacked bait 14, 7, 3; rock to 6, then back to 14 |
| `chansey_bait_raises_catch` | Chansey | roll 30840 fails at factor 2, catches after bait |
| `chansey_base_and_rock_flee_edges` | Chansey | base 45%: roll 45 stays; angry 90%: 90 stays, 89 flees |
| `chansey_bait_flee_edges` | Chansey | eating 10%: roll 10 stays, 9 flees |
| `tauros_bait_costs_nothing` | Tauros | roll 34952 fails before bait, roll 34951 catches after bait; catch factor 3 throughout |

How the test controls the game: it starts each battle by calling `StartWildBattle` with Safari mode on, then drives every turn through the menu. Breakpoints set `gRngValue` on entry to each flee, bait, rock and ball calculation. Saved state is not involved: every run starts with no save file.

## Not covered

- Japanese, European and Switch builds were not run.
- Walking into a Safari encounter, running out of balls or steps, and a full party and PC.
- Species other than Venonat, Chansey and Tauros.
- Physical hardware. Save, link and Pal Park behavior is unaffected because no game code changed.
