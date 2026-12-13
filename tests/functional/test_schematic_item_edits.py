"""Wire, label, junction, and no-connect edits on a sheet file (#120).

Level-0 edits in memory. The expected node text is what KiCad 10.0.1 writes
(``SCH_IO_KICAD_SEXPR::saveLine``, ``saveJunction``, ``saveNoConnect``,
``saveText``); ``tests/verify_kicad_tokens.py`` checks it against KiCad.
"""

from __future__ import annotations

import shutil
import unittest
import uuid as uuidlib
from pathlib import Path
from tempfile import TemporaryDirectory

from lossless_sexpr import ListNode, parse

from kicad_primitives.schematics import (
    DuplicateUuidError,
    GlobalLabel,
    HierarchicalLabel,
    Junction,
    Label,
    NoConnect,
    SheetFile,
    UnsupportedSchematicOperationError,
    Wire,
)

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures/schematics/untyped-areas/cpNode-expander-23017.kicad_sch"
)

U1 = "10000000-0000-4000-8000-000000000001"
U2 = "20000000-0000-4000-8000-000000000002"
U3 = "30000000-0000-4000-8000-000000000003"


def _top(sheet: SheetFile) -> list[ListNode]:
    root = parse(sheet.to_bytes().decode()).roots()[0]
    assert isinstance(root, ListNode)
    return [c for c in root.children() if isinstance(c, ListNode)]


def _uuid_of(node: ListNode) -> str:
    found = node.child_lists("uuid")
    atom = found[0].atom(1) if found else None
    return atom.value if atom is not None else ""


