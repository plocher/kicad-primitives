"""Bounded Project save-as through public artifact and lifecycle seams."""

import json
import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.kicad import KiCad
from kicad_primitives.projects import InvalidProjectError, Project
from kicad_primitives.settings import Settings
from kicad_primitives.tables import LibraryTable

_ROOT = "00000000-0000-4000-8000-000000000001"
_PLACED = "00000000-0000-4000-8000-000000000002"
_FOREIGN = "00000000-0000-4000-8000-000000000003"
_CHILD = "00000000-0000-4000-8000-000000000004"
_CHILD_SYMBOL = "00000000-0000-4000-8000-000000000005"
_EDGE = "00000000-0000-4000-8000-000000000006"
_JSON = (
    b'{\r\n  "meta": { "filename" : "Old.kicad_pro", "version": 1 },\r\n'
    b'  "opaque": "Old Old.kicad_pro", "text_variables": {}\r\n}\r\n'
)
_SOURCE = f'''(kicad_sch (version 20260306) (generator eeschema) (uuid "{_ROOT}")
  (future "Old" "Old.kicad_sch")
  (symbol (lib_id "Device:R") (at 50 50 0) (uuid "{_PLACED}")
    (property "Reference" "R1") (property "Value" "10K")
    (instances
      (project "Old" (path "/{_ROOT}" (reference "R1") (unit 1)))
      (project "Foreign" (path "/{_FOREIGN}" (reference "Z9") (unit 1)))
    )
  )
)
'''.encode()


class SaveAsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "source"
        self.source.mkdir()
        self.pro = self.source / "Old.kicad_pro"
        self.sch = self.source / "Old.kicad_sch"
        self.pro.write_bytes(_JSON)
        self.sch.write_bytes(_SOURCE)
        self.destination = self.root / "destination"

    def hierarchy(self, filename: str = "sub/child.kicad_sch") -> Path:
        """Create explicit owned and foreign instance paths for a child file."""
        self.sch.write_bytes(
            _SOURCE.replace(
                b'(future "Old" "Old.kicad_sch")',
                f'''(future "Old" "Old.kicad_sch")
  (sheet (at 0 0) (size 1 1) (uuid "{_EDGE}")
    (property "Sheetname" "Child") (property "Sheetfile" "{filename}")
    (instances (project "Old" (path "/{_ROOT}" (page "2")))))'''.encode(),
            )
        )
        path = self.source / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            _SOURCE.replace(
                f'(uuid "{_ROOT}")'.encode(), f'(uuid "{_CHILD}")'.encode(), 1
            )
            .replace(_PLACED.encode(), _CHILD_SYMBOL.encode())
            .replace(b'"R1"', b'"R2"')
            .replace(f'(path "/{_ROOT}"'.encode(), f'(path "/{_ROOT}/{_EDGE}"'.encode())
        )
        return path


