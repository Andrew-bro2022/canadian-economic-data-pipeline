"""Build, reconcile and export the dbt monthly model."""

import argparse
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

import duckdb


PROJECT = Path(__file__).resolve().parent
ROOT = PROJECT.parent


def build(source, output, as_of):
    source = source.resolve(strict=True)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / "analytics.duckdb"
    if source == target or (target.exists() and target.samefile(source)):
        raise ValueError("The analytics database must be separate from the source database.")
    cli = Path(sys.executable).with_name("dbt.exe" if os.name == "nt" else "dbt")
    subprocess.run(
        [str(cli), "build", "--project-dir", str(PROJECT), "--profiles-dir", str(PROJECT),
         "--vars", json.dumps({"as_of": as_of.isoformat()})],
        env={**os.environ, "ECONOMICS_SOURCE_DB": str(source), "ECONOMICS_ANALYTICS_DB": str(target)},
        check=True,
    )
    with duckdb.connect(str(source), read_only=True) as db:
        legacy = db.execute((ROOT / "monthly.sql").read_text(encoding="utf-8"), [as_of]).fetchall()
    with duckdb.connect(str(target), read_only=True) as db:
        relation = "analytics.analytics.fct_canada_economy_monthly"
        current = db.execute(
            f"""select * from {relation}
                where month >= date_trunc('month', cast(? as date)) - interval '12 months'
                order by month desc limit 12""",
            [as_of],
        ).fetchall()
        if not current or legacy != current:
            raise ValueError("The dbt model differs from the existing monthly SQL or has no report rows.")
        result = db.execute(f"select * from {relation} order by month")
        columns = [column[0] for column in result.description]
        rows = result.fetchall()

    csv_path = output / "canada_economy_monthly.csv"
    with NamedTemporaryFile(dir=output, mode="w", encoding="utf-8", newline="", delete=False) as file:
        temp = Path(file.name)
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(
            [format(value, "f") if isinstance(value, Decimal) else value for value in row]
            for row in rows
        )
    try:
        if not csv_path.exists() or csv_path.read_bytes() != temp.read_bytes():
            os.replace(temp, csv_path)
    finally:
        temp.unlink(missing_ok=True)
    print(f"Reconciled {len(current)} report months. Exported {len(rows)} months to {csv_path}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "output" / "economics.duckdb")
    parser.add_argument("--output", type=Path, default=ROOT / "output" / "analytics")
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    args = parser.parse_args()
    build(args.source, args.output, args.as_of)
