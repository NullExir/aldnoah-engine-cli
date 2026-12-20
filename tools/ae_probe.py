#!/usr/bin/env python3
"""ae_probe.py - read-only helper for sharing Warriors All-Stars data. Never writes to game or unpacked files.

  python ae_probe.py xl 025 038                 # dump whole XL tables to AE_Exports/xl025.csv, xl038.csv
  python ae_probe.py scan                       # list the unpacked tree and find runs of G1M/G1T packs

Options:  --root WAS_Unpacked   (unpacked game folder, default WAS_Unpacked next to where you run this)
          --folder PATH         (xl only: the folder holding the NNN.XL files, default <root>/Pack_00/entry_00000)
          --out AE_Exports      (where the output goes)
Standard library only.
"""
import argparse
import csv
import os
import re
import struct
import sys
from collections import Counter, defaultdict

XL_WIDTH = {1: 4, 2: 2, 3: 1, 4: 4, 5: 2, 6: 1}  # column type -> bytes (same as ae_cli.py)
XL_SIGNED = {5, 6}
XL_NAME = {1: "u32", 2: "u16", 3: "u8", 4: "u32", 5: "s16", 6: "s8"}
G1M_MAGIC = (b"_M1G", b"G1M_")
G1T_MAGIC = (b"GT1G", b"G1TG")


def natural(text):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", text)]


# --------------------------------------------------------------------------- xl

def find_xl_folder(root, folder):
    if folder:
        return folder
    default = os.path.join(root, "Pack_00", "entry_00000")
    if os.path.isdir(default):
        return default
    for here, _dirs, files in os.walk(root):
        if any(name.lower() == "025.xl" for name in files):
            return here
    return None


def read_xl(path):
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:2] != b"XL" or len(data) < 16:
        raise ValueError("not an XL table")
    _size16, cols, count, rec, hdr = struct.unpack_from("<HHHHH", data, 4)
    types = list(data[16:16 + cols])
    bad = [t for t in types if t not in XL_WIDTH]
    if bad:
        raise ValueError(f"unknown column type(s) {sorted(set(bad))}")
    if sum(XL_WIDTH[t] for t in types) != rec or hdr + count * rec != len(data):
        raise ValueError("header does not match the file size")
    return data, types, count, rec, hdr


