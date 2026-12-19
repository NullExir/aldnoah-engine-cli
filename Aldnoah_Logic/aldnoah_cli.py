# Aldnoah_Logic/aldnoah_cli.py
"""Headless (no GUI) workflow for Aldnoah Engine.

Everything the GUI does by hand for a unit/officer mod can be scripted from here:

    edit records  ->  stage a copy of the unpacked subcontainer  ->  rebuild it  ->  verify
                  ->  write a Constellation mod file  ->  apply it to the game (and disable it again)

Design rules
  * The unpacked tree (``WAS_Unpacked`` ...) is only ever READ. Edits are made on a copy under ``AE_Work/``,
    so a build always starts from pristine data and a stale/wrong file can never leak into a mod.
  * The mod manager logic is a faithful headless port of ``ModManagerWindowV2`` and shares its files
    (``Mods_Folder/<GAME>/manager_state.json``, the ``*.MODS`` ledger, ``orig_container_sizes.json``),
    so mods applied from the CLI show up as enabled in the GUI and vice versa.
  * Every step prints what it did and verifies it (rebuilt container really contains the edited file,
    applied payload really sits where the IDX entry points).

Entry point: ``ae_cli.py`` in the project root.
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import struct
import sys
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from . import aldnoah_export as ex
from .aldnoah_energy import (
    NPC_EDITOR_SCHEMAS,
    OFFICER_EDITOR_SCHEMAS,
    PROJECT_ROOT,
    BinaryRecordSectionSchema,
    get_game_schema,
    schema_to_ref_dict,
)
from .aldnoah_mod_creator import (
    GENRE_MAP,
    MIN_EXPECTED_PAYLOAD_SIZE,
    MOD_PROFILES,
    AldnoahPackageWriter,
    PayloadEntry,
    sanitize_filename,
)
from .aldnoah_mod_manager import (
    ALIGN,
    BASE_MODS_DIR,
    TAILDATA_LEN,
    ModLedger,
    ModParser,
    RefLayout,
    ensure_dir,
    is_installer_filename,
    pad_len,
)
from .aldnoah_repacks import repack_from_folder
from .aldnoah_unpack import (
    extract_original_layout_chunk_options,
    list_folder_payload_files,
    read_universal_subcontainer_layout,
    split_optional_taildata,
)

DEFAULT_GAME = "WAS"
DEFAULT_WORK_DIR = os.path.join(PROJECT_ROOT, "AE_Work")
WORK_MARKER = ".ae_cli_work"

# Fields that carry a character's identity in Warriors All-Stars NPC records. In every stock record exported so far
# Name/Voice/Model/Moveset/Weapon are the character's ID and Params 7-10 are derived from it (Param 7 = ID + 70,
# Params 8-10 = ID, with Params 8/9 = ID + 200 in the second record set), so ``swap`` copies them all together.
# "Name ID" is left out on purpose: changing it on a slot that is played as the leader crashes Warriors All-Stars at
# battle start (tested on Ryu's slot 19 with Ayane's and Sayo's IDs), while the in-game name already follows Params 8-10.
DEFAULT_SWAP_FIELDS: Dict[str, Tuple[str, ...]] = {
    "WAS": ("Voice ID", "Model ID", "Moveset ID", "Weapon ID", "Param 7", "Param 8", "Param 9", "Param 10"),
}
LEADER_UNSAFE_FIELDS: Dict[str, Tuple[str, ...]] = {"WAS": ("Name ID",)}
DEFAULT_TWIN_OFFSET: Dict[str, int] = {"WAS": 100}

# column type code -> byte width, as stored in the header of every ``NNN.XL`` table (verified on all 46 WAS tables)
XL_TYPE_WIDTHS: Dict[int, int] = {1: 4, 2: 2, 3: 1, 4: 4, 5: 2, 6: 1}
RAW_TABLE_RE = re.compile(r"^(\d{3})\.xl$", re.IGNORECASE)


class CliError(Exception):
    """A problem the user can fix; printed as ``error: ...`` without a traceback."""


def log(message: str = "") -> None:
    print(message, flush=True)


def warn(message: str) -> None:
    print(f"warning: {message}", flush=True)


# --------------------------------------------------------------------------- parsing helpers

def norm_key(text: str) -> str:
    """'Name ID' / 'name_id' / 'nameid' all compare equal."""
    return re.sub(r"[^a-z0-9#]+", "", (text or "").lower())


def parse_int(text, width: int) -> int:
    """Decimal, ``-1`` or ``0x`` hex, same rules and range check as the editors' parse_sized_int."""
    if isinstance(text, int):
        raw_value = text
    else:
        raw = (text or "").strip().replace("_", "")
        if not raw:
            raise CliError("value cannot be empty")
        base = 16 if raw.lower().startswith(("0x", "-0x", "+0x")) else 10
        try:
            raw_value = int(raw, base)
        except ValueError as exc:
            raise CliError(f"'{text}' is not a number (use decimal, -1, or 0x-prefixed hex)") from exc
    bits = width * 8
    if raw_value < -(1 << (bits - 1)) or raw_value > (1 << bits) - 1:
        raise CliError(f"{raw_value} does not fit in {bits} bits")
    return raw_value & ((1 << bits) - 1)


def parse_bool(text: str) -> bool:
    value = (text or "").strip().lower()
    if value in ("1", "on", "true", "yes", "set"):
        return True
    if value in ("0", "off", "false", "no", "clear"):
        return False
    raise CliError(f"'{text}' is not on/off (use 1/0, on/off)")


def fmt_value(value: int, width: int) -> str:
    return f"{value} (0x{value:0{width * 2}X})"


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", (text or "").strip()).strip("._") or "mod"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- record tables

@dataclass
class TableSpec:
    key: str
    section: object
    count: int
    labeler: Callable[[bytes, int], str]


def read_xl_header(path: str) -> Optional[Tuple[int, int, int, Tuple[int, ...]]]:
    """(record count, record size, header size, column widths) of an ``NNN.XL`` table, or None if it is not one.

    Header layout: ``"XL" 13 00``, u16 file size (low 16 bits), u16 column count, u16 record count, u16 record size,
    u16 header size, 2 bytes 0, then one type byte per column. The file must be exactly header + count * size bytes.
    """
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            head = handle.read(16)
            if len(head) < 16 or head[:2] != b"XL":
                return None
            _size16, columns, count, record, header = struct.unpack_from("<HHHHH", head, 4)
            types = handle.read(columns)
    except OSError:
        return None
    if columns == 0 or len(types) != columns or any(t not in XL_TYPE_WIDTHS for t in types):
        return None
    widths = tuple(XL_TYPE_WIDTHS[t] for t in types)
    if sum(widths) != record or header < 16 + columns or header + count * record != size:
        return None
    return count, record, header, widths


def raw_xl_tables(folder: str, skip_names: Set[str]) -> Dict[str, TableSpec]:
    """One table per ``NNN.XL`` file in ``folder`` that no editor covers: ``xl025`` is 025.XL, columns are named Col 1..Col N.

    Slots are numbered like the editors do (slot = row + 1). Files that are not valid XL tables are skipped.
    """
    specs: Dict[str, TableSpec] = {}
    if not os.path.isdir(folder):
        return specs
    for entry in sorted(os.listdir(folder)):
        match = RAW_TABLE_RE.match(entry)
        path = os.path.join(folder, entry)
        if not match or entry.lower() in skip_names or not os.path.isfile(path):
            continue
        header = read_xl_header(path)
        if header is None:
            continue
        count, record, offset, widths = header
        key = f"xl{match.group(1)}"
        section = BinaryRecordSectionSchema(
            file_label=entry.lower(),
            file_path=path,
            export_dir=os.path.join(PROJECT_ROOT, "AE_Work", "raw_edits"),
            file_name=entry,
            offset=offset,
            record_size=record,
            fields=tuple((f"Col {index + 1}", width) for index, width in enumerate(widths)),
            section_title=f"{entry} raw table",
            section_subtitle="Unnamed columns read from the XL header.",
            hex_field_prefixes=(),
        )
        specs[key] = TableSpec(key, section, count, lambda _blob, slot, k=key: f"{k} row {slot + 1}")
    return specs


def get_tables(game: str) -> Dict[str, TableSpec]:
    """Every record table for a game: npc, officer, officer-stats (named fields) plus xlNNN (any other XL table, unnamed columns)."""
    tables: Dict[str, TableSpec] = {}
    npc = NPC_EDITOR_SCHEMAS.get(game)
    if npc is not None:
        context = ex.NpcContext(npc)
        tables["npc"] = TableSpec("npc", npc.section, npc.npc_count, lambda blob, slot, c=context: c.label(blob, slot))
    officer = OFFICER_EDITOR_SCHEMAS.get(game)
    if officer is not None:
        octx = ex.OfficerContext(officer)
        tables["officer"] = TableSpec("officer", officer.primary_section, officer.officer_count, lambda _blob, slot, c=octx: c.label(slot))
        if officer.secondary_section is not None:
            tables["officer-stats"] = TableSpec("officer-stats", officer.secondary_section, officer.officer_count, lambda _blob, slot, c=octx: c.label(slot))
    if npc is not None:
        covered = {npc.section.file_name.lower()}
        if officer is not None:
            covered.add(officer.primary_section.file_name.lower())
            if officer.secondary_section is not None:
                covered.add(officer.secondary_section.file_name.lower())
        for key, spec in raw_xl_tables(os.path.dirname(npc.section.file_path), covered).items():
            tables.setdefault(key, spec)
    return tables


@dataclass
class Change:
    table: str
    slot: int  # 0-based
    what: str
    old: int
    new: int
    width: int

    def line(self) -> str:
        return f"  {self.table:<13} slot {self.slot + 1:<4} {self.what:<16} {fmt_value(self.old, self.width)}  ->  {fmt_value(self.new, self.width)}"


