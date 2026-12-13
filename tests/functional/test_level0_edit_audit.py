"""Audit: each shipped level-0 edit changes only its scope beside untyped areas (#113).

The fixtures hold content that the package reads as opaque: buses, bus
entries, bus-alias labels, shapes, tables, text boxes, rule areas, net-class
flags, and embedded files (schematic); zones, models, groups, net ties, and
private layers (footprints); nested tables and row flags (tables); nets,
tracks, vias, zones, and the stack-up (board). Each case makes one edit and
checks that every byte outside the edit's node scope is unchanged. KiCad's
netlist and load checks are in ``tests/verify_level0_edit_audit.py``.
Provenance: ``tests/fixtures/*/untyped-areas/PROVENANCE.txt`` and
``tests/fixtures/footprints/AUDIT-PROVENANCE.txt``. The scope of each edit is
listed in ``docs/review/level0-edit-audit-2026-12-12.md``.
"""

from __future__ import annotations

import shutil
import unittest
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from lossless_sexpr import ListNode, parse

from kicad_primitives.footprints import Footprint, FootprintLibrary
from kicad_primitives.pcbs import Board
from kicad_primitives.projects import Project
from kicad_primitives.schematics import SheetFile, UnsupportedSchematicOperationError
from kicad_primitives.symbols import SymbolLibrary
from kicad_primitives.tables import LibraryTable

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SCHEMATIC_DIR = FIXTURES / "schematics/untyped-areas"
SHEET = SCHEMATIC_DIR / "cpNode-expander-23017.kicad_sch"
LIBRARY = SCHEMATIC_DIR / "audit.kicad_sym"
BOARD = FIXTURES / "pcbs/untyped-areas/SignalMast-ColorLight-SingleHead.kicad_pcb"
FOOTPRINTS = FIXTURES / "footprints/Audit.pretty"
TABLE = FIXTURES / "tables/untyped-areas/sym-lib-table"

# Top-level schematic heads that the package does not type (or types only
# for reading) and that no shipped schematic edit may touch.
UNTYPED_SCHEMATIC = (
    "bus",
    "bus_entry",
    "label",
    "global_label",
    "netclass_flag",
    "rule_area",
    "text_box",
    "table",
    "text",
    "polyline",
    "rectangle",
    "circle",
    "arc",
    "wire",
    "junction",
    "no_connect",
    "sheet",
    "embedded_files",
    "sheet_instances",
    "title_block",
)

# Outcome of update_from_library for each embedded definition, with
# audit.kicad_sym as the library. "refused" cases fail before any change.
UPDATE_OUTCOMES = {
    "4xxx_IEEE:4511": None,  # not in the audit library
    "Device:C_Polarized_US": "changed",
    "Diode:BAT54A": None,
    "Display_Character:D1X8K-14BL": "refused: Inherited restore",
    "Jumper:SolderJumper_2_Bridged": "refused: Pin names, geometry",
    "Regulator_Linear:LM78M05_TO252": None,
    "SPCoast:C": "changed",
    "SPCoast:LED": "changed",
    "SPCoast:MCP23017_SO": "changed",
    "SPCoast:MOSFET-P_AO4443": "refused: Pin addition/removal",
    "SPCoast:R": "changed",
    "power:GND": "changed",
}


@lru_cache(maxsize=16)
def _root(text: str) -> ListNode:
    root = parse(text).roots()[0]
    assert isinstance(root, ListNode)
    return root


def _top(text: str) -> list[ListNode]:
    return [c for c in _root(text).children() if isinstance(c, ListNode)]


def _texts(text: str, heads: Iterable[str]) -> list[str]:
    wanted = set(heads)
    return [text[n.span.start : n.span.end] for n in _top(text) if n.head in wanted]


