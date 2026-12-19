"""Tests for ae_cli (run:  python -m unittest discover -s tests -v).

No game files are needed. Every test builds a throw-away copy of the project containing

  * a synthetic ``WAS_Unpacked/Pack_00/entry_00000`` subcontainer (+ its base .bin with taildata) whose NPC and officer
    tables carry REAL record bytes exported from a Warriors All-Stars unpack (tests/fixtures_was.py), and
  * a fake game folder with ``LINKDATA.IDX`` / ``LINKDATA.BIN``.

so the whole chain edit -> rebuild -> mod file -> apply -> verify -> disable runs for real, and the headless
mod manager is compared byte-for-byte with the GUI's own ``ModManagerWindowV2`` methods.
"""
import contextlib
import hashlib
import importlib
import io
import os
import shutil
import struct
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import _tk_stub  # noqa: E402

_tk_stub.install_if_missing()
import fixtures_was as fx  # noqa: E402

NPC_OFFSET, NPC_SIZE = 0x4C, 73
OFF_OFFSET, OFF_SIZE = 0x38, 49
SIG = b"DDS "  # a signature the unpacker's layout detector recognises


def pairtable(chunks):
    count = len(chunks)
    cursor = 4 + count * 8
    table, body = b"", b""
    for chunk in chunks:
        table += struct.pack("<II", cursor, len(chunk))
        body += chunk
        cursor += len(chunk)
    return struct.pack("<I", count) + table + body