class RecordTable:
    """In-memory copy of one editor section (e.g. WAS 001.xl) that can be edited like the editors do."""

    def __init__(self, spec: TableSpec, blob: bytes):
        self.spec = spec
        self.section = spec.section
        self.original = bytes(blob)
        self.data = bytearray(blob)
        self.fields: Dict[str, Tuple[str, int, int]] = {}  # norm key -> (name, offset in record, width)
        seen: Dict[str, int] = {}
        cursor = 0
        for name, width in self.section.fields:
            seen[name] = seen.get(name, 0) + 1
            unique = name if seen[name] == 1 else f"{name}#{seen[name]}"
            self.fields[norm_key(unique)] = (unique, cursor, width)
            cursor += width
        self.flags_at = cursor
        self.flag_count = len(self.section.toggle_names)

    # -- geometry
    def start(self, slot: int) -> int:
        return self.section.offset + slot * self.section.record_size

    def require(self, slot: int) -> int:
        if not 0 <= slot < self.spec.count:
            raise CliError(f"{self.spec.key}: slot {slot + 1} is out of range (1-{self.spec.count})")
        start = self.start(slot)
        if start + self.section.record_size > len(self.data):
            raise CliError(f"{self.spec.key}: slot {slot + 1} lies outside {self.section.file_label}")
        return start

    def label(self, slot: int, blob: Optional[bytes] = None) -> str:
        return self.spec.labeler(bytes(self.data) if blob is None else blob, slot)

    # -- field access
    def resolve_field(self, text: str) -> Tuple[str, int, int]:
        key = norm_key(text)
        for candidate in (key, key + "id"):
            if candidate in self.fields:
                return self.fields[candidate]
        names = [entry[0] for entry in self.fields.values()]
        close = difflib.get_close_matches(text, names, n=4, cutoff=0.5)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise CliError(f"{self.spec.key}: no field called '{text}' in {self.section.file_label}.{hint}")

    def get(self, slot: int, field_text: str) -> int:
        start = self.require(slot)
        _name, offset, width = self.resolve_field(field_text)
        return int.from_bytes(self.data[start + offset : start + offset + width], "little")

    def set(self, slot: int, field_text: str, value) -> None:
        start = self.require(slot)
        _name, offset, width = self.resolve_field(field_text)
        self.data[start + offset : start + offset + width] = parse_int(value, width).to_bytes(width, "little")

    def set_flag(self, slot: int, number: int, on: bool) -> None:
        start = self.require(slot)
        if not 1 <= number <= self.flag_count:
            raise CliError(f"{self.spec.key}: flag {number} does not exist (this table has flags 1-{self.flag_count})" if self.flag_count else f"{self.spec.key}: this table has no flags")
        self.data[start + self.flags_at + number - 1] = 1 if on else 0

    def copy_record(self, src: int, dst: int) -> None:
        s, d = self.require(src), self.require(dst)
        size = self.section.record_size
        self.data[d : d + size] = self.data[s : s + size]

    def copy_flags(self, src: int, dst: int) -> None:
        s, d = self.require(src), self.require(dst)
        for index in range(self.flag_count):
            self.data[d + self.flags_at + index] = self.data[s + self.flags_at + index]

    # -- reading back
    def decode(self, slot: int, blob: Optional[bytes] = None) -> Tuple[List[Tuple[str, int, int]], List[int]]:
        data = bytes(self.data) if blob is None else blob
        record = ex.record_bytes(self.section, data, slot)
        if record is None:
            raise CliError(f"{self.spec.key}: slot {slot + 1} lies outside {self.section.file_label}")
        fields: List[Tuple[str, int, int]] = []
        seen: Dict[str, int] = {}
        for name, width, value, _offset in ex.decode_fields(self.section, record):
            seen[name] = seen.get(name, 0) + 1
            fields.append((name if seen[name] == 1 else f"{name}#{seen[name]}", width, value))
        return fields, ex.decode_flags(self.section, record)

    def net_changes(self, slot: int) -> List[Change]:
        before_fields, before_flags = self.decode(slot, self.original)
        after_fields, after_flags = self.decode(slot)
        out: List[Change] = []
        for (name, width, old), (_n, _w, new) in zip(before_fields, after_fields):
            if old != new:
                out.append(Change(self.spec.key, slot, name, old, new, width))
        for index, (old, new) in enumerate(zip(before_flags, after_flags)):
            if old != new:
                out.append(Change(self.spec.key, slot, f"Flag {index + 1:02d}", old, new, 1))
        return out

    def record_hex(self, slot: int) -> str:
        record = ex.record_bytes(self.section, bytes(self.data), slot)
        return record.hex(" ").upper() if record else ""


# --------------------------------------------------------------------------- edit operations

@dataclass
class SetOp:
    table: str
    slots: List[int]
    field: str
    value: str


@dataclass
class FlagOp:
    table: str
    slots: List[int]
    flag: int
    on: bool


@dataclass
class CopyOp:
    table: str
    src: int
    dsts: List[int]
    fields: Optional[List[str]]  # None -> the whole record (fields and flags); may contain "flags"


Op = object


def split_table(text: str, tables: Dict[str, TableSpec]) -> Tuple[str, str]:
    """``officer/19`` -> ('officer', '19'); ``19`` -> ('npc', '19')."""
    if "/" in text:
        table, _sep, rest = text.partition("/")
        table = table.strip().lower()
        if table not in tables:
            named = sorted(key for key in tables if not key.startswith("xl"))
            raw = sum(1 for key in tables if key.startswith("xl"))
            extra = f", plus {raw} raw tables xlNNN (NNN = the file number; list them with: ae_cli.py show)" if raw else ""
            raise CliError(f"unknown table '{table}'. Available for this game: {', '.join(named)}{extra}")
        return table, rest.strip()
    if "npc" in tables:
        return "npc", text.strip()
    return sorted(tables)[0], text.strip()


def parse_slots(text: str, spec: TableSpec) -> List[int]:
    try:
        slots = ex.parse_slot_tokens([text], spec.count)
    except ValueError as exc:
        raise CliError(f"bad slot selection '{text}': {exc}") from exc
    if not slots:
        raise CliError(f"no slots selected by '{text}'")
    return slots


def parse_ops(raw_ops: Sequence[Tuple[str, str]], tables: Dict[str, TableSpec]) -> List[Op]:
    ops: List[Op] = []
    for kind, text in raw_ops:
        if kind == "set":
            target, sep, rest = text.partition(":")
            field_name, eq, value = rest.partition("=")
            if not sep or not eq or not field_name.strip():
                raise CliError(f"--set expects '[table/]SLOTS:Field=value', got '{text}'")
            table, slots_text = split_table(target, tables)
            ops.append(SetOp(table, parse_slots(slots_text, tables[table]), field_name.strip(), value.strip()))
        elif kind == "flag":
            target, sep, rest = text.partition(":")
            number, eq, state = rest.partition("=")
            if not sep or not eq:
                raise CliError(f"--flag expects '[table/]SLOTS:N=on|off', got '{text}'")
            table, slots_text = split_table(target, tables)
            try:
                flag_number = int(number.strip().lower().replace("flag", "").strip())
            except ValueError as exc:
                raise CliError(f"--flag: '{number}' is not a flag number") from exc
            ops.append(FlagOp(table, parse_slots(slots_text, tables[table]), flag_number, parse_bool(state)))
        elif kind == "copy":
            parts = text.split(":", 2)
            if len(parts) < 2:
                raise CliError(f"--copy expects '[table/]SRC:DST[:Field,Field|all]', got '{text}'")
            table, src_text = split_table(parts[0], tables)
            src_slots = parse_slots(src_text, tables[table])
            if len(src_slots) != 1:
                raise CliError("--copy needs exactly one source slot")
            dsts = parse_slots(parts[1], tables[table])
            fields: Optional[List[str]] = None
            if len(parts) == 3 and parts[2].strip() and parts[2].strip().lower() != "all":
                fields = [item.strip() for item in parts[2].split(",") if item.strip()]
            if src_slots[0] in dsts:
                raise CliError("--copy: source slot is also a destination")
            ops.append(CopyOp(table, src_slots[0], dsts, fields))
        else:  # pragma: no cover - argparse only produces the three kinds above
            raise CliError(f"unknown operation '{kind}'")
    return ops


def apply_ops(ops: Sequence[Op], tables: Dict[str, RecordTable]) -> Dict[Tuple[str, int], None]:
    """Run the operations in order. Returns the (table, slot) pairs that were touched."""
    touched: Dict[Tuple[str, int], None] = {}
    for op in ops:
        table = tables[op.table]
        if isinstance(op, SetOp):
            for slot in op.slots:
                table.set(slot, op.field, op.value)
                touched[(op.table, slot)] = None
        elif isinstance(op, FlagOp):
            for slot in op.slots:
                table.set_flag(slot, op.flag, op.on)
                touched[(op.table, slot)] = None
        elif isinstance(op, CopyOp):
            for dst in op.dsts:
                if op.fields is None:
                    table.copy_record(op.src, dst)
                else:
                    for name in op.fields:
                        if norm_key(name) == "flags":
                            table.copy_flags(op.src, dst)
                        else:
                            table.set(dst, name, table.get(op.src, name))
                touched[(op.table, dst)] = None
    return touched


# --------------------------------------------------------------------------- subcontainers: locate, stage, rebuild, verify

def unpack_root(game: str) -> str:
    return os.path.join(PROJECT_ROOT, get_game_schema(game).unpack_folder)


