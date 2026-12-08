# Library tables and resolution

## Scope

`kicad_primitives.tables` is level 0 ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D3) for KiCad **symbol** and **footprint** library tables (`sym-lib-table`, `fp-lib-table`):

- `LibraryTable` is one table file: buffered source, editable `TableEntry` rows, and explicit persistence ([ADR 0008](adr/0008-artifact-objects-and-explicit-persistence.md)).
- `uri_to_path` and `path_to_uri` turn a URI into a path and back. They are pure functions of the values given.
- `find_libraries` lists candidate libraries under roots that you give.

The set of tables, with KiCad's include rule, nickname lookup, and the library collections, is level 1: a table joins a root through `KiCad.begin` ([kicad.md](kicad.md)). A table that joined a root knows its scope and the root's path variables, so `entry.resolved_path`, `entry.included_table`, and `table.add` work on it.
Edits do not write files. Clients choose save or save as; a model has no close or discard (ADR 0010 D6). `save()` checks nothing; `changed_on_disk()` and `validate()` are separate calls.
This module does not open symbol or footprint content, edit `design_block_lib_table` as a product API, or replace KiCad's UI. The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported:** `LibraryTable.load(path)` and `LibraryTable.empty(path, library_type)`; `add_entry`, `rename`, `set_uri`, and `delete` on rows; `validate()`, `changed_on_disk()`, bare `save()`, and `save_as()`; `uri_to_path`, `path_to_uri`, and `find_libraries`.
- **Supported on a table that joined a root:** `scope`; `entry.resolved_path`; `entry.included_table`; `table.add(library, nickname=None)`.
- **Defined, explicit failure:** ambiguous direct nicknames on an editing target; duplicate add or rename targets; links, multiply linked files, and files with no write permission bits on save; `resolved_path`, `included_table`, and `add` on a table that did not join a root (`LibraryTablesError`).
- **Removed (#92):** `LibraryTables` (`open`, `libraries`, `resolve`, `table`, `table_path`, `portable_uri`, `is_modified`, `config_home`). Use the root ([kicad.md](kicad.md)) and the functions here.
- **Interim gap until #93:** project tables do not join a root yet, so there is no public project-over-global resolution. Resolve a project table with `LibraryTable.load` and `uri_to_path`.
- **Stored, not interpreted:** remote and plugin library types keep their rows, but resolution treats `uri` as a filesystem path.
- **Deferred past 1.0:** `design_block_lib_table` as a product API; remote and plugin resolution; multi-file table transactions.

## URIs and paths

```python
from kicad_primitives.tables import path_to_uri, uri_to_path

variables = {"KICAD10_SYMBOL_DIR": "/usr/share/kicad/symbols", "KIPRJMOD": "/path/to/board"}
uri_to_path("${KICAD10_SYMBOL_DIR}/Device.kicad_sym", variables)   # /usr/share/kicad/symbols/Device.kicad_sym
uri_to_path("libs/Local.kicad_sym", variables, base_directory="/path/to/board")
path_to_uri("/path/to/board/libs/Local.kicad_sym", variables, project_directory="/path/to/board")
# "${KIPRJMOD}/libs/Local.kicad_sym"
```

`uri_to_path(uri, path_variables, *, base_directory=None)` substitutes `${NAME}` up to 32 times; an unknown name stays as written. A relative result is joined to `base_directory`. KiCad uses the project directory, or the working directory for a standalone tool, and never the table's own directory. A relative result with no `base_directory` raises `LibraryTablesError`. The path need not exist.

`path_to_uri(path, path_variables, *, project_directory=None)` returns the spelling that a table row uses: `${KIPRJMOD}/…` when `project_directory` is given and the path is under it (use that only for a project table); otherwise the longest matching absolute path variable (equal values prefer a versioned `KICADn_*` name, then the alphabetically first); otherwise the absolute path. A `KIPRJMOD` entry in `path_variables` is ignored. URIs use `/`.

The path variables of a root are `root.path_variables`; their merge order is on [kicad.md](kicad.md#begin-and-load).

## Find unregistered libraries

```python
from kicad_primitives.tables import find_libraries

found = find_libraries("footprint", ["/path/to/libs", "/other/root"], "SPCoast_*")
registered = {entry.resolved_path for entry in root.footprint_libraries.entries}
for path in found:
    if path not in registered:
        root.footprint_table.add(root.footprint_libraries.load(path))
```

`find_libraries(library_type, roots, pattern="*")` lists candidate `*.kicad_sym` files or `*.pretty` directories under the roots you give. It reads no file, descends every subdirectory except a `.pretty` directory itself, and filters the name without its suffix with a case-sensitive glob. Results are absolute and sorted and may include libraries that are already registered. A root that is not an existing directory raises `NotADirectoryError`. There are no default roots ([ADR 0009](adr/0009-primitives-not-an-executive.md)).

## Register a library

```python
library = root.symbol_libraries.load("/path/to/libs/Extra.kicad_sym")
entry = root.symbol_table.add(library)            # nickname "Extra"
entry = root.symbol_table.add(library, "Mine")    # or an explicit nickname
root.symbol_table.save()
```

`table.add(library, nickname=None)` registers a library on a table that joined a root. The nickname defaults to the library's name, as KiCad does: the file stem of a `.kicad_sym`, or the `.pretty` directory name without its suffix. The URI is `path_to_uri` with the root's path variables; on a project table (#93) a library under the project directory gets `${KIPRJMOD}/…`. The table file changes only on `save()`. A library of the wrong kind raises `TypeError`; a duplicate nickname raises `ValueError`; a table that did not join a root raises `LibraryTablesError` (use `add_entry(nickname, path_to_uri(...))`).

## Use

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

`LibraryTable.empty(path, library_type)` makes a table model with no entries for a file that does not exist, for example a project with no `sym-lib-table`. It reads and writes nothing. *library_type* is `"symbol"` or `"footprint"`; another value raises `ValueError`. The model is like a loaded table. `save()` creates the file. Until then, `changed_on_disk()` is true only when a file appears at the path.

A table that did not join a root has no `scope` (`None`) and no path variables or base directory. Its edits, `save()`, `save_as()`, `validate()`, and `changed_on_disk()` work as below. `entry.resolved_path` on any row, `entry.included_table` on a `Table` row, and `table.add` raise `LibraryTablesError`; use `uri_to_path` with explicit values.

### Edit rows
`entries` includes all direct registrations, including nested table links and repeated names.
`entry(nickname)` selects one direct registration and rejects missing or ambiguous names.
Resolved `LibraryEntry` values from a root's collections remain immutable inspection values.

```python
table = root.symbol_table       # or LibraryTable.load(path)
entry = table.add_entry("Local", "${KIPRJMOD}/Local.kicad_sym")
entry.rename("BoardLocal")
entry.set_uri("${KIPRJMOD}/BoardLocal.kicad_sym")
assert table.entry("BoardLocal") is entry
assert table.is_modified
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

`KiCad.load` gives a missing table file an empty model. Neither access nor edits create that file.
An explicit `save()` creates the file. It does not check whether another writer created it meanwhile.
For a nested `Table` row of a joined table, `entry.included_table` returns the nested table model in the same root; `root.symbol_tables` and `root.footprint_tables` list them all in include order. For a leaf, it returns `None`.
Pending changes in any joined table affect the root's lookups.
Each nested table saves independently. Saving a primary table does not save its includes.
A root keeps the table models it read. Load a new root to read external changes.

### Persistence
Each physical table has `path`, `to_bytes()`, `is_modified`, `changed_on_disk()`, `validate()`, `save()`, and `save_as(path)`.
`is_modified` is a flag that edits set (ADR 0009). An edit back to the original content leaves it set.
The table keeps a fingerprint (size, stat stamp, and content hash) of what it read or last wrote, not a copy of the bytes. `changed_on_disk()` stats first and hashes only when the size matches but the stamp does not. A missing file counts as changed. For a table that did not exist when read, only a file that now exists counts as changed.
`table.path` reports the table's current destination.

A table has no `close()`, `discard()`, or `with` support (ADR 0010 D6). A missing table that is never saved is never created. To drop pending edits, drop the model (or the root). Mutations and finalizers never write.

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
Global and project tables can have the same basename. There is no combined save-as layout.

## Limits

- `design_block_lib_table` stays thin/optional and is not a first-class surface.
- Each physical artifact writes one file. Includes and global/project tables do not form a multi-file transaction.
- Remote / plugin library types beyond ordinary path URIs are stored and
  returned, but path resolution still treats `uri` as a filesystem path after
  expansion.

## Errors

- `InvalidLibraryTableError`: unreadable or malformed table structure.
- `MissingLibraryError` (a `KeyError`): nickname not found for direct selection or root lookup.
- `AmbiguousLibraryError`: repeated direct nickname on an editing target. Effective resolution still takes the last winning leaf.
- `LibraryTableLifecycleError`: a stale entry whose row was deleted.
- `LibraryTablesError`: shared base; also raised by `resolved_path`, `included_table`, and `add` on a table that did not join a root, and by `uri_to_path` for a relative URI with no base directory.
- Ordinary `ValueError` for empty nicknames/URIs and duplicate add/rename targets.
- Ordinary `OSError` subclasses for filesystem failures.

## Tests

Donor gates from EagleLib2KiCad environment tests plus nested-table cases live in
`tests/functional/test_library_tables.py`; project-shadow cases are unit gates in
`tests/unit/test_table_set.py` until #93. `LibraryTable.load` gates are in `tests/functional/test_model_load.py`; `LibraryTable.empty` gates are in `tests/functional/test_level0_files.py`. Discovery, `path_to_uri`, `uri_to_path`, and `table.add` gates
are in `tests/functional/test_library_discovery.py`.

```bash
uv run python -m unittest discover -s tests -q
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy --strict --follow-untyped-imports src/kicad_primitives
```

The normal suite needs no KiCad install or donor checkout after package
installation.
