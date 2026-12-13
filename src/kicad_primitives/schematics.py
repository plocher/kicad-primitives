"""Inspect and edit schematic content within project context.

Parsing uses the private lossless S-expression foundation (ADR 0003).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from math import isfinite
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from lossless_sexpr import AtomNode, Document, ListNode, ParseError, parse, quote

from . import _symbol_persist
from ._erc_types import (
    ErcAcquisitionError,
    ErcContextError,
    ErcIgnoredCheck,
    ErcItem,
    ErcPosition,
    ErcReport,
    ErcSheet,
    ErcSnapshot,
    ErcViolation,
)
from ._kicad_order import PLACED_SYMBOL_FIELDS, field_rank, insert_after, int_cmp
from ._svg_types import SchematicSvgError, SchematicSvgExport, SchematicSvgFile
from ._symbol_parse import _leading_separator_start
from ._symbol_persist import Fingerprint
from ._symbol_types import _MANDATORY, _attribute_key
from ._title_block import TitleBlock, read_title_block

_FLAG_NAMES = frozenset(
    {"dnp", "in_bom", "on_board", "in_pos_files", "exclude_from_sim"}
)
# The KiCad 10 sheet-file format that the package edits and writes.
_WRITE_VERSION = 20260306

if TYPE_CHECKING:
    from .symbols import SymbolLibrary

__all__ = [
    "AmbiguousEmbeddedSymbolError",
    "AmbiguousPlacedSymbolError",
    "Bus",
    "BusEntry",
    "DirectiveLabel",
    "DuplicateUuidError",
    "EmbeddedSymbol",
    "ErcAcquisitionError",
    "ErcContextError",
    "ErcIgnoredCheck",
    "ErcItem",
    "ErcPosition",
    "ErcReport",
    "ErcSheet",
    "ErcSnapshot",
    "ErcViolation",
    "GlobalLabel",
    "HierarchicalLabel",
    "InvalidSchematicError",
    "Junction",
    "Label",
    "NoConnect",
    "PlacedAttribute",
    "PlacedPin",
    "PlacedSymbol",
    "PointHit",
    "PointHitKind",
    "PointItem",
    "Schematic",
    "SchematicConflictError",
    "SchematicError",
    "SchematicSaveError",
    "SchematicSvgError",
    "SchematicSvgExport",
    "SchematicSvgFile",
    "SheetFile",
    "SheetPin",
    "SheetSaveResult",
    "SheetSaveStatus",
    "SheetSymbol",
    "TitleBlock",
    "UnsupportedSchematicOperationError",
    "Wire",
]


class SchematicError(ValueError):
    """Base error for schematic inspection failures."""


class InvalidSchematicError(SchematicError):
    """The file is not a usable KiCad schematic or required structure is missing."""


class AmbiguousPlacedSymbolError(SchematicError):
    """More than one placed symbol matches the requested reference."""


class AmbiguousEmbeddedSymbolError(SchematicError):
    """A cache container or embedded definition has ambiguous identity."""


class UnsupportedSchematicOperationError(SchematicError):
    """The requested schematic operation cannot be performed safely."""


class SchematicConflictError(SchematicError):
    """A sheet file on disk is not the file that was read."""


class DuplicateUuidError(SchematicError):
    """A new item's UUID already exists in the sheet file."""


SheetSaveStatus = Literal["written", "failed", "unsaved"]


@dataclass(frozen=True)
class SheetSaveResult:
    """What :meth:`Schematic.save` or :meth:`Schematic.validate` found for one file.

    ``written``: saved. ``failed``: an error stopped this file; ``reason``
    says which. ``unsaved``: not written; :meth:`Schematic.validate` reports
    the files that pass this way.
    """

    path: Path
    status: SheetSaveStatus
    reason: str = ""


class SchematicSaveError(SchematicError):
    """``Schematic.save()`` or ``validate()`` did not pass every sheet file.

    ``results`` lists each sheet file that save tried (or validate checked),
    children before parents, with the reason. Written files are saved; all others keep their
    unsaved changes.
    """

    def __init__(self, message: str, results: tuple[SheetSaveResult, ...]) -> None:
        detail = "; ".join(
            f"{result.path.name}: {result.status}"
            + (f" ({result.reason})" if result.reason else "")
            for result in results
        )
        super().__init__(f"{message}: {detail}" if detail else message)
        self.results = results


@dataclass(frozen=True)
class PlacedAttribute:
    """One attribute declared on a placed symbol instance."""

    name: str
    value: str


@dataclass(frozen=True, eq=False)
class PlacedSymbol:
    """Artifact-owned placed symbol with live attributes and focused edits."""

    reference: str
    lib_id: str
    uuid: str
    value: str
    footprint: str
    attributes: tuple[PlacedAttribute, ...]
    x: float
    y: float
    rotation: float
    mirror: str
    unit: int
    body_style: int
    in_bom: bool
    dnp: bool
    on_board: bool
    in_pos_files: bool
    exclude_from_sim: bool
    path: Path
    _owner: SheetFile | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _index: int = field(default=-1, init=False, repr=False, compare=False)

    def set_attribute(self, name: str, value: str) -> None:
        """Establish an attribute in memory, without writing or annotating Reference.

        Create missing attributes, update differing values, and leave equal values
        byte-identical. Ambiguous or unsupported edits fail without changing source.
        """
        if self._owner is None:
            raise UnsupportedSchematicOperationError("Symbol has no owning sheet file")
        self._owner._set_attribute(self, name, value)

    def delete_attribute(self, name: str) -> None:
        """Remove one custom attribute in memory, without writing.

        Remove only the selected ``(property ...)`` node and its leading
        separator. A missing name raises ``KeyError``. A repeated name raises
        ``AmbiguousPlacedSymbolError``. Mandatory attributes (Reference, Value,
        Footprint, Datasheet, Description) and flag names raise
        ``UnsupportedSchematicOperationError``. Failures leave source unchanged.
        """
        if self._owner is None:
            raise UnsupportedSchematicOperationError("Symbol has no owning sheet file")
        self._owner._delete_attribute(self, name)

    def attribute(self, name: str) -> PlacedAttribute:
        """Return the unique attribute with this name."""
        matches = tuple(
            p for p in self.attributes if _attribute_key(p.name) == _attribute_key(name)
        )
        if not matches:
            raise KeyError(name)
        if len(matches) > 1:
            raise AmbiguousPlacedSymbolError(
                f"Ambiguous attribute {name!r} on {self.reference!r}"
            )
        return matches[0]


@dataclass(frozen=True, eq=False)
class EmbeddedSymbol:
    """One source-backed definition in a schematic's embedded symbol cache."""

    lib_id: str
    _owner: SheetFile = field(repr=False, compare=False)
    _alive: bool = field(default=True, init=False, repr=False, compare=False)

    def update_from_library(self, library: SymbolLibrary, name: str) -> None:
        """Replace this embedded copy with *name* from *library*, in memory.

        The library definition is materialized under this embedded identity.
        Placements and unrelated source are preserved. The edit is not saved
        and not checked electrically; a client that cares compares
        ``project.netlist()`` before and after. Inheritance, pin additions or
        removals, and changes to pin names, geometry, visibility, alternates,
        or unknown content are not supported yet and fail before any change.
        """
        from ._schematic_restore import update_definition

        if not self._alive:
            raise UnsupportedSchematicOperationError(
                f"Embedded symbol handle is stale after revert: {self.lib_id}"
            )

        update_definition(self._owner, self.lib_id, library, name)


