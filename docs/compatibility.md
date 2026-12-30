# Compatibility

The FireRed and LeafGreen builds target their respective retail game codes and preserve the 128 KiB banked Flash save layout. Pokémon records, species IDs and move IDs retain Generation III encoding. Event tickets use existing items and flags. The PP Max pickup uses the existing hidden-item flag.

Battle fixes can change single-player outcomes. Review link-specific branches and RNG consumption when changing battle rules. Test supported cable and wireless activities with retail partners in both directions.

DS Pal Park requires a compatible cartridge board and retail DS game on a DS or DS Lite. Test migration of six eligible boxed Pokémon, then reload the GBA save and verify both save slots and remaining data. Physical cartridge, link and Pal Park tests remain pending.

In doubles, pressing B on the right Pokémon to redo the left one's choice now forgets the left one's cancelled move in the Definitive builds. Retail keeps it, so switching or using an item afterwards still charges a cancelled Focus Punch and keeps Rage active. The change is skipped when `BATTLE_TYPE_LINK` is set, so link battles behave as retail, glitch included. `tests/focuspunch` covers this in mGBA; its link case only sets the flag locally, and no two-console battle has been run.

Altering Cave in the Definitive builds yields all nine of its species with retail species IDs, levels from the retail tables and the Altering Cave met location. No save state is added. The Mystery Event script and `VAR_ALTERING_CAVE_WILD_SET` are unchanged: the builds keep the value but do not read it for encounters or the Pokédex area screen. On 2026-12-29 `tests/alteringcave` passed all 42 jobs in mGBA 0.11.0 against stock FireRed and LeafGreen 1.0 and 1.1. The alternate retail tables were never distributed, so legality checkers may flag these catches; this is untested, as are trading and Pal Park migration of them.

In retail, a Thief or Covet hit that knocks out a Sticky Hold holder skips the faint step: the holder stays drawn at 0 HP until the battle screen is rebuilt, and can overlap its replacement (in the wrong colours) and, after a win, the defeated trainer. The Definitive builds faint it in local battles only. It then counts as a normal knockout, so Destiny Bond, friendship loss, the battle's faint counters and Grudge apply where retail skipped them. With Grudge up, Definitive takes all the PP of the Thief or Covet that scored the knockout; retail takes only the one PP for using it. Damage, items and the Sticky Hold message are unchanged, and the change consumes no RNG.

Link battles (`BATTLE_TYPE_LINK`: cable, wireless and Union Room) keep the retail path, including the graphics fault, whichever version runs the battle script. No trainer or wild Pokémon in these games brings Sticky Hold with a held item, so the local fix only matters in unusual cases, such as a holder that picks up the Ability mid-battle.

On 2026-12-30 both Definitive games were built with the link check and all four retail checksum comparisons passed. `tests/stickyhold/check_script.py` found the branch in both ROMs. In mGBA 0.11.0, 44 local cases per game passed against stock 1.1, including the defeated trainer's screen after a win. Eight of them run Thief and Covet in two setups, each with a control: Grudge already up (control: no Grudge), and a holder that starts with Stench and gains Sticky Hold through Skill Swap (control: no Skill Swap). The controls without Skill Swap steal the item in every build. In the Skill Swap cases the fixture gives Meowth Sticky Hold to start with; the game carries out the swap and the knockout.

Eight more are double battles in which a foe steals from the player's holder, again with Thief and Covet in two setups with controls: the holder uses Grudge before it is hit (control: Splash), and a holder that starts with Stench gets Sticky Hold from its teammate's Skill Swap (control: no Skill Swap). FireRed and LeafGreen gave the same results:

| Setup | Retail 1.1 | Definitive |
|---|---|---|
| Sticky Hold blocks the theft | No faint message. The holder stays drawn at 0 HP at the next turn, through the rest of the battle and on the defeated trainer's screen. Holder keeps its item. | Faint message; the picture is gone by the next turn. Holder keeps its item. |
| Grudge up | The foe's Thief goes from 10 to 9 PP, Covet from 40 to 39. | Thief goes from 10 to 0, Covet from 40 to 0. |
| No Skill Swap (no Sticky Hold) | The foe takes the Nugget and the holder faints normally. | Same as retail. |

In these cases the holder starts with 1 HP and the player has no Pokémon in reserve, so choosing a replacement in doubles is not covered. Moves and Abilities are set directly, without regard to learnsets, and the random numbers behind the foe AI's target and move choice are fixed; the game's own code makes the choice, and each log records the attacker, target, move, move slot, PP, Abilities and items. The foe is flagged as a secret base opponent from the point the theft's effect is set until the move's script ends, which lets the game allow enemy theft. That is not a Battle Tower, e-Reader, secret base or link battle. Comparisons with retail here use the battle messages only, because which move-menu text a frame catches varies between builds.

