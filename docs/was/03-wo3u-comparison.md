# Comparison with Warriors Orochi 3 Ultimate (WO3U)

Reference: the public WO3UDEXL decoding notes (https://github.com/ashimpure/WO3UDEXL, especially `docs/decode/02-archives-and-files.md`, `18-game-data-tables.md`, `19-text-and-fonts.md` and `CHARACTER_PORTING.md`). We summarise what they say in our own words. WO3U is a different game, so everything here is a prediction about WAS unless marked otherwise.

## What matches [observed]
- **XL tables:** same magic, version 0x13 and header field order. Types 2, 3, 4, 5 and 6 are u16, u8, u32, s16 and s8 in both.
- **Container:** WO3U's main data file (id 32) is an offset table (count, then offset and size pairs) with 22 items. WAS `entry_00000` is the same kind of container with 46.
- **Unit row:** field order is name, voice, model, moveset, then weapon.
- **Replacing a character with data edits only** needs no code in WO3U. That is the approach we use.

## What differs [observed]
- **Sizes and offsets:** the unit row is 40 bytes (WAS NPC 73), the weapon row 18 (WAS `xl025` 28) and the roster 145 (WAS 100). File ids in their notes (for example 10151, 3132) are WO3U-specific.
- **Archives:** WO3U uses LINKFILE/LINKIDX. WAS uses LINKDATA with its own id space.
- **WAS has `officer-stats` (006)**, a per-level table with no WO3U counterpart in the notes.

## Predictions that failed [observed]
| Prediction | Result |
|---|---|
| `xl025` is a weapon table with 4 tier rows per character | Half right. It is 6 rows per group (not 4), 198 rows used, and slot 19 is not group 19. It may still be the weapon table (see the next section) |
| Weapon models are 4-item G1M/G1T/G1M/G1T packs at base + row | No such pack signature anywhere in the tree |
| Weapon ID is a row index into a large table | No. Weapon ID is a set number: 0-31 for the playable roster and 300-311 for generic units |

## Still-useful ideas from WO3U (untested in WAS) [hypothesis]
- **Player slots use the equipped weapon from save data**, not the unit row's weapon field. The unit-row weapon only drives AI units. That would explain why changing Weapon ID on a playable slot shows nothing.
- **Hero Info card stats** (the attack on the card) come from the weapon table row of the equipped weapon, so unit edits cannot change them.
- **Character-select art in WO3U is 2D atlas art** indexed by character id. If the WAS preview is a flat image, unit-table edits cannot change it.
- **Text lives in XL tables in the language archive**, with string-offset columns. WAS tables so far use only types 1-6, so look for a type 1 column or a separate text archive.

## Other games in the same engine family (editors shipped in this repo)
`Aldnoah_Logic/aldnoah_energy.py` defines weapon editors for three related games. They are the best guide to what `xl025` might contain [observed in the code]:

| Game | Table | Records | Layout highlights |
|---|---|---|---|
| Dynasty Warriors 8 XL | `004.xl` in `entry_00000` | 2000 x 43 bytes | Level (u8, +2), Attack (u8, +4), Cost (u32, +6), six Element slots each with a level (+14..+25), 8 flags |
| Dynasty Warriors 8 Empires | `004.xl` | 4944 x 42 bytes | the same idea, with 16-bit element ids |
| Warriors Orochi 3 | `003.xl` in `entry_00032` | 1400 x 18 bytes | Star Rank (+3), Attack (u16, +4), Cost (u16, +6), Weapon Image (u16, +10) |

`xl025` has the same record count as the DW8XL weapon table (2000) and a one-byte value at +4 in the 20-25 range, where DW8XL stores Attack. That is a reason to keep treating it as the weapon table. Test T2 in 05 settles it quickly.

`Text_Guides/DW8_Packs.txt` records that in DW8 the weapons are separate model entries (a block of about 480 entries) next to the character entries. We found no equivalent block in WAS, so WAS weapons are probably inside the character models [hypothesis].
