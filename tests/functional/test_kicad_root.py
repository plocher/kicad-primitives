"""Level 1: the KiCad version and config directory (#99), and the KiCad root
with its library collections (#92) (ADR 0010 D4).
"""

import json
import os
import platform
import shutil
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.footprints import Footprint, FootprintLibrary
from kicad_primitives.kicad import (
    KiCad,
    LoadedFootprintLibrary,
    config_dir,
    kicad_version,
)
from kicad_primitives.settings import (
    InvalidSettingsError,
    KicadCliConfigError,
    KicadVersionError,
    Settings,
)
from kicad_primitives.symbols import SymbolLibrary
from kicad_primitives.tables import (
    LibraryTable,
    MissingLibraryError,
)
from tests.kicad_stub import fake_kicad_cli, no_kicad_installed

FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "footprints" / "Fixture.pretty"
)
SYMBOLS = b'(kicad_symbol_lib (version 20251024) (symbol "A" (property "Note" "x")))'


def _row(name: str, uri: str, kind: str = "KiCad") -> str:
    return f'  (lib (name "{name}") (type "{kind}") (uri "{uri}") (options "") (descr ""))\n'


def _restore_environment(test: unittest.TestCase) -> None:
    saved = dict(os.environ)
    test.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))


@unittest.skipIf(platform.system() == "Windows", "shell stand-in is POSIX")
class KicadVersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        _restore_environment(self)
        self.home = self.root / "home"
        self.home.mkdir()
        os.environ["KICAD_CONFIG_HOME"] = str(self.home)

    def test_installed_kicad_wins_over_config_dirs(self) -> None:
        (self.home / "9.0").mkdir()
        cli = fake_kicad_cli(self.root, "10.0.7")
        self.assertEqual(kicad_version(kicad_cli=cli, use_cache=False), "10.0")
        os.environ["KICAD_CLI"] = str(cli)
        self.assertEqual(kicad_version(), "10.0")

    def test_without_kicad_the_newest_config_dir_wins_tables_or_not(self) -> None:
        for name in ("8.0", "9.0"):
            (self.home / name).mkdir()
        (self.home / "8.0" / "sym-lib-table").write_text("(sym_lib_table)")
        with no_kicad_installed():
            self.assertEqual(kicad_version(), "9.0")

    def test_without_kicad_or_config_dirs_the_target_wins(self) -> None:
        with no_kicad_installed():
            self.assertEqual(kicad_version(), "10.0")

    def test_a_configured_but_invalid_kicad_cli_raises(self) -> None:
        (self.home / "9.0").mkdir()
        with self.assertRaises(KicadCliConfigError):
            kicad_version(kicad_cli=self.root / "missing")
        os.environ["KICAD_CLI"] = str(self.root / "missing")
        with self.assertRaises(KicadCliConfigError):
            config_dir()

    def test_an_explicit_version_overrides_all_and_runs_nothing(self) -> None:
        (self.home / "9.0").mkdir()
        with patch("kicad_primitives.kicad.kicad_cli_version") as ask:
            self.assertEqual(kicad_version("8.0"), "8.0")
        ask.assert_not_called()
        for bad in ("10", "ten.0", "10.0.1", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                kicad_version(bad)

    def test_use_cache_passes_through(self) -> None:
        with patch(
            "kicad_primitives.kicad.kicad_cli_version", return_value="9.0"
        ) as ask:
            kicad_version(use_cache=False)
        ask.assert_called_once_with(None, use_cache=False)

    def test_a_broken_kicad_cli_is_not_guessed_around(self) -> None:
        cli = fake_kicad_cli(self.root, "garbage")
        with self.assertRaises(KicadVersionError):
            kicad_version(kicad_cli=cli, use_cache=False)


class ConfigDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        _restore_environment(self)

    def test_kicad_config_home_gets_the_version_directory(self) -> None:
        os.environ["KICAD_CONFIG_HOME"] = str(self.root)
        self.assertEqual(config_dir("10.0"), self.root / "10.0")
        self.assertFalse((self.root / "10.0").exists())

    def test_without_kicad_the_version_comes_from_the_hint_base(self) -> None:
        os.environ["KICAD_CONFIG_HOME"] = str(self.root)
        (self.root / "9.0").mkdir()
        with no_kicad_installed():
            self.assertEqual(config_dir(), self.root / "9.0")

    @unittest.skipIf(platform.system() == "Windows", "HOME layout is POSIX")
    def test_without_the_hint_the_platform_base_is_used(self) -> None:
        os.environ.pop("KICAD_CONFIG_HOME", None)
        os.environ.pop("XDG_CONFIG_HOME", None)
        os.environ["HOME"] = str(self.root)
        base = (
            self.root / "Library" / "Preferences" / "kicad"
            if platform.system() == "Darwin"
            else self.root / ".config" / "kicad"
        )
        with no_kicad_installed():
            self.assertEqual(config_dir(), base / "10.0")
            (base / "9.0").mkdir(parents=True)
            self.assertEqual(config_dir(), base / "9.0")
        self.assertEqual(config_dir("8.0"), base / "8.0")


class RootCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.config = self.root / "10.0"
        self.config.mkdir()
        self.libs = self.root / "libs"
        self.libs.mkdir()
        (self.libs / "Parts.kicad_sym").write_bytes(SYMBOLS)
        shutil.copytree(FIXTURE, self.libs / "Fixture.pretty")
        nested = self.root / "nested-sym-table"
        nested.write_text(
            "(sym_lib_table\n"
            + _row("Nested", str(self.libs / "Parts.kicad_sym"))
            + ")\n",
            encoding="utf-8",
        )
        (self.config / "sym-lib-table").write_text(
            "(sym_lib_table\n"
            + _row("Parts", "${LIBS}/Parts.kicad_sym")
            + _row("Bundle", str(nested), "Table")
            + ")\n",
            encoding="utf-8",
        )
        (self.config / "fp-lib-table").write_text(
            "(fp_lib_table\n" + _row("Fixture", "${LIBS}/Fixture.pretty") + ")\n",
            encoding="utf-8",
        )
        (self.config / "kicad_common.json").write_text(
            json.dumps({"environment": {"vars": {"LIBS": str(self.libs)}}}),
            encoding="utf-8",
        )

    def begin(self) -> KiCad:
        return KiCad.begin(
            Settings.load(self.config / "kicad_common.json"),
            LibraryTable.load(self.config / "sym-lib-table"),
            LibraryTable.load(self.config / "fp-lib-table"),
            environment={},
            base_directory=self.root,
        )


class KiCadRootTests(RootCase):
    def test_begin_loads_no_files_and_uses_given_values(self) -> None:
        settings = Settings.empty(self.root / "absent" / "kicad_common.json")
        symbols = LibraryTable.empty(self.root / "absent" / "sym-lib-table", "symbol")
        footprints = LibraryTable.empty(
            self.root / "absent" / "fp-lib-table", "footprint"
        )
        with (
            patch.dict(os.environ, {"KICAD_FROM_PROCESS": "/no"}),
            patch("pathlib.Path.read_bytes", side_effect=AssertionError("read")),
        ):
            root = KiCad.begin(
                settings,
                symbols,
                footprints,
                environment={"KICAD_GIVEN": "/yes"},
                base_directory=self.root,
            )
        self.assertIs(root.settings, settings)
        self.assertIs(root.symbol_table, symbols)
        self.assertIs(root.footprint_table, footprints)
        self.assertEqual(root.path_variables["KICAD_GIVEN"], "/yes")
        self.assertNotIn("KICAD_FROM_PROCESS", root.path_variables)
        self.assertEqual(root.config_dir, self.root / "absent")
        self.assertEqual(root.base_directory, self.root)
        self.assertEqual(
            (root.scope_of(symbols), root.scope_of(footprints)), ("global", "global")
        )
        self.assertFalse(hasattr(symbols, "scope"))  # level 0 has no membership
        self.assertFalse((self.root / "absent").exists())

    def test_begin_defaults_read_the_process_once(self) -> None:
        def parts() -> tuple[Settings, LibraryTable, LibraryTable]:
            return (
                Settings.empty(self.config / "kicad_common.json"),
                LibraryTable.empty(self.root / "s", "symbol"),
                LibraryTable.empty(self.root / "f", "footprint"),
            )

        with patch.dict(os.environ, {"KICAD_FROM_PROCESS": "/yes"}), chdir(self.libs):
            defaulted = KiCad.begin(*parts())
            empty = KiCad.begin(*parts(), environment={})
        self.assertEqual(defaulted.path_variables["KICAD_FROM_PROCESS"], "/yes")
        self.assertNotIn("KICAD_FROM_PROCESS", empty.path_variables)
        self.assertEqual(defaulted.base_directory, self.libs)  # kept after chdir
        defaulted.symbol_table.add_entry("Rel", "Parts.kicad_sym")
        self.assertEqual(
            defaulted.symbol_libraries.entry("Rel").resolved_path,
            self.libs / "Parts.kicad_sym",
        )

    def test_begin_refuses_wrong_or_already_joined_parts(self) -> None:
        settings = Settings.empty(self.config / "kicad_common.json")
        symbols = LibraryTable.empty(self.config / "sym-lib-table", "symbol")
        footprints = LibraryTable.empty(self.config / "fp-lib-table", "footprint")
        with self.assertRaises(ValueError):
            KiCad.begin(settings, footprints, symbols)
        with self.assertRaises(TypeError):
            KiCad.begin(None, symbols, footprints)  # type: ignore[arg-type]
        KiCad.begin(settings, symbols, footprints)
        with self.assertRaises(ValueError):
            KiCad.begin(
                settings, symbols, LibraryTable.empty(self.root / "f", "footprint")
            )
        with self.assertRaises(TypeError):
            KiCad(settings, None, _key=None)  # type: ignore[arg-type]

    def test_load_builds_the_root_from_a_config_dir_including_an_empty_one(
        self,
    ) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        root = KiCad.load(empty)
        self.assertEqual(root.symbol_libraries.nicknames, ())
        self.assertEqual(root.settings.data, {})
        self.assertFalse(any(empty.iterdir()))
        with chdir(self.root):
            loaded = KiCad.load(self.config)
        self.assertEqual(loaded.base_directory, self.root)
        self.assertEqual(loaded.path_variables["LIBS"], str(self.libs))
        self.assertEqual(loaded.path_variables["KICAD_CONFIG_HOME"], str(self.config))
        self.assertEqual(loaded.symbol_libraries.nicknames, ("Nested", "Parts"))

    def test_load_refuses_invalid_settings(self) -> None:
        (self.config / "kicad_common.json").write_text("{", encoding="utf-8")
        with self.assertRaises(InvalidSettingsError):
            KiCad.load(self.config)

    def test_tables_follow_nested_includes_in_order(self) -> None:
        root = self.begin()
        tables = root.symbol_tables
        self.assertIs(tables[0], root.symbol_table)
        self.assertEqual(
            [t.path.name for t in tables], ["sym-lib-table", "nested-sym-table"]
        )
        self.assertEqual(root.scope_of(tables[1]), "global")
        self.assertIsNone(root.scope_of(LibraryTable.load(tables[1].path)))


class SymbolLibrariesTests(RootCase):
    def test_nickname_loads_on_first_use_and_returns_the_same_object(self) -> None:
        root = self.begin()
        libraries = root.symbol_libraries
        with patch.object(SymbolLibrary, "load", wraps=SymbolLibrary.load) as load:
            self.assertEqual(libraries.nicknames, ("Nested", "Parts"))
            self.assertTrue("Parts" in libraries)
            self.assertEqual(
                libraries.entry("Parts").resolved_path, self.libs / "Parts.kicad_sym"
            )
            load.assert_not_called()  # listing and lookup load no library
            parts = libraries["Parts"]
            self.assertIs(libraries["Parts"], parts)
            self.assertIs(libraries["Nested"], parts)  # same file, same model
            load.assert_called_once()
        self.assertIs(parts.symbol("A"), parts.symbol("A"))
        self.assertEqual(libraries.loaded, (parts,))
        self.assertIn(libraries.nickname_of(parts), ("Nested", "Parts"))
        with self.assertRaises(MissingLibraryError):
            libraries["Missing"]
        with self.assertRaises(KeyError):
            libraries["Missing"]
        self.assertIsNot(self.begin().symbol_libraries["Parts"], parts)  # two models

    def test_by_path_joins_marked_not_in_a_table_without_changing_the_table(
        self,
    ) -> None:
        root = self.begin()
        extra = self.libs / "Extra.kicad_sym"
        extra.write_bytes(SYMBOLS)
        before = (self.config / "sym-lib-table").read_bytes()
        library = root.symbol_libraries.load(extra)
        self.assertIs(root.symbol_libraries.load(str(extra)), library)
        self.assertIsNone(root.symbol_libraries.nickname_of(library))
        self.assertIs(
            root.symbol_libraries.load(self.libs / "Parts.kicad_sym"),
            root.symbol_libraries["Parts"],
        )
        self.assertEqual((self.config / "sym-lib-table").read_bytes(), before)
        root.symbol_libraries.add(library, table=root.symbol_table)
        self.assertEqual(root.symbol_libraries.nickname_of(library), "Extra")
        self.assertEqual((self.config / "sym-lib-table").read_bytes(), before)
        with self.assertRaises(ValueError):
            root.symbol_libraries.nickname_of(SymbolLibrary.load(extra))


class FootprintLibrariesTests(RootCase):
    def test_a_loaded_library_keeps_one_live_footprint_per_file(self) -> None:
        root = self.begin()
        library = root.footprint_libraries["Fixture"]
        self.assertIsInstance(library, LoadedFootprintLibrary)
        self.assertIs(root.footprint_libraries["Fixture"], library)
        self.assertEqual(library.name, "Fixture")
        self.assertIn("R_0603", [s.name for s in library.contents.summaries])
        footprint = library.footprint("R_0603")
        self.assertIs(library.footprint("R_0603"), footprint)
        self.assertEqual(library.footprints, (footprint,))
        self.assertFalse(library.is_modified)
        footprint.set_attribute("Note", "pending")
        self.assertTrue(library.is_modified)
        self.assertTrue(root.footprint_libraries.is_modified)
        with self.assertRaises(KeyError):
            library.footprint("Missing")
        footprint.save_as(self.root / "Elsewhere.kicad_mod")
        self.assertEqual(library.footprints, ())  # it left this library
        self.assertIsNot(library.footprint("R_0603"), footprint)

    def test_load_by_path_needs_no_root_and_the_collection_has_the_type(
        self,
    ) -> None:
        library = LoadedFootprintLibrary.load(self.libs / "Fixture.pretty")
        self.assertIsInstance(library, LoadedFootprintLibrary)
        self.assertIsNot(LoadedFootprintLibrary.load(library.path), library)
        self.assertIsInstance(
            self.begin().footprint_libraries.load(library.path), LoadedFootprintLibrary
        )
        with self.assertRaises(NotADirectoryError):
            LoadedFootprintLibrary.load(self.root / "missing.pretty")

    def test_rename_of_a_live_footprint_is_pending_until_save(self) -> None:
        library = LoadedFootprintLibrary.load(self.libs / "Fixture.pretty")
        old_file = library.path / "R_0603.kicad_mod"
        original = old_file.read_bytes()
        live = library.footprint("R_0603")
        live.set_attribute("Note", "pending")
        library.rename("R_0603", "R_0603_New")
        # Nothing on disk changed; the live model carries the rename.
        self.assertEqual(old_file.read_bytes(), original)
        self.assertFalse((library.path / "R_0603_New.kicad_mod").exists())
        self.assertIs(library.footprint("R_0603_New"), live)
        self.assertEqual(
            (live.name, live.declared_name, live.attribute("Value").value),
            ("R_0603_New", "R_0603_New", "R_0603_New"),
        )
        self.assertTrue(live.is_modified and library.is_modified)
        with self.assertRaises(KeyError):
            library.footprint("R_0603")  # renamed; pending
        library.save("R_0603_New")  # KiCad: write the new file, then delete old
        self.assertFalse(old_file.exists())
        written = (library.path / "R_0603_New.kicad_mod").read_bytes()
        self.assertIn(b'(footprint "R_0603_New"', written)
        self.assertIn(b'"Note" "pending"', written)
        self.assertFalse(live.is_modified)
        names = [s.name for s in library.contents.summaries]
        self.assertIn("R_0603_New", names)
        self.assertNotIn("R_0603", names)

    def test_rename_of_a_footprint_not_live_is_the_level0_rename(self) -> None:
        library = LoadedFootprintLibrary.load(self.libs / "Fixture.pretty")
        with patch.object(
            FootprintLibrary, "rename", wraps=library.contents.rename
        ) as level0:
            library.rename("Legacy", "Legacy_New")
        level0.assert_called_once_with("Legacy", "Legacy_New")
        self.assertFalse((library.path / "Legacy.kicad_mod").exists())
        self.assertTrue((library.path / "Legacy_New.kicad_mod").exists())

    def test_case_only_rename_of_a_live_footprint_saves(self) -> None:
        library = LoadedFootprintLibrary.load(self.libs / "Fixture.pretty")
        library.footprint("R_0603")
        library.rename("R_0603", "r_0603")
        library.save("r_0603")
        self.assertEqual(
            [p.name for p in library.path.iterdir() if p.stem.lower() == "r_0603"],
            ["r_0603.kicad_mod"],
        )

    def test_live_rename_refuses_an_existing_name(self) -> None:
        library = LoadedFootprintLibrary.load(self.libs / "Fixture.pretty")
        live = library.footprint("Legacy")
        with self.assertRaises(FileExistsError):
            library.rename("Legacy", "Ganged_A1_B12")
        self.assertIs(library.footprint("Legacy"), live)
        self.assertFalse(live.is_modified)
        with self.assertRaises(KeyError):
            library.rename("Missing", "X")
        with self.assertRaises(KeyError):
            library.save("Missing")

    def test_delete_drops_the_live_footprint_without_a_stale_error(self) -> None:
        library = self.begin().footprint_libraries["Fixture"]
        live = library.footprint("Legacy")
        library.delete("Legacy")
        self.assertEqual(library.footprints, ())
        self.assertFalse((library.path / "Legacy.kicad_mod").exists())
        self.assertTrue(live.changed_on_disk())
        self.assertIsInstance(live, Footprint)
        live.to_bytes()  # still a valid level-0 model
        with self.assertRaises(KeyError):
            library.footprint("Legacy")


if __name__ == "__main__":
    unittest.main()
