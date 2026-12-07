import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from buffettvalue.__main__ import evaluate

ROOT = Path(__file__).resolve().parents[1]
GOOD = json.loads((ROOT / "examples/dcf-example.json").read_text())

class DCFCLITests(unittest.TestCase):
    def test_research_never_trades(self):
        result = evaluate(GOOD)
        self.assertEqual(result["mode"], "RESEARCH_ONLY")
        self.assertFalse(result["paper_eligible"])
        self.assertGreater(result["intrinsic_per_share"], 0)

    def test_extra_fields_rejected(self):
        with self.assertRaises(ValueError):
            evaluate({**GOOD, "paper_eligible": True})

    def test_boolean_numeric_rejected(self):
        with self.assertRaises(ValueError):
            evaluate({**GOOD, "years": True})

    def test_invalid_discount_rejected(self):
        with self.assertRaises(ValueError):
            evaluate({**GOOD, "discount": 0.01})

    def test_sensitivity_grid_matches_base_and_marks_invalid_cells(self):
        result = evaluate({**GOOD, "sensitivity": {
            "growth_rates": [0.05, 0.1], "discount_rates": [0.02, 0.1]}})
        grid = result["sensitivity"]
        self.assertTrue(grid["research_only"])
        self.assertEqual(grid["rows"][0]["cells"][0]["status"], "INVALID_ASSUMPTIONS")
        cell = grid["rows"][0]["cells"][1]
        self.assertEqual(cell["status"], "AVAILABLE")
        self.assertEqual(cell["intrinsic_per_share"], result["intrinsic_per_share"])
        self.assertEqual(cell["margin_of_safety"], result["margin_of_safety"])
        self.assertGreater(grid["rows"][1]["cells"][1]["intrinsic_per_share"], cell["intrinsic_per_share"])
        self.assertFalse(result["paper_eligible"])

    def test_sensitivity_rejects_bad_grids(self):
        for rates in ([], [0.1, 0.1], [True], [float('nan')], list(range(11)), "0.1"):
            with self.subTest(rates=rates), self.assertRaises(ValueError):
                evaluate({**GOOD, "sensitivity": {"growth_rates": rates, "discount_rates": [0.1]}})
        with self.assertRaises(ValueError):
            evaluate({**GOOD, "sensitivity": {"growth_rates": [0.1]}})

    def test_sensitivity_marks_overflow_without_losing_other_cells(self):
        result = evaluate({**GOOD, "sensitivity": {
            "growth_rates": [0.05, 1e308], "discount_rates": [0.1]}})
        self.assertEqual(result["sensitivity"]["rows"][0]["cells"][0]["status"], "AVAILABLE")
        self.assertEqual(result["sensitivity"]["rows"][1]["cells"][0]["status"], "OUT_OF_RANGE")

    def test_command_line_blocks_unprovenanced_example(self):
        p = subprocess.run([sys.executable, "-m", "buffettvalue", "--input",
                            str(ROOT / "examples/dcf-example.json")],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertIn("SEC Company Facts and MKD price provenance", p.stderr)

    def test_command_line_failure(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bad.json"
            path.write_text('{"years": 10}')
            p = subprocess.run([sys.executable, "-m", "buffettvalue", "--input", str(path)],
                               cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(p.returncode, 2)
            self.assertIn("DCF_ERROR", p.stderr)