def sha(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


XL_WIDTHS = {1: 4, 2: 2, 3: 1, 4: 4, 5: 2, 6: 1}


def xl_table(types, rows):
    """A valid ``NNN.XL`` table: 16-byte header, one type byte per column, 0xFF padding to a multiple of 4, then the rows."""
    record = sum(XL_WIDTHS[t] for t in types)
    header = 16 + len(types)
    header += -header % 4
    body = b"".join(b"".join(int(v).to_bytes(XL_WIDTHS[t], "little") for t, v in zip(types, row)) for row in rows)
    blob = bytearray(b"XL\x13\x00" + struct.pack("<HHHHH", 0, len(types), len(rows), record, header) + b"\x00\x00")
    blob += bytes(types) + b"\xff" * (header - 16 - len(types)) + body
    struct.pack_into("<H", blob, 4, len(blob) & 0xFFFF)
    return bytes(blob)


RAW_TYPES = [2, 3, 5, 1]
RAW_ROWS = [[100 + i, i, 1000 * i, 70000 * i] for i in range(5)]


def ryu_name_kept(record):
    """The hand-made GUI edit (fx.NPC_19_EDITED_BY_HAND) with Ryu's own Name ID put back: what ``swap`` writes by default."""
    return bytes(fx.NPC_RYU_19[:2]) + bytes(record[2:])


def build_files():
    """Chunk payloads of the synthetic entry_00000 (000.xl officer, 001.xl npc, ...)."""
    officer = bytearray(SIG + bytes(0x135C + 0x20))
    for slot, record in ((18, fx.OFFICER_RYU_19), (30, fx.OFFICER_SAYO_31)):
        officer[OFF_OFFSET + slot * OFF_SIZE : OFF_OFFSET + slot * OFF_SIZE + OFF_SIZE] = record
    npc = bytearray(SIG + bytes(0xAB64 + 0x20))
    for slot, record in ((18, fx.NPC_RYU_19), (30, fx.NPC_SAYO_31), (118, fx.NPC_RYU_119), (130, fx.NPC_SAYO_131)):
        npc[NPC_OFFSET + slot * NPC_SIZE : NPC_OFFSET + slot * NPC_SIZE + NPC_SIZE] = record
    stats = SIG + bytes(0x75D8 + 0x20)
    files = {"000.xl": bytes(officer), "001.xl": bytes(npc)}
    for index in range(2, 6):
        files[f"{index:03d}.xl"] = SIG + bytes([index]) * (100 + index)
    files["006.xl"] = stats
    files["007.xl"] = xl_table(RAW_TYPES, RAW_ROWS)
    return files


def make_project(root):
    shutil.copytree(os.path.join(REPO, "Aldnoah_Logic"), os.path.join(root, "Aldnoah_Logic"), ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("ae_cli.py", "ae_export.py"):
        shutil.copy2(os.path.join(REPO, name), os.path.join(root, name))
    folder = os.path.join(root, "WAS_Unpacked", "Pack_00", "entry_00000")
    os.makedirs(folder)
    files = build_files()
    for name, data in files.items():
        with open(os.path.join(folder, name), "wb") as handle:
            handle.write(data)
    taildata = bytes([0]) + struct.pack("<I", 64) + bytes([1])  # container 0, IDX entry at 0x40, compression marker 1
    with open(os.path.join(folder + ".bin"), "wb") as handle:
        handle.write(pairtable([files[name] for name in sorted(files)]) + taildata)

    game = os.path.join(root, "game")
    os.makedirs(game)
    idx = bytearray()
    for entry in range(8):
        idx += struct.pack("<QQQQ", 0x100 + entry * 0x40, 0x30, 0x30, 1)  # offset, size, comp size, marker
    with open(os.path.join(game, "LINKDATA.IDX"), "wb") as handle:
        handle.write(idx)
    with open(os.path.join(game, "LINKDATA.BIN"), "wb") as handle:
        handle.write(bytes(range(256)) * 8)  # 0x800 bytes
    return folder, game


def load_cli(root):
    for name in [m for m in sys.modules if m == "Aldnoah_Logic" or m.startswith("Aldnoah_Logic.")]:
        del sys.modules[name]
    sys.path.insert(0, root)
    try:
        return importlib.import_module("Aldnoah_Logic.aldnoah_cli")
    finally:
        sys.path.remove(root)


def run(cli, *argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class ProjectCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ae_cli_test_")
        self.unpacked, self.game = make_project(self.tmp)
        self.cli = load_cli(self.tmp)
        self.idx = os.path.join(self.game, "LINKDATA.IDX")
        self.bin = os.path.join(self.game, "LINKDATA.BIN")
        self.mods = os.path.join(self.tmp, "Mods_Folder", "WAS")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self, path):
        with open(path, "rb") as handle:
            return handle.read()

    def npc_record(self, blob, slot):
        start = NPC_OFFSET + (slot - 1) * NPC_SIZE
        return blob[start : start + NPC_SIZE]

    def unpacked_001(self):
        return self.read(os.path.join(self.unpacked, "001.xl"))

    def swap(self, *extra, apply=False):
        argv = ["swap", "--target", "19", "--source", "31", "--install-folder", self.game, "--name", "T"] + list(extra)
        if apply:
            argv.append("--apply")
        return run(self.cli, *argv)


# --------------------------------------------------------------------------- record editing

class RecordEditing(ProjectCase):
    def table(self):
        specs = self.cli.get_tables("WAS")
        return specs, self.cli.RecordTable(specs["npc"], self.unpacked_001())

    def ops(self, *raw):
        specs = self.cli.get_tables("WAS")
        return self.cli.parse_ops(list(raw), specs)

    def test_swap_default_fields_equal_the_hand_made_gui_edit(self):
        specs, table = self.table()
        fields = ",".join(self.cli.DEFAULT_SWAP_FIELDS["WAS"])
        self.cli.apply_ops(self.ops(("copy", f"31:19:{fields}")), {"npc": table})
        self.assertEqual(bytes(table.data[NPC_OFFSET + 18 * NPC_SIZE :][:NPC_SIZE]), ryu_name_kept(fx.NPC_19_EDITED_BY_HAND))
        self.assertNotIn("Name ID", self.cli.DEFAULT_SWAP_FIELDS["WAS"])

    def test_swap_leaves_unrelated_slots_alone(self):
        _specs, table = self.table()
        before = bytes(table.data)
        self.cli.apply_ops(self.ops(("copy", "31:19:Name ID")), {"npc": table})
        changed = [i for i, (a, b) in enumerate(zip(before, table.data)) if a != b]
        self.assertTrue(all(NPC_OFFSET + 18 * NPC_SIZE <= i < NPC_OFFSET + 19 * NPC_SIZE for i in changed))

    def test_editor_style_full_record_rewrite_is_identical(self):
        """Replays NPCEditorWindow.apply_current_slot (rewrite every field + flag) and compares with a --set."""
        specs, table = self.table()
        section = specs["npc"].section
        original = self.unpacked_001()
        values = [table.get(18, name) for name, _w in section.fields]
        values[[n for n, _w in section.fields].index("Param 7")] = 100
        record = bytearray(section.record_size)
        cursor = 0
        for value, (_n, width) in zip(values, section.fields):
            record[cursor : cursor + width] = value.to_bytes(width, "little")
            cursor += width
        for index in range(len(section.toggle_names)):
            record[cursor + index] = 1 if original[NPC_OFFSET + 18 * NPC_SIZE + cursor + index] else 0
        expected = bytearray(original)
        expected[NPC_OFFSET + 18 * NPC_SIZE :][:NPC_SIZE]
        expected[NPC_OFFSET + 18 * NPC_SIZE : NPC_OFFSET + 19 * NPC_SIZE] = record
        self.cli.apply_ops(self.ops(("set", "19:Param 7=100")), {"npc": table})
        self.assertEqual(bytes(table.data), bytes(expected))

    def test_field_name_forms(self):
        _specs, table = self.table()
        for text in ("Name ID", "name", "NAME_ID", "nameid"):
            self.assertEqual(table.get(30, text), 30)
        self.assertEqual(table.get(30, "param7"), 100)
        self.assertEqual(table.get(30, "Param_7"), 100)

    def test_unknown_field_suggests_close_names(self):
        _specs, table = self.table()
        with self.assertRaises(self.cli.CliError) as ctx:
            table.set(18, "Movset ID", 1)
        self.assertIn("Moveset ID", str(ctx.exception))

    def test_values_hex_negative_and_range(self):
        _specs, table = self.table()
        table.set(18, "Param 7", "0x64")
        self.assertEqual(table.get(18, "Param 7"), 100)
        table.set(18, "Unknown 9", "-1")
        self.assertEqual(table.get(18, "Unknown 9"), 255)
        with self.assertRaises(self.cli.CliError):
            table.set(18, "Unknown 9", "256")
        with self.assertRaises(self.cli.CliError):
            table.set(18, "Param 7", "abc")

    def test_flags(self):
        _specs, table = self.table()
        self.assertEqual(table.decode(18)[1][26], 1)
        self.cli.apply_ops(self.ops(("flag", "19:27=off")), {"npc": table})
        self.assertEqual(table.decode(18)[1][26], 0)
        with self.assertRaises(self.cli.CliError):
            table.set_flag(18, 31, True)

    def test_slot_selection_syntax(self):
        specs = self.cli.get_tables("WAS")
        op = self.ops(("set", "19,119-120:Param 7=1"))[0]
        self.assertEqual(op.slots, [18, 118, 119])
        with self.assertRaises(self.cli.CliError):
            self.ops(("set", "601:Param 7=1"))
        with self.assertRaises(self.cli.CliError):
            self.ops(("set", "foo/19:Param 7=1"))

    def test_officer_table_and_whole_record_copy(self):
        specs = self.cli.get_tables("WAS")
        table = self.cli.RecordTable(specs["officer"], self.read(os.path.join(self.unpacked, "000.xl")))
        self.cli.apply_ops(self.ops(("copy", "officer/31:19")), {"officer": table})
        self.assertEqual(table.decode(18)[0], table.decode(30)[0])
        self.assertEqual(table.get(18, "Param 9"), 0xFFFF)

    def test_net_changes_report_only_real_differences(self):
        _specs, table = self.table()
        self.cli.apply_ops(self.ops(("set", "19:Param 7=100"), ("set", "19:Param 7=88")), {"npc": table})
        self.assertEqual(table.net_changes(18), [])


# --------------------------------------------------------------------------- full pipeline

class Pipeline(ProjectCase):
    def test_dry_run_writes_nothing(self):
        before = sha(os.path.join(self.unpacked, "001.xl"))
        code, out, _err = self.swap("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("Voice ID", out)
        self.assertNotIn("Name ID", out)
        self.assertIn("Ryu Hayabusa | Slot 019", out)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "AE_Work")))
        self.assertFalse(os.path.exists(self.mods) and any(f.endswith(".WASM") for f in os.listdir(self.mods)))
        self.assertEqual(sha(os.path.join(self.unpacked, "001.xl")), before)

    def test_build_makes_verified_mod_and_never_touches_unpacked(self):
        hashes = {n: sha(os.path.join(self.unpacked, n)) for n in os.listdir(self.unpacked)}
        base_hash = sha(self.unpacked + ".bin")
        code, out, err = self.swap()
        self.assertEqual(code, 0, out + err)
        self.assertIn("contents  : verified", out)
        self.assertEqual({n: sha(os.path.join(self.unpacked, n)) for n in os.listdir(self.unpacked)}, hashes)
        self.assertEqual(sha(self.unpacked + ".bin"), base_hash)

        mod_path = os.path.join(self.mods, "T.WASM")
        parsed = self.cli.ModParser(mod_path).read()
        self.assertEqual(len(parsed.entries), 1)
        entry = parsed.entries[0]
        self.assertEqual((entry.tail.idx_marker, entry.tail.entry_off, entry.tail.comp_marker), (0, 64, 1))
        from Aldnoah_Logic import aldnoah_unpack as unpack  # noqa: PLC0415 - the project copy loaded by load_cli

        layout = unpack.read_universal_subcontainer_layout(entry.payload)
        chunks = unpack.extract_original_layout_chunk_options(entry.payload, layout)[0]
        self.assertEqual(self.npc_record(chunks[1], 19), ryu_name_kept(fx.NPC_19_EDITED_BY_HAND))
        # twin record 119 got Sayo's twin values (Param 8/9 = 230), Name ID and flags stay Ryu's
        twin = self.npc_record(chunks[1], 119)
        self.assertEqual(twin[:2], fx.NPC_RYU_119[:2])
        self.assertEqual(twin[2:13], fx.NPC_SAYO_131[2:13])
        self.assertEqual(struct_u16(twin, 0x22), 230)
        self.assertEqual(twin[0x2B:], fx.NPC_RYU_119[0x2B:])
        # untouched files are byte-identical
        for index in (0, 2, 3, 4, 5, 6, 7):
            self.assertEqual(chunks[index], self.read(os.path.join(self.unpacked, f"{index:03d}.xl")))

    def test_swap_diff_matches_what_we_predicted_for_slot_119_vs_131(self):
        code, out, _err = self.swap()
        self.assertEqual(code, 0)
        manifest = self.read(os.path.join(self.tmp, "AE_Work", "WAS", "T", "build_manifest.json")).decode()
        self.assertIn("npc/119", manifest)
        import json

        records = json.loads(manifest)["records"]
        r119, r131 = bytes.fromhex(records["npc/119"]), fx.NPC_SAYO_131
        specs = self.cli.get_tables("WAS")
        section = specs["npc"].section
        diff = [name for (name, _w, a, _o), (_n2, _w2, b, _o2) in zip(self.cli.ex.decode_fields(section, r119), self.cli.ex.decode_fields(section, r131)) if a != b]
        self.assertEqual(diff, ["Name ID", "Param 4", "Param 5", "Unknown 6", "Unknown 11"])

    def test_no_op_build_is_a_valid_pipeline_check(self):
        code, out, _err = run(self.cli, "edit", "--set", "19:Param 7=88", "--name", "noop", "--install-folder", self.game)
        self.assertEqual(code, 0, out)
        self.assertIn("no record values changed", out)
        self.assertIn("verified", out)

    def test_modified_unpacked_tree_is_reported(self):
        path = os.path.join(self.unpacked, "001.xl")
        data = bytearray(self.read(path))
        data[NPC_OFFSET + 18 * NPC_SIZE] = 0x1E
        with open(path, "wb") as handle:
            handle.write(data)
        code, out, _err = self.swap()
        self.assertEqual(code, 0)
        self.assertIn("differs from the copy inside entry_00000.bin", out)

    def test_bad_input_gives_clean_errors(self):
        for argv, text in (
            (["swap", "--target", "19", "--source", "19"], "same slot"),
            (["swap", "--target", "700", "--source", "31"], "out of range"),
            (["edit"], "nothing to do"),
            (["edit", "--set", "19:Bogus=1"], "no field called"),
            (["swap", "--target", "19", "--source", "31", "--apply", "--install-folder", os.path.join(self.tmp, "nope")], "does not exist"),
        ):
            code, _out, err = run(self.cli, *argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(text, err, argv)

    def test_apply_before_install_folder_fails_before_any_work(self):
        code, _out, err = run(self.cli, "swap", "--target", "19", "--source", "31", "--apply", "--name", "T")
        self.assertEqual(code, 2)
        self.assertIn("install folder is not set", err)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "AE_Work")))


