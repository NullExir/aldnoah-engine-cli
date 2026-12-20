# Aldnoah Engine - CLI fork

A fork of [Aldnoah Engine](https://gitlab.com/PythWare/aldnoah-engine) by **PythWare**, the modding toolkit for Koei Tecmo / Omega Force games.
This fork adds a **command line** to the existing toolkit, so a unit mod is one command instead of a long GUI session:

```
edit records  ->  rebuild the subcontainer  ->  make the mod file  ->  apply it to the game  (and undo it again)
```

Everything else (unpacking, the Constellation Mod Manager, the editors, `main.pyw`) is the original project and works as before.
For the GUI, the supported games, the taildata concept and the full feature list, read the
[upstream README](https://gitlab.com/PythWare/aldnoah-engine) and `Text_Guides/AE_Guide.txt`.

> [!WARNING]
> **This CLI may not always be as up to date as the current version of the author's toolkit.**
>
> Aldnoah Engine (AE) is the *older* version of what is now [GokonSoftworks](https://github.com/PythWare/GokonSoftworks) (GS),
> which PythWare still develops. When the project was still called Aldnoah Engine, not all of the subcontainer formats had been
> reverse engineered yet, so AE can miss files when it unpacks a game. Only the current GokonSoftworks fully unpacks everything
> from all containers, and it keeps getting support for new games and formats that Aldnoah Engine, and therefore this fork, does not have.
>
> **This fork is meant to replace Aldnoah Engine, not GokonSoftworks, for editing files.**
> GokonSoftworks is more architectural software: it no longer ships editors, so other developers can build their own without being
> confined to a Python implementation. Aldnoah Engine kept all the editors built in, and this fork builds on that. If you need the most
> complete unpacking, or support for the newest games, use GokonSoftworks.

> [!NOTE]
> LLM assistance was used to write part of this code.

## What this fork adds

| Tool | What it does |
|---|---|
| `ae_cli.py` | Headless edit -> rebuild -> mod -> apply workflow (`swap`, `edit`, `show`, `inspect`, `repack`, `mod ...`) |
| `ae_export.py` | Read-only export of editor records as text, CSV or JSON, plus a field-by-field diff of two records |

Highlights of the CLI:

- **Never touches `WAS_Unpacked`.** Every build edits a fresh copy under `AE_Work/`, so a stale or wrong file can't leak into a mod.
- **Checks each stage.** The rebuilt container must contain your edit, and after applying, the game container must hold exactly the mod payload. A failed apply rolls back.
- **Same files as the GUI.** Mods applied from the CLI show up as enabled in the Mod Manager, and the other way round.
- **Edits any table.** The three tables with named fields (`npc`, `officer`, `officer-stats`) plus every other `NNN.XL` file as a raw table (`xl025` = `025.XL`).
- **Dry run first.** `--dry-run` prints every field that would change and writes nothing.
- **Tests need no game files:** `python -m unittest discover -s tests -v`

The CLI has only been tested on **Warriors All-Stars** (`WAS`), the only game whose data layout it knows so far.

## Requirements

Same as the GUI: Windows, Python 3 and Pillow (`python -m pip install pillow`). tkinter is imported by the shared modules, but no window opens.
Unpack the game once with the GUI (Main Hub); after that everything below runs from the command line. Keep in mind that this is Aldnoah Engine's
unpacker, which can miss subcontainers (see the warning at the top). Back up your game files first.

## First-time setup (and setting up another machine)

A fresh clone contains no game data. `WAS_Unpacked/`, `Mods_Folder/` and `AE_Work/` are gitignored, so they only exist on the machine that
created them, and the commands below that read the tables fail with "Unpack the game with Aldnoah Engine first" until `WAS_Unpacked` exists.

1. Install Python 3 and Pillow (see Requirements) and clone this repository.
2. **Start from an unmodified game.** Mods patch `LINKDATA.BIN` and `LINKDATA.IDX` in the game folder. If you unpack a game that is already
   modded you get the modded tables, and the CLI records the modded container size as the original. To restore a modded game, run
   `python ae_cli.py mod disable-all` from the checkout that applied the mods, or use Steam's "Verify integrity of game files". Back up first.
3. **Unpack the game once with the GUI:** run `python main.pyw`, pick Warriors All-Stars and set the path to the game folder
   (see `Text_Guides/AE_Guide.txt`). This takes several minutes and creates `WAS_Unpacked/` next to the scripts. A full unpack is large
   (about 40 GB for WAS), but the CLI only reads `WAS_Unpacked/Pack_00/entry_00000/` (the `.XL` tables) and
   `WAS_Unpacked/Pack_00/entry_00000.bin`, together about 3.5 MB.
4. Check it, then tell the tool where the game is:

```
python ae_cli.py status                                   (Unpacked data should say [found])
python ae_cli.py install-folder "C:\Games\Warriors All-Stars"
```

**Only applying mods someone else made?** You do not need to unpack. Copy the `.WASM` files into `Mods_Folder/WAS/`, run `install-folder`, then
`python ae_cli.py mod apply "<mod name>"`.

**Moving to another machine.** The cleanest way is to repeat the steps above there. To skip the long unpack, copy the `entry_00000` folder and
`entry_00000.bin` from the old machine into `WAS_Unpacked/Pack_00/` on the new one. Only do that when both game installs are the same,
unmodified build: `entry_00000.bin` carries the position of its entry in `LINKDATA.IDX`, so data from a different build makes a bad mod.
If you are unsure, unpack again. Do not copy `Mods_Folder/WAS/manager_state.json`, the `.MODS` ledger or `orig_container_sizes.json`; they
describe the old machine's game folder. Copying the `.WASM` mod files alone is fine.

## Quick start: replace Ryu Hayabusa with Sayo

Do the setup above first: these commands need `WAS_Unpacked` to exist.

```
python ae_cli.py install-folder "C:\Games\Warriors All-Stars"        (once: the folder with LINKDATA.BIN / .IDX)
python ae_cli.py swap --target 19 --source 31 --dry-run              (shows exactly what changes, writes nothing)
python ae_cli.py swap --target 19 --source 31 --apply                (build, package and apply)
python ae_cli.py mod disable "Sayo replaces Ryu Hayabusa"            (undo)
```

`swap` copies Voice, Model, Moveset and Weapon ID plus Params 7-10 from the source slot to the target slot, and does the same for the
twin records 100 slots up (131 -> 119), which the game keeps as a second set of unit records. Slot numbers are the ones the editors show.

## Only one mod can be active at a time

Every mod carries a complete rebuilt copy of the game's data container (`entry_00000`), made from the vanilla data plus only that mod's own
edits, and applying it replaces the container the game reads. Mods therefore do not add up: a second mod takes over and the first one is
switched off.

- Applying a second mod stops with an error that names the mod it would replace. `--disable-conflicts` turns the first mod off and applies
  the second one. `--force` applies it anyway, and the game then reads whichever mod was applied last.
- A mod built on its own contains none of the edits of any other mod. For example, a "Yomi for Opoona" mod made separately has no Sayo swap.
- To have several swaps at once, build **one** mod that holds all of them: use `edit` with one `--copy` for each record (the slot and its
  twin 100 slots up) and one for `officer-stats`. This single mod replaces Ryu with Sayo and Opoona with Yomi:

```
python ae_cli.py edit --copy "npc/31:19:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "npc/131:119:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "officer-stats/31:19" --copy "npc/32:27:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "npc/132:127:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "officer-stats/32:27" --name "Sayo for Ryu and Yomi for Opoona" --apply --disable-conflicts
```

Add `--dry-run` first to see every change. For another swap, add two more `--copy` lines (slot and twin) and one for `officer-stats`.

## More examples

```
# also give Ryu's slot Sayo's Health / Attack / Defense
python ae_cli.py swap --target 19 --source 31 --copy "officer-stats/31:19" --apply

# only some fields
python ae_cli.py swap --target 19 --source 20 --fields "Model ID,Moveset ID" --name "Ayane moves" --apply

# free-form edits (decimal, negative or 0x hex values; slots like 19, 19,119, 119-121)
python ae_cli.py edit --set "19,119:Param 4=134" --flag "19:27=off" --name "tiny edit" --apply

# switch to another test build; the previous mod is turned off first
python ae_cli.py swap --target 19 --source 20 --name "Ryu to Ayane" --apply --disable-conflicts

# look at the data
python ae_cli.py show                      # list every table
python ae_cli.py show npc 19 31            # only the fields that differ between two records
python ae_cli.py show xl025 19 31 --all    # a raw table, every column
python ae_cli.py inspect                   # files in the unpacked folder, strays, files changed since unpacking

# manage mods
python ae_cli.py mod list
python ae_cli.py mod disable-all           # restore everything and trim the containers back
```

### Exporting data

```
python ae_export.py npc --find sayo yomi             # every NPC record whose name matches
python ae_export.py diff npc 31 131                  # only the fields that differ
python ae_export.py officer --all --format csv       # all playable officers
python ae_export.py officer --slots 1-5 --stats      # include the 006.xl stat tables
```

Output is saved under `AE_Exports/`, ready to attach to a message or issue.

## Warriors All-Stars notes

What was found while building this (tested in game on Ryu's slot 19; treat the rest as unmapped):

- **Slots are 1-based.** Slot 19 is the record whose Name ID is 18. Each unit also has a twin record 100 slots up (19 -> 119).
- **Don't change Name ID on a playable slot.** Starting a battle as the leader then crashes (a null pointer inside the game's unit setup code).
  The in-game name already follows Params 8-10, so `swap` leaves Name ID alone and warns if you add it yourself.
- **Voice, Model, Moveset and Weapon ID work independently**, so you can mix them (for example Ayane's model with Ryu's moveset).
- **`006.XL` (`officer-stats`)** holds 150 values per officer: Health, Attack and Defense for levels 1-50 (checked against the Hero Info screen at level 50).
- Most other tables are not mapped yet. `show` plus one-field-at-a-time tests is how to find out what a column does.

## Credits and license

- **Aldnoah Engine** is by **PythWare** ([upstream repository](https://gitlab.com/PythWare/aldnoah-engine)), and its current
  successor is [GokonSoftworks](https://github.com/PythWare/GokonSoftworks).
  All of the unpacker, repacker, Mod Manager, Mod Creator and editors are their work. The name and value documentation bundled with
  the engine comes from Kanbei, Zebuta, TwistZero, The Tempest and Manny; see the upstream README for the full credits.
- This fork adds `ae_cli.py`, `ae_export.py`, their modules (`Aldnoah_Logic/aldnoah_cli.py`, `aldnoah_export.py`), the tests and the guide in `Text_Guides/AE_CLI_Guide.txt`.
  It also makes small changes to the NPC and Officer editors (Copy buttons for the export) and to `Aldnoah_Logic/__init__.py` (so the CLI doesn't load the GUI).
- The project keeps the original [license](LICENSE) unchanged: personal, non-commercial use, and redistributing modified versions requires the
  author's permission. This fork is published on GitHub **with PythWare's permission**, which was given by email. That permission covers this
  CLI fork only, it stays non-commercial with no monetization of any kind, and the fork will be taken down if the author asks.

Aldnoah Engine is meant for offline game modding. Use at your own risk.
