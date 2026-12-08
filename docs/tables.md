# Library tables and resolution

## Scope

[ADR 0008](adr/0008-artifact-objects-and-explicit-persistence.md) requires in-memory edits and explicit persistence.
Physical `LibraryTable` artifacts now own buffered source and editable `TableEntry` objects.
Edits do not write files. Clients choose save or save as; a model has no close or discard ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D6).
`save()` checks nothing; `changed_on_disk()` and `validate()` are separate calls ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md)).

`kicad_primitives.tables.LibraryTables` discovers, reads, resolves, and edits
KiCad **symbol** and **footprint** library table files (`sym-lib-table`,
`fp-lib-table`) in global config and optional project directories.

It expands `${VAR}` using KiCad environment data and project overrides, follows
nested `type "Table"` rows, and maps nicknames to filesystem paths.

It does **not** open symbol or footprint definition content, edit
`design_block_lib_table` as a product API, or replace KiCad’s UI. The package
remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported:** config-home discovery; read and resolve global and project symbol and footprint tables; `${VAR}` expansion; nested `Table` rows; project shadowing; `find_libraries` under explicit roots; `portable_uri` spelling; `add_entry`, `rename`, `set_uri`, and `delete` on physical tables; `validate()`, `changed_on_disk()`, bare `save()`, and `save_as()`; level-0 `LibraryTable.load(path)` of one table file and `LibraryTable.empty(path, library_type)` for a table file that does not exist.
- **Defined, explicit failure:** ambiguous direct nicknames on an editing target; duplicate add or rename targets; links, multiply linked files, and files with no write permission bits on save.
- **Interim gap until #92:** on a table from `LibraryTable.load(path)`, `entry.resolved_path` and `entry.included_table` raise `LibraryTablesError`; resolve through `LibraryTables`.
- **Stored, not interpreted:** remote and plugin library types keep their rows, but resolution treats `uri` as a filesystem path.
- **Deferred past 1.0:** `design_block_lib_table` as a product API; remote and plugin resolution; multi-file table transactions.

## Open

```python
from kicad_primitives.tables import LibraryTables

tables = LibraryTables.open(config_home="/path/to/kicad/10.0")
# optional project tables + KIPRJMOD + project text_variables:
tables = LibraryTables.open(
    config_home="/path/to/kicad/10.0",
    project_directory="/path/to/board",
)

print(tables.config_home)
print(tables.project_directory)
print(dict(tables.path_variables))
print(tables.table_path("symbol", "global"))
```