class Case(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory(prefix="kp_items_")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def fixture(self) -> SheetFile:
        path = self.root / FIXTURE.name
        shutil.copyfile(FIXTURE, path)
        return SheetFile.load(path)

    def empty(self) -> SheetFile:
        sheet = SheetFile.empty(self.root / "new.kicad_sch")
        sheet.save()
        return SheetFile.load(sheet.path)

    def node_text(self, sheet: SheetFile, uuid: str) -> str:
        source = sheet.to_bytes().decode()
        (node,) = (n for n in _top(sheet) if _uuid_of(n) == uuid)
        return source[node.span.start : node.span.end]


class AddTests(Case):
    def test_add_wire_is_kicad_form_and_visible_before_save(self) -> None:
        sheet = self.empty()
        disk = sheet.path.read_bytes()
        wire = sheet.add_wire((10, 10), (20.32, 10), uuid=U1)
        self.assertIsInstance(wire, Wire)
        self.assertEqual(wire.points, ((10.0, 10.0), (20.32, 10.0)))
        self.assertEqual(wire.uuid, U1)
        self.assertIn(wire, sheet.wires)
        self.assertTrue(sheet.is_modified)
        self.assertEqual(sheet.path.read_bytes(), disk)
        self.assertEqual([h.kind for h in sheet.items_at(20.32, 10)], ["wire_end"])
        self.assertEqual(
            self.node_text(sheet, U1),
            "(wire\n\t\t(pts\n\t\t\t(xy 10 10) (xy 20.32 10)\n\t\t)\n"
            "\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type default)\n\t\t)\n"
            f'\t\t(uuid "{U1}")\n\t)',
        )

    def test_add_junction_and_no_connect(self) -> None:
        sheet = self.empty()
        junction = sheet.add_junction(15, 10, uuid=U1)
        marker = sheet.add_no_connect(30, 30, uuid=U2)
        self.assertEqual((junction.x, junction.y), (15.0, 10.0))
        self.assertIsInstance(junction, Junction)
        self.assertIsInstance(marker, NoConnect)
        self.assertEqual(sheet.junctions, (junction,))
        self.assertEqual(sheet.no_connects, (marker,))
        self.assertEqual(
            self.node_text(sheet, U1),
            "(junction\n\t\t(at 15 10)\n\t\t(diameter 0)\n\t\t(color 0 0 0 0)\n"
            f'\t\t(uuid "{U1}")\n\t)',
        )
        self.assertEqual(
            self.node_text(sheet, U2),
            f'(no_connect\n\t\t(at 30 30)\n\t\t(uuid "{U2}")\n\t)',
        )
        self.assertEqual([h.kind for h in sheet.items_at(30, 30)], ["no_connect"])

    def test_labels_take_kicad_justification_from_rotation(self) -> None:
        sheet = self.empty()
        local = sheet.add_label("N1", 10, 10, rotation=180, uuid=U1)
        self.assertIsInstance(local, Label)
        self.assertEqual((local.text, local.rotation), ("N1", 180.0))
        self.assertEqual(
            self.node_text(sheet, U1),
            '(label "N1"\n\t\t(at 10 10 180)\n\t\t(effects\n\t\t\t(font\n'
            "\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n\t\t\t(justify right bottom)\n\t\t)\n"
            f'\t\t(uuid "{U1}")\n\t)',
        )
        upright = sheet.add_label("N2", 10, 10, rotation=90)
        self.assertIn("(justify left bottom)", self.node_text(sheet, upright.uuid))

    def test_global_label_has_the_constructor_intersheetrefs_field(self) -> None:
        sheet = self.empty()
        label = sheet.add_global_label("SDA", 50, 50.8, rotation=270, uuid=U1)
        self.assertIsInstance(label, GlobalLabel)
        self.assertEqual(label.shape, "bidirectional")
        self.assertEqual(
            self.node_text(sheet, U1),
            '(global_label "SDA"\n\t\t(shape bidirectional)\n\t\t(at 50 50.8 270)\n'
            "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n"
            f'\t\t\t(justify right)\n\t\t)\n\t\t(uuid "{U1}")\n'
            '\t\t(property "Intersheetrefs" "${INTERSHEET_REFS}"\n'
            "\t\t\t(at 50 50.8 0)\n\t\t\t(hide yes)\n\t\t\t(show_name no)\n"
            "\t\t\t(do_not_autoplace no)\n\t\t\t(effects\n\t\t\t\t(font\n"
            "\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)",
        )

    def test_hierarchical_label_shape_and_default(self) -> None:
        sheet = self.empty()
        default = sheet.add_hierarchical_label("A", 60, 60)
        self.assertIsInstance(default, HierarchicalLabel)
        self.assertEqual(default.shape, "input")
        label = sheet.add_hierarchical_label("B", 60, 60, shape="tri_state", uuid=U2)
        self.assertEqual(
            self.node_text(sheet, U2),
            '(hierarchical_label "B"\n\t\t(shape tri_state)\n\t\t(at 60 60 0)\n'
            "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n"
            f'\t\t\t(justify left)\n\t\t)\n\t\t(uuid "{U2}")\n\t)',
        )
        # File order is UUID order; the default UUID is random.
        self.assertCountEqual(sheet.hierarchical_labels, (default, label))

    def test_new_nodes_go_where_kicad_saves_them(self) -> None:
        sheet = self.fixture()
        sheet.add_junction(1.27, 1.27, uuid=U1)
        sheet.add_wire((1.27, 1.27), (2.54, 1.27), uuid=U2)
        sheet.add_global_label("X", 1.27, 1.27, uuid=U3)
        sheet.add_label("Y", 1.27, 1.27, uuid="00000000-0000-4000-8000-000000000000")
        ranks = {
            "junction": 3,
            "no_connect": 4,
            "bus_entry": 5,
            "wire": 6,
            "bus": 6,
            "label": 9,
            "global_label": 10,
        }
        keyed = [
            (ranks[n.head], uuidlib.UUID(_uuid_of(n)).bytes)
            for n in _top(sheet)
            if n.head in ranks
        ]
        self.assertEqual(keyed, sorted(keyed))
        # The first label in the file is the new one (its UUID sorts first).
        self.assertEqual(sheet.labels[0].text, "Y")

    def test_empty_sheet_items_go_after_the_symbol_cache(self) -> None:
        sheet = self.empty()
        sheet.add_no_connect(1, 1, uuid=U1)
        heads = [n.head for n in _top(sheet)]
        self.assertEqual(heads.index("no_connect"), heads.index("lib_symbols") + 1)

    def test_add_changes_only_the_new_node(self) -> None:
        sheet = self.fixture()
        before = sheet.to_bytes().decode()
        sheet.add_label("Z", 1.27, 2.54, uuid=U1)
        after = sheet.to_bytes().decode()
        (node,) = (n for n in _top(sheet) if _uuid_of(n) == U1)
        start = after.rfind("\n", 0, node.span.start)
        self.assertEqual(after[:start] + after[node.span.end :], before)

    def test_coordinates_round_to_schematic_units(self) -> None:
        sheet = self.empty()
        junction = sheet.add_junction(1.00004, -2.00006)
        self.assertEqual((junction.x, junction.y), (1.0, -2.0001))
        self.assertIn("(at 1 -2.0001)", self.node_text(sheet, junction.uuid))


class UuidTests(Case):
    def test_random_uuid_by_default(self) -> None:
        sheet = self.empty()
        first = sheet.add_junction(1, 1)
        second = sheet.add_junction(2, 2)
        self.assertNotEqual(first.uuid, second.uuid)
        self.assertEqual(str(uuidlib.UUID(first.uuid)), first.uuid)

    def test_given_uuid_is_normalized(self) -> None:
        sheet = self.empty()
        junction = sheet.add_junction(1, 1, uuid=U1.upper())
        self.assertEqual(junction.uuid, U1)

    def test_duplicate_uuid_raises_and_changes_nothing(self) -> None:
        sheet = self.fixture()
        before = sheet.to_bytes()
        existing = [
            sheet.wires[0].uuid,
            sheet.symbols[0].uuid,
            sheet.labels[0].uuid.upper(),
        ]
        for value in existing:
            with self.assertRaises(DuplicateUuidError):
                sheet.add_junction(1, 1, uuid=value)
        self.assertEqual(sheet.to_bytes(), before)
        self.assertFalse(sheet.is_modified)

    def test_invalid_uuid_raises(self) -> None:
        sheet = self.empty()
        with self.assertRaises(ValueError):
            sheet.add_junction(1, 1, uuid="not-a-uuid")


class InputTests(Case):
    def test_bad_inputs_raise_before_any_change(self) -> None:
        sheet = self.empty()
        before = sheet.to_bytes()
        bad = [
            (ValueError, lambda: sheet.add_label("A", 1, 1, rotation=45)),
            (ValueError, lambda: sheet.add_label("", 1, 1)),
            (ValueError, lambda: sheet.add_label("A\nB", 1, 1)),
            (ValueError, lambda: sheet.add_global_label("A", 1, 1, shape="dot")),
            (TypeError, lambda: sheet.add_junction(True, 1)),
            (ValueError, lambda: sheet.add_junction(float("nan"), 1)),
            (ValueError, lambda: sheet.add_wire((1, 1), (1, 1))),
        ]
        for error, call in bad:
            with self.assertRaises(error):
                call()
        self.assertEqual(sheet.to_bytes(), before)
        self.assertFalse(sheet.is_modified)

    def test_read_only_format_is_refused(self) -> None:
        path = self.root / "old.kicad_sch"
        path.write_text(
            '(kicad_sch (version 20230121) (generator "eeschema")\n'
            '  (uuid "00000000-0000-0000-0000-000000000000") (lib_symbols))\n',
            encoding="utf-8",
        )
        sheet = SheetFile.load(path)
        with self.assertRaises(UnsupportedSchematicOperationError):
            sheet.add_junction(1, 1)


class RemoveAndMoveTests(Case):
    def test_remove_deletes_only_the_node_and_stales_the_handle(self) -> None:
        sheet = self.fixture()
        original = sheet.to_bytes().decode()
        junction = sheet.junctions[0]
        (node,) = (n for n in _top(sheet) if _uuid_of(n) == junction.uuid)
        start = original.rfind("\n", 0, node.span.start)
        junction.remove()
        self.assertEqual(
            sheet.to_bytes().decode(), original[:start] + original[node.span.end :]
        )
        self.assertNotIn(junction, sheet.junctions)
        self.assertTrue(sheet.is_modified)
        with self.assertRaises(UnsupportedSchematicOperationError):
            junction.remove()

    def test_remove_each_kind(self) -> None:
        sheet = self.fixture()
        counts = (len(sheet.wires), len(sheet.labels), len(sheet.global_labels))
        sheet.wires[0].remove()
        sheet.labels[0].remove()
        sheet.global_labels[0].remove()
        sheet.no_connects[0].remove()
        self.assertEqual(
            (len(sheet.wires), len(sheet.labels), len(sheet.global_labels)),
            (counts[0] - 1, counts[1] - 1, counts[2] - 1),
        )
        added = sheet.add_hierarchical_label("H", 1, 1)
        added.remove()
        self.assertEqual(sheet.hierarchical_labels, ())

    def test_move_wire_end_changes_one_point(self) -> None:
        sheet = self.empty()
        wire = sheet.add_wire((10, 10), (20, 10), uuid=U1)
        sheet.save()
        before = sheet.to_bytes().decode()
        wire.move_end("end", 20, 20.32)
        self.assertEqual(wire.points, ((10.0, 10.0), (20.0, 20.32)))
        self.assertEqual(
            sheet.to_bytes().decode(),
            before.replace("(xy 20 10)", "(xy 20 20.32)"),
        )
        self.assertEqual([h.item for h in sheet.items_at(20, 20.32)], [wire])
        wire.move_end("start", 0, 10)
        self.assertEqual(wire.points[0], (0.0, 10.0))

    def test_move_to_the_same_place_is_a_no_op(self) -> None:
        sheet = self.fixture()
        wire = sheet.wires[0]
        wire.move_end("start", *wire.points[0])
        label = sheet.labels[0]
        label.move(label.x, label.y)
        self.assertFalse(sheet.is_modified)

    def test_move_end_refuses_zero_length_and_bad_end(self) -> None:
        sheet = self.empty()
        wire = sheet.add_wire((10, 10), (20, 10))
        with self.assertRaises(ValueError):
            wire.move_end("end", 10, 10)
        with self.assertRaises(ValueError):
            wire.move_end("middle", 1, 1)  # type: ignore[arg-type]

    def test_move_label_moves_its_fields(self) -> None:
        sheet = self.empty()
        label = sheet.add_global_label("G", 50, 50, uuid=U1)
        label.move(52.54, 49)
        self.assertEqual((label.x, label.y), (52.54, 49.0))
        text = self.node_text(sheet, U1)
        self.assertIn("(at 52.54 49 0)", text)
        self.assertEqual(text.count("(at 52.54 49 0)"), 2)
        local = sheet.add_label("L", 1, 1, rotation=90)
        local.move(2, 3)
        self.assertIn("(at 2 3 90)", self.node_text(sheet, local.uuid))

    def test_handles_survive_other_edits_and_go_stale_on_revert(self) -> None:
        sheet = self.fixture()
        wire = sheet.wires[3]
        label = sheet.labels[2]
        sheet.add_junction(1.27, 1.27)
        sheet.symbol("R3").set_attribute("Value", "4k7")
        sheet.wires[0].remove()
        label.move(label.x + 2.54, label.y)
        self.assertIn(wire, sheet.wires)
        self.assertIs(sheet.labels[2], label)
        sheet.revert()
        self.assertFalse(sheet.is_modified)
        with self.assertRaises(UnsupportedSchematicOperationError):
            wire.remove()
        with self.assertRaises(UnsupportedSchematicOperationError):
            label.move(0, 0)

    def test_save_writes_and_reload_reads_the_edits(self) -> None:
        sheet = self.empty()
        sheet.add_wire((0, 0), (2.54, 0), uuid=U1)
        sheet.add_label("N", 0, 0, uuid=U2)
        sheet.save()
        again = SheetFile.load(sheet.path)
        self.assertEqual([w.uuid for w in again.wires], [U1])
        self.assertEqual([lab.text for lab in again.labels], ["N"])


if __name__ == "__main__":
    unittest.main()
