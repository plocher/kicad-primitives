"""KiCad projects: the level-0 project file and the level-1 project model.

:class:`ProjectFile` is the level-0 model of one ``.kicad_pro`` file (ADR
0010 D3). :class:`Project` is the level-1 model (ADR 0010 D4): it joins the
project file, the sheet files, the project library tables, and the board.
Schematic *content* is read through :meth:`Project.schematic`, which returns
the whole :class:`~kicad_primitives.schematics.Schematic` (ADR 0002
ownership, ADR 0011). The board is a level-0
:class:`~kicad_primitives.pcbs.Board` reached through :attr:`Project.board`;
DRC and the fab exports are project operations (#34).
"""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import replace
from os import PathLike
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, NoReturn

from . import locks
from ._not_implemented import OperationNotImplementedError
from ._snapshot_types import ProjectSnapshot, SnapshotDocument
from .kicad import (
    FootprintLibraries,
    SymbolLibraries,
    _project_table_set,
    _table_set_of,
    _TableSet,
)
from .locks import LockIdentity, LockInfo
from .tables import InvalidLibraryTableError, LibraryTable, LibraryType

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ._board_types import BoardExport, DrcReport
    from ._erc_types import ErcReport
    from ._svg_types import SchematicSvgExport
    from .netlist import Netlist
    from .pcbs import Board
    from .schematics import Schematic, SheetFile

__all__ = [
    "InvalidProjectError",
    "OperationNotImplementedError",
    "Project",
    "ProjectBackupError",
    "ProjectFile",
    "ProjectSnapshot",
    "SnapshotDocument",
]

_PROJECT_TABLES: tuple[tuple[LibraryType, str], ...] = (
    ("symbol", "sym-lib-table"),
    ("footprint", "fp-lib-table"),
)


class InvalidProjectError(ValueError):
    """The path is not a usable KiCad project or its settings cannot be read."""


class ProjectBackupError(OSError):
    """A project backup could not be written safely; no partial archive remains."""


class ProjectFile:
    """One ``.kicad_pro`` file: top-level sheets, text variables, and JSON data.

    A level-0 model (ADR 0010 D3). Make one with :meth:`load` or
    :meth:`empty`. It knows nothing about the sheet files, so it does not
    apply the ``<name>.kicad_sch`` rule; :class:`Project` does. It has no
    edit operations yet, and :meth:`save` and :meth:`save_as` raise
    :class:`OperationNotImplementedError`.
    """

    def __init__(self, path: Path, raw: bytes, data: dict[str, object]) -> None:
        self._path = path
        self._raw = raw
        self._data = data
        self._top_level_sheets = _top_level_sheets(data)
        self._text_variables = _coerce_text_variables(data.get("text_variables"))

    @classmethod
    def load(cls, path: str | PathLike[str]) -> ProjectFile:
        """Load one ``.kicad_pro`` file into a new, independent model.

        Every call reads the file again and returns a new object (ADR 0010).
        The sheet files that it names need not exist.

        Raises:
            FileNotFoundError: the file does not exist.
            InvalidProjectError: the file is not UTF-8 JSON with an object at
                the root, or ``schematic.top_level_sheets`` is not a list of
                rows that each have a non-empty ``filename``.
        """
        location = Path(path).expanduser().absolute()
        return cls._from_bytes(location, location.read_bytes())

    @classmethod
    def _from_bytes(cls, path: Path, raw: bytes) -> ProjectFile:
        """Parse *raw* as the content of *path*; the one ``.kicad_pro`` reader."""
        return cls(path, raw, _read_project_json(path, raw))

    @classmethod
    def empty(cls, path: str | PathLike[str]) -> ProjectFile:
        """Make an empty model for *path* without reading or writing the disk.

        It has no top-level sheets, no text variables, and empty data.
        """
        return cls(Path(path).expanduser().absolute(), b"{}\n", {})

    @property
    def path(self) -> Path:
        """The file this model was loaded from, or is for."""
        return self._path

    def save(self) -> NoReturn:
        """Not implemented: raise before any disk access.

        Raises:
            OperationNotImplementedError: always; nothing is written.
        """
        raise OperationNotImplementedError(
            f"ProjectFile.save is not implemented yet: {self._path}"
        )

    def save_as(self, path: str | PathLike[str]) -> NoReturn:
        """Not implemented: raise before any disk access.

        :meth:`Project.save_as` writes a copy of a whole project.

        Raises:
            OperationNotImplementedError: always; nothing is written.
        """
        raise OperationNotImplementedError(
            f"ProjectFile.save_as is not implemented yet: {path}"
        )

    @property
    def data(self) -> dict[str, object]:
        """A deep copy of the whole JSON object; changes to it change nothing."""
        return copy.deepcopy(self._data)

    @property
    def top_level_sheets(self) -> tuple[str, ...]:
        """``schematic.top_level_sheets`` file names in file order; empty when absent.

        Each name is relative to the project directory, as KiCad writes it.
        """
        return self._top_level_sheets

    @property
    def text_variables(self) -> Mapping[str, str]:
        """Read-only ``text_variables`` map; only string pairs are kept."""
        return self._text_variables


