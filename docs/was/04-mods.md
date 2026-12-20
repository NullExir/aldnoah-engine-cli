# Mods

Run all commands from the repo folder with `WAS_Unpacked` present and the install folder already set. Every build starts from the **vanilla** unpacked tables and never modifies `WAS_Unpacked`.

## Ryu Hayabusa -> Sayo [verified in game]
```
python ae_cli.py swap --target 19 --source 31 --fields "Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "officer-stats/31:19" --name "Sayo stats" --apply --disable-conflicts
```
Copies Sayo's voice, weapon id, moveset, model and Params 7-10 onto slot 19, and the same fields onto the twin slot 119 (from 131). It also copies the officer-stats row (levels 1-50 health, attack and defense). Name ID is left alone on purpose (see 02).

Known gaps: weapon stats and the Hero Info card stay Ryu's, and the character-select preview still shows Ryu.

## Opoona -> Yomi [built and checked on a synthetic project, not yet tested in game]
Opoona is slot 27 (Name ID 26, twin 127). Yomi is slot 32 (twin 132).
```
python ae_cli.py swap --target 27 --source 32 --fields "Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "officer-stats/32:27" --name "Yomi for Opoona" --apply --disable-conflicts
```
This is the standalone version. **Do not use it together with the Ryu mod** (next section).

## Both swaps together (the only way to have both)
```
python ae_cli.py edit --copy "npc/31:19:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "npc/131:119:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "officer-stats/31:19" --copy "npc/32:27:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "npc/132:127:Voice ID,Weapon ID,Moveset ID,Model ID,Param 7,Param 8,Param 9,Param 10" --copy "officer-stats/32:27" --name "Sayo for Ryu and Yomi for Opoona" --apply --disable-conflicts
```
Add `--dry-run` first to see the list of changes without writing anything.

## Why two mods cannot be enabled together [verified]
Each mod's payload is the **complete rebuilt `entry_00000` container**, built from vanilla data plus that mod's edits, and the manager replaces the one IDX entry for it. Two mods therefore patch the same game entry:

- Applying the second mod without a flag fails with "patches game entries that enabled mods already changed".
- `--disable-conflicts` switches the first mod off, and then only the second mod's edits are active.
- `--force` would apply over it, and the last one applied still wins.
- An Opoona mod built on its own does not contain the Sayo edits, and the reverse is also true.

To combine edits, build **one** mod that contains all of them (the `edit` command above). To add a third swap, add two `--copy` lines (base and twin) plus one `officer-stats` line to that same command.

Slot pairs are base slot and twin slot = base + 100. The source copies from the matching twin (slot + 100 to slot + 100).

## Managing mods
```
python ae_cli.py mod list
python ae_cli.py mod disable "<mod file name>"
```
Built mod files are in `Mods_Folder\WAS\`. Build manifests with exact record bytes are in `AE_Work\WAS\<mod name>\build_manifest.json`.
