"""Pin positions of placed symbols and the point query, as KiCad computes them.

KiCad 10.0.1 source (identical in 10.0.7 and master at 10.99.0-5580):

- Every file coordinate becomes an integer schematic unit (IU, 100 nm):
  ``KiROUND(mm * 1e4)`` (``sch_io_kicad_sexpr_parser.cpp`` parseInternalUnits;
  ``include/base_units.h`` SCH_IU_PER_MM). Library items invert Y
  (``parseXY( true )``).
- A placed symbol's ``(at x y angle)`` sets one of four matrices; ``(mirror)``
  then composes ``SYM_MIRROR_X`` or ``SYM_MIRROR_Y`` onto it
  (parser parseSchematicSymbol; ``SCH_SYMBOL::SetOrientation``).
- A pin connects at ``transform * pin + symbol position``
  (``SCH_PIN::GetPosition``, ``SCH_SYMBOL::GetPinPhysicalPosition``).
- A placed symbol has every definition pin whose body style is 0 or its own
  (``SCH_SYMBOL::UpdatePins``) and whose unit is 0 or its own
  (``SCH_SYMBOL::GetPins``).
- ``IsPointOnSegment`` (``libs/kimath/src/trigo.cpp``) is an exact integer test.
"""

from __future__ import annotations

import itertools
from math import floor
from typing import cast

from lossless_sexpr import ListNode

from ._symbol_parse import body_view
from ._symbol_types import InvalidLibraryError
from .schematics import (
    InvalidSchematicError,
    PlacedPin,
    PlacedSymbol,
    PointHit,
    PointHitKind,
    PointItem,
    SheetFile,
    SheetSymbol,
    UnsupportedSchematicOperationError,
    _placed_symbol,
)

_IU_PER_MM = 1e4

Point = tuple[int, int]
# TRANSFORM( x1, y1, x2, y2 ): out = (x1 * x + y1 * y, x2 * x + y2 * y).
Transform = tuple[int, int, int, int]

_ROTATIONS: dict[int, Transform] = {
    0: (1, 0, 0, 1),
    90: (0, 1, -1, 0),
    180: (-1, 0, 0, -1),
    270: (0, -1, 1, 0),
}
_MIRRORS: dict[str, Transform] = {"x": (1, 0, 0, -1), "y": (-1, 0, 0, 1)}


def to_iu(mm: float) -> int:
    """KiCad's ``KiROUND( mm * IU_PER_MM )``: round half away from zero."""
    value = mm * _IU_PER_MM
    return floor(value + 0.5) if value >= 0 else -floor(-value + 0.5)


def _to_mm(iu: int) -> float:
    return iu / _IU_PER_MM


def _compose(old: Transform, temp: Transform) -> Transform:
    """``SCH_SYMBOL::SetOrientation``: the new matrix after an incremental one."""
    x1, y1, x2, y2 = old
    t_x1, t_y1, t_x2, t_y2 = temp
    return (
        x1 * t_x1 + x2 * t_y1,
        y1 * t_x1 + y2 * t_y1,
        x1 * t_x2 + x2 * t_y2,
        y1 * t_x2 + y2 * t_y2,
    )


def symbol_transform(rotation: float, mirror: str) -> Transform:
    """The matrix KiCad builds from a placed symbol's ``at`` angle and ``mirror``."""
    # The parser truncates the angle to int and accepts only four values.
    angle = int(rotation)
    if angle not in _ROTATIONS:
        raise InvalidSchematicError(
            f"Symbol orientation {rotation!r} is not 0/90/180/270"
        )
    transform = _ROTATIONS[angle]
    if mirror:
        if mirror not in _MIRRORS:
            raise InvalidSchematicError(f"Symbol mirror {mirror!r} is not x or y")
        transform = _compose(transform, _MIRRORS[mirror])
    return transform


def _apply(transform: Transform, point: Point) -> Point:
    x1, y1, x2, y2 = transform
    x, y = point
    return x1 * x + y1 * y, x2 * x + y2 * y


def _name(node: ListNode, index: int = 1) -> str:
    atom = node.atom(index)
    return atom.value if atom is not None else ""