class Project:
    """A KiCad project as a level-1 model: an association of loaded files.

    The parts are the project file, the sheet files, the project symbol and
    footprint tables, and the board (ADR 0010 D4). Make one with
    :meth:`begin` (joins loaded parts, loads no files) or :meth:`load`
    (loads the parts, then calls :meth:`begin`). A project works alone and
    resolves only its own tables; after ``KiCad.add(project)`` its tables
    go over the root's global tables. A model has no close: a client that
    drops a project loses its unsaved edits. :meth:`open` and
    :meth:`close` are the project lock, and do nothing else (ADR 0010).
    """

    def __init__(
        self,
        project_file: ProjectFile,
        schematic: Schematic,
        roots: tuple[Path, ...],
        symbol_table: LibraryTable,
        footprint_table: LibraryTable,
        board: Board | None,
        *,
        _key: object,
    ) -> None:
        if _key is not _BEGIN:
            raise TypeError("Use Project.begin(...) or Project.load(ref)")
        self._directory = Path(os.path.normpath(project_file.path.parent))
        self._file = project_file
        self._schematic = schematic
        self._root_files = roots
        self._schematic_file = roots[0]
        self._board = board
        self._symbol_table = symbol_table
        self._footprint_table = footprint_table
        self._symbols = SymbolLibraries(lambda: _table_set_of(self._symbol_table))
        self._footprints = FootprintLibraries(
            lambda: _table_set_of(self._footprint_table)
        )

    @classmethod
    def begin(
        cls,
        project_file: ProjectFile,
        sheets: Iterable[SheetFile],
        symbol_table: LibraryTable,
        footprint_table: LibraryTable,
        *,
        board: Board | None = None,
    ) -> Project:
        """Join loaded parts into a project model; load no files.

        *project_file* is the ``.kicad_pro`` model; its directory is the
        project directory. *sheets* are the sheet files of the hierarchy,
        each once. The root sheet files come from the project file's
        ``top_level_sheets``, else ``<name>.kicad_sch``; every sheet file
        that the hierarchy reaches must be given, and every given one must
        be reached. *symbol_table* and *footprint_table* are the project's
        ``sym-lib-table`` and ``fp-lib-table`` models (an empty model when a
        file does not exist). *board* is the
        :class:`~kicad_primitives.pcbs.Board` model of ``<name>.kicad_pcb``
        in the project directory, or ``None`` for a project with no board.

        The project resolves only its own tables until a root adds it.

        Raises:
            TypeError: a part has the wrong type.
            InvalidProjectError: a root sheet file is not given.
            InvalidSchematicError: a sheet file that the hierarchy reaches is
                not given.
            UnsupportedSchematicOperationError: a cyclic hierarchy, or a
                ``Sheetfile`` with a variable.
            ValueError: a table of the wrong kind, or already in another
                model; two sheet files for one path; a sheet file that
                the hierarchy does not reach; or a board that is not
                ``<name>.kicad_pcb`` in the project directory.
        """
        from .pcbs import Board
        from .schematics import Schematic, SheetFile

        if not isinstance(project_file, ProjectFile):
            raise TypeError("project_file must be a ProjectFile model")
        for table, kind in ((symbol_table, "symbol"), (footprint_table, "footprint")):
            if not isinstance(table, LibraryTable):
                raise TypeError(f"{kind} table must be a LibraryTable")
            if table.library_type != kind:
                raise ValueError(f"Expected a {kind} table: {table.path}")
        if board is not None and not isinstance(board, Board):
            raise TypeError("board must be a Board model or None")
        directory = Path(os.path.normpath(project_file.path.parent))
        if board is not None:
            expected = directory / f"{project_file.path.stem}.kicad_pcb"
            if Path(os.path.normpath(board.path)) != expected:
                raise ValueError(f"The project board must be {expected}: {board.path}")
        given: dict[Path, SheetFile] = {}
        for sheet in sheets:
            if not isinstance(sheet, SheetFile):
                raise TypeError("sheets must be SheetFile models")
            key = Path(os.path.normpath(sheet.path))
            if given.setdefault(key, sheet) is not sheet:
                raise ValueError(f"Two sheet files for one path: {key}")
        roots = _root_paths(directory, project_file)
        for root in roots:
            if root not in given:
                raise InvalidProjectError(f"Missing root sheet file: {root}")
        schematic = Schematic(roots, given)
        reached = {id(sheet_file) for sheet_file in schematic.files}
        extra = [str(path) for path, sheet in given.items() if id(sheet) not in reached]
        if extra:
            raise ValueError(f"Sheet files outside the hierarchy: {', '.join(extra)}")
        # Join the tables last: a refused begin leaves them free.
        _project_table_set(
            symbol_table,
            footprint_table,
            directory=directory,
            text_variables=project_file.text_variables,
        )
        return cls(
            project_file,
            schematic,
            roots,
            symbol_table,
            footprint_table,
            board,
            _key=_BEGIN,
        )

    @classmethod
    def load(cls, ref: str | PathLike[str]) -> Project:
        """Load the project that *ref* refers to, then call :meth:`begin`.

        *ref* is a directory, or the path of any file in a directory. That
        directory must hold exactly one ``*.kicad_pro``: none means "not a
        KiCad project", several means "ambiguous" (ADR 0011 D2). The project
        name is the stem of that file. The root sheet files come from
        ``schematic.top_level_sheets``, else ``<name>.kicad_sch``, and must
        exist. Each sheet file of the hierarchy loads once, with each
        ``Sheetfile`` relative to its parent sheet file's directory. The
        project ``sym-lib-table`` and ``fp-lib-table`` load, or are empty
        models when absent. The board ``<name>.kicad_pcb`` is optional; when
        the file exists, it loads as a :class:`~kicad_primitives.pcbs.Board`.
        Every call makes a new, independent model.

        Raises:
            InvalidProjectError: no or several ``*.kicad_pro`` files, a missing
                root sheet file, or an invalid project file.
            InvalidSchematicError: a sheet file is missing or not valid. KiCad
                instead shows a missing child sheet as an empty sheet and
                reports an error.
            InvalidLibraryTableError: a project table is not valid.
            InvalidBoardError: the board file is not valid.
            UnsupportedOperationError: the board file has a future format.
        """
        from .pcbs import Board
        from .schematics import SheetFile

        location = Path(ref).expanduser().absolute()
        if location.is_dir():
            directory = location
        elif location.exists():
            directory = location.parent
        else:
            raise InvalidProjectError(f"Path does not exist: {location}")
        directory = directory.resolve()
        project_file = ProjectFile.load(_find_project_file(directory))
        roots = _root_paths(directory, project_file)
        for root in roots:
            if not root.is_file():
                raise InvalidProjectError(f"Missing root sheet file: {root}")
        sheets: dict[Path, SheetFile] = {}
        todo = list(reversed(roots))
        while todo:
            path = todo.pop()
            if path in sheets:
                continue
            sheets[path] = sheet_file = SheetFile.load(path)
            # A Sheetfile with a variable is refused by begin, not loaded.
            todo.extend(
                Path(os.path.normpath(path.parent / sheet.filename))
                for sheet in reversed(sheet_file.sheet_symbols)
                if "${" not in sheet.filename
            )
        tables: dict[LibraryType, LibraryTable] = {}
        for kind, name in _PROJECT_TABLES:
            path = directory / name
            if path.exists() or path.is_symlink():
                table = LibraryTable.load(path)
                if table.library_type != kind:
                    raise InvalidLibraryTableError(f"Expected a {kind} table: {path}")
            else:
                table = LibraryTable.empty(path, kind)
            tables[kind] = table
        pcb = directory / f"{project_file.path.stem}.kicad_pcb"
        board = Board.load(pcb) if pcb.is_file() else None
        return cls.begin(
            project_file,
            sheets.values(),
            tables["symbol"],
            tables["footprint"],
            board=board,
        )

    @property
    def is_modified(self) -> bool:
        """Whether the schematic, the document that :meth:`save` writes, has edits."""
        return self._schematic.is_modified

    def save(self) -> None:
        """Save the project's documents; today, the whole schematic.

        :meth:`Schematic.save <kicad_primitives.schematics.Schematic.save>`
        writes every sheet file. The save runs no KiCad, writes no backup,
        and checks no lock (ADR 0010). The project tables save themselves
        (``project.symbol_table.save()``), as the root's tables do.

        Raises:
            SchematicSaveError: some sheet files were not written; its
                ``results`` list what saved and what did not.
        """
        self._schematic.save()

    @property
    def backup_directory(self) -> Path:
        """KiCad's conventional backup location: ``<directory>/<name>-backups``.

        A constant naming convention, not a setting. Pass it to :meth:`backup`
        to use the project location.
        """
        return self._directory / f"{self.base_name}-backups"

    def backup(
        self,
        destination: str | PathLike[str],
        *,
        size_limit_bytes: int | None = None,
    ) -> Path:
        """Archive the project files as they are on disk now; return the ZIP path.

        The archive does not save first and does not include unsaved edits.
        Use it to archive the current state before changing anything. It
        holds every project-local KiCad file (project, schematic, PCB,
        settings, rules, drawing sheets, library tables, local libraries),
        skipping hidden entries and backup folders.

        The ZIP is ``<destination>/<name>-YYYY-MM-DD_HHMMSS.zip`` (KiCad's
        convention). A second backup in the same second gets a ``-001``
        suffix and never overwrites. *destination* is created when missing;
        its parent must exist. Use :attr:`backup_directory` for the project
        location.

        *size_limit_bytes* omitted means "do not prune". When given, the
        oldest archives of this project in *destination* are removed until
        the total size fits; the new archive is never removed. The method
        reads no settings and never decides on its own whether to run.

        Raises:
            ProjectBackupError: unsafe destination, member, or archive.
            PermissionError: unreadable members or unwritable destination.
        """
        if size_limit_bytes is not None and (
            isinstance(size_limit_bytes, bool)
            or not isinstance(size_limit_bytes, int)
            or size_limit_bytes <= 0
        ):
            raise ValueError("size_limit_bytes must be a positive integer or None")
        from ._project_backup import backup

        return backup(self, Path(destination).expanduser().absolute(), size_limit_bytes)

    def erc(self, *, kicad_cli: str | PathLike[str] | None = None) -> ErcReport:
        """Check the full pending hierarchy without saving or clearing changes.

        Return typed per-sheet findings with original-path snapshot provenance.
        Acquisition failures are exceptions, not synthetic findings. Locked
        and read-only originals remain checkable. The library context is the
        model's: the project tables, and the root's global tables and path
        variables after ``KiCad.add``. Relative library URIs use this
        project's directory, which is also the native CWD.
        """
        from ._erc import acquire_erc

        return acquire_erc(self, kicad_cli=kicad_cli)

    def netlist(self, *, kicad_cli: str | PathLike[str] | None = None) -> Netlist:
        """Obtain a netlist of the full pending hierarchy without saving.

        Stage the captured ``.kicad_pro`` and every hierarchy document's
        pending ``to_bytes()`` content, as :meth:`erc` does. Do not save
        source or clear pending changes. The returned
        :class:`~kicad_primitives.netlist.Netlist` carries ``provenance``
        with the project and checked-content hashes. Acquisition failures
        raise ``KicadCliNotFoundError``, ``NetlistExportError``, or
        ``NetlistParseError``. See ``docs/netlist.md``.
        """
        from ._pending_snapshot import capture_pending, staged_hierarchy
        from .netlist import _obtain_netlist

        pending = capture_pending(self, operation="Netlist obtain")
        with staged_hierarchy(
            self, pending.content, prefix="kicad-primitives-netlist-"
        ) as stage:
            # Like ERC, the original project directory is the backend CWD.
            exchange = _obtain_netlist(
                stage / pending.root.relative_to(self._directory),
                kicad_cli=kicad_cli,
                cwd=self._directory,
            )
        return replace(exchange, provenance=pending.snapshot)

    def export_svgs(
        self,
        output_dir: str | PathLike[str],
        *,
        kicad_cli: str | PathLike[str] | None = None,
    ) -> SchematicSvgExport:
        """Write SVGs of the full pending hierarchy into a new directory.

        Use the same pending snapshot as :meth:`erc` and :meth:`netlist`. Do
        not save source or clear pending changes. *output_dir* must not
        exist, even as a symlink; its existing parents must be non-symlink,
        writable directories. Return each produced file with its proved
        sheet mapping and snapshot provenance. See ``docs/schematics.md``.

        Raises:
            FileExistsError: *output_dir* exists (including a symlink).
            FileNotFoundError: a parent of *output_dir* is missing.
            PermissionError: the parent directory is not writable.
            UnsupportedSchematicOperationError: a symlinked parent, or an
                unsupported hierarchy or project/root basename layout.
            SchematicConflictError: a hierarchy sheet is missing.
            KicadCliNotFoundError: ``kicad-cli`` discovery failed.
            SchematicSvgError: two sheets map to one page name, the backend
                fails or exceeds its 120 s timeout, produces no SVG, or omits a
                proved sheet. The output directory is not created.
        """
        from ._schematic_svg import export_schematic_svgs

        return export_schematic_svgs(self, output_dir, kicad_cli=kicad_cli)

    def drc(
        self,
        *,
        schematic_parity: bool = False,
        refill_zones: bool = False,
        kicad_cli: str | PathLike[str] | None = None,
    ) -> DrcReport:
        """Run KiCad's DRC on the board model; save nothing.

        Stage the board's ``to_bytes()`` beside the captured ``.kicad_pro``,
        the ``<name>.kicad_dru`` from disk when present, and the model's
        library tables (as :meth:`erc` does). With *schematic_parity*, also
        stage the pending schematic hierarchy and ask KiCad for parity
        findings. With *refill_zones*, KiCad refills zones in its staged
        copy first. Return typed findings with snapshot provenance; a
        nonzero exit or a malformed report is an exception, never a
        finding. See ``docs/pcbs.md``.

        Raises:
            InvalidProjectError: the project has no board.
            KicadCliNotFoundError: ``kicad-cli`` discovery failed.
            DrcAcquisitionError: the library context cannot be staged, or
                the backend fails, times out after 120 s, or writes no
                valid DRC report.
        """
        from ._board_drc import acquire_drc

        return acquire_drc(
            self,
            schematic_parity=schematic_parity,
            refill_zones=refill_zones,
            kicad_cli=kicad_cli,
        )

    def export_gerbers(
        self,
        output_dir: str | PathLike[str],
        *,
        layers: Sequence[str] | None = None,
        protel_extensions: bool = True,
        kicad_cli: str | PathLike[str] | None = None,
    ) -> BoardExport:
        """Write gerbers of the board model into a new directory; save nothing.

        *layers* is a list of KiCad layer names (``F.Cu``, ``Edge.Cuts``,
        ...); ``None`` is KiCad's default layer set. *protel_extensions*
        ``False`` gives every file the ``.gbr`` extension. *output_dir*
        follows the :meth:`export_svgs` rule: it must not exist, and its
        parents must exist. See ``docs/pcbs.md``.

        Raises:
            ValueError: an empty or invalid *layers* list.
            FileExistsError: *output_dir* exists.
            FileNotFoundError: a parent of *output_dir* is missing.
            InvalidProjectError: the project has no board.
            KicadCliNotFoundError: ``kicad-cli`` discovery failed.
            BoardExportError: the backend fails, times out after 120 s, or
                writes no file. The output directory is not created.
        """
        from ._board_export import export_board, gerber_options

        options = gerber_options(layers, protel_extensions)
        return export_board(
            self, output_dir, kind="gerbers", options=options, kicad_cli=kicad_cli
        )

    def export_drill(
        self,
        output_dir: str | PathLike[str],
        *,
        separate_plated: bool = False,
        map_format: str | None = None,
        kicad_cli: str | PathLike[str] | None = None,
    ) -> BoardExport:
        """Write Excellon drill files of the board model into a new directory.

        *separate_plated* writes separate PTH and NPTH files. *map_format*
        (``pdf``, ``gerberx2``, ``ps``, ``dxf``, or ``svg``) also writes a
        drill map. The output rules and errors are those of
        :meth:`export_gerbers`. See ``docs/pcbs.md``.
        """
        from ._board_export import drill_options, export_board

        options = drill_options(separate_plated, map_format)
        return export_board(
            self, output_dir, kind="drill", options=options, kicad_cli=kicad_cli
        )

    def save_as(self, new_path: str | PathLike[str], new_project_name: str) -> None:
        """Write the project to a new directory and name, then rebind to it.

        Write every owned document with its current unsaved content: the
        sheet files, and the project tables and the loaded project-local
        nested tables (with local references rewritten). Copy from disk,
        with the same relative layout, the project-local files that the
        project refers to (see ``docs/projects.md``), rewriting local
        references and this project's identity (including
        its instance ``(project ...)`` entries). External references stay
        external and are not copied; a URI with a path variable that the
        model does not define is external. Owned documents and the board
        are written from the model with no changed-on-disk check; call
        ``changed_on_disk()`` first when you want it. After success the
        project, its sheet files, and its library context point at the
        copy: the project tables are new models of the copied tables, and
        ``KIPRJMOD`` is the new directory, also in a root. The original
        directory stays untouched.

        Refuse an existing or overlapping destination and the documented
        unsupported layouts. The save-as runs no KiCad, writes no backup, and
        checks no lock (ADR 0011 D8). A failure can leave an incomplete
        destination, never a rebind.
        """
        from ._project_relocate import save_as

        save_as(self, new_path, new_project_name)

    @property
    def directory(self) -> Path:
        """Absolute project directory that holds the ``.kicad_pro`` file."""
        return self._directory

    @property
    def project_file(self) -> Path:
        """Absolute path of the ``.kicad_pro`` file."""
        return self._file.path

    @property
    def schematic_file(self) -> Path:
        """The first root sheet file."""
        return self._schematic_file

    @property
    def root_sheet_files(self) -> tuple[Path, ...]:
        """Root sheet files of the top-level sheets, in project order."""
        return self._root_files

    @property
    def pcb_file(self) -> Path | None:
        """The board ``<name>.kicad_pcb`` when the project has one, else ``None``."""
        return None if self._board is None else self._board.path

    @property
    def board(self) -> Board | None:
        """The project's :class:`~kicad_primitives.pcbs.Board`, joined in begin, or ``None``."""
        return self._board

    @property
    def base_name(self) -> str:
        """Stem of the project file (KiCad's usual shared basename)."""
        return self._file.path.stem

    @property
    def text_variables(self) -> Mapping[str, str]:
        """Read-only ``text_variables`` map from the project file."""
        return self._file.text_variables

    @property
    def symbol_table(self) -> LibraryTable:
        """The project ``sym-lib-table`` model (an empty model when absent)."""
        return self._symbol_table

    @property
    def footprint_table(self) -> LibraryTable:
        """The project ``fp-lib-table`` model (an empty model when absent)."""
        return self._footprint_table

    @property
    def symbol_tables(self) -> tuple[LibraryTable, ...]:
        """Every symbol table this project resolves through, in include order.

        Before ``KiCad.add(project)``: the project table and the nested files
        it includes. After it: the same as ``root.symbol_tables`` (global
        first). Nested table files load on first use.
        """
        return self._library_tables().tables("symbol")

    @property
    def footprint_tables(self) -> tuple[LibraryTable, ...]:
        """Every footprint table this project resolves through; see :attr:`symbol_tables`."""
        return self._library_tables().tables("footprint")

    @property
    def symbol_libraries(self) -> SymbolLibraries:
        """The symbol libraries of this project.

        Before ``KiCad.add(project)``: the project table only, with the
        project's ``text_variables`` and ``KIPRJMOD``. After it: the project
        table over the root's global tables, the same as
        ``root.symbol_libraries``, with the same library objects.
        """
        return self._symbols

    @property
    def footprint_libraries(self) -> FootprintLibraries:
        """The footprint libraries of this project; see :attr:`symbol_libraries`."""
        return self._footprints

    @property
    def lock_file(self) -> Path:
        """KiCad's project lock path: ``~<name>.kicad_pro.lck``."""
        return locks.lock_file(self.project_file)

    @property
    def lock_targets(self) -> tuple[Path, ...]:
        """The files that the project lock covers: exactly KiCad 10.0.7's set.

        The ``.kicad_pro``, the root schematic that KiCad's editor opens
        (``<name>.kicad_sch`` in the project directory, also when
        ``top_level_sheets`` names other files), and the ``.kicad_pcb`` when
        the project has a board. Child sheet files are not covered.
        """
        targets = [self.project_file, self._directory / f"{self.base_name}.kicad_sch"]
        if self.pcb_file is not None:
            targets.append(self.pcb_file)
        return tuple(targets)

    def lock_status(self) -> dict[Path, LockInfo | None]:
        """Report the lock on each file in :attr:`lock_targets`.

        A query: each value is the holder record of
        :func:`kicad_primitives.locks.lock_status`, or ``None`` when that
        file has no lock. No package write consults it (ADR 0010).
        """
        return {path: locks.lock_status(path) for path in self.lock_targets}

    def open(self, *, identity: LockIdentity | None = None) -> None:
        """Take the project lock: every file in :attr:`lock_targets`.

        Built from :func:`kicad_primitives.locks.open`; it does nothing else
        (no load, no save). All or nothing: when one lock is held by another
        holder, it releases the locks that this call took and raises. A lock
        that this identity held before the call stays. In a read-only
        project directory it succeeds with no locks, as KiCad does; saves
        there fail on their own.

        Raises:
            LockHeldError: a covered file is locked by another holder; its
                ``info`` names the file and the holder.
            OSError: a lock file cannot be made.
        """
        who = identity if identity is not None else LockIdentity.default()
        taken: list[Path] = []
        try:
            for path in self.lock_targets:
                before = locks.lock_status(path)
                locks.open(path, identity=who)
                if before is None or before.token != who.token:
                    taken.append(path)
        except BaseException:
            for path in reversed(taken):
                locks.close(path, identity=who)
            raise

    def close(self, *, identity: LockIdentity | None = None) -> None:
        """Release the project lock; do nothing else.

        Each file in :attr:`lock_targets` loses its lock when the lock is
        *identity*'s (default ``LockIdentity.default()``). Another holder's
        lock stays. A project that is not open is no error.
        """
        for path in self.lock_targets:
            locks.close(path, identity=identity)

    def _library_tables(self) -> _TableSet:
        """The table set this project resolves through: its own, or its root's."""
        return _table_set_of(self._symbol_table)

    def _rebind_tables(
        self, symbol_table: LibraryTable, footprint_table: LibraryTable
    ) -> None:
        """Make new table models the project layer, after a save-as rebind."""
        self._library_tables().bind_project(
            symbol_table,
            footprint_table,
            directory=self._directory,
            text_variables=self._file.text_variables,
        )
        self._symbol_table = symbol_table
        self._footprint_table = footprint_table

    def schematic(self) -> Schematic:
        """Return the project's whole schematic: every sheet tree, joined in begin."""
        return self._schematic


