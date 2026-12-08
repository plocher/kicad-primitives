"""Test helpers: a stand-in ``kicad-cli`` and a machine with no KiCad.

The normal suite must run without KiCad installed. Anything that would run
``kicad-cli`` gets an explicit override from these helpers.
"""

from __future__ import annotations

import os
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch


def fake_kicad_cli(directory: Path, output: str = "10.0.1", status: int = 0) -> Path:
    """Write an executable stand-in that prints *output* for ``--version``."""
    cli = directory / "fake-kicad-cli"
    cli.write_text(f"#!/bin/sh\necho {output}\nexit {status}\n", encoding="utf-8")
    cli.chmod(0o755)
    return cli


@contextmanager
def no_kicad_installed() -> Iterator[None]:
    """Nothing configured, and ADR 0007 discovery finds no ``kicad-cli``."""
    saved = os.environ.pop("KICAD_CLI", None)
    try:
        with (
            patch("kicad_primitives._kicad_cli._PLATFORM_CANDIDATES", {}),
            patch("kicad_primitives._kicad_cli.shutil.which", return_value=None),
        ):
            yield
    finally:
        if saved is not None:
            os.environ["KICAD_CLI"] = saved


def use_fake_kicad_cli(test: unittest.TestCase, directory: Path) -> Path:
    """Set ``KICAD_CLI`` to a stand-in for the rest of *test*."""
    cli = fake_kicad_cli(directory)
    environment = patch.dict(os.environ, {"KICAD_CLI": str(cli)})
    environment.start()
    test.addCleanup(environment.stop)
    return cli
