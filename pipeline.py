"""Load Bank of Canada observations and publish a reproducible trend report."""

import argparse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import duckdb


ROOT = Path(__file__).resolve().parent
SERIES = {"V39079": "Policy rate (%)", "FXUSDCAD": "USD/CAD (CAD per USD)"}
HISTORY_START = date(2017, 1, 1)
LOOKBACK_DAYS = 45
MAX_AGE_DAYS = 7
DEMO_DATE = date(2025, 6, 4)


class QualityError(ValueError):
    pass


def load_payload(series, start, end, fixtures):
    if fixtures:
        return json.loads((fixtures / f"{series}.json").read_text(encoding="utf-8"))
    query = urlencode({"start_date": start, "end_date": end})
    url = f"https://www.bankofcanada.ca/valet/observations/{series}/json?{query}"
    request = Request(url, headers={"User-Agent": "CanadianEconomicDataPipeline/1.0"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def parse_observations(payload, series, start, end, fixtures):
    if not isinstance(payload, dict) or not isinstance(payload.get("observations"), list):
        raise QualityError(f"{series}: observations array missing")
    values = {}
    for row in payload["observations"]:
        try:
            day = date.fromisoformat(row["d"])
        except (KeyError, TypeError, ValueError) as error:
            raise QualityError(f"{series}: invalid observation date") from error
        if fixtures and not start <= day <= end:
            continue
        if not start <= day <= end:
            raise QualityError(f"{series}: {day} outside the requested dates")
        if day in values:
            raise QualityError(f"{series}: duplicate primary key for {day}")
        try:
            value = Decimal(str(row[series]["v"]))
            if not value.is_finite() or abs(value) >= 10**10 or value != round(value, 8):
                raise ValueError
            if series == "FXUSDCAD" and value <= 0:
                raise ValueError
        except (KeyError, TypeError, ValueError, InvalidOperation) as error:
            raise QualityError(f"{series}: missing or invalid value for {day}") from error
        values[day] = value
    if not values:
        raise QualityError(f"{series}: no observations in the requested window")
    if (end - max(values)).days > MAX_AGE_DAYS:
        raise QualityError(f"{series}: stale data, latest {max(values)} as of {end}")
    return values


def stage_observations(db, as_of, fixtures, reconcile):
    db.execute("CREATE TEMP TABLE incoming AS SELECT * FROM observations LIMIT 0")
    for series in SERIES:
        latest, = db.execute(
            "SELECT max(observed_on) FROM observations WHERE series_id = ?", [series]
        ).fetchone()
        start = HISTORY_START
        if latest and not reconcile:
            start = max(start, latest - timedelta(days=LOOKBACK_DAYS))
        values = parse_observations(
            load_payload(series, start, as_of, fixtures), series, start, as_of, fixtures
        )
        db.executemany(
            "INSERT INTO incoming VALUES (?, ?, ?)",
            [(series, day, value) for day, value in values.items()],
        )
        missing = db.execute(
            """
            SELECT old.observed_on
            FROM observations AS old
            ANTI JOIN incoming USING (series_id, observed_on)
            WHERE old.series_id = ? AND old.observed_on BETWEEN ? AND ?
            ORDER BY old.observed_on LIMIT 1
            """,
            [series, start, as_of],
        ).fetchone()
        if missing:
            raise QualityError(f"{series}: previously loaded observation missing for {missing[0]}")
        print(
            f"PASS {series}: unique keys, valid values, prior dates retained, fresh data "
            f"(latest {max(values)}, {len(values)} rows checked from {start})"
        )


def merge_observations(db, detected_at):
    db.execute("""
        CREATE TEMP TABLE changes AS
        SELECT incoming.*, old.value AS previous_value
        FROM incoming
        LEFT JOIN observations AS old USING (series_id, observed_on)
        WHERE old.value IS DISTINCT FROM incoming.value
    """)
    added, revised = db.execute("""
        SELECT count(*) FILTER (WHERE previous_value IS NULL),
               count(*) FILTER (WHERE previous_value IS NOT NULL)
        FROM changes
    """).fetchone()
    if added or revised:
        db.execute(
            """
            INSERT INTO revisions (series_id, observed_on, previous_value, revised_value, detected_at)
            SELECT series_id, observed_on, previous_value, value, ?
            FROM changes WHERE previous_value IS NOT NULL
            """,
            [detected_at],
        )
        db.execute("""
            INSERT INTO observations
            SELECT series_id, observed_on, value FROM changes
            ON CONFLICT (series_id, observed_on) DO UPDATE SET value = excluded.value
        """)
    checked, = db.execute("SELECT count(*) FROM incoming").fetchone()
    return added, revised, checked - added - revised


def format_metric(value, format_spec):
    return "—" if value is None else format(value, format_spec)


def trend_report(db, as_of, demo):
    lines = ["# Canadian Economic Trends", ""]
    if demo:
        lines.extend(["*Synthetic demo data for pipeline verification.*", ""])
    lines.extend([
        "## Latest daily observations", "",
        "| Indicator | Observation date | Value |",
        "| --- | --- | ---: |",
    ])
    for series, label in SERIES.items():
        day, value = db.execute(
            """
            SELECT observed_on, value FROM observations
            WHERE series_id = ? ORDER BY observed_on DESC LIMIT 1
            """,
            [series],
        ).fetchone()
        precision = ".2f" if series == "V39079" else ".4f"
        lines.append(f"| {label} | {day} | {value:{precision}} |")
    lines.extend([
        "", "## Closed-month trends", "",
        "| Month | Policy rate (%) | Monthly move (bp) | USD/CAD | Monthly move (%) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    rows = db.execute((ROOT / "monthly.sql").read_text(encoding="utf-8"), [as_of]).fetchall()
    for month, rate, rate_move, fx, fx_move in rows:
        columns = [
            month.strftime("%Y-%m"), format_metric(rate, ".2f"),
            format_metric(rate_move, "+.0f"), format_metric(fx, ".4f"),
            format_metric(fx_move, "+.2f"),
        ]
        lines.append("| " + " | ".join(columns) + " |")
    lines.extend([
        "", "Each month uses the last available observation for each series.",
        "Changes compare consecutive calendar months. A higher USD/CAD means more CAD per USD.",
        "",
    ])
    return "\n".join(lines)


def write_report(path, content):
    encoded = content.encode("utf-8")
    if path.exists() and path.read_bytes() == encoded:
        return False
    temporary = NamedTemporaryFile(dir=path.parent, delete=False)
    temp_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(encoded)
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
    return True


def run(output, as_of, fixtures=None, reconcile=False):
    output.mkdir(parents=True, exist_ok=True)
    db_name = "demo.duckdb" if fixtures else "economics.duckdb"
    report_name = "demo-trends.md" if fixtures else "trends.md"
    with duckdb.connect(str(output / db_name)) as db:
        db.execute("BEGIN")
        try:
            db.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))
            stage_observations(db, as_of, fixtures, reconcile)
            added, revised, unchanged = merge_observations(db, datetime.now(timezone.utc))
            content = trend_report(db, as_of, bool(fixtures))
            saved = db.execute("SELECT content FROM published_report").fetchone()
            if saved != (content,):
                db.execute("INSERT OR REPLACE INTO published_report VALUES (true, ?)", [content])
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
        # Keep the database connection open through publication to retain the writer lock.
        report_written = write_report(output / report_name, content)
    result = {
        "inserted": added, "revised": revised, "unchanged": unchanged,
        "report_written": report_written, "changed": bool(added or revised or report_written),
    }
    print(json.dumps(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--demo", action="store_true", help="Use bundled synthetic observations")
    parser.add_argument("--reconcile", action="store_true", help="Recheck history back to 2017")
    args = parser.parse_args()
    fixtures = ROOT / "examples" / "fixtures" if args.demo else None
    as_of = DEMO_DATE if args.demo else datetime.now(timezone.utc).date()
    try:
        result = run(args.output, as_of, fixtures, args.reconcile)
    except (ValueError, OSError, URLError, duckdb.Error) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
            outputs.write(f"changed={str(result['changed']).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