def find_base_file(folder: str) -> str:
    """The unpacked subcontainer file that belongs to a folder: ``Pack_00/entry_00000`` -> ``Pack_00/entry_00000.bin``."""
    parent, stem = os.path.dirname(folder), os.path.basename(folder)
    candidates = []
    for name in sorted(os.listdir(parent)):
        full = os.path.join(parent, name)
        if os.path.isfile(full) and os.path.splitext(name)[0].lower() == stem.lower() and "_rebuilt" not in name.lower():
            candidates.append(full)
    if not candidates:
        raise CliError(f"could not find the original subcontainer file for '{folder}' (expected {stem}.bin next to the folder).")
    candidates.sort(key=lambda p: (os.path.splitext(p)[1].lower() != ".bin", p.lower()))
    return candidates[0]


def _chunk_equals(chunk: bytes, data: bytes) -> bool:
    """Layouts that run a chunk up to the next offset may add zero padding after the real payload."""
    return chunk.startswith(data) and not any(chunk[len(data):])


JUNK_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}
JUNK_SUFFIXES = (".bak", ".tmp", ".orig", ".rej", ".swp", "~")


def is_junk_name(name: str) -> bool:
    """Files Explorer, editors or backups drop into a folder; they are never part of a subcontainer."""
    lowered = name.lower()
    return lowered in JUNK_NAMES or lowered.endswith(JUNK_SUFFIXES) or lowered.startswith("~$")


def is_hidden_or_system(path: str) -> bool:
    try:
        return bool(os.stat(path).st_file_attributes & 0x6)  # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM (Windows only)
    except (AttributeError, OSError):
        return False


def junk_files(folder: str) -> List[str]:
    return sorted(name for name in os.listdir(folder) if os.path.isfile(os.path.join(folder, name)) and (is_junk_name(name) or is_hidden_or_system(os.path.join(folder, name))))


def looks_out_of_place(name: str) -> bool:
    """The unpacker names payloads by number (000.xl, 012.bin ...); anything else in the folder is suspicious."""
    return not re.fullmatch(r"\d+\.[A-Za-z0-9_]+", name)


def resolve_in_folder(folder: str, name: str) -> str:
    """The real on-disk spelling of a file in ``folder`` (the schema says ``001.xl``, the unpacker may have written ``001.XL``)."""
    listing = os.listdir(folder)
    if name in listing:
        return name
    matches = [entry for entry in listing if entry.lower() == name.lower() and os.path.isfile(os.path.join(folder, entry))]
    if len(matches) == 1:
        return matches[0]
    raise CliError(f"{name} is not in {folder}")


def _has_layout(raw: bytes) -> bool:
    try:
        return read_universal_subcontainer_layout(raw) is not None
    except Exception:
        return False


def split_taildata(blob: bytes) -> Tuple[bytes, bytes]:
    """(container bytes, taildata) using the same rule the repacker uses; taildata is b'' when it is not recognised."""
    return split_optional_taildata(blob, _has_layout)


def split_taildata_lenient(blob: bytes) -> Tuple[bytes, bytes]:
    """Like split_taildata, but falls back to 'the last 6 bytes' exactly as the Mod Creator and Mod Manager do."""
    raw, tail = split_taildata(blob)
    if tail:
        return raw, tail
    return blob[:-TAILDATA_LEN], blob[-TAILDATA_LEN:]


def read_base_chunk_options(base_path: str) -> List[List[bytes]]:
    with open(base_path, "rb") as handle:
        blob = handle.read()
    raw, _tail = split_taildata(blob)
    try:
        layout = read_universal_subcontainer_layout(raw)
        return [list(option) for option in extract_original_layout_chunk_options(raw, layout)] if layout else []
    except Exception:
        return []


def check_unpacked_matches_base(folder: str, base_path: str, file_names: Sequence[str]) -> List[str]:
    """Names of files in the unpacked folder that differ from the copy stored in the base subcontainer.

    A non-empty result means the unpacked tree was changed after unpacking (for example an edited file was copied over it),
    so an edit built on top of it is not an edit of the vanilla game data. Empty when everything matches OR when this
    cannot be determined for the container's layout.
    """
    try:
        files = list_folder_payload_files(folder)
        names = [os.path.basename(p) for p in files]
        for chunks in read_base_chunk_options(base_path):
            if len(chunks) != len(files):
                continue
            differing = []
            for wanted in file_names:
                try:
                    name = resolve_in_folder(folder, wanted)
                except CliError:
                    continue
                if name not in names:
                    continue
                with open(os.path.join(folder, name), "rb") as handle:
                    disk = handle.read()
                if not _chunk_equals(chunks[names.index(name)], disk):
                    differing.append(name)
            return differing
        return []
    except Exception:
        return []


@dataclass
class RebuildResult:
    folder: str          # unpacked folder the edit was based on
    rebuilt_path: str    # rebuilt subcontainer (payload incl. 6-byte taildata)
    stage_folder: str
    stored_name: str
    verification: str
    taildata_note: str
    details: List[str] = field(default_factory=list)
    target: Optional[Tuple[int, int, int]] = None  # idx marker, IDX entry offset, compression marker


def _first_difference(a: bytes, b: bytes) -> int:
    for index, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return index
    return min(len(a), len(b))


def verify_rebuilt(rebuilt_path: str, base_path: str, stage_folder: str, edited: Dict[str, bytes], originals: Dict[str, bytes]) -> Tuple[str, List[str]]:
    """Proves the rebuilt container really holds the edited files.

    Returns (status, details). status starts with 'verified', 'FAILED' or 'skipped'. Two independent checks:
      1. layout check - re-read the rebuilt container and compare the chunk of every edited file;
      2. content check - search the container for the edited bytes (does not depend on layout detection).
    FAILED only when the edit is really missing (or the repacker handed back the unchanged original).
    """
    details: List[str] = []
    try:
        with open(rebuilt_path, "rb") as handle:
            blob = handle.read()
        with open(base_path, "rb") as handle:
            base_blob = handle.read()
        raw, tail = split_taildata_lenient(blob)
        base_raw, base_tail = split_taildata_lenient(base_blob)
        changed = [name for name, data in edited.items() if data != originals.get(name)]
        details.append(f"base: {len(base_blob):,} bytes (taildata {len(base_tail)} B); rebuilt: {len(blob):,} bytes (taildata {len(tail)} B); rebuilt identical to base: {blob == base_blob}")

        if changed and blob == base_blob:
            return "FAILED: the repacker returned the original container unchanged, so the edit is not in it", details

        layout = None
        try:
            layout = read_universal_subcontainer_layout(raw)
        except Exception as exc:
            details.append(f"rebuilt layout could not be read: {exc}")
        try:
            base_layout = read_universal_subcontainer_layout(base_raw)
        except Exception:
            base_layout = None
        details.append(f"layout kind: base={base_layout['kind'] if base_layout else 'unrecognised'}, rebuilt={layout['kind'] if layout else 'unrecognised'}")

        files = list_folder_payload_files(stage_folder)
        names = [os.path.basename(p) for p in files]
        layout_ok = False
        if layout:
            for number, chunks in enumerate(extract_original_layout_chunk_options(raw, layout)):
                details.append(f"chunk option {number}: {len(chunks)} chunk(s) for {len(files)} folder file(s)")
                if len(chunks) != len(files):
                    continue
                bad = [name for name, data in edited.items() if name not in names or not _chunk_equals(chunks[names.index(name)], data)]
                if not bad:
                    layout_ok = True
                    break
                for name in bad:
                    if name in names:
                        chunk = chunks[names.index(name)]
                        details.append(f"  {name}: chunk is {len(chunk):,} B, edited file is {len(edited[name]):,} B, first difference at byte {_first_difference(chunk, edited[name])}")
                    else:
                        details.append(f"  {name}: not among the folder's files ({', '.join(names[:4])} ...)")
        if layout_ok:
            return "verified", details

        missing = []
        for name, data in edited.items():
            position = raw.find(data)
            if position >= 0:
                details.append(f"{name}: edited bytes found inside the rebuilt container at offset 0x{position:X}")
            else:
                original_at = raw.find(originals[name]) if name in originals else -1
                details.append(f"{name}: edited bytes NOT found in the rebuilt container" + (f"; the ORIGINAL file is still there at 0x{original_at:X}" if original_at >= 0 else ""))
                missing.append(name)
        if missing:
            return f"FAILED: {', '.join(missing)} is not inside the rebuilt container", details
        return "verified by content search (the container re-read did not line up chunk-for-chunk - see details)", details
    except Exception as exc:  # verification must never break a build
        return f"skipped: {exc}", details + [f"verification error: {exc}"]


