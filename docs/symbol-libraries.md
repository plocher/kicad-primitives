# Symbol libraries

## Scope

[ADR 0008](adr/0008-artifact-objects-and-explicit-persistence.md) sets the package-wide artifact-object editing direction.
The library owns live editable Symbol, SymbolBody, SymbolPin, SymbolRectangle, and SymbolText objects.
Edits change pending source. Only an explicit `save()` writes that source.

`kicad_primitives.symbols.SymbolLibrary` loads one `.kicad_sym` file from an explicit path into a model ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) level 0).
It does not resolve nicknames, discover libraries, open a project, or edit schematic caches.
The optional SVG export invokes KiCad on a temporary copy.
The package remains pre-alpha (`0.0.0` informational). This is not the whole functional TOC.
Released donor dependencies wait for `1.0.0` on public PyPI ([ADR 0005](adr/0005-distribution-and-versioning.md)).

## Surface (ADR 0006 A)

- **Supported:** `load(path)`, a new independent model on every call; `empty(path)` for a library file that does not exist; declared and effective (inherited) inspection; attribute set, add, and delete; pin add, set, and delete; `ensure_body`; rectangle and body-text add, set, and delete; symbol create, rename, delete, copy, and cross-library copy; SVG export; `validate()`; bare `save()`; `changed_on_disk()`; native `.bak` `backup()`; and `save_as()`. A model has no `close()`, `discard()`, or `with` support.
- **Defined, explicit failure:** writes to formats other than `20251024`; effective resolution of derived symbols with their own bodies, missing parents, or cycles; deleting a symbol that another symbol extends; cross-library copy before its parent exists in the destination; ambiguous symbol, attribute, or pin identities.
- **Deferred past 1.0:** unit split and restructure; stroke, fill, text effects, and other graphic primitives; library discovery roots on this surface (use `find_libraries` on [tables.md](tables.md)).

## Load and inspect

```python
from kicad_primitives.kicad import KiCad
from kicad_primitives.symbols import SymbolLibrary

library = SymbolLibrary.load("Example.kicad_sym")
# By nickname, through the level-1 root model (docs/kicad.md):
device = KiCad.load("/path/to/kicad/10.0").symbol_libraries["Device"]
new = SymbolLibrary.empty("New.kicad_sym")   # no file needed; save() creates it
print(library.version)
for symbol in library.symbols:
    print(symbol.name, symbol.extends)

declared = library.symbol("Part")
for prop in declared.attributes:
    print(prop.name, prop.value, prop.is_private)

effective = library.resolve("Part")
for prop in effective.attributes:
    print(prop.name, prop.value, prop.origin_symbol)
for body in effective.bodies:
    print(body.unit, body.body_style, body.origin_symbol)
    for pin in body.pins:
        print(pin.number, pin.name, pin.electrical_type, pin.x, pin.y)
    for rect in body.rectangles:
        print(rect.start_x, rect.start_y, rect.end_x, rect.end_y)
    for text in body.texts:
        print(text.text, text.x, text.y, text.rotation)
```

`load(path)` takes a filesystem path, as a `str` or a `Path`; a relative path is relative to the process working directory. It consults no library table: a nickname is not a path. A missing file raises `FileNotFoundError`.
Every call reads the file again and returns a new, independent model. Two loads of one file are two models: an edit in one does not show in the other. Nothing is held between load and save, and there is no registry. A model that a client drops loses its unsaved edits.
Inside one model, a symbol reached twice is the same object.

`SymbolAttribute` holds one named value and its declaration provenance.
Symbol, SymbolBody, SymbolPin, SymbolRectangle, and SymbolText are stable source-backed handles.
Attributes are immutable inspection values.
`resolve()` bodies hold immutable `RectangleDefinition` and `TextDefinition` values.
KiCad stores attributes in `(property …)` nodes.
A live handle shows current values after edits and symbol renames.
A deleted symbol, pin, rectangle, or text handle raises `StaleSymbolError`, even after recreation under the same name or number.
The read-only `SymbolDefinition` from `resolve()` is an immutable inheritance view, not an editing target.
Stroke/fill, fonts, unrelated metadata, and unrecognized nodes remain in the source without a public parser escape hatch.
The service exposes attribute visibility/autoplace/position, pin position/orientation/length/shape/hidden state, and minimal rectangle/text geometry—not a full graphics or text-effects model.

