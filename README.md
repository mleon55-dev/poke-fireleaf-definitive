# Pokémon FireLeaf Definitive

A personal, vanilla-based FireRed and LeafGreen project. The original Kanto and Sevii Islands adventures and version exclusives remain available in their respective builds.

## Changes

- Reviewed battle, AI, save, Mail, roamer, menu and overworld bug fixes, with mGBA regression tests in `tests/`.
- Aurora and Mystic Tickets are awarded after the League. Existing completed saves receive missing tickets on Continue. Set `FIRELEAF_DEFINITIVE_MYSTIC_TICKET` to `0` in `include/constants/fireleafdefinitive.h` to disable the MysticTicket award and outbound Navel Rock travel. Existing ticket data and return travel remain intact.
- The hidden Lava Cookie outside the S.S. Anne becomes one PP Max. Its collection flag stays the same.
- Town Map island names use the correct visit flags. Altering Cave retains its retail encounter behavior.
- The Nugget Bridge exploit remains available.

## Build

Use the existing pret build toolchain and setup instructions in `INSTALL.md`. Run `make fireleafdefinitive_firered` or `make fireleafdefinitive_leafgreen` for the English revision 1 builds. Outputs are `pokefireleafdefinitive_firered.gba` and `pokefireleafdefinitive_leafgreen.gba`.

Stock comparison targets remain available, including `make compare_firered_rev1` and `make compare_leafgreen_rev1`. Regression runners use mGBA 0.11 and accept ROM paths for the relevant build. Their defaults generally target the FireRed Definitive build. Build each ROM and its matching ELF before testing.

## Compatibility

The project targets the retail 128 KiB Flash save layout and existing Generation III link protocols and DS Pal Park migration. Keep each version's retail cartridge identity. Physical link and Pal Park validation remain pending. See [compatibility notes](docs/compatibility.md).

This project builds on the [pret FireRed decompilation](https://github.com/pret/pokefirered). Pokémon belongs to its respective rights holders. This is an unofficial personal project.
