"""The configuration-directory pieces and the ``kicad_common.json`` model.

Level-0 building blocks (ADR 0010 D3). Each call does one job:
:func:`config_home_hint`, :func:`default_config_base`,
:func:`versioned_config_dirs`, :func:`installed_kicad_version`, and the
:data:`TARGET_KICAD_VERSION` constant. KiCad's rule that combines them is
level 1, in :mod:`kicad_primitives.kicad`. :class:`Settings` is the model of
one ``kicad_common.json`` file. Settings are plain data. This module reads no
library table and no project.
"""

from __future__ import annotations

import copy
import json
import os
import platform
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from types import MappingProxyType
from typing import NoReturn

from ._kicad_cli import KicadCliNotFoundError, resolve_kicad_cli
from ._not_implemented import OperationNotImplementedError

__all__ = [
    "TARGET_KICAD_VERSION",
    "AutoBackup",
    "InvalidSettingsError",
    "KicadCliNotFoundError",
    "KicadVersionError",
    "OperationNotImplementedError",
    "Settings",
    "config_home_hint",
    "default_config_base",
    "installed_kicad_version",
    "versioned_config_dirs",
]

TARGET_KICAD_VERSION = "10.0"
"""The KiCad version that this package writes for, as ``major.minor``."""

_VERSION_NAME = re.compile(r"(\d+)\.(\d+)")
_VERSION_OUTPUT = re.compile(r"^\s*(\d+)\.(\d+)")


class InvalidSettingsError(ValueError):
    """A ``kicad_common.json`` file is not UTF-8 JSON with one object at the root."""


class KicadVersionError(RuntimeError):
    """``kicad-cli`` was found but did not report a ``major.minor`` version."""


def config_home_hint() -> Path | None:
    """Return ``KICAD_CONFIG_HOME`` from the process environment, else ``None``.

    An empty value counts as not set. The call reads no file and creates
    nothing. KiCad adds its version directory to this value; that rule is
    level 1 (:func:`kicad_primitives.kicad.config_dir`).
    """
    configured = os.environ.get("KICAD_CONFIG_HOME")
    return Path(configured).expanduser().absolute() if configured else None


def default_config_base() -> Path:
    """Return the platform directory that holds KiCad's versioned config dirs.

    macOS ``~/Library/Preferences/kicad``; Linux ``$XDG_CONFIG_HOME/kicad``,
    else ``~/.config/kicad``; Windows ``%APPDATA%\\kicad``. The call reads no
    file and creates nothing.
    """
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Preferences" / "kicad"
    if system == "Windows":
        appdata = os.environ.get("APPDATA")
        root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return root / "kicad"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "kicad"


def versioned_config_dirs(base: str | PathLike[str]) -> tuple[Path, ...]:
    """List the ``major.minor`` directories that exist under *base*, newest first.

    Only directories whose whole name is ``N.M`` count; a missing *base*
    gives an empty tuple. The call reads no file inside the directories.
    """
    location = Path(base).expanduser().absolute()
    if not location.is_dir():
        return ()
    found: list[tuple[int, int, Path]] = []
    for child in location.iterdir():
        match = _VERSION_NAME.fullmatch(child.name)
        if match is not None and child.is_dir():
            found.append((int(match.group(1)), int(match.group(2)), child))
    return tuple(path for _, _, path in sorted(found, reverse=True))


def installed_kicad_version(kicad_cli: str | PathLike[str] | None = None) -> str:
    """Run ``kicad-cli --version`` and return the ``major.minor`` it reports.

    *kicad_cli* is an explicit executable; otherwise ADR 0007 discovery
    finds one (``KICAD_CLI``, platform defaults, then ``PATH``). This call
    runs KiCad; that is its stated purpose.

    Raises:
        KicadCliNotFoundError: no usable ``kicad-cli`` was found.
        KicadVersionError: ``kicad-cli`` failed or printed no version.
    """
    cli = resolve_kicad_cli(None if kicad_cli is None else Path(kicad_cli))
    try:
        result = subprocess.run(
            [str(cli), "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise KicadVersionError(f"kicad-cli --version failed: {exc}") from exc
    if result.returncode != 0:
        raise KicadVersionError(
            f"kicad-cli --version failed ({result.returncode}): "
            f"{result.stderr or result.stdout}"
        )
    return _major_minor(result.stdout)


def _major_minor(output: str) -> str:
    """Return ``major.minor`` from the first line of ``kicad-cli --version``."""
    first = output.splitlines()[0] if output.strip() else ""
    match = _VERSION_OUTPUT.match(first)
    if match is None:
        raise KicadVersionError(f"kicad-cli printed no version: {output!r}")
    return f"{int(match.group(1))}.{int(match.group(2))}"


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
