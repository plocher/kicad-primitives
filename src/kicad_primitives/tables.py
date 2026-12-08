"""Load, edit, and resolve KiCad symbol and footprint library tables.

Level 0 (ADR 0010 D3): :class:`LibraryTable` is one ``sym-lib-table`` or
``fp-lib-table`` file with localized row edits; :func:`uri_to_path` and
:func:`path_to_uri` are pure functions of the values given; and
:func:`find_libraries` lists candidate libraries under explicit roots.
The set of joined tables, with KiCad's include rule, is level 1: a table
joins it through :meth:`kicad_primitives.kicad.KiCad.begin`.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from lossless_sexpr import ListNode, SourceSpan, TextEdit, apply_edits, parse, quote

from . import _symbol_persist

if TYPE_CHECKING:
    from .footprints import FootprintLibrary
    from .kicad import LoadedFootprintLibrary
    from .symbols import SymbolLibrary

__all__ = [
    "AmbiguousLibraryError",
    "InvalidLibraryTableError",
    "LibraryEntry",
    "LibraryScope",
    "LibraryTable",
    "LibraryTableLifecycleError",
    "LibraryTablesError",
    "LibraryType",
    "MissingLibraryError",
    "TableEntry",
    "find_libraries",
    "path_to_uri",
    "uri_to_path",
]

LibraryType = Literal["symbol", "footprint"]
LibraryScope = Literal["global", "project"]

_URI_VARIABLE_PATTERN = re.compile(r"\$\{([A-Za-z0-9_]+)\}")
_TABLE_FILE_NAMES: dict[LibraryType, str] = {
    "symbol": "sym-lib-table",
    "footprint": "fp-lib-table",
}
_TABLE_ROOT_NAMES: dict[LibraryType, str] = {
    "symbol": "sym_lib_table",
    "footprint": "fp_lib_table",
}
_NESTED_ENTRY_TYPE = "Table"
_LIBRARY_SUFFIXES: dict[LibraryType, str] = {
    "symbol": ".kicad_sym",
    "footprint": ".pretty",
}


class LibraryTablesError(Exception):
    """Shared base for library-table failures."""


class InvalidLibraryTableError(LibraryTablesError, ValueError):
    """A table file is missing required structure or cannot be parsed."""


class MissingLibraryError(LibraryTablesError, KeyError):
    """No leaf library matches the requested nickname."""


class AmbiguousLibraryError(LibraryTablesError, ValueError):
    """More than one leaf library matches within the same winning scope."""


@dataclass(frozen=True)
class LibraryEntry:
    """One resolved leaf library registration after nested-table expansion."""

    library_type: LibraryType
    scope: LibraryScope
    nickname: str
    uri: str
    entry_type: str
    options: str
    descr: str
    resolved_path: Path
    table_path: Path


class _TableContext(Protocol):
    """The level-1 join seam: what a joined table asks of its root."""

    @property
    def path_variables(self) -> Mapping[str, str]: ...

    @property
    def base_directory(self) -> Path: ...

    @property
    def project_directory(self) -> Path | None: ...

    def _table_at(
        self, path: Path, library_type: LibraryType, scope: LibraryScope
    ) -> LibraryTable: ...

    def _check_rebind(self, table: LibraryTable, destination: Path) -> None: ...

    def _rebind(self, table: LibraryTable, destination: Path) -> None: ...


class LibraryTableLifecycleError(LibraryTablesError, RuntimeError):
    """A table entry handle is stale because its row was deleted."""


def _require_table_text(label: str, value: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    if "\x00" in value:
        raise ValueError(f"{label} cannot contain NUL")
    value.encode("utf-8")
    if not allow_empty and not value.strip():
        raise ValueError(f"{label} cannot be empty")
    return value


class LibraryTable:
    """One physical table file with buffered source and explicit persistence.

    Load one file with :meth:`load`, or make one with :meth:`empty`. A table
    that joins a root (:meth:`kicad_primitives.kicad.KiCad.begin`) also knows
    its scope and the path variables that resolve its URIs.
    """

    def __init__(
        self,
        context: _TableContext | None,
        path: Path,
        library_type: LibraryType,
        scope: LibraryScope | None,
        *,
        read: tuple[_symbol_persist.Fingerprint, bytes, int] | None = None,
        empty: bool = False,
    ) -> None:
        self._context = context
        self._path = path
        self._library_type = library_type
        self._scope = scope
        # None: the file did not exist when read; save creates it.
        self._fingerprint: _symbol_persist.Fingerprint | None = None
        self._mode = 0o600
        raw: bytes | None = None
        if read is not None:
            self._fingerprint, raw, self._mode = read
        elif not empty and path.exists():
            self._mode = path.stat().st_mode & 0o7777
            self._fingerprint, raw = _symbol_persist.Fingerprint.read(path)
        self._modified = False
        self._source = (
            raw.decode("utf-8")
            if raw is not None
            else f"({_TABLE_ROOT_NAMES[library_type]}\n  (version 7)\n)\n"
        )
        self._records = _records_from_source(
            self._source, table_path=path, library_type=library_type
        )
        self._entries = tuple(TableEntry(self, i) for i in range(len(self._records)))

    @classmethod
    def load(cls, path: str | PathLike[str]) -> LibraryTable:
        """Load one ``sym-lib-table`` or ``fp-lib-table`` file into a new model.

        *path* is a filesystem path. The library type comes from the file's
        root (``sym_lib_table`` or ``fp_lib_table``). Every call reads the
        file again and returns a new, independent object (ADR 0010). A loaded
        table has no :attr:`scope` and no path variables until it joins a
        root, so :attr:`TableEntry.resolved_path`,
        :attr:`TableEntry.included_table`, and :meth:`add` raise
        :class:`LibraryTablesError` on it; :func:`uri_to_path` resolves a URI
        from explicit values.

        Raises:
            FileNotFoundError: the file does not exist.
            InvalidLibraryTableError: the file is not a library table.
        """
        location = Path(path).expanduser().absolute()
        info = location.stat()
        fingerprint, raw = _symbol_persist.Fingerprint.read(location)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InvalidLibraryTableError(
                f"Library table is not UTF-8: {location}"
            ) from exc
        library_type = _library_type_of(text, location)
        return cls(
            None,
            location,
            library_type,
            None,
            read=(fingerprint, raw, info.st_mode & 0o7777),
        )

    @classmethod
    def empty(
        cls, path: str | PathLike[str], library_type: LibraryType
    ) -> LibraryTable:
        """Make an empty table model for *path* without reading or writing the disk.

        *library_type* is ``"symbol"`` or ``"footprint"``. The table has no
        entries and no :attr:`scope`, like a table from :meth:`load`. Use it
        when the file does not exist, for example a project with no
        ``sym-lib-table``. :meth:`save` creates the file.

        Raises:
            ValueError: *library_type* is not ``"symbol"`` or ``"footprint"``.
        """
        _require_library_type(library_type)
        location = Path(path).expanduser().absolute()
        return cls(None, location, library_type, None, empty=True)

    def _accept_source(self, source: str, *, removed: TableEntry | None = None) -> None:
        records = _records_from_source(
            source, table_path=self._path, library_type=self.library_type
        )
        if source == self._source:
            return
        handles = [entry for entry in self._entries if entry is not removed]
        if removed is not None:
            removed._alive = False
        while len(handles) < len(records):
            handles.append(TableEntry(self, len(handles)))
        for i, entry in enumerate(handles):
            entry._index = i
        self._source = source
        self._records = records
        self._entries = tuple(handles)
        self._modified = True

    def _require_context(self) -> _TableContext:
        if self._context is None:
            raise LibraryTablesError(
                "Table is not joined to a root; use uri_to_path() with explicit "
                f"values, or join it with KiCad.begin(): {self._path}"
            )
        return self._context

    @property
    def library_type(self) -> LibraryType:
        """Symbol or footprint identity of this physical table."""
        return self._library_type

    @property
    def scope(self) -> LibraryScope | None:
        """``"global"`` or ``"project"`` once joined to a root; ``None`` alone."""
        return self._scope

    @property
    def path(self) -> Path:
        """The file this table was read from or last saved as."""
        return self._path

    @property
    def is_modified(self) -> bool:
        """Whether an edit changed this table since it was loaded or saved.

        Edits set the flag (ADR 0009); an edit back to the original content
        leaves it set. A successful save or save-as clears it.
        """
        return self._modified

    def changed_on_disk(self) -> bool:
        """Whether the file on disk changed since this table was loaded or saved.

        A ``stat()`` decides first; the file is hashed only when its size is
        equal and its stamp differs. A missing file counts as changed. For a
        table that did not exist when read, only a file that now exists
        counts as changed. This is a query: :meth:`save` does not call it.
        """
        return _symbol_persist.changed_on_disk(self._fingerprint, self._path)

    def validate(self) -> None:
        """Check that the current content is a valid table; write nothing.

        :meth:`save` does not call this; call it before a save when wanted.

        Raises:
            InvalidLibraryTableError: the current source is not a valid table.
        """
        _records_from_source(
            self._source, table_path=self._path, library_type=self.library_type
        )

    @property
    def entries(self) -> tuple[TableEntry, ...]:
        """Live direct row occurrences, including nested links and repeated names."""
        return self._entries

    def entry(self, nickname: str) -> TableEntry:
        """Select one direct row, rejecting missing or ambiguous nicknames."""
        matches = tuple(e for e in self._entries if e.nickname == nickname)
        if not matches:
            raise MissingLibraryError(nickname)
        if len(matches) != 1:
            raise AmbiguousLibraryError(f"Ambiguous direct nickname: {nickname!r}")
        return matches[0]

    def add_entry(
        self,
        nickname: str,
        uri: str,
        *,
        entry_type: str = "KiCad",
        options: str = "",
        descr: str = "",
    ) -> TableEntry:
        """Append one new direct registration in memory, preserving existing source."""
        name = _require_table_text("Nickname", nickname).strip()
        uri = _require_table_text("URI", uri).strip()
        entry_type = _require_table_text("Entry type", entry_type).strip()
        _require_table_text("Options", options, allow_empty=True)
        _require_table_text("Description", descr, allow_empty=True)
        if any(e.nickname == name for e in self._entries):
            raise ValueError(f"Library nickname already exists: {name}")
        source = _append_lib_record(
            table_path=self._path,
            library_type=self.library_type,
            record={
                "name": name,
                "uri": uri,
                "type": entry_type,
                "options": options,
                "descr": descr,
            },
            source=self._source,
        )
        self._accept_source(source)
        return self._entries[-1]

    def add(
        self,
        library: SymbolLibrary | FootprintLibrary | LoadedFootprintLibrary,
        nickname: str | None = None,
    ) -> TableEntry:
        """Register *library* on this joined table, in memory (ADR 0010 D4).

        *nickname* defaults to the library's name, as KiCad does: the file
        stem of a ``.kicad_sym``, or the ``.pretty`` directory name without
        its suffix. The URI takes the form that fits this table's scope
        (:func:`path_to_uri`): ``${KIPRJMOD}/...`` for a library under the
        project directory of a project table; else the longest matching
        absolute path variable; else the absolute path. The table file does
        not change until :meth:`save`.

        Raises:
            LibraryTablesError: the table is not joined to a root.
            TypeError: *library* is not a library of this table's type.
            ValueError: the nickname is empty or already in this table.
        """
        from .footprints import FootprintLibrary
        from .kicad import LoadedFootprintLibrary
        from .symbols import SymbolLibrary

        context = self._require_context()
        if self.library_type == "symbol":
            if not isinstance(library, SymbolLibrary):
                raise TypeError("A symbol table registers a SymbolLibrary")
            location, default = library.path, library.path.stem
        else:
            if not isinstance(library, FootprintLibrary | LoadedFootprintLibrary):
                raise TypeError("A footprint table registers a footprint library")
            location, default = library.path, library.name
        uri = path_to_uri(
            location,
            context.path_variables,
            project_directory=(
                context.project_directory if self.scope == "project" else None
            ),
        )
        return self.add_entry(default if nickname is None else nickname, uri)

    def to_bytes(self) -> bytes:
        """Preview full pending source, including opaque metadata and row flags."""
        return self._source.encode("utf-8")

    def save(self) -> None:
        """Write this file only, and check nothing; failures keep pending changes.

        Every call replaces the file whole and atomically with
        :meth:`to_bytes`; a table that did not exist when read is created,
        and an unchanged table writes the same bytes. The save runs no :meth:`validate` and does not compare
        the disk file with the file that was read (ADR 0010): use
        :meth:`changed_on_disk` and :meth:`validate` first when wanted. A
        deleted file is written again. A link, a multiply linked file, or a
        file with no write permission bits is refused. No backup is made.
        """
        output = self.to_bytes()
        written = _symbol_persist.write_source(
            self._path,
            output,
            mode=self._mode,
            unsupported_error=InvalidLibraryTableError,
            label="Library table",
        )
        self._fingerprint = _symbol_persist.Fingerprint.of(output, written)
        self._mode = written.st_mode & 0o7777
        self._modified = False

    def save_as(self, path: str | PathLike[str]) -> None:
        """Save one new file and rebind only on success; never overwrite a destination.

        The source file is not compared with the file that was read; use
        :meth:`changed_on_disk` for that.
        """
        destination = Path(path).expanduser().absolute()
        if self._context is not None:
            self._context._check_rebind(self, destination)
        output = self.to_bytes()
        written = _symbol_persist.save_new_source(
            destination,
            output,
            mode=_symbol_persist.current_mode(self._path, self._mode),
            unsupported_error=InvalidLibraryTableError,
        )
        if self._context is not None:
            self._context._rebind(self, destination)
        else:
            self._path = destination
        self._fingerprint = _symbol_persist.Fingerprint.of(output, written)
        self._modified = False


class TableEntry:
    """One live direct registration owned by a physical LibraryTable."""

    def __init__(self, table: LibraryTable, index: int) -> None:
        self._table = table
        self._index = index
        self._alive = True

    def _record(self) -> dict[str, str]:
        if not self._alive:
            raise LibraryTableLifecycleError("Library table entry has been deleted")
        return self._table._records[self._index]

    def _check_target(self) -> None:
        self._table.entry(self.nickname)
        node = _table_root_lists(
            self._table._source,
            library_type=self._table.library_type,
            table_path=self._table.path,
        )[0].child_lists("lib")[self._index]
        names = node.child_lists("name")
        if len(names) != 1 or len(names[0].children()) != 2:
            raise InvalidLibraryTableError("Expected one unambiguous nickname atom")

    @property
    def nickname(self) -> str:
        """Current raw direct nickname."""
        return self._record().get("name", "")

    @property
    def uri(self) -> str:
        """Current unexpanded URI text."""
        return self._record().get("uri", "")

    @property
    def entry_type(self) -> str:
        """Plugin type, including Table for nested registrations."""
        return self._record().get("type", "")

    @property
    def options(self) -> str:
        """Uninterpreted options text."""
        return self._record().get("options", "")

    @property
    def descr(self) -> str:
        """Current description text."""
        return self._record().get("descr", "")

    @property
    def resolved_path(self) -> Path:
        """The URI resolved with the root's path variables and base directory.

        Raises:
            LibraryTablesError: the table is not joined to a root (use
                :func:`uri_to_path` with explicit values), or the URI is
                relative and the root has no base directory.
        """
        context = self._table._require_context()
        return uri_to_path(
            self.uri, context.path_variables, base_directory=context.base_directory
        )

    @property
    def included_table(self) -> LibraryTable | None:
        """The nested table model of a ``Table`` row in the same root, else ``None``.

        Raises:
            LibraryTablesError: a ``Table`` row of a table not joined to a root.
        """
        if self.entry_type != _NESTED_ENTRY_TYPE:
            return None
        context = self._table._require_context()
        scope = self._table.scope
        assert scope is not None  # A table in a context always has a scope.
        return context._table_at(self.resolved_path, self._table.library_type, scope)

    def rename(self, nickname: str) -> None:
        """Rename this direct registration in memory, retaining row flags and metadata."""
        current = self.nickname
        self._check_target()
        name = _require_table_text("Nickname", nickname).strip()
        self._table._accept_source(
            _rename_direct_nickname(
                table_path=self._table.path,
                library_type=self._table.library_type,
                old_name=current,
                new_name=name,
                source=self._table._source,
            )
        )

    def set_uri(self, uri: str) -> None:
        """Set this row's URI in memory; an equal URI preserves exact source bytes."""
        current = self.uri
        self._check_target()
        value = _require_table_text("URI", uri)
        roots = _table_root_lists(
            self._table._source,
            library_type=self._table.library_type,
            table_path=self._table.path,
        )
        node = roots[0].child_lists("lib")[self._index]
        fields = node.child_lists("uri")
        if len(fields) != 1 or len(fields[0].children()) != 2:
            raise InvalidLibraryTableError("Expected one unambiguous URI atom")
        token = fields[0].atom(1)
        if token is None:
            raise InvalidLibraryTableError("Missing URI atom")
        if value == current:
            return
        self._table._accept_source(
            apply_edits(self._table._source, [TextEdit(token.span, quote(value))])
        )

    def delete(self) -> None:
        """Remove this direct row and invalidate its handle, without persistence."""
        nickname = self.nickname
        self._check_target()
        source = _delete_direct_nickname(
            table_path=self._table.path,
            library_type=self._table.library_type,
            nickname=nickname,
            source=self._table._source,
        )
        self._table._accept_source(source, removed=self)