def _live_owner(item: EditableItem) -> SheetFile:
    """The sheet file of a live item handle, or raise for a stale one."""
    if item._owner is None:
        raise UnsupportedSchematicOperationError(
            f"{type(item).__name__} handle is stale: the item was removed, "
            "or the sheet file was reverted"
        )
    return item._owner


class _Removable:
    """``remove()`` for live item handles."""

    def remove(self) -> None:
        """Remove this item from its sheet file, in memory; the handle goes stale.

        Only this item's node goes; no other item changes, and no wire is
        merged.

        Raises:
            UnsupportedSchematicOperationError: the handle is stale, the
                format is read-only, or the item has no unique UUID.
        """
        from ._schematic_items import remove

        item = cast("EditableItem", self)
        remove(_live_owner(item), item)


@dataclass(frozen=True)
class Wire(_Removable):
    """A wire polyline in schematic space.

    A wire of a loaded sheet file is a live handle: it follows edits, and
    :meth:`remove` and :meth:`move_end` change its sheet file in memory.
    """

    points: tuple[tuple[float, float], ...]
    uuid: str = ""
    _owner: SheetFile | None = field(
        default=None, init=False, repr=False, compare=False
    )

    def move_end(self, end: Literal["start", "end"], x: float, y: float) -> None:
        """Move the first (``"start"``) or last (``"end"``) point to ``(x, y)`` mm.

        Only that point changes; nothing attached moves with it, and no
        junction is added. A move to the same point is a no-op.

        Raises:
            ValueError: *end* is not ``"start"`` or ``"end"``, a coordinate
                is not finite, or the wire would have zero length.
            TypeError: a coordinate is not a number.
            UnsupportedSchematicOperationError: as :meth:`remove`.
        """
        from ._schematic_items import move_wire_end

        move_wire_end(_live_owner(self), self, end, x, y)


@dataclass(frozen=True)
class Bus:
    """A bus polyline in schematic space."""

    points: tuple[tuple[float, float], ...]
    uuid: str = ""


@dataclass(frozen=True)
class BusEntry:
    """A bus entry: a short diagonal from ``(x, y)`` to ``(x + width, y + height)``."""

    x: float
    y: float
    width: float
    height: float
    uuid: str = ""


class _Movable(_Removable):
    """``move()`` for live label handles."""

    def move(self, x: float, y: float) -> None:
        """Move this label to ``(x, y)`` mm, in memory; its fields move with it.

        Rotation, text, and shape stay. A move to the same point is a no-op.

        Raises:
            ValueError, TypeError: a coordinate is not a finite number.
            UnsupportedSchematicOperationError: as :meth:`remove`.
        """
        from ._schematic_items import move_label

        label = cast("AnyLabel", self)
        move_label(_live_owner(label), label, x, y)


@dataclass(frozen=True)
class Junction(_Removable):
    """A junction point; a live handle with :meth:`remove`."""

    x: float
    y: float
    uuid: str = ""
    _owner: SheetFile | None = field(
        default=None, init=False, repr=False, compare=False
    )


@dataclass(frozen=True)
class Label(_Movable):
    """A local net label; a live handle with :meth:`move` and :meth:`remove`."""

    text: str
    x: float
    y: float
    rotation: float = 0.0
    uuid: str = ""
    kind: str = "label"
    _owner: SheetFile | None = field(
        default=None, init=False, repr=False, compare=False
    )


@dataclass(frozen=True)
class GlobalLabel(_Movable):
    """A global net label; a live handle with :meth:`move` and :meth:`remove`."""

    text: str
    x: float
    y: float
    rotation: float = 0.0
    shape: str = ""
    uuid: str = ""
    _owner: SheetFile | None = field(
        default=None, init=False, repr=False, compare=False
    )


@dataclass(frozen=True)
class HierarchicalLabel(_Movable):
    """A hierarchical sheet pin label; a live handle with :meth:`move` and :meth:`remove`."""

    text: str
    x: float
    y: float
    rotation: float = 0.0
    shape: str = ""
    uuid: str = ""
    _owner: SheetFile | None = field(
        default=None, init=False, repr=False, compare=False
    )


@dataclass(frozen=True)
class DirectiveLabel:
    """A directive label, such as a net-class flag (KiCad ``SCH_DIRECTIVE_LABEL``)."""

    text: str
    x: float
    y: float
    rotation: float = 0.0
    shape: str = ""
    uuid: str = ""


@dataclass(frozen=True)
class NoConnect(_Removable):
    """A no-connect marker; a live handle with :meth:`remove`."""

    x: float
    y: float
    uuid: str = ""
    _owner: SheetFile | None = field(
        default=None, init=False, repr=False, compare=False
    )


AnyLabel = Label | GlobalLabel | HierarchicalLabel
EditableItem = Wire | Junction | NoConnect | Label | GlobalLabel | HierarchicalLabel
# Sheet-file tuples whose items are live handles, refreshed after each edit.
_EDITABLE_FIELDS = (
    "wires",
    "junctions",
    "labels",
    "global_labels",
    "hierarchical_labels",
    "no_connects",
)


@dataclass(frozen=True)
class SheetPin:
    """One pin on a sheet symbol; it connects at ``(x, y)`` (KiCad ``SCH_SHEET_PIN``)."""

    name: str
    shape: str
    x: float
    y: float
    rotation: float = 0.0
    uuid: str = ""


@dataclass(frozen=True)
class SheetSymbol:
    """The box on a parent sheet file that points at a target sheet file (KiCad ``SCH_SHEET``)."""

    name: str
    filename: str
    x: float
    y: float
    width: float
    height: float
    uuid: str = ""
    pins: tuple[SheetPin, ...] = ()


@dataclass(frozen=True)
class PlacedPin:
    """One pin of a placed symbol, with its connection point in sheet coordinates.

    ``x`` and ``y`` are millimetres on the sheet, rounded to KiCad's schematic
    unit (100 nm) as KiCad reads them. ``unit`` and ``body_style`` are the
    pin's own values in the definition; 0 means common to all. ``name`` and
    ``electrical_type`` follow the selected ``alternate`` when there is one.
    """

    number: str
    name: str
    electrical_type: str
    unit: int
    body_style: int
    x: float
    y: float
    hidden: bool = False
    alternate: str = ""


PointHitKind = Literal[
    "wire_end",
    "wire_interior",
    "bus_end",
    "bus_interior",
    "bus_entry",
    "junction",
    "no_connect",
    "label",
    "global_label",
    "hierarchical_label",
    "directive_label",
    "sheet_pin",
    "symbol_pin",
]

PointItem = (
    Wire
    | Bus
    | BusEntry
    | Junction
    | NoConnect
    | Label
    | GlobalLabel
    | HierarchicalLabel
    | DirectiveLabel
    | SheetPin
    | PlacedPin
)


