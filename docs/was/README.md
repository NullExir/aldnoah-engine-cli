# Warriors All-Stars (WAS) modding notes

Research notes for modding Warriors All-Stars (Steam) with this CLI fork of Aldnoah Engine.
Everything here was found by editing data, running the game and reading the unpacked files. No notes are copied from other projects.

| File | Contents |
|---|---|
| [01-data-layout.md](01-data-layout.md) | Container, XL table format, every table we have mapped, NPC and officer record layouts, roster, pack entry map |
| [02-in-game-tests.md](02-in-game-tests.md) | What was tested in game, what worked, what crashed, and the crash analysis |
| [03-wo3u-comparison.md](03-wo3u-comparison.md) | How WAS compares with Warriors Orochi 3 Ultimate, and which of our predictions failed |
| [04-mods.md](04-mods.md) | Exact commands for the mods we ship, and why two mods cannot be combined by enabling both |
| [05-open-questions.md](05-open-questions.md) | Unsolved problems, hypotheses and the next tests, with commands |
| [06-tooling-and-environment.md](06-tooling-and-environment.md) | CLI conventions, how to regenerate every dump, GokonSoftworks status, what is out of scope |

## Confidence labels

- **[verified]** reproduced in game or checked byte for byte
- **[observed]** read straight from the data, meaning not tested in game
- **[hypothesis]** a guess that fits the data and still needs a test

## Conventions

- **Slots are 1-based.** Slot 19 is row 18 (0-based) of a table. `Col 1 = 18` in `xl025` slot 19 is that row's own index.
- **Twins.** The NPC table has a second copy of the playable roster at slot + 100 (slot 119 is the twin of slot 19).
- **Only one mod is active at a time.** Each mod is a full rebuilt copy of `entry_00000`, so a second mod replaces the first. Put every swap you want into one mod (see [04-mods.md](04-mods.md)).
- **Game data is not committed.** `WAS_Unpacked`, `AE_Work`, `Mods_Folder`, `AE_Exports*` and `WAS_Unit_Edits` are gitignored. CSV dumps contain game data, so regenerate them (see 06) rather than committing them.
