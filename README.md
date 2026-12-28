# Pokémon FireLeaf Definitive

A personal, vanilla-based FireRed and LeafGreen project. The original Kanto and Sevii Islands adventures and version exclusives remain available in their respective builds.

## Changes

- Reviewed battle, AI, save, Mail, roamer, menu and overworld bug fixes, with mGBA regression tests in `tests/`.
- Aurora and Mystic Tickets are awarded after the League. Existing completed saves receive missing tickets on Continue. Set `FIRELEAF_DEFINITIVE_MYSTIC_TICKET` to `0` in `include/constants/fireleafdefinitive.h` to disable the MysticTicket award and outbound Navel Rock travel. Existing ticket data and return travel remain intact.
- The hidden Lava Cookie outside the S.S. Anne becomes one PP Max. Its collection flag stays the same.
- Town Map island names use the correct visit flags. Altering Cave retains its retail encounter behavior.
- The Nugget Bridge exploit remains available.

## Bug fixes

The following fixes are inherited from the reviewed EarthBrown work and enabled in both Definitive builds. The [bug-fix checklist](docs/bug-fix-checklist.md) contains the reproduction steps and historical mGBA evidence.

### Battles and trainer AI

| Fix | Effect |
| --- | --- |
| Roaming Roar | Prevents a roamer from disappearing permanently when Roar ends the encounter. |
| Roaming IV truncation | Restores all six saved IVs when a roamer appears. |
| Roamer status width | Prevents adjacent contest data from leaking into the roamer's status. |
| Delayed Ability status cure | Applies status-curing Abilities when a Pokémon enters battle, including lead and faint replacements. |
| Multi-strike contact status | Prevents a contact Ability's status from leaking onto the defender after a multi-hit move. |
| Disobedience side effects and damage | Clears the abandoned move's effects, power, type and damage modifiers when a disobedient Pokémon uses a random move. |
| Vacant battler slots | Clears stale Abilities and held items after a faint, preventing Lightning Rod, Pressure, Plus, weather suppression and trapping effects from affecting the field. |
| Stale Special Defense in doubles | Refreshes the right-hand battler's Special Defense after leveling up. |
| Foresight AI | Scores Foresight using the target's typing and evasion. |
| Facade AI | Scores Facade using the attacker's status. |
| Weather AI | Clears stale weather results and respects weather suppression when scoring the affected moves. |
| Move-history AI | Tracks observed moves for the correct Pokémon, corrects weather and sleep-move scoring, and guards move effect, power and type lookups against unavailable moves. |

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

The Icefall Cave cracked-ice interruption was investigated and closed as not reproduced. No game-code fix was made for it. The Nugget Bridge exploit is intentionally preserved.

## Build

Use the existing pret build toolchain and setup instructions in `INSTALL.md`. Run `make fireleafdefinitive_firered` or `make fireleafdefinitive_leafgreen` for the English revision 1 builds. Outputs are `pokefireleafdefinitive_firered.gba` and `pokefireleafdefinitive_leafgreen.gba`.

Stock comparison targets remain available, including `make compare_firered_rev1` and `make compare_leafgreen_rev1`. Regression runners use mGBA 0.11 and accept ROM paths for the relevant build. Their defaults generally target the FireRed Definitive build. Build each ROM and its matching ELF before testing.

## Compatibility

The project targets the retail 128 KiB Flash save layout and existing Generation III link protocols and DS Pal Park migration. Keep each version's retail cartridge identity. Physical link and Pal Park validation remain pending. See [compatibility notes](docs/compatibility.md).

This project builds on the [pret FireRed decompilation](https://github.com/pret/pokefirered). Pokémon belongs to its respective rights holders. This is an unofficial personal project.
