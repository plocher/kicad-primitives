"""Wire, label, junction, and no-connect edits on one sheet file (#120).

Created nodes are KiCad 10.0.1's own save (``SCH_IO_KICAD_SEXPR``,
``eeschema/sch_io/kicad_sexpr/sch_io_kicad_sexpr.cpp``): ``saveJunction``
(1238-1256), ``saveNoConnect`` (1259-1271), ``saveLine`` (1358-1389), and
``saveText`` with ``saveField`` (1392-1463, 987-1022). Label justification
follows ``SCH_LABEL_BASE::SetSpinStyle`` and the global and hierarchical
overrides (``eeschema/sch_label.cpp:395-425, 2095-2099, 2265-2269``). A new
global label carries the Intersheetrefs field that the ``SCH_GLOBALLABEL``
constructor makes (``sch_label.cpp:2011-2026``). A label move offsets its
fields, as ``SCH_LABEL_BASE::Move`` does (``sch_label.cpp:474-480``). New
nodes go where KiCad's save puts them (``_kicad_order``).

No edit adds a junction, splits, or merges wires: those are client choices.
"""

from __future__ import annotations

from collections.abc import Callable
from math import isfinite
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from lossless_sexpr import ListNode, parse, quote

from ._kicad_order import (
    GRAPHIC_LINE_RANK,
    SHEET_ITEM_RANKS,
    insert_after,
    kiid_key,
    sheet_item_cmp,
)
from ._schematic_pins import to_iu
from ._symbol_parse import _leading_separator_start
from .schematics import (
    _WRITE_VERSION,
    DuplicateUuidError,
    GlobalLabel,
    HierarchicalLabel,
    InvalidSchematicError,
    Junction,
    Label,
    NoConnect,
    SheetFile,
    UnsupportedSchematicOperationError,
    Wire,
    _sheet_file_from_document,
)

if TYPE_CHECKING:
    from .schematics import EditableItem

LabelKind = Literal["label", "global_label", "hierarchical_label"]

# KiCad's label shapes for global and hierarchical labels
# (getSheetPinShapeToken; parser parseSchText T_shape).
LABEL_SHAPES = frozenset({"input", "output", "bidirectional", "tri_state", "passive"})
_ROTATIONS = (0, 90, 180, 270)
# Nodes that KiCad writes before the items (Format, 400-433).
_HEADER = frozenset(
    {"version", "generator", "generator_version", "uuid", "paper", "title_block"}
)
_HEADER_LAST = "lib_symbols"
_IU_LIMIT = 2**31 - 1
_INTERSHEET_REFS = "${INTERSHEET_REFS}"


# ---------------------------------------------------------------- input checks


def coordinate(value: object, label: str) -> int:
    """A finite millimetre value as KiCad schematic units (100 nm)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{label} must be a number")
    number = float(value)
    if not isfinite(number):
        raise ValueError(f"{label} must be finite")
    iu = to_iu(number)
    if abs(iu) > _IU_LIMIT:
        raise ValueError(f"{label} is outside KiCad's schematic range")
    return iu


def point(value: object, label: str) -> tuple[int, int]:
    """An ``(x, y)`` pair in millimetres as schematic units."""
    if not isinstance(value, tuple | list) or len(value) != 2:
        raise TypeError(f"{label} must be an (x, y) pair")
    return coordinate(value[0], f"{label} x"), coordinate(value[1], f"{label} y")


def rotation(value: object) -> int:
    """One of KiCad's four label rotations, in degrees."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("rotation must be a number")
    if value not in _ROTATIONS:
        raise ValueError("rotation must be 0, 90, 180, or 270")
    return int(value)


def label_text(value: object) -> str:
    """Label text as it is stored in the file: one nonempty line."""
    if not isinstance(value, str):
        raise TypeError("Label text must be a string")
    if not value or any(ch in value for ch in "\r\n\x00"):
        raise ValueError("Label text must be one nonempty line without NUL")
    value.encode("utf-8")
    return value


def label_shape(value: object) -> str:
    """A global or hierarchical label shape token."""
    if not isinstance(value, str) or value not in LABEL_SHAPES:
        raise ValueError(f"shape must be one of {sorted(LABEL_SHAPES)}")
    return value


def new_uuid(sheet: SheetFile, value: object) -> str:
    """A KIID for a new item: *value* in KiCad's lowercase form, or a random one."""
    if value is None:
        text = str(uuid4())
    elif not isinstance(value, str):
        raise TypeError("uuid must be a string or None")
    else:
        try:
            text = str(UUID(value))
        except ValueError as exc:
            raise ValueError(f"Invalid UUID: {value!r}") from exc
    if text in _used_uuids(_root(sheet)):
        raise DuplicateUuidError(f"UUID already exists in the sheet file: {text}")
    return text


