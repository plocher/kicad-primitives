"""Opt-in KiCad canonical-token gate for level-0 writes (#85); needs kicad-cli.

ADR 0003 amendment (2026-11-11), write contract part 1: created and changed
nodes must be what KiCad itself writes. For each case the gate:

1. copies a fixture into the new output directory and re-saves the copy with
   KiCad, so the base is KiCad's canonical form (a whole-artifact create has
   no base);
2. runs one level-0 operation on the base with the public API and saves;
3. copies that output and re-saves the copy with KiCad
   (``kicad-cli sch|pcb|sym|fp upgrade --force``);
4. compares the two files as token streams without whitespace or comments.

Zero differences passes. A difference passes only through an ``allowlist``
entry with a written reason and an exact matcher; the gate prints every
allowed difference with its reason. Originals are never written. Normal
unittest discovery does not run this script.

Byte preservation (no change outside the operation's scope) is a different
gate: the unit and functional suites and ``verify_symbol_libraries.py`` prove
it. This gate does not repeat it.

Run: ``python tests/verify_kicad_tokens.py --output /tmp/new-dir
--kicad-cli /path/to/kicad-cli``. Exit status 1 means a failure.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from lossless_sexpr import quote

from kicad_primitives import __version__
from kicad_primitives.footprints import Footprint, FootprintLibrary
from kicad_primitives.pcbs import Board
from kicad_primitives.schematics import SheetFile
from kicad_primitives.symbols import SymbolLibrary

try:
    from tests.kicad_tokens import AllowEntry, Difference, compare, judge
except ModuleNotFoundError:  # Run as a script from the repository root.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from tests.kicad_tokens import AllowEntry, Difference, compare, judge

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SYMBOLS = FIXTURES / "minimal_railroad.kicad_sym"
FOOTPRINTS = FIXTURES / "footprints" / "Fixture.pretty"
SCHEMATIC = FIXTURES / "schematics" / "attribute-edit"
EMBEDDED = FIXTURES / "schematics" / "embedded-restore"
UNTYPED = FIXTURES / "schematics" / "untyped-areas"
UNTYPED_SHEET = "cpNode-expander-23017.kicad_sch"

# KiCad's generator name per root node (the program that writes the file).
_KICAD_WRITERS = {
    "kicad_symbol_lib": "kicad_symbol_editor",
    "footprint": "pcbnew",
    "kicad_sch": "eeschema",
    "kicad_pcb": "pcbnew",
}
_WRITER_REASON = "the package records itself as the writer"


def allowlist(kicad_version: str) -> tuple[AllowEntry, ...]:
    """The reasoned exceptions; each is reported whenever it applies.

    A model that the package creates whole (``X.empty(path)``) names the
    package as its generator, with the package version. KiCad's re-save names
    KiCad and its ``major.minor`` version. The matchers are exact: they are
    built from ``kicad_primitives.__version__`` and the ``kicad-cli`` version.
    """
    major_minor = ".".join(kicad_version.split(".")[:2])
    entries: list[AllowEntry] = []
    for root, writer in _KICAD_WRITERS.items():
        entries.append(
            AllowEntry(
                f"generator:{root}",
                _WRITER_REASON,
                (root, "generator"),
                ('"kicad_primitives"',),
                (quote(writer),),
            )
        )
        entries.append(
            AllowEntry(
                f"generator_version:{root}",
                _WRITER_REASON,
                (root, "generator_version"),
                (quote(__version__),),
                (quote(major_minor),),
            )
        )
    return tuple(entries)


Kind = str  # "sym", "fp", "sch", or "pcb": the kicad-cli noun.


@dataclass(frozen=True)
class Case:
    """One level-0 write: the operation names and how to produce its output."""

    name: str
    kind: Kind
    operations: str
    produce: Callable[[Runner, Path], Path]


@dataclass(frozen=True)
class CaseRecord:
    """The measured result of one case."""

    name: str
    kind: Kind
    operations: str
    output: str
    passed: bool
    allowed: tuple[dict[str, object], ...]
    failures: tuple[dict[str, object], ...]


class Runner:
    """Runs ``kicad-cli`` re-saves on scratch copies."""

    def __init__(self, cli: Path) -> None:
        self.cli = cli

    def resave(self, kind: Kind, path: Path) -> None:
        """Re-save *path* in place with KiCad; a footprint takes its directory."""
        target = path.parent if kind == "fp" else path
        subprocess.run(
            [str(self.cli), kind, "upgrade", "--force", str(target)],
            check=True,
            capture_output=True,
            text=True,
            timeout=300,
        )

    def copy(self, source: Path, destination: Path) -> Path:
        """Copy a fixture file or directory to *destination* in the scratch tree."""
        if source.is_dir():
            shutil.copytree(source, destination)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        return destination

    def stable(self, kind: Kind, path: Path) -> None:
        """Re-save *path* twice and fail when the second save changes it."""
        self.resave(kind, path)
        first = path.read_bytes()
        self.resave(kind, path)
        if path.read_bytes() != first:
            raise AssertionError(f"KiCad re-save of the base is not stable: {path}")


# ---------------------------------------------------------------- bases


def _symbol_base(run: Runner, work: Path) -> SymbolLibrary:
    path = run.copy(SYMBOLS, work / "base" / "lib.kicad_sym")
    run.stable("sym", path)
    return SymbolLibrary.load(path)


def _footprint_base(run: Runner, work: Path) -> Footprint:
    library = work / "base" / "Base.pretty"
    library.mkdir(parents=True)
    path = library / "R_0603.kicad_mod"
    shutil.copy2(FOOTPRINTS / "R_0603.kicad_mod", path)
    run.stable("fp", path)
    return Footprint.load(path)


def _sheet_base(
    run: Runner, work: Path, source: Path, name: str = "cpNode-IOX.kicad_sch"
) -> Path:
    directory = run.copy(source, work / "base")
    path = directory / name
    run.stable("sch", path)
    return path


# ---------------------------------------------------------------- symbols


def _sym_empty(run: Runner, work: Path) -> Path:
    path = work / "out" / "empty.kicad_sym"
    path.parent.mkdir()
    SymbolLibrary.empty(path).save()
    return path


def _sym_edit(edit: Callable[[SymbolLibrary], None]) -> Callable[[Runner, Path], Path]:
    def produce(run: Runner, work: Path) -> Path:
        base = _symbol_base(run, work)
        # Edit a second copy of the canonical base; the base stays as a source.
        edited = base.path.with_name("edited.kicad_sym")
        edited.write_bytes(base.path.read_bytes())
        library = SymbolLibrary.load(edited)
        edit(library)
        library.save()
        return library.path

    return produce


def _create_symbol(library: SymbolLibrary) -> None:
    library.create_symbol("Gate_New")


def _create_derived(library: SymbolLibrary) -> None:
    library.create_symbol("Gate_Derived", extends="IRJ")


def _attributes(library: SymbolLibrary) -> None:
    symbol = library.symbol("IRJ")
    symbol.set_attribute("Value", "IRJ gate")
    symbol.add_attribute("Gate_Public", "public")
    symbol.add_attribute("Gate_Private", "private", private=True)


def _delete_attribute(library: SymbolLibrary) -> None:
    symbol = library.symbol("IRJ")
    symbol.add_attribute("Gate_Temp", "x")
    library.save()
    symbol.delete_attribute("Gate_Temp")


def _new_body(library: SymbolLibrary) -> None:
    library.create_symbol("Gate_Body")
    body = library.symbol("Gate_Body").ensure_body(1, 1)
    body.add_pin("1", "IN", "input", x=-5.08, y=0)
    body.add_pin("2", "OUT", "output", x=5.08, y=0, rotation=180, hidden=True)
    body.add_rectangle(start=(-2.54, 2.54), end=(2.54, -2.54))
    body.add_text("G", x=0, y=0)


def _change_graphics(library: SymbolLibrary) -> None:
    body = library.symbol("IRJ").bodies[0]
    body.pins[0].set(name="GATE", electrical_type="passive", x=-7.62, length=5.08)
    rectangle = body.add_rectangle(start=(-1, 1), end=(1, -1))
    rectangle.set(end=(2, -2))
    text = body.add_text("T", x=1, y=1)
    text.set(text="T2", rotation=90)


def _delete_graphics(library: SymbolLibrary) -> None:
    body = library.symbol("IRJ").bodies[0]
    body.add_rectangle(start=(-1, 1), end=(1, -1))
    body.add_text("T", x=1, y=1)
    library.save()
    body = library.symbol("IRJ").bodies[0]
    body.rectangles[-1].delete()
    body.texts[-1].delete()
    body.pins[-1].delete()


def _rename_copy_delete(library: SymbolLibrary) -> None:
    library.rename_symbol("Switch_Powered", "Switch_Renamed")
    library.copy_symbol("IRJ", "IRJ_Copy")
    library.delete_symbol("Direction_BOTH")


def _copy_from(library: SymbolLibrary) -> None:
    # The other library is a second canonical copy: copy_symbol_from copies
    # the source node as it is, so a canonical source isolates the operation.
    other = SymbolLibrary.load(library.path.with_name("lib.kicad_sym"))
    library.copy_symbol_from(other, "Switch_Powered", "Switch_From_Other")


# ---------------------------------------------------------------- footprints


def _fp_empty(run: Runner, work: Path) -> Path:
    directory = work / "out" / "Out.pretty"
    directory.mkdir(parents=True)
    path = directory / "Gate_Empty.kicad_mod"
    Footprint.empty(path).save()
    return path


def _fp_edit(edit: Callable[[Footprint], None]) -> Callable[[Runner, Path], Path]:
    def produce(run: Runner, work: Path) -> Path:
        footprint = _footprint_base(run, work)
        edit(footprint)
        footprint.save()
        return footprint.path

    return produce


def _fp_attributes(footprint: Footprint) -> None:
    footprint.set_attribute("Value", "R_0603 gate")
    footprint.add_attribute("Gate_Field", "added")


def _fp_delete_attribute(footprint: Footprint) -> None:
    footprint.add_attribute("Gate_Temp", "x")
    footprint.save()
    footprint.delete_attribute("Gate_Temp")


def _fp_rename(footprint: Footprint) -> None:
    footprint.rename("R_0603_Renamed")


def _fp_save_as(run: Runner, work: Path) -> Path:
    footprint = _footprint_base(run, work)
    destination = footprint.path.with_name("R_0603_Copy.kicad_mod")
    footprint.save_as(destination)
    return destination


def _fp_library_rename(run: Runner, work: Path) -> Path:
    footprint = _footprint_base(run, work)
    library = FootprintLibrary.load(footprint.path.parent)
    library.rename("R_0603", "R_0603_Moved")
    return footprint.path.with_name("R_0603_Moved.kicad_mod")


# ---------------------------------------------------------------- sheets, board


def _sch_empty(run: Runner, work: Path) -> Path:
    path = work / "out" / "empty.kicad_sch"
    path.parent.mkdir()
    SheetFile.empty(path).save()
    return path


def _sch_attributes(run: Runner, work: Path) -> Path:
    sheet = SheetFile.load(_sheet_base(run, work, SCHEMATIC))
    sheet.symbol("R3").set_attribute("Value", "4k7")
    sheet.symbol("R3").set_attribute("Gate_Field", "added")
    sheet.symbol("R9").delete_attribute("Tolerance")
    sheet.save()
    return sheet.path


def _sch_update_from_library(run: Runner, work: Path) -> Path:
    sheet = SheetFile.load(_sheet_base(run, work, EMBEDDED))
    library_path = run.copy(
        EMBEDDED / "parent.kicad_sym", work / "lib" / "parent.kicad_sym"
    )
    run.stable("sym", library_path)
    sheet.embedded_symbol("SPCoast:R").update_from_library(
        SymbolLibrary.load(library_path), "R"
    )
    sheet.save()
    return sheet.path


def _sch_item_add(run: Runner, work: Path) -> Path:
    # Fixed UUIDs land between, before, and after the fixture's items of the
    # same type; the others are random. KiCad re-sorts anything misplaced.
    sheet = SheetFile.load(_sheet_base(run, work, UNTYPED, UNTYPED_SHEET))
    sheet.add_wire((20.32, 20.32), (30.48, 20.32))
    sheet.add_wire(
        (20.32, 22.86), (20.32, 30.48), uuid="00000000-0000-4000-8000-0000000000a1"
    )
    sheet.add_wire(
        (25.4, 25.4), (27.94, 27.94), uuid="ffffffff-0000-4000-8000-0000000000a2"
    )
    sheet.add_junction(25.4, 20.32)
    sheet.add_junction(26.67, 20.32, uuid="7fffffff-0000-4000-8000-0000000000a3")
    sheet.add_no_connect(12.7, 12.7)
    shapes = ("input", "output", "bidirectional", "tri_state", "passive")
    for index, rotation in enumerate((0, 90, 180, 270)):
        y = 40.64 + 5.08 * index
        sheet.add_label(f"GATE_L{rotation}", 20.32, y, rotation=rotation)
        sheet.add_global_label(
            f"GATE_G{rotation}", 40.64, y, rotation=rotation, shape=shapes[index]
        )
        sheet.add_hierarchical_label(
            f"GATE_H{rotation}", 60.96, y, rotation=rotation, shape=shapes[index + 1]
        )
    sheet.save()
    return sheet.path


def _sch_item_edit(run: Runner, work: Path) -> Path:
    sheet = SheetFile.load(_sheet_base(run, work, UNTYPED, UNTYPED_SHEET))
    wire = sheet.wires[0]
    wire.move_end("end", wire.points[-1][0] + 2.54, wire.points[-1][1] + 1.27)
    sheet.wires[1].move_end("start", 1.27, 1.27)
    sheet.labels[0].move(sheet.labels[0].x + 2.54, sheet.labels[0].y)
    glabel = sheet.global_labels[0]
    glabel.move(glabel.x - 2.54, glabel.y + 5.08)
    added = sheet.add_hierarchical_label("GATE_H", 10.16, 10.16, rotation=90)
    added.move(12.7, 12.7)
    sheet.wires[2].remove()
    sheet.junctions[0].remove()
    sheet.no_connects[0].remove()
    sheet.labels[1].remove()
    sheet.global_labels[-1].remove()
    sheet.save()
    return sheet.path


def _pcb_empty(run: Runner, work: Path) -> Path:
    path = work / "out" / "empty.kicad_pcb"
    path.parent.mkdir()
    Board.empty(path).save()
    return path


CASES: tuple[Case, ...] = (
    Case("sym-empty", "sym", "SymbolLibrary.empty, save", _sym_empty),
    Case("sym-create", "sym", "create_symbol", _sym_edit(_create_symbol)),
    Case(
        "sym-create-extends",
        "sym",
        "create_symbol(extends=)",
        _sym_edit(_create_derived),
    ),
    Case(
        "sym-attributes",
        "sym",
        "Symbol.set_attribute, add_attribute(private=)",
        _sym_edit(_attributes),
    ),
    Case(
        "sym-delete-attribute",
        "sym",
        "Symbol.delete_attribute",
        _sym_edit(_delete_attribute),
    ),
    Case(
        "sym-body",
        "sym",
        "ensure_body, add_pin, add_rectangle, add_text",
        _sym_edit(_new_body),
    ),
    Case(
        "sym-graphics-set",
        "sym",
        "SymbolPin.set, SymbolRectangle.set, SymbolText.set",
        _sym_edit(_change_graphics),
    ),
    Case(
        "sym-graphics-delete",
        "sym",
        "SymbolPin.delete, SymbolRectangle.delete, SymbolText.delete",
        _sym_edit(_delete_graphics),
    ),
    Case(
        "sym-rename-copy-delete",
        "sym",
        "rename_symbol, copy_symbol, delete_symbol",
        _sym_edit(_rename_copy_delete),
    ),
    Case("sym-copy-from", "sym", "copy_symbol_from", _sym_edit(_copy_from)),
    Case("fp-empty", "fp", "Footprint.empty, save", _fp_empty),
    Case(
        "fp-attributes",
        "fp",
        "Footprint.set_attribute, add_attribute",
        _fp_edit(_fp_attributes),
    ),
    Case(
        "fp-delete-attribute",
        "fp",
        "Footprint.delete_attribute",
        _fp_edit(_fp_delete_attribute),
    ),
    Case("fp-rename", "fp", "Footprint.rename, save", _fp_edit(_fp_rename)),
    Case("fp-save-as", "fp", "Footprint.save_as", _fp_save_as),
    Case("fp-library-rename", "fp", "FootprintLibrary.rename", _fp_library_rename),
    Case("sch-empty", "sch", "SheetFile.empty, save", _sch_empty),
    Case(
        "sch-attributes",
        "sch",
        "PlacedSymbol.set_attribute, delete_attribute",
        _sch_attributes,
    ),
    Case(
        "sch-update-from-library",
        "sch",
        "EmbeddedSymbol.update_from_library",
        _sch_update_from_library,
    ),
    Case(
        "sch-item-add",
        "sch",
        "SheetFile.add_wire, add_junction, add_no_connect, add_label, "
        "add_global_label, add_hierarchical_label",
        _sch_item_add,
    ),
    Case(
        "sch-item-edit",
        "sch",
        "Wire.move_end, Label/GlobalLabel/HierarchicalLabel.move, remove",
        _sch_item_edit,
    ),
    Case("pcb-empty", "pcb", "Board.empty, save", _pcb_empty),
)


def _difference(diff: Difference) -> dict[str, object]:
    return {
        "path": list(diff.path),
        "package": " ".join(diff.package),
        "kicad": " ".join(diff.kicad),
    }


def run_case(
    run: Runner, case: Case, work: Path, entries: tuple[AllowEntry, ...]
) -> CaseRecord:
    """Produce one case's output, re-save a copy with KiCad, and judge."""
    work.mkdir()
    output = case.produce(run, work)
    reference_dir = work / "kicad"
    reference_dir.mkdir()
    if case.kind == "fp":
        reference = reference_dir / output.parent.name / output.name
        reference.parent.mkdir()
    else:
        reference = reference_dir / output.name
    shutil.copy2(output, reference)
    project = output.with_suffix(".kicad_pro")
    if case.kind == "sch" and project.exists():
        shutil.copy2(project, reference_dir)
    run.resave(case.kind, reference)
    result = judge(
        compare(
            output.read_text(encoding="utf-8"), reference.read_text(encoding="utf-8")
        ),
        entries,
    )
    return CaseRecord(
        case.name,
        case.kind,
        case.operations,
        str(output),
        result.passed,
        tuple(
            {**_difference(d), "entry": e.name, "reason": e.reason}
            for d, e in result.allowed
        ),
        tuple(_difference(d) for d in result.failures),
    )


