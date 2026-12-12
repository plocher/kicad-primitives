# Projects: the project model, save, backup, and save-as

## Scope

`kicad_primitives.projects.Project` is the level-1 model of one KiCad project ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D4, [ADR 0011](adr/0011-schematic-document-model-save-and-revert.md)).
A project is an association of loaded files: the project file, the sheet files, the project symbol and footprint library tables, and the board.
`Project.begin(...)` joins parts that are already loaded. It loads no files. `Project.load(ref)` loads the parts and calls `begin`.
A project works alone and resolves only its own library tables. `root.add(project)` joins it to a `KiCad` root ([kicad.md](kicad.md)); then the project tables go over the global tables.
A project model has no `discard()`, no `on_close`, and no `with`. A client that drops a project loses its unsaved edits. `project.open()` and `project.close()` take and release KiCad's project lock, and do nothing else ([The project lock](#the-project-lock)).
`project.save()` writes the project's documents (today, the whole schematic) and does nothing else.
`project.backup()` archives the files on disk now. `project.save_as()` writes a copy and rebinds to it.
None of these operations runs KiCad, checks a lock, or verifies connectivity. Those are client choices.
`Project.erc()`, `Project.netlist()`, and `Project.export_svgs()` work on pending content without saving it.
The board is a level-0 `Board` model, and DRC and the gerber and drill exports are project operations: [pcbs.md](pcbs.md). Board editing remains unsupported. Library tables: [tables.md](tables.md). Configuration and `kicad_common.json`: [settings.md](settings.md).
`kicad_primitives.projects.ProjectFile` is the level-0 model of one `.kicad_pro` file ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D3).
The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported:** `Project.load(ref)`; `Project.begin(project_file, sheets, symbol_table, footprint_table, *, board=None)`; root sheet files from `top_level_sheets`; read-only `text_variables`; the `Schematic`; `symbol_table`, `footprint_table`, `symbol_tables`, `footprint_tables`, `symbol_libraries`, and `footprint_libraries`; `save()` and `is_modified`; `backup()`; `save_as()`; the project lock (`open()`, `close()`, `lock_status()`, `lock_targets`, `lock_file`); pending-snapshot `erc()`, `netlist()`, and `export_svgs()`; `board`, `drc()`, `export_gerbers()`, and `export_drill()` ([pcbs.md](pcbs.md)). Level 0: `ProjectFile.load(path)` and `ProjectFile.empty(path)` with `path`, `top_level_sheets`, `text_variables`, and `data`.
- **Defined, explicit failure:** no or several `*.kicad_pro` files; a missing root or child sheet file; parts that `begin` cannot join; save-as outside the bounded relocation profile. The file kinds with no loader yet raise `FileKindNotImplementedError` (see [File kinds with no loader yet](#file-kinds-with-no-loader-yet)).
- **Defined, explicit failure (level 0):** `ProjectFile.save()` and `ProjectFile.save_as(path)` exist and raise `OperationNotImplementedError` before they touch the disk (owner, 2026-12-08). `ProjectFile` has no edit operations yet; `Project.save_as()` rewrites the project file bytes itself.
- **Deferred:** sheet instances and per-instance data ([#79](https://github.com/plocher/kicad-primitives/issues/79)); `.kicad_pro` settings editing; variants; Git `.history` interoperability ([#58–60](https://github.com/plocher/kicad-primitives/issues/58)); PCB editing.

## Load a project

```python
from kicad_primitives.projects import Project

project = Project.load("/path/to/board")                   # the directory
project = Project.load("/path/to/board/board.kicad_sch")   # or any file in it

print(project.directory, project.project_file, project.base_name)
print(project.root_sheet_files)  # from top_level_sheets, else <name>.kicad_sch
print(project.pcb_file)          # <name>.kicad_pcb, or None
print(project.board)             # the Board model, or None
```

A project reference is a directory or the path of any file in a directory.
That directory must hold exactly one `*.kicad_pro` (the jBOM rule).
None raises `InvalidProjectError` ("not a KiCad project"). Several raise `InvalidProjectError` ("ambiguous").
The project name is the stem of that file.
Root sheet files come from `schematic.top_level_sheets` in the project file when present, else `<name>.kicad_sch`.
A missing root sheet file raises `InvalidProjectError`. Autosave files are never used as roots.
`schematic_file` is the first root sheet file.

`Project.load` does these steps:

1. It loads the project file with `ProjectFile.load`. Malformed project JSON raises `InvalidProjectError`.
2. It walks the sheet hierarchy from the root sheet files and loads each sheet file once with `SheetFile.load`. Each `Sheetfile` resolves relative to its parent sheet file's directory. A file that several sheet symbols use loads once.
3. It loads the project `sym-lib-table` and `fp-lib-table` with `LibraryTable.load`. A table that does not exist is an empty model (`LibraryTable.empty`); nothing is created on disk.
4. It loads the board `<name>.kicad_pcb` as a `Board` when the file exists. An invalid board fails the load.
5. It calls `Project.begin` with these parts.

A missing or unparsable child sheet file raises `InvalidSchematicError`. KiCad instead shows a missing child as an empty sheet and reports an error; the package refuses, so that a later save cannot create a file the client did not ask for.
A cyclic hierarchy and a `Sheetfile` with a `${VARIABLE}` raise `UnsupportedSchematicOperationError`.
Every call makes a new, independent model: two loads of one project are two models. Inside one project, a sheet file or a library reached twice is one object.

## Begin a project from loaded parts

```python
from kicad_primitives.pcbs import Board
from kicad_primitives.projects import Project, ProjectFile
from kicad_primitives.schematics import SheetFile
from kicad_primitives.tables import LibraryTable

project_file = ProjectFile.load(directory / "board.kicad_pro")
sheets = [SheetFile.load(directory / "board.kicad_sch"), SheetFile.load(directory / "sub/child.kicad_sch")]
project = Project.begin(
    project_file,
    sheets,
    LibraryTable.load(directory / "sym-lib-table"),
    LibraryTable.empty(directory / "fp-lib-table", "footprint"),
    board=Board.load(directory / "board.kicad_pcb"),   # or None
)
```

`Project.begin(project_file, sheets, symbol_table, footprint_table, *, board=None)` joins the given objects. It loads no files.

- The project directory is the directory of `project_file`.
- `sheets` are the sheet files of the hierarchy, each once. Every root sheet file and every sheet file that the hierarchy reaches must be given. A given sheet file that the hierarchy does not reach, and two sheet files for one path, raise `ValueError`. A missing root raises `InvalidProjectError`; a missing child raises `InvalidSchematicError`.
- `symbol_table` and `footprint_table` are the project's `sym-lib-table` and `fp-lib-table` models. A table of the wrong kind, or a table that is already in another project or root, raises `ValueError`.
- `board` is the `Board` model of `<name>.kicad_pcb` in the project directory, or `None`. A board at another path raises `ValueError`; a value that is not a `Board` raises `TypeError`. `save_as()` writes the board model's bytes and rebinds the same model to the copy.
- A refused `begin` leaves the parts free for another `begin`.

## Libraries through the project

```python
symbols = project.symbol_libraries
print(symbols.nicknames)                      # the project table only, before an add
local = symbols["Local"]                      # loads on first use
symbols.add(library, table=project.symbol_table)   # URI: ${KIPRJMOD}/...
project.symbol_table.save()                   # the project table saves itself

root.add(project)                             # see kicad.md
assert project.symbol_libraries["Device"] is root.symbol_libraries["Device"]
```

`symbol_libraries` and `footprint_libraries` are the same collections as on the root ([kicad.md](kicad.md#libraries-through-the-model)).

- **Before `root.add(project)`**, a project resolves only its own tables. Its path variables are its `text_variables` and `KIPRJMOD` (the project directory). It has no settings variables and no environment, because those are what a root holds ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D4). Relative URIs use the project directory.
- **After the add**, the project tables go over the root's global tables, with the root's path variables and the project's. `project.symbol_libraries` and `root.symbol_libraries` resolve the same way and return the same library objects. Libraries and nested tables that the project loaded before the add stay the same objects.
- `symbol_tables` and `footprint_tables` list every table that the project resolves through, in include order: before the add, the project table and its nested files; after it, the same as `root.symbol_tables`.
- The project tables save themselves (`project.symbol_table.save()`). `project.save()` does not write them.

## Load one project file

```python
from kicad_primitives.projects import ProjectFile

project_file = ProjectFile.load("/path/to/board/board.kicad_pro")
print(project_file.top_level_sheets)      # ("board.kicad_sch",), or () when absent
print(dict(project_file.text_variables))
data = project_file.data                  # a deep copy of the whole JSON object

new_file = ProjectFile.empty("/path/to/new/new.kicad_pro")   # no file needed
```

`ProjectFile.load(path)` reads one `.kicad_pro` file into a new, independent model. It reads no other file, so the sheet files that it names need not exist.
`top_level_sheets` lists the `filename` of each `schematic.top_level_sheets` row, relative to the project directory, in file order. It is empty when the list is absent or `[]`. The `<name>.kicad_sch` fallback is a project rule, so `Project` applies it and `ProjectFile` does not.
`text_variables` follows the rules in [Text variables](#text-variables). `data` returns a deep copy; a change to the copy changes nothing in the model.
`ProjectFile.empty(path)` makes a model with no sheets, no variables, and empty data. It reads and writes nothing.
`save()` and `save_as(path)` complete the model's shape but have no implementation yet: each raises `OperationNotImplementedError` (a `NotImplementedError`) before it reads or writes anything. To copy a whole project, use `Project.save_as()`.
A missing file raises `FileNotFoundError`. A file that is not UTF-8 JSON with an object at the root, or a `top_level_sheets` row with no non-empty `filename`, raises `InvalidProjectError`.

## The schematic

```python
schematic = project.schematic()  # the whole document, joined in begin
for sheet_file in schematic.files:
    print(sheet_file.path)
paths = [f.path for f in schematic.files]
```

`schematic()` returns the schematic that `begin` joined: every sheet file reachable from the root sheet files, each once. It reads no file and returns the same object on every call.
The [schematic usage page](schematics.md) defines the document, its sheet files, edits, save, and revert.

## Save

```python
schematic.files[0].symbol("R1").set_attribute("Value", "22K")
if project.is_modified:
    project.save()
```

`project.save()` writes the project's documents. Today that is the schematic: `project.save()` calls `Schematic.save()`, which writes every sheet file, as KiCad does, with the bare `SheetFile.save()`. An unchanged sheet file gets the same bytes.
It runs no `validate()` and no changed-on-disk check ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md)); call `schematic.validate()` and `SheetFile.changed_on_disk()` first when you want them.
`is_modified` covers the documents that `save()` writes. The project tables save themselves.
Files that no editor changes (`.kicad_pro`, `.kicad_prl`, `.kicad_dru`, the PCB, jobsets) are never written.
A failure raises `SchematicSaveError`. Its `results` list what saved and what did not.
The [schematic usage page](schematics.md#save) defines what save writes and how it reports failures.

To check connectivity, the client compares netlists ([netlist.md](netlist.md)):

```python
before = project.netlist()
schematic.files[0].symbol("R1").set_attribute("Value", "22K")
if project.netlist() == before:
    project.save()
```

## No close of the model

A project is a model, and a model has no close ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D1, D6). `project.close()` releases the project lock only; it keeps the model and its edits.
To keep edits, call `save()`. To drop them, drop the project, or call `schematic.revert()`.
The sheet files that a project joined are level-0 models; they work on their own, also after a client drops the project.

## Backup

```python
archive = project.backup(project.backup_directory)
archive = project.backup("/backups/board", size_limit_bytes=100 * 1024 * 1024)
```

`backup(destination)` archives the project files as they are on disk now, then returns the ZIP path.
It does not save first and does not include unsaved edits. Use it before changing anything.
It reads no settings and never decides on its own whether to run. The client owns that policy.

KiCad's conventions are constants, not settings:
`backup_directory` is `<directory>/<name>-backups`, and archives are named `<name>-YYYY-MM-DD_HHMMSS.zip`.
A second backup in the same second gets a suffix such as `-001`. Existing archives are never overwritten.
The destination is created when missing. Its parent must exist.

`size_limit_bytes` omitted means "do not prune".
When given, the oldest archives of this project in the destination are removed until the total fits.
The new archive is never removed. Unrelated ZIP files are never removed.

The archive holds every project-local file with one of these names:

- `.kicad_pro`, `.kicad_prl`, `.kicad_sch`, `.kicad_sym`, `.kicad_pcb`, `.kicad_mod`
- `.kicad_dru`, `.kicad_wks`, `.kicad_jobset`, `.json`, `.wbk`
- `fp-lib-table`, `sym-lib-table`, and `design-block-lib-table`

Hidden files and folders, `<name>-backups`, and a destination inside the project are skipped.
Unsafe or nonportable member names, links, multiply linked members, and unreadable members raise before any archive is written.
Project `.history` and Git configuration are not read or written.

## Save as a new directory and name

```python
project = Project.load("/path/to/Old.kicad_pro")
sheet = project.schematic().files[0]
project.save_as("/path/to/new-directory", "New")
assert project.schematic().files[0] is sheet
```

`save_as(destination, name)` writes every owned document with its current unsaved content (ADR 0011 D8): the sheet files, the project tables, and the project-local nested tables that the project has loaded (owner, #93).
A table model that is not saved yet goes into the copy with its pending rows. A table model of a file that does not exist, with no edits, writes nothing.
It copies from disk, with the same relative layout, the project-local files that the project refers to: the `.kicad_prl` and `.kicad_dru`, the worksheet and simulator workbook named in the project file, the design-block table, and the libraries and nested tables reached through table rows with a local path. Other files in the project directory are not copied.
It rewrites local references and this project's identity, including this project's instance `(project ...)` entries.
Other projects' entries stay unchanged. External references stay external and are not copied.
URIs resolve with the model's path variables: the project's own before `root.add(project)`, the root's and the project's after it. A URI with a variable that the model does not define (for example `${KICAD_USER_LIB}` in a project with no root) is outside the project: save-as keeps it unchanged and does not read or copy what it names (owner, #103). A project names its own files with a relative path or `${KIPRJMOD}`.
After success, as KiCad's Save As opens the copy, the project points at the copy: its sheet files keep their identity and point at the copied files; its project tables are new models of the copied tables; `KIPRJMOD` and the base directory are the new directory, also in a root. `is_modified` is false.
Library models that the project loaded stay as they are; they still model the original files. A nickname then resolves to the copy.
A table model that left the project still models the original file.
The original directory stays untouched.
Save-as runs no KiCad, writes no backup, and checks no lock.

The destination must not exist. Overlapping source and destination trees and unsafe parent links are refused.
Destination files keep source permission modes. Read-only sources need only read permission.

The supported profile is one internal root sheet file and its child hierarchy.
The root sheet file and the project must share a basename.
Child relative layout stays unchanged. The `.kicad_pro`, root `.kicad_sch`, and optional `.kicad_pcb` take the new name.
Root/child filename collisions and extra top-level sheets fail before the destination is created.
Schematic identity edits require format `20260306`; PCB provenance edits require `20260206`.
UUIDs, library identifiers, references, and unrelated source are preserved.
Mixed own and foreign paths within one instance group are unsupported.
Known JSON members (`meta.filename`, the root `top_level_sheets` filename) change in place; other JSON bytes stay unchanged.
The local context includes worksheets, simulator workbooks, rules and UI-state files, library tables, nested native tables, and native libraries.
Unknown local plugins, nonempty design-block tables, remote table includes, cycles, links, and local simulation or 3D dependencies fail before the destination is created.

Save-as writes the project file, the sheet files, the project tables, the loaded nested tables, and the board from the models. It makes no "changed on disk" check on them, as KiCad makes none (owner, #103): when one of these files changed on disk since the load, the copy gets the model's content. Call `changed_on_disk()` on the models first when you want the check.
Each file that save-as copies from disk is checked again before each write, so the copy is consistent; a change during the save-as raises `SchematicConflictError`. Every output is checked before the rebind.
A late I/O failure can leave an incomplete destination. The exception names it; the package never deletes it.
On failure, the original binding and pending edits stay.

## Electrical rule reports

```python
report = project.erc()  # optional kicad_cli path
for sheet in report.sheets:
    print(sheet.path, sheet.source_path, len(sheet.violations))
```

`erc()` checks the full pending hierarchy without saving.
Its library context is the model's (owner, #93): the project's table models, with pending rows, and after `root.add(project)` the root's global tables and path variables. A project with no root stages only its own rows; KiCad resolves any other nickname from its own configuration. ERC reads no configuration file itself.
The [schematic usage page](schematics.md#electrical-rule-reports) defines report values, context depth, and failures.

## Text variables

```python
for name, value in project.text_variables.items():
    print(name, value)
```

The `text_variables` object is a read-only `str`→`str` map.
Absence, `{}`, and `null` give an empty map. Non-string entries are skipped.

## The project lock

```python
from kicad_primitives.locks import LockHeldError

try:
    project.open()                     # every covered file, or none
except LockHeldError as exc:
    print(exc.info.target, exc.info.username, exc.info.stale)
else:
    ...                                # edit and save as usual
    project.close()

for path, holder in project.lock_status().items():
    print(path.name, holder and holder.username)
```

The project lock is built from the level-0 lock block ([locks.md](locks.md)). It covers exactly KiCad 10.0.7's set, `lock_targets`:

- the `.kicad_pro`;
- the root schematic that KiCad's editor opens: `<name>.kicad_sch` in the project directory. KiCad opens that file also when `top_level_sheets` names other files (`kicad/tools/kicad_manager_control.cpp:784-790` at tag `10.0.7`), so the package locks it and not each top-level sheet;
- the `.kicad_pcb` when the project has a board.

Child sheet files are not covered; KiCad locks none in a project session.

- `project.open(*, identity=None)` takes each covered lock with `locks.open`. It is all or nothing: when one file has another holder's lock, it releases the locks that this call took and raises `LockHeldError` for that file. A lock that this identity held before the call stays. A lock file that cannot be made raises the `OSError`, also all or nothing.
- In a read-only project directory, `open()` succeeds with no locks, as KiCad does (owner, #94). `save()` there fails (`SchematicSaveError`); `save_as()` to a writable place works.
- `project.close(*, identity=None)` releases each covered lock that is this identity's. Another holder's lock stays. A project that is not open is no error.
- `project.lock_status()` returns a `dict` from each covered file to its `LockInfo`, or `None` when the file has no lock.
- `lock_file` is the project file's lock path, `~<name>.kicad_pro.lck`.

`open` and `close` load nothing, save nothing, and keep the model's edits.
No package write consults a lock ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md)): `save()`, `backup()`, and `save_as()` work while any holder has the lock. A client that wants a lock policy checks `lock_status()` or calls `open()` before it writes.
The package never removes a lock on its own; see [locks.md](locks.md#query-and-break) for `break_lock`.

## File kinds with no loader yet

Every KiCad file kind has a loader or a placeholder ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D3).
`kicad_primitives.placeholders` holds the placeholders:

- `DrawingSheet`: `.kicad_wks`.
- `DesignRules`: `.kicad_dru`.
- `ProjectLocalSettings`: `.kicad_prl`.
- `Jobset`: `.kicad_jobset`.
- `DesignBlockLibraryTable`: `design-block-lib-table`.

```python
from kicad_primitives.placeholders import DrawingSheet, FileKindNotImplementedError

try:
    DrawingSheet.load("/path/to/board/page.kicad_wks")
except FileKindNotImplementedError as exc:
    print(exc)
```

`load(path)` and `empty(path)` on each placeholder raise `FileKindNotImplementedError` before they touch the disk. It is a subclass of `OperationNotImplementedError`, which is a `NotImplementedError`.
When a real model lands, its class moves to the module of its area. The board moved to `kicad_primitives.pcbs` ([pcbs.md](pcbs.md)).

## Limits

- Attribute edits belong to placed symbols, not project-level workflows.
- Board editing remains unsupported ([pcbs.md](pcbs.md)).
- Sheet instances and per-instance data are #79 work.
- A root holds one project, as KiCad has one active project. To work with two projects at once, use two roots ([kicad.md](kicad.md#add-a-project)).
- The project lock is KiCad 10.0.7's file-only lock; KiCad master's operating-system lock is not taken or probed ([locks.md](locks.md#limits)).
- No connectivity check, lock policy, or backup policy runs inside a primitive.
- Save-as supports the bounded profile above, not arbitrary relocation layouts.

## Errors

- `InvalidProjectError`: not a KiCad project, an ambiguous project, a missing root sheet file, invalid `top_level_sheets`, or unreadable project JSON. `ProjectFile.load` raises it for invalid JSON and invalid `top_level_sheets`.
- `InvalidSchematicError`: `Project.load` of a missing or invalid sheet file; `Project.begin` without a sheet file that the hierarchy reaches.
- `UnsupportedSchematicOperationError`: a cyclic hierarchy, or a `Sheetfile` with a variable.
- `InvalidLibraryTableError`: `Project.load` of an invalid project table.
- `TypeError`: `Project.begin` with a part of the wrong type.
- `FileNotFoundError`: `ProjectFile.load` of a missing file.
- `LockHeldError`: `open()` found another holder's lock on a covered file.
- `OperationNotImplementedError` (a `NotImplementedError`): `ProjectFile.save()` and `ProjectFile.save_as()`.
- `FileKindNotImplementedError` (an `OperationNotImplementedError`): `load` or `empty` on a placeholder.
- `ProjectBackupError` (an `OSError`): unsafe backup destination, member, or archive.
- `SchematicSaveError`: `save()` did not write every sheet file.
- `SchematicConflictError`: a file that save-as copies from disk changed during the save-as, or an output changed before the rebind.
- `ValueError`: `Project.begin` with a table of the wrong kind or in another model, two sheet files for one path, or a sheet file outside the hierarchy; an invalid `size_limit_bytes`.
- Ordinary `OSError` subclasses apply to underlying filesystem failures.

## Tests

Donor gates from jBOM project discovery, context, and variables tests are in `tests/functional/test_project_context.py`.
`Project.begin`, `Project.load`, the add to a root, and the ADR 0010 D4 worked example (both ways): `tests/functional/test_project_model.py`.
Save, no close, and revert gates: `tests/functional/test_project_lifecycle.py`.
Backup gates: `tests/functional/test_project_backup.py`. Save-as gates, with the project tables as owned documents and in a root: `tests/functional/test_project_save_as.py`.
Project lock gates: `tests/functional/test_project_lock.py`; the level-0 lock block and the native check are on [locks.md](locks.md#tests).
`ProjectFile` and placeholder gates: `tests/functional/test_level0_files.py`. `tests/unit/test_one_reader.py` proves that `Project` and the table code read `.kicad_pro` through `ProjectFile`.
The normal suite needs no KiCad install or donor checkout:

```bash
uv run python -m unittest discover -s tests -q
```

The opt-in `tests/verify_project_lifecycle.py --kicad-cli /path/to/kicad-cli` loads a disposable real project into a root, edits it, checks the netlist stays equal, saves, and backs up.
`tests/verify_project_save_as.py --kicad-cli /path/to/kicad-cli` renames a current-format root/child/PCB project and checks the netlist stays equal.
Its native derivation and hashes are in `tests/fixtures/projects/rename-native/PROVENANCE.txt`.