def uri_to_path(
    uri: str,
    path_variables: Mapping[str, str],
    *,
    base_directory: str | PathLike[str] | None = None,
) -> Path:
    """Resolve a table URI to an absolute path; a pure function of its arguments.

    ``${NAME}`` is replaced from *path_variables*, up to 32 rounds; an unknown
    name stays as written. A relative result is joined to *base_directory*
    (KiCad uses the project directory, or the process working directory for
    a standalone tool; never the table's own directory). The result is
    resolved, and the path need not exist.

    Raises:
        LibraryTablesError: the result is relative and *base_directory* is
            ``None``.
    """
    location = Path(_expand_library_uri(uri, path_variables)).expanduser()
    if not location.is_absolute():
        if base_directory is None:
            raise LibraryTablesError(
                f"Relative library URI needs a base directory: {uri!r}"
            )
        location = Path(base_directory).expanduser() / location
    return location.resolve()


def path_to_uri(
    path: str | PathLike[str],
    path_variables: Mapping[str, str],
    *,
    project_directory: str | PathLike[str] | None = None,
) -> str:
    """Spell *path* as a table URI; a pure function of its arguments.

    ``${KIPRJMOD}`` wins when *project_directory* is given and the path is
    under it; use that only for a project table. Otherwise the longest
    matching absolute value in *path_variables* is used (a ``KIPRJMOD``
    entry there is ignored); equal values prefer a versioned ``KICADn_*``
    name, then the alphabetically first name. A path under no variable is
    returned absolute. URIs always use ``/`` separators.
    """
    location = Path(os.path.normpath(Path(path).expanduser().absolute()))
    variables = {k: v for k, v in path_variables.items() if k != "KIPRJMOD"}
    if project_directory is not None:
        variables["KIPRJMOD"] = str(Path(project_directory).expanduser().absolute())
    candidates: list[tuple[int, int, int, str]] = []
    bases: dict[str, Path] = {}
    for name, raw in variables.items():
        if not raw:
            continue
        base = Path(raw).expanduser()
        if not base.is_absolute():
            continue
        base = Path(os.path.normpath(base))
        if location != base and base not in location.parents:
            continue
        priority = 0 if name == "KIPRJMOD" else 1
        versioned = 0 if re.match(r"KICAD\d+_", name) else 1
        candidates.append((priority, -len(base.parts), versioned, name))
        bases[name] = base
    if not candidates:
        return location.as_posix()
    name = min(candidates)[3]
    relative = location.relative_to(bases[name]).as_posix()
    return f"${{{name}}}" if relative == "." else f"${{{name}}}/{relative}"


