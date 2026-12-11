"""Capture and stage a project's board for KiCad backends (DRC and exports).

The board model's ``to_bytes()`` and the captured ``.kicad_pro`` are staged
at their project-relative names in a temporary directory, beside optional
extra files. Nothing is saved; the original project directory stays the
backend CWD, as for ERC.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ._snapshot_types import ProjectSnapshot, SnapshotDocument

if TYPE_CHECKING:
    from .pcbs import Board
    from .projects import Project

# kicad-cli's timeout for one report or export, as for ERC and SVG export.
TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class CapturedBoard:
    """The board content to stage, and the snapshot that records it."""

    board: Board
    content: dict[Path, bytes]
    snapshot: ProjectSnapshot


def capture_board(
    project: Project, *, extra: dict[Path, tuple[bytes, bool]] | None = None
) -> CapturedBoard:
    """Capture the board's bytes, and *extra* documents (path to bytes, modified).

    Raises:
        InvalidProjectError: the project has no board.
    """
    from .projects import InvalidProjectError

    board = project.board
    if board is None:
        raise InvalidProjectError(f"Project has no board: {project.project_file}")
    documents: dict[Path, tuple[bytes, bool]] = {board.path: (board.to_bytes(), False)}
    documents.update(extra or {})
    snapshot = ProjectSnapshot(
        project.project_file,
        hashlib.sha256(project._file._raw).hexdigest(),
        tuple(
            SnapshotDocument(path, hashlib.sha256(raw).hexdigest(), modified)
            for path, (raw, modified) in documents.items()
        ),
    )
    return CapturedBoard(
        board, {path: raw for path, (raw, _) in documents.items()}, snapshot
    )


def run_backend(
    command: Sequence[str], *, cwd: Path, error: type[Exception], label: str
) -> subprocess.CompletedProcess[str]:
    """Run kicad-cli; a crash, a timeout, or a nonzero exit raises *error*."""
    try:
        result = subprocess.run(
            list(command),
            check=False,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            cwd=cwd,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise error(f"{label} execution failed: {exc}") from exc
    if result.returncode != 0:
        raise error(
            f"{label} failed ({result.returncode}): {result.stderr or result.stdout}"
        )
    return result
