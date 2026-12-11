"""KiCad board interpretation over the sole private source-preserving parser."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from lossless_sexpr import AtomNode, Document, ListNode, ParseError, parse, quote

from ._board_types import InvalidBoardError, PlacedFootprint
from ._footprint_parse import read_footprint_node
from ._footprint_types import FootprintLibraryError, UnsupportedOperationError
from ._title_block import TitleBlock, read_title_block

# KiCad 10.0.1 board format: the newest the package reads, and what empty() writes.
WRITE_VERSION = 20260206


def _atom(node: ListNode, index: int) -> AtomNode:
    value = node.atom(index)
    if value is None:
        raise InvalidBoardError(f"{node.head}: missing atom {index}")
    return value


def _number(node: ListNode, index: int) -> float:
    try:
        value = float(_atom(node, index).value)
    except ValueError as exc:
        raise InvalidBoardError(f"{node.head}: invalid number") from exc
    if not isfinite(value):
        raise InvalidBoardError(f"{node.head}: non-finite number")
    return value


def _one(node: ListNode, head: str) -> ListNode | None:
    matches = node.child_lists(head)
    if len(matches) > 1:
        raise InvalidBoardError(f"{node.head}: expected at most one {head}")
    return matches[0] if matches else None


def _text(node: ListNode, head: str) -> str:
    child = _one(node, head)
    return "" if child is None else _atom(child, 1).value


def _point(node: ListNode | None, head: str) -> tuple[float, float] | None:
    child = None if node is None else _one(node, head)
    return None if child is None else (_number(child, 1), _number(child, 2))


def _locked(node: ListNode) -> bool:
    """``(locked yes)`` (KiCad 9+), ``(locked)``, or a bare ``locked`` token."""
    setting = _one(node, "locked")
    if setting is not None:
        value = setting.atom(1)
        return value is None or value.value == "yes"
    return any(
        isinstance(c, AtomNode) and c.raw == "locked" for c in node.children()[2:]
    )


def _fp_text(node: ListNode, kind: str) -> str | None:
    """The text of ``(fp_text <kind> "…")``, the form before KiCad 8."""
    for child in node.child_lists("fp_text"):
        if child.atom(1) is not None and _atom(child, 1).value == kind:
            return _atom(child, 2).value
    return None


def _placed_footprint(node: ListNode) -> PlacedFootprint:
    try:
        facts = read_footprint_node(node)
    except FootprintLibraryError as exc:
        raise InvalidBoardError(f"Invalid placed footprint: {exc}") from exc
    named = {a.name.casefold(): a.value for a in facts.attributes}
    at = _one(node, "at")
    layer = _text(node, "layer")
    sheetname = _text(node, "sheetname") or named.get("sheetname", "")
    sheetfile = _text(node, "sheetfile") or named.get("sheetfile", "")
    return PlacedFootprint(
        reference=named.get("reference", _fp_text(node, "reference") or ""),
        value=named.get("value", _fp_text(node, "value") or ""),
        lib_id=facts.name,
        uuid=_text(node, "uuid") or _text(node, "tstamp"),
        layer=layer,
        side="bottom" if layer.startswith("B.") else "top",
        x=0.0 if at is None else _number(at, 1),
        y=0.0 if at is None else _number(at, 2),
        rotation=0.0 if at is None or at.atom(3) is None else _number(at, 3),
        locked=_locked(node),
        description=facts.description,
        tags=facts.tags,
        footprint_type=facts.footprint_type,
        flags=facts.flags,
        attributes=facts.attributes,
        path=_text(node, "path"),
        sheetname=sheetname,
        sheetfile=sheetfile,
        pads=facts.pads,
    )


@dataclass(frozen=True)
class ParsedBoard:
    """Semantic view plus the parsed document it was read from."""

    document: Document
    version: int
    generator: str
    generator_version: str
    title_block: TitleBlock
    aux_origin: tuple[float, float] | None
    grid_origin: tuple[float, float] | None
    footprints: tuple[PlacedFootprint, ...]


def read_source(raw: bytes) -> ParsedBoard:
    """Parse one ``.kicad_pcb`` file; future formats fail explicitly."""
    try:
        document = parse(raw.decode("utf-8"))
    except (UnicodeError, ParseError, RecursionError) as exc:
        raise InvalidBoardError(f"Invalid board syntax: {exc}") from exc
    roots = document.roots()
    if (
        len(roots) != 1
        or not isinstance(roots[0], ListNode)
        or roots[0].head != "kicad_pcb"
    ):
        raise InvalidBoardError("Expected one kicad_pcb root")
    root = roots[0]
    version_node = _one(root, "version")
    if version_node is None:
        raise InvalidBoardError("Expected one board version")
    value = _atom(version_node, 1).value
    if not value.isascii() or not value.isdecimal():
        raise InvalidBoardError("Invalid board version")
    version = int(value)
    if version > WRITE_VERSION:
        raise UnsupportedOperationError(f"Unsupported future board format {version}")
    setup = _one(root, "setup")
    return ParsedBoard(
        document=document,
        version=version,
        generator=_text(root, "generator"),
        generator_version=_text(root, "generator_version"),
        title_block=read_title_block(root, InvalidBoardError),
        aux_origin=_point(setup, "aux_axis_origin"),
        grid_origin=_point(setup, "grid_origin"),
        footprints=tuple(
            _placed_footprint(node)
            for node in root.child_lists()
            if node.head in ("footprint", "module")
        ),
    )


def new_board_source(*, generator_version: str) -> bytes:
    """A minimal KiCad 10 board: header, general settings, and paper."""
    return (
        "(kicad_pcb\n"
        f"\t(version {WRITE_VERSION})\n"
        '\t(generator "kicad_primitives")\n'
        f"\t(generator_version {quote(generator_version)})\n"
        "\t(general\n"
        "\t\t(thickness 1.6)\n"
        "\t\t(legacy_teardrops no)\n"
        "\t)\n"
        '\t(paper "A4")\n'
        "\t(embedded_fonts no)\n"
        ")\n"
    ).encode()
