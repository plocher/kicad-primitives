"""SheetFile level-0 model: load, modify, validate, save, and revert; no close.

ADR 0011 D1 and D6, as amended by ADR 0010. A sheet file is one ``.kicad_sch``
file. Its save writes only that file, checks nothing, runs no KiCad, and checks
no lock. ``changed_on_disk()`` is the separate check. Its revert reloads from
disk while the fingerprint still matches.
"""

import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.projects import Project
from kicad_primitives.schematics import (
    InvalidSchematicError,
    SchematicConflictError,
    SheetFile,
    UnsupportedSchematicOperationError,
)
from tests.functional.test_schematic_editing import SOURCE

EDITED = SOURCE.replace(b'"10K"', b'"22K"')


class SheetFileLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()
        self.path = self.directory / "board.kicad_sch"
        self.path.write_bytes(SOURCE)

    def test_load_reads_one_file_outside_a_project(self) -> None:
        sheet = SheetFile.load(self.path)
        self.assertEqual(sheet.path, self.path)
        self.assertEqual(sheet.symbol("R1").value, "10K")
        self.assertFalse(sheet.is_modified)
        for bad in (self.directory / "missing.kicad_sch", self.directory / "x.txt"):
            with self.subTest(bad=bad), self.assertRaises(InvalidSchematicError):
                if bad.suffix == ".txt":
                    bad.write_text("(kicad_sch)")
                SheetFile.load(bad)

    def test_save_writes_the_model_and_keeps_mode(self) -> None:
        self.path.chmod(0o640)
        sheet = SheetFile.load(self.path)
        sheet.save()  # Every save writes; an unchanged model keeps the bytes.
        self.assertEqual(self.path.read_bytes(), SOURCE)
        sheet.symbol("R1").set_attribute("Value", "22K")
        self.assertTrue(sheet.is_modified)
        self.assertEqual(self.path.read_bytes(), SOURCE)
        sheet.save()
        self.assertEqual(self.path.read_bytes(), EDITED)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        self.assertFalse(sheet.is_modified)

    def test_bare_save_writes_over_an_external_change(self) -> None:
        sheet = SheetFile.load(self.path)
        sheet.symbol("R1").set_attribute("Value", "22K")
        self.assertFalse(sheet.changed_on_disk())
        foreign = SOURCE + b"\n"
        self.path.write_bytes(foreign)
        self.assertTrue(sheet.changed_on_disk())
        sheet.save()
        self.assertEqual(self.path.read_bytes(), EDITED)
        self.assertFalse(sheet.is_modified)
        self.assertFalse(sheet.changed_on_disk())
        self.path.unlink()
        self.assertTrue(sheet.changed_on_disk())
        sheet.save()  # A deleted file is written again, even when unchanged.
        self.assertEqual(self.path.read_bytes(), EDITED)

    def test_validate_rejects_read_only_formats_without_writing(self) -> None:
        SheetFile.load(self.path).validate()
        old = SOURCE.replace(b"20260306", b"20250114")
        self.path.write_bytes(old)
        sheet = SheetFile.load(self.path)
        with self.assertRaises(UnsupportedSchematicOperationError):
            sheet.validate()
        self.assertEqual(self.path.read_bytes(), old)

    def test_revert_reloads_from_disk_and_stales_old_handles(self) -> None:
        sheet = SheetFile.load(self.path)
        old = sheet.symbol("R1")
        old.set_attribute("Value", "22K")
        sheet.revert()
        self.assertFalse(sheet.is_modified)
        self.assertEqual(sheet.to_bytes(), SOURCE)
        with self.assertRaises(UnsupportedSchematicOperationError):
            old.set_attribute("Value", "33K")
        fresh = sheet.symbol("R1")
        self.assertIsNot(fresh, old)
        fresh.set_attribute("Value", "33K")
        self.assertTrue(sheet.is_modified)
        self.assertEqual(self.path.read_bytes(), SOURCE)

    def test_revert_refuses_a_changed_or_missing_file(self) -> None:
        sheet = SheetFile.load(self.path)
        sheet.symbol("R1").set_attribute("Value", "22K")
        self.path.write_bytes(SOURCE + b"\n")
        with self.assertRaises(SchematicConflictError):
            sheet.revert()
        self.assertTrue(sheet.is_modified)
        self.assertEqual(sheet.symbol("R1").value, "22K")
        self.path.unlink()
        with self.assertRaises(SchematicConflictError):
            sheet.revert()

    def test_each_load_is_a_new_independent_model_with_no_close(self) -> None:
        first = SheetFile.load(self.path)
        second = SheetFile.load(self.path)
        self.assertIsNot(first, second)
        first.symbol("R1").set_attribute("Value", "22K")
        self.assertEqual(second.symbol("R1").value, "10K")
        self.assertFalse(second.is_modified)
        for name in ("close", "discard", "is_closed", "__enter__", "__exit__"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(first, name))


class ProjectOwnedSheetFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()
        (self.directory / "board.kicad_pro").write_text("{}", encoding="utf-8")
        self.root = self.directory / "board.kicad_sch"
        self.root.write_bytes(
            SOURCE.replace(
                b"(generator eeschema)",
                b'(generator eeschema) (sheet (at 0 0) (size 1 1) (property "Sheetfile" "child.kicad_sch"))',
            )
        )
        self.child = self.directory / "child.kicad_sch"
        self.child.write_bytes(SOURCE.replace(b"R1", b"R2"))

    def test_owned_sheet_file_save_writes_only_itself(self) -> None:
        project = Project.load(self.directory)
        root, child = project.schematic().files
        root_before = root.to_bytes()
        root.symbol("R1").set_attribute("Value", "22K")
        child.symbol("R2").set_attribute("Value", "33K")
        child.save()
        self.assertEqual(self.root.read_bytes(), root_before)
        self.assertIn(b'"33K"', self.child.read_bytes())
        self.assertTrue(root.is_modified)
        self.assertFalse(child.is_modified)

    def test_owned_sheet_file_has_no_project_lifecycle(self) -> None:
        # A project has no close (ADR 0010 D6), so a sheet file that it
        # joined works on its own after the project is dropped.
        project = Project.load(self.directory)
        root = project.schematic().files[0]
        self.assertFalse(hasattr(root, "close"))
        del project
        root.symbol("R1").set_attribute("Value", "22K")
        root.save()
        self.assertIn(b'"22K"', self.root.read_bytes())


if __name__ == "__main__":
    unittest.main()