def stage_and_rebuild(game: str, folder: str, edited: Dict[str, bytes], work_root: str, verify: bool = True) -> RebuildResult:
    """Copy ``folder`` + its base file into the work dir, drop the edited files in, rebuild with the stock repacker."""
    root = unpack_root(game)
    rel = os.path.relpath(folder, root)
    if rel.startswith(".."):
        raise CliError(f"'{folder}' is not inside {root}")
    base_path = find_base_file(folder)
    stage_folder = os.path.join(work_root, "stage", rel)
    stage_base = os.path.join(os.path.dirname(stage_folder), os.path.basename(base_path))
    os.makedirs(os.path.dirname(stage_folder), exist_ok=True)
    skipped = junk_files(folder)
    for name in skipped:
        warn(f"ignoring '{name}' in the unpacked folder (not part of the container).")
    shutil.copytree(folder, stage_folder, ignore=lambda directory, names: [n for n in names if directory == folder and n in skipped])
    shutil.copy2(base_path, stage_base)
    expected = sorted({len(option) for option in read_base_chunk_options(base_path)})
    staged = list_folder_payload_files(stage_folder)
    if expected and len(staged) not in expected:
        suspects = [os.path.basename(p) for p in staged if looks_out_of_place(os.path.basename(p))]
        raise CliError(
            f"{rel} holds {len(staged)} file(s) but {os.path.basename(base_path)} has {' or '.join(str(n) for n in expected)} slot(s)."
            + (f" Files that do not look like unpacked payloads: {', '.join(suspects)}." if suspects else " Run:  python ae_cli.py inspect  to list the folder.")
            + " Move the extra file(s) out of the unpacked folder (or re-unpack) and run again."
        )

    edited = {resolve_in_folder(stage_folder, name): data for name, data in edited.items()}
    originals: Dict[str, bytes] = {}
    for name, data in edited.items():
        target = os.path.join(stage_folder, name)
        with open(target, "rb") as handle:
            originals[name] = handle.read()
        with open(target, "wb") as handle:
            handle.write(data)

    with open(stage_base, "rb") as handle:
        base_blob = handle.read()
    _base_raw, base_tail = split_taildata(base_blob)
    if len(base_tail) != TAILDATA_LEN:
        base_tail = base_blob[-TAILDATA_LEN:]
        warn(f"{os.path.basename(base_path)}: the repacker's taildata rule did not recognise a taildata block; using the last 6 bytes ({base_tail.hex(' ')}) as the Mod Creator does.")

    messages: List[str] = []
    rebuilt = repack_from_folder(stage_folder, stage_base, status_callback=lambda text, *_a, **_k: messages.append(str(text)))
    if not rebuilt:
        raise CliError("the repacker failed: " + (messages[-1] if messages else "no details were reported"))
    rebuilt_path = rebuilt[0] if isinstance(rebuilt, (tuple, list)) else rebuilt

    with open(rebuilt_path, "rb") as handle:
        rebuilt_blob = handle.read()
    tail = rebuilt_blob[-TAILDATA_LEN:]
    if len(rebuilt_blob) < TAILDATA_LEN or tail != base_tail:
        raise CliError(f"rebuilt file does not end with the original taildata ({base_tail.hex(' ')}); refusing to make a mod from it.")
    idx_marker, entry_off, comp = tail[0], int.from_bytes(tail[1:5], "little"), tail[5]
    note = f"taildata {tail.hex(' ').upper()} -> container {idx_marker}, IDX entry at 0x{entry_off:X}, compression marker {comp}"
    if verify:
        verification, details = verify_rebuilt(rebuilt_path, stage_base, stage_folder, edited, originals)
    else:
        verification, details = "skipped (--no-verify)", []
    return RebuildResult(folder, rebuilt_path, stage_folder, os.path.basename(rebuilt_path), verification, note, details, (idx_marker, entry_off, comp))


# --------------------------------------------------------------------------- mod files

def write_mod_file(
    game: str,
    *,
    name: str,
    payload_files: Sequence[str],
    author: str = "ae_cli",
    version: str = "1.0",
    description: str = "",
    genre: str = "Misc",
    release: bool = False,
    out_path: Optional[str] = None,
) -> str:
    """Same file the Mod Creator writes (``.WASM`` for one payload, ``.WASP`` for several)."""
    if game not in MOD_PROFILES:
        raise CliError(f"no mod profile for game '{game}'")
    if genre not in GENRE_MAP:
        raise CliError(f"genre must be one of: {', '.join(GENRE_MAP)}")
    if not name.strip():
        raise CliError("a mod name is required")
    if not payload_files:
        raise CliError("no payload files were given")
    profile = MOD_PROFILES[game]
    entries: List[PayloadEntry] = []
    used: Dict[str, int] = {}
    for path in payload_files:
        if not os.path.isfile(path):
            raise CliError(f"payload '{path}' is not a file")
        size = os.path.getsize(path)
        if size < MIN_EXPECTED_PAYLOAD_SIZE:
            raise CliError(f"payload '{os.path.basename(path)}' is too small to contain taildata ({size} bytes)")
        base = os.path.basename(path)
        count = used.get(base, 0)
        used[base] = count + 1
        root, ext = os.path.splitext(base)
        entries.append(PayloadEntry(source_path=path, stored_name=base if count == 0 else f"{root}_{count + 1}{ext}", size=size))
    extension = profile["single_ext"] if len(entries) == 1 else profile["package_ext"]
    if out_path is None:
        out_path = os.path.join(ensure_dir(os.path.join(BASE_MODS_DIR, game)), sanitize_filename(name) + extension)
    else:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    try:
        AldnoahPackageWriter().write_package(
            out_path,
            display_name=name,
            author=author,
            version_text=version,
            description=description,
            build_release=release,
            genre_name=genre,
            preview_paths=[],
            audio_path=None,
            payload_entries=entries,
        )
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    return out_path


# --------------------------------------------------------------------------- headless mod manager

