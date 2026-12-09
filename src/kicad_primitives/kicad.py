"""Level 1: what KiCad requires (ADR 0010 D4).

- :func:`kicad_version` and :func:`config_dir` combine the level-0 pieces of
  :mod:`kicad_primitives.settings` by KiCad's rules.
- :class:`KiCad` is the root model. :meth:`KiCad.begin` joins loaded parts
  and loads no files; :meth:`KiCad.load` is the convenience built on it.
  :meth:`KiCad.add` joins one :class:`~kicad_primitives.projects.Project`.
- :class:`SymbolLibraries` and :class:`FootprintLibraries` reach libraries
  through the model: by nickname on first use, or by path.
- :class:`LoadedFootprintLibrary` is a footprint library inside the model:
  the directory's table of contents plus one live footprint per file.
"""

from __future__ import annotations

import os
import re
import weakref
from collections.abc import Callable, Mapping
from os import PathLike
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Generic, TypeVar

from .footprints import Footprint, FootprintLibrary
from .settings import (
    TARGET_KICAD_VERSION,
    KicadCliConfigError,
    KicadCliNotFoundError,
    Settings,
    config_home_hint,
    default_config_base,
    kicad_cli_version,
    versioned_config_dirs,
)
from .symbols import SymbolLibrary
from .tables import (
    InvalidLibraryTableError,
    LibraryEntry,
    LibraryScope,
    LibraryTable,
    LibraryTablesError,
    LibraryType,
    MissingLibraryError,
    TableEntry,
    path_to_uri,
    uri_to_path,
)

if TYPE_CHECKING:
    from .projects import Project

__all__ = [
    "FootprintLibraries",
    "KiCad",
    "LoadedFootprintLibrary",
    "SymbolLibraries",
    "config_dir",
    "kicad_version",
]

_VERSION = re.compile(r"\d+\.\d+")
_TABLE_FILES: dict[LibraryType, str] = {
    "symbol": "sym-lib-table",
    "footprint": "fp-lib-table",
}


def _config_base() -> Path:
    """``KICAD_CONFIG_HOME`` when set, else the platform base (KiCad's rule)."""
    return config_home_hint() or default_config_base()


def kicad_version(
    version: str | None = None,
    *,
    kicad_cli: str | PathLike[str] | None = None,
    use_cache: bool = True,
) -> str:
    """Return the KiCad ``major.minor`` version whose configuration applies.

    An explicit *version* wins and runs nothing. Otherwise the order is
    (owner, 2026-12-08): A, the installed KiCad's version
    (:func:`~kicad_primitives.settings.kicad_cli_version`, which may run
    ``kicad-cli --version``; *use_cache* passes through); else C, the
    newest ``N.M`` directory under the config base (``KICAD_CONFIG_HOME``,
    else the platform base), with tables or not, as KiCad 10 does; else B,
    :data:`~kicad_primitives.settings.TARGET_KICAD_VERSION`. A falls through
    only when nothing is configured and discovery finds no ``kicad-cli``.

    Raises:
        ValueError: *version* is not ``major.minor``.
        KicadCliConfigError: *kicad_cli* or ``KICAD_CLI`` is not usable.
        KicadVersionError: ``kicad-cli`` was found but reported no version.
    """
    if version is not None:
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise ValueError(f"KiCad version must be major.minor: {version!r}")
        return version
    try:
        return kicad_cli_version(kicad_cli, use_cache=use_cache)
    except KicadCliConfigError:
        raise
    except KicadCliNotFoundError:
        pass
    found = versioned_config_dirs(_config_base())
    return found[0].version if found else TARGET_KICAD_VERSION


def config_dir(
    version: str | None = None,
    *,
    kicad_cli: str | PathLike[str] | None = None,
    use_cache: bool = True,
) -> Path:
    """Return the KiCad configuration directory; read no file and create nothing.

    As in KiCad (``CalculateUserSettingsPath``), the result is
    ``KICAD_CONFIG_HOME`` plus the version directory when the hint is set,
    else the platform base plus the version directory. The version comes
    from :func:`kicad_version` with the same arguments, so this call may run
    ``kicad-cli --version`` unless *version* is given. A test or a converter
    that must not depend on the machine passes its own directory, or an
    explicit *version*, or a stand-in ``kicad_cli``.

    Raises:
        ValueError: *version* is not ``major.minor``.
        KicadCliConfigError: *kicad_cli* or ``KICAD_CLI`` is not usable.
        KicadVersionError: ``kicad-cli`` was found but reported no version.
    """
    chosen = kicad_version(version, kicad_cli=kicad_cli, use_cache=use_cache)
    return (_config_base() / chosen).resolve()


_JOINED: weakref.WeakKeyDictionary[LibraryTable, _TableSet] = (
    weakref.WeakKeyDictionary()
)
"""Which table set each joined table belongs to (level-1 record).

The one record of membership: a level-0 table and a project carry none. A
project finds its current table set through its own symbol table.
"""