`symbol(name)` is declared content, including empty values.
`resolve(name)` follows same-library parents in either file order and retains the origin of inherited attributes and bodies.
KiCad's empty mandatory-attribute and keyword/filter inheritance rules are not a generic dictionary update.
Resolution fails explicitly for missing parents, cycles, duplicate effective attribute identities, or unsupported derived definitions with their own bodies.
Declared inspection remains available when effective resolution fails.

Attributes are an ordered tuple, not a dictionary: repeated names remain visible.
`symbol.attribute(name)` returns one occurrence, raises `KeyError` if absent, and raises `AmbiguousAttributeError` if ambiguous.
Mandatory names (Reference, Value, Footprint, Datasheet, Description) use KiCad's case-insensitive identity; custom names are case-sensitive.
The `private` modifier is distinct from an attribute literally named `"private"`.

Bodies retain their `(unit, body_style)` identity.
Zero means common content, not an additional placed unit/style.
Choose the body style your client needs; do not sum alternate styles into a pin count or join pins by name alone.
There is intentionally no lossy, flattened `.pins` adapter.

`SymbolLibrary.empty(path)` makes a library model with no symbols in the write format `20251024`. It reads and writes nothing. `save()` creates the file; until then, `changed_on_disk()` is true only when a file appears at the path.

## Edit, preview, save

Work on a disposable copy while trying the recipe.

```python
from kicad_primitives.symbols import SymbolLibrary

library = SymbolLibrary.load("Example.kicad_sym")
part = library.symbol("Part")
part.set_attribute("Description", 'Updated description with "quotes"')
assert part.attribute("Description").value == 'Updated description with "quotes"'
part.set_attribute("Role", "DEVICE")
part.add_attribute("KLC_S3.3", "reason", private=True)
part.delete_attribute("Role")
body = part.body(1, 1)
pin = body.add_pin("2", "OUT", "output", x=5.08, y=0.0, rotation=180.0, length=2.54)
pin.set(name="Y", hidden=True)
pin.delete()
shared = part.ensure_body(0, 1)  # shared body, not artwork copied into every unit
box = shared.add_rectangle(start=(-2.54, 2.54), end=(2.54, -2.54))
label = shared.add_text("LABEL", x=0.0, y=3.81)
box.set(end=(5.08, -2.54))            # only the changed atoms
label.set(text="NEW", rotation=90.0)  # effects stay unchanged
shared.texts[0].delete()              # handle becomes stale
library.export_svgs("/tmp/symbol-svgs")  # kicad-cli inspection hook; optional kicad_cli=
library.create_symbol("Empty")
library.create_symbol("Child", extends="Part")
library.copy_symbol("Part", "PartCopy")
other = SymbolLibrary.load("Other.kicad_sym")
other.copy_symbol_from(library, "Part", "Imported")  # parent must exist if extends
library.rename_symbol("PartCopy", "Part2")
library.delete_symbol("Empty")
preview = library.to_bytes()  # No disk write.
library.validate()           # Optional: content can be written. No write, no KiCad.
if library.changed_on_disk():  # Optional: someone else wrote the file.
    raise RuntimeError("changed on disk")
library.backup()             # Optional: copy the disk bytes to Example.bak.
library.save()               # Bare write to the loaded path. Checks nothing.
# Not saving `other` is how to abandon its import: drop the model.
```

`create_symbol(name, extends=None)` writes KiCad 10's new symbol: the flags (`exclude_from_sim no`, `in_bom yes`, `on_board yes`, `in_pos_files yes`, `duplicate_pin_numbers_are_jumpers no`) for a root symbol, the five mandatory attributes with empty values, and `embedded_fonts no`. In a derived symbol an empty mandatory attribute inherits the parent's value, as KiCad's `LIB_SYMBOL::Flatten` does; `resolve` follows that rule.
New symbols (`create_symbol`, `copy_symbol`, `copy_symbol_from`) go where KiCad's save puts them: by inheritance depth, then by name in code-point order. `rename_symbol` moves the renamed symbol to that place, because the symbol is in the rename's scope. Other symbols never move.

`Symbol.set_attribute(name, value)` creates a missing declared attribute, updates a different value, or preserves equal-value bytes exactly.
`add_attribute` inserts a new declared attribute where KiCad's save puts it: mandatory attributes in KiCad's order (Reference, Value, Footprint, Datasheet, Description), then other attributes after the last one, before the legacy `ki_locked`, `ki_keywords`, and `ki_fp_filters` attributes.
Optional `private=True` writes the KiCad private modifier.
Inserted nodes are KiCad 10's form: `(at 0 0 0)`, `(show_name no)`, `(do_not_autoplace no)`, and the default 1.27 mm font; Footprint, Datasheet, and Description are hidden. They match the symbol's newline and indent style when the definition is multi-line; compact single-line symbols stay single-line.
`delete_attribute` removes one unambiguous declared attribute and its leading separator.