def struct_u16(blob, offset):
    return struct.unpack_from("<H", blob, offset)[0]


# --------------------------------------------------------------------------- applying to the game

class LeaderSafety(ProjectCase):
    def test_name_id_is_not_swapped_by_default(self):
        code, out, err = self.swap("--dry-run")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("warning", out + err)

    def test_explicit_name_id_swap_still_works_but_warns(self):
        code, out, err = self.swap("--fields", "Name ID,Model ID", "--dry-run")
        self.assertEqual(code, 0, out + err)
        self.assertIn("slot 19   Name ID", out)
        self.assertIn("warning: changing Name ID", out)
        self.assertIn("crashed the game at battle start", out)

    def test_set_and_whole_record_copy_of_name_id_warn_too(self):
        _code, out, err = run(self.cli, "edit", "--set", "19:Name ID=30", "--dry-run")
        self.assertIn("warning: changing Name ID", out + err)
        _code, out, err = run(self.cli, "edit", "--copy", "31:19", "--dry-run")
        self.assertIn("warning: changing Name ID", out + err)
        _code, out, err = run(self.cli, "edit", "--set", "19:Param 4=134", "--dry-run")
        self.assertNotIn("warning", out + err)


class RawTables(ProjectCase):
    def raw_row(self, blob, row):
        header = 16 + len(RAW_TYPES)
        header += -header % 4
        size = sum(XL_WIDTHS[t] for t in RAW_TYPES)
        record = blob[header + row * size : header + (row + 1) * size]
        out, cursor = [], 0
        for t in RAW_TYPES:
            out.append(int.from_bytes(record[cursor : cursor + XL_WIDTHS[t]], "little"))
            cursor += XL_WIDTHS[t]
        return out

    def test_uncovered_xl_files_become_tables_and_non_xl_files_are_skipped(self):
        specs = self.cli.get_tables("WAS")
        self.assertEqual(sorted(k for k in specs if k.startswith("xl")), ["xl007"])
        spec = specs["xl007"]
        self.assertEqual((spec.count, spec.section.record_size), (5, 9))
        self.assertEqual([w for _n, w in spec.section.fields], [2, 1, 2, 4])
        self.assertEqual(spec.section.fields[0][0], "Col 1")

    def test_header_validation(self):
        good = os.path.join(self.tmp, "good.xl")
        with open(good, "wb") as handle:
            handle.write(xl_table(RAW_TYPES, RAW_ROWS))
        self.assertEqual(self.cli.read_xl_header(good)[:2], (5, 9))
        for name, data in (("short.xl", xl_table(RAW_TYPES, RAW_ROWS)[:-1]), ("magic.xl", b"XX" + xl_table(RAW_TYPES, RAW_ROWS)[2:]), ("type.xl", None)):
            path = os.path.join(self.tmp, name)
            if data is None:
                data = bytearray(xl_table(RAW_TYPES, RAW_ROWS))
                data[16] = 9  # unknown column type
            with open(path, "wb") as handle:
                handle.write(bytes(data))
            self.assertIsNone(self.cli.read_xl_header(path), name)

    def test_set_and_copy_on_a_raw_table_build_a_verified_mod(self):
        code, out, err = run(self.cli, "edit", "--set", "xl007/2:Col 3=777", "--copy", "xl007/5:1", "--name", "raw", "--install-folder", self.game)
        self.assertEqual(code, 0, out + err)
        self.assertIn("contents  : verified", out)
        self.assertIn("xl007         slot 2    Col 3", out)
        staged = self.read(os.path.join(self.tmp, "AE_Work", "WAS", "raw", "stage", "Pack_00", "entry_00000", "007.xl"))
        self.assertEqual(self.raw_row(staged, 1), [101, 1, 777, 70000])
        self.assertEqual(self.raw_row(staged, 0), RAW_ROWS[4])
        self.assertEqual(self.raw_row(staged, 2), RAW_ROWS[2])
        self.assertEqual(self.read(os.path.join(self.unpacked, "007.xl")), xl_table(RAW_TYPES, RAW_ROWS))

    def test_slots_are_one_based_and_range_checked(self):
        code, _out, err = run(self.cli, "edit", "--set", "xl007/6:Col 1=1", "--dry-run")
        self.assertNotEqual(code, 0)
        self.assertIn("out of range (1-5)", err)
        code, _out, err = run(self.cli, "edit", "--set", "xl007/1:Col 9=1", "--dry-run")
        self.assertNotEqual(code, 0)
        self.assertIn("no field called 'Col 9'", err)

    def test_unknown_table_error_mentions_raw_tables(self):
        code, _out, err = run(self.cli, "edit", "--set", "xl123/1:Col 1=1", "--dry-run")
        self.assertNotEqual(code, 0)
        self.assertIn("unknown table 'xl123'", err)
        self.assertIn("raw tables xlNNN", err)

    def test_show_lists_tables_and_prints_only_differences(self):
        code, out, err = run(self.cli, "show")
        self.assertEqual(code, 0, err)
        for key in ("npc", "officer", "officer-stats", "xl007"):
            self.assertIn(key, out)
        code, out, err = run(self.cli, "show", "007", "2", "4")
        self.assertEqual(code, 0, err)
        self.assertIn("slot 2", out)
        self.assertIn("Col 3", out)
        self.assertIn("3000", out)
        code, out, _err = run(self.cli, "show", "npc", "19", "31")
        self.assertEqual(code, 0)
        self.assertIn("Model ID", out)
        self.assertNotIn("Param 3 ", out.replace("Param 30", ""))  # identical fields are left out
        code, out, _err = run(self.cli, "show", "xl007", "2", "2")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("slot 2:"), 1)
        code, _out, err = run(self.cli, "show", "xl007")
        self.assertNotEqual(code, 0)
        self.assertIn("at least one slot", err)


