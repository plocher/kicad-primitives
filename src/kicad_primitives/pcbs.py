"""Read KiCad boards; parsing and writing stay private.

Level 0 (ADR 0010 D3): :class:`Board` is one ``.kicad_pcb`` file. Load,
read, and a bare save; ``changed_on_disk()`` is a separate call. Every load
makes a new, independent model; there is no open, close, or ``on_close``.
The board has no edit operations yet (board geometry editing is deferred,
ADR 0006), so a save rewrites the bytes that were read.

DRC and the gerber and drill exports run KiCad as their stated job (ADR
0009). They need the project beside the board (design rules, text
variables, libraries), so they are operations of
:class:`~kicad_primitives.projects.Project`: ``project.drc()``,
``project.export_gerbers()``, and ``project.export_drill()``. Their result
types are defined here.
"""

from __future__ import annotations

import os
import stat
from os import PathLike
from pathlib import Path

from . import __version__, _board_parse, _symbol_persist
from ._board_types import (
    BoardExport,
    BoardExportError,
    BoardSide,
    DrcAcquisitionError,
    DrcIgnoredCheck,
    DrcItem,
    DrcPosition,
    DrcReport,
    DrcSnapshot,
    DrcViolation,
    InvalidBoardError,
    PlacedFootprint,
)
from ._footprint_types import (
    FootprintAttribute,
    Pad,
    PadDrill,
    UnsupportedOperationError,
)
from ._symbol_persist import Fingerprint
from ._title_block import TitleBlock

__all__ = [
    "Board",
    "BoardExport",
    "BoardExportError",
    "BoardSide",
    "DrcAcquisitionError",
    "DrcIgnoredCheck",
    "DrcItem",
    "DrcPosition",
    "DrcReport",
    "DrcSnapshot",
    "DrcViolation",
    "FootprintAttribute",
    "InvalidBoardError",
    "Pad",
    "PadDrill",
    "PlacedFootprint",
    "TitleBlock",
    "UnsupportedOperationError",
]

_SUFFIX = ".kicad_pcb"


def _board_path(path: str | PathLike[str]) -> Path:
    location = Path(path).expanduser().absolute()
    if location.suffix != _SUFFIX:
        raise ValueError(f"Board path must end with {_SUFFIX}: {location}")
    return location


class Board:
    """One ``.kicad_pcb`` file: placed footprints, pads, title block, and origins.

    Load an existing file with :meth:`load`, or make a new one with
    :meth:`empty`. The read surface is immutable data; the board has no
    edit operations yet.
    """

    def __init__(self, path: Path, raw: bytes, info: os.stat_result | None) -> None:
        self._path = path
        self._source = _board_parse.read_source(raw)
        # info None: no file was read (an empty model); save creates the file.
        self._fingerprint: Fingerprint | None = (
            None if info is None else Fingerprint.of(raw, info)
        )
        self._mode = 0o644 if info is None else stat.S_IMODE(info.st_mode)

    @classmethod
    def load(cls, path: str | PathLike[str]) -> Board:
        """Load one ``.kicad_pcb`` file into a new, independent model.

        Every call reads the file again and returns a new object (ADR 0010),
        so two loads of one file are two models. Older board formats are
        read when the facts are in the file; a format newer than KiCad 10.0.1
        (``20260206``) is refused.

        Raises:
            ValueError: *path* does not end with ``.kicad_pcb``.
            FileNotFoundError: the file does not exist.
            InvalidBoardError: the file is not one valid board.
            UnsupportedOperationError: the file has a future format.
        """
        location = _board_path(path)
        info = location.stat()  # Before the read, so the stamp is never newer.
        raw = location.read_bytes()
        return cls(location, raw, info)

    @classmethod
    def empty(cls, path: str | PathLike[str]) -> Board:
        """Make a new empty board model for *path* without disk access.

        The content is the empty KiCad 10 board that KiCad's save writes,
        with KiCad's default layers and setup, and no footprints. :meth:`save` creates the file. Until then,
        :meth:`changed_on_disk` is true only when a file appears at *path*.

        Raises:
            ValueError: *path* does not end with ``.kicad_pcb``.
        """
        raw = _board_parse.new_board_source(generator_version=__version__)
        return cls(_board_path(path), raw, None)

    @property
    def path(self) -> Path:
        """The file this board was read from or last saved as."""
        return self._path

    @property
    def version(self) -> int:
        """The file's declared format version, for example ``20260206``."""
        return self._source.version

    @property
    def generator(self) -> str:
        """The ``(generator …)`` text, or an empty string."""
        return self._source.generator

    @property
    def generator_version(self) -> str:
        """The ``(generator_version …)`` text, or an empty string."""
        return self._source.generator_version

    @property
    def title_block(self) -> TitleBlock:
        """The board's title block; empty values when the file has none."""
        return self._source.title_block

    @property
    def aux_origin(self) -> tuple[float, float] | None:
        """The drill and place file origin ``(x, y)`` in mm, or ``None`` when unset.

        KiCad treats an unset origin as ``(0, 0)``.
        """
        return self._source.aux_origin

    @property
    def grid_origin(self) -> tuple[float, float] | None:
        """The editor grid origin ``(x, y)`` in mm, or ``None`` when unset."""
        return self._source.grid_origin

    @property
    def footprints(self) -> tuple[PlacedFootprint, ...]:
        """Every placed footprint in file order, including those with no reference."""
        return self._source.footprints

    def to_bytes(self) -> bytes:
        """The current source bytes; with no edits, the bytes that were read."""
        return self._source.document.render().encode("utf-8")

    def changed_on_disk(self) -> bool:
        """Whether the file on disk changed since this board was loaded or saved.

        A ``stat()`` decides first; the file is hashed only when its size is
        equal and its stamp differs. A missing file counts as changed. This
        is a query: :meth:`save` does not call it.
        """
        return _symbol_persist.changed_on_disk(self._fingerprint, self._path)

    def save(self) -> None:
        """Write this board to its path; check nothing.

        Every call replaces the file whole with :meth:`to_bytes`: a
        same-directory temporary file renamed into place, so a failure leaves
        the original untouched. The board has no edit operations yet, so the
        save rewrites the same bytes. It does not compare the disk file with
        the file that was read (ADR 0010); call :meth:`changed_on_disk` first
        when wanted. A link, a multiply linked file, or a file with no write
        permission bits is refused. It writes no backup.
        """
        output = self.to_bytes()
        written = _symbol_persist.write_source(
            self._path, output, mode=self._mode, label="Board"
        )
        self._fingerprint = Fingerprint.of(output, written)
        self._mode = stat.S_IMODE(written.st_mode)

    def save_as(self, path: str | PathLike[str]) -> None:
        """Write one new file and rebind this board to it only after success.

        The destination must not exist; its parent must be an existing,
        writable, non-symlink directory. The original file is not changed.
        To copy a whole project with its board, use
        :meth:`Project.save_as <kicad_primitives.projects.Project.save_as>`.

        Raises:
            ValueError: *path* does not end with ``.kicad_pcb``.
            FileExistsError: the destination exists.
        """
        destination = _board_path(path)
        output = self.to_bytes()
        written = _symbol_persist.save_new_source(destination, output, mode=self._mode)
        self._path = destination
        self._fingerprint = Fingerprint.of(output, written)

    def _rebind(self, path: Path, raw: bytes, info: os.stat_result) -> None:
        """Point at a copy written by project save-as (level-1 use only)."""
        rebound = Board(path, raw, info)
        self._path = rebound._path
        self._source = rebound._source
        self._fingerprint = rebound._fingerprint
        self._mode = rebound._mode