`Symbol.body(unit, body_style)` selects a declared body.
`SymbolBody.add_pin` creates a pin there. `SymbolBody.pin(number)` selects a live pin for `set()` or `delete()`.
They do not create bodies, collapse alternate body styles, or edit a parent.
`add_pin` requires coordinates (`x`, `y`); optional `rotation` (default `0`), `length` (default `2.54`), `shape` (default `"line"`), and `hidden`.
`SymbolPin.set()` updates only the fields you pass. Equal values are a lexical no-op.
Pin electrical type and shape must be single sexpr tokens (no spaces).
Duplicate pin numbers on the same body fail on insert; ambiguous numbers fail on edit/delete.

Graphics **B anchors** (not full artwork-editor parity):
`ensure_body` creates an empty `(unit, body_style)` body when missing (no-op when present).
Prefer **unit 0** for shared boxes/text instead of copying the same artwork into every placed unit.
`SymbolBody.add_rectangle` and `add_text` insert geometry and text on that body and return live handles. A new rectangle has KiCad's default stroke and no fill; new text and new pin names and numbers have the default 1.27 mm font.
New pins, rectangles, and text go where KiCad's save puts them: shapes, then text, then pins; shapes and text by position, pins by number (KiCad's `StrNumCmp`), then position. Existing items never move. So a new handle can come before older handles in `rectangles` and `texts`; the older handles stay valid.
`SymbolBody.rectangles` and `texts` return live `SymbolRectangle` and `SymbolText` handles in source order.
`SymbolRectangle.set(start=, end=)` changes start and/or end points.
`SymbolText.set(text=, x=, y=, rotation=)` changes the text value, position, and/or rotation.
`SymbolText.rotation` is the raw number in the file's `at` node. The package does not convert units.
KiCad symbol files can store body text angles in tenths of a degree, for example `900` for 90 degrees. `set(rotation=)` writes the given number unchanged.
Pass at least one argument. Equal values are lexical no-ops, even when source spelling differs (for example `-2.540`).
Changed values replace only the target atoms. Stroke, fill, effects, and unrelated bytes stay unchanged.
`delete()` removes one node and its leading separator, then makes that handle stale.
These nodes have no UUID. A handle is identified by its ordinal among the same kind on its body.
Package edits keep that ordinal stable: inserts append, and a handle delete shifts later handles of the same body.
If the count of a kind on a body drops in any other way, all handles of that kind on that body become stale rather than guess a match.
`export_svgs` writes SVG via private `kicad-cli` discovery (explicit path, `KICAD_CLI`, platform defaults, `PATH`); it exports current in-memory bytes through a temp file. It is an inspection hook for contact-sheet style checks, not an HTML product.

Private modifiers, placement/effects on untouched attributes, other definitions, newline spelling, and unrelated bytes survive unchanged.
Setting an already equal value is a lexical no-op, even if its source escape spelling is noncanonical.
Each changed edit reparses before further queries/edits; callers never manage spans.
Edits are all-or-nothing in memory, not a public multi-edit transaction.

`set_attribute` always targets this symbol's declaration, including when a parent provides an inherited value.
Use `add_attribute` for create-only behavior or a private modifier.
`add_attribute` fails when the identity already exists (including mandatory case-insensitive clashes).
No parent is edited implicitly. Deleting a local override leaves any inherited effective value visible through `resolve()`.
Same-library create/rename/delete/copy are supported; rename rewrites body names and in-library `extends`.
Delete refuses when another symbol still extends the target.
Cross-library `copy_symbol_from` copies a declared definition into this library;
`extends` is kept and the parent must already exist in the destination (copy
parents first). Path discovery may use library tables; this method takes loaded
libraries only.
Unit restructuring beyond `ensure_body` remains outside this surface.
Changing a declared empty mandatory attribute changes its declared value; inspect `resolve()` separately to understand the effective inherited value.
Generic attribute values are not validated against Railroad or procurement policy.

Writes support library format `20251024` (KiCad 10), not the generator-version string.
Older compatible structures can be inspected read-only; the older donor fixture is covered, not every historical variation.
Future formats and older-format writes fail explicitly. A read-only library can still be previewed with `to_bytes()`.
Invalid UTF-8, malformed required structure, non-finite coordinates, or ambiguous edit targets fail rather than silently dropping content.
Replacement values must be strings without NUL and must encode as UTF-8.

