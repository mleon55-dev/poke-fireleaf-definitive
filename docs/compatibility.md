# Compatibility

The FireRed and LeafGreen builds target their respective retail game codes and preserve the 128 KiB banked Flash save layout. Pokémon records, species IDs and move IDs retain Generation III encoding. Event tickets use existing items and flags. The PP Max pickup uses the existing hidden-item flag.

Battle fixes can change single-player outcomes. Review link-specific branches and RNG consumption when changing battle rules. Test supported cable and wireless activities with retail partners in both directions.

DS Pal Park requires a compatible cartridge board and retail DS game on a DS or DS Lite. Test migration of six eligible boxed Pokémon, then reload the GBA save and verify both save slots and remaining data. Physical cartridge, link and Pal Park tests remain pending.

In doubles, pressing B on the right Pokémon to redo the left one's choice now forgets the left one's cancelled move in the Definitive builds. Retail keeps it, so switching or using an item afterwards still charges a cancelled Focus Punch and keeps Rage active. The change is skipped when `BATTLE_TYPE_LINK` is set, so link battles behave as retail, glitch included. `tests/focuspunch` covers this in mGBA; its link case only sets the flag locally, and no two-console battle has been run.

Altering Cave in the Definitive builds yields all nine of its species with retail species IDs, levels from the retail tables and the Altering Cave met location. No save state is added. The Mystery Event script and `VAR_ALTERING_CAVE_WILD_SET` are unchanged: the builds keep the value but do not read it for encounters or the Pokédex area screen. On 2026-12-29 `tests/alteringcave` passed all 42 jobs in mGBA 0.11.0 against stock FireRed and LeafGreen 1.0 and 1.1. The alternate retail tables were never distributed, so legality checkers may flag these catches; this is untested, as are trading and Pal Park migration of them.

In retail, a Thief or Covet hit that knocks out a Sticky Hold holder skips the faint step: the holder stays drawn at 0 HP until the battle screen is rebuilt, and can overlap its replacement (in the wrong colours) and, after a win, the defeated trainer. The Definitive builds faint it in local battles only. It then counts as a normal knockout, so Destiny Bond, friendship loss and the battle's faint counters apply where retail skipped them; Grudge is on the same path but was not tested. Damage, items and the Sticky Hold message are unchanged, and the change consumes no RNG.

Link battles (`BATTLE_TYPE_LINK`: cable, wireless and Union Room) keep the retail path, including the graphics fault, whichever version runs the battle script. No trainer or wild Pokémon in these games brings Sticky Hold with a held item, so the local fix only matters in unusual cases, such as a holder that picks up the Ability mid-battle.

On 2026-12-29 both Definitive games were rebuilt with the link check and all four retail checksum comparisons passed. `tests/stickyhold/check_script.py` found the branch in both ROMs. In mGBA 0.11.0, the 20 local cases per game passed against stock 1.1, including the defeated trainer's screen after a win. Nine more cases per game set `BATTLE_TYPE_LINK` only while the link check ran; each went to move end and matched stock. That tests the branch, not link play. Still pending: link battles between retail and Definitive with each version as master. e-Reader battles, a mid-battle Ability change and hardware are untested.

Custom encounters and corrected roamer IVs can differ from assumptions in legality tools. Check the focused regression runners in `tests/` and the historical findings in `docs/bug-fix-checklist.md`.
