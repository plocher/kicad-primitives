"""KiCad's save-order rules for new nodes (#85)."""

import unittest

from kicad_primitives._kicad_order import (
    BODY_GROUPS,
    SHEET_ITEM_RANKS,
    body_item_cmp,
    insert_after,
    kiid_key,
    sheet_item_cmp,
    str_num_cmp,
    symbol_cmp,
)
from kicad_primitives._schematic_items import format_iu


class StrNumCmpTest(unittest.TestCase):
    def test_digit_runs_compare_as_numbers(self) -> None:
        self.assertLess(str_num_cmp("2", "10"), 0)
        self.assertLess(str_num_cmp("A2", "A10"), 0)
        self.assertGreater(str_num_cmp("B1", "A9"), 0)

    def test_equal_and_prefix(self) -> None:
        self.assertEqual(str_num_cmp("12", "12"), 0)
        self.assertLess(str_num_cmp("A", "AB"), 0)
        self.assertGreater(str_num_cmp("AB", "A"), 0)

    def test_case_sensitive(self) -> None:
        self.assertLess(str_num_cmp("B", "a"), 0)


class OrderTest(unittest.TestCase):
    def test_symbols_sort_by_depth_then_code_point_name(self) -> None:
        self.assertLess(symbol_cmp((0, "IRJ-Signal"), (0, "IRJ_Copy")), 0)
        self.assertLess(symbol_cmp((0, "Z"), (1, "A")), 0)

    def test_body_items_sort_by_group(self) -> None:
        shape = (BODY_GROUPS["rectangle"], "", 9.0, 0.0)
        text = (BODY_GROUPS["text"], "", 0.0, 0.0)
        pin = (BODY_GROUPS["pin"], "1", -9.0, 0.0)
        self.assertLess(body_item_cmp(shape, text), 0)
        self.assertLess(body_item_cmp(text, pin), 0)

    def test_pins_sort_by_number_before_position(self) -> None:
        group = BODY_GROUPS["pin"]
        self.assertLess(
            body_item_cmp((group, "2", 9.0, 0.0), (group, "10", 0.0, 0.0)), 0
        )

    def test_shapes_sort_by_x_then_negated_file_y(self) -> None:
        group = BODY_GROUPS["rectangle"]
        self.assertLess(body_item_cmp((group, "", -1.0, 0.0), (group, "", 0.0, 0.0)), 0)
        self.assertLess(body_item_cmp((group, "", 0.0, 1.0), (group, "", 0.0, -1.0)), 0)

    def test_insert_after_equals_and_before_all(self) -> None:
        def cmp(a: int, b: int) -> int:
            return a - b

        self.assertEqual(insert_after([1, 3, 3, 5], 3, cmp), 2)
        self.assertIsNone(insert_after([1, 3], 0, cmp))
        self.assertEqual(insert_after([1, 3], 9, cmp), 1)


class SheetItemOrderTest(unittest.TestCase):
    def test_type_order_follows_kicad_t(self) -> None:
        heads = ["junction", "no_connect", "bus_entry", "wire", "label"]
        heads += ["global_label", "hierarchical_label", "symbol", "sheet"]
        ranks = [SHEET_ITEM_RANKS[h] for h in heads]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(SHEET_ITEM_RANKS["wire"], SHEET_ITEM_RANKS["bus"])

    def test_kiids_compare_as_uuid_bytes(self) -> None:
        low = kiid_key("0FFFFFFF-0000-0000-0000-000000000000")
        high = kiid_key("10000000-0000-0000-0000-000000000000")
        self.assertLess(low, high)
        wire = SHEET_ITEM_RANKS["wire"]
        label = SHEET_ITEM_RANKS["label"]
        self.assertLess(sheet_item_cmp((wire, high), (label, low)), 0)
        self.assertLess(sheet_item_cmp((wire, low), (wire, high)), 0)

    def test_format_iu_is_kicads_millimetre_text(self) -> None:
        self.assertEqual(format_iu(0), "0")
        self.assertEqual(format_iu(254000), "25.4")
        self.assertEqual(format_iu(-12700), "-1.27")
        self.assertEqual(format_iu(5), "0.0005")
        self.assertEqual(format_iu(-100000), "-10")


if __name__ == "__main__":
    unittest.main()
