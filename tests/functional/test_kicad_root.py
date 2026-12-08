"""Level 1: the KiCad version and the configuration directory (ADR 0010 D4, #99)."""

import os
import platform
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.kicad import config_dir, kicad_version
from kicad_primitives.settings import KicadVersionError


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
        self.missing = self.root / "no-kicad-cli"

    def cli(self, output: str, status: int = 0) -> Path:
        cli = self.root / "kicad-cli"
        cli.write_text(f"#!/bin/sh\necho {output}\nexit {status}\n", encoding="utf-8")
        cli.chmod(0o755)
        return cli

    def test_installed_kicad_wins_over_config_dirs(self) -> None:
        (self.home / "9.0").mkdir()
        self.assertEqual(kicad_version(kicad_cli=self.cli("10.0.7")), "10.0")

    def test_without_kicad_the_newest_config_dir_wins(self) -> None:
        for name in ("8.0", "9.0"):
            (self.home / name).mkdir()
        self.assertEqual(kicad_version(kicad_cli=self.missing), "9.0")

    def test_without_kicad_or_config_dirs_the_target_wins(self) -> None:
        self.assertEqual(kicad_version(kicad_cli=self.missing), "10.0")

    def test_an_explicit_version_overrides_all_and_runs_nothing(self) -> None:
        (self.home / "9.0").mkdir()
        with patch("kicad_primitives.kicad.installed_kicad_version") as ask:
            self.assertEqual(kicad_version("8.0", kicad_cli=self.cli("10.0.7")), "8.0")
        ask.assert_not_called()
        for bad in ("10", "ten.0", "10.0.1", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                kicad_version(bad)

    def test_ask_kicad_false_skips_the_installed_kicad(self) -> None:
        (self.home / "9.0").mkdir()
        with patch("kicad_primitives.kicad.installed_kicad_version") as ask:
            self.assertEqual(kicad_version(ask_kicad=False), "9.0")
        ask.assert_not_called()

    def test_a_broken_kicad_cli_is_not_guessed_around(self) -> None:
        with self.assertRaises(KicadVersionError):
            kicad_version(kicad_cli=self.cli("garbage"))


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
        self.assertEqual(config_dir(ask_kicad=False), self.root / "9.0")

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
        self.assertEqual(config_dir(ask_kicad=False), base / "10.0")
        (base / "9.0").mkdir(parents=True)
        self.assertEqual(config_dir(ask_kicad=False), base / "9.0")
        self.assertEqual(config_dir("8.0"), base / "8.0")


if __name__ == "__main__":
    unittest.main()