class Applying(ProjectCase):
    def entry(self, idx_path=None):
        data = self.read(idx_path or self.idx)
        return data[64 : 64 + 32]

    def test_apply_patches_idx_appends_aligned_payload_and_verifies(self):
        idx_before, bin_before = self.read(self.idx), self.read(self.bin)
        code, out, err = self.swap(apply=True)
        self.assertEqual(code, 0, out + err)
        self.assertIn("post-apply check", out)
        offset, size, comp_size, marker = struct.unpack("<QQQQ", self.entry())
        self.assertEqual(marker, 0)  # forced uncompressed
        self.assertEqual(offset % 16, 0)
        self.assertEqual(offset, len(bin_before))  # appended at the (already 16-aligned) end
        parsed = self.cli.ModParser(os.path.join(self.mods, "T.WASM")).read()
        payload = parsed.entries[0].payload
        self.assertEqual((size, comp_size), (len(payload), len(payload)))
        self.assertEqual(self.read(self.bin)[offset : offset + size], payload)
        idx_after = self.read(self.idx)
        self.assertEqual(idx_after[:64], idx_before[:64])
        self.assertEqual(idx_after[96:], idx_before[96:])  # only entry 64..96 changed
        self.assertEqual(self.cli.ModLedger(os.path.join(self.mods, "WAS.MODS")).list_unique_mods(), ["T.WASM"])

    def test_reapply_same_name_replaces_the_old_copy(self):
        self.swap(apply=True)
        code, out, err = run(self.cli, "swap", "--target", "19", "--source", "31", "--name", "T", "--apply", "--set", "19:Param 4=1")
        self.assertEqual(code, 0, out + err)
        self.assertIn("disabling the old copy first", out)
        ledger = self.cli.ModLedger(os.path.join(self.mods, "WAS.MODS"))
        self.assertEqual(ledger.list_unique_mods(), ["T.WASM"])
        self.assertEqual(len(list(ledger.iter_records())), 1)
        # the ledger keeps the VANILLA entry, not the first mod's patched entry
        vanilla = struct.pack("<QQQQ", 0x100 + 2 * 0x40, 0x30, 0x30, 1)
        self.assertEqual(list(ledger.iter_records())[0][4], vanilla)
        code, out, err = run(self.cli, "mod", "verify", "T", "--install-folder", self.game)
        self.assertEqual(code, 0, out + err)

    def test_disable_restores_idx_exactly_and_disable_all_trims_bin(self):
        idx_before, bin_before = self.read(self.idx), self.read(self.bin)
        self.swap(apply=True)
        self.assertNotEqual(self.read(self.idx), idx_before)
        code, out, err = run(self.cli, "mod", "disable", "T")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(self.idx), idx_before)
        self.assertGreater(len(self.read(self.bin)), len(bin_before))  # like the GUI, a single disable keeps the BIN
        self.swap(apply=True)
        code, out, err = run(self.cli, "mod", "disable-all")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(self.idx), idx_before)
        self.assertEqual(self.read(self.bin), bin_before)
        self.assertEqual(self.read(os.path.join(self.mods, "WAS.MODS")), b"")

    def test_collisions_need_a_decision(self):
        self.swap(apply=True)
        argv = ["edit", "--set", "19:Param 4=1", "--name", "Other", "--apply"]
        code, _out, err = run(self.cli, *argv)
        self.assertEqual(code, 2)
        self.assertIn("already changed", err)
        self.assertEqual(self.cli.ModLedger(os.path.join(self.mods, "WAS.MODS")).list_unique_mods(), ["T.WASM"])  # nothing was touched
        code, out, err = run(self.cli, *argv, "--disable-conflicts")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.cli.ModLedger(os.path.join(self.mods, "WAS.MODS")).list_unique_mods(), ["Other.WASM"])
        code, out, err = run(self.cli, "swap", "--target", "19", "--source", "31", "--name", "Third", "--apply", "--force")
        self.assertEqual(code, 0, out + err)
        self.assertIn("applying over colliding mods", out + err)

    def test_failed_apply_rolls_everything_back(self):
        run(self.cli, "swap", "--target", "19", "--source", "31", "--name", "T", "--install-folder", self.game)
        manager = self.cli.HeadlessManager("WAS", say=lambda _m: None)
        manager.set_install_folder(self.game)
        idx_before, bin_before = self.read(self.idx), self.read(self.bin)

        def boom(*_a, **_k):
            raise OSError("disk on fire")

        manager.read_idx_entry = boom
        with self.assertRaises(self.cli.CliError) as ctx:
            manager.apply_mod(os.path.join(self.mods, "T.WASM"))
        self.assertIn("rolled back", str(ctx.exception))
        self.assertEqual(self.read(self.idx), idx_before)
        self.assertEqual(self.read(self.bin), bin_before)
        self.assertFalse(self.cli.ModLedger(os.path.join(self.mods, "WAS.MODS")).is_enabled("T.WASM"))

    def test_taildata_pointing_outside_the_idx_is_rejected_before_writing(self):
        run(self.cli, "swap", "--target", "19", "--source", "31", "--name", "T", "--install-folder", self.game)
        path = os.path.join(self.mods, "T.WASM")
        data = bytearray(self.read(path))
        data[-5:-1] = struct.pack("<I", 0x7FFFFFF0)  # taildata entry offset
        bad = os.path.join(self.tmp, "bad.WASM")
        with open(bad, "wb") as handle:
            handle.write(data)
        bin_before = self.read(self.bin)
        code, _out, err = run(self.cli, "mod", "apply", bad, "--install-folder", self.game)
        self.assertEqual(code, 2)
        self.assertIn("outside LINKDATA.IDX", err)
        self.assertEqual(self.read(self.bin), bin_before)

    def test_gui_and_cli_apply_produce_identical_game_files(self):
        """Run the GUI's own apply_entries / disable_mod code on a copy of the game folder and compare byte for byte."""
        run(self.cli, "swap", "--target", "19", "--source", "31", "--name", "T", "--install-folder", self.game)
        mod_path = os.path.join(self.mods, "T.WASM")
        gui_game = os.path.join(self.tmp, "game_gui")
        shutil.copytree(self.game, gui_game)

        from Aldnoah_Logic import aldnoah_mod_manager as mm  # noqa: PLC0415 - project copy

        dummy = types.SimpleNamespace()
        dummy.layout = self.cli.RefLayout(self.cli.schema_to_ref_dict(self.cli.get_game_schema("WAS")))
        gui_ledger_path = os.path.join(self.tmp, "gui.MODS")
        dummy.ledger = self.cli.ModLedger(gui_ledger_path)
        dummy.ledger_path = gui_ledger_path
        dummy.prompt_for_container = lambda marker: os.path.join(gui_game, "LINKDATA.BIN")
        dummy.resolve_idx_path = lambda marker: os.path.join(gui_game, "LINKDATA.IDX")
        dummy.set_status = lambda *a, **k: None
        dummy.update_idletasks = lambda: None
        dummy.rescan_and_render = lambda **k: None
        dummy.clear_installer_selection_state = lambda name: None
        for name in ("append_payload", "read_idx_entry", "write_idx_entry"):
            setattr(dummy, name, types.MethodType(getattr(mm.ModManagerWindowV2, name), dummy))
        entries = self.cli.ModParser(mod_path).read(include_media=False).entries
        self.assertTrue(mm.ModManagerWindowV2.apply_entries(dummy, "T.WASM", entries))

        code, out, err = run(self.cli, "mod", "apply", mod_path, "--install-folder", self.game)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(self.idx), self.read(os.path.join(gui_game, "LINKDATA.IDX")))
        self.assertEqual(self.read(self.bin), self.read(os.path.join(gui_game, "LINKDATA.BIN")))
        self.assertEqual(self.read(os.path.join(self.mods, "WAS.MODS")), self.read(gui_ledger_path))

        # and the GUI can disable what the CLI applied (shared ledger format)
        gui_dummy_disable = types.SimpleNamespace(**dummy.__dict__)
        gui_dummy_disable.ledger = self.cli.ModLedger(os.path.join(self.mods, "WAS.MODS"))
        gui_dummy_disable.ledger_path = os.path.join(self.mods, "WAS.MODS")
        gui_dummy_disable.resolve_idx_path = lambda marker: self.idx
        self.assertTrue(mm.ModManagerWindowV2.disable_mod(gui_dummy_disable, "T.WASM"))
        vanilla = struct.pack("<QQQQ", 0x100 + 2 * 0x40, 0x30, 0x30, 1)
        self.assertEqual(self.entry(), vanilla)

    def test_state_is_shared_with_the_gui_format(self):
        run(self.cli, "install-folder", self.game)
        import json

        state = json.loads(self.read(os.path.join(self.mods, "manager_state.json")))
        self.assertEqual(state["install_folder"], os.path.abspath(self.game))
        self.assertTrue(os.path.isfile(os.path.join(self.mods, "orig_container_sizes.json")))
        code, out, _err = run(self.cli, "status")
        self.assertEqual(code, 0)
        self.assertIn("LINKDATA.BIN", out)