## Limits

- No discovery roots, project open, or schematic cache edit on this surface. To load by nickname, use the root model's `symbol_libraries` ([kicad.md](kicad.md)); `find_libraries` and `path_to_uri` are on [tables.md](tables.md).
- No unit split/restructure beyond `ensure_body` on this surface.
- `copy_symbol_from` does not open tables or resolve nicknames; pass loaded libraries.
- `ensure_body` creates empty bodies only; it does not restructure multi-unit definitions.
- Rectangle/text authoring is minimal: start/end, text value, position, rotation, and delete. Stroke/fill, text effects, and other graphic primitives stay out of scope (post-1.0).
- `export_svgs` needs a resolvable `kicad-cli`; pure file edits do not.
- No public parser, span, node, or `cli` module types.

## Persistence and errors

### Model state
`path` reports the model's current destination.
`is_modified` is a flag that edits set (ADR 0009). An edit back to the original content leaves it set.
`save()` and `save_as(path)` clear it only after successful persistence.
The library keeps a fingerprint of what it read, not a copy of the bytes: size, a stat stamp (device, inode, modification time), and a content hash. A check stats the file first; a different size is a change, the same size and stamp are no change, and only otherwise is the file read and hashed.
`validate()` checks that the current content can be written; it writes nothing and runs no KiCad.
A model has no close, discard, or `with` support (ADR 0010 D1). To drop unsaved edits, drop the model. To read the file again, load a new model. Library `revert()` is deferred (ADR 0010 D7).

### Same-location save

`save()` writes the file and checks nothing ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D3).
Every `save()` replaces the whole file with `to_bytes()`, also when the library has no edits; then the bytes are the same.
It runs no `validate()`, makes no backup, and does not compare the disk file with the file that was read.
A change that another writer made after the load is replaced. A file that was deleted after the load is written again with its old permission mode, so an unchanged model is not lost.
Use the separate calls below before `save()` when you want their protection.

Saves use a same-directory temporary dotfile with a `.tmp` suffix, flush and fsync it, and atomically rename it over the original. A reader sees the old file or the new file. The permission mode is kept.
Same-location `save()` refuses symlinks, multiply linked files, and files with no write permission bits.
They remain readable and can be forked with `save_as()`.
This preserves permission mode, not every platform-specific ACL, extended attribute, ownership detail, or inode identity.

OS errors propagate. A failed save leaves edits in memory for inspection and retry; the fingerprint advances only on success.
These are single-file write promises, not a filesystem transaction, crash-durability guarantee, or lock/session protocol.
Do not save concurrently with KiCad's symbol editor or another writer.

### Changed on disk, validate, and native backup

`changed_on_disk()` returns `True` when the file on disk is not the file that was read or last written, and `False` otherwise.
It stats the file first and hashes it only when the size is equal and the stamp differs. A missing file counts as changed.
`save()` and `save_as()` refresh the fingerprint.

`validate()` checks that the current content can be written. It writes nothing and runs no KiCad.

