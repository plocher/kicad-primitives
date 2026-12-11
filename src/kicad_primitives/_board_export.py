"""Board fab exports: gerbers and drill files from the staged board model.

Lifted from jBOM ``gerber_service`` (``pcb export gerbers`` and ``pcb export
drill``) with the options jBOM uses. The output rule is the SVG export rule:
render into the stage, check that files exist, then publish into a new
directory. A failure publishes nothing.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING

from ._board_stage import capture_board, run_backend
from ._board_types import BoardExport, BoardExportError
from ._kicad_cli import resolve_kicad_cli
from ._pending_snapshot import staged_hierarchy
from ._symbol_persist import _check_new_destination, save_new_source

if TYPE_CHECKING:
    from .projects import Project

# kicad-cli 10.0.1 ``pcb export drill --map-format`` values.
DRILL_MAP_FORMATS = frozenset({"pdf", "gerberx2", "ps", "dxf", "svg"})
_OUTPUT = "kicad-primitives-export-output"


def gerber_options(layers: Sequence[str] | None, protel_extensions: bool) -> list[str]:
    """Validate the gerber options and return their kicad-cli arguments."""
    arguments: list[str] = []
    if layers is not None:
        if isinstance(layers, str) or not layers:
            raise ValueError("layers must be a non-empty sequence of layer names")
        for layer in layers:
            if not isinstance(layer, str) or not layer.strip() or "," in layer:
                raise ValueError(f"Invalid layer name: {layer!r}")
        arguments += ["--layers", ",".join(layers)]
    if not protel_extensions:
        arguments.append("--no-protel-ext")
    return arguments


def drill_options(separate_plated: bool, map_format: str | None) -> list[str]:
    """Validate the drill options and return their kicad-cli arguments."""
    arguments: list[str] = []
    if separate_plated:
        arguments.append("--excellon-separate-th")
    if map_format is not None:
        if map_format not in DRILL_MAP_FORMATS:
            raise ValueError(
                f"map_format must be one of {sorted(DRILL_MAP_FORMATS)}: {map_format!r}"
            )
        arguments += ["--generate-map", "--map-format", map_format]
    return arguments


def export_board(
    project: Project,
    output_dir: str | PathLike[str],
    *,
    kind: str,
    options: Sequence[str],
    kicad_cli: str | PathLike[str] | None,
) -> BoardExport:
    """Run ``pcb export <kind>`` on the staged board; publish into a new directory."""
    destination = Path(output_dir).expanduser().absolute()
    _check_new_destination(destination, unsupported_error=BoardExportError)
    captured = capture_board(project)
    cli = resolve_kicad_cli(None if kicad_cli is None else Path(kicad_cli))
    board = captured.board.path
    label = f"{kind.capitalize()} export"
    with staged_hierarchy(
        project, captured.content, prefix=f"kicad-primitives-{kind}-"
    ) as stage:
        rendered = stage / _OUTPUT
        rendered.mkdir()
        command = [
            str(cli),
            "pcb",
            "export",
            kind,
            "--output",
            # The trailing separator marks the output as a directory for both kinds.
            str(rendered) + os.sep,
            *options,
            str(stage / board.relative_to(project.directory)),
        ]
        result = run_backend(
            command, cwd=project.directory, error=BoardExportError, label=label
        )
        payloads = {
            path.name: path.read_bytes()
            for path in sorted(rendered.iterdir())
            if path.is_file()
        }
    if not payloads:
        raise BoardExportError(f"{label} produced no files")
    _check_new_destination(destination, unsupported_error=BoardExportError)
    os.mkdir(destination)  # exclusive: a racing directory is never reused
    files = []
    for name, raw in payloads.items():
        target = destination / name
        save_new_source(target, raw, mode=0o644, unsupported_error=BoardExportError)
        files.append(target)
    return BoardExport(
        destination, tuple(files), captured.snapshot, result.stdout, result.stderr
    )
