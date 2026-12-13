"""Opt-in native KiCad gate for placed-pin positions and the point query (#119).

Two checks against KiCad's own netlist, on disposable fixture copies:

- ``pin-geometry``: every pin of rotated, mirrored, multi-unit, De Morgan,
  derived, and alternate-pin symbols has a wire to a label named
  ``P_<ref>_<pin>``. KiCad must put each pin in that label's net, and the
  point query at the computed pin position must find the wire end and the pin.
- ``untyped-areas``: for every pin that KiCad's netlist puts on a named net,
  the point query at the computed position must find another item there
  (wire, bus entry, label, junction, sheet pin, or another pin). Hidden
  power-input pins of non-power symbols connect by name, not by geometry,
  and are skipped.

Run: ``python tests/verify_pin_geometry.py --kicad-cli <path>``.
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.netlist import Netlist
from kicad_primitives.projects import Project
from kicad_primitives.schematics import PlacedPin, PlacedSymbol, SheetFile

FIXTURES = Path(__file__).parent / "fixtures/schematics"


def _load(fixture: Path, root: Path) -> Project:
    for path in fixture.glob("*.kicad_*"):
        shutil.copyfile(path, root / path.name)
    return Project.load(root)


def _pins(
    sheet: SheetFile,
) -> dict[tuple[str, str], list[tuple[PlacedSymbol, PlacedPin]]]:
    found: dict[tuple[str, str], list[tuple[PlacedSymbol, PlacedPin]]] = {}
    for symbol in sheet.symbols:
        for pin in sheet.placed_pins(symbol):
            found.setdefault((symbol.reference, pin.number), []).append((symbol, pin))
    return found


def _net_names(netlist: Netlist) -> dict[tuple[str, str], str]:
    return {
        (node.reference, node.pin): net.name
        for net in netlist.nets
        for node in net.nodes
    }


def check_pin_geometry(kicad_cli: Path | None) -> int:
    """Every pin sits in its label's net, and the query finds wire end and pin."""
    with TemporaryDirectory(prefix="kp-pin-geometry-") as temp:
        project = _load(FIXTURES / "pin-geometry", Path(temp))
        sheet = project.schematic().files[0]
        nets = _net_names(project.netlist(kicad_cli=kicad_cli))
        pins = _pins(sheet)
        for key, name in nets.items():
            assert name.lstrip("/") == f"P_{key[0]}_{key[1]}", (key, name)
            ((symbol, pin),) = pins[key]
            hits = sheet.items_at(pin.x, pin.y)
            kinds = {hit.kind for hit in hits}
            assert "wire_end" in kinds, (key, kinds)
            assert any(h.owner is symbol and h.item == pin for h in hits), key
        assert len(nets) == 42, len(nets)
        return len(nets)


def check_untyped_areas(kicad_cli: Path | None) -> int:
    """Every geometrically connected pin finds another item at its position."""
    with TemporaryDirectory(prefix="kp-pin-audit-") as temp:
        project = _load(FIXTURES / "untyped-areas", Path(temp))
        sheet = project.schematic().files[0]
        nets = _net_names(project.netlist(kicad_cli=kicad_cli))
        pins = _pins(sheet)
        power = {s.uuid for s in sheet.symbols if s.lib_id.startswith("power:")}
        checked = 0
        for key, name in nets.items():
            if name.startswith("unconnected-"):
                continue
            placed = pins.get(key)
            assert placed, f"KiCad pin {key} has no computed position"
            for symbol, pin in placed:
                if (
                    pin.hidden
                    and pin.electrical_type == "power_in"
                    and symbol.uuid not in power
                ):
                    continue
                others = [
                    h
                    for h in sheet.items_at(pin.x, pin.y)
                    if not (h.owner is symbol and h.item == pin)
                ]
                assert others, f"{key} at ({pin.x}, {pin.y}) touches nothing"
                checked += 1
        assert checked >= 150, checked
        return checked


def main() -> None:
    """Run both checks against the real KiCad."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kicad-cli", type=Path)
    args = parser.parse_args()
    wired = check_pin_geometry(args.kicad_cli)
    audited = check_untyped_areas(args.kicad_cli)
    print(
        f"Native pin-geometry gate passed: {wired} wired pins in their label nets; "
        f"{audited} connected pins of the untyped-areas sheet touch an item."
    )


if __name__ == "__main__":
    main()
