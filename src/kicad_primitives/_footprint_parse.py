"""KiCad footprint interpretation over the sole private source-preserving parser."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from uuid import uuid4

from lossless_sexpr import (
    AtomNode,
    Document,
    ListNode,
    ParseError,
    SourceSpan,
    TextEdit,
    apply_edits,
    parse,
    quote,
)

from . import _symbol_parse
from ._footprint_types import (
    FootprintAttribute,
    FootprintSummary,
    InvalidFootprintError,
    Pad,
    PadDrill,
    UnsupportedOperationError,
    _select_attribute,
    unique_pad_count,
)
from ._kicad_order import FOOTPRINT_FIELDS, field_rank, insert_after, int_cmp

WRITE_VERSION = 20260206
_FOOTPRINT_TYPES = frozenset({"smd", "through_hole"})
require_attribute_name = _symbol_parse._require_attribute_name
_PRELUDE = ("tags", "descr", "layer", "generator_version", "generator", "version")


def _atom(node: ListNode, index: int) -> AtomNode:
    value = node.atom(index)
    if value is None:
        raise InvalidFootprintError(f"{node.head}: missing atom {index}")
    return value


def _one(node: ListNode, head: str, *, required: bool = False) -> ListNode | None:
    matches = node.child_lists(head)
    if len(matches) > 1 or (required and not matches):
        raise InvalidFootprintError(f"{node.head}: expected one {head}")
    return matches[0] if matches else None


def _number(node: ListNode, index: int) -> float:
    try:
        value = float(_atom(node, index).value)
    except ValueError as exc:
        raise InvalidFootprintError(f"{node.head}: invalid number") from exc
    if not isfinite(value):
        raise InvalidFootprintError(f"{node.head}: non-finite number")
    return value


def _flag(node: ListNode, head: str) -> bool:
    setting = _one(node, head)
    if setting is None:
        return any(
            isinstance(c, AtomNode) and c.raw == head for c in node.children()[1:]
        )
    if len(setting.children()) == 1:
        return True
    value = _atom(setting, 1).value
    if value not in ("yes", "no"):
        raise InvalidFootprintError(f"{head}: expected yes or no")
    return value == "yes"


def _attribute_view(node: ListNode) -> FootprintAttribute:
    name = _atom(node, 1).value
    if not name:
        raise InvalidFootprintError("Empty attribute name")
    layer = _one(node, "layer")
    effects = _one(node, "effects")
    hidden = _flag(node, "hide") or (effects is not None and _flag(effects, "hide"))
    return FootprintAttribute(
        name=name,
        value=_atom(node, 2).value,
        layer=None if layer is None else _atom(layer, 1).value,
        hidden=hidden,
    )


def _drill_view(node: ListNode | None) -> PadDrill | None:
    if node is None:
        return None
    atoms = [c for c in node.children()[1:] if isinstance(c, AtomNode)]
    oval = bool(atoms) and atoms[0].raw == "oval"
    sizes = atoms[1:] if oval else atoms
    if not sizes:
        raise InvalidFootprintError("drill: missing size")
    try:
        width = float(sizes[0].value)
        height = float(sizes[1].value) if len(sizes) > 1 else width
    except ValueError as exc:
        raise InvalidFootprintError("drill: invalid number") from exc
    if not isfinite(width) or not isfinite(height):
        raise InvalidFootprintError("drill: non-finite number")
    return PadDrill(width=width, height=height, oval=oval)


# A pad without (layers …) keeps KiCad's defaults: the constructor sets
# PTHMask (pcbnew/pad.cpp:107, 10.0.1); SMDMask/ConnSMDMask are the SMD and
# connect masks (pad.cpp:368-389). Every default includes a copper layer.
_DEFAULT_PAD_LAYERS: dict[str, tuple[str, ...]] = {
    "thru_hole": ("*.Cu", "*.Mask"),
    "np_thru_hole": ("*.Cu", "*.Mask"),
    "smd": ("F.Cu", "F.Paste", "F.Mask"),
    "connect": ("F.Cu", "F.Paste", "F.Mask"),
}


def _pad_view(node: ListNode) -> Pad:
    at = _one(node, "at", required=True)
    size = _one(node, "size", required=True)
    layers = _one(node, "layers")
    assert at is not None and size is not None
    pad_type = _atom(node, 2).value
    return Pad(
        number=_atom(node, 1).value,
        pad_type=pad_type,
        shape=_atom(node, 3).value,
        x=_number(at, 1),
        y=_number(at, 2),
        rotation=_number(at, 3) if at.atom(3) is not None else 0.0,
        width=_number(size, 1),
        height=_number(size, 2),
        layers=_DEFAULT_PAD_LAYERS.get(pad_type, ("*.Cu", "*.Mask"))
        if layers is None
        else tuple(c.value for c in layers.children()[1:] if isinstance(c, AtomNode)),
        drill=_drill_view(_one(node, "drill")),
    )


@dataclass(frozen=True)
class FootprintNode:
    """The facts of one ``(footprint …)`` node, in a library file or on a board."""

    name: str
    description: str
    tags: str
    attributes: tuple[FootprintAttribute, ...]
    footprint_type: str
    flags: frozenset[str]
    pads: tuple[Pad, ...]


def read_footprint_node(node: ListNode) -> FootprintNode:
    """Interpret one footprint node; the one footprint reader (ADR 0003).

    ``Footprint`` and ``Board`` both use it, so a placed footprint and a
    library footprint have one meaning for name, attributes, type, and pads.
    """
    descr = _one(node, "descr")
    tags = _one(node, "tags")
    attr = _one(node, "attr")
    tokens = (
        ()
        if attr is None
        else tuple(c.value for c in attr.children()[1:] if isinstance(c, AtomNode))
    )
    types = [t for t in tokens if t in _FOOTPRINT_TYPES]
    if len(types) > 1:
        raise InvalidFootprintError("attr: more than one footprint type")
    return FootprintNode(
        name=_atom(node, 1).value,
        description="" if descr is None else _atom(descr, 1).value,
        tags="" if tags is None else _atom(tags, 1).value,
        attributes=tuple(_attribute_view(p) for p in node.child_lists("property")),
        footprint_type=types[0] if types else "unspecified",
        flags=frozenset(t for t in tokens if t not in _FOOTPRINT_TYPES),
        pads=tuple(_pad_view(p) for p in node.child_lists("pad")),
    )


@dataclass(frozen=True)
class ParsedFootprint:
    """Semantic view plus the parsed document it was read from."""

    document: Document
    root: ListNode
    version: int
    name: str
    description: str
    tags: str
    attributes: tuple[FootprintAttribute, ...]
    footprint_type: str
    flags: frozenset[str]
    pads: tuple[Pad, ...]

    def attribute(self, name: str) -> FootprintAttribute:
        return _select_attribute(self.attributes, name, self.name)

    def summary(self, path: Path) -> FootprintSummary:
        return FootprintSummary(
            name=path.stem,
            declared_name=self.name,
            version=self.version,
            description=self.description,
            tags=self.tags,
            attributes=self.attributes,
            footprint_type=self.footprint_type,
            flags=self.flags,
            pad_count=len(self.pads),
            unique_pad_count=unique_pad_count(self.pads),
            path=path,
        )


def read_source(raw: bytes) -> ParsedFootprint:
    """Parse one ``.kicad_mod`` file; future formats fail explicitly."""
    try:
        document = parse(raw.decode("utf-8"))
    except (UnicodeError, ParseError, RecursionError) as exc:
        raise InvalidFootprintError(f"Invalid footprint syntax: {exc}") from exc
    roots = document.roots()
    if (
        len(roots) != 1
        or not isinstance(roots[0], ListNode)
        or roots[0].head not in ("footprint", "module")
    ):
        raise InvalidFootprintError("Expected one footprint root")
    root = roots[0]
    version_node = _one(root, "version")
    if version_node is None:
        version = 0
    else:
        value = _atom(version_node, 1).value
        if not value.isascii() or not value.isdecimal() or len(value) != 8:
            raise InvalidFootprintError("Expected eight-digit footprint version")
        version = int(value)
    if version > WRITE_VERSION:
        raise UnsupportedOperationError(
            f"Unsupported future footprint format {version}"
        )
    facts = read_footprint_node(root)
    return ParsedFootprint(
        document=document,
        root=root,
        version=version,
        name=facts.name,
        description=facts.description,
        tags=facts.tags,
        attributes=facts.attributes,
        footprint_type=facts.footprint_type,
        flags=facts.flags,
        pads=facts.pads,
    )


def require_writeable(version: int) -> None:
    """Refuse edits and writes for any format other than the write format."""
    if version != WRITE_VERSION:
        raise UnsupportedOperationError(f"Format {version} is read-only")


def _edit(before: str, span: SourceSpan, replacement: str) -> str:
    edited = apply_edits(before, [TextEdit(span, replacement)])
    expected = before[: span.start] + replacement + before[span.end :]
    if edited != expected:
        raise InvalidFootprintError("Edit did not preserve the required source delta")
    return edited


def _property_node(source: ParsedFootprint, target: FootprintAttribute) -> ListNode:
    return source.root.child_lists("property")[source.attributes.index(target)]


def replace_attribute(
    source: ParsedFootprint, attribute_name: str, value: str
) -> ParsedFootprint:
    """Replace one declared attribute value; an equal value returns *source*."""
    require_writeable(source.version)
    value = _symbol_parse._require_attribute_value(value)
    try:
        target = source.attribute(attribute_name)
    except KeyError as exc:
        raise UnsupportedOperationError(
            f"{source.name}: attribute {attribute_name!r} is not declared; "
            "use add_attribute to insert"
        ) from exc
    if target.value == value:
        return source
    token = _atom(_property_node(source, target), 2)
    edited = _edit(source.document.source, token.span, quote(value))
    updated = read_source(edited.encode("utf-8"))
    if updated.attribute(attribute_name).value != value:
        raise InvalidFootprintError("Attribute edit did not establish the value")
    return updated


def _insertion_anchor(
    source: str, root: ListNode, name: str
) -> tuple[int, ListNode | None]:
    """Where KiCad's save puts field *name*: mandatory fields first, in order."""
    attributes = root.child_lists("property")
    if attributes:
        rank = field_rank(name, FOOTPRINT_FIELDS)
        ranks = [field_rank(_atom(p, 1).value, FOOTPRINT_FIELDS) for p in attributes]
        index = insert_after(ranks, rank, int_cmp)
        if index is not None:
            return attributes[index].span.end, attributes[index]
        start = _symbol_parse._leading_separator_start(source, attributes[0].span.start)
        return start, attributes[0]
    for head in _PRELUDE:
        node = _one(root, head)
        if node is not None:
            return node.span.end, node
    return _atom(root, 1).span.end, None


