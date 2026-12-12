# KiCad capabilities and the 1.0 API: a scope inventory (2026-12-12)

Status: research note, owner-reviewed on 2026-12-12 (see [Owner decisions](#owner-decisions-2026-12-12)). Bounded part of [#62](https://github.com/plocher/kicad-primitives/issues/62); the broad inventory stays deferred.

## Purpose

The owner's 1.0 frame (2026-12-12): 1.0 is a complete high-level API, even where the implementation under it is minimal. A placeholder that raises an explicit not-implemented error is allowed (ADR 0010 D3). This note lists what KiCad 10 does, by capability, and marks each item for 1.0. The owner can then judge whether the 1.0 API is complete.

## Method and evidence

- Native list: `kicad-cli` 10.0.1 (`/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli`, `--help` of every command and subcommand). File kinds: `common/wildcards_and_files_ext.cpp`. Importers: `eeschema/sch_io/`, `pcbnew/pcb_io/`. IPC API: `api/proto/`. Jobs: `common/jobs/`. The source checkout is master `10.99.0-5580-gd4f4523276`, not a 10.0 tag; where master and 10.0.1 can differ, the `kicad-cli` 10.0.1 list wins.
- Package: the Surface (ADR 0006 A) sections of the usage pages under `docs/` and the public modules under `src/kicad_primitives/`, at `origin/main` `0e34c55`.
- 1.0 promises: ADR 0006, [ADR 0006 reconciliation](adr-0006-reconciliation.md), and AGENTS.md.
- Donor use: [lift inventory](lift-inventory-2026-10-24.md), the founding survey (`docs/kicad-services-survey-2026-10-12.md`), and direct checks in kproj and jBOM (cited by file).
- Open tickets: `gh issue list --state open` on 2026-12-12.
- Grouping is by capability, not by menu item. UI-only work (selection, dialogs, undo, cross-probe, interactive routing) is out of this list, as #62 says.

## Marks

- **I**: in 1.0 and implemented. The package call is named.
- **1.0**: planned for 1.0 by owner decision; not implemented yet. The ticket is named.
- **P**: in the 1.0 API as a placeholder. It raises `FileKindNotImplementedError` or `OperationNotImplementedError` before any disk access.
- **L**: planned after 1.0. The ticket or the ADR deferral is named.
- **X**: out of scope. The reason cites AGENTS.md, an ADR, or an owner decision ("out of scope for 1.0").
- **G**: gap. A donor uses the capability, and the package has no implementation and no placeholder.
- **Q**: no ticket, ADR, or placeholder gives a status. The owner decides (see Questions). **Q (open)** marks the untyped read areas that the owner keeps open for discussion.

Rows changed by the owner decisions of 2026-12-12 say "owner, 2026-12-12".

After the owner decisions, no row keeps a **G** mark. Rows that were gaps say "Was **G**" or list the donor use.

## 1. Projects and settings

- Find and load a project from a directory or any file in it. **I**: `Project.load(ref)`; level 0 `ProjectFile.load(path)`, `ProjectFile.empty(path)`.
- Join loaded parts; join a project to the root. **I**: `Project.begin(...)`, `KiCad.begin(...)`, `KiCad.load()`, `KiCad.add(project)`, `KiCad.load_project(ref)`.
- Read text variables. **I**: `ProjectFile.text_variables`, `Project.text_variables`.
- Read other `.kicad_pro` content (net classes, ERC and DRC settings, board setup, BOM presets). **I** as raw JSON only: `ProjectFile.data`. No typed read.
- Edit and save `.kicad_pro`. **P**: `ProjectFile.save()`, `save_as()` raise `OperationNotImplementedError`. **L**: [#98](https://github.com/plocher/kicad-primitives/issues/98) (save); typed settings edit is deferred on `docs/projects.md`.
- Edit net classes and net-class assignments. **Q (open)**: no typed read or edit and no placeholder; part of `.kicad_pro` editing. Typed `.kicad_pro` content is under discussion (owner, 2026-12-12).
- Read `kicad_common.json` (path variables, auto-backup). **I**: `Settings.load(path)`, `Settings.empty(path)`, `path_variables`, `auto_backup`, `data`.
- Save `kicad_common.json`. **P**: `Settings.save()`, `save_as()`. **L**: [#98](https://github.com/plocher/kicad-primitives/issues/98).
- Find the configuration directory and KiCad version. **I**: `settings.config_home_hint()`, `default_config_base()`, `versioned_config_dirs()`, `kicad_cli_version()`; `kicad.kicad_version()`, `kicad.config_dir()`.
- Other per-user settings files (`eeschema.json`, `pcbnew.json`, colors, hotkeys). **X**: application UI state; clients own application workflows (ADR 0008).
- Project-local settings `.kicad_prl`. **P**: `placeholders.ProjectLocalSettings`.
- Save the project's documents. **I**: `Project.save()`, `Schematic.save()`.
- Save the project under a new name or directory. **I**: `Project.save_as()` (bounded relocation profile; ADR 0011 D8 note records the differences from KiCad).
- Archive the project (KiCad "Archive Project", ZIP backups). **I**: `Project.backup(destination, size_limit_bytes=None)`.
- Unarchive a project. **X**: out of scope for 1.0 (owner, 2026-12-12). No donor use found.
- New project from a template (KiCad project templates). **X**: out of scope for 1.0 (owner, 2026-12-12). Level 0 has `empty(path)` for each loaded kind. No donor use found.
- Project lock. **I**: `Project.open()`, `close()`, `lock_status()`, `lock_targets`; level 0 `kicad_primitives.locks`. A package lock for libraries: **L** (ADR 0010 D7).
- Local history (`.history`, Git-backed). **L**: [#58](https://github.com/plocher/kicad-primitives/issues/58), [#59](https://github.com/plocher/kicad-primitives/issues/59), [#60](https://github.com/plocher/kicad-primitives/issues/60).
- Changed-on-disk check, validity check, backup as separate calls. **I**: `changed_on_disk()`, `validate()` on each model; `SymbolLibrary.backup()`.
- Revert. **I** in part: `SheetFile.revert()`, `Schematic.revert()`. Library and item revert: **L** (ADR 0010 D7).
- Level-2 conveniences (`save_safely`, `save_if_safe`). **L**: ADR 0010 D5; none ships until needed.
- Variants (KiCad 10 design variants; `--variant` on `sch export bom` and `sch export netlist`). **L**: ADR 0006 deferral, no ticket. jBOM #382 and kproj #66 are spikes, not current use.

## 2. Schematics

### Read

- Load one sheet file; make an empty one. **I**: `SheetFile.load(path)`, `SheetFile.empty(path)`.
- Placed symbols: merged fields, identity, transform, unit, flags. **I**: `SheetFile` placed-symbol read (`docs/schematics.md`).
- Title block. **I**: `TitleBlock` on sheet files.
- Wires, junctions, labels (local, global, hierarchical), no-connects, sheet edges. **I**: geometry and electrical-structure read.
- Embedded library symbols (`lib_symbols`). **I**: `EmbeddedSymbol`.
- Buses, bus entries, bus aliases, net-class directives, graphic shapes, text boxes, tables, images, rule areas. **Q (open)**: kept as opaque content; no typed read and no placeholder. No donor use found. Under discussion (owner, 2026-12-12).
- Embedded files (fonts, datasheets inside the file). **Q (open)**: under discussion (owner, 2026-12-12). Kept as opaque content. kDoctor reads an embedded `.kicad_wks` (base64 and Zstandard, `poc/services/embedded_wks_service.py`); that is pathfinding code.

### Hierarchy and instances

- Sheet tree, parent-relative file paths, top-level sheets. **I**: `Project.schematic()`, `Schematic.files`, `root_files`, `file(path)`, `SheetFile.sheet_symbols`.
- Sheet instances (`SCH_SHEET_PATH`), per-instance references and values, multi-instance sheets. **L**: [#79](https://github.com/plocher/kicad-primitives/issues/79) (grilling).
- Sheet-symbol edits (add, rename, pins). **L**: [#79](https://github.com/plocher/kicad-primitives/issues/79).

### Edit and create

- Set and delete placed-symbol attributes. **I**: `PlacedSymbol.set_attribute`, `PlacedSymbol.delete_attribute`.
- Update an embedded symbol from its library. **I**: `EmbeddedSymbol.update_from_library(library, name)`.
- Rename a library item and repoint project references. **L**: [#76](https://github.com/plocher/kicad-primitives/issues/76).
- Reference annotation (annotate, clear, renumber). **P** in part: a differing Reference raises (`docs/schematics.md`). Full annotation: **L** (deferred on `docs/schematics.md`; no ticket). kDoctor `poc/renumber_power_refs.py` renumbers power references; it is a script, not current use.
- Flag editing (DNP, exclude from BOM, board, simulation). **P** in part: flag names raise on `set_attribute`. **L**: deferred on `docs/schematics.md`; no ticket.
- Place, move, or delete symbols, wires, labels, and junctions (geometry edit); create a schematic from items. **L**: ADR 0006 deferral; [#84](https://github.com/plocher/kicad-primitives/issues/84) (grilling: item creation in or after 1.0). No placeholder for item creation.
- Copy placed symbols between schematics. **Q**: kDoctor `poc/sch_symbol_transfer.py` does this; it is a script. Overlaps [#84](https://github.com/plocher/kicad-primitives/issues/84).
- Edit symbol fields in bulk (KiCad "Symbol Fields Table"). **I** as a client sequence over `set_attribute` (ADR 0008: clients own iteration).
- Update symbols from library for the whole schematic; change symbols. **I** as a client sequence over `update_from_library`. Structural differences raise.
- Assign footprints (CvPcb), `.cmp` back-import. **I** as `set_attribute("Footprint", ...)`. CvPcb filtering logic: **X**, application workflow (ADR 0008).
- Canonical-token check for created and changed nodes. **L**: [#85](https://github.com/plocher/kicad-primitives/issues/85) (task; a test gate, not API).
- Upgrade the file format (`sch upgrade`). **X**: out of scope for 1.0; its job is to bring pre-10 files to KiCad 10 (owner, 2026-12-12). Railroad uses `kicad-cli sch upgrade --force` on copies as a check (`Railroad/SPCoast/edits/2026-10-19-processor-node.py`). The package writes format `20260306` only for edits and has no upgrade call.

### Checks and outputs

- ERC on the project. **I**: `Project.erc()` (pending snapshot).
- ERC on one sheet file. **P**: `SheetFile.erc()` raises (document-only ERC is not a complete design).
- ERC exclusions and severities edit. **Q (open)**: read in reports; no edit. Part of typed `.kicad_pro` content, under discussion (owner, 2026-12-12).
- Netlist, KiCad S-expression format. **I**: `Project.netlist()`; exchange `Netlist.load`, `export_netlist`, `obtain_netlist`.
- Netlist, other formats (`kicadxml`, `cadstar`, `orcadpcb2`, `spice`, `spicemodel`, `pads`, `allegro`). **L**: deferred on `docs/netlist.md`; no ticket. Not in 1.0 (owner, 2026-12-12: low-use exports out of scope for 1.0).
- Compare connectivity before and after an edit. **I**: `Netlist ==`, `connectivity_sets()`.
- Live connectivity without an export (trace). **L**: ADR 0006 deferral.
- SVG export, full hierarchy. **I**: `Project.export_svgs(output_dir)`.
- SVG plot options (page selection, theme, black and white). **L**: deferred on `docs/schematics.md`. kproj uses `--pages 1` (root page only, `kproj/src/kproj/services/schematic_exporter.py`); a client can take the root page from the full set.
- PDF export. **1.0**: [#111](https://github.com/plocher/kicad-primitives/issues/111), implement in 1.0 beside SVG (owner, 2026-12-12); blocks the release, [#68](https://github.com/plocher/kicad-primitives/issues/68). Was **G**: kproj `SchematicExporter.export_pdf` runs `sch export pdf` (`schematic_exporter.py:140`).
- DXF, HPGL, PostScript plots. **X**: out of scope for 1.0 (owner, 2026-12-12). No donor use found.
- BOM export (`sch export bom`, `python-bom`). **X** for BOM file generation: consumer product logic (ADR 0006 standing exclusions). The data for a BOM is **I** (placed-symbol read).

## 3. Symbol libraries

- Load, make empty, inspect declared and effective (inherited) content. **I**: `SymbolLibrary.load`, `empty`.
- Attributes: set, add, delete. **I**.
- Pins: add, set, delete. **I**.
- Symbols: create, rename, delete, copy, copy across libraries. **I**.
- Graphics anchors: unit-0 shared body, rectangles and body text add, set, delete. **I**: `ensure_body`, `add_rectangle`, `add_text`, `SymbolRectangle.set/delete`, `SymbolText.set/delete`.
- Other graphic primitives (arcs, circles, polylines, Bézier, text boxes), stroke, fill, text effects. **L**: deferred on `docs/symbol-libraries.md` (ADR 0006 artwork-editor deferral).
- Unit split and restructure; body styles beyond existing ones. **L**: ADR 0006 reconciliation post-1.0 TBD.
- SVG export. **I**: `SymbolLibrary.export_svgs(...)`.
- Save, save-as, native `.bak` backup, validate, changed-on-disk. **I**.
- Upgrade the library format (`sym upgrade`). **X**: out of scope for 1.0 (owner, 2026-12-12; see `sch upgrade`). Railroad uses `kicad-cli sym upgrade --force` on copies (same script as above). The package writes `20251024` only and has no upgrade call.
- Legacy `.lib` and `.dcm` read. **X**: legacy formats are out of scope for 1.0 (owner, 2026-12-12). ADR 0001 says older formats are read-only "when cheap"; `.lib` is a different, non-S-expression format.
- Database libraries (`.kicad_dbl`) and HTTP libraries (`.kicad_httplib`). **L**: rows are stored, not interpreted (`docs/tables.md`, "remote and plugin resolution" deferred).
- Import from other tools (Altium, Eagle, CADSTAR, EasyEDA, and others). **X**: the Eagle conversion product is deferred in AGENTS.md (Defer list) and conversion is consumer product logic (ADR 0006).
- Symbol checker (KiCad "Check Symbol"). **Q**: `validate()` checks write validity, not KiCad's library lint. FieldUnit-Subdivision `tools/contract/lint_symbol_fields.py` lints fields; that is consumer policy.

## 4. Footprint libraries

- Load one footprint; make an empty one; pads, pad counts, filter match. **I**: `Footprint.load`, `empty`, `pads`, `pad_count`, `unique_pad_count`, `matches_filters`.
- Footprint attributes: set, add, delete; rename in memory. **I**.
- Library directory: summaries, refresh, delete, rename. **I**: `FootprintLibrary`; level 1 `LoadedFootprintLibrary`.
- Create and copy. **I** as level-0 sequences (`Footprint.empty(p).save_as(p)`, `Footprint.load(a).save_as(b)`).
- Pad, graphics, and geometry editing. **L**: ADR 0006 deferral (footprint definition editing).
- 3D model references in a footprint. **X**: 3D models are out of scope until requested (ADR 0002).
- SVG export of footprints (`fp export svg`). **L**: deferred on `docs/footprint-libraries.md`. No donor use found.
- Upgrade the library format (`fp upgrade`). **X**: out of scope for 1.0 (owner, 2026-12-12; see `sch upgrade`).
- Footprint lineage compare (placed footprint against the library). **X** as compare logic: consumer logic (`docs/footprint-libraries.md`). The board-side update is **L**: [#107](https://github.com/plocher/kicad-primitives/issues/107).
- Footprint wizards. **X**: KiCad plugin Python runtime (ADR 0006 standing exclusion).
- Legacy `.mod` and foreign libraries (Altium `.PcbLib`, Eagle `.lbr`, gEDA). **X**: conversion product (AGENTS.md Defer list).

## 5. Library tables and resolution

- Load and make empty `sym-lib-table` and `fp-lib-table`; edit rows; save. **I**: `LibraryTable.load`, `empty`, `add_entry`, `rename`, `set_uri`, `delete`, `save`, `save_as`.
- Nested tables in include order; project over global; `${VAR}` expansion; `KIPRJMOD`. **I**: `root.symbol_tables`, `project.symbol_tables`, collections `entries`, `entry(nickname)`.
- Register a library on an explicit table. **I**: `coll.add(library, nickname=None, *, table)`.
- Load a library by nickname or by path. **I**: `coll[nickname]`, `coll.load(path)`.
- URI to path and path to URI; find candidate libraries. **I**: `uri_to_path`, `path_to_uri`, `find_libraries`.
- `design-block-lib-table`. **P**: `placeholders.DesignBlockLibraryTable`. Product API: **L** (ADR 0006 deferral).
- Remote and plugin library types (database, HTTP, imported formats). **L**: stored, not interpreted (`docs/tables.md`).

## 6. PCBs

### Read

- Load a board; make an empty one; version, generator, title block, origins. **I**: `Board.load`, `Board.empty`.
- Placed footprints: reference, value, `lib_id`, placement, side, layer, attributes, flags, sheet provenance, pads. **I**: `Board.footprints`, `PlacedFootprint`.
- Pad nets, tracks and vias, zones, net classes, layer stack, board outline, dimensions, groups, text. **Q (open)**: under discussion (owner, 2026-12-12). "Not owned yet (later read facts)" on `docs/pcbs.md`; no ticket and no placeholder.

### Edit and create

- Board geometry editing (place, move, route, zones). **L**: ADR 0006 deferral.
- Update a placed footprint from its library. **L**: [#107](https://github.com/plocher/kicad-primitives/issues/107).
- Update PCB from schematic (forward annotation); update schematic from PCB (back annotation). **L**: deferred past 1.0 as a focused later effort, a level-1 or level-2 mechanism that keeps the two in-memory models in sync, with many options (owner, 2026-12-12). No API in 1.0. No donor use found.
- Zone fill. **I** in part: `Project.drc(refill_zones=True)` fills on the stage for the check only. A saved fill: **X** as donor practice, because jBOM fills through `pcbnew` in its plugin (`jbom/plugin/zone_filler.py`), and plugin Python is out of scope (ADR 0006).
- Board upgrade (`pcb upgrade`). **X**: out of scope for 1.0 (owner, 2026-12-12; see `sch upgrade`).
- Custom design rules `.kicad_dru`. **P**: `placeholders.DesignRules`. DRC already stages the file when present.

### Checks and fabrication outputs

- DRC, with optional schematic parity. **I**: `Project.drc(schematic_parity=False, refill_zones=False)`.
- Gerbers. **I**: `Project.export_gerbers(output_dir, layers=None, protel_extensions=True)`.
- Drill files and maps. **I**: `Project.export_drill(output_dir, separate_plated=False, map_format=None)`.
- IPC-D-356 netlist. **1.0**: [#112](https://github.com/plocher/kicad-primitives/issues/112), implement in 1.0 beside gerbers and drill (owner, 2026-12-12); blocks the release, [#68](https://github.com/plocher/kicad-primitives/issues/68). Was **G**: jBOM `gerber_service.py:350` runs it when `include_netlist` is set. See the donor defect below.
- Position files (`pcb export pos`). **L**: deferred on `docs/pcbs.md`; no ticket. jBOM makes CPL files from board data (consumer product logic, **X**); the board read it needs is **I**.
- IPC-2581, ODB++, GenCAD, board statistics. **X**: out of scope for 1.0 (owner, 2026-12-12). No donor use found.
- PCB plots: PDF, SVG, DXF, PostScript. **X**: out of scope for 1.0 (owner, 2026-12-12). No donor use found.
- Specctra DSN export and SES import (external autorouter). **X**: out of scope for 1.0 (owner, 2026-12-12). No donor use found.

### 3D

- 3D render to PNG or JPEG (`pcb render`). **L**: deferred past 1.0 (owner, 2026-12-12), as on `docs/pcbs.md`. kproj uses it (`kproj/src/kproj/services/pcb_exporter.py:128`).
- STEP export. **L**: deferred past 1.0 (owner, 2026-12-12), as on `docs/pcbs.md`. kproj uses it (`pcb_exporter.py:145`).
- Other 3D exports (STEPZ, BREP, XAO, GLB, VRML, STL, PLY, U3D, 3D PDF) and IDF. **X**: 3D models out of scope until requested (ADR 0002).

### Import

- Import non-KiCad boards (`pcb import`: PADS, Altium, Eagle, CADSTAR, Fabmaster, P-CAD, SolidWorks) and schematics. **X**: conversion product (AGENTS.md Defer list; ADR 0006 consumer product logic).

## 7. Worksheets (drawing sheets)

- Load and edit `.kicad_wks`. **P**: `placeholders.DrawingSheet`.
- Update a project's embedded worksheet from a library. **L**: AGENTS.md lists worksheets as a future member of the `update_from_library` family; no ticket.
- Title-block and drawing-sheet fields on documents. **I** for title-block read on sheet files and boards.

## 8. Design blocks

- `design-block-lib-table`. **P** (see section 5).
- Design-block libraries (`.kicad_blocks` directories) and blocks (`.kicad_block` directories): read, place, update, unlink. **L**: deferred past 1.0 as a focused later effort; design blocks were fragile in early 10.x releases (owner, 2026-12-12). No placeholder in 1.0. kDoctor `poc/services/design_block_service.py` reads blocks and block drift, and `poc/unlink_design_block.py` unlinks one. These are pathfinding scripts. ADR 0010 D3 lists only the table, so the two directory kinds have no placeholder.

## 9. Jobsets

- Load and edit `.kicad_jobset`. **P**: `placeholders.Jobset`.
- Run a jobset (`jobset run`). **X** in the package's frame: a jobset is an orchestration of outputs, and fabrication orchestration is consumer product logic (ADR 0002, ADR 0006). The single outputs it runs are listed in their areas above.

## 10. Simulation

- SPICE model attributes on symbols (`Sim.*`). **I** as ordinary attributes (read and set).
- Run a simulation, read results, workbooks (`.wbk`), SPICE netlist export. **X**: out of scope for 1.0 (owner, 2026-12-12). No donor use found.

## 11. Plugins, scripting, and the IPC API

- KiCad IPC API (`api/proto/`: board, schematic, and common commands) as a backend. **X**: wrong runtime for the default path (ADR 0006 standing exclusion; AGENTS.md).
- `pcbnew` Python and action plugins. **X**: same exclusion.
- Plugin and Content Manager (PCM) packages. **X**: application runtime, not KiCad file I/O.
- Native backends that replace `kicad-cli` per capability. **L**: [#86](https://github.com/plocher/kicad-primitives/issues/86) (research), ADR 0012 section 9.
- Agent tool surface (MCP, CLI with JSON Schema). **L**: ADR 0012, post-1.0 sibling artifact.
- A public `kicad-cli` module. **X**: ADR 0002, ADR 0007.

## 12. Other KiCad tools

- Gerber viewer (GerbView), PCB calculator, image converter (bitmap to symbol or footprint), drawing-sheet editor UI, 3D viewer UI. **X**: these are applications, not KiCad project and library I/O (ADR 0002 seven areas). The drawing-sheet file itself is **P** (section 7).

## Donor defect found

jBOM runs `kicad-cli pcb export ipc356` (`jBOM/src/jbom/services/gerber_service.py:359`). KiCad 10.0.1 has no such subcommand; its name is `ipcd356` (`kicad-cli pcb export --help`). The jBOM call fails on KiCad 10. Per AGENTS.md this is donor debt, not package policy. The planned 1.0 IPC-D-356 export uses the KiCad 10 name.

## Gaps (donor use, no call and no placeholder)

The review found six. The owner decisions give each a status:

1. Schematic PDF export (kproj): planned for 1.0, [#111](https://github.com/plocher/kicad-primitives/issues/111).
2. PCB 3D render to PNG (kproj): deferred past 1.0.
3. PCB STEP export (kproj): deferred past 1.0.
4. IPC-D-356 netlist export (jBOM, optional step): planned for 1.0, [#112](https://github.com/plocher/kicad-primitives/issues/112).
5. `sch upgrade` and `sym upgrade` (Railroad one-off scripts): out of scope for 1.0.
6. Design-block library and block file kinds (kDoctor pathfinding): deferred past 1.0.

## Questions for the owner

The questions as the review asked them. The owner's answers are in the next section.

1. **Schematic PDF export.** Add `Project.export_pdf(...)` in 1.0, add a placeholder, or leave it to the consumer? kproj uses it today.
2. **IPC-D-356.** Add it beside gerbers and drill in 1.0 (it is a fabrication output), add a placeholder, or leave it out? jBOM uses it as an option.
3. **Render and STEP.** Does the ADR 0002 "3D models" exclusion cover board render and STEP export? If not, should 1.0 have placeholders for them, since kproj uses both and `docs/pcbs.md` already defers them?
4. **Format upgrade.** Is an upgrade call (`sch`, `sym`, `fp`, `pcb upgrade`) part of the 1.0 API, a placeholder, or out of scope? Railroad uses it as a check on copies.
5. **Design-block directories.** Should `.kicad_blocks` and `.kicad_block` join the ADR 0010 D3 placeholder table beside `design-block-lib-table`?
6. **Forward and back annotation** (update PCB from schematic; update schematic from PCB). These are KiCad's main cross-document operations. Is a placeholder in the 1.0 API needed for a "complete" shape, or is this post-1.0 with no API?
7. **Board read facts** that `docs/pcbs.md` lists as "not owned yet" (nets, tracks, vias, zones, net classes, stack-up). Are they post-1.0 with no API, or do they need named placeholders in 1.0?
8. **Schematic items with no typed read** (buses, bus aliases, shapes, text boxes, tables, images, rule areas) and **embedded files**. Post-1.0 with no API, or placeholders?
9. **`.kicad_pro` typed content** (net classes, ERC and DRC settings, BOM presets). Is `ProjectFile.data` (raw JSON) enough for 1.0, with typed edits after [#98](https://github.com/plocher/kicad-primitives/issues/98)?
10. **Simulation.** Out of scope (and recorded so), or post-1.0?
11. **Other exports with no donor use** (schematic DXF, HPGL, PostScript; PCB PDF, SVG, DXF, PostScript; IPC-2581, ODB++, GenCAD, statistics; Specctra DSN and SES; other netlist formats). Is "post-1.0, add on request" the status for all of them?
12. **Project templates and unarchive.** Post-1.0, or out of scope?
13. **Legacy formats** (`.lib`, `.dcm`, legacy `.sch`, `.mod`). Is "read-only when cheap" (ADR 0001) a 1.0 promise for any of them?

## Owner decisions (2026-12-12)

Source: the owner's comment on [PR #109](https://github.com/plocher/kicad-primitives/pull/109). The rows above carry the resulting marks.

- **Schematic PDF and IPC-D-356 exports (Q1, Q2):** implement both in 1.0, beside SVG and beside gerbers and drill: [#111](https://github.com/plocher/kicad-primitives/issues/111) (PDF) and [#112](https://github.com/plocher/kicad-primitives/issues/112) (IPC-D-356). Both block [#68](https://github.com/plocher/kicad-primitives/issues/68).
- **PCB render and STEP (Q3):** deferred past 1.0.
- **Format upgrade, `sch`, `sym`, `fp`, and `pcb upgrade` (Q4):** out of scope for 1.0. Its job is to bring pre-10 files to KiCad 10.
- **Design-block directories (Q5):** deferred past 1.0, as a focused later effort. Design blocks were fragile in early 10.x releases; jBOM and kDoctor found many blocking issues with them.
- **Forward and back annotation (Q6):** deferred past 1.0, as a focused later effort. It is a level-1 or level-2 mechanism that keeps the two in-memory models in sync, with many options and many ways to fail.
- **Simulation, project templates and unarchive, legacy formats, low-use exports (Q10–Q13):** out of scope for 1.0.
- **Untyped read areas (Q7–Q9):** open, under discussion with the owner. These are board nets, tracks, vias, zones, and stack-up; schematic buses, shapes, tables, and embedded files; and typed `.kicad_pro` content. The owner calls them a blind spot: secondary to the work so far, but critical when a design uses them. The rows are marked **Q (open)**.
