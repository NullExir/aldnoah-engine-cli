# Data layout

## Unpacked tree
`WAS_Unpacked\Pack_00\entry_NNNNN` [observed]

- A scan of the unpacked tree found 144,447 files in 26,743 folders. Only `Pack_00` exists.
- `Pack_00` holds 3,807 top-level items (2,257 files and 1,550 folders). Folder numbers run 0 to 2193.
- Each `entry_N.bin` is an original entry. When it is a sub-container, the unpacker also creates a folder `entry_N\` with its contents.
- File types by count: `.g1t` 71,804, `.kvs` 40,106, `.bin` 14,292, `.g1m` 7,362, `.g1fx` 4,407, `.xl` 2,951, `.g2a` 1,371, `.g1c` 951, `.g2s` 494, `.mdlk` 151, `.wbh` and `.wbd` 119 each.

### Entry map (what we identified)
| Entries | Contents | Notes |
|---|---|---|
| 0 | `entry_00000`: 46 XL tables, 1,770,202 bytes | all the game data we edit |
| 433-448 | 16 small G1M + G1T folders | look like props, not weapons |
| 472-535 | 64 folders of G1M + G1T + SWGQ (some with an animation file) | playable character models. G1M is 0.13-2.3 MB. 64 for 32 characters looks like two per character [hypothesis] |
| 536-931 | G1M + G1T folders (394 with a G1M) | generic units and enemies. Many neighbouring entries have identical sizes (for example 540-547), so they look like variants of one model |
| 325-351 and many nearby | folders with thousands of G1T each | texture libraries |
| 2065, 2069, 2073, 2075, 2078 | folders with 4,000-8,000 KOVS (.kvs) files each | audio |

Weapon models were **not** found as a separate set. See 03 and 05.

## entry_00000 container [verified]
- A pairtable sub-container: `u32 count`, then `count` pairs of `(u32 offset, u32 size)`, then the payloads.
- It holds 46 `.XL` tables, 1,770,202 bytes in total, with 6 zero bytes of taildata.
- Every build starts from the vanilla file and writes a complete rebuilt container.

## XL table format [verified on all 46 tables]
```
"XL" 13 00                 magic + version 0x13
u16 size (low 16 bits)     u16 column count     u16 record count
u16 record size            u16 header size      2 zero bytes
one type byte per column, padded with FF; records start at header size
```
Type widths: 1 = 4 bytes, 2 = 2, 3 = 1, 4 = 4, 5 = 2, 6 = 1. Types 5 and 6 are signed (s16, s8) [observed]. File size = header + count x record size. Only types 1 to 6 occur in WAS tables, and no table we dumped uses type 1.

## Known tables
| Table | Shape | Meaning |
|---|---|---|
| 000 officer | 100 x 49 | per-officer record (layout below) [observed] |
| 001 NPC | 600 x 73 | units: playable roster, twins and generic units [verified edits] |
| 005 | all zeros | unused |
| 006 officer-stats | 100 x 150 u16 | Health 1-50, Attack 51-100, Defense 101-150 for levels 1-50. Verified at level 50: Ryu 784/843/842, Sayo 796/796/849 [verified] |
| 018, 021 | per roster | may be keyed by officer column 24 (resource ids) [hypothesis] |
| 025 | 2000 x 28, 20 cols | see below |
| 038 | 600 x 46, 46 cols | see below |

Other tables are unmapped. Raw access is `xlNNN`, for example `xl025`, with columns `Col 1`..`Col N`.

## NPC record, 73 bytes at 0x4C in 001.xl [verified layout]
Offsets are within the record. Widths are in bytes.

```
+00 w2 Name ID      +0D w2 Param 1     +19 w1 Unknown 3   +22 w2 Param 8
+02 w1 Unknown 1    +0F w2 Param 2     +1A w1 Unknown 4   +24 w2 Param 9
+03 w2 Voice ID     +11 w2 Param 3     +1B w1 Unknown 5   +26 w2 Param 10
+05 w2 Model ID     +13 w2 Param 4     +1C w2 Param 7     +28 w1 Unknown 10
+07 w2 Unknown 2    +15 w2 Param 5     +1E w1 Unknown 6   +29 w1 Unknown 11
+09 w2 Moveset ID   +17 w2 Param 6     +1F w1 Unknown 7   +2A w1 Unknown 12
+0B w2 Weapon ID                       +20 w1 Unknown 8   +2B 30 flag bits (Flag 01-30)
                                       +21 w1 Unknown 9
