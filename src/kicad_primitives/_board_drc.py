"""Project DRC: stage the board model beside the project, run KiCad, read the report.

Lifted from kproj ``design_analyzer`` (``pcb drc --format json
--severity-all``). Differences, on purpose: a nonzero exit is always an
acquisition failure (the package does not pass ``--exit-code-violations``),
a malformed report is an error and never a synthetic finding, and exclusions
are reported as KiCad wrote them, with no severity policy.
"""

from __future__ import annotations

import hashlib
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING

from ._board_stage import capture_board, run_backend
from ._board_types import (
    DrcAcquisitionError,
    DrcIgnoredCheck,
    DrcItem,
    DrcPosition,
    DrcReport,
    DrcSnapshot,
    DrcViolation,
)
from ._erc_context import library_table_snapshot
from ._erc_types import ErcContextError
from ._kicad_cli import resolve_kicad_cli
from ._pending_snapshot import capture_pending, staged_hierarchy
from ._report_json import ReportReader

if TYPE_CHECKING:
    from .projects import Project

SCHEMA = "https://schemas.kicad.org/drc.v1.json"
_READER = ReportReader(DrcAcquisitionError, "DRC")


def _item(value: object) -> DrcItem:
    item = _READER.mapping(value)
    position = _READER.mapping(item.get("pos"))
    return DrcItem(
        _READER.string(item.get("uuid")),
        _READER.string(item.get("description")),
        DrcPosition(
            _READER.number(position.get("x")), _READER.number(position.get("y"))
        ),
    )


def _optional_string(violation: dict[str, object], key: str) -> str | None:
    return _READER.string(violation[key]) if key in violation else None


def _violation(value: object) -> DrcViolation:
    violation = _READER.mapping(value)
    excluded = violation.get("excluded")
    if excluded is not None and not isinstance(excluded, bool):
        raise DrcAcquisitionError("DRC excluded must be a boolean")
    return DrcViolation(
        _READER.string(violation.get("type")),
        _READER.string(violation.get("description")),
        _READER.string(violation.get("severity")),
        tuple(_item(item) for item in _READER.array(violation.get("items"))),
        excluded,
        _optional_string(violation, "exclusion_comment"),
        _optional_string(violation, "comment"),
    )


def _group(report: dict[str, object], key: str) -> tuple[DrcViolation, ...]:
    return tuple(_violation(value) for value in _READER.array(report.get(key)))


def read_report(
    raw: bytes, *, board: Path, snapshot: DrcSnapshot, stdout: str, stderr: str
) -> DrcReport:
    """Read one KiCad DRC JSON report strictly; any mismatch raises."""
    report = _READER.mapping(_READER.load(raw))
    schema = _READER.string(report.get("$schema"))
    if schema != SCHEMA:
        raise DrcAcquisitionError(f"Unsupported DRC JSON schema: {schema}")
    source = _READER.string(report.get("source"))
    if source != board.name:
        raise DrcAcquisitionError("DRC report source does not match the checked board")
    units = _READER.string(report.get("coordinate_units"))
    if units not in {"mm", "mils", "in"}:
        raise DrcAcquisitionError("Unsupported DRC coordinate units")
    severities = tuple(
        _READER.string(value)
        for value in _READER.array(report.get("included_severities"))
    )
    if not {"error", "warning", "exclusion"}.issubset(severities):
        raise DrcAcquisitionError("DRC report omits requested severity coverage")
    checks = tuple(
        DrcIgnoredCheck(
            _READER.string(check.get("key")), _READER.string(check.get("description"))
        )
        for check in map(_READER.mapping, _READER.array(report.get("ignored_checks")))
    )
    return DrcReport(
        source_path=board,
        source=source,
        schema=schema,
        date=_READER.string(report.get("date")),
        kicad_version=_READER.string(report.get("kicad_version")),
        coordinate_units=units,
        included_severities=severities,
        ignored_checks=checks,
        violations=_group(report, "violations"),
        unconnected_items=_group(report, "unconnected_items"),
        schematic_parity=_group(report, "schematic_parity"),
        snapshot=snapshot,
        stdout=stdout,
        stderr=stderr,
    )


def acquire_drc(
    project: Project,
    *,
    schematic_parity: bool,
    refill_zones: bool,
    kicad_cli: str | PathLike[str] | None,
) -> DrcReport:
    """Check the project's board model as staged content; save nothing."""
    hierarchy: dict[Path, tuple[bytes, bool]] = {}
    if schematic_parity:
        pending = capture_pending(project, operation="DRC schematic parity")
        hierarchy = {
            document.path: (pending.content[document.path], document.is_modified)
            for document in pending.documents
        }
    captured = capture_board(project, extra=hierarchy)
    try:
        config_home, symbol_table, footprint_table = library_table_snapshot(project)
    except ErcContextError as exc:
        raise DrcAcquisitionError(f"DRC library context: {exc}") from exc
    extra = {"sym-lib-table": symbol_table, "fp-lib-table": footprint_table}
    rules_path = project.directory / f"{project.base_name}.kicad_dru"
    rules = rules_path.read_bytes() if rules_path.is_file() else None
    if rules is not None:
        extra[rules_path.name] = rules
    snapshot = DrcSnapshot(
        captured.snapshot,
        config_home,
        hashlib.sha256(symbol_table).hexdigest(),
        hashlib.sha256(footprint_table).hexdigest(),
        None if rules is None else hashlib.sha256(rules).hexdigest(),
    )
    cli = resolve_kicad_cli(None if kicad_cli is None else Path(kicad_cli))
    board = captured.board.path
    with staged_hierarchy(
        project, captured.content, prefix="kicad-primitives-drc-", extra=extra
    ) as stage:
        staged = stage / board.relative_to(project.directory)
        output = stage / "kicad-primitives-drc.json"
        command = [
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
        ]
        if schematic_parity:
            command.append("--schematic-parity")
        if refill_zones:
            command.append("--refill-zones")
        command.append(str(staged))
        result = run_backend(
            command, cwd=project.directory, error=DrcAcquisitionError, label="DRC"
        )
        try:
            raw = output.read_bytes()
        except OSError as exc:
            raise DrcAcquisitionError(f"DRC report is missing: {exc}") from exc
    return read_report(
        raw, board=board, snapshot=snapshot, stdout=result.stdout, stderr=result.stderr
    )