def cmd_xl(args):
    folder = find_xl_folder(args.root, args.folder)
    if not folder or not os.path.isdir(folder):
        sys.exit("error: cannot find the folder with the NNN.XL files. Pass --folder PATH (e.g. WAS_Unpacked\\Pack_00\\entry_00000).")
    os.makedirs(args.out, exist_ok=True)
    for number in args.tables:
        name = f"{int(number):03d}"
        path = next((os.path.join(folder, f) for f in os.listdir(folder) if f.lower() == f"{name}.xl"), None)
        if not path:
            print(f"{name}.XL: not found in {folder}")
            continue
        try:
            data, types, count, rec, hdr = read_xl(path)
        except ValueError as exc:
            print(f"{name}.XL: skipped ({exc})")
            continue
        header = ["row", "slot"]
        for index, t in enumerate(types, 1):
            header.append(f"Col {index} (t{t} {XL_NAME[t]})")
            if t == 1:
                header.append(f"Col {index} (t1 f32)")
        out_path = os.path.join(args.out, f"xl{name}.csv")
        with open(out_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(header)
            for row in range(count):
                pos = hdr + row * rec
                cells = [row, row + 1]
                for t in types:
                    raw = data[pos:pos + XL_WIDTH[t]]
                    pos += XL_WIDTH[t]
                    cells.append(int.from_bytes(raw, "little", signed=t in XL_SIGNED))
                    if t == 1:
                        cells.append(f"{struct.unpack('<f', raw)[0]:.6g}")
                writer.writerow(cells)
        print(f"{name}.XL: {count} rows x {len(types)} cols, types {types} -> {out_path}")


# --------------------------------------------------------------------------- scan

def magic_text(magic):
    return magic.decode("ascii") if magic and all(32 <= b < 127 for b in magic) else magic.hex(" ").upper()


def kind_of(magic):
    if magic in G1M_MAGIC:
        return "G1M"
    if magic in G1T_MAGIC:
        return "G1T"
    if magic[:2] == b"XL":
        return "XL"
    text = magic_text(magic) if magic else "empty"
    return "?" if " " in text else text  # unprintable magic -> "?" (the exact bytes stay in the magic column)


def read_pairtable(handle, size):
    """u32 count, then (offset, size) pairs. Returns the pairs, or None if the file is not laid out like that."""
    handle.seek(0)
    head = handle.read(4)
    if len(head) < 4:
        return None
    count = struct.unpack("<I", head)[0]
    if not 1 <= count <= 20000 or 4 + 8 * count > size:
        return None
    values = struct.unpack(f"<{2 * count}I", handle.read(8 * count))
    pairs = list(zip(values[0::2], values[1::2]))
    table_end = 4 + 8 * count
    for off, length in pairs:
        if length and (off < table_end or off + length > size):
            return None
    return pairs


def short_signature(kinds):
    return ",".join(kinds) if len(kinds) <= 12 else ",".join(kinds[:6]) + ",..."


def describe_file(path):
    size = os.path.getsize(path)
    with open(path, "rb") as handle:
        magic = handle.read(4)
        items, signature = "", kind_of(magic)
        pairs = read_pairtable(handle, size)
        if pairs:
            kinds = []
            for off, length in pairs[:64]:
                if not length:
                    kinds.append("empty")
                    continue
                handle.seek(off)
                kinds.append(kind_of(handle.read(4)))
            items = len(pairs)
            signature = f"pt[{len(pairs)}]:" + short_signature(kinds)
    return size, magic_text(magic), signature, items


def cmd_scan(args):
    root = args.root
    if not os.path.isdir(root):
        sys.exit(f"error: folder not found: {root}  (pass --root PATH to your WAS_Unpacked folder)")
    os.makedirs(args.out, exist_ok=True)
    rows = []                      # CSV rows
    siblings = defaultdict(list)   # parent dir -> [(name, size, signature)]
    ext_counts, sig_counts = Counter(), Counter()
    top_summary = []
    for here, dirs, files in os.walk(root):
        dirs.sort(key=natural)
        files.sort(key=natural)
        rel_here = os.path.relpath(here, root)
        child_kinds, dir_size = [], 0
        for name in files:
            path = os.path.join(here, name)
            try:
                size, magic, signature, items = describe_file(path)
            except OSError as exc:
                print(f"skipped {path}: {exc}")
                continue
            ext = os.path.splitext(name)[1].lower() or "(none)"
            ext_counts[ext] += 1
            sig_counts[signature] += 1
            kind = "pack" if signature.startswith("pt[") else signature
            child_kinds.append(kind)
            dir_size += size
            rows.append([os.path.join(rel_here, name), rel_here, name, "file", size, ext, magic, kind, items, signature])
            siblings[rel_here].append((name, size, signature))
        for name in dirs:
            siblings[rel_here].append((name, -1, "dir"))  # size/signature filled in below once the child folder is walked
        if rel_here != ".":
            rows.append([rel_here, os.path.dirname(rel_here) or ".", os.path.basename(here), "dir", dir_size, "", "", "dir", len(files), f"dir[{len(files)}]:" + short_signature(child_kinds)])
    # fill folder signatures into the sibling lists
    dir_rows = {r[0]: r for r in rows if r[3] == "dir"}
    for parent, items in siblings.items():
        for index, (name, size, signature) in enumerate(items):
            if signature == "dir":
                info = dir_rows.get(os.path.normpath(os.path.join(parent, name)))
                if info:
                    items[index] = (name, info[4], info[9])
                    sig_counts[info[9]] += 1
    listing = os.path.join(args.out, "file_listing.csv")
    with open(listing, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["path", "parent", "name", "type", "size", "ext", "magic", "kind", "items", "signature"])
        writer.writerows(rows)

    lines = [f"root: {os.path.abspath(root)}", f"files: {sum(ext_counts.values()):,}   folders: {len(dir_rows):,}", ""]
    lines.append("extensions: " + ", ".join(f"{e} x{n}" for e, n in ext_counts.most_common(12)))
    lines.append("")
    lines.append("most common signatures (pt[n] = a pack of n items, with the item types; dir[n] = a folder of n files):")
    for signature, count in sig_counts.most_common(15):
        lines.append(f"  {count:>7}  {signature}")
    lines.append("")
    lines.append("runs of 5+ neighbouring entries with the same signature that involve G1M / G1T (candidate model packs):")
    runs = []
    for parent, items in siblings.items():
        items.sort(key=lambda it: natural(it[0]))
        start = 0
        while start < len(items):
            end = start
            while end + 1 < len(items) and items[end + 1][2] == items[start][2]:
                end += 1
            signature = items[start][2]
            if end - start + 1 >= 5 and ("G1M" in signature or "G1T" in signature):
                sizes = [it[1] for it in items[start:end + 1]]
                runs.append((end - start + 1, parent, start, end, signature, min(sizes), max(sizes)))
            start = end + 1
    runs.sort(reverse=True)
    if not runs:
        lines.append("  none found (see file_listing.csv; the packs may use another layout)")
    for length, parent, start, end, signature, low, high in runs[:25]:
        items = siblings[parent]
        lines.append(f"  {length:>5} entries  {parent}  {items[start][0]} .. {items[end][0]}  sizes {low:,}-{high:,}  {signature}")
    for length, parent, start, end, signature, _lo, _hi in runs[:6]:
        items = siblings[parent]
        lines.append("")
        lines.append(f"neighbours of the run {items[start][0]} .. {items[end][0]} in {parent}:")
        for index in list(range(max(0, start - 4), start)) + list(range(end + 1, min(len(items), end + 5))):
            lines.append(f"  {items[index][0]:<24} {items[index][1]:>12,}  {items[index][2]}")
    summary = os.path.join(args.out, "scan_summary.txt")
    with open(summary, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print("\n".join(lines[:80]))
    print(f"\nSaved {listing} and {summary}")


def main():
    parser = argparse.ArgumentParser(description="Read-only data helper (see the top of this file).")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, helptext in (("xl", "dump whole XL tables to CSV"), ("scan", "list the unpacked tree and find model-pack runs")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--root", default="WAS_Unpacked")
        p.add_argument("--out", default="AE_Exports")
        if name == "xl":
            p.add_argument("tables", nargs="+", help="table numbers, e.g. 025 038")
            p.add_argument("--folder")
    args = parser.parse_args()
    {"xl": cmd_xl, "scan": cmd_scan}[args.command](args)


if __name__ == "__main__":
    main()
