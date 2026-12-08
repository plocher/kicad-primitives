# Changelog

## Unreleased

- Add the level-1 `KiCad` root, library collections, and `table.add`; remove `LibraryTables` (#92). Breaking, pre-1.0:
  - Add `KiCad.begin(settings, symbol_table, footprint_table, *, environment=None, base_directory=None)` to `kicad_primitives.kicad`: joins loaded parts and reads nothing. `KiCad.load(config_home=None, version=None, *, kicad_cli=None)` finds the config directory (may run `kicad-cli --version`), loads the three files (empty models when absent; an invalid `kicad_common.json` raises), and calls `begin` with the process environment and working directory.
  - Add `root.symbol_libraries` (`SymbolLibraries`) and `root.footprint_libraries` (`FootprintLibraries`): `nicknames`, `entries`, `entry(nickname)`, `coll[nickname]` (loads on first use, same object after), `coll.load(path)` (joins marked not in a table), `nickname_of(library)`, `loaded`. `root.symbol_tables` / `footprint_tables` list joined tables in include order.
  - Add `LoadedFootprintLibrary`: `contents` (the level-0 `FootprintLibrary`), `footprint(name)` (one live footprint per file), `footprints`, `is_modified`, `rename(old, new)` (KiCad-like; updates the live footprint), and `delete(name)`.
  - Add `LibraryTable.add(library, nickname=None)` on a joined table: nickname defaults to the file stem; the URI uses `${KIPRJMOD}` (project table), a path variable, or an absolute path.
  - Add pure `uri_to_path` and `path_to_uri`, and module function `find_libraries`, to `kicad_primitives.tables`. `TableEntry.resolved_path` and `included_table` work on tables that joined a root; on a lone table they raise `LibraryTablesError`.
  - Remove `LibraryTables` (`open`, `libraries`, `resolve`, `table`, `table_path`, `portable_uri`, `find_libraries`, `is_modified`, `config_home`). The tables module no longer reads `kicad_common.json` or `.kicad_pro`.
  - Interim gap: project tables join the root in #93; until then, resolve a project table with `LibraryTable.load` and `uri_to_path`.
  (`docs/kicad.md`, `docs/tables.md`, `docs/symbol-libraries.md`, `docs/footprint-libraries.md`, `docs/settings.md`, `docs/schematics.md`)

- Split the footprint models by level (#100). Breaking, pre-1.0:
  - Add `Footprint.load(path)`: one `.kicad_mod` file as a level-0 model, a new independent model on every call.
  - `FootprintLibrary` is now the directory's table of contents plus two immediate file operations: `load(path)`, `path`, `name`, `summaries`, `summary(name)`, `failures`, `refresh()`, `delete(name)`, and `rename(old, new)`.
  - `rename` follows KiCad for a footprint that is not open: rewrite the internal name and a matching Value, delete the old file, then write the new one, so a case-only rename works on a case-insensitive file system (owner, 2026-12-08). A write failure after the delete raises the new `FootprintRenameError`, which carries the content. It touches no loaded model.
  - Remove the level-1 membership from `FootprintLibrary`: `footprint(name)`, `footprints`, `is_modified`, the live-footprint cache, and the live-handle updates. Remove `create`, `copy`, and `copy_from`; they are level-0 sequences (create: `Footprint.empty(p).save_as(p)`; copy: `Footprint.load(a).save_as(b)`).
  - Remove `FootprintLifecycleError`: no level-0 call makes a stale footprint. `library.delete(name)` removes the file only; a loaded model of it reports `changed_on_disk()`.
  - ADR 0009 and AGENTS.md now give KiCad's rename order (delete, then write) and say that create and copy are level-0 sequences.
  (`docs/footprint-libraries.md`)

- Split the configuration directory into level-0 pieces and a level-1 combination (#99). Breaking, pre-1.0:
  - Remove `kicad_primitives.settings.find_config_dir()` (no alias).
  - Add level-0 pieces to `kicad_primitives.settings`: `config_home_hint()`, `default_config_base()` (Linux now honors `XDG_CONFIG_HOME`), `versioned_config_dirs(base)` (a list of frozen `ConfigDirInfo` records: `version`, `path`, `modified`, and which of `sym-lib-table`, `fp-lib-table`, `kicad_common.json` the directory holds; it picks nothing), `kicad_cli_version(kicad_cli=None, *, use_cache=True)` (runs `kicad-cli --version`, returns `major.minor`, caches per process per resolved executable), and `TARGET_KICAD_VERSION = "10.0"`. Add `KicadVersionError` and `KicadCliConfigError` (a set but unusable explicit path or `KICAD_CLI`); re-export `KicadCliNotFoundError`.
  - Add `kicad_primitives.kicad` (level 1): `kicad_version(version=None, *, kicad_cli=None, use_cache=True)` picks an explicit version, else the installed KiCad's version, else the newest versioned config directory (tables or not, as KiCad 10), else the target (owner, 2026-12-08). It falls back only when nothing is configured; a configured but unusable `kicad-cli` raises. `config_dir(...)` is the config base plus that version directory.
  - Fix: `KICAD_CONFIG_HOME` now gets KiCad's version directory (`KICAD_CONFIG_HOME/10.0`), as KiCad's `CalculateUserSettingsPath` does. It was used as the directory itself.
  - `KiCad.load()`, ERC (with its `kicad_cli`), and project save-as use the full order. ADR 0010 D2 records that ADR 0009's "runs KiCad only when that is its stated purpose" applies to level 0 (owner, 2026-12-08). ERC now accepts `"vars": null` in `kicad_common.json`, which KiCad 10 writes on first start.
  (`docs/settings.md`, `docs/tables.md`)

- Implement ADR 0010 D3 level-0 loaders, empty models, and placeholders (#91):
  - Add `kicad_primitives.settings`: `find_config_dir()` finds the KiCad configuration directory (`KICAD_CONFIG_HOME`, else the first platform candidate with a table file, else the `10.0` candidate) and is now the one locator for the table, ERC, and project save-as code. `Settings.load(path)` reads one `kicad_common.json` into a read-only model with `path`, `path_variables`, `auto_backup` (`AutoBackup`: `enabled`, `format`, `location`, `limit_total_size`, as the file holds them, `None` when absent), and `data`. Invalid JSON raises `InvalidSettingsError`. `save()` and `save_as(path)` exist and raise `OperationNotImplementedError` (a `NotImplementedError`) before any disk access (owner, 2026-12-08).
  - Add `ProjectFile` to `kicad_primitives.projects`: `ProjectFile.load(path)` reads one `.kicad_pro` into a read-only model with `path`, `top_level_sheets`, `text_variables`, and `data`; its `save()` and `save_as(path)` raise `OperationNotImplementedError` before any disk access. `Project`, `LibraryTables`, and project save-as read the project file through it; `Project`'s public behavior does not change.
  - One reader per file: `LibraryTables` and ERC read `kicad_common.json` through `Settings`. `LibraryTables` still treats a missing or invalid file as no variables; ERC still raises `ErcContextError`.
  - Add empty models that need no file and touch no disk: `Settings.empty(path)`, `ProjectFile.empty(path)`, `LibraryTable.empty(path, library_type)`, `SymbolLibrary.empty(path)`, `SheetFile.empty(path)` (new root UUID), and `Footprint.empty(path)` (the minimal footprint of `FootprintLibrary.create`, named by the stem). `save()` creates the file.
  - Add `kicad_primitives.placeholders`: `Board` (`.kicad_pcb`, until #34), `DrawingSheet`, `DesignRules`, `ProjectLocalSettings`, `Jobset`, and `DesignBlockLibraryTable`. Their `load(path)` and `empty(path)` raise `FileKindNotImplementedError`, a subclass of `OperationNotImplementedError`, before any disk access.
  (`docs/settings.md`, `docs/projects.md`, `docs/tables.md`, `docs/symbol-libraries.md`, `docs/schematics.md`, `docs/footprint-libraries.md`)

- Implement ADR 0010 D1, D3, and D6 at level 0: `load(path)`, and no model close, discard, `with`, `on_close`, or registry (#90). Breaking, pre-1.0:
  - `SymbolLibrary.load(path)`, `FootprintLibrary.load(path)`, `SheetFile.load(path)`, and `Netlist.load(path)` replace `open()`. Each takes one explicit filesystem path and returns a new, independent model on every call (`load(p) is not load(p)`). The nickname-or-path string dispatch, the `tables=` argument, and the hidden default `LibraryTables.open()` lookup are removed. To load by nickname until library collections land (#92), resolve the path with `LibraryTables.resolve()` and load it.
  - Add `LibraryTable.load(path)`: one table file as a level-0 model. The library type comes from the file's root; `scope` is `None`; a missing file raises `FileNotFoundError`. On a loaded table, `TableEntry.resolved_path` and `included_table` raise `LibraryTablesError` until #92. `LibraryTable.scope` is now `LibraryScope | None`. Tables reached through `LibraryTables` keep their behavior.
  - Remove the process-wide open registry.
  - Remove `close()`, `discard()`, `is_closed`, and `with` support from `SymbolLibrary`, `FootprintLibrary`, `Footprint`, `LibraryTable`, and `SheetFile`, and remove `FootprintLibrary` `on_close` and `kicad_primitives.footprints.OnClose`. Remove the now unused `LibraryLifecycleError`, `SchematicLifecycleError`, and `FootprintConflictError`, and the `UnsupportedSchematicOperationError` on a close or discard of one project-held sheet file. A project-held sheet file still follows `Project.close()`/`discard()` until #93.
  - Inside one model, a part reached twice is the same object (ADR 0010 D4): `FootprintLibrary.footprint(name)` returns one live footprint per library model.
  - `Footprint.save_as(path)` loses `overwrite=` and refuses an existing destination, like the other single-file save-as calls. It writes and rebinds only, with no library membership logic (owner, #90; membership moves to #92): the footprint leaves the live set of the library it was reached through, and no library model is joined. The public `Footprint.library` property is removed.
  - `FootprintLibrary.rename` no longer refuses a live footprint whose file changed on disk; `Footprint.changed_on_disk()` is the separate check.
  (`docs/symbol-libraries.md`, `docs/footprint-libraries.md`, `docs/tables.md`, `docs/schematics.md`, `docs/netlist.md`, `docs/projects.md`)

- Implement ADR 0010 D3 and D6 at level 0: a bare `save()` and separate check calls (#89). Breaking, pre-1.0:
  - `save()` on `SymbolLibrary`, `LibraryTable`, `SheetFile`, `Footprint`, and `Schematic` takes no `overwrite` argument and checks nothing: no conflict check, no hidden `validate()`, no symbol `.bak` copy, and no retry. Every call writes `to_bytes()`, also for a model with no edits (same bytes), so a file deleted after the load is written again with its remembered mode and an unchanged model is not lost. It still writes atomically (same-directory `.tmp` dotfile, then rename) and still refuses links, multiply linked files, and files with no write permission bits. Known cost (ADR 0010): a bare save can overwrite a file that changed on disk.
  - Add `changed_on_disk()` to `SymbolLibrary`, `LibraryTable`, `SheetFile`, and `Footprint`, backed by the stat-first fingerprint. A missing file counts as changed; for a table that did not exist at open, only a file that now exists counts. `save()` and `save_as()` refresh the fingerprint.
  - Add `SymbolLibrary.backup()`: copy the library file as it is on disk now to native `Foo.bak`, replacing an existing backup; return its path.
  - `validate()` stays public and is no longer a hidden step of any save.
  - `save_as()` no longer compares the source with the fingerprint. It still refuses an existing or unsafe destination.
  - `Schematic.save()` writes every sheet file, children first, with bare saves, as KiCad does (owner, 2026-12-07; ADR 0010 amendment replacing ADR 0011 D3, which wrote only changed sheet files). An unchanged sheet file gets the same bytes; a deleted one is written again. Every sheet file is tried, and `SchematicSaveError` reports each as `written` or `failed` (ADR 0011 D4 candidate B, owner on #89). The conflict class, the `"conflict"` status, the pre-write target check, the error classes, the early stop, and the retry are removed. `Project.save()` still delegates to it.
  - Remove `FileConflictError` (`kicad_primitives.symbols`) and `LibraryTableConflictError` (`kicad_primitives.tables`). `FootprintConflictError` stays for `FootprintLibrary.rename`; `SchematicConflictError` stays for `revert()` and project save-as.
  (`docs/symbol-libraries.md`, `docs/footprint-libraries.md`, `docs/tables.md`, `docs/schematics.md`, `docs/projects.md`)

- Accept ADR 0010 (owner, 2026-11-11) from the #78 grilling (`docs/adr/0010-load-save-locks-and-three-levels.md`): load and save for data, open and close only for locks, a new model on every load, a bare `save()` with separate check calls, and three levels (building blocks, required to be like KiCad, convenience choices). It replaces parts of ADR 0008, 0009, and 0011, and amends the wording of ADR 0012 section 3. Known cost: a bare save can overwrite a file that changed on disk. No code or public API change yet: the code keeps the earlier lifecycle until the implementation tickets land. AGENTS and CONTEXT updated.

- Capture HITL research as adversarial map input and a post-1.0 MCP anchor: `docs/review/hitl-comparison-2026-11-10.md` and proposed ADR 0012 (`docs/adr/0012-future-mcp-tool-surface.md`). Not accepted; not a 1.0 gate; no public API change.
- Add a Structured-B survey of four more KiCad-agent projects (kicad-happy, Seeed kicad-mcp-server, KiCad-AI-Assistant, KiCadAI) and a synthesis with a claim matrix, ranked cracks, and owner decisions (`docs/review/external-survey-synthesis-2026-11-11.md`).
- Amend ADR 0003 (accepted by the owner, 2026-11-11): the write contract is schema-correct output, no corruption outside the operation's scope, and operation-defined scope. Byte preservation measures the second part and is proven by functional and unit tests, not runtime checks. No code change; save paths had no runtime byte checks. AGENTS updated.
- Revise and accept ADR 0012 (owner, 2026-11-11), the post-1.0 agent tool surface anchor: per-call lifecycle with batch and preview for version 1, sessions as version 2, read-only when KiCad holds a lock, open set of release gates, verdict vocabulary with `unknown` for staged adoption, native backend triggers. It schedules no work and is not a 1.0 gate.

- Implement ADR 0011, the schematic document model (#75). Breaking, pre-1.0:
  - Nouns: the one-file class `Schematic` is now `SheetFile` (KiCad `SCH_SCREEN`); `SheetInstance` (the box) is now `SheetSymbol`, and `SheetFile.sheets` is `sheet_symbols`. The new layer-1 `Schematic` is the project's set of sheet trees, with `files`, `root_files`, `file(path)`, `save()`, `validate()`, and `revert()`. `Project.schematic()` returns it; `Project.schematics()` and `Project.schematic(path)` are removed.
  - `Project.open(path=".", on_close="save")`: a directory or any file in it, which must hold exactly one `*.kicad_pro`. Root sheet files come from `top_level_sheets`, else `<name>.kicad_sch`, and must exist (`Project.root_sheet_files`). The PCB is `<name>.kicad_pcb`. `on_close` is `save`, `discard`, or `raise` (`ProjectUnsavedError`).
  - `SheetFile` is a layer-0 artifact: `SheetFile.open(path)` replaces `open_schematic()`; flag-based `is_modified`; fingerprint; `validate()`, `save(overwrite=False)`, `revert()`, `discard()`, `close()`, and `with`.
  - `Schematic.save()` writes only changed sheet files, children first, under the D4 failure policy, and raises `SchematicSaveError` with per-file `SheetSaveResult` entries. `Project.save()` saves owned documents only: no `kicad_cli`, no electrical check, no ZIP, no lock check.
  - Add `Project.backup(destination, size_limit_bytes=None)` and `Project.backup_directory`. Remove `backup_size_limit_bytes`. Fix: a same-second backup after pruning no longer reuses a freed name.
  - `Project.save_as(destination, name)` no longer runs KiCad, writes a ZIP, or checks locks.
  - `EmbeddedSymbol.restore_from` is now `update_from_library(library, name)`; restore intents, the predicted pin-type check, and its placement restrictions are removed.
  - Remove `Project.ensure_writes_allowed()`, `write_is_permitted()`, `ProjectWriteBlockedError`, and `SchematicVerificationError`. `is_locked` stays a query.
  - `Netlist.__eq__` compares component identity and pin-to-net connections, including pin electrical types.
  - `SymbolLibrary` and `LibraryTable`: public `validate()`, flag-based `is_modified`, fingerprint instead of stored bytes, and `save(overwrite=False)`. A clean save writes nothing. The symbol `.bak` holds the disk bytes at save time. Library `revert()` belongs to #78.
  - Fingerprints check a stat stamp (size, device, inode, modification time) before hashing; the file is read and hashed only when the size matches but the stamp does not.
  (`docs/projects.md`, `docs/schematics.md`, `docs/netlist.md`, `docs/symbol-libraries.md`, `docs/tables.md`)
- Add footprint libraries (`kicad_primitives.footprints`, ADR 0009 shape): `FootprintLibrary` is the `.pretty` directory with `summaries` cached at open, explicit `refresh()`, per-file `failures`, live `footprint(name)` returning one object while open, immediate `create`/`copy`/`copy_from`/`delete`/`rename` (rename as KiCad: write new, rewrite name and matching Value, delete old), and an `on_close` decision of `save` (default), `discard`, or `raise`. `Footprint` is one `.kicad_mod` with the full lifecycle: live fields, immutable `Pad`/`PadDrill` values, `pad_count`, `unique_pad_count` (KiCad 10.0.1 `GetUniquePadCount(DO_NOT_INCLUDE_NPTH)`), `matches_filters` (`ki_fp_filters` rules), attribute set/add/delete with byte preservation, a flag `is_modified`, public `validate()`, `save(overwrite=False)` with a conflict error and the explicit `overwrite=True` escape, `save_as(path, overwrite=False)`, `discard()`, `close()`, and `with`. No backup, no partial file, no stray file, no KiCad. Write format `20260206`; older formats read-only; future formats fail. Opt-in native gate `tests/verify_footprint_libraries.py` (`docs/footprint-libraries.md`; #39).

- Shared library open: `SymbolLibrary.open(target, tables=None)` and `FootprintLibrary.open(target, tables=None, on_close="save")` accept a registered nickname or a path. With explicit `tables` a `str` is nickname-first; without, an existing path wins and table failures fall back to the string as a path. A process-wide registry keyed by resolved real path returns the same object for the same library until it is closed or discarded; a footprint library binds to its resolved real path, and a second open with a different `on_close` raises (`docs/symbol-libraries.md`, `docs/footprint-libraries.md`; #39).

- Add `LibraryTables.find_libraries(library_type, roots, pattern="*")` (candidate `.kicad_sym`/`.pretty` under explicit roots, read-only) and `LibraryTables.portable_uri(path)` (`${KIPRJMOD}`/`${VAR}` spelling, else absolute). Registration stays `add_entry`; no `add_library` helper (`docs/tables.md`; #39).

- The private single-file writer accepts a content fingerprint as the baseline, so an artifact can keep the no-silent-overwrite promise without holding its original bytes (ADR 0009). Symbol and table persistence are unchanged.

- Accept ADR 0009, primitives not an executive: the primitive test, file-integrity promises with an explicit `overwrite=True` escape, a `recipes` layer for policy, one artifact lifecycle with public `validate()`, client-side connectivity verification via `Netlist` equality, peer locks as a query, the two-level footprint-library model, the `update_from_library` family, and the list of composites to split (`docs/adr/0009-primitives-not-an-executive.md`).

- Amend ADR 0008 close semantics. Open then close never writes or fails. A dirty `close()` runs the normal save and stays open if that save fails. `discard()` stays terminal. `SymbolLibrary`, `LibraryTable`, and `Project` are context managers: normal exit closes, an exception discards. `Project.close(kicad_cli=...)` also retries ZIP history that an earlier save did not publish. Remove the save-decision bookkeeping (`docs/adr/0008-artifact-objects-and-explicit-persistence.md`, `docs/projects.md`, `docs/symbol-libraries.md`, `docs/tables.md`).

- Add ADR 0006 A **Surface** sections to the Projects, Schematics, Symbol libraries, Tables, and Connectivity usage pages: supported, defined-but-failing, in-progress 1.0, and deferred post-1.0 operations. Add the section to the documentation contract's required order (#67).
- Raise `SchematicSvgError` when two sheets map to one SVG page name. Run `Project.netlist()` and `Project.export_svgs()` with the original project directory as backend CWD, like ERC. Document temporary `Netlist.path`/`source` for project obtains, raw `SymbolText.rotation` units, the full `export_svgs` error list, and deferred live connectivity in the README (#64, #65, #66).

- `ErcSnapshot` now holds the shared `ProjectSnapshot` as `project`, plus its library-table and config-home fields. Remove the duplicate `ErcDocumentSnapshot`; use `ProjectSnapshot.documents` (`SnapshotDocument`). No alias (`docs/schematics.md`; #65).

- Fix SVG sheet mapping for non-ASCII and separator sheet names: apply KiCad 10's page-name rule (`/` and `\` become `_`) and compare in Unicode NFC (`docs/schematics.md`; #64).

- Restore Python 3.11 import compatibility: `TitleBlock.comments` uses an immutable `default_factory` instead of a shared `MappingProxyType` default, which Python 3.11 dataclasses reject. Public type and behavior are unchanged (#70).

- Add `Project.export_svgs(output_dir)`: render full-hierarchy schematic SVGs of the pending snapshot through the shared staging seam, without saving or the write guard. Refuse existing or unsafe output directories; publish only after a validated render. Return `SchematicSvgExport` with per-file `sheet_path`/`source_path` mapping and `ProjectSnapshot` provenance; acquisition failures raise `SchematicSvgError`. No plot options (donor use is full hierarchy or the root page). Add an opt-in native gate (`docs/schematics.md`; #64).

- Add `Project.netlist()`: obtain a netlist of the full pending hierarchy without saving, clearing pending state, or needing the write guard. Return the existing `Netlist` with new `provenance` (`ProjectSnapshot`/`SnapshotDocument`: project and checked-content hashes). Factor one private staging seam shared by save verification, `Project.erc()`, and project exports. Document the Connectivity A surface: supported, not offered, and deferred trace (`docs/netlist.md`; #65).

- Make symbol rectangles and body texts live source-backed handles (`SymbolRectangle`, `SymbolText`) with minimal `set(...)` and `delete()`. Equal values are lexical no-ops; changes replace only target atoms; deleted handles become stale; discard/close invalidate them. `add_rectangle`/`add_text` return the new handle. Rename the immutable value types to `RectangleDefinition`/`TextDefinition`, matching `PinDefinition`/`BodyDefinition` (`docs/symbol-libraries.md`; #66).

- Add `PlacedSymbol.delete_attribute` for one unambiguous custom attribute. Remove only the node and its separator; reject mandatory attributes, flag names, missing, and repeated names. Explicit save keeps unchanged-connectivity verification. Port jBOM alias normalization as a client scenario and extend the native schematic gate (`docs/schematics.md`; #63).

- Record the ADR 0006 acceptance reconciliation: met service rows, remaining 1.0 gaps (#63–#67, #39, #34), release preparation (#68), and owner-confirmed post-1.0 TBDs (`docs/review/adr-0006-reconciliation.md`).

- Reject late edits or terminal exit during final save-as validation before any live handle overwrite or path rebinding. Preserve original identity and newer pending state while retaining completed destination output honestly (#56).

- Add bounded original-safe Project save-as to a fresh directory/stem. Localize JSON identity members, UUID-owned instance labels, and proved PCB sheet provenance; preserve foreign/opaque content and stable owned handles. Copy understood local contexts or reject unsupported dependencies before publication. Verify full electrical identity and destination ZIP before rebinding; retain partial destinations honestly on late failure. Add one repeatable current-format native hierarchy/PCB rename proof (`docs/projects.md`; #56).

- Correct native peer-lock naming to `~<full-original-filename>.lck`. Guard actual project/root/PCB/strict child paths and reject lock presence before source/history writes, including newly appearing locks after partial saves. Remove implicit `pcbnew` importability as a filesystem-save bypass while keeping read/ERC access and explicit helper assertions (#56).

- Preserve latest explicit restore provenance across late exact-revert edits while a frozen Project save advances its baseline. Protect known newer concurrent ZIP history during retention instead of deleting another root's completed snapshot (#56).

- Add strict complete Project file-set persistence, raw PCB freshness, current-state save decisions, and terminal zero-write discard/close guards on owned handles. Prebuild complete native-allowlisted ZIPs from frozen post-save bytes, publish after selected writes, preserve same-second history and latest snapshots under a soft size budget, and report partial-I/O/retry limits. Selected document saves archive saved sibling baselines, not pending edits. Replace regex Sheetfile discovery with the selected structural parser. Project save-as remains the next phase; Git `.history` is deferred (`docs/projects.md`; #55, #56).

- Reject same-inode, same-byte backup rewrites after publication. Compare staged data facts captured before linking or replacing, rather than adopting a concurrent `.bak` version for recovery (#54).

- Add independent SymbolLibrary save-as and current-state close decisions. Discard is terminal and invalidates editable handles. Changed overwrites create native `Foo.bak` backups with safe failure recovery. Guard closed-parent copy/restore while retaining captured restore intent. Record the accepted lifecycle in ADR 0008, AGENTS, and CONTEXT. Project backup/history and multi-file save-as remain pending the owner's backend choice (`docs/symbol-libraries.md`; #54).

- Add physical `LibraryTable` and live `TableEntry` nouns. Buffer localized registration edits, expose pending nested resolution, remove `apply`/dry-run commands, and add explicit single-file save/save-as plus terminal discard/close with current-decision checks. Preserve full raw rows and flags (`docs/tables.md`; #54).

- Expose stable source-backed Symbol, SymbolBody, and SymbolPin objects. Move declared attribute upsert, body/pin edits, and graphics insertion onto those nouns without library-command aliases. Preserve authoring, inheritance inspection, source-local edits, and deleted-handle rejection (`docs/symbol-libraries.md`; #54).

- Fix public table resolution to replay repeated includes in order and detect cycles only on the active branch. Resolve relative includes and leaves from the project directory or a captured standalone base. Share URI resolution with native ERC projection without losing raw registration metadata (`docs/tables.md`; #52).

- Require proof of all requested native ERC severities. Replay repeated nested-table includes in order, and anchor relative include/leaf URIs to the original project's explicit native working directory. Preserve strict cycle and acquisition failures (#40).

- Add `Project.erc()` typed per-sheet reports over pending hierarchy snapshots. Preserve item coordinates/UUIDs, severities/exclusions, check metadata, and original-path/hash provenance. Project native symbol/footprint registrations with raw metadata and original-context paths. Reject report acquisition/context failures explicitly. Document-only ERC remains unsupported (`docs/schematics.md`, `docs/projects.md`; #40).

- Reject cross-cache placement reference ambiguity and unqualified type-correction identities before a restore changes pending source (#37).

- Add stable `EmbeddedSymbol` objects and selected concrete `restore_from` in memory. Preserve placement source and unrelated cache definitions. Support bounded ordinary pin-type corrections with baseline-derived electrical predictions and full exported pin-inventory checks at explicit save. Inheritance, pin names, geometry, hidden/power edits, and ambiguous proof mappings fail explicitly (`docs/schematics.md`; #37).

- Reject duplicate mandatory schematic attributes at intake. Validate raw electrical evidence without collapsing duplicate component references, and preflight all changed destination-directory permissions before replacing any source (#36).

- Add source-backed `PlacedSymbol.set_attribute`: create, localized update, exact no-op, and explicit ambiguity/unsafe-edit failures. Project-owned document and symbol identity retain pending edits across accesses. Add `is_modified`, byte previews, and explicit same-location schematic/project saves with strict source/guard preflight and staged-hierarchy electrical verification. Document bounded lifecycle and staging limits (`docs/schematics.md`, `docs/projects.md`; #36).

- Record the artifact-object library model in ADR 0008: focused in-memory edits, client-owned workflows, observable changes, and explicit persistence choices. Schematic object editing now implements a bounded part of that direction.

- Rename symbol and placed-symbol APIs directly to the canonical Attribute vocabulary: `SymbolAttribute`, `PlacedAttribute`, `attributes`, `attribute()`, `AmbiguousAttributeError`, and `SymbolLibrary.set_attribute` / `add_attribute` / `delete_attribute`. No old-name aliases remain. Behavior and KiCad `(property …)` syntax stay unchanged (`docs/symbol-libraries.md`, `docs/schematics.md`).
- Lock KiCad domain vocabulary in `CONTEXT.md`: flags, attributes, settings, text variables, title-block fields, drawing-sheet fields, and reference annotation.

- Add `kicad_primitives.netlist`: parse kicadsexpr `.net` exchange files, `connectivity_sets` compare helper, and obtain/export via private ADR 0007 `kicad-cli` discovery—distinct from project-owned Connectivity (`docs/netlist.md`; #33).
- Enable cross-library `SymbolLibrary.copy_symbol_from` (declared definition + body rename; `extends` parent must already exist in the destination) (`docs/symbol-libraries.md`).
- Add `kicad_primitives.tables.LibraryTables`: global/project symbol and footprint table discover/read/resolve/write with `${VAR}` expansion, nested `Table` rows, project-over-global nickname resolve, and localized add/remove/rename (`docs/tables.md`; #32).
- Add same-library symbol `create_symbol` / `rename_symbol` / `delete_symbol` / `copy_symbol`; cross-library `copy_symbol_from` fails explicitly until library tables (#38).
- Add symbol graphics B anchors: `ensure_body`, `add_rectangle`, `add_body_text`, body rectangle/text inspection, and `export_svgs` via private ADR 0007 `kicad-cli` discovery—prefer unit-0 shared artwork over copying into every unit (`docs/symbol-libraries.md`; #31).
- Add symbol-library pin `add_pin` / `set_pin` / `delete_pin` on existing `(unit, body_style)` bodies, preserving alternate body styles and ADR 0003 local deltas (`docs/symbol-libraries.md`; #30).
- Add symbol-library `add_property` / `delete_property` for declared fields (private modifier optional), with inheritance-safe boundaries and byte-local deltas (`docs/symbol-libraries.md`; #29).
- Lock the package documentation contract in `docs/DOCUMENTATION.md` (usage pages + docstrings + changelog; generated API reference deferred) and align existing usage pages to the shared section order.
- Add project write lock/guard hooks on `Project` (`lock_file`, `is_locked`, `write_is_permitted`, `ensure_writes_allowed`) with dry-run and in-KiCad bypass (#27).
- Add schematic geometry/electrical structure read on `Schematic` (wires, junctions, labels, global/hierarchical labels, no-connects, sheet edges) for FieldUnit-style ingest (#35).
- Add schematic placed-symbol and title-block read via `Project.schematic` / `Project.schematics` (`kicad_primitives.schematics`): merged fields, uuid, transform, unit, flags; top-level placements only; hierarchy-gated paths (#28).
- Add `kicad_primitives.projects.Project`: open a project directory or `.kicad_pro`, discover optional schematic/PCB companions, list hierarchical schematic files with parent-relative `Sheetfile` resolution, and expose read-only `text_variables` (jBOM donor gates; sheet-walk defect corrected).
- Accept private `kicad-cli` path discovery in ADR 0007: explicit path, then `KICAD_CLI`, platform defaults, `PATH`; lazy hard discovery error; no public `cli` module; `pcbnew` runtime out of scope.
- Accept the 1.0 capability and releasability bar in ADR 0006: macro service surfaces (A), proven cores (B), donor-used floor (C); FieldUnit schematic ingest and symbol authoring in B; functional tests as required evidence; cutover not a gate; deferrals separated from standing exclusions.
- Publish a current lift inventory across the seven functional areas (`docs/review/lift-inventory-2026-10-24.md`), with donor anchors, usage/defect separation, package gaps, and recommended bounded slices.
- Accept distribution and versioning rules in ADR 0005: no released donor dependency before `1.0.0` on public PyPI; pre-1.0 labels informational only; owner WIP via `uv` editable installs and optional Test PyPI probes; no donor version coupling or vendoring.
- Implement explicit-path symbol-library inspection, including private property modifiers, inheritance provenance, immutable snapshots, and unit/body-style pin membership.
- Add byte-localized existing-property edits with reparsing and explicit atomic single-file saves, conflict detection, and link/permission safeguards.
- Port donor behavior tests; add failure/preservation contracts and an opt-in real-library/KiCad gate with a hashed verification record.
- Publish a symbol-library usage recipe and installed typing information; correct ADR 0004's private-property observation.
- Ratify symbol-library inspection and localized existing-property updates as the first functional slice, with its acceptance gates, in ADR 0004 (decision recorded before implementation).
- Accept CircuitDK's source-preserving parser and write contract in ADR 0003, including the verified UUID insertion rule.
- Raise the Python floor to 3.11 and declare the verified `circuitdk-lossless-sexpr==0.1.1` dependency.
- Ratify seven public functional areas and their ownership rules in ADR 0002.
- Keep parsing, text editing, runtime safeguards, and KiCad execution internal.
- Include PCB editing in intended scope, with explicit failure for exposed unimplemented operations.
- Distinguish parity, consumer usability, and package completeness.