def main() -> None:
    """Run every case, print a report, and write ``results.json``."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", required=True, type=Path, help="New output directory"
    )
    parser.add_argument("--kicad-cli", required=True, type=Path, help="kicad-cli path")
    parser.add_argument("--case", action="append", help="Run only this case name")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    # The package refuses symlinked directories (/tmp on macOS): use real paths.
    args.output = args.output.resolve()
    run = Runner(args.kicad_cli)
    version = subprocess.run(
        [str(args.kicad_cli), "--version"],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()
    entries = allowlist(version)
    print(f"kicad-cli {version}; kicad_primitives {__version__}")
    records: list[CaseRecord] = []
    for case in CASES:
        if args.case and case.name not in args.case:
            continue
        record = run_case(run, case, args.output / case.name, entries)
        records.append(record)
        verdict = "PASS" if record.passed else "FAIL"
        print(f"{verdict} {record.name}: {record.operations}", flush=True)
        for allowed in record.allowed:
            print(f"  allowed [{allowed['entry']}] {allowed['reason']}")
        for failure in record.failures:
            print(f"  at {'/'.join(failure['path'])}")  # type: ignore[arg-type]
            print(f"    package: {failure['package']}")
            print(f"    kicad:   {failure['kicad']}")
    (args.output / "results.json").write_text(
        json.dumps([asdict(r) for r in records], indent=2) + "\n", encoding="utf-8"
    )
    failed = [r.name for r in records if not r.passed]
    print(f"{len(records) - len(failed)} passed, {len(failed)} failed")
    print(f"Results: {args.output / 'results.json'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
