"""The level-1 project lock: open, close, and lock_status (ADR 0010 D4, #94).

The project lock covers exactly KiCad 10.0.7's set: the ``.kicad_pro``, the
root schematic that the editor opens (``<name>.kicad_sch``,
kicad/tools/kicad_manager_control.cpp:784-790), and the ``.kicad_pcb`` when
present (owner decision Q3c, 2026-12-12). No package write consults a lock.
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives import locks
from kicad_primitives.locks import LockHeldError, LockIdentity
from kicad_primitives.projects import Project
from kicad_primitives.schematics import SchematicSaveError

SHEET = (
    '(kicad_sch (version 20260306) (uuid "00000000-0000-4000-8000-000000000001")'
    ' (sheet (at 0 0) (size 1 1) (uuid "00000000-0000-4000-8000-000000000002")'
    ' (property "Sheetfile" "child.kicad_sch")))'
)
KICAD_RECORD = b'{"hostname":"elsewhere","username":"kicad-user"}'


class ProjectLockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory(prefix="kp_lock_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve() / "board"
        self.root.mkdir()
        self.pro = self.root / "board.kicad_pro"
        self.pro.write_text(json.dumps({"meta": {"version": 1}}), encoding="utf-8")
        self.sch = self.root / "board.kicad_sch"
        self.sch.write_text(SHEET, encoding="utf-8")
        (self.root / "child.kicad_sch").write_text(
            "(kicad_sch (version 20260306))", encoding="utf-8"
        )
        self.pcb = self.root / "board.kicad_pcb"

    def add_board(self) -> None:
        self.pcb.write_text("(kicad_pcb (version 20260206))")

    def snapshot(self) -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in self.root.iterdir() if p.is_file()}

    # -- the covered set and the query --------------------------------------

    def test_lock_status_covers_exactly_kicads_set(self) -> None:
        project = Project.load(self.root)
        self.assertEqual(project.lock_file, self.root / "~board.kicad_pro.lck")
        self.assertEqual(project.lock_status(), {self.pro: None, self.sch: None})
        self.add_board()
        project = Project.load(self.root)
        self.assertEqual(
            project.lock_status(), {self.pro: None, self.sch: None, self.pcb: None}
        )

    def test_child_sheet_locks_are_not_project_locks(self) -> None:
        (self.root / "~child.kicad_sch.lck").write_bytes(KICAD_RECORD)
        project = Project.load(self.root)
        self.assertEqual(set(project.lock_status().values()), {None})
        project.open()
        project.close()

    def test_kicad_locks_name_kicad_sch_even_with_other_top_level_sheets(self) -> None:
        self.pro.write_text(
            json.dumps(
                {"schematic": {"top_level_sheets": [{"filename": "main.kicad_sch"}]}}
            ),
            encoding="utf-8",
        )
        self.sch.rename(self.root / "main.kicad_sch")
        project = Project.load(self.root)
        self.assertEqual(set(project.lock_status()), {self.pro, self.sch})
        project.open()
        self.assertTrue(locks.lock_file(self.sch).is_file())
        self.assertFalse((self.root / "~main.kicad_sch.lck").exists())
        project.close()

    def test_lock_status_reports_each_holder(self) -> None:
        self.add_board()
        locks.lock_file(self.pcb).write_bytes(KICAD_RECORD)
        status = Project.load(self.root).lock_status()
        self.assertIsNone(status[self.pro])
        holder = status[self.pcb]
        assert holder is not None
        self.assertEqual(holder.username, "kicad-user")
        self.assertIsNone(holder.stale)

    # -- open and close ------------------------------------------------------

    def test_open_takes_every_covered_lock_and_close_releases_them(self) -> None:
        self.add_board()
        project = Project.load(self.root)
        before = self.snapshot()
        project.open()
        me = LockIdentity.default()
        status = project.lock_status()
        self.assertEqual(set(status), {self.pro, self.sch, self.pcb})
        for path, info in status.items():
            with self.subTest(path=path):
                assert info is not None
                self.assertEqual(info.token, me.token)
                self.assertIs(info.stale, False)
        project.open()  # own token: still open, nothing written
        project.close()
        self.assertEqual(set(project.lock_status().values()), {None})
        self.assertEqual(self.snapshot(), before)  # nothing else written
        self.assertFalse(project.is_modified)

    def test_close_of_a_project_that_is_not_open_is_a_no_op(self) -> None:
        project = Project.load(self.root)
        project.close()
        locks.lock_file(self.pro).write_bytes(KICAD_RECORD)
        project.close()  # another holder's lock stays
        self.assertEqual(locks.lock_file(self.pro).read_bytes(), KICAD_RECORD)

    def test_open_is_all_or_nothing(self) -> None:
        self.add_board()
        locks.lock_file(self.pcb).write_bytes(KICAD_RECORD)
        project = Project.load(self.root)
        with self.assertRaises(LockHeldError) as caught:
            project.open()
        self.assertEqual(caught.exception.info.target, self.pcb)
        self.assertFalse(locks.lock_file(self.pro).exists())
        self.assertFalse(locks.lock_file(self.sch).exists())
        self.assertEqual(locks.lock_file(self.pcb).read_bytes(), KICAD_RECORD)

    def test_all_or_nothing_keeps_locks_this_identity_held_before(self) -> None:
        self.add_board()
        locks.open(self.pro)
        locks.lock_file(self.pcb).write_bytes(KICAD_RECORD)
        with self.assertRaises(LockHeldError):
            Project.load(self.root).open()
        self.assertTrue(locks.lock_file(self.pro).exists())  # held before open
        self.assertFalse(locks.lock_file(self.sch).exists())
        locks.close(self.pro)

    def test_identity_passes_to_every_lock(self) -> None:
        team = LockIdentity("bot (team)", "h", "team-token", pid=os.getpid())
        project = Project.load(self.root)
        project.open(identity=team)
        for info in project.lock_status().values():
            assert info is not None
            self.assertEqual(info.token, "team-token")
        project.close()  # default identity: not its locks
        self.assertTrue(locks.lock_file(self.pro).exists())
        project.close(identity=team)
        self.assertFalse(locks.lock_file(self.pro).exists())

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "POSIX, not root")
    def test_a_read_only_project_opens_unlocked_fails_writes_and_saves_as(
        self,
    ) -> None:
        project = Project.load(self.root)
        before = self.snapshot()
        self.root.chmod(0o555)
        self.addCleanup(self.root.chmod, 0o755)
        project.open()  # as KiCad: no lock in a read-only directory
        self.assertEqual(set(project.lock_status().values()), {None})
        with self.assertRaises(SchematicSaveError):  # writes fail
            project.save()
        self.assertEqual(self.snapshot(), before)
        destination = self.root.parent / "copy"
        project.save_as(destination, "copy")  # to a writable place
        self.assertTrue((destination / "copy.kicad_sch").is_file())
        project.close()

    # -- no write consults a lock -------------------------------------------

    def test_writes_do_not_consult_locks_and_never_touch_them(self) -> None:
        lock = locks.lock_file(self.pro)
        lock.write_bytes(b"peer owns unsaved buffers")
        project = Project.load(self.root)
        self.assertIsNotNone(project.lock_status()[self.pro])
        project.schematic().files[1].validate()
        project.save()
        project.backup(project.backup_directory)
        project.save_as(self.root.parent / "copy", "copy")
        self.assertEqual(lock.read_bytes(), b"peer owns unsaved buffers")


if __name__ == "__main__":
    unittest.main()
