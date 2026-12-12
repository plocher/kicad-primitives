"""The level-0 lock block: open, close, lock_status, break_lock (ADR 0010 D3.5, #94).

KiCad 10.0.7 locks a file with an exclusive create of ``~<name>.<ext>.lck``
beside it, holding ``{"hostname", "username"}`` (research note
docs/review/kicad-10.0.7-lock-files-2026-12-11.md). The package writes the same
record plus ``token`` and ``pid`` (owner decisions Q3a-Q3c, 2026-12-12).
"""

from __future__ import annotations

import getpass
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives import locks
from kicad_primitives.locks import LockHeldError, LockIdentity, LockInfo


def _dead_pid() -> int:
    """Return the ID of a process that has exited."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


class LockBlockTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory(prefix="kp_locks_")
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        self.target = self.dir / "board.kicad_pcb"
        self.target.write_bytes(b"(kicad_pcb)")
        self.lck = self.dir / "~board.kicad_pcb.lck"
        self.me = LockIdentity.default()
        self.other = LockIdentity(
            username="someone (other-tool)",
            hostname=self.me.hostname,
            token="f" * 32,
            pid=os.getpid(),
        )

    def write_record(self, record: dict[str, object]) -> None:
        self.lck.write_text(json.dumps(record, separators=(",", ":")))

    # -- the lock file ------------------------------------------------------

    def test_lock_file_is_kicads_name_beside_the_file(self) -> None:
        self.assertEqual(locks.lock_file(self.target), self.lck)
        self.assertEqual(locks.lock_file("x/a.kicad_sch").name, "~a.kicad_sch.lck")

    def test_open_writes_kicads_record_plus_token_and_pid(self) -> None:
        info = locks.open(self.target)
        raw = self.lck.read_bytes()
        self.assertFalse(raw.endswith(b"\n"))
        self.assertNotIn(b" ", raw.replace(b" (kicad-primitives)", b""))
        record = json.loads(raw)
        self.assertEqual(list(record)[:2], ["hostname", "username"])
        self.assertEqual(record["hostname"], self.me.hostname)
        self.assertEqual(record["username"], self.me.username)
        self.assertEqual(record["token"], self.me.token)
        self.assertEqual(record["pid"], os.getpid())
        self.assertEqual(info.path, self.lck)
        self.assertEqual(info.target, self.target)
        self.assertEqual(info.token, self.me.token)
        self.assertIs(info.stale, False)
        self.assertEqual(self.target.read_bytes(), b"(kicad_pcb)")

    def test_default_identity_is_readable_distinct_and_per_process(self) -> None:
        identity = LockIdentity.default()
        self.assertIs(identity, LockIdentity.default())
        self.assertEqual(identity.username, f"{getpass.getuser()} (kicad-primitives)")
        self.assertNotIn(".", identity.hostname)
        self.assertEqual(len(identity.token), 32)
        self.assertEqual(identity.pid, os.getpid())

    def test_identity_is_validated(self) -> None:
        good = {"username": "u", "hostname": "h", "token": "t", "pid": 1}
        for field, bad in (
            ("username", ""),
            ("hostname", ""),
            ("token", ""),
            ("pid", 0),
            ("pid", -3),
        ):
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                LockIdentity(**{**good, field: bad})  # type: ignore[arg-type]
        self.assertIsNone(LockIdentity("u", "h", "t").pid)

    def test_open_needs_no_target_file_but_needs_the_directory(self) -> None:
        new = self.dir / "new.kicad_sch"
        locks.open(new)
        self.assertTrue(locks.lock_file(new).is_file())
        self.assertFalse(new.exists())
        with self.assertRaises(FileNotFoundError):
            locks.open(self.dir / "missing" / "a.kicad_sch")

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "POSIX, not root")
    def test_a_read_only_directory_opens_with_no_lock(self) -> None:
        # As KiCad 10.0.7 (include/lockfile.h:57-63): no writer can change a
        # file there, so no lock is needed and none is made (owner, #94).
        self.dir.chmod(0o555)
        self.addCleanup(self.dir.chmod, 0o755)
        self.assertIsNone(locks.open(self.target))
        self.assertFalse(self.lck.exists())
        self.assertIsNone(locks.lock_status(self.target))
        self.assertFalse(locks.close(self.target))

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "POSIX, not root")
    def test_a_read_only_directory_ignores_an_old_lock_file(self) -> None:
        self.write_record({"hostname": "elsewhere", "username": "kicad"})
        before = self.lck.read_bytes()
        self.dir.chmod(0o555)
        self.addCleanup(self.dir.chmod, 0o755)
        self.assertIsNone(locks.open(self.target))
        info = locks.lock_status(self.target)  # the query still reports it
        assert info is not None
        self.assertEqual(info.username, "kicad")
        self.assertEqual(self.lck.read_bytes(), before)

    # -- held locks ---------------------------------------------------------

    def test_open_again_with_own_token_succeeds_and_writes_nothing(self) -> None:
        locks.open(self.target)
        before = (self.lck.read_bytes(), self.lck.stat().st_mtime_ns)
        info = locks.open(self.target)
        self.assertEqual((self.lck.read_bytes(), self.lck.stat().st_mtime_ns), before)
        self.assertEqual(info.token, self.me.token)

    def test_another_token_is_refused_with_the_facts(self) -> None:
        locks.open(self.target, identity=self.other)
        before = self.lck.read_bytes()
        with self.assertRaises(LockHeldError) as caught:
            locks.open(self.target)
        info = caught.exception.info
        self.assertEqual(info.username, "someone (other-tool)")
        self.assertEqual(info.hostname, self.me.hostname)
        self.assertEqual(info.pid, os.getpid())
        self.assertEqual(info.token, "f" * 32)
        self.assertIsInstance(info.modified, datetime)
        self.assertIsNotNone(info.modified.tzinfo)
        self.assertIs(info.stale, False)  # same host, the process runs
        self.assertIn("someone (other-tool)", str(caught.exception))
        self.assertEqual(self.lck.read_bytes(), before)

    def test_a_kicad_10_0_7_lock_is_held_with_unknown_staleness(self) -> None:
        # Even with the real user and host: KiCad's own record has no token.
        self.write_record({"hostname": self.me.hostname, "username": getpass.getuser()})
        with self.assertRaises(LockHeldError) as caught:
            locks.open(self.target)
        info = caught.exception.info
        self.assertEqual(info.username, getpass.getuser())
        self.assertIsNone(info.pid)
        self.assertIsNone(info.token)
        self.assertIsNone(info.stale)

    def test_staleness_rule(self) -> None:
        dead = _dead_pid()
        cases = (
            ({"hostname": self.me.hostname, "pid": dead}, True),
            ({"hostname": self.me.hostname, "pid": os.getpid()}, False),
            ({"hostname": "elsewhere", "pid": dead}, None),
            ({"hostname": self.me.hostname}, None),
        )
        for fields, stale in cases:
            with self.subTest(fields=fields):
                self.write_record({"username": "x", "token": "t", **fields})
                info = locks.lock_status(self.target)
                assert info is not None
                self.assertIs(info.stale, stale)
                with self.assertRaises(LockHeldError) as caught:
                    locks.open(self.target)
                self.assertIs(caught.exception.info.stale, stale)

    def test_a_stale_lock_is_never_removed_on_its_own(self) -> None:
        self.write_record(
            {"hostname": self.me.hostname, "username": "x", "pid": _dead_pid()}
        )
        before = self.lck.read_bytes()
        with self.assertRaises(LockHeldError):
            locks.open(self.target)
        self.assertFalse(locks.close(self.target))
        self.assertEqual(self.lck.read_bytes(), before)

    def test_empty_or_broken_records_are_held_with_no_facts(self) -> None:
        for raw in (b"", b"not json", b"[1, 2]", b'{"username": 3, "pid": "x"}'):
            with self.subTest(raw=raw):
                self.lck.write_bytes(raw)
                with self.assertRaises(LockHeldError) as caught:
                    locks.open(self.target)
                info = caught.exception.info
                self.assertEqual(info.record, raw)
                self.assertIsNone(info.username)
                self.assertIsNone(info.pid)
                self.assertIsNone(info.token)
                self.assertIsNone(info.stale)

    def test_a_dangling_link_is_a_lock_with_no_facts(self) -> None:
        self.lck.symlink_to(self.dir / "missing")
        info = locks.lock_status(self.target)
        assert info is not None
        self.assertEqual(info.record, b"")
        self.assertIsNone(info.stale)
        with self.assertRaises(LockHeldError):
            locks.open(self.target)

    # -- close --------------------------------------------------------------

    def test_close_releases_only_this_identitys_lock(self) -> None:
        locks.open(self.target)
        self.assertTrue(locks.close(self.target))
        self.assertFalse(self.lck.exists())
        self.assertFalse(locks.close(self.target))  # nothing of ours: no-op
        self.assertEqual(self.target.read_bytes(), b"(kicad_pcb)")
        locks.open(self.target, identity=self.other)
        before = self.lck.read_bytes()
        self.assertFalse(locks.close(self.target))
        self.assertEqual(self.lck.read_bytes(), before)
        self.write_record({"hostname": self.me.hostname, "username": "kicad"})
        self.assertFalse(locks.close(self.target))
        self.assertTrue(self.lck.exists())

    def test_a_shared_token_lets_cooperating_tools_share_one_lock(self) -> None:
        first = LockIdentity("tool-a (team)", "h", "shared", pid=os.getpid())
        second = LockIdentity("tool-b (team)", "h", "shared", pid=_dead_pid())
        locks.open(self.target, identity=first)
        locks.open(self.target, identity=second)  # same token: its own lock
        self.assertTrue(locks.close(self.target, identity=second))
        self.assertFalse(self.lck.exists())

    # -- lock_status and break_lock ----------------------------------------

    def test_lock_status_reports_any_file(self) -> None:
        self.assertIsNone(locks.lock_status(self.target))
        locks.open(self.target)
        info = locks.lock_status(self.target)
        assert info is not None
        self.assertIsInstance(info, LockInfo)
        self.assertEqual(info.username, self.me.username)
        self.assertEqual(info.record, self.lck.read_bytes())

    def test_break_lock_removes_only_the_lock_the_client_saw(self) -> None:
        self.write_record({"hostname": "elsewhere", "username": "kicad"})
        seen = locks.lock_status(self.target)
        assert seen is not None
        locks.break_lock(seen)
        self.assertFalse(self.lck.exists())
        locks.open(self.target)  # "Open Anyway": break, then open again
        self.assertTrue(locks.close(self.target))

    def test_break_lock_refuses_a_lock_that_changed(self) -> None:
        self.write_record({"hostname": "elsewhere", "username": "kicad"})
        seen = locks.lock_status(self.target)
        assert seen is not None
        self.write_record({"hostname": "elsewhere", "username": "someone else"})
        with self.assertRaises(LockHeldError) as caught:
            locks.break_lock(seen)
        self.assertEqual(caught.exception.info.username, "someone else")
        self.assertTrue(self.lck.exists())

    def test_break_lock_of_a_lock_that_is_gone_is_a_no_op(self) -> None:
        locks.open(self.target)
        seen = locks.lock_status(self.target)
        assert seen is not None
        locks.close(self.target)
        locks.break_lock(seen)
        self.assertFalse(self.lck.exists())


if __name__ == "__main__":
    unittest.main()
