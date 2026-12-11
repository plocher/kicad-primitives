"""Level-1 project model: begin, load, and the add to a root (ADR 0010 D4, #93).

- ``Project.begin`` joins loaded parts and loads no files.
- ``Project.load(ref)`` loads the parts and calls ``begin``.
- Before ``root.add(project)`` a project resolves only its own tables; after
  it, the project tables go over the global tables, and the root and the
  project return the same library objects.
- A root holds one project; two projects at once are two roots.
- The worked example of ADR 0010 D4 runs both ways.
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.kicad import KiCad
from kicad_primitives.pcbs import Board
from kicad_primitives.projects import InvalidProjectError, Project, ProjectFile
from kicad_primitives.schematics import (
    InvalidSchematicError,
    SheetFile,
    UnsupportedSchematicOperationError,
)
from kicad_primitives.settings import Settings
from kicad_primitives.tables import LibraryTable, MissingLibraryError

SYMBOLS = b'(kicad_symbol_lib (version 20251024) (symbol "R"))'
ROW = '  (lib (name "{0}") (type "KiCad") (uri "{1}") (options "") (descr ""))\n'


def _sheet(*children: str) -> str:
    boxes = "".join(
        f' (sheet (at {i} 0) (size 1 1) (property "Sheetname" "S{i}")'
        f' (property "Sheetfile" "{child}"))'
        for i, child in enumerate(children)
    )
    return f"(kicad_sch (version 20260306){boxes})"


class WorkedExampleCase(unittest.TestCase):
    """A config directory, a global library, and one project, on disk."""

    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.config = self.base / "kicad" / "10.0"
        self.config.mkdir(parents=True)
        self.libs = self.base / "libs"
        self.libs.mkdir()
        (self.libs / "Device.kicad_sym").write_bytes(SYMBOLS)
        (self.config / "kicad_common.json").write_text(
            json.dumps({"environment": {"vars": {"LIBS": str(self.libs)}}}),
            encoding="utf-8",
        )
        (self.config / "sym-lib-table").write_text(
            "(sym_lib_table (version 7)\n"
            + ROW.format("Device", "${LIBS}/Device.kicad_sym")
            + ")\n",
            encoding="utf-8",
        )
        (self.config / "fp-lib-table").write_text(
            "(fp_lib_table (version 7))\n", encoding="utf-8"
        )
        self.project_dir = self.base / "boards" / "SPCoast"
        (self.project_dir / "sub").mkdir(parents=True)
        (self.project_dir / "SPCoast.kicad_pro").write_text(
            json.dumps(
                {
                    "schematic": {
                        "top_level_sheets": [
                            {"filename": "SPCoast.kicad_sch", "name": "SPCoast"}
                        ]
                    },
                    "text_variables": {"REV": "B"},
                }
            ),
            encoding="utf-8",
        )
        # Two sheet symbols use one child file: it is one sheet file.
        (self.project_dir / "SPCoast.kicad_sch").write_text(
            _sheet("sub/child.kicad_sch", "sub/child.kicad_sch"), encoding="utf-8"
        )
        (self.project_dir / "sub/child.kicad_sch").write_text(
            _sheet(), encoding="utf-8"
        )
        (self.project_dir / "Local.kicad_sym").write_bytes(SYMBOLS)
        (self.project_dir / "sym-lib-table").write_text(
            "(sym_lib_table (version 7)\n"
            + ROW.format("Local", "${KIPRJMOD}/Local.kicad_sym")
            + ")\n",
            encoding="utf-8",
        )
        (self.project_dir / "fp-lib-table").write_text(
            "(fp_lib_table (version 7))\n", encoding="utf-8"
        )

    def root(self) -> KiCad:
        return KiCad.begin(
            Settings.load(self.config / "kicad_common.json"),
            LibraryTable.load(self.config / "sym-lib-table"),
            LibraryTable.load(self.config / "fp-lib-table"),
            environment={},
            base_directory=self.base,
        )


class WorkedExampleTests(WorkedExampleCase):
    def test_level0_loads_then_begin_and_add(self) -> None:
        # ADR 0010 D4, written out with the names that exist.
        config_dir = self.config
        settings = Settings.load(config_dir / "kicad_common.json")
        global_syms = LibraryTable.load(config_dir / "sym-lib-table")
        global_fps = LibraryTable.load(config_dir / "fp-lib-table")

        project_dir = self.project_dir
        project_file = ProjectFile.load(project_dir / "SPCoast.kicad_pro")
        project_syms = LibraryTable.load(project_dir / "sym-lib-table")
        project_fps = LibraryTable.load(project_dir / "fp-lib-table")

        sheets: dict[Path, SheetFile] = {}
        todo = [project_dir / name for name in project_file.top_level_sheets]
        while todo:
            path = todo.pop()
            if path not in sheets:  # a file used twice loads once
                sheets[path] = SheetFile.load(path)
                todo += [path.parent / s.filename for s in sheets[path].sheet_symbols]

        # Level 1: join. These calls load no files.
        with patch("pathlib.Path.read_bytes", side_effect=AssertionError("load")):
            root = KiCad.begin(settings, global_syms, global_fps, environment={})
            project = Project.begin(
                project_file, sheets.values(), project_syms, project_fps
            )
            root.add(project)  # project tables now go over the global ones

        lib = project.symbol_libraries["Device"]  # loads here, on first use
        self.assertEqual(lib.path, self.libs / "Device.kicad_sym")
        self.assertIs(root.symbol_libraries["Device"], lib)
        self.assertIs(root.project, project)
        self.assertEqual(root.scope_of(project_syms), "project")
        self.assertEqual(len(project.schematic().files), 2)

    def test_the_convenience_gives_the_same_result(self) -> None:
        explicit = self.root()
        explicit.add(Project.load(self.project_dir))
        with patch.dict(os.environ, {}, clear=True):
            root = KiCad.load(self.config)
            project = root.load_project(self.project_dir)
        self.assertIs(root.project, project)
        self.assertEqual(
            project.symbol_libraries.nicknames,
            explicit.symbol_libraries.nicknames,
        )
        self.assertEqual(project.symbol_libraries.nicknames, ("Device", "Local"))
        for nickname in ("Device", "Local"):
            self.assertEqual(
                project.symbol_libraries[nickname].path,
                explicit.symbol_libraries[nickname].path,
            )
        self.assertIs(project.symbol_libraries["Local"], root.symbol_libraries["Local"])


class ProjectLoadTests(WorkedExampleCase):
    def test_two_loads_are_two_models_and_parts_are_single_inside_one(
        self,
    ) -> None:
        first = Project.load(self.project_dir)
        second = Project.load(self.project_dir / "SPCoast.kicad_sch")
        self.assertIsNot(first, second)
        self.assertIsNot(first.schematic().files[0], second.schematic().files[0])
        self.assertIsNot(first.symbol_table, second.symbol_table)
        root_file, child = first.schematic().files
        self.assertEqual(len(root_file.sheet_symbols), 2)  # one file, used twice
        self.assertIs(first.schematic().file(child.path), child)
        local = first.symbol_libraries["Local"]
        self.assertIs(first.symbol_libraries["Local"], local)
        self.assertIs(first.symbol_libraries.load(local.path), local)
        self.assertIsNot(second.symbol_libraries["Local"], local)

    def test_load_reads_the_parts_and_absent_tables_are_empty_models(self) -> None:
        (self.project_dir / "sym-lib-table").unlink()
        (self.project_dir / "fp-lib-table").unlink()
        (self.project_dir / "SPCoast.kicad_pcb").write_text(
            "(kicad_pcb (version 20260206))"
        )
        project = Project.load(self.project_dir)
        self.assertEqual(project.symbol_table.entries, ())
        self.assertEqual(project.symbol_table.path, self.project_dir / "sym-lib-table")
        self.assertEqual(project.footprint_table.library_type, "footprint")
        self.assertEqual(project.pcb_file, self.project_dir / "SPCoast.kicad_pcb")
        self.assertFalse((self.project_dir / "sym-lib-table").exists())
        self.assertEqual(dict(project.text_variables), {"REV": "B"})

    def test_load_refuses_a_cycle_and_a_sheetfile_variable(self) -> None:
        child = self.project_dir / "sub/child.kicad_sch"
        child.write_text(_sheet("../SPCoast.kicad_sch"), encoding="utf-8")
        with self.assertRaises(UnsupportedSchematicOperationError):
            Project.load(self.project_dir)
        child.write_text(_sheet("${DIR}/x.kicad_sch"), encoding="utf-8")
        with self.assertRaises(UnsupportedSchematicOperationError):
            Project.load(self.project_dir)


class ProjectBeginTests(WorkedExampleCase):
    def parts(self) -> tuple[ProjectFile, list[SheetFile], LibraryTable, LibraryTable]:
        return (
            ProjectFile.load(self.project_dir / "SPCoast.kicad_pro"),
            [
                SheetFile.load(self.project_dir / "SPCoast.kicad_sch"),
                SheetFile.load(self.project_dir / "sub/child.kicad_sch"),
            ],
            LibraryTable.load(self.project_dir / "sym-lib-table"),
            LibraryTable.empty(self.project_dir / "fp-lib-table", "footprint"),
        )

    def test_begin_joins_the_given_objects_and_loads_no_files(self) -> None:
        project_file, sheets, symbols, footprints = self.parts()
        board = Board.empty(self.project_dir / "SPCoast.kicad_pcb")
        with patch("pathlib.Path.read_bytes", side_effect=AssertionError("load")):
            project = Project.begin(
                project_file, sheets, symbols, footprints, board=board
            )
        self.assertIs(project.board, board)
        self.assertEqual(project.schematic().files, tuple(sheets))
        self.assertIs(project.symbol_table, symbols)
        self.assertIs(project.footprint_table, footprints)
        self.assertEqual(project.directory, self.project_dir)
        self.assertEqual(project.pcb_file, self.project_dir / "SPCoast.kicad_pcb")
        self.assertIsNone(Project.begin(*self.parts()).pcb_file)

    def test_begin_refuses_incomplete_extra_or_wrong_parts(self) -> None:
        project_file, sheets, symbols, footprints = self.parts()
        with self.assertRaises(InvalidProjectError):
            Project.begin(project_file, sheets[1:], symbols, footprints)
        with self.assertRaises(InvalidSchematicError):
            Project.begin(project_file, sheets[:1], symbols, footprints)
        stray = SheetFile.empty(self.project_dir / "stray.kicad_sch")
        with self.assertRaises(ValueError):
            Project.begin(project_file, [*sheets, stray], symbols, footprints)
        twin = SheetFile.load(self.project_dir / "sub/child.kicad_sch")
        with self.assertRaises(ValueError):
            Project.begin(project_file, [*sheets, twin], symbols, footprints)
        with self.assertRaises(ValueError):
            Project.begin(project_file, sheets, footprints, symbols)
        with self.assertRaises(TypeError):
            Project.begin(project_file, [Path("x")], symbols, footprints)  # type: ignore[list-item]
        with self.assertRaises(TypeError):
            Project.begin(project_file, sheets, symbols, footprints, board=b"x")  # type: ignore[arg-type]
        elsewhere = Board.empty(self.project_dir / "other.kicad_pcb")
        with self.assertRaises(ValueError):
            Project.begin(project_file, sheets, symbols, footprints, board=elsewhere)
        with self.assertRaises(TypeError):
            Project(project_file, None, (), symbols, footprints, None, _key=None)  # type: ignore[arg-type]
        # A refused begin leaves the tables free for the next one.
        project = Project.begin(project_file, sheets, symbols, footprints)
        with self.assertRaises(ValueError):
            Project.begin(project_file, sheets, symbols, footprints)  # tables taken
        self.assertIs(project.symbol_table, symbols)


class RootAddTests(WorkedExampleCase):
    def test_before_the_add_a_project_resolves_only_its_own_tables(self) -> None:
        project = Project.load(self.project_dir)
        self.assertEqual(project.symbol_libraries.nicknames, ("Local",))
        with self.assertRaises(MissingLibraryError):
            project.symbol_libraries["Device"]
        entry = project.symbol_libraries.entry("Local")
        self.assertEqual(entry.scope, "project")
        self.assertEqual(entry.resolved_path, self.project_dir / "Local.kicad_sym")
        self.assertEqual(project.symbol_tables, (project.symbol_table,))

    def test_after_the_add_project_tables_go_over_global_tables(self) -> None:
        (self.project_dir / "sym-lib-table").write_text(
            "(sym_lib_table (version 7)\n"
            + ROW.format("Local", "${KIPRJMOD}/Local.kicad_sym")
            + ROW.format("Device", "${KIPRJMOD}/Local.kicad_sym")
            + ")\n",
            encoding="utf-8",
        )
        root = self.root()
        global_device = root.symbol_libraries["Device"]
        project = Project.load(self.project_dir)
        local = project.symbol_libraries["Local"]  # loaded before the add
        root.add(project)
        self.assertEqual(root.path_variables["KIPRJMOD"], str(self.project_dir))
        self.assertEqual(root.path_variables["REV"], "B")
        self.assertEqual(root.base_directory, self.project_dir)
        self.assertEqual(project.symbol_libraries.entry("Device").scope, "project")
        self.assertIs(project.symbol_libraries["Device"], local)  # same file
        self.assertIs(root.symbol_libraries["Local"], local)  # kept its identity
        self.assertIn(global_device, root.symbol_libraries.loaded)
        self.assertEqual(project.symbol_tables, root.symbol_tables)
        self.assertEqual(root.symbol_tables[-1], project.symbol_table)

    def test_add_refuses_and_changes_nothing(self) -> None:
        root = self.root()
        project = Project.load(self.project_dir)
        with self.assertRaises(TypeError):
            root.add(object())  # type: ignore[arg-type]
        root.add(project)
        with self.assertRaises(ValueError):
            root.add(project)  # already in this root
        with self.assertRaises(ValueError):
            root.add(Project.load(self.project_dir))  # one project per root
        with self.assertRaises(ValueError):
            self.root().add(project)  # already in another root
        other_root = self.root()
        twin = other_root.symbol_libraries.load(self.project_dir / "Local.kicad_sym")
        clash = Project.load(self.project_dir)
        clash.symbol_libraries["Local"]
        with self.assertRaises(ValueError):
            other_root.add(clash)  # two models of one library file
        self.assertIsNone(other_root.project)
        self.assertEqual(clash.symbol_libraries.nicknames, ("Local",))
        self.assertIs(other_root.symbol_libraries.load(twin.path), twin)

    def test_two_projects_at_once_are_two_roots(self) -> None:
        second_dir = self.base / "boards" / "Second"
        second_dir.mkdir()
        (second_dir / "Second.kicad_pro").write_text("{}", encoding="utf-8")
        (second_dir / "Second.kicad_sch").write_text(_sheet(), encoding="utf-8")
        first_root, second_root = self.root(), self.root()
        first = first_root.load_project(self.project_dir)
        second = second_root.load_project(second_dir)
        self.assertEqual(first_root.path_variables["KIPRJMOD"], str(self.project_dir))
        self.assertEqual(second_root.path_variables["KIPRJMOD"], str(second_dir))
        self.assertIsNot(
            first.symbol_libraries["Device"], second.symbol_libraries["Device"]
        )


if __name__ == "__main__":
    unittest.main()
