"""Project save and schematic revert through public artifact seams (ADR 0010).

``project.save()`` saves the project's documents (the whole schematic) and
nothing else: it runs no KiCad, writes no backup, and checks no lock. A
project model has no discard, ``on_close``, or ``with`` (ADR 0010 D6); its
``open`` and ``close`` are the project lock only.
"""

import errno
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.projects import Project
from kicad_primitives.schematics import (
    SchematicConflictError,
    SchematicSaveError,
    UnsupportedSchematicOperationError,
)
from tests.functional.test_schematic_editing import SOURCE

EDITED = SOURCE.replace(b'"10K"', b'"22K"')


class ProjectCase(unittest.TestCase):
    """Disposable one-sheet project; hierarchy() adds a child sheet file."""

    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.pro = self.root / "board.kicad_pro"
        self.pro.write_bytes(b'{"meta":{"filename":"board.kicad_pro"},"opaque":1}')
        self.sch = self.root / "board.kicad_sch"
        self.sch.write_bytes(SOURCE)

    def hierarchy(self) -> tuple[Project, Path]:
        """Create a root with one child sheet file in a subdirectory."""
        self.sch.write_bytes(
            SOURCE.replace(
                b"(generator eeschema)",
                b'(generator eeschema) (sheet (at 0 0) (size 1 1) (property "Sheetfile" "sub/child.kicad_sch"))',
            )
        )
        child = self.root / "sub/child.kicad_sch"
        child.parent.mkdir()
        child.write_bytes(SOURCE.replace(b"R1", b"R2").replace(b"uuid-r1", b"uuid-r2"))
        return Project.load(self.pro), child

    def snapshot(self) -> dict[Path, tuple[bytes, int, int]]:
        return {
            path: (path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns)
            for path in self.root.rglob("*")
            if path.is_file()
        }


class ProjectLifecycleTests(ProjectCase):
    def test_load_and_read_write_nothing_and_the_model_has_no_close(self) -> None:
        before = self.snapshot()
        project = Project.load(self.pro)
        project.schematic().files[0].symbol("R1").attribute("Value")
        self.assertEqual(self.snapshot(), before)
        for name in ("discard", "is_closed", "on_close"):
            self.assertFalse(hasattr(project, name), name)
        self.assertFalse(hasattr(project, "__enter__"))
        # open and close are the project lock (#94): they keep the model's
        # edits and write no project file.
        project.schematic().files[0].symbol("R1").set_attribute("Value", "22K")
        project.open()
        project.close()
        self.assertTrue(project.is_modified)
        self.assertEqual(self.snapshot(), before)
        from kicad_primitives import projects

        for name in ("ProjectLifecycleError", "ProjectUnsavedError", "OnClose"):
            self.assertFalse(hasattr(projects, name), name)

    def test_a_dropped_project_loses_its_edits_and_writes_nothing(self) -> None:
        before = self.snapshot()
        project = Project.load(self.pro)
        project.schematic().files[0].symbol("R1").set_attribute("Value", "22K")
        del project
        self.assertEqual(self.snapshot(), before)
        again = Project.load(self.pro)
        self.assertEqual(again.schematic().files[0].symbol("R1").value, "10K")

    def test_clean_save_writes_the_same_bytes(self) -> None:
        before = {path: data[0] for path, data in self.snapshot().items()}
        project = Project.load(self.pro)
        project.schematic()
        project.save()  # Like KiCad: every sheet file is written.
        self.assertEqual(
            {path: data[0] for path, data in self.snapshot().items()}, before
        )

    def test_save_writes_every_sheet_file_and_nothing_else(self) -> None:
        project, child = self.hierarchy()
        (self.root / "~board.kicad_pro.lck").write_bytes(b"peer lock")
        pro_before = (self.pro.read_bytes(), self.pro.stat().st_ino)
        root_file, _child_file = project.schematic().files
        child_before = child.read_bytes()
        child_inode = child.stat().st_ino
        root_file.symbol("R1").set_attribute("Value", "22K")
        with patch(
            "subprocess.run", side_effect=AssertionError("save executed a command")
        ):
            project.save()
        self.assertIn(b'"22K"', self.sch.read_bytes())
        # An unchanged sheet file is written too, with the same bytes.
        self.assertEqual(child.read_bytes(), child_before)
        self.assertNotEqual(child.stat().st_ino, child_inode)
        self.assertEqual((self.pro.read_bytes(), self.pro.stat().st_ino), pro_before)
        self.assertFalse(project.is_modified)
        self.assertFalse((self.root / "board-backups").exists())
        self.assertEqual(
            (self.root / "~board.kicad_pro.lck").read_bytes(), b"peer lock"
        )

    def test_save_writes_the_edit_and_a_failed_save_keeps_it(self) -> None:
        project = Project.load(self.pro)
        sheet = project.schematic().files[0]
        sheet.symbol("R1").set_attribute("Value", "22K")
        with (
            patch(
                "kicad_primitives._symbol_persist.os.replace",
                side_effect=OSError(errno.ENOSPC, "disk full"),
            ),
            self.assertRaises(SchematicSaveError) as caught,
        ):
            project.save()
        self.assertEqual(
            [(r.path, r.status) for r in caught.exception.results],
            [(self.sch, "failed")],
        )
        self.assertTrue(project.is_modified)
        self.assertEqual(self.sch.read_bytes(), SOURCE)
        project.save()
        self.assertFalse(project.is_modified)
        self.assertEqual(self.sch.read_bytes(), EDITED)

    def test_partial_failure_saves_what_it_can_and_a_later_save_finishes(
        self,
    ) -> None:
        project, child_path = self.hierarchy()
        root_file, child_file = project.schematic().files
        root_file.symbol("R1").set_attribute("Value", "22K")
        child_file.symbol("R2").set_attribute("Value", "33K")
        child_original = child_path.read_bytes()
        real_replace = os.replace

        def denied(source: Path, target: Path) -> None:
            if Path(target) == child_path:
                raise PermissionError(errno.EACCES, "denied")
            real_replace(source, target)

        with (
            patch("kicad_primitives._symbol_persist.os.replace", side_effect=denied),
            self.assertRaises(SchematicSaveError) as caught,
        ):
            project.save()
        statuses = {r.path: r.status for r in caught.exception.results}
        self.assertEqual(statuses, {child_path: "failed", self.sch: "written"})
        self.assertFalse(root_file.is_modified)
        self.assertTrue(child_file.is_modified)
        self.assertEqual(child_path.read_bytes(), child_original)
        project.save()
        self.assertFalse(project.is_modified)
        self.assertIn(b'"33K"', child_path.read_bytes())