@dataclass(frozen=True)
class PointHit:
    """One item that touches a point, from :meth:`SheetFile.items_at`.

    ``owner`` is the :class:`PlacedSymbol` of a ``symbol_pin`` and the
    :class:`SheetSymbol` of a ``sheet_pin``; it is ``None`` for other kinds.
    """

    kind: PointHitKind
    item: PointItem
    owner: PlacedSymbol | SheetSymbol | None = None


@dataclass(frozen=True, eq=False)
class SheetFile:
    """One ``.kicad_sch`` file: symbols, title block, and electrical geometry.

    KiCad ``SCH_SCREEN``. One object per file inside one schematic, even when
    several sheet symbols use it. A level-0 model (ADR 0010): load, read,
    modify, validate, save, and revert; it has no close. A sheet file knows nothing
    about the hierarchy, so it cannot keep a parent sheet symbol's pins
    matched with its hierarchical labels.
    """

    path: Path
    version: int
    title_block: TitleBlock
    symbols: tuple[PlacedSymbol, ...]
    wires: tuple[Wire, ...] = ()
    junctions: tuple[Junction, ...] = ()
    labels: tuple[Label, ...] = ()
    global_labels: tuple[GlobalLabel, ...] = ()
    hierarchical_labels: tuple[HierarchicalLabel, ...] = ()
    no_connects: tuple[NoConnect, ...] = ()
    sheet_symbols: tuple[SheetSymbol, ...] = ()
    buses: tuple[Bus, ...] = ()
    bus_entries: tuple[BusEntry, ...] = ()
    directive_labels: tuple[DirectiveLabel, ...] = ()
    _document: Document | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _embedded_handles: dict[str, EmbeddedSymbol] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _fingerprint: Fingerprint | None = field(
        default=None, init=False, repr=False, compare=False
    )
    _mode: int = field(default=0o644, init=False, repr=False, compare=False)
    _modified: bool = field(default=False, init=False, repr=False, compare=False)
    # (document, pins per placed symbol): derived from the parsed document and
    # valid while ``_document`` is the same object (see _schematic_pins).
    _pin_cache: tuple[Document | None, tuple[object, ...]] | None = field(
        default=None, init=False, repr=False, compare=False
    )

    @classmethod
    def load(cls, path: str | PathLike[str]) -> SheetFile:
        """Load one ``.kicad_sch`` file into a new, independent model.

        Every call reads the file again and returns a new object, so two
        loads of one file are two models (ADR 0010). Record a fingerprint
        (size and content hash) of the bytes read. A missing,
        non-``.kicad_sch``, or unparsable file raises
        :class:`InvalidSchematicError`. A project joins sheet files that are
        already loaded (:meth:`kicad_primitives.projects.Project.begin`).
        """
        return _read_sheet_file(Path(path).expanduser().absolute())

    @classmethod
    def empty(cls, path: str | PathLike[str]) -> SheetFile:
        """Make an empty sheet-file model for *path* without reading or writing the disk.

        The content is what KiCad writes for a new schematic: the write
        format, a new root UUID, A4 paper, no items, and one sheet instance
        with page 1. :meth:`save` creates the file. Until then,
        :meth:`changed_on_disk` is true only when a file appears at *path*.
        """
        from . import __version__

        location = Path(path).expanduser().absolute()
        source = (
            "(kicad_sch\n"
            f"\t(version {_WRITE_VERSION})\n"
            '\t(generator "kicad_primitives")\n'
            f"\t(generator_version {quote(__version__)})\n"
            f"\t(uuid {quote(str(uuid4()))})\n"
            '\t(paper "A4")\n'
            "\t(lib_symbols)\n"
            "\t(sheet_instances\n"
            '\t\t(path "/"\n'
            '\t\t\t(page "1")\n'
            "\t\t)\n"
            "\t)\n"
            "\t(embedded_fonts no)\n"
            ")\n"
        )
        return _sheet_file_from_document(location, parse(source))

    def changed_on_disk(self) -> bool:
        """Whether the file on disk changed since this sheet file was read or saved.

        A ``stat()`` decides first; the file is hashed only when its size is
        equal and its stamp differs (ADR 0011 D6). A missing file counts as
        changed. This is a query: :meth:`save` does not call it.
        """
        return _symbol_persist.changed_on_disk(self._fingerprint, self.path)

    def validate(self) -> None:
        """Check that the current content can be written; write nothing, run no KiCad.

        :meth:`save` does not call this; call it before a save when wanted.

        Raises:
            UnsupportedSchematicOperationError: the format is read-only.
            InvalidSchematicError: the current source is not a valid sheet file.
        """
        if self.version != _WRITE_VERSION:
            raise UnsupportedSchematicOperationError(
                f"Sheet file format {self.version} is read-only: {self.path}"
            )
        assert self._document is not None
        try:
            _sheet_file_from_document(self.path, parse(self._document.source))
        except (ParseError, RecursionError) as exc:
            raise InvalidSchematicError(f"Invalid sheet file source: {exc}") from exc

    def save(self) -> None:
        """Write this file to its location; check nothing.

        Every call replaces the file whole and atomically with
        :meth:`to_bytes`; an unchanged sheet file writes the same bytes. It runs no :meth:`validate`, no KiCad, makes no
        backup, checks no lock, and does not compare the disk file with the
        file that was read (ADR 0010): use :meth:`changed_on_disk` and
        :meth:`validate` first when wanted. A deleted file is written again
        with its old mode. A link, a multiply linked file, or a file with no
        write permission bits is refused. Failures keep the unsaved changes.
        """
        output = self.to_bytes()
        written = _symbol_persist.write_source(
            self.path,
            output,
            mode=self._mode,
            unsupported_error=UnsupportedSchematicOperationError,
            label="Sheet file",
        )
        self._mark_saved(output, written)

    def _mark_saved(self, output: bytes, info: os.stat_result | None = None) -> None:
        """Record that *output* (stat *info*, when known) is now the disk content."""
        object.__setattr__(self, "_fingerprint", Fingerprint.of(output, info))
        if info is not None:
            object.__setattr__(self, "_mode", stat.S_IMODE(info.st_mode))
        object.__setattr__(self, "_modified", self.to_bytes() != output)

    def revert(self) -> None:
        """Drop unsaved changes and reload this file from disk.

        The object keeps its identity and ``is_modified`` becomes false.
        Placed-symbol and embedded-symbol handles taken before the revert
        become stale; get fresh ones. A missing file, or a disk file that is
        not the file that was read, raises :class:`SchematicConflictError`
        and changes nothing.
        """
        try:
            info = self.path.stat()
            raw = self.path.read_bytes()
        except FileNotFoundError as exc:
            raise SchematicConflictError(
                f"Sheet file no longer exists: {self.path}"
            ) from exc
        if self._fingerprint is not None:
            decision = self._fingerprint.quick(info)
            if decision is False or (
                decision is None and not self._fingerprint.matches(raw)
            ):
                raise SchematicConflictError(f"Sheet file changed on disk: {self.path}")
        self._adopt(_parse_sheet_file(self.path, raw), Fingerprint.of(raw, info))
        object.__setattr__(self, "_mode", stat.S_IMODE(info.st_mode))

    def _adopt(self, fresh: SheetFile, fingerprint: Fingerprint) -> None:
        """Replace content with *fresh*, read from *raw*; invalidate old handles."""
        for symbol in self.symbols:
            object.__setattr__(symbol, "_owner", None)
        for name in _EDITABLE_FIELDS:
            for old in getattr(self, name):
                object.__setattr__(old, "_owner", None)
        for handle in self._embedded_handles.values():
            object.__setattr__(handle, "_alive", False)
        self._embedded_handles.clear()
        for item in fields(self):
            if item.init and item.name != "path":
                object.__setattr__(self, item.name, getattr(fresh, item.name))
        for symbol in self.symbols:
            object.__setattr__(symbol, "_owner", self)
        for name in _EDITABLE_FIELDS:
            for new in getattr(self, name):
                object.__setattr__(new, "_owner", self)
        object.__setattr__(self, "_document", fresh._document)
        object.__setattr__(self, "_fingerprint", fingerprint)
        object.__setattr__(self, "_modified", False)

    @property
    def embedded_symbols(self) -> tuple[EmbeddedSymbol, ...]:
        """Embedded definitions in source order, with stable object identity."""
        from ._schematic_restore import cache_nodes

        nodes = cache_nodes(self)
        for lib_id in nodes:
            if lib_id not in self._embedded_handles:
                self._embedded_handles[lib_id] = EmbeddedSymbol(lib_id, self)
        return tuple(self._embedded_handles[lib_id] for lib_id in nodes)

    def embedded_symbol(self, lib_id: str) -> EmbeddedSymbol:
        """Select one unambiguous embedded definition, or raise KeyError."""
        for symbol in self.embedded_symbols:
            if symbol.lib_id == lib_id:
                return symbol
        raise KeyError(lib_id)

    def placed_pins(self, symbol: PlacedSymbol) -> tuple[PlacedPin, ...]:
        """Return the pins of one placed symbol, at their sheet positions.

        Apply the symbol's position, rotation, mirror, unit, and body style to
        the pins of its embedded definition, as KiCad does
        (``SCH_PIN::GetPosition``). Pins with unit or body style 0 are common
        and always present. Pins come in definition order. Read only.

        Raises:
            UnsupportedSchematicOperationError: *symbol* is not a current
                symbol of this sheet file, or its embedded definition has
                ``extends`` (KiCad writes only flattened definitions).
            InvalidSchematicError: no embedded definition, or a rotation
                that is not 0, 90, 180, or 270.
        """
        from ._schematic_pins import placed_pins

        return placed_pins(self, symbol)

    def items_at(self, x: float, y: float) -> tuple[PointHit, ...]:
        """Return every item that touches the point ``(x, y)``, in millimetres.

        The match is exact in KiCad's schematic unit (100 nm): both sides are
        rounded as KiCad rounds a file coordinate, with no other tolerance.
        Hits come in this order of kinds, each in file order: wires, buses,
        bus entries, junctions, no-connects, labels, global labels,
        hierarchical labels, directive labels, sheet pins, symbol pins. A
        point on a wire or bus segment that is not an end is an ``interior``
        hit; whether KiCad connects it is KiCad's rule (see
        ``docs/schematics.md``). Read only.

        Raises:
            UnsupportedSchematicOperationError, InvalidSchematicError: as
                :meth:`placed_pins`, for any placed symbol on the sheet.
        """
        from ._schematic_pins import items_at

        return items_at(self, x, y)

    def add_wire(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        *,
        uuid: str | None = None,
    ) -> Wire:
        """Add one wire segment from *start* to *end* (mm), in memory; return its handle.

        The node is KiCad 10's own form (default stroke) and goes where
        KiCad's save puts it: items by type, then by UUID. Coordinates are
        rounded to KiCad's 100 nm unit. No junction is added and no wire is
        split or merged: a wire end on another wire's interior connects in
        KiCad only with a junction there (:meth:`add_junction`).

        Args:
            start: The first point, ``(x, y)`` in millimetres.
            end: The second point; it must differ from *start*.
            uuid: The new item's UUID; a random one when ``None``.

        Raises:
            DuplicateUuidError: *uuid* already exists in this sheet file.
            ValueError: an invalid UUID, a non-finite coordinate, or a
                zero-length wire.
            TypeError: a point is not a pair of numbers.
            UnsupportedSchematicOperationError: the format is read-only.
        """
        from ._schematic_items import add_wire

        return add_wire(self, start, end, uuid)

    def add_junction(self, x: float, y: float, *, uuid: str | None = None) -> Junction:
        """Add one junction at ``(x, y)`` mm, in memory; return its handle.

        KiCad's default diameter and color. Raises as :meth:`add_wire`.
        """
        from ._schematic_items import add_junction

        return add_junction(self, x, y, uuid)

    def add_no_connect(
        self, x: float, y: float, *, uuid: str | None = None
    ) -> NoConnect:
        """Add one no-connect marker at ``(x, y)`` mm, in memory; return its handle.

        Raises as :meth:`add_wire`.
        """
        from ._schematic_items import add_no_connect

        return add_no_connect(self, x, y, uuid)

    def add_label(
        self,
        text: str,
        x: float,
        y: float,
        *,
        rotation: float = 0,
        uuid: str | None = None,
    ) -> Label:
        """Add one local net label at ``(x, y)`` mm, in memory; return its handle.

        *text* is the label text as the file stores it: one nonempty line.
        *rotation* is 0, 90, 180, or 270; the justification follows it as
        in KiCad. The font is KiCad's default 1.27 mm. Otherwise as
        :meth:`add_wire`.

        Raises:
            ValueError: also for empty or multi-line text, or another rotation.
        """
        from ._schematic_items import add_label

        label = add_label(self, "label", text, x, y, rotation, "", uuid)
        assert isinstance(label, Label)
        return label

    def add_global_label(
        self,
        text: str,
        x: float,
        y: float,
        *,
        rotation: float = 0,
        shape: str = "bidirectional",
        uuid: str | None = None,
    ) -> GlobalLabel:
        """Add one global label at ``(x, y)`` mm, in memory; return its handle.

        *shape* is ``input``, ``output``, ``bidirectional`` (KiCad's
        default), ``tri_state``, or ``passive``. The label gets the hidden
        Intersheetrefs field that KiCad gives a new global label, at the
        label position; KiCad's editor places it again when a user asks.
        Otherwise as :meth:`add_label`.
        """
        from ._schematic_items import add_label

        label = add_label(self, "global_label", text, x, y, rotation, shape, uuid)
        assert isinstance(label, GlobalLabel)
        return label

    def add_hierarchical_label(
        self,
        text: str,
        x: float,
        y: float,
        *,
        rotation: float = 0,
        shape: str = "input",
        uuid: str | None = None,
    ) -> HierarchicalLabel:
        """Add one hierarchical label at ``(x, y)`` mm, in memory; return its handle.

        *shape* as :meth:`add_global_label`; KiCad's default is ``input``.
        A sheet file does not know its parent sheet symbols, so no sheet pin
        is added. Otherwise as :meth:`add_label`.
        """
        from ._schematic_items import add_label

        label = add_label(self, "hierarchical_label", text, x, y, rotation, shape, uuid)
        assert isinstance(label, HierarchicalLabel)
        return label

    @property
    def is_modified(self) -> bool:
        """Whether an edit changed this file since it was loaded, saved, or reverted.

        Edits set the flag (ADR 0009). An edit back to the original content
        leaves it set; save or revert clears it.
        """
        return self._modified

    def to_bytes(self) -> bytes:
        """Preview pending source without writing or running electrical checks."""
        if self._document is None:
            raise UnsupportedSchematicOperationError("Schematic has no source")
        return self._document.source.encode("utf-8")

    def erc(self, *, kicad_cli: str | PathLike[str] | None = None) -> ErcReport:
        """Reject document-only ERC because the backend cannot honor that scope."""
        raise UnsupportedSchematicOperationError(
            "Document-only ERC is unsupported; request the full hierarchy on Project.erc"
        )

    def _set_attribute(self, symbol: PlacedSymbol, name: str, value: str) -> None:
        if not isinstance(name, str) or not isinstance(value, str):
            raise TypeError("Attribute name and value must be strings")
        if not name or "\x00" in name or "\x00" in value:
            raise ValueError("Attribute name must be nonempty; NUL is not supported")
        name.encode("utf-8")
        value.encode("utf-8")
        root, node = self._editable_node(symbol)
        matches = tuple(
            p
            for p in node.child_lists("property")
            if _attribute_key(_atom(p, 1).value) == _attribute_key(name)
        )
        if len(matches) > 1:
            raise AmbiguousPlacedSymbolError(f"Ambiguous attribute {name!r}")
        if matches and _atom(matches[0], 2).value == value:
            return
        if _attribute_key(name) == "reference":
            raise UnsupportedSchematicOperationError(
                "Reference requires reference annotation"
            )
        if name in _FLAG_NAMES:
            raise UnsupportedSchematicOperationError("Flags are not named attributes")
        if _attribute_key(name) == "value" and _is_power_symbol(root, symbol):
            raise UnsupportedSchematicOperationError(
                "Power-symbol Value changes are electrical edits"
            )
        assert self._document is not None
        before = self._document.source
        if matches:
            token = _atom(matches[0], 2)
            start, end, replacement = token.span.start, token.span.end, quote(value)
        else:
            # KiCad writes mandatory fields first, then user fields.
            properties = node.child_lists("property")
            rank = field_rank(name, PLACED_SYMBOL_FIELDS)
            ranks = [
                field_rank(_atom(p, 1).value, PLACED_SYMBOL_FIELDS) for p in properties
            ]
            index = insert_after(ranks, rank, int_cmp)
            anchor = properties[index if index is not None else 0]
            start = end = (
                anchor.span.end if index is not None else _before(before, anchor)
            )
            replacement = _attribute_fragment(before, node, anchor, name, value)
        edited = before[:start] + replacement + before[end:]
        updated = _sheet_file_from_document(self.path, parse(edited))
        if updated.symbols[symbol._index].attribute(name).value != value:
            raise InvalidSchematicError(
                "Edit did not establish the requested attribute"
            )
        self._accept_document(updated)

    def _editable_node(self, symbol: PlacedSymbol) -> tuple[ListNode, ListNode]:
        """Return the root and the writable source node for one placed symbol."""
        if self.version != _WRITE_VERSION:
            raise UnsupportedSchematicOperationError(
                f"Format {self.version} is read-only"
            )
        assert self._document is not None
        root = self._document.roots()[0]
        assert isinstance(root, ListNode)
        nodes = tuple(
            n
            for n in root.child_lists("symbol")
            if _placed_symbol(n, self.path) is not None
        )
        node = nodes[symbol._index]
        if not symbol.uuid or len(node.child_lists("uuid")) != 1:
            raise UnsupportedSchematicOperationError(
                "Editing requires one nonempty symbol UUID"
            )
        if sum(s.uuid == symbol.uuid for s in self.symbols) != 1:
            raise AmbiguousPlacedSymbolError(f"Ambiguous symbol UUID {symbol.uuid!r}")
        return root, node

    def _delete_attribute(self, symbol: PlacedSymbol, name: str) -> None:
        if not isinstance(name, str):
            raise TypeError("Attribute name must be a string")
        if not name or "\x00" in name:
            raise ValueError("Attribute name must be nonempty; NUL is not supported")
        name.encode("utf-8")
        if _attribute_key(name) in _MANDATORY:
            raise UnsupportedSchematicOperationError(
                f"Mandatory attribute {name!r} cannot be deleted"
            )
        if name in _FLAG_NAMES:
            raise UnsupportedSchematicOperationError("Flags are not named attributes")
        _root, node = self._editable_node(symbol)
        matches = tuple(
            p for p in node.child_lists("property") if _atom(p, 1).value == name
        )
        if not matches:
            raise KeyError(name)
        if len(matches) > 1:
            raise AmbiguousPlacedSymbolError(f"Ambiguous attribute {name!r}")
        assert self._document is not None
        before = self._document.source
        start = _leading_separator_start(before, matches[0].span.start)
        edited = before[:start] + before[matches[0].span.end :]
        updated = _sheet_file_from_document(self.path, parse(edited))
        remaining = updated.symbols[symbol._index]
        if (
            any(p.name == name for p in remaining.attributes)
            or len(remaining.attributes) != len(symbol.attributes) - 1
        ):
            raise InvalidSchematicError("Edit did not remove the requested attribute")
        self._accept_document(updated)

    def _accept_document(self, updated: SheetFile) -> None:
        changed = self.to_bytes() != updated.to_bytes()
        for old, new in zip(self.symbols, updated.symbols, strict=True):
            object.__setattr__(old, "attributes", new.attributes)
            object.__setattr__(old, "value", new.value)
            object.__setattr__(old, "footprint", new.footprint)
        object.__setattr__(self, "_document", updated._document)
        if changed:
            object.__setattr__(self, "_modified", True)

    def _accept_items(self, updated: SheetFile) -> None:
        """Adopt *updated* after an item edit; keep live handles, stale removed ones.

        A handle keeps its identity while its UUID stays unique in the file;
        its fields follow the new source. Placed symbols are unchanged by
        item edits and keep their handles and indexes.
        """
        if len(updated.symbols) != len(self.symbols):
            raise InvalidSchematicError("Item edit changed the placed symbols")
        changed = self.to_bytes() != updated.to_bytes()
        for name in _EDITABLE_FIELDS:
            olds: tuple[EditableItem, ...] = getattr(self, name)
            news: tuple[EditableItem, ...] = getattr(updated, name)
            old_ids = [item.uuid for item in olds]
            new_ids = [item.uuid for item in news]
            by_uuid = {
                item.uuid: item
                for item in olds
                if item.uuid
                and old_ids.count(item.uuid) == 1
                and new_ids.count(item.uuid) == 1
            }
            kept: list[EditableItem] = []
            for new in news:
                prior = by_uuid.pop(new.uuid, None) if new.uuid else None
                if prior is None:
                    object.__setattr__(new, "_owner", self)
                    kept.append(new)
                    continue
                for item in fields(new):
                    if item.init:
                        object.__setattr__(prior, item.name, getattr(new, item.name))
                kept.append(prior)
            alive = {id(item) for item in kept}
            for old in olds:
                if id(old) not in alive:
                    object.__setattr__(old, "_owner", None)
            object.__setattr__(self, name, tuple(kept))
        object.__setattr__(self, "_document", updated._document)
        if changed:
            object.__setattr__(self, "_modified", True)

    def symbol(self, reference: str) -> PlacedSymbol:
        """Return the unique placed symbol with this reference."""
        matches = tuple(s for s in self.symbols if s.reference == reference)
        if not matches:
            raise KeyError(reference)
        if len(matches) > 1:
            raise AmbiguousPlacedSymbolError(
                f"Ambiguous placed symbol reference {reference!r}"
            )
        return matches[0]


