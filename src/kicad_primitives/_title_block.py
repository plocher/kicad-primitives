"""The one title-block reader, shared by sheet files and boards.

KiCad writes the same ``(title_block …)`` node in a ``.kicad_sch`` and a
``.kicad_pcb``. The schematics and PCB modules re-export :class:`TitleBlock`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from lossless_sexpr import ListNode


@dataclass(frozen=True)
class TitleBlock:
    """Title-block metadata from one schematic or board file.

    ``comments`` maps the index (1 to 9) to the text, verbatim. A missing
    comment is absent from the map; an empty comment is an empty string.
    """

    title: str = ""
    revision: str = ""
    date: str = ""
    company: str = ""
    comments: Mapping[int, str] = field(default_factory=lambda: MappingProxyType({}))


_FIELDS = {"title": "title", "rev": "revision", "date": "date", "company": "company"}


def read_title_block(root: ListNode, error: type[Exception]) -> TitleBlock:
    """Read the ``(title_block …)`` child of *root*; raise *error* for two blocks.

    A file with no title block gives an empty :class:`TitleBlock`. Malformed
    comment rows are skipped, as KiCad skips them.
    """
    blocks = root.child_lists("title_block")
    if not blocks:
        return TitleBlock()
    if len(blocks) > 1:
        raise error("Expected at most one title_block")
    values: dict[str, str] = {}
    comments: dict[int, str] = {}
    for child in blocks[0].child_lists():
        if child.head == "comment":
            index_atom, text_atom = child.atom(1), child.atom(2)
            if index_atom is None or text_atom is None:
                continue
            try:
                index = int(index_atom.value)
            except ValueError:
                continue
            if 1 <= index <= 9:
                comments[index] = text_atom.value
            continue
        name = _FIELDS.get(child.head or "")
        if name is not None and len(child.children()) >= 2:
            text = child.atom(1)
            if text is None:
                raise error(f"{child.head}: missing atom 1")
            values[name] = text.value
    return TitleBlock(**values, comments=MappingProxyType(comments))