class _ScopeAssertions(unittest.TestCase):
    """Shared checks: the whole difference lies inside one node scope."""

    def assert_inside(
        self, before: str, after: str, start: int, end: int, label: str
    ) -> None:
        """Everything before *start* and after *end* in *before* is unchanged.

        ``[start, end)`` is the edit's scope in the original text; an
        insertion is a scope with ``start == end``. The output must start
        with ``before[:start]`` and end with ``before[end:]``.
        """
        self.assertNotEqual(before, after, f"{label}: edit changed nothing")
        tail = before[end:]
        self.assertTrue(
            after.startswith(before[:start]), f"{label}: change before scope"
        )
        self.assertTrue(after.endswith(tail), f"{label}: change after scope")
        self.assertGreaterEqual(len(after) - len(tail), start, f"{label}: overlap")

    def assert_siblings_kept(
        self, before: str, after: str, scope: set[str], label: str
    ) -> None:
        """Every top-level node outside *scope* (by name) is byte-identical, in order."""

        def kept(text: str) -> list[str]:
            return [
                text[n.span.start : n.span.end]
                for n in _top(text)
                if not (n.atom(1) is not None and n.atom(1).value in scope)  # type: ignore[union-attr]
            ]

        self.assertEqual(kept(before), kept(after), label)


