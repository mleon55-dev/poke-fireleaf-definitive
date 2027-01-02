# Pokémon FireLeaf Definitive

A personal, vanilla-based FireRed and LeafGreen project. The original Kanto and Sevii Islands adventures and version exclusives remain available in their respective builds.

## Changes

- Reviewed battle, AI, save, Mail, roamer, menu and overworld bug fixes, with mGBA regression tests in `tests/`.
- Aurora and Mystic Tickets are awarded after the League. Existing completed saves receive missing tickets on Continue. Set `FIRELEAF_DEFINITIVE_MYSTIC_TICKET` to `0` in `include/constants/fireleafdefinitive.h` to disable the MysticTicket award and outbound Navel Rock travel. Existing ticket data and return travel remain intact.
- The hidden Lava Cookie outside the S.S. Anne becomes one PP Max. Its collection flag stays the same.
- Town Map island names use the correct visit flags.
- Altering Cave offers all nine of its species offline in one pool. See [Altering Cave](#altering-cave).
- The Nugget Bridge exploit remains available.

## Altering Cave

In both Definitive builds, the cave at Six Island has one always-available pool in its usual location, behind the usual Surf requirement. No event, clock or new save data is needed. Every slot is copied from the same slot of that species' original table, so each species and level combination exists in retail.

| Species | Levels | Chance |
| --- | --- | --- |
| Stantler | 22 | 20% |
| Pineco | 25 | 20% |
| Houndour | 14 | 10% |
| Teddiursa | 26 | 10% |
| Aipom | 22 | 10% |
| Shuckle (holds Berry Juice) | 24 | 10% |
| Smeargle | 20 (4%), 26 (4%) | 8% |
| Zubat | 16 (5%), 8 (1%) | 6% |
| Mareep | 3 (5%), 11 (1%) | 6% |

The original tables offer six levels per species. One table has only 12 slots, so this pool keeps a selection of them. The walking encounter rate is unchanged: 5 in FireRed and 7 in LeafGreen. The saved Mystery Event table choice is preserved but does not change these encounters; a save taken back to stock FireRed or LeafGreen uses it again. Stock builds keep the original behavior.

## Bug fixes

The following fixes are inherited from the reviewed EarthBrown work and enabled in both Definitive builds. The [bug-fix checklist](docs/bug-fix-checklist.md) contains the reproduction steps and historical mGBA evidence.

### Battles and trainer AI

| Fix | Effect |
| --- | --- |
| Roaming Roar | Prevents a roamer from disappearing permanently when Roar ends the encounter. |
| Roaming IV truncation | Restores all six saved IVs when a roamer appears. |
| Roamer status width | Prevents adjacent contest data from leaking into the roamer's status. |
| Delayed Ability status cure | Applies status-curing Abilities when a Pokémon enters battle, including lead and faint replacements. Skips unnecessary cure checks to preserve retail first-menu timing and RNG when no cure is needed. |
| Multi-strike contact status | Prevents a contact Ability's status from leaking onto the defender after a multi-hit move. |
| Disobedience side effects and damage | Clears the abandoned move's effects, power, type and damage modifiers when a disobedient Pokémon uses a random move. |
| Lingering Lightning Rod and vacant battler slots | Clears stale Abilities and held items after a faint, preventing Lightning Rod, Pressure, Plus, weather suppression and trapping effects from affecting the field. |
| Stale Special Defense in doubles | Refreshes the right-hand battler's Special Defense after leveling up. |
| Foresight AI | Scores Foresight using the target's typing and evasion. |
| Intimidate AI | Records Intimidate for its actual holder so the AI can still account for the player's Ability after a foe switches in. |
| Facade AI | Scores Facade using the attacker's status. |
| Weather AI | Clears stale weather results and respects weather suppression when scoring the affected moves. |
| Move-history AI | Tracks observed moves for the correct Pokémon, corrects weather and sleep-move scoring, and guards move effect, power and type lookups against unavailable moves. |
| Sticky Hold knockout | Faints the holder after a blocked Thief or Covet knockout in local battles, including Grudge PP depletion. Tests cover Skill Swap, Role Play and Trace, including doubles faint replacements and Trace activating on a replacement. Link battles retain retail behavior. |
| Focus Punch and Rage | Clears cancelled move selections when revisiting the other battler's choice in doubles, preserving the retail link path. |
| Soft-Boiled | Fixes the egg-shell transparency during the field animation. |

### Saves, menus and the overworld

| Fix | Effect |
| --- | --- |
| Mail corruption | Keeps held Mail and its records consistent through battle, storage, save recovery and incoming trades. |
| PC window leak | Releases the Pokémon Storage menu window when it closes. |
| PC window DMA | Avoids queuing a graphics copy from a window buffer that has been freed. |
| Party reorder buffer leak | Frees the two slide-animation buffers after a party swap. |
| Evolution move-learning blackout | Keeps the prompt visible when A and B are newly pressed together during move learning. |
| Four Island Day Care fence | Frees a player stranded behind the Day Care Man when he moves to the gate. This is a defensive fix. |
| Fishing-area lookup bounds | Limits the Pokédex fishing-area search to the ten valid fishing slots. |
| Town Map island names | Uses each island's own visit flag for Birth Island and Navel Rock. |
| Thunder and Thunderbolt stuck audio | Prevents track initialization from leaving sound stuck, including during background-music fade-in. |
| Help System melody | Handles melody playback and timing when opening and closing Help, including menu sounds and item fanfares. |
| Opening and Pokédex text | Adds regression checks for the reviewed opening and Pokédex text. |
| Celadon meeting location | Corrects the location displayed for Pokémon met at the department store. |
| Move details | Corrects Vital Throw accuracy, Spit Up power and the accuracy display for 29 additional moves across the Summary, Move Relearner and TM Case where applicable. |

The Icefall Cave cracked-ice interruption was investigated and closed as not reproduced. No game-code fix was made for it. The Nugget Bridge exploit is intentionally preserved.

The Safari Zone bait and rock investigation and regression checks are documented in [the Safari behavior notes](docs/safari-bait-rock.md).

## Build

Follow the [installation and compilation instructions](INSTALL.md) to set up the pret build toolchain. Run `make fireleafdefinitive_firered` or `make fireleafdefinitive_leafgreen` for the English revision 1 builds. Outputs are `pokefireleafdefinitive_firered.gba` and `pokefireleafdefinitive_leafgreen.gba`.

Stock comparison targets remain available, including `make compare_firered_rev1` and `make compare_leafgreen_rev1`. Regression runners use mGBA 0.11 and accept ROM paths for the relevant build. Their defaults generally target the FireRed Definitive build. Build each ROM and its matching ELF before testing.

## Compatibility

The project targets the retail 128 KiB Flash save layout and existing Generation III link protocols and DS Pal Park migration. Keep each version's retail cartridge identity. Physical hardware, mixed retail/Definitive cable and wireless battles, and Pal Park testing remain pending. See [compatibility notes](docs/compatibility.md).

This project builds on the [pret FireRed decompilation](https://github.com/pret/pokefirered). Pokémon belongs to its respective rights holders. This is an unofficial personal project.
