from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest

import duckdb

from pipeline import DEMO_DATE, ROOT, QualityError, run


class PipelineAcceptanceTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.fixtures = root / "fixtures"
        copytree(ROOT / "examples" / "fixtures", self.fixtures)
        self.output = root / "output"
        self.report = self.output / "demo-trends.md"
        self.html = self.output / "demo-report" / "index.html"
        self.db = self.output / "demo.duckdb"
        self.fx_file = self.fixtures / "FXUSDCAD.json"

    def run_pipeline(self, as_of=DEMO_DATE, reconcile=False):
        return run(self.output, as_of, self.fixtures, reconcile)

    def finance_rows(self):
        return json.loads(self.fx_file.read_text(encoding="utf-8"))["observations"]

    def set_finance_rows(self, rows):
        self.fx_file.write_text(json.dumps({"observations": rows}), encoding="utf-8")

    def test_insert_rerun_and_revision(self):
        self.assertEqual(self.run_pipeline()["inserted"], 22)
        original_mtime = self.report.stat().st_mtime_ns
        original_html_mtime = self.html.stat().st_mtime_ns
        rerun = self.run_pipeline()
        self.assertFalse(rerun["changed"])
        self.assertEqual(rerun["unchanged"], 20)
        self.assertEqual(self.report.stat().st_mtime_ns, original_mtime)
        self.assertEqual(self.html.stat().st_mtime_ns, original_html_mtime)

        rows = self.finance_rows()
        rows[2]["FXUSDCAD"]["v"] = "1.4000"
        rows.append({"d": "2025-06-04", "FXUSDCAD": {"v": "1.3620"}})
        self.set_finance_rows(rows)
        outcome = self.run_pipeline()
        self.assertEqual((outcome["inserted"], outcome["revised"]), (1, 1))
        self.assertIn("| 2025-05 | 2.75 | +0 | 1.4000 | +0.72 |", self.report.read_text(encoding="utf-8"))
        with duckdb.connect(str(self.db), read_only=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone(), (23,))
            self.assertEqual(
                db.execute("SELECT observed_on, previous_value, revised_value FROM revisions").fetchall(),
                [(date(2025, 5, 30), Decimal("1.3700"), Decimal("1.4000"))],
            )
        self.assertFalse(self.run_pipeline()["changed"])

    def test_quality_failures_keep_previous_good_report_and_database(self):
        self.run_pipeline()
        original_report = self.report.read_bytes()
        original_html = self.html.read_bytes()
        original_rows = self.finance_rows()
        policy_file = self.fixtures / "V39079.json"
        policy = json.loads(policy_file.read_text(encoding="utf-8"))
        policy["observations"].append({"d": "2025-06-04", "V39079": {"v": "2.50"}})
        policy_file.write_text(json.dumps(policy), encoding="utf-8")
        for label, bad_rows, message in [
            ("duplicate", original_rows + [original_rows[-1]], "duplicate primary key"),
            ("null", original_rows[:-1] + [{"d": "2025-06-03", "FXUSDCAD": {"v": None}}], "missing or invalid"),
            ("missing prior key", [original_rows[0], *original_rows[2:]], "previously loaded observation missing"),
            ("stale", original_rows[:-2], "stale data"),
        ]:
            with self.subTest(label=label):
                self.set_finance_rows(bad_rows)
                with self.assertRaisesRegex(QualityError, message):
                    self.run_pipeline()
                self.assertEqual(self.report.read_bytes(), original_report)
                self.assertEqual(self.html.read_bytes(), original_html)
                with duckdb.connect(str(self.db), read_only=True) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone(), (22,))
                    self.assertEqual(db.execute("SELECT count(*) FROM revisions").fetchone(), (0,))
        self.set_finance_rows(original_rows)
        self.assertEqual(self.run_pipeline()["inserted"], 1)
        self.assertNotEqual(self.report.read_bytes(), original_report)

    def test_reconcile_catches_revision_outside_overlap(self):
        self.run_pipeline()
        rows = self.finance_rows()
        rows[0]["FXUSDCAD"]["v"] = "1.4500"
        self.set_finance_rows(rows)
        self.assertFalse(self.run_pipeline()["changed"])
        self.assertEqual(self.run_pipeline(reconcile=True)["revised"], 1)

    def test_cpi_release_cutoff_exact_year_ago_comparison_and_revision(self):
        self.run_pipeline()
        markdown = self.report.read_text(encoding="utf-8")
        self.assertIn("| 2025-05 | 2.75 | +0 | 1.3700 | -1.44 | — | — | — |", markdown)
        self.assertIn("| 2025-04 | 2.75 | -25 | 1.3900 | -3.47 | 153.2 | +2.00 | 2025-05-15 |", markdown)
        self.assertIn("<th scope=\"col\">CPI source release</th>", self.html.read_text(encoding="utf-8"))

        cpi_file = self.fixtures / "V41690973.json"
        payload = json.loads(cpi_file.read_text(encoding="utf-8"))
        points = payload[0]["object"]["vectorDataPoint"]
        original_html = self.html.read_bytes()
        saved = points.pop(2)
        cpi_file.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaisesRegex(QualityError, "missing reference month"):
            self.run_pipeline()
        self.assertEqual(self.html.read_bytes(), original_html)
        points.insert(2, saved)
        points[-2]["value"] = "154.0"
        cpi_file.write_text(json.dumps(payload), encoding="utf-8")
        self.assertEqual(self.run_pipeline()["revised"], 1)
        self.assertIn("| 154.0 | +2.50 | 2025-05-15 |", self.report.read_text(encoding="utf-8"))
        with duckdb.connect(str(self.db), read_only=True) as db:
            self.assertEqual(db.execute("SELECT series_id FROM revisions").fetchall(), [("V41690973",)])


if __name__ == "__main__":
    unittest.main()
