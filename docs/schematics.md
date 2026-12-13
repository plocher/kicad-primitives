# Schematics: the document, sheet files, edits, save, and revert

## Vocabulary

A **schematic** is the project's set of sheet trees (KiCad `SCHEMATIC`).
A **sheet file** is one `.kicad_sch` file (KiCad `SCH_SCREEN`). Content edits to it reach every instance of it.
A **sheet symbol** is the box on a parent sheet file that points at a target sheet file (KiCad `SCH_SHEET`).
A **sheet instance** is one placement in the hierarchy, identified by its UUID path (KiCad `SCH_SHEET_PATH`). Instance models are [#79](https://github.com/plocher/kicad-primitives/issues/79) work.
Symbol **attributes** are named values such as Reference, Value, Footprint, and MPN.
Symbol **flags** control behavior, such as DNP and exclusion from BOM or simulation.
**Reference annotation** assigns reference designators. It does not mean general attribute editing.
`CONTEXT.md` holds the full glossary.

## Scope

[ADR 0011](adr/0011-schematic-document-model-save-and-revert.md) defines two layers here:

- **Layer 0:** `SheetFile` is one file: load, read, modify, save, and revert. It has no close, discard, or `with` ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D6). `validate()` and `changed_on_disk()` are separate calls; `save()` checks nothing ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md)). It knows nothing about the hierarchy, so it cannot keep a parent sheet symbol's pins matched with its hierarchical labels.
- **Layer 1:** `Schematic` joins the sheet files of a project. Its `save()` writes every sheet file with the bare sheet-file saves and reports failures as below. Its `revert()` reloads the whole hierarchy.

Placed symbols support localized attribute edits in memory. Embedded definitions can be replaced from a library. Wires, labels, junctions, and no-connects can be added, moved, and removed in memory.
No save runs KiCad, makes a backup, checks a lock, or verifies connectivity. A client that cares compares `project.netlist()` before and after an edit ([netlist.md](netlist.md)).
`Project.erc()` and `Project.export_svgs()` work on the pending full-project snapshot without saving it.

## Surface (ADR 0006 A)

