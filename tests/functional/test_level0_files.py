"""Level-0 files: the config-directory pieces, load settings and project files,
make empty models, and placeholders for file kinds with no loader (ADR 0010 D3).
"""

import json
import os
import platform
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.footprints import Footprint
from kicad_primitives.placeholders import (
    Board,
    DesignBlockLibraryTable,
    DesignRules,
    DrawingSheet,
    FileKindNotImplementedError,
    Jobset,
    ProjectLocalSettings,
)
from kicad_primitives.projects import (
    InvalidProjectError,
    OperationNotImplementedError,
    ProjectFile,
)
from kicad_primitives.schematics import SheetFile
from kicad_primitives.settings import (
    TARGET_KICAD_VERSION,
    AutoBackup,
    ConfigDirInfo,
    InvalidSettingsError,
    KicadCliConfigError,
    KicadCliNotFoundError,
    KicadVersionError,
    Settings,
    config_home_hint,
    default_config_base,
    kicad_cli_version,
    versioned_config_dirs,
)
from kicad_primitives.symbols import SymbolLibrary
from kicad_primitives.tables import LibraryTable

COMMON = {
    "meta": {"filename": "kicad_common.json", "version": 6},
    "auto_backup": {
        "enabled": True,
        "format": 1,
        "location": 0,
        "limit_total_size": 104857600,
        "min_interval": 300,
    },
    "environment": {
        "vars": {"KICAD_USER_LIB": "/libs", "BAD": 3},
        "show_warning_dialog": False,
    },
}
PROJECT = {
    "meta": {"filename": "board.kicad_pro", "version": 3},
    "schematic": {
        "top_level_sheets": [
            {"filename": "board.kicad_sch", "name": "board", "uuid": "u1"},
            {"filename": "power.kicad_sch", "name": "power", "uuid": "u2"},
        ]
    },
    "text_variables": {"REV": "B", "N": 1},
}


def _restore_environment(test: unittest.TestCase) -> None:
    saved = dict(os.environ)
    test.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))


def _fake_cli(directory: Path, body: str) -> Path:
    """Write an executable stand-in for kicad-cli (the explicit override)."""
    cli = directory / "kicad-cli"
    cli.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    cli.chmod(0o755)
    return cli


class ConfigDirPieceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        _restore_environment(self)

    def test_hint_is_kicad_config_home_or_none(self) -> None:
        os.environ.pop("KICAD_CONFIG_HOME", None)
        self.assertIsNone(config_home_hint())
        os.environ["KICAD_CONFIG_HOME"] = ""
        self.assertIsNone(config_home_hint())
        os.environ["KICAD_CONFIG_HOME"] = str(self.root / "absent")
        self.assertEqual(config_home_hint(), self.root / "absent")
        self.assertFalse((self.root / "absent").exists())

    def test_target_version_is_major_minor(self) -> None:
        self.assertEqual(TARGET_KICAD_VERSION, "10.0")

    def test_versioned_config_dirs_lists_existing_dirs_newest_first(self) -> None:
        self.assertEqual(versioned_config_dirs(self.root / "absent"), ())
        for name in ("8.0", "10.0", "9.0", "10.99", "OLDNINE", "7"):
            (self.root / name).mkdir()
        (self.root / "11.0").write_text("a file, not a directory", encoding="utf-8")
        found = versioned_config_dirs(self.root)
        self.assertEqual(
            [info.version for info in found], ["10.99", "10.0", "9.0", "8.0"]
        )
        self.assertTrue(all(isinstance(info, ConfigDirInfo) for info in found))
        self.assertEqual(found[1].path, self.root / "10.0")

    def test_versioned_config_dirs_annotates_and_picks_nothing(self) -> None:
        (self.root / "9.0").mkdir()
        (self.root / "9.0" / "fp-lib-table").write_text("(fp_lib_table)")
        (self.root / "9.0" / "kicad_common.json").write_text("{}")
        (self.root / "10.0").mkdir()
        newest, older = versioned_config_dirs(self.root)
        self.assertEqual(
            (newest.version, newest.has_sym_lib_table, newest.has_fp_lib_table),
            ("10.0", False, False),
        )
        self.assertFalse(newest.has_kicad_common)
        self.assertEqual(
            (older.has_sym_lib_table, older.has_fp_lib_table, older.has_kicad_common),
            (False, True, True),
        )
        self.assertEqual(older.modified, (self.root / "9.0").stat().st_mtime)
        with self.assertRaises(AttributeError):
            newest.version = "x"  # type: ignore[misc]

    @unittest.skipIf(platform.system() == "Windows", "HOME layout is POSIX")
    def test_default_config_base_is_the_platform_kicad_directory(self) -> None:
        os.environ["HOME"] = str(self.root)
        os.environ.pop("XDG_CONFIG_HOME", None)
        if platform.system() == "Darwin":
            expected = self.root / "Library" / "Preferences" / "kicad"
        else:
            expected = self.root / ".config" / "kicad"
            os.environ["XDG_CONFIG_HOME"] = str(self.root / "xdg")
            self.assertEqual(default_config_base(), self.root / "xdg" / "kicad")
            os.environ.pop("XDG_CONFIG_HOME")
        self.assertEqual(default_config_base(), expected)
        self.assertFalse(expected.exists())

    @unittest.skipIf(platform.system() == "Windows", "shell stand-in is POSIX")
    def test_installed_version_reports_major_minor(self) -> None:
        for output, expected in (
            ("10.0.1", "10.0"),
            ("10.99.0-5580-gd4f4523276", "10.99"),
            ("9.0.1+dfsg-1", "9.0"),
        ):
            with self.subTest(output=output):
                cli = _fake_cli(self.root, f'test "$1" = --version && echo {output}')
                self.assertEqual(kicad_cli_version(cli, use_cache=False), expected)

    @unittest.skipIf(platform.system() == "Windows", "shell stand-in is POSIX")
    def test_installed_version_failures_are_distinct(self) -> None:
        with self.assertRaises(KicadCliConfigError):
            kicad_cli_version(self.root / "missing")
        for body in ("echo not-a-version", "echo 10.0.1; exit 3"):
            with self.subTest(body=body), self.assertRaises(KicadVersionError):
                kicad_cli_version(_fake_cli(self.root, body), use_cache=False)

    def test_installed_version_uses_adr_0007_discovery(self) -> None:
        os.environ["KICAD_CLI"] = str(self.root / "missing")
        with self.assertRaises(KicadCliConfigError):  # set but invalid
            kicad_cli_version()
        os.environ.pop("KICAD_CLI")
        with (
            patch("kicad_primitives._kicad_cli._PLATFORM_CANDIDATES", {}),
            patch("kicad_primitives._kicad_cli.shutil.which", return_value=None),
            self.assertRaises(KicadCliNotFoundError) as caught,
        ):
            kicad_cli_version()
        self.assertNotIsInstance(caught.exception, KicadCliConfigError)

    @unittest.skipIf(platform.system() == "Windows", "shell stand-in is POSIX")
    def test_version_is_cached_per_executable_until_use_cache_false(self) -> None:
        cli = _fake_cli(self.root, "echo 9.0.1")
        self.assertEqual(kicad_cli_version(cli, use_cache=False), "9.0")
        _fake_cli(self.root, "echo 10.0.7")
        self.assertEqual(kicad_cli_version(cli), "9.0")  # cached
        self.assertEqual(kicad_cli_version(cli, use_cache=False), "10.0")
        self.assertEqual(kicad_cli_version(cli), "10.0")  # fresh result stored


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "kicad_common.json"
        self.path.write_text(json.dumps(COMMON), encoding="utf-8")

    def test_load_exposes_path_variables_auto_backup_and_data(self) -> None:
        settings = Settings.load(self.path)
        self.assertEqual(settings.path, self.path)
        self.assertEqual(dict(settings.path_variables), {"KICAD_USER_LIB": "/libs"})
        self.assertEqual(
            settings.auto_backup,
            AutoBackup(enabled=True, format=1, location=0, limit_total_size=104857600),
        )
        self.assertEqual(settings.data, COMMON)

    def test_data_is_a_copy_and_two_loads_are_two_models(self) -> None:
        first = Settings.load(self.path)
        second = Settings.load(self.path)
        self.assertIsNot(first, second)
        first.data["environment"]["vars"]["X"] = "y"
        self.assertEqual(first.data, COMMON)
        with self.assertRaises(TypeError):
            first.path_variables["X"] = "y"  # type: ignore[index]

    def test_absent_keys_read_as_none_or_empty(self) -> None:
        self.path.write_text('{"auto_backup": {"enabled": false}}', encoding="utf-8")
        settings = Settings.load(self.path)
        self.assertEqual(settings.auto_backup, AutoBackup(enabled=False))
        self.assertIsNone(settings.auto_backup.format)
        self.assertEqual(dict(settings.path_variables), {})

    def test_missing_and_invalid_files_are_refused(self) -> None:
        with self.assertRaises(FileNotFoundError):
            Settings.load(self.root / "nothing.json")
        for text in ("{", "[]", "\xff"):
            with self.subTest(text=text):
                self.path.write_bytes(text.encode("latin-1"))
                with self.assertRaises(InvalidSettingsError):
                    Settings.load(self.path)

    def test_empty_model_reads_no_disk(self) -> None:
        target = self.root / "absent" / "kicad_common.json"
        settings = Settings.empty(target)
        self.assertEqual(settings.path, target)
        self.assertEqual(dict(settings.path_variables), {})
        self.assertEqual(settings.auto_backup, AutoBackup())
        self.assertEqual(settings.data, {})
        self.assertFalse(target.parent.exists())


class ProjectFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "board.kicad_pro"
        self.path.write_text(json.dumps(PROJECT), encoding="utf-8")

    def test_load_exposes_top_level_sheets_text_variables_and_data(self) -> None:
        project_file = ProjectFile.load(self.path)
        self.assertEqual(project_file.path, self.path)
        self.assertEqual(
            project_file.top_level_sheets, ("board.kicad_sch", "power.kicad_sch")
        )
        self.assertEqual(dict(project_file.text_variables), {"REV": "B"})
        self.assertEqual(project_file.data, PROJECT)
        project_file.data["text_variables"]["REV"] = "C"
        self.assertEqual(project_file.text_variables["REV"], "B")
        self.assertIsNot(ProjectFile.load(self.path), project_file)

    def test_load_does_not_require_the_sheet_files(self) -> None:
        self.assertFalse((self.root / "board.kicad_sch").exists())
        self.path.write_text("{}", encoding="utf-8")
        self.assertEqual(ProjectFile.load(self.path).top_level_sheets, ())

    def test_missing_and_invalid_files_are_refused(self) -> None:
        with self.assertRaises(FileNotFoundError):
            ProjectFile.load(self.root / "other.kicad_pro")
        for text in (
            "{",
            "[]",
            '{"schematic": {"top_level_sheets": [{"name": "x"}]}}',
        ):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(InvalidProjectError):
                    ProjectFile.load(self.path)

    def test_empty_model_reads_no_disk(self) -> None:
        target = self.root / "absent" / "new.kicad_pro"
        project_file = ProjectFile.empty(target)
        self.assertEqual(project_file.path, target)
        self.assertEqual(project_file.top_level_sheets, ())
        self.assertEqual(dict(project_file.text_variables), {})
        self.assertEqual(project_file.data, {})
        self.assertFalse(target.parent.exists())


