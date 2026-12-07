"""The level-1 Schematic.save() over level-0 bare SheetFile saves.

Write set (ADR 0011 D3): only sheet files with unsaved changes. Unchanged
files are not touched. Order: child sheet files before their parents.

ADR 0010 removes the hidden validate(), the conflict class, and the retry of
ADR 0011 D4; they belong to the client or to level 2. What remains is the
failure reporting (ADR 0010 leaves it open; kept as it was):

- Target problems found before any write (link, multiply linked, missing
  write permission): write nothing.
- Permission error or short-lived system error during a write: report that
  file as failed and go on. No retry.
- Lasting or unknown system error during a write: stop at once.
"""

from __future__ import annotations

import errno
import os
import stat
from typing import TYPE_CHECKING, Literal, NoReturn

from .schematics import (
    InvalidSchematicError,
    SchematicSaveError,
    SheetSaveResult,
    UnsupportedSchematicOperationError,
)

if TYPE_CHECKING:
    from .schematics import Schematic, SheetFile

_TRANSIENT = frozenset(
    {errno.EINTR, errno.EAGAIN, errno.EWOULDBLOCK, errno.EBUSY, errno.ETIMEDOUT}
)
_PERMISSION = frozenset({errno.EACCES, errno.EPERM})
_Kind = Literal["transient", "permission", "lasting"]


def _kind(exc: OSError) -> _Kind:
    """Classify a write error; an unknown error is lasting, so the save stops."""
    if isinstance(exc, PermissionError) or exc.errno in _PERMISSION:
        return "permission"
    if (
        isinstance(exc, (InterruptedError, BlockingIOError, TimeoutError))
        or exc.errno in _TRANSIENT
    ):
        return "transient"
    return "lasting"


def _target_problem(sheet: SheetFile) -> str | None:
    """Return why the file cannot be replaced in place, or None."""
    try:
        info = sheet.path.lstat()
    except FileNotFoundError:
        info = None  # A bare save writes a deleted file again.
    if info is not None:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return "not a regular, non-symlink, singly linked file"
        if not stat.S_IMODE(info.st_mode) & 0o222 or not os.access(sheet.path, os.W_OK):
            return "file is not writable"
    parent = sheet.path.parent
    try:
        mode = stat.S_IMODE(parent.stat().st_mode)
    except FileNotFoundError:
        return f"directory does not exist: {parent}"
    if not mode & 0o222 or not mode & 0o111 or not os.access(parent, os.W_OK | os.X_OK):
        return f"directory is not writable: {parent}"
    return None


def _raise(
    message: str,
    changed: tuple[SheetFile, ...],
    results: dict[SheetFile, SheetSaveResult],
) -> NoReturn:
    ordered = tuple(
        results.get(sheet, SheetSaveResult(sheet.path, "unsaved", "not written"))
        for sheet in changed
    )
    raise SchematicSaveError(message, ordered)


def validate(schematic: Schematic) -> None:
    """Run the content checks on every changed sheet file; write nothing."""
    changed = tuple(f for f in schematic._write_order() if f._modified)
    failures: dict[SheetFile, SheetSaveResult] = {}
    for sheet in changed:
        try:
            sheet.validate()
        except (InvalidSchematicError, UnsupportedSchematicOperationError) as exc:
            failures[sheet] = SheetSaveResult(sheet.path, "failed", str(exc))
    if failures:
        _raise("Invalid content; nothing was written", changed, failures)


def save(schematic: Schematic) -> None:
    """Write every changed sheet file, children first, with bare saves."""
    changed = tuple(f for f in schematic._write_order() if f._modified)
    if not changed:
        return
    blocked = {
        sheet: SheetSaveResult(sheet.path, "failed", problem)
        for sheet in changed
        if (problem := _target_problem(sheet)) is not None
    }
    if blocked:
        _raise("Cannot write some sheet files; nothing was written", changed, blocked)
    results: dict[SheetFile, SheetSaveResult] = {}
    for index, sheet in enumerate(changed):
        try:
            sheet.save()
        except OSError as exc:
            results[sheet] = SheetSaveResult(sheet.path, "failed", str(exc))
            if _kind(exc) == "lasting":
                for later in changed[index + 1 :]:
                    results[later] = SheetSaveResult(
                        later.path, "unsaved", "save stopped early"
                    )
                _raise("A lasting error stopped the save", changed, results)
        except UnsupportedSchematicOperationError as exc:
            results[sheet] = SheetSaveResult(sheet.path, "failed", str(exc))
        else:
            results[sheet] = SheetSaveResult(sheet.path, "written")
    if any(result.status != "written" for result in results.values()):
        _raise("Some sheet files were not written", changed, results)