```
Officer table 000 (49 bytes at 0x38): Gender, Unknown 1-26 and Param 1-11 (see `ae_cli.py inspect`).

### ID conventions [observed]
- Playable slots 1-32 have Name = Voice = Model = Moveset = Weapon = slot - 1.
- Param 8 and 9 equal the Name ID in the base set and Name ID + 200 in the twin set. Param 10 equals the Name ID in both.
- Param 7 runs 0x46 + index (Zhao Yun 0x46, Sayo 0x64, Yomi 0x65).
- Slot 33 is a half-filled placeholder (Name ID 32). Slots 34-100 are unused (65535).
- Generic units start at slot 201 (for example the Swordsmen Captain: Name 100, Voice/Moveset/Weapon 300, Model 371).
- Model IDs in use are 0-31 and 301-398. Weapon IDs in use are 0-31 and 300-311 (113 rows use 300). 65535 means none.

### Roster (slot, Name ID = slot - 1)
1 Zhao Yun, 2 Lu Bu, 3 Wang Yuanji, 4 Zhou Cang, 5 Yukimura Sanada, 6 Mitsunari Ishida, 7 Naotora Ii, 8 Hajime Arima, 9 Darius, 10 Nobunyaga Oda, 11 Oka, 12 Horo, 13 Tokitsugu, 14 Kasumi, 15 Marie Rose, 16 Honoka, 17 Laegrinna, 18 Millennia, 19 Ryu Hayabusa, 20 Ayane, 21 William, 22 Sophie, 23 Plachta, 24 Arnice, 25 Christophorus, 26 Rio, 27 Opoona, 28 Tamaki, 29 Setsuna, 30 Shiki, 31 Sayo, 32 Yomi. The name list is `Aldnoah_Logic/was_doc/unit_names.txt` (index 0 is Zhao Yun).

### Observations on unmapped NPC fields [observed]
- **Unknown 11** is shared by characters from the same source series (Ryu and Ayane = 7, Kasumi/Marie Rose/Honoka = 5, Oka/Horo/Tokitsugu = 4, Sophie/Plachta = 9, Zhao Yun/Lu Bu/Wang Yuanji/Zhou Cang = 0). Slots 28-32 (Tamaki, Setsuna, Shiki, Sayo, Yomi) all have 0xFF. It looks like a series or group index, possibly used for select-screen grouping [hypothesis].
- **Unknown 6** takes values 0-4 (Ryu 0, Ayane 1, Sayo 3, Yomi 4). The same range appears in `xl025` Col 6. It may be an element or attribute [hypothesis].
- **Param 4 and 5** are character-specific ratings in roughly 0x6E-0xA0. Param 4 edits were safe in game.

## xl025 [observed]
2000 rows x 28 bytes, 20 columns, types `[2,2,6,5,3,3,6,2,6,2,6,4,3,3,3,3,3,6,3,6]`, so the byte offsets are Col 1 +0 (u16), Col 2 +2 (u16), Col 3 +4 (s8), Col 4 +5 (s16), Col 5 +7, Col 6 +8, Col 7 +9, Col 8 +10 (u16), Col 9 +12, Col 10 +13 (u16), Col 11 +15, Col 12 +16 (u32), Cols 13-20 +20..+27.

- Only **198 rows are used**. The rest have Col 2 = 65535.
- Rows 0-131 are 33 groups (Col 2 = 0..32) of 4 rows. Rows 132-197 are the same 33 groups with 2 more rows each. That is **6 rows per group**.
- If groups match Name IDs, group 18 is Ryu (rows 72-75 and 168-169, which are slots 73-76 and 169-170) and group 30 is Sayo (rows 120-123 and 192-193) [hypothesis]. Slot 19 is row 18, which is group 4, so "row 18 is Ryu's weapon row" is wrong.
- Col 1 copies the row index for rows 0-159 and is 0 after that.

| Rows in a group | Col 3 | Col 4 | Col 12 | Col 6 | Col 8 | Col 9 | Col 17 | Col 20 |
|---|---|---|---|---|---|---|---|---|
| 3 plain rows | 20, 20, 25 | 3000, 3000, 3500 | 0 | 255 | 65535 | 0 | 1, 2, 3 | 0 |
| 3 special rows | 20, 22, 24 | 5250, 8000, 11050 | 15000, 22000, 30000 | 0-4 | 0-28 | 2, 3, 4 | 255 | 1 |

Everything is identical across characters except Col 6 and Col 8 on the special rows (Ryu's group: Col 6 = 4, 2, 3 and Col 8 = 17, 17, 21).

**Weapon table?** [hypothesis, see 03] The table has 2000 slots, as the weapon table of DW8XL does, and DW8XL's one-byte Attack sits at +4, which is our Col 3. Cost-like values (Col 4, Col 12), a level (Col 17), and element-like columns (Col 6 = 0-4, 255 for none) also fit. What does not fit is that Attack (20-25) is the same for every hero and does not match the card's 32. Earlier notes said "rows 18 and 30 identical except ID and group": both are the third plain row, of groups 4 and 7.

## xl038 [observed]
600 rows x 46 columns, types `[2 x7, 5 x3, 3,3,2,3,3,2,2,2, 6 x28]`. It is indexed like the NPC table (row N-1 is slot N).

- **Populated rows:** only slots 1-34 hold real data (Col 1 and Col 2, Cols 3-22 and a few later columns). The other 566 rows have Col 1 = 65535.
- **Name key:** every row, populated or not, carries Col 16 and Col 17, which mirror the NPC's Param 8 and 9 (Name ID in the base set, Name ID + 200 in the twin set, for example slot 201 holds 100 and slot 101 holds 200).
- **Cols 8-10** are three s16 values that fall into a few groups: 300/200/300 (15 rows), 300/250/300 (14 rows, including Sayo) and 750/1000/1000 (3 rows: slots 18, 19 and 20, which are Millennia, Ryu and Ayane). Their meaning is unknown.
- It is not weapon data as far as we can tell. `--copy "xl038/31:19"` has not been tested in game.
