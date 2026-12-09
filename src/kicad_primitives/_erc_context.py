"""Faithful native local library registrations for a temporary ERC project.

ERC checks the model (owner, #93): the library context is the table set that
the project resolves through. Before ``KiCad.add(project)`` that is the
project's own tables with its ``text_variables`` and ``KIPRJMOD``; after it,
the project tables over the root's global tables, with the root's path
variables. The nested-table walk, scope precedence, and path-variable merge
are the level-1 rules of :mod:`kicad_primitives.kicad` (one reader). This
module adds only ERC's strict checks and the raw-row staging of the winning
leaves. It reads no configuration file; KiCad resolves any nickname that the
staged table does not hold from its own configuration, as it does for a
project with no root.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from lossless_sexpr import AtomNode, ListNode, ParseError, parse, quote

from . import tables
from ._erc_types import ErcContextError

if TYPE_CHECKING:
    from .kicad import _TableSet
    from .projects import Project


def _field(node: ListNode, head: str) -> AtomNode:
    children = node.child_lists(head)
    if len(children) != 1:
        raise ErcContextError(f"Library row requires one {head}")
    atom = children[0].atom(1)
    if atom is None or len(children[0].children()) != 2:
        raise ErcContextError(f"Invalid library row {head}")
    return atom


def _check_uri(uri: str, variables: Mapping[str, str]) -> None:
    expanded = tables._expand_library_uri(uri, variables)
    if not expanded.strip() or "${" in expanded or "$(" in expanded:
        raise ErcContextError("Unresolved or empty library URI in original context")
    if "://" in expanded:
        raise ErcContextError("ERC context supports local filesystem library URIs only")


def _rows(
    table: tables.LibraryTable, root_name: str, variables: Mapping[str, str]
) -> dict[str, tuple[str, int, int]]:
    """Check one table strictly; map each nickname to its last raw row and URI span."""
    try:
        source = table.to_bytes().decode("utf-8")
        roots = parse(source).roots()
    except (UnicodeError, ParseError, RecursionError) as exc:
        raise ErcContextError(f"Cannot capture library table: {table.path}") from exc
    if (
        len(roots) != 1
        or not isinstance(roots[0], ListNode)
        or roots[0].head != root_name
    ):
        raise ErcContextError(f"Expected one native {root_name}: {table.path}")
    if len(roots[0].child_lists("version")) > 1:
        raise ErcContextError("Ambiguous library-table format")
    rows: dict[str, tuple[str, int, int]] = {}
    for node in roots[0].children()[1:]:
        if not isinstance(node, ListNode):
            raise ErcContextError("Invalid library-table row")
        if node.head == "version":
            value = node.atom(1)
            if value is None or value.value != "7" or len(node.children()) != 2:
                raise ErcContextError("Unsupported library-table format")
            continue
        if node.head != "lib":
            raise ErcContextError("Unsupported library-table context metadata")
        name, kind, uri = (
            _field(node, "name"),
            _field(node, "type"),
            _field(node, "uri"),
        )
        for scalar in ("options", "descr"):
            if node.child_lists(scalar):
                _field(node, scalar)
        if not name.value.strip() or name.value != name.value.strip():
            raise ErcContextError("Empty or indeterminate library nickname")
        _check_uri(uri.value, variables)
        if kind.value == "Table":
            if any(
                not isinstance(c, ListNode)
                or c.head not in {"name", "type", "uri", "options", "descr"}
                for c in node.children()[1:]
            ) or any(
                _field(node, "options").value for _ in node.child_lists("options")
            ):
                raise ErcContextError("Nested table modifiers are unsupported")
            continue
        raw = source[node.span.start : node.span.end]
        rows[name.value] = (
            raw,
            uri.span.start - node.span.start,
            uri.span.end - node.span.start,
        )
    return rows


def _snapshot_kind(
    table_set: _TableSet,
    library_type: tables.LibraryType,
    root_name: str,
    suffix: str,
) -> bytes:
    variables = table_set.path_variables
    try:
        leaves = table_set.leaves(library_type, strict=True)
        rows = {
            t.path.resolve(): _rows(t, root_name, variables)
            for t in table_set.tables(library_type)
        }
    except (OSError, tables.LibraryTablesError) as exc:
        raise ErcContextError(f"Cannot capture library tables: {exc}") from exc
    winners: dict[str, str] = {}
    for entry in leaves:
        if entry.entry_type != "KiCad" or entry.resolved_path.suffix.lower() != suffix:
            raise ErcContextError(
                "ERC context supports native local KiCad libraries only"
            )
        raw, start, end = rows[entry.table_path][entry.nickname]
        # Preserve ALL other leaf metadata, even flags unknown to LibraryEntry.
        winners[entry.nickname] = (
            raw[:start] + quote(str(entry.resolved_path)) + raw[end:]
        )
    staged = (
        f"({root_name}\n  (version 7)\n"
        + "".join("  " + row + "\n" for row in winners.values())
        + ")\n"
    )
    return staged.encode("utf-8")


def library_table_snapshot(project: Project) -> tuple[Path | None, bytes, bytes]:
    """Flatten the model's effective leaves, keeping raw metadata and context.

    Return the root's config directory (``None`` for a project with no
    root) and the staged ``sym-lib-table`` and ``fp-lib-table`` bytes.
    """
    table_set = project._library_tables()
    return (
        table_set.config_home if table_set.is_root else None,
        _snapshot_kind(table_set, "symbol", "sym_lib_table", ".kicad_sym"),
        _snapshot_kind(table_set, "footprint", "fp_lib_table", ".pretty"),
    )