class _TableSet:
    """The level-1 set of joined tables, with KiCad's include rule (ADR 0010 D4).

    Built from the public level-0 table API. The set keeps its own record of
    each table's scope; a level-0 table carries no membership. Primary tables
    join explicitly; a nested ``Table`` row loads its file on first use.
    Project scope shadows global scope, and the last expanded leaf of a
    nickname wins inside a scope. Relative includes and leaves use one base
    directory, never the table's own directory (#52).

    A root's set (*root* true) starts with the global tables; a project's
    own set has only the project layer. :meth:`absorb` moves a project's set
    into a root's set, as KiCad's library manager holds one project's
    tables over the global ones. The set also holds the library models
    reached through it, one per path, so every collection over one set
    returns the same object for one file.
    """

    def __init__(
        self,
        *,
        settings_variables: Mapping[str, str],
        config_home: Path | None,
        environment: Mapping[str, str],
        base_directory: Path,
        root: bool,
    ) -> None:
        self._settings_variables = dict(settings_variables)
        self._config_home = config_home
        self._environment = dict(environment)
        self._default_base = base_directory
        self._root = root
        self._project_directory: Path | None = None
        self._project_variables: dict[str, str] = {}
        self._path_variables: dict[str, str] = {}
        self._scopes_of: dict[LibraryTable, LibraryScope] = {}
        self._primary: dict[tuple[LibraryType, LibraryScope], LibraryTable] = {}
        self.symbol_cache: dict[Path, SymbolLibrary] = {}
        self.footprint_cache: dict[Path, LoadedFootprintLibrary] = {}
        self._refresh()

    def _refresh(self) -> None:
        environment = self._environment
        if self._project_directory is not None:
            # KiCad sets KIPRJMOD to the active project's directory.
            environment = {k: v for k, v in environment.items() if k != "KIPRJMOD"}
        self._path_variables = _merge_path_variables(
            settings_variables=self._settings_variables,
            config_home=self._config_home,
            environment=environment,
            project_variables=self._project_variables,
            project_directory=self._project_directory,
        )

    @property
    def is_root(self) -> bool:
        return self._root

    @property
    def config_home(self) -> Path | None:
        return self._config_home

    @property
    def path_variables(self) -> Mapping[str, str]:
        return MappingProxyType(self._path_variables)

    @property
    def base_directory(self) -> Path:
        """The project directory when a project is bound, else the given base."""
        if self._project_directory is not None:
            return self._project_directory
        return self._default_base

    @property
    def project_directory(self) -> Path | None:
        return self._project_directory

    @property
    def project_variables(self) -> Mapping[str, str]:
        return MappingProxyType(self._project_variables)

    def scope_of(self, table: LibraryTable) -> LibraryScope | None:
        return self._scopes_of.get(table)

    def members(self) -> dict[LibraryTable, LibraryScope]:
        """Every joined table (primaries and loaded nested files) and its scope."""
        return dict(self._scopes_of)

    def _attach(self, table: LibraryTable, scope: LibraryScope) -> None:
        owner = _JOINED.get(table)
        if owner is not None and owner is not self:
            raise ValueError(f"Table is already joined to a model: {table.path}")
        _JOINED[table] = self
        self._scopes_of[table] = scope

    def join(self, table: LibraryTable, scope: LibraryScope) -> None:
        """Join *table* as the primary table of its type in *scope*."""
        if not isinstance(table, LibraryTable):
            raise TypeError("Expected a LibraryTable")
        if scope not in ("global", "project"):
            raise ValueError(f"Unsupported scope: {scope!r}")
        if table in self._scopes_of or table in _JOINED:
            raise ValueError(f"Table is already joined to a model: {table.path}")
        key = (table.library_type, scope)
        if key in self._primary:
            raise ValueError(f"A {scope} {table.library_type} table is already joined")
        self._attach(table, scope)
        self._primary[key] = table

    def bind_project(
        self,
        symbol_table: LibraryTable,
        footprint_table: LibraryTable,
        *,
        directory: Path,
        text_variables: Mapping[str, str],
    ) -> None:
        """Make these tables, directory, and variables the project layer.

        A project layer already here leaves first, with its nested tables;
        the library models stay. Used to begin a project's own set and to
        rebind after a project save-as.
        """
        for table in (symbol_table, footprint_table):
            owner = _JOINED.get(table)
            if table in _JOINED and owner is not self:
                raise ValueError(f"Table is already joined to a model: {table.path}")
            if owner is self and self._scopes_of.get(table) != "project":
                raise ValueError(f"Table is already joined to a model: {table.path}")
        for table, scope in list(self._scopes_of.items()):
            if scope == "project":
                del self._scopes_of[table]
                if _JOINED.get(table) is self:
                    del _JOINED[table]
        for kind in _TABLE_FILES:
            self._primary.pop((kind, "project"), None)
        self.join(symbol_table, "project")
        self.join(footprint_table, "project")
        self._project_directory = directory
        self._project_variables = dict(text_variables)
        self._refresh()

    def absorb(self, other: _TableSet) -> None:
        """Take the project layer and the library models of a project's own set.

        Checks first and changes nothing on refusal: a table or library that
        both sets reached as two objects for one file is refused, because a
        part reached twice inside one model is one object.

        Raises:
            ValueError: this set already has a project layer, *other* is a
                root's set, or the two sets disagree on one file.
        """
        if not self._root or other.is_root:
            raise ValueError("Only a root's set absorbs a project's own set")
        if self._project_directory is not None:
            raise ValueError("This root already holds a project")
        moved = other.members()
        for table in moved:
            known = self.known(table.path, table.library_type)
            if known is not None and known is not table:
                raise ValueError(f"Two models of one table file: {table.path}")
        for path, library in other.symbol_cache.items():
            if self.symbol_cache.get(path, library) is not library:
                raise ValueError(f"Two models of one library: {path}")
        for path, footprints in other.footprint_cache.items():
            if self.footprint_cache.get(path, footprints) is not footprints:
                raise ValueError(f"Two models of one library: {path}")
        for table, scope in moved.items():
            _JOINED[table] = self
            self._scopes_of[table] = scope
        for kind in _TABLE_FILES:
            self._primary[(kind, "project")] = other.primary(kind, "project")
        self.symbol_cache.update(other.symbol_cache)
        self.footprint_cache.update(other.footprint_cache)
        self._project_directory = other.project_directory
        self._project_variables = dict(other.project_variables)
        self._refresh()

    def primary(self, library_type: LibraryType, scope: LibraryScope) -> LibraryTable:
        return self._primary[(library_type, scope)]

    def _scopes(self, library_type: LibraryType) -> tuple[LibraryScope, ...]:
        order: tuple[LibraryScope, ...] = ("global", "project")
        return tuple(s for s in order if (library_type, s) in self._primary)

    def known(self, path: Path, library_type: LibraryType) -> LibraryTable | None:
        """The joined table of this type at *path*, else ``None``; loads nothing."""
        key = path.resolve()
        for table in self._scopes_of:
            if table.library_type == library_type and table.path.resolve() == key:
                return table
        return None

    def _nested(self, table: LibraryTable, uri: str) -> LibraryTable | None:
        path = uri_to_path(
            uri, self._path_variables, base_directory=self.base_directory
        )
        known = self.known(path, table.library_type)
        if known is not None:
            return known
        if not path.is_file():
            return None
        nested = LibraryTable.load(path)
        if nested.library_type != table.library_type:
            raise InvalidLibraryTableError(f"Nested table has the wrong type: {path}")
        self._attach(nested, self._scopes_of[table])
        return nested

    def tables(self, library_type: LibraryType) -> tuple[LibraryTable, ...]:
        """Every table in include order, each once: primaries, then nested files."""
        found: list[LibraryTable] = []

        def visit(table: LibraryTable, active: frozenset[Path]) -> None:
            key = table.path.resolve()
            if key in active:
                return
            if table not in found:
                found.append(table)
            for entry in table.entries:
                if entry.entry_type == "Table":
                    nested = self._nested(table, entry.uri)
                    if nested is not None:
                        visit(nested, active | {key})

        for scope in self._scopes(library_type):
            visit(self._primary[(library_type, scope)], frozenset())
        return tuple(found)

    def leaves(
        self, library_type: LibraryType, *, strict: bool = False
    ) -> list[LibraryEntry]:
        """Leaf libraries after nested expansion, global then project.

        A completed include does not suppress a later one; only the active
        include branch stops a cycle. With *strict*, a cycle or a missing
        nested table raises ``LibraryTablesError`` instead of being skipped,
        as ERC staging needs.
        """
        entries: list[LibraryEntry] = []

        def expand(table: LibraryTable, active: frozenset[Path]) -> None:
            key = table.path.resolve()
            if key in active:
                if strict:
                    raise LibraryTablesError(f"Cyclic nested library table: {key}")
                return
            for row in table.entries:
                nickname = row.nickname.strip()
                if not nickname or not row.uri:
                    continue
                if row.entry_type == "Table":
                    nested = self._nested(table, row.uri)
                    if nested is not None:
                        expand(nested, active | {key})
                    elif strict:
                        raise LibraryTablesError(
                            f"Missing nested library table: {row.uri}"
                        )
                    continue
                entries.append(
                    LibraryEntry(
                        library_type=library_type,
                        scope=self._scopes_of[table],
                        nickname=nickname,
                        uri=row.uri,
                        entry_type=row.entry_type or "KiCad",
                        options=row.options,
                        descr=row.descr,
                        resolved_path=uri_to_path(
                            row.uri,
                            self._path_variables,
                            base_directory=self.base_directory,
                        ),
                        table_path=key,
                    )
                )

        for scope in self._scopes(library_type):
            expand(self._primary[(library_type, scope)], frozenset())
        return entries

    def resolve(self, nickname: str, library_type: LibraryType) -> LibraryEntry:
        """One leaf by nickname: project over global; the last leaf wins in a scope."""
        if not isinstance(nickname, str):
            raise TypeError("Nickname must be a string")
        key = nickname.strip()
        if not key:
            raise ValueError("Nickname cannot be empty")
        matches = [e for e in self.leaves(library_type) if e.nickname == key]
        winners = [e for e in matches if e.scope == "project"] or matches
        if not winners:
            raise MissingLibraryError(key)
        return winners[-1]


