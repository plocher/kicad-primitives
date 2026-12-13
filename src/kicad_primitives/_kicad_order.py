"""Where KiCad's own save puts a node, so new nodes go there too (#85).

KiCad sorts some lists when it saves. A new node that the package inserts
goes where KiCad's save would put it; existing nodes never move. This is the
same rule as W4-ORDER-01 for placed symbols (UUID order).

Sources, KiCad 10 (checked against kicad-cli 10.0.1 re-saves):

- Library symbols: ``SCH_IO_KICAD_SEXPR_LIB_CACHE::Save``
  (``eeschema/sch_io/kicad_sexpr/sch_io_kicad_sexpr_lib_cache.cpp:246``)
  sorts by inheritance depth, then by name in code-point order.
- Body items: ``SaveSymbol`` puts each body's items in a multiset ordered by
  ``SCH_ITEM::operator<`` (``eeschema/sch_item.cpp``): first the item type
  (shapes, then text, then pins), then the type's ``compare``. Shapes and
  text compare their position (x, then KiCad's internal y, which is the file
  y negated). Library pins compare their number with ``StrNumCmp``
  (``common/string_utils.cpp``), then their position.
- Equal keys keep their file order (multiset insertion order).
- Sheet-file items: ``SCH_IO_KICAD_SEXPR::Format``
  (``eeschema/sch_io/kicad_sexpr/sch_io_kicad_sexpr.cpp:436-454``, 10.0.1)
  puts the items of a screen in a multiset ordered by type
  (``KICAD_T``, ``include/core/typeinfo.h:153-179``), then by ``KIID``
  (``boost::uuids::uuid`` byte order, ``include/kiid.h:129``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TypeVar
from uuid import UUID

K = TypeVar("K")

# SCH_SHAPE_T < SCH_TEXT_T < SCH_TEXTBOX_T < SCH_PIN_T (include/core/typeinfo.h).
BODY_GROUPS = {
    "arc": 0,
    "bezier": 0,
    "circle": 0,
    "polyline": 0,
    "rectangle": 0,
    "text": 1,
    "text_box": 2,
    "pin": 3,
}


def str_num_cmp(first: str, second: str) -> int:
    """KiCad's ``StrNumCmp`` (case-sensitive): digit runs compare as numbers.

    This is a direct port, with its quirks, so that the result matches KiCad.
    """
    i = j = 0
    while i < len(first) and j < len(second):
        c1, c2 = first[i], second[j]
        if c1.isdigit() and c2.isdigit():
            nb1 = nb2 = 0
            while True:
                nb1 = nb1 * 10 + int(first[i])
                i += 1
                if i >= len(first) or not first[i].isdigit():
                    break
            while True:
                nb2 = nb2 * 10 + int(second[j])
                j += 1
                if j >= len(second) or not second[j].isdigit():
                    break
            if nb1 != nb2:
                return -1 if nb1 < nb2 else 1
            c1 = first[i] if i < len(first) else "\0"
            c2 = second[j] if j < len(second) else "\0"
        if c1 != c2:
            return -1 if c1 < c2 else 1
        if i < len(first):
            i += 1
        if j < len(second):
            j += 1
    if i >= len(first) and j < len(second):
        return -1
    if i < len(first) and j >= len(second):
        return 1
    return 0


def symbol_cmp(first: tuple[int, str], second: tuple[int, str]) -> int:
    """Compare two library symbols as KiCad's save orders them.

    Each argument is (inheritance depth, name). Python compares strings by
    code point, as ``wxString`` does.
    """
    return (first > second) - (first < second)


def body_item_cmp(
    first: tuple[int, str, float, float], second: tuple[int, str, float, float]
) -> int:
    """Compare two body items as KiCad's save orders them.

    Each argument is (group, pin number or "", x, file y). Returns a negative
    number, zero, or a positive number.
    """
    if first[0] != second[0]:
        return first[0] - second[0]
    if first[0] == BODY_GROUPS["pin"]:
        number = str_num_cmp(first[1], second[1])
        if number:
            return number
    if first[2] != second[2]:
        return -1 if first[2] < second[2] else 1
    # Internal y is the file y negated.
    if first[3] != second[3]:
        return -1 if first[3] > second[3] else 1
    return 0


# Mandatory fields that KiCad writes first, in this order, before user fields
# (SCH_SYMBOL and FOOTPRINT field order; footprints have no Footprint field).
PLACED_SYMBOL_FIELDS = ("reference", "value", "footprint", "datasheet", "description")
FOOTPRINT_FIELDS = ("reference", "value", "datasheet", "description")


def field_rank(name: str, mandatory: Sequence[str]) -> int:
    """KiCad's save rank of field *name*: mandatory fields first, in order."""
    key = name.casefold()
    return mandatory.index(key) if key in mandatory else len(mandatory)


def int_cmp(first: int, second: int) -> int:
    """Three-way compare for plain ranks."""
    return (first > second) - (first < second)


# The KICAD_T rank of each top-level sheet-file item head. A two-point
# ``polyline`` is a graphic SCH_LINE; a longer one is an SCH_SHAPE (parser,
# sch_io_kicad_sexpr_parser.cpp:2918-2957). ``netclass_flag`` is the old
# token of a directive label.
SHEET_ITEM_RANKS = {
    "arc": 0,  # SCH_SHAPE_T
    "bezier": 0,
    "circle": 0,
    "rectangle": 0,
    "polyline": 0,
    "text": 1,  # SCH_TEXT_T
    "text_box": 2,  # SCH_TEXTBOX_T
    "junction": 3,  # SCH_JUNCTION_T
    "no_connect": 4,  # SCH_NO_CONNECT_T
    "bus_entry": 5,  # SCH_BUS_WIRE_ENTRY_T
    "wire": 6,  # SCH_LINE_T
    "bus": 6,
    "image": 7,  # SCH_BITMAP_T
    "table": 8,  # SCH_TABLE_T
    "label": 9,  # SCH_LABEL_T
    "global_label": 10,  # SCH_GLOBAL_LABEL_T
    "hierarchical_label": 11,  # SCH_HIER_LABEL_T
    "rule_area": 12,  # SCH_RULE_AREA_T
    "directive_label": 13,  # SCH_DIRECTIVE_LABEL_T
    "netclass_flag": 13,
    "symbol": 14,  # SCH_SYMBOL_T
    "group": 15,  # SCH_GROUP_T
    "sheet": 16,  # SCH_SHEET_T
}
GRAPHIC_LINE_RANK = SHEET_ITEM_RANKS["wire"]


def kiid_key(text: str) -> bytes:
    """The order key of a KIID string: its 16 UUID bytes, as boost compares them."""
    try:
        return UUID(text).bytes
    except ValueError:
        return text.encode("utf-8")


def sheet_item_cmp(first: tuple[int, bytes], second: tuple[int, bytes]) -> int:
    """Compare two sheet-file items, each (type rank, KIID key), as KiCad saves them."""
    return (first > second) - (first < second)


def insert_after(keys: Sequence[K], new: K, cmp: Callable[[K, K], int]) -> int | None:
    """Index of the last existing key that KiCad saves before or with *new*.

    ``None`` means *new* goes before every existing key. Equal keys keep file
    order, so a new node goes after its equals.
    """
    found: int | None = None
    for index, key in enumerate(keys):
        if cmp(key, new) <= 0:
            found = index
    return found
