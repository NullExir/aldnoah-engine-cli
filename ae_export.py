#!/usr/bin/env python3
"""ae_export.py - read-only exporter for Aldnoah Engine data, made for copying and sharing.

It reads the files AE already unpacked (e.g. WAS_Unpacked) and prints/saves the records the
editors show, as text, CSV or JSON. It never modifies any game or unpacked file.

Examples (run from the repo folder, venv active):
  python ae_export.py npc --find sayo yomi             # every NPC record whose name matches
  python ae_export.py npc --slots 31 131 --copy        # slot numbers as shown in the editor; copy to clipboard
  python ae_export.py npc --all --format csv           # whole NPC table, one row per unit
  python ae_export.py officer --all --format csv       # all playable officers
  python ae_export.py officer --slots 1-5 --stats      # include the 006.xl stat tables
  python ae_export.py diff npc 31 131                  # only the fields that differ
  python ae_export.py npc --find sayo --edited         # read the editor's saved copy instead

Output is always saved under AE_Exports/ (or --out) so it can be attached to a message.
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from Aldnoah_Logic import aldnoah_export as ex  # noqa: E402
from Aldnoah_Logic.aldnoah_energy import NPC_EDITOR_SCHEMAS, OFFICER_EDITOR_SCHEMAS, PROJECT_ROOT  # noqa: E402

ECHO_LIMIT_LINES = 80
EXT = {"text": "txt", "csv": "csv", "json": "json"}


def fail(message: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"error: {message}", file=sys.stderr)
    sys.exit(2)


def add_selection_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--game", default="WAS", help="game id (default: WAS)")
    parser.add_argument("--find", nargs="+", metavar="TEXT", help="records whose name/label contains any of these words")
    parser.add_argument("--slots", nargs="+", metavar="N", help="slot numbers as shown in the editor (1-based): 31 131 or 1-5")
    parser.add_argument("--all", action="store_true", help="every record")
    parser.add_argument("--format", choices=sorted(EXT), default="text")
    parser.add_argument("--edited", action="store_true", help="read the editor's saved copy (WAS_Unit_Edits / WAS_Officer_Edits) instead of the unpacked original")
    parser.add_argument("--out", help="output file (default: AE_Exports/<auto name>)")
    parser.add_argument("--copy", action="store_true", help="also copy the output to the clipboard")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only Aldnoah Engine data exporter.", formatter_class=argparse.RawDescriptionHelpFormatter, epilog="Examples" + __doc__.split("Examples", 1)[1])
    sub = parser.add_subparsers(dest="command", required=True)
    add_selection_args(sub.add_parser("npc", help="NPC / unit records (NPC Editor data)"))
    officer = sub.add_parser("officer", help="playable officer records (Officer Editor data)")
    add_selection_args(officer)
    officer.add_argument("--stats", action="store_true", help="include the secondary section (e.g. WAS 006.xl stat tables)")
    diff = sub.add_parser("diff", help="show only the fields that differ between two records")
    diff.add_argument("kind", choices=["npc", "officer"])
    diff.add_argument("slot_a", type=int, help="slot number as shown in the editor (1-based)")
    diff.add_argument("slot_b", type=int)
    diff.add_argument("--game", default="WAS")
    diff.add_argument("--edited", action="store_true")
    diff.add_argument("--out")
    diff.add_argument("--copy", action="store_true")
    return parser


def get_schema(registry: dict, game: str, kind: str):
    if game not in registry:
        fail(f"no {kind} schema for game '{game}'. Available: {', '.join(sorted(registry))}")
    return registry[game]


def load(section, edited: bool) -> bytes:
    try:
        return ex.read_blob(section, edited=edited)
    except FileNotFoundError as exc:
        fail(str(exc))


def pick(count: int, label_fn, args) -> list:
    if not (args.find or args.slots or args.all):
        fail("choose what to export: --find WORD [WORD...], --slots N [N...] or --all")
    try:
        slots = ex.select_slots(count, label_fn, args.find, args.slots, args.all)
    except ValueError as exc:
        fail(str(exc))
    if not slots:
        fail("nothing matched that selection")
    return slots


def tag_for(args) -> str:
    if args.all:
        return "all"
    bits = (args.find or []) + (args.slots or [])
    return re.sub(r"[^A-Za-z0-9_-]+", "-", "_".join(bits)).strip("-_")[:40] or "selection"


def banner(kind: str, game: str, source_files: list, count: int, total: int) -> str:
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return "\n".join(
        [
            f"# Aldnoah Engine export | {kind} | {game} | {count} of {total} records | {stamp}",
            "# source: " + ", ".join(source_files),
            "# read-only dump; u8/u16 = unsigned width, i8/i16 shown when the top bit is set, +0x.. = byte offset in the record",
        ]
    )


def emit(text: str, args, default_name: str, count: int) -> None:
    path = args.out or os.path.join(PROJECT_ROOT, "AE_Exports", default_name)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text if text.endswith("\n") else text + "\n")
    lines = text.count("\n") + 1
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    except (AttributeError, OSError):
        pass
    try:
        if lines <= ECHO_LIMIT_LINES:
            print(text)
            print()
        print(f"Saved {count} record(s), {lines} lines -> {path}")
    except BrokenPipeError:  # e.g. piped into `head`; the file is already saved
        return
    if args.copy:
        print("Copied to the clipboard." if ex.copy_to_clipboard(text) else "Could not reach the clipboard; use the saved file instead.")


def run_npc(args) -> None:
    schema = get_schema(NPC_EDITOR_SCHEMAS, args.game, "NPC")
    blob = load(schema.section, args.edited)
    ctx = ex.NpcContext(schema)
    label = lambda slot: ctx.label(blob, slot)  # noqa: E731
    slots = pick(schema.npc_count, label, args)
    parts = ctx.parts(blob)
    if args.format == "csv":
        body = ex.csv_text(parts, slots, label)
    elif args.format == "json":
        body = ex.json_text(parts, slots, label)
    else:
        body = banner("npc", args.game, [schema.section.export_path if args.edited else schema.section.file_path], len(slots), schema.npc_count) + "\n\n" + "\n\n".join(ctx.text(blob, slot) for slot in slots)
    emit(body, args, f"{args.game}_npc_{tag_for(args)}.{EXT[args.format]}", len(slots))


def run_officer(args) -> None:
    schema = get_schema(OFFICER_EDITOR_SCHEMAS, args.game, "officer")
    primary = load(schema.primary_section, args.edited)
    secondary = load(schema.secondary_section, args.edited) if schema.secondary_section is not None and (args.stats or args.format == "text") else None
    ctx = ex.OfficerContext(schema)
    slots = pick(schema.officer_count, ctx.label, args)
    include_secondary = bool(args.stats)
    if args.format == "csv":
        body = ex.csv_text(ctx.parts(primary, secondary, include_secondary=include_secondary), slots, ctx.label)
    elif args.format == "json":
        body = ex.json_text(ctx.parts(primary, secondary, include_secondary=include_secondary), slots, ctx.label)
    else:
        files = [(schema.primary_section.export_path if args.edited else schema.primary_section.file_path)]
        if include_secondary and schema.secondary_section is not None:
            files.append(schema.secondary_section.export_path if args.edited else schema.secondary_section.file_path)
        body = banner("officer", args.game, files, len(slots), schema.officer_count) + "\n\n" + "\n\n".join(ctx.text(primary, secondary, slot, include_secondary=include_secondary) for slot in slots)
    emit(body, args, f"{args.game}_officer_{tag_for(args)}.{EXT[args.format]}", len(slots))


def run_diff(args) -> None:
    if args.kind == "npc":
        schema = get_schema(NPC_EDITOR_SCHEMAS, args.game, "NPC")
        blob = load(schema.section, args.edited)
        ctx = ex.NpcContext(schema)
        total, label = schema.npc_count, (lambda slot: ctx.label(blob, slot))
        sections = [(schema.section, blob)]
    else:
        schema = get_schema(OFFICER_EDITOR_SCHEMAS, args.game, "officer")
        ctx = ex.OfficerContext(schema)
        total, label = schema.officer_count, ctx.label
        sections = [(schema.primary_section, load(schema.primary_section, args.edited))]
        if schema.secondary_section is not None:
            sections.append((schema.secondary_section, load(schema.secondary_section, args.edited)))
    for number in (args.slot_a, args.slot_b):
        if not 1 <= number <= total:
            fail(f"slot {number} is out of range (1-{total})")
    a, b = args.slot_a - 1, args.slot_b - 1
    body = "\n\n".join(ex.diff_text(section, blob, a, label(a), blob, b, label(b)) for section, blob in sections)
    emit(body, args, f"{args.game}_diff_{args.kind}_{args.slot_a}_vs_{args.slot_b}.txt", 2)


def main() -> None:
    args = build_parser().parse_args()
    {"npc": run_npc, "officer": run_officer, "diff": run_diff}[args.command](args)


if __name__ == "__main__":
    main()