def _merge_path_variables(
    *,
    settings_variables: Mapping[str, str],
    config_home: Path | None,
    environment: Mapping[str, str],
    project_variables: Mapping[str, str] | None = None,
    project_directory: Path | None = None,
) -> dict[str, str]:
    """Merge KiCad path variables from given values, in a documented order.

    Order (later wins on the same key):
    1. ``kicad_common.json`` ``environment.vars``
    2. project ``text_variables``
    3. synthetic ``KIPRJMOD`` / ``KICAD_CONFIG_HOME`` (none without a
       *config_home*: a project that is not in a root)
    4. versioned directory aliases derived from model-dir roots
    5. *environment* keys starting with ``KICAD`` plus ``KIPRJMOD``
    6. aliases again so environment roots still fill companion dirs
    """
    variables: dict[str, str] = dict(settings_variables)
    variables.update(project_variables or {})
    if project_directory is not None:
        variables["KIPRJMOD"] = str(project_directory)
    else:
        variables.setdefault("KIPRJMOD", "")
    major_version = ""
    if config_home is not None:
        variables.setdefault("KICAD_CONFIG_HOME", str(config_home))
        major_version = _config_major_version(config_home)
    _apply_kicad_directory_aliases(variables, major_version=major_version)
    for key, value in environment.items():
        if key.startswith("KICAD") or key == "KIPRJMOD":
            variables[key] = value
    _apply_kicad_directory_aliases(variables, major_version=major_version)
    return variables


