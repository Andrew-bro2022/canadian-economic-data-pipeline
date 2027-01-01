"""Load Canadian rate, exchange rate and inflation data and publish a trend report."""

import argparse
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import duckdb

from report import render_reports, versioned_monthly_report

ROOT = Path(__file__).resolve().parent
SERIES = {"V39079": "Policy rate (%)", "FXUSDCAD": "USD/CAD (CAD per USD)"}
CPI_SERIES = "V41690973"
HISTORY_START = date(2017, 1, 1)
LOOKBACK_DAYS = 45
MAX_AGE_DAYS = 7
DEMO_DATE = date(2025, 6, 4)
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}


class QualityError(ValueError):
    pass


def fetch_json(request):
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                return json.load(response)
        except (URLError, TimeoutError) as error:
            if attempt == 2 or (isinstance(error, HTTPError) and error.code not in RETRYABLE_HTTP_CODES):
                raise
            print(f"Retrying {request.host} after {error}", file=sys.stderr)
            sleep(2**attempt)


def load_payload(series, start, end, fixtures):
    if fixtures:
        return json.loads((fixtures / f"{series}.json").read_text(encoding="utf-8"))
    query = urlencode({"start_date": start, "end_date": end})
    url = f"https://www.bankofcanada.ca/valet/observations/{series}/json?{query}"
    request = Request(url, headers={"User-Agent": "CanadianEconomicDataPipeline/1.0"})
    return fetch_json(request)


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


def month_number(day):
    return day.year * 12 + day.month


def stage_cpi(db, as_of, fixtures):
    if fixtures:
        payload = json.loads((fixtures / f"{CPI_SERIES}.json").read_text(encoding="utf-8"))
    else:
        periods = month_number(as_of) - month_number(HISTORY_START) + 1
        request = Request(
            "https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods",
            data=json.dumps([{"vectorId": 41690973, "latestN": periods}]).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "CanadianEconomicDataPipeline/2.0"},
        )
        payload = fetch_json(request)
    try:
        result, = payload
        series = result["object"]
        if (result["status"], series["vectorId"], series["productId"]) != ("SUCCESS", 41690973, 18100004):
            raise ValueError
        points = series["vectorDataPoint"]
    except (KeyError, ValueError, TypeError) as error:
        raise QualityError(f"{CPI_SERIES}: unexpected Statistics Canada response") from error
    if not isinstance(points, list):
        raise QualityError(f"{CPI_SERIES}: Statistics Canada vectorDataPoint must be an array")

    observations = {}
    for row in points:
        try:
            month = date.fromisoformat(row["refPer"])
            release = datetime.fromisoformat(row["releaseTime"]).date()
            if month.day != 1 or month_number(release) <= month_number(month):
                raise ValueError
            if month < HISTORY_START or release > as_of:
                continue
            value = Decimal(str(row["value"]))
            if (
                row["frequencyCode"] != 6 or row["scalarFactorCode"] != 0
                or not value.is_finite() or not 0 < value < 10**10 or value != round(value, 8)
            ):
                raise ValueError
        except (KeyError, ValueError, TypeError, InvalidOperation) as error:
            raise QualityError(f"{CPI_SERIES}: invalid reference month, release date or index") from error
        if month in observations:
            raise QualityError(f"{CPI_SERIES}: duplicate primary key for {month}")
        observations[month] = (value, release)

    if not observations or month_number(as_of) - month_number(max(observations)) > 2:
        raise QualityError(f"{CPI_SERIES}: missing or stale CPI (expected one of the two prior months)")
    first, latest = min(observations), max(observations)
    if month_number(latest) - month_number(first) + 1 != len(observations):
        raise QualityError(f"{CPI_SERIES}: missing reference month in source history")
    if not fixtures and first != HISTORY_START:
        raise QualityError(f"{CPI_SERIES}: source history does not reach {HISTORY_START}")

    stored_months = db.execute(
        "SELECT observed_on FROM observations WHERE series_id = ?", [CPI_SERIES]
    ).fetchall()
    if any(month not in observations for (month,) in stored_months):
        raise QualityError(f"{CPI_SERIES}: previously loaded reference month missing")
    db.executemany(
        "INSERT INTO incoming VALUES (?, ?, ?)",
        [(CPI_SERIES, month, value) for month, (value, _) in observations.items()],
    )
    stored_dates = dict(db.execute("SELECT * FROM cpi_release_dates").fetchall())
    release_changes = [
        (month, release) for month, (_, release) in observations.items()
        if stored_dates.get(month) != release
    ]
    if release_changes:
        db.executemany("INSERT OR REPLACE INTO cpi_release_dates VALUES (?, ?)", release_changes)
    print(
        f"PASS {CPI_SERIES}: unique months, complete history, valid releases, fresh monthly data "
        f"(latest {latest:%Y-%m}, released {observations[latest][1]}, {len(observations)} rows checked)"
    )
    return bool(release_changes)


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


