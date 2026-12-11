"""Project DRC and board fab exports through a stand-in ``kicad-cli`` (#34).

Lifted contracts: kproj ``design_analyzer`` (``pcb drc --format json
--severity-all``, a crash is a mechanical failure and not a finding) and
jBOM ``gerber_service`` (``pcb export gerbers`` and ``pcb export drill`` with
the options jBOM uses). The real backend runs in ``tests/verify_board_reports.py``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kicad_primitives.netlist import KicadCliNotFoundError
from kicad_primitives.pcbs import (
    BoardExport,
    BoardExportError,
    DrcAcquisitionError,
    DrcReport,
)
from kicad_primitives.projects import InvalidProjectError, Project
from tests.kicad_stub import no_kicad_installed

FIXTURE = Path(__file__).parents[1] / "fixtures" / "pcbs" / "minimal"

# The stand-in records argv, cwd, and the staged files, then acts by KP_MODE.
FAKE_CLI = r"""#!/usr/bin/env python3
import hashlib, json, os, pathlib, sys
args = sys.argv[1:]
board = pathlib.Path(args[-1])
stage = board.parent
mode = os.environ.get('KP_MODE', '')
record = os.environ.get('KP_RECORD')
if record:
    pathlib.Path(record).write_text(json.dumps({
        'argv': args,
        'cwd': os.getcwd(),
        'staged': sorted(p.name for p in stage.iterdir()),
        'board_sha256': hashlib.sha256(board.read_bytes()).hexdigest(),
    }))
if mode == 'fail':
    print('boom', file=sys.stderr)
    sys.exit(3)
out = pathlib.Path(args[args.index('--output') + 1])
if args[:2] == ['pcb', 'drc']:
    if mode == 'missing':
        sys.exit(0)
    item = {'description': 'Pad 1 of R1', 'pos': {'x': 1.5, 'y': 2.0}, 'uuid': 'u-1'}
    violation = {'description': 'Clearance', 'items': [item], 'severity': 'error',
                 'type': 'clearance'}
    report = {
        '$schema': 'https://schemas.kicad.org/drc.v1.json',
        'coordinate_units': 'mm', 'date': '2026-12-11T00:00:00',
        'ignored_checks': [{'description': 'No courtyard', 'key': 'missing_courtyard'}],
        'included_severities': ['error', 'warning', 'exclusion'],
        'kicad_version': '10.0.1',
        'schematic_parity': [dict(violation, type='missing_footprint',
                                  excluded=True, comment='known')]
            if '--schematic-parity' in args else [],
        'source': board.name,
        'unconnected_items': [dict(violation, type='unconnected_items')],
        'violations': [violation],
    }
    if mode == 'schema':
        report['$schema'] = 'https://schemas.kicad.org/erc.v1.json'
    if mode == 'source':
        report['source'] = 'other.kicad_pcb'
    if mode == 'severity':
        report['included_severities'] = ['error']
    text = json.dumps(report)
    if mode == 'garbage':
        text = '{"violations": [}'
    if mode == 'duplicate':
        text = text[:-1] + ', "violations": []}'
    out.write_text(text)
    print('Found 1 violations')
elif args[:3] == ['pcb', 'export', 'gerbers']:
    if mode != 'none':
        for name in ('F_Cu.gtl', 'B_Cu.gbl', 'job.gbrjob'):
            (out / f'{board.stem}-{name}').write_text('G04 ' + name)
    print('Plotted')
elif args[:3] == ['pcb', 'export', 'drill']:
    if mode != 'none':
        (out / f'{board.stem}.drl').write_text('M48')
        if '--generate-map' in args:
            (out / f'{board.stem}-drl_map.svg').write_text('<svg/>')
    print('Done.')
