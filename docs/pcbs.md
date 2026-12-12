# PCBs

This page covers the board: the level-0 `Board` model of one `.kicad_pcb` file, and the project operations that run KiCad on the board (DRC, gerber export, drill export).

## Scope

[ADR 0010](adr/0010-load-save-locks-and-three-levels.md) and [ADR 0009](adr/0009-primitives-not-an-executive.md) fix the shape of this surface.

- `kicad_primitives.pcbs.Board` is level 0: one file, one model, one job per call. Load, read, and a bare `save()`. `changed_on_disk()` is a separate call.
- Every load makes a new, independent model. A board has no `open()`, `close()`, `discard()`, `with`, or `on_close`.
- The board has no edit operations yet. Board geometry editing is deferred ([ADR 0006](adr/0006-1.0-capability-and-releasability-bar.md)). A `save()` rewrites the bytes that were read.
- At level 1 the board joins the project: `Project.begin(..., board=board)`, and `Project.load(ref)` loads `<name>.kicad_pcb` when the file exists ([projects.md](projects.md)).
- DRC and the fab exports run KiCad as their stated job. They are operations of `Project`, not of `Board`. They save nothing.
- CPL and BOM file generation is consumer product logic (jBOM). This package supplies the board facts and the gerber and drill files, not the product files.

The package remains pre-alpha (`0.0.0` informational).

## Surface (ADR 0006 A)

