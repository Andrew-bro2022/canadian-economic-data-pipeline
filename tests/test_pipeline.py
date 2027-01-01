from datetime import date
from decimal import Decimal
from io import BytesIO
import json
from os import replace
import re
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import duckdb

from pipeline import DEMO_DATE, ROOT, QualityError, fetch_json, revision_history, run
from report import versioned_monthly_report


class MonthlyCommitReportTest(unittest.TestCase):
    def test_report_changes_only_with_displayed_monthly_data(self):
        row = (date(2025, 5, 1), Decimal("2.75"), 0, Decimal("1.37"), 0, None, None, None)
        before = versioned_monthly_report([row])
        released = (*row[:5], Decimal("153.5"), 2.1, date(2025, 6, 15))
        published = versioned_monthly_report([released])
        self.assertNotEqual(before, published)
        self.assertIn("| 153.5 | +2.10 |", published)
        self.assertEqual(published, versioned_monthly_report([(*released[:-1], date(2025, 6, 16))]))
        self.assertNotEqual(published, versioned_monthly_report([(*released[:3], Decimal("1.38"), *released[4:])]))


class SourceFetchTest(unittest.TestCase):
    def test_transient_service_error_retries_but_client_error_does_not(self):
        source = Request("https://example.com/data")
        unavailable = HTTPError(source.full_url, 503, "Unavailable", {}, None)
        with patch("pipeline.urlopen", side_effect=[unavailable, BytesIO(b'{"ok": true}')]) as request:
            with patch("pipeline.sleep") as wait:
                self.assertEqual(fetch_json(source), {"ok": True})
                wait.assert_called_once_with(1)
                self.assertEqual(request.call_count, 2)
        invalid = HTTPError(source.full_url, 400, "Bad request", {}, None)
        with patch("pipeline.urlopen", side_effect=invalid) as request:
            with self.assertRaises(HTTPError):
                fetch_json(source)
            self.assertEqual(request.call_count, 1)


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
        html = self.html.read_text(encoding="utf-8")
        self.assertIn("<th scope=\"col\">CPI source release</th>", html)
        chart = json.loads(re.search(r'id="chart-data">([^<]+)</script>', html).group(1))
        self.assertEqual(chart["months"][-2:], ["2025-04", "2025-05"])
        cpi, rates, fx = chart["series"]
        self.assertAlmostEqual(cpi[-2], 100 * (153.25 / 150.25 - 1))
        self.assertIsNone(cpi[-1])
        self.assertEqual(rates[-2:], [2.75, 2.75])
        self.assertEqual(fx[-2:], [1.39, 1.37])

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

    def test_malformed_cpi_observations_keep_previous_good_reports(self):
        self.run_pipeline()
        original_markdown = self.report.read_bytes()
        original_html = self.html.read_bytes()
        cpi_file = self.fixtures / "V41690973.json"
        original_payload = cpi_file.read_text(encoding="utf-8")
        payload = json.loads(original_payload)

        rows = self.finance_rows()
        rows[2]["FXUSDCAD"]["v"] = "1.4000"
        self.set_finance_rows(rows)
        for malformed in (None, {}, "not an array"):
            with self.subTest(malformed=malformed):
                payload[0]["object"]["vectorDataPoint"] = malformed
                cpi_file.write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaisesRegex(
                    QualityError, "V41690973: Statistics Canada vectorDataPoint must be an array"
                ):
                    self.run_pipeline()
                self.assertEqual(self.report.read_bytes(), original_markdown)
                self.assertEqual(self.html.read_bytes(), original_html)
                with duckdb.connect(str(self.db), read_only=True) as db:
                    self.assertEqual(revision_history(db), [])

        cpi_file.write_text(original_payload, encoding="utf-8")
        self.assertEqual(self.run_pipeline()["revised"], 1)

    def test_failure_then_restore_checkpoint_and_resume_publication(self):
        initial = self.run_pipeline()
        rows = self.finance_rows()
        rows[2]["FXUSDCAD"]["v"] = "1.4000"
        self.set_finance_rows(rows)
        revised = self.run_pipeline()
        self.assertNotEqual(initial["backup_tag"], revised["backup_tag"])
        self.assertEqual(revised["revised"], 1)
        checkpoint = self.output.parent / "checkpoint.duckdb"
        copy2(self.db, checkpoint)
        last_good_report = self.html.read_bytes()
        self.assertIn(b"Report validated", last_good_report)
        self.assertIn(b"All three sources passed quality checks", last_good_report)
        self.assertIn(b"2025-05-15", last_good_report)

        self.set_finance_rows(rows + [rows[-1]])
        with self.assertRaisesRegex(QualityError, "duplicate primary key"):
            self.run_pipeline()
        self.assertEqual(self.html.read_bytes(), last_good_report)

        # Recreate the workspace from only the durable database, as a new runner would.
        restored = self.output.parent / "restored"
        restored.mkdir()
        restored_db = restored / self.db.name
        copy2(checkpoint, restored_db)
        rows[2]["FXUSDCAD"]["v"] = "1.4100"
        rows.append({"d": "2025-06-04", "FXUSDCAD": {"v": "1.3620"}})
        self.set_finance_rows(rows)
        result = run(restored, DEMO_DATE, self.fixtures, reconcile=True)
        self.assertEqual((result["inserted"], result["revised"]), (1, 1))
        restored_html = restored / "demo-report" / "index.html"
        self.assertIn(b"1.4100", restored_html.read_bytes())
        with duckdb.connect(str(restored_db), read_only=True) as db:
            self.assertEqual(db.execute(
                "SELECT previous_value, revised_value FROM revisions ORDER BY id"
            ).fetchall(), [
                (Decimal("1.3700"), Decimal("1.4000")),
                (Decimal("1.4000"), Decimal("1.4100")),
            ])
        rerun = run(restored, DEMO_DATE, self.fixtures)
        self.assertEqual(rerun["backup_tag"], result["backup_tag"])
        self.assertFalse(rerun["changed"])

    def test_retry_repairs_html_after_export_failure_without_repeating_revision(self):
        self.run_pipeline()
        original_html = self.html.read_bytes()
        rows = self.finance_rows()
        rows[2]["FXUSDCAD"]["v"] = "1.4000"
        self.set_finance_rows(rows)

        def replace_report(source, target):
            if target == self.html:
                raise PermissionError("injected HTML export failure")
            replace(source, target)

        with patch("pipeline.os.replace", side_effect=replace_report):
            with self.assertRaisesRegex(PermissionError, "injected HTML export failure"):
                self.run_pipeline()

        self.assertEqual(self.html.read_bytes(), original_html)
        self.assertIn(
            "| 2025-05 | 2.75 | +0 | 1.4000 | +0.72 |",
            self.report.read_text(encoding="utf-8"),
        )
        with duckdb.connect(str(self.db), read_only=True) as db:
            committed_revisions = revision_history(db)
        self.assertEqual(
            [row[1:5] for row in committed_revisions],
            [("FXUSDCAD", date(2025, 5, 30), Decimal("1.3700"), Decimal("1.4000"))],
        )

        retry = self.run_pipeline()
        self.assertEqual((retry["inserted"], retry["revised"]), (0, 0))
        self.assertFalse(retry["report_written"])
        self.assertTrue(retry["html_written"])
        self.assertTrue(retry["changed"])
        self.assertIn(b"1.4000", self.html.read_bytes())
        with duckdb.connect(str(self.db), read_only=True) as db:
            self.assertEqual(revision_history(db), committed_revisions)
        self.assertFalse(self.run_pipeline()["changed"])


if __name__ == "__main__":
    unittest.main()