# ---------------------------------------------------------------- formatting


def format_iu(iu: int) -> str:
    """KiCad's ``FormatInternalUnits`` for schematic units: millimetres, no trailing zeros."""
    whole, part = divmod(abs(iu), 10_000)
    text = str(whole) if not part else f"{whole}.{part:04d}".rstrip("0")
    return f"-{text}" if iu < 0 else text


def _label_justify(kind: LabelKind, angle: int) -> str:
    # Spin RIGHT (0) and UP (90) justify left; LEFT (180) and BOTTOM (270)
    # justify right. A local label is bottom aligned; the others centered,
    # which KiCad does not write.
    horizontal = "left" if angle in (0, 90) else "right"
    return f"{horizontal} bottom" if kind == "label" else horizontal


def _font(indent: str, step: str) -> list[str]:
    return [
        f"{indent}(effects",
        f"{indent}{step}(font",
        f"{indent}{step * 2}(size 1.27 1.27)",
        f"{indent}{step})",
    ]


def wire_node(
    start: tuple[int, int], end: tuple[int, int], uuid: str, step: str
) -> list[str]:
    """The lines of a new wire, relative to its own indentation."""
    first = f"(xy {format_iu(start[0])} {format_iu(start[1])})"
    second = f"(xy {format_iu(end[0])} {format_iu(end[1])})"
    return [
        "(wire",
        f"{step}(pts",
        f"{step * 2}{first} {second}",
        f"{step})",
        f"{step}(stroke",
        f"{step * 2}(width 0)",
        f"{step * 2}(type default)",
        f"{step})",
        f"{step}(uuid {quote(uuid)})",
        ")",
    ]


def junction_node(at: tuple[int, int], uuid: str, step: str) -> list[str]:
    """The lines of a new junction: KiCad's default diameter and color."""
    return [
        "(junction",
        f"{step}(at {format_iu(at[0])} {format_iu(at[1])})",
        f"{step}(diameter 0)",
        f"{step}(color 0 0 0 0)",
        f"{step}(uuid {quote(uuid)})",
        ")",
    ]


def no_connect_node(at: tuple[int, int], uuid: str, step: str) -> list[str]:
    """The lines of a new no-connect marker."""
    return [
        "(no_connect",
        f"{step}(at {format_iu(at[0])} {format_iu(at[1])})",
        f"{step}(uuid {quote(uuid)})",
        ")",
    ]


def label_node(
    kind: LabelKind,
    text: str,
    at: tuple[int, int],
    angle: int,
    shape: str,
    uuid: str,
    step: str,
) -> list[str]:
    """The lines of a new label of *kind*, as KiCad's ``saveText`` writes it."""
    x, y = format_iu(at[0]), format_iu(at[1])
    lines = [f"({kind} {quote(text)}"]
    if kind != "label":
        lines.append(f"{step}(shape {shape})")
    lines.append(f"{step}(at {x} {y} {angle})")
    lines += _font(step, step)
    lines += [f"{step * 2}(justify {_label_justify(kind, angle)})", f"{step})"]
    lines.append(f"{step}(uuid {quote(uuid)})")
    if kind == "global_label":
        inner = step * 2
        lines += [
            f"{step}(property {quote('Intersheetrefs')} {quote(_INTERSHEET_REFS)}",
            f"{inner}(at {x} {y} 0)",
            f"{inner}(hide yes)",
            f"{inner}(show_name no)",
            f"{inner}(do_not_autoplace no)",
            *_font(inner, step),
            f"{inner})",
            f"{step})",
        ]
    lines.append(")")
    return lines


# ---------------------------------------------------------------- source edits


def _root(sheet: SheetFile) -> ListNode:
    assert sheet._document is not None
    root = sheet._document.roots()[0]
    assert isinstance(root, ListNode)
    return root


def _writable(sheet: SheetFile) -> ListNode:
    if sheet.version != _WRITE_VERSION:
        raise UnsupportedSchematicOperationError(f"Format {sheet.version} is read-only")
    return _root(sheet)


def _uuid_atom(node: ListNode) -> str:
    found = node.child_lists("uuid")
    if len(found) != 1:
        return ""
    atom = found[0].atom(1)
    return atom.value if atom is not None else ""


def _used_uuids(node: ListNode) -> set[str]:
    """Every ``(uuid …)`` value in *node*, lowercase, at any depth."""
    used: set[str] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if current.head == "uuid":
            atom = current.atom(1)
            if atom is not None:
                used.add(atom.value.lower())
            continue
        stack.extend(c for c in current.children() if isinstance(c, ListNode))
    return used


