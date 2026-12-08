"""Placeholders for KiCad file kinds that have no loader yet (ADR 0010 D3).

Every KiCad file kind has a loader or a placeholder. A placeholder has the
level-0 entry points ``load(path)`` and ``empty(path)``. Each raises
:class:`FileKindNotImplementedError` before it touches the disk, so a client
sees at once what is missing. When a real model lands, its class moves to the
module of its area (for example the board to the PCB area, #34).
"""

from __future__ import annotations

from os import PathLike
from typing import NoReturn

__all__ = [
    "Board",
    "DesignBlockLibraryTable",
    "DesignRules",
    "DrawingSheet",
    "FileKindNotImplementedError",
    "Jobset",
    "ProjectLocalSettings",
]


class FileKindNotImplementedError(NotImplementedError):
    """This KiCad file kind has no loader yet; nothing was read or written."""


class _Placeholder:
    """Shared entry points: each raises before any disk access."""

    _file_kind = ""

    @classmethod
    def _refuse(cls, operation: str) -> NoReturn:
        raise FileKindNotImplementedError(
            f"{cls.__name__}.{operation}: {cls._file_kind} files have no loader yet"
        )

    @classmethod
    def load(cls, path: str | PathLike[str]) -> NoReturn:
        """Not implemented: raise :class:`FileKindNotImplementedError`."""
        cls._refuse("load")

    @classmethod
    def empty(cls, path: str | PathLike[str]) -> NoReturn:
        """Not implemented: raise :class:`FileKindNotImplementedError`."""
        cls._refuse("empty")


class Board(_Placeholder):
    """Placeholder for one ``.kicad_pcb`` board file, until the PCB work (#34)."""

    _file_kind = ".kicad_pcb"


class DrawingSheet(_Placeholder):
    """Placeholder for one ``.kicad_wks`` drawing-sheet file."""

    _file_kind = ".kicad_wks"


class DesignRules(_Placeholder):
    """Placeholder for one ``.kicad_dru`` custom design-rules file."""

    _file_kind = ".kicad_dru"


class ProjectLocalSettings(_Placeholder):
    """Placeholder for one ``.kicad_prl`` project-local settings file."""

    _file_kind = ".kicad_prl"


class Jobset(_Placeholder):
    """Placeholder for one ``.kicad_jobset`` file."""

    _file_kind = ".kicad_jobset"


class DesignBlockLibraryTable(_Placeholder):
    """Placeholder for one ``design-block-lib-table`` file."""

    _file_kind = "design-block-lib-table"
