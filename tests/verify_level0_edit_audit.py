"""Opt-in native KiCad gate for the level-0 edit audit (#113).

For each shipped level-0 edit on the untyped-areas fixtures:

- schematic edits: export KiCad's netlist before and after, and compare;
- every edited file: KiCad loads it (``kicad-cli … upgrade --force`` on a
  copy), and KiCad's own re-save of the edited file equals KiCad's re-save of
  the original outside the edit's scope;
- the board: a no-op save keeps every byte, and KiCad loads the result.

All writes go to disposable copies. Run:
``python tests/verify_level0_edit_audit.py --kicad-cli <path>``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from lossless_sexpr import ListNode, parse

from kicad_primitives.footprints import Footprint
from kicad_primitives.netlist import Netlist, obtain_netlist
from kicad_primitives.pcbs import Board
from kicad_primitives.schematics import SheetFile, UnsupportedSchematicOperationError
from kicad_primitives.symbols import SymbolLibrary

FIXTURES = Path(__file__).parent / "fixtures"
SCHEMATIC_DIR = FIXTURES / "schematics/untyped-areas"
SHEET_NAME = "cpNode-expander-23017.kicad_sch"
LIBRARY = SCHEMATIC_DIR / "audit.kicad_sym"
BOARD = FIXTURES / "pcbs/untyped-areas/SignalMast-ColorLight-SingleHead.kicad_pcb"
FOOTPRINTS = FIXTURES / "footprints/Audit.pretty"


def _top(text: str) -> list[ListNode]:
    root = parse(text).roots()[0]
    assert isinstance(root, ListNode)
    return [c for c in root.children() if isinstance(c, ListNode)]


def _key(node: ListNode) -> str:
    """Identity of a top-level node: its UUID, else its name atom, else its head."""
    uuids = node.child_lists("uuid")
    if uuids and uuids[0].atom(1) is not None:
        return uuids[0].atom(1).value  # type: ignore[union-attr]
    name = node.atom(1)
    return f"{node.head}:{name.value}" if name is not None else node.head


def _outside(text: str, scope: set[str]) -> list[str]:
    return [text[n.span.start : n.span.end] for n in _top(text) if _key(n) not in scope]


class Cli:
    """The real kicad-cli, run on disposable copies."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.env = dict(os.environ, FONTCONFIG_FILE=os.devnull)

    def resave(self, kind: str, source: Path, work: Path) -> str:
        """Copy *source* into *work*, let KiCad load and save it, return the text."""
        work.mkdir(parents=True)
        # kicad-cli upgrades a footprint library directory, not one file.
        folder = work / "Audit.pretty" if kind == "fp" else work
        folder.mkdir(exist_ok=True)
        target = folder / source.name
        shutil.copyfile(source, target)
        result = subprocess.run(
            [
                str(self.path),
                kind,
                "upgrade",
                "--force",
                str(target if kind != "fp" else folder),
            ],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=300,
            check=False,
        )
        assert result.returncode == 0, f"KiCad did not load {source}: {result.stderr}"
        return target.read_text(encoding="utf-8")


def _connections(netlist: Netlist) -> set[tuple[str, str, str]]:
    return {(net.name, n.reference, n.pin) for net in netlist.nets for n in net.nodes}


def _pin_types(netlist: Netlist) -> dict[tuple[str, str], str]:
    return {(n.reference, n.pin): n.pintype for net in netlist.nets for n in net.nodes}


def verify_schematic(cli: Cli, temp: Path) -> list[str]:
    """Attribute edits and each embedded swap: netlist, load, and re-save checks."""
    report: list[str] = []
    base = temp / "base"
    base.mkdir()
    for path in SCHEMATIC_DIR.glob("cpNode-expander-23017.kicad_*"):
        shutil.copyfile(path, base / path.name)
    sheet_path = base / SHEET_NAME
    before = obtain_netlist(sheet_path, kicad_cli=cli.path)
    reference = cli.resave("sch", sheet_path, temp / "base-resave")
    library = SymbolLibrary.load(LIBRARY)
    names = {s.name for s in library.symbols}
    uuid_r3 = SheetFile.load(sheet_path).symbol("R3").uuid

    edits: list[tuple[str, Callable[[SheetFile], None], set[str], bool]] = [
        (
            "set Value",
            lambda s: s.symbol("R3").set_attribute("Value", "4k7"),
            {uuid_r3},
            True,
        ),
        (
            "create MPN",
            lambda s: s.symbol("R3").set_attribute("MPN", "RC0603"),
            {uuid_r3},
            True,
        ),
        (
            "delete Tolerance",
            lambda s: s.symbol("R3").delete_attribute("Tolerance"),
            {uuid_r3},
            True,
        ),
        (
            "set Footprint",
            lambda s: s.symbol("R3").set_attribute("Footprint", "SPCoast:0805"),
            {uuid_r3},
            True,
        ),
    ]
    for embedded in SheetFile.load(sheet_path).embedded_symbols:
        name = embedded.lib_id.split(":", 1)[1]
        if name in names:
            edits.append(
                (
                    f"update_from_library {embedded.lib_id}",
                    lambda s, lib_id=embedded.lib_id, n=name: s.embedded_symbol(
                        lib_id
                    ).update_from_library(library, n),
                    {"lib_symbols"},
                    False,
                )
            )
    report += _verify_item_edits(cli, temp, base, before, reference)
    for index, (label, edit, scope, electrical_equal) in enumerate(edits):
        work = temp / f"edit-{index}"
        shutil.copytree(base, work, ignore=shutil.ignore_patterns("*.kicad_prl"))
        sheet = SheetFile.load(work / SHEET_NAME)
        try:
            edit(sheet)
        except UnsupportedSchematicOperationError as exc:
            assert sheet.to_bytes() == sheet_path.read_bytes()
            report.append(f"{label}: refused before any change ({exc})")
            continue
        sheet.save()
        after = obtain_netlist(work / SHEET_NAME, kicad_cli=cli.path)
        resaved = cli.resave("sch", work / SHEET_NAME, temp / f"edit-{index}-resave")
        assert _outside(resaved, scope) == _outside(reference, scope), label
        assert _connections(after) == _connections(before), label
        assert set(after.components) == set(before.components), label
        if electrical_equal:
            assert after == before, label
            report.append(f"{label}: netlist equal; KiCad re-save equal outside scope")
            continue
        changed = {
            pin: (old, _pin_types(after)[pin])
            for pin, old in _pin_types(before).items()
            if _pin_types(after)[pin] != old
        }
        report.append(
            f"{label}: connections equal; KiCad re-save equal outside lib_symbols; "
            f"pin-type corrections: {len(changed)}"
            + (f" e.g. {min(changed.items())}" if changed else "")
        )
    return report


