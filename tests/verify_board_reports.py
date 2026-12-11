"""Opt-in native gate: board read, DRC, and gerber and drill exports with KiCad.

Run with the real ``kicad-cli``::

    python tests/verify_board_reports.py --kicad-cli /path/to/kicad-cli
    python tests/verify_board_reports.py --project /path/to/project-dir

The project (default: ``tests/fixtures/pcbs/minimal``) is copied to a
temporary directory first; the original is never touched. An empty
``KICAD_CONFIG_HOME`` keeps kicad-cli's own global tables out of the check.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives._kicad_cli import resolve_kicad_cli
from kicad_primitives.pcbs import Board, DrcReport
from kicad_primitives.projects import Project

FIXTURE = Path(__file__).parent / "fixtures" / "pcbs" / "minimal"


def _tree(directory: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _native_drc(cli: Path, board: Path, scratch: Path) -> dict[str, object]:
    """Run KiCad's DRC directly on a separate copy, as the control."""
    control = scratch / "control"
    shutil.copytree(board.parent, control)
    output = scratch / "native-drc.json"
    result = subprocess.run(
        [
            str(cli),
            "pcb",
            "drc",
            "--format",
            "json",
            "--units",
            "mm",
            "--severity-all",
            "--output",
            str(output),
            str(control / board.name),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        cwd=control,
    )
    assert result.returncode == 0, result.stderr
    payload: dict[str, object] = json.loads(output.read_bytes())
    return payload


def _types(report: DrcReport) -> list[tuple[str, str]]:
    return sorted(
        (group, violation.type)
        for group, violations in (
            ("violations", report.violations),
            ("unconnected_items", report.unconnected_items),
        )
        for violation in violations
    )


def main() -> None:
    """Check read, DRC, and exports against the real backend; print a summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", type=Path)
    parser.add_argument("--project", type=Path, default=FIXTURE)
    args = parser.parse_args()
    cli = resolve_kicad_cli(args.kicad_cli)
    with TemporaryDirectory(prefix="kp-native-board-") as temporary:
        scratch = Path(temporary).resolve()
        directory = scratch / "project"
        shutil.copytree(
            args.project,
            directory,
            ignore=shutil.ignore_patterns(
                ".git", ".history", "*-backups", "production"
            ),
        )
        config = scratch / "config"
        config.mkdir()
        with patch.dict(os.environ, {"KICAD_CONFIG_HOME": str(config)}):
            project = Project.load(directory)
            board = project.board
            assert isinstance(board, Board), "the project has no board"
            assert board.to_bytes() == board.path.read_bytes()
            before = _tree(directory)

            report = project.drc(kicad_cli=cli)
            native = _native_drc(cli, board.path, scratch)
            native_types = sorted(
                (group, str(violation["type"]))
                for group in ("violations", "unconnected_items")
                for violation in native[group]  # type: ignore[attr-defined]
            )
            assert _types(report) == native_types, (_types(report), native_types)
            assert report.source == board.path.name
            assert report.kicad_version == native["kicad_version"]

            parity = project.drc(schematic_parity=True, kicad_cli=cli)
            assert len(parity.snapshot.project.documents) > 1

            gerbers = project.export_gerbers(scratch / "gerbers", kicad_cli=cli)
            assert any(p.suffix == ".gbrjob" for p in gerbers.files), gerbers.files
            copper = [p for p in gerbers.files if p.suffix != ".gbrjob"]
            assert copper and all(p.read_bytes().startswith(b"%") for p in copper)

            only = project.export_gerbers(
                scratch / "gerbers-cu",
                layers=("F.Cu", "Edge.Cuts"),
                protel_extensions=False,
                kicad_cli=cli,
            )
            plotted = sorted(p.name for p in only.files if p.suffix == ".gbr")
            assert len(plotted) == 2, plotted

            drill = project.export_drill(
                scratch / "drill",
                separate_plated=True,
                map_format="svg",
                kicad_cli=cli,
            )
            drl = [p for p in drill.files if p.suffix == ".drl"]
            assert drl and all(p.read_bytes().startswith(b"M48") for p in drl)
            assert any(p.suffix == ".svg" for p in drill.files), drill.files

            # Nothing was saved and no stray KiCad file appeared (.kicad_prl).
            assert _tree(directory) == before
        print(
            f"OK: {len(board.footprints)} footprints; DRC "
            f"{len(report.violations)} violations, "
            f"{len(report.unconnected_items)} unconnected, "
            f"{len(parity.schematic_parity)} parity; "
            f"{len(gerbers.files)} gerber files; {len(drill.files)} drill files"
        )


if __name__ == "__main__":
    main()