- **Supported:** `Project.schematic()`; `Schematic.files`, `root_files`, `file(path)`, `save()`, `validate()`, `revert()`; `SheetFile.load(path)`, `SheetFile.empty(path)`, `changed_on_disk()`, `save()`, `validate()`, and `revert()`; merged placed-symbol read; title block; geometry and electrical-structure read; pin positions (`SheetFile.placed_pins`) and the point query (`SheetFile.items_at`); wire, label, junction, and no-connect edits (`SheetFile.add_wire`, `add_label`, `add_global_label`, `add_hierarchical_label`, `add_junction`, `add_no_connect`; `Wire.move_end`; `move()` on labels; `remove()` on each); `PlacedSymbol.set_attribute` and custom `delete_attribute`; `EmbeddedSymbol.update_from_library`; project-scope ERC and SVG export.
- **Defined, explicit failure:** a differing Reference (reference annotation); flag names; mandatory-attribute deletion; power-symbol Value changes; document-only `SheetFile.erc()`; edits to formats other than `20260306`; inherited or structurally different library definitions in `update_from_library`.
- **Deferred:** sheet instances, per-instance data, and sheet-symbol edits (#79); reference annotation and flag editing; placed-symbol add and remove; bus, bus-entry, sheet-pin, directive-label, text, shape, and table edits; automatic junctions, wire splits, and merges (client choices); SVG plot options.

## Open

```python
from kicad_primitives.projects import Project
from kicad_primitives.schematics import SheetFile

project = Project.load("/path/to/board")  # loads every sheet file once
schematic = project.schematic()          # every sheet tree, joined by the project
for sheet_file in schematic.files:       # each tree depth-first, roots first
    print(sheet_file.path, sheet_file.version)
root = schematic.root_files[0]
child = schematic.file("/path/to/board/sub/child.kicad_sch")  # KeyError for outsiders

one = SheetFile.load("/path/to/any.kicad_sch")  # level 0, outside a project
new = SheetFile.empty("/path/to/new.kicad_sch")  # no file needed
```

`Project.load` loads every sheet file reachable from the root sheet files, and `Project.begin` joins them into the `Schematic` ([projects.md](projects.md#load-a-project)). `Project.schematic()` reads no file.
A file that several sheet symbols use loads once, as one `SheetFile`.
Each `Sheetfile` resolves relative to its parent sheet's directory.
A missing sheet file raises `InvalidSchematicError` (KiCad shows a missing child as an empty sheet; the package refuses). A cycle or a `${...}` Sheetfile raises `UnsupportedSchematicOperationError`.
Repeated access returns the same objects. Retained handles observe pending edits.
`SheetFile.load(path)` reads one file into a new, independent model on every call. Two loads of one file are two models; a project-held sheet file is not shared with a sheet file that a client loads itself.
`SheetFile.empty(path)` makes a sheet-file model with what KiCad writes for a new schematic: the write format `20260306`, a new root UUID, A4 paper, no items, and one sheet instance with page 1. It reads and writes nothing. `save()` creates the file; until then, `changed_on_disk()` is true only when a file appears at the path. The empty model is not part of any project.

## Placed symbols

`PlacedAttribute` holds one named value. `PlacedSymbol.attributes` keeps occurrences in file order.
`attribute(name)` returns one occurrence and raises `KeyError` if absent.
It raises `AmbiguousPlacedSymbolError` if ambiguous.

```python
for symbol in root.symbols:
    print(symbol.reference, symbol.lib_id, symbol.uuid)
    print(symbol.x, symbol.y, symbol.rotation, symbol.mirror, symbol.unit)
    print(symbol.value, symbol.footprint, symbol.in_bom, symbol.dnp)

j22 = root.symbol("J22")
print(j22.attribute("MPN").value)
```

Only **top-level** `(symbol …)` nodes with `lib_id`, `at`, and a non-empty
`Reference` count as placements.
Definitions under `(lib_symbols …)` are not placements.
Power symbols and DNP parts are included; BOM filtering stays a consumer policy.

`symbol(reference)` raises `KeyError` if missing and `AmbiguousPlacedSymbolError`
if several instances share the reference on that sheet file.
This per-file reference lookup is documented debt; #79 replaces it with instance lookups.

## Edit attributes in memory

```python
symbol = root.symbol("J22")  # clients select targets
symbol.set_attribute("Value", "New value")
symbol.set_attribute("MPN", "ABC-2")  # create if missing
print(symbol.attribute("MPN").value)  # retained handles see the change
print(root.is_modified, project.is_modified)
preview = root.to_bytes()
```

`set_attribute(name, value)` creates a missing attribute and updates a differing value.
An equal value is an exact byte no-op.
The setter rejects ambiguous attributes or symbol UUIDs.
Editing requires a nonempty, unique placed-symbol UUID.
Mandatory names use KiCad's case-insensitive identity. Custom names are case-sensitive.
Duplicate mandatory attributes fail when the schematic opens, rather than supplying first-wins convenience values.
Repeated custom attributes remain in `attributes`. Their named lookup and mutation reject ambiguity.
Names must be nonempty strings. Values must be strings. Neither may contain NUL.
Empty values are valid.

Updates replace only the value token and preserve existing presentation.
New attributes are KiCad 10's form at the symbol position: `(hide yes)`, `(show_name no)`, `(do_not_autoplace no)`, and the default 1.27 mm font. A new mandatory attribute goes after the mandatory attributes before it in KiCad's order (Reference, Value, Footprint, Datasheet, Description); other new attributes go after the last attribute.
Other source, including cached definitions, flags, instances, UUIDs, and opaque nodes, stays unchanged.
Each successful edit reparses the source before another edit.
The setter never writes files or runs KiCad.

A differing Reference requires reference annotation and fails explicitly.
An equal Reference is a no-op.
Flags are not attributes. The setter rejects flag names such as `dnp` and `in_bom`.
Power-symbol Value changes are electrical edits and fail explicitly.
Other attributes can affect electrical names through substitutions. Save does not check this; compare netlists when it matters.

## Delete attributes in memory

```python
symbol = root.symbol("R3")
# Client-owned alias normalization (jBOM style): set canonical, delete alias.
if "W" in {a.name for a in symbol.attributes}:
    symbol.set_attribute("Power", symbol.attribute("W").value)
    symbol.delete_attribute("W")
project.save()
```

`delete_attribute(name)` removes one custom attribute.
It removes only the selected `(property …)` node and its leading separator. Other bytes stay unchanged.
A missing name raises `KeyError`. A repeated custom name raises `AmbiguousPlacedSymbolError`.
Custom names are case-sensitive.
Mandatory attributes (Reference, Value, Footprint, Datasheet, Description) are not deletable.
Flag names such as `dnp` and `in_bom` are not attributes.
Both raise `UnsupportedSchematicOperationError`.
The same format and placed-symbol UUID rules as `set_attribute` apply.
Retained handles observe the deletion. The operation never writes files or runs KiCad.
The client owns alias maps and conflict policy, for example when alias and canonical values differ.

## Update one embedded definition from a library

```python
from kicad_primitives.symbols import SymbolLibrary

for definition in root.embedded_symbols:
    print(definition.lib_id)

embedded = root.embedded_symbol("Device:R")
library = SymbolLibrary.load("/path/to/Device.kicad_sym")
embedded.update_from_library(library, "R")
preview = root.to_bytes()
```

Clients select the embedded definition and the loaded library. [Library tables](tables.md) can locate it.
The package does not select libraries or synchronize the whole cache.
`embedded_symbols` follows source order with stable handles. `embedded_symbol(lib_id)` raises `KeyError` for a missing identity.
Missing or duplicate cache containers and duplicate identities fail explicitly.

`update_from_library(library, name)` replaces the whole embedded definition with the library definition, in memory.
It adapts only the outer identity and the nested body-name prefix: for `Lib:Part`, bodies are `Part_unit_style`.
Other library source stays exact, including opaque payloads and quoted multiline strings. Nothing is reindented.
Placements, attributes, flags, UUIDs, instances, and unrelated definitions stay unchanged. Existing handles stay valid.
An identical replacement is a byte no-op. The operation never runs KiCad or writes a file.

Pin electrical types can change: this is a plain in-memory edit, with no prediction and no proof.
The library must use format `20251024` and the sheet file `20260306`.
These changes are not supported yet and fail before any change: `extends` inheritance; added, removed, or renumbered pins; changed pin names, positions, lengths, visibility, or alternates; changed unknown definition content.

## Save

```python
sheet_file.save()        # layer 0: this file only
schematic.save()         # layer 1: every sheet file, as KiCad does
project.save()           # every document the project owns
```

`save()` checks nothing (ADR 0010 D3). A client that wants checks calls them first:

```python
schematic.validate()     # content of every changed sheet file; no write
changed = [f.path for f in schematic.files if f.is_modified and f.changed_on_disk()]
if changed:
    raise RuntimeError(f"changed on disk: {changed}")
schematic.save()
```

**Layer 0.** `SheetFile.save()` writes only that file. Every call writes `to_bytes()`, also when the file has no edits; then the bytes are the same.
It replaces the whole file atomically and keeps its permission bits.
It runs no `validate()` and does not compare the disk file with the file that was read, so a change that another writer made after the read is replaced. A deleted file is written again with its old permission mode, so an unchanged model is not lost.
A link, a multiply linked file, or a file with no write permission bits is refused with `UnsupportedSchematicOperationError` or `PermissionError`.
`SheetFile.changed_on_disk()` returns `True` when the disk file is not the file that was read or last written; a missing file counts as changed. `save()` refreshes the fingerprint.

**Layer 1.** `Schematic.save()` writes every sheet file of the hierarchy, as KiCad does (owner, 2026-12-07; ADR 0010 amendment, replacing ADR 0011 D3).
An unchanged sheet file gets the same bytes and a new modification time. A deleted sheet file is written again, so it is not lost.
A client that wants to write only some files calls `SheetFile.save()` on those files (level 0).
Child sheet files are written before their parents, each with the bare `SheetFile.save()`. Written files become saved; all others keep their changes.
`Schematic.save()` runs no `validate()`, no conflict check, and no retry; ADR 0010 moves those to the client or to level 2.
Every sheet file is tried. A file that fails (a link, no write permission, a full disk, any other error) is reported and the save goes on with the others.
When a file fails, `SchematicSaveError` lists each sheet file as `written` or `failed`, with the reason.
A later save tries every file again. `Schematic.validate()` runs the content checks on every changed sheet file without a write, and raises `SchematicSaveError` that names the failed files.

Only format `20260306` supports edits. Do not confuse it with symbol-library format `20251024`.
`is_modified` is a flag that edits set (ADR 0009). An edit back to the original content leaves it set.
The package keeps no in-memory copy of what it read. A fingerprint records the file that was read or last written: size, a stat stamp (device, inode, modification time), and a content hash. `changed_on_disk()` and `revert()` use it. A check stats the file first. A different size is a change; the same size and stamp are no change; only otherwise is the file read and hashed, so a touched but identical file is no change.

## Revert

```python
sheet_file.revert()      # this file
schematic.revert()       # the whole hierarchy
```

Revert drops unsaved changes and reloads from disk. The object keeps its identity and `is_modified` becomes false.
Placed-symbol and embedded-symbol handles taken before the revert become stale: their edits raise. Get fresh ones.
Revert reads the disk, so it can fail: a missing file or a fingerprint mismatch raises `SchematicConflictError` and changes nothing.
`Schematic.revert()` checks every sheet file first, then reloads each one and walks the trees again.

## No close

A `SheetFile` has no `close()`, `discard()`, or `with` support ([ADR 0010](adr/0010-load-save-locks-and-three-levels.md) D6). To keep edits, call `save()`. To drop them, drop the model or call `revert()`.
A project has no close either ([projects.md](projects.md#no-close)). A sheet file that a project joined is a level-0 model and works on its own.

## Title block

```python
tb = root.title_block
print(tb.title, tb.revision, tb.date, tb.company)
print(dict(tb.comments))  # keys 1..9 when present; empty string values kept
```

Missing title blocks yield empty strings and an empty comments map.

## Geometry and electrical structure

```python
for wire in root.wires:
    print(wire.points, wire.uuid)
for j in root.junctions:
    print(j.x, j.y)
for lab in root.labels:
    print(lab.text, lab.x, lab.y, lab.rotation)
for g in root.global_labels:
    print(g.text, g.shape)
for h in root.hierarchical_labels:
    print(h.text, h.shape)
for nc in root.no_connects:
    print(nc.x, nc.y)
for sheet_symbol in root.sheet_symbols:
    print(sheet_symbol.name, sheet_symbol.filename, sheet_symbol.x, sheet_symbol.y)
    for pin in sheet_symbol.pins:
        print(pin.name, pin.shape, pin.x, pin.y)
for bus in root.buses:
    print(bus.points, bus.uuid)
for entry in root.bus_entries:
    print(entry.x, entry.y, entry.width, entry.height)
for flag in root.directive_labels:
    print(flag.text, flag.x, flag.y, flag.shape)
```

Wires and buses keep polyline points in file order. Each `SheetSymbol` exposes `Sheetname`,
`Sheetfile`, the box rectangle, and its sheet pins (`SheetPin`). A `BusEntry` runs from `(x, y)` to `(x + width, y + height)`.
`directive_labels` holds net-class flags (KiCad reads `netclass_flag` and `directive_label` as one type).
`PlacedSymbol.body_style` is the placed body style (De Morgan), 1 when the file has none.
Open child content through `Schematic.files` or `Schematic.file(path)`, not a second walker.

## Pin positions and the point query

KiCad connects items by geometry. These two level-0 queries give the facts a client needs to reason about connections or to repair them. They read only; they change no byte and set no flag.

```python
u1 = root.symbol("U1")
for pin in root.placed_pins(u1):
    print(pin.number, pin.name, pin.electrical_type, pin.unit, pin.body_style)
    print(pin.x, pin.y, pin.hidden, pin.alternate)
    for hit in root.items_at(pin.x, pin.y):
        print(hit.kind, hit.item, hit.owner)
```

`placed_pins(symbol)` returns a `PlacedPin` for each pin of the symbol's embedded definition, at its connection point in sheet millimetres.
It applies the symbol's position, rotation, mirror, unit, and body style as KiCad does: `transform * pin + position`, with the library Y axis inverted (`SCH_PIN::GetPosition` and `SCH_SYMBOL::SetOrientation`, KiCad 10.0.1).
A pin with unit 0 or body style 0 is common and is always present. Pins come in definition order.
The embedded definition is the `lib_name` entry when the symbol has one, else the `lib_id` entry.
A derived library symbol (`extends`) is flattened when KiCad places it, so its inherited pins are in the embedded copy and are returned.
When the placed symbol selects an alternate for a pin, `name` and `electrical_type` are the alternate's, and `alternate` names it.

`items_at(x, y)` returns a `PointHit` for every item that touches the point. `kind` is one of:
`wire_end`, `wire_interior`, `bus_end`, `bus_interior`, `bus_entry` (either end), `junction`, `no_connect`, `label`, `global_label`, `hierarchical_label`, `directive_label`, `sheet_pin`, `symbol_pin`.
`item` is the model item (`Wire`, `Bus`, `BusEntry`, `Junction`, `NoConnect`, `Label`, `GlobalLabel`, `HierarchicalLabel`, `DirectiveLabel`, `SheetPin`, or `PlacedPin`).
`owner` is the `PlacedSymbol` of a symbol pin and the `SheetSymbol` of a sheet pin; it is `None` for other kinds.
Hits come in the order of the kinds above, each in file order.

The match is exact in KiCad's schematic unit, 100 nm (`SCH_IU_PER_MM = 1e4`).
KiCad rounds each file coordinate to that unit (half away from zero) when it reads the file. The query rounds the point and every item coordinate the same way and compares integers. There is no other tolerance.
`PlacedPin.x` and `y` are whole units, so `items_at(pin.x, pin.y)` finds the pin itself.

The query reports geometry, not connectivity. KiCad 10 connects items at their connection points: wire and bus ends, pins, labels, junctions, no-connects, sheet pins, and bus-entry ends.
A point on a wire interior connects only when a junction is there, or a label is there over two or more wires; a bus entry also connects to a bus interior (`CONNECTION_GRAPH::updateItemConnectivity`).
So a `symbol_pin` beside a `wire_interior` with no `junction` is not connected in KiCad. KiCad's netlist stays the source of connectivity (`project.netlist()`).

`SheetFile` does not know the hierarchy, so the unit is the placed symbol's `(unit N)`. Per-instance units in a sheet file used more than once are #79 work.

Failures raise before any result:

- A symbol that is not a current symbol of this sheet file (another model's, or a handle from before a `revert()`): `UnsupportedSchematicOperationError`.
- An embedded definition that still has `extends`: `UnsupportedSchematicOperationError`. KiCad writes only flattened definitions and does not resolve a parent in the cache.
- No embedded definition for the symbol, or a rotation other than 0, 90, 180, or 270: `InvalidSchematicError`. (KiCad shows a symbol with no definition as a `??` box with no pins; the package refuses instead of returning no pins.)

`placed_pins` raises only the error of the symbol it is given. `items_at` computes the pins of every placed symbol, so its errors can come from any symbol on the sheet.

## Edit wires, labels, junctions, and no-connects

These level-0 edits change the sheet file in memory only; `save()` writes them (ADR 0010). They are the repair edits for moved pins and the item creation that generators need (ADR 0006 amendment 2026-12-12).

```python
u1 = root.symbol("U1")
pin = root.placed_pins(u1)[0]
wire = root.add_wire((pin.x, pin.y), (pin.x + 5.08, pin.y))
label = root.add_label("DATA", pin.x + 5.08, pin.y, rotation=0)
flag = root.add_global_label("SDA", 50.8, 25.4, rotation=180, shape="bidirectional")
port = root.add_hierarchical_label("IN", 25.4, 25.4, shape="input")
junction = root.add_junction(30.48, 25.4)
marker = root.add_no_connect(40.64, 25.4, uuid="0b4c6d1e-1f2a-4b3c-8d4e-5f6a7b8c9d0e")

wire.move_end("end", pin.x + 7.62, pin.y)   # "start" or "end"
label.move(pin.x + 7.62, pin.y)
marker.remove()
print(root.items_at(pin.x + 7.62, pin.y))   # sees the edits before any save
root.save()
```

**Add.** `add_wire(start, end)`, `add_junction(x, y)`, `add_no_connect(x, y)`, `add_label(text, x, y, rotation=0)`, `add_global_label(text, x, y, rotation=0, shape="bidirectional")`, and `add_hierarchical_label(text, x, y, rotation=0, shape="input")` each add one item and return its handle. Coordinates are millimetres, rounded to KiCad's 100 nm unit. The handle is in `wires`, `labels`, and so on at once, and `items_at` finds it.

- Each add takes an optional keyword `uuid`. Without one, the package makes a random UUID, as KiCad does. A given UUID is written in KiCad's lowercase form. A UUID that already exists anywhere in the sheet file raises `DuplicateUuidError` and changes nothing.
- Label `text` is the text as the file stores it: one nonempty line. `rotation` is 0, 90, 180, or 270. The justification follows the rotation, as KiCad's `SetSpinStyle` sets it: left for 0 and 90, right for 180 and 270; local labels are also bottom aligned.
- `shape` for global and hierarchical labels is `input`, `output`, `bidirectional`, `tri_state`, or `passive`. The defaults are KiCad's: `bidirectional` for a global label, `input` for a hierarchical label.
- A new global label has the hidden `Intersheetrefs` field that KiCad gives a new global label: at the label position, not autoplaced. KiCad's editor places the field when a user asks for it.
- A hierarchical label does not add a sheet pin: a sheet file does not know its parent sheet symbols.
- A zero-length wire, a non-finite coordinate, empty or multi-line text, another rotation, or another shape raises before any change.

**Created nodes.** Each new node is KiCad 10's own form: a wire with the default stroke, a junction with diameter 0 and no color, a label with the default 1.27 mm font. It goes where KiCad's save puts it: items by type, then by UUID (`SCH_IO_KICAD_SEXPR::Format`). Existing nodes never move. `tests/verify_kicad_tokens.py` compares the output with KiCad's re-save.

**Move and remove.** `Wire.move_end("start" | "end", x, y)` moves the first or last point of a wire. `move(x, y)` on a `Label`, `GlobalLabel`, or `HierarchicalLabel` moves the label, and its fields by the same offset, as KiCad's `SCH_LABEL_BASE::Move` does. `remove()` on a wire, label, junction, or no-connect removes that one node and its leading separator. A move to the same point is a no-op. Other bytes stay unchanged.

**No automatic cleanup.** No edit adds a junction, splits a wire, or merges wires. KiCad's editor does these as cleanup; here they are client choices. A wire end or a pin on another wire's interior is not connected unless a junction is there (see the point query above), so a client that makes a T adds the junction.

**Handles.** The items in `wires`, `junctions`, `no_connects`, `labels`, `global_labels`, and `hierarchical_labels` are live handles. They follow edits. A removed item's handle, and every handle taken before a `revert()`, is stale: its edits raise `UnsupportedSchematicOperationError`. Editing needs a nonempty item UUID that is unique among items of that kind. Only format `20260306` supports edits. Buses, bus entries, directive labels, and sheet pins are read only.

**Electrical effect.** The edits are not checked electrically. A client that cares compares `project.netlist()` before and after. `tests/verify_wire_label_edits.py` checks with KiCad that a wire or equal labels between two pins join their nets, that removing them splits the nets, that a T joins only with a junction, and that a no-connect clears KiCad's `pin_not_connected` ERC finding (KiCad's netlist does not mark it).

## Electrical rule reports

```python
report = project.erc()  # optional kicad_cli="/explicit/path/to/kicad-cli"
print(report.source_path, report.kicad_version, report.coordinate_units)
for sheet in report.sheets:
    print(sheet.path, sheet.uuid_path, sheet.source_path)
    for finding in sheet.violations:
        print(finding.type, finding.severity, finding.excluded)
        for item in finding.items:
            print(item.uuid, item.description, item.position.x, item.position.y)
```

`Project.erc()` checks the full hierarchy, including every document's pending `to_bytes()` content.
It uses the captured `.kicad_pro` settings, text variables, exclusions, and ignored checks.
It does not save source or clear pending changes. Locked projects and read-only original files remain checkable.
The backend writes only temporary snapshot/report files.

`SheetFile.erc()` explicitly raises `UnsupportedSchematicOperationError`.
The current backend cannot honor document-only sheet scope.
The package does not check an isolated child, silently filter a whole-project report, or claim document-only coverage.

### Typed findings and origin

The immutable report values are available from `kicad_primitives.schematics`.
`ErcReport.sheets` keeps `ErcSheet` groups in report order.
Each `ErcViolation` retains its type, description, raw severity, optional excluded flag/comments, and all `ErcItem` values.
`ErcPosition` holds finite numeric coordinates, not formatted strings.
Empty item lists remain legitimate violation-level findings.
Unknown severity strings remain unchanged. Exclusions are not dropped or converted to warnings.
The client owns severity thresholds and application approval policy.

`source` is KiCad's raw basename. `source_path` is the original absolute root schematic path.
Each sheet retains its human `path` and raw `uuid_path`.
The package maps `sheet.source_path` through captured hierarchy UUID chains only.
It returns `None` when it cannot prove that mapping. It never guesses from a leaf filename.
Temporary stage paths are not reported as original source origins.

`ErcSnapshot.project` is the shared `ProjectSnapshot` (also used by `Project.netlist()` and `Project.export_svgs()`).
It records the original project path, captured project-settings SHA-256, and one `SnapshotDocument` per document:
original path, exact checked-content hash, and pending-change state.
`ErcSnapshot` adds the original config home and hashes of the effective symbol and footprint registration snapshots.
The report preserves generation date, KiCad version, coordinate units, included severities, and typed ignored-check metadata.
`stdout` and `stderr` retain backend diagnostics.

### Library context and failure behavior

ERC stages native local symbol and footprint tables from the model (owner, #93): the project's table models, with pending rows, and, after `root.add(project)`, the root's global tables and path variables ([kicad.md](kicad.md#add-a-project)). ERC reads no configuration file itself.
A project with no root stages only its own rows; KiCad resolves any other nickname from its own configuration, and `ErcSnapshot.config_home` is `None`. In a root, `config_home` is the root's config directory.
It follows project-over-global and source-order precedence.
Repeated nested-table includes apply again in order. Active recursion cycles fail explicitly.
The snapshot represents effective registrations, not parity with native repeated-loader cache diagnostics.
It expands variables from the model: the project's `text_variables` and `KIPRJMOD`, and in a root also the root's settings variables and environment. It never reads a discovered sibling project.
Both relative table includes and leaf URIs use the original project directory as their common logical native working directory.
The backend receives that CWD explicitly. The package does not change the caller's working directory.
The level-1 root (`KiCad`, [kicad.md](kicad.md)) uses the same URI resolution and ordered repeated-include rules ([#52](https://github.com/plocher/kicad-primitives/issues/52)). Its base for relative URIs is given to `KiCad.begin`; `KiCad.load` captures the process CWD. The ERC snapshot walks the project's own level-1 table set, in a strict mode: a missing or cyclic nested table, an unresolved or remote URI, or a non-native library raises `ErcContextError`.
Only library URI atoms change to absolute original-context `.kicad_sym` or `.pretty` paths.
Whole winning leaf rows retain disabled/hidden flags, options, descriptions, and opaque metadata.
Missing winning libraries remain registered. The package does not remove them or fall back to a global library.
Such missing libraries can produce legitimate KiCad findings.

This context projection supports native `KiCad` rows and unmodified nested `Table` links.
Table format 7 and tables without a version declaration are supported.
Missing/cyclic nested tables, unresolved variables, malformed metadata, nested modifiers, remote URIs, and other plugins fail explicitly.
The package does not copy arbitrary project/config trees, symbol libraries, footprint contents, or 3D assets.
Libraries and footprints remain at their original locations. The report does not coordinate with concurrent external writers.

The current command requests JSON, millimeter coordinates, and all severities.
Report metadata must confirm error, warning, and exclusion coverage. Additional severity tokens remain unchanged.
It uses neither the DRC-only refill option nor an exit-code-on-findings flag.
Only exit status 0 permits report intake.
Every nonzero status is an acquisition error, even if a JSON file exists.
A nonempty diagnostic stream, such as Fontconfig output, does not invalidate a successful, complete report.
Missing, malformed, incomplete, duplicate-key, or invalid-coordinate JSON raises `ErcAcquisitionError`.
It never becomes an empty report or a synthetic warning finding.
The supported report schema is `https://schemas.kicad.org/erc.v1.json`.

## SVG export

```python
result = project.export_svgs("/path/to/new-svg-dir")  # optional kicad_cli=
for svg in result.files:
    print(svg.path, svg.sheet_path, svg.source_path)
root_page = next(f for f in result.files if f.sheet_path == "/")
```

`Project.export_svgs(output_dir)` renders the full hierarchy, including every document's pending `to_bytes()` content.
It uses the same private staging as `Project.erc()` and `Project.netlist()`.
It does not save source or clear pending changes.
Locked projects and read-only original files remain exportable.

`output_dir` must not exist, even as a symlink. Its parent directories must exist and must not be symlinks.
The destination directory must permit writing. The package does not create parent directories.
An existing or unsafe destination fails before KiCad runs.
KiCad renders into a temporary stage. The package creates `output_dir` exclusively only after a complete, validated render.
A later file-copy failure can leave a partial new directory. It never overwrites an existing file.

`SchematicSvgExport` holds `output_dir`, `files`, the `ProjectSnapshot` provenance (`snapshot`), and backend `stdout`/`stderr`.
Each `SchematicSvgFile` holds the produced `path`, the human `sheet_path` (`"/"` for the root, `"/A/B/"` for nested sheets), and the original `source_path`.
KiCad 10 names each page `<root-stem>-<sheet name>-….svg` from raw sheet names, then replaces `/` and `\` with `_`.
It applies no other file-name sanitizing (`SCHEMATIC::GetUniqueFilenameForCurrentSheet` and `SCH_PLOTTER`, KiCad 10.0.1 source).
The package proves the mapping from that rule and the captured hierarchy. It compares names in Unicode NFC, because macOS can return decomposed (NFD) names.
Only a file that the rule cannot account for keeps `sheet_path=None` and `source_path=None`.
A proved sheet without a produced file raises `SchematicSvgError`.
Two sheets that map to one page name would make KiCad overwrite a page, so that raises `SchematicSvgError` before KiCad runs.

The command is `kicad-cli sch export svg --output <stage> <root>`, run with the original project directory as working directory, like ERC. No plot options are exposed.
Donor use is the full hierarchy (kproj `schematic_exporter`) and a root-only page (`--pages 1`). Select the root entry by `sheet_path == "/"`.
Theme, black-and-white, drawing-sheet, and page-selection options are post-1.0.
The stage holds only the project file and hierarchy schematics. A custom drawing sheet referenced by a relative path is not staged.
A nonzero exit, no SVG output, or an omitted proved sheet raises `SchematicSvgError`. It never becomes an empty result.

## Limits

- No reference annotation, flag editing, mandatory-attribute deletion, geometry editing, or sheet-symbol editing.
- Pin positions and the point query report geometry, not connectivity; they use the placed symbol's unit, not a per-instance unit (#79).
- No instance model yet: `SheetFile.symbol(reference)` is per file (#79).
- `update_from_library` supports structurally equal concrete definitions only.
- No save checks connectivity, locks, or backups; those are client sequences.
- ERC, netlist, and SVG staging need the root sheet file and project to share a basename, and support parent-relative sheets inside the project directory only.
- No automatic KiCad resave or whole-file normalization occurs.

## Errors

- `InvalidSchematicError`: bad path, syntax, required structure, or a missing sheet file.
- `AmbiguousPlacedSymbolError`: non-unique reference or attribute lookup.
- `AmbiguousEmbeddedSymbolError`: duplicate cache containers, identities, or pin occurrences.
- `UnsupportedSchematicOperationError`: unsupported format, identity, edit, hierarchy, or staging case; stale handles.
- `SchematicConflictError`: on `revert()` or a project save-as, the disk file is not the file that was read, or it is missing. `save()` does not raise it.
- `SchematicSaveError`: `Schematic.save()` did not write every sheet file, or `validate()` did not pass every changed sheet file; see `results`.
- Library lookup errors propagate from `update_from_library`.
- `ErcAcquisitionError`, `ErcContextError`, `SchematicSvgError`: ERC or SVG acquisition failed.
- `KicadCliNotFoundError` and ordinary filesystem errors propagate.

## Tests

Donor gates from jBOM schematic/title-block tests and Subdivision placement fields: `tests/functional/test_schematic_placed_symbols.py`.
Geometry: `test_schematic_geometry.py`. Pin positions and the point query: `test_schematic_pin_geometry.py`. Edits: `test_schematic_editing.py` and `test_schematic_attribute_deletion.py` (jBOM alias normalization as client code).
Level-0 model: `test_sheet_file_lifecycle.py` and `test_model_load.py`. Layer-1 save and failure reporting: `test_schematic_persistence.py`. Revert: `test_project_lifecycle.py`.
Library updates: `test_schematic_restore.py`. ERC: `test_schematic_erc.py`. SVG: `test_schematic_svg_export.py`.
Edit audit beside untyped areas (buses, bus aliases, tables, shapes, embedded files, net classes): `test_level0_edit_audit.py`; scopes and evidence in `docs/review/level0-edit-audit-2026-12-12.md`.
Fixture provenance is in `tests/fixtures/schematics/*/PROVENANCE.txt`. These tests need no KiCad installation.

```bash
uv run python -m unittest discover -s tests -q
```

Opt-in real KiCad gates use disposable fixture copies:

```bash
uv run python tests/verify_schematic_editing.py --kicad-cli /path/to/kicad-cli
uv run python tests/verify_schematic_restore.py --kicad-cli /path/to/kicad-cli
uv run python tests/verify_schematic_erc.py --kicad-cli /path/to/kicad-cli
uv run python tests/verify_schematic_svg.py --kicad-cli /path/to/kicad-cli
uv run python tests/verify_level0_edit_audit.py --kicad-cli /path/to/kicad-cli
uv run python tests/verify_pin_geometry.py --kicad-cli /path/to/kicad-cli
```

The editing gate checks that attribute edits leave `project.netlist()` equal, then saves.
The restore gate checks exact source recovery and that the pin-type correction changes the exported pin types.
The audit gate checks each level-0 edit (schematic, symbol library, footprint, board) on the untyped-areas fixtures: KiCad netlist before and after, KiCad loads the result, and KiCad's re-save is equal outside the edit's scope.
The pin-geometry gate checks positions against KiCad's netlist. On the `pin-geometry` fixture (rotated, mirrored, multi-unit, De Morgan, derived, and alternate-pin symbols), each of the 42 visible pins has a wire to a label `P_<ref>_<pin>`, and KiCad must put the pin in that net. On the untyped-areas sheet, every pin that KiCad puts on a named net must touch another item at the computed position (hidden power inputs of non-power symbols connect by name and are skipped).

### KiCad canonical-token gate

`tests/verify_kicad_tokens.py` is the opt-in gate for write contract part 1 (ADR 0003 amendment 2026-11-11): each created or changed node is what KiCad itself writes. It needs `kicad-cli`; the normal suite does not run it.

```bash
python tests/verify_kicad_tokens.py \
  --output /private/tmp/kp-token-gate \
  --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli
```

For each level-0 write, the gate re-saves a fixture copy with KiCad to get a canonical base, runs the operation and saves, re-saves a copy of the output with KiCad (`kicad-cli sch upgrade --force`), and compares the two files as token streams without whitespace or comments. Zero differences passes. The only allowed differences are listed in the gate with a reason and an exact matcher, and the gate prints each one when it applies. Today there is one reason: a model that `SheetFile.empty` creates names the package as its `generator` and `generator_version`. `--case NAME` runs one case; `results.json` in the output directory records every case.

Cases: `SheetFile.empty`, `PlacedSymbol.set_attribute` (update and create), `delete_attribute`, and `EmbeddedSymbol.update_from_library`.
