"""Inspect and edit KiCad footprint libraries; parsing and writing stay private.

A ``.pretty`` library is a directory of independent ``.kicad_mod`` files.
``FootprintLibrary`` is the directory: a cached table of contents with an
explicit ``refresh()``, immediate directory operations, and the footprints
reached through it. ``Footprint`` is one file: load, read, modify, and a bare
save; ``validate()`` and ``changed_on_disk()`` are separate calls (ADR 0010).
Every :meth:`FootprintLibrary.load` makes a new, independent model; there is
no close.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterable
from os import PathLike
from pathlib import Path

from . import __version__, _footprint_parse, _symbol_persist
from ._footprint_types import (
    AmbiguousFootprintAttributeError,
    FootprintAttribute,
    FootprintFailure,
    FootprintLibraryError,
    FootprintLifecycleError,
    FootprintSummary,
    InvalidFootprintError,
    Pad,
    PadDrill,
    UnsupportedOperationError,
    matches_filters,
)
from ._symbol_persist import Fingerprint

__all__ = [
    "AmbiguousFootprintAttributeError",
    "Footprint",
    "FootprintAttribute",
    "FootprintFailure",
    "FootprintLibrary",
    "FootprintLibraryError",
    "FootprintLifecycleError",
    "FootprintSummary",
    "InvalidFootprintError",
    "Pad",
    "PadDrill",
    "UnsupportedOperationError",
    "matches_filters",
]

_SUFFIX = ".kicad_mod"


def _require_name(name: str) -> str:
    if not isinstance(name, str):
        raise TypeError("Footprint name must be a string")
    if not name or name != name.strip():
        raise ValueError("Footprint name cannot be empty or padded with whitespace")
    if any(ch in name for ch in "/\\:\x00") or name in (".", ".."):
        raise ValueError(f"Invalid footprint name: {name!r}")
    name.encode("utf-8")
    return name


class Footprint:
    """One ``.kicad_mod`` file with explicit persistence.

    Reach an existing file through :meth:`FootprintLibrary.footprint`, or
    make a new one with :meth:`empty`.
    """

    def __init__(
        self,
        library: FootprintLibrary | None,
        path: Path,
        raw: bytes,
        info: os.stat_result | None,
    ) -> None:
        self._library = library
        self._path = path
        self._source = _footprint_parse.read_source(raw)
        # info None: no file was read (an empty model); save creates the file.
        self._fingerprint: Fingerprint | None = (
            None if info is None else Fingerprint.of(raw, info)
        )
        self._mode = 0o644 if info is None else stat.S_IMODE(info.st_mode)
        self._modified = False
        self._deleted = False

    @classmethod
    def empty(cls, path: str | PathLike[str]) -> Footprint:
        """Make a new minimal footprint model for *path* without disk access.

        The name is the file stem, as KiCad names a footprint. The content is
        the minimal footprint that :meth:`FootprintLibrary.create` writes: a
        Reference, a Value equal to the name, no pads, and no graphics.
        :meth:`save` creates the file. Until then, :meth:`changed_on_disk` is
        true only when a file appears at *path*.

        Raises:
            ValueError: *path* does not end with ``.kicad_mod``, or the stem
                is not a valid footprint name.
        """
        location = Path(path).expanduser().absolute()
        if location.suffix != _SUFFIX:
            raise ValueError(f"Footprint path must end with {_SUFFIX}: {location}")
        name = _require_name(location.stem)
        raw = _footprint_parse.new_footprint_source(name, generator_version=__version__)
        return cls(None, location, raw, None)

    def _check_live(self) -> None:
        if self._deleted:
            raise FootprintLifecycleError(f"Footprint was deleted: {self._path}")

    def _accept(self, updated: _footprint_parse.ParsedFootprint) -> None:
        if updated is self._source:
            return
        self._source = updated
        self._modified = True

    @property
    def path(self) -> Path:
        """The file this footprint was read from or last saved as."""
        return self._path

    @property
    def name(self) -> str:
        """Identity: the file stem, as KiCad names a loaded footprint."""
        return self._path.stem

    @property
    def is_modified(self) -> bool:
        """Edit mark: set by a real change, cleared by a successful save."""
        self._check_live()
        return self._modified

    @property
    def declared_name(self) -> str:
        """The name atom inside the file; KiCad replaces it with the stem on load."""
        self._check_live()
        return self._source.name

    @property
    def version(self) -> int:
        """The file's declared format version (0 for a legacy file without one)."""
        self._check_live()
        return self._source.version

    @property
    def description(self) -> str:
        """The ``(descr …)`` text, or an empty string."""
        self._check_live()
        return self._source.description

    @property
    def tags(self) -> str:
        """The ``(tags …)`` keyword text, or an empty string."""
        self._check_live()
        return self._source.tags

    @property
    def attributes(self) -> tuple[FootprintAttribute, ...]:
        """Current ``(property …)`` values in file order, including repeats."""
        self._check_live()
        return self._source.attributes

    @property
    def footprint_type(self) -> str:
        """``smd``, ``through_hole``, or ``unspecified``."""
        self._check_live()
        return self._source.footprint_type

    @property
    def flags(self) -> frozenset[str]:
        """Other ``(attr …)`` tokens, such as ``exclude_from_bom``."""
        self._check_live()
        return self._source.flags

    @property
    def pads(self) -> tuple[Pad, ...]:
        """Every ``(pad …)`` in file order, as immutable values."""
        self._check_live()
        return self._source.pads

    @property
    def pad_count(self) -> int:
        """Number of pad nodes, including NPTH and unnamed mechanical pads."""
        self._check_live()
        return len(self._source.pads)

    @property
    def unique_pad_count(self) -> int:
        """KiCad 10.0.1 ``GetUniquePadCount(DO_NOT_INCLUDE_NPTH)``; see ``unique_pad_count``."""
        self._check_live()
        return self.summary.unique_pad_count

    @property
    def summary(self) -> FootprintSummary:
        """An immutable row for the current in-memory content."""
        self._check_live()
        return self._source.summary(self._path)

    def attribute(self, name: str) -> FootprintAttribute:
        """Inspect one attribute; missing raises ``KeyError``, repeats raise."""
        self._check_live()
        return self._source.attribute(name)

    def matches_filters(
        self, patterns: Iterable[str], *, nickname: str | None = None
    ) -> bool:
        """Apply symbol ``ki_fp_filters`` patterns to this footprint's name."""
        self._check_live()
        return matches_filters(self.name, patterns, nickname=nickname)

    def to_bytes(self) -> bytes:
        """Preview the current source bytes, including untouched opaque content."""
        self._check_live()
        return self._source.document.render().encode("utf-8")

    def set_attribute(self, name: str, value: str) -> None:
        """Create, update, or exactly preserve one attribute in memory."""
        self._check_live()
        name = _footprint_parse.require_attribute_name(name)
        try:
            self._source.attribute(name)
        except KeyError:
            updated = _footprint_parse.insert_attribute(self._source, name, value)
        else:
            updated = _footprint_parse.replace_attribute(self._source, name, value)
        self._accept(updated)

    def add_attribute(self, name: str, value: str) -> None:
        """Create one new hidden attribute; an existing identity is refused."""
        self._check_live()
        self._accept(_footprint_parse.insert_attribute(self._source, name, value))

    def delete_attribute(self, name: str) -> None:
        """Delete one unambiguous attribute and its leading separator."""
        self._check_live()
        self._accept(_footprint_parse.delete_attribute(self._source, name))

    def validate(self, destination: str | PathLike[str] | None = None) -> None:
        """Check that the content can be written; run no KiCad.

        Raises ``UnsupportedOperationError`` for a format other than the
        write format or a destination that is a link or multiply linked
        file, ``InvalidFootprintError`` when the pending source does not
        parse back as one footprint, ``UnicodeEncodeError`` for content that
        cannot be encoded, ``PermissionError`` for a destination or directory
        without write permission, and other ``OSError`` subclasses for a
        missing or symlinked destination directory. It does not compare
        content with the file on disk; that is :meth:`changed_on_disk`.
        :meth:`save` does not call this; call it before a save when wanted.
        """
        self._check_live()
        _footprint_parse.require_writeable(self._source.version)
        output = self._source.document.render().encode("utf-8")
        _footprint_parse.read_source(output)
        target = self._path if destination is None else Path(destination).absolute()
        _check_destination(target)

    def changed_on_disk(self) -> bool:
        """Whether the file on disk changed since this footprint was loaded or saved.

        A ``stat()`` decides first; the file is hashed only when its size is
        equal and its stamp differs. A missing file counts as changed. This
        is a query: :meth:`save` does not call it.
        """
        self._check_live()
        return _symbol_persist.changed_on_disk(self._fingerprint, self._path)

    def save(self) -> None:
        """Write this footprint to its path; check nothing.

        Every call replaces the file whole with :meth:`to_bytes`: a
        same-directory temporary file renamed into place, so a failure leaves
        the original untouched and the edits in memory. An unchanged
        footprint writes the same bytes. The
        save runs no :meth:`validate` and does not compare the disk file
        with the file that was read (ADR 0010): use :meth:`changed_on_disk`
        and :meth:`validate` first when wanted. A deleted file is written
        again with its old mode. A link, a multiply linked file, or a file
        with no write permission bits is refused. KiCad writes no backup for
        a footprint, and neither does this.
        """
        self._check_live()
        output = self.to_bytes()
        written = _symbol_persist.write_source(
            self._path, output, mode=self._mode, label="Footprint"
        )
        self._fingerprint = Fingerprint.of(output, written)
        self._mode = stat.S_IMODE(written.st_mode)
        self._modified = False

    def save_as(self, path: str | PathLike[str]) -> None:
        """Write one new file and rebind this footprint to it only after success.

        As KiCad's Save As does, the written content carries the new stem as
        its internal name, and as its Value when the Value equalled the old
        stem. The destination must not exist; its parent must be an
        existing, writable, non-symlink directory. The original file is not
        changed. Save-as writes and rebinds, and nothing else: it makes no
        library membership decision (owner, #90; membership is level-1 work,
        #92). The footprint leaves the live set of the library it was reached
        through, so ``library.footprint(old_name)`` reads the unchanged
        original from disk again.
        """
        self._check_live()
        destination = Path(path).expanduser().absolute()
        if destination.suffix != _SUFFIX:
            raise ValueError(f"Destination must end with {_SUFFIX}: {destination}")
        _require_name(destination.stem)
        self.validate(destination)
        source = self._source
        if destination.stem != self.name:
            source = _footprint_parse.read_source(
                _footprint_parse.renamed_source(
                    source, self.name, destination.stem
                ).encode("utf-8")
            )
        output = source.document.render().encode("utf-8")
        written = _symbol_persist.save_new_source(destination, output, mode=self._mode)
        old = self._path
        self._source = source
        self._path = destination
        self._fingerprint = Fingerprint.of(output, written)
        self._modified = False
        if self._library is not None:
            self._library._released_path(self, old)
            self._library = None


