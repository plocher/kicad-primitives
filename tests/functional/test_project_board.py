"""The board joins the project at level 1 (#34, ADR 0010 D4)."""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.pcbs import Board, InvalidBoardError
from kicad_primitives.projects import Project

FIXTURE = Path(__file__).parents[1] / "fixtures" / "pcbs" / "minimal"

_ROOT = "00000000-0000-4000-8000-000000000001"
_PLACED = "00000000-0000-4000-8000-000000000002"
_SCH = f"""(kicad_sch (version 20260306) (generator eeschema) (uuid "{_ROOT}")
  (symbol (lib_id "Device:R") (at 50 50 0) (uuid "{_PLACED}")
    (property "Reference" "R1") (property "Value" "10K")
    (instances (project "Old" (path "/{_ROOT}" (reference "R1") (unit 1))))
  )
)
"""
_PCB = f"""(kicad_pcb (version 20260206) (generator "pcbnew") (generator_version "10.0")
  (footprint "Device:R" (layer "F.Cu") (at 1 2)
    (property "Reference" "R1") (property "Value" "10K")
    (path "/{_ROOT}/{_PLACED}") (sheetname "/") (sheetfile "Old.kicad_sch"))
)
"""


class ProjectBoardTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

    def copy_fixture(self) -> Path:
        directory = self.base / "minimal"
        shutil.copytree(FIXTURE, directory)
        return directory

    def test_load_joins_the_board_model(self) -> None:
        directory = self.copy_fixture()
        project = Project.load(directory)
        board = project.board
        assert board is not None
        self.assertIsInstance(board, Board)
        self.assertEqual(board.path, directory / "minimal.kicad_pcb")
        self.assertEqual(project.pcb_file, board.path)
        self.assertEqual([fp.reference for fp in board.footprints], ["R1", "J1"])
        self.assertIsNot(Project.load(directory).board, board)  # a new model

    def test_a_project_without_a_board_has_none(self) -> None:
        directory = self.copy_fixture()
        (directory / "minimal.kicad_pcb").unlink()
        project = Project.load(directory)
        self.assertIsNone(project.board)
        self.assertIsNone(project.pcb_file)

    def test_an_invalid_board_fails_the_load(self) -> None:
        directory = self.copy_fixture()
        (directory / "minimal.kicad_pcb").write_text("(kicad_pcb", encoding="utf-8")
        with self.assertRaises(InvalidBoardError):
            Project.load(directory)

    def test_save_as_rebinds_the_same_board_model(self) -> None:
        source = self.base / "source"
        source.mkdir()
        (source / "Old.kicad_pro").write_text('{"meta": {"filename": "Old.kicad_pro"}}')
        (source / "Old.kicad_sch").write_text(_SCH, encoding="utf-8")
        (source / "Old.kicad_pcb").write_text(_PCB, encoding="utf-8")
        project = Project.load(source)
        board = project.board
        assert board is not None
        destination = self.base / "destination"
        project.save_as(destination, "New")
        self.assertIs(project.board, board)
        self.assertEqual(board.path, destination / "New.kicad_pcb")
        self.assertEqual(board.to_bytes(), board.path.read_bytes())
        self.assertEqual(board.footprints[0].sheetfile, "New.kicad_sch")
        self.assertFalse(board.changed_on_disk())
        self.assertEqual((source / "Old.kicad_pcb").read_text(encoding="utf-8"), _PCB)


if __name__ == "__main__":
    unittest.main()
