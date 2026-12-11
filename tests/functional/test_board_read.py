"""Level-0 board read and persistence contracts (#34, ADR 0010 D3).

The jBOM PCB reader tests (``jBOM/tests/unit/test_pcb_reader.py``) moved here
with the behavior; each lifted case names its donor test.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kicad_primitives.pcbs import (
    Board,
    InvalidBoardError,
    TitleBlock,
    UnsupportedOperationError,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "pcbs" / "minimal"
BOARD = FIXTURE / "minimal.kicad_pcb"


def _board_text(*children: str, version: str = "20260206") -> str:
    """A minimal board with *children* after the header."""
    return (
        f'(kicad_pcb (version {version}) (generator "pcbnew") (generator_version "10.0")\n'
        + "\n".join(children)
        + "\n)\n"
    )


def _footprint(*extra: str, name: str = "Resistor_SMD:R_0805_2012Metric") -> str:
    """A footprint node like jBOM's ``_footprint_node`` test helper."""
    return (
        f'(footprint "{name}" (layer "F.Cu") (at 10 20 90)'
        ' (property "Reference" "R1") (property "Value" "10K") ' + " ".join(extra) + ")"
    )


class BoardFromText(unittest.TestCase):
    """Helpers that write a board text to a temporary file and load it."""

    def load_text(self, text: str) -> Board:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "t.kicad_pcb"
        path.write_text(text, encoding="utf-8")
        return Board.load(path)


class BoardFixtureReadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.board = Board.load(BOARD)

    def test_header_facts(self) -> None:
        self.assertEqual(self.board.path, BOARD.absolute())
        self.assertEqual(self.board.version, 20260206)
        self.assertEqual(self.board.generator, "pcbnew")
        self.assertEqual(self.board.generator_version, "10.0")

    def test_title_block(self) -> None:
        self.assertEqual(
            self.board.title_block,
            TitleBlock(
                title="Minimal board",
                revision="A",
                date="2026-12-11",
                company="kicad-primitives",
                comments={1: "fixture", 9: ""},
            ),
        )

    def test_setup_origins(self) -> None:
        self.assertEqual(self.board.aux_origin, (100.0, 120.0))
        self.assertEqual(self.board.grid_origin, (90.5, 110.25))

    def test_footprints_in_file_order(self) -> None:
        self.assertEqual([fp.reference for fp in self.board.footprints], ["R1", "J1"])

    def test_top_smd_footprint(self) -> None:
        r1 = self.board.footprints[0]
        self.assertEqual(r1.lib_id, "Resistor_SMD:R_0805_2012Metric")
        self.assertEqual(r1.value, "10K")
        self.assertEqual(r1.uuid, "00000000-0000-4000-8000-000000000101")
        self.assertEqual((r1.layer, r1.side), ("F.Cu", "top"))
        self.assertEqual((r1.x, r1.y, r1.rotation), (105.0, 105.0, 90.0))
        self.assertFalse(r1.locked)
        self.assertEqual(r1.footprint_type, "smd")
        self.assertEqual(r1.flags, frozenset({"exclude_from_pos_files"}))
        self.assertEqual(r1.description, "Resistor SMD 0805")
        self.assertEqual(r1.tags, "resistor")
        self.assertEqual(r1.attribute("LCSC").value, "C17414")
        self.assertTrue(r1.attribute("LCSC").hidden)
        self.assertEqual(r1.path, "/00000000-0000-4000-8000-000000000201")
        self.assertEqual((r1.sheetname, r1.sheetfile), ("/", "minimal.kicad_sch"))
        self.assertEqual([pad.number for pad in r1.pads], ["1", "2"])
        self.assertEqual(r1.pads[0].x, -0.9125)
        self.assertEqual(r1.pads[0].layers, ("F.Cu", "F.Mask", "F.Paste"))

    def test_bottom_locked_through_hole_footprint(self) -> None:
        j1 = self.board.footprints[1]
        self.assertEqual((j1.layer, j1.side), ("B.Cu", "bottom"))
        self.assertEqual(j1.rotation, 180.0)
        self.assertTrue(j1.locked)
        self.assertEqual(j1.footprint_type, "through_hole")
        self.assertEqual(j1.flags, frozenset({"exclude_from_bom", "dnp"}))
        self.assertEqual(
            [(p.number, p.pad_type) for p in j1.pads],
            [("1", "thru_hole"), ("2", "thru_hole"), ("", "np_thru_hole")],
        )
        drill = j1.pads[0].drill
        assert drill is not None
        self.assertEqual((drill.width, drill.height), (1.0, 1.0))

    def test_canonical_fpid_is_kept_beside_the_footprint_attribute(self) -> None:
        # jBOM: test_parse_footprint_node_preserves_canonical_fpid_over_
        # schematic_footprint_property. The package reports both facts.
        j1 = self.board.footprints[1]
        self.assertEqual(j1.lib_id, "Connector:Hdr_1x02")
        self.assertEqual(j1.attribute("Footprint").value, "OtherLib:Header_2")


