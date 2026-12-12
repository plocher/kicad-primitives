# Footprint libraries

## Scope

[ADR 0009](adr/0009-primitives-not-an-executive.md) and [ADR 0010](adr/0010-load-save-locks-and-three-levels.md) fix the shape of this surface.
A `.pretty` library is a directory of independent `.kicad_mod` files, not one file.
This page is level 0 (ADR 0010 D3): one file and one model, one job per call.

- `kicad_primitives.footprints.Footprint` is one file: load, read, modify, and a bare `save()`. `validate()` and `changed_on_disk()` are separate calls.
- `kicad_primitives.footprints.FootprintLibrary` is the directory: its table of contents (names, summaries, files that failed to read), an explicit re-read, and delete and rename of one file.

Library membership is not a level-0 fact. "Footprint `bar` is in library `baz`" means only that `bar.kicad_mod` is in `baz.pretty`; nobody has to have `baz` loaded (owner, #100). Live footprints per library, a library-wide edit mark, and handle updates on rename and delete are level 1: `LoadedFootprintLibrary` ([kicad.md](kicad.md#footprint-libraries)).
Nothing here runs KiCad, verifies connectivity, archives, or checks peer locks.
The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported, `Footprint`:** `Footprint.load(path)`, a new independent model on every call; `Footprint.empty(path)` for a new file; immutable `Pad` values; `pad_count`, `unique_pad_count`, and `matches_filters`; attribute set, add, and delete; `rename(new_name)` in memory; `validate()`; `changed_on_disk()`; bare `save()`; `save_as(path)`.
- **Supported, `FootprintLibrary`:** `load(path)` of a directory, a new independent model on every call; cached `summaries` and `summary(name)`; per-file `failures`; explicit `refresh()`; `delete(name)`; `rename(old, new)`.
- **Sequences, not primitives:** create and copy (see [Create and copy](#create-and-copy)).
- **Defined, explicit failure:** edits, `validate()`, and writes on any format other than `20260206`; future formats on read; links and read-only files on same-location save; an existing `save_as` destination; ambiguous attribute identity; invalid names.
- **Deferred past 1.0:** pad, graphics, 3D-model, and geometry editing; fuzzy search scoring; lineage comparison (consumer logic or [#34](https://github.com/plocher/kicad-primitives/issues/34)); SVG export of footprints through this surface.
- A model has no `close()`, `discard()`, `with`, or `on_close`.

## Load

```python
from kicad_primitives.footprints import Footprint, FootprintLibrary

footprint = Footprint.load("/path/to/Resistor_SMD.pretty/R_0603_1608Metric.kicad_mod")
library = FootprintLibrary.load("/path/to/Resistor_SMD.pretty")
assert FootprintLibrary.load(library.path) is not library   # two loads are two models
# By nickname, with live footprints, through the level-1 root (docs/kicad.md):
# KiCad.load().footprint_libraries["Resistor_SMD"].footprint("R_0603_1608Metric")
```

`Footprint.load(path)` reads one `.kicad_mod` file. Every call reads the file again and returns a new, independent model ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D1): an edit in one model does not show in another model of the same file. A model that a client drops loses its unsaved edits. A path that does not end with `.kicad_mod` raises `ValueError`; a missing file raises `FileNotFoundError`; an unreadable file raises its parse error.

`FootprintLibrary.load(path)` takes a directory path, as a `str` or a `Path`. It consults no library table: a nickname is not a path.
The library binds to the resolved real path of the directory (`library.path`).
Loading parses every `.kicad_mod` once into the table of contents. A directory that does not exist raises `NotADirectoryError`. `load()` is the only constructor.
To load a footprint that a summary lists, use its path: `Footprint.load(library.summary(name).path)`.

### A new footprint file

```python
from kicad_primitives.footprints import Footprint

footprint = Footprint.empty("/path/to/Resistor_SMD.pretty/R_Custom.kicad_mod")
footprint.set_attribute("Description", "Custom resistor")
footprint.save()   # creates the file
```

`Footprint.empty(path)` makes a footprint model for a file that does not exist. It reads and writes nothing. The name is the file stem, as KiCad names a footprint. The content is what KiCad 10 writes for a new footprint: Reference `REF**`, Value equal to the name, hidden empty Datasheet and Description, a new UUID on each field, `duplicate_pad_numbers_are_jumpers no`, no pads, and no graphics. `save()` creates the file; until then, `changed_on_disk()` is true only when a file appears at the path. A path that does not end with `.kicad_mod`, or a stem that is not a valid name, raises `ValueError`. A loaded `FootprintLibrary` sees the file after its next `refresh()`.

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
Nothing refreshes by itself. `refresh()` rescans the directory and re-parses files whose size, mtime, or inode changed; new files appear and deleted files disappear. A loaded `Footprint` is not touched; its `changed_on_disk()` tells whether its file changed.

### Read one footprint

```python
footprint = Footprint.load(library.summary("R_0603_1608Metric").path)
print(footprint.description, footprint.version, footprint.flags)
for pad in footprint.pads:
    print(pad.number, pad.pad_type, pad.shape, pad.x, pad.y, pad.rotation, pad.width, pad.height, pad.layers, pad.drill)
print(footprint.attribute("Value").value)
```

`Pad` and `PadDrill` are immutable values: number, type token, shape, position, rotation (0 when absent), size, layers, and drill (`width`, `height`, `oval`). `pad.on_copper` tells whether any layer is copper.
`footprint.summary` is a row for the current in-memory content; `library.summary(name)` is the cached row from disk.

### Edit, validate, save

Work on a disposable copy while trying the recipe.

```python
footprint = Footprint.load("/path/to/Resistor_SMD.pretty/R_0603_1608Metric.kicad_mod")
footprint.set_attribute("Value", "R_0603")          # create if absent, update if different, no-op if equal
footprint.add_attribute("MPN", "RC0603FR-0710KL")   # create only; hidden, on F.Fab, new UUID, in KiCad's field order
footprint.delete_attribute("MPN")
assert footprint.is_modified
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
Save-as writes and rebinds, and nothing else. At level 0 a footprint is a file and a library is a directory, so save-as makes no library membership decision (owner, #90). There is no `footprint.library` property. A loaded `FootprintLibrary` sees the new file after its `refresh()`.

### Delete

```python
library.delete("New_Part")
```

`delete(name)` removes `<name>.kicad_mod` from the directory now and drops its row from the table of contents. It sets no edit mark. A loaded `Footprint` model of that file is not told: its `changed_on_disk()` becomes true, and a later `save()` writes the file again. A missing file raises `KeyError`; a name with a path separator, `:`, NUL, or surrounding whitespace raises `ValueError`.

### Rename one footprint in memory

```python
footprint = Footprint.load(pretty / "R_0603_Custom.kicad_mod")
footprint.rename("R_0603_Mine")   # memory only
print(footprint.name, footprint.path)   # R_0603_Mine, .../R_0603_Mine.kicad_mod
footprint.save()                  # writes R_0603_Mine.kicad_mod; the old file stays
```

`footprint.rename(new_name)` is KiCad's rename of an open footprint: the internal name becomes the new name, a Value that equalled the old name follows it, and the edit mark is set. No file changes. A footprint's name is its file stem, so the model binds to `<directory>/<new_name>.kicad_mod` at once, and `save()` writes that file (KiCad: the name changes now, the file follows at save). The old file is not touched; delete it with `library.delete(old)` when wanted, or use `library.rename` below. Like any bare `save()`, a later `save()` overwrites a file that already has the new name, and the old file stays until the client deletes it; `FootprintLibrary.rename` and `LoadedFootprintLibrary.rename` handle both (owner, 2026-12-08). A rename to the current name is a no-op; an invalid name raises `ValueError`.

### Rename a footprint file

```python
library.rename("R_0603_Custom", "R_0603_Mine")
library.rename("r_0603_mine", "R_0603_Mine")   # a case-only rename works too
```

`library.rename(old, new)` follows KiCad's rename of a footprint that is not open (`pcbnew/tools/footprint_editor_control.cpp`, `FOOTPRINT_EDITOR_CONTROL::RenameFootprint`): it loads the old file, applies `footprint.rename(new)`, deletes the old file, and then saves the new file atomically with the old permission mode. The delete comes first, so a case-only rename works on a case-insensitive file system, where both names are one file. Other bytes are preserved. The table of contents follows at once.

- A missing old file raises `KeyError`. A different file that already has the new name raises `FileExistsError`. An old file that does not read as a footprint raises its parse error. In these cases nothing changes.
- If the write fails after the delete, `FootprintRenameError` (a `FootprintLibraryError` and an `OSError`) carries the renamed bytes in `content` and the target in `path`, with the cause chained. Nothing is lost silently.
- Rename touches no loaded `Footprint` model. A model of the old file keeps its path; its `changed_on_disk()` becomes true. At level 1, `LoadedFootprintLibrary.rename` updates live footprints ([kicad.md](kicad.md#footprint-libraries)).

### Create and copy

These are sequences of the calls above, not primitives (owner, #100).

```python
pretty = library.path

# Create: an empty model, then save-as, which refuses an existing file.
Footprint.empty(pretty / "New_Part.kicad_mod").save_as(pretty / "New_Part.kicad_mod")

# Copy: load, then save-as. The destination can be in any directory.
Footprint.load(pretty / "R_0603_1608Metric.kicad_mod").save_as(pretty / "R_0603_Custom.kicad_mod")

library.refresh()   # the table of contents sees the new files
```

- Create with `save_as` refuses an existing file. `Footprint.empty(path).save()` writes over an existing file, because a bare save checks nothing.
- Copy takes the internal-name rewrite from `save_as`: the new stem becomes the internal name, and a Value that equalled the old stem follows it, as KiCad's duplicate does. Other bytes are preserved.
- Copy reads the file on disk. To copy a model's pending edits instead, call `save_as` on that model.

### No close

A library model and a footprint model have no `close()`, `discard()`, `with`, or `on_close` ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D6). The library has nothing of its own to write. To keep edits, call the footprint's `save()`. To drop edits, drop the model. To read the file again, load a new model.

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
- `FootprintLibraryError`: shared base for the footprint errors.

A missing footprint file raises `FileNotFoundError`; a missing attribute, summary, or `delete` target raises `KeyError`; existing destinations raise `FileExistsError`; a bad name or a direct constructor call raise `ValueError`/`TypeError`; other filesystem errors are ordinary `OSError` subclasses.

## Tests

The normal suite needs no KiCad install:

```bash
uv run python -m unittest discover -s tests -q
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy --strict --follow-untyped-imports src/kicad_primitives
```

Fixtures are hand-written format-20260206 files in `tests/fixtures/footprints/Fixture.pretty` (NPTH, mechanical `MP`, ganged `A1_B12`, oval drill, paste-only pad, mismatched internal name, legacy format, future format, broken file). Load, table-of-contents, delete, rename, and create/copy sequence gates are in `tests/functional/test_footprint_libraries.py`; edit and persistence gates in `tests/functional/test_footprint_persistence.py`. The EagleLib2KiCad enumeration assertions (stem identity, sorted listing, raw pad count) are lifted there.

The opt-in native gate takes explicit `.pretty` paths, a new output directory, and an explicit `--kicad-cli`. It edits, runs the create and copy sequences, and renames, in a disposable copy, and then renders the copy with `kicad-cli fp export svg`:

```bash
python tests/verify_footprint_libraries.py \
  --output /private/tmp/kp-fp-gate \
  --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli \
  tests/fixtures/footprints/Fixture.pretty \
  /Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints/Resistor_SMD.pretty
```

The output directory must be a real path (macOS `/tmp` is a symlink and the writer refuses symlinked parents). Recorded KiCad 10.0.1 run (2026-12-08, level-0 sequences): the fixture library (6 readable files plus created and renamed, 2 reported failures) and `Resistor_SMD.pretty` (67 plus created and renamed) rendered every footprint; every edit was an exact delta; originals were unchanged.

### KiCad canonical-token gate

`tests/verify_kicad_tokens.py` is the opt-in gate for write contract part 1 (ADR 0003 amendment 2026-11-11): each created or changed node is what KiCad itself writes. It needs `kicad-cli`; the normal suite does not run it.

```bash
python tests/verify_kicad_tokens.py \
  --output /private/tmp/kp-token-gate \
  --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli
```

For each level-0 write, the gate re-saves a fixture copy with KiCad to get a canonical base, runs the operation and saves, re-saves a copy of the output with KiCad (`kicad-cli fp upgrade --force`), and compares the two files as token streams without whitespace or comments. Zero differences passes. The only allowed differences are listed in the gate with a reason and an exact matcher, and the gate prints each one when it applies. Today there is one reason: a model that `Footprint.empty` creates names the package as its `generator` and `generator_version`. `--case NAME` runs one case; `results.json` in the output directory records every case.

Cases: `Footprint.empty`, `set_attribute`, `add_attribute`, `delete_attribute`, `rename` then `save`, `save_as`, and `FootprintLibrary.rename`. `verify_footprint_libraries.py` proves that KiCad loads and renders the result; the token gate proves that each created node is KiCad's own form.
