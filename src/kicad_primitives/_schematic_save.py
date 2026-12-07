"""The level-1 Schematic.save() over level-0 bare SheetFile saves.

Write set (ADR 0011 D3, owner amendment on #89): sheet files with unsaved
changes, plus sheet files whose file is missing on disk, so a deleted file is
not lost. Unchanged files that exist are not touched. Order: child sheet files
before their parents.

ADR 0010 removes the hidden validate(), the conflict class, and the retry of
ADR 0011 D4. Failure reporting (owner, #89; ADR 0011 D4 candidate B): every
file in the write set is tried, and each is reported as written or failed.
Nothing is retried; a later save tries again.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from .schematics import (
    InvalidSchematicError,
    SchematicSaveError,
    SheetSaveResult,
    UnsupportedSchematicOperationError,
)

if TYPE_CHECKING:
    from .schematics import Schematic, SheetFile


def _missing(path: Path) -> bool:
    """Whether nothing, not even a dangling link, exists at *path*."""
    return not os.path.lexists(path)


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
    """Write the write set children first with bare saves; report each file."""
    targets = tuple(
        f for f in schematic._write_order() if f._modified or _missing(f.path)
    )
    results: dict[SheetFile, SheetSaveResult] = {}
    for sheet in targets:
        try:
            sheet.save()
        except (OSError, UnsupportedSchematicOperationError) as exc:
            results[sheet] = SheetSaveResult(sheet.path, "failed", str(exc))
        else:
            results[sheet] = SheetSaveResult(sheet.path, "written")
    if any(result.status != "written" for result in results.values()):
        _raise("Some sheet files were not written", targets, results)