class Verification(ProjectCase):
    """The rebuilt container must provably contain the edit - and a flaky layout re-read must not block a good build."""

    def fake_repacker(self, mutate):
        def fake(folder, base, status_callback=None, **_kw):
            out = os.path.join(os.path.dirname(base), os.path.splitext(os.path.basename(base))[0] + "_rebuilt.bin")
            blob = bytearray(self.read(base))
            mutate(blob)
            with open(out, "wb") as handle:
                handle.write(blob)
            return out

        return fake

    def test_repacker_returning_the_original_is_caught(self):
        self.cli.repack_from_folder = self.fake_repacker(lambda blob: None)
        code, out, err = self.swap()
        self.assertEqual(code, 2)
        self.assertIn("returned the original container unchanged", out)
        self.assertFalse(os.path.exists(os.path.join(self.mods, "T.WASM")))
        code, out, err = self.swap("--no-verify")
        self.assertEqual(code, 0, out + err)
        self.assertTrue(os.path.exists(os.path.join(self.mods, "T.WASM")))

    def test_edit_missing_from_rebuilt_container_is_caught_with_details(self):
        def damage(blob):
            blob[500] ^= 0xFF  # differs from the base, but nothing of the edit is in it

        self.cli.repack_from_folder = self.fake_repacker(damage)
        code, out, err = self.swap()
        self.assertEqual(code, 2)
        self.assertIn("001.xl is not inside the rebuilt container", out)
        self.assertIn("layout kind: base=pairtable", out)
        self.assertIn("the ORIGINAL file is still there", out)

    def test_layout_reread_not_lining_up_falls_back_to_content_search(self):
        self.cli.extract_original_layout_chunk_options = lambda raw, layout: ([b""] * 8,)
        code, out, err = self.swap()
        self.assertEqual(code, 0, out + err)
        self.assertIn("verified by content search", out)
        self.assertTrue(os.path.exists(os.path.join(self.mods, "T.WASM")))

    def test_file_names_with_different_case_than_the_schema(self):
        """Windows unpacks may spell the files 001.XL while the schema says 001.xl; lookups must not depend on case."""
        for name in os.listdir(self.unpacked):
            os.rename(os.path.join(self.unpacked, name), os.path.join(self.unpacked, os.path.splitext(name)[0] + ".XL"))
        self.assertEqual(self.cli.resolve_in_folder(self.unpacked, "001.xl"), "001.XL")
        edited = bytearray(build_files()["001.xl"])
        edited[NPC_OFFSET + 18 * NPC_SIZE] = 0x1E
        result = self.cli.stage_and_rebuild("WAS", self.unpacked, {"001.xl": bytes(edited)}, os.path.join(self.tmp, "w"))
        self.assertEqual(result.verification, "verified", result.details)
        self.assertEqual(self.cli.check_unpacked_matches_base(self.unpacked, self.unpacked + ".bin", ["001.xl"]), [])
        with self.assertRaises(self.cli.CliError):
            self.cli.resolve_in_folder(self.unpacked, "099.xl")

    def test_verified_for_every_layout_kind(self):
        def offsets(chunks, align=16):
            table_end = 4 + 4 * len(chunks)
            first = (table_end + align - 1) // align * align
            cursor, offs, body = first, [], bytearray()
            for chunk in chunks:
                offs.append(cursor)
                pad = (-len(chunk)) % align
                body += chunk + b"\0" * pad
                cursor += len(chunk) + pad
            return struct.pack("<I", len(chunks)) + b"".join(struct.pack("<I", o) for o in offs) + b"\0" * (first - table_end) + bytes(body)

        def sequential(chunks, align=16):
            table_end = 4 + 4 * len(chunks)
            start = (table_end + align - 1) // align * align
            return struct.pack("<I", len(chunks)) + b"".join(struct.pack("<I", len(c)) for c in chunks) + b"\0" * (start - table_end) + b"".join(chunks)

        files = build_files()
        names = sorted(files)
        taildata = bytes([0]) + struct.pack("<I", 64) + bytes([1])
        for kind, builder in (("pairtable", pairtable), ("offsets", offsets), ("sequential", sequential)):
            with open(self.unpacked + ".bin", "wb") as handle:
                handle.write(builder([files[n] for n in names]) + taildata)
            code, out, err = self.swap()
            self.assertEqual(code, 0, f"{kind}: {out}{err}")
            self.assertIn("contents  : verified", out, kind)
            import json

            manifest = json.loads(self.read(os.path.join(self.tmp, "AE_Work", "WAS", "T", "build_manifest.json")))
            self.assertIn(f"layout kind: base={kind}, rebuilt={kind}", manifest["rebuilt"][0]["details"], kind)


