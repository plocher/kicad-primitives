"""Footprint level 0: one file per model, and a directory table of contents.

Fixture provenance: ``tests/fixtures/footprints/Fixture.pretty`` holds
hand-written KiCad 10 (format 20260206) files shaped like the installed
library files, plus a legacy-format, a future-format, and a broken file.
KiCad 10.0.1 ``kicad-cli fp export svg`` renders every valid fixture.

Lifted from EagleLib2KiCad (behavior only): footprint identity is the file
stem, listing is sorted by stem, and ``pad_count`` is the raw pad node count.
"""

import os
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.footprints import (
    Footprint,
    FootprintLibrary,
    FootprintRenameError,
    FootprintSummary,
    InvalidFootprintError,
    Pad,
    PadDrill,
    UnsupportedOperationError,
    matches_filters,
)

FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "footprints" / "Fixture.pretty"
)
VALID = (
    "Connector_1x02_MP",
    "Ganged_A1_B12",
    "Legacy",
    "Mismatch",
    "MountingHole_3.2mm_M3",
    "R_0603",
)


class FootprintCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # The temp root is left unresolved on purpose: macOS puts it under a
        # symlink, and the library must bind to the resolved real path.
        self.root = Path(self.temp.name)
        self.real_root = self.root.resolve()
        shutil.copytree(FIXTURE, self.root / "Fixture.pretty")
        self.library = FootprintLibrary.load(self.root / "Fixture.pretty")
        self.path = self.library.path

    def load(self, name: str) -> Footprint:
        return Footprint.load(self.path / f"{name}.kicad_mod")

    def read(self, name: str) -> bytes:
        return (self.path / f"{name}.kicad_mod").read_bytes()


