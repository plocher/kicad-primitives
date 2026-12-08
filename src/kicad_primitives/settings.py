"""Find the KiCad configuration directory and load ``kicad_common.json``.

Level-0 building blocks (ADR 0010 D3): :func:`find_config_dir` is its own
call, and :class:`Settings` is the model of one ``kicad_common.json`` file.
Settings are plain data. This module reads no library table and no project.
"""

from __future__ import annotations

import copy
import json
import os
import platform
from collections.abc import Mapping
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from types import MappingProxyType
from typing import NoReturn

from ._not_implemented import OperationNotImplementedError

__all__ = [
    "AutoBackup",
    "InvalidSettingsError",
    "OperationNotImplementedError",
    "Settings",
    "find_config_dir",
]

_VERSIONS = ("10.0", "9.0", "8.0")
_TABLE_FILES = ("sym-lib-table", "fp-lib-table")


class InvalidSettingsError(ValueError):
    """A ``kicad_common.json`` file is not UTF-8 JSON with one object at the root."""


def find_config_dir() -> Path:
    """Return the KiCad configuration directory; read no file and create nothing.

    ``KICAD_CONFIG_HOME`` from the process environment wins, as in KiCad.
    Otherwise the first platform candidate (``10.0``, ``9.0``, ``8.0``, then
    the unversioned directory) that holds a ``sym-lib-table`` or
    ``fp-lib-table`` wins. Otherwise the result is the ``10.0`` candidate,
    even when it does not exist. A test or a converter that must not depend
    on the machine passes its own directory instead of calling this.
    """
    configured = os.environ.get("KICAD_CONFIG_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    candidates = _config_dir_candidates()
    for candidate in candidates:
        if any((candidate / name).is_file() for name in _TABLE_FILES):
            return candidate.resolve()
    return candidates[0].resolve()


def _config_dir_candidates() -> list[Path]:
    """Platform configuration directories, newest version first."""
    system = platform.system()
    if system == "Darwin":
        base: Path | None = Path.home() / "Library" / "Preferences" / "kicad"
    elif system == "Windows":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) / "kicad" if appdata else None
    else:
        base = Path.home() / ".config" / "kicad"
    if base is None:
        return [Path.home() / ".config" / "kicad" / _VERSIONS[0]]
    return [*(base / version for version in _VERSIONS), base]


@dataclass(frozen=True)
class AutoBackup:
    """The ``auto_backup`` values of ``kicad_common.json``, as the file holds them.

    Each field is ``None`` when its key is absent. The values are not
    translated: ``format`` is KiCad's integer (0 incremental, 1 ZIP) and
    ``location`` is KiCad's integer (0 project directory, 1 user directory).
    """

    enabled: bool | None = None
    format: int | None = None
    location: int | None = None
    limit_total_size: int | None = None


class Settings:
    """One ``kicad_common.json`` file: path variables and plain settings data.

    Make one with :meth:`load` or :meth:`empty`. It has no edit operations
    yet, and :meth:`save` and :meth:`save_as` raise
    :class:`OperationNotImplementedError`.
    """

    def __init__(self, path: Path, data: dict[str, object]) -> None:
        self._path = path
        self._data = data

    @classmethod
    def load(cls, path: str | PathLike[str]) -> Settings:
        """Load one ``kicad_common.json`` file into a new, independent model.

        Every call reads the file again and returns a new object (ADR 0010).

        Raises:
            FileNotFoundError: the file does not exist.
            InvalidSettingsError: the file is not UTF-8 JSON with an object
                at the root.
        """
        location = Path(path).expanduser().absolute()
        raw = location.read_bytes()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise InvalidSettingsError(
                f"KiCad settings are not valid JSON: {location}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise InvalidSettingsError(
                f"KiCad settings are not a JSON object: {location}"
            )
        return cls(location, data)

    @classmethod
    def empty(cls, path: str | PathLike[str]) -> Settings:
        """Make an empty model for *path* without reading or writing the disk.

        Use it when the file does not exist, for example on a test machine
        with no KiCad configuration. It has no path variables, and every
        :class:`AutoBackup` field is ``None``.
        """
        return cls(Path(path).expanduser().absolute(), {})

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
            f"Settings.save is not implemented yet: {self._path}"
        )

    def save_as(self, path: str | PathLike[str]) -> NoReturn:
        """Not implemented: raise before any disk access.

        Raises:
            OperationNotImplementedError: always; nothing is written.
        """
        raise OperationNotImplementedError(
            f"Settings.save_as is not implemented yet: {path}"
        )

    @property
    def data(self) -> dict[str, object]:
        """A deep copy of the whole JSON object; changes to it change nothing."""
        return copy.deepcopy(self._data)

    @property
    def path_variables(self) -> Mapping[str, str]:
        """Read-only ``environment.vars`` map; only string pairs are kept."""
        environment = self._data.get("environment")
        values = environment.get("vars") if isinstance(environment, dict) else None
        if not isinstance(values, dict):
            return MappingProxyType({})
        return MappingProxyType(
            {
                key: value
                for key, value in values.items()
                if isinstance(key, str) and isinstance(value, str)
            }
        )

    @property
    def auto_backup(self) -> AutoBackup:
        """The ``auto_backup`` values; a value of the wrong JSON type reads as ``None``."""
        block = self._data.get("auto_backup")
        if not isinstance(block, dict):
            return AutoBackup()
        enabled = block.get("enabled")

        def integer(key: str) -> int | None:
            value = block.get(key)
            return (
                value
                if isinstance(value, int) and not isinstance(value, bool)
                else None
            )

        return AutoBackup(
            enabled=enabled if isinstance(enabled, bool) else None,
            format=integer("format"),
            location=integer("location"),
            limit_total_size=integer("limit_total_size"),
        )