def find_libraries(
    library_type: LibraryType,
    roots: Iterable[str | PathLike[str]],
    pattern: str = "*",
) -> tuple[Path, ...]:
    """List candidate library locations under explicit roots; read no file.

    Symbol candidates are ``*.kicad_sym`` files; footprint candidates are
    ``*.pretty`` directories. The search descends every subdirectory of
    each root except a ``.pretty`` directory itself. *pattern* is a
    case-sensitive glob on the library name without its suffix. Results
    are absolute, sorted, and may include libraries that are already
    registered. A root that is not an existing directory raises
    ``NotADirectoryError``.
    """
    _require_library_type(library_type)
    if not isinstance(pattern, str) or not pattern:
        raise ValueError("pattern must be a non-empty glob")
    suffix = _LIBRARY_SUFFIXES[library_type]
    bases = [Path(root).expanduser().absolute() for root in roots]
    for base in bases:
        if not base.is_dir():
            raise NotADirectoryError(f"Discovery root is not a directory: {base}")
    found: set[Path] = set()
    for base in bases:
        for current, directories, files in os.walk(base):
            here = Path(current)
            names = files if library_type == "symbol" else list(directories)
            for name in names:
                candidate = here / name
                if candidate.suffix != suffix:
                    continue
                if library_type == "symbol" and not candidate.is_file():
                    continue
                if fnmatch.fnmatchcase(candidate.stem, pattern):
                    found.add(candidate)
            directories[:] = [d for d in directories if not d.endswith(".pretty")]
    return tuple(sorted(found))


