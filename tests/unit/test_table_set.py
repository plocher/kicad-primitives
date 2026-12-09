"""Internal table set: the project layer over the global layer (#92, #93).

These unit tests prove internal choices that ``root.add(project)``, a
project's own set, and the save-as rebind use: project shadows global, the
last leaf wins inside a scope, project text variables override settings
variables, ``KIPRJMOD`` expands and wins over an inherited value,
``table.add`` spells a project URI with ``${KIPRJMOD}``, :meth:`absorb`
refuses two models of one file and keeps loaded objects, and
:meth:`bind_project` releases the old project layer.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.kicad import (
    _JOINED,
    SymbolLibraries,
    _project_table_set,
    _TableSet,
)
from kicad_primitives.symbols import SymbolLibrary
from kicad_primitives.tables import LibraryTable

SYMBOLS = b'(kicad_symbol_lib (version 20251024) (symbol "A"))'


def _table(path: Path, rows: list[tuple[str, str]]) -> LibraryTable:
    body = "".join(
        f'  (lib (name "{n}") (type "KiCad") (uri "{u}") (options "") (descr ""))\n'
        for n, u in rows
    )
    path.write_text(f"(sym_lib_table\n  (version 7)\n{body})\n", encoding="utf-8")
    return LibraryTable.load(path)


class ScopedTableSetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.config = self.root / "10.0"
        self.project = self.root / "board"
        self.config.mkdir()
        self.project.mkdir()

    def root_set(self, environment: dict[str, str] | None = None) -> _TableSet:
        tables = _TableSet(
            settings_variables={"KICAD_USER_LIB": "/global/libs"},
            config_home=self.config,
            environment=environment or {},
            base_directory=self.root,
            root=True,
        )
        tables.join(_table(self.config / "sym-lib-table", []), "global")
        tables.join(
            LibraryTable.empty(self.config / "fp-lib-table", "footprint"), "global"
        )
        return tables

    def project_tables(
        self, rows: list[tuple[str, str]]
    ) -> tuple[LibraryTable, LibraryTable]:
        return (
            _table(self.project / "sym-lib-table", rows),
            LibraryTable.empty(self.project / "fp-lib-table", "footprint"),
        )

    def own_set(
        self, rows: list[tuple[str, str]], variables: dict[str, str] | None = None
    ) -> _TableSet:
        return _project_table_set(
            *self.project_tables(rows),
            directory=self.project,
            text_variables=variables or {},
        )

    def test_project_shadows_global_and_last_leaf_wins(self) -> None:
        tables = _TableSet(
            settings_variables={},
            config_home=self.config,
            environment={},
            base_directory=self.root,
            root=True,
        )
        tables.join(
            _table(self.config / "sym-lib-table", [("Shared", "/global/S.kicad_sym")]),
            "global",
        )
        tables.absorb(
            self.own_set(
                [("Shared", "/project/A.kicad_sym"), ("Shared", "/project/B.kicad_sym")]
            )
        )
        winner = tables.resolve("Shared", "symbol")
        self.assertEqual(winner.scope, "project")
        self.assertEqual(winner.resolved_path, Path("/project/B.kicad_sym"))
        self.assertEqual([e.scope for e in tables.leaves("symbol")].count("global"), 1)

    def test_project_variables_and_kiprjmod_resolve(self) -> None:
        tables = self.root_set(environment={"KIPRJMOD": "/inherited"})
        self.assertEqual(tables.path_variables["KIPRJMOD"], "/inherited")
        tables.absorb(
            self.own_set(
                [
                    ("Custom", "${KICAD_USER_LIB}/Custom.kicad_sym"),
                    ("Local", "${KIPRJMOD}/libs/Local.kicad_sym"),
                    ("Relative", "rel.kicad_sym"),
                ],
                {"KICAD_USER_LIB": "/project/libs"},
            )
        )
        self.assertEqual(tables.path_variables["KIPRJMOD"], str(self.project))
        self.assertEqual(tables.base_directory, self.project)
        self.assertEqual(
            tables.resolve("Custom", "symbol").resolved_path,
            Path("/project/libs/Custom.kicad_sym"),
        )
        self.assertEqual(
            tables.resolve("Local", "symbol").resolved_path,
            self.project / "libs" / "Local.kicad_sym",
        )
        self.assertEqual(
            tables.resolve("Relative", "symbol").resolved_path,
            self.project / "rel.kicad_sym",
        )

    def test_a_project_alone_has_no_settings_environment_or_config_home(
        self,
    ) -> None:
        tables = self.own_set([], {"REV": "B"})
        self.assertFalse(tables.is_root)
        self.assertIsNone(tables.config_home)
        self.assertEqual(
            dict(tables.path_variables), {"REV": "B", "KIPRJMOD": str(self.project)}
        )

    def test_add_on_a_project_table_uses_kiprjmod(self) -> None:
        tables = self.own_set([])
        table = tables.primary("symbol", "project")
        library = SymbolLibrary.empty(self.project / "libs" / "Local.kicad_sym")
        entry = SymbolLibraries(lambda: tables).add(library, table=table)
        self.assertEqual(
            (entry.nickname, entry.uri), ("Local", "${KIPRJMOD}/libs/Local.kicad_sym")
        )

    def test_absorb_keeps_loaded_objects_and_refuses_two_models_of_one_file(
        self,
    ) -> None:
        (self.project / "Local.kicad_sym").write_bytes(SYMBOLS)
        own = self.own_set([("Local", "${KIPRJMOD}/Local.kicad_sym")])
        local = SymbolLibraries(lambda: own)["Local"]
        root = self.root_set()
        root.absorb(own)
        self.assertIs(SymbolLibraries(lambda: root)["Local"], local)
        self.assertIs(_JOINED[own.primary("symbol", "project")], root)

        other = self.root_set()
        twin = SymbolLibraries(lambda: other).load(self.project / "Local.kicad_sym")
        fresh = self.own_set([("Local", "${KIPRJMOD}/Local.kicad_sym")])
        SymbolLibraries(lambda: fresh)["Local"]
        with self.assertRaises(ValueError):
            other.absorb(fresh)
        self.assertIsNone(other.project_directory)  # nothing changed
        self.assertIs(SymbolLibraries(lambda: other).load(twin.path), twin)
        with self.assertRaises(ValueError):
            root.absorb(self.own_set([]))  # one project per root

    def test_bind_project_replaces_the_layer_and_releases_old_tables(self) -> None:
        tables = self.own_set([])
        old = tables.primary("symbol", "project")
        moved = self.root / "moved"
        moved.mkdir()
        new_symbols = LibraryTable.empty(moved / "sym-lib-table", "symbol")
        new_footprints = LibraryTable.empty(moved / "fp-lib-table", "footprint")
        tables.bind_project(
            new_symbols, new_footprints, directory=moved, text_variables={}
        )
        self.assertIsNone(tables.scope_of(old))
        self.assertNotIn(old, _JOINED)
        self.assertIs(tables.primary("symbol", "project"), new_symbols)
        self.assertEqual(tables.path_variables["KIPRJMOD"], str(moved))
        with self.assertRaises(ValueError):
            self.own_set([]).bind_project(
                new_symbols, new_footprints, directory=moved, text_variables={}
            )


if __name__ == "__main__":
    unittest.main()