class HeadlessManager:
    """Port of ``ModManagerWindowV2`` without the window: install folder, apply, disable, verify.

    State is shared with the GUI: ``manager_state.json`` (install folder), the ``<GAME>.MODS`` ledger and
    ``orig_container_sizes.json`` all live in ``Mods_Folder/<GAME>/``.
    """

    def __init__(self, game_id: str, say: Callable[[str], None] = log):
        if game_id not in MOD_PROFILES:
            raise CliError(f"unknown game '{game_id}' (known: {', '.join(MOD_PROFILES)})")
        self.game_id = game_id
        self.profile = MOD_PROFILES[game_id]
        self.say = say
        self.game_mod_dir = ensure_dir(os.path.join(BASE_MODS_DIR, game_id))
        self.ledger_path = os.path.join(self.game_mod_dir, self.profile["mods_file"])
        self.ledger = ModLedger(self.ledger_path)
        self.orig_sizes_path = os.path.join(self.game_mod_dir, "orig_container_sizes.json")
        self.state_path = os.path.join(self.game_mod_dir, "manager_state.json")
        self.installer_state_path = os.path.join(self.game_mod_dir, "installer_state.json")

        self.base_dir: Optional[str] = None
        self.cfg: Optional[dict] = None
        self.layout: Optional[RefLayout] = None
        self.containers: List[str] = []
        self.idx_files: List[str] = []
        self.container_paths: Dict[int, str] = {}
        self.idx_paths: Dict[int, str] = {}
        self._load_state()

    # -- state (same JSON the GUI reads and writes)
    def load_state(self) -> dict:
        try:
            if os.path.isfile(self.state_path):
                with open(self.state_path, "r", encoding="utf-8") as handle:
                    return json.load(handle) or {}
        except Exception:
            pass
        return {}

    def save_state(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        with open(self.state_path, "w", encoding="utf-8") as handle:
            json.dump(data or {}, handle, indent=2)

    def _load_state(self) -> None:
        state = self.load_state()
        install = state.get("install_folder")
        if isinstance(install, str) and install and os.path.isdir(install):
            try:
                self._configure(install)
            except Exception:
                pass
        for key, target in (("container_paths", self.container_paths), ("idx_paths", self.idx_paths)):
            saved = state.get(key) or {}
            if isinstance(saved, dict):
                for marker, path in saved.items():
                    try:
                        if isinstance(path, str) and os.path.isfile(path):
                            target[int(marker)] = path
                    except Exception:
                        continue

    def _configure(self, base: str) -> None:
        cfg = schema_to_ref_dict(get_game_schema(self.game_id))
        self.base_dir = base
        self.cfg = cfg
        self.layout = RefLayout(cfg)
        containers = cfg.get("Containers", [])
        idx_files = cfg.get("IDX_Files", [])
        self.containers = [containers] if isinstance(containers, str) else list(containers)
        self.idx_files = [idx_files] if isinstance(idx_files, str) else list(idx_files)
        self.idx_paths.clear()
        for index, idx_name in enumerate(self.idx_files):
            path = os.path.join(base, str(idx_name))
            if os.path.isfile(path):
                self.idx_paths[index] = path

    def set_install_folder(self, base: str) -> None:
        base = os.path.abspath(base)
        if not os.path.isdir(base):
            raise CliError(f"install folder does not exist: {base}")
        self._configure(base)
        missing = [name for name in list(self.containers) + list(self.idx_files) if not os.path.isfile(os.path.join(base, str(name)))]
        if missing:
            warn(f"{base} does not contain: {', '.join(missing)}. Is this the game folder?")
        self.capture_original_sizes()
        state = self.load_state()
        state["install_folder"] = base
        state.setdefault("container_paths", {})
        state.setdefault("idx_paths", {})
        self.save_state(state)

    def require_ready(self) -> None:
        if not self.base_dir or not self.cfg or not self.layout:
            raise CliError("install folder is not set. Run:  python ae_cli.py install-folder \"<path to the game folder>\"  (or pass --install-folder)")
        if not self.containers or not self.idx_files:
            raise CliError("the game schema does not define any containers or IDX files")

    # -- paths
    def container_path(self, idx_marker: int) -> str:
        saved = self.container_paths.get(idx_marker)
        if saved and os.path.isfile(saved):
            return saved
        expected = str(self.containers[idx_marker]) if 0 <= idx_marker < len(self.containers) else None
        if expected and self.base_dir:
            candidate = os.path.join(self.base_dir, expected)
            if os.path.isfile(candidate):
                return candidate
        raise CliError(f"container for BIN index {idx_marker} not found" + (f" (expected {expected} in {self.base_dir})" if expected else ""))

    def resolve_idx_path(self, idx_marker: int) -> str:
        if len(self.idx_files) == 1 and len(self.containers) > 1:
            idx_marker = 0
        saved = self.idx_paths.get(idx_marker)
        if saved and os.path.isfile(saved):
            return saved
        expected = str(self.idx_files[idx_marker]) if 0 <= idx_marker < len(self.idx_files) else None
        if expected and self.base_dir:
            candidate = os.path.join(self.base_dir, expected)
            if os.path.isfile(candidate):
                self.idx_paths[idx_marker] = candidate
                return candidate
        raise CliError(f"IDX file for BIN index {idx_marker} not found" + (f" (expected {expected} in {self.base_dir})" if expected else ""))

    # -- low level IDX / BIN access (byte-for-byte what the GUI does)
    def append_payload(self, bin_path: str, payload: bytes) -> int:
        with open(bin_path, "r+b") as handle:
            handle.seek(0, os.SEEK_END)
            pos = handle.tell()
            pad = pad_len(pos, ALIGN)
            if pad:
                handle.write(b"\x00" * pad)
                pos += pad
            start = pos
            handle.write(payload)
            end = handle.tell()
            pad2 = pad_len(end, ALIGN)
            if pad2:
                handle.write(b"\x00" * pad2)
        return start

    def read_idx_entry(self, idx_path: str, entry_off: int) -> bytes:
        assert self.layout is not None
        with open(idx_path, "rb") as handle:
            handle.seek(entry_off)
            chunk = handle.read(self.layout.entry_size)
        if len(chunk) != self.layout.entry_size:
            raise CliError(f"IDX entry read failed at offset 0x{entry_off:X} in {os.path.basename(idx_path)}")
        return chunk

    def write_idx_entry(self, idx_path: str, entry_off: int, entry_bytes: bytes) -> None:
        assert self.layout is not None
        with open(idx_path, "r+b") as handle:
            handle.seek(entry_off)
            handle.write(entry_bytes[: self.layout.entry_size])

    def entry_location(self, entry_bytes: bytes) -> Tuple[int, int]:
        """(absolute data offset, size) an IDX entry currently points at."""
        assert self.layout is not None
        layout = self.layout
        start, end = layout.field_span(layout.offset_field)
        offset = int.from_bytes(entry_bytes[start:end], layout.endian)
        if layout.shift_bits and (not layout.vars_to_shift or layout.offset_field in layout.vars_to_shift):
            offset <<= layout.shift_bits
        s2, e2 = layout.field_span(layout.orig_size_field)
        return offset, int.from_bytes(entry_bytes[s2:e2], layout.endian)

    # -- original container sizes (used by "disable all" to trim what the mods appended)
    def capture_original_sizes(self) -> None:
        if not self.base_dir or not self.containers:
            return
        if os.path.isfile(self.orig_sizes_path):
            try:
                with open(self.orig_sizes_path, "r", encoding="utf-8") as handle:
                    if json.load(handle):
                        return
            except Exception:
                pass
        data = {}
        for marker, name in enumerate(self.containers):
            path = os.path.join(self.base_dir, str(name))
            if os.path.isfile(path):
                data[str(marker)] = {"container": str(name), "size": os.path.getsize(path)}
        with open(self.orig_sizes_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)

    def truncate_bins_to_original(self) -> int:
        if not self.base_dir or not os.path.isfile(self.orig_sizes_path):
            warn("original container sizes were not recorded; containers were not trimmed")
            return 0
        try:
            with open(self.orig_sizes_path, "r", encoding="utf-8") as handle:
                data = json.load(handle) or {}
        except Exception:
            warn("could not read orig_container_sizes.json; containers were not trimmed")
            return 0
        trimmed = 0
        for key, info in data.items():
            try:
                marker, size = int(key), int(info.get("size", 0))
                name = info.get("container")
                if not name or size <= 0:
                    continue
                path = self.container_paths.get(marker) or os.path.join(self.base_dir, str(name))
                if os.path.isfile(path) and os.path.getsize(path) > size:
                    with open(path, "r+b") as handle:
                        handle.truncate(size)
                    trimmed += 1
            except Exception:
                continue
        return trimmed

    # -- ledger views
    def enabled_targets(self) -> Dict[str, Set[Tuple[int, int]]]:
        result: Dict[str, Set[Tuple[int, int]]] = {}
        for name, idx_marker, entry_off, *_rest in self.ledger.iter_records():
            if name:
                result.setdefault(name, set()).add((idx_marker, entry_off))
        return result

    def is_enabled(self, filename: str) -> bool:
        return self.ledger.is_enabled(filename)

    def resolve_enabled_name(self, text: str) -> str:
        """Exact (case-insensitive) ledger name, or a unique match ignoring the extension."""
        names = self.ledger.list_unique_mods()
        target = os.path.basename(text).strip().lower()
        for name in names:
            if name.strip().lower() == target:
                return name
        stem = [name for name in names if os.path.splitext(name)[0].strip().lower() == os.path.splitext(target)[0]]
        if len(stem) == 1:
            return stem[0]
        raise CliError(f"'{text}' is not enabled. Enabled mods: {', '.join(names) if names else '(none)'}")

    def find_mod_file(self, text: str) -> str:
        """A path, or a name inside Mods_Folder/<GAME> (extension optional)."""
        if os.path.isfile(text):
            return os.path.abspath(text)
        exts = [self.profile["single_ext"], self.profile["package_ext"]]
        names = [text] + [text + ext for ext in exts] + [sanitize_filename(text) + ext for ext in exts]
        for name in names:
            candidate = os.path.join(self.game_mod_dir, name)
            if os.path.isfile(candidate):
                return candidate
        raise CliError(f"mod '{text}' was not found (looked in {self.game_mod_dir})")

    # -- apply
    def apply_mod(self, path: str, *, reapply: bool = True, disable_conflicts: bool = False, force: bool = False, verify: bool = True) -> None:
        self.require_ready()
        filename = os.path.basename(path)
        if is_installer_filename(filename):
            raise CliError(".Aldnoah installer mods need the wizard: apply them from the GUI Mod Manager.")
        if len(filename.encode("utf-8")) > 255:
            raise CliError("mod file name is longer than 255 bytes")
        try:
            parsed = ModParser(path).read(include_media=False)
        except Exception as exc:
            raise CliError(f"could not read mod '{filename}': {exc}") from exc
        entries = parsed.entries
        if not entries:
            raise CliError(f"'{filename}' contains no payload entries")

        # check every target before touching anything
        for ent in entries:
            idx_path = self.resolve_idx_path(ent.tail.idx_marker)
            self.container_path(ent.tail.idx_marker)
            assert self.layout is not None
            if ent.tail.entry_off + self.layout.entry_size > os.path.getsize(idx_path):
                raise CliError(f"{ent.stored_name}: taildata points at IDX offset 0x{ent.tail.entry_off:X}, which is outside {os.path.basename(idx_path)}")

        if self.ledger.is_enabled(filename):
            if not reapply:
                raise CliError(f"'{filename}' is already enabled. Disable it first, or allow re-apply.")
            self.say(f"'{filename}' is already enabled - disabling the old copy first.")
            self.disable(filename)

        targets = {(e.tail.idx_marker, e.tail.entry_off) for e in entries}
        collisions = {name: shared & targets for name, shared in self.enabled_targets().items() if name.lower() != filename.lower() and shared & targets}
        if collisions:
            listing = ", ".join(f"{name} ({len(shared)} target(s))" for name, shared in sorted(collisions.items(), key=lambda kv: kv[0].lower()))
            if disable_conflicts:
                for name in sorted(collisions, key=str.lower):
                    self.say(f"disabling '{name}' because it patches the same game entry")
                    self.disable(name)
            elif not force:
                raise CliError(f"'{filename}' patches game entries that enabled mods already changed: {listing}. Use --disable-conflicts to turn those off first, or --force to apply anyway.")
            else:
                warn(f"applying over colliding mods: {listing}")

        self._apply_entries(filename, entries)
        self.say(f"applied '{filename}' ({len(entries)} payload(s)).")
        if verify:
            problems = self.verify_entries(entries)
            if problems:
                raise CliError("post-apply check failed: " + "; ".join(problems))
            self.say("post-apply check: the payload sits exactly where the IDX entry points - OK")

    def _apply_entries(self, filename: str, entries) -> None:
        assert self.layout is not None
        by_bin: Dict[int, list] = {}
        for ent in entries:
            by_bin.setdefault(ent.tail.idx_marker, []).append(ent)

        ledger_before = b""
        if os.path.isfile(self.ledger_path):
            with open(self.ledger_path, "rb") as handle:
                ledger_before = handle.read()
        bin_sizes: Dict[str, int] = {}
        idx_restores: List[Tuple[str, int, bytes]] = []
        write_name = True
        try:
            for idx_marker, grouped in sorted(by_bin.items(), key=lambda kv: kv[0]):
                bin_path = self.container_path(idx_marker)
                idx_path = self.resolve_idx_path(idx_marker)
                bin_sizes.setdefault(bin_path, os.path.getsize(bin_path))
                for ent in grouped:
                    new_off = self.append_payload(bin_path, ent.payload)
                    original = self.read_idx_entry(idx_path, ent.tail.entry_off)
                    patched = self.layout.patch_entry_bytes(original, new_data_off_bytes=new_off, new_size=len(ent.payload), force_uncompressed=True)
                    self.write_idx_entry(idx_path, ent.tail.entry_off, patched)
                    idx_restores.append((idx_path, ent.tail.entry_off, original))
                    self.ledger.append_record(filename, idx_marker=idx_marker, entry_off=ent.tail.entry_off, original_entry=original, entry_size=self.layout.entry_size, write_name=write_name)
                    write_name = False
        except Exception as exc:
            for idx_path, entry_off, original in reversed(idx_restores):
                try:
                    self.write_idx_entry(idx_path, entry_off, original)
                except Exception:
                    pass
            for bin_path, size in bin_sizes.items():
                try:
                    with open(bin_path, "r+b") as handle:
                        handle.truncate(size)
                except Exception:
                    pass
            try:
                self.ledger.write_raw(ledger_before)
            except Exception:
                pass
            raise CliError(f"apply failed and was rolled back ({exc}). Is the game still running?") from exc

    def verify_entries(self, entries) -> List[str]:
        """Re-read each patched IDX entry and compare the bytes it points at with the mod payload."""
        problems: List[str] = []
        for ent in entries:
            try:
                idx_path = self.resolve_idx_path(ent.tail.idx_marker)
                bin_path = self.container_path(ent.tail.idx_marker)
                offset, size = self.entry_location(self.read_idx_entry(idx_path, ent.tail.entry_off))
                if size != len(ent.payload):
                    problems.append(f"{ent.stored_name}: IDX says {size} bytes, payload is {len(ent.payload)}")
                    continue
                with open(bin_path, "rb") as handle:
                    handle.seek(offset)
                    found = handle.read(size)
                if found != ent.payload:
                    problems.append(f"{ent.stored_name}: bytes at 0x{offset:X} in {os.path.basename(bin_path)} differ from the mod payload (is a different mod enabled on this entry?)")
            except CliError as exc:
                problems.append(f"{ent.stored_name}: {exc}")
        return problems

    def verify_mod(self, path: str) -> List[str]:
        self.require_ready()
        parsed = ModParser(path).read(include_media=False)
        return self.verify_entries(parsed.entries)

    # -- disable
    def _clear_installer_state(self, filename: str) -> None:
        try:
            if os.path.isfile(self.installer_state_path):
                with open(self.installer_state_path, "r", encoding="utf-8") as handle:
                    state = json.load(handle) or {}
                if filename in state:
                    state.pop(filename, None)
                    if state:
                        with open(self.installer_state_path, "w", encoding="utf-8") as handle:
                            json.dump(state, handle, indent=2)
                    else:
                        os.remove(self.installer_state_path)
        except Exception:
            pass

    def disable(self, mod_name: str) -> int:
        self.require_ready()
        target = mod_name.strip().lower()
        records = [rec for rec in self.ledger.iter_records() if rec[0] and rec[0].strip().lower() == target]
        if not records:
            raise CliError(f"'{mod_name}' is not enabled")
        restored = 0
        for _name, idx_marker, entry_off, entry_size, entry_bytes in reversed(records):
            idx_path = self.resolve_idx_path(idx_marker)
            with open(idx_path, "r+b") as handle:
                handle.seek(entry_off)
                handle.write(entry_bytes[:entry_size])
            restored += 1
        self.ledger.write_raw(self.ledger.rewrite_without_mod(mod_name))
        if is_installer_filename(mod_name):
            self._clear_installer_state(mod_name)
        self.say(f"disabled '{mod_name}' (restored {restored}/{len(records)} IDX entries).")
        return restored

    def disable_all(self) -> Tuple[int, int]:
        self.require_ready()
        if not os.path.isfile(self.ledger_path) or os.path.getsize(self.ledger_path) == 0:
            if os.path.isfile(self.installer_state_path):
                os.remove(self.installer_state_path)
            self.say("no mods are enabled.")
            return 0, 0
        records = [rec for rec in self.ledger.iter_records() if rec[0]]
        restored = 0
        for _name, idx_marker, entry_off, entry_size, entry_bytes in reversed(records):
            idx_path = self.resolve_idx_path(idx_marker)
            with open(idx_path, "r+b") as handle:
                handle.seek(entry_off)
                handle.write(entry_bytes[:entry_size])
            restored += 1
        trimmed = self.truncate_bins_to_original()
        self.ledger.write_raw(b"")
        if os.path.isfile(self.installer_state_path):
            os.remove(self.installer_state_path)
        self.say(f"disabled all mods (restored {restored}/{len(records)} IDX entries, trimmed {trimmed} container(s)).")
        return restored, trimmed

    # -- reporting
    def library(self) -> List[Tuple[str, bool]]:
        wanted = {self.profile["single_ext"].lower(), self.profile["package_ext"].lower()}
        out = []
        for name in sorted(os.listdir(self.game_mod_dir), key=str.lower):
            if os.path.isfile(os.path.join(self.game_mod_dir, name)) and os.path.splitext(name)[1].lower() in wanted:
                out.append((name, self.ledger.is_enabled(name)))
        return out


# --------------------------------------------------------------------------- build pipeline (edit -> rebuild -> mod -> apply)

def _prepare_work_root(work_dir: str, game: str, name: str) -> str:
    root = os.path.join(os.path.abspath(work_dir), game, slug(name))
    if os.path.isdir(root):
        if not os.path.isfile(os.path.join(root, WORK_MARKER)) and os.listdir(root):
            raise CliError(f"refusing to reuse '{root}': it is not an ae_cli work folder. Choose another --work-dir or --name.")
        shutil.rmtree(root)
    os.makedirs(root)
    with open(os.path.join(root, WORK_MARKER), "w", encoding="utf-8") as handle:
        handle.write("Created by ae_cli.py. Safe to delete.\n")
    return root


def _short_label(label: str) -> str:
    return label.split("|")[0].strip() or label


def warn_leader_unsafe(game: str, ops: Sequence[Op]) -> None:
    """Warn when an operation changes a field that is known to crash battles for a playable (leader) slot."""
    unsafe = {norm_key(name) for name in LEADER_UNSAFE_FIELDS.get(game, ())}
    if not unsafe:
        return
    hit: List[str] = []
    for op in ops:
        if getattr(op, "table", "") != "npc":
            continue
        if isinstance(op, SetOp):
            names = [op.field]
        elif isinstance(op, CopyOp):
            names = op.fields if op.fields is not None else ["Name ID (whole-record copy)"]
        else:
            continue
        for item in names:
            key = norm_key(item.split(" (")[0])
            if key in unsafe or key + "id" in unsafe:
                hit.append(item)
    if hit:
        warn(
            f"changing {', '.join(sorted(set(hit)))} on a slot you can play as the leader crashed the game at battle start in testing "
            "(the Ryu slot with Ayane's and Sayo's IDs). The in-game name already follows Params 8-10, so you usually do not need it. "
            "Keep it only for NPC-only slots."
        )


def run_build(args: argparse.Namespace, ops: List[Op], specs: Dict[str, TableSpec], *, default_name: str) -> None:
    game = args.game
    name = (args.name or default_name).strip()
    warn_leader_unsafe(game, ops)

    manager: Optional[HeadlessManager] = None
    if args.apply:
        manager = HeadlessManager(game)
        if args.install_folder:
            manager.set_install_folder(args.install_folder)
        manager.require_ready()  # fail before doing any work

    used = sorted({op.table for op in ops})
    tables: Dict[str, RecordTable] = {}
    for key in used:
        try:
            blob = ex.read_blob(specs[key].section, edited=False)
        except FileNotFoundError as exc:
            raise CliError(str(exc)) from exc
        tables[key] = RecordTable(specs[key], blob)

    labels_before = {}
    for op in ops:
        slots = [op.src] + op.dsts if isinstance(op, CopyOp) else op.slots
        for slot in slots:
            labels_before.setdefault((op.table, slot), tables[op.table].label(slot, tables[op.table].original))

    touched = apply_ops(ops, tables)

    log(f"Game: {game}   Mod name: {name}")
    all_changes: List[Change] = []
    for (key, slot) in sorted(touched):
        table = tables[key]
        changes = table.net_changes(slot)
        all_changes.extend(changes)
        before, after = labels_before.get((key, slot), ""), table.label(slot)
        title = before if before == after else f"{before}  ->  {after}"
        log(f"[{key}] {title}" + ("" if changes else "   (no value changed)"))
        for change in changes:
            log(change.line())
    if not all_changes:
        warn("no record values changed. The mod will be equivalent to the vanilla data (useful as a pipeline check).")

    if args.dry_run:
        log("\n--dry-run: nothing was written.")
        return

    # which unpacked files are involved
    groups: Dict[str, Dict[str, bytes]] = {}
    for key, table in tables.items():
        path = table.section.file_path
        groups.setdefault(os.path.dirname(path), {})[os.path.basename(path)] = bytes(table.data)

    work_root = _prepare_work_root(args.work_dir, game, name)
    results: List[RebuildResult] = []
    for folder, edited in groups.items():
        base = find_base_file(folder)
        differing = check_unpacked_matches_base(folder, base, list(edited))
        if differing:
            warn(
                f"{', '.join(differing)} in '{folder}' differs from the copy inside {os.path.basename(base)}. "
                "The unpacked tree was modified after unpacking; restore the original file(s) (re-unpack) if you want edits relative to vanilla."
            )
        log(f"\nRebuilding {os.path.relpath(folder, unpack_root(game))} from {os.path.basename(base)} ...")
        result = stage_and_rebuild(game, folder, edited, work_root, verify=not args.no_verify)
        results.append(result)
        log(f"  rebuilt   : {result.rebuilt_path}")
        log(f"  {result.taildata_note}")
        log(f"  contents  : {result.verification}")
        if result.details and result.verification != "verified":
            for line in result.details:
                log(f"    {line}")
        if result.verification.startswith("FAILED"):
            raise CliError("the rebuilt container does not contain the edited data; not creating a mod. "
                           "The details above show why. Re-run with --no-verify to build the mod anyway.")

    description_lines = [f"Built with ae_cli on {datetime.datetime.now():%Y-%m-%d %H:%M}.", "Changes:"] + [c.line().strip() for c in all_changes]
    description = args.description or "\n".join(description_lines)
    while len(description.encode("utf-8")) > 60000:
        description = description[: len(description) // 2]
    mod_path = write_mod_file(
        game,
        name=name,
        payload_files=[r.rebuilt_path for r in results],
        author=args.author,
        version=args.version,
        description=description,
        genre=args.genre,
        release=args.release,
        out_path=args.out,
    )
    log(f"\nMod file   : {mod_path}")

    manifest = {
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "game": game,
        "mod_name": name,
        "mod_file": mod_path,
        "mod_sha256": sha256_hex(open(mod_path, "rb").read()),
        "rebuilt": [{"path": r.rebuilt_path, "folder": r.folder, "verification": r.verification, "details": r.details, "taildata": r.taildata_note} for r in results],
        "changes": [{"table": c.table, "slot": c.slot + 1, "what": c.what, "old": c.old, "new": c.new} for c in all_changes],
        "records": {f"{key}/{slot + 1}": tables[key].record_hex(slot) for (key, slot) in sorted(touched)},
    }
    manifest_path = os.path.join(work_root, "build_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    log(f"Manifest   : {manifest_path}")

    if manager is not None:
        log("")
        manager.apply_mod(mod_path, reapply=True, disable_conflicts=args.disable_conflicts, force=args.force)
        log("Done. Launch the game to test.  Undo with:  python ae_cli.py mod disable \"" + os.path.basename(mod_path) + "\"")
    else:
        log("Done. Apply it with:  python ae_cli.py mod apply \"" + os.path.basename(mod_path) + "\"  (or add --apply next time).")


# --------------------------------------------------------------------------- command handlers

def cmd_status(args) -> None:
    game = args.game
    manager = HeadlessManager(game)
    schema = get_game_schema(game)
    root = unpack_root(game)
    log(f"Project root     : {PROJECT_ROOT}")
    log(f"Game             : {game} ({schema.display_name})")
    log(f"Unpacked data    : {root}  [{'found' if os.path.isdir(root) else 'MISSING - unpack the game in the GUI first'}]")
    log(f"Install folder   : {manager.base_dir or '(not set - run: ae_cli.py install-folder <path>)'}")
    if manager.base_dir:
        recorded = {}
        try:
            with open(manager.orig_sizes_path, "r", encoding="utf-8") as handle:
                recorded = json.load(handle) or {}
        except Exception:
            pass
        for marker, container in enumerate(manager.containers):
            path = os.path.join(manager.base_dir, str(container))
            size = os.path.getsize(path) if os.path.isfile(path) else None
            original = recorded.get(str(marker), {}).get("size")
            extra = f", original {original:,}" if original else ""
            log(f"  container {marker}    : {container}  " + (f"{size:,} bytes{extra}" if size is not None else "MISSING"))
        for marker, idx_name in enumerate(manager.idx_files):
            path = os.path.join(manager.base_dir, str(idx_name))
            log(f"  idx {marker}          : {idx_name}  " + (f"{os.path.getsize(path):,} bytes" if os.path.isfile(path) else "MISSING"))
    targets = manager.enabled_targets()
    log(f"Enabled mods     : {len(targets)}")
    for mod_name, shared in sorted(targets.items(), key=lambda kv: kv[0].lower()):
        log(f"  - {mod_name}  ({len(shared)} game entr{'y' if len(shared) == 1 else 'ies'})")
    library = manager.library()
    log(f"Mods in library  : {len(library)}   ({manager.game_mod_dir})")
    for mod_name, enabled in library:
        log(f"  {'[on] ' if enabled else '[off]'} {mod_name}")
    stale = []
    if os.path.isdir(root):
        for current, _dirs, files in os.walk(root):
            stale += [os.path.join(current, f) for f in files if "_rebuilt" in f.lower()]
    if stale:
        log(f"Note: {len(stale)} '*_rebuilt*' file(s) from the GUI repacker sit in the unpacked tree. The GUI never overwrites them (it writes _rebuilt_1, _rebuilt_2 ...),")
        log("      so check you pick the newest one when making a mod by hand. ae_cli builds in AE_Work and does not use them.")


def cmd_install_folder(args) -> None:
    manager = HeadlessManager(args.game)
    manager.set_install_folder(args.path)
    log(f"Install folder set to {manager.base_dir}")
    for marker, container in enumerate(manager.containers):
        path = os.path.join(manager.base_dir, str(container))
        log(f"  container {marker}: {container}  " + ("found" if os.path.isfile(path) else "MISSING"))


def cmd_repack(args) -> None:
    folder = os.path.abspath(args.folder)
    base = os.path.abspath(args.base) if args.base else find_base_file(folder)
    messages: List[str] = []

    def status(text, *_rest):
        messages.append(str(text))
        log("  " + str(text))

    result = repack_from_folder(folder, base, status_callback=status)
    if not result:
        raise CliError("the repacker failed: " + (messages[-1] if messages else "no details"))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        os.replace(result, args.out)
        result = os.path.abspath(args.out)
    log(f"Rebuilt: {result}")


def cmd_mod_create(args) -> None:
    path = write_mod_file(
        args.game,
        name=args.name,
        payload_files=[os.path.abspath(p) for p in args.files],
        author=args.author,
        version=args.version,
        description=args.description or "",
        genre=args.genre,
        release=args.release,
        out_path=args.out,
    )
    log(f"Created {path}")


def cmd_mod_apply(args) -> None:
    manager = HeadlessManager(args.game)
    if args.install_folder:
        manager.set_install_folder(args.install_folder)
    manager.apply_mod(manager.find_mod_file(args.mod), reapply=not args.no_reapply, disable_conflicts=args.disable_conflicts, force=args.force)


def cmd_mod_disable(args) -> None:
    manager = HeadlessManager(args.game)
    if args.install_folder:
        manager.set_install_folder(args.install_folder)
    manager.disable(manager.resolve_enabled_name(args.mod))


def cmd_mod_disable_all(args) -> None:
    manager = HeadlessManager(args.game)
    if args.install_folder:
        manager.set_install_folder(args.install_folder)
    manager.disable_all()


def cmd_mod_list(args) -> None:
    manager = HeadlessManager(args.game)
    items = manager.library()
    if not items:
        log(f"No mods in {manager.game_mod_dir}")
    for mod_name, enabled in items:
        log(f"{'[on] ' if enabled else '[off]'} {mod_name}")


def cmd_mod_verify(args) -> None:
    manager = HeadlessManager(args.game)
    if args.install_folder:
        manager.set_install_folder(args.install_folder)
    path = manager.find_mod_file(args.mod)
    if not manager.is_enabled(os.path.basename(path)):
        raise CliError(f"'{os.path.basename(path)}' is not enabled, so there is nothing to verify in the game files.")
    problems = manager.verify_mod(path)
    if problems:
        raise CliError("; ".join(problems))
    log("OK: the game container holds exactly this mod's payload where the IDX points.")


def cmd_inspect(args) -> None:
    specs = get_tables(args.game)
    if not specs and not args.folder:
        raise CliError("no tables are defined for this game; pass --folder")
    folder = os.path.abspath(args.folder) if args.folder else os.path.dirname(next(iter(specs.values())).section.file_path)
    if not os.path.isdir(folder):
        raise CliError(f"folder not found: {folder}")
    base = find_base_file(folder)
    with open(base, "rb") as handle:
        blob = handle.read()
    raw, tail = split_taildata(blob)
    options = read_base_chunk_options(base)
    files = list_folder_payload_files(folder)
    known = {}
    for key, spec in specs.items():
        if os.path.dirname(spec.section.file_path).lower() == folder.lower():
            known[os.path.basename(spec.section.file_path).lower()] = key
    kind = "unrecognised"
    try:
        layout = read_universal_subcontainer_layout(raw)
        kind = layout["kind"] if layout else kind
    except Exception:
        pass
    log(f"Folder : {folder}")
    log(f"Base   : {base}  ({len(blob):,} bytes, taildata {tail.hex(' ').upper() if tail else 'not recognised'})")
    slots = sorted({len(o) for o in options})
    log(f"Layout : {kind}, {' / '.join(str(n) for n in slots) if slots else '?'} slot(s) in the container; {len(files)} payload file(s) in the folder")
    chunks = next((o for o in options if len(o) == len(files)), None)
    log("")
    log(f"{'#':>3}  {'name':<14}{'size':>10}  {'first 16 bytes':<48} notes")
    for index, path in enumerate(files):
        name = os.path.basename(path)
        with open(path, "rb") as handle:
            data = handle.read()
        notes = []
        if name.lower() in known:
            notes.append(f"{known[name.lower()]} table")
        if is_junk_name(name) or is_hidden_or_system(path):
            notes.append("JUNK/hidden: ignored by builds")
        elif looks_out_of_place(name):
            notes.append("NOT an unpacked payload name")
        if chunks is not None and not _chunk_equals(chunks[index], data):
            notes.append("DIFFERS from the copy in the container")
        log(f"{index:>3}  {name:<14}{len(data):>10,}  {data[:16].hex(' ').upper():<48} {'; '.join(notes)}")
    if chunks is None and slots:
        log(f"\nThe folder has {len(files)} files but the container has {' or '.join(str(n) for n in slots)} slots: the files marked JUNK / NOT an unpacked payload name are the likely extras.")


def cmd_edit(args) -> None:
    specs = get_tables(args.game)
    if not specs:
        raise CliError(f"no editable record tables are defined for '{args.game}'")
    ops = parse_ops(getattr(args, "ops", None) or [], specs)
    if not ops:
        raise CliError("nothing to do: give at least one --set, --flag or --copy (see --help)")
    run_build(args, ops, specs, default_name="AE CLI edit")


def cmd_swap(args) -> None:
    specs = get_tables(args.game)
    if "npc" not in specs:
        raise CliError(f"'{args.game}' has no NPC table")
    npc = specs["npc"]
    target = parse_slots(str(args.target), npc)
    source = parse_slots(str(args.source), npc)
    if len(target) != 1 or len(source) != 1:
        raise CliError("--target and --source must each be one slot number")
    target, source = target[0], source[0]
    if target == source:
        raise CliError("--target and --source are the same slot")

    if args.fields:
        fields = [item.strip() for item in args.fields.split(",") if item.strip()]
    elif args.game in DEFAULT_SWAP_FIELDS:
        fields = list(DEFAULT_SWAP_FIELDS[args.game])
    else:
        raise CliError(f"no default swap fields for '{args.game}'; pass --fields \"Name ID,Model ID,...\"")

    ops: List[Op] = [CopyOp("npc", source, [target], fields)]
    twin_offset = 0 if args.no_twin else (args.twin_offset if args.twin_offset is not None else DEFAULT_TWIN_OFFSET.get(args.game, 0))
    if twin_offset and target < twin_offset and source < twin_offset and target + twin_offset < npc.count and source + twin_offset < npc.count:
        ops.append(CopyOp("npc", source + twin_offset, [target + twin_offset], fields))
        log(f"Swap: slot {source + 1} -> {target + 1}, and twin slot {source + twin_offset + 1} -> {target + twin_offset + 1} (fields: {', '.join(fields)})")
    else:
        log(f"Swap: slot {source + 1} -> {target + 1} (fields: {', '.join(fields)})")
    ops += parse_ops(getattr(args, "ops", None) or [], specs)

    blob = ex.read_blob(npc.section, edited=False)
    names = (_short_label(npc.labeler(blob, source)), _short_label(npc.labeler(blob, target)))
    run_build(args, ops, specs, default_name=f"{names[0]} replaces {names[1]}")


def cmd_show(args) -> None:
    specs = get_tables(args.game)
    if not specs:
        raise CliError(f"no record tables are defined for '{args.game}'")
    if not args.table:
        log("Tables (SLOTS are 1-based: slot N is row N-1; the editors number records the same way):")
        for key in sorted(specs):
            spec = specs[key]
            named = "named fields" if not key.startswith("xl") else "Col 1..Col N"
            log(f"  {key:<14} {spec.section.file_label:<8} {spec.count:>6} records x {spec.section.record_size:>3} bytes   {named}")
        log("\nShow records:  python ae_cli.py show TABLE SLOT [SLOT ...]   (several slots print only the fields that differ; --all prints every field)")
        return
    key = args.table.strip().lower()
    if key.isdigit():
        key = f"xl{int(key):03d}"
    if key not in specs:
        raise CliError(f"unknown table '{args.table}'. Run  python ae_cli.py show  to list the tables.")
    spec = specs[key]
    slots: List[int] = []
    for token in args.slots:
        for slot in parse_slots(token, spec):
            if slot not in slots:
                slots.append(slot)
    if not slots:
        raise CliError(f"give at least one slot, e.g.  python ae_cli.py show {key} 19 31")
    try:
        blob = ex.read_blob(spec.section, edited=False)
    except FileNotFoundError as exc:
        raise CliError(str(exc)) from exc
    table = RecordTable(spec, blob)
    decoded = [table.decode(slot)[0] for slot in slots]
    for slot in slots:
        log(f"[{key}] slot {slot + 1}: {spec.labeler(blob, slot)}")
    width = max(8, max(len(str(slot + 1)) for slot in slots) + 5)
    log("")
    log(f"{'field':<20}" + "".join(f"{'slot ' + str(slot + 1):>{width}}" for slot in slots))
    shown = 0
    for index, (name, _w, _v) in enumerate(decoded[0]):
        values = [row[index][2] for row in decoded]
        if args.all or len(slots) == 1 or len(set(values)) > 1:
            log(f"{name:<20}" + "".join(f"{value:>{width}}" for value in values))
            shown += 1
    if not shown:
        log("(the selected records are identical)")


# --------------------------------------------------------------------------- argument parsing

class _OpAction(argparse.Action):
    """Collects --set/--flag/--copy in command-line order into one list."""

    def __call__(self, parser, namespace, values, option_string=None):
        ops = list(getattr(namespace, self.dest, None) or [])
        ops.append((self.const, values))
        setattr(namespace, self.dest, ops)


def _add_game(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--game", default=DEFAULT_GAME, help=f"game id (default {DEFAULT_GAME})")


def _add_install(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--install-folder", metavar="PATH", help="game folder with the .BIN/.IDX files (remembered for next time)")


def _add_op_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--set", dest="ops", action=_OpAction, const="set", metavar="[TABLE/]SLOTS:FIELD=VALUE",
                        help='set a field, e.g. --set "19,119:Param 7=100" (slots are the numbers shown in the editor; TABLE = npc (default), officer, officer-stats, or xlNNN for any other XL table, e.g. xl025/19:Col 3=99; see: ae_cli.py show)')
    parser.add_argument("--flag", dest="ops", action=_OpAction, const="flag", metavar="[TABLE/]SLOTS:N=on|off",
                        help='turn a flag on/off, e.g. --flag "19:27=on"')
    parser.add_argument("--copy", dest="ops", action=_OpAction, const="copy", metavar="[TABLE/]SRC:DST[:FIELD,FIELD|all]",
                        help='copy fields (default: whole record) from one slot to another, e.g. --copy "officer/31:19"')


def _add_build_args(parser: argparse.ArgumentParser) -> None:
    _add_game(parser)
    _add_install(parser)
    parser.add_argument("--name", help="mod name (also the mod file name). Re-using a name replaces that mod")
    parser.add_argument("--author", default="ae_cli")
    parser.add_argument("--version", default="1.0")
    parser.add_argument("--description", help="mod description (default: a list of every change)")
    parser.add_argument("--genre", default="Misc", choices=list(GENRE_MAP))
    parser.add_argument("--release", action="store_true", help="mark the mod as a Release build (default Debug)")
    parser.add_argument("--out", metavar="FILE", help="write the mod file here instead of Mods_Folder/<GAME>/")
    parser.add_argument("--work-dir", default=DEFAULT_WORK_DIR, help="scratch folder for the staged copy and rebuilt files")
    parser.add_argument("--apply", action="store_true", help="apply the mod to the game after building (re-applies if already enabled)")
    parser.add_argument("--disable-conflicts", action="store_true", help="with --apply: disable enabled mods that patch the same game entry")
    parser.add_argument("--force", action="store_true", help="with --apply: apply even if enabled mods patch the same entry")
    parser.add_argument("--dry-run", action="store_true", help="show what would change and stop; writes nothing")
    parser.add_argument("--no-verify", action="store_true", help="skip checking that the rebuilt container contains the edit")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ae_cli.py", description="Aldnoah Engine command line: edit records, rebuild, make a mod and apply it to the game - no GUI.")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    p = sub.add_parser("status", help="show paths, install folder, enabled mods")
    _add_game(p)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("install-folder", help="remember the game folder (shared with the GUI Mod Manager)")
    _add_game(p)
    p.add_argument("path")
    p.set_defaults(func=cmd_install_folder)

    p = sub.add_parser("swap", help="make one record slot into another character (e.g. Ryu -> Sayo) and build the mod",
                       description="Copies the character-identity fields of --source over --target (and the same for their +100 twin records), then rebuilds and packages the mod.")
    _add_build_args(p)
    p.add_argument("--target", required=True, help="slot to overwrite (number shown in the NPC editor), e.g. 19")
    p.add_argument("--source", required=True, help="slot to take the character from, e.g. 31")
    p.add_argument("--fields", help="comma separated fields to copy (default: Name/Voice/Model/Moveset/Weapon ID and Param 7-10)")
    p.add_argument("--twin-offset", type=int, help="distance to the twin record set (WAS: 100)")
    p.add_argument("--no-twin", action="store_true", help="do not touch the twin records")
    _add_op_args(p)
    p.set_defaults(func=cmd_swap)

    p = sub.add_parser("edit", help="edit record fields with --set/--flag/--copy and build the mod")
    _add_build_args(p)
    _add_op_args(p)
    p.set_defaults(func=cmd_edit)

    p = sub.add_parser("show", help="list the tables, or print records (several slots: only the differing fields)")
    _add_game(p)
    p.add_argument("table", nargs="?", help="npc, officer, officer-stats or xlNNN (a bare number such as 025 also works)")
    p.add_argument("slots", nargs="*", help="slot numbers as the editors show them (1-based): 19 31 119-121")
    p.add_argument("--all", action="store_true", help="print every field, not only the ones that differ")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("inspect", help="list the unpacked subcontainer folder: files, sizes, headers, stray or modified files")
    _add_game(p)
    p.add_argument("--folder", help="unpacked folder (default: the one holding the NPC/officer tables)")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("repack", help="rebuild an unpacked subcontainer folder (the GUI's Repack Subcontainer)")
    p.add_argument("folder")
    p.add_argument("--base", help="original subcontainer file (default: <folder>.bin next to it)")
    p.add_argument("--out", help="move the result here")
    p.set_defaults(func=cmd_repack)

    mod = sub.add_parser("mod", help="mod files: create, apply, disable, list, verify")
    mod_sub = mod.add_subparsers(dest="mod_command", required=True, metavar="action")

    p = mod_sub.add_parser("create", help="package rebuilt file(s) into a .WASM/.WASP (the Mod Creator)")
    _add_game(p)
    p.add_argument("files", nargs="+", help="rebuilt subcontainer file(s) that end with the 6-byte taildata")
    p.add_argument("--name", required=True)
    p.add_argument("--author", default="ae_cli")
    p.add_argument("--version", default="1.0")
    p.add_argument("--description")
    p.add_argument("--genre", default="Misc", choices=list(GENRE_MAP))
    p.add_argument("--release", action="store_true")
    p.add_argument("--out")
    p.set_defaults(func=cmd_mod_create)

    p = mod_sub.add_parser("apply", help="apply a mod file (path, or name inside Mods_Folder/<GAME>)")
    _add_game(p)
    _add_install(p)
    p.add_argument("mod")
    p.add_argument("--no-reapply", action="store_true", help="fail if the mod is already enabled instead of re-applying")
    p.add_argument("--disable-conflicts", action="store_true")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_mod_apply)

    p = mod_sub.add_parser("disable", help="disable one enabled mod")
    _add_game(p)
    _add_install(p)
    p.add_argument("mod")
    p.set_defaults(func=cmd_mod_disable)

    p = mod_sub.add_parser("disable-all", help="restore every patched entry and trim the containers back to their original size")
    _add_game(p)
    _add_install(p)
    p.set_defaults(func=cmd_mod_disable_all)

    p = mod_sub.add_parser("list", help="list mods and whether they are enabled")
    _add_game(p)
    p.set_defaults(func=cmd_mod_list)

    p = mod_sub.add_parser("verify", help="check an enabled mod's payload really sits in the game container")
    _add_game(p)
    _add_install(p)
    p.add_argument("mod")
    p.set_defaults(func=cmd_mod_verify)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    return 0