class BoardTextReadTests(BoardFromText):
    def test_all_attr_tokens_and_locked_flag(self) -> None:
        # jBOM: test_parse_footprint_node_records_all_attr_tokens_and_locked_flag
        board = self.load_text(
            _board_text(
                _footprint(
                    "(attr smd exclude_from_pos_files exclude_from_bom)", "(locked yes)"
                )
            )
        )
        fp = board.footprints[0]
        self.assertEqual(fp.footprint_type, "smd")
        self.assertEqual(
            fp.flags, frozenset({"exclude_from_pos_files", "exclude_from_bom"})
        )
        self.assertTrue(fp.locked)
        self.assertEqual(fp.layer, "F.Cu")

    def test_unknown_attr_tokens_are_kept(self) -> None:
        # jBOM: test_parse_footprint_node_preserves_unknown_attr_tokens
        board = self.load_text(_board_text(_footprint("(attr custom_attr_flag)")))
        fp = board.footprints[0]
        self.assertEqual(fp.flags, frozenset({"custom_attr_flag"}))
        self.assertEqual(fp.footprint_type, "unspecified")

    def test_old_locked_token_in_the_header(self) -> None:
        board = self.load_text(
            _board_text('(footprint "L:N" locked (layer "F.Cu") (at 1 2))')
        )
        self.assertTrue(board.footprints[0].locked)

    def test_pads_with_rotation(self) -> None:
        # jBOM: test_parse_footprint_node_captures_pads
        board = self.load_text(
            _board_text(
                _footprint(
                    "(attr through_hole)",
                    '(pad "1" thru_hole circle (at 0 0) (size 1.5 1.5))',
                    '(pad "2" thru_hole circle (at 2.54 0 180) (size 1.5 1.5))',
                    name="Conn:HDR",
                )
            )
        )
        pads = board.footprints[0].pads
        self.assertEqual(len(pads), 2)
        self.assertEqual(pads[0].x, 0.0)
        self.assertEqual(pads[1].x, 2.54)
        self.assertEqual(pads[1].rotation, 180.0)

    def test_title_block_scalar_fields(self) -> None:
        # jBOM: test_pcb_title_block_extracts_scalar_fields
        board = self.load_text(
            _board_text(
                '(title_block (title "MyBoard") (rev "1.0") (date "2026-05-09")'
                ' (company "Acme"))'
            )
        )
        block = board.title_block
        self.assertEqual(
            (block.title, block.revision, block.date, block.company),
            ("MyBoard", "1.0", "2026-05-09", "Acme"),
        )
        self.assertEqual(dict(block.comments), {})

    def test_title_block_nine_comments(self) -> None:
        # jBOM: test_pcb_title_block_populates_all_nine_comments
        rows = " ".join(f'(comment {n} "pcb-comment-{n}")' for n in range(1, 10))
        board = self.load_text(_board_text(f"(title_block {rows})"))
        for n in range(1, 10):
            self.assertEqual(board.title_block.comments[n], f"pcb-comment-{n}")

    def test_title_block_comment_presence_is_verbatim(self) -> None:
        # jBOM: missing_comments_are_absent, empty_comment_value_preserved,
        # mixed_presence_preserved, preserves_raw_comment_strings
        raw = "  spaced  with\ttabs  "
        board = self.load_text(
            _board_text(
                f'(title_block (comment 1 "designer") (comment 2 "") (comment 3 "{raw}")'
                ' (comment 9 "released"))'
            )
        )
        self.assertEqual(
            dict(board.title_block.comments),
            {1: "designer", 2: "", 3: raw, 9: "released"},
        )
        self.assertEqual(self.load_text(_board_text()).title_block, TitleBlock())

    def test_setup_origins_absent_and_present(self) -> None:
        # jBOM: test_extract_setup_origins_aux_and_grid
        board = self.load_text(
            _board_text("(setup (grid_origin 127 127.1) (aux_axis_origin 10.5 20.25))")
        )
        self.assertEqual(board.aux_origin, (10.5, 20.25))
        self.assertEqual(board.grid_origin, (127.0, 127.1))
        bare = self.load_text(_board_text("(setup)"))
        self.assertIsNone(bare.aux_origin)
        self.assertIsNone(bare.grid_origin)

    def test_footprint_without_reference_is_listed(self) -> None:
        board = self.load_text(
            _board_text('(footprint "Logo:L" (layer "F.Cu") (at 0 0))')
        )
        self.assertEqual(board.footprints[0].reference, "")
        self.assertEqual(board.footprints[0].lib_id, "Logo:L")

    def test_older_format_reads_fp_text_and_module(self) -> None:
        board = self.load_text(
            _board_text(
                '(module "Old:M" (layer "B.Cu") (at 5 6 270)'
                ' (fp_text reference "U1" (at 0 0)) (fp_text value "IC" (at 0 1))'
                ' (pad "1" smd rect (at 0 0) (size 1 1) (layers "B.Cu")))',
                version="20171130",
            )
        )
        fp = board.footprints[0]
        self.assertEqual((fp.reference, fp.value, fp.lib_id), ("U1", "IC", "Old:M"))
        self.assertEqual((fp.side, fp.rotation), ("bottom", 270.0))
        self.assertEqual(board.version, 20171130)

    def test_legacy_sheet_properties(self) -> None:
        board = self.load_text(
            _board_text(
                _footprint(
                    '(property "Sheetfile" "child.kicad_sch")',
                    '(property "Sheetname" "/child/")',
                )
            )
        )
        fp = board.footprints[0]
        self.assertEqual((fp.sheetfile, fp.sheetname), ("child.kicad_sch", "/child/"))