class ProjectSaveAsTests(SaveAsCase):
    def test_save_as_preserves_originals_scopes_metadata_and_rebinds_same_handles(
        self,
    ) -> None:
        project = Project.load(self.pro)
        schematic = project.schematic().files[0]
        placed = schematic.symbol("R1")
        placed.set_attribute("Value", "22K")
        original = {p: (p.read_bytes(), p.stat().st_ino) for p in (self.pro, self.sch)}
        expected_pro = _JSON.replace(
            b'"filename" : "Old.kicad_pro"', b'"filename" : "New.kicad_pro"'
        )
        expected_sch = _SOURCE.replace(b'"10K"', b'"22K"').replace(
            f'(project "Old" (path "/{_ROOT}"'.encode(),
            f'(project "New" (path "/{_ROOT}"'.encode(),
        )
        # Save-as runs no KiCad: its path variables come from the model.
        with patch(
            "subprocess.run", side_effect=AssertionError("save-as ran a command")
        ):
            project.save_as(self.destination, "New")
        self.assertEqual(
            {p: (p.read_bytes(), p.stat().st_ino) for p in original}, original
        )
        self.assertEqual(project.directory, self.destination)
        self.assertEqual(project.project_file, self.destination / "New.kicad_pro")
        self.assertEqual(project.schematic_file, self.destination / "New.kicad_sch")
        self.assertIs(project.schematic().files[0], schematic)
        self.assertIs(schematic.symbol("R1"), placed)
        self.assertEqual(schematic.path, project.schematic_file)
        self.assertEqual(placed.path, project.schematic_file)
        self.assertEqual(project.project_file.read_bytes(), expected_pro)
        self.assertEqual(schematic.to_bytes(), expected_sch)
        self.assertEqual(project.schematic_file.read_bytes(), expected_sch)
        self.assertFalse(project.is_modified)
        self.assertEqual(
            {p.name for p in self.destination.iterdir()},
            {"New.kicad_pro", "New.kicad_sch"},
        )

    def test_local_context_closure_preserves_raw_rows_libraries_rules_and_worksheets(
        self,
    ) -> None:
        from kicad_primitives.tables import LibraryTable, uri_to_path

        (self.source / "frames").mkdir()
        worksheet = self.source / "frames/form.kicad_wks"
        worksheet.write_bytes(b'(page_layout (setup) (tbtext "Old" (name "old")))')
        (self.source / "sim").mkdir()
        workbook = self.source / "sim/session.wbk"
        workbook.write_bytes(b"opaque workbook Old")
        (self.source / "assets").mkdir()
        library = self.source / "assets/Local.kicad_sym"
        library.write_bytes(
            b'(kicad_symbol_lib (version 20251024) (symbol "Old" (property "Note" "Old")))'
        )
        (self.source / "packages/Foot.pretty").mkdir(parents=True)
        footprint = self.source / "packages/Foot.pretty/Part.kicad_mod"
        footprint.write_bytes(
            b'(footprint "Old" (version 20260206) (property "note" "Old"))'
        )
        (self.source / "tables").mkdir()
        nested = self.source / "tables/sym-lib-table"
        nested_raw = (
            "(sym_lib_table (version 7)\r\n"
            f' (lib (name "Local") (type "KiCad") (uri {json.dumps(str(library))}) '
            '(options "") (descr "Old") (hidden) (disabled) (future (keep 001.00))))\r\n'
        ).encode()
        nested.write_bytes(nested_raw)
        (self.source / "sym-lib-table").write_bytes(
            b'(sym_lib_table (version 7) (lib (name "Bundle") (type "Table") '
            b'(uri "${KIPRJMOD}/tables/sym-lib-table") (options "") (descr "Old")))'
        )
        (self.source / "fp-lib-table").write_bytes(
            b'(fp_lib_table (version 7) (lib (name "Foot") (type "KiCad") '
            b'(uri "packages/Foot.pretty") (options "") (descr "Old")))'
        )
        (self.source / "design-block-lib-table").write_bytes(
            b"(design_block_lib_table (version 1))"
        )
        rule = self.source / "Old.kicad_dru"
        rule.write_bytes(
            b'(version 1)\n(rule "Old" (constraint clearance (min 0.2)))\n'
        )
        prl = self.source / "Old.kicad_prl"
        prl.write_bytes(b'{"meta":{"filename":"Old.kicad_prl"},"opaque":"Old"}')
        self.pro.write_text(
            json.dumps(
                {
                    "meta": {"filename": "Old.kicad_pro"},
                    "schematic": {
                        "page_layout_descr_file": str(worksheet),
                        "ngspice": {"workbook_filename": "${KIPRJMOD}/sim/session.wbk"},
                        "top_level_sheets": [
                            {"filename": "Old.kicad_sch", "uuid": _ROOT, "name": "Root"}
                        ],
                    },
                    "pcbnew": {
                        "page_layout_descr_file": "${KIPRJMOD}/frames/form.kicad_wks"
                    },
                    "opaque": "Old Old.kicad_pro",
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        original = {
            path: (path.read_bytes(), path.stat().st_ino)
            for path in self.source.rglob("*")
            if path.is_file()
        }
        project = Project.load(self.pro)
        project.save_as(self.destination, "New")
        self.assertEqual(
            {p: (p.read_bytes(), p.stat().st_ino) for p in original}, original
        )
        for path in (worksheet, workbook, library, footprint):
            self.assertEqual(
                (self.destination / path.relative_to(self.source)).read_bytes(),
                original[path][0],
            )
        self.assertEqual(
            (self.destination / "New.kicad_dru").read_bytes(), rule.read_bytes()
        )
        self.assertEqual(
            (self.destination / "New.kicad_prl").read_bytes(),
            prl.read_bytes().replace(b'"Old.kicad_prl"', b'"New.kicad_prl"'),
        )
        self.assertEqual(
            (self.destination / "tables/sym-lib-table").read_bytes(),
            nested_raw.replace(
                json.dumps(str(library)).encode(),
                b'"${KIPRJMOD}/assets/Local.kicad_sym"',
            ),
        )
        # The project rebinds to the copied tables, which resolve inside the
        # destination through the model, and by explicit level-0 values.
        self.assertEqual(project.symbol_table.path, self.destination / "sym-lib-table")
        self.assertEqual(
            project.symbol_libraries.entry("Local").resolved_path,
            self.destination / "assets/Local.kicad_sym",
        )
        self.assertEqual(
            project.footprint_libraries.entry("Foot").resolved_path,
            self.destination / "packages/Foot.pretty",
        )
        variables = {"KIPRJMOD": str(self.destination)}
        bundle = LibraryTable.load(self.destination / "sym-lib-table").entry("Bundle")
        nested = LibraryTable.load(uri_to_path(bundle.uri, variables))
        self.assertEqual(
            uri_to_path(nested.entry("Local").uri, variables),
            self.destination / "assets/Local.kicad_sym",
        )
        foot = LibraryTable.load(self.destination / "fp-lib-table").entry("Foot")
        self.assertEqual(
            uri_to_path(foot.uri, variables, base_directory=self.destination),
            self.destination / "packages/Foot.pretty",
        )
        data = json.loads(project.project_file.read_bytes())
        self.assertEqual(
            data["schematic"]["top_level_sheets"][0]["filename"], "New.kicad_sch"
        )
        self.assertEqual(
            data["schematic"]["page_layout_descr_file"], "frames/form.kicad_wks"
        )
        self.assertEqual(data["opaque"], "Old Old.kicad_pro")

    def test_readonly_original_tree_can_clone_without_permission_or_byte_changes(
        self,
    ) -> None:
        project = Project.load(self.pro)
        project.schematic().files[0].symbol("R1").set_attribute("Value", "22K")
        for path in (self.pro, self.sch):
            path.chmod(0o444)
        self.source.chmod(0o555)
        self.addCleanup(self.source.chmod, 0o755)
        project.save_as(self.destination, "New")
        self.assertEqual(self.pro.read_bytes(), _JSON)
        self.assertEqual(self.sch.read_bytes(), _SOURCE)
        self.assertEqual(stat.S_IMODE(self.source.stat().st_mode), 0o555)
        self.assertEqual(stat.S_IMODE(self.pro.stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE(self.sch.stat().st_mode), 0o444)
        self.assertIn(b'"22K"', project.schematic_file.read_bytes())

    def test_child_layout_foreign_groups_and_retained_child_handles_follow_rebind(
        self,
    ) -> None:
        child_path = self.hierarchy()
        project = Project.load(self.pro)
        root = project.schematic().files[0]
        child = project.schematic().file(child_path)
        placed = child.symbol("R2")
        root_raw, child_raw = root.to_bytes(), child.to_bytes()
        project.save_as(self.destination, "New")
        self.assertIs(
            project.schematic().file(self.destination / "sub/child.kicad_sch"), child
        )
        self.assertIs(child.symbol("R2"), placed)
        self.assertEqual(placed.path, self.destination / "sub/child.kicad_sch")
        self.assertEqual(
            root.to_bytes(), root_raw.replace(b'(project "Old"', b'(project "New"')
        )
        self.assertEqual(
            child.to_bytes(), child_raw.replace(b'(project "Old"', b'(project "New"')
        )
        self.assertIn(b'(project "Foreign"', child.to_bytes())
        self.assertEqual(child_path.read_bytes(), child_raw)
        self.assertEqual(self.sch.read_bytes(), root_raw)

    def test_missing_meta_members_and_bom_crlf_are_localized_not_whole_json_dumps(
        self,
    ) -> None:
        cases = (
            (b"{}", b'{"meta": {"filename": "New.kicad_pro"}}'),
            (
                b'{"meta":{},"opaque":"Old"}',
                b'{"meta":{"filename": "New.kicad_pro"},"opaque":"Old"}',
            ),
            (
                b"\xef\xbb\xbf" + _JSON,
                b"\xef\xbb\xbf"
                + _JSON.replace(b'"Old.kicad_pro"', b'"New.kicad_pro"', 1),
            ),
        )
        for index, (raw, expected) in enumerate(cases):
            with self.subTest(raw=raw):
                self.pro.write_bytes(raw)
                target = self.root / f"json-{index}"
                Project.load(self.pro).save_as(target, "New")
                self.assertEqual((target / "New.kicad_pro").read_bytes(), expected)
                self.assertEqual(self.pro.read_bytes(), raw)

    def test_ambiguous_known_json_members_or_additional_roots_fail_before_destination(
        self,
    ) -> None:
        (self.source / "Other.kicad_sch").write_bytes(
            (self.source / "Old.kicad_sch").read_bytes()
        )
        for raw in (
            b'{"meta":{"filename":"Old.kicad_pro","filename":"Other.kicad_pro"}}',
            b'{"meta":{},"meta":{}}',
            b'{"meta":{"filename":12}}',
            b'{"schematic":{"top_level_sheets":[{"filename":"Old.kicad_sch"},{"filename":"Other.kicad_sch"}]}}',
            b'{"schematic":{"top_level_sheets":[{"filename":"Other.kicad_sch"}]}}',
        ):
            with self.subTest(raw=raw):
                self.pro.write_bytes(raw)
                project = Project.load(self.pro)
                with self.assertRaises((ValueError, OSError)):
                    project.save_as(self.destination, "New")
                self.assertFalse(self.destination.exists())
                self.assertEqual(project.directory, self.source)
                self.assertEqual(self.pro.read_bytes(), raw)

    def test_root_child_filename_collision_is_rejected_before_any_destination(
        self,
    ) -> None:
        self.hierarchy("New.kicad_sch")
        project = Project.load(self.pro)
        with self.assertRaises((ValueError, OSError)):
            project.save_as(self.destination, "New")
        self.assertFalse(self.destination.exists())
        self.assertEqual(project.directory, self.source)

    def test_existing_destination_invalid_stem_and_overlap_never_publish(
        self,
    ) -> None:
        project = Project.load(self.pro)
        for name in (
            "",
            ".",
            "..",
            "bad/name",
            "bad\\name",
            "C:bad",
            "CON",
            "bad?",
            "New.kicad_pro",
        ):
            with self.subTest(name=name), self.assertRaises((ValueError, OSError)):
                project.save_as(self.destination, name)
            self.assertFalse(self.destination.exists())
        self.destination.mkdir()
        sentinel = self.destination / "keep"
        sentinel.write_bytes(b"foreign data")
        with self.assertRaises(FileExistsError):
            project.save_as(self.destination, "New")
        self.assertEqual(sentinel.read_bytes(), b"foreign data")
        nested = self.source / "nested-destination"
        with self.assertRaises(InvalidProjectError):
            project.save_as(nested, "New")
        self.assertFalse(nested.exists())

    def test_native_peer_lock_is_a_query_not_a_save_as_guard(self) -> None:
        project = Project.load(self.pro)
        project.lock_file.write_bytes(b"native peer")
        self.assertIsNotNone(project.lock_status()[project.project_file])
        project.save_as(self.destination, "New")
        self.assertTrue((self.destination / "New.kicad_sch").is_file())
        self.assertEqual(self.pro.read_bytes(), _JSON)
        self.assertEqual(
            (self.source / "~Old.kicad_pro.lck").read_bytes(), b"native peer"
        )

    def test_unknown_mixed_owned_and_foreign_group_does_not_partially_rename(
        self,
    ) -> None:
        raw = _SOURCE.replace(
            f'(path "/{_ROOT}" (reference "R1") (unit 1))'.encode(),
            f'(path "/{_ROOT}" (reference "R1") (unit 1)) (path "/{_FOREIGN}" (reference "X9") (unit 1))'.encode(),
        )
        self.sch.write_bytes(raw)
        with self.assertRaises(InvalidProjectError):
            Project.load(self.pro).save_as(self.destination, "New")
        self.assertEqual(self.sch.read_bytes(), raw)
        self.assertFalse(self.destination.exists())

    def test_sheet_project_and_board_changed_on_disk_are_written_from_the_models(
        self,
    ) -> None:
        # Level 1 makes no changed-on-disk check (#103): the models win.
        child = self.hierarchy()
        board = self.source / "Old.kicad_pcb"
        board.write_bytes(b"(kicad_pcb (version 20260206) (generator pcbnew))\n")
        project = Project.load(self.pro)
        root, sub = project.schematic().files
        root.symbol("R1").set_attribute("Value", "22K")
        expected_child = sub.to_bytes()
        self.sch.write_bytes(_SOURCE.replace(b'"10K"', b'"1M"'))
        child.write_bytes(child.read_bytes() + b"\n")
        self.pro.write_bytes(_JSON.replace(b'"version": 1', b'"version": 2'))
        board.write_bytes(b"(kicad_pcb (version 20260206) (generator other))\n")
        project.save_as(self.destination, "New")
        self.assertIn(b'"22K"', (self.destination / "New.kicad_sch").read_bytes())
        self.assertEqual(
            (self.destination / "sub/child.kicad_sch").read_bytes(),
            expected_child.replace(b'(project "Old"', b'(project "New"'),
        )
        self.assertIn(
            b'"version": 1', (self.destination / "New.kicad_pro").read_bytes()
        )
        self.assertIn(b"pcbnew", (self.destination / "New.kicad_pcb").read_bytes())
        self.assertEqual(project.directory, self.destination)

    def test_a_board_removed_on_disk_since_load_is_written_from_its_bytes(
        self,
    ) -> None:
        board = self.source / "Old.kicad_pcb"
        raw = b"(kicad_pcb (version 20260206) (generator pcbnew))\n"
        board.write_bytes(raw)
        project = Project.load(self.pro)
        board.unlink()
        project.save_as(self.destination, "New")
        self.assertEqual((self.destination / "New.kicad_pcb").read_bytes(), raw)
        self.assertEqual(project.pcb_file, self.destination / "New.kicad_pcb")

    def test_late_io_failure_retains_original_identity_pending_edits_and_partial_destination(
        self,
    ) -> None:
        project = Project.load(self.pro)
        schematic = project.schematic().files[0]
        placed = schematic.symbol("R1")
        placed.set_attribute("Value", "22K")
        real_link = os.link

        def fail_profile(source: Path, target: Path) -> None:
            if target == self.destination / "New.kicad_pro":
                (self.destination / "foreign-note").write_bytes(b"do not remove")
                raise OSError("destination profile failed")
            real_link(source, target)

        with (
            patch("kicad_primitives._symbol_persist.os.link", side_effect=fail_profile),
            self.assertRaises(OSError),
        ):
            project.save_as(self.destination, "New")
        self.assertEqual(project.directory, self.source)
        self.assertIs(project.schematic().files[0], schematic)
        self.assertEqual(placed.path, self.sch)
        self.assertTrue(project.is_modified)
        self.assertEqual(self.pro.read_bytes(), _JSON)
        self.assertEqual(self.sch.read_bytes(), _SOURCE)
        self.assertEqual(
            (self.destination / "foreign-note").read_bytes(), b"do not remove"
        )

    def test_destination_output_replaced_during_publication_cannot_rebind_root(
        self,
    ) -> None:
        project = Project.load(self.pro)
        schematic = project.schematic().files[0]
        schematic.symbol("R1").set_attribute("Value", "22K")
        real_link = os.link
        changed = False

        def replace_destination_after_zip(source: Path, target: Path) -> None:
            nonlocal changed
            real_link(source, target)
            if target.name == "New.kicad_pro" and not changed:
                changed = True
                output = self.destination / "New.kicad_sch"
                moved = self.destination / ".foreign-moved.kicad_sch"
                output.rename(moved)
                output.symlink_to(moved)

        with (
            patch(
                "kicad_primitives._symbol_persist.os.link",
                side_effect=replace_destination_after_zip,
            ),
            self.assertRaises((ValueError, OSError)),
        ):
            project.save_as(self.destination, "New")
        self.assertTrue(changed)
        self.assertEqual(project.directory, self.source)
        self.assertIs(project.schematic().files[0], schematic)
        self.assertTrue(project.is_modified)
        self.assertEqual(self.sch.read_bytes(), _SOURCE)
        self.assertTrue((self.destination / ".foreign-moved.kicad_sch").is_file())


class SaveAsTableModelTests(SaveAsCase):
    """The project tables are owned documents (owner, #93; ADR 0011 D8).

    Save-as writes their pending content into the copy with the URI rewrite,
    copies from disk only what has no loaded model, and rebinds the project
    to models of the copied tables, also inside a root.
    """

    def library(self, relative: str) -> Path:
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'(kicad_symbol_lib (version 20251024) (symbol "A"))')
        return path

    def test_pending_project_table_rows_are_written_into_the_copy(self) -> None:
        self.library("libs/Mine.kicad_sym")
        project = Project.load(self.pro)
        self.assertFalse((self.source / "sym-lib-table").exists())
        old_table = project.symbol_table
        library = project.symbol_libraries.load(self.source / "libs/Mine.kicad_sym")
        entry = project.symbol_libraries.add(library, table=old_table)
        self.assertEqual(entry.uri, "${KIPRJMOD}/libs/Mine.kicad_sym")
        project.save_as(self.destination, "New")
        self.assertFalse((self.source / "sym-lib-table").exists())  # not saved
        copied = self.destination / "sym-lib-table"
        self.assertEqual(copied.read_bytes(), old_table.to_bytes())
        self.assertTrue((self.destination / "libs/Mine.kicad_sym").is_file())
        self.assertFalse((self.destination / "fp-lib-table").exists())
        self.assertIsNot(project.symbol_table, old_table)
        self.assertEqual(project.symbol_table.path, copied)
        self.assertFalse(project.symbol_table.is_modified)
        self.assertEqual(
            project.symbol_libraries.entry("Mine").resolved_path,
            self.destination / "libs/Mine.kicad_sym",
        )
        # The old model still models the original location; it left the project.
        self.assertEqual(old_table.path, self.source / "sym-lib-table")

    def test_a_pending_project_local_nested_table_is_written_from_its_model(
        self,
    ) -> None:
        self.library("libs/Mine.kicad_sym")
        self.library("libs/More.kicad_sym")
        nested = self.source / "tables/sym-lib-table"
        nested.parent.mkdir()
        nested.write_text(
            '(sym_lib_table (version 7) (lib (name "Mine") (type "KiCad")'
            ' (uri "${KIPRJMOD}/libs/Mine.kicad_sym") (options "") (descr "")))\n',
            encoding="utf-8",
        )
        (self.source / "sym-lib-table").write_text(
            '(sym_lib_table (version 7) (lib (name "Bundle") (type "Table")'
            ' (uri "${KIPRJMOD}/tables/sym-lib-table") (options "") (descr "")))\n',
            encoding="utf-8",
        )
        project = Project.load(self.pro)
        before = nested.read_bytes()
        # The nested table loads on first use; listing the tables uses it.
        primary, model = project.symbol_tables
        self.assertIs(primary, project.symbol_table)
        self.assertEqual(model.path, nested)
        model.add_entry("More", str(self.source / "libs/More.kicad_sym"))
        project.save_as(self.destination, "New")
        self.assertEqual(nested.read_bytes(), before)
        written = (self.destination / "tables/sym-lib-table").read_text("utf-8")
        self.assertIn('"${KIPRJMOD}/libs/More.kicad_sym"', written)
        self.assertEqual(
            project.symbol_libraries.entry("More").resolved_path,
            self.destination / "libs/More.kicad_sym",
        )

    def test_a_table_changed_on_disk_since_load_is_written_from_its_model(
        self,
    ) -> None:
        # Level 1 makes no changed-on-disk check (#103); KiCad makes none.
        table = self.source / "sym-lib-table"
        table.write_text("(sym_lib_table (version 7))\n", encoding="utf-8")
        project = Project.load(self.pro)
        loaded = project.symbol_table.to_bytes()
        table.write_text("(sym_lib_table (version 7)) \n", encoding="utf-8")
        project.save_as(self.destination, "New")
        self.assertEqual((self.destination / "sym-lib-table").read_bytes(), loaded)
        self.assertEqual(project.directory, self.destination)

    def test_an_unknown_variable_uri_is_external_and_kept_unchanged(self) -> None:
        # A rootless project defines no KICAD_USER_LIB: "not local" (#103).
        raw = (
            b'(sym_lib_table (version 7)\n  (lib (name "User") (type "KiCad")'
            b' (uri "${KICAD_USER_LIB}/User.kicad_sym") (options "") (descr ""))\n'
            b'  (lib (name "More") (type "Table")'
            b' (uri "${KICAD_USER_LIB}/sym-lib-table") (options "") (descr "")))\n'
        )
        (self.source / "sym-lib-table").write_bytes(raw)
        project = Project.load(self.pro)
        project.save_as(self.destination, "New")
        self.assertEqual((self.destination / "sym-lib-table").read_bytes(), raw)
        self.assertEqual(
            {p.name for p in self.destination.iterdir()},
            {"New.kicad_pro", "New.kicad_sch", "sym-lib-table"},
        )

    def test_a_project_in_a_root_moves_its_layer_to_the_copy(self) -> None:
        config = self.root / "config"
        config.mkdir()
        global_table = LibraryTable.empty(config / "sym-lib-table", "symbol")
        root = KiCad.begin(
            Settings.empty(config / "kicad_common.json"),
            global_table,
            LibraryTable.empty(config / "fp-lib-table", "footprint"),
            environment={"KIPRJMOD": "/inherited"},
            base_directory=self.root,
        )
        project = root.load_project(self.pro)
        old_table = project.symbol_table
        self.assertEqual(root.path_variables["KIPRJMOD"], str(self.source))
        project.save_as(self.destination, "New")
        self.assertIs(root.project, project)
        self.assertEqual(root.path_variables["KIPRJMOD"], str(self.destination))
        self.assertEqual(root.base_directory, self.destination)
        self.assertEqual(root.scope_of(project.symbol_table), "project")
        self.assertIsNone(root.scope_of(old_table))
        self.assertEqual(root.scope_of(global_table), "global")
        self.assertEqual(root.symbol_tables, (global_table, project.symbol_table))
