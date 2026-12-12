"""The canonical-token gate's comparison logic, without KiCad (#85)."""

import unittest

from tests.kicad_tokens import (
    AllowEntry,
    Difference,
    compare,
    judge,
)


class CompareTest(unittest.TestCase):
    def test_layout_only_change_has_no_difference(self) -> None:
        self.assertEqual(compare("(a (b 1))", "(a\n\t(b 1)\n)\n"), ())

    def test_comments_do_not_count(self) -> None:
        self.assertEqual(compare('(a (b "x y") ; note\n c)', '(a (b "x y") c)'), ())

    def test_quoting_counts(self) -> None:
        (diff,) = compare("(a (b x))", '(a (b "x"))')
        self.assertEqual(diff, Difference(("a", "b"), ("x",), ('"x"',)))

    def test_changed_value_reports_both_sides_and_path(self) -> None:
        (diff,) = compare("(a (b 1) (c 2))", "(a (b 1) (c 3))")
        self.assertEqual(diff, Difference(("a", "c"), ("2",), ("3",)))

    def test_missing_node_reports_the_kicad_tokens(self) -> None:
        (diff,) = compare("(a (b 1))", "(a (b 1) (c yes))")
        self.assertEqual(diff.package, ())
        self.assertEqual(diff.kicad, ("(", "c", "yes", ")"))
        self.assertEqual(diff.path, ("a",))

    def test_extra_node_reports_the_package_tokens(self) -> None:
        (diff,) = compare("(a (b 1) (c no))", "(a (b 1))")
        self.assertEqual(diff.package, ("(", "c", "no", ")"))
        self.assertEqual(diff.kicad, ())


class JudgeTest(unittest.TestCase):
    entry = AllowEntry(
        name="generator",
        reason="the package writes its own generator name",
        path=("kicad_symbol_lib", "generator"),
        package=('"kicad_primitives"',),
        kicad=('"kicad_symbol_editor"',),
    )

    def test_no_difference_passes(self) -> None:
        result = judge((), (self.entry,))
        self.assertTrue(result.passed)
        self.assertEqual(result.allowed, ())

    def test_matching_entry_allows_and_reports_the_difference(self) -> None:
        diff = Difference(
            ("kicad_symbol_lib", "generator"),
            ('"kicad_primitives"',),
            ('"kicad_symbol_editor"',),
        )
        result = judge((diff,), (self.entry,))
        self.assertTrue(result.passed)
        self.assertEqual(result.allowed, ((diff, self.entry),))
        self.assertEqual(result.failures, ())

    def test_entry_does_not_match_another_path(self) -> None:
        diff = Difference(
            ("kicad_sch", "generator"),
            ('"kicad_primitives"',),
            ('"kicad_symbol_editor"',),
        )
        result = judge((diff,), (self.entry,))
        self.assertFalse(result.passed)
        self.assertEqual(result.failures, (diff,))

    def test_entry_does_not_match_other_tokens(self) -> None:
        diff = Difference(
            ("kicad_symbol_lib", "generator"), ('"other"',), ('"kicad_symbol_editor"',)
        )
        self.assertFalse(judge((diff,), (self.entry,)).passed)

    def test_entry_needs_a_reason(self) -> None:
        with self.assertRaises(ValueError):
            AllowEntry("x", " ", ("a",), ("1",), ("2",))

    def test_entry_needs_a_matcher(self) -> None:
        with self.assertRaises(ValueError):
            AllowEntry("x", "reason", (), (), ())


if __name__ == "__main__":
    unittest.main()