def _config_major_version(config_home: Path) -> str:
    match = re.search(r"(\d+)(?:\.\d+)?$", config_home.name)
    if match is None:
        return ""
    return match.group(1)


def _apply_kicad_directory_aliases(
    variables: dict[str, str],
    *,
    major_version: str,
) -> None:
    model_roots = _kicad_share_roots_from_model_vars(variables)
    current_root = model_roots.get(major_version, "")
    if not current_root and model_roots:
        current_root = model_roots[max(model_roots)]

    if major_version and current_root:
        variables.setdefault(
            f"KICAD{major_version}_SYMBOL_DIR",
            str(Path(current_root) / "symbols"),
        )
        variables.setdefault(
            f"KICAD{major_version}_FOOTPRINT_DIR",
            str(Path(current_root) / "footprints"),
        )

    if major_version:
        versioned_symbol_key = f"KICAD{major_version}_SYMBOL_DIR"
        versioned_footprint_key = f"KICAD{major_version}_FOOTPRINT_DIR"
        if versioned_symbol_key in variables:
            variables.setdefault("KICAD_SYMBOL_DIR", variables[versioned_symbol_key])
        if versioned_footprint_key in variables:
            variables.setdefault(
                "KICAD_FOOTPRINT_DIR", variables[versioned_footprint_key]
            )
        if "KICAD_SYMBOL_DIR" in variables:
            variables.setdefault(versioned_symbol_key, variables["KICAD_SYMBOL_DIR"])
        if "KICAD_FOOTPRINT_DIR" in variables:
            variables.setdefault(
                versioned_footprint_key, variables["KICAD_FOOTPRINT_DIR"]
            )


def _kicad_share_roots_from_model_vars(variables: Mapping[str, str]) -> dict[str, str]:
    roots: dict[str, str] = {}
    for key, raw_value in variables.items():
        match = re.fullmatch(r"KICAD(\d+)_MODEL_DIR", key)
        if match is None:
            continue
        model_dir = Path(raw_value).expanduser()
        folder_name = model_dir.name.casefold().rstrip("/")
        if folder_name != "3dmodels":
            continue
        roots[match.group(1)] = str(model_dir.parent)
    return roots


L = TypeVar("L", SymbolLibrary, "LoadedFootprintLibrary")