class BoardLoadErrorTests(BoardFromText):
    def test_suffix_is_required(self) -> None:
        with self.assertRaises(ValueError):
            Board.load(FIXTURE / "minimal.kicad_pro")

    def test_missing_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            Board.load(FIXTURE / "absent.kicad_pcb")

    def test_not_a_board(self) -> None:
        for text in ("(kicad_sch (version 20260306))", "(kicad_pcb", "", "(a) (b)"):
            with self.subTest(text=text), self.assertRaises(InvalidBoardError):
                self.load_text(text)

    def test_future_format_is_refused(self) -> None:
        with self.assertRaises(UnsupportedOperationError):
            self.load_text(_board_text(version="29990101"))

    def test_malformed_footprint_is_invalid_board(self) -> None:
        with self.assertRaises(InvalidBoardError):
            self.load_text(_board_text('(footprint "L:N" (layer "F.Cu") (at x 0))'))


class BoardPersistenceTests(unittest.TestCase):
    def test_every_load_is_a_new_model(self) -> None:
        self.assertIsNot(Board.load(BOARD), Board.load(BOARD))

    def test_to_bytes_round_trips_byte_for_byte(self) -> None:
        self.assertEqual(Board.load(BOARD).to_bytes(), BOARD.read_bytes())

    def test_save_rewrites_the_same_bytes_and_keeps_the_mode(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "b.kicad_pcb"
            path.write_bytes(BOARD.read_bytes())
            path.chmod(0o640)
            board = Board.load(path)
            board.save()
            self.assertEqual(path.read_bytes(), BOARD.read_bytes())
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertFalse(board.changed_on_disk())

    def test_changed_on_disk_is_a_query(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "b.kicad_pcb"
            path.write_bytes(BOARD.read_bytes())
            board = Board.load(path)
            self.assertFalse(board.changed_on_disk())
            path.write_bytes(BOARD.read_bytes() + b"\n")
            self.assertTrue(board.changed_on_disk())
            board.save()  # a bare save checks nothing (ADR 0010)
            self.assertEqual(path.read_bytes(), BOARD.read_bytes())

    def test_save_as_writes_a_new_file_and_rebinds(self) -> None:
        with TemporaryDirectory() as temp:
            board = Board.load(BOARD)
            target = Path(temp).resolve() / "copy.kicad_pcb"
            board.save_as(target)
            self.assertEqual(target.read_bytes(), BOARD.read_bytes())
            self.assertEqual(board.path, target)
            with self.assertRaises(FileExistsError):
                board.save_as(target)
            with self.assertRaises(ValueError):
                board.save_as(Path(temp) / "copy.txt")

    def test_empty_board_needs_no_disk_and_saves(self) -> None:
        with TemporaryDirectory() as temp:
            path = Path(temp) / "new.kicad_pcb"
            board = Board.empty(path)
            self.assertFalse(path.exists())
            self.assertEqual(board.footprints, ())
            self.assertEqual(board.version, 20260206)
            self.assertFalse(board.changed_on_disk())  # no file, none expected
            board.save()
            self.assertEqual(Board.load(path).to_bytes(), board.to_bytes())
            self.assertFalse(board.changed_on_disk())
            self.assertEqual(os.listdir(temp), ["new.kicad_pcb"])

    def test_empty_requires_the_suffix(self) -> None:
        with self.assertRaises(ValueError):
            Board.empty("/tmp/x.kicad_sch")


if __name__ == "__main__":
    unittest.main()