def _attribute_tree(name: str, value: str) -> _symbol_parse.Tree:
    """A new hidden footprint field as KiCad 10 writes it, with a new UUID."""
    return (
        "property",
        quote(name),
        quote(value),
        ("at", "0", "0", "0"),
        ("layer", '"F.Fab"'),
        ("hide", "yes"),
        ("uuid", quote(str(uuid4()))),
        ("effects", ("font", ("size", "1", "1"), ("thickness", "0.15"))),
    )


def _attribute_fragment(
    source: str, root: ListNode, style_anchor: ListNode | None, name: str, value: str
) -> str:
    return _symbol_parse._fragment(
        source, root, style_anchor, _attribute_tree(name, value)
    )


def insert_attribute(
    source: ParsedFootprint, attribute_name: str, value: str
) -> ParsedFootprint:
    """Insert one new hidden attribute after the last one; reject duplicates."""
    require_writeable(source.version)
    attribute_name = _symbol_parse._require_attribute_name(attribute_name)
    value = _symbol_parse._require_attribute_value(value)
    try:
        source.attribute(attribute_name)
    except KeyError:
        pass
    else:
        raise UnsupportedOperationError(
            f"{source.name}: attribute {attribute_name!r} already declared"
        )
    before = source.document.source
    insert_at, style_anchor = _insertion_anchor(before, source.root, attribute_name)
    fragment = _attribute_fragment(
        before, source.root, style_anchor, attribute_name, value
    )
    edited = _edit(before, SourceSpan(insert_at, insert_at), fragment)
    updated = read_source(edited.encode("utf-8"))
    if (
        updated.attribute(attribute_name).value != value
        or len(updated.attributes) != len(source.attributes) + 1
    ):
        raise InvalidFootprintError("Attribute insert did not establish the attribute")
    return updated