class SchematicEditAuditTests(_ScopeAssertions):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for path in SCHEMATIC_DIR.glob("cpNode-expander-23017.kicad_*"):
            shutil.copyfile(path, self.root / path.name)
        self.path = self.root / SHEET.name
        self.raw = self.path.read_bytes()
        self.text = self.raw.decode("utf-8")

    def _placed(self, uuid: str) -> ListNode:
        for node in _root(self.text).child_lists("symbol"):
            uuids = node.child_lists("uuid")
            if uuids and uuids[0].atom(1).value == uuid:  # type: ignore[union-attr]
                return node
        raise AssertionError(uuid)

    def _cache(self, lib_id: str) -> ListNode:
        cache = _root(self.text).child_lists("lib_symbols")[0]
        for node in cache.child_lists("symbol"):
            if node.atom(1).value == lib_id:  # type: ignore[union-attr]
                return node
        raise AssertionError(lib_id)

    def test_fixture_holds_every_untyped_area(self) -> None:
        heads = {n.head for n in _top(self.text)}
        for head in (
            "wire",
            "bus",
            "bus_entry",
            "netclass_flag",
            "rule_area",
            "text_box",
            "table",
            "embedded_files",
            "rectangle",
            "circle",
            "arc",
            "polyline",
        ):
            self.assertIn(head, heads)
        # The bus alias lives in the project file in KiCad 10; its label is here.
        self.assertIn('(label "EXPANDER"', self.text)
        self.assertIn(
            '"bus_aliases": {\n      "EXPANDER"',
            (self.root / "cpNode-expander-23017.kicad_pro").read_text(),
        )

    def test_noop_load_and_save_keep_every_byte(self) -> None:
        sheet = SheetFile.load(self.path)
        self.assertEqual(sheet.to_bytes(), self.raw)
        sheet.save()
        self.assertEqual(self.path.read_bytes(), self.raw)
        pro = (self.root / "cpNode-expander-23017.kicad_pro").read_bytes()
        project = Project.load(self.root)
        project.save()
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(
            (self.root / "cpNode-expander-23017.kicad_pro").read_bytes(), pro
        )

    def test_placed_symbol_attribute_edits_stay_inside_the_symbol(self) -> None:
        cases: list[tuple[str, Callable[[SheetFile], None]]] = [
            ("update Value", lambda s: s.symbol("R3").set_attribute("Value", "4k7")),
            ("create MPN", lambda s: s.symbol("R3").set_attribute("MPN", "RC0603")),
            (
                "delete Tolerance",
                lambda s: s.symbol("R3").delete_attribute("Tolerance"),
            ),
            (
                "update Footprint",
                lambda s: s.symbol("R3").set_attribute("Footprint", "SPCoast:0805"),
            ),
        ]
        for label, edit in cases:
            with self.subTest(label):
                sheet = SheetFile.load(self.path)
                node = self._placed(sheet.symbol("R3").uuid)
                edit(sheet)
                after = sheet.to_bytes().decode("utf-8")
                self.assert_inside(
                    self.text, after, node.span.start, node.span.end, label
                )
                self.assertEqual(
                    _texts(self.text, UNTYPED_SCHEMATIC),
                    _texts(after, UNTYPED_SCHEMATIC),
                )
                self.assertEqual(
                    _texts(self.text, ["lib_symbols"]), _texts(after, ["lib_symbols"])
                )

    def _item(self, uuid: str, text: str | None = None) -> ListNode:
        for node in _top(self.text if text is None else text):
            uuids = node.child_lists("uuid")
            if uuids and uuids[0].atom(1).value == uuid:  # type: ignore[union-attr]
                return node
        raise AssertionError(uuid)

    def test_item_edits_stay_inside_the_item(self) -> None:
        """Wire, label, junction, and no-connect edits (#120)."""
        new = "12000000-0000-4000-8000-000000000120"
        adds: list[tuple[str, Callable[[SheetFile], object]]] = [
            ("add wire", lambda s: s.add_wire((1.27, 1.27), (3.81, 1.27), uuid=new)),
            ("add junction", lambda s: s.add_junction(1.27, 1.27, uuid=new)),
            ("add no-connect", lambda s: s.add_no_connect(1.27, 1.27, uuid=new)),
            ("add label", lambda s: s.add_label("Z", 1.27, 1.27, uuid=new)),
            (
                "add global label",
                lambda s: s.add_global_label("Z", 1.27, 1.27, uuid=new),
            ),
            (
                "add hierarchical label",
                lambda s: s.add_hierarchical_label("Z", 1.27, 1.27, uuid=new),
            ),
        ]
        for label, add in adds:
            with self.subTest(label):
                sheet = SheetFile.load(self.path)
                add(sheet)
                after = sheet.to_bytes().decode("utf-8")
                start = after.rfind("\n", 0, self._item(new, after).span.start)
                self.assert_inside(self.text, after, start, start, label)
        sheet = SheetFile.load(self.path)
        edits: list[tuple[str, str, Callable[[], None], bool]] = [
            (
                "move wire end",
                sheet.wires[0].uuid,
                lambda: sheet.wires[0].move_end("end", 1.27, 1.27),
                False,
            ),
            (
                "move label",
                sheet.labels[0].uuid,
                lambda: sheet.labels[0].move(1.27, 1.27),
                False,
            ),
            (
                "move global label",
                sheet.global_labels[0].uuid,
                lambda: sheet.global_labels[0].move(1.27, 1.27),
                False,
            ),
            ("remove wire", sheet.wires[0].uuid, lambda: sheet.wires[0].remove(), True),
            (
                "remove junction",
                sheet.junctions[0].uuid,
                lambda: sheet.junctions[0].remove(),
                True,
            ),
            (
                "remove no-connect",
                sheet.no_connects[0].uuid,
                lambda: sheet.no_connects[0].remove(),
                True,
            ),
            (
                "remove global label",
                sheet.global_labels[0].uuid,
                lambda: sheet.global_labels[0].remove(),
                True,
            ),
        ]
        for label, uuid, edit, removes in edits:
            with self.subTest(label):
                sheet.revert()
                edit()
                after = sheet.to_bytes().decode("utf-8")
                node = self._item(uuid)
                start = node.span.start
                if removes:
                    start = self.text.rfind("\n", 0, start)
                self.assert_inside(self.text, after, start, node.span.end, label)

    def test_update_from_library_changes_only_its_cache_entry(self) -> None:
        library = SymbolLibrary.load(LIBRARY)
        names = {s.name for s in library.symbols}
        for lib_id, expected in UPDATE_OUTCOMES.items():
            with self.subTest(lib_id):
                sheet = SheetFile.load(self.path)
                name = lib_id.split(":", 1)[1]
                self.assertEqual(expected is None, name not in names)
                if expected is None:
                    continue
                handle = sheet.embedded_symbol(lib_id)
                if expected.startswith("refused"):
                    with self.assertRaisesRegex(
                        UnsupportedSchematicOperationError, expected.split(": ", 1)[1]
                    ):
                        handle.update_from_library(library, name)
                    self.assertEqual(sheet.to_bytes(), self.raw)
                    self.assertFalse(sheet.is_modified)
                    continue
                handle.update_from_library(library, name)
                after = sheet.to_bytes().decode("utf-8")
                node = self._cache(lib_id)
                self.assert_inside(
                    self.text, after, node.span.start, node.span.end, lib_id
                )
                self.assertEqual(
                    _texts(self.text, UNTYPED_SCHEMATIC),
                    _texts(after, UNTYPED_SCHEMATIC),
                )
                self.assertEqual(
                    _texts(self.text, ["symbol"]),
                    _texts(after, ["symbol"]),
                    "placements",
                )


