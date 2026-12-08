# Footprint libraries

## Scope

[ADR 0009](adr/0009-primitives-not-an-executive.md) fixes the shape of this surface.
A `.pretty` library is a directory of independent `.kicad_mod` files, not one file.
The model follows KiCad's footprint library editor: a cached table of contents on one side, one live object per footprint reached through the library model, and edit marks.

`kicad_primitives.footprints.FootprintLibrary` is the directory.
`kicad_primitives.footprints.Footprint` is one file: load, read, modify, and a bare `save()`. `validate()` and `changed_on_disk()` are separate calls ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md)).
Every public operation does one job. Nothing here runs KiCad, verifies connectivity, archives, or checks peer locks.
The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported:** `load(path)` of a directory, a new independent model on every call; cached `summaries` with explicit `refresh()`; per-file `failures`; live `footprint(name)`; `Footprint.empty(path)` for a new footprint file; immutable `Pad` values; `pad_count`, `unique_pad_count`, and `matches_filters`; attribute set, add, and delete; `validate()`; `changed_on_disk()`; bare `save()`; `save_as(path)`; immediate `create`, `copy`, `copy_from`, `delete`, and `rename`. A model has no `close()`, `discard()`, `with`, or `on_close`.
- **Defined, explicit failure:** edits, `validate()`, and writes on any format other than `20260206`; future formats on read; links and read-only files on same-location save; an existing `save_as` destination; ambiguous attribute identity; invalid names.
- **Deferred past 1.0:** pad, graphics, 3D-model, and geometry editing; fuzzy search scoring; lineage comparison (consumer logic or [#34](https://github.com/plocher/kicad-primitives/issues/34)); SVG export of footprints through this surface.

## Load

```python
from kicad_primitives.footprints import FootprintLibrary
from kicad_primitives.tables import LibraryTables

library = FootprintLibrary.load("/path/to/Resistor_SMD.pretty")
# By nickname, until library collections land (#92): resolve, then load.
tables = LibraryTables.open(config_home="/path/to/kicad/10.0")
entry = tables.resolve("Resistor_SMD", library_type="footprint")
other_model = FootprintLibrary.load(entry.resolved_path)
assert other_model is not library   # two loads are two models
```

`load(path)` takes a directory path, as a `str` or a `Path`. It consults no library table: a nickname is not a path.
The library binds to the resolved real path of the directory (`library.path`), so a library reached through a symlinked parent still creates, copies, renames, and saves-as.
Every call returns a new, independent model ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D1). There is no registry: an edit in one model does not show in another model of the same directory. A model that a client drops loses its unsaved edits.
Loading parses every `.kicad_mod` once. A directory that does not exist raises `NotADirectoryError`. `load()` is the only constructor.

### A new footprint file

```python
from kicad_primitives.footprints import Footprint

footprint = Footprint.empty("/path/to/Resistor_SMD.pretty/R_Custom.kicad_mod")
footprint.set_attribute("Description", "Custom resistor")
footprint.save()   # creates the file
```

`Footprint.empty(path)` makes a footprint model for a file that does not exist. It reads and writes nothing. The name is the file stem, as KiCad names a footprint. The content is the minimal footprint that `create` writes: Reference `REF**`, Value equal to the name, no pads, and no graphics. `save()` creates the file; until then, `changed_on_disk()` is true only when a file appears at the path. A path that does not end with `.kicad_mod`, or a stem that is not a valid name, raises `ValueError`. The model is not reached through any library model: a `FootprintLibrary` sees the file after its next `refresh()`. Library membership on the model is #92 work.

## Use

### Summaries

```python
for row in library.summaries:
    print(row.name, row.footprint_type, row.pad_count, row.unique_pad_count, row.tags)
smd = [row for row in library.summaries if row.footprint_type == "smd"]
two_pin = [row for row in library.summaries if row.unique_pad_count == 2]
candidates = [row for row in library.summaries if row.matches_filters(["R_*", "Resistor_SMD:*0603*"], nickname="Resistor_SMD")]
for failure in library.failures:
    print(failure.name, failure.error)
library.refresh()
```

`summaries` is a sorted tuple of immutable `FootprintSummary` rows, cached at load.
Clients filter and sort them as plain data without opening anything.
`name` is the file stem, which is the footprint's identity in KiCad 10.0.1. `declared_name` is the name atom inside the file; a mismatch loads under the stem, as KiCad does.
`footprint_type` is `smd`, `through_hole`, or `unspecified`; `flags` holds the other `(attr …)` tokens such as `exclude_from_bom`.
`attributes` are the `(property …)` values (`FootprintAttribute`: name, value, layer, hidden). Mandatory names (Reference, Value, Datasheet, Description) use KiCad's case-insensitive identity; custom names are case-sensitive.
`pad_count` counts every pad node, including NPTH and unnamed mechanical pads. A pad without a `(layers …)` node keeps KiCad's default layer set (`*.Cu *.Mask` for through-hole and NPTH, `F.Cu F.Paste F.Mask` for SMD and connect; `pcbnew/pad.cpp:107, 368-389`).
`unique_pad_count` is KiCad 10.0.1 `FOOTPRINT::GetUniquePadCount(DO_NOT_INCLUDE_NPTH)`: unique non-empty numbers on pads with at least one copper layer, NPTH excluded. A ganged number such as `A1_B12` counts once. This is the count KiCad's pin-count filter uses.
`matches_filters(patterns, nickname=None)` applies symbol `ki_fp_filters` as KiCad does: anchored, case-insensitive wildcards (`?`, `*`); a pattern with `:` is matched against `nickname:name`. No patterns means every footprint matches.

A file that does not read as a footprint fails for that footprint only. It appears in `failures` with its error text; the rest of the library loads. A dangling `.kicad_mod` link is listed and reported the same way, as KiCad lists it.
Nothing refreshes by itself. `refresh()` rescans the directory and re-parses files whose size, mtime, or inode changed; new files appear and deleted files disappear. Live footprints are not touched.

### Live footprints

```python
footprint = library.footprint("R_0603_1608Metric")
print(footprint.description, footprint.version, footprint.flags)
for pad in footprint.pads:
    print(pad.number, pad.pad_type, pad.shape, pad.x, pad.y, pad.rotation, pad.width, pad.height, pad.layers, pad.drill)
print(footprint.attribute("Value").value)
assert library.footprint("R_0603_1608Metric") is footprint
```

`footprint(name)` reads the file from disk on first use. Inside one library model, later calls return the same object (ADR 0010 D4); a new library load reads it again. A missing file raises `KeyError`; an unreadable file raises its parse error.
`Pad` and `PadDrill` are immutable values: number, type token, shape, position, rotation (0 when absent), size, layers, and drill (`width`, `height`, `oval`). `pad.on_copper` tells whether any layer is copper.
`footprint.summary` is a row for the current in-memory content; `library.summary(name)` is the cached row from disk.

### Edit, validate, save

Work on a disposable copy while trying the recipe.

```python
footprint = library.footprint("R_0603_1608Metric")
footprint.set_attribute("Value", "R_0603")          # create if absent, update if different, no-op if equal
footprint.add_attribute("MPN", "RC0603FR-0710KL")   # create only; hidden, on F.Fab
footprint.delete_attribute("MPN")
assert footprint.is_modified and library.is_modified
preview = footprint.to_bytes()      # No disk write.
footprint.validate()                # Optional: format, re-parse, encodability, destination. No KiCad.
footprint.changed_on_disk()         # Optional: True when the file changed since it was read.
footprint.save()                    # One file. Checks nothing.
footprint.save_as("/path/to/Other.pretty/R_0603.kicad_mod")   # write and rebind only
```

Edits replace only the nodes they mean to. A changed value replaces its value atom; an inserted attribute follows the last attribute in the file's indent style with `(at 0 0 0)`, `(layer "F.Fab")`, `(hide yes)`, and a default font; a deleted attribute takes only its node and leading separator. Everything else round-trips byte for byte.
`is_modified` is a flag: a real change sets it, an equal-value set leaves it alone, a successful save clears it. The footprint keeps a fingerprint of the file it read or last wrote (size, stat stamp, and content hash), not a copy of the bytes. `changed_on_disk()` uses it: a stat decides first, and the file is hashed only when the size is equal and the stamp differs. A missing file counts as changed.

`validate()` raises `UnsupportedOperationError` for a format other than `20260206` or a destination that is a link or multiply linked file, `InvalidFootprintError` when the pending source does not parse back as one footprint, `UnicodeEncodeError` for unencodable content, `PermissionError` for a destination or directory without write permission, and other `OSError` subclasses for a missing or symlinked destination directory. `validate()` writes nothing, so a client dry run is validate without save. `save()` does not call it.

`save()` writes the file and checks nothing (ADR 0010 D3). Every call replaces the whole file with `to_bytes()`, also when the footprint has no edits (then the bytes are the same). It runs no `validate()` and does not compare the disk file with the file that was read, so a change that another writer made after the read is replaced. A deleted file is written again with its old permission mode, so an unchanged model is not lost. Call `changed_on_disk()` and `validate()` first when you want that protection. The write promises that stay:
- **No partial file.** The write is a same-directory temporary file renamed into place; a failed write leaves the original untouched.
- **No stray KiCad files.** The temporary name is a dotfile with a `.tmp` suffix.
- **No backup.** KiCad writes no backup when it saves a footprint, and neither does this.
Links and files without write permission are refused, not bypassed; fork them with `save_as`.

`save_as(path)` writes one new `.kicad_mod` and rebinds the footprint only after success. It runs `validate(path)` before it writes. As KiCad's Save As does, the written content carries the new stem as its internal name, and as its Value when the Value equalled the old stem; a failed save-as leaves the pending content, name, and path as they were. The destination must not exist; its parent must be an existing, writable, non-symlink directory. The original file is not changed.
Save-as writes and rebinds, and nothing else. At level 0 a footprint is a file and a library is a directory, so save-as makes no library membership decision (owner, #90); membership in a loaded library model is level-1 work ([#92](https://github.com/plocher/kicad-primitives/issues/92)). There is no `footprint.library` property.
After a save-as, the footprint leaves the live set of the library model it was reached through. `library.footprint(old_name)` then reads the unchanged original from disk, as a second document. `library.footprint(new_name)`, for a file in that directory, reads the new file from disk as a new object. Another loaded library model sees the new file after its `refresh()`.

### Directory operations

```python
library.create("New_Part")                   # minimal format-20260206 file, now
library.copy("R_0603_1608Metric", "R_0603_Custom")
other = FootprintLibrary.load("/path/to/Other.pretty")
library.copy_from(other, "C_0402_1005Metric", "C_0402")
library.rename("R_0603_Custom", "R_0603_Mine")
library.delete("New_Part")
```

These take effect at once; they are not content edits and set no edit mark.
`create` writes Reference `REF**`, Value equal to the name, no pads, and no graphics. KiCad 10.0.1 loads it and adds its own defaults on resave.
`copy` and `copy_from` read the source file from disk, not a live footprint's pending edits, and rewrite the internal name and a Value that equalled the source name, as KiCad's duplicate does.
`rename` follows KiCad: write the new file with the internal name and a matching Value rewritten, then delete the old file. A live footprint is rebound to the new path with the same rewrite applied to its pending content; its edit mark is unchanged. `rename` reads the file on disk and does not compare it with the file the live footprint read (ADR 0010). After a rename over a file that changed on disk, the live footprint keeps its pending content, and a later bare `save()` writes it over the new file. Call `footprint.changed_on_disk()` before the rename when that matters. If deleting the old file fails after the new one was written, both files exist and `refresh()` lists both; nothing is lost.
`delete` removes the file; a live footprint for it becomes stale and raises `FootprintLifecycleError`.
Existing destinations raise `FileExistsError`; missing sources raise `KeyError`; names with path separators, `:`, NUL, or surrounding whitespace raise `ValueError`.

### No close

A library model and its footprints have no `close()`, `discard()`, `with`, or `on_close` ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D6). The library has nothing of its own to write. To keep edits, call each modified footprint's `save()`; `library.footprints` lists the live ones and `library.is_modified` tells whether any has an edit mark. To drop edits, drop the model. To read the files again, load a new model.

## Limits

- Pads, graphics, 3D models, and geometry are read-only values on this surface.
- Tags and description are read-only text; `(descr …)` and `(tags …)` are not attributes.
- The library caches summaries; it does not watch the directory. Call `refresh()` for a current view.
- Fuzzy search, lineage comparison, and nickname choice are client logic. Discovery and URI spelling are on [tables.md](tables.md).
- No public parser, span, node, or `cli` module types.

## Errors

Exported from `kicad_primitives.footprints`:
- `InvalidFootprintError`: invalid syntax or required structure.
- `UnsupportedOperationError`: read-only or future format, duplicate `add_attribute` identity, or an unsafe same-location target (link, multiply linked file).
- `AmbiguousFootprintAttributeError`: repeated attribute identity on an edit or lookup.
- `FootprintLifecycleError`: a footprint that `delete` removed.
- `FootprintLibraryError`: shared base for the footprint errors.

Missing footprint or attribute lookup raises `KeyError`; existing destinations raise `FileExistsError`; a bad name or a direct constructor call raise `ValueError`/`TypeError`; other filesystem errors are ordinary `OSError` subclasses.

## Tests

The normal suite needs no KiCad install:

```bash
uv run python -m unittest discover -s tests -q
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy --strict --follow-untyped-imports src/kicad_primitives
```

Fixtures are hand-written format-20260206 files in `tests/fixtures/footprints/Fixture.pretty` (NPTH, mechanical `MP`, ganged `A1_B12`, oval drill, paste-only pad, mismatched internal name, legacy format, future format, broken file). Read-model gates are in `tests/functional/test_footprint_libraries.py`; edit and persistence gates in `tests/functional/test_footprint_persistence.py`. The EagleLib2KiCad enumeration assertions (stem identity, sorted listing, raw pad count) are lifted there.

The opt-in native gate takes explicit `.pretty` paths, a new output directory, and an explicit `--kicad-cli`. It edits, creates, copies, and renames in a disposable copy and then renders the copy with `kicad-cli fp export svg`:

```bash
python tests/verify_footprint_libraries.py \
  --output /private/tmp/kp-fp-gate \
  --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli \
  tests/fixtures/footprints/Fixture.pretty \
  /Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints/Resistor_SMD.pretty
```

The output directory must be a real path (macOS `/tmp` is a symlink and the writer refuses symlinked parents). Recorded KiCad 10.0.1 run: the fixture library (6 readable files plus created and renamed, 2 reported failures) and `Resistor_SMD.pretty` (67 plus created and renamed) rendered every footprint; every edit was an exact delta; originals were unchanged.