def _library_type_of(source: str, table_path: Path) -> LibraryType:
    """Return the library type that a table file's root names."""
    try:
        roots = parse(source).roots()
    except Exception as exc:
        raise InvalidLibraryTableError(
            f"Failed to parse KiCad table {table_path}: {exc}"
        ) from exc
    head = roots[0].head if len(roots) == 1 and isinstance(roots[0], ListNode) else None
    for library_type, root_name in _TABLE_ROOT_NAMES.items():
        if head == root_name:
            return library_type
    raise InvalidLibraryTableError(f"Expected one library table root: {table_path}")


def _require_library_type(library_type: LibraryType) -> None:
    if library_type not in _TABLE_FILE_NAMES:
        raise ValueError(f"Unsupported library_type: {library_type!r}")


def _expand_library_uri(uri: str, path_variables: Mapping[str, str]) -> str:
    expanded = uri
    for _ in range(32):
        replaced = _URI_VARIABLE_PATTERN.sub(
            lambda match: path_variables.get(match.group(1), match.group(0)),
            expanded,
        )
        if replaced == expanded:
            break
        expanded = replaced
    return expanded


def _resolve_entry_path(
    *, uri: str, base_directory: Path | None, path_variables: Mapping[str, str]
) -> Path:
    return uri_to_path(uri, path_variables, base_directory=base_directory)