class BoardAuditTests(unittest.TestCase):
    def test_board_has_no_edits_and_its_saves_keep_every_byte(self) -> None:
        raw = BOARD.read_bytes()
        text = raw.decode("utf-8")
        heads = {n.head for n in _top(text)}
        for head in ("segment", "via", "zone", "footprint", "setup", "gr_arc"):
            self.assertIn(head, heads)
        # KiCad 10 names nets inline on pads, tracks, and zones.
        self.assertIn('(net "Net-(J0-Pad1)")', text)
        self.assertIn("(stackup", text)
        with TemporaryDirectory() as temp:
            path = (
                Path(temp).resolve() / BOARD.name
            )  # save-as refuses symlinked parents
            shutil.copyfile(BOARD, path)
            board = Board.load(path)
            self.assertEqual(board.to_bytes(), raw)
            board.save()
            self.assertEqual(path.read_bytes(), raw)
            copy = path.parent / "copy.kicad_pcb"
            board.save_as(copy)
            self.assertEqual(copy.read_bytes(), raw)


class SymbolLibraryEditAuditTests(_ScopeAssertions):
    def setUp(self) -> None:
        self.raw = LIBRARY.read_bytes()
        self.text = self.raw.decode("utf-8")

    def _node(self, name: str) -> ListNode:
        for node in _root(self.text).child_lists("symbol"):
            if node.atom(1).value == name:  # type: ignore[union-attr]
                return node
        raise AssertionError(name)

    def test_symbol_edits_stay_inside_the_edited_symbol(self) -> None:
        def pin(lib: SymbolLibrary) -> None:
            lib.symbol("MCP23017_SO").body(1, 1).pin("1").set(name="GPB0X")

        def add_pin(lib: SymbolLibrary) -> None:
            lib.symbol("R").body(1, 0).add_pin("3", "X", "passive", x=0, y=7.62)

        def delete_pin(lib: SymbolLibrary) -> None:
            lib.symbol("4013").body(1, 1).pin("1").delete()

        def rectangle(lib: SymbolLibrary) -> None:
            lib.symbol("MCP23017_SO").body(0, 1).rectangles[0].set(end=(10.16, -40.64))

        def add_rectangle(lib: SymbolLibrary) -> None:
            lib.symbol("LED").body(1, 1).add_rectangle(start=(-1, -1), end=(1, 1))

        def delete_rectangle(lib: SymbolLibrary) -> None:
            lib.symbol("SolderJumper_2_Bridged").body(0, 1).rectangles[0].delete()

        def text(lib: SymbolLibrary) -> None:
            lib.symbol("D168K").body(0, 0).texts[0].set(text="Z")

        def add_text(lib: SymbolLibrary) -> None:
            lib.symbol("C").body(1, 0).add_text("note", x=0, y=5.08)

        def delete_text(lib: SymbolLibrary) -> None:
            lib.symbol("MOSFET-P_AO4443").body(1, 0).texts[0].delete()

        def ensure_body(lib: SymbolLibrary) -> None:
            lib.symbol("GND").ensure_body(2, 1)

        def private(lib: SymbolLibrary) -> None:
            lib.symbol("Conn_ARM_SWD_TagConnect_TC2030").add_attribute(
                "Z", "1", private=True
            )

        # (label, edit, the one symbol that is the edit's scope)
        cases: list[tuple[str, Callable[[SymbolLibrary], None], str]] = [
            (
                "update attribute",
                lambda lib: lib.symbol("R").set_attribute("Value", "X"),
                "R",
            ),
            (
                "create attribute",
                lambda lib: lib.symbol("4013").set_attribute("MPN", "Y"),
                "4013",
            ),
            ("add private attribute", private, "Conn_ARM_SWD_TagConnect_TC2030"),
            (
                "delete attribute",
                lambda lib: lib.symbol("C").delete_attribute("Voltage"),
                "C",
            ),
            (
                "derived attribute",
                lambda lib: lib.symbol("4066").set_attribute("Value", "V"),
                "4066",
            ),
            ("pin set", pin, "MCP23017_SO"),
            ("pin add", add_pin, "R"),
            ("pin delete", delete_pin, "4013"),
            ("rectangle set", rectangle, "MCP23017_SO"),
            ("rectangle add", add_rectangle, "LED"),
            ("rectangle delete", delete_rectangle, "SolderJumper_2_Bridged"),
            ("text set", text, "D168K"),
            ("text add", add_text, "C"),
            ("text delete", delete_text, "MOSFET-P_AO4443"),
            ("ensure body", ensure_body, "GND"),
        ]
        for label, edit, name in cases:
            with self.subTest(label), TemporaryDirectory() as temp:
                path = Path(temp) / LIBRARY.name
                shutil.copyfile(LIBRARY, path)
                library = SymbolLibrary.load(path)
                edit(library)
                after = library.to_bytes().decode("utf-8")
                node = self._node(name)
                self.assert_inside(
                    self.text, after, node.span.start, node.span.end, label
                )
                library.save()
                self.assertEqual(path.read_bytes(), after.encode("utf-8"))

    def test_library_level_edits_keep_every_other_symbol(self) -> None:
        other = SymbolLibrary.load(FIXTURES / "minimal_railroad.kicad_sym")
        cases: list[tuple[str, Callable[[SymbolLibrary], None], set[str]]] = [
            ("create", lambda lib: lib.create_symbol("NEW"), {"NEW"}),
            (
                "create derived",
                lambda lib: lib.create_symbol("NEW", extends="R"),
                {"NEW"},
            ),
            (
                "rename parent",
                lambda lib: lib.rename_symbol("4016", "4016X"),
                {"4016", "4016X", "4066"},
            ),
            ("delete", lambda lib: lib.delete_symbol("C"), {"C"}),
            ("copy", lambda lib: lib.copy_symbol("MCP23017_SO", "MCP2"), {"MCP2"}),
            (
                "copy from",
                lambda lib: lib.copy_symbol_from(
                    other, other.symbols[0].name, "FOREIGN"
                ),
                {"FOREIGN"},
            ),
        ]
        for label, edit, scope in cases:
            with self.subTest(label):
                library = SymbolLibrary.load(LIBRARY)
                edit(library)
                after = library.to_bytes().decode("utf-8")
                self.assertNotEqual(after, self.text)
                self.assert_siblings_kept(self.text, after, scope, label)
                header = self.text[: self._node("4013").span.start]
                self.assertTrue(after.startswith(header), label)


