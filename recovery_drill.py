"""Restore a public checkpoint in an isolated directory and verify the result."""

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
from shutil import copy2

import duckdb

from pipeline import revision_backup_tag, revision_history, run


def counts(db):
    return dict(db.execute(
        "SELECT series_id, count(*) FROM observations GROUP BY series_id"
    ).fetchall())


def drill(checkpoint, tag, output):
    with duckdb.connect(str(checkpoint), read_only=True) as source:
        if revision_backup_tag(source) != tag:
            raise ValueError("Checkpoint revision history does not match the release tag.")
        original_counts = counts(source)
        original_revisions = revision_history(source)
    if not original_counts:
        raise ValueError("Checkpoint contains no observations.")

    output.mkdir()
    restored = output / "economics.duckdb"
    copy2(checkpoint, restored)
    result = run(output, datetime.now(timezone.utc).date(), reconcile=True)
    markdown = output / "trends.md"
    html = output / "site" / "index.html"
    with duckdb.connect(str(restored), read_only=True) as db:
        restored_counts = counts(db)
        restored_revisions = revision_history(db)
        report, = db.execute("SELECT content FROM published_report").fetchone()
    if any(restored_counts.get(series, 0) < count for series, count in original_counts.items()):
        raise ValueError("Recovered database lost observations from the checkpoint.")
    if restored_revisions[:len(original_revisions)] != original_revisions:
        raise ValueError("Recovered database lost or changed historical revisions.")
    if markdown.read_bytes() != report.encode("utf-8") or 'id="chart-data"' not in html.read_text(encoding="utf-8"):
        raise ValueError("The reports were not rebuilt correctly.")

    lines = [
        "## Recovery drill passed",
        "",
        f"Checkpoint {tag} was restored in an isolated directory and reconciled with the official sources.",
        "",
        "| Series | Checkpoint observations | Recovered observations |",
        "| --- | ---: | ---: |",
        *[
            f"| {series} | {original_counts.get(series, 0)} | {count} |"
            for series, count in sorted(restored_counts.items())
        ],
        "",
        f"Historical revisions preserved: **{len(original_revisions)}**. "
        f"New observations: **{result['inserted']}**. New revisions: **{result['revised']}**.",
        "",
        "Rebuilt and verified the Markdown and HTML reports.",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("tag")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    summary = drill(args.checkpoint, args.tag, args.output)
    print(summary, end="")
    if filename := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(filename, "a", encoding="utf-8") as file:
            file.write(summary)