When `config_home` is omitted, `kicad_primitives.kicad.config_dir(ask_kicad=False)`
chooses it, so the call runs no KiCad. The rule is in [settings.md](settings.md#the-configuration-directory-level-1).
`kicad_common.json` is read through `kicad_primitives.settings.Settings`, and the
project's `.kicad_pro` through `kicad_primitives.projects.ProjectFile`. A missing
or invalid file of either kind gives no variables here; it is not an error.
There is no Mac-only hard-coded `${KICAD10_*}` contract.

## Use

### List and resolve

```python
for entry in tables.libraries("symbol"):
    print(entry.scope, entry.nickname, entry.uri, entry.resolved_path)

entry = tables.resolve("Device", library_type="symbol")
print(entry.resolved_path)
```

`libraries(library_type)` returns **leaf** libraries after nested `Table`
expansion, global rows then project rows. Nested table nicknames themselves are
not leaves.
Repeated includes expand again in row order. Only a table already on the active
include branch stops a cycle. A completed include does not suppress later includes.

`resolve(nickname, library_type=...)` selects one leaf path:

- Project-scope nicknames shadow global nicknames.
- Within the winning scope, the **last** expanded leaf with that nickname wins
  (later nested rows can override earlier ones).
- Missing nicknames raise `MissingLibraryError`.

### Path variables

Effective `${VAR}` values (later wins on the same key):

1. `kicad_common.json` → `environment.vars`
2. Project `.kicad_pro` → `text_variables`
3. Synthetic `KIPRJMOD` (project directory) and `KICAD_CONFIG_HOME`
4. Versioned directory aliases derived from `KICADn_MODEL_DIR` share roots
5. Process environment keys starting with `KICAD`, plus `KIPRJMOD`
6. Aliases again so env-provided roots still fill companion symbol/footprint dirs

URI expansion substitutes `${NAME}` up to 32 times.
Relative include and leaf URIs use one context base, not the containing table directory.
With `project_directory`, that base is the opened project directory.
Standalone resolution captures process CWD at `open()`, or accepts an explicit
`base_directory` argument. Later CWD changes do not change this captured base.
The `base_directory` property shows the effective base.
Do not supply both `project_directory` and `base_directory`.
Absolute URIs stay absolute. A missing winning path remains the winner.

KiCad 10.0.1 uses process CWD for both relative includes and leaf URIs.
Project-native checks run from the opened project directory.
The native control in `tests/verify_schematic_erc.py` checks this behavior and repeated
lookup without changing original designs.

### Find unregistered libraries and spell a portable URI

```python
found = LibraryTables.find_libraries("footprint", ["/path/to/libs", "/other/root"], "SPCoast_*")
registered = {entry.resolved_path for entry in tables.libraries("footprint")}
for path in found:
    if path not in registered:
        tables.table("footprint", "project").add_entry(path.stem, tables.portable_uri(path))
```

`find_libraries(library_type, roots, pattern="*")` lists candidate `*.kicad_sym` files or `*.pretty` directories under the roots you give. It reads nothing, descends every subdirectory except a `.pretty` directory itself, and filters the name without its suffix with a case-sensitive glob. Results are absolute and sorted and may include libraries that are already registered. A root that is not an existing directory raises `NotADirectoryError`. There are no default roots ([ADR 0009](adr/0009-primitives-not-an-executive.md)).

`portable_uri(path)` returns the spelling a table row would use: `${KIPRJMOD}/…` when the path is under the project directory, otherwise the longest matching absolute path variable from `path_variables` (equal values prefer a versioned `KICADn_*` name, then the alphabetically first), otherwise the absolute path. URIs use `/`. It chooses a spelling, not a nickname; registration stays `add_entry(nickname, uri)` and there is no `add_library` helper.

`SymbolLibrary.load(path)` and `FootprintLibrary.load(path)` take a path only. To load a library by nickname until library collections land (#92), resolve the path here, then load it:

```python
from kicad_primitives.symbols import SymbolLibrary

device = SymbolLibrary.load(tables.resolve("Device", library_type="symbol").resolved_path)
```

See [symbol-libraries.md](symbol-libraries.md) and [footprint-libraries.md](footprint-libraries.md).

### Load one table file

```python
from kicad_primitives.tables import LibraryTable

table = LibraryTable.load("/path/to/board/sym-lib-table")
print(table.library_type, table.scope)   # "symbol", None
for entry in table.entries:
    print(entry.nickname, entry.uri)
table.add_entry("Local", "${KIPRJMOD}/Local.kicad_sym")
table.save()
```

`LibraryTable.load(path)` reads one table file into a new, independent model ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) level 0). Every call returns a new object. The library type comes from the file's root (`sym_lib_table` or `fp_lib_table`). A missing file raises `FileNotFoundError`; a file that is not a table raises `InvalidLibraryTableError`.

```python
table = LibraryTable.empty("/path/to/board/sym-lib-table", "symbol")
table.add_entry("Local", "${KIPRJMOD}/Local.kicad_sym")
table.save()   # creates the file
```

`LibraryTable.empty(path, library_type)` makes a table model with no entries for a file that does not exist, for example a project with no `sym-lib-table`. It reads and writes nothing. *library_type* is `"symbol"` or `"footprint"`; another value raises `ValueError`. The model is like a loaded table: no `scope` and no path variables. `save()` creates the file. Until then, `changed_on_disk()` is true only when a file appears at the path.

A loaded table has no `scope` (`None`) and no path variables or base directory. Its edits, `save()`, `save_as()`, `validate()`, and `changed_on_disk()` work as below. `entry.resolved_path` on any row, and `entry.included_table` on a `Table` row, raise `LibraryTablesError` until #92; resolve through `LibraryTables`. Relative URIs are never resolved against the table's own directory (KiCad uses the project directory or the working directory).

### Select and edit physical tables
`table(library_type, scope)` returns a stable physical primary artifact.
`entries` includes all direct registrations, including nested table links and repeated names.
`entry(nickname)` selects one direct registration and rejects missing or ambiguous names.
Resolved `LibraryEntry` values from `libraries()` and `resolve()` remain immutable inspection values.

```python
table = tables.table("symbol", "project")
entry = table.add_entry("Local", "${KIPRJMOD}/Local.kicad_sym")
entry.rename("BoardLocal")
entry.set_uri("${KIPRJMOD}/BoardLocal.kicad_sym")
assert table.entry("BoardLocal") is entry
assert table.is_modified and tables.is_modified
preview = table.to_bytes()  # Full pending source. No disk write.
table.validate()          # Optional: the pending source is a valid table.
table.changed_on_disk()   # Optional: True when the file changed since it was read.
table.save()              # Persist this physical file only. Checks nothing.
entry.delete()            # Pending removal. This handle becomes stale.
# Not saving again is how to drop the pending removal.
```

