# The KiCad root and library collections

## Scope

`kicad_primitives.kicad` is level 1 ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D4): what KiCad requires. It creates and manages the in-memory model that a client works in.

- `KiCad` is the root model: the settings (`kicad_common.json`), the global symbol and footprint tables, and the path variables.
- `KiCad.begin(...)` joins parts that are already loaded. It loads no files. `KiCad.load()` is the convenience built on it.
- `root.symbol_libraries` and `root.footprint_libraries` reach libraries through the model: by nickname on first use, or by path.
- `LoadedFootprintLibrary` is a footprint library inside the model: the directory's table of contents plus one live footprint per file.
- `kicad_version()` and `config_dir()` find the version and the configuration directory ([settings.md](settings.md#the-configuration-directory-level-1)).

Projects join the root in [#93](https://github.com/plocher/kicad-primitives/issues/93) (`root.add(project)`). Until then, the root has only global tables. Level-0 files: [tables.md](tables.md), [symbol-libraries.md](symbol-libraries.md), [footprint-libraries.md](footprint-libraries.md), [settings.md](settings.md).
The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported:** `KiCad.begin(settings, symbol_table, footprint_table, *, environment=None, base_directory=None)`; `KiCad.load(config_home=None, version=None, *, kicad_cli=None, use_cache=True)`; `settings`, `config_dir`, `path_variables`, `base_directory`, `symbol_table`, `footprint_table`, `symbol_tables`, `footprint_tables`, `symbol_libraries`, `footprint_libraries`.
- **Supported, collections:** `nicknames`, `entries`, `entry(nickname)`, `nickname in coll`, `coll[nickname]`, `coll.load(path)`, `coll.nickname_of(library)`, `coll.loaded`; `footprint_libraries.is_modified`.
- **Supported, `LoadedFootprintLibrary`:** `LoadedFootprintLibrary.load(path)`; `contents`, `path`, `name`, `footprint(name)`, `footprints`, `is_modified`, `rename(old, new)`, `save(name)`, `delete(name)`.
- **Supported, tables and registration:** `root.scope_of(table)`; `coll.add(library, nickname=None, *, table=None)` ([Register a library](#register-a-library)). A level-0 table carries no membership; the root keeps it.
- **Later work:** project tables over global tables, `root.add(project)`, and `root.load_project(ref)` (#93).

## Begin and load

```python
from kicad_primitives.kicad import KiCad
from kicad_primitives.settings import Settings
from kicad_primitives.tables import LibraryTable

# Level 0, then the level-1 join. begin() loads no files.
config = Path("/path/to/kicad/10.0")
root = KiCad.begin(
    Settings.load(config / "kicad_common.json"),
    LibraryTable.load(config / "sym-lib-table"),
    LibraryTable.load(config / "fp-lib-table"),
    environment={},                 # tests: no environment variables
    base_directory=config,          # tests: an explicit base for relative URIs
)
root = KiCad.begin(settings, symbol_table, footprint_table)   # process environment and CWD

# The convenience gives the same result:
root = KiCad.load()                  # may run kicad-cli --version
root = KiCad.load("/path/to/kicad/10.0")
```

`KiCad.begin` loads no files:

- The settings give the `kicad_common.json` path variables. The settings file's directory is the config directory, for `KICAD_CONFIG_HOME` and the `KICADn_*` directory aliases.
- The two tables join as the global tables. A table that already joined a root is refused (`ValueError`), and so is a table of the wrong kind.
- `environment` is an environment map whose `KICAD*` keys override, as in KiCad. `None` (the default) reads the process environment once, in `begin`, and keeps it. `{}` means no environment variables; tests pass `{}`.
- `base_directory` is the base for relative URIs. `None` (the default) reads the process working directory once, in `begin`, and keeps it, as KiCad uses the working directory. Tests pass an explicit directory.
- Nested table files load on first use, not in `begin`.

`KiCad.load(config_home=None, version=None, *, kicad_cli=None, use_cache=True)` does the level-0 steps:

1. The config directory is `config_home`, or `config_dir(version, kicad_cli=kicad_cli, use_cache=use_cache)`. That call can run `kicad-cli --version` (cached per process) (the full version order of [settings.md](settings.md#the-configuration-directory-level-1)).
2. It loads `kicad_common.json`, `sym-lib-table`, and `fp-lib-table`. A missing file gives an empty model, so an empty directory works. An invalid `kicad_common.json` raises `InvalidSettingsError`.
3. It calls `begin` with the defaults, so the process environment and working directory apply.

Path variables, later wins: the `kicad_common.json` variables; the synthetic `KICAD_CONFIG_HOME`; the `KICADn_*` directory aliases from `KICADn_MODEL_DIR`; the environment keys that start with `KICAD`, plus `KIPRJMOD`; the aliases again.

## Libraries through the model

```python
symbols = root.symbol_libraries
print(symbols.nicknames)               # loads no library
entry = symbols.entry("Device")        # the winning registration: path, scope, table
device = symbols["Device"]             # loads here, on first use
assert symbols["Device"] is device     # the same object after
part = device.symbol("R")              # parts by name, as before

extra = symbols.load("/path/to/Extra.kicad_sym")   # by path
assert symbols.nickname_of(extra) is None          # not in a table
symbols.add(extra)                                  # pending row in the global table; nickname "Extra"
assert symbols.nickname_of(extra) == "Extra"
root.symbol_table.save()                            # writes the table file
```

- `nicknames` are the leaf nicknames after nested `Table` expansion, sorted. Listing loads no library file.
- `entries` lists every leaf registration in expansion order. A nickname can appear more than once; `entry(nickname)` picks the winner as KiCad does: the last expanded leaf wins. Each `LibraryEntry` has `nickname`, `uri`, `resolved_path`, `scope`, `table_path`, `entry_type`, `options`, and `descr`.
- `coll[nickname]` loads the library on first use and returns the same object after. A missing nickname raises `MissingLibraryError` (a `KeyError`).
- `coll.load(path)` returns the library at that path. A library already in the collection at that path, by nickname or by path, is returned again. Otherwise it joins, marked as not in a table. No table changes.
- `nickname_of(library)` gives the nickname whose winning registration is that library, or `None`. Pending table edits count.
- Inside one root, a part reached twice is the same object. Two roots are two models.

### Register a library

```python
entry = root.symbol_libraries.add(library)                 # global table, nickname = file stem
entry = root.footprint_libraries.add(fp_lib, "Mine", table=root.footprint_table)
print(root.scope_of(root.symbol_table))                    # "global"
```

`coll.add(library, nickname=None, *, table=None)` registers a library on a table of this root, in memory. `table` defaults to the root's global table of that kind; any table in `root.symbol_tables` or `root.footprint_tables` may be named. The nickname defaults to the library's name, as KiCad does: the `.kicad_sym` file stem or the `.pretty` directory name without its suffix. The URI takes the form that fits the table's scope (`path_to_uri`): `${KIPRJMOD}/…` for a library under the project directory of a project table (#93); else the longest matching absolute path variable; else the absolute path. The library joins the collection if it has not. The table file changes only on its `save()`. A library of the wrong kind raises `TypeError`; a table not in this root, or of the other kind, and a duplicate nickname raise `ValueError`. `root.scope_of(table)` is `"global"` or `"project"` for a table in this root, else `None`.

### Symbol libraries

A symbol library is one file, so its symbols are already parts of one level-0 model. `symbols["Device"]` returns the `SymbolLibrary` itself: `symbol(name)` returns the same object for a name, `is_modified` covers the library, and symbol rename and delete are in-memory edits of that file. The collection adds nothing to the library model.

### Footprint libraries

A footprint library is a directory of files, so membership is level 1. `footprints["Resistor_SMD"]` returns a `LoadedFootprintLibrary`. `LoadedFootprintLibrary.load(path)` makes one without a root.

```python
from kicad_primitives.kicad import LoadedFootprintLibrary

library = root.footprint_libraries["Resistor_SMD"]          # or:
library = LoadedFootprintLibrary.load("/path/to/Resistor_SMD.pretty")
print([row.name for row in library.contents.summaries])   # the level-0 table of contents
footprint = library.footprint("R_0603_1608Metric")        # read on first use
assert library.footprint("R_0603_1608Metric") is footprint
footprint.set_attribute("Value", "R_0603")
assert library.is_modified

library.rename("R_0603_1608Metric", "R_0603_Mine")   # live: a pending edit, no file changes
library.save("R_0603_Mine")                          # writes R_0603_Mine, then deletes the old file
library.rename("Legacy", "Legacy_New")               # not live: level-0 rename, now
library.delete("Legacy_New")                         # deletes the file; drops a live footprint
```

- `contents` is the level-0 `FootprintLibrary`: `summaries`, `summary(name)`, `failures`, `refresh()`, `delete()`, `rename()`.
- `footprint(name)` keeps one live `Footprint` per file while the client works. A missing file raises `KeyError`. A footprint that a client saves as another file leaves the live set.
- `footprints` lists the live footprints; `is_modified` tells whether any has an edit mark.
- `rename(old, new)` follows KiCad's footprint editor:
  - A live footprint: a pending edit, as for an open footprint in KiCad. The internal name and a Value that equalled the old name change in memory, and the edit mark is set. No file changes. Until the save, the old name is not available (`KeyError`).
  - A footprint that is not live: the level-0 `FootprintLibrary.rename` (delete the old file, then write the new one), now ([footprint-libraries.md](footprint-libraries.md#rename-a-footprint-file)).
  - A different file or live footprint with the new name raises `FileExistsError`.
- `save(name)` saves the live footprint. For a pending rename it follows KiCad's save of a renamed footprint (`pcbnew/footprint_libraries_utils.cpp`): write the new file first, then delete the old one, so a failed write loses nothing. For a case-only rename on a case-insensitive file system, both names are one file: the old name is deleted first, then the new file is written; the content stays in the live model. A name that is not live raises `KeyError`. `footprint.save()` also works for a footprint without a pending rename.
- `delete(name)` deletes the file and drops the live footprint. For a pending rename it deletes the old file. The dropped object stays a valid level-0 model; its `save()` would write the file again.
- Create and copy are level-0 sequences ([footprint-libraries.md](footprint-libraries.md#create-and-copy)).

## Limits

- No project tables yet (#93). The root resolves the global tables only.
- No lock, and no `open` or `close` (#88).
- Remote and plugin library types are stored, but resolution treats the URI as a filesystem path.
- The root does not save. Each table saves itself; a footprint saves through its own `save()` or `LoadedFootprintLibrary.save(name)`.

## Errors

- `MissingLibraryError` (a `KeyError` and a `LibraryTablesError`): no leaf has the nickname.
- `InvalidSettingsError`, `InvalidLibraryTableError`: `KiCad.load` found an invalid file.
- `KicadVersionError`: `KiCad.load` asked `kicad-cli` for its version and got none.
- `ValueError`, `TypeError`: wrong parts for `begin`; a library that is not in a collection for `nickname_of`.
- `KeyError`, `FileExistsError`: `LoadedFootprintLibrary.footprint`, `rename`, and `delete` on a missing or existing file.

## Tests

Gates for the root, the collections, and the loaded footprint library are in `tests/functional/test_kicad_root.py`. `tests/unit/test_level_imports.py` proves that `kicad_primitives.kicad` imports only public level-0 names and touches no private attribute of another object. ERC staging uses the same table set (`tests/unit/test_one_reader.py`). Resolution gates through the root are in `tests/functional/test_library_tables.py` and `tests/functional/test_table_artifacts.py`. `tests/unit/test_table_set.py` proves the internal project-over-global layering that #93 wires to `root.add(project)`.

```bash
uv run python -m unittest discover -s tests -q
```