Eight more are ordinary single trainer battles in which the foe's holder gains Sticky Hold through Role Play or Trace and the player's Meowth then knocks it out, again with Thief and Covet, each with a control. The holder is a level 10 Pokémon with a Nugget, and Meowth is both the Ability's source and the attacker. For Role Play, Grimer starts with Stench and the trainer AI uses Role Play on the first turn. For Trace, a Porygon leads the foe's party and Trace runs in the normal switch-in handling at the start of the battle. In the controls Meowth keeps Pickup, so the holder gains Pickup instead. FireRed and LeafGreen gave the same results:

| Setup | Retail 1.1 | Definitive |
|---|---|---|
| Role Play or Trace copies Sticky Hold | No faint message. The holder stays drawn at 0 HP at the next turn and on the defeated trainer's screen, keeps its item, and the knockout is not counted. | Faint message; the picture is gone by the next turn. The holder keeps its item and the knockout is counted. |
| Role Play or Trace copies Pickup | Meowth takes the Nugget and the holder faints normally. | Same as retail. |

The fixture sets moves, Abilities and items without regard to learnsets. Meowth gets Sticky Hold from its species entry, Grimer is limited to Stench the same way, and the game's own code runs Role Play, Trace, the theft and the faint. Random numbers are fixed so that moves hit, do full damage and never land a critical hit. Those cases cover a foe holder; the player's side is below. Role Play comes from a trainer whose Grimer has it in all four slots. Trace is covered for the foe's lead and, in the cases below, for a voluntary switch and a faint replacement.

On the player's side, both Definitive builds correctly faint the holder after it copies Sticky Hold through Role Play or a lead's Trace and the foe's Meowth knocks it out with Thief or Covet. These are single trainer battles in which the holder carries a Nugget and Meowth is both the Ability's source and the thief, with a control for each in which Meowth keeps Pickup. FireRed and LeafGreen gave the same results:

| Setup | Retail 1.1 | Definitive |
|---|---|---|
| Role Play or Trace copies Sticky Hold | No faint message. The holder stays drawn at 0 HP until the party screen for its replacement and keeps its Nugget; neither the faint nor the friendship loss is counted. | Faint message; the picture is gone before the party screen. The holder keeps its Nugget, the faint is counted and friendship drops (by 1 in the Role Play setup, 5 in the Trace setup). |
| Role Play or Trace copies Pickup | The foe takes the Nugget and the holder faints normally. | Same as retail. |

On 2026-12-30, eight more cases per game had the foe's Trace holder come in after play had started, in mGBA 0.11.0 against stock 1.1. A level 10 Porygon with a Nugget is not the foe's lead. It arrives either through the trainer AI's own switch or as the replacement for a fainted lead, and Meowth is again both the Ability's source and the attacker, with Thief and Covet and a Pickup control for each. In the switch cases Meowth hits an Electrode with Shadow Punch, so on the next turn the AI switches to Porygon and the theft lands in that same turn. In the replacement cases Meowth knocks out a Rattata, the trainer sends Porygon out, and the theft comes on the following turn. The game runs the switch or replacement and Trace itself. FireRed and LeafGreen gave the same results:

| Case | Retail 1.1 | Definitive |
|---|---|---|
| Trace copies Sticky Hold | No faint message. The holder stays drawn at 0 HP at the next turn and on the defeated trainer's screen, keeps its item, and the knockout is not counted. | Faint message; the picture is gone by the next turn. The holder keeps its item and the knockout is counted. |
| Trace copies Pickup | Meowth takes the Nugget and the holder faints normally. | Same as retail. |

The switch cases fix the AI's one-in-two roll to switch. Moves, Abilities and items are set without regard to learnsets. The 32 archived verdicts (8 retail 1.1 and 8 Definitive per game, on ROMs built at 684809af4) are judged again by `tests/stickyhold/run.py --replay --switchin-only`. The link-check forms of these cases, retail 1.0 and a pre-fix build were not run.

On the player's side, both Definitive builds correctly faint the holder after it copies Sticky Hold through Role Play or a lead's Trace and the foe's Meowth knocks it out with Thief or Covet. These are single trainer battles in which the holder carries a Nugget and Meowth is both the Ability's source and the thief, with a control for each in which Meowth keeps Pickup. FireRed and LeafGreen gave the same results:

| Setup | Retail 1.1 | Definitive |
|---|---|---|
| Role Play or Trace copies Sticky Hold | No faint message. The holder stays drawn at 0 HP until the party screen for its replacement and keeps its Nugget; neither the faint nor the friendship loss is counted. | Faint message; the picture is gone before the party screen. The holder keeps its Nugget, the faint is counted and friendship drops (by 1 in the Role Play setup, 5 in the Trace setup). |
| Role Play or Trace copies Pickup | The foe takes the Nugget and the holder faints normally. | Same as retail. |

Fixture limits: for Role Play, a level 50 Grimer on Stench with 1 HP uses the move from the menu against a level 5 Meowth, so that it moves before the theft. For Trace, a level 10 Porygon leads against a level 50 Meowth. Moves and Abilities are set without regard to learnsets, Meowth knows only the theft move, and the random numbers are fixed so that moves hit, do full damage and never land a critical hit. The fixture sets the "has a Pokémon" game flag and flags the foe as a secret base opponent from the point the theft's effect is set until the move's script ends, which includes the faint step. These are not Battle Tower, e-Reader, secret base or link battles. Comparisons with retail use the battle messages only.

These cases ran in mGBA 0.11.0 on 2026-12-30 against Definitive ROMs built at 684809af4. The archive holds 32 local verdicts (8 retail 1.1 and 8 Definitive per game), which `tests/stickyhold/run.py --replay --player-gain` judges again from the logs. Retail 1.0 and a pre-fix build were not run. Separate from those 32, the same day's mGBA run included 16 link-flag runs (4 retail controls and 4 Definitive runs per game, for the Sticky Hold cases). The eight Definitive runs set `BATTLE_TYPE_LINK` only while the link check ran; each Definitive one went to move end and matched stock. The replay does not judge them. They verify only the guard branch, so the pending link tests below apply to these cases too.

Sixteen more cases per game repeat the Role Play and Trace theft in double battles, with the holder on either side, again with Thief and Covet and a Pickup control for each. The Ability donor is a Meowth, the attacker a Pidgey (Keen Eye) and the holder's partner a Rattata. Thief and Covet use mirrored positions, so all four battler positions act as holder, donor and attacker somewhere. FireRed and LeafGreen gave the same results:

| Setup | Retail 1.1 | Definitive |
|---|---|---|
| The player's holder copies Sticky Hold and a foe attempts to steal from it | No faint message. The holder stays drawn at 0 HP at the next turn and on the defeated trainer's screen, keeps its item, and the knockout is not counted. | Faint message; the picture is gone by the next turn. The holder keeps its item, the knockout is counted on the player's side and the holder loses the usual point of friendship. |
| The foe's holder copies Sticky Hold and the player attempts to steal from it | No faint message. The holder stays drawn at 0 HP at the next turn and on the defeated trainer's screen, keeps its item, and the knockout is not counted. | Faint message; the picture is gone by the next turn. The holder keeps its item and the knockout is counted on the foe's side. |
| The holder copies Pickup instead, either side | The item is stolen and the holder faints normally. | Same as retail. |

The donor and the holder's partner keep their items. The attacker gains the Nugget in the Pickup controls. The replay checks the battlers' sprites against their HP. Moves, items and Abilities are set directly, without regard to learnsets. Random numbers fix accuracy, damage, critical hits, the foe AI's target and move, and which of its two opponents Trace picks; the game's own code performs the copy, the theft and the faint. A player's holder starts with 1 HP and there is nothing in reserve, so replacements are not covered. As in the earlier foe cases, a foe's theft needs the foe flagged as a secret base opponent. On 2026-12-30 retail 1.1, a pre-fix build and Definitive ran all 16 cases in each game in mGBA 0.11.0 (96 archived verdicts, Definitive ROMs built at 684809af4); the pre-fix build failed the Definitive expectations in the Sticky Hold cases. These cases have no `BATTLE_TYPE_LINK` variant.

The earlier suite included nineteen cases per game that set `BATTLE_TYPE_LINK` only while the link check ran; each went to move end and matched stock. They include the four Role Play and Trace cases in which the holder gains Sticky Hold. Neither the earlier foe doubles cases nor the sixteen Role Play and Trace doubles cases have such a variant; `BATTLE_TYPE_LINK` was clear in those cases. That verifies the guard branch, not link play. **Mixed retail and Definitive cable and wireless battles are pending**, with each version acting as master. Physical cable and wireless validation remains pending. Replacement after a faint in doubles and further ability-copy routes remain untested. Physical hardware testing remains pending.

Custom encounters and corrected roamer IVs can differ from assumptions in legality tools. Check the focused regression runners in `tests/` and the historical findings in `docs/bug-fix-checklist.md`.