def _verify_item_edits(
    cli: Cli, temp: Path, base: Path, before: Netlist, reference: str
) -> list[str]:
    """Wire, label, junction, and no-connect edits (#120).

    KiCad loads each result and its re-save equals the original's outside
    the item. An add in empty space leaves KiCad's netlist equal. A move or
    remove changes connectivity on purpose; ``verify_wire_label_edits.py``
    checks those electrical effects.
    """
    new = "12000000-0000-4000-8000-000000000120"
    probe = SheetFile.load(base / SHEET_NAME)
    edits: list[tuple[str, Callable[[SheetFile], object], str, bool]] = [
        (
            "add wire",
            lambda s: s.add_wire((1.27, 1.27), (3.81, 1.27), uuid=new),
            new,
            True,
        ),
        ("add junction", lambda s: s.add_junction(1.27, 1.27, uuid=new), new, True),
        (
            "add no-connect",
            lambda s: s.add_no_connect(1.27, 1.27, uuid=new),
            new,
            True,
        ),
        ("add label", lambda s: s.add_label("Z", 1.27, 1.27, uuid=new), new, True),
        (
            "add global label",
            lambda s: s.add_global_label("Z", 1.27, 1.27, uuid=new),
            new,
            True,
        ),
        (
            "add hierarchical label",
            lambda s: s.add_hierarchical_label("Z", 1.27, 1.27, uuid=new),
            new,
            True,
        ),
        (
            "move wire end",
            lambda s: s.wires[0].move_end("end", 1.27, 1.27),
            probe.wires[0].uuid,
            False,
        ),
        (
            "move label",
            lambda s: s.labels[0].move(1.27, 1.27),
            probe.labels[0].uuid,
            False,
        ),
        (
            "move global label",
            lambda s: s.global_labels[0].move(1.27, 1.27),
            probe.global_labels[0].uuid,
            False,
        ),
        (
            "remove wire",
            lambda s: s.wires[0].remove(),
            probe.wires[0].uuid,
            False,
        ),
        (
            "remove junction",
            lambda s: s.junctions[0].remove(),
            probe.junctions[0].uuid,
            False,
        ),
        (
            "remove no-connect",
            lambda s: s.no_connects[0].remove(),
            probe.no_connects[0].uuid,
            False,
        ),
        (
            "remove global label",
            lambda s: s.global_labels[0].remove(),
            probe.global_labels[0].uuid,
            False,
        ),
    ]
    report = []
    for index, (label, edit, uuid, neutral) in enumerate(edits):
        work = temp / f"item-{index}"
        shutil.copytree(base, work, ignore=shutil.ignore_patterns("*.kicad_prl"))
        sheet = SheetFile.load(work / SHEET_NAME)
        edit(sheet)
        sheet.save()
        resaved = cli.resave("sch", work / SHEET_NAME, temp / f"item-{index}-resave")
        assert _outside(resaved, {uuid}) == _outside(reference, {uuid}), label
        if neutral:
            after = obtain_netlist(work / SHEET_NAME, kicad_cli=cli.path)
            assert after == before, label
            report.append(f"{label}: netlist equal; KiCad re-save equal outside scope")
        else:
            report.append(f"{label}: KiCad loads it; re-save equal outside scope")
    return report