class StrayFiles(ProjectCase):
    """Explorer / backup files in the unpacked folder must not break a build (the repacker counts every file)."""

    def test_junk_files_are_ignored_with_a_warning(self):
        for name in ("Thumbs.db", "desktop.ini", "001.xl.bak"):
            with open(os.path.join(self.unpacked, name), "wb") as handle:
                handle.write(b"junk")
        code, out, err = self.swap()
        self.assertEqual(code, 0, out + err)
        self.assertIn("ignoring 'Thumbs.db'", out + err)
        self.assertIn("contents  : verified", out)
        self.assertTrue(os.path.exists(os.path.join(self.unpacked, "Thumbs.db")))  # the source folder is never modified

    def test_unknown_extra_file_gets_a_clear_error_naming_it(self):
        with open(os.path.join(self.unpacked, "notes.txt"), "wb") as handle:
            handle.write(b"my notes")
        code, out, err = self.swap()
        self.assertEqual(code, 2)
        self.assertIn("holds 9 file(s) but entry_00000.bin has 8 slot(s)", err)
        self.assertIn("notes.txt", err)
        self.assertNotIn("Universal rebuild failed", err)

    def test_extra_file_with_a_payload_like_name_points_to_inspect(self):
        with open(os.path.join(self.unpacked, "099.xl"), "wb") as handle:
            handle.write(b"XL")
        code, out, err = self.swap()
        self.assertEqual(code, 2)
        self.assertIn("python ae_cli.py inspect", err)

    def test_inspect_lists_files_and_flags_extras_and_modified_files(self):
        with open(os.path.join(self.unpacked, "Thumbs.db"), "wb") as handle:
            handle.write(b"junk")
        data = bytearray(self.unpacked_001())
        data[NPC_OFFSET] ^= 0xFF
        with open(os.path.join(self.unpacked, "001.xl"), "wb") as handle:
            handle.write(data)
        code, out, err = run(self.cli, "inspect")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Layout : pairtable, 8 slot(s) in the container; 9 payload file(s)", out)
        self.assertIn("JUNK/hidden: ignored by builds", out)
        self.assertIn("likely extras", out)
        os.remove(os.path.join(self.unpacked, "Thumbs.db"))
        code, out, err = run(self.cli, "inspect")
        self.assertIn("npc table; DIFFERS from the copy in the container", out)
        self.assertIn("officer table", out)


