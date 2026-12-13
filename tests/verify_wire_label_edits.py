"""Opt-in native KiCad gate for wire, label, junction, and no-connect edits (#120).

On a disposable copy of the ``pin-geometry`` fixture, with every wire and
label removed first (so every pin is unconnected), KiCad's own netlist and
ERC must show:

- a wire between two pins joins their nets; removing it splits them again;
- two local labels, or two global labels, with one name join two pins;
  removing or moving one away splits them;
- a wire end on another wire's interior (a T) does not join the nets
  without a junction, and does with one (``CONNECTION_GRAPH::
  updateItemConnectivity``, KiCad 10.0.1 ``connection_graph.cpp:1313-1380``);
- a no-connect on an unconnected pin clears KiCad's ``pin_not_connected``
  finding, and a no-connect on a connected pin gives ``no_connect_connected``.
  KiCad's netlist does not mark a no-connect: the net stays
  ``unconnected-(…)``.

All edits are in memory: ``Project.netlist`` and ``Project.erc`` check the
pending content without a save. Run:
``python tests/verify_wire_label_edits.py --kicad-cli <path>``.
"""

from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.projects import Project
from kicad_primitives.schematics import PlacedPin, SheetFile

FIXTURE = Path(__file__).parent / "fixtures/schematics/pin-geometry"


class Gate:
    """One project copy, its sheet file, and KiCad's view of it."""

    def __init__(self, root: Path, kicad_cli: Path | None) -> None:
        for path in FIXTURE.glob("*.kicad_*"):
            shutil.copyfile(path, root / path.name)
        self.project = Project.load(root)
        self.sheet: SheetFile = self.project.schematic().files[0]
        self.cli = kicad_cli

    def pin(self, reference: str, number: str) -> PlacedPin:
        """The placed pin *number* of *reference*."""
        symbol = self.sheet.symbol(reference)
        (found,) = (p for p in self.sheet.placed_pins(symbol) if p.number == number)
        return found

    def nets(self) -> dict[tuple[str, str], str]:
        """KiCad's net name of every pin."""
        netlist = self.project.netlist(kicad_cli=self.cli)
        return {
            (node.reference, node.pin): net.name
            for net in netlist.nets
            for node in net.nodes
        }

    def joined(self, first: tuple[str, str], second: tuple[str, str]) -> bool:
        """Whether KiCad puts both pins in one net."""
        nets = self.nets()
        return nets[first] == nets[second]

    def erc(self) -> set[tuple[str, str]]:
        """KiCad's ERC findings as (type, first item description)."""
        report = self.project.erc(kicad_cli=self.cli)
        return {
            (v.type, v.items[0].description if v.items else "")
            for sheet in report.sheets
            for v in sheet.violations
        }


def run(kicad_cli: Path | None) -> list[str]:
    """Run every check; return one line per passed check."""
    lines: list[str] = []
    with TemporaryDirectory(prefix="kp-item-edits-") as name:
        gate = Gate(Path(name).resolve(), kicad_cli)
        sheet = gate.sheet
        for wire in list(sheet.wires):
            wire.remove()
        for label in list(sheet.labels):
            label.remove()
        a, b = ("R1", "2"), ("R2", "2")
        pa, pb = gate.pin(*a), gate.pin(*b)
        assert not gate.joined(a, b), "pins start joined"

        wire = sheet.add_wire((pa.x, pa.y), (pb.x, pb.y))
        assert gate.joined(a, b), "a wire between two pins must join them"
        wire.remove()
        assert not gate.joined(a, b), "removing the wire must split them"
        lines.append("wire between two pins joins their nets; remove splits them")

        first = sheet.add_label("GATE_JOIN", pa.x, pa.y)
        second = sheet.add_label("GATE_JOIN", pb.x, pb.y, rotation=180)
        assert gate.joined(a, b), "two equal labels must join the pins"
        assert gate.nets()[a].lstrip("/") == "GATE_JOIN"
        second.remove()
        assert not gate.joined(a, b), "removing one label must split them"
        first.remove()
        first = sheet.add_global_label("GATE_GLOBAL", pa.x, pa.y, rotation=180)
        second = sheet.add_global_label("GATE_GLOBAL", pb.x, pb.y, shape="input")
        assert gate.joined(a, b), "two equal global labels must join the pins"
        second.move(pb.x, round(pb.y + 2.54, 4))
        assert not gate.joined(a, b), "moving a global label off the pin splits"
        first.remove()
        second.remove()
        lines.append(
            "equal local or global labels on two pins join their nets; "
            "remove or move splits them"
        )

        corner = (pa.x, round(pa.y + 10.16, 4))
        middle = (pa.x, round(pa.y + 5.08, 4))
        for point in (corner, middle):
            assert not sheet.items_at(*point), f"{point} is not free"
        sheet.add_wire((pa.x, pa.y), corner)
        sheet.add_wire((pb.x, pb.y), middle)
        kinds = sorted(h.kind for h in sheet.items_at(*middle))
        assert kinds == ["wire_end", "wire_interior"], kinds
        assert not gate.joined(a, b), "a T without a junction must not join"
        junction = sheet.add_junction(*middle)
        assert gate.joined(a, b), "a T with a junction must join"
        lines.append("T without a junction stays split; with a junction it joins")
        junction.remove()

        free = gate.pin("R3", "1")
        finding = ("pin_not_connected", "Symbol R3 Pin 1 [Passive, Line]")
        assert finding in gate.erc(), "R3 pin 1 must start unconnected"
        marker = sheet.add_no_connect(free.x, free.y)
        findings = gate.erc()
        assert finding not in findings, "a no-connect must clear pin_not_connected"
        assert gate.nets()[("R3", "1")].startswith("unconnected-")
        marker.remove()
        joined = sheet.add_wire((pa.x, pa.y), (pb.x, pb.y))
        sheet.add_no_connect(pa.x, pa.y)
        types = {kind for kind, _item in gate.erc()}
        assert "no_connect_connected" in types, types
        joined.remove()
        lines.append(
            "no-connect clears pin_not_connected; on a connected pin KiCad "
            "reports no_connect_connected; the netlist does not mark it"
        )
        assert sheet.path.read_bytes() == (FIXTURE / sheet.path.name).read_bytes()
        lines.append("no edit wrote the sheet file")
    return lines


def main() -> None:
    """Run the gate against the real KiCad."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", type=Path)
    args = parser.parse_args()
    os.environ.setdefault("FONTCONFIG_FILE", os.devnull)
    lines = run(args.kicad_cli)
    for line in lines:
        print(line)
    print(f"Native wire and label edit gate passed: {len(lines)} checks.")


if __name__ == "__main__":
    main()
