# Aldnoah_Logic/aldnoah_export.py
"""Read-only export helpers for the Aldnoah Engine editors.

Turns editor records into plain text, CSV or JSON that is easy to copy, paste and share.
Nothing in here ever writes to the game data or to the unpacked files. The editors use it
for their "Copy" buttons and ``ae_export.py`` uses it for the command line.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Callable, Dict, List, Optional, Sequence, Tuple

__all__ = [
    "NpcContext",
    "OfficerContext",
    "copy_to_clipboard",
    "csv_text",
    "diff_text",
    "json_text",
    "parse_slot_tokens",
    "read_blob",
    "section_text",
    "select_slots",
]

# (name, byte width, unsigned value, byte offset inside the record)
FieldItem = Tuple[str, int, int, int]

_SERIES_RE = re.compile(r"^(.*\S)\s+(\d+)$")
_MIN_SERIES = 6


# --------------------------------------------------------------------------- basics

def unsigned_to_signed(value: int, bits: int) -> int:
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def uses_hex(section, field_name: str) -> bool:
    return any(field_name.startswith(prefix) for prefix in section.hex_field_prefixes)


def record_start(section, slot: int) -> int:
    return section.offset + slot * section.record_size


def record_bytes(section, blob: bytes, slot: int) -> Optional[bytes]:
    start = record_start(section, slot)
    chunk = bytes(blob[start : start + section.record_size])
    return chunk if len(chunk) == section.record_size else None


def decode_fields(section, record: bytes) -> List[FieldItem]:
    items: List[FieldItem] = []
    cursor = 0
    for name, width in section.fields:
        items.append((name, width, int.from_bytes(record[cursor : cursor + width], "little", signed=False), cursor))
        cursor += width
    return items


def flags_offset(section) -> int:
    return sum(width for _name, width in section.fields)


def decode_flags(section, record: bytes) -> List[int]:
    if not section.toggle_names:
        return []
    start = flags_offset(section)
    return list(record[start : start + len(section.toggle_names)])


def field_value(section, blob: bytes, slot: int, field_name: str) -> int:
    record = record_bytes(section, blob, slot)
    if record is None:
        return 0
    for name, width, value, _offset in decode_fields(section, record):
        if name == field_name:
            return value
    return 0


def csv_cell(section, name: str, width: int, value: int) -> str:
    return f"0x{value:0{width * 2}X}" if uses_hex(section, name) else str(value)


def read_blob(section, *, edited: bool = False) -> bytes:
    """Read a section's file. ``edited`` reads the editor's saved copy instead of the unpacked original."""
    path = section.export_path if edited else section.file_path
    if not os.path.isfile(path):
        hint = "Save from the editor first." if edited else "Unpack the game with Aldnoah Engine first."
        raise FileNotFoundError(f"Could not find {path}\n{hint}")
    with open(path, "rb") as handle:
        return handle.read()


# --------------------------------------------------------------------------- text formatting

def _series_runs(section, items: Sequence[FieldItem]):
    runs = []
    i, count = 0, len(items)
    while i < count:
        name, width = items[i][0], items[i][1]
        match = _SERIES_RE.match(name)
        if match and not uses_hex(section, name):
            prefix, first = match.group(1), int(match.group(2))
            j = i + 1
            while j < count:
                nxt = _SERIES_RE.match(items[j][0])
                if not nxt or nxt.group(1) != prefix or int(nxt.group(2)) != first + (j - i) or items[j][1] != width:
                    break
                j += 1
            if j - i >= _MIN_SERIES:
                runs.append(("series", prefix, first, items[i:j]))
                i = j
                continue
        runs.append(("one", items[i]))
        i += 1
    return runs


def _field_line(item: FieldItem, note: str = "") -> str:
    name, width, value, offset = item
    bits = width * 8
    signed = unsigned_to_signed(value, bits)
    extra = f"  i{bits}={signed}" if signed != value else ""
    tail = f"  -> {note}" if note else ""
    return f"  +0x{offset:02X}  {name:<16} u{bits:<2} {value:>6}  0x{value:0{width * 2}X}{extra}{tail}"


def section_text(section, blob: bytes, slot: int, *, heading: str, notes: Optional[Dict[str, str]] = None) -> str:
    """Readable dump of one record: raw bytes, every field (decimal + hex), and flags."""
    start = record_start(section, slot)
    record = record_bytes(section, blob, slot)
    if record is None:
        return f"[{section.file_label}] {heading}\n  (record lies outside {section.file_label})"
    notes = notes or {}
    lines = [f"[{section.file_label}] {heading} | file offset 0x{start:X} | {section.record_size} bytes", "  raw bytes:"]
    for row in range(0, len(record), 32):
        chunk = record[row : row + 32]
        lines.append(f"    +0x{row:03X}: " + " ".join(f"{b:02X}" for b in chunk))
    lines.append("  fields:")
    for run in _series_runs(section, decode_fields(section, record)):
        if run[0] == "one":
            lines.append(_field_line(run[1], notes.get(run[1][0], "")))
            continue
        _kind, prefix, first, members = run
        width = members[0][1]
        last = first + len(members) - 1
        lines.append(f"  {prefix} {first}..{last}  (u{width * 8} x{len(members)}, starts +0x{members[0][3]:02X})")
        for row in range(0, len(members), 10):
            part = members[row : row + 10]
            lines.append(f"    {first + row:>3}-{first + row + len(part) - 1:<3}: " + " ".join(str(item[2]) for item in part))
    flags = decode_flags(section, record)
    if flags:
        on = [f"{index + 1:02d}" for index, value in enumerate(flags) if value]
        lines.append(f"  flags 1-{len(flags)} (+0x{flags_offset(section):02X}): " + "".join("1" if value else "0" for value in flags) + "  set: " + (", ".join(on) if on else "none"))
    return "\n".join(lines)


# --------------------------------------------------------------------------- tabular formats

Part = Tuple[str, object, bytes]  # (column prefix, section, blob)


def _unique(names: Sequence[str]) -> List[str]:
    seen: Dict[str, int] = {}
    result = []
    for name in names:
        seen[name] = seen.get(name, 0) + 1
        result.append(name if seen[name] == 1 else f"{name}#{seen[name]}")
    return result


def csv_text(parts: Sequence[Part], slots: Sequence[int], label_fn: Callable[[int], str]) -> str:
    """One row per slot. Fields are unsigned decimal (hex for Unknown/Param style fields), plus the raw record bytes."""
    header = ["slot", "label"]
    for prefix, section, _blob in parts:
        names = _unique([name for name, _w in section.fields] + list(section.toggle_names))
        header += [f"{prefix}{name}" for name in names] + [f"{prefix}raw"]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    for slot in slots:
        row: List[str] = [str(slot + 1), label_fn(slot)]
        for _prefix, section, blob in parts:
            record = record_bytes(section, blob, slot)
            width = len(section.fields) + len(section.toggle_names) + 1
            if record is None:
                row += [""] * width
                continue
            row += [csv_cell(section, name, w, value) for name, w, value, _o in decode_fields(section, record)]
            row += [str(flag) for flag in decode_flags(section, record)]
            row.append(record.hex(" ").upper())
        writer.writerow(row)
    return out.getvalue()


def json_text(parts: Sequence[Part], slots: Sequence[int], label_fn: Callable[[int], str]) -> str:
    records = []
    for slot in slots:
        entry: Dict[str, object] = {"slot": slot + 1, "index": slot, "label": label_fn(slot), "sections": {}}
        for prefix, section, blob in parts:
            record = record_bytes(section, blob, slot)
            key = (prefix.strip() or section.file_label) if len(parts) > 1 else section.file_label
            if record is None:
                entry["sections"][key] = None
                continue
            items = decode_fields(section, record)
            names = _unique([item[0] for item in items])
            entry["sections"][key] = {
                "fields": {name: item[2] for name, item in zip(names, items)},
                "flags": decode_flags(section, record),
                "raw": record.hex(" ").upper(),
            }
        records.append(entry)
    return json.dumps(records, indent=2)


def diff_text(section, blob_a: bytes, slot_a: int, label_a: str, blob_b: bytes, slot_b: int, label_b: str) -> str:
    """Only the fields (and flags) that differ between two records of the same section."""
    rec_a, rec_b = record_bytes(section, blob_a, slot_a), record_bytes(section, blob_b, slot_b)
    if rec_a is None or rec_b is None:
        return f"[{section.file_label}] cannot compare: a record lies outside the file."
    fields_a, fields_b = decode_fields(section, rec_a), decode_fields(section, rec_b)
    rows = []
    for item_a, item_b in zip(fields_a, fields_b):
        if item_a[2] != item_b[2]:
            name, width, value_a, offset = item_a
            rows.append(f"  +0x{offset:02X}  {name:<16} u{width * 8:<2}  A={value_a:>6} (0x{value_a:0{width * 2}X})   B={item_b[2]:>6} (0x{item_b[2]:0{width * 2}X})")
    flags_a, flags_b = decode_flags(section, rec_a), decode_flags(section, rec_b)
    flag_rows = [f"{i + 1:02d}: A={a} B={b}" for i, (a, b) in enumerate(zip(flags_a, flags_b)) if a != b]
    lines = [f"[{section.file_label}] A = {label_a}   B = {label_b}", f"  {len(rows)} of {len(fields_a)} fields differ" + (f", {len(flag_rows)} of {len(flags_a)} flags differ" if flags_a else "")]
    lines += rows
    if flag_rows:
        lines.append("  flags that differ: " + " | ".join(flag_rows))
    return "\n".join(lines)


# --------------------------------------------------------------------------- slot selection

def parse_slot_tokens(tokens: Sequence[str], count: int) -> List[int]:
    """Slot numbers as shown in the editors (1-based). Accepts 31, 31-35 and 31,131."""
    slots: List[int] = []
    for token in tokens:
        for part in str(token).split(","):
            part = part.strip()
            if not part:
                continue
            low_text, _sep, high_text = part.partition("-")
            low = int(low_text)
            high = int(high_text) if high_text else low
            for number in range(low, high + 1):
                if not 1 <= number <= count:
                    raise ValueError(f"slot {number} is out of range (1-{count})")
                slots.append(number - 1)
    return slots


def select_slots(count: int, label_fn: Callable[[int], str], find_terms: Sequence[str], slot_tokens: Sequence[str], select_all: bool) -> List[int]:
    if select_all:
        return list(range(count))
    chosen = set(parse_slot_tokens(slot_tokens or [], count))
    terms = [term.lower() for term in (find_terms or []) if term.strip()]
    if terms:
        for slot in range(count):
            label = label_fn(slot).lower()
            if any(term in label for term in terms):
                chosen.add(slot)
    return sorted(chosen)


# --------------------------------------------------------------------------- name lookups

def load_indexed_lines(path: str) -> Tuple[str, ...]:
    """Same rules as the NPC editor: ``N: name`` lines are indexed, other lines are appended in order."""
    if not path or not os.path.isfile(path):
        return ()
    numbered: Dict[int, str] = {}
    plain: List[str] = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\r\n")
            stripped = line.strip()
            if ":" in stripped:
                left, right = stripped.split(":", 1)
                if left.strip().isdigit():
                    numbered[int(left.strip(), 10)] = right.strip()
                    continue
            plain.append(line)
    if numbered:
        names = [""] * (max(numbered) + 1)
        for index, name in numbered.items():
            names[index] = name
        names.extend(plain)
        return tuple(names)
    return tuple(plain)


def load_plain_lines(path: str) -> Tuple[str, ...]:
    if not path or not os.path.isfile(path):
        return ()
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return tuple(line.rstrip("\r\n") for line in handle)


def load_id_name_map(path: str) -> Dict[int, str]:
    mapping: Dict[int, str] = {}
    if not path or not os.path.isfile(path):
        return mapping
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or ":" not in line:
                continue
            left, right = line.split(":", 1)
            try:
                mapping[int(left.strip(), 10)] = right.strip()
            except ValueError:
                continue
    return mapping


class NpcContext:
    """Labels and notes for NPC/unit records, resolved exactly the way the NPC editor does it."""

    def __init__(self, schema):
        self.schema = schema
        self.section = schema.section
        self.name_lines = load_indexed_lines(schema.name_list_path)
        self.lookups = {
            "Voice ID": load_id_name_map(schema.voice_map_path),
            "Model ID": load_id_name_map(schema.model_map_path),
            "Moveset": load_id_name_map(schema.moveset_map_path),
        }
        self.digits = max(3, len(str(schema.npc_count)))

    def resolve_name(self, value: int, slot: int) -> str:
        if self.schema.names_use_slot_index:
            return self.name_lines[slot].strip() if 0 <= slot < len(self.name_lines) else ""
        if self.schema.game_id == "DW8XL":
            from .aldnoah_infos import UNIT_NAMES

            return UNIT_NAMES.get(value, "")
        return self.name_lines[value].strip() if 0 <= value < len(self.name_lines) else ""

    def label(self, blob: bytes, slot: int) -> str:
        name_value = field_value(self.section, blob, slot, self.schema.name_field)
        resolved = self.resolve_name(name_value, slot)
        number = f"Slot {slot + 1:0{self.digits}d}"
        return f"{resolved} | {number}" if resolved else f"{self.schema.placeholder_prefix} {number}"

    def notes(self, blob: bytes, slot: int) -> Dict[str, str]:
        notes: Dict[str, str] = {}
        record = record_bytes(self.section, blob, slot)
        if record is None:
            return notes
        for name, _width, value, _offset in decode_fields(self.section, record):
            if name == self.schema.name_field:
                resolved = self.resolve_name(value, slot)
                if resolved:
                    notes[name] = resolved
                continue
            for key in (name, name[:-3] if name.endswith(" ID") else name):
                mapped = self.lookups.get(key, {}).get(value)
                if mapped:
                    notes[name] = mapped
                    break
        return notes

    def text(self, blob: bytes, slot: int) -> str:
        return section_text(self.section, blob, slot, heading=f"{self.label(blob, slot)} (index {slot})", notes=self.notes(blob, slot))

    def parts(self, blob: bytes) -> List[Part]:
        return [("", self.section, blob)]


class OfficerContext:
    """Labels for playable officer records (primary section plus the optional secondary one)."""

    def __init__(self, schema):
        self.schema = schema
        names = schema.officer_names or load_plain_lines(schema.name_list_path)[: schema.officer_count]
        self.names = tuple(names)

    def label(self, slot: int) -> str:
        fallback = f"{self.schema.placeholder_prefix} {slot + 1:03d}"
        name = self.names[slot].strip() if slot < len(self.names) else ""
        title = name or fallback
        return title if title == fallback else f"{title} | {slot + 1:03d}"

    def text(self, primary: bytes, secondary: Optional[bytes], slot: int, *, include_secondary: bool = True) -> str:
        heading = f"{self.label(slot)} (index {slot})"
        blocks = [section_text(self.schema.primary_section, primary, slot, heading=heading)]
        if include_secondary and self.schema.secondary_section is not None and secondary is not None:
            blocks.append(section_text(self.schema.secondary_section, secondary, slot, heading=heading))
        return "\n".join(blocks)

    def parts(self, primary: bytes, secondary: Optional[bytes], *, include_secondary: bool = False) -> List[Part]:
        parts: List[Part] = [("", self.schema.primary_section, primary)]
        if include_secondary and self.schema.secondary_section is not None and secondary is not None:
            parts.append((f"{self.schema.secondary_section.file_label}:", self.schema.secondary_section, secondary))
        return parts


# --------------------------------------------------------------------------- clipboard

def copy_to_clipboard(text: str) -> bool:
    """Best effort clipboard copy through tkinter, for the command line tool."""
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        return True
    except Exception:
        return False