class SummaryTests(FootprintCase):
    def test_summaries_are_sorted_stems_and_failures_are_reported_separately(
        self,
    ) -> None:
        self.assertEqual(tuple(s.name for s in self.library.summaries), VALID)
        self.assertEqual(
            [(f.name, f.error.split(":")[0]) for f in self.library.failures],
            [
                ("Broken", "InvalidFootprintError"),
                ("Future", "UnsupportedOperationError"),
            ],
        )
        self.assertEqual(self.library.name, "Fixture")
        self.assertEqual(self.library.path, self.real_root / "Fixture.pretty")
        self.assertTrue(self.library.path.is_absolute())
        for summary in self.library.summaries:
            self.assertIsInstance(summary, FootprintSummary)
            self.assertEqual(summary.path, self.path / f"{summary.name}.kicad_mod")

    def test_summary_fields_follow_the_file(self) -> None:
        r = self.library.summary("R_0603")
        self.assertEqual(r.declared_name, "R_0603")
        self.assertEqual(r.version, 20260206)
        self.assertEqual(
            r.description, 'Resistor SMD 0603 (1608 Metric), "square" ends'
        )
        self.assertEqual(r.tags, "resistor 0603")
        self.assertEqual(r.footprint_type, "smd")
        self.assertEqual(r.flags, frozenset())
        self.assertEqual(
            [(a.name, a.value, a.layer, a.hidden) for a in r.attributes],
            [
                ("Reference", "REF**", "F.SilkS", False),
                ("Value", "R_0603", "F.Fab", False),
                ("KiLib_Generator", "SMD_2terminal_chip_molded", "F.SilkS", True),
            ],
        )
        self.assertEqual(r.attribute("value").value, "R_0603")
        self.assertEqual(r.attribute("KiLib_Generator").hidden, True)
        with self.assertRaises(KeyError):
            r.attribute("kilib_generator")
        hole = self.library.summary("MountingHole_3.2mm_M3")
        self.assertEqual(hole.footprint_type, "unspecified")
        self.assertEqual(
            hole.flags, frozenset({"exclude_from_pos_files", "exclude_from_bom"})
        )
        self.assertEqual(self.library.summary("Legacy").version, 20240108)

    def test_mismatched_internal_name_loads_under_the_file_stem(self) -> None:
        summary = self.library.summary("Mismatch")
        self.assertEqual(summary.name, "Mismatch")
        self.assertEqual(summary.declared_name, "InternalName")
        footprint = self.load("Mismatch")
        self.assertEqual(footprint.name, "Mismatch")
        self.assertEqual(footprint.declared_name, "InternalName")

    def test_pad_counts_follow_kicad_10_0_1(self) -> None:
        counts = {
            s.name: (s.pad_count, s.unique_pad_count) for s in self.library.summaries
        }
        self.assertEqual(counts["R_0603"], (2, 2))
        # NPTH is a pad node but never a numbered pad.
        self.assertEqual(counts["MountingHole_3.2mm_M3"], (1, 0))
        # 1, 2, MP, MP, paste-only "3", NPTH: unique copper numbers are 1, 2, MP.
        self.assertEqual(counts["Connector_1x02_MP"], (6, 3))
        # A ganged name is one number in 10.0.1 (GetUniquePadCount).
        self.assertEqual(counts["Ganged_A1_B12"], (3, 2))

    def test_pads_are_immutable_values(self) -> None:
        pads = self.load("Connector_1x02_MP").pads
        self.assertEqual(
            pads[0],
            Pad(
                number="1",
                pad_type="thru_hole",
                shape="roundrect",
                x=0.0,
                y=0.0,
                rotation=0.0,
                width=1.2,
                height=1.75,
                layers=("*.Cu", "*.Mask"),
                drill=PadDrill(0.75, 0.75, oval=False),
            ),
        )
        self.assertEqual(pads[1].rotation, 90.0)
        self.assertEqual(pads[1].drill, PadDrill(0.75, 1.1, oval=True))
        self.assertEqual(pads[2].number, "MP")
        self.assertIsNone(pads[2].drill)
        self.assertEqual(pads[4].layers, ("F.Paste",))
        self.assertFalse(pads[4].on_copper)
        self.assertEqual(pads[5].number, "")
        self.assertEqual(pads[5].pad_type, "np_thru_hole")
        with self.assertRaises(AttributeError):
            pads[0].number = "9"  # type: ignore[misc]

    def test_filters_follow_ki_fp_filters_rules(self) -> None:
        r = self.library.summary("R_0603")
        self.assertTrue(r.matches_filters([]))
        self.assertTrue(r.matches_filters(["r_*"]))
        self.assertTrue(r.matches_filters(["R_????"]))
        self.assertFalse(r.matches_filters(["R_???"]))
        self.assertFalse(r.matches_filters(["0603"]))  # anchored, not substring
        self.assertTrue(r.matches_filters(["X*", "*0603"]))
        self.assertTrue(r.matches_filters(["Fixture:R_*"], nickname="fixture"))
        self.assertFalse(r.matches_filters(["Other:R_*"], nickname="Fixture"))
        self.assertFalse(r.matches_filters(["Fixture:R_*"]))
        self.assertTrue(matches_filters("R_0603", ["r_0603"]))
        self.assertFalse(matches_filters("R.0603", ["R?0603x"]))
        self.assertTrue(self.load("R_0603").matches_filters(["R_*"]))


