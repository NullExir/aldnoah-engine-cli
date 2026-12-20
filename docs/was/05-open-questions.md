# Open questions and next tests

## 1. Weapon stats and the Hero Info card
Symptom: after the Sayo swap, the card still reads "Ryu Hayabusa - Ice", Attack 32.

What we know:
- `xl025` is probably the weapon table: 2000 slots like DW8XL, with an Attack-like byte in Col 3, but Attack is identical for all heroes (see 01 and 03).
- Weapon ID is a set number (0-31 playable, 300-311 generic).
- No separate weapon model files exist in the unpacked tree, so weapon meshes are probably part of the character G1M [hypothesis].
- In WO3U, player slots use the equipped weapon from save data (see 03) [hypothesis for WAS].

Tests to run next (each with `--dry-run` first, then without):

| # | Test | Command | What a result would mean |
|---|---|---|---|
| T1 | Does Weapon ID change anything visible on an AI unit? | `python ae_cli.py edit --set "201:Weapon ID=304" --name "weapon id test" --apply` | no change means Weapon ID is not the weapon mesh |
| T2 | Is `xl025` Col 3 the attack on the card, and is group 18 Ryu's? Ryu's rows are slots 73-76 and 169-170 | `python ae_cli.py edit --set "xl025/73,74,75,76,169,170:Col 3=100" --name "xl025 attack test" --apply` | the card's Attack (32) changes: Col 3 is attack and group 18 is Ryu. Nothing changes: look at Col 4 and Col 12 next, or the card reads another source |
| T2b | Is `xl025` Col 6 the element (the card says Ice)? Ryu's special rows are slots 76, 169 and 170 | `python ae_cli.py edit --set "xl025/76,169,170:Col 6=0" --name "xl025 element test" --apply` | a changed element name on the card |
| T3 | Does `xl038` carry card data? | `python ae_cli.py edit --copy "xl038/31:19" --name "xl038 test" --apply` | any change to the card or to stats |
| T4 | Is Unknown 6 / Unknown 11 the element or select-screen data? | `python ae_cli.py edit --copy "npc/31:19:Unknown 6,Unknown 11" --name "unknown6 test" --apply` | a changed card element or select-screen grouping (risk unknown, so test on a copy of the save) |

Each of these builds from vanilla, so undo with `mod disable` and rebuild. Record the outcome in 02.

## 2. Character-select preview still shows Ryu
Candidates: NPC Unknown 6, Unknown 11 and flag 27, tables `018`, `021` and `027`. If the preview is a flat image (as in WO3U), it comes from texture or atlas data and not from the unit table. Check first whether the preview animates or is lit like a live model.

## 3. Custom name strings
Find the text tables. In WO3U they are XL tables with string-offset columns in the language archive. WAS tables use only column types 1-6 (WO3U's string-offset type 0 never occurs). Whether a type 1 column holds text is unchecked. The text is probably in other entries: the unpacked tree has 2,951 `.xl` files, so scan their headers for string-like columns.

## 4. The YouTube lead (runtime modification)
A video shows Sayo and Yomi on the character-select screen. A trainer-style voice says "... activated" at 0:23, which suggests the video used a runtime trainer or memory patch and not data edits. That is our reading, not confirmed. If so, the character list and select screen may be driven by code or memory that data edits cannot reach. Ask the community how it was done (URL to be added here by the maintainer).

## 5. GokonSoftworks 3.03 hybrid route [untested]
Our CLI would build the container and GokonSoftworks would wrap and apply it. GokonSoftworks 3.03 (Nov 2026) is pure C and Windows-only, uses its own `.gokon` mod format (not compatible with Aldnoah mods), has no record editors and has an undocumented `--worker` JSON-over-stdin interface (`repack`, `bottle`, `pour`, `empty`). Its mod merger is not in 3.03 (the README says 3.05).

## Note on an existing guide example
`Text_Guides/AE_CLI_Guide.txt` shows `xl025/19:Col 3=30` as a "weapon test". Slot 19 is row 18, which is group 4 and not Ryu's group (see 01), so that example does not touch Ryu's weapon rows.