class FootprintEditAuditTests(_ScopeAssertions):
    def test_footprint_edits_stay_inside_the_property_or_name(self) -> None:
        def property_span(text: str, name: str) -> tuple[int, int]:
            for node in _root(text).child_lists("property"):
                if node.atom(1).value == name:  # type: ignore[union-attr]
                    return node.span.start, node.span.end
            raise AssertionError(name)

        def with_separator(text: str, span: tuple[int, int]) -> tuple[int, int]:
            return text.rfind("\n", 0, span[0]), span[1]

        for path in sorted(FOOTPRINTS.glob("*.kicad_mod")):
            text = path.read_text(encoding="utf-8")
            root = _root(text)
            last = root.child_lists("property")[-1].span
            name_atom = root.atom(1)
            assert name_atom is not None
            value = property_span(text, "Value")
            cases: list[tuple[str, Callable[[Footprint], None], tuple[int, int]]] = [
                ("set Value", lambda f: f.set_attribute("Value", "V"), value),
                (
                    "set new",
                    lambda f: f.set_attribute("MPN", "X"),
                    (last.end, last.end),
                ),
                ("add", lambda f: f.add_attribute("LCSC", "C1"), (last.end, last.end)),
                (
                    "delete",
                    lambda f: f.delete_attribute("Description"),
                    with_separator(text, property_span(text, "Description")),
                ),
                (
                    "rename",
                    lambda f: f.rename("Renamed"),
                    (name_atom.span.start, value[1]),
                ),
            ]
            for label, edit, (start, end) in cases:
                with self.subTest(footprint=path.stem, edit=label):
                    footprint = Footprint.load(path)
                    edit(footprint)
                    after = footprint.to_bytes().decode("utf-8")
                    self.assert_inside(text, after, start, end, f"{path.stem} {label}")
                    kept = [
                        n.head
                        for n in root.children()
                        if isinstance(n, ListNode) and n.head != "property"
                    ]
                    self.assertEqual(
                        _texts(text, kept), _texts(after, kept), f"{path.stem} {label}"
                    )

    def test_directory_rename_and_delete_leave_sibling_files_unchanged(self) -> None:
        with TemporaryDirectory() as temp:
            directory = Path(temp) / FOOTPRINTS.name
            shutil.copytree(FOOTPRINTS, directory)
            before = {p.name: p.read_bytes() for p in directory.iterdir()}
            target = "Texas_SWRA117D_2.4GHz_Left"
            expected = Footprint.load(directory / f"{target}.kicad_mod")
            expected.rename("Antenna")
            library = FootprintLibrary.load(directory)
            library.rename(target, "Antenna")
            library.delete("Honeywell_ABPDAN")
            after = {p.name: p.read_bytes() for p in directory.iterdir()}
            self.assertEqual(after.pop("Antenna.kicad_mod"), expected.to_bytes())
            del before[f"{target}.kicad_mod"], before["Honeywell_ABPDAN.kicad_mod"]
            self.assertEqual(after, before)