def _rank(node: ListNode) -> int | None:
    rank = SHEET_ITEM_RANKS.get(node.head or "")
    if node.head == "polyline":
        pts = node.child_lists("pts")
        if len(pts) == 1 and len(pts[0].child_lists("xy")) == 2:
            return GRAPHIC_LINE_RANK
    return rank


def _line_prefix(source: str, node: ListNode) -> str:
    start = source.rfind("\n", 0, node.span.start) + 1
    prefix = source[start : node.span.start]
    return prefix if not prefix.strip() else "\t"


def _insert(
    sheet: SheetFile, head: str, uuid: str, build: Callable[[str], list[str]]
) -> str:
    """The source with a new top-level node at KiCad's save position."""
    root = _writable(sheet)
    assert sheet._document is not None
    source = sheet._document.source
    new = (SHEET_ITEM_RANKS[head], kiid_key(uuid))
    children = [c for c in root.children() if isinstance(c, ListNode)]
    items: list[tuple[ListNode, tuple[int, bytes]]] = []
    for child in children:
        rank, key = _rank(child), _uuid_atom(child)
        if rank is not None and key:
            items.append((child, (rank, kiid_key(key))))
    index = insert_after([key for _node, key in items], new, sheet_item_cmp)
    if index is not None:
        anchor = items[index][0]
        offset = anchor.span.end
    elif items:
        anchor = items[0][0]
        offset = _leading_separator_start(source, anchor.span.start)
    else:
        headers = [c for c in children if c.head in _HEADER or c.head == _HEADER_LAST]
        if not headers:
            raise InvalidSchematicError("Sheet file has no header to insert after")
        anchor = headers[-1]
        offset = anchor.span.end
    indent = _line_prefix(source, anchor)
    step = "\t" if "\t" in indent or not indent else "  "
    newline = "\r\n" if "\r\n" in source else "\n"
    lines = build(step)
    fragment = newline + newline.join(indent + line for line in lines)
    return source[:offset] + fragment + source[offset:]


def _item_node(sheet: SheetFile, head: str, item: EditableItem) -> ListNode:
    """The one source node of a live handle, or raise."""
    if item._owner is not sheet:
        raise UnsupportedSchematicOperationError(
            f"{type(item).__name__} is no longer an item of this sheet file"
        )
    root = _writable(sheet)
    if not item.uuid:
        raise UnsupportedSchematicOperationError("Editing requires an item UUID")
    nodes = [n for n in root.child_lists(head) if _uuid_atom(n) == item.uuid]
    if len(nodes) != 1:
        raise UnsupportedSchematicOperationError(
            f"Editing requires one {head} with UUID {item.uuid!r}; found {len(nodes)}"
        )
    return nodes[0]


def _replace(source: str, edits: list[tuple[int, int, str]]) -> str:
    for start, end, text in sorted(edits, reverse=True):
        source = source[:start] + text + source[end:]
    return source


def _apply(sheet: SheetFile, edited: str) -> None:
    updated = _sheet_file_from_document(sheet.path, parse(edited))
    sheet._accept_items(updated)


def _added(
    sheet: SheetFile, items: tuple[EditableItem, ...], uuid: str
) -> EditableItem:
    found = [item for item in items if item.uuid == uuid]
    if len(found) != 1:
        raise InvalidSchematicError("Edit did not create the requested item")
    return found[0]


# ---------------------------------------------------------------- operations


def add_wire(sheet: SheetFile, start: object, end: object, uuid: object) -> Wire:
    """Add one wire segment; see :meth:`SheetFile.add_wire`."""
    _writable(sheet)
    a, b = point(start, "start"), point(end, "end")
    if a == b:
        raise ValueError("A wire needs two different end points")
    kiid = new_uuid(sheet, uuid)
    _apply(sheet, _insert(sheet, "wire", kiid, lambda s: wire_node(a, b, kiid, s)))
    added = _added(sheet, sheet.wires, kiid)
    assert isinstance(added, Wire)
    return added


def add_junction(sheet: SheetFile, x: object, y: object, uuid: object) -> Junction:
    """Add one junction; see :meth:`SheetFile.add_junction`."""
    _writable(sheet)
    at = coordinate(x, "x"), coordinate(y, "y")
    kiid = new_uuid(sheet, uuid)
    _apply(
        sheet, _insert(sheet, "junction", kiid, lambda s: junction_node(at, kiid, s))
    )
    added = _added(sheet, sheet.junctions, kiid)
    assert isinstance(added, Junction)
    return added


