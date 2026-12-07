"""Public single-file safety contracts; all filesystem output is disposable."""

import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.symbols import (
    SymbolLibrary,
    UnsupportedOperationError,
)

ORIGINAL = b'(kicad_symbol_lib (version 20251024) (symbol "A" (property "Note" "old")))'


class PersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "Example.kicad_sym"
        self.path.write_bytes(ORIGINAL)
        self.library = SymbolLibrary.open(self.path)

    def test_bare_save_writes_over_an_external_change(self) -> None:
        """ADR 0010 D3: save checks nothing and always writes the model."""
        self.library.discard()
        for edit in (False, True):
            with self.subTest(edit=edit):
                self.path.write_bytes(ORIGINAL)
                library = SymbolLibrary.open(self.path)
                if edit:
                    library.symbol("A").set_attribute("Note", "mine")
                foreign = ORIGINAL.replace(b'"old"', b'"someone else"')
                self.path.write_bytes(foreign)
                library.save()
                expected = ORIGINAL.replace(b'"old"', b'"mine"') if edit else ORIGINAL
                self.assertEqual(self.path.read_bytes(), expected)
                self.assertFalse(self.path.with_suffix(".bak").exists())
                library.discard()

    def test_changed_on_disk_is_a_separate_query_refreshed_by_save(self) -> None:
        self.assertFalse(self.library.changed_on_disk())
        foreign = ORIGINAL.replace(b'"old"', b'"other"')
        self.path.write_bytes(foreign)
        self.assertTrue(self.library.changed_on_disk())
        self.library.symbol("A").set_attribute("Note", "mine")
        self.library.save()
        self.assertFalse(self.library.changed_on_disk())
        self.path.unlink()
        self.assertTrue(self.library.changed_on_disk())

    def test_save_runs_no_validate_and_validate_is_public(self) -> None:
        symbol = self.library.symbol("A")
        symbol.set_attribute("Note", "mine")
        symbol.set_attribute("Note", "old")
        self.assertEqual(self.library.to_bytes(), ORIGINAL)
        self.assertTrue(self.library.is_modified)
        self.library.validate()
        with patch.object(
            SymbolLibrary, "validate", side_effect=AssertionError("hidden validate")
        ):
            self.library.save()
        self.assertFalse(self.library.is_modified)

    def test_backup_copies_the_disk_bytes_to_native_bak(self) -> None:
        backup = self.path.with_suffix(".bak")
        self.library.symbol("A").set_attribute("Note", "mine")
        foreign = ORIGINAL.replace(b'"old"', b'"someone else"')
        self.path.write_bytes(foreign)
        self.assertEqual(self.library.backup(), backup.resolve())
        # The backup holds the bytes on disk, not the edits in memory.
        self.assertEqual(backup.read_bytes(), foreign)
        self.assertFalse(self.path.with_name(self.path.name + ".bak").exists())
        self.library.save()
        self.assertEqual(backup.read_bytes(), foreign)  # save makes no backup
        self.library.backup()  # an existing backup is replaced
        self.assertEqual(backup.read_bytes(), self.path.read_bytes())
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.library.backup()

    def test_backup_refuses_unsafe_existing_backups(self) -> None:
        backup = self.path.with_suffix(".bak")
        backup.symlink_to(self.path.with_name("elsewhere"))
        with self.assertRaises(UnsupportedOperationError):
            self.library.backup()
        backup.unlink()
        backup.write_bytes(b"old backup")
        backup.chmod(0o444)
        self.addCleanup(backup.chmod, 0o644)
        with self.assertRaises(PermissionError):
            self.library.backup()
        self.assertEqual(backup.read_bytes(), b"old backup")

    def test_mode_is_preserved_and_baseline_updates_after_save(self) -> None:
        self.path.chmod(0o640)
        self.library.symbol("A").set_attribute("Note", "one")
        self.library.save()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        first = self.path.read_bytes()
        self.library.save()
        self.assertEqual(self.path.read_bytes(), first)
        self.library.symbol("A").set_attribute("Note", "two")
        self.library.save()
        self.assertEqual(self.path.read_bytes(), ORIGINAL.replace(b'"old"', b'"two"'))

    def test_replacement_failure_preserves_original_and_can_retry(self) -> None:
        self.library.symbol("A").set_attribute("Note", "new")
        with (
            patch(
                "kicad_primitives._symbol_persist.os.replace",
                side_effect=OSError("failed"),
            ),
            self.assertRaises(OSError),
        ):
            self.library.save()
        self.assertEqual(self.path.read_bytes(), ORIGINAL)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.library.save()
        self.assertEqual(self.path.read_bytes(), ORIGINAL.replace(b'"old"', b'"new"'))

    def test_flush_failure_does_not_truncate_source_or_leave_temp_file(self) -> None:
        self.library.symbol("A").set_attribute("Note", "new")
        with (
            patch(
                "kicad_primitives._symbol_persist.os.fsync",
                side_effect=OSError("failed"),
            ),
            self.assertRaises(OSError),
        ):
            self.library.save()
        self.assertEqual(self.path.read_bytes(), ORIGINAL)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_deleted_file_is_written_again_with_its_old_mode(self) -> None:
        self.path.chmod(0o640)
        self.library.discard()
        for edit in (False, True):
            with self.subTest(edit=edit):
                library = SymbolLibrary.open(self.path)
                if edit:
                    library.symbol("A").set_attribute("Note", "new")
                expected = library.to_bytes()
                self.path.unlink()
                library.save()  # An unchanged model is not lost either.
                self.assertEqual(self.path.read_bytes(), expected)
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
                library.discard()

    def test_links_are_readable_but_not_replaced(self) -> None:
        self.library.discard()
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                link = self.path.with_name(f"{kind}.kicad_sym")
                if kind == "symlink":
                    link.symlink_to(self.path)
                else:
                    os.link(self.path, link)
                try:
                    library = SymbolLibrary.open(link)
                    library.symbol("A").set_attribute("Note", "new")
                    with self.assertRaises(UnsupportedOperationError):
                        library.save()
                    self.assertEqual(self.path.read_bytes(), ORIGINAL)
                    self.assertEqual(link.read_bytes(), ORIGINAL)
                    library.discard()
                finally:
                    link.unlink()

    def test_readonly_permissions_are_not_bypassed_with_directory_replace(self) -> None:
        self.path.chmod(0o444)
        self.addCleanup(self.path.chmod, 0o644)
        self.library.symbol("A").set_attribute("Note", "new")
        with self.assertRaises(PermissionError):
            self.library.save()
        self.assertEqual(self.path.read_bytes(), ORIGINAL)


if __name__ == "__main__":
    unittest.main()
