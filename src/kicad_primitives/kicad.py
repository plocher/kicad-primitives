"""Level 1: what KiCad requires (ADR 0010 D4).

:func:`kicad_version` and :func:`config_dir` combine the level-0 pieces of
:mod:`kicad_primitives.settings` by KiCad's rules.
"""

from __future__ import annotations

import re
from os import PathLike
from pathlib import Path

from .settings import (
    TARGET_KICAD_VERSION,
    KicadCliNotFoundError,
    config_home_hint,
    default_config_base,
    installed_kicad_version,
    versioned_config_dirs,
)

__all__ = ["config_dir", "kicad_version"]

_VERSION = re.compile(r"\d+\.\d+")


def _config_base() -> Path:
    """``KICAD_CONFIG_HOME`` when set, else the platform base (KiCad's rule)."""
    return config_home_hint() or default_config_base()


def kicad_version(
    version: str | None = None,
    *,
    kicad_cli: str | PathLike[str] | None = None,
    ask_kicad: bool = True,
) -> str:
    """Return the KiCad ``major.minor`` version whose configuration applies.

    An explicit *version* wins and runs nothing. Otherwise the order is
    (owner, 2026-12-08): the installed KiCad's version, from
    ``kicad-cli --version``; else the newest ``N.M`` directory under the
    config base (``KICAD_CONFIG_HOME``, else the platform base); else
    :data:`~kicad_primitives.settings.TARGET_KICAD_VERSION`.

    With ``ask_kicad=True`` this call may run ``kicad-cli`` (*kicad_cli*, or
    ADR 0007 discovery). A missing ``kicad-cli`` falls through to the next
    step. ``ask_kicad=False`` skips the first step and runs nothing.

    Raises:
        ValueError: *version* is not ``major.minor``.
        KicadVersionError: ``kicad-cli`` was found but reported no version.
    """
    if version is not None:
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise ValueError(f"KiCad version must be major.minor: {version!r}")
        return version
    if ask_kicad:
        try:
            return installed_kicad_version(kicad_cli)
        except KicadCliNotFoundError:
            pass
    found = versioned_config_dirs(_config_base())
    return found[0].name if found else TARGET_KICAD_VERSION


def config_dir(
    version: str | None = None,
    *,
    kicad_cli: str | PathLike[str] | None = None,
    ask_kicad: bool = True,
) -> Path:
    """Return the KiCad configuration directory; read no file and create nothing.

    As in KiCad (``CalculateUserSettingsPath``), the result is
    ``KICAD_CONFIG_HOME`` plus the version directory when the hint is set,
    else the platform base plus the version directory. The version comes
    from :func:`kicad_version` with the same arguments, so this call may run
    ``kicad-cli --version`` unless *version* is given or ``ask_kicad`` is
    false. A test or a converter that must not depend on the machine passes
    its own directory instead of calling this.

    Raises:
        ValueError: *version* is not ``major.minor``.
        KicadVersionError: ``kicad-cli`` was found but reported no version.
    """
    chosen = kicad_version(version, kicad_cli=kicad_cli, ask_kicad=ask_kicad)
    return (_config_base() / chosen).resolve()