class ExistingTools(ProjectCase):
    def test_ae_export_still_works_and_gui_entry_point_still_resolves(self):
        import subprocess

        env = dict(os.environ, PYTHONPATH=HERE)
        # ae_export imports the package the same way; make sure lazy __init__ did not break it
        code = (
            "import sys; sys.path.insert(0, r'%s'); import _tk_stub; _tk_stub.install_if_missing(); sys.path.insert(0, r'%s'); sys.argv=['ae_export.py','npc','--slots','19']; "
            "import runpy; runpy.run_path(r'%s', run_name='__main__')" % (HERE, self.tmp, os.path.join(self.tmp, "ae_export.py"))
        )
        proc = subprocess.run([sys.executable, "-c", code], cwd=self.tmp, capture_output=True, text=True, env=env)
        self.assertIn("Ryu Hayabusa | Slot 019", proc.stdout + proc.stderr)
        from Aldnoah_Logic import Core_Tools  # noqa: PLC0415 - GUI class still importable via the package

        self.assertTrue(callable(Core_Tools))


class RepackAndModCreate(ProjectCase):
    def test_repack_command_and_mod_create_match_the_gui_flow(self):
        out_file = os.path.join(self.tmp, "out", "mine.bin")
        code, out, err = run(self.cli, "repack", self.unpacked, "--out", out_file)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.read(out_file), self.read(self.unpacked + ".bin"))  # unchanged folder -> identical container
        code, out, err = run(self.cli, "mod", "create", out_file, "--name", "Manual", "--author", "me")
        self.assertEqual(code, 0, out + err)
        parsed = self.cli.ModParser(os.path.join(self.mods, "Manual.WASM")).read()
        self.assertEqual((parsed.meta.display_name, parsed.meta.author, parsed.meta.file_count), ("Manual", "me", 1))
        code, _out, err = run(self.cli, "mod", "create", os.path.join(self.tmp, "tiny"), "--name", "x")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