class _Libraries(Generic[L]):
    """Shared behavior of the level-1 library collections.

    A collection reads its table set through *source* on every call: a
    root's collection always has the root's set; a project's collection has
    the project's own set until the add, then the root's. The library models
    live in the set, so two collections over one set share them.
    """

    _library_type: LibraryType

    def __init__(self, source: Callable[[], _TableSet]) -> None:
        self._source = source

    @property
    def _tables(self) -> _TableSet:
        return self._source()

    @property
    def _by_path(self) -> dict[Path, L]:
        return self._cache(self._tables)

    def _cache(self, tables: _TableSet) -> dict[Path, L]:
        raise NotImplementedError  # pragma: no cover

    def _load_model(self, path: Path) -> L:
        raise NotImplementedError  # pragma: no cover

    @property
    def nicknames(self) -> tuple[str, ...]:
        """Leaf nicknames after nested-table expansion, sorted; loads no library.

        Nested table files load on first use; library files do not.
        """
        return tuple(
            sorted({e.nickname for e in self._tables.leaves(self._library_type)})
        )

    @property
    def entries(self) -> tuple[LibraryEntry, ...]:
        """Every leaf registration in expansion order, global then project.

        A nickname can appear more than once; :meth:`entry` picks the winner.
        """
        return tuple(self._tables.leaves(self._library_type))

    def entry(self, nickname: str) -> LibraryEntry:
        """The winning registration of *nickname*; loads no library.

        Project scope shadows global scope; inside a scope the last expanded
        leaf wins, as in KiCad.

        Raises:
            MissingLibraryError: no leaf has this nickname (a ``KeyError``).
        """
        return self._tables.resolve(nickname, self._library_type)

    def __contains__(self, nickname: object) -> bool:
        """Whether *nickname* names a leaf registration."""
        return isinstance(nickname, str) and nickname in self.nicknames

    def __getitem__(self, nickname: str) -> L:
        """The library of *nickname*: loaded on first use, the same object after.

        Raises:
            MissingLibraryError: no leaf has this nickname (a ``KeyError``).
        """
        return self._get(self.entry(nickname).resolved_path)

    def load(self, path: str | PathLike[str]) -> L:
        """Join the library at *path* to this collection, and return it.

        A library already in the collection at that path (by nickname or by
        path) is returned again. Otherwise it loads and joins, marked as not
        in a table (:meth:`nickname_of` gives ``None``). No table changes.
        """
        return self._get(Path(path).expanduser().resolve())

    def _get(self, key: Path) -> L:
        cache = self._by_path
        library = cache.get(key)
        if library is None:
            library = self._load_model(key)
            cache[key] = library
        return library

    @property
    def loaded(self) -> tuple[L, ...]:
        """The libraries that this collection has loaded, in load order."""
        return tuple(self._by_path.values())

    def _location_and_name(self, library: L) -> tuple[Path, str]:
        raise NotImplementedError  # pragma: no cover

    def add(
        self,
        library: L,
        nickname: str | None = None,
        *,
        table: LibraryTable,
    ) -> TableEntry:
        """Register *library* on *table*, a table of this model, in memory.

        *table* is required: the target is always explicit (owner lock on
        #78; ADR 0010 D4 "on an explicit table"). It is any table of this
        kind that this collection resolves through: ``root.symbol_tables``
        or ``root.footprint_tables``, and the project's tables
        (``project.symbol_table``, ``project.footprint_table``). *nickname* defaults to the
        library's name, as KiCad does: the ``.kicad_sym`` file stem or the
        ``.pretty`` directory name without its suffix. The URI takes the form
        that fits the table's scope (:func:`~kicad_primitives.tables.path_to_uri`):
        ``${KIPRJMOD}/...`` under the project directory of a project table;
        else the longest matching absolute path variable; else the absolute
        path. The library joins this collection if it has not. The table file
        changes only on its ``save()``.

        Raises:
            TypeError: *library* is not a library of this kind.
            ValueError: *table* is not a table of this kind in this model,
                or the nickname is empty or already in the table.
        """
        location, name = self._location_and_name(library)
        target = table
        tables = self._tables
        scope = tables.scope_of(target)
        if scope is None or target.library_type != self._library_type:
            raise ValueError(
                f"Not a {self._library_type} table of this model: {target.path}"
            )
        uri = path_to_uri(
            location,
            tables.path_variables,
            project_directory=(
                tables.project_directory if scope == "project" else None
            ),
        )
        self._cache(tables).setdefault(location.resolve(), library)
        return target.add_entry(name if nickname is None else nickname, uri)

    def nickname_of(self, library: L) -> str | None:
        """The nickname whose winning registration is *library*, else ``None``.

        ``None`` marks a library that joined by path and is not in a table.
        Pending table edits count, as for every lookup in the model.

        Raises:
            ValueError: *library* is not in this collection.
        """
        key = next((k for k, v in self._by_path.items() if v is library), None)
        if key is None:
            raise ValueError("Library is not in this collection")
        for nickname in self.nicknames:
            if self.entry(nickname).resolved_path == key:
                return nickname
        return None


class SymbolLibraries(_Libraries[SymbolLibrary]):
    """Symbol libraries reached through the model (ADR 0010 D4).

    A symbol library is one file, so its symbols are already parts of one
    level-0 model: :meth:`SymbolLibrary.symbol` returns the same object for
    a name, and :attr:`SymbolLibrary.is_modified` covers the library. This
    collection adds nothing to the library model.
    """

    _library_type: LibraryType = "symbol"

    def _cache(self, tables: _TableSet) -> dict[Path, SymbolLibrary]:
        return tables.symbol_cache

    def _load_model(self, path: Path) -> SymbolLibrary:
        return SymbolLibrary.load(path)

    def _location_and_name(self, library: SymbolLibrary) -> tuple[Path, str]:
        if not isinstance(library, SymbolLibrary):
            raise TypeError("A symbol table registers a SymbolLibrary")
        return library.path, library.path.stem


class FootprintLibraries(_Libraries["LoadedFootprintLibrary"]):
    """Footprint libraries reached through the model (ADR 0010 D4).

    Each library is a :class:`LoadedFootprintLibrary`: the level-0 table of
    contents plus one live footprint per file while the client works.
    """

    _library_type: LibraryType = "footprint"

    def _cache(self, tables: _TableSet) -> dict[Path, LoadedFootprintLibrary]:
        return tables.footprint_cache

    def _load_model(self, path: Path) -> LoadedFootprintLibrary:
        return LoadedFootprintLibrary.load(path)

    def _location_and_name(self, library: LoadedFootprintLibrary) -> tuple[Path, str]:
        if not isinstance(library, LoadedFootprintLibrary):
            raise TypeError("A footprint table registers a LoadedFootprintLibrary")
        return library.path, library.name

    @property
    def is_modified(self) -> bool:
        """Whether any live footprint of a loaded library has an edit mark."""
        return any(library.is_modified for library in self._by_path.values())