def _placed_nodes(sheet: SheetFile) -> list[ListNode]:
    """Source nodes of the placed symbols, in the order of ``sheet.symbols``."""
    assert sheet._document is not None
    root = sheet._document.roots()[0]
    assert isinstance(root, ListNode)
    return [
        n
        for n in root.child_lists("symbol")
        if _placed_symbol(n, sheet.path) is not None
    ]


def _definitions(sheet: SheetFile) -> dict[str, list[ListNode]]:
    """Embedded definitions by name (a list, so duplicates stay visible)."""
    assert sheet._document is not None
    root = sheet._document.roots()[0]
    assert isinstance(root, ListNode)
    found: dict[str, list[ListNode]] = {}
    for cache in root.child_lists("lib_symbols"):
        for definition in cache.child_lists("symbol"):
            found.setdefault(_name(definition), []).append(definition)
    return found


def _definition(definitions: dict[str, list[ListNode]], node: ListNode) -> ListNode:
    """The embedded definition: ``lib_name`` if present, else ``lib_id``."""
    name = _name((node.child_lists("lib_name") or node.child_lists("lib_id"))[0])
    matches = definitions.get(name, [])
    if not matches:
        raise InvalidSchematicError(f"No embedded definition for {name!r}")
    if len(matches) > 1:
        raise InvalidSchematicError(f"Ambiguous embedded definition {name!r}")
    if matches[0].child_lists("extends"):
        # KiCad's cache holds only flattened symbols (parser: "No derived
        # symbols are allowed in the library cache").
        raise UnsupportedSchematicOperationError(
            f"Embedded definition {name!r} has extends; KiCad writes only flattened definitions"
        )
    return matches[0]


def _alternates(node: ListNode) -> dict[str, str]:
    """Selected alternate per pin number, from the placed symbol's ``(pin ...)``."""
    selected: dict[str, str] = {}
    for pin in node.child_lists("pin"):
        chosen = pin.child_lists("alternate")
        if chosen and _name(chosen[0]):
            selected.setdefault(_name(pin), _name(chosen[0]))
    return selected


def _alternate_type(pin: ListNode, name: str) -> str | None:
    for alternate in pin.child_lists("alternate"):
        if _name(alternate) == name and _name(alternate, 2):
            return _name(alternate, 2)
    return None


PinsOrError = (
    tuple[PlacedPin, ...] | InvalidSchematicError | UnsupportedSchematicOperationError
)


def _all_pins(sheet: SheetFile) -> tuple[PinsOrError, ...]:
    """The pins of every placed symbol, in ``sheet.symbols`` order.

    Pins are a pure function of the parsed document, and every edit or revert
    replaces the document object, so the result is kept until it changes.
    A symbol that cannot be resolved keeps its error, so it does not block
    the others.
    """
    cached = sheet._pin_cache
    if cached is not None and cached[0] is sheet._document:
        return cast("tuple[PinsOrError, ...]", cached[1])
    definitions = _definitions(sheet)
    results: list[PinsOrError] = []
    for symbol, node in zip(sheet.symbols, _placed_nodes(sheet), strict=True):
        try:
            results.append(_pins(symbol, node, definitions))
        except (InvalidSchematicError, UnsupportedSchematicOperationError) as exc:
            results.append(exc)
    computed = tuple(results)
    object.__setattr__(sheet, "_pin_cache", (sheet._document, computed))
    return computed


def _checked(result: PinsOrError) -> tuple[PlacedPin, ...]:
    if isinstance(result, Exception):
        raise result
    return result


def placed_pins(sheet: SheetFile, symbol: PlacedSymbol) -> tuple[PlacedPin, ...]:
    """Every pin of *symbol*, at its connection point in sheet coordinates."""
    if symbol._owner is not sheet:
        raise UnsupportedSchematicOperationError(
            f"Symbol {symbol.reference!r} is not a current symbol of this sheet file"
        )
    return _checked(_all_pins(sheet)[symbol._index])


