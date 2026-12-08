"""Internal table set: project scope over global scope (#92; wired by #93).

``root.add(project)`` is #93's scope. These unit tests prove the internal
layering it will use: project shadows global, the last leaf wins inside a
scope, project text variables override settings variables, ``KIPRJMOD``
expands, and ``table.add`` spells a project URI with ``${KIPRJMOD}``.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.kicad import SymbolLibraries, _merge_path_variables, _TableSet
from kicad_primitives.symbols import SymbolLibrary
from kicad_primitives.tables import LibraryTable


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

    def table_set(self, project_vars: dict[str, str]) -> _TableSet:
        variables = _merge_path_variables(
            settings_variables={"KICAD_USER_LIB": "/global/libs"},
            config_home=self.config,
            environment={},
            project_variables=project_vars,
            project_directory=self.project,
        )
        return _TableSet(
            path_variables=variables,
            base_directory=self.project,
            project_directory=self.project,
        )

    def test_project_shadows_global_and_last_leaf_wins(self) -> None:
        tables = self.table_set({})
        tables.join(
            _table(self.config / "sym-lib-table", [("Shared", "/global/S.kicad_sym")]),
            "global",
        )
        tables.join(
            _table(
                self.project / "sym-lib-table",
                [
                    ("Shared", "/project/A.kicad_sym"),
                    ("Shared", "/project/B.kicad_sym"),
                ],
            ),
            "project",
        )
        winner = tables.resolve("Shared", "symbol")
        self.assertEqual(winner.scope, "project")
        self.assertEqual(winner.resolved_path, Path("/project/B.kicad_sym"))
        self.assertEqual([e.scope for e in tables.leaves("symbol")].count("global"), 1)

    def test_project_variables_and_kiprjmod_resolve(self) -> None:
        tables = self.table_set({"KICAD_USER_LIB": "/project/libs"})
        tables.join(
            _table(
                self.project / "sym-lib-table",
                [
                    ("Custom", "${KICAD_USER_LIB}/Custom.kicad_sym"),
                    ("Local", "${KIPRJMOD}/libs/Local.kicad_sym"),
                    ("Relative", "rel.kicad_sym"),
                ],
            ),
            "project",
        )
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

    def test_add_on_a_project_table_uses_kiprjmod(self) -> None:
        tables = self.table_set({})
        table = LibraryTable.empty(self.project / "sym-lib-table", "symbol")
        tables.join(table, "project")
        library = SymbolLibrary.empty(self.project / "libs" / "Local.kicad_sym")
        entry = SymbolLibraries(tables).add(library, table=table)
        self.assertEqual(
            (entry.nickname, entry.uri), ("Local", "${KIPRJMOD}/libs/Local.kicad_sym")
        )


if __name__ == "__main__":
    unittest.main()