`backup()` copies the library file as it is on disk now to KiCad's native `Foo.bak` and returns that path.
The backup replaces the extension. It does not append `.bak` to `Foo.kicad_sym`.
It copies the bytes on disk, not the edits in memory, so call it before `save()` to keep the previous file.
An existing `Foo.bak` is replaced atomically. A missing library raises `FileNotFoundError`.
A backup that is a link, a multiply linked or non-regular file, or the library itself raises `UnsupportedOperationError`; one with no write permission bits raises `PermissionError`. Nothing is written then.
The [ADR 0008 native source record](adr/0008-artifact-objects-and-explicit-persistence.md#native-single-file-symbol-backup) pins the KiCad 10.0.1 behavior.

A client that wants the earlier safe save writes the sequence itself:

```python
library.validate()
if library.changed_on_disk():
    raise RuntimeError(f"{library.path} changed on disk")
library.backup()
library.save()
```

There is still a race between the check and the write with an arbitrary external writer.

### Safe single-file save-as
`save_as(path)` writes one new destination, then rebinds the existing artifact and handles only after success.
Original bytes and permissions remain unchanged. The new file retains the source permission mode.
The destination must not exist, even as a symlink. A racing destination is not overwritten.
Its existing parent directories must not be symlinks, and its destination directory must permit writing.
No parent directories are created. Use a canonical destination directory.

Save-as can fork a read-only library or readable linked source because it does not overwrite that source.
It does not compare the source with the fingerprint; use `changed_on_disk()` for that. A read-only format is refused.
A failed save-as retains the prior path, fingerprint, and pending changes.
Save-as makes no backup.
`Project.backup()` is separate from this single-file operation.
Bounded Project save-as is a separate operation; Git `.history` support remains deferred.

Errors exported from `kicad_primitives.symbols`:
- `InvalidLibraryError`: invalid syntax or required structure.
- `UnsupportedOperationError`: unsupported format/operation, duplicate `add_attribute` / `add_pin` identity, or unsafe replacement or backup target.
- `AmbiguousSymbolError` / `AmbiguousAttributeError` / `AmbiguousPinError`: non-unique identity.
- `InheritanceError`: effective definition cannot be established.
- `StaleSymbolError`: an editable symbol, body, pin, rectangle, or text no longer belongs to live source.
- `KicadCliNotFoundError`: `export_svgs` could not resolve `kicad-cli`.
- `SymbolLibraryError`: shared base for the package errors.

Missing symbol/attribute/body/pin lookup raises `KeyError`; filesystem errors remain ordinary `OSError` subclasses.
No public signature or error requires dependency node/span types.

## Tests

### Normal suite and real-library verification

The normal suite uses unittest and has no donor-checkout, KiCad, or network requirement after package installation:

```bash
uv run python -m unittest discover -s tests -q
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy --strict --follow-untyped-imports src/kicad_primitives
```

Fixture and assertion provenance is recorded in `tests/functional/test_symbol_inspection.py`.
Rectangle and body-text adjust gates are in `tests/functional/test_symbol_graphics_adjust.py`.
Donor pin-contract and overview library assertions move here; the consumer's HTML controls and Railroad policy do not.
No new behave framework is introduced.

The opt-in runner accepts explicit paths. It refuses an existing output directory and invokes KiCad only on copies beneath the new directory:

```bash
python tests/verify_symbol_libraries.py \
  --output /tmp/new-symbol-proof \
  --kicad-cli /absolute/path/to/kicad-cli \
  /absolute/path/to/Example.kicad_sym
```

Omit `--kicad-cli` to run source/edit gates without KiCad.
The runner emits JSON input hashes, counts, and individual preservation/normalization observations.
It uses assertions as gates; do not run it with Python optimization (`-O`).

The [recorded KiCad 10.0.1 run](review/first-symbol-slice-results.json) covers 11 libraries, 2,230 inspected/resolved symbols, and 13 edited cases with quotes, backslashes, Unicode, and successive edits.
All package no-op bytes and edit deltas passed. Four installed libraries normalized on the first KiCad save; all baseline/edited second saves were stable, and normalized comparisons contained only the required edits.
KiCad trims leading Description whitespace, so the successful probes do not introduce leading whitespace when the original Description is empty.
The production editor preserves the literal requested value; it does not run KiCad or promise KiCad normalization stability for arbitrary values.
These are bounded library-level observations, not project connectivity, ERC, or universal format compatibility proof.

### KiCad canonical-token gate

`tests/verify_kicad_tokens.py` is the opt-in gate for write contract part 1 (ADR 0003 amendment 2026-11-11): each created or changed node is what KiCad itself writes. It needs `kicad-cli`; the normal suite does not run it.

```bash
python tests/verify_kicad_tokens.py \
  --output /private/tmp/kp-token-gate \
  --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli
```

For each level-0 write, the gate re-saves a fixture copy with KiCad to get a canonical base, runs the operation and saves, re-saves a copy of the output with KiCad (`kicad-cli sym upgrade --force`), and compares the two files as token streams without whitespace or comments. Zero differences passes. The only allowed differences are listed in the gate with a reason and an exact matcher, and the gate prints each one when it applies. Today there is one reason: a model that `SymbolLibrary.empty` creates names the package as its `generator` and `generator_version`. `--case NAME` runs one case; `results.json` in the output directory records every case.

Cases: `SymbolLibrary.empty`, `create_symbol` (with and without `extends`), `set_attribute` and `add_attribute` (with `private`), `delete_attribute`, `ensure_body`, `add_pin`, `add_rectangle`, `add_text`, the pin, rectangle, and text `set` and `delete`, `rename_symbol`, `copy_symbol`, `delete_symbol`, and `copy_symbol_from`. The gate does not repeat what `verify_symbol_libraries.py` proves (byte preservation on real libraries).