class LoadedFootprintLibrary:
    """A ``.pretty`` library as a level-1 model: contents plus live footprints.

    Level 1 (ADR 0010 D4). :attr:`contents` is the level-0
    :class:`~kicad_primitives.footprints.FootprintLibrary`. :meth:`footprint`
    keeps one live :class:`~kicad_primitives.footprints.Footprint` per file
    while a client works. :meth:`rename` of a live footprint is a pending
    edit, as in KiCad's footprint editor; :meth:`save` writes it. Make one
    with :meth:`load`, or reach it through :class:`FootprintLibraries`.
    """

    def __init__(self, contents: FootprintLibrary) -> None:
        if not isinstance(contents, FootprintLibrary):
            raise TypeError("contents must be a FootprintLibrary")
        self._contents = contents
        self._live: dict[str, Footprint] = {}
        self._renamed: dict[str, Path] = {}  # new name -> old file on disk

    @classmethod
    def load(cls, path: str | PathLike[str]) -> LoadedFootprintLibrary:
        """Load one ``.pretty`` directory as a level-1 library; no root needed.

        Raises:
            NotADirectoryError: *path* is not an existing directory.
        """
        return cls(FootprintLibrary.load(path))

    @property
    def contents(self) -> FootprintLibrary:
        """The level-0 table of contents of the directory."""
        return self._contents

    @property
    def path(self) -> Path:
        """The library directory."""
        return self._contents.path

    @property
    def name(self) -> str:
        """The directory name without its ``.pretty`` suffix."""
        return self._contents.name

    def _file(self, name: str) -> Path:
        if not isinstance(name, str) or not name or name != name.strip():
            raise ValueError(f"Invalid footprint name: {name!r}")
        if any(ch in name for ch in "/\\:\x00") or name in (".", ".."):
            raise ValueError(f"Invalid footprint name: {name!r}")
        return self.path / f"{name}.kicad_mod"

    def _current(self, name: str) -> Footprint | None:
        live = self._live.get(name)
        if live is not None and live.path != self._file(name):
            del self._live[name]  # saved as another file: it left this library
            self._renamed.pop(name, None)
            return None
        return live

    def _pending_old_names(self) -> set[str]:
        return {old.stem for old in self._renamed.values()}

    def footprint(self, name: str) -> Footprint:
        """The live footprint *name*: read on first use, the same object after.

        A footprint that a client saves as another file leaves the live set.
        The old name of a pending rename is not available until the save.

        Raises:
            KeyError: no ``<name>.kicad_mod``, or *name* is the old name of a
                pending rename.
            ValueError: *name* is not a valid footprint name.
        """
        live = self._current(name)
        if live is not None:
            return live
        if name in self._pending_old_names():
            raise KeyError(f"{name} (renamed; save the footprint first)")
        try:
            footprint = Footprint.load(self._file(name))
        except FileNotFoundError as exc:
            raise KeyError(name) from exc
        self._live[name] = footprint
        return footprint

    @property
    def footprints(self) -> tuple[Footprint, ...]:
        """The live footprints of this library, sorted by name."""
        names = [n for n in sorted(self._live) if self._current(n) is not None]
        return tuple(self._live[n] for n in names)

    @property
    def is_modified(self) -> bool:
        """Whether any live footprint of this library has an edit mark."""
        return any(f.is_modified for f in self.footprints)

    def rename(self, old_name: str, new_name: str) -> None:
        """Rename a footprint as KiCad's footprint editor does.

        A live footprint: a pending edit. The internal name and a Value
        equal to *old_name* change in memory, the edit mark is set, and no
        file changes until :meth:`save`. A footprint that is not live: the
        level-0 :meth:`FootprintLibrary.rename` (delete, then write) now.

        Raises:
            KeyError: no footprint *old_name*.
            FileExistsError: a different file or live footprint has *new_name*.
        """
        if old_name == new_name:
            return
        live = self._current(old_name)
        if live is None:
            if old_name in self._pending_old_names():
                raise KeyError(f"{old_name} (renamed; save the footprint first)")
            self._contents.rename(old_name, new_name)
            return
        destination = self._file(new_name)
        old_file = self._renamed.get(old_name, live.path)
        occupied = destination.exists() or destination.is_symlink()
        case_only = (
            destination.exists()
            and old_file.exists()
            and os.path.samefile(old_file, destination)
        )
        if new_name in self._live or (occupied and not case_only):
            raise FileExistsError(f"Footprint already exists: {destination}")
        live.rename(new_name)
        self._renamed.pop(old_name, None)
        del self._live[old_name]
        self._live[new_name] = live
        self._renamed[new_name] = old_file

    def save(self, name: str) -> None:
        """Save the live footprint *name*; finish a pending rename.

        A plain footprint: its bare ``save()``. A pending rename, as KiCad
        saves a renamed footprint: write the new file first, then delete the
        old one. For a case-only rename on a case-insensitive file system,
        where both names are one file, the old name is deleted first, then
        the new file is written; the content stays in the live model.

        Raises:
            KeyError: *name* is not a live footprint.
        """
        live = self._current(name)
        if live is None:
            raise KeyError(name)
        old_file = self._renamed.get(name)
        same = (
            old_file is not None
            and old_file.exists()
            and live.path.exists()
            and os.path.samefile(old_file, live.path)
        )
        if old_file is not None and same:
            old_file.unlink()
        live.save()
        if old_file is not None and not same and old_file.exists():
            old_file.unlink()
        self._renamed.pop(name, None)
        self._contents.refresh()

    def delete(self, name: str) -> None:
        """Delete the file of *name* now and drop its live footprint, if any.

        For a pending rename, the old file on disk is deleted. The dropped
        footprint stays a valid level-0 model.

        Raises:
            KeyError: no such footprint.
        """
        old_file = self._renamed.pop(name, None)
        if old_file is not None:
            self._live.pop(name, None)
            if old_file.exists():
                old_file.unlink()
            self._contents.refresh()
            return
        self._contents.delete(name)
        self._live.pop(name, None)