def _pins(
    symbol: PlacedSymbol, node: ListNode, definitions: dict[str, list[ListNode]]
) -> tuple[PlacedPin, ...]:
    definition = _definition(definitions, node)
    transform = symbol_transform(symbol.rotation, symbol.mirror)
    origin = (to_iu(symbol.x), to_iu(symbol.y))
    selected = _alternates(node)
    # Body names start with the item name: "Lib:Part" has bodies "Part_u_s".
    short_name = _name(definition).rsplit(":", 1)[-1]
    result: list[PlacedPin] = []
    for body_node in definition.child_lists("symbol"):
        try:
            body = body_view(body_node, short_name)
        except InvalidLibraryError as exc:
            raise InvalidSchematicError(str(exc)) from exc
        if body.unit and symbol.unit and body.unit != symbol.unit:
            continue
        if (
            body.body_style
            and symbol.body_style
            and body.body_style != symbol.body_style
        ):
            continue
        for pin, pin_node in zip(body.pins, body_node.child_lists("pin"), strict=True):
            dx, dy = _apply(transform, (to_iu(pin.x), -to_iu(pin.y)))
            alternate = selected.get(pin.number, "")
            kind = _alternate_type(pin_node, alternate) if alternate else None
            result.append(
                PlacedPin(
                    number=pin.number,
                    name=alternate if kind is not None else pin.name,
                    electrical_type=kind if kind is not None else pin.electrical_type,
                    unit=body.unit,
                    body_style=body.body_style,
                    x=_to_mm(origin[0] + dx),
                    y=_to_mm(origin[1] + dy),
                    hidden=pin.hidden,
                    alternate=alternate if kind is not None else "",
                )
            )
    return tuple(result)


def _on_segment(start: Point, end: Point, point: Point) -> bool:
    """KiCad's ``IsPointOnSegment``: exact, ends included."""
    seg = (end[0] - start[0], end[1] - start[1])
    rel = (point[0] - start[0], point[1] - start[1])
    if seg[0] * rel[1] - seg[1] * rel[0]:
        return False
    return seg[0] * rel[0] + seg[1] * rel[1] >= rel[0] * rel[0] + rel[1] * rel[1]


def _line_kind(points: tuple[tuple[float, float], ...], target: Point) -> str | None:
    ends = [(to_iu(x), to_iu(y)) for x, y in points]
    if target in (ends[0], ends[-1]):
        return "end"
    if any(_on_segment(a, b, target) for a, b in itertools.pairwise(ends)):
        return "interior"
    return None


def items_at(sheet: SheetFile, x: float, y: float) -> tuple[PointHit, ...]:
    """Every item of *sheet* that touches ``(x, y)``, exact in schematic units."""
    target = (to_iu(x), to_iu(y))

    def at(px: float, py: float) -> bool:
        return (to_iu(px), to_iu(py)) == target

    hits: list[PointHit] = []

    def add(
        kind: PointHitKind,
        item: PointItem,
        owner: PlacedSymbol | SheetSymbol | None = None,
    ) -> None:
        hits.append(PointHit(kind, item, owner))

    for wire in sheet.wires:
        where = _line_kind(wire.points, target)
        if where is not None:
            add("wire_end" if where == "end" else "wire_interior", wire)
    for bus in sheet.buses:
        where = _line_kind(bus.points, target)
        if where is not None:
            add("bus_end" if where == "end" else "bus_interior", bus)
    for entry in sheet.bus_entries:
        start = (to_iu(entry.x), to_iu(entry.y))
        end = (start[0] + to_iu(entry.width), start[1] + to_iu(entry.height))
        if target in (start, end):
            add("bus_entry", entry)
    for junction in sheet.junctions:
        if at(junction.x, junction.y):
            add("junction", junction)
    for marker in sheet.no_connects:
        if at(marker.x, marker.y):
            add("no_connect", marker)
    for label in sheet.labels:
        if at(label.x, label.y):
            add("label", label)
    for global_label in sheet.global_labels:
        if at(global_label.x, global_label.y):
            add("global_label", global_label)
    for hierarchical in sheet.hierarchical_labels:
        if at(hierarchical.x, hierarchical.y):
            add("hierarchical_label", hierarchical)
    for directive in sheet.directive_labels:
        if at(directive.x, directive.y):
            add("directive_label", directive)
    for sheet_symbol in sheet.sheet_symbols:
        for sheet_pin in sheet_symbol.pins:
            if at(sheet_pin.x, sheet_pin.y):
                add("sheet_pin", sheet_pin, sheet_symbol)
    for symbol, result in zip(sheet.symbols, _all_pins(sheet), strict=True):
        for pin in _checked(result):
            if at(pin.x, pin.y):
                add("symbol_pin", pin, symbol)
    return tuple(hits)