class Schematic:
    """The project's set of sheet trees, as one document (KiCad ``SCHEMATIC``).

    It joins sheet files that are already loaded and reads no file. A file
    that several sheet symbols use is one :class:`SheetFile`. There is no
    hidden root: each top-level sheet is the root of one tree. Entry is
    through :meth:`kicad_primitives.projects.Project.schematic`.
    """

    def __init__(
        self, roots: tuple[Path, ...], sheet_files: Mapping[Path, SheetFile]
    ) -> None:
        self._roots = roots
        self._files: dict[Path, SheetFile] = {}
        self._load(sheet_files, read=False)

    def _load(self, available: Mapping[Path, SheetFile], *, read: bool) -> None:
        """Walk every tree over *available* sheet files, keyed by normalized path.

        A sheet file that is not available raises, or, with *read* (revert
        only), is read from disk.
        """
        loaded: dict[Path, SheetFile] = {}
        active: set[Path] = set()

        def visit(path: Path) -> None:
            if path in active:
                raise UnsupportedSchematicOperationError(
                    f"Cyclic schematic hierarchy: {path}"
                )
            if path in loaded:
                return
            sheet_file = available.get(path)
            if sheet_file is None:
                if not read or not path.is_file():
                    raise InvalidSchematicError(f"Missing sheet file: {path}")
                sheet_file = _read_sheet_file(path)
            loaded[path] = sheet_file
            active.add(path)
            for sheet in sheet_file.sheet_symbols:
                if "${" in sheet.filename:
                    raise UnsupportedSchematicOperationError(
                        f"Unsupported Sheetfile with a variable: {sheet.filename}"
                    )
                visit(Path(os.path.normpath(path.parent / sheet.filename)))
            active.remove(path)

        for root in self._roots:
            visit(Path(os.path.abspath(root)))
        self._files = loaded

    @property
    def files(self) -> tuple[SheetFile, ...]:
        """Every sheet file once, in walk order: each tree depth-first, roots first."""
        return tuple(self._files.values())

    @property
    def root_files(self) -> tuple[SheetFile, ...]:
        """The sheet files of the top-level sheets, in project order."""
        return tuple(self._files[Path(os.path.abspath(root))] for root in self._roots)

    def file(self, path: str | PathLike[str]) -> SheetFile:
        """Return the sheet file at *path*, or raise ``KeyError`` for an outsider."""
        target = Path(path).expanduser().resolve()
        for sheet_file in self._files.values():
            if sheet_file.path.resolve() == target:
                return sheet_file
        raise KeyError(f"Sheet file is not part of this schematic: {target}")

    @property
    def is_modified(self) -> bool:
        """Whether any sheet file has unsaved changes."""
        return any(sheet_file.is_modified for sheet_file in self._files.values())

    def validate(self) -> None:
        """Run the content checks on every changed sheet file; write nothing.

        :meth:`save` does not call this; call it before a save when wanted.

        Raises:
            SchematicSaveError: some changed sheet files have invalid content
                or a read-only format. ``results`` names them.
        """
        from . import _schematic_save

        _schematic_save.validate(self)

    def save(self) -> None:
        """Write every sheet file of the hierarchy, as KiCad does.

        Owner decision 2026-12-07 (ADR 0010 amendment, replacing ADR 0011
        D3): level 1 follows KiCad and writes every sheet file, changed or
        not. An unchanged sheet file gets the same bytes; a deleted one is
        written again. Child sheet files are written before their parents,
        each with the bare :meth:`SheetFile.save`. The save runs no
        :meth:`validate`, no KiCad, makes no backup, checks no lock, and does
        not compare disk files with the files that were read (ADR 0010): use
        :meth:`SheetFile.changed_on_disk` and :meth:`validate` first when
        wanted.

        Every sheet file is tried. A file that fails is reported and keeps
        its unsaved changes; the save goes on with the others. Nothing is
        retried; a later save tries again.

        Raises:
            SchematicSaveError: not every sheet file was written.
                ``results`` lists each one as written or failed.
        """
        from . import _schematic_save

        _schematic_save.save(self)

    def revert(self) -> None:
        """Drop all unsaved changes and reload the whole hierarchy from disk.

        The Schematic and its sheet files keep their identity, and
        ``is_modified`` becomes false. Handles to things inside them become
        stale; get fresh ones. Every sheet file is checked first: if any is
        missing or is not the file that was read, raise
        :class:`SchematicConflictError` naming them, and change nothing. The
        trees are walked again, so sheet files that are no longer reachable
        leave :attr:`files` and newly reachable ones join it.
        """
        conflicts = [
            sheet_file.path
            for sheet_file in self._files.values()
            if not _matches_disk(sheet_file)
        ]
        if conflicts:
            names = ", ".join(str(path) for path in conflicts)
            raise SchematicConflictError(f"Cannot revert; changed on disk: {names}")
        for sheet_file in self._files.values():
            sheet_file.revert()
        self._load(self._files, read=True)

    def _write_order(self) -> tuple[SheetFile, ...]:
        """Every loaded sheet file once, each child before its parents."""
        order: dict[Path, SheetFile] = {}

        def visit(path: Path) -> None:
            if path in order or path not in self._files:
                return
            sheet_file = self._files[path]
            for sheet in sheet_file.sheet_symbols:
                visit(Path(os.path.normpath(path.parent / sheet.filename)))
            order[path] = sheet_file

        for root in self._roots:
            visit(Path(os.path.abspath(root)))
        for path in self._files:
            visit(path)
        return tuple(order.values())

    def _rebind(self, roots: tuple[Path, ...], files: tuple[SheetFile, ...]) -> None:
        """Adopt relocated paths after a successful project save-as."""
        self._roots = roots
        self._files = {sheet_file.path: sheet_file for sheet_file in files}