class SchematicRevertTests(ProjectCase):
    def test_revert_reloads_every_sheet_file_and_keeps_identity(self) -> None:
        project, child = self.hierarchy()
        schematic = project.schematic()
        root_file, child_file = schematic.files
        old = child_file.symbol("R2")
        root_file.symbol("R1").set_attribute("Value", "22K")
        old.set_attribute("Value", "33K")
        schematic.revert()
        self.assertIs(project.schematic(), schematic)
        self.assertEqual(schematic.files, (root_file, child_file))
        self.assertFalse(schematic.is_modified)
        self.assertEqual(child_file.to_bytes(), child.read_bytes())
        with self.assertRaises(UnsupportedSchematicOperationError):
            old.set_attribute("Value", "44K")
        child_file.symbol("R2").set_attribute("Value", "44K")
        self.assertTrue(schematic.is_modified)

    def test_revert_refuses_any_changed_file_and_changes_nothing(self) -> None:
        project, child = self.hierarchy()
        schematic = project.schematic()
        root_file, _child_file = schematic.files
        root_file.symbol("R1").set_attribute("Value", "22K")
        child.write_bytes(child.read_bytes() + b"\n")
        with self.assertRaises(SchematicConflictError):
            schematic.revert()
        self.assertTrue(root_file.is_modified)
        self.assertEqual(root_file.symbol("R1").value, "22K")

    def test_revert_walks_the_trees_again(self) -> None:
        project, _child = self.hierarchy()
        schematic = project.schematic()
        self.assertEqual(len(schematic.files), 2)
        # Another tool saved a root without the child sheet; revert after a
        # save of ours picks up the disk state we wrote, then the new tree.
        root_file = schematic.files[0]
        flat = SOURCE
        self.sch.write_bytes(flat)
        root_file._mark_saved(flat)  # Pretend our last save wrote this.
        schematic.revert()
        self.assertEqual(schematic.files, (root_file,))
        self.assertEqual(root_file.sheet_symbols, ())


if __name__ == "__main__":
    unittest.main()
