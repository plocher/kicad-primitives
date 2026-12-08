"""Library discovery under explicit roots and portable ``${VAR}`` URI spelling.

ADR 0009: discovery roots and URI style are client policy. The package
offers two read-only primitives and leaves registration to ``add_entry``.
"""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.kicad import KiCad
from kicad_primitives.tables import (
    LibraryTable,
    LibraryTablesError,
    find_libraries,
    path_to_uri,
    uri_to_path,
)


class FindLibrariesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "a" / "Alpha.pretty").mkdir(parents=True)
        (self.root / "a" / "Alpha.pretty" / "Nested.pretty").mkdir()
        (self.root / "a" / "Alpha.pretty" / "Part.kicad_mod").write_text("")
        (self.root / "a" / "Alpha.pretty" / "Inside.kicad_sym").write_text("")
        (self.root / "b" / "deep").mkdir(parents=True)
        (self.root / "b" / "deep" / "Beta.pretty").mkdir()
        (self.root / "b" / "deep" / "Beta.kicad_sym").write_text("")
        (self.root / "b" / "Gamma.kicad_sym").write_text("")
        (self.root / "b" / "NotALib.kicad_sym").mkdir()
        (self.root / "b" / "readme.txt").write_text("")

    def test_footprint_candidates_are_pretty_directories_not_descended(self) -> None:
        found = find_libraries("footprint", [self.root])
        self.assertEqual(
            found,
            (
                self.root / "a" / "Alpha.pretty",
                self.root / "b" / "deep" / "Beta.pretty",
            ),
        )

    def test_symbol_candidates_are_files_under_all_roots_deduplicated(self) -> None:
        found = find_libraries(
            "symbol", [self.root / "b", str(self.root / "b" / "deep"), self.root / "b"]
        )
        self.assertEqual(
            found,
            (
                self.root / "b" / "Gamma.kicad_sym",
                self.root / "b" / "deep" / "Beta.kicad_sym",
            ),
        )

    def test_pattern_filters_on_stem(self) -> None:
        self.assertEqual(
            find_libraries("symbol", [self.root], "G*"),
            (self.root / "b" / "Gamma.kicad_sym",),
        )
        self.assertEqual(find_libraries("symbol", [self.root], "g*"), ())

    def test_bad_inputs_fail_before_walking(self) -> None:
        with self.assertRaises(NotADirectoryError):
            find_libraries("symbol", [self.root / "missing"])
        with self.assertRaises(NotADirectoryError):
            find_libraries("symbol", [self.root / "b" / "readme.txt"])
        with self.assertRaises(ValueError):
            find_libraries("schematic", [self.root])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            find_libraries("symbol", [self.root], "")
        self.assertEqual(find_libraries("symbol", []), ())


class PathToUriTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.config_home = self.root / "10.0"
        self.config_home.mkdir()
        self.project = self.root / "board"
        self.project.mkdir()
        self.share = self.root / "share"
        (self.share / "footprints").mkdir(parents=True)
        (self.share / "symbols").mkdir()
        (self.config_home / "kicad_common.json").write_text(
            json.dumps(
                {
                    "environment": {
                        "vars": {
                            "KICAD10_MODEL_DIR": str(self.share / "3dmodels"),
                            "KICAD_USER_LIB": str(self.root / "user"),
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.project / "board.kicad_pro").write_text("{}", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=False):
            for key in list(os.environ):
                if key.startswith("KICAD") or key == "KIPRJMOD":
                    del os.environ[key]
            self.root_model = KiCad.load(self.config_home)
        self.variables = dict(self.root_model.path_variables)

    def project_uri(self, path: object) -> str:
        return path_to_uri(path, self.variables, project_directory=self.project)  # type: ignore[arg-type]

    def global_uri(self, path: object) -> str:
        return path_to_uri(path, self.variables)  # type: ignore[arg-type]

    def test_project_paths_use_kiprjmod(self) -> None:
        self.assertEqual(
            self.project_uri(self.project / "libs" / "Local.pretty"),
            "${KIPRJMOD}/libs/Local.pretty",
        )
        self.assertEqual(self.project_uri(self.project), "${KIPRJMOD}")
        self.assertEqual(
            self.project_uri(str(self.project / "Local.kicad_sym")),
            "${KIPRJMOD}/Local.kicad_sym",
        )

    def test_share_paths_prefer_the_versioned_alias(self) -> None:
        self.assertEqual(
            self.project_uri(self.share / "footprints" / "Resistor_SMD.pretty"),
            "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty",
        )
        self.assertEqual(
            self.global_uri(self.share / "symbols" / "Device.kicad_sym"),
            "${KICAD10_SYMBOL_DIR}/Device.kicad_sym",
        )
        self.assertEqual(
            self.global_uri(self.root / "user" / "X.pretty"),
            "${KICAD_USER_LIB}/X.pretty",
        )

    def test_unmatched_and_relative_paths_become_absolute(self) -> None:
        elsewhere = self.root / "elsewhere" / "Lib.pretty"
        self.assertEqual(self.project_uri(elsewhere), elsewhere.as_posix())
        self.assertEqual(
            self.global_uri(self.project / "Local.pretty"),
            (self.project / "Local.pretty").as_posix(),
        )
        self.assertEqual(
            self.project_uri(self.project / ".." / "board" / "L.pretty"),
            "${KIPRJMOD}/L.pretty",
        )

    def test_lone_table_registration_with_the_pure_functions(self) -> None:
        library = self.project / "Local.pretty"
        library.mkdir()
        table = LibraryTable.empty(self.project / "fp-lib-table", "footprint")
        entry = table.add_entry("Local", self.project_uri(library))
        self.assertEqual(entry.uri, "${KIPRJMOD}/Local.pretty")
        variables = dict(self.variables, KIPRJMOD=str(self.project))
        self.assertEqual(uri_to_path(entry.uri, variables), library)
        self.assertFalse(hasattr(table, "add"))  # registration is level 1
        with self.assertRaises(LibraryTablesError):
            uri_to_path("relative.pretty", variables)
        self.assertEqual(
            uri_to_path("relative.pretty", variables, base_directory=self.project),
            self.project / "relative.pretty",
        )
        self.assertFalse(table.path.exists())

    def test_global_table_add_defaults_the_nickname_and_uses_a_variable(self) -> None:
        library_path = self.share / "footprints" / "Resistor_SMD.pretty"
        library_path.mkdir()
        footprints = self.root_model.footprint_libraries
        library = footprints.load(library_path)
        self.assertIsNone(footprints.nickname_of(library))
        global_table = self.root_model.footprint_table
        entry = footprints.add(library, table=global_table)
        self.assertEqual(
            (entry.nickname, entry.uri),
            ("Resistor_SMD", "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty"),
        )
        self.assertEqual(footprints.entry("Resistor_SMD").resolved_path, library_path)
        self.assertEqual(footprints.nickname_of(library), "Resistor_SMD")
        self.assertIs(footprints["Resistor_SMD"], library)
        self.assertFalse(self.root_model.footprint_table.path.exists())
        with self.assertRaises(TypeError):
            self.root_model.symbol_libraries.add(  # type: ignore[arg-type]
                library, table=self.root_model.symbol_table
            )
        with self.assertRaises(ValueError):
            footprints.add(library, table=global_table)  # duplicate nickname
        with self.assertRaises(TypeError):  # the target table has no default
            footprints.add(library, "Other")  # type: ignore[call-arg]
        with self.assertRaises(ValueError):
            footprints.add(library, "Other", table=self.root_model.symbol_table)
        with self.assertRaises(ValueError):  # a table not joined to this root
            footprints.add(
                library,
                "Other",
                table=LibraryTable.empty(self.root / "fp-lib-table", "footprint"),
            )


if __name__ == "__main__":
    unittest.main()