def verify_symbol_library(cli: Cli, temp: Path) -> list[str]:
    """Each library edit: KiCad loads the result; its re-save changes only the scope."""
    reference = cli.resave("sym", LIBRARY, temp / "lib-base")
    edits: list[tuple[str, Callable[[SymbolLibrary], None], set[str]]] = [
        (
            "set attribute",
            lambda lib: lib.symbol("R").set_attribute("Value", "X"),
            {"R"},
        ),
        (
            "add attribute",
            lambda lib: lib.symbol("4013").add_attribute("MPN", "Y"),
            {"4013"},
        ),
        (
            "delete attribute",
            lambda lib: lib.symbol("C").delete_attribute("Voltage"),
            {"C"},
        ),
        (
            "pin set",
            lambda lib: lib.symbol("MCP23017_SO").body(1, 1).pin("1").set(name="GPB0X"),
            {"MCP23017_SO"},
        ),
        (
            "pin add",
            lambda lib: (
                lib.symbol("R").body(1, 0).add_pin("3", "X", "passive", x=0, y=7.62)
            ),
            {"R"},
        ),
        (
            "pin delete",
            lambda lib: lib.symbol("4013").body(1, 1).pin("1").delete(),
            {"4013"},
        ),
        (
            "rectangle add",
            lambda lib: (
                lib.symbol("LED").body(1, 1).add_rectangle(start=(-1, -1), end=(1, 1))
            ),
            {"LED"},
        ),
        (
            "text set",
            lambda lib: lib.symbol("D168K").body(0, 0).texts[0].set(text="Z"),
            {"D168K"},
        ),
        ("ensure body", lambda lib: lib.symbol("GND").ensure_body(2, 1), {"GND"}),
        ("create", lambda lib: lib.create_symbol("NEW", extends="R"), {"NEW"}),
        (
            "rename parent",
            lambda lib: lib.rename_symbol("4016", "4016X"),
            {"4016", "4016X", "4066"},
        ),
        ("delete", lambda lib: lib.delete_symbol("C"), {"C"}),
        ("copy", lambda lib: lib.copy_symbol("MCP23017_SO", "MCP2"), {"MCP2"}),
    ]
    report = []
    for index, (label, edit, names) in enumerate(edits):
        work = temp / f"lib-{index}"
        work.mkdir()
        path = work / LIBRARY.name
        shutil.copyfile(LIBRARY, path)
        library = SymbolLibrary.load(path)
        edit(library)
        library.save()
        resaved = cli.resave("sym", path, temp / f"lib-{index}-resave")
        scope = {f"symbol:{n}" for n in names}
        assert _outside(resaved, scope) == _outside(reference, scope), label
        report.append(
            f"symbol library {label}: KiCad loads it; re-save equal outside scope"
        )
    return report


def verify_footprints(cli: Cli, temp: Path) -> list[str]:
    """Each footprint edit: KiCad loads it; its re-save changes only properties and name."""
    report = []
    for path in sorted(FOOTPRINTS.glob("*.kicad_mod")):
        reference = cli.resave("fp", path, temp / f"fp-{path.stem}-base")
        reference_kept = [
            t for t in _outside(reference, set()) if not t.startswith("(property")
        ]
        edits: list[tuple[str, Callable[[Footprint], None]]] = [
            ("set Value", lambda f: f.set_attribute("Value", "V")),
            ("add", lambda f: f.add_attribute("LCSC", "C1")),
            ("delete", lambda f: f.delete_attribute("Description")),
        ]
        for index, (label, edit) in enumerate(edits):
            work = temp / f"fp-{path.stem}-{index}"
            work.mkdir()
            copy = work / path.name
            shutil.copyfile(path, copy)
            footprint = Footprint.load(copy)
            edit(footprint)
            footprint.save()
            resaved = cli.resave("fp", copy, temp / f"fp-{path.stem}-{index}-resave")
            kept = [
                t for t in _outside(resaved, set()) if not t.startswith("(property")
            ]
            assert kept == reference_kept, f"{path.stem} {label}"
        report.append(
            f"footprint {path.stem}: 3 edits load in KiCad; re-save equal outside properties"
        )
    return report


def verify_board(cli: Cli, temp: Path) -> list[str]:
    """No-op save keeps every byte, and KiCad loads the saved board."""
    work = (temp / "board").resolve()
    work.mkdir()
    path = work / BOARD.name
    shutil.copyfile(BOARD, path)
    Board.load(path).save()
    assert path.read_bytes() == BOARD.read_bytes()
    cli.resave("pcb", path, temp / "board-resave")
    return ["board: no-op save keeps every byte; KiCad loads the result"]


def main() -> None:
    """Run every native gate of the audit and print one line per edit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", type=Path, required=True)
    args = parser.parse_args()
    cli = Cli(args.kicad_cli)
    with TemporaryDirectory(prefix="kp-level0-audit-") as name:
        temp = Path(name).resolve()
        lines: list[str] = []
        gates = (
            ("sch", verify_schematic),
            ("lib", verify_symbol_library),
            ("fp", verify_footprints),
            ("pcb", verify_board),
        )
        for folder, gate in gates:
            (temp / folder).mkdir()
            lines += gate(cli, temp / folder)
    for line in lines:
        print(line)
    print(f"Level-0 edit audit native gate passed: {len(lines)} checks.")


if __name__ == "__main__":
    main()