_BEGIN = object()


def _find_project_file(directory: Path) -> Path:
    """Apply the jBOM rule: the directory holds exactly one ``*.kicad_pro``."""
    candidates = sorted(
        path for path in directory.glob("*.kicad_pro") if path.is_file()
    )
    if not candidates:
        raise InvalidProjectError(
            f"Not a KiCad project: no *.kicad_pro file in {directory}"
        )
    if len(candidates) > 1:
        names = ", ".join(path.name for path in candidates)
        raise InvalidProjectError(
            f"Ambiguous KiCad project: several *.kicad_pro files in {directory}: {names}"
        )
    return candidates[0]


def _companion(directory: Path, name: str, suffix: str) -> Path | None:
    """Return KiCad's ``<name><suffix>`` companion when it is a file."""
    path = directory / f"{name}{suffix}"
    return path if path.is_file() else None


def _read_project_json(project_file: Path, raw: bytes) -> dict[str, object]:
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise InvalidProjectError(
            f"Failed to parse project file as JSON: {project_file}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise InvalidProjectError(f"Project file is not a JSON object: {project_file}")
    return payload


def _top_level_sheets(payload: Mapping[str, object]) -> tuple[str, ...]:
    """File names of ``schematic.top_level_sheets``; empty when absent or ``[]``."""
    schematic = payload.get("schematic")
    rows = schematic.get("top_level_sheets") if isinstance(schematic, dict) else None
    if rows is None or rows == []:
        return ()
    if isinstance(rows, list) and all(
        isinstance(row, dict)
        and isinstance(row.get("filename"), str)
        and row["filename"]
        for row in rows
    ):
        return tuple(row["filename"] for row in rows)
    raise InvalidProjectError("Invalid schematic.top_level_sheets in project file")


def _root_paths(directory: Path, project_file: ProjectFile) -> tuple[Path, ...]:
    """Root sheet paths from ``top_level_sheets``, else ``<name>.kicad_sch``.

    KiCad's project rule; a path only, so the caller decides how to check it.
    """
    names = project_file.top_level_sheets or (f"{project_file.path.stem}.kicad_sch",)
    return tuple(
        dict.fromkeys(Path(os.path.normpath(directory / name)) for name in names)
    )


def _coerce_text_variables(raw: object) -> Mapping[str, str]:
    if not isinstance(raw, dict):
        return MappingProxyType({})
    coerced: dict[str, str] = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, str):
            coerced[key] = value
    return MappingProxyType(coerced)
