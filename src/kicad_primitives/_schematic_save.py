"""The level-1 Schematic.save() over level-0 bare SheetFile saves.

Write set (owner, 2026-12-07, replacing ADR 0011 D3): every sheet file of the
hierarchy, as KiCad does. Order: child sheet files before their parents.

ADR 0010 removes the hidden validate(), the conflict class, and the retry of
ADR 0011 D4. Failure reporting (owner, #89; ADR 0011 D4 candidate B): every
sheet file is tried, and each is reported as written or failed. Nothing is
retried; a later save tries again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NoReturn

from .schematics import (
    InvalidSchematicError,
    SchematicSaveError,
    SheetSaveResult,
    UnsupportedSchematicOperationError,
)

if TYPE_CHECKING:
    from .schematics import Schematic, SheetFile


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
    """Write every sheet file, children first, with bare saves; report each."""
    targets = schematic._write_order()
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
