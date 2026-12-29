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
        self.db = self.output / "demo.duckdb"
        self.fx_file = self.fixtures / "FXUSDCAD.json"

    def run_pipeline(self, as_of=DEMO_DATE, reconcile=False):
        return run(self.output, as_of, self.fixtures, reconcile)

    def finance_rows(self):
        return json.loads(self.fx_file.read_text(encoding="utf-8"))["observations"]

    def set_finance_rows(self, rows):
        self.fx_file.write_text(json.dumps({"observations": rows}), encoding="utf-8")

    def test_insert_rerun_and_revision(self):
        self.assertEqual(self.run_pipeline()["inserted"], 8)
        original_mtime = self.report.stat().st_mtime_ns
        rerun = self.run_pipeline()
        self.assertFalse(rerun["changed"])
        self.assertEqual(rerun["unchanged"], 6)
        self.assertEqual(self.report.stat().st_mtime_ns, original_mtime)

        rows = self.finance_rows()
        rows[2]["FXUSDCAD"]["v"] = "1.4000"
        rows.append({"d": "2025-06-04", "FXUSDCAD": {"v": "1.3620"}})
        self.set_finance_rows(rows)
        outcome = self.run_pipeline()
        self.assertEqual((outcome["inserted"], outcome["revised"]), (1, 1))
        self.assertIn("| 2025-05 | 2.75 | +0 | 1.4000 | +0.72 |", self.report.read_text(encoding="utf-8"))
        with duckdb.connect(str(self.db), read_only=True) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone(), (9,))
            self.assertEqual(
                db.execute("SELECT observed_on, previous_value, revised_value FROM revisions").fetchall(),
                [(date(2025, 5, 30), Decimal("1.3700"), Decimal("1.4000"))],
            )
        self.assertFalse(self.run_pipeline()["changed"])

    def test_quality_failures_keep_previous_good_report_and_database(self):
        self.run_pipeline()
        original_report = self.report.read_bytes()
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
                with duckdb.connect(str(self.db), read_only=True) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone(), (8,))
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


if __name__ == "__main__":
    unittest.main()
