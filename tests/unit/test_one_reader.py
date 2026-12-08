"""Each fact has one source: config, settings, and project-file reads go
through ``kicad.config_dir``, ``Settings``, and ``ProjectFile`` (ADR 0010 D3).
"""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives import _erc_context, tables
from kicad_primitives.projects import Project, ProjectFile
from kicad_primitives.settings import Settings


class OneReaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / "10.0"
        self.home.mkdir()
        (self.home / "kicad_common.json").write_text(
            json.dumps({"environment": {"vars": {"KICAD_USER_LIB": "/libs"}}}),
            encoding="utf-8",
        )
        self.project = self.root / "demo"
        self.project.mkdir()
        (self.project / "demo.kicad_pro").write_text(
            json.dumps({"text_variables": {"REV": "B"}}), encoding="utf-8"
        )
        (self.project / "demo.kicad_sch").write_text(
            "(kicad_sch (version 20260306))", encoding="utf-8"
        )

    def test_library_tables_read_through_settings_and_project_file(self) -> None:
        with (
            patch.object(Settings, "load", wraps=Settings.load) as settings,
            patch.object(ProjectFile, "load", wraps=ProjectFile.load) as project,
        ):
            context = tables.LibraryTables.open(
                config_home=self.home, project_directory=self.project
            )
        settings.assert_called_once_with(self.home / "kicad_common.json")
        project.assert_called_once_with(self.project / "demo.kicad_pro")
        self.assertEqual(context.path_variables["KICAD_USER_LIB"], "/libs")
        self.assertEqual(context.path_variables["REV"], "B")

    def test_library_tables_find_the_config_dir_without_asking_kicad(self) -> None:
        with patch.object(tables, "config_dir", return_value=self.home) as find:
            context = tables.LibraryTables.open(base_directory=self.root)
        find.assert_called_once_with(ask_kicad=False)
        self.assertEqual(context.config_home, self.home)

    def test_erc_context_reads_settings_through_settings(self) -> None:
        demo = Project.open(self.project)
        with patch.object(Settings, "load", wraps=Settings.load) as settings:
            variables = _erc_context._variables(demo, self.home)
        settings.assert_called_once_with(self.home / "kicad_common.json")
        self.assertEqual(variables["KICAD_USER_LIB"], "/libs")

    def test_project_reads_its_file_through_project_file(self) -> None:
        with patch.object(ProjectFile, "load", wraps=ProjectFile.load) as project:
            demo = Project.open(self.project)
        project.assert_called_once_with(self.project / "demo.kicad_pro")
        self.assertEqual(dict(demo.text_variables), {"REV": "B"})

    def test_the_old_private_readers_are_gone(self) -> None:
        for name in ("_detect_config_home", "_config_home_candidates"):
            self.assertFalse(hasattr(tables, name), name)


if __name__ == "__main__":
    unittest.main()
