# Tooling and environment

## Setup
- Windows, Steam build of Warriors All-Stars (`Star_US.exe`), unpacked into `WAS_Unpacked`.
- The CLI is a fork of Aldnoah Engine 2.x. The upstream project by PythWare is now called GokonSoftworks.
- The plain `Star_US.exe` is Steam-DRM protected. Removing that protection is out of scope for this project and these notes.

## CLI (`ae_cli.py`, `ae_export.py`)
- **Commands:** `swap`, `edit`, `show`, `inspect`, `repack` and `mod ...`. Without `--apply`, `swap` and `edit` only build the mod file. `--apply` also applies it.
- **Edit syntax:** `--set "[table/]SLOTS:Field=value"`, `--copy "[table/]SRC:DST[:Field,Field|all]"`, `--flag "[table/]SLOTS:N=on|off"`.
- **Raw tables:** every table other than `npc`, `officer` and `officer-stats` is available as `xlNNN` (for example `xl025`) with columns `Col 1`..`Col N`. `show` prints raw values as unsigned.
- **Default swap fields:** `Voice ID, Model ID, Moveset ID, Weapon ID, Param 7-10`. Name ID is excluded and adding it triggers a warning (see 02).
- `ae_export.py` only exports `npc` and `officer`.
- The tests (`python -m unittest discover -s tests -v`) need no game files.

## Regenerating the data dumps
`AE_Exports\` is gitignored because the dumps contain game data.
```
python ae_export.py npc --all --format csv           # AE_Exports\WAS_npc_all.csv
python tools\ae_probe.py xl 025 038                  # AE_Exports\xl025.csv, xl038.csv (whole raw tables)
python tools\ae_probe.py scan --root WAS_Unpacked    # AE_Exports\file_listing.csv, scan_summary.txt
python ae_cli.py show xl025 19 --all                 # one raw row on screen (slot 19 = row 18)
```
`tools/ae_probe.py` is read-only and uses only the standard library. The scan labels each file by its first four bytes (G1M, G1T, XL and so on) and describes pairtable packs by the types of their items.

## Setting up a new machine
The README has the step-by-step version ("First-time setup"). What matters for these notes:

- `WAS_Unpacked`, `Mods_Folder` and `AE_Work` are gitignored, so a fresh clone starts empty. `ae_cli.py status` reports `Unpacked data ... [MISSING]`, and `show`, `swap` and `edit` stop with "Unpack the game with Aldnoah Engine first". There is no unpack command in the CLI: unpacking is done once with the GUI (`main.pyw`).
- The full unpack is about 40 GB (144,447 files). The CLI reads only `Pack_00/entry_00000/` and `Pack_00/entry_00000.bin` (47 files, 3.54 MB) [verified with the synthetic test project, which contains exactly that].
- Unpack and first apply must happen on an **unmodified** game. The first apply records the container sizes as "original", and `mod disable-all` trims back to them.
- Applying a mod does not need the unpacked tree. A `.WASM` built elsewhere applied on a fresh checkout after `install-folder` [verified on the synthetic project, not on real game files].
- `entry_00000.bin` carries the position of its entry in `LINKDATA.IDX`, so reuse it on another machine only for the same game build.

## Workflow
- Code changes are delivered as `.patch` files in `git apply` format.
- `WAS_Unpacked`, `AE_Work`, `Mods_Folder`, `AE_Exports*` and `WAS_Unit_Edits` are gitignored.
- Claude's sandbox is Linux. It cannot run the game or any Windows executable, so anything involving the game must be tested on your machine. Mods are checked in a synthetic project built from real NPC record bytes.