def _matches_disk(sheet_file: SheetFile) -> bool:
    """Whether the disk file is still the file that was read (stat first)."""
    fingerprint = sheet_file._fingerprint
    try:
        return fingerprint is None or fingerprint.matches_path(sheet_file.path)
    except FileNotFoundError:
        return False


def _read_sheet_file(location: Path) -> SheetFile:
    """Read and parse one ``.kicad_sch`` file and fingerprint the bytes read."""
    if not location.is_file():
        raise InvalidSchematicError(f"Schematic file not found: {location}")
    if location.suffix.lower() != ".kicad_sch":
        raise InvalidSchematicError(
            f"Expected .kicad_sch file, got: {location.suffix or '<none>'}"
        )
    try:
        fingerprint, raw = Fingerprint.read(location)
    except OSError as exc:
        raise InvalidSchematicError(f"Cannot read schematic: {exc}") from exc
    sheet_file = _parse_sheet_file(location, raw)
    object.__setattr__(sheet_file, "_fingerprint", fingerprint)
    try:
        object.__setattr__(sheet_file, "_mode", stat.S_IMODE(location.stat().st_mode))
    except OSError as exc:
        raise InvalidSchematicError(f"Cannot read schematic: {exc}") from exc
    return sheet_file


def _parse_sheet_file(location: Path, raw: bytes) -> SheetFile:
    try:
        document = parse(raw.decode("utf-8"))
    except (UnicodeError, ParseError, RecursionError) as exc:
        raise InvalidSchematicError(f"Invalid schematic syntax: {exc}") from exc
    return _sheet_file_from_document(location, document)