`add_entry` buffers a new direct row and returns its live handle.
It accepts `entry_type`, `options`, and `descr`. It rejects duplicate direct names.
`rename` and `set_uri` replace only their target atoms. Equal values preserve exact bytes.
`delete` removes only the selected row and its leading separator.
Raw rows retain disabled/hidden flags, opaque structured metadata, and original newline spelling.
A deleted handle never rebinds to a new row with the same nickname.
There are no context mutation commands, `apply` switches, or dry-run aliases.

A missing primary file has an empty buffered table. Neither access nor edits create that file.
An explicit `save()` creates the file. It does not check whether another writer created it meanwhile.
For a nested `Table` row, `entry.included_table` returns its physical artifact through the same context.
For a leaf, it returns `None`.
Pending changes in a nested physical table affect this context's `libraries()` and `resolve()` results.
Each nested artifact saves independently. Saving a root does not save its includes.
The context retains the table snapshots it read. Open a new context to read external changes.

### Persistence
Each physical table has `path`, `to_bytes()`, `is_modified`, `changed_on_disk()`, `validate()`, `save()`, and `save_as(path)`.
`is_modified` is a flag that edits set (ADR 0009). An edit back to the original content leaves it set.
The table keeps a fingerprint (size, stat stamp, and content hash) of what it read or last wrote, not a copy of the bytes. `changed_on_disk()` stats first and hashes only when the size matches but the stamp does not. A missing file counts as changed. For a table that did not exist when read, only a file that now exists counts as changed.
`table_path(type, scope)` reports the discovered primary location. `table.path` reports that artifact's current destination.
`tables.is_modified` aggregates pending state from open physical artifacts, not files that the context has never opened.

A table has no `close()`, `discard()`, or `with` support (ADR 0010 D6). A missing table that is never saved is never created. To drop pending edits, drop the model (or the `LibraryTables` context). Mutations and finalizers never write.

Every `save()` replaces the whole file atomically with `to_bytes()` and checks nothing (ADR 0010 D3). A table with no edits writes the same bytes.
It runs no `validate()` and does not compare the disk file with the file that was read, so a change that another writer made after the read is replaced. A deleted table is written again.
Call `changed_on_disk()` and `validate()` first when you want that protection.
Saves keep the single-file link and permission safeguards.
Table saves do not create an invented backup.
`save_as(path)` writes one new file, then rebinds this artifact only after success.
It refuses existing destinations, symlinks, missing parent directories, and symlink or unwritable destination parents.
Use an existing canonical destination directory. The operation does not create parents.
It leaves the original bytes and permissions unchanged and preserves the source permission mode on the new file.
Read-only sources and readable linked sources can be copied because save-as does not overwrite them.
Save-as does not compare the source with the fingerprint; use `changed_on_disk()` for that.
Failures retain the prior path, pending source, and fingerprint for inspection or retry.
Table `revert()` is deferred (ADR 0010 D7); load a new model to read the file again.
Global and project tables can have the same basename. There is no combined context save-as layout.

## Limits

- `design_block_lib_table` stays thin/optional and is not a first-class surface.
- Each physical artifact writes one file. Includes and global/project tables do not form a multi-file transaction.
- Remote / plugin library types beyond ordinary path URIs are stored and
  returned, but path resolution still treats `uri` as a filesystem path after
  expansion.
- Cross-library symbol copy remains a separate symbols-surface concern once
  callers can resolve nicknames here.

## Errors

- `InvalidLibraryTableError`: unreadable or malformed table structure.
- `MissingLibraryError`: nickname not found for direct selection or resolution.
- `AmbiguousLibraryError`: repeated direct nickname on an editing target. Effective resolution still takes the last winning leaf.
- `LibraryTableLifecycleError`: a stale entry whose row was deleted.
- `LibraryTablesError`: shared base; also raised by `resolved_path` and `included_table` on a table loaded alone.
- Ordinary `ValueError` for empty nicknames/URIs and duplicate add/rename targets.
- Ordinary `OSError` subclasses for filesystem failures.

## Tests

Donor gates from EagleLib2KiCad environment tests plus nested-table and
project-shadow cases live in
`tests/functional/test_library_tables.py`. `LibraryTable.load` gates are in `tests/functional/test_model_load.py`; `LibraryTable.empty` gates are in `tests/functional/test_level0_files.py`. Discovery and portable-URI gates
are in `tests/functional/test_library_discovery.py`.

```bash
uv run python -m unittest discover -s tests -q
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy --strict --follow-untyped-imports src/kicad_primitives
```

The normal suite needs no KiCad install or donor checkout after package
installation.