def delete_attribute(source: ParsedFootprint, attribute_name: str) -> ParsedFootprint:
    """Remove one declared attribute node and its leading separator."""
    require_writeable(source.version)
    attribute_name = _symbol_parse._require_attribute_name(attribute_name)
    target = source.attribute(attribute_name)
    node = _property_node(source, target)
    before = source.document.source
    start = _symbol_parse._leading_separator_start(before, node.span.start)
    edited = _edit(before, SourceSpan(start, node.span.end), "")
    updated = read_source(edited.encode("utf-8"))
    if len(updated.attributes) != len(source.attributes) - 1:
        raise InvalidFootprintError("Attribute delete changed unexpected counts")
    return updated


def renamed_source(source: ParsedFootprint, old_name: str, new_name: str) -> str:
    """Rewrite the internal name, and a Value equal to *old_name*, to *new_name*.

    This is KiCad's rename and duplicate rule (``footprint_libraries_utils.cpp``).
    Only the two atoms change; every other byte is preserved.
    """
    edits = [TextEdit(_atom(source.root, 1).span, quote(new_name))]
    try:
        value = source.attribute("Value")
    except KeyError:
        value = None
    if value is not None and value.value == old_name:
        edits.append(
            TextEdit(_atom(_property_node(source, value), 2).span, quote(new_name))
        )
    return apply_edits(source.document.source, edits)


