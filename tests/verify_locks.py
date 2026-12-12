"""Opt-in native check: kicad-cli and the package agree on a lock (#94).

On a disposable copy of ``tests/fixtures/schematics/attribute-edit``:

1. The package takes the project lock. ``kicad-cli sch export netlist``
   runs, succeeds, and leaves every package lock file unchanged (KiCad
   honors a foreign record and does not touch it). The package releases
   the lock; no lock file stays.
2. With no package lock, ``kicad-cli`` takes its own project lock while it
   runs. When the poller sees it, the package reports a KiCad record (no
   token, no process ID, staleness unknown) and ``locks.open`` refuses it.
   That step is best-effort: a fast run can end before the poller sees it.

Run: ``python tests/verify_locks.py --kicad-cli /path/to/kicad-cli``.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives import locks
from kicad_primitives._kicad_cli import resolve_kicad_cli
from kicad_primitives.locks import LockHeldError
from kicad_primitives.projects import Project


def _netlist(cli: Path, sch: Path, out: Path) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [str(cli), "sch", "export", "netlist", "--output", str(out), str(sch)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main() -> None:
    """Run both checks and print what each saw."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", type=Path)
    args = parser.parse_args()
    cli = resolve_kicad_cli(args.kicad_cli)
    fixture = Path(__file__).parent / "fixtures/schematics/attribute-edit"
    with TemporaryDirectory(prefix="kp-native-locks-") as temporary:
        root = Path(temporary).resolve() / "project"
        root.mkdir()
        for path in fixture.glob("*.kicad_*"):
            shutil.copyfile(path, root / path.name)
        project = Project.load(root)
        sch = project.lock_targets[1]

        project.open()
        before = {
            locks.lock_file(p): (
                locks.lock_file(p).read_bytes(),
                locks.lock_file(p).stat().st_mtime_ns,
            )
            for p in project.lock_targets
        }
        assert _netlist(cli, sch, root / "held.net").wait(timeout=120) == 0
        after = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before}
        assert after == before, "kicad-cli changed a package lock"
        project.close()
        assert not any(path.exists() for path in before)
        print("1. kicad-cli left the package project lock unchanged: OK")

        run = _netlist(cli, sch, root / "free.net")
        seen = None
        while run.poll() is None:
            info = locks.lock_status(project.project_file)
            if info is not None and info.username is not None:
                seen = info
                break
            time.sleep(0.002)
        if seen is not None:
            assert seen.token is None and seen.pid is None and seen.stale is None
            try:
                locks.open(project.project_file)
            except LockHeldError:
                pass
            else:
                locks.close(project.project_file)
                raise AssertionError("locks.open took a live kicad-cli lock")
            print(f"2. kicad-cli lock seen as {seen.username}@{seen.hostname}: OK")
        else:
            print("2. kicad-cli finished before its lock was seen: skipped")
        assert run.wait(timeout=120) == 0
        assert locks.lock_status(project.project_file) is None


if __name__ == "__main__":
    main()
