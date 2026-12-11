"""Dependency-free board views, DRC report values, and export results.

The PCB module (:mod:`kicad_primitives.pcbs`) re-exports every public name.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ._footprint_types import FootprintAttribute, Pad, _select_attribute
from ._snapshot_types import ProjectSnapshot

BoardSide = Literal["top", "bottom"]


class InvalidBoardError(ValueError):
    """The file is not a structurally valid KiCad board."""


@dataclass(frozen=True)
class PlacedFootprint:
    """One footprint placed on a board, as immutable data.

    ``lib_id`` is the footprint identity that KiCad writes on the board
    (``Library:Name``). The ``Footprint`` attribute, when present, is the
    schematic's value and can differ; the package reports both and does not
    reconcile them. ``x``, ``y``, and ``rotation`` are the board placement
    in millimetres and degrees. ``side`` is ``"bottom"`` for a footprint on
    a ``B.`` layer, else ``"top"``. ``footprint_type`` is ``smd``,
    ``through_hole``, or ``unspecified``; ``flags`` holds the other
    ``(attr …)`` tokens, such as ``exclude_from_bom``,
    ``exclude_from_pos_files``, ``dnp``, and ``board_only``. ``path`` is the
    symbol UUID path that links the footprint to the schematic, or empty.
    Each pad keeps footprint-local ``x`` and ``y``; its ``rotation`` is the
    angle that the board file holds, which KiCad writes as the pad
    orientation on the board.
    """

    reference: str
    value: str
    lib_id: str
    uuid: str
    layer: str
    side: BoardSide
    x: float
    y: float
    rotation: float
    locked: bool
    description: str
    tags: str
    footprint_type: str
    flags: frozenset[str]
    attributes: tuple[FootprintAttribute, ...]
    path: str
    sheetname: str
    sheetfile: str
    pads: tuple[Pad, ...]

    def attribute(self, name: str) -> FootprintAttribute:
        """Return one attribute; missing raises ``KeyError``, repeats raise.

        Mandatory names (Reference, Value, Datasheet, Description) use
        KiCad's case-insensitive identity.
        """
        return _select_attribute(self.attributes, name, self.reference)


class DrcAcquisitionError(RuntimeError):
    """DRC execution or report intake failed, rather than reporting design findings."""


@dataclass(frozen=True)
class DrcPosition:
    """Numeric item coordinates in the report's declared coordinate units."""

    x: float
    y: float


@dataclass(frozen=True)
class DrcItem:
    """One affected board item, with its UUID, description, and coordinates."""

    uuid: str
    description: str
    position: DrcPosition


@dataclass(frozen=True)
class DrcViolation:
    """One KiCad DRC finding, without application severity or exclusion policy."""

    type: str
    description: str
    severity: str
    items: tuple[DrcItem, ...]
    excluded: bool | None
    exclusion_comment: str | None
    comment: str | None


@dataclass(frozen=True)
class DrcIgnoredCheck:
    """One check that the captured project settings mark as ignored."""

    key: str
    description: str


@dataclass(frozen=True)
class DrcSnapshot:
    """The checked content plus the library and design-rule provenance.

    ``project`` is the :class:`~kicad_primitives.projects.ProjectSnapshot`
    of the captured ``.kicad_pro`` and the staged documents: the board, and
    the schematic hierarchy when schematic parity was checked.
    ``config_home`` is the config directory of the root that holds the
    project, or ``None``. The table hashes are of the staged tables.
    ``design_rules_sha256`` hashes the staged ``<name>.kicad_dru``, or is
    ``None`` when the project has none.
    """

    project: ProjectSnapshot
    config_home: Path | None
    symbol_table_sha256: str
    footprint_table_sha256: str
    design_rules_sha256: str | None


@dataclass(frozen=True)
class DrcReport:
    """A board DRC result with immutable snapshot provenance.

    ``violations``, ``unconnected_items``, and ``schematic_parity`` are
    KiCad's three finding groups, in report order. ``schematic_parity`` is
    empty unless the check asked for parity.
    """

    source_path: Path
    source: str
    schema: str
    date: str
    kicad_version: str
    coordinate_units: str
    included_severities: tuple[str, ...]
    ignored_checks: tuple[DrcIgnoredCheck, ...]
    violations: tuple[DrcViolation, ...]
    unconnected_items: tuple[DrcViolation, ...]
    schematic_parity: tuple[DrcViolation, ...]
    snapshot: DrcSnapshot
    stdout: str
    stderr: str


class BoardExportError(RuntimeError):
    """A board export failed in execution or output intake; nothing was published."""


@dataclass(frozen=True)
class BoardExport:
    """Files that one board export wrote into a new output directory.

    ``files`` are sorted by name. ``snapshot`` records the captured
    ``.kicad_pro`` and the staged board content.
    """

    output_dir: Path
    files: tuple[Path, ...]
    snapshot: ProjectSnapshot
    stdout: str
    stderr: str


__all__ = [
    "BoardExport",
    "BoardExportError",
    "BoardSide",
    "DrcAcquisitionError",
    "DrcIgnoredCheck",
    "DrcItem",
    "DrcPosition",
    "DrcReport",
    "DrcSnapshot",
    "DrcViolation",
    "InvalidBoardError",
    "PlacedFootprint",
]