class LibraryTableEditAuditTests(_ScopeAssertions):
    def test_table_edits_stay_inside_the_row_and_keep_row_flags(self) -> None:
        text = TABLE.read_text(encoding="utf-8")
        rows = {
            n.child_lists("name")[0].atom(1).value: (n.span.start, n.span.end)  # type: ignore[union-attr]
            for n in _root(text).child_lists("lib")
        }
        end = list(rows.values())[-1][1]
        last = (end, end)
        cases: list[tuple[str, Callable[[LibraryTable], None], tuple[int, int]]] = [
            (
                "rename disabled",
                lambda t: t.entry("SPCoast").rename("SPC"),
                rows["SPCoast"],
            ),
            (
                "set_uri hidden",
                lambda t: t.entry("Railroad-Office").set_uri("/x.kicad_sym"),
                rows["Railroad-Office"],
            ),
            (
                "rename nested",
                lambda t: t.entry("KiCad").rename("Stock"),
                rows["KiCad"],
            ),
            (
                "delete",
                lambda t: t.entry("Railroad-Field").delete(),
                rows["Railroad-Field"],
            ),
            ("add", lambda t: t.add_entry("New", "/n.kicad_sym"), last),
        ]
        for label, edit, span in cases:
            with self.subTest(label):
                table = LibraryTable.load(TABLE)
                edit(table)
                after = table.to_bytes().decode("utf-8")
                start, end = span
                if label == "delete":
                    start = text.rfind("\n", 0, start)
                self.assert_inside(text, after, start, end, label)
                self.assertEqual(after.count("(disabled)"), 1, label)
                self.assertEqual(after.count("(hidden)"), 1, label)


if __name__ == "__main__":
    unittest.main()