def _records_from_source(
    text: str, *, table_path: Path, library_type: LibraryType
) -> list[dict[str, str]]:
    roots = _table_root_lists(text, table_path=table_path, library_type=library_type)
    records: list[dict[str, str]] = []
    root = roots[0]
    for lib_node in root.child_lists():
        if lib_node.head != "lib":
            continue
        record: dict[str, str] = {}
        for field in lib_node.child_lists():
            value = field.atom(1)
            if value is None or field.head is None:
                continue
            record[field.head] = value.value
        records.append(record)
    return records


def _leading_separator_start(source: str, node_start: int) -> int:
    index = node_start
    while index > 0 and source[index - 1] in " \t":
        index -= 1
    if index > 0 and source[index - 1] == "\n":
        index -= 1
        if index > 0 and source[index - 1] == "\r":
            index -= 1
    return index


def _detect_indent(source: str, lib_spans: list[SourceSpan]) -> str:
    if not lib_spans:
        if "\t" in source:
            return "\t"
        return "  "
    span = lib_spans[0]
    line_start = source.rfind("\n", 0, span.start) + 1
    prefix = source[line_start : span.start]
    if prefix and not prefix.strip():
        return prefix
    return "\t" if "\t" in source else "  "


def _format_lib_line(indent: str, record: Mapping[str, str]) -> str:
    name = quote(record.get("name", ""))
    lib_kind = quote(record.get("type", "KiCad"))
    uri = quote(record.get("uri", ""))
    options = quote(record.get("options", ""))
    descr = quote(record.get("descr", ""))
    return (
        f"{indent}(lib (name {name}) (type {lib_kind}) "
        f"(uri {uri}) (options {options}) (descr {descr}))"
    )


