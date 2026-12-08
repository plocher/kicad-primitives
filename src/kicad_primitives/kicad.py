"""Level 1: what KiCad requires (ADR 0010 D4).

- :func:`kicad_version` and :func:`config_dir` combine the level-0 pieces of
  :mod:`kicad_primitives.settings` by KiCad's rules.
- :class:`KiCad` is the root model. :meth:`KiCad.begin` joins loaded parts
  and reads nothing; :meth:`KiCad.load` is the convenience built on it.
- :class:`SymbolLibraries` and :class:`FootprintLibraries` reach libraries
  through the model: by nickname on first use, or by path.
- :class:`LoadedFootprintLibrary` is a footprint library inside the model:
  the directory's table of contents plus one live footprint per file.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Mapping
from os import PathLike
from pathlib import Path
from typing import Generic, TypeVar

from . import _footprint_parse, _symbol_persist
from .footprints import Footprint, FootprintLibrary, _require_name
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
    LibraryTable,
    LibraryType,
    _merge_path_variables,
    _TableSet,
)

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


L = TypeVar("L", SymbolLibrary, "LoadedFootprintLibrary")


class _Libraries(Generic[L]):
    """Shared behavior of the level-1 library collections."""

    _library_type: LibraryType

    def __init__(self, tables: _TableSet) -> None:
        self._tables = tables
        self._by_path: dict[Path, L] = {}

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
        library = self._by_path.get(key)
        if library is None:
            library = self._load_model(key)
            self._by_path[key] = library
        return library

    @property
    def loaded(self) -> tuple[L, ...]:
        """The libraries that this collection has loaded, in load order."""
        return tuple(self._by_path.values())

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

    def _load_model(self, path: Path) -> SymbolLibrary:
        return SymbolLibrary.load(path)


class FootprintLibraries(_Libraries["LoadedFootprintLibrary"]):
    """Footprint libraries reached through the model (ADR 0010 D4).

    Each library is a :class:`LoadedFootprintLibrary`: the level-0 table of
    contents plus one live footprint per file while the client works.
    """

    _library_type: LibraryType = "footprint"

    def _load_model(self, path: Path) -> LoadedFootprintLibrary:
        return LoadedFootprintLibrary(FootprintLibrary.load(path))

    @property
    def is_modified(self) -> bool:
        """Whether any live footprint of a loaded library has an edit mark."""
        return any(library.is_modified for library in self._by_path.values())


class LoadedFootprintLibrary:
    """A ``.pretty`` library inside the model: contents plus live footprints.

    Level 1 (ADR 0010 D4). :attr:`contents` is the level-0
    :class:`~kicad_primitives.footprints.FootprintLibrary` (summaries,
    failures, refresh). :meth:`footprint` keeps one live
    :class:`~kicad_primitives.footprints.Footprint` per file, and
    :meth:`rename` and :meth:`delete` update the live footprints. Create and
    copy are level-0 sequences (``docs/footprint-libraries.md``). Reach one
    through :class:`FootprintLibraries`.
    """

    def __init__(self, contents: FootprintLibrary) -> None:
        self._contents = contents
        self._live: dict[str, Footprint] = {}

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
        return self.path / f"{_require_name(name)}.kicad_mod"

    def _current(self, name: str) -> Footprint | None:
        live = self._live.get(name)
        if live is not None and live.path != self._file(name):
            del self._live[name]  # saved as another file: it left this library
            return None
        return live

    def footprint(self, name: str) -> Footprint:
        """The live footprint *name*: read on first use, the same object after.

        A footprint that a client saves as another file leaves the live set;
        the next call reads this library's file again.

        Raises:
            KeyError: no ``<name>.kicad_mod`` in the directory.
            ValueError: *name* is not a valid footprint name.
        """
        live = self._current(name)
        if live is not None:
            return live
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

    def delete(self, name: str) -> None:
        """Delete the file of *name* now and drop its live footprint, if any.

        The dropped footprint stays a valid level-0 model; its ``save()``
        would write the file again.

        Raises:
            KeyError: no such file.
        """
        self._contents.delete(name)
        self._live.pop(name, None)

    def rename(self, old_name: str, new_name: str) -> None:
        """Rename one footprint now, as KiCad does: write new, fix names, delete old.

        The new file is the old file on disk, with *new_name* as its internal
        name and as its Value when the Value equalled *old_name*. The old
        file is deleted after the new one exists. A live footprint is rebound
        to the new path with the same rewrite in its pending content; its
        edit mark is unchanged. The rename does not compare the disk file
        with the file the live footprint read: call
        :meth:`Footprint.changed_on_disk` first when wanted.

        Raises:
            KeyError: no file for *old_name*.
            FileExistsError: a file for *new_name* exists.
        """
        source = self._file(old_name)
        destination = self._file(new_name)
        if old_name == new_name:
            return
        if not source.is_file():
            raise KeyError(old_name)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"Footprint already exists: {destination}")
        parsed = _footprint_parse.read_source(source.read_bytes())
        renamed = _footprint_parse.renamed_source(parsed, old_name, new_name).encode(
            "utf-8"
        )
        _symbol_persist.save_new_source(
            destination, renamed, mode=stat.S_IMODE(source.stat().st_mode)
        )
        source.unlink()
        self._contents.refresh()
        live = self._current(old_name)
        if live is not None:
            del self._live[old_name]
            live._rebind_renamed(destination, old_name, new_name, renamed)
            self._live[new_name] = live


class KiCad:
    """The level-1 root model: settings, global tables, and library collections.

    Make one with :meth:`begin` (joins loaded parts, reads nothing) or
    :meth:`load` (finds and loads the parts, then calls :meth:`begin`).
    Projects join the root in #93.
    """

    def __init__(self, settings: Settings, tables: _TableSet, *, _key: object) -> None:
        if _key is not _BEGIN:
            raise TypeError("Use KiCad.begin(...) or KiCad.load()")
        self._settings = settings
        self._tables = tables
        self._symbols = SymbolLibraries(tables)
        self._footprints = FootprintLibraries(tables)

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
        """Join loaded parts into a root model; read nothing.

        *settings* gives the path variables of ``kicad_common.json``; its
        directory is the config directory (``KICAD_CONFIG_HOME`` and the
        ``KICADn_*`` aliases). The two tables join as the global tables.
        *environment* is a process-environment map (its ``KICAD*`` keys
        override, as in KiCad); ``None`` means none. *base_directory* is the
        base for relative URIs (KiCad uses the working directory); with
        ``None`` a relative URI raises ``LibraryTablesError`` when it is
        resolved. Nested table files load on first use, not here.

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
            if table.scope is not None:
                raise ValueError(f"Table is already joined to a root: {table.path}")
        variables = _merge_path_variables(
            settings_variables=settings.path_variables,
            config_home=settings.path.parent,
            environment=dict(environment or {}),
        )
        base = None if base_directory is None else Path(base_directory).absolute()
        tables = _TableSet(path_variables=variables, base_directory=base)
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
        empty model. The process environment and the working directory are
        read here and passed to :meth:`begin`.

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
        return cls.begin(
            settings,
            tables["symbol"],
            tables["footprint"],
            environment=dict(os.environ),
            base_directory=Path.cwd(),
        )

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
        """The read-only ``${VAR}`` map that resolves URIs in this root."""
        return self._tables.path_variables

    @property
    def base_directory(self) -> Path | None:
        """The base for relative URIs, or ``None``."""
        return self._tables.base_directory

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
        """Every symbol table in include order: the primary, then nested files."""
        return self._tables.tables("symbol")

    @property
    def footprint_tables(self) -> tuple[LibraryTable, ...]:
        """Every footprint table in include order: the primary, then nested files."""
        return self._tables.tables("footprint")

    @property
    def symbol_libraries(self) -> SymbolLibraries:
        """The symbol libraries of this model."""
        return self._symbols

    @property
    def footprint_libraries(self) -> FootprintLibraries:
        """The footprint libraries of this model."""
        return self._footprints


_BEGIN = object()