def add_no_connect(sheet: SheetFile, x: object, y: object, uuid: object) -> NoConnect:
    """Add one no-connect marker; see :meth:`SheetFile.add_no_connect`."""
    _writable(sheet)
    at = coordinate(x, "x"), coordinate(y, "y")
    kiid = new_uuid(sheet, uuid)
    _apply(
        sheet,
        _insert(sheet, "no_connect", kiid, lambda s: no_connect_node(at, kiid, s)),
    )
    added = _added(sheet, sheet.no_connects, kiid)
    assert isinstance(added, NoConnect)
    return added


def add_label(
    sheet: SheetFile,
    kind: LabelKind,
    text: object,
    x: object,
    y: object,
    angle: object,
    shape: object,
    uuid: object,
) -> Label | GlobalLabel | HierarchicalLabel:
    """Add one label of *kind*; see :meth:`SheetFile.add_label` and siblings."""
    _writable(sheet)
    value = label_text(text)
    at = coordinate(x, "x"), coordinate(y, "y")
    degrees = rotation(angle)
    token = label_shape(shape) if kind != "label" else ""
    kiid = new_uuid(sheet, uuid)
    _apply(
        sheet,
        _insert(
            sheet,
            kind,
            kiid,
            lambda s: label_node(kind, value, at, degrees, token, kiid, s),
        ),
    )
    pool: tuple[EditableItem, ...]
    if kind == "label":
        pool = sheet.labels
    elif kind == "global_label":
        pool = sheet.global_labels
    else:
        pool = sheet.hierarchical_labels
    added = _added(sheet, pool, kiid)
    assert isinstance(added, Label | GlobalLabel | HierarchicalLabel)
    return added


_HEADS: dict[type, str] = {
    Wire: "wire",
    Junction: "junction",
    NoConnect: "no_connect",
    Label: "label",
    GlobalLabel: "global_label",
    HierarchicalLabel: "hierarchical_label",
}


def remove(sheet: SheetFile, item: EditableItem) -> None:
    """Remove one item's node and its leading separator."""
    node = _item_node(sheet, _HEADS[type(item)], item)
    assert sheet._document is not None
    source = sheet._document.source
    start = _leading_separator_start(source, node.span.start)
    _apply(sheet, source[:start] + source[node.span.end :])
    if item._owner is not None:
        raise InvalidSchematicError("Edit did not remove the requested item")


def _xy_edits(node: ListNode, x: int, y: int) -> list[tuple[int, int, str]]:
    ax, ay = node.atom(1), node.atom(2)
    if ax is None or ay is None:
        raise InvalidSchematicError(f"{node.head}: missing coordinates")
    edits = []
    if to_iu(float(ax.value)) != x:
        edits.append((ax.span.start, ax.span.end, format_iu(x)))
    if to_iu(float(ay.value)) != y:
        edits.append((ay.span.start, ay.span.end, format_iu(y)))
    return edits


def move_wire_end(
    sheet: SheetFile, wire: Wire, end: object, x: object, y: object
) -> None:
    """Move the start or end point of one wire; see :meth:`Wire.move_end`."""
    if end not in ("start", "end"):
        raise ValueError("end must be 'start' or 'end'")
    target = coordinate(x, "x"), coordinate(y, "y")
    node = _item_node(sheet, "wire", wire)
    points = node.child_lists("pts")[0].child_lists("xy")
    moving = points[0] if end == "start" else points[-1]
    fixed = points[-1] if end == "start" else points[0]
    other = _atoms_iu(fixed)
    if other == target and len(points) == 2:
        raise ValueError("A wire needs two different end points")
    edits = _xy_edits(moving, *target)
    if edits:
        assert sheet._document is not None
        _apply(sheet, _replace(sheet._document.source, edits))


def _atoms_iu(node: ListNode) -> tuple[int, int]:
    ax, ay = node.atom(1), node.atom(2)
    if ax is None or ay is None:
        raise InvalidSchematicError(f"{node.head}: missing coordinates")
    return to_iu(float(ax.value)), to_iu(float(ay.value))


def move_label(
    sheet: SheetFile,
    label: Label | GlobalLabel | HierarchicalLabel,
    x: object,
    y: object,
) -> None:
    """Move one label and its fields by the same offset; see :meth:`Label.move`."""
    target = coordinate(x, "x"), coordinate(y, "y")
    node = _item_node(sheet, _HEADS[type(label)], label)
    (at,) = node.child_lists("at")
    old = _atoms_iu(at)
    dx, dy = target[0] - old[0], target[1] - old[1]
    if not dx and not dy:
        return
    edits = _xy_edits(at, *target)
    for prop in node.child_lists("property"):
        for field_at in prop.child_lists("at"):
            fx, fy = _atoms_iu(field_at)
            edits += _xy_edits(field_at, fx + dx, fy + dy)
    assert sheet._document is not None
    _apply(sheet, _replace(sheet._document.source, edits))