def _sheet_file_from_document(path: Path, document: Document) -> SheetFile:
    roots = document.roots()
    if (
        len(roots) != 1
        or not isinstance(roots[0], ListNode)
        or roots[0].head != "kicad_sch"
    ):
        raise InvalidSchematicError("Expected one kicad_sch root")
    root = roots[0]
    version = _format_version(root)
    title_block = _title_block(root)
    symbols = tuple(
        symbol
        for node in root.child_lists("symbol")
        if (symbol := _placed_symbol(node, path)) is not None
    )
    schematic = SheetFile(
        path=path,
        version=version,
        title_block=title_block,
        symbols=symbols,
        wires=tuple(_wire(n) for n in root.child_lists("wire")),
        junctions=tuple(_junction(n) for n in root.child_lists("junction")),
        labels=tuple(_label(n) for n in root.child_lists("label")),
        global_labels=tuple(_global_label(n) for n in root.child_lists("global_label")),
        hierarchical_labels=tuple(
            _hierarchical_label(n) for n in root.child_lists("hierarchical_label")
        ),
        no_connects=tuple(_no_connect(n) for n in root.child_lists("no_connect")),
        sheet_symbols=tuple(_sheet(n) for n in root.child_lists("sheet")),
        buses=tuple(_bus(n) for n in root.child_lists("bus")),
        bus_entries=tuple(_bus_entry(n) for n in root.child_lists("bus_entry")),
        directive_labels=tuple(
            _directive_label(n)
            for n in root.children()
            if isinstance(n, ListNode) and n.head in _DIRECTIVE_HEADS
        ),
    )
    object.__setattr__(schematic, "_document", document)
    for index, symbol in enumerate(schematic.symbols):
        object.__setattr__(symbol, "_owner", schematic)
        object.__setattr__(symbol, "_index", index)
    for name in _EDITABLE_FIELDS:
        for item in getattr(schematic, name):
            object.__setattr__(item, "_owner", schematic)
    return schematic


