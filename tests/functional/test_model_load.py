"""Level-0 load: one explicit path, one new and independent model (ADR 0010 D1, D3, D6).

Every ``load(path)`` reads the file again and returns a new object. No table is
consulted, no registry shares objects, and a model has no close, discard,
``is_closed``, ``on_close``, or ``with`` support.
"""

import os
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.footprints import Footprint, FootprintLibrary
from kicad_primitives.kicad import KiCad
from kicad_primitives.netlist import Netlist
from kicad_primitives.schematics import SheetFile
from kicad_primitives.symbols import SymbolLibrary
from kicad_primitives.tables import (
    InvalidLibraryTableError,
    LibraryTable,
    LibraryTablesError,
    uri_to_path,
)
from tests.functional.test_schematic_editing import SOURCE as SHEET_SOURCE

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SYMBOLS = b'(kicad_symbol_lib (version 20251024) (symbol "A" (property "Note" "old")))'
FOOTPRINT = b'(footprint "R" (version 20260206) (generator "pcbnew") (layer "F.Cu"))\n'
LIFECYCLE = ("close", "discard", "is_closed", "on_close", "__enter__", "__exit__")


class ModelLoadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.symbols = self.root / "Parts.kicad_sym"
        self.symbols.write_bytes(SYMBOLS)
        self.pretty = self.root / "Parts.pretty"
        self.pretty.mkdir()
        (self.pretty / "R.kicad_mod").write_bytes(FOOTPRINT)
        self.table = self.root / "sym-lib-table"
        self.table.write_text(
            "(sym_lib_table\n  (version 7)\n"
            f'  (lib (name "Parts") (type "KiCad") (uri "{self.symbols}")'
            ' (options "") (descr ""))\n)\n',
            encoding="utf-8",
        )
        self.sheet = self.root / "board.kicad_sch"
        self.sheet.write_bytes(SHEET_SOURCE)
        self.loaders = {
            SymbolLibrary: self.symbols,
            FootprintLibrary: self.pretty,
            Footprint: self.pretty / "R.kicad_mod",
            LibraryTable: self.table,
            SheetFile: self.sheet,
            Netlist: FIXTURES / "minimal_plant.net",
        }

    def test_every_load_returns_a_new_model_without_a_lifecycle(self) -> None:
        for kind, path in self.loaders.items():
            with self.subTest(kind=kind.__name__):
                first = kind.load(path)  # type: ignore[attr-defined]
                second = kind.load(path)  # type: ignore[attr-defined]
                self.assertIsInstance(first, kind)
                self.assertIsNot(first, second)
                for name in LIFECYCLE:
                    self.assertFalse(hasattr(first, name), name)
                self.assertFalse(hasattr(kind, "open"))

    def test_edits_in_one_model_are_invisible_in_another(self) -> None:
        first = SymbolLibrary.load(self.symbols)
        second = SymbolLibrary.load(self.symbols)
        first.symbol("A").set_attribute("Note", "pending")
        self.assertEqual(second.symbol("A").attribute("Note").value, "old")
        self.assertFalse(second.is_modified)
        footprint = Footprint.load(self.pretty / "R.kicad_mod")
        other = Footprint.load(self.pretty / "R.kicad_mod")
        footprint.set_attribute("Note", "pending")
        self.assertFalse(other.is_modified)
        table = LibraryTable.load(self.table)
        LibraryTable.load(self.table).add_entry("Other", "/x.kicad_sym")
        self.assertEqual([e.nickname for e in table.entries], ["Parts"])

    def test_a_part_reached_twice_inside_one_model_is_the_same_object(self) -> None:
        symbols = SymbolLibrary.load(self.symbols)
        self.assertIs(symbols.symbol("A"), symbols.symbol("A"))

    def test_load_takes_a_path_and_never_a_nickname(self) -> None:
        environment = dict(os.environ)
        os.environ["KICAD_CONFIG_HOME"] = str(self.root)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(environment)))
        with chdir(self.pretty):
            with self.assertRaises(FileNotFoundError):
                SymbolLibrary.load("Parts")  # a registered nickname, not a path
            with self.assertRaises(NotADirectoryError):
                FootprintLibrary.load("Parts")
            relative = SymbolLibrary.load(os.path.join("..", "Parts.kicad_sym"))
        self.assertEqual(relative.path.resolve(), self.symbols)
        with self.assertRaises(TypeError):
            SymbolLibrary.load(self.symbols, tables=None)  # type: ignore[call-arg]

    def test_level0_nickname_sequence_resolves_then_loads(self) -> None:
        entry = LibraryTable.load(self.table).entry("Parts")
        library = SymbolLibrary.load(uri_to_path(entry.uri, {}))
        self.assertEqual(library.path, self.symbols)
        # Level 1: the same lookup through the root model.
        root = KiCad.load(self.root)
        self.assertEqual(root.symbol_libraries["Parts"].path, self.symbols)


class LibraryTableLoadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_library_type_comes_from_the_root_and_scope_is_none(self) -> None:
        for name, root, kind in (
            ("sym-lib-table", "sym_lib_table", "symbol"),
            ("fp-lib-table", "fp_lib_table", "footprint"),
        ):
            with self.subTest(kind=kind):
                path = self.root / name
                path.write_text(f"({root} (version 7))\n", encoding="utf-8")
                table = LibraryTable.load(path)
                self.assertEqual(table.library_type, kind)
                self.assertFalse(hasattr(table, "scope"))
                self.assertEqual(table.path, path)
                self.assertFalse(table.is_modified)
                self.assertFalse(table.changed_on_disk())

    def test_missing_and_invalid_files_are_refused(self) -> None:
        with self.assertRaises(FileNotFoundError):
            LibraryTable.load(self.root / "sym-lib-table")
        bad = self.root / "bad-table"
        for text in ("(kicad_sch (version 1))", "(sym_lib_table", ""):
            with self.subTest(text=text):
                bad.write_text(text, encoding="utf-8")
                with self.assertRaises(InvalidLibraryTableError):
                    LibraryTable.load(bad)

    def test_loaded_table_edits_save_and_save_as_without_a_context(self) -> None:
        path = self.root / "fp-lib-table"
        source = (
            "(fp_lib_table\n  (version 7)\n"
            '  (lib (name "A") (type "KiCad") (uri "/a.pretty") (options "") (descr ""))\n'
            ")\n"
        )
        path.write_text(source, encoding="utf-8")
        path.chmod(0o640)
        table = LibraryTable.load(path)
        table.entry("A").set_uri("/b.pretty")
        table.add_entry("C", "/c.pretty")
        self.assertTrue(table.is_modified)
        self.assertEqual(path.read_text(encoding="utf-8"), source)
        table.save()
        self.assertIn('"/b.pretty"', path.read_text(encoding="utf-8"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        copy = self.root / "copy-fp-lib-table"
        table.add_entry("D", "/d.pretty")
        table.save_as(copy)
        self.assertEqual(table.path, copy)
        self.assertIn('"D"', copy.read_text(encoding="utf-8"))
        self.assertNotIn('"D"', path.read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):
            table.save_as(path)

    def test_resolution_on_a_lone_table_needs_explicit_values(self) -> None:
        path = self.root / "sym-lib-table"
        path.write_text(
            "(sym_lib_table (version 7)"
            ' (lib (name "A") (type "KiCad") (uri "a.kicad_sym") (options "") (descr ""))'
            ' (lib (name "N") (type "Table") (uri "nested") (options "") (descr "")))\n',
            encoding="utf-8",
        )
        table = LibraryTable.load(path)
        # A level-0 row carries no root values; resolve with explicit ones.
        for name in ("resolved_path", "included_table"):
            self.assertFalse(hasattr(table.entry("A"), name))
        self.assertEqual(
            uri_to_path(table.entry("A").uri, {}, base_directory=self.root),
            self.root / "a.kicad_sym",
        )
        with self.assertRaises(LibraryTablesError):
            uri_to_path(table.entry("N").uri, {})  # relative, no base


if __name__ == "__main__":
    unittest.main()
