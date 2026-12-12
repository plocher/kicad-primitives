"""Inspect and edit explicit-path symbol libraries; parsing stays private."""

from __future__ import annotations

import os
import subprocess
import tempfile
from os import PathLike
from pathlib import Path

from . import __version__, _symbol_parse, _symbol_persist
from ._kicad_cli import KicadCliNotFoundError, resolve_kicad_cli
from ._symbol_live import (
    StaleSymbolError,
    Symbol,
    SymbolBody,
    SymbolPin,
    SymbolRectangle,
    SymbolText,
)
from ._symbol_types import (
    AmbiguousAttributeError,
    AmbiguousPinError,
    AmbiguousSymbolError,
    InheritanceError,
    InvalidLibraryError,
    RectangleDefinition,
    SymbolAttribute,
    SymbolDefinition,
    SymbolLibraryError,
    TextDefinition,
    UnsupportedOperationError,
)

__all__ = [
    "AmbiguousAttributeError",
    "AmbiguousPinError",
    "AmbiguousSymbolError",
    "InheritanceError",
    "InvalidLibraryError",
    "KicadCliNotFoundError",
    "RectangleDefinition",
    "StaleSymbolError",
    "Symbol",
    "SymbolAttribute",
    "SymbolBody",
    "SymbolDefinition",
    "SymbolLibrary",
    "SymbolLibraryError",
    "SymbolPin",
    "SymbolRectangle",
    "SymbolText",
    "TextDefinition",
    "UnsupportedOperationError",
]