def _table_root_lists(
    source: str, *, library_type: LibraryType, table_path: Path
) -> tuple[ListNode, ...]:
    _require_library_type(library_type)
    try:
        document = parse(source)
    except Exception as exc:
        raise InvalidLibraryTableError(
            f"Failed to parse KiCad table {table_path}: {exc}"
        ) from exc
    roots = document.roots()
    if (
        len(roots) != 1
        or not isinstance(roots[0], ListNode)
        or roots[0].head not in _TABLE_ROOT_NAMES.values()
    ):
        raise InvalidLibraryTableError(f"Expected one library table root: {table_path}")
    return (roots[0],)


def _append_lib_record(
    *,
    table_path: Path,
    library_type: LibraryType,
    record: Mapping[str, str],
    source: str,
) -> str:
    roots = _table_root_lists(source, library_type=library_type, table_path=table_path)
    root = roots[0]
    lib_nodes = [node for node in root.child_lists() if node.head == "lib"]
    indent = _detect_indent(source, [node.span for node in lib_nodes])
    head = root.atom(0)
    assert head is not None
    insert_at = (
        lib_nodes[-1].span.end
        if lib_nodes
        else list(root.child_lists())[-1].span.end
        if root.child_lists()
        else head.span.end
    )
    multiline = "\n" in source[root.span.start : root.span.end]
    separator = ("\r\n" if "\r\n" in source else "\n") if multiline else " "
    line = _format_lib_line(indent if multiline else "", record)
    return apply_edits(
        source, [TextEdit(SourceSpan(insert_at, insert_at), separator + line)]
    )


