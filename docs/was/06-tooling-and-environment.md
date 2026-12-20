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

## Workflow
- Code changes are delivered as `.patch` files in `git apply` format.
- `WAS_Unpacked`, `AE_Work`, `Mods_Folder`, `AE_Exports*` and `WAS_Unit_Edits` are gitignored.
- Claude's sandbox is Linux. It cannot run the game or any Windows executable, so anything involving the game must be tested on your machine. Mods are checked in a synthetic project built from real NPC record bytes.
