# Canadian Economic Data Pipeline

Load two daily Bank of Canada series into DuckDB and produce a monthly view of Canadian monetary policy and the US dollar exchange rate. The pipeline captures corrections to previously loaded observations, validates each refresh, and preserves the last successful report when a quality check fails.

[Sample trend report](examples/demo-trends.md) · [Acceptance tests](tests/test_pipeline.py) · [Scheduled refresh](.github/workflows/refresh.yml)

## Run locally

From the project directory with Python 3.11 or later, run:

~~~sh
python run.py
~~~

The command creates a local virtual environment, installs pinned DuckDB, fetches the two public series, and writes the database and trend report under `output/`. The initial run needs access to PyPI and the Bank of Canada. No API key is needed.

Run the same command again to reuse the database. When the source values and report are unchanged, the summary reports zero inserts, zero revisions, and `"report_written": false`.

To reproduce the sample report without calling the Bank of Canada, run `python run.py --demo`. This uses bundled synthetic observations and writes `output/demo.duckdb` and `output/demo-trends.md`.

## Source data

| Bank of Canada Valet series | Measure | Unit and frequency |
| --- | --- | --- |
| [V39079](https://www.bankofcanada.ca/valet/series/V39079/json) | Target for the overnight rate | Percent, business daily |
| [FXUSDCAD](https://www.bankofcanada.ca/valet/series/FXUSDCAD/json) | Daily average USD/CAD | Canadian dollars per US dollar, business daily |

History starts in January 2017, the first year of the Bank’s current daily FX series. A USD/CAD value of 1.40 means one US dollar buys 1.40 Canadian dollars. Exchange rates are generally published by 16:30 Eastern on business days. See the [Valet API](https://www.bankofcanada.ca/valet/docs), [daily exchange rates](https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/) and [Bank of Canada terms of use](https://www.bankofcanada.ca/terms/).

## Architecture

~~~mermaid
flowchart TB
    source(["Bank of Canada Valet API<br/>V39079 · FXUSDCAD"])

    subgraph transaction["DuckDB transaction"]
        extract["Fetch and stage observations<br/>45-day overlap or full history"]
        validate{"Both series pass<br/>quality checks?"}
        merge["Upsert new and revised observations"]
        audit[("Revision history<br/>Prior value · New value · Detected at")]
        monthly["Compute month-end levels and moves<br/>Policy rate move in bp · USD/CAD move in %"]
        commit["Commit observations, revisions<br/>and report text"]

        extract --> validate
        validate -->|Pass| merge
        merge -->|Revised values| audit
        merge --> monthly --> commit
        audit --> commit
    end

    source --> extract
    validate -->|Fail| rollback["Roll back transaction<br/>Keep the last successful report"]
    commit -->|After commit| export["Compare report content<br/>Replace file only if different"]
    export --> report(["Markdown trend report"])

    classDef endpoint fill:#E0F2FE,stroke:#0369A1,color:#0C2940
    classDef decision fill:#FEF3C7,stroke:#A16207,color:#422006
    classDef state fill:#ECFDF5,stroke:#047857,color:#064E3B
    classDef failure fill:#FEE2E2,stroke:#B91C1C,color:#450A0A
    class source,report endpoint
    class validate decision
    class audit,commit state
    class rollback failure
    style transaction fill:none,stroke:#64748B
~~~

- **Incremental load.** After the initial load, each request starts 45 calendar days before that series’ latest stored date. The key is `(series_id, observed_on)`. Only new keys and changed values are written. A revision records the prior value, new value, and UTC detection time. Run `python run.py --reconcile` to check the full history for older revisions.
- **Quality checks.** Both series must pass key uniqueness, valid value, previously loaded date coverage, and freshness checks before a transaction commits. The latest observation must be at most seven calendar days old to allow for closures and publication delays. Date coverage flags gaps against previously loaded dates. It uses no independent holiday calendar for the first load.
- **Report.** The SQL shows up to 12 closed calendar months. Each month uses the last available observation for each series and compares it with the previous calendar month. Policy rate moves are in basis points and USD/CAD moves are percent changes. The current month is excluded from the monthly table. The latest daily values appear above it.
- **Recovery.** Quality failures roll back the database transaction and leave the last report available. The report text is stored with the committed observations and exported by atomic file replacement. A retry can restore the file after an interrupted export.

## Verification and automation

The bundled acceptance tests cover an unchanged rerun, a new observation and a correction in one batch, recovery from quality failures, and an older correction caught by full reconciliation. A synthetic revision from 1.3700 to 1.4000 changes the May USD/CAD monthly move from −1.44% to +0.72% and leaves an audit row in DuckDB.

~~~text
Initial demo   inserted=8  revised=0  report_written=true
Same input     inserted=0  revised=0  report_written=false
Changed input  inserted=1  revised=1  report_written=true
~~~

After running the demo, run the suite with `.venv/bin/python -m unittest discover -s tests -v` on macOS or Linux, or `\.venv\Scripts\python.exe -m unittest discover -s tests -v` on Windows.

GitHub Actions runs the demo and acceptance tests on pushes and pull requests. The refresh workflow runs on weekdays at 22:35 UTC or on manual dispatch from the default branch. Monday runs recheck the full history. A successful refresh with changes uploads a DuckDB and report snapshot. The next refresh reuses the latest retained snapshot. Snapshots expire after 90 days. If all snapshots expire, the workflow rebuilds current observations from Valet and earlier detected revisions are unavailable to that run.
