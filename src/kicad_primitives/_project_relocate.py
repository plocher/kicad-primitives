"""Bounded Project save-as: frozen files, known identity spans, then rebind (D8)."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from lossless_sexpr import parse

from . import (
    _project_assets,
    _project_backup,
    _project_files,
    _project_identity,
    _project_json,
    _schematic_persist,
    _symbol_persist,
)
from .projects import (
    InvalidProjectError,
    Project,
    ProjectFile,
)
from .schematics import (
    SchematicConflictError,
    _sheet_file_from_document,
)
from .tables import LibraryTable

# The mode of a new file that has no source on disk (a table model of an
# absent file, or a model whose file is gone), as LibraryTable.save gives one.
_NEW_FILE_MODE = 0o600


def _current(
    project: Project,
    inputs: tuple[_project_files._Input, ...],
    directories: tuple[_project_assets._Directory, ...],
) -> None:
    """Check that every file copied from disk is still the file that was read.

    This guards one consistent copy during the save-as. Files that a model
    writes are not checked: save-as writes the models (#103).
    """
    _project_files.check(project.directory, inputs)
    _project_assets.check(directories)


def _keep_mode(modes: dict[Path, int], root: Path, source: Path) -> None:
    """Record the mode of a model-written *source* when its file exists."""
    value = _project_files.mode(root, source)
    if value is not None:
        modes[source] = value


def _validate_layout(destination: Path, files: dict[Path, bytes], name: str) -> None:
    seen: set[tuple[str, ...]] = set()
    for target in files:
        relative = target.relative_to(destination)
        _project_backup._safe_name(relative.as_posix())
        if (
            any(part.startswith(".") for part in relative.parts)
            or relative.parts[0] == f"{name}-backups"
        ):
            raise InvalidProjectError(
                "Relocation output conflicts with hidden/history inventory"
            )
        key = tuple(part.casefold() for part in relative.parts)
        if key in seen:
            raise InvalidProjectError("Relocation filenames collide")
        seen.add(key)
    for key in seen:
        if any(key[:index] in seen for index in range(1, len(key))):
            raise InvalidProjectError("Relocation file and directory paths collide")


def _project_metadata(
    raw: bytes, *, project: Project, name: str, root_uuid: str | None
) -> bytes:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise InvalidProjectError("Project settings must be a JSON object")
    schematic = _project_json.get(raw, ("schematic",), default={})
    if not isinstance(schematic, dict):
        raise InvalidProjectError("Schematic settings must be a JSON object")
    top = _project_json.get(raw, ("schematic", "top_level_sheets"), default=[])
    if not isinstance(top, list) or len(top) > 1:
        raise InvalidProjectError(
            "Multiple top-level schematic roots are unsupported for relocation"
        )
    output = _project_json.set_string(
        raw, ("meta", "filename"), f"{name}.kicad_pro", create=True
    )
    if top:
        row = top[0]
        if not isinstance(row, dict):
            raise InvalidProjectError("Unprovable top-level schematic metadata")
        filename = row.get("filename")
        if (
            not isinstance(filename, str)
            or Path(filename).is_absolute()
            or (project.directory / filename).resolve()
            != project.schematic_file.resolve()
        ):
            raise InvalidProjectError(
                "Top-level metadata does not select the owned root"
            )
        if (
            "uuid" in row
            and _project_json.get(raw, ("schematic", "top_level_sheets", 0, "uuid"))
            != root_uuid
        ):
            raise InvalidProjectError(
                "Top-level UUID disagrees with the selected native root"
            )
        output = _project_json.set_string(
            output,
            ("schematic", "top_level_sheets", 0, "filename"),
            f"{name}.kicad_sch",
        )
    return output


def _destination_outputs(
    outputs: dict[Path, bytes], installed: dict[Path, os.stat_result]
) -> None:
    for target, expected in installed.items():
        info = _symbol_persist._check_baseline(
            target,
            outputs[target],
            conflict_error=SchematicConflictError,
            unsupported_error=InvalidProjectError,
            label="Relocated output",
        )
        if (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns) != (
            expected.st_dev,
            expected.st_ino,
            expected.st_mode,
            expected.st_size,
            expected.st_mtime_ns,
        ):
            raise SchematicConflictError(
                "Destination output changed during publication"
            )


def save_as(
    project: Project,
    new_path: str | os.PathLike[str],
    name: str,
) -> None:
    """Write one new bounded layout, then rebind; originals stay untouched."""
    if not isinstance(name, str):
        raise TypeError("new_project_name must be a filename stem")
    if (
        not name
        or name != name.strip()
        or name.startswith(".")
        or any(c in name for c in "/\\")
        or name.endswith((".kicad_pro", ".kicad_sch", ".kicad_pcb"))
    ):
        raise InvalidProjectError("new_project_name must be a portable filename stem")
    _project_backup._safe_name(name + ".kicad_pro")
    destination = Path(new_path).expanduser().absolute()
    if destination.is_relative_to(
        project.directory
    ) or project.directory.is_relative_to(destination):
        raise InvalidProjectError("Source and destination Project layouts overlap")
    _symbol_persist._check_new_destination(
        destination, unsupported_error=InvalidProjectError
    )
    documents = _schematic_persist._hierarchy(project)
    if any(d.version != 20260306 for d in documents):
        raise InvalidProjectError(
            "Schematic relocation requires native format 20260306"
        )
    if project.schematic_file.stem != project.base_name:
        raise InvalidProjectError(
            "Relocation requires matching source root/project basenames"
        )
    # Files copied from disk; a model-written file only lends its mode.
    captured: dict[Path, _project_files._Input] = {}
    modes: dict[Path, int] = {}
    frozen = {document.path: document.to_bytes() for document in documents}
    for source in (
        project.project_file,
        *(document.path for document in documents),
        *(() if project.pcb_file is None else (project.pcb_file,)),
    ):
        _keep_mode(modes, project.directory, source)
    targets = {
        document.path: destination
        / (
            f"{name}.kicad_sch"
            if document.path == project.schematic_file
            else document.path.relative_to(project.directory)
        )
        for document in documents
    }
    root_uuid, owned_paths = _project_identity.ownership(
        documents, project.schematic_file
    )
    outputs = {
        targets[document.path]: _project_identity.schematic(
            frozen[document.path],
            old_name=project.base_name,
            new_name=name,
            root_uuid=root_uuid or "",
            owned_paths=owned_paths[document.path],
        )
        for document in documents
    }
    targets[project.project_file] = destination / f"{name}.kicad_pro"
    outputs[targets[project.project_file]] = _project_metadata(
        project._file._raw, project=project, name=name, root_uuid=root_uuid
    )
    if project.pcb_file is not None:
        assert project._pcb_baseline is not None
        targets[project.pcb_file] = destination / f"{name}.kicad_pcb"
        outputs[targets[project.pcb_file]] = _project_identity.pcb(
            project._pcb_baseline,
            documents=documents,
            owned_paths=owned_paths,
            source_directory=project.directory,
            destination_directory=destination,
            targets={d.path: targets[d.path] for d in documents},
            root_uuid=root_uuid or "",
        )
    directories = _project_assets.collect(
        project, destination, name, documents, captured, modes, outputs, targets
    )
    _validate_layout(destination, outputs, name)
    inputs = tuple(captured.values())
    _current(project, inputs, directories)
    projections = {
        d.path: _sheet_file_from_document(
            targets[d.path], parse(outputs[targets[d.path]].decode("utf-8"))
        )
        for d in documents
    }
    for document in documents:
        updated = projections[document.path]
        for old, new in zip(document.symbols, updated.symbols, strict=True):
            if (old.uuid, old.reference, old.lib_id, old.unit) != (
                new.uuid,
                new.reference,
                new.lib_id,
                new.unit,
            ):
                raise InvalidProjectError("Relocation changed a live placed identity")
    new_file = ProjectFile._from_bytes(
        targets[project.project_file], outputs[targets[project.project_file]]
    )
    destination.mkdir(mode=0o700)
    try:
        for directory in directories:
            target_directory = destination / directory.path.relative_to(
                project.directory
            )
            target_directory.mkdir(parents=True, exist_ok=True)
        installed: dict[Path, os.stat_result] = {}
        for source, target in targets.items():
            _current(project, inputs, directories)
            target.parent.mkdir(parents=True, exist_ok=True)
            installed[target] = _symbol_persist.save_new_source(
                target,
                outputs[target],
                mode=(
                    stat.S_IMODE(captured[source].info.st_mode)
                    if source in captured
                    else modes.get(source, _NEW_FILE_MODE)
                ),
                unsupported_error=InvalidProjectError,
            )
        _destination_outputs(outputs, installed)
        Project.load(destination / f"{name}.kicad_pro")  # the copy loads
        # KiCad's Save As opens the copy: the project tables become models of
        # the copied files (an empty model where none was written).
        new_tables = []
        for model in (project.symbol_table, project.footprint_table):
            target = destination / model.path.name
            new_tables.append(
                LibraryTable.load(target)
                if target.exists()
                else LibraryTable.empty(target, model.library_type)
            )
        old_pcb = project.pcb_file
        for document in documents:
            source = document.path
            updated = projections[source]
            object.__setattr__(document, "path", targets[source])
            object.__setattr__(document, "_document", updated._document)
            document._mark_saved(outputs[targets[source]], installed[targets[source]])
            object.__setattr__(document, "sheet_symbols", updated.sheet_symbols)
            for old, new in zip(document.symbols, updated.symbols, strict=True):
                for field in ("path", "attributes", "value", "footprint"):
                    object.__setattr__(old, field, getattr(new, field))
        project._directory = destination
        project._file = new_file
        project._schematic_file = destination / f"{name}.kicad_sch"
        project._root_files = (project._schematic_file,)
        project._pcb_file = None if old_pcb is None else targets[old_pcb]
        project._pcb_baseline = None if old_pcb is None else outputs[targets[old_pcb]]
        project._schematic._rebind(project._root_files, documents)
        project._rebind_tables(*new_tables)
    except Exception as exc:
        exc.add_note(
            f"Incomplete save-as destination retained at {destination}; no recursive cleanup was attempted"
        )
        raise
