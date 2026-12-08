"""Symbol-library persistence: save, save-as, and backup on a loaded model (ADR 0010)."""

import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.symbols import SymbolLibrary, UnsupportedOperationError

ORIGINAL = (
    b'(kicad_symbol_lib (version 20251024) (symbol "A" (property "Note" "old")'
    b' (symbol "A_1_1" (pin passive line (at 0 0 0) (length 1)'
    b' (name "P") (number "1")))))'
)


class LibraryLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / "Parts.kicad_sym"
        self.path.write_bytes(ORIGINAL)
        self.library = SymbolLibrary.load(self.path)

    def test_save_as_rebinds_current_handles_and_does_not_write_original(self) -> None:
        self.path.chmod(0o640)
        symbol = self.library.symbol("A")
        symbol.set_attribute("Note", "copy")
        destination = self.root / "New.kicad_sym"
        self.library.save_as(destination)
        self.assertEqual(self.library.path, destination)
        self.assertIs(self.library.symbol("A"), symbol)
        self.assertEqual(
            destination.read_bytes(), ORIGINAL.replace(b'"old"', b'"copy"')
        )
        self.assertEqual(self.path.read_bytes(), ORIGINAL)
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        self.assertFalse(self.library.is_modified)
        self.assertFalse(destination.with_suffix(".bak").exists())

    def test_saves_make_no_backup_and_a_repeat_save_keeps_the_bytes(
        self,
    ) -> None:
        self.path.chmod(0o640)
        backup = self.path.with_suffix(".bak")
        self.library.symbol("A").set_attribute("Note", "first")
        self.library.save()
        self.assertFalse(backup.exists())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        before = self.path.read_bytes()
        self.library.save()  # Every save writes; the bytes are the same.
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(backup.exists())

    def test_save_as_failure_keeps_identity_and_pending_edits(self) -> None:
        destination = self.root / "existing.kicad_sym"
        destination.write_bytes(b"do not replace")
        with self.assertRaises(FileExistsError):
            self.library.save_as(destination)
        self.assertFalse(self.library.is_modified)
        self.assertEqual(self.library.path, self.path)
        self.library.symbol("A").set_attribute("Note", "pending")
        pending = self.library.to_bytes()
        fresh = self.root / "new.kicad_sym"
        with (
            patch(
                "kicad_primitives._symbol_persist.os.fsync",
                side_effect=OSError("failed"),
            ),
            self.assertRaises(OSError),
        ):
            self.library.save_as(fresh)
        self.assertEqual(self.library.path, self.path)
        self.assertEqual(self.library.to_bytes(), pending)
        self.assertTrue(self.library.is_modified)
        self.assertEqual(self.path.read_bytes(), ORIGINAL)
        self.assertEqual(destination.read_bytes(), b"do not replace")
        self.assertFalse(fresh.exists())
        self.assertFalse(any(p.suffix == ".tmp" for p in self.root.iterdir()))

    def test_save_as_forks_readonly_and_linked_sources_but_rejects_unsafe_destinations(
        self,
    ) -> None:
        home = self.root / "readonly-source"
        home.mkdir()
        original = home / "Parts.kicad_sym"
        original.write_bytes(ORIGINAL)
        original.chmod(0o444)
        home.chmod(0o555)
        self.addCleanup(home.chmod, 0o755)
        for kind in ("readonly", "symlink", "hardlink"):
            with self.subTest(kind=kind):
                source = self.root / f"{kind}.kicad_sym"
                if kind == "readonly":
                    source = original
                elif kind == "symlink":
                    source.symlink_to(original)
                else:
                    os.link(original, source)
                library = SymbolLibrary.load(source)
                library.symbol("A").set_attribute("Note", "fork")
                destination = self.root / f"{kind}-fork.kicad_sym"
                library.save_as(destination)
                self.assertEqual(source.read_bytes(), ORIGINAL)
                self.assertEqual(original.read_bytes(), ORIGINAL)
                self.assertEqual(stat.S_IMODE(original.stat().st_mode), 0o444)
                self.assertIn(b'"fork"', destination.read_bytes())
                self.assertFalse(destination.with_suffix(".bak").exists())
        linked_parent = self.root / "linked-parent"
        linked_parent.symlink_to(home, target_is_directory=True)
        destination_link = self.root / "destination-link"
        destination_link.symlink_to(self.root / "missing")
        for destination in (
            destination_link,
            linked_parent / "new.kicad_sym",
            home / "new.kicad_sym",
            self.root / "absent" / "new.kicad_sym",
        ):
            with self.subTest(destination=destination):
                with self.assertRaises((OSError, RuntimeError, ValueError)):
                    self.library.save_as(destination)
                self.assertEqual(self.library.path, self.path)
        self.assertTrue(destination_link.is_symlink())
        self.assertEqual(original.read_bytes(), ORIGINAL)

    def test_unsafe_backup_destinations_are_refused_without_a_write(self) -> None:
        backup = self.path.with_suffix(".bak")
        victim = self.root / "victim"
        victim.write_bytes(b"do not touch")
        self.library.symbol("A").set_attribute("Note", "pending")
        for kind in ("symlink", "hardlink", "readonly", "directory"):
            with self.subTest(kind=kind):
                if kind == "symlink":
                    backup.symlink_to(victim)
                elif kind == "hardlink":
                    os.link(victim, backup)
                elif kind == "readonly":
                    backup.write_bytes(b"prior")
                    backup.chmod(0o444)
                else:
                    backup.mkdir()
                try:
                    with self.assertRaises((OSError, UnsupportedOperationError)):
                        self.library.backup()
                    self.assertEqual(self.path.read_bytes(), ORIGINAL)
                    self.assertEqual(victim.read_bytes(), b"do not touch")
                    self.assertTrue(self.library.is_modified)
                finally:
                    if kind == "directory":
                        backup.rmdir()
                    else:
                        if kind == "readonly":
                            backup.chmod(0o644)
                        backup.unlink()
        collision = self.root / "Collision.bak"
        collision.write_bytes(ORIGINAL)
        library = SymbolLibrary.load(collision)
        with self.assertRaises(UnsupportedOperationError):
            library.backup()
        self.assertEqual(collision.read_bytes(), ORIGINAL)