class FootprintLoadTests(FootprintCase):
    def test_every_load_is_a_new_independent_model(self) -> None:
        first = self.load("R_0603")
        second = self.load("R_0603")
        self.assertIsNot(first, second)
        first.set_attribute("Value", "changed")
        self.assertEqual(second.attribute("Value").value, "R_0603")
        self.assertFalse(second.is_modified)
        self.assertEqual(second.to_bytes(), self.read("R_0603"))
        self.assertEqual(second.summary, self.library.summary("R_0603"))
        self.assertEqual(Footprint.load(str(second.path)).path, second.path)

    def test_load_failures_are_explicit(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.load("Missing")
        with self.assertRaises(InvalidFootprintError):
            self.load("Broken")
        with self.assertRaises(UnsupportedOperationError):
            self.load("Future")
        with self.assertRaises(ValueError):
            Footprint.load(self.path / "R_0603.txt")

    def test_library_has_no_membership_surface(self) -> None:
        for name in (
            "footprint",
            "footprints",
            "is_modified",
            "create",
            "copy",
            "copy_from",
        ):
            with self.subTest(name=name):
                self.assertFalse(hasattr(self.library, name))

    def test_load_and_read_write_nothing(self) -> None:
        before = {
            p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.path.iterdir()
        }
        library = FootprintLibrary.load(self.path)
        self.assertIsNot(library, self.library)
        self.load("R_0603")
        self.load("Legacy")
        after = {
            p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.path.iterdir()
        }
        self.assertEqual(after, before)


class RefreshTests(FootprintCase):
    def test_refresh_sees_external_add_change_rename_and_delete(self) -> None:
        loaded = self.load("R_0603")
        original = self.read("R_0603")
        (self.path / "Added.kicad_mod").write_bytes(
            original.replace(b'"R_0603"', b'"Added"')
        )
        changed = original.replace(b'(tags "resistor 0603")', b'(tags "changed")')
        target = self.path / "R_0603.kicad_mod"
        target.write_bytes(changed)
        os.utime(target, ns=(0, target.stat().st_mtime_ns + 2_000_000_000))
        (self.path / "Legacy.kicad_mod").rename(self.path / "Renamed.kicad_mod")
        (self.path / "Mismatch.kicad_mod").unlink()
        (self.path / "Broken.kicad_mod").write_bytes(
            original.replace(b'"R_0603"', b'"Broken"')
        )
        self.assertEqual(tuple(s.name for s in self.library.summaries), VALID)
        self.library.refresh()
        self.assertEqual(
            tuple(s.name for s in self.library.summaries),
            (
                "Added",
                "Broken",
                "Connector_1x02_MP",
                "Ganged_A1_B12",
                "MountingHole_3.2mm_M3",
                "R_0603",
                "Renamed",
            ),
        )
        self.assertEqual(self.library.summary("R_0603").tags, "changed")
        self.assertEqual(self.library.summary("Renamed").declared_name, "Legacy")
        self.assertEqual([f.name for f in self.library.failures], ["Future"])
        # A loaded footprint keeps what it read; changed_on_disk() tells.
        self.assertEqual(loaded.tags, "resistor 0603")
        self.assertTrue(loaded.changed_on_disk())

    def test_refresh_reparses_only_changed_files(self) -> None:
        untouched = self.library.summary("Ganged_A1_B12")
        hole = self.path / "MountingHole_3.2mm_M3.kicad_mod"
        hole.write_bytes(hole.read_bytes().replace(b"no annular", b"edited"))
        os.utime(hole, ns=(0, hole.stat().st_mtime_ns + 2_000_000_000))
        self.library.refresh()
        self.assertIs(self.library.summary("Ganged_A1_B12"), untouched)
        self.assertIn(
            "edited", self.library.summary("MountingHole_3.2mm_M3").description
        )


class DeleteTests(FootprintCase):
    def test_delete_removes_the_file_and_its_row(self) -> None:
        loaded = self.load("Legacy")
        self.library.delete("Legacy")
        self.assertFalse((self.path / "Legacy.kicad_mod").exists())
        self.assertNotIn("Legacy", [s.name for s in self.library.summaries])
        # Level 0: the loaded model is not told; the file is gone.
        self.assertTrue(loaded.changed_on_disk())
        with self.assertRaises(KeyError):
            self.library.delete("Legacy")
        with self.assertRaises(ValueError):
            self.library.delete("../R_0603")
        self.library.delete("Broken")
        self.assertEqual([f.name for f in self.library.failures], ["Future"])


class LevelZeroSequenceTests(FootprintCase):
    """Create, copy, and rename are sequences of level-0 calls (#100)."""

    def test_create_is_empty_plus_save_as(self) -> None:
        path = self.path / "Fresh.kicad_mod"
        Footprint.empty(path).save_as(path)
        self.library.refresh()
        summary = self.library.summary("Fresh")
        self.assertEqual(summary.declared_name, "Fresh")
        self.assertEqual(summary.version, 20260206)
        self.assertEqual(summary.attribute("Value").value, "Fresh")
        self.assertEqual(summary.attribute("Reference").value, "REF**")
        self.assertEqual((summary.pad_count, summary.unique_pad_count), (0, 0))
        with self.assertRaises(FileExistsError):
            Footprint.empty(path).save_as(path)
        for bad in ("", " x", "a:b", ".."):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Footprint.empty(self.path / f"{bad}.kicad_mod")
        self.assertFalse(any(p.suffix == ".tmp" for p in self.path.iterdir()))

    def test_copy_is_load_plus_save_as(self) -> None:
        original = self.read("R_0603")
        self.load("R_0603").save_as(self.path / "R_0603_Copy.kicad_mod")
        self.assertEqual(
            self.read("R_0603_Copy"),
            original.replace(
                b'(footprint "R_0603"', b'(footprint "R_0603_Copy"'
            ).replace(
                b'(property "Value" "R_0603"', b'(property "Value" "R_0603_Copy"'
            ),
        )
        self.assertEqual(self.read("R_0603"), original)
        # A Value that differs from the name is left alone.
        self.load("Mismatch").save_as(self.path / "Mismatch2.kicad_mod")
        self.assertEqual(
            self.read("Mismatch2"),
            self.read("Mismatch").replace(
                b'(footprint "InternalName"', b'(footprint "Mismatch2"'
            ),
        )
        # Across libraries: the destination is any directory.
        other_path = self.real_root / "Other.pretty"
        other_path.mkdir()
        self.load("Ganged_A1_B12").save_as(other_path / "Imported.kicad_mod")
        other = FootprintLibrary.load(other_path)
        self.assertEqual([s.name for s in other.summaries], ["Imported"])
        self.assertEqual(other.summary("Imported").unique_pad_count, 2)
        with self.assertRaises(FileExistsError):
            self.load("R_0603").save_as(self.path / "Legacy.kicad_mod")

    def test_rename_save_as_and_delete_is_still_a_valid_sequence(self) -> None:
        footprint = self.load("R_0603")
        footprint.set_attribute("Note", "pending")
        footprint.save_as(self.path / "R_0603_New.kicad_mod")
        self.library.delete("R_0603")
        self.assertIn(b'"Note" "pending"', self.read("R_0603_New"))
        self.assertFalse((self.path / "R_0603.kicad_mod").exists())


class RenameTests(FootprintCase):
    """Level-0 rename follows KiCad for a footprint that is not open (#100)."""

    def test_rename_rewrites_name_and_matching_value_and_replaces_the_file(
        self,
    ) -> None:
        original = self.read("R_0603")
        self.path.joinpath("R_0603.kicad_mod").chmod(0o640)
        self.library.rename("R_0603", "R_0603_New")
        self.assertFalse((self.path / "R_0603.kicad_mod").exists())
        self.assertEqual(
            self.read("R_0603_New"),
            original.replace(
                b'(footprint "R_0603"', b'(footprint "R_0603_New"'
            ).replace(b'(property "Value" "R_0603"', b'(property "Value" "R_0603_New"'),
        )
        self.assertEqual(
            (self.path / "R_0603_New.kicad_mod").stat().st_mode & 0o777, 0o640
        )
        names = [s.name for s in self.library.summaries]
        self.assertIn("R_0603_New", names)
        self.assertNotIn("R_0603", names)
        self.library.rename("Mismatch", "Mismatch_New")  # Value is not the name
        self.assertEqual(
            self.library.summary("Mismatch_New").attribute("Value").value,
            "InternalName",
        )
        self.assertFalse(any(p.suffix == ".tmp" for p in self.path.iterdir()))

    def test_case_only_rename_works(self) -> None:
        self.library.rename("R_0603", "r_0603")
        self.assertEqual(
            [p.name for p in self.path.iterdir() if p.stem.lower() == "r_0603"],
            ["r_0603.kicad_mod"],
        )
        self.assertIn(b'(footprint "r_0603"', self.read("r_0603"))
        self.assertIn("r_0603", [s.name for s in self.library.summaries])

    def test_rename_refusals_change_nothing(self) -> None:
        before = {p.name: p.read_bytes() for p in self.path.iterdir()}
        with self.assertRaises(FileExistsError):
            self.library.rename("Legacy", "Ganged_A1_B12")
        with self.assertRaises(KeyError):
            self.library.rename("Missing", "X")
        with self.assertRaises(ValueError):
            self.library.rename("R_0603", "../R")
        with self.assertRaises(InvalidFootprintError):
            self.library.rename("Broken", "Broken2")
        self.library.rename("R_0603", "R_0603")  # no-op
        self.assertEqual({p.name: p.read_bytes() for p in self.path.iterdir()}, before)

    def test_a_failed_write_after_the_delete_carries_the_content(self) -> None:
        original = self.read("R_0603")
        with (
            patch(
                "kicad_primitives._symbol_persist.os.fsync",
                side_effect=OSError("disk full"),
            ),
            self.assertRaises(FootprintRenameError) as caught,
        ):
            self.library.rename("R_0603", "R_0603_New")
        error = caught.exception
        self.assertEqual(error.path, self.path / "R_0603_New.kicad_mod")
        self.assertEqual(
            error.content,
            original.replace(
                b'(footprint "R_0603"', b'(footprint "R_0603_New"'
            ).replace(b'(property "Value" "R_0603"', b'(property "Value" "R_0603_New"'),
        )
        self.assertIsInstance(error.__cause__, OSError)

    def test_rename_touches_no_loaded_model(self) -> None:
        loaded = self.load("R_0603")
        loaded.set_attribute("Note", "pending")
        self.library.rename("R_0603", "R_0603_New")
        self.assertEqual(loaded.path, self.path / "R_0603.kicad_mod")
        self.assertEqual(loaded.name, "R_0603")
        self.assertTrue(loaded.changed_on_disk())
        self.assertNotIn(b"pending", self.read("R_0603_New"))


class FootprintRenameEditTests(FootprintCase):
    """``Footprint.rename``: KiCad's in-memory rename; the file follows at save."""

    def test_rename_edits_memory_and_binds_the_new_file(self) -> None:
        original = self.read("R_0603")
        footprint = self.load("R_0603")
        footprint.rename("R_0603_New")
        self.assertEqual(footprint.name, "R_0603_New")
        self.assertEqual(footprint.path, self.path / "R_0603_New.kicad_mod")
        self.assertEqual(footprint.declared_name, "R_0603_New")
        self.assertEqual(footprint.attribute("Value").value, "R_0603_New")
        self.assertTrue(footprint.is_modified)
        self.assertEqual(self.read("R_0603"), original)  # no file touched
        self.assertFalse((self.path / "R_0603_New.kicad_mod").exists())
        footprint.save()  # writes the new file; the old one stays (level 0)
        self.assertTrue((self.path / "R_0603_New.kicad_mod").exists())
        self.assertEqual(self.read("R_0603"), original)
        self.assertFalse(footprint.is_modified)

    def test_rename_keeps_a_value_that_is_not_the_name(self) -> None:
        footprint = self.load("Mismatch")
        footprint.rename("Mismatch_New")
        self.assertEqual(footprint.declared_name, "Mismatch_New")
        self.assertEqual(footprint.attribute("Value").value, "InternalName")

    def test_rename_to_the_same_name_is_a_no_op_and_bad_names_fail(self) -> None:
        footprint = self.load("R_0603")
        footprint.rename("R_0603")
        self.assertFalse(footprint.is_modified)
        for bad in ("", " x", "a/b", "a:b", ".."):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                footprint.rename(bad)
        self.assertFalse(footprint.is_modified)


class SymlinkTests(FootprintCase):
    def test_library_under_a_symlinked_parent_binds_to_the_real_path(self) -> None:
        link = self.root / "via-link"
        link.symlink_to(self.real_root, target_is_directory=True)
        library = FootprintLibrary.load(link / "Fixture.pretty")
        self.assertEqual(library.path, self.real_root / "Fixture.pretty")
        created = library.path / "Linked.kicad_mod"
        Footprint.empty(created).save_as(created)
        footprint = Footprint.load(created)
        footprint.set_attribute("Value", "x")
        footprint.save()
        footprint.save_as(library.path / "Linked2.kicad_mod")
        library.delete("Linked")
        library.refresh()
        self.assertEqual(
            [s.name for s in library.summaries if s.name.startswith("Linked")],
            ["Linked2"],
        )

    def test_dangling_link_is_listed_as_a_failure(self) -> None:
        (self.path / "Dangling.kicad_mod").symlink_to(self.path / "missing.kicad_mod")
        self.library.refresh()
        failure = next(f for f in self.library.failures if f.name == "Dangling")
        self.assertIn("FileNotFoundError", failure.error)
        self.assertNotIn("Dangling", [s.name for s in self.library.summaries])
        with self.assertRaises(FileNotFoundError):
            self.load("Dangling")


class LoadTests(unittest.TestCase):
    def test_load_takes_a_directory_path_and_returns_a_new_model(self) -> None:
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "Fixture.pretty"
            shutil.copytree(FIXTURE, path)
            library = FootprintLibrary.load(path)
            self.assertEqual(library.path, path.resolve())
            self.assertIsNot(FootprintLibrary.load(str(path)), library)
            with self.assertRaises(TypeError):
                FootprintLibrary(path)
            with self.assertRaises(NotADirectoryError):
                FootprintLibrary.load(root / "Missing.pretty")


if __name__ == "__main__":
    unittest.main()