def _project_table_set(
    symbol_table: LibraryTable,
    footprint_table: LibraryTable,
    *,
    directory: Path,
    text_variables: Mapping[str, str],
) -> _TableSet:
    """A project's own table set: the project layer only (before an add).

    No settings variables, no environment, and no config directory: those
    are what a root holds (ADR 0010 D4). Relative URIs use the project
    directory.
    """
    tables = _TableSet(
        settings_variables={},
        config_home=None,
        environment={},
        base_directory=directory,
        root=False,
    )
    tables.bind_project(
        symbol_table,
        footprint_table,
        directory=directory,
        text_variables=text_variables,
    )
    return tables


def _table_set_of(table: LibraryTable) -> _TableSet:
    """The table set that *table* joined: a project's own set, or a root's."""
    return _JOINED[table]


class KiCad:
    """The level-1 root model: settings, global tables, and library collections.

    Make one with :meth:`begin` (joins loaded parts, loads no files) or
    :meth:`load` (finds and loads the parts, then calls :meth:`begin`).
    :meth:`add` joins one project, as KiCad has one active project; then the
    project tables go over the global tables. Two projects at once are two
    roots, each with one project.
    """

    def __init__(self, settings: Settings, tables: _TableSet, *, _key: object) -> None:
        if _key is not _BEGIN:
            raise TypeError("Use KiCad.begin(...) or KiCad.load()")
        self._settings = settings
        self._tables = tables
        self._symbols = SymbolLibraries(lambda: tables)
        self._footprints = FootprintLibraries(lambda: tables)
        self._project: Project | None = None

    @classmethod
    def begin(
        cls,
        settings: Settings,
        symbol_table: LibraryTable,
        footprint_table: LibraryTable,
        *,
        environment: Mapping[str, str] | None = None,
        base_directory: str | PathLike[str] | None = None,
    ) -> KiCad:
        """Join loaded parts into a root model; load no files.

        It loads no files. *settings* gives the path variables of
        ``kicad_common.json``; its directory is the config directory
        (``KICAD_CONFIG_HOME`` and the ``KICADn_*`` aliases). The two tables
        join as the global tables. *environment* is an environment map whose
        ``KICAD*`` keys override, as in KiCad; ``None`` reads the process
        environment once, here, and keeps it; ``{}`` means no environment
        variables (tests pass ``{}``). *base_directory* is the base for
        relative URIs; ``None`` reads the process working directory once,
        here, as KiCad uses it. Nested table files load on first use.

        Raises:
            TypeError: a part has the wrong type.
            ValueError: a table has the wrong library type, or is already
                joined to a root.
        """
        if not isinstance(settings, Settings):
            raise TypeError("settings must be a Settings model")
        for table, kind in ((symbol_table, "symbol"), (footprint_table, "footprint")):
            if not isinstance(table, LibraryTable):
                raise TypeError(f"{kind} table must be a LibraryTable")
            if table.library_type != kind:
                raise ValueError(f"Expected a {kind} table: {table.path}")
            if table in _JOINED:
                raise ValueError(f"Table is already joined to a model: {table.path}")
        base = Path.cwd() if base_directory is None else Path(base_directory).absolute()
        tables = _TableSet(
            settings_variables=settings.path_variables,
            config_home=settings.path.parent,
            environment=dict(os.environ if environment is None else environment),
            base_directory=base,
            root=True,
        )
        tables.join(symbol_table, "global")
        tables.join(footprint_table, "global")
        return cls(settings, tables, _key=_BEGIN)

    @classmethod
    def load(
        cls,
        config_home: str | PathLike[str] | None = None,
        version: str | None = None,
        *,
        kicad_cli: str | PathLike[str] | None = None,
        use_cache: bool = True,
    ) -> KiCad:
        """Find the config directory, load its three files, and call :meth:`begin`.

        *config_home* is an explicit config directory, which can be empty.
        Otherwise :func:`config_dir` chooses it with *version* and
        *kicad_cli*; that may run ``kicad-cli --version``. A missing
        ``kicad_common.json``, ``sym-lib-table``, or ``fp-lib-table`` gives an
        empty model. :meth:`begin` reads the process environment and the
        working directory.

        Raises:
            InvalidSettingsError: ``kicad_common.json`` is not valid.
            InvalidLibraryTableError: a table file is not valid, or holds the
                wrong kind of table.
            KicadVersionError: ``kicad-cli`` was found but reported no version.
        """
        directory = (
            config_dir(version, kicad_cli=kicad_cli, use_cache=use_cache)
            if config_home is None
            else Path(config_home).expanduser().resolve()
        )
        common = directory / "kicad_common.json"
        settings = Settings.load(common) if common.is_file() else Settings.empty(common)
        tables: dict[LibraryType, LibraryTable] = {}
        for kind, name in _TABLE_FILES.items():
            path = directory / name
            if path.exists() or path.is_symlink():
                table = LibraryTable.load(path)
                if table.library_type != kind:
                    raise InvalidLibraryTableError(f"Expected a {kind} table: {path}")
            else:
                table = LibraryTable.empty(path, kind)
            tables[kind] = table
        return cls.begin(settings, tables["symbol"], tables["footprint"])

    def add(self, project: Project) -> None:
        """Join *project* to this root; its tables then go over the global ones.

        The project's own table set moves into the root's set: the project
        tables join in project scope, ``KIPRJMOD`` is the project directory
        (it wins over an inherited value, as KiCad sets it), the project's
        ``text_variables`` join the root's variables, and relative URIs use
        the project directory. Libraries and nested tables that the project
        or the root already loaded stay the same objects. After the add,
        ``project.symbol_libraries`` and :attr:`symbol_libraries` resolve the
        same way and return the same library objects. It loads no files.

        A root holds one project, as KiCad has one active project. To work
        with two projects at once, use two roots.

        Raises:
            TypeError: *project* is not a ``Project``.
            ValueError: this root already holds a project; *project* is
                already in a root; or the project and the root loaded two
                objects for one table or library file. Nothing changes.
        """
        from .projects import Project

        if not isinstance(project, Project):
            raise TypeError("Expected a Project")
        if self._project is project:
            raise ValueError(f"Project is already in this root: {project.directory}")
        if self._project is not None:
            raise ValueError(
                f"This root already holds a project: {self._project.directory}"
            )
        current = _table_set_of(project.symbol_table)
        if current.is_root:
            raise ValueError(f"Project is already in a root: {project.directory}")
        self._tables.absorb(current)
        self._project = project

    def load_project(self, ref: str | PathLike[str]) -> Project:
        """Load the project that *ref* refers to, add it to this root, return it.

        The convenience of ``Project.load(ref)`` then :meth:`add`.

        Raises:
            InvalidProjectError: *ref* is not a usable project reference.
            ValueError: :meth:`add` refused the project.
        """
        from .projects import Project

        project = Project.load(ref)
        self.add(project)
        return project

    @property
    def project(self) -> Project | None:
        """The project that this root holds, or ``None`` before :meth:`add`."""
        return self._project

    @property
    def settings(self) -> Settings:
        """The ``kicad_common.json`` model."""
        return self._settings

    @property
    def config_dir(self) -> Path:
        """The config directory: the directory of the settings file."""
        return self._settings.path.parent

    @property
    def path_variables(self) -> Mapping[str, str]:
        """The read-only ``${VAR}`` map that resolves URIs in this root.

        After :meth:`add` it includes the project's ``text_variables`` and
        its ``KIPRJMOD``.
        """
        return self._tables.path_variables

    @property
    def base_directory(self) -> Path:
        """The base for relative URIs: the project directory after :meth:`add`."""
        return self._tables.base_directory

    def scope_of(self, table: LibraryTable) -> LibraryScope | None:
        """``"global"`` or ``"project"`` for a table joined to this root, else ``None``.

        Membership is a level-1 fact; a level-0 table does not know it.
        """
        return self._tables.scope_of(table)

    @property
    def symbol_table(self) -> LibraryTable:
        """The global ``sym-lib-table`` model."""
        return self._tables.primary("symbol", "global")

    @property
    def footprint_table(self) -> LibraryTable:
        """The global ``fp-lib-table`` model."""
        return self._tables.primary("footprint", "global")

    @property
    def symbol_tables(self) -> tuple[LibraryTable, ...]:
        """Every symbol table in include order: global, then the project's.

        Each primary table comes before the nested files it includes.
        """
        return self._tables.tables("symbol")

    @property
    def footprint_tables(self) -> tuple[LibraryTable, ...]:
        """Every footprint table in include order: global, then the project's.

        Each primary table comes before the nested files it includes.
        """
        return self._tables.tables("footprint")

    @property
    def symbol_libraries(self) -> SymbolLibraries:
        """The symbol libraries of this model: project over global after an add."""
        return self._symbols

    @property
    def footprint_libraries(self) -> FootprintLibraries:
        """The footprint libraries of this model: project over global after an add."""
        return self._footprints


_BEGIN = object()