def _delete_direct_nickname(
    *,
    table_path: Path,
    library_type: LibraryType,
    nickname: str,
    source: str,
) -> str:
    roots = _table_root_lists(source, library_type=library_type, table_path=table_path)
    target_start: int | None = None
    target_end: int | None = None
    for lib_node in roots[0].child_lists():
        if lib_node.head != "lib":
            continue
        fields = {field.head: field for field in lib_node.child_lists()}
        name_field = fields.get("name")
        if name_field is None:
            continue
        token = name_field.atom(1)
        if token is None:
            continue
        if token.value != nickname:
            continue
        target_start = _leading_separator_start(source, lib_node.span.start)
        target_end = lib_node.span.end
        break
    if target_start is None or target_end is None:
        raise MissingLibraryError(nickname)
    edited = apply_edits(source, [TextEdit(SourceSpan(target_start, target_end), "")])
    return edited


def _rename_direct_nickname(
    *,
    table_path: Path,
    library_type: LibraryType,
    old_name: str,
    new_name: str,
    source: str,
) -> str:
    roots = _table_root_lists(source, library_type=library_type, table_path=table_path)
    target_span: SourceSpan | None = None
    seen_new = False
    for lib_node in roots[0].child_lists():
        if lib_node.head != "lib":
            continue
        fields = {field.head: field for field in lib_node.child_lists()}
        name_field = fields.get("name")
        if name_field is None:
            continue
        token = name_field.atom(1)
        if token is None:
            continue
        current = token.value
        if current == new_name:
            seen_new = True
        if current == old_name and target_span is None:
            target_span = token.span
    if seen_new and old_name != new_name:
        raise ValueError(f"Target nickname already exists: {new_name}")
    if target_span is None:
        raise MissingLibraryError(old_name)
    if old_name == new_name:
        return source
    edited = apply_edits(source, [TextEdit(target_span, quote(new_name))])
    return edited