def _format_version(root: ListNode) -> int:
    matches = root.child_lists("version")
    if len(matches) != 1:
        raise InvalidSchematicError("Expected one schematic version")
    value = _atom(matches[0], 1).value
    if not value.isascii() or not value.isdecimal():
        raise InvalidSchematicError("Invalid schematic version")
    return int(value)


def _attribute_fragment(
    source: str, symbol: ListNode, anchor: ListNode, name: str, value: str
) -> str:
    newline = "\r\n" if "\r\n" in source else "\n"
    line_start = source.rfind("\n", 0, anchor.span.start) + 1
    prefix = source[line_start : anchor.span.start]
    indent = prefix if not prefix.strip() else "    "
    step = "\t" if "\t" in indent else "  "
    at = symbol.child_lists("at")[0]
    x, y = _atom(at, 1).raw, _atom(at, 2).raw
    # KiCad 10's form of a hidden placed-symbol field (sch_io_kicad_sexpr.cpp
    # saveField): hide, show_name, and do_not_autoplace before effects.
    i1, i2, i3 = indent + step, indent + step * 2, indent + step * 3
    return (
        f"{newline}{indent}(property {quote(name)} {quote(value)}"
        f"{newline}{i1}(at {x} {y} 0)"
        f"{newline}{i1}(hide yes)"
        f"{newline}{i1}(show_name no)"
        f"{newline}{i1}(do_not_autoplace no)"
        f"{newline}{i1}(effects"
        f"{newline}{i2}(font"
        f"{newline}{i3}(size 1.27 1.27)"
        f"{newline}{i2})"
        f"{newline}{i1})"
        f"{newline}{indent})"
    )


def _before(source: str, node: ListNode) -> int:
    """Insertion point just before *node*'s leading separator."""
    return _leading_separator_start(source, node.span.start)


def _is_power_symbol(root: ListNode, symbol: PlacedSymbol) -> bool:
    if symbol.lib_id.startswith("power:") or symbol.reference.startswith(
        ("#PWR", "#FLG")
    ):
        return True
    return any(
        _atom(definition, 1).value == symbol.lib_id
        and bool(definition.child_lists("power"))
        for cache in root.child_lists("lib_symbols")
        for definition in cache.child_lists("symbol")
    )


def _title_block(root: ListNode) -> TitleBlock:
    return read_title_block(root, InvalidSchematicError)


def _placed_symbol(node: ListNode, path: Path) -> PlacedSymbol | None:
    lib_nodes = node.child_lists("lib_id")
    if len(lib_nodes) != 1:
        return None
    lib_id = _atom(lib_nodes[0], 1).value
    if not lib_id:
        return None

    at_nodes = node.child_lists("at")
    if len(at_nodes) != 1:
        return None
    at = at_nodes[0]
    x = _number(at, 1)
    y = _number(at, 2)
    rotation = _number(at, 3) if len(at.children()) >= 4 else 0.0

    attributes = tuple(_attribute(p) for p in node.child_lists("property"))
    mandatory = {name: _named_value(attributes, name) for name in _MANDATORY}
    reference = mandatory["reference"]
    if not reference:
        return None

    uuid_nodes = node.child_lists("uuid")
    uuid = _atom(uuid_nodes[0], 1).value if len(uuid_nodes) == 1 else ""

    unit_nodes = node.child_lists("unit")
    unit = int(_number(unit_nodes[0], 1)) if len(unit_nodes) == 1 else 1

    # KiCad 10 writes body_style; convert is the legacy token.
    style_nodes = node.child_lists("body_style") or node.child_lists("convert")
    body_style = int(_number(style_nodes[0], 1)) if len(style_nodes) == 1 else 1

    mirror_nodes = node.child_lists("mirror")
    mirror = ""
    if len(mirror_nodes) == 1 and len(mirror_nodes[0].children()) >= 2:
        mirror = _atom(mirror_nodes[0], 1).value.lower()

    return PlacedSymbol(
        reference=reference,
        lib_id=lib_id,
        uuid=uuid,
        value=mandatory["value"],
        footprint=mandatory["footprint"],
        attributes=attributes,
        x=x,
        y=y,
        rotation=rotation,
        mirror=mirror,
        unit=unit,
        body_style=body_style,
        in_bom=_flag(node, "in_bom", default=True),
        dnp=_flag(node, "dnp", default=False),
        on_board=_flag(node, "on_board", default=True),
        in_pos_files=_flag(node, "in_pos_files", default=True),
        exclude_from_sim=_flag(node, "exclude_from_sim", default=False),
        path=path,
    )