- **Supported, `Board`:** `Board.load(path)`; `Board.empty(path)`; `path`, `version`, `generator`, `generator_version`, `title_block`, `aux_origin`, `grid_origin`, `footprints`; `to_bytes()`; `changed_on_disk()`; bare `save()`; `save_as(path)`.
- **Supported, `PlacedFootprint`:** `reference`, `value`, `lib_id`, `uuid`, `layer`, `side`, `x`, `y`, `rotation`, `locked`, `description`, `tags`, `footprint_type`, `flags`, `attributes`, `attribute(name)`, `path`, `sheetname`, `sheetfile`, `pads`.
- **Supported, `Project`:** `board`; `drc(schematic_parity=False, refill_zones=False)`; `export_gerbers(output_dir, layers=None, protel_extensions=True)`; `export_drill(output_dir, separate_plated=False, map_format=None)`.
- **Defined, explicit failure:** a future board format on read; DRC or an export on a project with no board; an existing output directory; invalid export options; a nonzero `kicad-cli` exit or a malformed report.
- **Not owned yet (later read facts):** pad nets, tracks and vias, zones and zone fills, net classes, the layer stack, and `.kicad_dru` rules. A consumer that needs them asks for them here, so that no consumer grows a second parser.
- **Backlog:** `update_from_library` for placed footprints ([#107](https://github.com/plocher/kicad-primitives/issues/107); owner, 2026-12-12).
- **Deferred past 1.0:** board geometry editing, 3D models, variants, and other exports (render, STEP, position files).

## Load

```python
from kicad_primitives.pcbs import Board

board = Board.load("/path/to/board/board.kicad_pcb")
assert Board.load(board.path) is not board          # two loads are two models
new = Board.empty("/path/to/new/new.kicad_pcb")     # no disk access
```

`Board.load(path)` reads one file. A path that does not end with `.kicad_pcb` raises `ValueError`. A missing file raises `FileNotFoundError`. A file that is not one valid board raises `InvalidBoardError`. A format newer than KiCad 10.0.1 (`20260206`) raises `UnsupportedOperationError`. Older formats are read when the facts are in the file: the legacy `module` node and the `fp_text reference` and `fp_text value` forms.

`Board.empty(path)` makes an empty KiCad 10 board as KiCad writes one: the header, general settings, paper, KiCad's default layer stack, and its default setup and plot settings. It has no footprints.

Through the project:

```python
from kicad_primitives.projects import Project

project = Project.load("/path/to/board")
board = project.board            # a Board, or None when there is no <name>.kicad_pcb
```

## Read

```python
print(board.version, board.generator)
print(board.title_block.title, board.title_block.revision, dict(board.title_block.comments))
print(board.aux_origin)          # (x, y) in mm, or None when unset (KiCad uses (0, 0))

for footprint in board.footprints:
    print(footprint.reference, footprint.value, footprint.lib_id)
    print(footprint.side, footprint.x, footprint.y, footprint.rotation)
    print(footprint.footprint_type, sorted(footprint.flags))   # e.g. ["dnp", "exclude_from_bom"]
    print(footprint.attribute("LCSC").value)                   # KeyError when absent
    for pad in footprint.pads:
        print(pad.number, pad.pad_type, pad.x, pad.y, pad.layers)
```

- `footprints` holds every placed footprint in file order, also footprints with no reference (for example a logo).
- `lib_id` is the footprint identity that KiCad writes on the board (`Library:Name`). The `Footprint` attribute, when present, is the schematic's value. The two can differ; the package reports both and does not choose one.
- `side` is `"bottom"` for a footprint on a `B.` layer, else `"top"`.
- `footprint_type` is `smd`, `through_hole`, or `unspecified`. `flags` holds the other `(attr …)` tokens, also tokens that the package does not know.
- `path`, `sheetname`, and `sheetfile` link the footprint to the schematic. Older files keep the sheet facts in `Sheetname` and `Sheetfile` attributes; the model reads both forms.
- A pad keeps footprint-local `x` and `y`. Its `rotation` is the angle in the board file, which KiCad writes as the pad orientation on the board.
- `Pad`, `PadDrill`, and `FootprintAttribute` are the types of [footprint-libraries.md](footprint-libraries.md). One reader serves library footprints and placed footprints.

## Save

```python
board.save()                                  # writes to_bytes(); checks nothing
board.save_as("/path/to/copy/copy.kicad_pcb") # a new file; rebinds after success
```

`save()` follows ADR 0010: it replaces the file whole and checks nothing. The board has no edit operations yet, so a save rewrites the same bytes. Call `changed_on_disk()` first when you need the "changed on disk" check. `save_as(path)` refuses an existing destination and does not change the original file. To copy a whole project with its board, use `Project.save_as()` ([projects.md](projects.md)).

## DRC

```python
report = project.drc()                         # board only
report = project.drc(schematic_parity=True)    # also schematic parity findings

for violation in report.violations:
    print(violation.severity, violation.type, violation.description, violation.excluded)
    for item in violation.items:
        print("  ", item.uuid, item.description, item.position.x, item.position.y)
print(len(report.unconnected_items), len(report.schematic_parity))
print(report.snapshot.project.documents)       # the staged board (and sheets) with hashes
```

The DRC checks the model, not the file on disk:

1. It stages the board's `to_bytes()` beside the captured `.kicad_pro` in a temporary directory, with the `<name>.kicad_dru` from disk when it exists.
2. It stages the model's library tables, as `Project.erc()` does ([schematics.md](schematics.md)). Before `KiCad.add(project)` that is the project's own tables; after it, the project tables over the root's global tables.
3. With `schematic_parity=True` it also stages the pending schematic hierarchy (with unsaved edits), and asks KiCad for parity findings.
4. With `refill_zones=True` KiCad refills zones in its staged copy first.
5. It runs `kicad-cli pcb drc --format json --units mm --severity-all` with the project directory as the working directory.

The project directory gets no files: KiCad writes its `.kicad_prl` into the stage.

`DrcReport` has KiCad's three finding groups: `violations`, `unconnected_items`, and `schematic_parity`. Each `DrcViolation` has `type`, `description`, `severity`, `items`, and `excluded`, `exclusion_comment`, and `comment` as KiCad wrote them. The package applies no severity or exclusion policy. `snapshot` is a `DrcSnapshot`: the `ProjectSnapshot` of the staged content, the config directory of the root (or `None`), the hashes of the staged tables, and the hash of the staged design rules (or `None`).

Why there is no board-only DRC: KiCad takes the design rules, the net classes, and the text variables from the `.kicad_pro`, and the library checks from the library tables. A board without its project would silently use default rules. Checks belong to the project that is checked ([ADR 0002](adr/0002-functional-service-toc.md)).

## Gerber and drill export

```python
gerbers = project.export_gerbers("/path/to/out/gerbers")
gerbers = project.export_gerbers("/path/to/out/cu", layers=["F.Cu", "B.Cu", "Edge.Cuts"],
                                 protel_extensions=False)
drill = project.export_drill("/path/to/out/drill", separate_plated=True, map_format="svg")
print([path.name for path in drill.files])
```

- The exports stage the board's `to_bytes()` beside the captured `.kicad_pro`, as the DRC does, and save nothing.
- `layers` is a list of KiCad layer names. `None` is KiCad's default layer set. `protel_extensions=False` gives every file the `.gbr` extension. The gerber job file (`.gbrjob`) is one of the files.
- `separate_plated=True` writes separate PTH and NPTH files. `map_format` (`pdf`, `gerberx2`, `ps`, `dxf`, or `svg`) also writes a drill map.
- These are the options that jBOM uses. Other `kicad-cli` options are later work, when a consumer needs them.
- The output directory follows the `Project.export_svgs()` rule: it must not exist (also not as a symlink), and its parents must exist. KiCad writes into the stage. When the files exist, the package makes the output directory and copies them. A failure publishes nothing.
- `BoardExport` has `output_dir`, `files` (sorted by name), `snapshot`, `stdout`, and `stderr`.

## Limits

- No board edits. `save()` rewrites the bytes that were read.
- DRC and the exports use the board model, not unsaved KiCad state. A board that KiCad has open with unsaved edits is checked as it is on disk.
- The DRC library context supports native local KiCad libraries only, as ERC does. Other rows raise `DrcAcquisitionError`.
- The read surface does not include nets, tracks, vias, zones, net classes, or the layer stack (see Surface).

## Errors

- `ValueError`: a path without the `.kicad_pcb` suffix; invalid export options.
- `FileNotFoundError`: a missing board file; a missing parent of an output directory.
- `FileExistsError`: an existing destination for `save_as()` or an export.
- `InvalidBoardError` (a `ValueError`): the file is not one valid board.
- `UnsupportedOperationError`: a future board format.
- `InvalidProjectError`: DRC or an export on a project with no board.
- `KicadCliNotFoundError`: `kicad-cli` discovery failed ([ADR 0007](adr/0007-internal-kicad-cli-discovery.md)).
- `DrcAcquisitionError`: the library context cannot be staged, or the backend fails, times out after 120 s, or writes no valid report. A failure is never an empty report.
- `BoardExportError`: the backend fails, times out after 120 s, or writes no file.

## Tests

```bash
python -m unittest tests.functional.test_board_read tests.functional.test_project_board tests.functional.test_board_reports -q
```

- `tests/functional/test_board_read.py` holds the jBOM PCB reader tests, moved here with the behavior.
- `tests/functional/test_board_reports.py` runs DRC and the exports through a stand-in `kicad-cli`.
- The fixture is `tests/fixtures/pcbs/minimal` (see its `PROVENANCE.txt`).

The opt-in native gate runs the real backend on a copy of the fixture, or of a project you name:

```bash
python tests/verify_board_reports.py --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli
python tests/verify_board_reports.py --kicad-cli /path/to/kicad-cli --project /path/to/project
```

It compares the DRC findings with a direct `kicad-cli` run on a separate copy, checks the gerber and drill files, and checks that the project directory did not change.

### KiCad canonical-token gate

`tests/verify_kicad_tokens.py` is the opt-in gate for write contract part 1 (ADR 0003 amendment 2026-11-11): each created or changed node is what KiCad itself writes. It needs `kicad-cli`; the normal suite does not run it.

```bash
python tests/verify_kicad_tokens.py \
  --output /private/tmp/kp-token-gate \
  --kicad-cli /Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli
```

For each level-0 write, the gate re-saves a fixture copy with KiCad to get a canonical base, runs the operation and saves, re-saves a copy of the output with KiCad (`kicad-cli pcb upgrade --force`), and compares the two files as token streams without whitespace or comments. Zero differences passes. The only allowed differences are listed in the gate with a reason and an exact matcher, and the gate prints each one when it applies. Today there is one reason: a model that `Board.empty` creates names the package as its `generator` and `generator_version`. `--case NAME` runs one case; `results.json` in the output directory records every case.

Case: `Board.empty`. The board has no edit operations yet.
