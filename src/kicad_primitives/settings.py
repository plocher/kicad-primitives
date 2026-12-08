"""The configuration-directory pieces and the ``kicad_common.json`` model.

Level-0 building blocks (ADR 0010 D3). Each call does one job:
:func:`config_home_hint`, :func:`default_config_base`,
:func:`versioned_config_dirs`, :func:`kicad_cli_version`, and the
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

from ._kicad_cli import KicadCliConfigError, KicadCliNotFoundError, resolve_kicad_cli
from ._not_implemented import OperationNotImplementedError

__all__ = [
    "TARGET_KICAD_VERSION",
    "AutoBackup",
    "ConfigDirInfo",
    "InvalidSettingsError",
    "KicadCliConfigError",
    "KicadCliNotFoundError",
    "KicadVersionError",
    "OperationNotImplementedError",
    "Settings",
    "config_home_hint",
    "default_config_base",
    "kicad_cli_version",
    "versioned_config_dirs",
]

TARGET_KICAD_VERSION = "10.0"
"""The KiCad version that this package writes for, as ``major.minor``."""

_VERSION_NAME = re.compile(r"(\d+)\.(\d+)")
_VERSION_OUTPUT = re.compile(r"^\s*(\d+)\.(\d+)")
_VERSION_CACHE: dict[Path, str] = {}


@dataclass(frozen=True)
class ConfigDirInfo:
    """One ``major.minor`` configuration directory, as it is on disk now.

    ``modified`` is the directory's ``st_mtime``. The three flags tell
    whether ``sym-lib-table``, ``fp-lib-table``, and ``kicad_common.json``
    are files in it. The record picks nothing; a client applies its own rule.
    """

    version: str
    path: Path
    modified: float
    has_sym_lib_table: bool
    has_fp_lib_table: bool
    has_kicad_common: bool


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


def versioned_config_dirs(base: str | PathLike[str]) -> tuple[ConfigDirInfo, ...]:
    """List the ``major.minor`` directories under *base*, newest version first.

    Only directories whose whole name is ``N.M`` count; a missing *base*
    gives an empty tuple. Each :class:`ConfigDirInfo` says what the directory
    holds; the list picks nothing. The result is not cached.
    """
    location = Path(base).expanduser().absolute()
    if not location.is_dir():
        return ()
    found: list[tuple[int, int, ConfigDirInfo]] = []
    for child in location.iterdir():
        match = _VERSION_NAME.fullmatch(child.name)
        if match is None or not child.is_dir():
            continue
        info = ConfigDirInfo(
            version=child.name,
            path=child,
            modified=child.stat().st_mtime,
            has_sym_lib_table=(child / "sym-lib-table").is_file(),
            has_fp_lib_table=(child / "fp-lib-table").is_file(),
            has_kicad_common=(child / "kicad_common.json").is_file(),
        )
        found.append((int(match.group(1)), int(match.group(2)), info))
    return tuple(
        info for _, _, info in sorted(found, key=lambda f: f[:2], reverse=True)
    )


def kicad_cli_version(
    kicad_cli: str | PathLike[str] | None = None, *, use_cache: bool = True
) -> str:
    """Run ``kicad-cli --version`` and return the ``major.minor`` it reports.

    Running KiCad is the stated job of this call. *kicad_cli* is an explicit
    executable; otherwise ADR 0007 discovery finds one (``KICAD_CLI``,
    platform defaults, then ``PATH``). The result is cached per process, keyed
    by the resolved executable; ``use_cache=False`` runs it again and stores
    the fresh result. Failures are not cached.

    Raises:
        KicadCliConfigError: the explicit path or ``KICAD_CLI`` is not usable.
        KicadCliNotFoundError: nothing configured, and discovery found nothing.
        KicadVersionError: ``kicad-cli`` failed or printed no version.
    """
    cli = resolve_kicad_cli(None if kicad_cli is None else Path(kicad_cli))
    if use_cache and cli in _VERSION_CACHE:
        return _VERSION_CACHE[cli]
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
    version = _major_minor(result.stdout)
    _VERSION_CACHE[cli] = version
    return version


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
