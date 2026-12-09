"""Each fact has one source: settings and project-file reads go through
``Settings`` and ``ProjectFile`` (ADR 0010 D3).
"""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives import _erc_context, kicad, tables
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

    def test_kicad_load_reads_settings_through_settings(self) -> None:
        with patch.object(Settings, "load", wraps=Settings.load) as settings:
            root = kicad.KiCad.load(self.home)
        settings.assert_called_once_with(self.home / "kicad_common.json")
        self.assertEqual(root.path_variables["KICAD_USER_LIB"], "/libs")

    def test_kicad_load_finds_the_config_dir_through_config_dir(self) -> None:
        with patch.object(kicad, "config_dir", return_value=self.home) as find:
            root = kicad.KiCad.load(version="10.0")
        find.assert_called_once_with("10.0", kicad_cli=None, use_cache=True)
        self.assertEqual(root.config_dir, self.home)

    def test_tables_module_reads_no_settings_or_project_file(self) -> None:
        for name in ("Settings", "ProjectFile", "config_dir", "LibraryTables"):
            self.assertFalse(hasattr(tables, name), name)

    def test_erc_context_reads_no_configuration_file(self) -> None:
        # ERC checks the model (owner, #93): its variables are the root's.
        root = kicad.KiCad.load(self.home)
        demo = root.load_project(self.project)
        with (
            patch.object(Settings, "load", side_effect=AssertionError("read")),
            patch.object(kicad, "config_dir", side_effect=AssertionError("dir")),
        ):
            home, _symbols, _footprints = _erc_context.library_table_snapshot(demo)
            alone, _symbols, _footprints = _erc_context.library_table_snapshot(
                Project.load(self.project)
            )
        self.assertEqual((home, alone), (self.home, None))
        self.assertEqual(
            demo._library_tables().path_variables["KICAD_USER_LIB"], "/libs"
        )
        for name in ("config_dir", "Settings", "_variables", "_settings_variables"):
            self.assertFalse(hasattr(_erc_context, name), name)

    def test_project_reads_its_file_through_project_file(self) -> None:
        with patch.object(ProjectFile, "load", wraps=ProjectFile.load) as project:
            demo = Project.load(self.project)
        project.assert_called_once_with(self.project / "demo.kicad_pro")
        self.assertEqual(dict(demo.text_variables), {"REV": "B"})

    def test_erc_snapshot_walks_tables_through_the_level_one_set(self) -> None:
        demo = Project.load(self.project)
        with patch.object(
            kicad._TableSet, "leaves", autospec=True, side_effect=kicad._TableSet.leaves
        ) as leaves:
            _erc_context._snapshot_kind(
                demo._library_tables(), "symbol", "sym_lib_table", ".kicad_sym"
            )
        leaves.assert_called_once()
        self.assertTrue(leaves.call_args.kwargs["strict"])
        for name in ("_path", "_resolve_entry_path"):
            self.assertFalse(hasattr(_erc_context, name), name)
        self.assertFalse(hasattr(tables, "_resolve_entry_path"))

    def test_the_old_private_readers_are_gone(self) -> None:
        for name in ("_detect_config_home", "_config_home_candidates"):
            self.assertFalse(hasattr(tables, name), name)


if __name__ == "__main__":
    unittest.main()
