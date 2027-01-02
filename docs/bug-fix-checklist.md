# Bug-fix checklist

The historical evidence below comes from EarthBrown's English FireRed 1.1 builds. FireLeaf Definitive uses `FIRELEAF_DEFINITIVE` for the inherited fixes and also provides a LeafGreen build. Consult the [compatibility guide](compatibility.md) before changing save data or battle behavior. The original test results describe the historical builds.

## Reviewed fixes

- [x] **Roaming Roar** — Prevent Roar from deactivating a fleeing roamer. The mGBA harness covers Roar, player escape, roamer escape, capture and defeat across save and reload.
- [x] **Roaming IV truncation** — Restore all six saved IVs when constructing the encounter. The mGBA harness checks the encounter, re-encounter and caught Pokémon against a known spread and stock FireRed.

- [x] **Roamer status width** — `CreateRoamerMonInstance` now widens the saved `u8` status to `u32` under `EARTHBROWN`, so Cool, Beauty and Cute no longer leak into the encounter's status. Review confirmed all 12 saved mGBA results against the current ROM images.

  Evidence (2026-12-26, mGBA 0.11.0, `tests/roamer/run.py`): `make earthbrown` and `make compare_firered_rev1` (`OK`) both passed, and all 12 cases passed (the ten Roar/IV cases plus `status` on each build). The `status` case seeds status `0x40` and Cool/Beauty/Cute 17/34/51, reads the new encounter before battle, escapes, saves, then repeats in a new mGBA process.

  | Build | Status word before battle | After reload | Cool/Beauty/Cute, both times |
  | --- | --- | --- | --- |
  | FireRed 1.1 (control) | `0x33221140` | `0x33221140` | 17/34/51 |
  | EarthBrown | `0x00000040` | `0x00000040` | 17/34/51 |

  The saved record keeps only the low status byte, so a badly poisoned roamer's toxic counter is not carried between encounters. Hardware, link and Pal Park tests have not been run.

- [x] **Mail corruption** — Keep held Mail and its records consistent during battle, storage, and trades. Codex reviewed the receive validation and reran the mGBA trade regression. Hardware verification is tracked below.

  Cause: Knock Off empties a battler's item only for the battle, so the party Pokémon still holds its Mail. Recycle then writes the item last used up in that battle position over the Mail in the party. The Mail record stays occupied with no owner. Retail blocks Thief and Trick after Knock Off but not Recycle. Enough stranded records leave no free party record, and stock then writes new Mail to record 255, past the end of `SaveBlock1`.

  Change (`EARTHBROWN` only):

  - `Cmd_tryrecycleitem` (`src/battle_script_commands.c`): outside link battles, Recycle fails for a player Pokémon whose party data holds Mail.
  - `src/mail_data.c`: Mail counts as owned only if its index is 0–5 and that record names the held Mail item. Send to PC refuses anything else.
  - `src/party_menu.c`: an unowned Mail item gets the plain Give/Take menu. Giving Mail with no free party record is refused (party, Bag and Mailbox), and the Mailbox entry is kept.
  - `src/trade_scene.c`: the sent and received Mail indices are range checked, and another party Pokémon's record is never freed. Incoming Mail is attached only if its record names the item the received Pokémon holds; otherwise, or with no free party record, the Pokémon keeps its item and claims no record. Packet contents are unchanged.
  - Repair on load (`RepairStrandedPartyMail`, called from `LoadGameSave` in `src/save.c`): after a good save slot is read, party records 0–5 that no saved party Pokémon owns are erased, and an index that names no record of its own is reset. PC Mail is not touched. It checks the saved party, so the temporary parties used by special battles and the Quest Log recap cannot make real Mail look stranded. The erased messages are not moved to the PC Mailbox. The repair reaches Flash at the next save.

  Evidence (2026-12-26, mGBA 0.11.0): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. `python tests/mail/run.py` passed all 15 cases and `python tests/roamer/run.py` passed all 12. EarthBrown SHA-1 `1655e4f343e3be47d5470352aa7ce5b3fdbb5d71`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`. Saves were disposable.

  | Case | FireRed 1.1 (control) | EarthBrown |
  | --- | --- | --- |
  | Knock Off, then Recycle, on a Mail holder (real battle menus, save, reload) | Holds Cheri Berry, Mail record stranded | "But it failed!", Mail and record unchanged |
  | Same turns, Nugget instead of Mail | Recycles the berry | Same |
  | Give, write, read, send to PC, Mailbox give, lose message, cancel, give/take Nugget, save, reload | Expected state at each step | Same |
  | Held Mail with index 40 | Offers Read/Take Mail (not run further) | Give/Take menu; Take returns the item, records unchanged |
  | Six stranded party records, give Mail from party | Opens the writing screen with index 255 | Refused; records, Bag and Pokémon unchanged (also from the Bag) |
  | Six stranded party records, give from Mailbox | PC Mail erased | PC Mail kept |
  | Save with stranded, unrelated, valid and PC records, loaded through the title screen | Unchanged | Stranded records erased and bad indices reset; valid Mail, PC Mail, held items and PC storage kept; same after a second save and load |
  | Save that stock stranded by battle, loaded in EarthBrown, saved, loaded in stock again | Record stranded before the repair | Record freed; Cheri Berry and other Pokémon kept; stock reads the repaired save |

  The menu cases also check that the other party Pokémon and PC storage are unchanged. Direct calls to the game's functions cover indices 0, 5, 6, 15, 16, 254 and 255, a mismatched record, the repair with the party in RAM emptied, Recycle in wild, Trainer Tower and link-flagged states, Daycare deposit, and the trade swap with good and bad indices. The trade calls also check that matching Mail is copied whole to its party record, and that a mismatched record (berry or other Mail held) or a full party Mail list leaves the held item and all party and PC records unchanged. The mismatch cases failed before the item check was added.

  Codex reviewed the build with SHA-1 `1cb60f6a05b36d4ce190b125655cb16170c7878f`: it reran all eight EarthBrown cases and two healthy FireRed controls from the harness. A separate mGBA check verified that the game fell back to the older save slot and repaired its Mail while preserving PC storage. The compiled save sector layout matches stock FireRed 1.1.

  Review follow-up. In a local trade test, a mismatched incoming Mail record replaced the Pokémon's held item. Require the record's item ID to match the Pokémon's held item before attaching it. Add a regression that verifies the held item survives and the invalid Mail reference is cleared. Done on 2026-12-26: the item check is in `ReceivePartnerMail`, the regression is in the `logic` scenario, and the results above are from the new build.

  Codex verified the current build with SHA-1 `1655e4f343e3be47d5470352aa7ce5b3fdbb5d71`. All 15 recorded Mail cases passed log checks. Fresh mGBA runs of `logic` and `repair` passed. Valid Mail copied in full. Mismatched Mail and full party Mail storage preserved the held item and all existing Mail records, and cleared the incoming Mail reference. The compiled save sector layout matched FireRed 1.1.

- [x] **PC window leak** — Release the storage menu window on dismissal after clearing its tilemap, without queuing DMA from the freed window buffer. Codex reviewed the follow-up and reran the full mGBA suite.

  Cause: the Pokémon Storage menu (Withdraw, Deposit, Move, Move Items, See Ya!) adds its window in `CreatePCMainMenu`. The B / See Ya! branch of `Task_PCMainMenu` (`src/pokemon_storage_system_menu.c`) clears the window but never removes it, so each visit keeps one window slot and a 5,440-byte tile buffer. Entering a storage screen frees every overworld window, which releases them. The top PC menu and the player's PC already remove their windows.

  First change (`EARTHBROWN` only): that branch called `RemoveWindow` after clearing the window; the review follow-up below revises it. No save, link or Pokémon data is touched.

  Evidence (2026-12-26, mGBA 0.11.0): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. `python tests/pcwindow/run.py` passed. EarthBrown SHA-1 `f92b3e65424f751dd0f7299a119fc25e6eb38501`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`. Each ROM started a new game with no save file. Every menu was driven by button presses from the PC in Viridian's Pokémon Center; setup (party, warp) called game functions.

  | Check | FireRed 1.1 (control) | EarthBrown |
  | --- | --- | --- |
  | Open, dismiss storage menu with B, log off | 5 cycles, one more window each | 40 cycles |
  | Same with See Ya!, then Log Off | 5 cycles, one more window each | 40 cycles |
  | `RemoveWindow` calls on the menu's slot per dismissal (breakpoint) | 0 | 1 |
  | Extra overworld windows / heap bytes after the cycles | 10 / 54,400 | 0 / 0 |
  | Withdraw, Deposit, Move and Move Items screens, back, then dismiss | not run | menu window restored, released once |
  | Player's PC and back (then B, then Log Off) | not run | windows unchanged |
  | PC reopens and takes input afterwards | not run | B and See Ya! both work |

  Independent rerun on the same ROM hashes confirmed the stock leak and all 80 EarthBrown dismissal cycles. The 300-second limit ended that run during the final Player's PC checks. A shorter instrumented run completed all submenu and reopen checks.

  Review follow-up. `ClearStdWindowAndFrame(windowId, TRUE)` queues a copy from the window's tile buffer, which `RemoveWindow` frees. A separate mGBA probe confirmed a pending 5,440-byte transfer from that buffer on both B and See Ya! exits. Clear the tilemap and transfer only the tilemap before freeing the window, following the Player's PC cleanup pattern. Verify the graphics transfer no longer references the dismissed window buffer and rerun the window and heap checks.

  Follow-up change (2026-12-26, `EARTHBROWN` only): the branch now calls `ClearStdWindowAndFrame(tWindowId, FALSE)`, `RemoveWindow`, then `ScheduleBgCopyTilemapToVram(0)`, so no graphics copy is queued from the storage window. The window is still removed once, and stock code is unchanged.

  Test addition: at the `RemoveWindow` breakpoint for the window ID held by the menu task, `tests/pcwindow` reads all 128 DMA3 requests and fails if a pending one reads from the 5,440-byte tile buffer. It also requires at least one pending request, to show the queue is being read.

  Evidence (mGBA 0.11.0): `rtk make earthbrown` passed, `rtk make compare_firered_rev1` reported `OK`, and `rtk python tests/pcwindow/run.py` passed with the default 600-second limit per ROM, final submenu and reopen checks included. EarthBrown SHA-1 `ff657371019fbb6290ac36a15408a427f951546d`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`. Run against the previous EarthBrown build (`f92b3e65…`), the new check failed on the first B dismissal with 5,440 bytes still to be read from the buffer.

  | EarthBrown dismissals inspected | B | See Ya! | DMA bytes reading the buffer |
  | --- | --- | --- | --- |
  | Open and dismiss cycles | 40 | 40 | 0 |
  | After Withdraw and Move (B), Deposit and Move Items (See Ya!) | 2 | 2 | 0 |
  | Reopen after all checks | 1 | 1 | 0 |

  All 86 dismissals released the window exactly once, with overworld windows and heap back at their starting values. Player's PC round trips (B, then Log Off) left windows and heap unchanged. The FireRed control still kept one more window per visit over 5 B and 5 See Ya! cycles.

  Independent review confirmed both recorded ROM hashes and the previous build's expected regression failure. A fresh full run passed on EarthBrown and the FireRed control. All 86 EarthBrown releases had zero pending DMA bytes from the dismissed window buffer. The stock control retained 10 windows and 54,400 heap bytes after its 10 dismissals.

  Remaining verification

  - [x] Dismiss after the "party full" and "only one Pokémon" messages. A separate mGBA run verified both B and See Ya! after each message, with no pending DMA reads from the window buffer and no change in window or heap usage.
  - [x] Check the allocation-failure return when entering a storage screen. FireLeaf `run-002` through `run-005` verified recovery with the assert bypassed; the allocation-failure follow-up below adds the `CB2_ReturnToPokeStorage` failure and what the shipped ROMs do after `0xEFFF`.
  - [x] Smoke-test the Hall of Fame and Prof. Oak's PC entries. FireLeaf `run-002` passed these entries.
  - [ ] Test repeated dismissal on physical hardware.

  FireLeaf follow-up (reviewed by Codex on 2027-01-01; results from 2026-12-31, mGBA 0.11.0 private portable copy; source `e292a98189f3f8da873d5d014653374d1073476a` plus test-only changes in `tests/pcwindow`; 16 MiB ROMs from the shared `e292a9818` build):

  | Build | ROM SHA-1 | ROM SHA-256 | ELF SHA-256 | Linked bytes |
  | --- | --- | --- | --- | --- |
  | FireRed 1.1 (control) | `dd5945db9b930750cb39d00c84da8571feebf417` | `729041b940afe031302d630fdbe57c0c145f3f7b6d9b8eca5e98678d0ca4d059` | `f240a2e8f3ecd6bb7723d4e78ebd09255256a0708b90bc4a626835a46f3102c2` | 15,403,808 |
  | LeafGreen 1.1 (control) | `7862c67bdecbe21d1d69ce082ce34327e1c6ed5e` | `2f978f635b9593f6ca26ec42481c53a6b39f6cddd894ad5c062c1419fac58825` | `8bbe7f48bd1ab9436fd0e3a8db5600c70fdadb69c925d1e9d4400fc513b018b6` | 15,404,564 |
  | FireRed Definitive | `191b37030d2f436337865d1fbb7f9cb291425498` | `2302a0f8a647390a9c6cf47eef034f29f13ccf8d9e67bbaa9d4dbdac205c935f` | `1a7e6321a1f8909b2689786caf265ce031eb1967b6c3f66a0cda8bf69f8857f6` | 15,403,808 |
  | LeafGreen Definitive | `2cdba92f773c7d051a46b1f738b365c2a300d404` | `6e55274678839f2ed99f6201939aa4015e22c86cec8a344d9e80ccf44d6d07cb` | `66ce95c6c9aa22783ebe8f3a1b44581db9256e48d3bbdecc647e8540dddfb223` | 15,404,564 |

  Dismissal and DMA (run-002): each Definitive build passed 40 B and 40 See Ya! cycles, four box round trips, player's PC round trips and two final dismissals, with 0 extra windows or heap bytes and 86 dismissals with no pending DMA read from the freed buffer. Each control ran 5 + 5 cycles and kept 10 extra windows and 54,400 heap bytes.

  Separate finding: a failed heap allocation does not return normally. `AllocInternal`'s no-block path calls `AGBAssert` with stop set, which executes the Thumb opcode `0xEFFF` before the `return NULL`. All four builds contain this path, so it is inherited from retail 1.1, not added by Definitive. With the shipped ROMs under mGBA, what followed depended on the caller: entering storage left a blank screen, and the PC menu's failed window left the menu invisible. These runs did not trace where execution goes after `0xEFFF` (`run-007`, planned to, was withdrawn before execution); run-012 below did.

  | Run | What was done | Observed outcome |
  | --- | --- | --- |
  | run-001 | Storage request size raised at a breakpoint | Both retail builds and FireRed Definitive: stalled after the press; stopped by hand before LeafGreen Definitive ran |
  | run-002 | Same, with debugger intervention: `AGBAssert`'s stop argument changed 1 to 0, so `0xEFFF` was bypassed | All four builds: returned to the storage menu with cursor, input, windows, tasks and heap intact, and completed both retries (storage entered and closed twice) |
  | run-003, run-004 | Forced storage-entry allocation failure with no breakpoint or debugger: the heap's one free block marked used by a memory write | All four shipped builds: blank screen and no return; in run-004 the CPU was sampled in BIOS or internal RAM addresses |
  | run-005 | As run-004, on temporary ROM copies with only the `0xEFFF` halfword replaced by a no-op | All four copies: returned to the storage menu, then entered and closed storage |
  | run-006 | Not forced: 40 storage-menu dismissals by button input, until the PC menu's own window allocation fails. Recorded **failed**, because its preset expectation that retail would stop was wrong | See below |

  Run-006: both retail 1.1 builds had 3,672 bytes in their largest free block on the 19th storage-menu visit, below the 5,440-byte window request. The menu was invisible, and the scripted inputs continued through visit 40. Temporary retail copies with `0xEFFF` replaced by a no-op did the same, storing window 255 where the shipped ROMs stored 0. Both Definitive builds showed stable heap use (12,632 bytes) through all 40 visits.

  run-002 and run-005 show the failure branch in `EnterPokeStorage` recovering only once the assert opcode is bypassed; they do not show recovery for the shipped ROMs or hardware. What real hardware does at `0xEFFF` is untested. run-003 to run-005 mark the only free block, so every allocation fails until the marks are removed.

  Unverified at this point: whether normal play can exhaust the heap in Definitive (run-006 exercised only this route), and the second storage allocation's failure path, `CB2_ReturnToPokeStorage`. The follow-up below takes up both.

  Reproduce, with matching `.gba` and `.elf` pairs in `DIR` and a portable mGBA (one emulator process):

  ```
  python tests/pcwindow/run.py --mgba PORTABLE\mGBA.exe --romdir DIR --workdir OUT            # run-002
  python tests/pcwindow/run.py --mgba PORTABLE\mGBA.exe --romdir DIR --workdir OUT2 --probe   # run-004: expected to FAIL
  python tests/pcwindow/run.py --mgba PORTABLE\mGBA.exe --romdir DIR --workdir OUT3 --probe --nop-assert   # run-005
  ```

  The run-006 probe is not part of the suite; its script is `leak_probe.py` in that archive.

  Judge saved logs without mGBA. `ARCHIVE` is `archive/fl5` below; all of these exit 0. Except for `--leak`, `--romdir` names the run's own ROM and ELF pairs, which are read with the `nm` and `objdump` under `--msys` (default `C:\msys64`):

  ```
  python -B tests/pcwindow/run.py --replay --workdir ARCHIVE\run-002\work --romdir ARCHIVE\run-002\roms
  python -B tests/pcwindow/run.py --replay --probe --no-return --probe-format run-003 --workdir ARCHIVE\run-003\work --romdir ARCHIVE\run-003\roms
  python -B tests/pcwindow/run.py --replay --probe --no-return --workdir ARCHIVE\run-004\work --romdir ARCHIVE\run-004\roms
  python -B tests/pcwindow/run.py --replay --probe --workdir ARCHIVE\run-005\work --romdir ARCHIVE\run-005\roms
  python -B tests/pcwindow/run.py --replay --leak --workdir ARCHIVE\run-006\work
  python -B tests/pcwindow/test_replay.py --workdir ARCHIVE\run-002\work --romdir ARCHIVE\run-002\roms
  python -B tests/pcwindow/test_replay.py --probe --no-return --probe-format run-003 --workdir ARCHIVE\run-003\work --romdir ARCHIVE\run-003\roms
  python -B tests/pcwindow/test_replay.py --probe --no-return --workdir ARCHIVE\run-004\work --romdir ARCHIVE\run-004\roms
  python -B tests/pcwindow/test_replay.py --probe --workdir ARCHIVE\run-005\work --romdir ARCHIVE\run-005\roms
  python -B tests/pcwindow/test_replay.py --leak --workdir ARCHIVE\run-006\work
  ```

  Replay results (2027-01-01, offline; no ROM build, stub assembly or mGBA run):

  | Archive | Replay | Earlier controls | Added controls |
  | --- | --- | --- | --- |
  | run-002 | 16/16 verdicts: dismissal, both storage retries, Hall of Fame and Oak's PC | 104/104 | 10/10 |
  | run-003 | 4/4 show the documented no-return, older probe format | 64/64 | 4/4 |
  | run-004 | 4/4 show the documented no-return, with the later records | 64/64 | 28/28 |
  | run-005 | 4/4 no-op assert copies recover and reenter storage | 56/56 | 20/20 |
  | run-006 | All six reach visit 40: retail and no-op copies lose the menu at visit 19, Definitive heap use is stable | 72/72 | none |

  The 360 earlier controls all pass, as do the 62 added ones. All 1,312 files in run-001 to run-006 matched the coordinator's SHA-256 manifests (`archive/coordinator/fl5-run-*.sha256.json`); run-006's queue result is still the original failure.

  What the replay requires:

  - Every log ends with exactly one `done=1` and carries no error (`--no-return` accepts only the documented one); sizes and pointers are numbers within the heap's bounds.
  - The failed request and both retries equal the size `EnterPokeStorage` passes to `Alloc`, read from that run's ELF (25,276 bytes in all four builds). The function's bytes in the `.gba` must match the ELF.
  - A stock control keeps one window and one 5,440-byte tile buffer per dismissal: 10 windows and 54,400 heap bytes at the default `--control-cycles 5`. Definitive keeps none.
  - Probe logs carry an empty or small-block free list, the build's own `EnterPokeStorage` return address and five PC/LR samples; without a return, every sampled PC is in BIOS or internal RAM. A missing record fails.
  - `--probe-format run-003` is only for logs from the first probe script, which lacks those three records; it rejects a log that has them. The format is never inferred from the log.

  Limits: `nodebug_alloc_return_on_stack` is written by the Lua from the runner's configuration, not read from the stack, so matching it shows which call site was watched and not that the address was on the stack (`nodebug_stack_returns` in run-004 does not list it). The size and call-site checks read the binaries given by `--romdir`; the logs record no ROM hash. The changed live path was exercised only by calling its fixture checks on the archived binaries, not by a new mGBA run. Open then, and covered below: where execution goes after `0xEFFF`, and the `CB2_ReturnToPokeStorage` failure case.

  Archives: `poke-earthbrown-master/build/earthbrown-regression-queue/archive/fl5/run-001` to `run-006`, each with its plan, logs, screenshots and source patch.

  Allocation-failure follow-up (2027-01-01, reviewed; base `fcc085acda676655a89fa361d1e100f46016a0eb`, whose build inputs match `e292a9818`; the four ROM and ELF pairs in the table above; mGBA 0.11.0 private portable copy, `mGBA.exe` SHA-256 `1404a751918ddafa83a2aab9908af9b354876d14079e7a43a928b73b1c0d75da`, built-in BIOS). Test and documentation changes only.

  Result: on the shipped ROMs under mGBA, a failed allocation in `EnterPokeStorage` or `CB2_ReturnToPokeStorage` freezes the game on a black screen, and a failed PC menu window leaves the game running with the menu invisible. All four builds behave the same on each route. No plausible normal-play route to a failure was found in Definitive, so there this is an inherited, latent defect; retail reaches the PC menu failure through the dismissal leak, which Definitive fixes.

  | Archive | What ran | FireRed 1.1 | LeafGreen 1.1 | FireRed Definitive | LeafGreen Definitive |
  | --- | --- | --- | --- | --- | --- |
  | run-008 | `run.py`: dismissal, forced entry failure (debugger), Hall of Fame, Oak's PC, `qt.ini` restoration | 5/5 | 5/5 | 5/5 | 5/5 |
  | run-011 | Forced reopen failure, with a debugger and on no-op copies | 2/2 | 2/2 | 2/2 | 2/2 |
  | run-012 | Shipped ROMs traced past `0xEFFF` | 4/4 | 4/4 | 3/3 | 3/3 |

  The retail builds' fourth trace is the input-only route, which Definitive cannot reach. Two earlier attempts are kept as failed runs. Both were faults in the new harness, not game results: run-009 (4/8; it counted window releases without setting the breakpoint that counts them) and run-010 (the first trace stopped with "Function called from invalid context"; no other trace ran).

  Dismissal and settings (run-008): each Definitive build passed 40 B and 40 See Ya! cycles with 0 extra windows or heap bytes and 86 releases with no pending DMA read from the freed buffer. Each control still kept 10 windows and 54,400 heap bytes after 5 + 5 cycles. `qt.ini` was restored both where the emulator copy had one (FireRed runs) and where it had none (LeafGreen runs).

  Launcher failures, offline with mocks (`test_launcher.py`, 13/13): the emulator fails to start, exits before logging, dies with a partial log, reports a script error, stalls or passes the overall deadline; an interrupt kills the emulator and restores `qt.ini`; a stale log is not read; a log that cannot be removed stops the run; a missing ROM or unreadable settings start nothing; the suite's exit status and verdict lines.

  Reopen failure, controlled (run-011). The route is Deposit, SUMMARY, B, which returns through `CB2_ReturnToPokeStorage`.

  - Positive control: the same round trip first succeeded. `Alloc` was called from the reopen's return address (`0x808ce82`, `0x808ce56`, `0x808d22e`, `0x808d202` in table order) for 25,276 bytes and returned a block.
  - Debugger intervention: at that same call the size was raised so that it had to fail. `Alloc` returned 0, `AGBAssert` was reached at line 174 with stop 1, and its stop argument was cleared. The game returned to the storage menu: the storage screen was never shown, the exit callback ran once, the cursor stayed on Deposit and moved with input, and windows and 18,072 heap bytes were unchanged. A full reentry and summary round trip then succeeded.
  - Temporary no-op ROM copies, no breakpoint: the heap's two large free blocks were marked used when the callback appeared and freed afterwards. Same return and retry.
  - The retry's closing dismissal left one window on each retail control (the known leak) and none on Definitive.

  These show that the game's own failure branch works if execution continues. They do not show what the shipped ROMs do.

  Shipped ROMs past `0xEFFF` (run-012). Unmodified ROMs, no breakpoint or debugger, stepped one instruction at a time. As in every run here, an injected helper first sets up the new game. The entry, reopen and menu traces then mark the heap's large free blocks used by a memory write and free them at the exception; the input-only trace (18 dismissals, then open the PC) writes nothing more. All 14 traces begin alike:

  1. `0xEFFF` (at `0x81e3ba8`, `0x81e3b84`, `0x81e44ec`, `0x81e44c8` in table order) raises the undefined instruction exception.
  2. mGBA's built-in BIOS handler (header byte `0x9C` is `0x21`, not `0xA5`) returns to the halfword before `0xEFFF`, which is the second half of `bl AGBPrintFlush`.
  3. That half alone jumps to LR + `0xFCC`, with LR left over from `AGBPrintFlush`, and lands in the middle of libgcc's `_fpadd_parts`.
  4. About 185 instructions after the exception, this soft-float code returns through whatever the stack holds at that depth, and the routes part:

  | Failed allocation | Where it returns | What followed |
  | --- | --- | --- |
  | Storage entry | Into `gTasks` (data run as code), later to address 0 | Undefined instruction loop |
  | Summary reopen | Address 0 | Undefined instruction loop |
  | PC menu window (forced and input-only) | `CreatePCMainMenu`, just after its `AddWindow` call | The game runs on |

  In the loop, interrupts are still served but no main-loop code runs, and the screen is black 600 frames later. On the PC menu route, `CreatePCMainMenu` takes what `r0` holds as its window, stores window 0, and the main loop resumes; 600 frames later the message box is drawn, the menu window is not, and `Task_PCMainMenu` is waiting for input. This agrees with two earlier observations made without stepping: the blank screen in run-003 and run-004, and the invisible menu in run-006, where scripted inputs carried on through visit 40. No trace changed the save file (still all `0xFF`; none of these runs saves).

  What the statements above rest on:

  - Observed: the addresses, jumps and returns, once per route per build (the input-only route on the two retail builds).
  - Inferred from samples: that the loop never ends (2,000,000 stepped instructions, then eight samples after 600 frames).
  - Emulator-specific: mGBA's built-in BIOS. Stepping from inside a frame callback reenters the emulator core, and the harness restores mGBA's script context after each step (cause read from mGBA's 0.11 and master source).
  - Unverified: a real BIOS or hardware; which RAM the stray instructions write and whether play stays sound after the menu failure; audio during any of these states.

  Other routes to heap exhaustion (source inspection only). The heap is reinitialised on every return to the field and at boot, title, link and battle setup, so a leak can only build up inside one field overlay or one storage visit. Checked: storage teardown and its wallpaper and background buffers, the summary screen (including switching Pokémon), naming screen, bag, TM Case, Berry Pouch, item PC, and window add and remove counts in the field overlays (player's PC, script menu, start menu, shop, money, coins, elevator list). No plausible sequence was found, so no exhaustion probe was queued. Not every allocation site was audited, peak use was not measured, and the overlay check counts calls rather than paths.

  Source reading only, not executed and not reachable on the shipped ROMs as traced: if a reopen failed and the game carried on, a Pokémon held while viewing its summary would be lost, because `LoadSavedMovingMon` would not run and the next `InitCursor` clears the held flag.

  Reproduce, with matching pairs in `DIR` (one emulator process at a time):

  ```
  python -B tests/pcwindow/alloc_paths.py --mgba PORTABLE\mGBA.exe --romdir DIR --workdir OUT --modes forced nop
  python -B tests/pcwindow/alloc_paths.py --mgba PORTABLE\mGBA.exe --romdir DIR --workdir OUT2 --modes trace_entry trace_return trace_menu
  python -B tests/pcwindow/alloc_paths.py --mgba PORTABLE\mGBA.exe --romdir DIR --workdir OUT2 --modes trace_leak --roms pokefirered_rev1 pokeleafgreen_rev1
  python -B tests/pcwindow/test_launcher.py
  ```

  Replay offline; all exit 0. `ARCHIVE` is `archive/fl5`:

  ```
  python -B tests/pcwindow/run.py --replay --workdir ARCHIVE\run-008\work --romdir ARCHIVE\run-008\roms
  python -B tests/pcwindow/test_replay.py --workdir ARCHIVE\run-008\work --romdir ARCHIVE\run-008\roms
  python -B tests/pcwindow/alloc_paths.py --replay --workdir ARCHIVE\run-011\work --romdir ARCHIVE\run-011\roms --modes forced nop
  python -B tests/pcwindow/test_alloc_paths.py --workdir ARCHIVE\run-011\work --romdir ARCHIVE\run-011\roms --modes forced nop
  python -B tests/pcwindow/alloc_paths.py --replay --workdir ARCHIVE\run-012\work --romdir ARCHIVE\run-012\roms --modes trace_entry trace_return trace_menu
  python -B tests/pcwindow/alloc_paths.py --replay --workdir ARCHIVE\run-012\work --romdir ARCHIVE\run-012\roms --modes trace_leak --roms pokefirered_rev1 pokeleafgreen_rev1
  python -B tests/pcwindow/test_alloc_paths.py --workdir ARCHIVE\run-012\work --romdir ARCHIVE\run-012\roms --modes trace_entry trace_return trace_menu
  python -B tests/pcwindow/test_alloc_paths.py --workdir ARCHIVE\run-012\work --romdir ARCHIVE\run-012\roms --modes trace_leak --roms pokefirered_rev1 pokeleafgreen_rev1
  ```

  | Archive | Replayed verdicts | Existing controls: unchanged baselines | Existing controls: damaged copies rejected |
  | --- | --- | --- | --- |
  | run-008 | 16/16 | 4/4 | 110/110 |
  | run-011 | 8/8 | 8/8 | 168/168 |
  | run-012 | 14/14 | 14/14 | 230/230 |

  Replay tightened (2027-01-01, reviewed). Offline work on the logs and binaries above: no ROM build, stub assembly or mGBA run. The verdicts, controls and mocks above were repeated with it and gave the same totals.

  Until now a trace passed once it reached the expected caller, size, assert and `0xEFFF`; what followed was recorded but not judged. `alloc_paths.py` now also requires it, using each ROM's code and symbols and the logger's PC convention:

  - All routes: 96 whole instruction steps whose pc, `lr` and `sp` the ROM's Thumb instructions allow; the handler returns to the halfword before `0xEFFF` with the logged `lr`, and the half `bl` lands in `_fpadd_parts`. Jump records are whole, numbered, in the order first taken and match `edges`; direct branches from Thumb code go where the instruction says. `after_steps`, eight later samples, both callback records and the menu task are present.
  - Storage entry: `__divdi3` returns once into `gTasks`, game code later jumps to address 0, and the undefined instruction vector and the return to address 0 are each taken at least 1,000 times.
  - Summary reopen: the same, with `__divdi3` returning straight to address 0.
  - Both storage routes: every later sample and `after_steps` is outside game code, at least one sample is in undefined mode, and there is no PC menu task.
  - PC menu (forced and input-only): `__divdi3` returns just after `CreatePCMainMenu`'s `AddWindow` call, jumps then record that function and the main loop's wait, no second exception is recorded, all eight samples are in `WaitForVBlank` called from `AgbMain`, and `Task_PCMainMenu` is in state 2 with window 0.

  `--replay` now writes nothing; it previously rewrote `path.txt` beside each log. A live run still writes it. A selection with nothing to judge, such as `trace_leak` with only Definitive ROMs, exits nonzero before creating a folder, assembling the stub or starting mGBA; `test_alloc_paths.py` does the same instead of reporting `0/0 passed`.

  New controls (`test_alloc_after.py`). Each damaged copy is written to the scratch folder and read back, with `trace_complete=1` and `done=1` unchanged, and must be rejected for its named reason. They remove post-exception records, malform or contradict step and jump records, and change later samples or menu state to contradict the route.

  | Archive | Unchanged baselines | Damaged copies rejected | Command line checks |
  | --- | --- | --- | --- |
  | run-012 | 14/14 | 704/704 | 7/7 |
  | run-011 | 8/8 | none (no traces) | 7/7 |

  The command line checks run on a scratch copy of the logs with a marker `path.txt`: a passing replay, a failing one, a missing log and missing mode folders leave every file's bytes and time unchanged and create nothing; the three empty selections fail. Given the same damaged logs (a one-off comparison, not part of the script), the earlier judge accepted 676 of the 704. All 2,286 files under `archive/fl5` had the same SHA-256, size and time before and after, so the queue's original verdicts stand.

  ```
  python -B tests/pcwindow/test_alloc_after.py --workdir ARCHIVE\run-012\work --romdir ARCHIVE\run-012\roms --scratch SCRATCH
  python -B tests/pcwindow/test_alloc_after.py --workdir ARCHIVE\run-011\work --romdir ARCHIVE\run-011\roms --scratch SCRATCH2 --modes forced nop
  ```

  Limits of these checks:

  - Later samples and jumps are evidence for the observed interval only (2,000,000 stepped instructions, then eight samples after 600 frames). A jump record has its first occurrence and count, not its last.
  - This is not an emulator. Register values and flags are not recomputed, so either outcome of a conditional branch passes. The BIOS handler is only required to run forwards in undefined mode: it is not in the ROM, and the logged `bios_words` stop before it. IWRAM code, and jumps from ARM code, data or the BIOS, are not decoded.
  - Records rewritten consistently with each other and the ROM would pass; the logs carry no ROM hash.
  - The route outcomes are what these builds did under mGBA's built-in BIOS. Another emulator version could fail them without the game having changed, as could a live menu trace with a later sample taken during an interrupt.
  - The stricter judge has only been run on existing logs, not in a live mGBA run.

  SHA-256 of the test files at that point: `alloc_paths.py` `06d87ae37f1a1e54bdbbc69678e60398096c501a89825996ae97ee816ef1d90b`, `test_alloc_paths.py` `7eb0cfc22c699a35c91c75c7d53ebd247c92dbec1054780fa4120219655e85b4`, `test_alloc_after.py` `30ded0a567b35291e26454fed4a3bec9c27b6a6d6e0dad696a15ea34f51042bb`, `test_launcher.py` `3298f5756e152f596c4df1bec96224ee6f77adc47c994f8b0fcc4b51126c18f1`, `alloc_paths.lua` `ccce64bea2f9ba669888393e3aa456df13f94c80542946bac727c71a35e98db8`. run-011 and run-012 were captured with `alloc_paths.py` `56d3072051c3679472cd097cb4d6b85ec18075513850967dd3f50ebb55b96e3c`; run-011 also used an earlier Lua without the script-context fix. Each run keeps its composed Lua under `work/<mode>/lua`. The queue's `source.patch` is empty because these files are untracked.

  Logged PC validation (2027-01-01, reviewed). An offline review found that all six PC menu traces in run-012 (four forced, two retail input-only) still passed with either of two edits: `after_steps` with pc `0xFFFFFFFF`, or a Thumb sample in `WaitForVBlank` moved to an odd address. `alloc_paths.py` now checks every logged state that has a CPSR: the 96 instruction steps, `after_steps` and the eight later samples. The instruction address is the pc less the logger's read-ahead (4 bytes in ARM state, 2 in Thumb); it must be 4-byte aligned in ARM state, 2-byte aligned in Thumb state, and lie in:

  - steps, and the storage routes' later states: the BIOS, IWRAM or this ROM's image. The existing exception-loop checks then narrow the later states as before.
  - PC menu `after_steps` and later samples: IWRAM or this ROM's image. The existing `WaitForVBlank` checks are unchanged.

  A failure names the record, its pc and its CPSR. The logs and binaries are the archived ones: no ROM build, stub assembly or mGBA run.

  | Check | Result |
  | --- | --- |
  | Replayed verdicts: run-008, run-011, run-012 | 16/16, 8/8, 14/14 (38/38) |
  | New PC edits, two on each of the six PC menu traces | 12/12 rejected, each for its own reason and no other |
  | Post-exception damaged copies (run-012) | 704/704 rejected |
  | Earlier damaged copies: run-008, run-011, run-012 | 110/110, 168/168, 230/230 (508/508) |
  | Command line checks: run-011, run-012 | 7/7, 7/7 (replay writes nothing; empty selections fail before creating anything) |
  | Launcher mocks | 13/13 |

  The 12 new controls are part of `test_alloc_after.py`, counted apart as `menu PC edits`; its command above needs no new arguments. One-off comparisons, not part of the scripts: the earlier judge accepted all 12 edited logs. It also accepted a pc moved by 1 or 2 bytes in a storage trace's later ARM sample (8 traces each) or `after_steps` (moved by 2, 8 traces), and by 1 in a BIOS or ROM step (14 traces each); the new judge rejects all of these. All 2,286 files under `archive/fl5` had the same SHA-256, size and time before and after.

  Further limits:

  - Range and alignment do not show that the address is the right one: an aligned address in the wrong function or in data passes unless another check rejects it.
  - Jump records carry no CPSR, so this check does not cover them. Neither `lr` nor `sp` is range checked.
  - A live PC menu trace whose `after_steps` fell inside the BIOS (an interrupt or SWI) would now fail. No archived trace has one.

  SHA-256 of the changed test files: `alloc_paths.py` `ca8603f1a1b5ad324139698916063e645c990b247495a9aa10571e39fe663af3`, `test_alloc_after.py` `74f82b86839a89f1daff681ed300ac011d70c28cd99e81535de1bf7b0aef5a3f`. The other three are unchanged.

  Still pending: a real BIOS, physical hardware, Game Link Cable, Wireless Adapter, linked play and Pal Park.

  Pending: physical hardware, Game Link Cable, Wireless Adapter and Pal Park.

  Remaining validation: real BIOS behavior, physical hardware, Game Link Cable, Wireless Adapter, linked play and Pal Park remain pending. The stricter replay has not been run live in mGBA.

- [x] **Party reorder buffer leak** — Free both animation buffers after each completed party swap.

  Cause: `SwitchSelectedMons` (`src/party_menu.c`) allocates `sSlot1TilemapBuffer` and `sSlot2TilemapBuffer` for the slide animation. `Task_SlideSelectedSlotsOnscreen` ends the animation with both `Free` calls commented out, and the next swap overwrites the pointers. Each swap strands 248 bytes (slot 1 with another) or 216 bytes (two of slots 2–6) in two blocks. Returning to the field resets the whole heap (`MoveSaveBlocks_ResetHeap`), so the leak builds up only while the party menu session lasts and cannot be seen after closing it.

  Change (`EARTHBROWN` only): free both buffers once the slide has finished, before `FinishTwoMonAction`. The buffers are read only by CPU copies (`CopyRectToBgTilemapBufferRect` into BG0's tilemap buffer). The VRAM copy queued in that frame reads BG0's buffer, not these. Cancelling a swap returns before anything is allocated. No save, link or Pokémon data code changes.

  Evidence (2026-12-26, mGBA 0.11.0): `rtk make earthbrown` passed, `rtk make compare_firered_rev1` reported `OK`, and `rtk python tests/partyswap/run.py` passed. EarthBrown SHA-1 `6e037d846c845fc5812b5177ca6f00057b8dc24a`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`; previous EarthBrown `ff657371019fbb6290ac36a15408a427f951546d`. Each ROM started a new game with no save file and three different Pokémon. The start and party menus were driven by button presses; setup called game functions. Thirty swaps ran across all slot pairs with the menu open, then one more after reopening.

  | Check | FireRed 1.1 (control) | Previous EarthBrown | Fixed EarthBrown |
  | --- | --- | --- | --- |
  | Party menu heap, before → after 30 swaps | 27,032 → 34,152 | 27,032 → 34,152 | 27,032 → 27,032 |
  | Live blocks, before → after | 15 → 75 | 15 → 75 | 15 → 15 |
  | Slide buffers released over 31 swaps | 0 | 0 | 62 |
  | Field heap before, after close, after second close | 11,520 each | 11,520 each | 11,520 each |
  | Harness verdict | Pass (leak expected) | Fail (every swap) | Pass |

  The full 100-byte record in each slot matched the expected order after every swap. Six cancels (B, A on the same Pokémon, A on CANCEL, each three swaps in and after all 30) changed neither order nor heap. The order survived closing and reopening the menu. A breakpoint on `RequestDma3Copy` saw 1,767 requests during the slides, none reading either buffer, and no pending request read a buffer when it was freed.

  Independent review reproduced the 7,120-byte leak on the archived pre-fix EarthBrown ROM and in stock FireRed 1.1. The same harness passed on the rebuilt EarthBrown ROM with no heap or block growth, 62 releases, and no DMA source overlap. The FireRed 1.1 comparison reported `OK`. A separate six-swap run with an Egg in the party also passed, including swaps that moved the Egg and one more swap after reopening.

  **FireLeaf save/reload follow-up (2027-01-01, reviewed).** No game code changed; in this repository the fix is built with `FIRELEAF_DEFINITIVE`. `tests/savereload/run.py` passed the `reorder-mons` and `reorder-egg` cases on FireRed and LeafGreen, retail 1.1 and Definitive (8 of 8, mGBA 0.11.0, Definitive and retail ROMs from the pinned e292a9818 shared build, whose game sources match `fcc085acd`). Each case started a new game with no save file, reordered three distinguishable party members (Rattata, Pidgey and Caterpie, or an Egg) with two swaps by button presses, saved from the Start menu, then continued that save in a new mGBA process.

  The three 100-byte records were identical, byte for byte, in the expected order before the swaps, after each swap, after each of six cancels, after closing the menu, at the save, in the save file's newest slot and after Continue. The reload process made no game calls and no memory writes; it reported save status OK, hit a Continue entry point and had the saved save counter. Retail 1.1 gave the same saved and reloaded order. All 20 reloads in this follow-up, reorder and evolution, continued through `CB2_ContinueSavedGame`; a Continue that plays the Quest Log recap first was not covered.

  Fixture shortcuts: a debugger stub called game functions to set the Pokedex-less party (`ScriptGiveMon`, `ScriptGiveEgg`) and the Pokemon menu flag. Only slots 0-2 were used, and the leak measurements above were not repeated. The archive is `poke-earthbrown-master/build/earthbrown-regression-queue/archive/r2/` (`run-001` FireRed, `run-002` LeafGreen); `python tests/savereload/run.py --replay <run>/work` judges it again.

  **Replay tightening (2027-01-01, reviewed).** This covers both save/reload entries. Only the replay and its controls changed; no ROM was rebuilt, no stub assembled and mGBA was not launched. The old replay accepted a Continue record of `0`, that record after `done`, and an empty manifest (`0/0 passed`, exit 0). Now every log starts with `started=1`, ends with `done=1` and repeats no record, and each Continue record is `1`, after `load_status` and before the reload counter and party records. In the source, one title-screen Continue runs either `CB2_ContinueSavedGame` (no Quest Log scenes) or `CB2_EnterFieldFromQuestLog` (after the recap). `ReloadSave` in link error recovery can run the first one again later, so a log holding both valid records is not rejected. `--replay` also requires nonempty, supported, unique ROM and case selections and, for each selected pair, manifest entries for its logs, save file and judged screenshots (play evidence only for the retail A+B cases). The verdicts now require the "Stop learning?" screenshots in the Definitive A+B and B decline cases too.

  Run from the worktree, once for each of `run-001` and `run-002` (`<r2>` is the archive above):

  ```
  rtk proxy python -B tests/savereload/run.py --replay <r2>/run-001/work
  rtk proxy python -B tests/savereload/test_controls.py --out <r2>/run-001/work
  ```

  | Offline result | `run-001` FireRed | `run-002` LeafGreen |
  | --- | --- | --- |
  | Save/reload cases | 10 of 10 | 10 of 10 |
  | Retail blackout controls | 2 of 2 | 2 of 2 |
  | Existing controls | 197 of 197 | 197 of 197 |
  | New evidence controls | 447 of 447 | 447 of 447 |

  The new controls are 174 on Continue records and log start and end, 28 on removed screenshot records and 245 on the manifest and command line; 34 of the 447 expect acceptance. Run against the previous `run.py`, each archive passed 51 of the 447. It accepted 215 altered inputs, ended 3 in a traceback and rejected 178 with a different diagnostic. The 487 files in the coordinator's `r2-run-*.sha256.json` manifests matched before and after. The original FireRed queue result still records a failure (179 controls passed, 18 failed); these offline reruns are separate from it.

  Limits: the archives exercise only `CB2_ContinueSavedGame`, so the Quest Log recap remains untested in the game and its record is covered only by edited logs. The manifest defines its own selection, so one trimmed to fewer ROMs or cases still passes with a smaller total; expect 12 of 12 per run. A rewritten manifest can carry new checksums; the coordinator's manifests are the independent check. The replay does not compare the recorded ROM or runner hashes.

  Still to verify: physical hardware, Game Link Cable, Wireless Adapter and Pal Park.

- [x] **Evolution move-learning blackout** — Keep the move-learning prompt visible after evolution when A and B are newly pressed on the same frame.

  Trigger: a Pokémon with four moves evolves and tries to learn another. At "Delete a move to make room for …?", with YES highlighted, newly press A and B on the same frame. B one frame before A, or one frame after it, behaves normally.

  Cause: `MVSTATE_HANDLE_YES_NO` in `Task_EvolutionScene` (`src/evolution_scene.c`) tests A and B with two separate `if`s. A selects the move selection screen and starts a fade to black. B, in the same frame, replaces the next state with "Stop learning?", which never fades back in. That prompt runs and takes input behind the black screen. The blind inputs still work: YES returns to the Bag, and NO then YES reaches the move selection screen, which redraws. FireRed 1.1 does the same. The battle prompt already uses `else if`, and trade evolution reads one menu result, so neither was changed (source inspection only).

  Change (`EARTHBROWN` only): A is ignored when B is newly pressed in the same frame. B already decided which prompt came next, so only A's fade is removed. A alone, B alone and the "Stop learning?" prompt behave as before. No save, link or Pokémon data code changes.

  Evidence (2026-12-26, mGBA 0.11.0, `tests/evolearn/run.py`): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. EarthBrown SHA-1 `41aa5546896ebcf783780ad2543bc30746b53a51`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`; pre-fix EarthBrown `6e037d846c845fc5812b5177ca6f00057b8dc24a`. Each case started a new game with no save file. A level 9 Metapod with four moves was raised with a Rare Candy from the Bag; setup called game functions, then buttons only.

  ```powershell
  rtk proxy python tests/evolearn/run.py --roms pokefirered_rev1 build/evolearn-test/prefix/pokeearthbrown pokeearthbrown
  ```

  | Case | FireRed 1.1 (control) | Pre-fix EarthBrown | Fixed EarthBrown |
  | --- | --- | --- | --- |
  | A+B, NO, then replace Tackle (`ab-replace`) | Black, as expected | Fail: 0% of screen lit | Pass |
  | A+B, then give up the move (`ab-decline`) | Black, as expected | Fail: 0% of screen lit | Pass |
  | A+B on "Stop learning?" still means NO (`ab-on-stop`) | Pass | Pass | Pass |
  | B one frame before A; A one frame before B | Pass | Pass | Pass |
  | Normal A replacement; normal B decline | Pass | Pass | Pass |
  | Hold B to cancel evolution | Pass | Pass | Pass |

  The prompt takes input 123 frames after A+B (limit 300). Every screenshot is decoded: each prompt needs a lit message box and Yes/No box, and DOWN/UP must move the cursor in memory and on screen. In the black cases the screen was still black more than 600 frames later while the cursor moved in memory. Every case checks species and moves, then returns to the Bag and field and confirms input works there; unchanged moves also keep their PP. Screenshots are under `build/evolearn-test/`, which the next run overwrites.

  Independent review confirmed that B's branch still selects the same next prompt and A can no longer schedule the conflicting fade. The fixed ROM passed all eight mGBA cases, and the FireRed 1.1 comparison reported `OK`. A separate mGBA probe with L=A enabled reproduced the pre-fix blackout with L+B and confirmed that replacement and decline both work on the fixed ROM. L alone still opens move selection.

  The pre-fix `.gba` and `.elf` are in `build/evolearn-test/prefix/`. Saving after evolution was not run then (see the follow-up below).

  **FireLeaf save/reload follow-up (2027-01-01, reviewed).** No game code changed. `tests/savereload/run.py` ran 16 evolution cases on FireRed and LeafGreen, retail 1.1 and Definitive (mGBA 0.11.0, same ROMs as the party reorder follow-up); all passed. Metapod sat in slot 1 behind a Pidgey and was raised with a Rare Candy.

  | Case | Retail 1.1 | Definitive |
  | --- | --- | --- |
  | A+B, NO, then replace Tackle | Black, as expected; not saved | Visible; saved and reloaded |
  | A+B, then give up the move | Black, as expected; not saved | Visible; saved and reloaded |
  | Normal A replacement (save/reload baseline) | Saved and reloaded | Saved and reloaded |
  | Normal B decline (save/reload baseline) | Saved and reloaded | Saved and reloaded |

  Retail blackout evidence: the delete prompt is lit, and the "Stop learning?" screenshots (and the repeated delete prompt in the replace case) have at most 1% of pixels lit while the cursor still moves in memory. The blind inputs still finish the evolution with the expected moves. Every saved case had Butterfree, level 10, in slot 1 with the same personality and trainer ID as the Metapod, and Confusion, String Shot, Harden, Growl (Confusion with 25 PP) after replacing, or the four original moves and PP after declining. Slot 0 was unchanged. After Continue in a new process both records were byte-identical to the saved ones.

  Offline controls (`tests/savereload/test_controls.py`) reject removed or incomplete reload evidence, altered or swapped records, a wrong species, move or PP, a corrupted save sector and swapped-in screenshots: 197 of 197 on each archived run. The first FireRed controls step failed 18 checks because the control editor rebuilt records with a fixed trainer ID. The editor was fixed and rerun offline on the same logs (`offline-controls-fixed.log`); the failed step is kept.

  **Replay tightening (2027-01-01, reviewed).** The stricter Continue, log and manifest checks described under **Party reorder buffer leak** apply here. Replayed offline, the 16 evolution cases still passed: 12 save/reload cases and the four retail blackout controls. With the eight reorder cases that is 20 save/reload cases and four blackout controls, 24 verdicts in all. The commands, control counts and limits there cover both entries.

  Fixture shortcuts: setup called game functions for the party, moves, Rare Candy and menu flag. The same-frame A+B input is injected by the emulator script. The `ab-on-stop`, one-frame-offset and cancel cases were not repeated with a save. Physical hardware, Game Link Cable, Wireless Adapter and Pal Park remain pending.

- [x] **Delayed Ability status cure** — Apply status-curing Abilities on entry, including lead and faint replacement. Check switching and Trace. **Reviewed 2026-12-27.**

  Cause: the status-curing check (`ABILITYEFFECT_IMMUNITY`) runs only as a move ends (`MOVEEND_IMMUNITY_ABILITIES`). Battle start (`TryDoEventsBeforeFirstTurn`), faint replacement (`BattleScript_HandleFaintedMon`, `HandleFaintedMonActions`) and Trace never run it, so a paralyzed Limber Pokémon keeps PAR, and moves at a quarter of its speed, until the first move ends. A voluntary switch already runs it (`BattleScript_ActionSwitch`), so it was delayed only for a Trace holder, whose Ability is copied after that check.

  Change (`EARTHBROWN` only, skipped when `BATTLE_TYPE_LINK` is set):

  - `Cmd_switchineffects` (`src/battle_script_commands.c`): cure after Spikes damage and switch-in Abilities, before switch-in items. This covers faint replacement and ordinary switching.
  - `TryDoEventsBeforeFirstTurn` (`src/battle_main.c`): cure leads after switch-in Abilities, Intimidate and Trace, before switch-in items and the first action menu.
  - `HandleFaintedMonActions` (`src/battle_util.c`): when a Trace holder has just entered, cure right after Trace copies, before held Berries.

  The existing "cured its … problem!" message and status icon update are reused. As at the end of a move, the check covers every battler. No save, link packet or Pokémon record data changes.

  Differences from FireRed 1.1 outside link battles:

  - The entering Pokémon is cured before the next move or action menu, so turn order uses its real Speed.
  - A replacement that would have eaten a Berry to cure the same status keeps the Berry.
  - A cured Pokémon takes no end-of-turn poison or burn damage for the removed status (source inspection only).
  - No game-logic `Random()` calls are added. The battle RNG also advances every frame, so the extra message shifts later rolls, as any on-screen delay does.

  Evidence (2026-12-27, mGBA 0.11.0, `tests/abilitycure/run.py`): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. EarthBrown SHA-1 `ad96908418a076d2a3fd49a40beb0b423cfb642c`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`; pre-fix EarthBrown `41aa5546896ebcf783780ad2543bc30746b53a51`. Each case started a new game with no save file and fought a scripted wild battle from the ordinary menus. The pre-fix `.gba` and `.elf` are in `build/abilitycure-test/prefix/`. Stock and fixed EarthBrown passed all 16 cases; the pre-fix build passed 9 and failed the 7 that show the delay, so the command exits with code 1.

  ```powershell
  rtk proxy python tests/abilitycure/run.py --roms pokefirered_rev1 build/abilitycure-test/prefix/pokeearthbrown pokeearthbrown
  ```

  Status is read the first time a move starts, or the player is asked to act, after the Pokémon enters. PAR is paralysis, BRN is burn.

  | Case (incoming Ability) | FireRed 1.1 (control) | Pre-fix EarthBrown | Fixed EarthBrown |
  | --- | --- | --- | --- |
  | `lead` (Limber) | PAR; foe moves first | Fail: PAR | Cured; player moves first |
  | `faint` replacement (Limber) | PAR | Fail: PAR | Cured |
  | `switch`, ordinary (Limber) | Cured | Pass | Cured |
  | `trace-lead` (Trace copies Limber) | PAR | Fail: PAR | Cured |
  | `trace-faint` | PAR | Fail: PAR | Cured |
  | `trace-switch` | PAR | Fail: PAR | Cured |
  | `foe-lead` (wild Limber) | PAR | Fail: PAR | Cured |
  | `faint-berry` (Limber, Cheri Berry) | Cured, Berry eaten | Fail: Berry eaten | Cured, Berry kept |
  | `control-faint` (Limber, burned) | BRN | Pass | BRN |
  | `control-trace` (Trace copies Run Away, paralyzed) | PAR | Pass | PAR |
  | `link-lead`, `link-faint` | PAR | Pass | PAR |
  | `link-trace-lead`, `link-trace-faint`, `link-trace-switch` | PAR | Pass | PAR |
  | `link-switch` | Cured | Pass | Cured |

  Every case checks that the battle reaches its later action menus, that the healthbox PAR icon agrees with memory at each one, and that the player can run. The `Random()` calls made by game logic before the check match the control in every case. Controls and link cases also match the control's turn order and RNG state.

  Codex review follow-up (2026-12-27). `TryCureStatusOnEntry` wrote `gBattlescriptCurrInstr = BattleScript_FaintedMonEnd` before the link check, so a link-flagged call changed the battle-script cursor although the cure was skipped. It now returns on `BATTLE_TYPE_LINK` before that write. `TryCureStatusInScript` never wrote the cursor when flagged, and `TryCureStatusAfterTrace` only reaches it through the guarded helper.

  In each `link-*` case the harness records the cursor at every flagged helper call, puts a marker value there for the length of the call, and restores it on return, so a write is caught even when the value would not change. Each case must reach its expected call sites with the flag set. The pre-guard build (SHA-1 `9bf69d117a610cb825a5b6c5e60ab53f07f26880`, kept in `build/abilitycure-test/preguard/`) failed all six link cases on the cursor, while its status, turn order and RNG matched stock. Stock and the pre-fix build have no helpers to check.

  | Flagged call site | Cases | Pre-guard cursor | Fixed |
  | --- | --- | --- | --- |
  | Battle start (`TryDoEventsBeforeFirstTurn`) | all six | Changed: `0x00000000` to `BattleScript_FaintedMonEnd` | Unchanged |
  | After Trace, on switch | `link-trace-switch` | Changed to `BattleScript_FaintedMonEnd` | Unchanged |
  | After Trace, on faint replacement | `link-trace-faint` | Written; already held `BattleScript_FaintedMonEnd` | Unchanged |
  | `Cmd_switchineffects` | faint and switch cases | Unchanged | Unchanged |

  ```powershell
  rtk proxy python tests/abilitycure/run.py --roms pokefirered_rev1 build/abilitycure-test/preguard/pokeearthbrown --scenarios link-lead link-faint link-switch link-trace-lead link-trace-faint link-trace-switch
  ```

  Remaining gaps. The `link-*` cases only set `BATTLE_TYPE_LINK` in a local mGBA battle while Pokémon enter; no two-console battle was run. The cursor check covers the helper calls, not the cursor over a whole link battle against stock.

  - [ ] Cable and Wireless Adapter single battles with each supported retail partner, as host and guest: paralyzed Limber lead, faint replacement, switch and Trace. Both consoles must agree on timing and outcome.
  - [ ] Link double and multi battles, including the multi-battle faint replacement path.
  - [ ] Union Room battle, and EarthBrown to EarthBrown.
  - [ ] Physical hardware.

  Also not covered by the regression: trainer battles (the switch prompt and opposing replacements), doubles, Baton Pass, Roar and Whirlwind, Spikes, and curing Abilities other than Limber.

  Independent Codex review: verified the guard precedes the cursor assignment in `TryCureStatusOnEntry`. Rebuilt EarthBrown and checked `compare_firered_rev1` (`OK`), with ROM SHA-1 values matching those above. A fresh mGBA run passed all six link-flagged cases on stock FireRed 1.1 and fixed EarthBrown, including lead, replacement, switch and Trace paths. The archived pre-guard ROM failed the cursor assertion on the link lead (`0x00000000` changed to `0x081D8CC3`). Focused lead, faint and ordinary-switch runs passed on fixed EarthBrown; the archived pre-fix ROM reproduced the delayed cure for lead and faint. The broader 16-case results above are Claude's final run. Physical link play and the other battle paths listed here remain open.

  Frame timing follow-up (2027-01-01). The entry check made some wild battles reach the first menu one frame (two VBlank `Random()` calls) later than retail 1.1. `AbilityBattleEffects` reads two party species before it looks at any Ability, about 18 scanlines, in a frame where retail had 10 to spare. `TryCureStatusInScript` now calls it only when `HasCurableStatus` finds a Pokémon with a condition its own Ability removes. That function must stay in step with `ABILITYEFFECT_IMMUNITY`. In mGBA, Definitive FireRed and LeafGreen then matched retail's frame and `Random()` counts up to the first menu in five cases each (`pass-par`, `roar-wild`, `ab-nocure-par`, `spikes-switch`, `tr-whirlwind-own`). All four retail builds still match, and the Ability Cure suites passed 240 of 240 runs on both versions. A battle where a cure does happen still takes the extra time. Not checked on hardware.

  The probe reuses `battle.py` and `battle_test.lua` from the Ability Cure battle follow-up, which must be in `tests/abilitycure`.

  ```powershell
  rtk proxy python tests/introframe/probe.py --abilitycure tests/abilitycure --romdir <roms> --mgba <private mGBA.exe> --workdir <new folder> --mode quiet-suite --games firered leafgreen --cases pass-par roar-wild ab-nocure-par spikes-switch tr-whirlwind-own --parity
  ```

  Completion check (2027-01-01). A probe log must end with exactly one `done|1`, directly after its `quiet` record (quiet modes) or `end|menu` record (trace mode). The 40 recorded quiet-suite and parity verdicts of `intro-frame\run-004` replay unchanged. Its 12 trace verdicts fail the check: breakpoints stayed set and each log continues for 32 to 103 main-loop iterations after `done|1`. `battle_test.lua` in the Ability Cure follow-up now stops that logging. A live trace-only run with the same ROMs, `intro-frame\run-007`, passed 12/12 with every log ending at `done|1` and a `step-trace.log` identical to `run-004`'s. Physical hardware, cable and wireless link, and Pal Park remain pending.

  Record validation (2027-01-01). The `quiet` record, and in trace mode the `end` record and every `vb`, `wait` and `mark` record, must have exactly the fields the Lua writes, each within the limits below. A PASS verdict is printed only after all of that, the conversion of the numbers the summary reads and, in trace mode, the search for a battle-start window. Earlier versions first let cut records through, then checked fields for digits only: a 5,000-digit `quiet` frame count printed PASS, raised a traceback and ended the batch, and a 5,000-digit trace outcome passed with exit 0. A bad log now gets one FAIL for its own case and variant, the diagnostic names the game, case, variant, line, record and field, the others are still judged and the exit status is 1. With `--parity` a case whose retail or Definitive log is unusable fails parity too. The `done|1` rule, the timing comparisons and the output for good logs are unchanged. The limits changed only `probe.py`, `controls.py` and this entry; no ROM or stub was built, mGBA was not started and no queue job was submitted. Reviewed by Codex on 2027-01-01.

  A number must be written as the Lua writes it (`0` or digits with no leading zero, sign, space or underscore) and be no longer than its limit before `int()` is called.

  | Record and field | Allowed | From |
  | --- | --- | --- |
  | `quiet` frames | 0..6000 | `probeRun` waits at most 6000 frames for the menu |
  | `quiet` `Random()` calls | 0..200000 | `advances()` searches that far, then logs -1 |
  | `quiet` last frame; `vb`, `wait`, `mark` frame | 0..4294967295 | `emu:currentFrame()`; mGBA 0.11's `frameCounter` returns `uint32_t` |
  | `vb`, `wait`, `mark` scanline | 0..227 | `VCOUNT`, 228 lines |
  | `end` outcome | 0..10, 128..131, then only 0 (next entry) | `B_OUTCOME_*`; a link run adds 128 to nothing, won, lost or drew |
  | `end` status, each of 12 party slots | 0..4095 | `STATUS1_*` bits up to the toxic counter |
  | `end` HP, each of 12 party slots | 0..714 | highest possible: base HP 255, level 100, 31 IVs, 252 EVs |
  | `wait` main and controller functions | 8 lowercase hex digits (unchanged) | `%08x` |

  Diagnostics, from the mixed-batch controls:

  ```text
  firered   pass-par           retail  INCOMPLETE line 7: malformed "quiet" record, field frames: 5000 characters starting '111111111111' is not a number in 0..6000
  firered   tr-whirlwind-own   def     INCOMPLETE line 2072: malformed "end" record, field player slot 1 HP: '715' is not a number in 0..714
  leafgreen pass-par           nocure  INCOMPLETE line 1343: malformed "wait" record, field scanline: '228' is not a number in 0..227
  ```

  | Check | FireRed | LeafGreen |
  | --- | --- | --- |
  | Ability Cure verdicts, wild (`run.py --replay`), `r3\run-008`/`run-010` and `intro-frame\run-005`/`run-006` | 64/64 | 64/64 |
  | Ability Cure verdicts, battle (`battle.py --replay`), `r3\run-009`/`run-011` and `intro-frame\run-005`/`run-006` | 176/176 | 176/176 |
  | Of the 480, identical to the queue record | 240/240 | 240/240 |
  | Quiet-suite and parity, `intro-frame\run-004`, output identical to `step-quiet-suite.log` | 20/20 | 20/20 |
  | Traces, `intro-frame\run-007`, output identical to `step-trace.log` | 6/6 | 6/6 |
  | `intro-frame\run-004` traces, rejected for records after `done\|1` | 6/6 | 6/6 |
  | Battle smoke, `intro-frame\run-008`, identical to queue | 4/4 | 4/4 |
  | `tests/introframe/controls.py` | 501/501 | 501/501 |
  | `tests/abilitycure/controls.py` | 87/87 | 87/87 |
  | `hardening\controls.py` (plus its one diagnosis check) | 78/78 | 78/78 |

  `reasons.py` again rejected all 6,876 completion and status roll edits and accepted the 20 recorded cure omissions. The 6,031 files of `r3\run-008` to `run-011`, `intro-frame\run-001` to `run-008` and `fireleaf-shared\e292a9818` hashed the same before and after.

  `tests/introframe/controls.py` damages retail, Definitive and `nocure` logs in turn. At that step it added 242 controls per game to the earlier 259: for each of the 31 numeric trace fields and 3 quiet counters, one past the limit and 5,000 digits (the two reported edits among them); text `int()` would accept; the gaps in the outcome values; largest, zero and other in-range values, which then passed (a nonzero outcome now fails, next entry); and a second mixed batch per mode whose first judged log is bad. Each damaged log must get exactly one verdict, FAIL. The `probe.py` from before the limits fails 236 of the 501 per game: it passed 198 of the damaged logs, rejected 36 with a traceback or without naming the field, and failed both new batches.

  Replay from this checkout. `<new folder>` must not exist and must be outside the archives:

  ```powershell
  rtk proxy python -I -B tests\introframe\controls.py --quiet C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\intro-frame\run-004\quiet-suite --trace C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\intro-frame\run-007\trace --out <new folder>
  ```

  Replay from the `fireleaf-abilitycure-followup` checkout (the `hardening` scripts are git-ignored there): the 480 verdicts; the quiet, trace and smoke checks; the earlier controls; the rejection reasons; and the wild controls for each game.

  ```powershell
  rtk proxy python -I -B build\abilitycure-followup\hardening\rejudge.py <new folder>
  ```

  ```powershell
  rtk proxy python -I -B build\abilitycure-followup\hardening\sidechecks.py <new folder>
  ```

  ```powershell
  rtk proxy python -I -B build\abilitycure-followup\hardening\controls.py <new folder>
  ```

  ```powershell
  rtk proxy python -I -B build\abilitycure-followup\hardening\reasons.py
  ```

  ```powershell
  rtk proxy python -I -B tests\abilitycure\controls.py --logs C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\r3\run-008\work --romdir C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fireleaf-shared\e292a9818\roms --roms pokefirered_rev1 pokefireleafdefinitive_firered --out <new folder>
  ```

  ```powershell
  rtk proxy python -I -B tests\abilitycure\controls.py --logs C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\r3\run-010\work --romdir C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fireleaf-shared\e292a9818\roms --roms pokeleafgreen_rev1 pokefireleafdefinitive_leafgreen --out <new folder>
  ```

  Limits: a wrong number that stays within its range still passes, including one that lost a digit; the trace outcome is the exception (next entry). Record kinds the summary does not use (`msg`, `rand` and the rest) are not checked. The probe has not been run in mGBA since these edits. Physical hardware, Game Link Cable, Wireless Adapter, linked battles and Pal Park remain pending.

  First-menu outcome (2027-01-01). A trace that ends at the first menu must now record `end|menu|0|…`. The range check alone accepted any outcome the game can store, so a log saying the player had already run (4) passed. The syntax, length and range checks are unchanged and run first; a nonzero outcome that survives them gets one FAIL for its case and variant:

  ```text
  firered   pass-par           retail  INCOMPLETE line 1309: "end" record, field outcome: 4 at the first menu, wanted 0
  ```

  Only `probe.py`, `controls.py` and this checklist changed. The checks were offline: no ROM or stub was built, mGBA was not started and no queue job was submitted. Reviewed by Codex on 2027-01-01.

  | Check | FireRed | LeafGreen |
  | --- | --- | --- |
  | `tests/introframe/controls.py` | 543/543 | 543/543 |
  | Of those, outcomes 1..10 and 128..131 on retail, Definitive and `nocure` | 42/42 | 42/42 |
  | The same controls against the `probe.py` from before this check | 500/543 | 500/543 |
  | Ability Cure verdicts replayed, identical to the queue record | 240/240 | 240/240 |
  | Quiet-suite and parity, `intro-frame\run-004`, output identical to `step-quiet-suite.log` | 20/20 | 20/20 |
  | Traces, `intro-frame\run-007`, output identical to `step-trace.log` | 6/6 | 6/6 |
  | `intro-frame\run-004` traces, rejected for records after `done\|1` | 6/6 | 6/6 |
  | Battle smoke, `intro-frame\run-008`, identical to queue | 4/4 | 4/4 |

  Each game's controls include all six saved traces passing unchanged with outcome 0, and a mixed batch with a bad outcome in every variant of both games plus one log whose out-of-range scanline is reported ahead of its outcome 4. The older boundary controls no longer treat 10, 128 or the largest outcome (131) as valid; the other boundary and oversized-field controls are unchanged. The 43 controls per game that the earlier `probe.py` fails are the 42 outcomes and that batch. The 6,031 archive files listed above hashed the same before and after.

  The controls, from this checkout:

  ```powershell
  rtk proxy python -I -B tests\introframe\controls.py --quiet C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\intro-frame\run-004\quiet-suite --trace C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\intro-frame\run-007\trace --out <new folder>
  ```

  The 480 verdicts, then the quiet, trace and smoke checks, from the `fireleaf-abilitycure-followup` checkout:

  ```powershell
  rtk proxy python -I -B build\abilitycure-followup\hardening\rejudge.py <new folder>
  ```

  ```powershell
  rtk proxy python -I -B build\abilitycure-followup\hardening\sidechecks.py <new folder>
  ```

  Physical hardware, Game Link Cable, Wireless Adapter, linked battles and Pal Park remain pending.

  Follow-up gameplay fix, Ability Cure regression and intro timing follow-up reviewed by Codex on 2027-01-01. Physical hardware, cable and wireless link, linked battles and Pal Park remain pending.

- [x] **Multi-strike contact status** — Keep a contact Ability's status from leaking to the defender after a multi-hit move. **Reviewed 2026-12-27.**

  Cause: Static, Flame Body, Poison Point and Effect Spore put their status in `gBattleCommunication[MOVE_EFFECT_BYTE]` with `MOVE_EFFECT_AFFECTS_USER` and run `seteffectsecondary`. `SetMoveEffect` removes the "affects user" bit but leaves the status in the byte. A single-hit move runs its own `seteffectwithchance` before the contact Ability, so nothing reads the leftover. A multi-hit move runs move end, including contact Abilities, after every hit and `seteffectwithchance` after the loop (`BattleScript_MultiHitEnd`, `BattleScript_TripleKickEnd`). A later hit overwrites the byte, but after the last hit the leftover is read with no "affects user" bit, so it targets the defender. That command rolls `Random() % 100 <= chance`, which passes 1 time in 100 even for a move with 0% chance, so the glitch is rare. The last hit need not be the move's last planned hit: if Effect Spore puts the attacker to sleep, the loop ends early with the byte still set.

  Change (`EARTHBROWN` only, skipped when `BATTLE_TYPE_LINK` is set): in `Cmd_moveend` (`src/battle_script_commands.c`), at `MOVEEND_IMMUNITY_ABILITIES`, the state right after contact Abilities, a multi-hit move (`gMultiHitCounter != 0`) restores the byte from `gBattleScripting.multihitMoveEffect`. That is the value the loop itself copies before each hit: 0, or Twineedle's poison. No script, script timing, save, link packet or Pokémon data changes, and no `Random()` call is added. When the glitch would have fired, its message is gone and, for sleep, so is the `Random()` call for the defender's sleep turns.

  Also changed: `tests/multistrike/run.py`, `tests/multistrike/multistrike_test.lua` (new, using the stub from `tests/roamer/`), and a note in the [compatibility guide](earthbrown-compatibility.md).

  Exact reproduction: a level 30 Rattata uses Double Kick on a wild level 40 Pikachu (Static) that only knows Splash. Static's roll fails on hit 1 and passes on hit 2, and the final effect roll returns 0. Rattata is paralyzed by Static, then Pikachu is paralyzed too. Each case starts a new game with no save file. Setup calls game functions; the move runs from the ordinary battle menus. `gRngValue` is `0x5EED0001` before the Pokémon are created and `0x1234ABCD` before the battle starts. A breakpoint on `Random` then writes the seed for a chosen result, by calling function, during the player's move: no critical hit, full damage, accuracy passes, five hits for Fury Swipes, and the listed Ability and effect rolls. The handlers are not modified.

  Evidence (2026-12-27, mGBA 0.11.0): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. EarthBrown SHA-1 `eb7d17d5fca25533fa70b34df5fca766323d8470`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`; pre-fix EarthBrown `ad96908418a076d2a3fd49a40beb0b423cfb642c` (`.gba` and `.elf` in `build/multistrike-test/prefix/`). Stock passed 14 of 14 cases and fixed EarthBrown 14 of 14. The pre-fix build passed 10 and failed the 4 leak cases, so the command exits with code 1.

  ```powershell
  rtk proxy python tests/multistrike/run.py --roms pokefirered_rev1 build/multistrike-test/prefix/pokeearthbrown pokeearthbrown
  ```

  Status is attacker / defender as the player's move finishes (`HandleAction_ActionFinished`). PAR is paralysis, SLP sleep, PSN poison.

  | Case | Hits | FireRed 1.1 (control) | Pre-fix EarthBrown | Fixed EarthBrown |
  | --- | --- | --- | --- | --- |
  | `double`: Double Kick, Static on the last hit | 2 | PAR / PAR | Fail: PAR / PAR | PAR / none |
  | `fury`: Fury Swipes, same | 5 | PAR / PAR | Fail: PAR / PAR | PAR / none |
  | `triple`: Triple Kick, same | 3 | PAR / PAR | Fail: PAR / PAR | PAR / none |
  | `spore-sleep`: Effect Spore sleeps the attacker on hit 1 | 1 | SLP / SLP | Fail: SLP / SLP | SLP / none |
  | `double-first`: Static on the first hit only | 2 | PAR / none | Pass | PAR / none |
  | `single`: Tackle, Static | 1 | PAR / none | Pass | PAR / none |
  | `no-static`: Double Kick, Static fails twice | 2 | none / none | Pass | none / none |
  | `synchronize`: Umbreon, so Synchronize returns the paralysis (final roll fails) | 2 | PAR / PAR | Pass | PAR / PAR |
  | `twineedle`: the move's own poison | 2 | none / PSN | Pass | none / PSN |
  | `link-double`, `link-fury` | 2, 5 | PAR / PAR | Pass | PAR / PAR |
  | `link-spore-sleep` | 1 | SLP / SLP | Pass | SLP / SLP |
  | `link-single` | 1 | PAR / none | Pass | PAR / none |
  | `link-twineedle` | 2 | none / PSN | Pass | none / PSN |

  Every case checks the hit count, the "Hit N time(s)!" message, the Ability message where one is expected, that the battle reaches its next action menu, and that the player can run. Against stock, the fixed build matched the HP at every hit and after the move. Its `Random()` callers during the move and its messages also matched, except that the four leak cases lack stock's one extra defender message (and `spore-sleep` its one sleep-turn `Random()` call).

  Link scope: the `link-*` cases set `BATTLE_TYPE_LINK` in a local mGBA battle only while the player's move runs its move-end and effect commands, and clear it before controller commands. They match stock in status, hit count, HP, messages, the pending effect byte and the `Random()` callers over the whole battle, so the retail leak is still there in link battles. No two-console battle was run.

  Untested:

  - [ ] Two-console cable and Wireless Adapter battles, including Union Room.
  - [ ] Physical hardware.
  - [x] Flame Body and Poison Point, and Effect Spore's poison and paralysis. Tested in the FireLeaf follow-up below; EarthBrown coverage remains source inspection only.
  - [x] The opposing Pokémon attacking, doubles, trainer battles, and multi-hit moves called by Metronome or Sleep Talk. Tested in the FireLeaf follow-up below; actual linked Multi Battles remain pending.

  The other regression suites were outside this focused run.

  Independent Codex review confirmed that the link guard precedes the effect-byte write. A fresh mGBA run passed all 14 cases on fixed EarthBrown and stock FireRed 1.1, including all five link-flagged cases. The archived pre-fix ROM reproduced all four targeted leaks. The Double Kick screenshots show that the attacker still receives Static's paralysis and that the defender's PAR icon is gone on the fixed ROM. `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`.

  **FireLeaf Definitive follow-up (2026-12-31, reviewed).** FireLeaf at `e292a981` has the fix under `FIRELEAF_DEFINITIVE`, and no gameplay code changed here. `tests/multistrike/run.py` and `multistrike_test.lua` were rewritten to compare retail FireRed and LeafGreen 1.1 with both Definitive builds, and `test_run.py` was added. The evidence above is EarthBrown's and is not counted here; its command and pre-fix ROM belong to the earlier harness. No pre-fix FireLeaf ROM was built, so retail 1.1 is the control that shows the bug.

  Contact matrix (`fl1\run-001`): mGBA 0.11.0, one process per ROM, 28 cases each, 112 of 112 passed. For retail, a pass means the expected retail result appeared, leak included.

  | ROM | Passed | ROM SHA-1 | ELF SHA-1 | Linked bytes |
  | --- | --- | --- | --- | --- |
  | `pokefirered_rev1` | 28/28 | `dd5945db9b930750cb39d00c84da8571feebf417` | `4041a9a0a485d0ccfa11809408f111891c619de8` | 15,403,808 |
  | `pokefireleafdefinitive_firered` | 28/28 | `191b37030d2f436337865d1fbb7f9cb291425498` | `1f47bda38bde7451cdd8c85b697d8cc5d9c32ec3` | 15,403,808 |
  | `pokeleafgreen_rev1` | 28/28 | `7862c67bdecbe21d1d69ce082ce34327e1c6ed5e` | `20d433a4941f3f620345fde5524ab825e8b0eddd` | 15,404,564 |
  | `pokefireleafdefinitive_leafgreen` | 28/28 | `2cdba92f773c7d051a46b1f738b365c2a300d404` | `21574d35d32fa4c1689c11d68429ecb6034fae08` | 15,404,564 |

  Every image is 16,777,216 bytes. The pairs come from the shared build of clean `e292a981`, whose `compare_firered_rev1` and `compare_leafgreen_rev1` steps passed.

  Status is attacker / defender (the Ability holder) after the move. FireRed and LeafGreen agree.

  | Case | Hits | Retail 1.1 | Definitive |
  | --- | --- | --- | --- |
  | `double`, `fury`, `triple`: Static on the last hit | 2, 5, 3 | PAR / PAR | PAR / none |
  | `spore-sleep`: Effect Spore sleeps the attacker on hit 1 | 1 | SLP / SLP | SLP / none |
  | `double-first`, `single` | 2, 1 | PAR / none | PAR / none |
  | `no-static` | 2 | none / none | none / none |
  | `synchronize` | 2 | PAR / PAR | PAR / PAR |
  | `twineedle`: the move's own poison | 2 | none / PSN | none / PSN |
  | `flame-natural`: Magmar; a Fire type cannot be burned | 2 | BRN / none | BRN / none |
  | `flame-swap`: Skill Swap gives Pikachu Flame Body, then Rattata switches in | 2 | BRN / BRN | BRN / none |
  | `poison-final`: Seadra's Poison Point | 2 | PSN / PSN | PSN / none |
  | `spore-poison`: Shroomish's Effect Spore | 2 | PSN / PSN | PSN / none |
  | `spore-para` | 2 | PAR / PAR | PAR / none |
  | `flame-none`, `poison-none`, `spore-none`: no activation | 2 | none / none | none / none |
  | `foe-attack`: wild Rattata (battler 1) hits the player's Seadra (0) | 2 | PSN / PSN | PSN / none |
  | `trainer-double`: player's Rattata (battler 2) hits Seadra (3) | 2 | PSN / PSN | PSN / none |
  | `trainer-double-foe`: foe's Rattata (battler 1) hits the player's Shroomish (2) | 2 | PAR / PAR | PAR / none |
  | `metronome`: Clefairy's Metronome calls Double Kick on Shroomish | 2 | PAR / PAR | PAR / none |
  | `sleeptalk`: sleeping Rattata's Sleep Talk calls Fury Swipes on Seadra | 5 | SLP / PSN | SLP / none |
  | `link-double`, `link-fury` | 2, 5 | PAR / PAR | PAR / PAR |
  | `link-spore-sleep` | 1 | SLP / SLP | SLP / SLP |
  | `link-single` | 1 | PAR / none | PAR / none |
  | `link-twineedle` | 2 | none / PSN | none / PSN |
  | `link-poison-final` | 2 | PSN / PSN | PSN / PSN |

  The partners in both trainer battles keep their status. `flame-natural` differs only in the pending effect byte at the final effect command (3 on retail, 0 on Definitive). `sleeptalk` can only show the defender leak, because the sleeping attacker cannot also be poisoned; its Poison Point activation is recorded without a message. The called moves are recorded as selected Metronome (118), resolved Double Kick (24), and selected Sleep Talk (214), resolved Fury Swipes (154), with attacker 0 and target 1. Both picks pass the normal checks: Double Kick is not on Metronome's forbidden list, and Fury Swipes is not one Sleep Talk refuses.

  Each case records the status, HP, species and Ability of all four battlers, each hit, the Ability activation, the messages and the game-logic `Random()` callers, and continues to the next action menu (wild battles then run away). Definitive matches retail in the state before the move, every hit and the HP afterwards. In the 13 cases where retail's status reaches the defender, Definitive has one message fewer, and in `spore-sleep` also lacks the one `Random()` call for the defender's sleep turns. In all other cases, its `Random()` callers and messages match retail.

  Fixture writes, and nothing else: `gRngValue` before the Pokémon are made (`0x5EED0001`) and before the battle (`0x1234ABCD`); `gRngValue` on entry to `Random()` to force no critical hit, full damage, accuracy, five-hit rolls, the Ability and effect rolls, the Metronome and Sleep Talk picks and the trainer AI's target in `trainer-double-foe`; the attacker's sleep counter for `sleeptalk`; the Twins' trainer entry in the emulator's ROM copy, pointed at a party in EWRAM; and `BATTLE_TYPE_LINK` in the `link-*` cases. The injected ranges (`0x0203FC00`, `0x0203FD00`, `0x0203FE00`) are above each ELF's EWRAM use.

  Offline, as first run: `test_run.py` passed 10 of 10 (made-up logs, plus the launcher's stall, cleanup and settings restore), and replaying the unchanged archive passed 112 of 112 with 214 edited Definitive logs rejected. The tightened replay below supersedes it.

  The live run used `run.py` SHA-1 `8102a8216df29456e8fe16f6c3215a08003519b4`, which ends mGBA after 180 seconds without a new log line, and its offline step ran 9 tests. The limit was lowered to 120 seconds, with a tenth test, just after the run had started. That change only affects a stalled run; this one had none. `source.patch` holds the harness as run.

  **Tightened replay (2026-12-31, offline, reviewed).** No build, stub assembly or mGBA launch. The replay now:

  - requires all 28 cases once each on all four ROMs, checked against the tracked case definitions and the run's `plan.json`, and rejects shortened, repeated or unknown lists and missing logs. A partial replay must name both `--roms` and `--scenarios`.
  - requires exactly one `started|1` before the first scenario and one `done|1` after the last.
  - checks the field count and numeric fields of each record, names the ROM, case, record and line of a malformed one, keeps judging the other cases and exits nonzero without a traceback. When a retail result is unusable, the Definitive comparison is reported as not run.

  Replaying `fl1\run-001\work` passed 112 of 112: 28 on each ROM. Each game has 13 retail leaks that Definitive suppresses: `double`, `fury`, `triple`, `spore-sleep`, `flame-swap`, `poison-final`, `spore-poison`, `spore-para`, `foe-attack`, `trainer-double`, `trainer-double-foe`, `metronome` and `sleeptalk`. All 214 edited Definitive logs were rejected for the intended reason (42 status moved onto the defender, 56 battlers swapped, 4 without the called-move record, 56 without the after record, 56 without the done marker). The unchanged archive passed and all 45 altered copies of it were rejected for the intended reason. They cover shortened, repeated and unknown inventories, missing logs, missing or late `started|1`, `done|0`, early and repeated `done|1`, a non-numeric `hit` field and a truncated record, for both games. `test_run.py` passed 21 of 21. The original `run-001` and `replay-001` files (367) have the same SHA-256 before and after.

  **Knockout, Substitute and Multi guard cases (2026-12-31, verified in `fl1\run-003`, reviewed).** Expected results were set from the source and retail behavior before the first run. Status is attacker / Ability holder.

  | Case | What happens | Retail 1.1 | Definitive | Byte at final effect command (retail, Definitive) |
  | --- | --- | --- | --- | --- |
  | `ko-defender` | Double Kick; holder HP 20, 7, 0. Static passes on the knockout strike | PAR / none (fainted) | PAR / none (fainted) | 5, 0 |
  | `roughskin-ko-early` | Fury Swipes; Rough Skin takes the attacker 9, 6, 3, 0, ending the move after 3 of 5 strikes, with no "Hit N" message | none / none | none / none | 0, 0 |
  | `roughskin-ko-last` | Double Kick; attacker 6, 3, 0 on the last strike; "Hit 2 times!" still prints | none / none | none / none | 0, 0 |
  | `sub-holds` | Double Kick into Electabuzz's Substitute (27, 20, 13); holder HP stays 81, no Ability roll | none / none | none / none | 0, 0 |
  | `sub-holds-open` | Control: same holder and move, no Substitute; holder 108, 101, 94; Static activates | PAR / PAR | PAR / none | 5, 0 |
  | `sub-breaks` | Fury Swipes; Substitute 20, 8, broken on strike 2; holder 61, 49, 37, 25 on strikes 3 to 5; Static rolls on those three and passes on the last | PAR / PAR | PAR / none | 5, 0 |
  | `multi-double` | Rattata (battler 2) hits Seadra (3), Poison Point | PSN / PSN | PSN / PSN | 2, 2 |
  | `multi-double-foe` | Foe Rattata (1) hits the player's Shroomish (2), Effect Spore | PAR / PAR | PAR / PAR | 5, 5 |

  What each group shows:

  - **Status fix:** `sub-holds-open` and `sub-breaks` leak on retail and not on Definitive. A fainted holder refuses a status, so its empty status proves nothing in `ko-defender`; the evidence there is the byte (5 on retail, 0 on Definitive) and retail's extra effect call, which Definitive does not make. Definitive otherwise matches retail's status, messages and `Random()` callers. The final effect command runs before the holder's faint sequence.
  - **Safe termination only:** Rough Skin sets no effect byte, so the `roughskin-ko-*` cases say nothing about the fix. They check the contact damage, 0 HP, no further strike, the faint, the replacement, and that the battle continues until the player runs. Both builds match.
  - **Local link guard:** the `multi-*` cases reach move end and the final effect command with battle flags `DOUBLE | LINK | MULTI` (`0x43`). Definitive keeps retail's leak, byte, status, partner status and `Random()` callers. The fixture sets `LINK` and `MULTI` on entry to `Cmd_moveend` and `Cmd_seteffectwithchance` while no controller command is pending, and clears them on entry to `PrepareBufferDataTransfer`, `Cmd_critcalc` and `HandleAction_ActionFinished`. This is not a Multi Battle or a link battle.

  Further fixture writes in these cases: the party HP word of the holder (`ko-defender`) or attacker (`roughskin-ko-*`) before the battle.

  | ROM | Expected | `run-002` | `run-003` | Offline replay of `run-003` |
  | --- | --- | --- | --- | --- |
  | `pokefirered_rev1` | 8 | 5 | 8 | 8 |
  | `pokefireleafdefinitive_firered` | 8 | 5 | 8 | 8 |
  | `pokeleafgreen_rev1` | 8 | 5 | 8 | 8 |
  | `pokefireleafdefinitive_leafgreen` | 8 | 5 | 8 | 8 |

  Both runs used the shared ROM and ELF pairs in the table above. `run-002` passed only 20 of 32 (5 of 8 per ROM) and is kept as a failed run. Both causes were in the harness. The judge expected the fainted attacker's 0 HP in the after record, but the replacement is already in by then. An extra setup call in `sub-breaks` shifted the RNG, so the Substitute broke later and Static never activated. The judge and that fixture were corrected, the expected statuses and totals were not changed, and no gameplay defect was found. The replay of `run-003` rejected all 188 edited Definitive logs for the intended reason, among them removed or contradicted knockout, Substitute and guard records, and all 45 altered archives. `run-003` used `run.py` SHA-1 `f97bb63010b43ca2d54d9f811cbde5424e32cb90` and `multistrike_test.lua` `44a6eb44b67d66f726c220fc883f4fbb772a94df`.

  From the worktree (`--workdir` and `--controls-out` must be new or empty):

  ```powershell
  $queue = '..\poke-earthbrown-master\build\earthbrown-regression-queue\archive'
  rtk proxy python -B tests/multistrike/test_run.py
  rtk proxy python -B tests/multistrike/run.py --preflight --matrix followup --rom-dir $queue\fireleaf-shared\e292a9818\roms
  rtk proxy python -B tests/multistrike/run.py --rom-dir $queue\fireleaf-shared\e292a9818\roms --workdir build\multistrike-followup\rerun --timeout 900
  rtk proxy python -B tests/multistrike/run.py --matrix followup --rom-dir $queue\fireleaf-shared\e292a9818\roms --workdir build\multistrike-followup\rerun-followup --timeout 600
  rtk proxy python -B tests/multistrike/run.py --replay $queue\fl1\run-001\work --controls-out build\multistrike-followup\controls
  rtk proxy python -B tests/multistrike/run.py --matrix followup --replay $queue\fl1\run-003\work --controls-out build\multistrike-followup\controls-followup
  ```

  The two `--rom-dir` runs without `--preflight` start mGBA, so take the shared queue slot first. A replay reads the queue's `plan.json` beside the `work` folder; name another with `--plan`. Evidence is under that `archive` folder: `fl1\run-001`, `run-002` and `run-003` (plan, result, `source.patch`, and `work\` with the manifest, expectations, logs and screenshots), `fl1\replay-001`, and `fl1\replay-002` (follow-up `replay.log` and `controls\`, `contact\` for the 112-case replay, `test_run.log`). SHA-256:

  - `fl1\run-001\work\manifest.json` (records each run log's hash): `a9029defdd3dd1a92ce7a9820b0e5c8659ce2fe3b3e5c50c06320ff251c3fc3e`
  - `fl1\run-001\result.json`: `1644a328b2255e92f81f50c28d2eff1cf6692c515be432f38832ab9afc1d9ec5`
  - `fl1\run-001\source.patch`: `92063ca89026537a787b54434012f498ca140dac631490c3aec01ab0ea48b404`
  - `fl1\replay-001\replay.log`: `c3c994168970ca6074e622c888ad9ab9dd28d7b0cd058c363d819c0bd088353e`
  - `fl1\run-002\result.json`: `31d398307f975a80dcdb2989de63ae620e2b80eea47c1cc5ee0a27fda5cecf6d`
  - `fl1\run-003\work\manifest.json`: `2619736644dfa52f1d511551282d288d266152f7774a059e5c4135d9ac856a4c`
  - `fl1\run-003\result.json`: `cede1d60de40406cc44144b3a3716f486dd8ad93fd958c04b527dc5325d8d5bb`
  - `fl1\run-003\source.patch`: `82837af4f13bfe39447c29d583a753b17620dce728baa8c2e9b329890ca8c36f`
  - `fl1\replay-002\replay.log`: `e909bf139e5913c6b0e273ef0f42f4be12e8a300421371ad8a6af42b1035d1c9`
  - `fl1\replay-002\contact\replay.log`: `401a31da252eb7e0260c2f55d10ba3a9c8d9113033df49fff30f450234b8f306`
  - `fl1\replay-002\test_run.log`: `bdd6cf7d57788cd42e7f93d8282a1409d313af425c4b19633e15053aa6883033`

  **Knockout order and pinned evidence (2026-12-31, offline, reviewed).** No build, stub assembly, mGBA launch or queue slot, and no new ROM evidence. Only `run.py`, `test_run.py`, the new `fl1-archive.sha256` and `.gitattributes` in `tests/multistrike/`, and this entry changed.

  The judge now keeps each record's line in the raw log and checks the sequence:

  - `ko-defender`: every strike and the final effect command come before the defender's faint record, whose strike and final effect command counts (2 and 1) must equal the records before it. The after record and `end|1` follow.
  - `roughskin-ko-early` and `roughskin-ko-last`: as observed in both games and builds, the attacker faints after the last contact damage and before the final effect command (counts 3 and 0, and 2 and 0). The replacement is recorded with the next action menu, after the after record, as a Snorlax with the positive HP that menu shows.

  A replay is now verified unless `--unpinned` is given. Before judging, the plan, manifest, expectations, four logs, four function tables, the work folder's eight ROM and ELF copies and the eight shared files must match the tracked list by run, game and build (27 files per matrix; contact is `run-001`, follow-up is `run-003`, and `run-002` is not pinned). Any mismatch rejects the replay with nothing judged. `--unpinned` replays fresh output and labels it as not archived evidence.

  - List: `tests/multistrike/fl1-archive.sha256`, 46 entries, SHA-256 `eb38d701834e4b71ccf38db4f1eee81a05b186ea8cf708e89f106f5ff22bd892`, which `run.py` pins. `-text` in `tests/multistrike/.gitattributes` keeps its bytes; a checkout through a temporary index with `core.autocrlf=true` gave the same hash. `--checksums` names another copy.
  - Checked before pinning: every file of `run-001`, `run-002` and `run-003` matched the coordinator's `archive\coordinator\fl1-run-00N.sha256.json` (152, 72 and 72 files); manifests matched `result.json`; logs and ROM and ELF files matched the manifests and the shared `result.json`; and each function table equalled `arm-none-eabi-nm` of its shared ELF.

  | ROM | Contact (`run-001`) | Follow-up (`run-003`) |
  | --- | --- | --- |
  | `pokefirered_rev1` | 28/28 | 8/8 |
  | `pokefireleafdefinitive_firered` | 28/28 | 8/8 |
  | `pokeleafgreen_rev1` | 28/28 | 8/8 |
  | `pokefireleafdefinitive_leafgreen` | 28/28 | 8/8 |
  | Total | 112/112 | 32/32 |

  | Control | Contact | Follow-up | Diagnostic |
  | --- | --- | --- | --- |
  | Edited Definitive logs (gameplay judge) | 214/214 | 188/188 | the intended judge tag |
  | Damaged archives (gameplay judge) | 45/45 | 45/45 | the intended archive or verdict reason |
  | Moved records, retail and Definitive, both games | none | 12/12 | `[ko-order]` or `[replacement-order]` |
  | Identity | 99/99 | 99/99 | `archive identity:`, or the list refused |

  - Each moved-record control changes only the order, records the new log hash and runs an `--unpinned` replay, so the checksum list cannot hide the judge: exit 1, the edited case alone fails and the other 31 verdicts pass. For example, `[ko-order] the defender's faint (line 54) does not follow the final effect command (line 55)` and `[replacement-order] the replacement (line 91) does not follow the measured attack (line 92)`.
  - Identity controls: 36 swaps (FireRed with LeafGreen and retail with Definitive, exchanged and each way, as the log alone, as log, function table and recomputed manifest hash, and as the ROM and ELF pair), each of the 27 files missing and altered, the other run's manifest and four logs, and four bad checksum lists (made from swapped files, one line removed, CRLF endings, missing). They change the bytes or digests read and call the replay's own checks. As a one-off check with an untracked script, real files were also swapped in a copy of `run-003` (FireRed with LeafGreen logs, tables and hashes; retail with Definitive FireRed the same way; and the two retail ROM copies): the command exited 1 each time.
  - `test_run.py` passed 30 of 30: the 21 earlier tests, now replaying their made-up archives with `--unpinned` and with records in the script's order, and 9 for order, HP, verification, labelling and the tracked list.

  ```powershell
  $queue = '..\poke-earthbrown-master\build\earthbrown-regression-queue\archive'
  rtk proxy python -B tests/multistrike/test_run.py
  rtk proxy python -B tests/multistrike/run.py --replay $queue\fl1\run-001\work --controls-out build\multistrike-followup\tightened-replay\controls-contact
  rtk proxy python -B tests/multistrike/run.py --matrix followup --replay $queue\fl1\run-003\work --controls-out build\multistrike-followup\tightened-replay\controls-followup
  rtk proxy git diff --check
  ```

  The output of these runs is in `build\multistrike-followup\tightened-replay\` (`test_run.log`, `replay-contact.log`, `replay-followup.log` and the edited files), which Git ignores. Name new `--controls-out` folders to run them again.

  Still open on FireLeaf:

  - [ ] Two-console Game Link Cable and Wireless Adapter battles, including Union Room. The `link-*` and `multi-*` cases cover the guard locally only.
  - [ ] Actual Multi Battles.
  - [ ] Physical hardware and Pal Park.

- [x] **Disobedience side effects** — Clear the selected move's pending effect and damage modifiers when a disobedient Pokémon uses another move. **Reviewed 2026-12-27.**

  Root cause: a move script can set things up before `attackcanceler`, and `attackcanceler` is where `IsMonDisobedient` runs. In its random-move branch (`src/battle_util.c`), the script jumps to `BattleScript_IgnoresAndUsesRandomMove` and then `jumptocalledmove`, which starts the replacement's script. That script sets only what its own move needs, so anything else the selected move set is still pending:

  | Left pending | Set before the check by, for example | Read by the replacement at |
  | --- | --- | --- |
  | `MOVE_EFFECT_BYTE` | `setmoveeffect`: Overheat, Superpower, recoil, Poison Sting | `seteffectwithchance` |
  | `gBattleScripting.dmgMultiplier` | Facade, Surf, Gust, Stomp, Revenge, SmellingSalt, Weather Ball | damage calculation |
  | `gDynamicBasePower` | Flail, Eruption | damage calculation |
  | `gBattleStruct->dynamicMoveType` | Weather Ball | damage and type calculation |
  | `HITMARKER_IGNORE_ON_AIR` | Gust, Twister, Thunder, Sky Uppercut | accuracy check |
  | `HITMARKER_IGNORE_UNDERWATER` | Surf, Whirlpool | accuracy check |

  `HITMARKER_IGNORE_UNDERGROUND` is only set after the check, so it cannot carry over. Effects marked `MOVE_EFFECT_CERTAIN` always apply; other side effects roll with the replacement's chance, which for Tackle's 0% still passes 1 time in 100. A replacement that sets the same item overwrites it, except that Eruption keeps a power already set.

  The other disobedience branches do not run a replacement. Loafing, hitting itself and ignoring orders while asleep end the action, and `HandleAction_ActionFinished` or the next action resets this state. Falling asleep sets its own effect first.

  Change (`EARTHBROWN` only): the random-move branch of `IsMonDisobedient` resets all six before returning: the effect byte, power and type to 0, the multiplier to 1, and both markers off. The replacement's script then sets its own. The function's existing `BATTLE_TYPE_LINK | BATTLE_TYPE_POKEDUDE` return comes first, so no new write can happen in a link battle. In the compiled function the mask test and branch are at `0x801d518`–`0x801d522`, and the new stores start at `0x801d6ea`. No save, ROM header, link packet or Pokémon data changes. Damage, hits and `Random()` calls after the redirect now follow the replacement alone.

  Also changed: `tests/disobedience/run.py` and `tests/disobedience/disobedience_test.lua` (new, using the stub from `tests/roamer/`), and a note in the [compatibility guide](earthbrown-compatibility.md).

  Exact reproduction: a level 30 Rattata with another Trainer's name (so it obeys like a traded Pokémon, with no badges) selects Overheat in slot 0; slot 1 holds Tackle. The foe is a level 40 Pidgey that only knows Splash. The obedience rolls return 255 (disobey), 0 (use another move) and 1 (slot 1). Rattata ignores orders, uses Tackle, and its Sp. Atk drops two stages. Each case starts a new game with no save file. Setup calls game functions; the move is selected from the ordinary battle menu. `gRngValue` is `0x5EED0001` before the Pokémon are created and `0x1234ABCD` before the battle starts. A breakpoint on `Random` then writes the seed for a chosen result, by calling function, during the player's move: the obedience rolls, no critical hit, full damage, accuracy passes, and an effect roll of 0. The handlers are not modified. The roll values are documented at the top of the Lua script.

  Weather and out-of-reach cases use a level 40 Persian foe, which is faster and uses Rain Dance, Fly or Dive first. Facade cases start with Rattata poisoned.

  Evidence (2026-12-27, mGBA 0.11.0): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. EarthBrown SHA-1 `16d5c065e431f99c188940ad155a0647bbc3fab0`; FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`; pre-fix EarthBrown `eb7d17d5fca25533fa70b34df5fca766323d8470` (`.gba` and `.elf` in `build/disobedience-test/prefix/`). All 31 cases passed on all three ROMs, where a pass for stock and pre-fix means the leak appears in the ten leak cases. The `gust-tackle` case was also run against the intermediate build that cleared only the effect byte (SHA-1 `810336de69d3349c477ca53e4a0549ff42a88567`): it failed, with Tackle hitting the flying foe.

  ```powershell
  rtk proxy python tests/disobedience/run.py
  ```

  Results are read as the player's move finishes (`HandleAction_ActionFinished`).

  Leak cases. Each has a `ref-*` case that selects Splash, which leaves nothing pending, and reaches the same replacement.

  | Case: selected → action taken | FireRed 1.1 and pre-fix EarthBrown | Fixed EarthBrown (same as its `ref-*` case) |
  | --- | --- | --- |
  | `overheat-tackle`: Overheat → Tackle | attacker Sp. Atk −2 | no change |
  | `superpower-tackle`: Superpower → Tackle | attacker Attack −1, Defense −1 | no change |
  | `doubleedge-tackle`: Double-Edge → Tackle | attacker takes recoil | no recoil |
  | `poisonsting-tackle`: Poison Sting → Tackle | foe poisoned (effect roll forced to 0) | no status |
  | `flail-tackle`: Flail → Tackle | 13 damage, Flail's power | 21 damage |
  | `flail-eruption`: Flail → Eruption | 5 damage, Flail's power | 28 damage |
  | `facade-tackle`: Facade while poisoned → Tackle | 39 damage, doubled | 19 damage |
  | `gust-tackle`: Gust at a flying foe → Tackle | hits for 30 | misses |
  | `surf-tackle`: Surf at a diving foe → Tackle | hits for 30 | misses |
  | `weatherball-tackle`: Weather Ball in rain → Tackle | 12 damage, as a doubled Water move | 15 damage |

  Controls, identical on all three ROMs:

  | Case | Outcome |
  | --- | --- |
  | `obey-overheat`, `obey-poisonsting`, `obey-gust` | the selected move runs with its effect; Gust hits the flying foe |
  | `replace-superpower`, `replace-ember` | the replacement applies its own stat drops or burn |
  | `replace-flail`, `replace-facade`, `replace-gust`, `replace-weatherball` | the replacement keeps its own power, doubling, type and reach |
  | `loaf`, `self-hit`, `nap` | loafs, hurts itself or falls asleep; no other change |
  | `link-overheat`, `link-poisonsting`, `link-gust` | with the link flag set it obeys and uses the selected move |

  Every case checks the move announced and the foe's HP, every stat stage and status listed, both menus, and that the player can run. In each leak case the fixed build matched stock's `ref-*` run in state after the move (apart from the unused move's PP), state at both menus, messages and `Random()` callers over the whole battle, and stock's leak run differed from that reference. In the other cases it matched stock's state, messages and `Random()` callers over the whole battle; only the pending values at the redirect differ. The pre-fix build matched stock in every case.

  Link scope: the `link-*` cases set `BATTLE_TYPE_LINK` at entry to `IsMonDisobedient`, with the disobeying rolls still armed, and clear it before the next controller command. The function returns without an obedience roll, as on stock. These are emulator flag checks; no two-console battle was run.

  Untested:

  - [ ] Two-console cable and Wireless Adapter battles, including Union Room.
  - [ ] Physical hardware.
  - [x] Stomp, Revenge, SmellingSalt, Twister, Thunder, Sky Uppercut and Whirlpool as the selected move. FireLeaf Definitive only, in the follow-up below; not run on EarthBrown.
  - [x] Ignoring orders while asleep with Snore or Sleep Talk selected. FireLeaf Definitive only, in the follow-up below; not run on EarthBrown.
  - [x] Doubles and trainer battles, and a replacement that is a two-turn, multi-hit or calling (Metronome) move. FireLeaf Definitive only, in the follow-up below; not run on EarthBrown.

  The other regression suites were outside this focused run.

  Independent Codex review rechecked all 93 archived mGBA logs against the harness assertions and verified the ROM hashes for each run. Fresh mGBA runs passed 18 cases per ROM, including the reference cases, the effect and damage modifier leaks, replacement effects, and the link flag controls for Overheat and Gust. Stock and pre-fix EarthBrown reproduced the expected leaks. The compiled link and Poké Dude guard returns before every new write. `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`.

  **FireLeaf follow-up (2026-12-31, reviewed).** The text above records EarthBrown. FireLeaf Definitive compiles the same six resets under `FIRELEAF_DEFINITIVE` (`src/battle_util.c`, random-move branch of `IsMonDisobedient`). No gameplay source changed for this follow-up, and no new defect was found. Source: `origin/main` `e292a98189f3f8da873d5d014653374d1073476a` on `test/disobedience-followup`, mGBA 0.11.0. New files: `tests/disobedience/followup.py`, `followup_test.lua`, `test_followup_replay.py`, `test_followup_cleanup.py`, `replay_archive.py`, `test_archive_controls.py`, `fl2-archive.sha256` and `.gitattributes`. Changed: `run.py` (log validation only; its cases and verdict rules are the same).

  Per-ROM verdicts. Each version ran 70 cases on its retail 1.1 control and on Definitive (140 verdicts).

  | ROM | Full run, live | Rerun of the 2 cases that failed, live | Saved logs judged again, not live |
  | --- | --- | --- | --- |
  | FireRed 1.1 | 69/70 (`run-002`) | 2/2 (`run-004`) | 70/70 |
  | Definitive FireRed | 68/70 (`run-002`) | 2/2 (`run-004`) | 70/70 |
  | LeafGreen 1.1 | 69/70 (`run-003`) | 2/2 (`run-005`) | 70/70 |
  | Definitive LeafGreen | 68/70 (`run-003`) | 2/2 (`run-005`) | 70/70 |

  All six live failures were faults in the test's expectations, explained under "Changed expectations" below. `run-002` and `run-003` are kept as they ran. FireRed and LeafGreen gave the same one-line summary for every case.

  Fixture and setup shortcuts (details at the top of `followup_test.lua`): one new game per ROM, saved as an emulator state; the party is built with `ScriptGiveMon` and the disobedient Pokémon's Trainer name is changed; the Youngster Ben (singles) or Twins (doubles) table entry is patched in the emulator's copy of the ROM to read a custom party from EWRAM; HP and max HP are set to 500 and any starting status is written at the first menu. `Random()` is forced by caller: the obedience rolls, the target, Metronome's move, Sleep Talk's slot, 3 hits, no critical hit, full damage, accuracy, effect chance, paralysis and contact Abilities. Moves are chosen from the ordinary battle menus.

  Where the selected move arms something, the case has a `ref-*` partner that selects a move arming nothing. At the jump to the replacement, stock still holds the armed effect byte, multiplier and out-of-reach markers, and Definitive holds none. Definitive must then match stock's `ref-*` run in the attacker's actions: hits, targets, HP, status, messages and `Random()` callers.

  | Selected move (armed effect / multiplier / marker) | Replacement | FireRed and LeafGreen 1.1 | Definitive (same as `ref-*`) |
  | --- | --- | --- | --- |
  | Stomp (flinch, x2) | Quick Attack | 28 damage, x2 | 14 |
  | Revenge (x2) | Karate Chop | 51 | 25 |
  | SmellingSalt (remove paralysis, x2) | Tackle | 20 | 10 |
  | Twister (flinch, x2, airborne) | Slam at a flying foe | hits for 36 | misses |
  | Thunder (paralysis, airborne) | Slam at a flying foe | hits for 16 and paralyzes | misses |
  | Sky Uppercut (airborne) | Tackle at a flying foe | hits for 19 | misses |
  | Whirlpool (trap, x2, underwater) | Water Gun at a diving foe | hits for 18 | misses |
  | Sky Uppercut | Comet Punch at a flying foe, singles and doubles | three hits, 21 | misses |
  | Thunder | Metronome calls Slam at a flying foe | hits for 21 | misses |
  | Revenge | Metronome calls Karate Chop | 51 | 25 |

  Trainer doubles: Stomp, Revenge, SmellingSalt, Twister and Whirlpool with the replacement sent to the other foe hit that foe at x2 on stock and x1 on Definitive. Twister, Thunder, Sky Uppercut and Whirlpool with the replacement sent to the foe the selected move looked at, and Twister with the user on the right, hit that airborne or diving foe on stock and miss on Definitive. Thunder sent to the other foe does the same damage in both and leaks paralysis only on stock, as does a Metronome replacement sent there. In every case the partner and the other foe lose no HP and change no status.

  Cases where only the pending state differs, with the same visible result in both builds:

  - Revenge → Dig (singles and doubles) and SmellingSalt → Dig: the charging turn does no damage and the second turn starts clean.
  - Revenge → Triple Kick and SmellingSalt → Arm Thrust: each script's per-hit cleanup resets the multiplier, and the multi-hit script overwrites the effect byte, before the first hit. All three hits match.

  Two-turn replacements: Dig and Solar Beam were followed through the second turn, which hits the replacement's foe (battler 3 for the doubles case). A selected self-targeting move (Agility before Solar Beam, Focus Energy before Dig) does not leave the user as that target, in stock or Definitive, because `GetMoveTarget` stores the replacement's target. Multi-hit replacements record each hit's HP and the "Hit 3 times!" message where they hit. Calling replacements record Metronome, the called move and its target.

  Asleep branch (`asleep-snore`, `asleep-sleeptalk`, singles and doubles): one obedience `Random()` call, then `BattleScript_IgnoresWhileAsleep`, "ignored orders while asleep!", no move run, the sleep counter 3 → 2, and "fast asleep" on the next turn. Definitive matches stock. When obeyed, Snore hits and Sleep Talk calls Body Slam (`obey-asleep-*`), again identically.

  Continuation: every case takes the next turn's action. In the awake cases the second move is selected, obeyed, and runs at x1 with no markers. One stock-only difference follows from the leak: paralysis from the leaked Thunder effect makes the flying foe act after the user, so it is still airborne and the next move misses.

  Link and tutorial controls: `link-twister`, `link-double-twister`, `dude-twister` and `dude-asleep-sleeptalk` set the flag during `IsMonDisobedient` only. The selected move is obeyed, and both builds match. These are emulator flag checks, not two-console tests.

  Edited-log controls, run on the combined copy of the logs described under "Offline replay" below. Counts are the same for each version, and every edited copy was rejected for the reason the control is meant to trigger. The stock log presented as Definitive is renamed in its `started` record, so only its behavior can reject it.

  | Control | Rejected |
  | --- | --- |
  | stale state restored at the jump | 29/29 |
  | stock log presented as Definitive | 29/29 |
  | replacement identity swapped | 120/120 |
  | second-turn evidence removed | 16/16 |
  | called-move evidence removed | 16/16 |
  | log truncated | 140/140 |

  The unedited logs passed 140/140 for each version. The two versions total 700/700 rejected.

  Wild singles. The 31 cases of `tests/disobedience/run.py` described above, unchanged, on the same shared ROMs. The runner's log validation was tightened after these runs (see "Wild-log rule" below). All passed live on the first run, and every result line is the same on both versions. Stock shows all ten leaks with the HP values in the leak table above, and Definitive matches its `ref-*` case. The control and link cases match stock. No pre-fix FireLeaf ROM was run; stock is the control. The script's output says "EarthBrown" for its second ROM, which here is Definitive.

  | ROM | Live verdicts | Archive |
  | --- | --- | --- |
  | FireRed 1.1 | 31/31 | `run-006` |
  | Definitive FireRed | 31/31 | `run-006` |
  | LeafGreen 1.1 | 31/31 | `run-007` |
  | Definitive LeafGreen | 31/31 | `run-007` |

  `run.py` defaults to FireRed and reads ROMs from the repository root. For LeafGreen:

  ```powershell
  rtk proxy python tests/disobedience/run.py --stock pokeleafgreen_rev1 --fixed pokefireleafdefinitive_leafgreen
  ```

  In those two archives each run's `run.log` is in `work\<stock|fixed>-<case>\`, and the verdict lines are in `step-matrix.log`.

  Changed expectations (old → new, and why):

  - Self-targeting move before a two-turn replacement: turn 2 hits the user → hits the replacement's foe. `IsMonDisobedient` calls `GetMoveTarget`, which writes `gBattleStruct->moveTarget` (`src/battle_util.c`). The same rule moved `double-revenge-dig`'s second turn from battler 1 to 3.
  - Solar Beam's message: "SOLAR BEAM" → "SOLARBEAM", as the game prints it.
  - Stock `thunder-metronome`: next move damages the foe → misses it (the leaked paralysis above).
  - Obeyed Twister in doubles: the attack canceler runs once → twice, once per foe (`MOVEEND_NEXT_TARGET`), announced once.
  - Whole-log comparison: every record → every record except message-buffer text caught between actions with no `!`, `?` or `.`. `ref-double-revenge-dig` differed only in "PP " against "-" during Magikarp's move menu; which string is sampled depends on the frame boundary.

  One other test fault needed no new expectation: the parser read a damage record's HP as a list (`smelling-salt-armthrust`).

  ROMs: the shared build of `e292a9818`, all 16,777,216 bytes, header valid and matching their ELF files. `make compare` reported `OK` for both retail controls. EWRAM symbols end at `0x0203FBB0` (retail) and `0x0203FBB4` (Definitive), below the fixture at `0x0203FC00`–`0x0203FF3F`.

  | ROM | ROM SHA-1 | ELF SHA-1 |
  | --- | --- | --- |
  | `pokefirered_rev1` | `dd5945db9b930750cb39d00c84da8571feebf417` | `4041a9a0a485d0ccfa11809408f111891c619de8` |
  | `pokefireleafdefinitive_firered` | `191b37030d2f436337865d1fbb7f9cb291425498` | `1f47bda38bde7451cdd8c85b697d8cc5d9c32ec3` |
  | `pokeleafgreen_rev1` | `7862c67bdecbe21d1d69ce082ce34327e1c6ed5e` | `20d433a4941f3f620345fde5524ab825e8b0eddd` |
  | `pokefireleafdefinitive_leafgreen` | `2cdba92f773c7d051a46b1f738b365c2a300d404` | `21574d35d32fa4c1689c11d68429ecb6034fae08` |

  **Log and cleanup tightening (2026-12-31, offline).** The first version of `followup.py` accepted `finished|0`, a second `finished|1` and a `started` record naming another case, and a nonnumeric `gate` field ended the whole replay with a `ValueError`. It also never put the private `qt.ini` back, on any way out of a run. Now:

  - A log is evidence only with one `started` record naming its build, game and case as its first record, one `finished|1` as its last, one `end|0` immediately before that, after the battle evidence, no logged `error`, and every record known, with the right field count, numbers and four-entry lists. The live runner and the saved-log judge apply the same function (`defects`). Failures name the run, line, record and field. An unusable log fails its own verdict and every comparison that needs it (`comparison with ... could not run`); other cases are still judged. Repeated action records, such as Twister's two targets, are still allowed.
  - Saved-log replay rejects a missing log, a run folder outside the build-game-case inventory, and a repeated `--games` or `--cases` request. Partial replays still add the `ref-*` cases they need.
  - `run()` restores `qt.ini` byte for byte, or removes it if it was absent, including when `Popen` raises. The launch error is passed on unchanged.

  Damaged-log controls run `followup.py --replay` on copies of `stomp`, `twister` and their references. Each edit was applied in turn to the Definitive, stock and stock reference `stomp` logs of both versions. Each replay exited 1 without a traceback, failed exactly the damaged run and the comparisons that use it, and printed all eight verdicts.

  | Damage | As intended |
  | --- | --- |
  | wrong case, wrong build, wrong game named | 18/18 |
  | `started` missing or doubled | 12/12 |
  | `end` missing, doubled or not `end\|0` | 18/18 |
  | `finished` missing, doubled or `finished\|0`; markers out of order | 24/24 |
  | logged `error` with a valid completion | 6/6 |
  | nonnumeric `gate` field | 6/6 |
  | truncated `gate` record, short list, unknown record | 18/18 |
  | log missing | 6/6 |
  | undamaged copy, repeated requests, unexpected folder | 8/8 |

  Total 116/116. `test_followup_cleanup.py` passed 9/9 with a stand-in process: the five process cases, plus restoration on normal completion, on interruption and after a failed launch, with `qt.ini` initially present and absent. The live runner has not been run in mGBA since these changes, and its stall cutoff has never been triggered there.

  **Offline replay of all 404 results.** `replay_archive.py` copies the counting follow-up logs into a new folder (`run-002` and `run-003`, with both builds' `link-double-twister` and `ref-double-revenge-dig` from `run-004` and `run-005`) and judges them with `followup.py --replay`. It rejudges `run-006` and `run-007` with `run.py`'s `verdict`, which the live runner uses too. The failed verdicts stay in the archive as they were.

  | ROM | Expanded follow-up | Original wild battles | Total |
  | --- | --- | --- | --- |
  | FireRed 1.1 | 70/70 | 31/31 | 101/101 |
  | Definitive FireRed | 70/70 | 31/31 | 101/101 |
  | LeafGreen 1.1 | 70/70 | 31/31 | 101/101 |
  | Definitive LeafGreen | 70/70 | 31/31 | 101/101 |
  | All four | 280/280 | 124/124 | 404/404 |

  A retail pass includes reproducing the leak where one is documented. All 124 replayed wild lines equal the ones the live runs printed. All 2,400 files under `fl2` and the shared build had the same SHA-256 after the replay as before it.

  **Pinned evidence.** Replay is verified by default against the manifest [`tests/disobedience/fl2-archive.sha256`](../tests/disobedience/fl2-archive.sha256), itself pinned by SHA-256 `1069332e9a15fd2bceddef61a047f159ea88957cbedac1c78cc3c6b7e4a8e57b` in `replay_archive.py` and marked `-text` so a checkout keeps its bytes. Its 563 entries, each bound to run, game, build and case, are the 404 logs, the 124 ROM copies in the wild case folders, 26 run records (`plan.json`, `result.json`, `source.patch`, `step-matrix.log`, and the first runs' verdicts) and the shared `result.json` and eight ROM and ELF files. Anything missing, altered, or presented under another manifest is rejected before anything is judged. `--manifest` accepts only an exact copy. `--unpinned` replays fresh output or edited logs and labels its output `UNPINNED`.

  Before pinning, the 554 entries under `fl2` were compared with `coordinator\fl2-run-00N.sha256.json`, and the eight shared ROM and ELF files with the shared build record and each run's record and ROM copies. The shared `result.json` has no outside checksum. The two `link-double-twister` logs per version in `run-002` and `run-003` are byte-identical to their reruns, so hashes cannot tell those apart.

  **Wild-log rule.** A wild log is evidence only with `started|1` first, `end|4` and `done|1` last, exactly one well-formed `after` record between them, no logged `error` and no malformed record. An unusable log fails its own case and every comparison that needs it; other cases are still judged. The logs name no case or game, so a case rests on its folder, a build on the folder's ROM copy and a game on the manifest alone: with all 124 logs exchanged between FireRed and LeafGreen, an unpinned replay still prints all 124 original lines, and the verified replay rejects them.

  **New controls** (`test_archive_controls.py`, on copies of the evidence):

  | Group | What it covers | As intended |
  | --- | --- | --- |
  | `origin` | manifest against the coordinator checksums and build records | 7/7 |
  | `checkout` | manifest bytes through a `core.autocrlf=true` clone, with and without `.gitattributes` | 2/2 |
  | `pinned` | verified mode: FireRed and LeafGreen swaps both ways, retail and Definitive swaps both ways in each game, wrong-case logs, the identical-verdict exchanges, 12 kinds of file altered or missing, replacement manifests | 61/61 |
  | `order` | unpinned: `end\|0` moved directly after `started`, for each game and build | 4/4 |
  | `wild` | unpinned: `done\|0`, two `done`, two `after`, `end` early (two positions) and a nonnumeric field, in a stock reference log and a Definitive log of each game | 24/24 |
  | `live` | the same six edits, no log and a failed launch through `run.py`'s live runner with a stand-in child process, and an intact run of each game; `qt.ini` restored every time | 34/34 |
  | Total | | 132/132 |

  The earlier controls were rerun after these changes: 700/700 edited-log copies rejected, 116/116 damaged-log and request controls, 9/9 cleanup mocks. No mGBA run has been made since `run.py` and `followup.py` changed.

  Commands, run from the worktree root. Each `--out` must be a folder that does not exist yet:

  ```powershell
  rtk proxy python -B tests/disobedience/replay_archive.py --archive C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fl2 --shared C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818 --out build/disobedience-replay/hardened-final
  ```

  ```powershell
  rtk proxy python -B tests/disobedience/test_archive_controls.py --archive C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fl2 --shared C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818 --out build/disobedience-controls/run-002
  ```

  ```powershell
  rtk proxy python -B tests/disobedience/test_followup_replay.py --workdir build/disobedience-replay/hardened-final/expanded --roms C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818/roms
  ```

  ```powershell
  rtk proxy python -B tests/disobedience/test_followup_cleanup.py
  ```

  Evidence is ignored by git, under `C:\Users\Michael\Documents\fireleaf-disobedience-followup\build\`: `disobedience-replay\hardened-final` (verdicts, `manifest.json` of the combined logs, `archive-hashes.sha256`, `cleanup.log`, `controls.log` and the edited logs under `expanded\replay`), its console output in `disobedience-replay\hardened-final.log`, and `disobedience-controls\run-002` with `run-002.log`.

  For new live runs, copy each `.gba` and `.elf` into `build/disobedience-followup/roms` and a private portable mGBA into `build/disobedience-followup/mgba` (or pass the shared build folder to `--prepare`), then:

  ```powershell
  rtk proxy python tests/disobedience/followup.py
  ```

  Archives, under `C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\`: ROMs and build record in `fireleaf-shared\e292a9818`; runs in `fl2\run-001` to `run-007`; for `run-001` to `run-005`, raw logs in `work\runs\<stock|fixed>-<version>-<case>\run.log` and verdicts in `work\verdicts-<version>.json`. `run-001` is the FireRed smoke run (27/36) that exposed the first four faults above.

  Still pending or not run:

  - [ ] Two-console Game Link Cable and Wireless Adapter battles, including Union Room. The `link-*` cases set the battle flag locally and cover the guard only.
  - [ ] Physical hardware.
  - [ ] Pal Park migration.
  - [ ] Wider calling replacements. Only Metronome was used, forced to Slam (Thunder selected) or Karate Chop (Revenge selected). Mirror Move, Assist, Nature Power and Sleep Talk as the random replacement, and Metronome calling a two-turn, multi-hit or self-targeting move, were not run.

  **FireLeaf calling-move follow-up (2027-01-01, reviewed by Codex).** Source: `origin/main` `fcc085acda676655a89fa361d1e100f46016a0eb` on `test/disobedience-calling-followup`, mGBA 0.11.0, shared ROMs of `e292a9818` (hashes as in the table above). No gameplay source changed, and no new defect was found. New files: `tests/disobedience/calling.py`, `calling_test.lua` and `test_calling_replay.py`. Changed: `followup.py` (its Lua script may now be made of several parts; its cases and verdict rules are the same).

  **Eligibility, from source.** The random branch of `IsMonDisobedient` excludes the selected slot and whatever `CheckMoveLimitations` rejects (empty, no PP, Disable, Torment, Taunt, Imprison, Encore, Choice Band). It has no rule about calling moves, so Mirror Move, Assist, Nature Power and Sleep Talk can each replace the selected move. Taunt would exclude all four, which have no power; no case runs that. The replacement's script runs with `HITMARKER_OBEYS` set, so the called move gets no second obedience check.

  Sleep Talk can replace a move but **cannot call one** this way. A sleeping Pokémon that selects anything but Snore or Sleep Talk stops in `AtkCanceller_UnableToUseMove`, before the obedience check. One that selects Snore or Sleep Talk returns through `BattleScript_IgnoresWhileAsleep`, before the random branch. So the replacement always runs awake, including on the turn the Pokémon wakes up, and fails.

  Each row below took the real branch from the ordinary battle menus, on retail 1.1 and Definitive for both games. Its `ref-*` partner selects a move that arms nothing and reaches the same replacement and called move. Numbers are the HP the foes lose. FireRed and LeafGreen gave the same result line for every case.

  | Selected (armed) → replacement → called | FireRed and LeafGreen 1.1 | Definitive (same as `ref-*`) |
  | --- | --- | --- |
  | Facade (x2) → Mirror Move → Swift | 51, x2 | 25 |
  | Facade (x2) → Assist → Tackle | 18, x2 | 9 |
  | Facade (x2) → Nature Power → Swift | 26, x2 | 13 |
  | Doubles, Facade → Mirror Move → Swift | foes lose 30 (x2) and 10 | 15 and 10 |
  | Doubles, Facade → Assist → Tackle at the other foe | 18, x2 | 9 |
  | Doubles, Facade → Nature Power → Swift | foes lose 14 (x2) and 7 | 7 and 7 |
  | Facade (x2) → Mirror Move, nothing to mirror | fails | fails |
  | Facade (x2) → Assist, no other party member | fails | fails |
  | Body Slam (paralysis) → Sleep Talk, awake | "But it failed!" | same |
  | Body Slam → Sleep Talk on the waking turn | wakes, then fails | same |

  In doubles, Swift's script runs once per foe, and the cleanup between them resets the multiplier, so stock's leak reaches only the first foe. Where a move fails, only the pending state at the jump differs between the builds. Assist's partner list starts with Protect, and Tackle is called, so Protect was left out. Nature Power ran on building terrain (8) only.

  **Metronome as the replacement**, with Revenge (x2) selected and its roll set to the called move. Stock still holds x2 at the jump, but no result differs from Definitive:

  | Called | Turn one | Then |
  | --- | --- | --- |
  | Fly, singles and doubles | user in the air, no damage | turn two hits the chosen foe at x1 (23; doubles, the other foe, 13) and uses no PP |
  | Skull Bash | Defense +1, no damage | turn two hits at x1 (32) |
  | Fury Swipes | three hits at x1, 21 in all, "Hit 3 time(s)!" | |
  | Swords Dance | user's Attack +2, no HP lost | |

  In every calling-move case, the next turn selects the move in the second slot, which is obeyed in the same battle; for Fly and Skull Bash that is a second full two-turn sequence.

  Rejection controls, identical in all four ROMs, with disobeying rolls armed and Sleep Talk in the other slot: a sleeping Pokémon selecting Body Slam gets "fast asleep" with no obedience roll; one selecting Snore gets one roll and "ignored orders while asleep". Neither enters a calling command or spends PP. On the next turn the obeyed Sleep Talk calls Body Slam or Snore, which shows the called path works when it is reached.

  **Fixture and forced rolls** are those of the follow-up above (`followup_test.lua`): a party built with `ScriptGiveMon`, a changed Trainer name, a trainer table patched in the emulator's ROM copy, HP set to 500 and a written status (poison for Facade, sleep for the Sleep Talk cases). Breakpoints only write `gRngValue` or read state; no dispatch or move code is skipped. Added forced rolls: Assist's first eligible move, Sleep Talk slot 0, and 0 for the partner's Protect and the foe trainers' AI draws.

  **Runs**, under `C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\r4\`:

  | Run | Scope | Verdicts |
  | --- | --- | --- |
  | `run-001` | FireRed smoke | 29/30, kept as failed |
  | `run-002` | FireRed, all 32 cases | 56/64, kept as failed |
  | `run-003` | FireRed, the 4 doubles Swift cases | 8/8 |
  | `run-004` | LeafGreen, all 32 cases | 64/64 |

  Both failures were faults in the test. `run-001`: the Twins' AI draws were left unforced, and their values follow the frame they are drawn on, so `ref-double-assist` differed from stock in the order of `Random()` callers only. `run-002`: the judge expected Swift's script once in doubles, not once per foe. A copy of `run-002`'s saved logs passes the corrected judge 64/64. FireRed's live total is 56 verdicts from `run-002` and 8 from `run-003`.

  **Edited-log controls** (`test_calling_replay.py`, offline, on copies). FireRed uses `run-002` with the four doubles cases from `run-003`; LeafGreen uses `run-004`. For each version all 64 unedited verdicts pass and all 302 edited copies are rejected for the intended reason (retail 136, Definitive 166):

  | Control | Rejected per version |
  | --- | --- |
  | called-move records removed; renamed to another move | 44/44; 44/44 |
  | calling command removed | 52/52 |
  | hits moved to another battler (doubles) | 12/12 |
  | two-turn: second turn removed, cut short, no damage, still charging, no charging message, next strike removed | 12/12 each |
  | two-turn: damage record moved ahead of its execution record, on turn 2; on turn 4 | 12/12; 12/12 |
  | two-turn: damage record renamed to Slam, on turn 2; on turn 4 | 12/12; 12/12 |
  | stale state restored at the jump; stock log presented as Definitive | 15/15; 15/15 |

  Logs of the controls, the combined and rejudged copies and the 404 replay are ignored by git, under `build\disobedience-calling\` in the `fireleaf-disobedience-calling-followup` worktree.

  The earlier 404-result replay still passes 404/404 with the changed `followup.py`, with all 2,400 archive and ROM files unchanged, as do its 700/700 edited-log, 116/116 damaged-log and 9/9 cleanup controls.

  **Judge tightening (2027-01-01, reviewed by Codex).** Two edits passed the first version of the judge. Offline work only: no ROM was built, no stub assembled and mGBA was not started. Changed: `calling.py` and `test_calling_replay.py`.

  - In each attacker action, a damage record must now follow an execution record for the same move and target, with no other execution record between them. One execution still covers all Fury Swipes hits, and doubles Swift still has one per foe.
  - On both striking turns (turn 2 for the replacement, turn 4 for the obeyed selection), every damage record must name the resolved move.
  - The comparison with retail now also compares the order of execution and damage records.
  - Every judge and comparison failure names the build, game and case. Judge failures also name the action and turn, except the checks on the whole run (menu and action counts).

  Reproduced first against a saved copy of the previous judge, both games, Fly, Skull Bash and doubles Fly with their `ref-*` partners, turns 2 and 4:

  | Edit | Retail verdict accepted | Definitive verdict accepted |
  | --- | --- | --- |
  | damage moved ahead of its execution record | 24/24 | 12/24: the cases with armed state; in the other 12 only the comparison with retail rejected it |
  | damage renamed to Slam | 24/24 | 0/24: only the comparison with retail rejected it |

  The tightened judge rejects all 96 for the new diagnostic, for example:

  ```text
  stock-firered-metronome-fly: action 2 (turn 2): damage does not follow its execution record: FLY on battler 1, no move had run
  stock-leafgreen-metronome-skullbash: action 2 (turn 2): replacement: second turn damage from [SLAM], wanted SKULL_BASH
  fixed-leafgreen-ref-metronome-fly: action 4 (turn 4): next selection: second turn damage from [SLAM], wanted FLY
  ```

  Results after the change:

  | Check | FireRed retail / Definitive | LeafGreen retail / Definitive |
  | --- | --- | --- |
  | Counting verdicts replayed | 32/32 / 32/32 | 32/32 / 32/32 |
  | Edited copies rejected | 136/136 / 166/166 | 136/136 / 166/166 |
  | Each damage record moved early, one at a time (scratch check, every case) | 58/58 / 58/58 | 58/58 / 58/58 |

  The 604 edited copies are the 508 earlier controls and the 96 new ones. A combined copy with four broken logs still gave all 128 verdicts: 124 passed and those four failed. The 404-result replay passes 404/404 with its 2,400 archive and ROM files unchanged; its 700, 116 and 9 controls were not rerun, as `followup.py` did not change. SHA-256 listings of the four R4 run folders, the shared build and the four coordinator manifests (1,016 files) are identical before and after, and the run folders match their manifests. `run-001` and `run-002` keep their failed queue results.

  Evidence is ignored by git, under `build\disobedience-calling\tighten\` in the `fireleaf-disobedience-calling-followup` worktree: `combined\` (the counting logs), `previous\` (the saved judge), `reproduce.log`, `replay-128.log`, `controls-*.log`, `sweep.log`, `broken-replay.log`, `archive-replay.log`, `hashes-before.json`, `hashes-after.json` and the scratch scripts.

  ```powershell
  rtk proxy python -B tests/disobedience/calling.py --replay --workdir build/disobedience-calling/tighten/combined/work --roms C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818/roms
  ```

  ```powershell
  rtk proxy python -B tests/disobedience/test_calling_replay.py --workdir build/disobedience-calling/tighten/combined/work --roms C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818/roms --games firered --out build/disobedience-calling/tighten/controls-firered-again
  ```

  ```powershell
  rtk proxy python -B tests/disobedience/test_calling_replay.py --workdir build/disobedience-calling/tighten/combined/work --roms C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818/roms --games leafgreen --out build/disobedience-calling/tighten/controls-leafgreen-again
  ```

  ```powershell
  rtk proxy python -B tests/disobedience/replay_archive.py --archive C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fl2 --shared C:/Users/Michael/Documents/poke-earthbrown-master/build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818 --out build/disobedience-calling/tighten/archive-replay-again
  ```

  Limits: the order rule is checked against saved logs only, not a new mGBA run. It covers execution and damage records, not where accuracy checks or messages fall between them.

  Physical hardware, Game Link Cable, Wireless Adapter and Pal Park testing remain pending.

- [x] **Lightning Rod vacant slot and other leftover Abilities** — Clear the fainted battler's Ability and held item when the normal cleanup is skipped. **Reviewed 2026-12-27.**

  Root cause: retail can leave a fainted battler's Ability and held item in its slot. `Cmd_getexp` clears both, but `HandleFaintedMonActions` skips that script when `givenExpMons` already has the bit for the battler's party index. Only foe faints set those bits, yet the test applies to both sides. So a player Pokémon whose party index matches a foe that already fainted keeps both, and `FaintClearSetData` does not clear them either. With no replacement, the slot is left with 0 HP, the absent flag and the old Ability. Several lookups search every slot for an Ability without testing HP, so it keeps working.

  The plain case does not reproduce: without that index match, and for any foe slot, the data is cleared before the next move (the `*-cleared`, `cleared-*` and `foe-vacant-*` cases below). Link, Trainer Tower, Battle Tower and e-Reader battles never set the bits, so by source inspection they cannot reach this state this way.

  What the leftover Ability did, each against a control where it was cleared:

  | Case | Leftover | FireRed 1.1 and pre-fix | Control, and fixed |
  | --- | --- | --- | --- |
  | `vacant-*`, `later-*`, `metronome-*` | Lightning Rod | the foe's Electric move is drawn into the empty slot | hits the living target |
  | `pressure`: foe uses Swift | Pressure | foe spends 2 PP | 1 PP |
  | `pressure-own`: the player's own Earthquake | Pressure | 2 PP | 1 PP |
  | `plus`: Minun uses Water Gun | Plus | 27 damage | 19 |
  | `airlock`: Water Gun in rain | Air Lock | 36 damage (no rain boost) | 52 |
  | `trap`: sleeping Chansey with Natural Cure | Shadow Tag | the foe's AI cannot switch it out | it switches |

  The leftover item had no effect that source inspection could find; retail clears it with the Ability on every other faint.

  Change (`EARTHBROWN` only, `HandleFaintedMonActions` in `src/battle_util.c`): when the test skips the script for a fainted battler that is not yet absent, clear its item and Ability, as the script would have. `BATTLE_TYPE_LINK` is tested first, so link battles keep the retail data. This replaces an earlier version of this fix that checked HP at the two Lightning Rod redirects; `src/battle_main.c` and `include/battle_util.h` are no longer changed. The party's held item, save data, ROM header, link packets and Pokémon data are untouched, and FireRed 1.1 builds are unaffected.

  Changed: `src/battle_util.c`, `tests/lightningrod/run.py` and `lightning_rod_test.lua` (new, using the stub from `tests/roamer/`), this file and the [compatibility guide](earthbrown-compatibility.md).

  Exact reproduction (`vacant-left`): the player has a level 20 Rhyhorn (Lightning Rod) in party slot 1 and a level 50 Starmie in slot 2, against a two Pokémon double battle of a level 5 Rattata (opposing left, Splash) and a level 10 Pidgey (opposing right, Thunderbolt).

  1. Starmie uses Water Gun on Rattata; Rhyhorn uses Splash. Pidgey's Thunderbolt is drawn to the living Rhyhorn.
  2. Starmie uses Water Gun on Rhyhorn, which faints with no replacement. Pidgey aimed Thunderbolt at Starmie.
  3. Stock: "RHYHORN's LIGHTNINGROD took the attack!", "It doesn't affect RHYHORN", and Starmie is unharmed.

  `vacant-right` mirrors the positions. The other leftover cases use the same two turns, with Ice Beam and a level 20 holder that has the Ability under test and a Charcoal, then show the effect in a third turn (`trap` uses a fourth). Their foes and moves are listed in `LEFTOVERS` in `lightning_rod_test.lua`.

  Fixture: a new game with no save file; the Twins Eli & Anne table entry is patched in the emulator's copy of the ROM to read the foe party from EWRAM. Setup calls game functions; the knockouts and moves come from the battle menus and the foes' own AI. `gRngValue` is `0x5EED0001` before the Pokémon are created and `0x1234ABCD` before the battle starts. A breakpoint on `Random` forces, for the whole battle, the foe's target, Metronome's Thunderbolt and its target, the sleeping foe's wish to switch, no critical hit, full damage, accuracy passes and no paralysis. The handlers are not modified.

  Evidence (2026-12-27, mGBA 0.11.0): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. FireRed 1.1 SHA-1 `dd5945db9b930750cb39d00c84da8571feebf417`; pre-fix EarthBrown `16d5c065e431f99c188940ad155a0647bbc3fab0` (`.gba` and `.elf` in `build/lightningrod-test/prefix/`); fixed EarthBrown `aa2934adfb75483672cf0a388144912e74f267ed` (kept in `build/lightningrod-test/fixed/`). Stock, pre-fix and fixed EarthBrown each passed 34 of 34 cases, where a pass for stock and pre-fix means the bug appears in the leftover cases.

  Other work in this folder rebuilt `pokeearthbrown.gba` partway through a run, so the fixed results come from a second run on that saved copy, judged against the same stock logs. The copy also contains the other changes present in the folder at that time.

  ```powershell
  rtk proxy python tests/lightningrod/run.py
  ```

  Lightning Rod cases. Battlers: 0 and 2 are the player's left and right, 1 and 3 the opposing left and right. "Slot" is the battler under test as the move starts on FireRed 1.1 (HP / Ability / absent flag; Ability 31 is Lightning Rod, 50 Run Away); on the fixed build a fainted player slot reads Ability 0. The `-right` case of a pair mirrors the battlers shown.

  | Case | Slot | Chosen | FireRed 1.1 and pre-fix: actual target, result | Fixed: actual target, result |
  | --- | --- | --- | --- | --- |
  | `vacant-left`, `-right`: faint and attack in one turn | 0: 0 / 31 / 1 | 2 | **0**, message, Starmie unharmed | 2, Starmie −6 |
  | `later-left`, `-right`: attack the turn after | 0: 0 / 31 / 1 | 2 | **0**, message, Starmie unharmed | 2, Starmie −6 |
  | `metronome-left`, `-right` (`GetMoveTarget`) | 0: 0 / 31 / 1 | Metronome | **0**, message, Starmie unharmed | 2, Starmie −6 |
  | `chosen-vacant`: foe aimed at the holder | 0: 0 / 31 / 1 | 0 | 2, Starmie −6 | same |
  | `tackle-left`: non-Electric move | 0: 0 / 31 / 1 | 2 | 2, Starmie −4 | same |
  | `plain-left`, `-right`: no Lightning Rod left | 0: 0 / 50 / 1 | 2 | 2, Starmie −6 | same |
  | `cleared-left`, `-right`: holder faints, no index match | 0: 0 / 0 / 1 | 2 | 2, Starmie −6 | same |
  | `living-left`, `-right`, `living-metronome` | 0: 64 or 62 / 31 / 0 | 2 or Metronome | 0, message, Rhyhorn immune | same |
  | `foe-vacant-left`, `-right`: player attacks an emptied foe side | 1: 0 / 0 / 1 | 3 | 3, foe −9 | same |
  | `foe-living-left`: living foe holder | 1: 36 / 31 / 0 | 3 | 1, message, Rhyhorn immune | same |

  Each Lightning Rod case also checks HP on all four battlers and plays one more full turn, in which Starmie takes damage on the fixed build and stays unharmed on stock while the leftover remains.

  Emulator link flag checks (not link play): `link-left`, `link-right`, `link-metronome-left`, `link-metronome-right`, `link-living-left` and `link-pressure` set `BATTLE_TYPE_LINK` while the holder's faint is handled; the Lightning Rod ones also set it as the Electric move starts. On the fixed build the leftover data stayed, as on stock: the move was redirected, or `pressure` took 2 PP. A real link battle cannot build this state by this path.

  Untested:

  - [ ] Two-console cable and Wireless Adapter battles, including Union Room.
  - [ ] Physical hardware.
  - [ ] Pal Park migration.
  - [ ] A natural route that leaves data on a foe slot (see the FireLeaf follow-up below).

  The other regression suites were outside this focused run.

  Independent Codex review verified the link, HP and absent checks in the compiled cleanup. The archived stock and pre-fix ROM hashes and logs matched all 34 expectations per ROM. The original fixed logs in `build/lightningrod-test/` included runs affected by the concurrent rebuild. A fresh run passed all 34 fixed cases against the verified stock controls, using a frozen copy of the newer checkout ROM and ELF (ROM SHA-1 `517fbe0388911b2f73a5ba6a991c46a2b375dea7`) and private emulator settings. All six link flag cases passed. The frozen stock ROM matched `firered_rev1.sha1`.

  **FireLeaf Definitive follow-up (2026-12-31, reviewed).** Everything above this paragraph is EarthBrown evidence. This section is the FireLeaf evidence, on `main` at `e292a98189f3f8da873d5d014653374d1073476a` with no game source changes, comparing English retail 1.1 (the control) with Definitive for each version. mGBA 0.11.0. No new game defect was found.

  | Cases (each on both ROMs of a pair) | FireRed pair | LeafGreen pair |
  | --- | --- | --- |
  | `existing`: the 34 cases above | 68/68 | 68/68 |
  | `abilities`: Magnet Pull, Arena Trap, Cloud Nine, Minus | 60/60 | 60/60 |
  | `mirrors`: the other player side cases in the right slot | 30/30 | 30/30 |
  | `paths`: revival, foe faint paths, injected foe slot | 30/30 | 30/30 |
  | Edited logs rejected for the intended reason | 488/488 | 488/488 |

  LeafGreen gave the same measured values as FireRed on all 188 result lines, so the FireRed values below stand for both.

  New Ability cases. Each has a fainted holder with its data left behind, a `-cleared` control (the holder is absent and its data is gone) and a `-live` control (the holder is on the field), with the holder on the left and on the right. The lookup was confirmed by a breakpoint on `AbilityBattleEffects`. Values are left / right.

  | Ability and effect | Lookup | Cleared | Living holder | Left behind, retail | Left behind, Definitive |
  | --- | --- | --- | --- | --- | --- |
  | Magnet Pull: the foe's AI keeps Skarmory in | other side (14), `ShouldSwitch` | switches | stays | stays | switches |
  | Arena Trap: the foe's AI keeps Chansey in | other side (12), `ShouldSwitch` | switches | stays | stays | switches |
  | Cloud Nine: Water Gun damage in rain | all slots (14), damage calculation | 49 / 48 | 34 / 33 | 34 / 33 | 49 / 48 |
  | Cloud Nine: sandstorm damage | on the field with HP (19) | 7 / 7 | 0 / 0 | 7 / 7 | 7 / 7 |
  | Minus: partner Plusle's Water Gun damage | all slots (14), damage calculation | 21 / 19 | 30 / 28 | 30 / 28 | 21 / 19 |

  The sandstorm lookup tests HP, so a fainted holder's Cloud Nine has no effect there on either build. In the right slot, Pressure (2 PP against 1, for the foe's Swift and the player's Earthquake), Plus (25 damage against 17), Air Lock (33 against 48), Shadow Tag (the foe stays against switches) and the Lightning Rod cases behaved as on the left, and `link-pressure-right` kept the retail result on both builds.

  Magnet Pull needs one extra condition. The AI weighs the move that last landed on Skarmory, and `HandleAction_ActionFinished` clears that record when Skarmory's own action ends. Skarmory therefore uses Helping Hand, whose priority makes it act before the Water Gun. A first run used Splash, so the `-cleared` control never switched; those results proved nothing and were replaced. The judge now rejects a Magnet Pull result whose `-cleared` control stayed in.

  Revival (`revive-left`, `-right`, and `revive-cleared-*`): the partner is revived from the Bag on the turn after it fainted. Before the Revive, the vacant slot holds Lightning Rod and Charcoal on retail (nothing in the cleared cases) and nothing on Definitive, and the party member is at 0 HP with its Charcoal. After it, on both builds, the slot is occupied by the same party member (matching personality, species and item) at half its maximum HP (32 left, 31 right), with Lightning Rod and Charcoal; the other member is unchanged. The revived Pokémon is asked for its move, uses it, stays in, and draws the next Thunderbolt.

  Foe slot, natural routes. The holder was a foe and fainted by a direct hit (both slots), after a player Pokémon with the same party index had fainted (both slots), and, in the left slot, by Self-Destruct, by sandstorm at the end of the turn and from Spikes on switching in. In every case, on both builds, `Cmd_getexp` cleared the slot's Ability and item. By source inspection, the skipped cleanup needs `givenExpMons` to hold the bit for that foe's party index already, which only an earlier faint of the same foe sets. No route to that was found; this does not prove there is none.

  Foe slot, **injected** (not a natural reproduction): the fixture sets the holder's bit in `givenExpMons` before it faints. Retail then keeps the data, and Lightning Rod draws the player's Thunderbolt into the empty slot, Shadow Tag refuses the player's switch and Magnet Pull refuses the switch of a Steel Pokémon. Definitive clears the data in `HandleFaintedMonActions`, and none of the three happens.

  Forced and injected state: the roll setup above applies. The new cases also force the AI's roll to switch to a Pokémon that absorbs the move. Only the `injected-*` cases write game state after the battle starts.

  Builds: the shared build of `e292a9818` (`build/earthbrown-regression-queue/archive/fireleaf-shared/e292a9818/roms/` in the `poke-earthbrown-master` folder), where `compare_firered_rev1` and `compare_leafgreen_rev1` reported `OK`. All four ROMs are 16,777,216 bytes. EWRAM ends at `0203fbb0` (retail) or `0203fbb4` (Definitive), below the fixture's `0203fc00`–`02040000`, and `gMain` is at `030030f0` in every ELF. Each run repeats these checks before it starts.

  | ROM | ROM SHA-1 | ELF SHA-1 |
  | --- | --- | --- |
  | `pokefirered_rev1` | `dd5945db9b930750cb39d00c84da8571feebf417` | `4041a9a0a485d0ccfa11809408f111891c619de8` |
  | `pokefireleafdefinitive_firered` | `191b37030d2f436337865d1fbb7f9cb291425498` | `1f47bda38bde7451cdd8c85b697d8cc5d9c32ec3` |
  | `pokeleafgreen_rev1` | `7862c67bdecbe21d1d69ce082ce34327e1c6ed5e` | `20d433a4941f3f620345fde5524ab825e8b0eddd` |
  | `pokefireleafdefinitive_leafgreen` | `2cdba92f773c7d051a46b1f738b365c2a300d404` | `21574d35d32fa4c1689c11d68429ecb6034fae08` |

  Commands, run from the repository root. ROM arguments have no extension, and each work folder must be new:

  ```powershell
  rtk proxy python tests/lightningrod/followup.py --stock <roms>/pokefirered_rev1 --fixed <roms>/pokefireleafdefinitive_firered --batch abilities --workdir <new folder>
  ```

  ```powershell
  rtk proxy python tests/lightningrod/followup.py --replay --workdir <that folder> --batch abilities --out <new folder>
  ```

  `--batch` is `existing`, `abilities`, `mirrors` or `paths`. `--replay` judges the saved logs again without an emulator, then judges edited copies: a stale Ability kept or dropped, the absent flag moved to another slot, and the revival, re-entry, lookup, clearing or injection records removed. The work folder is only read; edited logs go to `--out`.

  Evidence, under `build/earthbrown-regression-queue/archive/fl3/` in the `poke-earthbrown-master` folder:

  - `run-002`: FireRed `abilities`. 48 verdicts stand, judged again with the final judge. Its 12 Magnet Pull verdicts failed (Splash setup, above) and are replaced by `run-003`.
  - `run-003`: FireRed `mirrors`, `paths` and Magnet Pull. `chosen-vacant-right` failed on both ROMs because the judge expected the foe to aim at the vacant slot only for a case named exactly `chosen-vacant`. The one line fix is in `tests/lightningrod/run.py`; the logs then passed unchanged.
  - `run-007`: FireRed `existing`, and a live rerun of `chosen-vacant-right`.
  - `run-008`: all four LeafGreen batches, 188 results, no failures.
  - `run-009`: `tests/lightningrod/run.py` on its own, because the Lua it shares changed. 13 of its 34 cases on the FireRed pair, 26/26. The full 34 ran only through `followup.py`.

  The queue plans, and the replay output of `run-002` and `run-003` under the final judge, are in `build/leftover-abilities/` of the `fireleaf-leftover-abilities` worktree.

  **Strict replay (2026-12-31, offline, reviewed).** Replay refuses an incomplete, damaged or misplaced archive. No ROM was built, no stub assembled and no emulator started.

  - Inventory: the expected cases come from the batches in `followup.py`, chosen by `--batch` or `--cases` or by the queue plan beside the folder (the two must agree), plus the controls they are compared with. `cases.json` is only checked against them. An empty inventory, or a missing, duplicate or unknown case, and a missing stock or fixed log, fail the replay.
  - Markers: the first record of a log must be its only `started|1` and the last its only `done|1`, with at least one `menu` record between them. Wrong values, missing or repeated markers, and records after `done|1` fail, as does any `error` record.
  - Records: every record must be a known kind with the right number of fields and valid numbers; records written once, or once per menu, may not repeat or be missing. `validate` in `run.py` does the marker and record checks for live runs and replays of both scripts. A failure names the game, run folder, case, build and record, with its line where there is one, and the other cases are still judged.
  - Identity: the logs carry no ROM identifier, so archived replay checks them against the SHA-256 list recorded after the runs, `fl3-archive.sha256`. `run.py` holds that list's own SHA-256 (`32f3cffe…93df`), so a list made again from changed files is refused; nothing writes or extends the list. The run plan (game and ROM pair), `preflight.json`, both symbol records and each log must match their entries at the same run, folder, build and case. The ROM and ELF files must match when present, as they are in the archive (a copy of the records alone has none). `result.json` and `cases.json` are checked too. A missing, duplicate, ambiguous or differing entry is reported by name, and a log that fails is not judged.
  - `followup.py --archive` always checks identity. `--replay` of either script checks it with `--checksums`, and the folder must sit under its run folder as in the archive; without the option it says the result is not verified. `--archive --unverified` is for judging edited copies and labels its result `UNVERIFIED`.
  - `--archive` replays the folders that make up the table above and checks that every case is counted once per build and game. It replaces FireRed's 12 `run-002` Magnet Pull results with `run-003`, and its two `run-003` `chosen-vacant-right` results with `run-007`. It checks that these are exactly the failures the queue recorded. The 14 replaced logs stay in the archive and are not counted: both failures came from the test setup or judge, not the game. `run-001` was the smoke run and is not part of the totals.

  The gameplay judges alone cannot tell the ROMs apart: they accept all 94 LeafGreen stock logs as FireRed stock logs and the reverse, and many logs exchanged between stock and Definitive. Only the identity check rejects those.

  Commands, from the repository root. `<fl3>` is the archive, `<roms>` is `archive/fireleaf-shared/e292a9818/roms` beside it, and each `--out` folder must be new and outside the archive. `--checksums` defaults to `tests/lightningrod/fl3-archive.sha256`.

  ```powershell
  rtk proxy python tests/lightningrod/followup.py --archive <fl3> --out <new folder>
  ```

  ```powershell
  rtk proxy python tests/lightningrod/run.py --replay --workdir <fl3>/run-009/work --stock <roms>/pokefirered_rev1 --fixed <roms>/pokefireleafdefinitive_firered --checksums
  ```

  ```powershell
  rtk proxy python tests/lightningrod/replay_controls.py --archive <fl3> --out <new folder>
  ```

  | Verified offline replay | FireRed 1.1 (`dd5945db`) | FireRed Definitive (`191b3703`) | LeafGreen 1.1 (`7862c67b`) | LeafGreen Definitive (`2cdba92f`) |
  | --- | --- | --- | --- | --- |
  | `existing` | 34/34 | 34/34 | 34/34 | 34/34 |
  | `abilities` | 30/30 | 30/30 | 30/30 | 30/30 |
  | `mirrors` | 15/15 | 15/15 | 15/15 | 15/15 |
  | `paths` | 15/15 | 15/15 | 15/15 | 15/15 |
  | Total | 94/94 | 94/94 | 94/94 | 94/94 |
  | Legacy `run-009`, not in the total | 13/13 | 13/13 | none | none |

  All 376 archived results match, and 488 of 488 edited logs per game (976) are rejected for the intended reason.

  `replay_controls.py` changes scratch copies and runs each replay as its own process: 191 of 191 behaved as required. Each failing control exited nonzero with the expected diagnostic and no traceback.

  - The 85 earlier controls, with the same exit status and verdict counts: empty, shortened, duplicate and unknown inventories, missing logs, bad and duplicate completion records, logged errors, bad numbers, truncated records and files, repeated and missing records, a damaged control case, a plan or recorded result that disagrees, a missing run folder, and cases counted twice or not at all.
  - Markers, in both games: `started|0`, a missing or second `started`, a record before it, an early `done|1`, `done|1` before the last record, swapped markers, trailing records, and markers with nothing between. The same set runs through `run.py` on FireRed `run-009` and on a plan-less copy of LeafGreen logs.
  - Identity, in both games: `revive-left` logs copied from the other game (each build), every log of the `paths` folder from the other game, and stock and Definitive logs exchanged (`revive-cleared-left` both ways, `foe-direct-left`). Each is rejected by checksum with the other cases still passing, and the same copy passes without the list. Also an edited log, changed plan, preflight, symbol and case records, a wrong ROM file, another ROM pair, and a missing, duplicate, ambiguous, altered, absent or regenerated list.

  The live verdict code was checked with saved logs in place of the emulator; it has not run with mGBA since this change. The stricter marker rule applies there too. The Lua stops its frame loop at `done|1` but leaves its breakpoints set, so a record written before mGBA is stopped would now fail that case. None of the 458 archived logs has one.

  The output is in `build/leftover-abilities/identity-replay/` of the worktree: `matrix.txt` and `matrix-edited-logs/`, `run-009.txt`, `controls.txt` with each control's output in `c/output/`, and `archive-check.txt`. After the replays all 4,741 files in `fl3` matched the recorded list, with none missing or added. The list and the output of the earlier 85-control run stay in `build/leftover-abilities/strict-replay/`.

  Still unresolved or untested: a natural route that leaves data on a foe slot (the `injected-*` cases are only defensive cleanup coverage), and physical hardware, the Game Link Cable, the Wireless Adapter and Pal Park.

  Changed: `tests/lightningrod/followup.py` and `replay_controls.py` (new), `lightning_rod_test.lua`, `run.py` and this entry. No game source, save, link or Pokémon data change.

  **FireLeaf Definitive follow-up: a natural route to a stale foe slot (2027-01-01, reviewed).** No route from ordinary play was found, so natural reproduction stays unresolved. Base: `origin/main` at `fcc085acda676655a89fa361d1e100f46016a0eb`. Its `src`, `include`, `data`, `asm`, `Makefile`, `config.mk` and `ld_script.ld` match `e292a9818`, so the shared build above applies.

  Source trace (inspection, not proof):

  - `givenExpMons` is set only by `Cmd_getexp`, for the party index of an opposing battler, outside link, Trainer Tower, Battle Tower, Safari and e-Reader battles. Its bits are cleared only when a battle starts.
  - `getexp` is reached from `BattleScript_GiveExp` (0 HP), a Pursuit hit on a switching Pokémon and three Spikes scripts. Each needs a faint, so a foe party member gets its bit only by fainting.
  - The cleanup is therefore skipped only if a foe with the same party index faints again. Every battle HP change is copied to the party, healing at the end of a turn or from a held item needs HP above 0, and trainer items target only the Pokémon on the field. No way to revive a foe party member was found, so in singles the same index cannot faint twice. Every `switchineffects` operand in use names the battler that switched in.
  - Two ways to put one party member on both foe slots were considered, both in a trainer double battle. Both rest on `OpponentHandleChoosePokemon`: when `GetMostSuitableMonToSwitchInto` returns no choice, its fallback excludes the members on the field but not the one the partner has already chosen.
  - **Recorded route** (the `collision` cases). Both foes chose to switch under Perish Song. Battler 1 picked Shedinja and battler 3 picked Rhyhorn. Shedinja fainted to Spikes, and its replacement took the party member already selected by the other slot, which had not yet sent it out. The candidates' moves do no damage here, so the fallback made that choice.
  - **Source hypothesis, not recorded by any case.** Both foes faint together and the first replacement faints to Spikes before the second has switched in, so the next choice takes the member the second is still waiting to send out.
  - That needs at least four Pokémon in the foe's party. Every FireRed and LeafGreen double-battle trainer used by a map (26) has exactly two. The other seven `doubleBattle` entries are one-Ekans placeholders that no map or script refers to. The other double battles, link and Trainer Tower, never set the bits.

  Fixture for the route (**not a natural reproduction**: the foe party is four Pokémon the game gives to no double trainer). The foes are a level 10 Rhyhorn (Lightning Rod, Charcoal), a level 5 Rattata, a level 10 Shedinja and a level 50 Snorlax. The player has two level 100 Exploud. The player uses Roar, Perish Song and Spikes from the battle menus; the foe's own code chooses when to switch and what to send in. The forced rolls above apply, and the fixture forces Roar's choice. Nothing writes `givenExpMons` or a battle slot after the battle starts.

  | Case (each on both ROMs of a pair) | Holder's slot | What it shows |
  | --- | --- | --- |
  | `collision-left` | 1 | both foe slots hold party index 0; the copy in slot 3 faints and sets the bit, then the copy in slot 1 faints |
  | `collision-right` | 3 | the same, mirrored: the copy in slot 1 faints first |
  | `collision-cleared-right` | 3 | control: no Spikes, so no duplicate and the slot is cleared |
  | `collision-live-right` | 3 | control: the copy in slot 3 stays on the field |

  Live results (mGBA 0.11.0, the shared `e292a9818` ROMs and ELFs above): 44 of 44 verdicts passed on the first run, 11 on each ROM (5 natural cases from `existing`, 2 `injected-rod-*` and the 4 `collision` cases). "Passed" on retail means the retail behavior appeared. FireRed and LeafGreen gave the same values. The player's probe is a Thunderbolt at the other foe.

  | Case | Retail 1.1 | Definitive |
  | --- | --- | --- |
  | `collision-right`, `-left` | the vacant slot keeps Lightning Rod and Charcoal and takes the Thunderbolt; the other foe loses 0 HP | `HandleFaintedMonActions` clears both; the other foe loses 116 HP |
  | `collision-cleared-right` | `Cmd_getexp` clears the slot; the other foe loses 116 HP | same |
  | `collision-live-right` | the living copy draws the Thunderbolt | same |

  In the collision cases that keep both copies, the copy left over fights on with battle HP while its party HP is 0. That is a side effect of sending one member out twice, which retail trainer data cannot reach. It was not changed. The natural cases kept their earlier results. The `injected-rod-*` cases, the only ones that write `givenExpMons`, again showed the leftover on retail and none on Definitive; they remain separate from the collision cases.

  The new live folders were also replayed offline: 44 of 44 logs pass again and 144 of 144 edited logs are rejected. Evidence is in `build/earthbrown-regression-queue/archive/r6/` in the `poke-earthbrown-master` folder: the plan in `plans/`, the run in `run-001/` with its checksums in `run-001.sha256`, and the replays in `offline/`. Commands, from the repository root:

  ```powershell
  rtk proxy python tests/lightningrod/followup.py --stock <roms>/pokefirered_rev1 --fixed <roms>/pokefireleafdefinitive_firered --batch collision --timeout 300 --workdir <new folder>
  ```

  ```powershell
  rtk proxy python tests/lightningrod/followup.py --replay --workdir <that folder> --batch collision --out <new folder>
  ```

  Offline replay (2027-01-01, no emulator) with the changed `followup.py`: all 376 archived results match with identity verification, and 488 of 488 edited logs per game (976) are rejected. All 4,741 files in `fl3` still match `fl3-archive.sha256`, which is unchanged. `--archive` leaves the `collision` batch out. `replay_controls.py`, run again with these changes, had 191 of 191 controls behave as required.

  **Collision judge tightened (2027-01-01, test only, offline, reviewed).** The judge above accepted the switch picks, Exp. marks, faint checks or Thunderbolt moved after the final battle menu, a foe party HP record missing or written twice, a final HP increase counted as damage, and `continued|0`. For the `collision` cases it now requires:

  - **Order.** The switch picks, Exp. marks, faint checks, Thunderbolt and Lightning Rod message must be exactly those of the R6 logs, in that sequence and under the same turn. With Spikes: both voluntary picks at the start of turn 5; Shedinja's mark and battler 1's replacement in turn 5; the other slot's two faints in turns 6 and 7; the faint check of the slot under test in turn 8; Thunderbolt in turn 9. `collision-cleared-right` has no Spikes mark or replacement in turn 5, faints Shedinja in turn 6 and also marks the slot under test in turn 8. `collision-live-right` has no turn 8 faint and fires Thunderbolt in turn 8. The picks, marks and faint checks are the same in both games and builds.
  - **HP.** One `foes` record per menu, with no negative value and nothing in members 5 and 6. Menu and slot records agree for all four battlers, and each agrees with its party record. The one exception is the fixture's shared party index 0: at menu 6 the party record matches slot 3, the copy sent out last, and after the other copy faints it is 0 while the copy in the slot under test keeps its menu 6 HP. The other foe must be the same party member before and after the probe, lose HP when the Thunderbolt reaches it and lose exactly 0 when Lightning Rod redirects it.
  - **Completion.** One `continued|1`, on the line right before `done|1`.

  Results with the tightened judge:

  | Check | Result |
  | --- | --- |
  | R6 verdicts, six folders of `r6/run-001`, recorded plan selections | 44/44 |
  | R6 edited logs that existed before | 144/144 rejected |
  | New controls on the 16 collision logs (both games, both builds, slots 1 and 3) | 380/380 rejected for the intended reason |
  | FL3 verdicts, `--archive` with identity verification | 376/376 |
  | FL3 edited logs | 976/976 rejected |
  | `replay_controls.py` | 191/191 behaved as required |

  Each of the 16 unchanged logs passes both the old and the new judge. The new controls on both:

  | New controls | Made | Old judge accepted | New judge, intended reason |
  | --- | --- | --- | --- |
  | Order: picks, marks, faint checks or Thunderbolt moved after the final menu; redirect message moved; records swapped, dropped or added | 120 | 120 | 120 |
  | HP: record missing, duplicated or short; menu, slot or party value off; final increase; damage inverted; target changed; shared index and leftover copy | 180 | 120 | 180 |
  | Completion: `continued\|0`, missing, duplicated, before the final menu's records, after `started\|1` | 80 | 48 | 80 |

  The old judge already rejected the short record, the inverted damage and a missing or duplicate marker, and some `hp-menu`, `hp-increase` and `hp-target` copies.

  Commands, from the repository root, with `$q` set to the `build/earthbrown-regression-queue/archive` folder of `poke-earthbrown-master`. Run the first once for each of `firered-collision`, `firered-existing`, `firered-injected` and the three `leafgreen` folders:

  ```powershell
  rtk proxy python -B tests/lightningrod/followup.py --replay --workdir $q/r6/run-001/<folder> --out build/collision-judge/r6/<folder>
  ```

  ```powershell
  rtk proxy python -B build/collision-judge/compare_judges.py $q/r6/run-001 build/collision-judge/r6
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/followup.py --archive $q/fl3 --out build/collision-judge/fl3-replay
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/replay_controls.py --archive $q/fl3 --out build/collision-judge/fl3-controls
  ```

  Checksums, in Git Bash. All 414 files listed in `r6/run-001.sha256` match (the run's private mGBA copies are not listed), and all 4,741 files in `fl3` match `fl3-archive.sha256`. The list has CRLF line ends, which `tr` removes:

  ```bash
  cd <archive>/r6 && sha256sum -c --quiet run-001.sha256
  ```

  ```bash
  cd <archive>/fl3 && tr -d '\r' < <checkout>/tests/lightningrod/fl3-archive.sha256 | sha256sum -c --quiet -
  ```

  `compare_judges.py`, the copy of the old `followup.py` and `run.py` it needs (`old/`), the edited copies and the replay output are in `build/collision-judge/`, which Git ignores. No ROM was built, no stub assembled and no mGBA started.

  Changed: `tests/lightningrod/followup.py`, `lightning_rod_test.lua`, `run.py` and this entry. No game source, save, link or Pokémon data change. Pending: physical hardware, the Game Link Cable, the Wireless Adapter, actual linked battles and Pal Park.

  **Collision judge: snapshot block, party indexes and HP (2027-01-01, offline, reviewed).** The judge above still passed three kinds of damaged collision log. It now refuses each, for all four collision cases on both builds:

  - A menu snapshot (`menu`, `slots|menu`, `items`, `pp`, three `party` records, `index`, `ids`, `flags`, `foes`) must be one unbroken block. `turnMenu` writes it without letting the game run, so nothing can belong among those lines. A Thunderbolt moved there kept its menu count and event order. The records must also be in the order listed (see the exact order section below). Diagnostic: `menu snapshot 9 is broken: line 529, wanted the 'slots|menu' record, found 'act|2|85|1'`.
  - No `index` record may hold a negative party index. This is checked before anything is looked up by one; Python resolved a negative foe index to an entry counted from the end of the foe record. Diagnostic: `negative party index at menu 3: [0, -3, 1, 1]`.
  - No menu, battler, player party or foe party HP may be negative, even when the records agree. Diagnostic: `negative HP at menu 10: menu record [-1, 193, 335, 0], battler record [-1, 193, 335, 0], player party record [-1, 335, 0]`.

  Zero HP, the valid party index rules and the shared index exception are unchanged. The three checks apply to collision cases only; the judges of the other batches are as before. A log refused by one of them is reported for that reason alone.

  `tests/lightningrod/collision_replay_controls.py` (new) edits copies of the 16 collision logs (both games, both builds, slots 1 and 3) and judges each with the judge before and after. It gave the same counts with the two new functions turned off and with a saved copy of the previous `followup.py`. All 16 unchanged logs pass both.

  | New controls | Made | Old judge accepted | New judge, intended reason |
  | --- | --- | --- | --- |
  | Required: Thunderbolt moved inside its preceding snapshot | 16 | 16 | 16 |
  | Required: foe party index replaced by the negative one for the same entry (menu 3) | 16 | 16 | 16 |
  | Required: one player Pokémon's HP `-1` in its menu, battler and party records (final menu) | 16 | 16 | 16 |
  | Block: a pick, mark or faint check moved inside a snapshot; Thunderbolt moved to just before `foes` | 60 | 60 | 60 |
  | Foe HP `-1` in agreeing menu, battler and foe records; player party index negative | 32 | 0 | 32 |

  The block row has 12 marks, not 16: in `collision-cleared-right` no mark is the first event after a menu, so it cannot be moved without changing the event order. The old judge already rejected the last row, as HP or foe record disagreements.

  | Replay with the new checks | Result |
  | --- | --- |
  | R6 verdicts, six folders of `r6/run-001`, recorded plan selections | 44/44 |
  | FL3 verdicts, `--archive` with identity verification | 376/376 |
  | Total verdicts | 420/420 |
  | R6 edited logs that existed before | 144/144 rejected |
  | Earlier collision controls | 380/380 rejected for the intended reason; `compare_judges.py` gave the same table as above |
  | FL3 edited logs | 976/976 rejected |
  | `replay_controls.py` | 191/191 behaved as required |

  Commands, from the repository root, with `$q` as above. `--out` must be a new or empty folder:

  ```powershell
  rtk proxy python -B tests/lightningrod/collision_replay_controls.py --run $q/r6/run-001 --out build/collision-judge/snapshot-controls
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/collision_replay_controls.py --run $q/r6/run-001 --out build/collision-judge/snapshot-controls-saved-judge --old-judge build/collision-judge/before-snapshot/followup.py
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/followup.py --replay --workdir $q/r6/run-001/<folder> --out build/collision-judge/r6-snapshot/<folder>
  ```

  ```powershell
  rtk proxy python -B build/collision-judge/compare_judges.py $q/r6/run-001 build/collision-judge/r6-snapshot
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/followup.py --archive $q/fl3 --out build/collision-judge/fl3-replay-snapshot
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/replay_controls.py --archive $q/fl3 --out build/collision-judge/fl3-controls-snapshot
  ```

  The `sha256sum` commands above matched before and after: 414 files in `r6/run-001` and 4,741 in `fl3`. The previous judge (`before-snapshot/`), edited copies and output are in the ignored `build/collision-judge/`. No ROM was built, no stub assembled and no mGBA started.

  Remaining limits: these are checks of saved logs, not new gameplay evidence. The block check covers menu snapshots only. Between snapshots, order is checked only for picks, marks, faint checks, the Thunderbolt and the redirect message, not for `write`, `lookup` or `asked` records. Natural reproduction stays unresolved. Physical hardware, the Game Link Cable, the Wireless Adapter, actual linked battles and Pal Park are still pending.

  Changed: `tests/lightningrod/followup.py`, `collision_replay_controls.py` (new) and this entry. No game source, save, link or Pokémon data change.

  **Collision judge: exact snapshot record order (2027-01-01, offline, reviewed).** The block check above refused an unrelated event inside a snapshot but accepted two snapshot records that had changed places; swapping `items` and `pp` passed on all 16 collision logs. `snapshot_order()` in `tests/lightningrod/followup.py` now requires the sequence `turnMenu` writes:

  `menu`, `slots|menu`, `items`, `pp`, `party|0`, `party|1`, `party|2`, `index`, `ids`, `flags`, `foes`

  The first record out of order is reported with the snapshot number, line, wanted record and found record (cut to 40 characters): `menu snapshot 3 is broken: line 169, wanted the 'items' record, found 'pp|...'`. An inserted event is still refused by the same check. It applies to collision cases only. The index, HP and completion checks are unchanged.

  `collision_replay_controls.py` gained a `swap` group, counted apart from its other groups. Each edit changes the places of two records of the third menu snapshot and leaves every other line alone, in all 16 logs (both games, stock and fixed, slots 1 and 3). The new judge must give the whole diagnostic, including line and both records. All 16 unchanged logs pass.

  | Swapped records | Made | Previous judge accepted | New judge, exact diagnostic |
  | --- | --- | --- | --- |
  | `items` and `pp` (adjacent) | 16 | 16 | 16 |
  | `party\|0` and `party\|1` (adjacent) | 16 | 16 | 16 |
  | `party\|1` and `party\|2` (adjacent) | 16 | 16 | 16 |
  | `party\|0` and `party\|2` | 16 | 16 | 16 |
  | `slots\|menu` and `flags` | 16 | 16 | 16 |
  | `index` and `foes` | 16 | 16 | 16 |
  | Total | 96 | 96 | 96 |

  "Previous judge" is the saved `followup.py` from just before this change (`before-order/`), run by `prior_on_swaps.py`. The controls script's own old judge, with the snapshot and HP checks off or from `before-snapshot/`, accepted all 96 too.

  | Replay with the exact order | Result |
  | --- | --- |
  | R6 verdicts, six folders of `r6/run-001` | 44/44 |
  | FL3 verdicts, `--archive` with checksum verification | 376/376 |
  | Total verdicts | 420/420 |
  | Earlier groups of `collision_replay_controls.py` (required, event, other) | 48/48, 60/60, 32/32 |
  | R6 edited logs | 144/144 rejected |
  | Earlier collision controls, and `compare_judges.py` | 380/380 rejected for the intended reason |
  | FL3 edited logs | 976/976 rejected |
  | `replay_controls.py` | 191/191 behaved as required |

  The output of the six R6 replays, the FL3 replay, `replay_controls.py` and `compare_judges.py` matches the previous run line for line, apart from the output folder names.

  Commands, from the repository root, with `$q` as above. `--out` must be a new or empty folder:

  ```powershell
  rtk proxy python -B tests/lightningrod/collision_replay_controls.py --run $q/r6/run-001 --out build/collision-judge/snapshot-controls-order
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/collision_replay_controls.py --run $q/r6/run-001 --out build/collision-judge/snapshot-controls-order-saved-judge --old-judge build/collision-judge/before-snapshot/followup.py
  ```

  ```powershell
  rtk proxy python -B build/collision-judge/prior_on_swaps.py $q/r6/run-001
  ```

  Run this once for each of `firered-collision`, `firered-existing`, `firered-injected` and the three `leafgreen` folders:

  ```powershell
  rtk proxy python -B tests/lightningrod/followup.py --replay --workdir $q/r6/run-001/<folder> --out build/collision-judge/r6-order/<folder>
  ```

  ```powershell
  rtk proxy python -B build/collision-judge/compare_judges.py $q/r6/run-001 build/collision-judge/r6-order
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/followup.py --archive $q/fl3 --out build/collision-judge/fl3-replay-order
  ```

  ```powershell
  rtk proxy python -B tests/lightningrod/replay_controls.py --archive $q/fl3 --out build/collision-judge/fl3-controls-order
  ```

  SHA-256 hashes of all 41,755 files under `r6/` and `fl3/`, taken before and after, are identical, and the `sha256sum` commands above still match (414 files listed for `r6/run-001`, 4,741 for `fl3`). No ROM was built, no stub assembled and no mGBA started.

  Scope: the check reads the order of records within a collision log's menu snapshots. It does not judge their values, and order between snapshots is checked only as before. These are checks of saved logs, not new gameplay evidence. Natural reproduction stays unresolved. Physical hardware, Game Link Cable and Wireless Adapter link testing, actual linked battles and Pal Park are still pending.

  Changed: `tests/lightningrod/followup.py`, `collision_replay_controls.py` and this entry. No game source, save, link or Pokémon data change.

- [x] **Stale Special Defense in doubles** — Refresh the right-hand battler's Special Defense after leveling up. **Reviewed 2026-12-27.**

  Cause: after a level up, `Cmd_getexp` (`src/battle_script_commands.c`) copies the new party stats into the battle structure with one block per player position. Battler 0 (player's left) copies every stat. Battler 2 (player's right) copies Speed a second time where Special Defense belongs, so its Special Defense stays at the old value while the battle reads it. The party record is correct. The battler and party indices are correct too: each block tests `gBattlerPartyIndexes[n] == expGetterMonId`, so it follows whichever party slot holds that position. Only Special Defense is affected; level, HP, max HP, Attack, Defense, Speed and Sp. Atk matched the party record.

  Change (`EARTHBROWN` only): the existing `BUGFIX` branch, which copies Special Defense to battler 2, now also applies to EarthBrown. HP, stat stages and the level-up script are unchanged. No save, link packet or Pokémon record data changes.

  Changed: `src/battle_script_commands.c`, `tests/spdef/run.py` and `spdef_test.lua` (new, using the stub from `tests/roamer/`), this file and the [compatibility guide](earthbrown-compatibility.md).

  Link scope: `Cmd_getexp` skips to its end when `BATTLE_TYPE_LINK` is set (also Trainer Tower, Battle Tower, Safari and e-Reader battles), so link battles cannot reach the copy and no extra guard was added. In `link-right` the flag is set in a local mGBA battle while the faint is handled: no ROM gave Exp. Points or a level. No two-console battle was run.

  Evidence (mGBA 0.11.0, `tests/spdef/`): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. Other sessions were editing this tree, so the pre-fix and fixed EarthBrown ROMs were built from one private copy of it (including their unreviewed changes), differing only in this guard. They differ in 24 bytes, `0x08022446`–`0x0802245d`, inside `Cmd_getexp`. SHA-1: FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`, pre-fix `4492e1e6da66852ae8725978abe240f56c3a7f00`, fixed `277dfd2622a39be9e5b8a5de0e640c94649faa37`. All six cases passed on all three, where a pass for stock and pre-fix means the stale value appears in `level-right`. A second run, with the fixed ROM replaced by a build of the live checkout (SHA-1 `517fbe0388911b2f73a5ba6a991c46a2b375dea7`), also passed every case.

  ```powershell
  rtk proxy python tests/spdef/run.py --mgba build/spdef-test/mgba/mGBA.exe --stock build/spdef-test/stock/pokefirered_rev1 --prefix build/spdef-test/prefix/pokeearthbrown --fixed build/spdef-test/fixed/pokeearthbrown
  ```

  Each case starts a new game with no save file. The leveler is a Hypno and its partner a level 70 Machamp, against a trainer's level 70 Chansey (battler 1, knocked out) and level 18 Jolteon (battler 3, BubbleBeam). Setup calls game functions and patches the Twins' table entry in the emulator's copy of the ROM; moves come from the battle menus. In `level-left` and `level-right`, Jolteon attacks once before Amnesia, once after it, and once after the level up. No critical hit, full damage and no added effect are forced. The knockout gives each doubles Pokémon 1,912 Exp. Points (3,825 in singles; none in `link-right`). `build/spdef-test/mgba/` is a private copy of `C:\mGBA-0.11.0`, so that concurrent harnesses do not share `qt.ini`.

  `level-right`: battler 2, party slot 1, Hypno level 10 → 14.

  | Value | Before | After: party, all ROMs | After: battle, FireRed 1.1 and pre-fix | After: battle, fixed |
  | --- | --- | --- | --- | --- |
  | HP / max HP | 18 / 38 | 19 / 50 | 19 / 50 | 19 / 50 |
  | Attack, Defense | 23, 19 | 30, 24 | 30, 24 | 30, 24 |
  | Speed, Sp. Atk | 19, 18 | 25, 24 | 25, 24 | 25, 24 |
  | **Sp. Def** | **28** | **37** | **28 (stale)** | **37** |
  | BubbleBeam after the level up (Amnesia +2) | 11 damage before it | — | 11 damage | 8 damage |

  The stale value was still there at the next two action menus. The partner (battler 0, Machamp) was 215 / 215 HP, 198 Atk, 120 Def, 100 Speed, 98 Sp. Atk, 145 Sp. Def before and after, in party and battle data.

  `level-left`, identical on all three ROMs: battler 0, party slot 0, Hypno level 10 → 14.

  | Value | Before | After: party and battle |
  | --- | --- | --- |
  | HP / max HP | 20 / 38 | 21 / 49 |
  | Attack, Defense | 21, 19 | 27, 25 |
  | Speed, Sp. Atk, Sp. Def | 21, 20, 31 | 27, 26, 41 |
  | BubbleBeam damage with Amnesia | 10 | 8 |

  The partner (battler 2) stayed at 206 / 206 HP, 174 Atk, 130 Def, 103 Speed, 112 Sp. Atk, 149 Sp. Def.

  Controls, identical on all three ROMs:

  | Case | Outcome |
  | --- | --- |
  | `nolevel-left`, `nolevel-right` | level 30 Hypno gains the Exp. Points without leveling; Sp. Def stays 83 (left) and 74 (right) |
  | `singles-level` | level 10 → 16; Sp. Def 31 → 46 in party and battle, and the next BubbleBeam reads 46 |
  | `link-right` | no Exp. Points or level; Sp. Def stays 28 |

  In `level-left` and `level-right` the Sp. Def stage from Amnesia (+2) was unchanged across the level up. Every level-up case raised HP by the max HP gained, and every attack's damage matched the battle formula for the Sp. Def it read.

  Untested:

  - [ ] Two-console cable and Wireless Adapter battles, including Union Room.
  - [ ] Physical hardware.
  - [x] A level up after switching, where the position holds a party slot other than 0 or 1. Run in the FireLeaf follow-up below.
  - [x] A transformed battler 2 that levels up. By source inspection its copied Sp. Def is now replaced by its own party value, as its other stats already are and as battler 0's are. Run in the FireLeaf follow-up below.

  The other regression suites were outside this focused run.

  Independent Codex review reran all six mGBA cases on each of the three archived ROMs with private emulator settings. All 18 passed. On stock and pre-fix EarthBrown, right-hand Hypno's battle Special Defense stayed at 28 after the party stat reached 37, and the next BubbleBeam dealt 11 damage. The fixed ROM used 37 and took 8 damage. The private EarthBrown ROMs differ by 24 bytes inside `Cmd_getexp`, and the stock ROM matches `firered_rev1.sha1`. The emulator link flag prevented experience gain on all three ROMs.

  **FireLeaf Definitive follow-up (2026-12-31, reviewed).** Switching and Transform, on FireRed and LeafGreen. No unaddressed defect was found, and no game code changed.

  EarthBrown-specific assumptions in the text above, which is left as written:

  - "Change (`EARTHBROWN` only)": in this tree the guard in `Cmd_getexp` is `BUGFIX || FIRELEAF_DEFINITIVE`.
  - The [compatibility guide](earthbrown-compatibility.md) link has no target here; the guide is [compatibility.md](compatibility.md).
  - `rtk make earthbrown`, the `pokeearthbrown` paths in the command, the fixed and pre-fix SHA-1s and the 24-byte difference all belong to EarthBrown builds.
  - It ran FireRed only. No pre-fix Definitive ROM was built for this follow-up; stock retail is the stale control.

  Source `e292a98189f3f8da873d5d014653374d1073476a` with test-only changes: `tests/spdef/run.py`, `spdef_test.lua` and the new `replay.py`. ROMs and ELFs are the shared build of that revision, in which both `compare_firered_rev1` and `compare_leafgreen_rev1` reported `OK`. Every ROM is 16,777,216 bytes (linked: 15,403,808 FireRed, 15,404,564 LeafGreen).

  | ROM | ROM SHA-1 | ELF SHA-1 |
  | --- | --- | --- |
  | `pokefirered_rev1` | `dd5945db9b930750cb39d00c84da8571feebf417` | `4041a9a0a485d0ccfa11809408f111891c619de8` |
  | `pokeleafgreen_rev1` | `7862c67bdecbe21d1d69ce082ce34327e1c6ed5e` | `20d433a4941f3f620345fde5524ab825e8b0eddd` |
  | `pokefireleafdefinitive_firered` | `191b37030d2f436337865d1fbb7f9cb291425498` | `1f47bda38bde7451cdd8c85b697d8cc5d9c32ec3` |
  | `pokefireleafdefinitive_leafgreen` | `2cdba92f773c7d051a46b1f738b365c2a300d404` | `21574d35d32fa4c1689c11d68429ecb6034fae08` |

  EWRAM ends at `0x0203FBB0` (stock) and `0x0203FBB4` (Definitive) in the matching ELFs, below the fixture at `0x0203FC00`-`0x0203FE20`.

  New cases. Each starts a new game with no save file and uses the same setup shortcuts as above (game functions called from a stub, the Twins' table entry patched in the emulator's copy of the ROM, fixed RNG seeds, no critical hit, full damage). The switch, Transform, knockout and level up go through the battle menus and the normal game path.

  - `switch-*`: a level 50 Snorlax holds the position and switches to a Hypno in party slot 2. Three party members share the Exp. Points (1,275 each). Jolteon is level 18 and uses Water Gun.
  - `transform-*`: a Ditto transforms into the foe's Chansey, copying Sp. Def 152. Two share the Exp. Points (1,912 each). Jolteon is level 14 and uses Water Gun.
  - `*-left` is the left-slot control (battler 0). `*-nolevel` is a level 30 battler 2 that gains Exp. Points without a level.

  Values are identical on FireRed and LeafGreen. "Sp. Def" is the leveler's; "damage" is the Water Gun hit after the award.

  | Case | Battler, party slot | Level | Party Sp. Def | Battle before award | Battle after: retail / Definitive | Damage: retail / Definitive |
  | --- | --- | --- | --- | --- | --- | --- |
  | `switch-right` | 2, 2 | 10 to 13 | 28 to 34 | 28 | **28 (stale)** / 34 | 13 / 11 |
  | `switch-left` | 0, 2 | 10 to 13 | 28 to 34 | 28 | 34 / 34 | 11 / 11 |
  | `switch-right-nolevel` | 2, 2 | 30 | 74 | 74 | 74 / 74 | 6 / 6 |
  | `transform-right` | 2, 1 | 10 to 14 | 14 to 18 | 152 (copied) | **152 (copy kept)** / 18 | 3 / 12 |
  | `transform-left` | 0, 0 | 10 to 14 | 17 to 22 | 152 (copied) | 22 / 22 | 10 / 10 |
  | `transform-right-nolevel` | 2, 1 | 30 | 34 | 152 (copied) | 152 / 152 | 3 / 3 |

  **Gameplay difference to review:** in retail, a transformed right-hand Pokémon that levels up gets its own Attack, Defense, Speed and Sp. Atk back but keeps the copied Sp. Def. Definitive also restores its own Sp. Def, as retail does on the left, so here it takes 12 damage instead of 3. This follows from the existing fix.

  The six earlier cases also passed on both games. `level-right` matched the values above: Sp. Def 28 to 37, retail stays at 28, BubbleBeam 11 against 8.

  Results (mGBA 0.11.0, private portable copy, one process at a time through the shared queue):

  - Live: 48 of 48 passed (12 cases, stock and Definitive, both games).
  - Replay of the unchanged logs: 48 of 48 passed. Damaged copies: 166 of 166 rejected for the stated reason (83 per game). They leave Sp. Def stale, substitute the lead's or partner's value, remove or reorder the switch or Transform record, remove the award or level up records, change the value too early or refresh without a level, and judge one build's log as the other's.
  - `run-001` is marked failed. Its live steps passed, but its FireRed replay reported one missed control: the older `level-right` judge rejected the substituted value as "stale Special Defense is 145", a phrase `replay.py` did not accept. After adding that phrase, `replay.py` was rerun on the same logs outside the queue (no emulator), giving the replay totals above. `run.py` and the Lua script did not change.

  Archives are under `C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive`: `fl4\run-001` (plan, result, source patch, ROMs, logs, screenshots), `fl4\replay-002` (replay log and script) and `fireleaf-shared\e292a9818` (build and comparison logs).

  Replay, from this tree (reads the logs only):

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl4\run-001"; python tests/spdef/replay.py "$a\work-firered" "$a\work-leafgreen"
  ```

  Live rerun for FireRed (needs the shared mGBA slot; for LeafGreen change both ROM names and the work folder):

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl4\run-001"; python tests/spdef/run.py --mgba "$a\mgba\mGBA.exe" --workdir build/spdef-test/rerun-firered --stock "$a\roms\pokefirered_rev1" --fixed "$a\roms\pokefireleafdefinitive_firered" --timeout 180
  ```

  **Completion and record checks (2026-12-31, reviewed).** Test code only: `tests/spdef/run.py` and `replay.py` changed after `run-001`; the Lua script, game code and ROMs did not. No ROM was built, no stub assembled and mGBA was not started.

  The earlier verdict accepted `done|0`, a repeated `done|1` and a missing `started`, and a nonnumeric `hit` field raised `ValueError`. The live run, `--replay` and `replay.py` now share one verdict (`assess` in `run.py`):

  - `started|1` must be the first line and `done|1` the last, each once. Any `error` record fails.
  - Every record must be a known kind with its field count and numeric fields. A second `party` or `battler` record for the same tag and slot fails; repeated `levelup`, `hit`, `award` and `linkflag` records are still allowed.
  - A failure names the game, build and case, and the line where one is at fault. A missing record is reported without a traceback and the other cases are still judged.
  - If a stock log cannot be judged, the Definitive verdict for that case fails with `stock comparison not run`.

  The switch, Transform, award, level up and damage assertions are unchanged.

  Offline replay of the `fl4\run-001` logs. This is a separate result: `run-001` itself stays recorded as failed.

  | | FireRed | LeafGreen |
  | --- | --- | --- |
  | Unchanged logs (12 cases, stock and Definitive) | 24/24 | 24/24 |
  | Existing damaged copies, rejected for the stated reason | 83/83 | 83/83 |
  | New broken logs (12 edits on each of the 24 logs), rejected for that reason alone | 288/288 | 288/288 |
  | Verdicts as expected in two scratch copies holding damaged logs | 48/48 | 48/48 |
  | `run.py --replay` | 24/24 | 24/24 |

  - The 24 verdicts per game cover the switch-in, Transform, left-slot and no-level cases. The replay and existing control lines are identical to `fl4\replay-002`'s apart from the added game name.
  - The 12 new edits: no `started`, no `done`, two of each, `started|0`, `done|0`, the two markers exchanged, a logged error, a nonnumeric `hit` field, a cut short `battler` record, a wrong duplicate `battler` record ahead of the real one and removed `party` records.
  - SHA-256 of the 63 log, JSON, script and patch files under `fl4`, including all `run.log` files, was the same before and after.

  Evidence is in `C:\Users\Michael\Documents\fireleaf-doubles-spdef\build\spdef-test\replay-003` (ignored by git): `replay.log`, `run-replay-firered.log`, `run-replay-leafgreen.log`, the two scripts as run and `archive-sha256-before.txt` / `-after.txt`.

  The `replay.py` command above repeats the controls. The live verdict on the stored logs:

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl4\run-001"; python -B tests/spdef/run.py --replay --workdir "$a\work-firered"
  ```

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl4\run-001"; python -B tests/spdef/run.py --replay --workdir "$a\work-leafgreen" --stock pokeleafgreen_rev1 --fixed pokefireleafdefinitive_leafgreen
  ```

  Not run: a live mGBA pass with the changed `run.py`, so its new end-of-run wait has not been exercised against a running emulator.

  Still pending: two-console cable and Wireless Adapter battles, physical hardware and Pal Park. Switch and Transform were not combined, only Sp. Def-changing level ups from level 10 were run, and no other moves that change the battle copy (such as Role Play or Skill Swap) were checked with a level up.

  **Replay hardening (2027-01-01, reviewed).** Test code only: `tests/spdef/run.py` and `replay.py`. The Lua script, game code and ROMs did not change. No ROM was built, no stub assembled and mGBA was not started. Only the archived `fl4\run-001` logs were read.

  Three review gaps, each reproduced on both games before the fix:

  - Moving the final Water Gun hit ahead of the first Exp. award in `switch-right` or `transform-right` still passed. Now the last attack must come after every `award` and `levelup` record, every `awardN` and `lvlN` snapshot and the menu snapshot before it (`menu3`; `menu2` in singles), and those must be present. No-level cases need the award and menu records. `link-right` needs every `linkflag` record and `menu3`. This applies to all 12 cases.
  - A well-formed stock `level-right` log with the stale Sp. Def at 27 failed, but its Definitive case passed against it. Definitive is now compared only with a stock log whose own verdict passed; otherwise it reports `stock comparison not run` and the run exits nonzero. This replaces the narrower "cannot be judged" rule above.
  - A 5,000-digit battler ID raised `ValueError`. Syntax, length and range are now checked before any `int()`, and the failure names the record and line. Ranges: battler 0-3, party slot 0-5, stat stages 0-12, link flag 0-2, damage -65535 to 65535, otherwise the 8, 16 or 32 bits that `spdef_test.lua` reads.

  Two limits found while checking those fixes, closed the same day:

  - A last attack moved after `menu4` still passed. It must now also come before the menu snapshot that follows it (`menu4`; `menu3` in singles).
  - The verdict did not judge every snapshot: of 27,454 one-off edits per game, a log's own verdict accepted 8,681, and 32 of the stock ones also passed Definitive. The snapshots must now be the case's own, in order. Each record must equal the one before it after the damage, Exp. Points, level up, switch, Transform or stat change in between; the first is checked against the fixture. The verdict also checks every `award` and `levelup` record and the foe's battler, level and Sp. Atk in every `hit`. The stats a level up gives are read from the log, and battle stats must match the party record as before. When the last attack is out of place, only the order is reported and the snapshot chain is not judged.

  Offline results on the `fl4\run-001` logs. `run-001` itself stays recorded as failed.

  | | FireRed | LeafGreen |
  | --- | --- | --- |
  | Unchanged logs | 24/24 | 24/24 |
  | Existing damaged copies | 83/83 | 83/83 |
  | Existing malformed logs | 288/288 | 288/288 |
  | Existing isolation verdicts | 48/48 | 48/48 |
  | New: last attack moved, rejected for that reason alone | 126/126 | 126/126 |
  | New: bad numeric values, rejected for that reason alone | 4,264/4,264 | 4,264/4,264 |
  | New: values at each end of a range, accepted by the format check | 2,132/2,132 | 2,132/2,132 |
  | New: one-off edits and removed snapshots, rejected by the log's own verdict | 27,694/27,694 | 27,694/27,694 |
  | New: stock logs wrong after the level up fail and leave the comparison not run | 12/12 | 12/12 |
  | New: the same with only the `award2` snapshot wrong (cases with a level up) | 7/7 | 7/7 |
  | New: isolation verdicts beside wrong stock logs | 48/48 | 48/48 |
  | New: isolation verdicts beside oversized values | 48/48 | 48/48 |
  | `run.py --replay` | 24/24 | 24/24 |

  - The 126 moved-attack copies are 78 with it ahead of evidence and 48 with it inside or past the following menu. They include all of these for `switch-right` and `transform-right` on stock and Definitive.
  - The bad values are 5,000 digits, 5,000 digits plus a letter and one past each end of the range, in every numeric field of the first record of each kind in each log.
  - The one-off copies change each numeric field of each record by one, lower and higher, or remove one whole snapshot.
  - The existing verdict, control, malformed-log and isolation lines are identical to those from the scripts as they were before these changes.
  - The four `fl4\run-001\smoke` logs, not used to write the snapshot chain, pass.
  - With one fix removed at a time from a scratch copy (FireRed logs), its controls fail. Without the order checks 0/126 moved attacks are caught, and without only the following-menu check 78/126. Without the snapshot chain 10,373/27,694 one-off copies and 0/7 `award2` logs are caught. With failed stock logs reused, 0/12 and 0/7 wrong stock logs are caught. Without the range check `replay.py` stops on the `ValueError`.
  - All 477 files under `fl4\run-001` match the coordinator's `fl4-run-001.sha256.json` after the runs.

  Evidence is in `C:\Users\Michael\Documents\fireleaf-doubles-spdef\build\spdef-test\replay-005` (ignored by git): the three replay logs, the scripts as run, `mutate.log`, `original.log` (the five reported edits through `run.py --replay`), `sweep.log`, `limits.log` and `manifest-check.txt`. `replay-004` holds the run before the two limits were closed.

  Commands, from this tree. `replay.py` takes about a minute and a half for both games.

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl4\run-001"; python -B tests/spdef/replay.py "$a\work-firered" "$a\work-leafgreen"
  ```

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl4\run-001"; python -B tests/spdef/run.py --replay --workdir "$a\work-firered" --stock pokefirered_rev1 --fixed pokefireleafdefinitive_firered
  ```

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl4\run-001"; python -B tests/spdef/run.py --replay --workdir "$a\work-leafgreen" --stock pokeleafgreen_rev1 --fixed pokefireleafdefinitive_leafgreen
  ```

  ```powershell
  $q = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive"; python -I -B build/spdef-test/replay-005/check_manifest.py "$q\coordinator\fl4-run-001.sha256.json" "$q\fl4\run-001"
  ```

  ```powershell
  git diff --check
  ```

  Remaining limits:

  - A stock log's own verdict still accepts some edits that the one-off copies do not make. The same higher Attack in every record after the last level up passes it, as does a `levelup` record moved ahead of the first award. In both tests the Definitive comparison then failed. Matching edits to both stock and Definitive logs can pass; the paired comparison is not an independent absolute stat or event-order oracle.
  - The fixture's Exp. amounts and foe values are written into `run.py`, so a change to the fixture has to update them.
  - Ranges are what the log can hold, not what the game can produce.
  - The changed `run.py` has not had a live mGBA pass.
  - Physical hardware, Game Link Cable, Wireless Adapter and Pal Park testing are still pending.

  **Edge cases (2027-01-01, job R5, reviewed).** No defect found. Test code only: `tests/spdef/edge.py` (new), `run.py`, `replay.py`, `spdef_test.lua` and this entry. No game code changed and no ROM was built. Source `fcc085acda676655a89fa361d1e100f46016a0eb`; the ROMs and ELFs are the shared `e292a9818` pairs listed above (hashes rechecked on the copies used).

  New cases. Each starts a new game with no save file, in a trainer double battle. The party is created by function calls with fixed IVs, personalities and the Calm nature (+Sp. Def, -Attack), the Twins' table entry is patched in the emulator's copy of the ROM, and the foe's target, no critical hit, full damage, accuracy and no added effect are forced. Switch, Transform, Skill Swap, knockout and level up go through the battle menus. `edge.py` works out every record of each log from those inputs, base stats and the game's formulas, so no value is taken from a log. Each snapshot records the party stats and Exp., the battle stats and stages, every party slot's species and personality, and the species, Ability, types and personality of battlers 0, 2 and 3.

  - `combo-*`: a level 50 Snorlax switches to a level 10 Ditto (party slot 2, personality 170), which Transforms into the level 70 Chansey. The partner then knocks Chansey out. Three party members get 1,275 Exp. each. Foe: level 14 Jolteon, Water Gun.
  - `lv24-right`: a level 24 Hypno gets 1,912 Exp. and reaches 25 (15,736 of 15,625). Foe: level 40 Jolteon, Water Gun.
  - `lv25-right`: the no-level control. The same Hypno at level 25 ends at 17,537 Exp., 39 short of level 26.
  - `swap-*`: a level 17 Hypno uses Skill Swap (TM48) on a level 20 Dewgong, reaches 18, then uses it again. Dewgong uses Aurora Beam.
  - `*-left` is the left-slot control (battler 0).

  "Sp. Def" and "damage" are the leveler's; the damage is the first hit that reads the value held after the level up, with the leveler's own Ability back in the `swap-*` cases. All four ROMs passed every case, and FireRed and LeafGreen gave the same values.

  | Case | Battler, party slot | Level | Party Sp. Def | Battle after level up: retail / Definitive | Damage: retail / Definitive |
  | --- | --- | --- | --- | --- | --- |
  | `combo-right` | 2, 2 | 10 to 13 | 18 to 23 | **152 (copy kept)** / 23 | 3 / 10 |
  | `combo-left` | 0, 2 | 10 to 13 | 18 to 23 | 23 / 23 | 10 / 10 |
  | `lv24-right` | 2, 1 | 24 to 25 | 73 to 77 | **73 (stale)** / 77 | 20 / 19 |
  | `lv25-right` | 2, 1 | 25 | 77 | 77 / 77 | 19 / 19 |
  | `swap-right` | 2, 1 | 17 to 18 | 53 to 56 | **53 (stale)** / 56 | 15 / 13 |
  | `swap-left` | 0, 0 | 17 to 18 | 53 to 56 | 56 / 56 | 13 / 13 |

  Derivation for the level up cases: Sp. Def is `(2 * 115 + 31) * level / 100 + 5`, then `* 110 / 100` for Calm, rounding down at each step, giving 73 at level 24 and 77 at 25. Water Gun from that Jolteon (Sp. Atk 93) does `40 * 93 * 18 / SpDef / 50 + 2`: 20 against 73 and 19 against 77.

  Combined case, copied stats and Exp.:

  - Transform copied Attack 12, Defense 13, Speed 67, Sp. Atk 54, Sp. Def 152, species Chansey, the Normal type and Natural Cure. HP and level stayed the Ditto's own.
  - The Ditto's four award records are 1,275, 944, 547 and 78 (what remains before each level, then after the last).
  - At level 13 the party and Definitive battle stats are 39 max HP, 16 Attack, 18 Defense, 18 Speed, 19 Sp. Atk and 23 Sp. Def. The level up restores those stats; species, Ability and type stay Chansey's. Retail's right-hand battler keeps Sp. Def 152, as in the earlier `transform-right`.

  Skill Swap fields and behaviour:

  - **Fields changed:** only the battle Ability of the user and the target. Hypno goes Insomnia, Thick Fat, Insomnia; Dewgong the reverse. Species, type, stats and Sp. Def do not change, and the level up does not restore the Ability.
  - **Ability:** Thick Fat halves the Sp. Atk of the Ice attack. The four hits are 15 (before the swap), 7 (Thick Fat), 7 (Thick Fat, after the level up) and then 13 on Definitive or 15 on retail right (swapped back).
  - **Sp. Def:** the four hits read 53, 53, 56 and 56 on Definitive, and 53 throughout on retail right. With Thick Fat active, 53 and 56 both give 7 damage, so for the third hit the value read shows the difference and the damage does not.

  Runner and completion checks (mGBA 0.11.0, private copy, shared queue, `archive\spdefedge\run-002`):

  - Live: 72/72 passed (the 12 earlier cases and 6 new ones, retail 1.1 and Definitive, both games). The 24 earlier-case logs of each game are byte-identical to `fl4\run-001`'s. This is the live pass that the changed `run.py` lacked. A 14-run FireRed smoke step also passed.
  - Cut-off controls: 8/8 failed as intended. `level-right` was run with `--timeout 3` and with `--stall 1` on all four ROMs; each failed with `no done|1 marker`, and each Definitive one also reported `stock comparison not run`.
  - `run-001` is kept as failed. Its 7 Definitive smoke cases passed, but the 6 new retail ones did not get the intended stats: retail's `MON_DATA_IVS` setter reads only the first byte, and the fixture passed all IVs packed. The fixture now sets each IV separately.

  Paired-log loopholes. Edits made alike to the stock and Definitive logs used to leave them agreeing:

  - `run.py` now requires each level's award, level up and level up box in order, checks the party's starting stats and the leveler's stats at each new level against the fixture's own tables (`PINNED`, `LEVELED`), and checks what Transform copied against the values derived from the trainer data.
  - On the `fl4\run-001` logs, 24 of 35 such edits per game passed both verdicts with the previous `run.py`; now all 35 are rejected by each log's own verdict. They cover the partner's Attack, the Attack and Sp. Def after the level up, the level up record moved ahead of the award, and the copied Attack.
  - The new cases reject 72/72 edits per game (the same kinds, plus party identity, copied Sp. Def, the Ability reverting at the level up box, Sp. Def moving with a swap and one build's log judged as the other's).
  - The 48 offline verdicts on `fl4\run-001` and the earlier control counts are unchanged, and all 477 archived files still match their manifest.

  Commands, from this tree:

  ```powershell
  $q = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\spdefedge\run-002"; python -B tests/spdef/edge.py "$q\work-firered" "$q\work-leafgreen"
  ```

  Live rerun of all 18 cases for FireRed (needs the shared mGBA slot; for LeafGreen change both ROM names and the work folder):

  ```powershell
  $q = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\spdefedge\run-002"; python tests/spdef/run.py --mgba "$q\mgba\mGBA.exe" --workdir build/spdef-test/rerun-firered --stock "$q\roms\pokefirered_rev1" --fixed "$q\roms\pokefireleafdefinitive_firered" --timeout 180 --scenarios level-left level-right nolevel-left nolevel-right singles-level link-right switch-left switch-right switch-right-nolevel transform-left transform-right transform-right-nolevel combo-right combo-left lv24-right lv25-right swap-right swap-left
  ```

  Fixture limits:

  - The party, the opposing trainer and chance rolls are set by the test, not reached in ordinary play. One nature, no badges, held items, weather or stat stages in the new cases.
  - The earlier cases' `PINNED` and `LEVELED` numbers were taken from the reviewed `fl4\run-001` logs (their IVs come from the seeded RNG). They catch later edits but are not derived independently; the new cases and the copied stats are.
  - The foe moves before Transform and Skill Swap in every case; the other order was not run. Role Play was not run.
  - In `combo-*` the Ditto ends at 2 HP (9 for retail right), so a change to damage or HP there can make it faint.
  - Only doubles trainer battles. Physical hardware, Game Link Cable, Wireless Adapter and Pal Park testing are still pending.

  **Replay judge fixes (2027-01-01, offline, reviewed).** Two gaps in the judge, both fixed in test code (`edge.py`, `run.py`, `replay.py`). No ROM was built or run, no stub was assembled and mGBA was not launched, so the live results above come from the `run.py` before these fixes; their logs are judged again here.

  - **`--prefix` on the edge cases.** `edge.py` held the pre-fix build to Definitive's values. It now holds every build but `fixed` to retail's, as the earlier cases already did.
  - **Snapshot order.** The earlier cases' judge placed each snapshot by its first record only, so a later one could drift. Now every record of every snapshot (menu, `switched`, `transformed`, level up box and award) must lie between what the log holds just before that snapshot and just after it. `log_order` in `run.py` lists that order for each case, including `transform-right-nolevel`, where the faster Ditto Transforms before the first attack. In `link-right`, no link flag may fall inside a snapshot.

  Totals, from `fl4\run-001` and `spdefedge\run-002`:

  - Verdicts: 72/72 on R5 (18 per ROM: 6 new and 12 carried-forward cases) and 48/48 on `fl4`.
  - Existing controls, unchanged: per game, 72/72 edge edits; per game and archive, 35/35 paired edits, 83/83 damaged copies, 288/288 broken logs, 126/126 reordered copies, 4,264/4,264 bad values, 2,132/2,132 range limits, 27,694/27,694 one-off edits, 12/12 wrong stock logs and 7/7 wrong `award2` snapshots.
  - New `--prefix` controls: 6/6 verdicts per game (`combo-right`, `lv24-right`, `swap-right`) through `run.py --replay --prefix` on scratch copies. **The `prefix` logs are stand-ins; no pre-fix ROM was run for these cases.** The retail log as `prefix` passes; the Definitive log as `prefix` fails first on Sp. Def (19 for 152, 77 for 73, 56 for 53).
  - New moved-record controls: per game and archive, 642/642 edits rejected in both builds' logs (1,284 verdicts): 380 of level up box and award snapshots and 262 of menu, `switched` and `transformed` snapshots, half forward and half back. Each moves one non-first record just across a boundary with no field changed; the boundaries are read from the unchanged log, not from `log_order`. A forward move fails for that reason alone; one across the last attack fails on the existing last attack rule.
  - Before the fix (the same controls, previous `run.py` and `edge.py`), in both builds, games and archives: 190/190 forward moves in level up box and award snapshots passed, as did 97/131 forward and 55/131 backward moves in the other snapshots. Backward moves in level up box and award snapshots were already rejected by the level up order check. 0/6 `--prefix` verdicts per game were as intended.
  - The 792 files of `spdefedge\run-002` and 477 of `fl4\run-001` match the coordinator's `r5-run-002` and `fl4-run-001` SHA-256 manifests after the replays.

  Commands, from this tree:

  ```powershell
  $a = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive"; $r5 = "$a\spdefedge\run-002"; $fl4 = "$a\fl4\run-001"
  $cases = "level-left level-right nolevel-left nolevel-right singles-level link-right switch-left switch-right switch-right-nolevel transform-left transform-right transform-right-nolevel combo-right combo-left lv24-right lv25-right swap-right swap-left" -split " "
  foreach ($g in "firered", "leafgreen") { python -B tests/spdef/run.py --replay --workdir "$r5\work-$g" --scenarios $cases }
  foreach ($g in "firered", "leafgreen") { python -B tests/spdef/run.py --replay --workdir "$fl4\work-$g" }
  python -B tests/spdef/edge.py "$r5\work-firered" "$r5\work-leafgreen"
  python -B tests/spdef/replay.py "$r5\work-firered" "$r5\work-leafgreen" "$fl4\work-firered" "$fl4\work-leafgreen"
  ```

  Limits:

  - The stand-ins check which values the judge expects of a pre-fix build, not what such a build does in these cases.
  - In the earlier cases the order of records within one snapshot is still not checked. The edge cases compare every line in order.
  - No moved-record copy crosses the `started` or `done` marker; the rule that they are the first and last lines covers that.
  - Physical hardware, Game Link Cable, Wireless Adapter and Pal Park testing are still pending.

- [x] **Icefall Cave cracked ice** — Review interrupted ice movement and verify navigation after encounters. **Reviewed and closed as not reproduced (2026-12-27).**

  Result: no tested sequence left a tile, flag or player position wrong after a wild battle, on FireRed 1.1 or EarthBrown. The investigation produced an emulator regression suite and no game code changes.

  How the puzzle works (1F only):

  - The nine thin tiles are (8,3), (10,5), (15,5), (8,9), (9,9), (16,9), (8,10), (9,10) and (8,14). They match `sIcefallCaveIceCoords`; entry `i` sets temp flag `i + 1`.
  - `IcefallCaveIcePerStepCallback` (`src/field_tasks.c`) sees the new destination tile as a step starts, waits, then writes cracked (`0x35A`) or hole (`0x35B`). A hole sets `VAR_TEMP_1`, and the map's frame script drops the player to the same coordinates on B1F.
  - A wild encounter is checked only when a step or turn ends. Returning from battle runs `ResumeMap`, which creates a new task. `setstepcallback` records the current position without acting on it. The map grid stays in RAM; after loading a save, `SetIcefallCaveCrackedIceMetatiles` redraws cracked tiles from the flags. Warping out clears the flags.

  Timing seen in the traces, stepping onto thin ice:

  | Movement | Frames per tile | Crack and encounter |
  | --- | --- | --- |
  | Walk | 16 | Crack written 6 frames into the step, well before the step ends |
  | Run | 8 | Crack written at 6 frames; battle starts at 10 |
  | Bicycle | 6 | From a standstill, the encounter check can run while the crack is still pending. The task keeps running through the battle transition and writes it before tasks are reset (79 frames later in that trace). The tile is cracked on return |

  Stepping onto cracked ice, the fall script locks the controls 7 frames into the step, before the step ends (the Bicycle rides cracked ice at running speed). An armed encounter did not start on that step when walking, running or cycling.

  Fixture (`tests/icefall/`): each case starts a new game with no save file. Setup calls game functions: Pokédex-menu and Running Shoes flags, a level 100 Mewtwo with Psychic, and `SetWarpDestination`/`DoWarp` to 1F. Bicycle cases add and register the Bicycle, then press SELECT. All movement is held buttons. Encounters use the game's own check; breakpoints choose only its rolls (`Random()` calls from `wild_encounter.c` and that file's private rate roll), failing them normally and passing them when a case arms an encounter. No game code is patched. To run from a battle: RIGHT, DOWN, A.

  Inputs are listed from the start tile. "Armed" means the encounter passes at the end of that step. "Fall" means the player reaches B1F at the same coordinates and can walk there.

  | Case | Start and inputs |
  | --- | --- |
  | `control` | (7,3): RIGHT (crack), LEFT, RIGHT (fall) |
  | `walk-`, `run-`, `bike-`, `win-encounter` | (7,3): RIGHT armed (B held for run), run or win, LEFT, RIGHT (fall) |
  | `held-through-battle` | (8,5): UP, UP armed and held, run, hold LEFT before the field returns, RIGHT (fall) |
  | `after-ice-encounter` | (7,3): RIGHT, LEFT armed, run, RIGHT (fall) |
  | `before-ice-encounter` | (8,4): LEFT, UP armed, run, RIGHT, LEFT, RIGHT (fall) |
  | `turn-encounter` | (7,3): RIGHT, arm, tap UP into the wall, run, LEFT, RIGHT (fall) |
  | `break-armed-walk`, `-run`, `-bike` | (7,3): RIGHT, LEFT, RIGHT armed: no battle, fall |
  | `break-held-bike` | (7,9): RIGHT, LEFT, RIGHT held: falls at (8,9) |
  | `two-walk`, `-run`, `-bike` | (7,9): hold RIGHT to (10,9), last step armed, run: both tiles cracked, LEFT (fall) |
  | `menu-after-step` | (7,3): RIGHT, START as soon as accepted, open the party, close, LEFT, RIGHT (fall) |
  | `repel-wore-off` | (7,3): Repel count 1, RIGHT, dismiss the message, LEFT, RIGHT (fall) |
  | `exit-reentry` | (14,5): RIGHT armed, run; LEFT, UP, LEFT, UP, LEFT down the ladder; LEFT, RIGHT back up: all ice thin, flags clear; RIGHT, DOWN, RIGHT, DOWN, RIGHT, LEFT, RIGHT (fall) |
  | `save-reload` | (7,3): RIGHT armed, run, save from the START menu on the cracked tile; new mGBA process, Continue, LEFT, RIGHT (fall) |
  | `save-reload-off` | Same, but LEFT before saving; after Continue, RIGHT (fall) |

  Evidence (2026-12-27, mGBA 0.11.0): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. All 21 cases passed on FireRed 1.1 (`dd5945db9b930750cb39d00c84da8571feebf417`) and on EarthBrown (`517fbe0388911b2f73a5ba6a991c46a2b375dea7`, which also holds other changes in progress in this tree; copy in `build/icefall-test/current/`). The first 20 cases also passed on an earlier EarthBrown build (`7dfea150e9445f61f7bab015c3651744e71383d2`, in `build/icefall-test/prefix/`).

  ```powershell
  rtk proxy python tests/icefall/run.py
  ```

  Untested (updated 2026-12-31, see the follow-up below):

  - [x] Walking the thin tiles at (10,5), (16,9), (8,10), (9,10) and (8,14).
  - [x] Egg hatching, field poison and captures on the ice. Roaming encounters were run as a forced case only.
  - [x] Saving on B1F after a fall, Quest Log playback and LeafGreen.
  - [ ] A roaming encounter in normal play: the game has no route to one here.
  - [ ] Physical hardware, Game Link Cable, Wireless Adapter and Pal Park.

  Independent Codex review verified the ROM hashes and completion logs for all 62 archived cases. A focused rerun passed 13 cases across the three ROMs, including the Bicycle timing, the fall with an encounter armed, held input, and save/reload on and beside the cracked tile. The Bicycle trace shows the task finish the pending crack before the task reset, and the screenshots show the cracked tile on return and the player landing on B1F. Stock FireRed 1.1 matched the repository checksum.

  Reopen if the interruption appears in play. Record the floor, tile, movement mode and what interrupted the step.

  **FireLeaf follow-up (2026-12-31, reviewed by Codex on 2027-01-01).** Still not reproduced; no game code changed. All 68 case/ROM results pass on retail 1.1 and Definitive FireRed and LeafGreen (mGBA 0.11.0).

  The thin tiles are on 1F (map 1.111, `FourIsland_IcefallCave_1F`); B1F is map 1.112. Coordinates are local map coordinates as in `map.json`, without the 7-tile border, and are the same in both versions. Each tile was reached from a ladder by button input, cracked, left, stepped on again to fall, and B1F was walked back to 1F, where all nine tiles read thin and their flags clear.

  | Tile | Start on 1F | Steps to the tile beside it | Thin tiles cracked on the way | B1F ladder used |
  | --- | --- | --- | --- | --- |
  | (10,5) | (3,17) | 22 | (8,14), (8,10), (8,9) | (12,12) |
  | (16,9) | (12,3) | 9 | none | (12,3) |
  | (8,10) | (3,17) | 11 | (8,14) | (12,12) |
  | (9,10) | (3,17) | 12 | (8,14) | (12,12) |
  | (8,14) | (3,17) | 7 | none | (12,12) |

  Eligibility and order (source inspection): `ProcessPlayerFieldInput` runs the map's frame script first, then, for a finished step, coord and warp events and the step counts (field poison, Egg cycles), then the wild encounter. So a fall comes before anything due on the breaking step, which then happens on the first B1F step. Thin ice is land-encounter terrain. The roamer's location table (`src/roamer.c`) holds Kanto routes only, so no roamer can be met in Icefall Cave.

  | Cases | Required result | FireRed 1.1 | Definitive FireRed | LeafGreen 1.1 | Definitive LeafGreen |
  | --- | --- | --- | --- | --- | --- |
  | `tile-*` | Crack, leave, fall on return, walk back to 1F | 5/5 | 5/5 | 5/5 | 5/5 |
  | `hatch-crack`, `hatch-break` | A due Egg hatches on the cracking step; on the breaking step it waits for the first B1F step | 2/2 | 2/2 | 2/2 | 2/2 |
  | `poison-tick`, `-faint`, `-break` | Damage or a faint on the cracking step; on the breaking step it waits for B1F | 3/3 | 3/3 | 3/3 | 3/3 |
  | `poison-whiteout` | The only Pokémon faints on the cracking step: player moves home (map 4.0, (8,5)), flags clear, can walk | 1/1 | 1/1 | 1/1 | 1/1 |
  | `capture` | Master Ball capture from an encounter on the cracking step; the crack stays | 1/1 | 1/1 | 1/1 | 1/1 |
  | `roamer-forced` (**forced**) | Roamer location written to Icefall Cave; run; ice and movement normal | 1/1 | 1/1 | 1/1 | 1/1 |
  | `save-b1f-floor`, `-ice` | Save where the fall lands, (8,14) or sliding ice (16,9); Continue without a recap; same position; walk to 1F | 2/2 | 2/2 | 2/2 | 2/2 |
  | `quest-log-fall`, `-ice` | The recap plays and returns control; position kept; on 1F the cracked tile is still cracked and still breaks | 2/2 | 2/2 | 2/2 | 2/2 |

  No version-specific path was found: the judged records match on all four ROMs apart from a second Pokémon's randomly rolled HP.

  Setup is not ordinary play. Each case starts a new game; game functions give the party, flags, items and Egg and warp to a ladder; poison status, HP and step counters are written; breakpoints choose wild-encounter rolls; the forced case writes the roamer's location. Movement, menus, saving and battles use buttons.

  ROMs and ELFs: the shared clean build of `e292a9818`, after both retail comparisons passed. The retail ROMs match `firered_rev1.sha1` and `leafgreen_rev1.sha1`. Each ROM is 16,777,216 bytes.

  | File | ROM SHA-1 | ELF bytes | ELF SHA-1 |
  | --- | --- | --- | --- |
  | `pokefirered_rev1` | `dd5945db9b930750cb39d00c84da8571feebf417` | 14,641,452 | `4041a9a0a485d0ccfa11809408f111891c619de8` |
  | `pokeleafgreen_rev1` | `7862c67bdecbe21d1d69ce082ce34327e1c6ed5e` | 14,643,204 | `20d433a4941f3f620345fde5524ab825e8b0eddd` |
  | `pokefireleafdefinitive_firered` | `191b37030d2f436337865d1fbb7f9cb291425498` | 14,657,708 | `1f47bda38bde7451cdd8c85b697d8cc5d9c32ec3` |
  | `pokefireleafdefinitive_leafgreen` | `2cdba92f773c7d051a46b1f738b365c2a300d404` | 14,655,364 | `21574d35d32fa4c1689c11d68429ecb6034fae08` |

  The script checks its scratch range (`0x0203FE00`–`0x02040000`) against each ELF before starting. Two script faults were corrected without changing an expected result: poison had been applied before the walk (`run-001`), and the movement check after the whiteout pressed Left into a table (`run-003`, `run-004`).

  Evidence is in the shared queue archive `<fl6>` = `C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl6`. The final 68 results come from:

  | Logs under `<fl6>` | Used for the final result | Queue record, kept as written |
  | --- | --- | --- |
  | `run-003/work/icefall` | 32 FireRed results, every case but the whiteout | Failed: the two whiteout cases |
  | `run-004/work/icefall` | 32 LeafGreen results, every case but the whiteout | Failed: the two whiteout cases |
  | `run-006/work/icefall` | `poison-whiteout` on all four ROMs; supersedes the failures above | Passed |

  `run-001` (failed) supplies no final evidence. `<fl6>/replays/` holds the offline checks made with the earlier judge.

  A live run needs a folder with the four `.gba`, `.elf` and `.map` sets and a new work folder; the script copies `C:\mGBA-0.11.0` into it:

  ```powershell
  rtk proxy python tests/icefall/followup.py --roms-dir <roms> --workdir <new-folder>
  ```

  To replay the 68 results without an emulator:

  ```powershell
  rtk proxy python tests/icefall/followup.py --replay --workdir <fl6>/run-003/work/icefall --roms pokefirered_rev1 pokefireleafdefinitive_firered --cases tile-10x5 tile-16x9 tile-8x10 tile-9x10 tile-8x14 hatch-crack hatch-break poison-tick poison-faint poison-break capture roamer-forced save-b1f-floor save-b1f-ice quest-log-fall quest-log-ice
  ```

  ```powershell
  rtk proxy python tests/icefall/followup.py --replay --workdir <fl6>/run-004/work/icefall --roms pokeleafgreen_rev1 pokefireleafdefinitive_leafgreen --cases tile-10x5 tile-16x9 tile-8x10 tile-9x10 tile-8x14 hatch-crack hatch-break poison-tick poison-faint poison-break capture roamer-forced save-b1f-floor save-b1f-ice quest-log-fall quest-log-ice
  ```

  ```powershell
  rtk proxy python tests/icefall/followup.py --replay --workdir <fl6>/run-006/work/icefall --cases poison-whiteout
  ```

  The judge (`followup_common.py`, shared with the Day Care suite) was tightened later on 2026-12-31. A log passes only with exactly one `completed=1` after every `E|` and `B|` record, then exactly one `done=1`; no `error=` record; and well-formed records with no repeated key. Problems are listed by case, ROM, phase and line. A selection with no applicable case/ROM pair is refused. Replayed with this judge (no emulator, no ROM build; the queue had run the earlier judge):

  | Game | Archived results as expected | Edited or mislabeled copies rejected | Badly formed copies rejected |
  | --- | --- | --- | --- |
  | FireRed | 34/34 | 2,354/2,354 | 2,490/2,490 |
  | LeafGreen | 34/34 | 2,354/2,354 | 2,490/2,490 |

  The 4,708 edited copies are a missing or repeated record, a wrong map, position or other value, no completion or an added error. The 4,980 badly formed copies are early or reversed markers, missing, repeated or invalid markers, an error after `done=1`, and repeated or malformed fields and record names; each had to be rejected for that reason. The selection controls need no archive and passed 14/14 (4 Icefall, 10 Day Care, split evenly by game):

  ```powershell
  rtk proxy python tests/icefall/followup_controls.py
  ```

  The archive was only read: SHA-256 listings of its 2,352 files taken before and after are identical. The replay outputs and that listing are in `build/icefall-daycare/replay-tightened/` (untracked) in the `fireleaf-icefall-daycare` checkout. `roamer-forced` remains a forced fixture, not a reachable encounter. Physical hardware, Game Link Cable, Wireless Adapter and Pal Park tests are pending.

  **Judge hardened (2027-01-01, reviewed by Codex on 2027-01-01).** Offline only: no ROM was built, no emulator was launched and no game code or `followup.lua` changed. The judge accepted each of these before:

  | Gap | Rule now |
  | --- | --- |
  | No `started=1`, a line after `done=1`, or a line such as `B \|ql_begin` | `started=1` is the first line and appears once; `completed=1` and `done=1` are the last two lines; every other line is an `E\|` or `B\|` record or one of the three `T\|` forms the script writes |
  | A Continue with no `T\|load_status=1`, or a failed load | A Continue phase holds exactly one `load_status` record, with value 1, before `ql_check` |
  | `ql_check` with `scenes=junk` counted as a recap | `scenes` must be four numbers before the recap or no-recap expectation applies |
  | `--roms` naming one ROM twice judged one log twice | The repeated name is reported and the suite exits with code 2 before listing or judging anything |

  The playback, map, position and movement checks are unchanged. Replayed with the five counting commands (the three above and the two under the Day Care entry), each log PASS still requires every copy to be rejected, and the new copies for the stated reason:

  | Icefall Cave | Archived results as expected | Boundary copies rejected | Continue-evidence copies rejected |
  | --- | --- | --- | --- |
  | FireRed | 34/34 | 1,512/1,512 | 216/216 |
  | LeafGreen | 34/34 | 1,512/1,512 | 216/216 |

  Boundary copies (36 per phase log) have a missing, repeated, malformed or misplaced start marker, a line after `done=1` or between the two markers, or a line that is no record. Continue-evidence copies (27 per Continue log) have a missing, repeated, unsuccessful or late `load_status`, or a malformed, wrong-length, missing or wrong-answer scene list. The earlier edited and badly formed totals are unchanged. `followup_controls.py` now also reports repeated-ROM controls, 10/10 (five per game), separately from the 14 selection controls; its whiteout log is built in a temporary folder.

  Limits: these controls show what the judge rejects in edited copies of passing logs; they add no gameplay evidence. The `T\|` forms mirror `followup.lua`, so a change to its output needs the judge updated. The scene check is of form, not of which scene types appear. The judge did not check input-save receipts then (added below); all 40 were compared once with their source saves and matched. `build/icefall-daycare/replay-hardened/` (untracked) holds the replay outputs and `verify.py`, which checks 100 unique passing case/ROM pairs, the control totals, the receipts and all 2,352 archive files against the coordinator's checksums (`<fl6>/../coordinator/fl6-*.sha256.json`):

  ```powershell
  rtk proxy python -I -B build/icefall-daycare/replay-hardened/verify.py <fl6>
  ```

  **Scene byte range (2027-01-01, reviewed by Codex on 2027-01-01).** Offline only, as above. The logger reads each Quest Log scene type as one byte, but the hardened judge accepted `scenes=256,0,0,0` in a recap log, reproduced on in-memory copies of archived logs from both suites. The judge now requires four decimal values in 0–255 before it applies the recap or no-recap expectation, and reports `ql_check: scenes is '256,0,0,0', wanted scene types in 0-255`. The format rules are unchanged.

  Each replay now adds 16 copies of every Continue log, replacing one of the four scene types at a time. Values `256`, `1000` and a 5,000-digit number must each give only the range diagnostic. `255` must pass the range check: a recap log then passes, and a no-recap log fails only its `0,0,0,0` expectation.

  | Suite and game | Out-of-range copies rejected | `255` copies as required |
  | --- | --- | --- |
  | Icefall Cave, FireRed | 96/96 | 32/32 |
  | Icefall Cave, LeafGreen | 96/96 | 32/32 |
  | Day Care, FireRed | 144/144 | 48/48 |
  | Day Care, LeafGreen | 144/144 | 48/48 |

  That is 640 added controls (480 out-of-range, 160 `255`), counted apart from the earlier ones. The judge from before this change misjudges all 480 out-of-range copies. The five replay commands still give 100 unique passing case/ROM pairs (34 Icefall Cave and 16 Day Care per game), with 5,590 edited, 6,606 badly formed, 4,176 boundary and 1,080 Continue-evidence copies all rejected, and no log changed. Selection controls passed 14/14 and repeated-ROM controls 10/10. From the command line, a repeated ROM on the archived logs of either suite exits with code 2 and prints no verdict, and `256` in a temporary copy of a recap log fails with the diagnostic above and no traceback. All 2,352 archive files match the coordinator's checksums and all 40 Continue receipts match their source saves.

  The replay outputs, `verify.py`, `before.py` and the earlier judge it compares against are in `build/icefall-daycare/replay-range/` (untracked):

  ```powershell
  rtk proxy python -I -B build/icefall-daycare/replay-range/verify.py <fl6>
  ```

  ```powershell
  rtk proxy python -I -B build/icefall-daycare/replay-range/before.py <fl6> build/icefall-daycare/replay-range/followup_common.before.py
  ```

  **Input-save receipts (2027-01-01, reviewed by Codex on 2027-01-01).** Offline only: no ROM was built and no emulator was launched. Every replay passed with all saves and receipts removed (reproduced on a scratch copy of the (16,14) results: 20 files deleted, exit 0).

  Now the judge (`followup_common.py`, so the Icefall Cave, Day Care and (16,14) suites) takes each Continue phase's source save from its case definition and requires:

  - the source `game.sav`, still in the work folder;
  - `input.sav.sha256` in the Continue folder, holding exactly one lowercase SHA-256 digest (one line ending allowed) and nothing else;
  - the digest of the source save's bytes.

  A failure is listed by case, ROM and phase, and each replay prints how many receipts matched. Save-only phases and cases without a Continue are judged as before. The (16,14) and Day Care Continues start from the retail save of the same game, with or without the recap fixture; each Icefall Cave Continue starts from its own ROM's save, as its case defines. Live runs use the same judge; none was made since this change.

  `<archive>` = `C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive`. The controls copy the logs, receipts and source saves of the 52 archived Continue phases (40 under `fl6`, 8 (16,14) and 4 seeded-trap under `r8`) into temporary folders, damage one thing at a time and run each suite's `--replay`:

  ```powershell
  rtk proxy python -I -B tests/icefall/receipt_controls.py <archive>
  ```

  | Copies | Result |
  | --- | --- |
  | Unchanged | 52/52 pass |
  | Source save missing | 52/52 fail as intended |
  | Receipt missing | 52/52 fail as intended |
  | Receipt malformed (empty, short, long, non-hex, uppercase, two digests, file name added, leading space, extra blank line) | 468/468 fail as intended |
  | Source save changed (one byte flipped, added or removed) | 156/156 fail as intended |
  | Receipt copied from the other game | 52/52 fail as intended |
  | Receipt copied from the other recap variant | 52/52 fail as intended |

  "As intended" means the replay exits 1 and the Continue phase reports that one problem and no other. No copied receipt had the same digest as the one it replaced.

  Limit: the runner wrote each receipt when it copied the save. A match shows that the archived source save is still the one it recorded, not that the emulator loaded it, and a receipt and save edited together would pass; the coordinator's checksums cover later edits.

  **Natural reachability of a roamer (2027-01-01, reviewed by Codex on 2027-01-01).** The ordinary game cannot select a roaming encounter in Icefall Cave. Source inspection and offline ROM reads only; no emulator was launched.

  - Selection: `TryStartRoamerEncounter` needs an active roamer, the player's map group and number both equal to `sRoamerLocation`, and then a 1-in-4 roll. Land, water and Sweet Scent encounters call it; fishing and Rock Smash do not.
  - The only writers of `sRoamerLocation` are in `src/roamer.c`. `ClearRoamerData` writes 0.0. `CreateInitialRoamerMon` (from `InitRoamer`, after Celio gets the Sapphire), `RoamerMoveToOtherLocationSet` (warp, Continue, after a roamer battle) and `RoamerMove` (map connection) keep group 3 and take the number from `sRoamerLocations`. It is not saved; Continue chooses it again.
  - The table's 25 sets hold 25 Kanto routes, all in group 3. Icefall Cave is maps 1.110-1.113, so both the group and the number rule it out.
  - The table read from all four ROMs (hashes above) equals the source table (`tests/reachability/rom_data.py`, command under the Day Care entry).

  `roamer-forced` stays as a fixture: after `InitRoamer` it writes 1.111 into `sRoamerLocation`. It shows what an encounter on the ice does if the location is forced, not that the game reaches it. Memory corruption, cheats and edited saves were not considered.

- [x] **Four Island Day Care fence** — Recover a player sealed behind the Day Care Man. **Defensive fix reviewed 2026-12-27. No ordinary play was found that reaches the trap.**

  Position: the fenced pen beside the Day Care (rows 6–10, and the tiles (10,11), (10,12), (15,11), (16,11), (15,12), (16,12)) has one way in, the gate tile (16,13). Its other neighbours, (15,13) and (17,13), are fence. The man normally stands on the gate. With `FLAG_PENDING_DAYCARE_EGG` set, a map load moves him one tile south to (16,14) (`FourIsland_EventScript_TrySetDayCareManPos`). A player on (16,13) or in the pen then has him or the fence on every side.

  Trigger: the script moves him without looking at where the player is, so the trap needs a map load with the player on (16,14) or already behind it. Source inspection found no way to do that in play:

  - No warp or heal location in Four Island lands there, and the map has no connections.
  - An Egg that becomes ready while the player is on the map does not move him, and neither does continuing a save.
  - With him on (16,14), the gate tile cannot be reached from outside.

  The trapped state was produced only by loading the map with the player on (16,14) through a game function. Stock and pre-fix EarthBrown then let the player walk north, after which every direction out was blocked: 56 tiles explored with button input, none leading south of the gate. Stock and pre-fix saves made there stay trapped on foot. Fly and Teleport both leave the pen on stock FireRed and LeafGreen (follow-up below).

  Change (`EARTHBROWN` only): `FreePlayerFromFourIslandDayCare` (`src/overworld.c`) runs after the map's transition script and when a save is continued. If the player is in the pen, or is on (16,13) or (16,14) while the man is stepped forward, he waits at (15,14) until the next map load. Otherwise nothing changes, so he still steps forward for an Egg. No map data, script, save layout, link or Pokémon record changes; the only value written is his existing saved template position.

  Recovery: continuing a save made behind him frees the player at once. The player walks out, and after re-entering the map the man is back on (16,14) or (16,13) as usual.

  Evidence (2026-12-27, mGBA 0.11.0, `tests/daycarefence/run.py`): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. Other sessions were editing the tree, so the comparison builds came from one private snapshot: pre-fix EarthBrown `31978adbaa5c8b0aca96e5ca4bcc8c6bb7f2fde0`, and fixed `97efccc3427897957257608989de2cedb9098cd6`, which differs only by this change. FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`. The suite passed 22 of 22 with the snapshot pair, and again with the main-tree build `517fbe0388911b2f73a5ba6a991c46a2b375dea7`, which also holds other pending changes.

  ```powershell
  rtk proxy python tests/daycarefence/run.py --stock build/daycarefence-test/stock/pokefirered_rev1 --fixed build/daycarefence-test/main/pokeearthbrown
  ```

  Each build started a new game with no save file, deposited a Ditto and a Rattata through the Day Care woman, produced the Egg by walking and saved from the Start menu. Game functions only set up the party, reached Four Island and loaded the forced positions.

  | Check | FireRed 1.1 (control) and pre-fix | Fixed EarthBrown |
  | --- | --- | --- |
  | Egg ready, map reloaded: push at him from three sides, try the fence | All blocked, gate and pen unreachable | Same |
  | Take the Egg, check on the two Pokémon, withdraw one, re-enter by the Day Care and Pokémon Center doors | Normal; he returns to (16,13) | Same |
  | Save in front of him before he moves, continue | He stays on (16,13) | Same, also from stock and pre-fix saves |
  | Map loaded with the player on (16,14) | Trapped behind him | He waits at (15,14); player walks out |
  | Save made behind him, continued | Still trapped | Freed, from stock, pre-fix and fixed saves; save and reload again normal |
  | Map load on each of 91 walkable tiles around the fence, with and without an Egg | He never moves aside | Aside on the 55 pen tiles; with an Egg also on (16,13) and (16,14) |

  Every continue in these runs played the Quest Log recap first (`CB2_EnterFieldFromQuestLog`). A continue with no recap (`CB2_ContinueSavedGame`) makes the same call (tested in the follow-up below).

  Untested (updated 2026-12-31, see the follow-up below):

  - [x] A continue with no Quest Log recap.
  - [x] Fly and Teleport out of the pen.
  - [ ] Reaching the trapped position in normal play: not shown.
  - [ ] Physical hardware, Game Link Cable, Wireless Adapter and Pal Park.

  `run.py` swaps the autorun entry in mGBA's `qt.ini`; when another test is running, pass `--mgba` a private copy of the mGBA folder. The other regression suites were outside this focused run.

  Independent Codex review verified the ROM hashes and rechecked all 44 archived results from the two completed runs. Fresh mGBA checks covered Egg generation and normal Day Care visits on all three ROMs. Stock reproduced the forced trap. The archived main-tree build passed fresh checks for the forced map load and for continuing a trapped stock save, with the player walking out in both cases. Both Continue paths reach the guard by source inspection. FireRed 1.1 matched the repository checksum.

  **FireLeaf follow-up (2026-12-31, reviewed by Codex on 2027-01-01).** No game code changed; in this repository the guard is built with `FIRELEAF_DEFINITIVE`. All 32 case/ROM results pass (mGBA 0.11.0), using the ROMs and ELFs listed in the Icefall Cave follow-up above.

  The trapped position is **seeded**, not reached: a game function loads Four Island with the player on (16,14); the player then walks to (16,12) and saves from the Start menu. A waiting Egg is set by its flag. Retail of each version writes the fixtures, and retail (control) and Definitive continue them unchanged.

  | Case | FireRed 1.1 | Definitive FireRed | LeafGreen 1.1 | Definitive LeafGreen |
  | --- | --- | --- | --- | --- |
  | `trapped-continue`: no recap (all four Quest Log scenes empty, `CB2_ContinueSavedGame`) | Trapped: man on (16,14), 56 tiles explored | Man on (15,14); player walks out to (12,15) | As FireRed 1.1 | As Definitive FireRed |
  | `recap-continue`: with a recorded scene (`CB2_EnterFieldFromQuestLog`) | Trapped | Freed | Trapped | Freed |
  | `front-continue`: ordinary save on (16,15) | Man stays; player moves | Same | Same | Same |
  | `east-continue`: ordinary save on (18,12) | Man stays; player moves | Same | Same | Same |
  | `fly` from (16,12) | Four Island (18,21); can walk | Same | Same | Same |
  | `teleport` from (16,12) | Pallet Town (6,8); can walk | Same | Same | Same |

  The other 8 of the 32 results are the retail fixtures themselves.

  Fly needs a Pokémon that knows it, the Thunder Badge and an outdoor map; Teleport needs a Pokémon that knows it and an outdoor map. Four Island is a town, so neither is blocked. Teleport goes to the last healing place, which in this new-game fixture is Pallet Town. Recovery moves the Day Care Man, never the player, and runs during the load: on Definitive he has already stepped aside when either move is chosen from the pen. After flying back to Four Island he steps to (16,14) as usual. So a stock save trapped there can be recovered with either move.

  Fixture flags: `0x828` (party), `0x822` (Thunder Badge), `0x846` and `0x89E` (Sevii map and Four Island), `0x266` (pending Egg), Four Island scene variable `0x4086` = 1; Pidgeot with Fly and Abra with Teleport. The recap fixture first records a won wild battle in Icefall Cave after `FLAG_SYS_GAME_CLEAR`; a visit to the Four Island Day Care records no scene, since the departed-location table (`src/field_specials.c`) lists only the Route 5 Day Care.

  Evidence is in `<fl6>` (the archive named above). The final 32 results come from:

  | Logs under `<fl6>` | Used for the final result | Queue record, kept as written |
  | --- | --- | --- |
  | `run-002/work/daycarefence` | 20 results: `fix-front`, `fix-east`, `trapped-continue`, `front-continue`, `east-continue`, `fly` | Failed: `recap-continue` and `teleport` on all four ROMs |
  | `run-005/work/daycarefence` | 12 results: `fix-trapped`, `fix-recap`, `teleport`, `recap-continue`; supersedes the failures above | Passed |

  `run-005` rebuilt the 4 `fix-trapped` and `fix-recap` fixtures, which had also passed in `run-002`; they are counted once, from `run-005`. `run-001` (failed) supplies no final evidence.

  Script faults corrected (`run-001`, `run-002`): the party menu picked Summary instead of Fly or Teleport; Teleport's Yes was pressed while its question was printing; the recap fixture used the Day Care visit. One expected record list changed: the recap load was `ql_check`, `ql_field` and is now `ql_check`, `ql_begin`, `ql_field`, as every recap starts with `Task_BeginQuestLogPlayback`. No expected position, map or control changed.

  A live run:

  ```powershell
  rtk proxy python tests/daycarefence/followup.py --roms-dir <roms> --workdir <new-folder>
  ```

  To replay the 32 results without an emulator:

  ```powershell
  rtk proxy python tests/daycarefence/followup.py --replay --workdir <fl6>/run-002/work/daycarefence --cases fix-front fix-east trapped-continue front-continue east-continue fly
  ```

  ```powershell
  rtk proxy python tests/daycarefence/followup.py --replay --workdir <fl6>/run-005/work/daycarefence --cases fix-trapped fix-recap teleport recap-continue
  ```

  Replayed with the tightened judge described in the Icefall Cave entry:

  | Game | Archived results as expected | Edited or mislabeled copies rejected | Badly formed copies rejected |
  | --- | --- | --- | --- |
  | FireRed | 16/16 | 441/441 | 813/813 |
  | LeafGreen | 16/16 | 441/441 | 813/813 |

  The 882 edited copies include each ROM's recap log judged as the no-recap load. With Icefall Cave, the replay gives 100/100 expected verdicts, 50 per game; 5,590/5,590 edited and 6,606/6,606 badly formed copies were rejected. `followup_controls.py` (above) covers the empty selection: fixture cases on Definitive ROMs alone are refused, while retail-only and mixed partial selections still list their pairs.

  With the judge hardened on 2027-01-01 (Icefall Cave entry), the two commands above give:

  | Day Care | Archived results as expected | Boundary copies rejected | Continue-evidence copies rejected |
  | --- | --- | --- | --- |
  | FireRed | 16/16 | 576/576 | 324/324 |
  | LeafGreen | 16/16 | 576/576 | 324/324 |

  Both suites together: 100 unique passing case/ROM pairs from 116 phase logs (40 of them Continue phases); 5,590/5,590 edited, 6,606/6,606 badly formed, 4,176/4,176 boundary and 1,080/1,080 Continue-evidence copies rejected; 14/14 selection and 10/10 repeated-ROM controls. All 2,352 archive files match the coordinator's checksums after the replay, and the failed queue records are unchanged.

  With the scene byte range check (2027-01-01, Icefall Cave entry), the same two commands still give 16/16 expected verdicts per game, and add 144/144 rejected out-of-range copies and 48/48 `255` copies per game. Evidence is in `build/icefall-daycare/replay-range/` (`daycare-run-002.log`, `daycare-run-005.log`, `verify.log`).

  The trapped position remains a seeded fixture; reaching it in ordinary play is not shown. Physical hardware, Game Link Cable, Wireless Adapter and Pal Park tests are pending.

  **Natural reachability of the trap (2027-01-01, reviewed by Codex on 2027-01-01).** No input-driven route was found. The route table comes from source inspection and offline map and ROM reads; the closest ordinary position was then run live (below). The seeded save above is a separate result: it shows what the game does from that position.

  The trap needs `FourIsland_OnTransition` to run with `FLAG_PENDING_DAYCARE_EGG` set while the player is on (16,13) with him moved, on (16,14), or in the pen. Standing on (16,14) with an Egg waiting is ordinary play (the man has not moved yet); what is missing is a map load that keeps the player there.

  | Route checked | Result |
  | --- | --- |
  | Walking, Bicycle, ledges, Surf | The pen's only open neighbour is the gate (16,13). No ledge, water or forced-movement tile borders it; all of it is elevation 3; the map has no connections |
  | Object placement | Only the transition script moves the man, and only to (16,14). The Egg becoming ready, taking or refusing it and talking to him do not |
  | Door warps | The 8 interior exits land on (10,28), (12,13), (18,20), (22,26), (25,14), (25,26), (33,23) and (38,12), then step out; none is in the pen or beside the gate |
  | Fly, Teleport, whiteout, Dig, Escape Rope | Heal location (18,21) or a Pokémon Center interior; the escape warp is the door last entered from outdoors |
  | Dynamic and Continue-game warps (Cable Club, Union Room, link saves, post-game) | Set indoors or to Pallet Town |
  | Scripted warps and movement | No script warps to Four Island. The rival's one-step walk happens on arrival from the harbor, away from the pen |
  | Continue, with and without a recap | Loads the saved object templates and does not run the transition script |
  | Quest Log playback | Edits the save blocks while playing, then reloads the save (`LoadGameSave`) before entering the field |
  | Battle, menu and link returns | Reload graphics and loaded objects without the transition script, or go to an indoor map |

  The warp events, block data and lack of connections read from all four ROMs equal the source; the map sources are the same for both versions.

  Remaining uncertainty: the reachability result is source analysis, not a search of all inputs. Link and Wireless returns, Mystery Gift and e-Reader content were not run. Cheats, edited saves and memory corruption were not considered.

  **Save on (16,14) and Continue (2027-01-01, reviewed by Codex on 2027-01-01).** The closest ordinary position does not trap the player. All 12 case/ROM results pass (mGBA 0.11.0, `tests/daycarefence/onhistile.py`), on the pinned `e292a9818` ROMs (hashes above).

  The Egg flag, other flags and party are set by game functions, and a game function loads Four Island with the player on (12,15) before the flag is set, so the man is still on (16,13). The player then walks to (16,14) and saves from the Start menu. Retail of each version writes the saves; retail and Definitive continue them.

  | Continue | FireRed 1.1 | Definitive FireRed | LeafGreen 1.1 | Definitive LeafGreen |
  | --- | --- | --- | --- | --- |
  | No recap | Man stays on (16,13); player walks to (16,15) | Same | Same | Same |
  | With a recap | Same | Same | Same | Same |

  After walking away, each case went into the Day Care and out again: that map load moved the man to (16,14), so the Egg was waiting throughout. The other 4 of the 12 results are the retail saves. The seeded-trap control (`fix-trapped`, `trapped-continue`) passed 6/6 in the first run: retail stayed trapped and Definitive freed the player.

  Evidence is in the shared queue archive under `r8/`: `run-002` for the 12 results and their offline replay (390 edited, 630 badly formed, 432 boundary and 216 Continue-evidence copies rejected, 96 out-of-range copies rejected, 32 value-255 copies as required, 0 logs changed), `run-001` for the control. `run-001` is recorded as failed: the test script set the Egg flag before the map load for the no-recap save, which also failed the four Continues of that save, and `onhis-recap-continue` on FireRed 1.1 ended after 3 s with no error line (cause not determined; it passed in `run-002`). No expectation changed between the runs.

  ```powershell
  rtk proxy python tests/daycarefence/onhistile.py --replay --workdir <r8>/run-002/work/onhistile
  ```

  **Offline replay of all 118 results and ROM data (2027-01-01, reviewed by Codex on 2027-01-01).** With the receipt check (Icefall Cave entry), every result is as expected and every Continue receipt matches. `<archive>` is defined there.

  | Results | Unchanged | Receipts | Edited or mislabeled | Badly formed | Boundary | Continue evidence | Out of range | `255` as required |
  | --- | --- | --- | --- | --- | --- | --- | --- | --- |
  | `r8/run-002`, (16,14) save and Continue | 12/12 | 8/8 | 390 | 630 | 432 | 216 | 96 | 32 |
  | `r8/run-001`, seeded-trap control | 6/6 | 4/4 | 156 | 300 | 216 | 108 | 48 | 16 |
  | `fl6`, Icefall Cave and Day Care | 100/100 | 40/40 | 5,590 | 6,606 | 4,176 | 1,080 | 480 | 160 |

  All the damaged copies counted above were rejected, and no log changed. The 118 results cover 112 distinct case/ROM pairs: the 6 control results repeat pairs that `fl6` also holds. `r8/run-001` still records overall failure; only its control results are counted. Selection controls passed 14/14 and repeated-ROM controls 10/10.

  The five `fl6` commands are listed above. The other two:

  ```powershell
  rtk proxy python tests/daycarefence/onhistile.py --replay --workdir <archive>/r8/run-002/work/onhistile
  ```

  ```powershell
  rtk proxy python tests/daycarefence/followup.py --replay --workdir <archive>/r8/run-001/work/control --cases fix-trapped trapped-continue
  ```

  ROM data: the roamer table, Four Island warp events, absent connections and block data equal the source on all four pinned `e292a9818` ROMs, with the exits' landing tiles clear of (16,13) and (16,14). The block data and roamer checks were tightened afterwards (next paragraph). The SHA-256 of each ROM and ELF equals the coordinator's record, and the SHA-1s and ELF sizes equal the Icefall Cave table. `data/`, `src/` and `include/` are the same at `e292a9818` and this checkout's base `fcc085acd`.

  ```powershell
  rtk proxy python -I -B tests/reachability/rom_data.py <archive>/fireleaf-shared/e292a9818/roms
  ```

  **Tighter ROM checks (2027-01-01, reviewed by Codex on 2027-01-01).** Offline only, on the existing `e292a9818` binaries: no ROM was built, no stub assembled and no emulator launched. Two gaps in `rom_data.py` are closed:

  - Block data is now reached as the game reaches it: `FourIsland` map header, its layout pointer, the layout's map-data pointer. That pointer must be the linked `FourIsland_Layout_Blockdata` symbol, and the bytes there must equal the source. Before, the bytes were read at the symbol whatever the layout pointed at. A pointer that is outside the ROM, runs past its end or is misaligned is reported without being followed.
  - Unused `sRoamerLocations` slots (83, including the 7 of the terminating row) are taken from the source table and must hold `MAP_NUM(MAP_UNDEFINED)`, `0xFF`, from `include/constants/maps.h`. Before, the expected value came from the ROM's own terminating row, so changing every sentinel together passed.

  `rom_data_controls.py` changes scratch copies of all four pairs. A control passes only if each ROM reports the one intended failure and its other four checks still pass:

  ```powershell
  rtk proxy python -I -B tests/reachability/rom_data_controls.py <archive>/fireleaf-shared/e292a9818/roms
  ```

  | Copies (each on all four pairs) | Diagnostic |
  | --- | --- |
  | Untouched | All 20 checks pass |
  | Map-data pointer redirected to an intact copy, bytes at the symbol unchanged | `map-data pointer: 0x08FFF100 is not FourIsland_Layout_Blockdata (0x…)` |
  | All 83 unused slots `0xFE` | `roamer table …: 83 slot(s) differ, first row 0 slot 4 is 0xFE, expected 0xFF` |
  | One unused slot `0xFE`, in the first set | `1 slot(s) differ, first row 0 slot 4` |
  | One unused slot `0xFE`, in the terminating row | `1 slot(s) differ, first row 25 slot 0` |
  | Byte changed at the symbol, intact copy elsewhere | `block data at FourIsland_Layout_Blockdata differs from source (first at byte 0)` |
  | Symbol missing | `block data at FourIsland_Layout_Blockdata: the ELF has no such symbol` |
  | Map-data pointer null, or just past the ROM | `map-data pointer: 0x… is not a ROM address` |
  | Map-data pointer 2 bytes before the end | `map-data pointer: 0x08FFFFFE is out of bounds: 3840 bytes would run past the end of the ROM` |
  | Map-data pointer odd | `map-data pointer: 0x08000101 is not 2-byte aligned` |
  | Layout pointer null | `layout pointer: 0x00000000 is not a ROM address` |
  | Layout pointer 4 bytes before the end | `layout pointer: 0x08FFFFFC is out of bounds: 26 bytes would run past the end of the ROM` |

  13/13 as required; the source ROM and ELF files were unchanged. Limits: the header's layout pointer is followed but not compared with a layout symbol, and the layout's width and height are not checked, so a pointer to another structure holding the right map-data pointer would pass (both closed by the layout lookup check below). Row and slot numbers above count from 0.

  The 118 results were replayed again with the same totals as in the table above (`fl6` 100/100, `r8/run-002` 12/12, `r8/run-001` control 6/6; `run-001` still records overall failure). All 52 receipts matched and all 832 damaged receipt copies failed as intended. The four ROM and ELF SHA-256 values equal `facts.json` and the coordinator's `r8-run-002` manifest. The files of `fl6` (2,352) and `r8` (502) matched the coordinator's manifests before and after, with none missing or added. `git diff --check` reported nothing, also for the untracked test files. One command repeats all of this except `git diff --check`; it and its logs are in `build/reachability/sentinels/` (untracked) in the `fireleaf-icefall-daycare-reachability` checkout:

  ```powershell
  rtk proxy python -I -B build/reachability/sentinels/run_all.py <archive>
  ```

  ```powershell
  rtk git diff --check
  ```

  These checks add no gameplay evidence. Ordinary play does not select the Icefall Cave roaming encounter under the checked rules, and no ordinary route into the seeded Day Care trap was found. Physical hardware, Game Link Cable, Wireless Adapter and Pal Park tests are pending.

  **Four Island's active layout (2027-01-01, reviewed by Codex on 2027-01-01).** Offline only, on the existing `e292a9818` binaries: nothing was built or assembled and no emulator was launched. No gameplay code or archived evidence changed.

  `GetMapLayout()` (`src/overworld.c`) returns `gMapLayouts[mapLayoutId - 1]`, and a warp copies the ID from the map header. `rom_data.py` now has a sixth check per ROM that follows the same lookup:

  - The expected ID is Four Island's place in `data/layouts/layouts.json`, counted from 1 with empty entries included, as `tools/mapjson` numbers the table: 233 of 383.
  - The `FourIsland` header holds that ID. An ID outside 1-383 or different from 233 is reported before the table is indexed.
  - `gMapLayouts[232]` is the linked `FourIsland_Layout` symbol, and the header's layout pointer is the same address. Alignment and ROM bounds are checked before each read.
  - That layout's width and height equal the source, 48 x 40.

  All 24 checks pass on the four pinned pairs. The block data and `0xFF` roamer checks are unchanged.

  ```powershell
  rtk proxy python -I -B tests/reachability/rom_data.py <archive>/fireleaf-shared/e292a9818/roms
  ```

  ```powershell
  rtk proxy python -I -B tests/reachability/rom_data_controls.py <archive>/fireleaf-shared/e292a9818/roms
  ```

  The controls are 23/23 as required: the 13 above and 10 new ones, each on scratch copies of all four pairs. The runner now matches the failures ROM by ROM, where it only counted them before. Every new control leaves the block data intact and gives each ROM exactly one failure, with the other five checks passing:

  | Edit | Diagnostic |
  | --- | --- |
  | Header layout ID 233 to 234 | `header layout ID is 234, expected 233 (LAYOUT_FOUR_ISLAND)` |
  | Header layout ID 0, or 384 | `header layout ID … is outside gMapLayouts (1-383)` |
  | `gMapLayouts[232]` redirected to an intact copy of the layout | `gMapLayouts[232]: 0x08FFFFE4 is not FourIsland_Layout (0x…)` |
  | Header layout pointer redirected to an intact copy | `header layout pointer 0x08FFFFE4 is not gMapLayouts[232] (0x…)` |
  | `gMapLayouts[232]` null | `gMapLayouts[232]: 0x00000000 is not a ROM address` |
  | `gMapLayouts[232]` misaligned | `gMapLayouts[232]: 0x08000102 is not 4-byte aligned` |
  | `gMapLayouts[232]` 4 bytes before the end | `gMapLayouts[232]: 0x08FFFFFC is out of bounds: 26 bytes would run past the end of the ROM` |
  | Width 48 to 47, height unchanged | `FourIsland_Layout width is 47, expected 48` |
  | Height 40 to 39, width unchanged | `FourIsland_Layout height is 39, expected 40` |

  Two of the 13 earlier controls now report two failures per ROM. "Layout pointer null" and "layout pointer too near the end" keep their earlier diagnostic and also fail the new check, because the header no longer agrees with `gMapLayouts[232]`. The other 11 report what they did before.

  Replay: `fl6` 100/100, `r8/run-002` 12/12 and the `r8/run-001` control 6/6, 118 results with the same copy totals as the table above; `run-001` still records overall failure. All 52 receipts matched and all 832 damaged receipt copies failed as intended. Before and after, the files of `fl6` (2,352) and `r8` (502) matched the coordinator's manifests and the four pinned ROM/ELF pairs matched `facts.json`. `git diff --check` reported nothing, also for the untracked test files. The replay driver and its logs are in `build/reachability/layout/` (untracked); the earlier `sentinels/run_all.py` expects the previous check counts and no longer passes with these scripts.

  ```powershell
  rtk proxy python -I -B build/reachability/layout/run_all.py <archive>
  ```

  ```powershell
  rtk git diff --check
  ```

  Limits: the check reads the ID from the ROM's map header, not from a save; Continue uses the ID stored in the save. It does not read the border, tilesets or border size. These checks add no gameplay evidence. Physical hardware, Game Link Cable, Wireless Adapter, linked play and Pal Park tests are pending.

- [x] **Fishing-area lookup bounds** — Use the 10-slot fishing table bound for the Pokédex Area screen. **Reviewed 2026-12-27.**

  Table and bound: `IsSpeciesOnMap` (`src/wild_pokemon_area.c`) scans `fishingMonsInfo->wildPokemon` (the `<map>_FishingMons[]` arrays generated from `wild_encounters.json`) with `LAND_WILD_COUNT` (12). The arrays hold `FISH_WILD_COUNT` (10) slots. One array serves all rods (old 0–1, good 2–4, super 5–9), so the Pokédex has a single lookup for them.

  Why no species or location is affected: the template emits each array directly before its `FishingMonsInfo` struct. Slot 10's species is that struct's zero padding (`SPECIES_NONE`). Slot 11's is the upper half of the array's own ROM pointer (`0x083C`, not a species). All 50 fishing headers were read from stock FireRed 1.0 and 1.1 and from EarthBrown before and after the change: every one is adjacent and reads `0x0000` and `0x083C`. So the requested retail reproduction does not exist. LeafGreen uses the same template but was not built.

  Change (`EARTHBROWN` only): the existing `BUGFIX` branch, which passes `FISH_WILD_COUNT`, now also applies to EarthBrown. No data, save, link or Pokémon record changes. Header order, markers, Sevii unlock checks and the absence of deduplication are unchanged (a species gets one marker per matching map, so IDs repeat).

  Evidence (mGBA 0.11.0, `tests/fishingarea/`): `rtk make earthbrown` passed and `rtk make compare_firered_rev1` reported `OK`. Other sessions were editing this tree, so the two EarthBrown ROMs were built from one private copy of it (including their unreviewed changes), differing only in this guard. They differ in one byte: the fishing scan count at `0x0813d32c`, 12 → 10. SHA-1: before `57711e8161ab0c4b3173560be04e6ab019a3f8d7`, fixed `277dfd2622a39be9e5b8a5de0e640c94649faa37`, FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`. All 54 cases passed.

  ```powershell
  rtk proxy python tests/fishingarea/run.py --mgba build/fishingarea-test/mgba/mGBA.exe --roms pokefirered_rev1 build/fishingarea-test/prefix/pokeearthbrown build/fishingarea-test/fixed/pokeearthbrown
  ```

  `build/fishingarea-test/mgba/` is a private copy of `C:\mGBA-0.11.0`, so that concurrent harnesses do not share `qt.ini`. Each run starts a new game with no save file. Setup calls game functions to set Pokédex entries and flags; the start menu, Pokédex and Area screen use button presses. Expected areas are derived in Python from `wild_encounters.json`, the map JSON and the C area tables. Each case checks the area IDs passed to `GetAreaMarkerSubsprite`, the marker positions in memory, the scanned slot count, and the same result after closing and reopening the screen. Results and screenshots are under `build/fishingarea-test/`.

  Area IDs, identical on all three ROMs. "Locked" is a new game; "Sevii" sets all seven island flags.

  | Species (case) | Locked | Sevii |
  | --- | --- | --- |
  | `DRAGONAIR` (slot 9, the last) | 44 ×4 (Safari Zone) | same |
  | `MAGIKARP` (slot 0, the first) | 30 markers | 50 markers |
  | `KRABBY` (good rod) | 17 markers | same |
  | `SHELLDER` (super rod) | 6, 1, 6, 9 | 6, 74, 1, 6, 9, 48, 52 |
  | `QWILFISH` (Sevii only) | none | 60–66, 68, 71 |
  | `PIDGEY` (land control) | 13 markers | 16 markers |
  | `TENTACOOL` (surf control) | 15 markers | 30 markers |
  | `BULBASAUR` (no location) | none, Area Unknown | same |

  Maximum slots passed to the lookup: 12 on FireRed 1.1 and pre-fix EarthBrown, 10 on the fixed build. A match can end the search earlier.

  Synthetic check, **not retail data**: a copy of each ROM has slot 10 of Pallet Town's array (the struct padding) set to Bulbasaur. FireRed 1.1 and pre-fix EarthBrown then mark Pallet Town (area 1); the fixed build shows Area Unknown. Magikarp is unchanged on all three.

  Untested: physical hardware. Link play and Pal Park were not run; this code only draws the Pokédex map.

  Independent Codex review walked all 50 fishing headers per ROM in FireRed 1.0, FireRed 1.1 and the EarthBrown comparison pair. Both extra reads were outside the supported species values in those builds, so ordinary encounter data showed no incorrect marker. The EarthBrown ROMs differ by one byte at the lookup bound, and stock FireRed 1.1 matched the repository checksum. Fresh mGBA runs passed all 54 checks across the three ROMs, including closing and reopening the Area screen and the deliberately modified Bulbasaur test.

- [x] **Foresight AI** — Score Foresight using the target's typing and evasion. **Reviewed 2026-12-27.**

  **Incorrect operands.** `AI_CV_Foresight` (`data/battle_ai_scripts.s`) should read the target: Foresight lets Normal and Fighting moves hit a Ghost, and makes accuracy ignore the target's evasion. It read the AI's own state in all three places: `get_user_type1`, `get_user_type2` and `if_stat_level_more_than AI_USER, STAT_EVASION, 8`.

  **Fix.** Under `EARTHBROWN` the three reads use the target. Thresholds, scores, rolls, the `AI_CBM_Foresight` check (which already read the target), tie-breaking and move execution are unchanged. The `.ifdef` needs the Makefile's `--defsym EARTHBROWN=1`, added with the Facade fix. A pre-fix build of the same sources differs from the fixed ROM in exactly three bytes: `0x081DBA14` `01`→`00`, `0x081DBA1C` `03`→`02`, `0x081DBA24` `01`→`00`.

  **Link play.** No link mode reaches this rule: only `InitSinglePlayerBtlControllers` installs the AI controller, so no separate retail path is needed. Single-player AI battles do change, including their RNG use: the rule's zero to two rolls now depend on the target.

  **Expected score.** From 100: −2 unless the battler read is a Ghost or has evasion above stage 8. Otherwise +2 if the roll is 80 or more (a Ghost needs two such rolls), else no change. An already identified target takes a further −10.

  **Regression.** `tests/foresight/run.py` fights a real trainer battle per case, with AI flags 7 (`CHECK_BAD_MOVE`, `CHECK_VIABILITY`, `TRY_TO_FAINT`). The foes are level 30 Raticate (Gastly in one case) with Tackle, Foresight and Splash; the player has level 50 Snorlax (Haunter in one case) with Splash and Double Team. Youngster Ben is used for singles, the Twins for doubles. Controlled rolls: the doubles target, Foresight's rolls (200, or 0 in the low-roll cases), tie-break to the first best move, accurate, no critical hit, full damage. It records the operand and battler each command reads, the three scores before final selection, and the move run. Injected cases write types, evasion and the identified flag as the AI starts to decide.

  | Case (state set) | Foresight, stock 1.1 and pre-fix | Foresight, fixed |
  | --- | --- | --- |
  | none | 98 | 98 |
  | target Ghost (type 1 or 2), or target evasion 9 | **98** | 102, chosen |
  | same, low roll | **98** | 100 |
  | target evasion 8 | 98 | 98 |
  | user Ghost (type 1 or 2), or user evasion 9 (control) | **102, chosen** | 98 |
  | user evasion 8 | 98 | 98 |
  | user and target Ghost | 102 | 102 |
  | target identified, not a Ghost | 88 | 88 |
  | target identified Ghost | **88** | 92 |

  Bold scores disagree with the move's effect. The unrelated moves scored the same on all three ROMs: Splash 100, Tackle 100 (90 against an unidentified Ghost). Foresight was also chosen when it tied Splash at 100.

  Doubles (eight cases, both AI battlers): the fixed build followed the Ghost type or evasion of whichever player battler that AI picked, on either flank, and ignored the partner's. Stock and pre-fix followed each AI battler's own state.

  Without any injection:

  | Case | Stock 1.1 and pre-fix | Fixed |
  | --- | --- | --- |
  | Player Haunter, two turns | 98 both turns; Splash; player HP 111, 111 | 102, then 92; Foresight, then Tackle hits (HP 111 → 95) |
  | Player uses Double Team three times, five turns | 98 every turn | 98, 98, 98, then 102 at stage 9 (Foresight runs), then 92 |
  | AI Gastly against Snorlax | 102; Foresight runs | 98; Tackle |

  Whenever Foresight ran against an unidentified target, the "identified" message appeared and the target's flag was set.

  Results (2026-12-27, mGBA 0.11.0): `rtk make earthbrown` passed (15,403,808 bytes linked) and `rtk make compare_firered_rev1` reported `OK`. All 25 cases met expectations on each ROM, both on the matched pair and again with the current tree's EarthBrown build; for stock and pre-fix that means showing the old behavior. Judged as the fixed build, the pre-fix ROM failed all three cases tried. SHA-1: FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`; pre-fix `31978adbaa5c8b0aca96e5ca4bcc8c6bb7f2fde0`; matched fixed `f495083e333f3ee616d737dde9d4e2d39a162952`; current tree `277dfd2622a39be9e5b8a5de0e640c94649faa37`.

  Commands (PowerShell, MSYS2 on `PATH`):

  ```powershell
  rtk make earthbrown
  rtk make compare_firered_rev1
  rtk proxy python tests/foresight/run.py
  ```

  The matched pair was built from a private copy of the source tree, and mGBA runs from private copies of its folder, because other work was building and testing here. Both builds included the other in-progress changes present on 2026-12-27. The runner looks for the pre-fix ROM in `build/foresight-test/prefix/`.

  Untested:

  - [ ] Physical hardware.
  - [ ] Trainer Tower, e-Reader and Battle Tower battles, which force these same AI flags.
  - [ ] Two-console link play. The changed script is not used there.
  - [ ] Pal Park. No save or Pokémon data changes.
  - [ ] Other regression suites.

  Independent Codex review verified the three changed operand bytes and stock FireRed 1.1's checksum. All 30 fresh mGBA runs passed on the matched ROMs, including both type reads, evasion, doubles target selection and the Haunter battle. The saved stock and pre-fix logs each passed all 25 checks. The deliberate negative run had replaced three fixed-case logs with pre-fix results that correctly failed the fixed expectations. Fresh runs of those three cases on the recorded fixed build passed, alongside its 22 verified archived cases. The assembler's `EARTHBROWN` symbol is required for this fix.

  **FireLeaf Definitive: doubles and special trainer formats (2026-12-31, reviewed by Codex on 2027-01-01).** FireLeaf gates this fix and the three AI fixes below with `FIRELEAF_DEFINITIVE`; the text above describes the EarthBrown build. Retail 1.1 and Definitive met their expectations in FireRed and LeafGreen. No new defect was found and no gameplay code changed. This entry holds the setup, hashes, commands and evidence paths for all four follow-ups.

  `BattleAI_SetupAIData` replaces the trainer's AI flags with 7 (`CHECK_BAD_MOVE`, `TRY_TO_FAINT`, `CHECK_VIABILITY`) in Trainer Tower, e-Reader and Battle Tower battles. Battle type flags below are as the AI saw them, without the link-master bit `0x4`.

  | Setup (session names) | How the battle starts | Type / AI flags | What it shows |
  | --- | --- | --- | --- |
  | Trainer Tower singles and doubles (`tower-single`, `tower-double`) | Lobby route to 1F: attendant, mode menu, stairs, floor trigger | `0x80008`, `0x80009` / 7 | Mode entered; each row's battle state written |
  | Trainer Tower real turns (`turns-tower-single`, `turns-tower-double`) | Same route; the player really uses Protect and switches | `0x80008`, `0x80009` / 7 | Mode entered; only the AI's Pokémon written |
  | Battle Tower flag (`flag-battletower`) | Ordinary trainer with `BATTLE_TYPE_BATTLE_TOWER` added | `0x108` / 7 | Flags only, not mode entry: no map script calls `StartSpecialBattle` with 0, its Battle Tower case |
  | Ordinary double, trainer 484 (`ordinary-double`) | Ordinary trainer with AI flags 7 | `0x9` / 7 | Doubles, not a special format |
  | Control (`control-noflags`) | Ordinary trainer with AI flags 0 | `0x8` / 0 | No rule scores anything |

  e-Reader battles were not set up. By source they take the same branch of `BattleAI_SetupAIData` as the two Towers; only that shared branch was exercised.

  **Method** (mGBA 0.11.0, private portable copy). Each session starts a new game with no save file and gives the party through debugger calls. Tower sessions are warped to the lobby by a debugger call, then walk and answer with button input. The other three setups patch a trainer's table entry in the emulator's copy of the ROM and call `StartTrainerBattle`. Fixture rows reload one savestate taken after send-out and write their state as `BattleAI_SetupAIData` is entered. Controlled rolls: the doubles target, the species guess for a two-Ability target, `if_random_less_than` (255 unless the row says otherwise) and the tie-break (first best move). The other move is Splash, which no rule scores. Every verdict checks the flags, the AI and target battlers, the branch that changed the score, the operands read, the move scores and the move chosen.

  **Foresight results**, identical in Trainer Tower and under the Battle Tower flag (singles), and in Trainer Tower and the ordinary double (doubles). Singles: AI battler 1 against player battler 0.

  | State written | Retail 1.1 | Definitive |
  | --- | --- | --- |
  | none; target evasion 8 | 98 | 98 |
  | target Ghost (either type) or evasion 9 | 98 | 102, chosen |
  | target Ghost, low roll | 98 | 100, chosen |
  | AI user Ghost or evasion 9 | 102, chosen | 98 |
  | target identified Ghost | 88 | 92 |

  In doubles (AI battlers 1 and 3, both aimed at battler 0 or both at battler 2), Definitive scored 102 only when the Ghost type or evasion 9 belonged to the battler aimed at. Retail scored 102 only for an AI battler that was itself a Ghost.

  | Verdicts per ROM, both games alike | Live | Edited logs that failed | Failed with the other build's expectations |
  | --- | --- | --- | --- |
  | Foresight, retail 1.1 / Definitive | 33/33 | 752/752 / 748/748 | 32/32 |
  | All families and entry checks, retail 1.1 | 183/183 | 3779/3779 | 139/139 |
  | All families and entry checks, Definitive | 183/183 | 3665/3665 | 139/139 |

  Foresight's 33 are 9 Trainer Tower singles, 7 Tower doubles, 7 ordinary double, 9 Battle Tower flag and 1 control. Across the four ROMs: 732/732 live, 14888/14888 edited logs failed and 556/556 failed against the other build. Rows where both builds expect the same observations are left out of the last check. The edits change the flags, actor, target, score, operand or entry evidence, or remove a record.

  Built from `e292a98189f3f8da873d5d014653374d1073476a`; every image is 16,777,216 bytes.

  | ROM | SHA-1 |
  | --- | --- |
  | FireRed 1.1 | `dd5945db9b930750cb39d00c84da8571feebf417` |
  | FireRed Definitive | `191b37030d2f436337865d1fbb7f9cb291425498` |
  | LeafGreen 1.1 | `7862c67bdecbe21d1d69ce082ce34327e1c6ed5e` |
  | LeafGreen Definitive | `2cdba92f773c7d051a46b1f738b365c2a300d404` |

  Commands (PowerShell, MSYS2 in `C:\msys64`); `--romdir` holds the four `.gba` and `.elf` pairs:

  ```powershell
  rtk proxy python tests/aiformats/run.py --romdir <folder>
  rtk proxy python tests/aiformats/replay.py --workdir build/ai-formats/runs
  ```

  To replay one archived folder, pass it as `--workdir`, with `--roms` and `--sessions` naming what the table below lists for it. Every requested ROM and session must be there, so a folder that holds only part of a run needs both options.

  **Strict replay (2026-12-31, reviewed by Codex on 2027-01-01).** The replay now refuses a missing ROM record, ROM, ELF or session log, a duplicate request and an empty selection. Each log must have one `started|1` as its first line, one `done|1` as its last and no `error`. The row and route records must match the expected list and order. A Tower session also checks the challenge ID, floor map, arrival and trigger coordinates and the `DoTrainerTowerBattle` entry. A malformed record fails its own session or row, with the line number.

  `tests/aiformats/fl7-archive.json` records which archived folder supplies each ROM and session. With it, the unchanged raw logs gave 183/183 verdicts per ROM (732/732), 14888/14888 edited logs failed and 556/556 failed against the other build. 86 new controls (43 per game) on temporary copies of the logs passed: each damaged selection or log was refused or failed at the expected place, and unchanged or partial selections passed. Asking the FireRed-only `run-002\work-fire` for LeafGreen exits 1 and names both missing ROMs. The 163, 132 and 268 raw files of the three run folders still match the coordinator's SHA-256 manifests.

  ```powershell
  $archive = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl7"
  rtk proxy python -B tests/aiformats/replay.py --manifest tests/aiformats/fl7-archive.json --archive $archive
  rtk proxy python -B tests/aiformats/controls.py --archive $archive
  rtk proxy python -B tests/aiformats/test_floors.py --archive $archive
  ```

  **One record per decision in the rule rows (2027-01-01, reviewed by Codex on 2027-01-01).** The four families' rows (`run.py`, used by this replay and by the Tower one) kept `mon` records by (deciding battler, battler) and `history` records by (deciding battler, player slot), so a second record replaced the first. A conflicting copy ahead of the real one passed every time. At each AI decision a row now needs exactly one `mon` record for every battler on the field and one `history` record for each of the deciding battler's slots 0 and 1, and neither kind may come before the first decision. A missing, duplicated or unexpected record fails the row, naming the row and the decision, and is not reported again as a state, history or HP mismatch. Only the harness changed.

  The replay above gave the same 732/732, 14888/14888 and 556/556, and the 86 controls passed. `replay.py` also removes, repeats, conflicts, relabels and moves these records in every row, and requires exactly the intended reason. These are counted apart from the edits above:

  | Per ROM, both games alike | `mon` edits failed | `history` edits failed |
  | --- | --- | --- |
  | Retail 1.1 | 5060/5060 | 3296/3296 |
  | Definitive | 5060/5060 | 3296/3296 |
  | All four ROMs | 20240/20240 | 13184/13184 |

  The superseded folders below give the same 0/188 and 12/20 as before. Outputs are in the worktree's ignored `build\ai-formats\offline\choice-check\`.

  The superseded sessions stay in their folders and fail the strict replay. The four FireRed Tower sessions in `run-001\work` give 0/188, and the real-turn sessions in `run-002\work-fire` give 12/20. The outputs are in the worktree's ignored `build\ai-formats\offline\`.

  Evidence is under `C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\`. The ROM and ELF pairs are in `fireleaf-shared\e292a9818\roms\`. In `fl7\`: `cases-and-expectations.txt` (every row's inputs and expected score changes), `totals.txt` (totals by ROM, mode and family), `replay-final.txt`, and the run folders with raw logs and screenshots:

  | Folder | Verdicts used from it |
  | --- | --- |
  | `run-001\work` | FireRed `ordinary-double`, `flag-battletower`, `control-noflags` |
  | `run-002\work-fire` | FireRed `tower-single`, `tower-double` |
  | `run-003\work-fire`, `run-003\work-leaf` | FireRed real turns; all LeafGreen |

  Two harness errors are kept in those folders. In `run-001` the four Tower sessions never took the lobby stairs, so no AI decision was reached. In `run-002` the first turn of each real-turn session was written during battle setup, before the parties loaded, so the Tower's own Pokémon overwrote it. Both were fixed in the harness without changing an expected result, and the final replay judges every log used with the final harness.

  **Trainer Tower Knockout, Mixed and upper floors (2026-12-31, reviewed by Codex on 2027-01-01).** `tests/aiformats/floors.py` passed 236/236 verdicts on each of the four ROMs (944/944), in queued job `run-005`. Both challenges were entered through the lobby and each later floor was reached by walking the stairs; no floor was seeded.

  | Floor | Challenge: Knockout | Challenge: Mixed |
  | --- | --- | --- |
  | 1F | knockout: Jordy\*, Ernest, Gabriel | single: Allyson\* |
  | 2F | knockout: Mike\*, Rebecca, Nicolas | single: Lorenzo |
  | 3F | not run | single: Owen |
  | 4F | not run | double: Geb & Megan\* |
  | 5F | not run | double: Kat & Kipp |
  | 6F | not run | knockout: Chelsea\*, Trenton, Albert |

  \* The four families' rows also ran against this trainer, from a savestate taken before the AI's first decision (42 rows in a singles battle, 30 in doubles).

  For every trainer the verdicts check the selected challenge, floors cleared, floor layout, battle type flags, trainer name and class, and the Tower's own party (read before any row writes), all against expectations read from the source. The Double flag followed the floor's format: `0x80009` on Mixed 4F and 5F, `0x80008` everywhere else, with AI flags 7. Every battle was won and every floor's clear count advanced. Each trainer also has one decision with nothing written or forced. It checks the flags, actor, target and the AI's Pokémon and moves, and that the move chosen had the top score; it does not check the score values. Six of these 14 decisions differ between retail 1.1 and Definitive (the same six in both games), and the difference is not attributed to a cause.

  Three things are injected: the opposing active Pokémon's HP is set to 1 before each player choice, the game's `HealPlayerParty` is called before each floor, and the rows write battle state and force the four random rolls. Singles rows also faint the AI's benched Pokémon. 192/192 edited-log controls passed, including wrong challenge or floor, wrong trainer or format and missing progression evidence. The same job reran `control-noflags` and `turns-tower-single` with the changed harness: 44/44, with 704/704 edited logs and 16/16 other-build checks failing as required.

  ```powershell
  $run = "C:\Users\Michael\Documents\poke-earthbrown-master\build\earthbrown-regression-queue\archive\fl7\run-005\work"
  rtk proxy python -B tests/aiformats/floors.py --replay --workdir $run
  rtk proxy python -B tests/aiformats/floors.py --controls --workdir $run
  ```

  A live run takes `--romdir <folder>` in place of `--replay`, and needs the shared mGBA slot. In `fl7\`: `run-005.plan.json`, `run-005.matrix.txt`, `run-005.totals.txt`, `run-005.sha256.json` and the `run-005\` logs and screenshots.

  `run-004` failed and is kept: knockout passed, and the Mixed sessions failed on two harness faults. The walk to the stairs treated the double trainers' starting tiles as walls after they had moved. The Tower does not heal between floors, so the lead fainted and the 4F party order no longer matched the rows' assumption. No expected result changed.

  **One `chosen` and one `mon` record per battler (2027-01-01, reviewed by Codex on 2027-01-01).** The unforced decision rows kept both kinds by battler, so a second record replaced the first, and a duplicated record could still pass. Each of those rows now needs:

  - exactly one `chosen` record for every expected AI battler: battler 1 in singles and Knockout, battlers 1 and 3 in doubles;
  - at each AI decision, exactly one `mon` record (the scoring inputs) for every battler on the field: 0 and 1, or 0 to 3 in doubles. None may come before the first decision.

  A missing, duplicated (identical or conflicting, in either order) or unexpected record fails the row, naming the row and battler, and for `mon` the decision. The flag, roster, target and score checks are unchanged, and a move tied for the best score is still accepted. Only the harness changed; the checks below read the archived logs, with no ROM build and no mGBA run.

  The two commands above are unchanged. `--replay` again gave 236/236 per ROM (944/944). `--controls` now also alters these records, and the rule rows' `mon` and `history` records (see **Foresight AI**), and exits 0 only if every group passes:

  | Tower controls | FireRed 1.1 | FireRed Definitive | LeafGreen 1.1 | LeafGreen Definitive | Total |
  | --- | --- | --- | --- | --- | --- |
  | Earlier edited logs, failed as required | 48/48 | 48/48 | 48/48 | 48/48 | 192/192 |
  | Altered `chosen` records, rejected for the intended reason | 96/96 | 96/96 | 96/96 | 96/96 | 384/384 |
  | Altered `mon` records, rejected for the intended reason | 270/270 | 270/270 | 270/270 | 270/270 | 1080/1080 |
  | Rule rows: altered `mon` records, rejected for the intended reason | 3894/3894 | 3894/3894 | 3894/3894 | 3894/3894 | 15576/15576 |
  | Rule rows: altered `history` records, rejected for the intended reason | 3054/3054 | 3054/3054 | 3054/3054 | 3054/3054 | 12216/12216 |
  | Choice switched to another tied best move, accepted | 14/14 | 11/11 | 14/14 | 11/11 | 50/50 |

  The altered `chosen` and `mon` records in the first two new groups cover all 14 unforced decision rows (12 singles, 2 doubles) of each ROM: every AI battler's `chosen` record, and every battler's `mon` record at every decision. Each is removed; duplicated; given a conflicting duplicate before, and after, the real record; copied to a battler that should have none; or moved to that battler. In doubles each `mon` record is also moved to the other decision, and in every row one is copied ahead of the first decision. The altered row gives only the intended reasons, every other case of that log still gets a verdict and passes, and the unedited logs pass. The rule-row controls judge one row at a time. `test_floors.py` runs all of these on its made-up logs (14724/14724 per game).

  The previous check had passed every identical duplicate, every conflicting duplicate with the real record last, the extra `chosen` records and the `mon` records ahead of the first decision.

  The AI replay and selection controls under **Foresight AI** were rerun: 732/732 verdicts (183 per ROM), 14888/14888 edited logs and 556/556 other-build checks failed as required, and 86/86 controls passed. The five `fl7` run folders match the coordinator's SHA-256 manifests, before and after. Outputs are in the worktree's ignored `build\ai-formats\offline\choice-check\`.

  Still open:

  - [ ] Single and Double challenges above 1F. Knockout and Mixed upper floors and the roof were covered in `run-005`.
  - [ ] A Battle Tower battle entered through the game (the Battle Tower coverage is its flag only), and e-Reader battles (not set up).
  - [ ] Some conflicting `party`, `saw` and `cmd` records can pass in rows that do not compare those values.
  - [ ] Physical hardware, Game Link Cable, Wireless Adapter and Pal Park.

- [x] **Facade AI** — Score Facade using the user's status. **Reviewed 2026-12-27.**

  **Incorrect check.** `AI_CV_Facade` (`data/battle_ai_scripts.s`) read `AI_TARGET`'s status. The move doubles on the *user's* status: `BattleScript_EffectFacade` uses `jumpifstatus BS_ATTACKER`. Both use the same mask (poison, toxic, burn, paralysis), so only the battler was wrong.

  **Fix.** Under `EARTHBROWN` the rule reads `AI_USER`. The Makefile now passes `--defsym EARTHBROWN=1` to the assembler, because `data/*.s` does not get `CPPFLAGS`. Damage, other score rules, tie-breaking and link code are unchanged; link battles do not run the trainer AI. A pre-fix build of the same sources differs from the fixed ROM by one byte (offset `0x1DBDA1`, `00` to `01`).

  **Regression.** `tests/facade/run.py` plays one trainer battle per ROM, one case per turn, with the decision made through `BattleAI_ChooseMoveOrAction`. The foe is a level 40 Zigzagoon with Facade and Mega Kick, against a level 50 Lapras using Splash. Statuses, move order and AI flags are written as the decision starts, and HP and PP are restored. Controlled rolls: simulated damage 100%, chosen tie-break index, no critical hit, full damage, accurate, no full paralysis or thaw. Each of 16 status pairs runs three ways:

  | Mode | AI flags | Moves | Ties go to |
  | --- | --- | --- | --- |
  | `viability` | 2 (`CHECK_VIABILITY`) | Mega Kick, Facade | Mega Kick, so Facade is chosen only when its point decides |
  | `full` | 7 (ordinary trainer flags) | Facade, Mega Kick | Facade |
  | `exec` | 2 | Mega Kick, Facade | Facade, so it always runs |

  Facade's score in `viability` / `full` (Mega Kick scored 100 in every case):

  | User / target | Stock 1.1 and pre-fix | Fixed | Damage multiplier if Facade runs |
  | --- | --- | --- | --- |
  | healthy / healthy | 100 / 99 | 100 / 99 | 1 |
  | healthy / poison, burn, paralysis, toxic | **101 / 100** | 100 / 99 | 1 |
  | poison, burn, paralysis, toxic / healthy | **100 / 99** | 101 / 100 | 2 |
  | poison / sleep, burn / freeze, paralysis / sleep | **100 / 99** | 101 / 100 | 2 |
  | sleep, freeze / healthy | 100 / 99 | 100 / 99 | move does not run |
  | sleep / burn, freeze / paralysis | **101 / 100** | 100 / 99 | move does not run |

  Bold scores disagree with the move's condition. Where Facade scored 101 (`viability`) or at least 100 (`full`) the trainer chose it; otherwise it chose Mega Kick. Sleep and freeze are scoring controls only: the AI still picks a move, which then does not execute. All 48 cases met expectations on each of the three ROMs; for stock and pre-fix that means showing the old behavior.

  Commands (PowerShell, MSYS2 on `PATH`):

  ```powershell
  rtk make earthbrown
  rtk make compare_firered_rev1
  rtk proxy python tests/facade/run.py
  ```

  Both builds and the run used a private copy of the source tree and of mGBA, because other work was building and testing in this folder. That copy included the other in-progress changes present on 2026-12-27. `compare_firered_rev1` passed; EarthBrown linked 15,403,808 bytes. SHA-1: fixed `f495083e…`, pre-fix `aab8adf7…`.

  Untested:

  - [ ] Physical hardware.
  - [x] Double battles. FireLeaf follow-up verified doubles scoring.
  - [x] Trainer Tower battles. FireLeaf follow-up verified the forced AI flags.
  - [x] Battle Tower AI flags. FireLeaf exercised the flag fixture; mode entry remains unverified.
  - [ ] e-Reader battles. The shared flag branch was exercised, but direct battle entry remains untested.
  - [ ] Two-console link play. The changed script is not used there.
  - [ ] Other regression suites.

  Seen during testing, not changed: AI damage estimates leave out Facade's doubling, so `TRY_TO_FAINT` still treats it as a 70-power move.

  Independent Codex review reran the full matrix on the archived ROM and ELF pairs with private mGBA settings. All 48 cases passed on each ROM. Both controls failed 39 cases when judged against the corrected behavior. The EarthBrown ROMs differ by a single battler operand byte, and the stock ROM matches `firered_rev1.sha1`. The review used the archived builds because other sessions had been rebuilding the shared checkout.

  **FireLeaf Definitive: doubles and special trainer formats (2026-12-31, reviewed by Codex on 2027-01-01).** Setup, flags, hashes, commands and evidence paths are in the FireLeaf follow-up under **Foresight AI**. Retail 1.1 and Definitive met their expectations in FireRed and LeafGreen.

  Facade's score beside Splash (100). Singles are identical in Trainer Tower and under the Battle Tower flag; the AI user is battler 1 and its target battler 0.

  | Status | Retail 1.1 | Definitive |
  | --- | --- | --- |
  | none | 100 | 100 |
  | user poison, burn, paralysis or toxic | 100 | 101, chosen |
  | target poison or burn | 101, chosen | 100 |
  | user paralysis, target burn | 101, chosen | 101, chosen |
  | user sleep, target burn | 101, chosen | 100 |

  Doubles move a poison, burn or paralysis status between the four battlers and hold the rest equal (identical in Trainer Tower and the ordinary double). Scores are for AI battler 1 / AI battler 3.

  | Both aim at | Status on | Retail 1.1 | Definitive |
  | --- | --- | --- | --- |
  | battler 0 | AI battler 1 | 100 / 100 | **101** / 100 |
  | battler 0 | AI battler 3 | 100 / 100 | 100 / **101** |
  | battler 0 | the target, battler 0 | 101 / 101 | 100 / 100 |
  | battler 0 | battler 2 | 100 / 100 | 100 / 100 |
  | battler 2 | battler 0 | 100 / 100 | 100 / 100 |
  | battler 2 | the target, battler 2 | 101 / 101 | 100 / 100 |
  | battler 2 | AI battler 1 | 100 / 100 | **101** / 100 |
  | battler 2 | AI battler 3 | 100 / 100 | 100 / **101** |

  Per ROM, in both games: 37/37 live (9 Tower singles, 9 Tower doubles, 9 ordinary double, 9 Battle Tower flag, 1 control); edited logs that failed, 796/796 retail and 808/808 Definitive; other-build failures 36/36.

  Still open:

  - [ ] Statuses were written, and the scoring turns were not played out. AI damage estimates still leave out Facade's doubling.
  - [ ] The untested modes, hardware, link and Pal Park items listed under **Foresight AI**.

- [x] **Weather AI** — Clear the AI's weather result in clear conditions and account for weather suppression when scoring the healing moves. **Reviewed 2026-12-27.**

  **Cause.** `Cmd_get_weather` (`src/battle_ai_script_commands.c`) stores a result only when a weather is set. In clear weather, the next `if_equal` reads whatever an earlier command left behind. That is usually the *target's* Ability, fetched by `CHECK_BAD_MOVE`: Stench (1) reads as rain, Drizzle (2) as sandstorm, Speed Boost (3) as hail, and no Ability (0) would read as sun. In the Rain Dance rule, a slower user's own Ability is left there instead. Separately, the healing rules ignore Cloud Nine and Air Lock, which the moves obey.

  **Battler operands.** No rule names the wrong battler. Rain Dance reads the user's speed, HP and Ability (the AI reads its own Ability from the battler, without guessing); Sunny Day and Hail read the user's HP; healing reads the user's HP and the target's speed. The dependence on the target came only from the leftover value.

  **Fix** (`EARTHBROWN` only, C only). `get_weather` starts from a "no weather" result. For Morning Sun, Synthesis and Moonlight it also returns that when `WEATHER_HAS_EFFECT` is false. No script, move mechanic, tie resolution, save or Pokémon data changes.

  **Rules compared with the engine.**

  | Rule | Move behavior | Error |
  | --- | --- | --- |
  | Bad-move −8: Rain Dance, Sunny Day, Sandstorm, Hail | fails if that weather is set, Cloud Nine or not | clear weather only |
  | +1 to replace another weather: Rain Dance, Sunny Day, Hail | sets the new weather | clear weather only |
  | −2: Morning Sun, Synthesis, Moonlight | heals 1/2 if clear or suppressed, 2/3 in sun, else 1/4 | clear weather and suppression |
  | Semi-invulnerable weather typing | — | never ran; see **Move-history AI** below |

  **Link play.** No link battle runs these scripts: only `OpponentHandleChooseMove` uses them, and only `InitSinglePlayerBtlControllers` installs that controller. No separate retail path is needed. Trainer Tower, Battle Tower and e-Reader battles use the same AI and do change.

  **Regression.** `tests/weatherai/run.py` with `weather_ai_test.lua`. Each ROM starts a new game with no save file. Setup calls game functions and patches a trainer's table entry in the emulator's copy of the ROM: AI flags 7 (`CHECK_BAD_MOVE`, `CHECK_VIABILITY`, `TRY_TO_FAINT`), no items. Singles is player battler 0 against AI battler 1 (Youngster Ben); doubles is 0 and 2 against 1 and 3 (the Twins).

  - Fixture rows load one savestate taken before the AI decides, write weather, species, Ability, types, HP, speed and moves as `BattleAI_SetupAIData` is entered, and read the scores of the normal decision.
  - `engine-*` rows let the turn play out to check the move itself.
  - The turn session writes no battle state: the player changes the weather with its own moves over eight turns.
  - Controlled rolls: the doubles target; the species guess for a two-Ability target; `if_random_less_than` never taken (255); ties go to the lowest move slot.

  Every row holds the candidate and Splash. Splash scored 100 on every ROM. The log also records what `get_weather` returned; on the fixed build it matched the current weather, or "none" when clear or suppressed for healing.

  **Differences.** Candidate score; a bold score disagrees with the move. "Chosen" means the AI picked the candidate over Splash.

  | Case (target unless noted) | Stock 1.1 and pre-fix | Fixed (expected and observed) |
  | --- | --- | --- |
  | Clear, Hail vs Ninjask | **92** | 100, chosen |
  | Clear, Hail vs Grimer (Stench) | **101, chosen** | 100 |
  | Clear, Sunny Day vs Ninjask or Grimer | **101, chosen** | 100 |
  | Clear, Rain Dance vs Grimer | **92** | 100, chosen |
  | Clear, Rain Dance vs Ninjask | **101, chosen** | 100 |
  | Clear, Rain Dance, slower Speed Boost *user* vs Snorlax | **101, chosen** | 100 |
  | Clear, Sandstorm vs Kyogre (Drizzle; state only reachable by writing it) | **92** | 100, chosen |
  | Clear, Moonlight vs Ninjask, Grimer or Kyogre; Morning Sun vs Ninjask | **100** | 102, chosen |
  | Same, user at full HP | **95** | 97 |
  | Same, user faster | **90** | 92 |
  | Rain or hail, Moonlight, target Cloud Nine or Air Lock | **100** | 102, chosen |
  | Sand, Moonlight, *user* Cloud Nine | **100** | 102, chosen |
  | Rain, Synthesis, target Air Lock | **100** | 102, chosen |

  **Controls**, identical on all three ROMs:

  | Case | Score |
  | --- | --- |
  | Clear vs Snorlax (no matching Ability) | weather moves 100, healing 102 |
  | Clear, Hail or Rain Dance vs Grimer guessed Sticky Hold | 100 |
  | Weather move already set (including downpour, Drizzle, Drought and Sand Stream values), with or without Cloud Nine or Air Lock | 92 |
  | Hail, Sunny Day or Rain Dance under a different weather; Sandstorm in rain | 101; 100 |
  | Healing in rain, sand or hail; in sun, also with Cloud Nine | 100; 102 |
  | Rain Dance, user faster: Swift Swim, Rain Dish, Speed Boost | 100, 101, 100 |
  | Rain Dance, user slower: Water Veil, Swift Swim | 100, 101 |
  | Clear, Hail, Sunny Day or Rain Dance at 30% HP | 99 |

  **Turns** (AI Jolteon, player Grimer; Moonlight score at clear, rain, sun, four turns of sand, clear again after it expired). Stock and pre-fix: 95, 95, 97, 90, 90, 90, 90, 90. Fixed: **97**, 95, 97, 90, 90, 90, 90, **92**. The sand and final scores are lower because the user had taken sand damage.

  **Doubles** (both AI battlers in every row). Clear Hail scored 92 on stock and pre-fix when the AI's chosen target was a Ninjask and 100 when it was the Snorlax beside it; fixed scored 100 either way. Clear Moonlight vs the Ninjask scored 100, fixed 102. With Cloud Nine on the AI's own partner in rain, both battlers scored 100, fixed 102. Each battler's Rain Dance followed its own Ability on all ROMs.

  **Engine checks**, identical on all three: Moonlight from 66 of 220 HP ended at 176 clear, 121 rain, 212 sun, 108 sand or hail (after 13 weather damage), and 176 in rain with Cloud Nine or hail with Air Lock. Rain Dance and Sunny Day failed on their own weather despite suppression.

  **Evidence** (mGBA 0.11.0): `rtk make earthbrown` passed (15,403,808 bytes linked) and `rtk make compare_firered_rev1` reported `OK`. All 104 rows passed on each of the three ROMs; for stock and pre-fix that means showing the old scores. Other sessions were editing this tree, so the final pair was built from one private copy of it, differing only in this fix (the fixed ROM is byte-identical to the live build). Both include the other unreviewed changes then present. SHA-1: FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`, pre-fix `1d6a0babf28a3749a93d3891bb846d4838526fb1`, fixed `517fbe0388911b2f73a5ba6a991c46a2b375dea7`. An earlier run against a pre-fix build of the tree before the fix (`5cc2b7f410b10fc905e212545367dc8c043aaf6a`, in `build/weatherai-test/prefix/`) gave the same results.

  ```powershell
  rtk make earthbrown
  rtk make compare_firered_rev1
  rtk proxy python tests/weatherai/run.py
  ```

  The Move-history AI change below later updated the Fly scoring rows. The harness now has 106 rows. The weather-only `matched/fixed` ROM is expected to retain stock Fly scores.

  The harness runs a private copy of mGBA under `build/weatherai-test/`, so concurrent harnesses do not share `qt.ini`.

  Remaining gaps:

  - [x] Semi-invulnerable typing was swapped but unreachable. Fixed with the move-history checks; see **Move-history AI** below.
  - [ ] Not treated as this bug: under Cloud Nine or Air Lock, replacing one weather with another still scores +1. By source inspection, a Rain Dish user still gets +1 for Rain Dance while it is raining (net 93), and no rule considers Sand Veil, or Dig and Dive avoiding weather damage.
  - [ ] Trainer Tower, Battle Tower and e-Reader battles.
  - [ ] Physical hardware, two-console link play and Pal Park.
  - [ ] Other regression suites.

  Independent Codex review ran all 106 rows on the archived weather-only build with stock Fly expectations. All passed. The complete current matrix also passed 106 of 106 each on stock FireRed 1.1, the matched weather pre-fix build, and the build with both fixes. The stock ROM matched `firered_rev1.sha1`.

  **FireLeaf Definitive: doubles and special trainer formats (2026-12-31, reviewed by Codex on 2027-01-01).** Setup, flags, hashes, commands and evidence paths are in the FireLeaf follow-up under **Foresight AI**. Retail 1.1 and Definitive met their expectations in FireRed and LeafGreen. Each row also checks what `get_weather` returned.

  Candidate score beside Splash (100). Singles are identical in Trainer Tower and under the Battle Tower flag; doubles in Trainer Tower and the ordinary double, with both AI battlers agreeing.

  | Case | Retail 1.1 | Definitive |
  | --- | --- | --- |
  | Clear, Hail vs Speed Boost target; Rain Dance vs Stench target | 92 | 100, chosen |
  | Clear, Sunny Day vs Stench target | 101, chosen | 100 |
  | Clear, Moonlight vs Speed Boost target | 100 | 102, chosen |
  | Rain or hail, healing with Cloud Nine or Air Lock on the other side | 100 | 102, chosen |
  | Sand, Moonlight, AI user Cloud Nine | 100 | 102, chosen |
  | Rain, Moonlight, nothing suppressing | 100 | 100 |
  | Sun, Morning Sun | 102, chosen | 102, chosen |
  | Rain, Rain Dance, Cloud Nine target | 92 | 92 |
  | Doubles: rain, Moonlight, Cloud Nine on the AI's partner or Air Lock on the untargeted foe | 100 | 102, chosen |
  | Doubles: clear, Hail, Speed Boost foe in battler 0, AI aims at battler 2 | 100 | 100 |

  Per ROM, in both games: 35/35 live (11 Tower singles, 6 Tower doubles, 6 ordinary double, 11 Battle Tower flag, 1 control); edited logs that failed, 757/757 retail and 725/725 Definitive; other-build failures 26/26.

  **Limitations observed, unchanged.** These 20 rows per ROM (10 Tower singles, 10 Battle Tower flag) record current behavior (one of them is the full move record under **Move-history AI**) and passed on all four ROMs, with 380/380 retail and 362/362 Definitive edited logs failing:

  | Case | Retail 1.1 | Definitive |
  | --- | --- | --- |
  | Rain Dance while raining, Rain Dish user | 93 | 93 |
  | Rain Dance replacing sun under Cloud Nine | 101, chosen | 101, chosen |
  | Sandstorm, Sand Veil user | 100 | 100 |
  | Dig in hail, Dive in sandstorm, user slower | 99 | 100, chosen |

  Played out, Dig in hail and Dive in sandstorm took no weather damage, while Splash lost 1/16 of maximum HP. Neither build's AI scores that benefit.

  Still open:

  - [ ] The limitations above (no rebalance was attempted).
  - [ ] The untested modes, hardware, link and Pal Park items listed under **Foresight AI**.

- [x] **Move-history AI** — Use observed moves and guard the AI's move effect, power and type lookups. **Reviewed 2026-12-27.**

  **Cause.** Without `BUGFIX`, for `AI_TARGET`, `Cmd_if_has_move_with_effect` always jumps and `Cmd_if_doesnt_have_move_with_effect` never does, whatever the player has used. The record they should read also fills with repeats (one entry per decision, eight slots, so an eight-turn run of one move leaves no room for Protect), stores `MOVE_UNAVAILABLE` (0xFFFF, past the end of `gBattleMoves`) and survives switches, so a replacement inherits its predecessor's moves.

  **Fix** (`EARTHBROWN` only).

  - Both commands test the recorded moves and branch on the result.
  - The record holds each move once, skips `MOVE_UNAVAILABLE`, and is cleared when the AI finds another party slot in that battle position. `struct BattleHistory` gains two bytes in what was padding; it stays 0x30 bytes, lives in battle heap memory and is never saved. The AI still does not read the player's unused moves.
  - `AI_CV_Sleep` checks `AI_USER`, not `AI_TARGET`, for Dream Eater and Nightmare: they are the moves that exploit the target's sleep.
  - `AI_CV_SemiInvulnerable`, now reachable, has its hail (Ice) and sandstorm (Rock, Ground, Steel) type checks swapped back, and `get_weather` reports no weather for it under Cloud Nine or Air Lock.
  - `get_move_effect_from_result` treats a result of `MOVES_COUNT` or more as `MOVE_NONE`. The history fix made Fly and Dig reach it with `MOVE_UNAVAILABLE` (`0xFFFF`) as the target's last move. The check is in the command, so its other script callers get it too.
  - `get_move_type_from_result` and `get_move_power_from_result` do the same. The Defense-raising, Sp. Def-raising, Disable, Counter and Mirror Coat rules pass them the target's last move. Stock reads past the table there too and is left as it is.

  **Scripts that use the checks.** `AI_TARGET` forms: Sleep, healing, Rest, Protect, charge-up moves, semi-invulnerable moves and Snatch. The only `AI_USER` use (Toxic) already worked.

  **Differences** (candidate score beside Splash, which stayed at 100). Scores depending on a random branch give the value every `if_random_less_than` saw; otherwise 255, so none was taken.

  | Case | Stock 1.1 and pre-fix | Fixed (expected and observed) |
  | --- | --- | --- |
  | Razor Wind, Skull Bash or Sky Attack; no Protect seen (also: only Endure seen, or Protect known but never used) | 98 | 100 |
  | Razor Wind at 30% HP, nothing seen | 98 | 99 |
  | Fly or Dig, nothing seen; user not outsped | 99; 99 | 100; 101 |
  | Sing with no Dream Eater or Nightmare (also with the *target* known to have one) | 101 | 100 |
  | Recover, no Snatch seen (roll 50) | 100 | 102 |
  | Rest, no Snatch seen (roll 20) | 100 | 103 |
  | Protect, no healing or Defense Curl seen | 100 | 102 |
  | Snatch at a low-HP, faster target, nothing seen (roll 200; 255) | 102; 102 | 98; 101 |

  **Controls**, identical on all three ROMs: charge-up 98, Fly 99, Recover 100 (roll 50) and Rest 100 (roll 20) once Protect, Detect or Snatch is seen; Protect 100 and Snatch 102 once Recover or Defense Curl is seen; Sing 101 when the user knows Dream Eater or Nightmare.

  These change how often the EarthBrown AI picks these moves: Protect, charge-up moves, Fly and Dig more; Snatch and unsupported sleep moves less.

  **Regression.** `tests/movehistoryai/run.py`, using the weather harness and its mGBA script (same new-game setup, AI flags 7, doubles target and tie rolls).

  - Fixture rows write the record, the target's last move, its party index or the user's first-turn flag as `BattleAI_SetupAIData` is entered. The game's recorder and scripts then run. They also cover an older move, repeats, `MOVE_UNAVAILABLE`, a full record and a switch.
  - Doubles rows give each player position its own record; both AI battlers read the one for their target.
  - The turn session writes no battle state. The player uses Splash for eight turns, then Protect, switches, and attacks. Stock and pre-fix scored Razor Wind 98 on all 13 decisions, with their record full of Splash before Protect was used. Fixed scored 100 for nine decisions, 98 for the two after Protect, and 100 again against the new Pokémon.
  - `tests/weatherai/run.py` now covers Fly in clear, hail and sandstorm by type, under Cloud Nine and Air Lock, and in doubles: fixed scores 100 or 101, stock and pre-fix 99.

  **Link play.** As for Weather AI above, no link battle runs these scripts or the recorder. Trainer Tower, Battle Tower and e-Reader battles use the same AI and do change.

  **Evidence before the lookup guard** (mGBA 0.11.0): `rtk make earthbrown` passed (15,403,808 bytes linked, the same as pre-fix) and `rtk make compare_firered_rev1` reported `OK`. `tests/movehistoryai/run.py` passed 57 of 57 rows and `tests/weatherai/run.py` 106 of 106 on each of the three ROMs; for stock and pre-fix that means showing the old scores. The move-history pre-fix ROM was built from a private copy of the tree taken before the edits; the fixed ROM built there is byte-identical to the live build. SHA-1: FireRed 1.1 `dd5945db9b930750cb39d00c84da8571feebf417`, pre-fix `517fbe0388911b2f73a5ba6a991c46a2b375dea7`, fixed `306481c922d97787cd177df7c346ddea3fbcf495`. The weather run used its older pre-fix ROM, `5cc2b7f410b10fc905e212545367dc8c043aaf6a`.

  Independent Codex review reran all 57 move-history rows on each archived ROM. All passed their build-specific expectations. The pre-fix ROM failed 37 rows when judged against the corrected behavior. Both EarthBrown ELFs allocate `0x30` bytes for `BattleHistory`, and the stock ROM matches `firered_rev1.sha1`.

  ```powershell
  rtk make earthbrown
  rtk make compare_firered_rev1
  rtk proxy python tests/movehistoryai/run.py
  rtk proxy python tests/weatherai/run.py
  ```

  **Lookup guard** (mGBA 0.11.0). Six added rows cover Fly and Dig with clear weather, a faster AI user and no Protect or Detect seen. Each asserts the move ID entering the lookup, the effect leaving it and a script advance of one byte. An unguarded out-of-range read lands in map data, so for the duration of that lookup the test writes `0xEE` over the byte it would read. The unpoisoned byte was 153 on both the pre-guard and guarded builds, so the pre-guard build returns a wrong effect without the marker too.

  Results are the same for Fly and Dig: candidate score, then the lookup.

  | Target's last move | Stock 1.1 and history pre-fix | Pre-guard | Guarded |
  | --- | --- | --- | --- |
  | `MOVE_UNAVAILABLE` | 99; not reached | 101; `0xFFFF` gives 238 (the marker), **fails** | 101; `0xFFFF` gives 0 (`EFFECT_HIT`, as for `MOVE_NONE`) |
  | `MOVE_NONE` | 99; not reached | 101; gives 0 | 101; gives 0 |
  | `MOVE_LOCK_ON` | 99; not reached | 100; gives 94 (`EFFECT_LOCK_ON`) | 100; gives 94 |

  | ROM | SHA-1 | Move history | Weather |
  | --- | --- | --- | --- |
  | Stock FireRed 1.1 | `dd5945db9b930750cb39d00c84da8571feebf417` | 63/63 | 106/106 |
  | History pre-fix | `517fbe0388911b2f73a5ba6a991c46a2b375dea7` | 63/63 | not run |
  | Weather pre-fix | `5cc2b7f410b10fc905e212545367dc8c043aaf6a` | not run | 106/106 |
  | Pre-guard, judged as fixed | `306481c922d97787cd177df7c346ddea3fbcf495` | 61/63: `fly-last-unavailable` and `dig-last-unavailable` fail | not run |
  | Guarded | `45c762e3a16a82995242c856733da752ef3bdf59` | 63/63 | 106/106 |

  The failing assertion for Fly is `lookups [(1, 19, 65535, 238, 1)], wanted [(1, 19, 65535, 0, 1)]` (battler, candidate, move in, effect out, script advance). Dig's is the same with candidate 91. `rtk make earthbrown` passed (15,403,808 bytes linked, unchanged) and `rtk make compare_firered_rev1` reported `OK`. The pre-guard and guarded ROM and ELF pairs are under `build/movehistoryai-test/matched/`; between those builds the only source file changed was `src/battle_ai_script_commands.c`.

  The last command below was that guard's pre-guard control, which failed exactly its two rows at the time.

  ```powershell
  rtk proxy python tests/movehistoryai/run.py --fixed build/movehistoryai-test/matched/preguard/pokeearthbrown
  ```

  **Type and power lookup guard** (mGBA 0.11.0). Every one of these rules looks up the power of the target's last move first. The rules with a type lookup reach it only if power is nonzero. Twenty-three added rows cover all five rules. They assert the move ID entering each lookup, the value leaving it and a script advance of one byte, using the same `0xEE` marker for out-of-range reads. In the archived pre-guard ROM, the original bytes at those positions were 6 for power and 153 for type.

  Candidate score after `MOVE_UNAVAILABLE`; Splash is 100. Stock, history pre-fix and pre-guard score alike.

  | Rule (candidate) | Unguarded | Guarded (same as `MOVE_NONE`) |
  | --- | --- | --- |
  | Defense-raising (Harden, half HP, roll 0) | 98 | 100 |
  | Sp. Def-raising (Amnesia, half HP, roll 0) | 100 | 100 |
  | Disable | 101 | 99 |
  | Counter | 99 | 100 |
  | Mirror Coat (roll 0) | 99 | 100 |

  Pound and Surf controls give their own power and type (40 and Normal, 95 and Water) and unchanged scores on every ROM.

  Once power is guarded, the scripts stop before the type lookup for an unavailable move. To test the type check itself, four `-typeswap` rows write `MOVE_UNAVAILABLE` into the target's last move between the two lookups. The game cannot do that.

  | ROM | SHA-1 | Move history | Weather |
  | --- | --- | --- | --- |
  | Stock FireRed 1.1 | `dd5945db9b930750cb39d00c84da8571feebf417` | 86/86 | 106/106 |
  | History pre-fix | `517fbe0388911b2f73a5ba6a991c46a2b375dea7` | 86/86 | not run |
  | Weather pre-fix | `5cc2b7f410b10fc905e212545367dc8c043aaf6a` | not run | 106/106 |
  | Pre-guard (effect check only), judged as fixed | `45c762e3a16a82995242c856733da752ef3bdf59` | 77/86 | not run |
  | All three lookups guarded | `be33036a2b0e48bee5ad00951121c830e8f0ccea` | 86/86 | 106/106 |

  The nine pre-guard failures are the five `-last-unavailable` rows and the `-typeswap` rows for Defense, Sp. Def, Counter and Mirror Coat. `rtk make earthbrown` passed (15,403,808 bytes linked, unchanged) and `rtk make compare_firered_rev1` reported `OK`. The pairs are `preguard-typepower` and `guarded-typepower` under `build/movehistoryai-test/matched/`; between those builds the only source file changed was `src/battle_ai_script_commands.c`.

  ```powershell
  rtk proxy python tests/movehistoryai/run.py --fixed build/movehistoryai-test/matched/preguard-typepower/pokeearthbrown
  ```

  That command is this guard's pre-guard control and is expected to fail those nine rows.

  Independent Codex review verified that all three compiled commands check the full 32-bit result before reading the move table and advance the script once. The guarded ROM (`be33036a…`) passed all 86 move-history cases and all 106 weather cases in fresh mGBA runs with private settings. All six Fly and Dig lookup cases passed. Fresh controls reproduced exactly the two unavailable-move effect failures and the nine power and type failures on their respective pre-guard ROMs. The archived stock and pre-fix matrices also passed their build-specific expectations, and stock matched `firered_rev1.sha1`.

  Remaining gaps:

  - [ ] The record is still partial: a move is seen only when the AI next decides with that position as its target, and a Pokémon that leaves is forgotten once the AI looks at its replacement.
  - [ ] Not treated as this bug: no rule considers that Dig and Dive users take no weather damage.
  - [ ] Trainer Tower, Battle Tower and e-Reader battles.
  - [ ] Physical hardware, two-console link play and Pal Park.
  - [ ] Other regression suites.

  **FireLeaf Definitive: doubles and special trainer formats (2026-12-31, reviewed by Codex on 2027-01-01).** Setup, flags, hashes, commands and evidence paths are in the FireLeaf follow-up under **Foresight AI**. Retail 1.1 and Definitive met their expectations in FireRed and LeafGreen.

  Candidate score beside Splash (100). Singles are identical in Trainer Tower and under the Battle Tower flag.

  | Case | Retail 1.1 | Definitive |
  | --- | --- | --- |
  | Razor Wind: no Protect seen; Protect known but never used; repeated move; after a switch | 98 | 100, chosen |
  | Razor Wind: Protect recorded, or just used | 98 | 98 |
  | Fly, last move unavailable (effect guard); Lock-On (effect 94) | 99; 99 | 101; 100, chosen |
  | Counter, last move unavailable (power guard) | 99 | 100, chosen |
  | Counter after a physical; a special move | 101; 99 | 101; 99 |
  | Counter; Harden, last move turning unavailable between lookups (type guard) | 99; 98 | 101; 100, chosen |

  The type guard cannot be reached by play: the harness changes the last move between the two lookups. Out-of-range reads are marked with a poison byte, as in the earlier lookup-guard rows.

  **Ownership in doubles** (Trainer Tower and ordinary double). Each player position has its own record, and a decision reads and writes its own target's. With Protect recorded for battler 0 only, Definitive scored 98 aiming at battler 0 and 100 at battler 2; the same held for battler 2's record. With the two AI battlers aimed apart, only the one aimed at the Protect user scored 98. A switch in battler 0's position cleared that record alone. Retail scored 98 in all of these.

  **Real turns** (Trainer Tower; no history written). Singles, over five turns: the player used Splash, Protect, switched and used Splash again. Definitive scored Razor Wind 100, 100, 98 after Protect, then 100 and 100 against the replacement; retail scored 98 throughout. Doubles, over three turns: after battler 0 used Protect, only the AI battler aimed at it scored 98, and after that Pokémon switched both scored 100.

  **What the AI remembers.** Only the decision's own target is observed: a Protect used by the other player battler is not recorded (both AI battlers scored 100). The record holds eight moves, so with eight stored a newly used Protect is missed (Definitive 100, retail 98).

  Per ROM, in both games: 51/51 live (13 Tower singles, 8 Tower doubles, 8 real turns, 8 ordinary double, 13 Battle Tower flag, 1 control); edited logs that failed, 1048/1048 retail and 976/976 Definitive; other-build failures 37/37. The full-record row is counted with the 20 limitation rows under **Weather AI**.

  Still open:

  - [ ] Real turns do not cover Fly, Dig, Counter or the lookup guards, or a switch that replaces a fainted Pokémon.
  - [ ] The untested modes, hardware, link and Pal Park items listed under **Foresight AI**.

- [x] **AI Ability record after a foe's Intimidate** — Do not record a foe's Intimidate as the player side's Ability. **Reviewed by Codex on 2027-01-01.**

  **Source review.** The switch-in callers (`TryDoEventsBeforeFirstTurn` in `src/battle_main.c`, and the faint-handling step of `HandleFaintedMonActions` in `src/battle_util.c`) call `AbilityBattleEffects(ABILITYEFFECT_INTIMIDATE1, 0, ...)`. Its last step records the Ability against that argument, battler 0, the player's left Pokémon. The user of Intimidate is `gBattleStruct->intimidateBattler`. Without `BUGFIX`, only player-side records are kept, one per side, and `get_ability AI_TARGET` returns a non-zero record for either player battler. So after a foe's Intimidate the AI read `ABILITY_INTIMIDATE` for both. The record lasts until that Pokémon faints or another event writes over it.

  The AI then misses every `get_ability AI_TARGET` rule, including Volt Absorb, Water Absorb, Flash Fire, Wonder Guard and Levitate in `AI_CBM_CheckIfNegatesType` (`data/battle_ai_scripts.s`). The type-effectiveness check before it does not cover the last two: `Cmd_if_type_effectiveness` discards the flags `TypeCalc` returns, and neither Ability changes the damage it reads.

  **The other caller with battler 0.** `ABILITYEFFECT_TRACE` records the copied Ability, which is on a player Pokémon whichever side has Trace, so that record is right and is unchanged. `ABILITYEFFECT_INTIMIDATE2` has no caller.

  **Fix.** Under `FIRELEAF_DEFINITIVE`, `AbilityBattleEffects` records Intimidate against `intimidateBattler`. The player's own Intimidate is recorded as before; a foe's is not recorded. Link battles are unaffected: only the trainer and wild AI read the record, and no link controller runs it.

  **Regression.** `tests/intimidateai/run.py` fights a real trainer battle in FireRed and LeafGreen with AI flags 7. The foe is a level 30 Gyarados (Intimidate only) holding the move under test and Dream Eater, which always scores 92 against an awake target; a move the AI knows is absorbed scores 88, and one it knows Levitate or Wonder Guard stops scores 90. The player's Pokémon are level 50. The party comes from debugger calls, and the trainer's table entry is patched in the emulator's ROM copy. Intimidate runs in the game's own code. The Water Absorb, Trace, switch-in, player-Intimidate and left-hand doubles rows write no battle state. The other rows write the AI's moves and, where the target changes, its species, types and Ability as the AI starts to decide. Rows other than `water-absorb-unforced` fix the AI's doubles target, Ability guess, random scoring branches and tie-break.

  | Case | Retail 1.1 and pre-fix: score, move | Definitive: score, move |
  | --- | --- | --- |
  | Surf into Water Absorb (forced and unforced rolls) | 100, Surf | 88, Dream Eater |
  | Thunderbolt into Volt Absorb; Flamethrower into Flash Fire | 100, used | 88, Dream Eater |
  | Earthquake into Levitate; Surf into Wonder Guard | 100, used | 90, Dream Eater |
  | Doubles, both AI Pokémon (the right-hand one has no Intimidate), left Water Absorb and right Volt Absorb targets | 100, used | 88, Dream Eater |
  | Gyarados sent in after the lead faints | 100, Surf | 88, Dream Eater |
  | Controls: player's own Intimidate; foe's Trace | 100; 88 | same |

  On 2027-01-01 in mGBA 0.11.0, all 36 verdicts per game met expectations: 12 cases each on retail 1.1, the pre-fix Definitive and the fixed Definitive, in FireRed and LeafGreen. The pre-fix build failed the Definitive expectations in the nine affected cases per game, with retail's values, and passed the three unaffected ones. Retail and pre-fix ROMs are the shared builds of `e292a9818`, whose sources match the base commit `7f0be15b0`. The `COMPARE=1` rev1 builds with this change matched retail in both games. Fixed ROM SHA-1: FireRed `786ac95ff364ca6606da03b1103b007d2ea3c27a`; LeafGreen `524f1dfa31c2bbd2abb1b88936e08105fdfac635`. Logs and screenshots are in the shared queue's `archive/ai-intimidate/` (`run-001` red, before the Levitate and Wonder Guard rows were corrected; `run-002` builds; `run-003` all three ROMs).

  Live run, after `make compare_firered_rev1` and `make fireleafdefinitive_firered`: `python tests/intimidateai/run.py`. For LeafGreen add `--game lg --retail pokeleafgreen_rev1 --fixed pokefireleafdefinitive_leafgreen`. `--prefix` takes a pre-fix ROM.

  **Runner checks.** The live run and the offline replay share one validator. A session's log must hold exactly one `started|1` as its first record, exactly one `done|1` as its last and no logged `error`; otherwise the runner exits nonzero even when every row matches. Every AI decision's target is judged too: battler 0 in singles, and the row's target (0 left, 2 right) for both AI Pokémon in doubles.

  The log is also invalid if a `row` is not one of the session's or repeats a name, if a `decide` is outside a row (before the first, under an unknown one, or after `done`), if a battler has a second `chosen` in one row, or if a `decide`, `chosen` or `mon` record lacks a field or holds a non-number, or a `decide` target is not a battler 0–3. The message names the build, game, session, record number and row. A repeated row's targets are all still judged and each battler's first `chosen` stays, so a later record cannot hide an earlier one. Other logs are judged as usual.

  Offline replay of the `run-003` logs, with `ARCHIVE` the shared queue's `archive/ai-intimidate/run-003`. It reads the logs of all three builds and starts nothing:

  ```
  python -B tests/intimidateai/run.py --replay ARCHIVE/work-fr --game fr
  python -B tests/intimidateai/run.py --replay ARCHIVE/work-lg --game lg
  python -B tests/intimidateai/controls.py --archive ARCHIVE
  ```

  On 2027-01-01, with the row and record checks above, the replay met all 72 verdicts, 36 per game, including the nine pre-fix failures per game with retail's values; its verdict lines are identical to those of the original run. The controls passed 112/112, 56 per game. They damage scratch copies: missing, false, duplicate and misplaced markers, records after `done`, logged errors, a missing or empty log, wrong targets with scores and chosen moves left as logged, decisions outside a row, identical and target-hiding repeated rows, a second chosen move before or after the real one (singles, doubles and in a repeated row), and malformed targets and chosen moves. Each exits nonzero with the intended diagnostic and verdict changes and nothing on stderr, and unchanged copies pass. Against the validator as it was before these checks, the 64 older controls passed and the 48 new ones failed. The SHA-256 of all 358 files in `run-003` was the same before and after. The replay does not check which ROM or script produced a log. No ROM was built, no stub assembled and mGBA was not started: the revised live path has not run in mGBA.

  Runner limits, read from the code and not changed: only a battler's first `decide` in a row has its scores and history judged (later ones only their target); the first `mon` wins; unknown record kinds, such as a misspelled `decide`, and `chosen` or `mon` records before the first row are ignored.

  Seen during testing, not changed: the record is still one per side, so the player's own Intimidate, or any other recorded Ability, applies to both player Pokémon in doubles.

  Also seen, not changed: `Cmd_if_type_effectiveness` does not report Levitate or Wonder Guard immunity to any AI rule.

  Still open:

  - [x] Trainer Tower, where this was first logged, was verified in both games on the fixed ROM (see below). e-Reader and Battle Tower battles were not rerun; only ordinary and Trainer Tower battles were tested.
  - [ ] Other `get_ability` rules (Soundproof, status and stat-drop immunities) have no case of their own.
  - [ ] Hardware, cable, wireless, linked battles and Pal Park.

  **Trainer Tower (2027-01-01, reviewed).** The fix from `92d28a68e` holds in Single and Double challenge battles in FireRed and LeafGreen. No gameplay code changed. `tests/intimidateai/tower.py` enters through the lobby, wins floors 1–4 and reads the AI on 5F, where the Intimidate Pokémon is the Tower's own. AI flags were 7 in every decision. Battle type flags were `0x80008` (Single) and `0x80009` (Double), without the link-master bit.

  | Battle | How Intimidate activates | AI Pokémon and moves | Player's targets |
  | --- | --- | --- | --- |
  | Single challenge 5F, Camper Joey | Tauros comes in after Nidoking faints (faint-handling step) | Tauros: Earthquake, Body Slam, Rock Tomb, Pursuit | Vaporeon (Water Absorb) |
  | Double challenge 5F, Jos & Anne | Arcanine leads (before the first turn) | Blissey: Light Screen, Attract, Return, Psychic; Arcanine: Heat Wave, ExtremeSpeed, Roar, Dig | Vaporeon (Water Absorb), Jolteon (Volt Absorb) |

  Intimidate activated in every row (message and Attack stage). Retail and pre-fix read `ABILITY_INTIMIDATE` for the target; the fixed build read the target's real Ability. Scores are the move under test, then Dream Eater.

  | Row | Retail and pre-fix: read, scores, move | Fixed (expected and observed) |
  | --- | --- | --- |
  | Single, Surf into Water Absorb (forced and unforced rolls) | Intimidate; 100, 92; Surf | Water Absorb; 88, 92; Dream Eater |
  | Double, both AI Pokémon at the left target, Surf | Intimidate; 100, 92; Surf | Water Absorb; 88, 92; Dream Eater |
  | Double, both AI Pokémon at the right target, Thunderbolt | Intimidate; 100, 92; Thunderbolt | Volt Absorb; 88, 92; Dream Eater |
  | Single, Tauros's own moves into a written Levitate Weezing | Intimidate; Earthquake 99; Body Slam | Levitate; Earthquake 89; Body Slam |
  | Single and Double, Tower's own moves, nothing written | Intimidate | real Ability; chosen moves unchanged |

  On mGBA 0.11.0 all 60 verdicts per game met expectations across retail 1.1, pre-fix Definitive and fixed Definitive. The pre-fix build failed the fixed expectations on all seven 5F rows per game, with retail's values. An offline `--replay` of the saved logs gave the same verdict lines.

  **Fixtures and limits.**
  - A new game with no save file; the party (level 50) and the warp to the lobby come from debugger calls. The lobby, menus, stairs and floor triggers use button input.
  - To win floors 1–4, the foe's HP is set to 1 and the player's Speed to 999 before each choice, and `HealPlayerParty` is called before each floor. The Single 5F knockout of Nidoking uses the HP and Speed writes; the Speed is restored before Tauros decides.
  - The Surf and Thunderbolt rows replace the Tower Pokémon's moves with that move and Dream Eater as the AI starts to decide. The Tower's own moves never changed the chosen move in these two battles: only the written moves show a different choice. With their own moves, the Levitate row shows only the Earthquake score change.
  - Except in the unforced row, the doubles target, Ability guess, random scoring branches and tie-break are forced.
  - In the Double rows with nothing written, Arcanine's Dig scored 98 on retail and 100 on both Definitive builds. It is the same before and after this fix, so it comes from an earlier Definitive change, not isolated here.
  - Only 5F was read, and 5F was not won. The record is still one per side, as noted above.

  **Builds.** Fixed, from `92d28a68e`: FireRed `786ac95ff364ca6606da03b1103b007d2ea3c27a`, LeafGreen `524f1dfa31c2bbd2abb1b88936e08105fdfac635` (the hashes recorded above). Pre-fix: the shared `e292a9818` builds, whose gameplay sources match the fix's parent `a6de7b7c0`: FireRed `191b37030d2f436337865d1fbb7f9cb291425498`, LeafGreen `2cdba92f773c7d051a46b1f738b365c2a300d404`. Retail controls: `COMPARE=1` rev1 builds of `92d28a68e`, matching `firered_rev1.sha1` and `leafgreen_rev1.sha1`.

  **Evidence**, in the shared queue's `archive/tower-intimidate/`: `run-001` builds, plus a first trial that failed on two harness faults (a critical hit knocked out the player on Single 5F; the faint handler could not pick a replacement in doubles); `run-002` FireRed trial, 19/19; `run-003` the full matrix, with logs and screenshots. Replay, with `RUN` that `run-003` folder:

  ```powershell
  python -B tests/intimidateai/tower.py --replay --game fr --workdir RUN/work-fr
  python -B tests/intimidateai/tower.py --replay --game lg --workdir RUN/work-lg
  ```

  **Read-slot check (2027-01-01, offline, reviewed).** The validator checked the Ability each AI battler read but accepted it from either player slot in doubles. It now requires every read of a player Pokémon by the deciding battler to come from the row's target slot (Singles 0; Doubles 0 or 2). A failure names the session, row, deciding battler, expected slot and recorded slot, for example `double-5f/right-volt-absorb: b3 read Ability from player slot 0, wanted slot 2`. Repeated reads are still accepted. The archived logs already recorded the correct slots, so no result above changes.

  - Replay of the complete `run-003` matrix: 120/120 verdicts as expected, with 53 passes and seven expected pre-fix failures per game. The 60 verdict lines per game match `step-test-fr.log` and `step-test-lg.log`.
  - `tests/intimidateai/tower_controls.py`: 60/60 controls passed, 30 per game. In scratch copies of the logs, only the slot field of `read` records changed. For retail, pre-fix and fixed, the Double rows move each AI battler's reads both ways (left target to slot 2, right target to slot 0), either all of them or only one beside valid reads. One Single read per build moves to slot 2. Each edit failed only its own row, with only the slot mismatch (`WRONG` on pre-fix rows). Unchanged, restored and repeated-read copies passed.
  - The previous validator, run on the same edited copies, accepted all 27 wrong-slot edits per game (60/60, same verdict lines). With the new validator passed as `--previous`, all 54 of those controls failed, so that comparison can fail.
  - The archive's 283 files had the same SHA-256 hashes before and after. Nothing was rebuilt or assembled and mGBA was not launched. Hardware, cable and wireless link, and Pal Park remain pending.

  To rerun the controls, with RUN the archived run-003 folder:

  ```powershell
  python -B tests/intimidateai/tower_controls.py --archive RUN
  ```

## Preserved glitches

- **Nugget Bridge** — Keep the original repeatable Nugget exploit after losing to the Rocket and returning. Exclude the one-time reward fix from EarthBrown.

## Verification for each fix

- [ ] Reproduce the issue or document the source-level condition.
- [ ] Build EarthBrown and check the stock matching target where applicable.
- [ ] Run a focused regression against the stock control and EarthBrown where feasible.
- [ ] Check save, link and Pal Park implications using the [compatibility guide](compatibility.md).
- [ ] Record results and remaining hardware checks before marking the fix reviewed.

## Mail and roamer compatibility testing

- [ ] Test the fixes on a physical GBA and the intended cartridge. Check saving, power cycling, and Flash recovery on a disposable save.
- [ ] Test link play with retail partners. Trade valid Mail both ways, then check link battles and the supported Union Room paths described in the [compatibility guide](compatibility.md).
- [ ] Test Pal Park on a DS or DS Lite. Verify migration and confirm that valid Mail, unrelated Pokémon, and roamer state survive reloading the cartridge after the DS writes the save.
- [x] Test a save with one damaged slot in mGBA on the current Mail build. The older slot loaded and Mail repair preserved valid party Mail, PC Mail, and PC storage.