class EmptyModelTests(unittest.TestCase):
    """An empty model needs no file; its save creates the file."""

    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_empty_models_touch_no_disk(self) -> None:
        absent = self.root / "absent"
        models = (
            LibraryTable.empty(absent / "sym-lib-table", "symbol"),
            LibraryTable.empty(absent / "fp-lib-table", "footprint"),
            SymbolLibrary.empty(absent / "New.kicad_sym"),
            SheetFile.empty(absent / "new.kicad_sch"),
            Footprint.empty(absent / "R_0603.kicad_mod"),
        )
        for model in models:
            with self.subTest(kind=type(model).__name__):
                self.assertFalse(model.is_modified)
                self.assertFalse(model.changed_on_disk())
        self.assertFalse(absent.exists())

    def test_empty_models_are_valid_to_write(self) -> None:
        for model in (
            LibraryTable.empty(self.root / "sym-lib-table", "symbol"),
            SymbolLibrary.empty(self.root / "New.kicad_sym"),
            SheetFile.empty(self.root / "new.kicad_sch"),
            Footprint.empty(self.root / "R_0603.kicad_mod"),
        ):
            with self.subTest(kind=type(model).__name__):
                model.validate()
                path = model.path
                self.assertFalse(path.exists())
                model.save()
                self.assertFalse(model.changed_on_disk())
                path.write_bytes(b"changed")
                self.assertTrue(model.changed_on_disk())

    def test_save_creates_the_file_and_a_load_reads_it_back(self) -> None:
        table = LibraryTable.empty(self.root / "fp-lib-table", "footprint")
        self.assertEqual(
            (table.library_type, table.scope, table.entries), ("footprint", None, ())
        )
        table.add_entry("Parts", "/parts.pretty")
        table.save()
        self.assertEqual(
            [e.nickname for e in LibraryTable.load(table.path).entries], ["Parts"]
        )

        library = SymbolLibrary.empty(self.root / "New.kicad_sym")
        self.assertEqual(library.symbols, ())
        library.create_symbol("A")
        library.save()
        self.assertEqual(
            [s.name for s in SymbolLibrary.load(library.path).symbols], ["A"]
        )

        sheet = SheetFile.empty(self.root / "new.kicad_sch")
        self.assertEqual((sheet.symbols, sheet.sheet_symbols), ((), ()))
        sheet.save()
        self.assertEqual(SheetFile.load(sheet.path).to_bytes(), sheet.to_bytes())

        footprint = Footprint.empty(self.root / "R_0603.kicad_mod")
        self.assertEqual(footprint.name, "R_0603")
        self.assertEqual(footprint.declared_name, "R_0603")
        self.assertEqual(footprint.attribute("Value").value, "R_0603")
        footprint.save()
        self.assertEqual(footprint.path.read_bytes(), footprint.to_bytes())
        self.assertFalse(footprint.changed_on_disk())

    def test_two_empty_sheet_files_have_different_root_uuids(self) -> None:
        first = SheetFile.empty(self.root / "a.kicad_sch").to_bytes()
        second = SheetFile.empty(self.root / "a.kicad_sch").to_bytes()
        self.assertNotEqual(first, second)

    def test_empty_footprint_refuses_an_invalid_name_or_suffix(self) -> None:
        for name in ("R.kicad_sym", " R.kicad_mod"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Footprint.empty(self.root / name)

    def test_empty_table_refuses_an_unknown_library_type(self) -> None:
        with self.assertRaises(ValueError):
            LibraryTable.empty(self.root / "x", "design_block")  # type: ignore[arg-type]


class NotImplementedSaveTests(unittest.TestCase):
    """Settings and ProjectFile have save and save_as, which raise first."""

    def test_save_and_save_as_raise_before_touching_disk(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            settings_path = root / "kicad_common.json"
            settings_path.write_text(json.dumps(COMMON), encoding="utf-8")
            project_path = root / "board.kicad_pro"
            project_path.write_text(json.dumps(PROJECT), encoding="utf-8")
            models = (
                Settings.load(settings_path),
                Settings.empty(root / "absent" / "kicad_common.json"),
                ProjectFile.load(project_path),
                ProjectFile.empty(root / "absent" / "new.kicad_pro"),
            )
            before = {p: p.read_bytes() for p in (settings_path, project_path)}
            for model in models:
                for call, name in (
                    (model.save, "save"),
                    (lambda m=model: m.save_as(root / "copy"), "save_as"),
                ):
                    with (
                        self.subTest(kind=type(model).__name__, call=name),
                        self.assertRaises(OperationNotImplementedError) as caught,
                    ):
                        call()
                    self.assertNotIsInstance(
                        caught.exception, FileKindNotImplementedError
                    )
                    self.assertIn(
                        f"{type(model).__name__}.{name}", str(caught.exception)
                    )
            self.assertEqual({p: p.read_bytes() for p in before}, before)
            self.assertEqual(
                sorted(p.name for p in root.iterdir()),
                ["board.kicad_pro", "kicad_common.json"],
            )

    def test_one_class_catches_every_not_implemented_gap(self) -> None:
        self.assertTrue(
            issubclass(FileKindNotImplementedError, OperationNotImplementedError)
        )
        self.assertTrue(issubclass(OperationNotImplementedError, NotImplementedError))


class PlaceholderTests(unittest.TestCase):
    def test_every_placeholder_raises_before_touching_disk(self) -> None:
        with TemporaryDirectory() as temp:
            absent = Path(temp) / "absent"
            for kind, name in (
                (Board, "board.kicad_pcb"),
                (DrawingSheet, "page.kicad_wks"),
                (DesignRules, "board.kicad_dru"),
                (ProjectLocalSettings, "board.kicad_prl"),
                (Jobset, "out.kicad_jobset"),
                (DesignBlockLibraryTable, "design-block-lib-table"),
            ):
                for call in (kind.load, kind.empty):
                    with self.subTest(kind=kind.__name__, call=call.__name__):
                        with self.assertRaises(FileKindNotImplementedError) as caught:
                            call(absent / name)
                        self.assertIsInstance(caught.exception, NotImplementedError)
                        self.assertIn(kind.__name__, str(caught.exception))
            self.assertFalse(absent.exists())


if __name__ == "__main__":
    unittest.main()
