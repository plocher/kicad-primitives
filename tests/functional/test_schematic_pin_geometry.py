"""Pin positions of a placed symbol and the point query (#119).

Level-0, read-only queries on ``SheetFile``. The expected positions follow
KiCad's transform (``SCH_PIN::GetPosition``: transform times the library pin
position, Y inverted, plus the symbol position), worked out by hand here.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.schematics import (
    InvalidSchematicError,
    PlacedPin,
    PointHit,
    SheetFile,
    UnsupportedSchematicOperationError,
)

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/schematics/pin-geometry/pin-geometry.kicad_sch"
)

# One unit-1 pin at library (2.54, 5.08), a unit-2 pin, a common (unit 0)
# pin, and a body-style-2 pin with an alternate.
_DEFINITION = """
  (lib_symbols
    (symbol "Test:PART"
      (symbol "PART_0_0"
        (pin power_in line (at 0 -7.62 90) (length 2.54) (hide yes)
          (name "VSS") (number "7")))
      (symbol "PART_1_1"
        (pin input line (at 2.54 5.08 270) (length 2.54)
          (name "A") (number "1")))
      (symbol "PART_1_2"
        (pin input inverted (at -2.54 5.08 270) (length 2.54)
          (name "nA") (number "1")
          (alternate "ALT" output line)))
      (symbol "PART_2_1"
        (pin output line (at 7.62 0 180) (length 2.54)
          (name "Y") (number "3")))))