def report_rows(db, as_of):
    latest = []
    for series, label in SERIES.items():
        day, value = db.execute(
            """
            SELECT observed_on, value FROM observations
            WHERE series_id = ? ORDER BY observed_on DESC LIMIT 1
            """,
            [series],
        ).fetchone()
        precision = ".2f" if series == "V39079" else ".4f"
        latest.append((label, str(day), "—", format(value, precision)))
    month, release, index = db.execute(
        """
        SELECT observed_on, source_release_date, value
        FROM observations JOIN cpi_release_dates ON reference_month = observed_on
        WHERE series_id = ? ORDER BY observed_on DESC LIMIT 1
        """,
        [CPI_SERIES],
    ).fetchone()
    latest.append(("All-items CPI (2002 = 100)", month.strftime("%Y-%m"), str(release), format(index, ".1f")))
    months = db.execute((ROOT / "monthly.sql").read_text(encoding="utf-8"), [as_of]).fetchall()
    return latest, months


def revision_history(db):
    return db.execute("""
        SELECT id, series_id, observed_on, previous_value, revised_value,
               epoch_us(detected_at)
        FROM revisions ORDER BY id
    """).fetchall()


def revision_backup_tag(db):
    revisions = revision_history(db)
    encoded = json.dumps(revisions, default=str, separators=(",", ":")).encode("utf-8")
    return "data-backup-v1-" + sha256(encoded).hexdigest()[:24]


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
    site = output / ("demo-report" if fixtures else "site")
    with duckdb.connect(str(output / db_name)) as db:
        db.execute("BEGIN")
        try:
            db.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))
            stage_observations(db, as_of, fixtures, reconcile)
            releases_changed = stage_cpi(db, as_of, fixtures)
            checked_at = datetime.now(timezone.utc)
            added, revised, unchanged = merge_observations(db, checked_at)
            backup_tag = revision_backup_tag(db)
            latest, months = report_rows(db, as_of)
            saved_content, saved_stamp = db.execute(
                "SELECT content, validated_at AT TIME ZONE 'UTC' FROM published_report"
            ).fetchone() or (None, None)
            validation_stamp = datetime.combine(as_of, time(12), timezone.utc) if fixtures else checked_at
            previous_stamp = saved_stamp.replace(tzinfo=timezone.utc) if saved_stamp else validation_stamp
            content, html = render_reports(latest, months, bool(fixtures), previous_stamp)
            if saved_content != content or not saved_stamp:
                content, html = render_reports(latest, months, bool(fixtures), validation_stamp)
                db.execute(
                    "INSERT OR REPLACE INTO published_report VALUES (true, ?, ?)",
                    [content, validation_stamp],
                )
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
        # Keep the database connection open through publication to retain the writer lock.
        report_written = write_report(output / report_name, content)
        if not fixtures:
            write_report(output / "monthly-report.md", versioned_monthly_report(months))
        site.mkdir(exist_ok=True)
        html_written = write_report(site / "index.html", html)
    result = {
        "inserted": added, "revised": revised, "unchanged": unchanged,
        "report_written": report_written, "html_written": html_written,
        "changed": bool(added or revised or releases_changed or report_written or html_written),
        "backup_tag": backup_tag, "checked_at": checked_at.isoformat(),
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
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
                summary.write("## Refresh failed\n\nSee the load step log for the error. This run did not deploy a report.\n")
        return 1
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as outputs:
            outputs.write(f"changed={str(result['changed']).lower()}\n")
            outputs.write(f"backup_tag={result['backup_tag']}\n")
            outputs.write(f"as_of={as_of.isoformat()}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(
                f"## Data quality checks passed\n\nValidated at {result['checked_at']}.\n\n"
                f"| Inserted | Revised | Unchanged |\n| ---: | ---: | ---: |\n"
                f"| {result['inserted']} | {result['revised']} | {result['unchanged']} |\n"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