"""


class BoardReportCase(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.directory = self.base / "minimal"
        shutil.copytree(FIXTURE, self.directory)
        self.cli = self.base / "fake-cli"
        self.cli.write_text(FAKE_CLI, encoding="utf-8")
        self.cli.chmod(0o755)
        self.record = self.base / "record.json"
        self.project = Project.load(self.directory)
        self.before = self.snapshot_tree()

    def snapshot_tree(self) -> dict[str, bytes]:
        return {
            str(p.relative_to(self.directory)): p.read_bytes()
            for p in sorted(self.directory.rglob("*"))
            if p.is_file()
        }

    def run_mode(self, mode: str = "") -> dict[str, object]:
        return {"KP_MODE": mode, "KP_RECORD": str(self.record)}

    def seen(self) -> dict[str, object]:
        result: dict[str, object] = json.loads(self.record.read_text())
        return result

    def assert_project_untouched(self) -> None:
        self.assertEqual(self.snapshot_tree(), self.before)


class ProjectDrcTests(BoardReportCase):
    def drc(self, mode: str = "", **kwargs: bool) -> DrcReport:
        with patch.dict(os.environ, self.run_mode(mode)):
            return self.project.drc(kicad_cli=self.cli, **kwargs)

    def test_report_is_typed_with_board_provenance_and_saves_nothing(self) -> None:
        report = self.drc()
        board = self.project.board
        assert board is not None
        self.assertEqual(report.source_path, board.path)
        self.assertEqual(report.source, "minimal.kicad_pcb")
        self.assertEqual(report.schema, "https://schemas.kicad.org/drc.v1.json")
        self.assertEqual(report.kicad_version, "10.0.1")
        self.assertEqual(report.coordinate_units, "mm")
        self.assertEqual(report.ignored_checks[0].key, "missing_courtyard")
        (violation,) = report.violations
        self.assertEqual(
            (violation.type, violation.severity, violation.excluded),
            ("clearance", "error", None),
        )
        self.assertEqual(violation.items[0].uuid, "u-1")
        self.assertEqual(
            (violation.items[0].position.x, violation.items[0].position.y), (1.5, 2.0)
        )
        self.assertEqual(report.unconnected_items[0].type, "unconnected_items")
        self.assertEqual(report.schematic_parity, ())
        self.assertEqual(report.stdout.strip(), "Found 1 violations")
        snapshot = report.snapshot
        board_sha = hashlib.sha256(board.to_bytes()).hexdigest()
        self.assertEqual(
            [(d.path, d.sha256, d.is_modified) for d in snapshot.project.documents],
            [(board.path, board_sha, False)],
        )
        self.assertEqual(
            snapshot.project.project_sha256,
            hashlib.sha256(self.project.project_file.read_bytes()).hexdigest(),
        )
        self.assertIsNone(snapshot.config_home)
        self.assertIsNone(snapshot.design_rules_sha256)
        self.assertEqual(self.seen()["board_sha256"], board_sha)
        self.assert_project_untouched()

    def test_command_stages_the_board_beside_the_project(self) -> None:
        self.drc()
        seen = self.seen()
        argv = seen["argv"]
        assert isinstance(argv, list)
        self.assertEqual(
            argv[:8],
            [
                "pcb",
                "drc",
                "--format",
                "json",
                "--units",
                "mm",
                "--severity-all",
                "--output",
            ],
        )
        self.assertNotIn("--schematic-parity", argv)
        self.assertNotIn("--refill-zones", argv)
        self.assertEqual(Path(argv[-1]).name, "minimal.kicad_pcb")
        self.assertNotEqual(Path(argv[-1]).parent, self.directory)
        self.assertEqual(Path(str(seen["cwd"])).resolve(), self.directory)
        # The board, the captured project file, and the model's library
        # tables; no schematic unless parity is asked for.
        self.assertEqual(
            seen["staged"],
            ["fp-lib-table", "minimal.kicad_pcb", "minimal.kicad_pro", "sym-lib-table"],
        )

    def test_schematic_parity_stages_the_pending_hierarchy(self) -> None:
        report = self.drc(schematic_parity=True)
        seen = self.seen()
        self.assertIn("--schematic-parity", seen["argv"])  # type: ignore[operator]
        self.assertIn("minimal.kicad_sch", seen["staged"])  # type: ignore[operator]
        (parity,) = report.schematic_parity
        self.assertEqual((parity.excluded, parity.comment), (True, "known"))
        self.assertEqual(
            [d.path.name for d in report.snapshot.project.documents],
            ["minimal.kicad_pcb", "minimal.kicad_sch"],
        )

    def test_refill_zones_is_passed_on(self) -> None:
        self.drc(refill_zones=True)
        self.assertIn("--refill-zones", self.seen()["argv"])  # type: ignore[operator]
        self.assert_project_untouched()

    def test_design_rules_are_staged_and_hashed(self) -> None:
        rules = self.directory / "minimal.kicad_dru"
        rules.write_text('(version 1)\n(rule "w" (constraint track_width (min 0.2)))\n')
        report = self.drc()
        self.assertIn("minimal.kicad_dru", self.seen()["staged"])  # type: ignore[operator]
        self.assertEqual(
            report.snapshot.design_rules_sha256,
            hashlib.sha256(rules.read_bytes()).hexdigest(),
        )

    def test_acquisition_failures_raise_and_are_not_findings(self) -> None:
        for mode in (
            "fail",
            "missing",
            "garbage",
            "duplicate",
            "schema",
            "source",
            "severity",
        ):
            with self.subTest(mode=mode), self.assertRaises(DrcAcquisitionError):
                self.drc(mode)
        self.assert_project_untouched()

    def test_no_board_and_no_kicad_fail_before_any_run(self) -> None:
        with no_kicad_installed(), self.assertRaises(KicadCliNotFoundError):
            self.project.drc()
        (self.directory / "minimal.kicad_pcb").unlink()
        project = Project.load(self.directory)
        with self.assertRaises(InvalidProjectError):
            project.drc(kicad_cli=self.base / "missing")


class BoardExportTests(BoardReportCase):
    def gerbers(self, mode: str = "", **kwargs: object) -> BoardExport:
        with patch.dict(os.environ, self.run_mode(mode)):
            return self.project.export_gerbers(
                self.base / "gerbers",
                kicad_cli=self.cli,
                **kwargs,  # type: ignore[arg-type]
            )

    def drill(self, mode: str = "", **kwargs: object) -> BoardExport:
        with patch.dict(os.environ, self.run_mode(mode)):
            return self.project.export_drill(
                self.base / "drill",
                kicad_cli=self.cli,
                **kwargs,  # type: ignore[arg-type]
            )

    def test_gerbers_are_published_into_a_new_directory(self) -> None:
        result = self.gerbers()
        out = self.base / "gerbers"
        self.assertEqual(result.output_dir, out)
        self.assertEqual(
            [p.name for p in result.files],
            ["minimal-B_Cu.gbl", "minimal-F_Cu.gtl", "minimal-job.gbrjob"],
        )
        self.assertEqual(
            sorted(p.name for p in out.iterdir()), [p.name for p in result.files]
        )
        self.assertEqual((out / "minimal-F_Cu.gtl").read_text(), "G04 F_Cu.gtl")
        board = self.project.board
        assert board is not None
        self.assertEqual(
            result.snapshot.documents[0].sha256,
            hashlib.sha256(board.to_bytes()).hexdigest(),
        )
        argv = self.seen()["argv"]
        assert isinstance(argv, list)
        self.assertEqual(argv[:4], ["pcb", "export", "gerbers", "--output"])
        self.assertEqual(len(argv), 6)
        self.assert_project_untouched()

    def test_gerber_options_used_by_jbom(self) -> None:
        self.gerbers(layers=("F.Cu", "B.Cu", "Edge.Cuts"), protel_extensions=False)
        argv = self.seen()["argv"]
        assert isinstance(argv, list)
        self.assertEqual(argv[argv.index("--layers") + 1], "F.Cu,B.Cu,Edge.Cuts")
        self.assertIn("--no-protel-ext", argv)

    def test_invalid_layers_are_refused_before_any_run(self) -> None:
        for layers in ((), ("F.Cu,B.Cu",), ("",), "F.Cu"):
            with self.subTest(layers=layers), self.assertRaises(ValueError):
                self.project.export_gerbers(
                    self.base / "g",
                    layers=layers,
                    kicad_cli=self.base / "missing",  # type: ignore[arg-type]
                )
        self.assertFalse((self.base / "g").exists())

    def test_drill_default_and_options(self) -> None:
        result = self.drill()
        self.assertEqual([p.name for p in result.files], ["minimal.drl"])
        argv = self.seen()["argv"]
        assert isinstance(argv, list)
        self.assertEqual(argv[:4], ["pcb", "export", "drill", "--output"])
        self.assertTrue(argv[4].endswith(os.sep))  # kicad-cli wants a directory
        self.assertEqual(len(argv), 6)
        with patch.dict(os.environ, self.run_mode()):
            mapped = self.project.export_drill(
                self.base / "drill-map",
                separate_plated=True,
                map_format="svg",
                kicad_cli=self.cli,
            )
        argv = self.seen()["argv"]
        assert isinstance(argv, list)
        self.assertIn("--excellon-separate-th", argv)
        self.assertEqual(argv[argv.index("--map-format") + 1], "svg")
        self.assertIn("--generate-map", argv)
        self.assertEqual(
            [p.name for p in mapped.files], ["minimal-drl_map.svg", "minimal.drl"]
        )

    def test_unknown_map_format_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.project.export_drill(
                self.base / "d", map_format="gerber", kicad_cli=self.base / "missing"
            )

    def test_failures_publish_nothing(self) -> None:
        for mode in ("fail", "none"):
            with self.subTest(mode=mode):
                with self.assertRaises(BoardExportError):
                    self.gerbers(mode)
                self.assertFalse((self.base / "gerbers").exists())
                with self.assertRaises(BoardExportError):
                    self.drill(mode)
                self.assertFalse((self.base / "drill").exists())
        self.assert_project_untouched()

    def test_existing_destination_is_refused_before_any_run(self) -> None:
        (self.base / "gerbers").mkdir()
        with self.assertRaises(FileExistsError):
            self.project.export_gerbers(
                self.base / "gerbers", kicad_cli=self.base / "x"
            )
        with self.assertRaises(FileNotFoundError):
            self.project.export_drill(
                self.base / "absent/new", kicad_cli=self.base / "x"
            )

    def test_no_board_is_refused(self) -> None:
        (self.directory / "minimal.kicad_pcb").unlink()
        project = Project.load(self.directory)
        with self.assertRaises(InvalidProjectError):
            project.export_gerbers(self.base / "g", kicad_cli=self.cli)
        with self.assertRaises(InvalidProjectError):
            project.export_drill(self.base / "d", kicad_cli=self.cli)


if __name__ == "__main__":
    unittest.main()
