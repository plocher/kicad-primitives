"""Public edit contracts: required deltas, no implicit writes, current spans."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.symbols import (
    AmbiguousAttributeError,
    AmbiguousPinError,
    AmbiguousSymbolError,
    SymbolLibrary,
    UnsupportedOperationError,
)


class AttributeEditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "Example.kicad_sym"

    def test_exact_delta_crlf_unicode_and_successive_edits(self) -> None:
        original = (
            "(kicad_symbol_lib (version 20251024)\r\n"
            '  (future_node "(opaque)" 001.00)\r\n'
            '  (symbol "Café"\r\n'
            '    (property "Description" "old")\r\n'
            '    (property private "Note" "untouched" (at 1.00 -0 90) (hide yes))\r\n'
            '    (property "Quoted" "a \\"quote\\" and \\\\slash")\r\n'
            "  ))\r\n"
        ).encode()
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        snapshot = library.symbol("Café")
        value = 'Résumé "quoted" \\ path\nnext\tline'
        library.symbol("Café").set_attribute("Description", value)
        expected = original.replace(
            b'"old"', '"Résumé \\"quoted\\" \\\\ path\\nnext\\tline"'.encode(), 1
        )
        self.assertEqual(library.to_bytes(), expected)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertIs(snapshot, library.symbol("Café"))
        self.assertEqual(snapshot.attribute("Description").value, value)
        self.assertEqual(library.symbol("Café").attribute("Description").value, value)
        library.symbol("Café").set_attribute("Note", "new")
        expected = expected.replace(b'"untouched"', b'"new"', 1)
        self.assertEqual(library.to_bytes(), expected)
        self.assertTrue(library.symbol("Café").attribute("Note").is_private)
        library.save()
        self.assertEqual(self.path.read_bytes(), expected)
        library.symbol("Café").set_attribute("Note", "third")
        library.save()
        self.assertEqual(
            self.path.read_bytes(), expected.replace(b'"new"', b'"third"', 1)
        )
        self.assertEqual(
            SymbolLibrary.load(self.path).symbol("Café").attribute("Note").value,
            "third",
        )

    def test_equal_value_is_a_lexical_no_op_and_save_keeps_the_bytes(self) -> None:
        original = b'(kicad_symbol_lib (version 20251024) (symbol "A" (property "Note" "a\\q")))'
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("A").set_attribute("Note", "aq")
        self.assertFalse(library.is_modified)
        library.save()
        self.assertEqual(library.to_bytes(), original)
        self.assertEqual(self.path.read_bytes(), original)

    def test_declared_child_upsert_never_changes_parent(self) -> None:
        original = b"""(kicad_symbol_lib (version 20251024)
          (symbol "Child" (extends "Root") (property "Note" "child"))
          (symbol "Root" (property "Description" "parent") (property "Note" "base")))"""
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Child").set_attribute("Description", "local description")
        self.assertEqual(
            library.symbol("Root").attribute("Description").value, "parent"
        )
        self.assertEqual(
            library.symbol("Child").attribute("Description").value, "local description"
        )
        after_insert = library.to_bytes()
        library.symbol("Child").set_attribute("Note", "local")
        self.assertEqual(
            library.to_bytes(), after_insert.replace(b'"child"', b'"local"', 1)
        )
        self.assertEqual(library.symbol("Root").attribute("Note").value, "base")
        self.assertEqual(
            library.resolve("Child").attribute("Note").origin_symbol, "Child"
        )

    def test_bad_selection_leaves_memory_and_disk_unchanged(self) -> None:
        for nodes, symbol, key, error in (
            (
                '(symbol "A" (property "Note" "one") (property "Note" "two"))',
                "A",
                "Note",
                AmbiguousAttributeError,
            ),
            (
                '(symbol "A" (property "Reference" "U") (property "reference" "J"))',
                "A",
                "Reference",
                AmbiguousAttributeError,
            ),
            ('(symbol "A") (symbol "A")', "A", "Note", AmbiguousSymbolError),
            ('(symbol "A")', "Missing", "Note", KeyError),
            ('(symbol "A")', "A", "", ValueError),
        ):
            with self.subTest(nodes=nodes):
                original = f"(kicad_symbol_lib (version 20251024) {nodes})".encode()
                self.path.write_bytes(original)
                library = SymbolLibrary.load(self.path)
                with self.assertRaises(error):
                    library.symbol(symbol).set_attribute(key, "replacement")
                self.assertEqual(library.to_bytes(), original)
                self.assertEqual(self.path.read_bytes(), original)

    def test_invalid_value_fails_before_mutation(self) -> None:
        original = b'(kicad_symbol_lib (version 20251024) (symbol "A" (property "Note" "old")))'
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        for value in ("\x00", "\ud800", 123):
            with (
                self.subTest(value=repr(value)),
                self.assertRaises((ValueError, TypeError)),
            ):
                library.symbol("A").set_attribute("Note", value)  # type: ignore[arg-type]
            self.assertEqual(library.to_bytes(), original)
            self.assertEqual(self.path.read_bytes(), original)


class AttributeInsertDeleteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "Example.kicad_sym"

    def test_add_attribute_exact_delta_and_private(self) -> None:
        original = (
            "(kicad_symbol_lib (version 20251024)\r\n"
            '  (symbol "Café"\r\n'
            '    (property "Description" "old")\r\n'
            '    (symbol "Café_1_1"\r\n'
            "      (pin passive line (at 0 0 0) (length 1)\r\n"
            '        (name "P") (number "1"))\r\n'
            "    )\r\n"
            "  )\r\n"
            ")\r\n"
        ).encode()
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Café").add_attribute("Role", "DEVICE")
        expected = original.replace(
            b'(property "Description" "old")',
            b'(property "Description" "old")\r\n'
            b'    (property "Role" "DEVICE"\r\n'
            b"      (at 0 0 0)\r\n"
            b"      (show_name no)\r\n"
            b"      (do_not_autoplace no)\r\n"
            b"      (effects\r\n"
            b"        (font\r\n"
            b"          (size 1.27 1.27)\r\n"
            b"        )\r\n"
            b"      )\r\n"
            b"    )",
            1,
        )
        self.assertEqual(library.to_bytes(), expected)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(library.symbol("Café").attribute("Role").value, "DEVICE")
        self.assertFalse(library.symbol("Café").attribute("Role").is_private)
        # Bodies and other symbols stay intact.
        self.assertEqual(library.symbol("Café").bodies[0].pins[0].number, "1")
        library.symbol("Café").add_attribute("KLC_S3.3", "reason", private=True)
        self.assertTrue(library.symbol("Café").attribute("KLC_S3.3").is_private)
        self.assertEqual(library.symbol("Café").attribute("KLC_S3.3").value, "reason")
        library.save()
        reopened = SymbolLibrary.load(self.path)
        self.assertEqual(reopened.symbol("Café").attribute("Role").value, "DEVICE")
        self.assertTrue(reopened.symbol("Café").attribute("KLC_S3.3").is_private)

    def test_add_attribute_when_symbol_has_no_attributes(self) -> None:
        original = b'(kicad_symbol_lib (version 20251024) (symbol "A" (extends "B")))'
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("A").add_attribute("Note", "fresh")
        self.assertEqual(library.symbol("A").attribute("Note").value, "fresh")
        self.assertIn(b'(property "Note" "fresh"', library.to_bytes())
        self.assertIn(b'(extends "B")', library.to_bytes())

    def test_delete_attribute_exact_delta_preserves_siblings(self) -> None:
        original = (
            b"(kicad_symbol_lib (version 20251024)\n"
            b'  (symbol "Part"\n'
            b'    (property "Description" "keep")\n'
            b'    (property "Note" "drop")\n'
            b'    (property private "Secret" "stay")\n'
            b'    (symbol "Part_1_1"\n'
            b"      (pin passive line (at 0 0 0) (length 1)\n"
            b'        (name "P") (number "1"))\n'
            b"    )\n"
            b"  )\n"
            b")\n"
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Part").delete_attribute("Note")
        expected = original.replace(b'\n    (property "Note" "drop")', b"", 1)
        self.assertEqual(library.to_bytes(), expected)
        self.assertEqual(self.path.read_bytes(), original)
        props = [p.name for p in library.symbol("Part").attributes]
        self.assertEqual(props, ["Description", "Secret"])
        self.assertEqual(library.symbol("Part").bodies[0].pins[0].name, "P")
        library.symbol("Part").delete_attribute("Secret")
        self.assertEqual(
            [p.name for p in library.symbol("Part").attributes], ["Description"]
        )
        library.save()
        self.assertEqual(
            [p.name for p in SymbolLibrary.load(self.path).symbol("Part").attributes],
            ["Description"],
        )

    def test_child_add_does_not_touch_parent_and_enables_local_override(self) -> None:
        original = b"""(kicad_symbol_lib (version 20251024)
          (symbol "Child" (extends "Root") (property "Note" "child"))
          (symbol "Root" (property "Description" "parent") (property "Note" "base")))"""
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Child").add_attribute("Description", "local")
        self.assertEqual(
            library.symbol("Root").attribute("Description").value, "parent"
        )
        self.assertEqual(
            library.resolve("Child").attribute("Description").origin_symbol, "Child"
        )
        self.assertEqual(
            library.resolve("Child").attribute("Description").value, "local"
        )

    def test_delete_declared_does_not_remove_inherited_effective_value(self) -> None:
        original = b"""(kicad_symbol_lib (version 20251024)
          (symbol "Child" (extends "Root")
            (property "Description" "local") (property "Note" "child"))
          (symbol "Root"
            (property "Description" "parent") (property "Note" "base")
            (symbol "Root_1_1"
              (pin input line (at 0 0 0) (length 1) (name "IN") (number "1")))))"""
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Child").delete_attribute("Description")
        with self.assertRaises(KeyError):
            library.symbol("Child").attribute("Description")
        resolved = library.resolve("Child")
        self.assertEqual(resolved.attribute("Description").value, "parent")
        self.assertEqual(resolved.attribute("Description").origin_symbol, "Root")
        self.assertEqual(
            library.symbol("Root").attribute("Description").value, "parent"
        )

    def test_add_and_delete_bad_selection_leave_memory_and_disk_unchanged(self) -> None:
        cases = (
            (
                '(symbol "A" (property "Note" "one") (property "Note" "two"))',
                "A",
                "Note",
                AmbiguousAttributeError,
                "delete",
            ),
            (
                '(symbol "A" (property "Reference" "U") (property "reference" "J"))',
                "A",
                "Reference",
                AmbiguousAttributeError,
                "add",
            ),
            ('(symbol "A") (symbol "A")', "A", "Note", AmbiguousSymbolError, "add"),
            ('(symbol "A")', "Missing", "Note", KeyError, "add"),
            (
                '(symbol "A" (property "Note" "x"))',
                "A",
                "Note",
                UnsupportedOperationError,
                "add",
            ),
            ('(symbol "A")', "A", "Missing", KeyError, "delete"),
            (
                '(symbol "A" (property "Note" "x"))',
                "A",
                "Missing",
                KeyError,
                "delete",
            ),
        )
        for nodes, symbol, key, error, action in cases:
            with self.subTest(nodes=nodes, action=action):
                original = f"(kicad_symbol_lib (version 20251024) {nodes})".encode()
                self.path.write_bytes(original)
                library = SymbolLibrary.load(self.path)
                with self.assertRaises(error):
                    if action == "add":
                        library.symbol(symbol).add_attribute(key, "replacement")
                    else:
                        library.symbol(symbol).delete_attribute(key)
                self.assertEqual(library.to_bytes(), original)
                self.assertEqual(self.path.read_bytes(), original)

    def test_add_invalid_value_fails_before_mutation(self) -> None:
        original = b'(kicad_symbol_lib (version 20251024) (symbol "A"))'
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        for value in ("\x00", "\ud800", 123):
            with (
                self.subTest(value=repr(value)),
                self.assertRaises((ValueError, TypeError)),
            ):
                library.symbol("A").add_attribute("Note", value)  # type: ignore[arg-type]
            self.assertEqual(library.to_bytes(), original)

    def test_add_delete_reject_readonly_format(self) -> None:
        original = (
            b'(kicad_symbol_lib (version 20231618) (symbol "A" (property "Note" "x")))'
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").add_attribute("Role", "X")
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").delete_attribute("Note")
        self.assertEqual(library.to_bytes(), original)


class PinEditTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "Example.kicad_sym"

    def test_add_pin_exact_delta_and_body_style_identity(self) -> None:
        original = (
            b"(kicad_symbol_lib (version 20251024)\r\n"
            b'  (symbol "Part"\r\n'
            b'    (property "Description" "keep")\r\n'
            b'    (symbol "Part_1_1"\r\n'
            b"      (pin passive line (at 0 0 0) (length 1)\r\n"
            b'        (name "A") (number "1"))\r\n'
            b"    )\r\n"
            b'    (symbol "Part_1_2"\r\n'
            b"      (pin passive line (at 1 1 90) (length 1)\r\n"
            b'        (name "A") (number "1"))\r\n'
            b"    )\r\n"
            b"  )\r\n"
            b")\r\n"
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Part").body(1, 1).add_pin(
            "2", "B", "input", x=5.08, y=0.0, rotation=180.0, length=2.54, shape="line"
        )
        expected = original.replace(
            b'(name "A") (number "1"))\r\n    )\r\n    (symbol "Part_1_2"',
            (
                b'(name "A") (number "1"))\r\n'
                b"      (pin input line\r\n"
                b"        (at 5.08 0 180)\r\n"
                b"        (length 2.54)\r\n"
                b'        (name "B"\r\n'
                b"          (effects\r\n"
                b"            (font\r\n"
                b"              (size 1.27 1.27)\r\n"
                b"            )\r\n"
                b"          )\r\n"
                b"        )\r\n"
                b'        (number "2"\r\n'
                b"          (effects\r\n"
                b"            (font\r\n"
                b"              (size 1.27 1.27)\r\n"
                b"            )\r\n"
                b"          )\r\n"
                b"        )\r\n"
                b"      )\r\n"
                b"    )\r\n"
                b'    (symbol "Part_1_2"'
            ),
            1,
        )
        self.assertEqual(library.to_bytes(), expected)
        self.assertEqual(self.path.read_bytes(), original)
        body11 = next(b for b in library.symbol("Part").bodies if b.body_style == 1)
        body12 = next(b for b in library.symbol("Part").bodies if b.body_style == 2)
        self.assertEqual([p.number for p in body11.pins], ["1", "2"])
        self.assertEqual(body11.pins[1].name, "B")
        self.assertEqual(body11.pins[1].electrical_type, "input")
        self.assertEqual(body11.pins[1].x, 5.08)
        self.assertEqual(body11.pins[1].rotation, 180.0)
        self.assertEqual(body11.pins[1].length, 2.54)
        # Alternate body style untouched.
        self.assertEqual([p.number for p in body12.pins], ["1"])
        self.assertEqual(body12.pins[0].name, "A")
        library.save()
        reopened = SymbolLibrary.load(self.path)
        body = next(b for b in reopened.symbol("Part").bodies if b.body_style == 1)
        self.assertEqual([p.number for p in body.pins], ["1", "2"])

    def test_set_pin_exact_delta_and_lexical_no_op(self) -> None:
        original = (
            b"(kicad_symbol_lib (version 20251024)\n"
            b'  (symbol "Part"\n'
            b'    (symbol "Part_1_1"\n'
            b"      (pin passive line (at 0 0 0) (length 1)\n"
            b'        (name "A") (number "1"))\n'
            b"    )\n"
            b"  )\n"
            b")\n"
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Part").body(1, 1).pin("1").set(
            name="IN", x=2.54, y=-1.27, rotation=90.0, length=2.54
        )
        expected = (
            original.replace(b"(at 0 0 0)", b"(at 2.54 -1.27 90)", 1)
            .replace(b"(length 1)", b"(length 2.54)", 1)
            .replace(b'(name "A")', b'(name "IN")', 1)
        )
        self.assertEqual(library.to_bytes(), expected)
        pin = library.symbol("Part").bodies[0].pins[0]
        self.assertEqual(pin.name, "IN")
        self.assertEqual(
            (pin.x, pin.y, pin.rotation, pin.length), (2.54, -1.27, 90.0, 2.54)
        )
        # Lexical no-op when values already match.
        before = library.to_bytes()
        library.symbol("Part").body(1, 1).pin("1").set(
            name="IN", x=2.54, y=-1.27, rotation=90.0, length=2.54
        )
        self.assertEqual(library.to_bytes(), before)
        library.symbol("Part").body(1, 1).pin("1").set(
            electrical_type="input", shape="inverted", hidden=True
        )
        pin = library.symbol("Part").bodies[0].pins[0]
        self.assertEqual(pin.electrical_type, "input")
        self.assertEqual(pin.shape, "inverted")
        self.assertTrue(pin.hidden)

    def test_delete_pin_preserves_alternate_body_and_siblings(self) -> None:
        original = (
            b"(kicad_symbol_lib (version 20251024)\n"
            b'  (symbol "Part"\n'
            b'    (property "Description" "keep")\n'
            b'    (symbol "Part_1_1"\n'
            b"      (pin passive line (at 0 0 0) (length 1)\n"
            b'        (name "A") (number "1"))\n'
            b"      (pin input line (at 5 0 180) (length 2)\n"
            b'        (name "B") (number "2"))\n'
            b"    )\n"
            b'    (symbol "Part_1_2"\n'
            b"      (pin passive line (at 1 1 90) (length 1)\n"
            b'        (name "A") (number "1"))\n'
            b"    )\n"
            b"  )\n"
            b")\n"
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Part").body(1, 1).pin("1").delete()
        expected = original.replace(
            b"      (pin passive line (at 0 0 0) (length 1)\n"
            b'        (name "A") (number "1"))\n',
            b"",
            1,
        )
        self.assertEqual(library.to_bytes(), expected)
        self.assertEqual(self.path.read_bytes(), original)
        body11 = next(b for b in library.symbol("Part").bodies if b.body_style == 1)
        body12 = next(b for b in library.symbol("Part").bodies if b.body_style == 2)
        self.assertEqual([p.number for p in body11.pins], ["2"])
        self.assertEqual([p.number for p in body12.pins], ["1"])
        self.assertEqual(library.symbol("Part").attribute("Description").value, "keep")

    def test_pin_ops_do_not_touch_parent_or_create_bodies(self) -> None:
        original = b"""(kicad_symbol_lib (version 20251024)
          (symbol "Child" (extends "Root") (property "Note" "child"))
          (symbol "Root" (property "Description" "parent")
            (symbol "Root_1_1"
              (pin input line (at 0 0 0) (length 1) (name "IN") (number "1")))))"""
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        with self.assertRaises(KeyError):
            library.symbol("Child").body(1, 1).add_pin(
                "2", "OUT", "output", x=0.0, y=0.0
            )
        with self.assertRaises(KeyError):
            library.symbol("Root").body(9, 9).pin("1").set(name="X")
        with self.assertRaises(KeyError):
            library.symbol("Root").body(1, 1).pin("99").delete()
        self.assertEqual(library.to_bytes(), original)
        library.symbol("Root").body(1, 1).pin("1").set(name="IN1")
        self.assertEqual(library.symbol("Child").attributes[0].value, "child")
        self.assertEqual(library.resolve("Child").bodies[0].pins[0].name, "IN1")

    def test_pin_ops_bad_selection_leave_memory_and_disk_unchanged(self) -> None:
        cases = (
            (
                (
                    '(symbol "A" (symbol "A_1_1"'
                    ' (pin passive line (at 0 0 0) (length 1) (name "A") (number "1"))'
                    ' (pin input line (at 1 1 0) (length 1) (name "B") (number "1"))))'
                ),
                "A",
                1,
                1,
                "1",
                AmbiguousPinError,
                "set",
            ),
            ('(symbol "A") (symbol "A")', "A", 1, 1, "1", AmbiguousSymbolError, "add"),
            ('(symbol "A")', "Missing", 1, 1, "1", KeyError, "add"),
            (
                (
                    '(symbol "A" (symbol "A_1_1"'
                    ' (pin passive line (at 0 0 0) (length 1) (name "A") (number "1"))))'
                ),
                "A",
                1,
                1,
                "1",
                UnsupportedOperationError,
                "add",
            ),
            (
                (
                    '(symbol "A" (symbol "A_1_1"'
                    ' (pin passive line (at 0 0 0) (length 1) (name "A") (number "1"))))'
                ),
                "A",
                1,
                1,
                "missing",
                KeyError,
                "delete",
            ),
        )
        for nodes, symbol, unit, style, number, error, action in cases:
            with self.subTest(nodes=nodes, action=action):
                original = f"(kicad_symbol_lib (version 20251024) {nodes})".encode()
                self.path.write_bytes(original)
                library = SymbolLibrary.load(self.path)
                with self.assertRaises(error):
                    if action == "add":
                        library.symbol(symbol).body(unit, style).add_pin(
                            number, "X", "passive", x=0.0, y=0.0
                        )
                    elif action == "set":
                        library.symbol(symbol).body(unit, style).pin(number).set(
                            name="Z"
                        )
                    else:
                        library.symbol(symbol).body(unit, style).pin(number).delete()
                self.assertEqual(library.to_bytes(), original)
                self.assertEqual(self.path.read_bytes(), original)

    def test_pin_ops_reject_readonly_format_and_invalid_values(self) -> None:
        original = (
            b'(kicad_symbol_lib (version 20231618) (symbol "A"'
            b' (symbol "A_1_1"'
            b' (pin passive line (at 0 0 0) (length 1) (name "A") (number "1")))))'
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").body(1, 1).add_pin("2", "B", "passive", x=0.0, y=0.0)
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").body(1, 1).pin("1").set(name="Z")
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").body(1, 1).pin("1").delete()
        self.assertEqual(library.to_bytes(), original)

        current = (
            b'(kicad_symbol_lib (version 20251024) (symbol "A"'
            b' (symbol "A_1_1"'
            b' (pin passive line (at 0 0 0) (length 1) (name "A") (number "1")))))'
        )
        self.path.write_bytes(current)
        library = SymbolLibrary.load(self.path)
        with self.assertRaises(ValueError):
            library.symbol("A").body(1, 1).add_pin("", "B", "passive", x=0.0, y=0.0)
        with self.assertRaises(ValueError):
            library.symbol("A").body(1, 1).add_pin("2", "B", "not a type", x=0.0, y=0.0)
        with self.assertRaises(ValueError):
            library.symbol("A").body(1, 1).add_pin(
                "2", "B", "passive", x=float("nan"), y=0.0
            )
        with self.assertRaises((ValueError, TypeError)):
            library.symbol("A").body(1, 1).pin("1").set(name="\x00")
        self.assertEqual(library.to_bytes(), current)


class GraphicsAnchorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "Example.kicad_sym"

    def test_unit0_shared_rectangle_and_text_not_copied_to_other_units(self) -> None:
        original = (
            b"(kicad_symbol_lib (version 20251024)\n"
            b'  (symbol "Part"\n'
            b'    (symbol "Part_1_1"\n'
            b"      (pin passive line (at 0 0 0) (length 1)\n"
            b'        (name "A") (number "1"))\n'
            b"    )\n"
            b"  )\n"
            b")\n"
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("Part").ensure_body(0, 1)
        library.symbol("Part").body(0, 1).add_rectangle(
            start=(-2.54, 2.54), end=(2.54, -2.54)
        )
        library.symbol("Part").body(0, 1).add_text("SHARED", x=0.0, y=3.0)
        # Pin placement stays on the unit body (not copied into unit 0).
        library.symbol("Part").body(1, 1).add_pin(
            "2", "B", "input", x=5.08, y=0.0, rotation=180.0
        )
        part = library.symbol("Part")
        unit0 = part.body(0, 1)
        unit1 = part.body(1, 1)
        self.assertEqual(len(unit0.rectangles), 1)
        self.assertEqual(unit0.rectangles[0].start_x, -2.54)
        self.assertEqual(unit0.texts[0].text, "SHARED")
        self.assertEqual(unit0.pins, ())
        self.assertEqual([p.number for p in unit1.pins], ["1", "2"])
        self.assertEqual(unit1.rectangles, ())
        self.assertEqual(unit1.texts, ())
        # Shared label lives only on the unit-0 body source span.
        rendered = library.to_bytes()
        self.assertIn(b'(text "SHARED"', rendered)
        self.assertEqual(rendered.count(b"SHARED"), 1)
        library.symbol("Part").ensure_body(0, 1)  # no-op
        self.assertEqual(len(library.symbol("Part").bodies), 2)

    def test_ensure_body_and_graphics_reject_readonly(self) -> None:
        original = (
            b'(kicad_symbol_lib (version 20231618) (symbol "A" (symbol "A_1_1")))'
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").ensure_body(0, 1)
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").body(1, 1).add_rectangle(
                start=(0.0, 0.0), end=(1.0, 1.0)
            )
        with self.assertRaises(UnsupportedOperationError):
            library.symbol("A").body(1, 1).add_text("X", x=0.0, y=0.0)
        self.assertEqual(library.to_bytes(), original)

    def test_export_svgs_uses_in_memory_bytes_and_cli(self) -> None:
        from unittest.mock import patch

        from kicad_primitives.symbols import KicadCliNotFoundError

        original = (
            b'(kicad_symbol_lib (version 20251024) (symbol "A"'
            b' (symbol "A_1_1"'
            b" (pin passive line (at 0 0 0) (length 1)"
            b' (name "A") (number "1")))))'
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.symbol("A").ensure_body(0, 1)
        library.symbol("A").body(0, 1).add_rectangle(start=(0.0, 1.0), end=(1.0, 0.0))
        out = Path(self.temp.name) / "svg-out"
        fake_cli = Path(self.temp.name) / "fake-kicad-cli"
        fake_cli.write_text("#!/bin/sh\nexit 0\n")
        fake_cli.chmod(0o755)

        def fake_run(command, check, capture_output, text, timeout):  # type: ignore[no-untyped-def]
            self.assertEqual(command[0], str(fake_cli.resolve()))
            self.assertEqual(command[1:4], ["sym", "export", "svg"])
            # Temp library must include the unit-0 rectangle from memory.
            lib = Path(command[-1])
            self.assertTrue(lib.is_file())
            self.assertIn(b"(rectangle", lib.read_bytes())
            self.assertIn(b"A_0_1", lib.read_bytes())
            out.mkdir(parents=True, exist_ok=True)
            (out / "A_unit1.svg").write_text("<svg/>")
            return type("R", (), {"returncode": 0})()

        with patch("kicad_primitives.symbols.subprocess.run", side_effect=fake_run):
            result = library.export_svgs(out, kicad_cli=fake_cli)
        self.assertEqual(result, out)
        self.assertTrue((out / "A_unit1.svg").is_file())

        with self.assertRaises(KicadCliNotFoundError):
            library.export_svgs(out / "missing", kicad_cli=out / "no-such-cli")


class SymbolLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "Example.kicad_sym"

    def test_create_rename_copy_delete_same_library(self) -> None:
        original = (
            b"(kicad_symbol_lib (version 20251024)\n"
            b'  (symbol "Root"\n'
            b'    (property "Description" "base")\n'
            b'    (symbol "Root_0_1"\n'
            b"      (rectangle (start -1 1) (end 1 -1))\n"
            b"    )\n"
            b'    (symbol "Root_1_1"\n'
            b"      (pin passive line (at 0 0 0) (length 1)\n"
            b'        (name "A") (number "1"))\n'
            b"    )\n"
            b"  )\n"
            b'  (symbol "Child" (extends "Root") (property "Note" "c"))\n'
            b")\n"
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        library.create_symbol("Empty")
        library.create_symbol("Derived", extends="Root")
        self.assertIsNone(library.symbol("Empty").extends)
        self.assertEqual(library.symbol("Derived").extends, "Root")

        library.copy_symbol("Root", "RootCopy")
        copy = library.symbol("RootCopy")
        self.assertEqual(copy.attribute("Description").value, "base")
        self.assertEqual(
            [(b.unit, b.body_style, b.name) for b in copy.bodies],
            [(0, 1, "RootCopy_0_1"), (1, 1, "RootCopy_1_1")],
        )
        self.assertEqual(library.symbol("Root").bodies[1].pins[0].number, "1")

        library.rename_symbol("Root", "Base")
        self.assertEqual(library.symbol("Child").extends, "Base")
        self.assertEqual(library.symbol("Derived").extends, "Base")
        base = library.symbol("Base")
        self.assertEqual(base.bodies[0].name, "Base_0_1")
        self.assertEqual(base.bodies[1].name, "Base_1_1")
        with self.assertRaises(KeyError):
            library.symbol("Root")

        with self.assertRaises(UnsupportedOperationError):
            library.delete_symbol("Base")  # still extended
        library.delete_symbol("Child")
        library.delete_symbol("Derived")
        library.delete_symbol("Empty")
        library.delete_symbol("RootCopy")
        library.delete_symbol("Base")
        self.assertEqual(library.symbols, ())
        self.assertEqual(self.path.read_bytes(), original)  # no save yet
        library.save()
        self.assertEqual(
            [s.name for s in SymbolLibrary.load(self.path).symbols],
            [],
        )

    def test_lifecycle_failures_leave_memory_and_disk_unchanged(self) -> None:
        original = (
            b"(kicad_symbol_lib (version 20251024)"
            b' (symbol "A" (symbol "A_1_1"))'
            b' (symbol "B" (extends "A")))'
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        cases = (
            lambda: library.create_symbol("A"),
            lambda: library.rename_symbol("A", "B"),
            lambda: library.copy_symbol("A", "B"),
            lambda: library.delete_symbol("A"),
            lambda: library.copy_symbol_from(library, "A", "A"),
            lambda: library.create_symbol("X", extends="Missing"),
        )
        for action in cases:
            with self.subTest(action=action):
                with self.assertRaises((UnsupportedOperationError, KeyError)):
                    action()
                self.assertEqual(library.to_bytes(), original)
                self.assertEqual(self.path.read_bytes(), original)

    def test_copy_symbol_from_cross_library(self) -> None:
        source_path = Path(self.temp.name) / "Source.kicad_sym"
        dest_path = Path(self.temp.name) / "Dest.kicad_sym"
        source_original = (
            b"(kicad_symbol_lib (version 20251024)\n"
            b'  (symbol "Root"\n'
            b'    (property "Description" "base")\n'
            b'    (symbol "Root_0_1"\n'
            b"      (rectangle (start -1 1) (end 1 -1))\n"
            b"    )\n"
            b'    (symbol "Root_1_1"\n'
            b"      (pin passive line (at 0 0 0) (length 1)\n"
            b'        (name "A") (number "1"))\n'
            b"    )\n"
            b"  )\n"
            b'  (symbol "Child" (extends "Root") (property "Note" "c"))\n'
            b")\n"
        )
        source_path.write_bytes(source_original)
        dest_original = (
            b"(kicad_symbol_lib (version 20251024)\n"
            b'  (symbol "Keep" (property "Description" "stay"))\n'
            b")\n"
        )
        dest_path.write_bytes(dest_original)
        source = SymbolLibrary.load(source_path)
        dest = SymbolLibrary.load(dest_path)

        dest.copy_symbol_from(source, "Root", "ImportedRoot")
        copied = dest.symbol("ImportedRoot")
        self.assertEqual(copied.attribute("Description").value, "base")
        self.assertEqual(
            [(b.unit, b.body_style, b.name) for b in copied.bodies],
            [(0, 1, "ImportedRoot_0_1"), (1, 1, "ImportedRoot_1_1")],
        )
        self.assertEqual(dest.symbol("Keep").attribute("Description").value, "stay")
        self.assertEqual([s.name for s in source.symbols], ["Root", "Child"])

        with self.assertRaises(UnsupportedOperationError):
            dest.copy_symbol_from(source, "Child", "Child")

        # Parent must exist under the extends name the child still carries.
        dest.copy_symbol_from(source, "Root", "Root")
        dest.copy_symbol_from(source, "Child", "Child")
        self.assertEqual(dest.symbol("Child").extends, "Root")
        self.assertEqual(dest.symbol("Child").attribute("Note").value, "c")

        with self.assertRaises(UnsupportedOperationError):
            dest.copy_symbol_from(source, "Root", "Root")
        self.assertEqual(source_path.read_bytes(), source_original)
        self.assertEqual(dest_path.read_bytes(), dest_original)
        dest.save()
        reopened = SymbolLibrary.load(dest_path)
        # New symbols go where KiCad's save puts them: depth, then name.
        self.assertEqual(
            [s.name for s in reopened.symbols],
            ["ImportedRoot", "Keep", "Root", "Child"],
        )

    def test_copy_symbol_from_via_the_root_model(self) -> None:
        from kicad_primitives.kicad import KiCad

        config_home = Path(self.temp.name) / "cfg"
        libs = Path(self.temp.name) / "libs"
        config_home.mkdir()
        libs.mkdir()
        source_path = libs / "Source.kicad_sym"
        dest_path = libs / "Dest.kicad_sym"
        source_path.write_bytes(
            b'(kicad_symbol_lib (version 20251024) (symbol "Part"'
            b' (property "Description" "from-table")'
            b' (symbol "Part_1_1")))'
        )
        dest_path.write_bytes(
            b'(kicad_symbol_lib (version 20251024) (symbol "Keep"'
            b' (property "Description" "dest")))'
        )
        (config_home / "sym-lib-table").write_text(
            "(sym_lib_table\n"
            f'  (lib (name "Src") (type "KiCad") (uri "{source_path}")'
            ' (options "") (descr ""))\n'
            f'  (lib (name "Dst") (type "KiCad") (uri "{dest_path}")'
            ' (options "") (descr ""))\n'
            ")\n",
            encoding="utf-8",
        )
        libraries = KiCad.load(config_home).symbol_libraries
        source = libraries["Src"]
        dest = libraries["Dst"]
        dest.copy_symbol_from(source, "Part", "Imported")
        self.assertEqual(
            dest.symbol("Imported").attribute("Description").value, "from-table"
        )
        self.assertEqual(dest.symbol("Keep").attribute("Description").value, "dest")
        self.assertEqual([s.name for s in source.symbols], ["Part"])

    def test_lifecycle_rejects_readonly_format(self) -> None:
        original = (
            b'(kicad_symbol_lib (version 20231618) (symbol "A" (symbol "A_1_1")))'
        )
        self.path.write_bytes(original)
        library = SymbolLibrary.load(self.path)
        with self.assertRaises(UnsupportedOperationError):
            library.create_symbol("B")
        with self.assertRaises(UnsupportedOperationError):
            library.rename_symbol("A", "B")
        with self.assertRaises(UnsupportedOperationError):
            library.copy_symbol("A", "B")
        with self.assertRaises(UnsupportedOperationError):
            library.delete_symbol("A")
        self.assertEqual(library.to_bytes(), original)


class KiCadOrderAndFormTests(unittest.TestCase):
    """Created nodes are KiCad 10's form, at the place KiCad's save puts them (#85)."""

    def setUp(self) -> None:
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "Example.kicad_sym"
        self.path.write_bytes(
            b"(kicad_symbol_lib\n"
            b"\t(version 20251024)\n"
            b'\t(symbol "B"\n'
            b'\t\t(property "Reference" "U")\n'
            b'\t\t(property "Value" "B")\n'
            b'\t\t(symbol "B_1_1"\n'
            b"\t\t\t(rectangle (start 0 0) (end 1 1))\n"
            b'\t\t\t(pin input line (at 0 0 0) (length 1) (name "A") (number "5"))\n'
            b"\t\t)\n"
            b"\t)\n"
            b'\t(symbol "D"\n'
            b"\t)\n"
            b")\n"
        )

    def test_create_symbol_writes_mandatory_fields_in_sorted_place(self) -> None:
        library = SymbolLibrary.load(self.path)
        library.create_symbol("C")
        library.create_symbol("A_Child", extends="B")
        self.assertEqual([s.name for s in library.symbols], ["B", "C", "D", "A_Child"])
        names = [a.name for a in library.symbol("C").attributes]
        self.assertEqual(
            names, ["Reference", "Value", "Footprint", "Datasheet", "Description"]
        )
        # An empty mandatory field in a derived symbol inherits, as in KiCad.
        resolved = library.resolve("A_Child")
        self.assertEqual(resolved.attribute("Reference").value, "U")
        self.assertEqual(resolved.attribute("Reference").origin_symbol, "B")

    def test_rename_moves_only_the_renamed_symbol(self) -> None:
        library = SymbolLibrary.load(self.path)
        before = library.to_bytes()
        library.rename_symbol("B", "E")
        self.assertEqual([s.name for s in library.symbols], ["D", "E"])
        library.rename_symbol("E", "F")  # already in place: only the names change
        self.assertEqual([s.name for s in library.symbols], ["D", "F"])
        self.assertEqual(len(library.to_bytes()), len(before))

    def test_new_body_items_go_to_kicad_order_and_handles_stay_mapped(self) -> None:
        library = SymbolLibrary.load(self.path)
        body = library.symbol("B").body(1, 1)
        old = body.rectangles[0]
        new = body.add_rectangle(start=(-2, 0), end=(-1, 1))
        self.assertIs(body.rectangles[0], new)
        self.assertIs(body.rectangles[1], old)
        self.assertEqual((old.start_x, new.start_x), (0, -2))
        body.add_text("T", x=0, y=0)
        body.add_pin("2", "P", "passive", x=9, y=0)
        source = library.to_bytes()
        order = [
            source.index(token)
            for token in (
                b"(start -2",
                b"(start 0",
                b'(text "T"',
                b'(number "2"',
                b'"5")',
            )
        ]
        self.assertEqual(order, sorted(order))