"""


def _sheet(body: str, definition: str = _DEFINITION) -> str:
    return f"""(kicad_sch (version 20260306) (generator "eeschema")
  (uuid "00000000-0000-0000-0000-000000000000")
{definition}
{body}
)
"""


def _placed(
    at: str,
    *,
    mirror: str = "",
    unit: int = 1,
    body_style: int | None = None,
    reference: str = "U1",
    uuid: str = "11111111-1111-1111-1111-111111111111",
    extra: str = "",
) -> str:
    mirror_node = f"(mirror {mirror})" if mirror else ""
    style_node = f"(body_style {body_style})" if body_style is not None else ""
    return f"""  (symbol (lib_id "Test:PART") (at {at}) {mirror_node} (unit {unit}) {style_node}
    (uuid "{uuid}")
    (property "Reference" "{reference}") (property "Value" "PART") {extra})"""


class SheetCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory(prefix="kp_pins_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def load(self, text: str) -> SheetFile:
        path = self.root / "sheet.kicad_sch"
        path.write_text(text, encoding="utf-8")
        return SheetFile.load(path)


class PlacedPinTransformTests(SheetCase):
    def pin_a(self, at: str, mirror: str = "") -> tuple[float, float]:
        sheet = self.load(_sheet(_placed(at, mirror=mirror)))
        pins = {p.number: p for p in sheet.placed_pins(sheet.symbols[0])}
        return pins["1"].x, pins["1"].y

    def test_rotation_and_mirror_follow_kicad_transform(self) -> None:
        # Library pin (2.54, 5.08) is (25400, -50800) IU after the Y flip.
        # Expected offsets from the symbol position, by KiCad's matrices.
        cases = {
            ("100 50 0", ""): (2.54, -5.08),
            ("100 50 90", ""): (-5.08, -2.54),
            ("100 50 180", ""): (-2.54, 5.08),
            ("100 50 270", ""): (5.08, 2.54),
            ("100 50 0", "x"): (2.54, 5.08),
            ("100 50 0", "y"): (-2.54, -5.08),
            ("100 50 90", "x"): (-5.08, 2.54),
            ("100 50 90", "y"): (5.08, -2.54),
            ("100 50 180", "x"): (-2.54, -5.08),
            ("100 50 270", "y"): (-5.08, 2.54),
        }
        for (at, mirror), (dx, dy) in cases.items():
            with self.subTest(at=at, mirror=mirror):
                x, y = self.pin_a(at, mirror)
                self.assertAlmostEqual(x, 100 + dx, places=9)
                self.assertAlmostEqual(y, 50 + dy, places=9)

    def test_positions_are_whole_schematic_units(self) -> None:
        # KiCad rounds each coordinate to 100 nm when it reads the file.
        x, y = self.pin_a("10.00004 -10.00006 0")
        self.assertEqual((x, y), ((100000 + 25400) / 10000, (-100001 - 50800) / 10000))

    def test_unit_body_style_and_common_pins(self) -> None:
        sheet = self.load(
            _sheet(
                _placed("0 0 0")
                + "\n"
                + _placed(
                    "20 0 0",
                    unit=2,
                    reference="U1",
                    uuid="22222222-2222-2222-2222-222222222222",
                )
                + "\n"
                + _placed(
                    "40 0 0",
                    body_style=2,
                    reference="U2",
                    uuid="33333333-3333-3333-3333-333333333333",
                )
            )
        )
        unit1, unit2, demorgan = (sheet.placed_pins(symbol) for symbol in sheet.symbols)
        self.assertEqual(
            [(p.number, p.name, p.unit, p.body_style) for p in unit1],
            [("7", "VSS", 0, 0), ("1", "A", 1, 1)],
        )
        self.assertEqual(
            [(p.number, p.name, p.unit) for p in unit2],
            [("7", "VSS", 0), ("3", "Y", 2)],
        )
        self.assertEqual(
            [(p.number, p.name, p.body_style, p.electrical_type) for p in demorgan],
            [("7", "VSS", 0, "power_in"), ("1", "nA", 2, "input")],
        )
        vss = unit1[0]
        self.assertTrue(vss.hidden)
        self.assertEqual((vss.x, vss.y), (0.0, 7.62))
        self.assertFalse(unit1[1].hidden)
        self.assertIsInstance(vss, PlacedPin)

    def test_selected_alternate_sets_name_and_type(self) -> None:
        sheet = self.load(
            _sheet(
                _placed(
                    "0 0 0",
                    body_style=2,
                    extra='(pin "1" (uuid "44444444-4444-4444-4444-444444444444") (alternate "ALT"))',
                )
            )
        )
        pin = next(p for p in sheet.placed_pins(sheet.symbols[0]) if p.number == "1")
        self.assertEqual(
            (pin.name, pin.electrical_type, pin.alternate), ("ALT", "output", "ALT")
        )

    def test_lib_name_selects_the_embedded_definition(self) -> None:
        definition = _DEFINITION.replace('(symbol "PART_', '(symbol "PART_1_').replace(
            '"Test:PART"', '"PART_1"', 1
        )
        body = _placed("0 0 0").replace(
            '(lib_id "Test:PART")', '(lib_name "PART_1") (lib_id "Test:PART")'
        )
        sheet = self.load(_sheet(body, definition))
        self.assertEqual(len(sheet.placed_pins(sheet.symbols[0])), 2)

    def test_missing_or_derived_definition_raises(self) -> None:
        missing = self.load(_sheet(_placed("0 0 0"), "  (lib_symbols)"))
        with self.assertRaises(InvalidSchematicError):
            missing.placed_pins(missing.symbols[0])
        derived = _DEFINITION.replace(
            '(symbol "Test:PART"', '(symbol "Test:PART" (extends "BASE")', 1
        )
        sheet = self.load(_sheet(_placed("0 0 0"), derived))
        with self.assertRaises(UnsupportedSchematicOperationError):
            sheet.placed_pins(sheet.symbols[0])

    def test_invalid_rotation_raises(self) -> None:
        sheet = self.load(_sheet(_placed("0 0 45")))
        with self.assertRaises(InvalidSchematicError):
            sheet.placed_pins(sheet.symbols[0])

    def test_foreign_symbol_is_refused(self) -> None:
        one = self.load(_sheet(_placed("0 0 0")))
        other = SheetFile.load(one.path)
        with self.assertRaises(UnsupportedSchematicOperationError):
            other.placed_pins(one.symbols[0])

    def test_one_unresolved_symbol_does_not_block_another(self) -> None:
        broken = _placed(
            "20 0 0", reference="U9", uuid="99999999-9999-9999-9999-999999999999"
        ).replace('"Test:PART"', '"Test:GONE"')
        sheet = self.load(_sheet(_placed("0 0 0") + "\n" + broken))
        self.assertEqual(len(sheet.placed_pins(sheet.symbol("U1"))), 2)
        with self.assertRaises(InvalidSchematicError):
            sheet.placed_pins(sheet.symbol("U9"))
        with self.assertRaises(InvalidSchematicError):
            sheet.items_at(0, 0)

    def test_results_follow_edits_and_revert(self) -> None:
        sheet = self.load(_sheet(_placed("0 0 0")))
        old = sheet.symbols[0]
        before = sheet.placed_pins(old)
        old.set_attribute("MPN", "X")
        self.assertEqual(sheet.placed_pins(old), before)
        sheet.revert()
        with self.assertRaises(UnsupportedSchematicOperationError):
            sheet.placed_pins(old)
        self.assertEqual(sheet.placed_pins(sheet.symbols[0]), before)

    def test_query_changes_no_byte(self) -> None:
        text = _sheet(_placed("0 0 90"))
        sheet = self.load(text)
        sheet.placed_pins(sheet.symbols[0])
        sheet.items_at(0, 0)
        self.assertEqual(sheet.to_bytes(), text.encode())
        self.assertFalse(sheet.is_modified)


class PointQueryTests(SheetCase):
    BODY = """
  (wire (pts (xy 100 40) (xy 100 60)) (uuid "w1"))
  (wire (pts (xy 90 50) (xy 100 50)) (uuid "w2"))
  (bus (pts (xy 100 30) (xy 120 30)) (uuid "b1"))
  (bus_entry (at 110 30) (size 2.54 2.54) (uuid "e1"))
  (junction (at 100 50) (diameter 0) (color 0 0 0 0) (uuid "j1"))
  (label "N1" (at 100 50 0) (uuid "l1"))
  (global_label "G" (shape input) (at 90 50 180) (uuid "g1"))
  (hierarchical_label "H" (shape input) (at 100 60 0) (uuid "h1"))
  (netclass_flag "" (length 2.54) (shape round) (at 100 40 0) (uuid "d1"))
  (no_connect (at 200 200) (uuid "n1"))
  (sheet (at 150 40) (size 20 20) (uuid "s1")
    (property "Sheetname" "Child") (property "Sheetfile" "child.kicad_sch")
    (pin "IN" input (at 150 50 180) (uuid "sp1")))