def new_footprint_source(name: str, *, generator_version: str) -> bytes:
    """Minimal KiCad 10 footprint, as KiCad's save writes a new one.

    Reference, Value, and the hidden Datasheet and Description fields, each
    with a new UUID; no pads and no graphics.
    """

    def field(
        field_name: str, value: str, at: str, layer: str, hidden: bool, size: str
    ) -> str:
        hide = "\t\t(hide yes)\n" if hidden else ""
        thickness = "\t\t\t\t(thickness 0.15)\n" if size == "1 1" else ""
        return (
            f"\t(property {quote(field_name)} {quote(value)}\n"
            f"\t\t(at {at})\n"
            f"\t\t(layer {quote(layer)})\n"
            f"{hide}"
            f"\t\t(uuid {quote(str(uuid4()))})\n"
            "\t\t(effects\n"
            "\t\t\t(font\n"
            f"\t\t\t\t(size {size})\n"
            f"{thickness}"
            "\t\t\t)\n"
            "\t\t)\n"
            "\t)\n"
        )

    return (
        f"(footprint {quote(name)}\n"
        f"\t(version {WRITE_VERSION})\n"
        '\t(generator "kicad_primitives")\n'
        f"\t(generator_version {quote(generator_version)})\n"
        '\t(layer "F.Cu")\n'
        + field("Reference", "REF**", "0 -0.5 0", "F.SilkS", False, "1 1")
        + field("Value", name, "0 1 0", "F.Fab", False, "1 1")
        + field("Datasheet", "", "0 0 0", "F.Fab", True, "1.27 1.27")
        + field("Description", "", "0 0 0", "F.Fab", True, "1.27 1.27")
        + "\t(duplicate_pad_numbers_are_jumpers no)\n"
        "\t(embedded_fonts no)\n"
        ")\n"
    ).encode()