def _points(node: ListNode) -> tuple[tuple[float, float], ...]:
    pts_nodes = node.child_lists("pts")
    if len(pts_nodes) != 1:
        raise InvalidSchematicError(f"{node.head}: expected one pts list")
    points = tuple(
        (_number(xy, 1), _number(xy, 2)) for xy in pts_nodes[0].child_lists("xy")
    )
    if len(points) < 2:
        raise InvalidSchematicError(f"{node.head}: expected at least two points")
    return points


def _wire(node: ListNode) -> Wire:
    return Wire(points=_points(node), uuid=_optional_uuid(node))


def _bus(node: ListNode) -> Bus:
    return Bus(points=_points(node), uuid=_optional_uuid(node))


def _bus_entry(node: ListNode) -> BusEntry:
    x, y, _rot = _at(node)
    size_nodes = node.child_lists("size")
    if len(size_nodes) != 1:
        raise InvalidSchematicError("bus_entry: expected one size")
    return BusEntry(
        x=x,
        y=y,
        width=_number(size_nodes[0], 1),
        height=_number(size_nodes[0], 2),
        uuid=_optional_uuid(node),
    )


# KiCad 10 reads both tokens as SCH_DIRECTIVE_LABEL (sch_io_kicad_sexpr_parser.cpp).
_DIRECTIVE_HEADS = frozenset({"directive_label", "netclass_flag"})


def _directive_label(node: ListNode) -> DirectiveLabel:
    x, y, rotation = _at(node)
    return DirectiveLabel(
        text=_atom(node, 1).value,
        x=x,
        y=y,
        rotation=rotation,
        shape=_optional_shape(node),
        uuid=_optional_uuid(node),
    )


def _sheet_pin(node: ListNode) -> SheetPin:
    x, y, rotation = _at(node)
    return SheetPin(
        name=_atom(node, 1).value,
        shape=_atom(node, 2).value,
        x=x,
        y=y,
        rotation=rotation,
        uuid=_optional_uuid(node),
    )


def _junction(node: ListNode) -> Junction:
    x, y, _rot = _at(node)
    return Junction(x=x, y=y, uuid=_optional_uuid(node))


def _label(node: ListNode) -> Label:
    text = _atom(node, 1).value
    x, y, rotation = _at(node)
    return Label(text=text, x=x, y=y, rotation=rotation, uuid=_optional_uuid(node))


def _global_label(node: ListNode) -> GlobalLabel:
    text = _atom(node, 1).value
    x, y, rotation = _at(node)
    return GlobalLabel(
        text=text,
        x=x,
        y=y,
        rotation=rotation,
        shape=_optional_shape(node),
        uuid=_optional_uuid(node),
    )


def _hierarchical_label(node: ListNode) -> HierarchicalLabel:
    text = _atom(node, 1).value
    x, y, rotation = _at(node)
    return HierarchicalLabel(
        text=text,
        x=x,
        y=y,
        rotation=rotation,
        shape=_optional_shape(node),
        uuid=_optional_uuid(node),
    )


def _no_connect(node: ListNode) -> NoConnect:
    x, y, _rot = _at(node)
    return NoConnect(x=x, y=y, uuid=_optional_uuid(node))


def _sheet_filename(node: ListNode) -> str:
    matches = tuple(
        prop
        for prop in node.child_lists("property")
        if _atom(prop, 1).value == "Sheetfile"
    )
    if len(matches) != 1 or not _atom(matches[0], 2).value:
        raise InvalidSchematicError("sheet: expected one nonempty Sheetfile")
    return _atom(matches[0], 2).value


def _sheet(node: ListNode) -> SheetSymbol:
    x, y, _rot = _at(node)
    size_nodes = node.child_lists("size")
    if len(size_nodes) != 1:
        raise InvalidSchematicError("sheet: expected one size")
    width = _number(size_nodes[0], 1)
    height = _number(size_nodes[0], 2)
    name = ""
    filename = _sheet_filename(node)
    seen: set[str] = set()
    for prop in node.child_lists("property"):
        key = _atom(prop, 1).value
        value = _atom(prop, 2).value
        if key == "Sheetname":
            if key in seen:
                raise InvalidSchematicError(f"sheet: ambiguous {key}")
            seen.add(key)
            name = value
    return SheetSymbol(
        name=name,
        filename=filename,
        x=x,
        y=y,
        width=width,
        height=height,
        uuid=_optional_uuid(node),
        pins=tuple(_sheet_pin(p) for p in node.child_lists("pin")),
    )


def _at(node: ListNode) -> tuple[float, float, float]:
    at_nodes = node.child_lists("at")
    if len(at_nodes) != 1:
        raise InvalidSchematicError(f"{node.head}: expected one at")
    at = at_nodes[0]
    x = _number(at, 1)
    y = _number(at, 2)
    rotation = _number(at, 3) if len(at.children()) >= 4 else 0.0
    return x, y, rotation


def _optional_uuid(node: ListNode) -> str:
    uuid_nodes = node.child_lists("uuid")
    if len(uuid_nodes) != 1:
        return ""
    return _atom(uuid_nodes[0], 1).value


def _optional_shape(node: ListNode) -> str:
    shapes = node.child_lists("shape")
    if len(shapes) != 1:
        return ""
    return _atom(shapes[0], 1).value


def _attribute(node: ListNode) -> PlacedAttribute:
    name = _atom(node, 1).value
    value = _atom(node, 2).value
    if not name:
        raise InvalidSchematicError("Empty attribute name")
    return PlacedAttribute(name=name, value=value)


def _named_value(attributes: tuple[PlacedAttribute, ...], name: str) -> str:
    matches = tuple(
        prop for prop in attributes if _attribute_key(prop.name) == _attribute_key(name)
    )
    if len(matches) > 1:
        raise AmbiguousPlacedSymbolError(f"Ambiguous mandatory attribute {name!r}")
    return matches[0].value if matches else ""


def _flag(node: ListNode, head: str, *, default: bool) -> bool:
    matches = node.child_lists(head)
    if not matches:
        return default
    setting = matches[0]
    if len(setting.children()) == 1:
        return True
    value = _atom(setting, 1).value
    if value not in {"yes", "no"}:
        raise InvalidSchematicError(f"{head}: expected yes or no")
    return value == "yes"


def _atom(node: ListNode, index: int) -> AtomNode:
    value = node.atom(index)
    if value is None:
        raise InvalidSchematicError(f"{node.head}: missing atom {index}")
    return value


def _number(node: ListNode, index: int) -> float:
    try:
        value = float(_atom(node, index).value)
    except ValueError as exc:
        raise InvalidSchematicError(f"{node.head}: invalid number") from exc
    if not isfinite(value):
        raise InvalidSchematicError(f"{node.head}: non-finite number")
    return value