"""

    def kinds(self, sheet: SheetFile, x: float, y: float) -> list[str]:
        return sorted(hit.kind for hit in sheet.items_at(x, y))

    def test_every_kind_at_a_point(self) -> None:
        sheet = self.load(_sheet(self.BODY + _placed("97.46 55.08 0")))
        # U1 pin 1: (97.46 + 2.54, 55.08 - 5.08) = (100, 50).
        self.assertEqual(
            self.kinds(sheet, 100, 50),
            ["junction", "label", "symbol_pin", "wire_end", "wire_interior"],
        )
        self.assertEqual(self.kinds(sheet, 90, 50), ["global_label", "wire_end"])
        self.assertEqual(self.kinds(sheet, 100, 60), ["hierarchical_label", "wire_end"])
        self.assertEqual(self.kinds(sheet, 100, 40), ["directive_label", "wire_end"])
        self.assertEqual(self.kinds(sheet, 110, 30), ["bus_entry", "bus_interior"])
        self.assertEqual(self.kinds(sheet, 112.54, 32.54), ["bus_entry"])
        self.assertEqual(self.kinds(sheet, 120, 30), ["bus_end"])
        self.assertEqual(self.kinds(sheet, 200, 200), ["no_connect"])
        self.assertEqual(self.kinds(sheet, 150, 50), ["sheet_pin"])
        self.assertEqual(self.kinds(sheet, 100, 45), ["wire_interior"])
        self.assertEqual(sheet.items_at(100.0001, 50.0), ())

    def test_hits_name_their_item_and_owner(self) -> None:
        sheet = self.load(_sheet(self.BODY + _placed("97.46 55.08 0")))
        hits = {hit.kind: hit for hit in sheet.items_at(100, 50)}
        pin = hits["symbol_pin"]
        self.assertIsInstance(pin, PointHit)
        self.assertIs(pin.owner, sheet.symbols[0])
        assert isinstance(pin.item, PlacedPin)
        self.assertEqual(pin.item.number, "1")
        self.assertEqual(hits["wire_end"].item.uuid, "w2")  # type: ignore[union-attr]
        self.assertEqual(hits["wire_interior"].item.uuid, "w1")  # type: ignore[union-attr]
        self.assertIsNone(hits["label"].owner)
        sheet_pin = sheet.items_at(150, 50)[0]
        self.assertIs(sheet_pin.owner, sheet.sheet_symbols[0])
        self.assertEqual(sheet_pin.item.name, "IN")  # type: ignore[union-attr]

    def test_exact_match_rounds_to_schematic_units(self) -> None:
        sheet = self.load(_sheet(self.BODY))
        # 100.00004 mm rounds to the same 100 nm unit as 100 mm.
        self.assertEqual(
            self.kinds(sheet, 100.00004, 60), ["hierarchical_label", "wire_end"]
        )
        self.assertEqual(sheet.items_at(100.00006, 60), ())

    def test_read_model_exposes_the_new_items(self) -> None:
        sheet = self.load(_sheet(self.BODY))
        self.assertEqual(sheet.buses[0].points, ((100.0, 30.0), (120.0, 30.0)))
        entry = sheet.bus_entries[0]
        self.assertEqual(
            (entry.x, entry.y, entry.width, entry.height), (110.0, 30.0, 2.54, 2.54)
        )
        self.assertEqual(sheet.directive_labels[0].uuid, "d1")
        pin = sheet.sheet_symbols[0].pins[0]
        self.assertEqual(
            (pin.name, pin.shape, pin.x, pin.y, pin.rotation),
            ("IN", "input", 150.0, 50.0, 180.0),
        )
        self.assertEqual(sheet.symbols, ())


class NativeFixtureTests(unittest.TestCase):
    """The KiCad-saved fixture: every placed pin lands on its wire end."""

    def test_every_pin_meets_its_wire_and_itself(self) -> None:
        sheet = SheetFile.load(FIXTURE)
        checked = 0
        for symbol in sheet.symbols:
            for pin in sheet.placed_pins(symbol):
                hits = sheet.items_at(pin.x, pin.y)
                kinds = {hit.kind for hit in hits}
                with self.subTest(ref=symbol.reference, pin=pin.number):
                    self.assertIn("wire_end", kinds)
                    self.assertTrue(
                        any(h.owner is symbol and h.item == pin for h in hits)
                    )
                checked += 1
        self.assertGreaterEqual(checked, 30)

    def test_fixture_covers_the_cases(self) -> None:
        sheet = SheetFile.load(FIXTURE)
        self.assertEqual({s.rotation for s in sheet.symbols}, {0.0, 90.0, 180.0, 270.0})
        self.assertEqual({s.mirror for s in sheet.symbols}, {"", "x", "y"})
        self.assertGreater(max(s.unit for s in sheet.symbols), 1)
        self.assertEqual({s.body_style for s in sheet.symbols}, {1, 2})
        self.assertTrue(
            {"74xx:74HC00", "4xxx:4066"} <= {s.lib_id for s in sheet.symbols}
        )


if __name__ == "__main__":
    unittest.main()