class SymbolLibrary:
    """One source library with stable editable symbols and explicit persistence."""

    def __init__(
        self,
        path: Path,
        raw: bytes,
        info: os.stat_result | None = None,
        *,
        on_disk: bool = True,
    ) -> None:
        self._path = path
        self._source = _symbol_parse.read_source(raw)
        # None: no file was read; changed_on_disk() reports a file that appears.
        self._fingerprint: _symbol_persist.Fingerprint | None = (
            _symbol_persist.Fingerprint.of(raw, info) if on_disk else None
        )
        self._mode = 0o644 if info is None else info.st_mode & 0o7777
        self._modified = False
        self._symbols = tuple(Symbol(self, data) for data in self._source.symbols)

    def _accept_source(
        self,
        updated: _symbol_parse.ParsedLibrary,
        *,
        renamed: tuple[str, str] | None = None,
    ) -> None:
        if updated.document.source == self._source.document.source:
            return
        old = list(self._symbols)
        handles: list[Symbol] = []
        for data in updated.symbols:
            name = (
                renamed[0]
                if renamed is not None and data.name == renamed[1]
                else data.name
            )
            handle = next((s for s in old if s._data.name == name), None)
            if handle is None:
                handle = Symbol(self, data)
            else:
                old.remove(handle)
                handle._refresh(data)
            handles.append(handle)
        for handle in old:
            handle._alive = False
        self._source = updated
        self._symbols = tuple(handles)
        self._modified = True

    @property
    def path(self) -> Path:
        """The file this library was loaded from or last saved as."""
        return self._path

    @property
    def is_modified(self) -> bool:
        """Whether an edit changed this library since it was loaded or saved.

        Edits set the flag (ADR 0009); an edit back to the original content
        leaves it set. A successful save or save-as clears it.
        """
        return self._modified

    def changed_on_disk(self) -> bool:
        """Whether the file on disk changed since this library was opened or saved.

        A ``stat()`` decides first; the file is hashed only when its size is
        equal and its stamp differs. A missing file counts as changed. This
        is a query: :meth:`save` does not call it.
        """
        return _symbol_persist.changed_on_disk(self._fingerprint, self._path)

    def backup(self) -> Path:
        """Copy the library file as it is on disk now to KiCad's native ``Foo.bak``.

        KiCad replaces the suffix: ``Foo.kicad_sym`` backs up to ``Foo.bak``
        in the same directory. The copy holds the bytes on disk, not the
        in-memory edits. An existing ``Foo.bak`` is replaced atomically.
        Return the backup path. :meth:`save` does not call this.

        Raises:
            FileNotFoundError: the library file does not exist.
            UnsupportedOperationError: the backup would collide with the
                library, or an existing backup is a link or not a regular,
                singly linked file.
            PermissionError: the existing backup has no write permission bits.
        """
        return _symbol_persist.backup_source(self._path)

    def validate(self) -> None:
        """Check that the current content can be written; write nothing, run no KiCad.

        :meth:`save` does not call this; call it before a save when wanted.

        Raises:
            UnsupportedOperationError: the format is read-only.
            InvalidLibraryError: the current source is not a valid library.
        """
        if self.version != _symbol_parse.WRITE_VERSION:
            raise UnsupportedOperationError(f"Format {self.version} is read-only")
        _symbol_parse.read_source(self.to_bytes())

    @classmethod
    def load(cls, path: str | PathLike[str]) -> SymbolLibrary:
        """Load one ``.kicad_sym`` file into a new, independent model.

        *path* is a filesystem path; no library table is consulted. Every
        call reads the file again and returns a new object, so two loads of
        one file are two models (ADR 0010). Nothing is held between load and
        save: a model that a client drops loses its unsaved edits.

        Raises:
            FileNotFoundError: the file does not exist.
            InvalidLibraryError: the file is not a valid symbol library.
        """
        location = Path(path).expanduser().absolute()
        info = location.stat()  # Before the read, so the stamp is never newer.
        return cls(location, location.read_bytes(), info)

    @classmethod
    def empty(cls, path: str | PathLike[str]) -> SymbolLibrary:
        """Make an empty library model for *path* without reading or writing the disk.

        The library has no symbols and the write format. :meth:`save` creates
        the file. Until then, :meth:`changed_on_disk` is true only when a file
        appears at *path*.
        """
        location = Path(path).expanduser().absolute()
        return cls(
            location,
            _symbol_parse.new_library_source(generator_version=__version__),
            on_disk=False,
        )

    @property
    def version(self) -> int:
        """The file's declared format version, not its generator version."""
        return self._source.version

    @property
    def symbols(self) -> tuple[Symbol, ...]:
        """Declared definitions in file order; repeated names are not discarded."""
        return self._symbols

    def symbol(self, name: str) -> Symbol:
        """Select one live declared symbol; reject missing or ambiguous identity."""
        data = self._source.symbol(name)
        return self._symbols[self._source.symbols.index(data)]

    def resolve(self, name: str) -> SymbolDefinition:
        """Inspect effective inheritance, retaining declaration provenance."""
        return _symbol_parse.resolve(self._source, name)

    def to_bytes(self) -> bytes:
        """Preview current source bytes, including all opaque untouched content."""
        return self._source.document.render().encode("utf-8")

    def create_symbol(self, name: str, *, extends: str | None = None) -> None:
        """Insert a new empty top-level symbol in this library.

        The symbol is KiCad 10's new symbol (flags, the five mandatory
        attributes with empty values, ``embedded_fonts``), at the place KiCad's
        save puts it: by inheritance depth, then name. Other symbols do not move.
        Optional ``extends`` must name an existing symbol in the same library.
        Duplicate names and read-only formats fail without changing memory or disk.
        """
        self._accept_source(
            _symbol_parse.create_symbol(self._source, name, extends=extends)
        )

    def rename_symbol(self, old_name: str, new_name: str) -> None:
        """Rename one symbol, rewrite body names, and update in-library extends.

        The renamed symbol moves to the place KiCad's save puts it (inheritance
        depth, then name); other symbols do not move.

        Equal names are a no-op. Missing/duplicate targets and read-only formats
        fail without changing memory or disk.
        """
        updated = _symbol_parse.rename_symbol(self._source, old_name, new_name)
        self._accept_source(updated, renamed=(old_name, new_name))

    def delete_symbol(self, name: str) -> None:
        """Remove one top-level symbol from this library.

        Refuses when another symbol still extends it. Missing targets and
        read-only formats fail without changing memory or disk.
        """
        self._accept_source(_symbol_parse.delete_symbol(self._source, name))

    def copy_symbol(self, source_name: str, new_name: str) -> None:
        """Duplicate one symbol inside this library under a new name.

        Preserves attributes, bodies, and extends. For a second library use
        :meth:`copy_symbol_from`.
        """
        self._accept_source(
            _symbol_parse.copy_symbol(self._source, source_name, new_name)
        )

    def copy_symbol_from(
        self,
        source_library: SymbolLibrary,
        source_name: str,
        new_name: str,
    ) -> None:
        """Copy one symbol from another loaded library into this library.

        Inserts a renamed declared definition. ``extends`` is preserved and the
        parent must already exist in this library (copy parents first). Same
        library object delegates to :meth:`copy_symbol` rules. Missing targets,
        duplicates, and read-only formats fail without changing memory or disk.
        Callers locate libraries however they like (including
        :class:`~kicad_primitives.kicad.SymbolLibraries`); this method does not
        open tables itself.
        """
        if not isinstance(source_library, SymbolLibrary):
            raise TypeError("source_library must be a loaded SymbolLibrary")
        updated = _symbol_parse.copy_symbol_from(
            self._source,
            source_library._source,
            source_name,
            new_name,
        )
        self._accept_source(updated)

    def export_svgs(
        self,
        output_dir: str | PathLike[str],
        *,
        kicad_cli: str | PathLike[str] | None = None,
        symbol: str | None = None,
    ) -> Path:
        """Export the current library bytes to SVG via kicad-cli.

        Writes a temporary copy of ``to_bytes()`` so in-memory edits are visible
        without saving. Discovery follows ADR 0007. Raises
        ``KicadCliNotFoundError`` when discovery fails, and ``RuntimeError`` when
        the export process fails. This is an inspection hook, not a contact-sheet
        product UI.
        """
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        cli = resolve_kicad_cli(None if kicad_cli is None else Path(kicad_cli))
        with tempfile.TemporaryDirectory(prefix="kicad-primitives-svg-") as tmp:
            lib_path = Path(tmp) / self._path.name
            lib_path.write_bytes(self.to_bytes())
            command = [
                str(cli),
                "sym",
                "export",
                "svg",
                "--output",
                str(out),
                str(lib_path),
            ]
            if symbol is not None:
                command.extend(["--symbol", symbol])
            try:
                subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            except subprocess.CalledProcessError as exc:
                detail = (exc.stderr or exc.stdout or "").strip()
                raise RuntimeError(
                    f"kicad-cli svg export failed ({exc.returncode}): {detail}"
                ) from exc
        return out

    def save(self) -> None:
        """Write this library to its path; check nothing.

        Every call replaces the file whole and atomically with
        :meth:`to_bytes`, so a reader sees the old file or the new file. An
        unchanged library writes the same bytes; a deleted file comes back.
        The save runs no :meth:`validate`, makes no backup, and does not
        compare the disk file with the file that was read (ADR 0010): use
        :meth:`changed_on_disk`, :meth:`validate`, and :meth:`backup` first
        when wanted. A deleted file is written again with its old mode. A
        link, a multiply linked file, or a file with no write permission bits
        is refused. OS errors propagate; a failed save keeps the edits.
        """
        output = self.to_bytes()
        written = _symbol_persist.write_source(
            self._path, output, mode=self._mode, label="Library"
        )
        self._fingerprint = _symbol_persist.Fingerprint.of(output, written)
        self._mode = written.st_mode & 0o7777
        self._modified = False

    def save_as(self, path: str | PathLike[str]) -> None:
        """Write one new file and rebind only after success, leaving source intact.

        Refuse existing destinations, links, and unsafe/missing destination
        parents, and a read-only format. The source file is not compared with
        the file that was read; use :meth:`changed_on_disk` for that. A new
        destination has no prior-file backup.
        """
        if self.version != _symbol_parse.WRITE_VERSION:
            raise UnsupportedOperationError(f"Format {self.version} is read-only")
        destination = Path(path).expanduser().absolute()
        output = self.to_bytes()
        written = _symbol_persist.save_new_source(
            destination,
            output,
            mode=_symbol_persist.current_mode(self._path, self._mode),
        )
        self._path = destination
        self._fingerprint = _symbol_persist.Fingerprint.of(output, written)
        self._mode = written.st_mode & 0o7777
        self._modified = False