def _check_destination(target: Path) -> None:
    """Refuse what ``save()``/``save_as()`` would refuse, without reading content."""
    for parent in (target.parent, *target.parent.parents):
        try:
            info = parent.lstat()
        except FileNotFoundError as exc:
            raise NotADirectoryError(
                f"Destination directory does not exist: {parent}"
            ) from exc
        if not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(
                f"Destination requires existing non-symlink directories: {parent}"
            )
    mode = stat.S_IMODE(target.parent.stat().st_mode)
    if not mode & 0o222 or not mode & 0o111 or not os.access(target.parent, os.W_OK):
        raise PermissionError(f"Destination directory is not writable: {target.parent}")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISDIR(info.st_mode):
        raise IsADirectoryError(f"Destination is not a file: {target}")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise UnsupportedOperationError(
            f"Save requires a regular, non-symlink, singly linked file: {target}"
        )
    if not stat.S_IMODE(info.st_mode) & 0o222:
        raise PermissionError(f"Footprint has no write permission bits: {target}")


class FootprintLibrary:
    """One ``.pretty`` directory: cached summaries, live footprints, directory operations.

    Construct through :meth:`load`; the constructor is private.
    """

    def __init__(self, path: Path, *, _via_load: bool = False) -> None:
        if not _via_load:
            raise TypeError("Use FootprintLibrary.load(path) to load a library")
        if not path.is_dir():
            raise NotADirectoryError(f"Footprint library is not a directory: {path}")
        self._path = path
        self._summaries: dict[str, FootprintSummary] = {}
        self._failures: dict[str, FootprintFailure] = {}
        self._stamps: dict[str, tuple[int, int, int]] = {}
        self._live: dict[str, Footprint] = {}
        self._scan()

    @classmethod
    def load(cls, path: str | PathLike[str]) -> FootprintLibrary:
        """Load one ``.pretty`` directory into a new, independent model.

        *path* is a filesystem path; no library table is consulted. The
        library binds to the resolved real path of the directory. Loading
        parses every ``.kicad_mod`` once into :attr:`summaries`. Every call
        returns a new object, so two loads of one directory are two models
        (ADR 0010); a model that a client drops loses its unsaved edits.

        Raises:
            NotADirectoryError: *path* is not an existing directory.
        """
        location = Path(path).expanduser().resolve()
        return cls(location, _via_load=True)

    def _file(self, name: str) -> Path:
        return self._path / f"{_require_name(name)}{_SUFFIX}"

    def _stamp(self, path: Path) -> tuple[int, int, int]:
        info = path.stat()
        return (info.st_size, info.st_mtime_ns, info.st_ino)

    def _load(self, path: Path) -> None:
        name = path.stem
        try:
            stamp = self._stamp(path)
            summary = _footprint_parse.read_source(path.read_bytes()).summary(path)
        except (OSError, FootprintLibraryError, UnsupportedOperationError) as exc:
            self._summaries.pop(name, None)
            self._stamps.pop(name, None)
            self._failures[name] = FootprintFailure(
                name, path, f"{type(exc).__name__}: {exc}"
            )
            return
        self._failures.pop(name, None)
        self._summaries[name] = summary
        self._stamps[name] = stamp

    def _scan(self) -> None:
        present: set[str] = set()
        for path in sorted(self._path.iterdir()):
            # A dangling link is listed, and reported, as KiCad lists it.
            if path.suffix != _SUFFIX or not (path.is_file() or path.is_symlink()):
                continue
            name = path.stem
            present.add(name)
            try:
                unchanged = self._stamps.get(name) == self._stamp(path)
            except OSError:
                unchanged = False
            if not unchanged:
                self._load(path)
        for name in set(self._summaries) | set(self._failures):
            if name not in present:
                self._summaries.pop(name, None)
                self._failures.pop(name, None)
                self._stamps.pop(name, None)

    def _forget(self, name: str) -> None:
        self._summaries.pop(name, None)
        self._failures.pop(name, None)
        self._stamps.pop(name, None)

    def _released_path(self, footprint: Footprint, path: Path) -> None:
        if self._live.get(path.stem) is footprint:
            del self._live[path.stem]

    @property
    def path(self) -> Path:
        """The library directory."""
        return self._path

    @property
    def name(self) -> str:
        """The directory name without its ``.pretty`` suffix."""
        return self._path.stem if self._path.suffix == ".pretty" else self._path.name

    @property
    def is_modified(self) -> bool:
        """Whether any footprint reached through this library carries an edit mark."""
        return any(f.is_modified for f in self._live.values())

    @property
    def summaries(self) -> tuple[FootprintSummary, ...]:
        """Cached rows, sorted by name, as of load or the last :meth:`refresh`."""
        return tuple(self._summaries[n] for n in sorted(self._summaries))

    @property
    def failures(self) -> tuple[FootprintFailure, ...]:
        """Files that did not read as footprints, sorted by name; the rest loaded."""
        return tuple(self._failures[n] for n in sorted(self._failures))

    @property
    def footprints(self) -> tuple[Footprint, ...]:
        """Live footprints reached through :meth:`footprint`, sorted by name."""
        return tuple(self._live[n] for n in sorted(self._live))

    def summary(self, name: str) -> FootprintSummary:
        """One cached row by name; ``KeyError`` when absent from the cache."""
        return self._summaries[name]

    def refresh(self) -> None:
        """Rescan the directory and re-parse files whose size, mtime, or inode changed.

        New files appear, deleted files disappear, changed files are read
        again. Live footprints are not touched; :meth:`Footprint.changed_on_disk`
        still compares each with the file it read or last wrote.
        """
        self._scan()

    def footprint(self, name: str) -> Footprint:
        """Read one live footprint from disk on first use; later calls return it.

        Inside one library model, a footprint reached twice is the same
        object (ADR 0010 D4). A new library load reads it again.
        """
        live = self._live.get(name)
        if live is not None:
            return live
        path = self._file(name)
        try:
            info = path.stat()  # Before the read, so the stamp is never newer.
            raw = path.read_bytes()
        except FileNotFoundError as exc:
            raise KeyError(name) from exc
        footprint = Footprint(self, path, raw, info)
        self._live[name] = footprint
        return footprint

    def _write_new(self, path: Path, raw: bytes, *, mode: int = 0o644) -> None:
        _symbol_persist.save_new_source(path, raw, mode=mode)
        self._load(path)

    def create(self, name: str) -> None:
        """Write a new minimal footprint file now; refuse an existing name."""
        path = self._file(name)
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Footprint already exists: {path}")
        self._write_new(
            path,
            _footprint_parse.new_footprint_source(name, generator_version=__version__),
        )

    def _copy_bytes(self, source_dir: Path, source_name: str, new_name: str) -> bytes:
        source = source_dir / f"{_require_name(source_name)}{_SUFFIX}"
        try:
            raw = source.read_bytes()
        except FileNotFoundError as exc:
            raise KeyError(source_name) from exc
        parsed = _footprint_parse.read_source(raw)
        return _footprint_parse.renamed_source(parsed, source_name, new_name).encode(
            "utf-8"
        )

    def copy(self, source_name: str, new_name: str) -> None:
        """Duplicate one file on disk now under a new name, as KiCad's duplicate does.

        The internal name becomes *new_name*; a Value equal to *source_name*
        follows it. Other bytes are preserved. The source is read from disk,
        not from a live footprint's pending edits.
        """
        destination = self._file(new_name)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"Footprint already exists: {destination}")
        raw = self._copy_bytes(self._path, source_name, new_name)
        self._write_new(destination, raw)

    def copy_from(
        self, other: FootprintLibrary, source_name: str, new_name: str
    ) -> None:
        """Copy one footprint file from another loaded library into this one, now."""
        if not isinstance(other, FootprintLibrary):
            raise TypeError("other must be a loaded FootprintLibrary")
        destination = self._file(new_name)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"Footprint already exists: {destination}")
        raw = self._copy_bytes(other._path, source_name, new_name)
        self._write_new(destination, raw)

    def delete(self, name: str) -> None:
        """Remove one file now; a live footprint for it becomes stale."""
        path = self._file(name)
        if not path.is_file():
            raise KeyError(name)
        path.unlink()
        live = self._live.pop(name, None)
        if live is not None:
            live._deleted = True
        self._forget(name)

    def rename(self, old_name: str, new_name: str) -> None:
        """Rename one footprint now, as KiCad does: write new, fix names, delete old.

        The new file carries *new_name* as its internal name, and its Value
        when the Value equalled *old_name*. The old file is deleted after
        the new one exists; if that delete fails, both files exist and
        ``refresh()`` lists both. A live footprint is rebound to the new path
        with the same substitution applied to its pending content; its edit
        mark is unchanged. The rename reads the file on disk and does not
        compare it with the file the live footprint read (ADR 0010): call
        :meth:`Footprint.changed_on_disk` first when wanted.
        """
        source = self._file(old_name)
        destination = self._file(new_name)
        if old_name == new_name:
            return
        if not source.is_file():
            raise KeyError(old_name)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"Footprint already exists: {destination}")
        raw = source.read_bytes()
        parsed = _footprint_parse.read_source(raw)
        renamed = _footprint_parse.renamed_source(parsed, old_name, new_name).encode(
            "utf-8"
        )
        self._write_new(destination, renamed, mode=stat.S_IMODE(source.stat().st_mode))
        source.unlink()
        self._forget(old_name)
        live = self._live.pop(old_name, None)
        if live is not None:
            pending = _footprint_parse.renamed_source(live._source, old_name, new_name)
            live._source = _footprint_parse.read_source(pending.encode("utf-8"))
            live._path = destination
            live._fingerprint = Fingerprint.of(renamed)
            self._live[new_name] = live
