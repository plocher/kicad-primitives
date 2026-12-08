"""Faithful native local library registrations for a temporary ERC project.

The nested-table walk, scope precedence, and path-variable merge are the
level-1 rules of :mod:`kicad_primitives.kicad` (one reader). This module adds
only ERC's strict checks and the raw-row staging of the winning leaves.
"""

from __future__ import annotations

import os
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING

from lossless_sexpr import AtomNode, ListNode, ParseError, parse, quote

from . import kicad, tables
from ._erc_types import ErcContextError
from .kicad import config_dir
from .settings import InvalidSettingsError, Settings

if TYPE_CHECKING:
    from .projects import Project


def _settings_variables(home: Path) -> dict[str, str]:
    """The ``kicad_common.json`` path variables, strictly validated."""
    common = home / "kicad_common.json"
    if not common.exists():
        return {}
    try:
        payload = Settings.load(common).data
    except (OSError, InvalidSettingsError) as exc:
        raise ErcContextError(f"Cannot capture KiCad path variables: {common}") from exc
    environment = payload.get("environment", {})
    if not isinstance(environment, dict):
        raise ErcContextError("Invalid KiCad environment configuration")
    # A fresh KiCad 10 writes "vars": null when no path variable is set.
    raw = environment.get("vars") or {}
    if not isinstance(raw, dict) or any(
        not isinstance(k, str) or not isinstance(v, str) for k, v in raw.items()
    ):
        raise ErcContextError("Invalid KiCad path-variable map")
    return dict(raw)


def _variables(project: Project, home: Path) -> dict[str, str]:
    """The project's effective path variables, by the one level-1 merge."""
    return kicad._merge_path_variables(
        settings_variables=_settings_variables(home),
        config_home=home,
        # KIPRJMOD is this project's directory, never an inherited value.
        environment={k: v for k, v in os.environ.items() if k != "KIPRJMOD"},
        # Use this project's variables, never a discovered sibling .kicad_pro.
        project_variables=project.text_variables,
        project_directory=project.directory,
    )


def _field(node: ListNode, head: str) -> AtomNode:
    children = node.child_lists(head)
    if len(children) != 1:
        raise ErcContextError(f"Library row requires one {head}")
    atom = children[0].atom(1)
    if atom is None or len(children[0].children()) != 2:
        raise ErcContextError(f"Invalid library row {head}")
    return atom


def _check_uri(uri: str, variables: dict[str, str]) -> None:
    expanded = tables._expand_library_uri(uri, variables)
    if not expanded.strip() or "${" in expanded or "$(" in expanded:
        raise ErcContextError("Unresolved or empty library URI in original context")
    if "://" in expanded:
        raise ErcContextError("ERC context supports local filesystem library URIs only")


def _rows(
    table: tables.LibraryTable, root_name: str, variables: dict[str, str]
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
    project: Project,
    home: Path,
    variables: dict[str, str],
    library_type: tables.LibraryType,
    root_name: str,
    suffix: str,
) -> bytes:
    table_set = kicad._TableSet(
        path_variables=variables,
        base_directory=project.directory,
        project_directory=project.directory,
    )
    name = "sym-lib-table" if library_type == "symbol" else "fp-lib-table"
    try:
        for primary, scope in (
            (home / name, "global"),
            (project.directory / name, "project"),
        ):
            if primary.exists() or primary.is_symlink():
                table = tables.LibraryTable.load(primary)
                if table.library_type != library_type:
                    raise ErcContextError(f"Expected one native {root_name}: {primary}")
                table_set.join(table, scope)  # type: ignore[arg-type]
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


def library_table_snapshot(
    project: Project, *, kicad_cli: str | PathLike[str] | None
) -> tuple[Path, bytes, bytes]:
    """Flatten native effective leaves while preserving raw metadata and context.

    The config directory follows the full level-1 order; ERC runs KiCad, so
    asking the same *kicad_cli* for its version is part of its purpose.
    """
    home = config_dir(kicad_cli=kicad_cli)
    variables = _variables(project, home)
    return (
        home,
        _snapshot_kind(
            project, home, variables, "symbol", "sym_lib_table", ".kicad_sym"
        ),
        _snapshot_kind(
            project, home, variables, "footprint", "fp_lib_table", ".pretty"
        ),
    )
