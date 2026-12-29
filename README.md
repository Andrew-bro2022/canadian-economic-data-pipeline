# Canadian Economic Data Pipeline

Track Canadian inflation, monetary policy and the US dollar exchange rate in one monthly report. The pipeline combines daily Bank of Canada observations with Statistics Canada’s monthly CPI, records revisions in DuckDB, and preserves the last successful report when a quality check fails.

[Sample trend report](examples/demo-trends.md) · [Acceptance tests](tests/test_pipeline.py) · [Scheduled refresh](.github/workflows/refresh.yml)

## Run locally

From the project directory with Python 3.11 or later, run:

~~~sh
python run.py
~~~

The command creates a local virtual environment, installs pinned DuckDB, and writes `output/economics.duckdb`, `output/trends.md` and a standalone web report at `output/site/index.html`. The initial run needs PyPI, Bank of Canada and Statistics Canada access. No API key is needed.

Run the same command again to reuse the database. When the source values and report are unchanged, the summary reports zero inserts, zero revisions, and `"report_written": false`.

To reproduce the sample without calling either data source, run `python run.py --demo`. This uses bundled synthetic observations and writes `output/demo.duckdb`, `output/demo-trends.md` and `output/demo-report/index.html`.

## Source data

| Public series | Measure | Unit and frequency |
| --- | --- | --- |
| [V39079](https://www.bankofcanada.ca/valet/series/V39079/json) | Target for the overnight rate | Percent, business daily |
| [FXUSDCAD](https://www.bankofcanada.ca/valet/series/FXUSDCAD/json) | Daily average USD/CAD | Canadian dollars per US dollar, business daily |
| [V41690973](https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1810000401) | Canada all-items CPI, not seasonally adjusted | Index, 2002 = 100, monthly |

History starts in January 2017, the first year of the Bank’s current daily FX series. A USD/CAD value of 1.40 means one US dollar buys 1.40 Canadian dollars. Exchange rates are generally published by 16:30 Eastern on business days. See the [Valet API](https://www.bankofcanada.ca/valet/docs), [daily exchange rates](https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/) and [Bank of Canada terms of use](https://www.bankofcanada.ca/terms/).

CPI is retrieved from the [Statistics Canada Web Data Service](https://www.statcan.gc.ca/en/developers/wds/user-guide). The pipeline stores the reference month and the source release date separately. The release date comes from the current value’s `releaseTime` and may reflect a later update. The dataset represents currently available values and detected revisions.

## Architecture

~~~mermaid
flowchart TB
    source(["Bank of Canada Valet · Statistics Canada WDS<br/>V39079 · FXUSDCAD · V41690973"])

    subgraph transaction["DuckDB transaction"]
        extract["Fetch and stage observations<br/>Daily overlap · Monthly CPI history"]
        validate{"All series pass<br/>quality checks?"}
        merge["Upsert new and revised observations"]
        audit[("Revision history<br/>Prior value · New value · Detected at")]
        monthly["Compute monthly indicators<br/>Policy rate · USD/CAD · CPI year-over-year"]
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
    export --> report(["Markdown and HTML trend reports"])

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

- **Incremental load.** Daily requests overlap the latest stored observation by 45 calendar days. Each run rechecks the small CPI history. The key is `(series_id, observed_on)`, where CPI uses the first day of its reference month. Only new keys and changed values are written. A revision records the prior value, new value, and UTC detection time. Run `python run.py --reconcile` to recheck the full daily history.
- **Quality checks.** All three series must pass value, key, coverage and freshness checks before commit. Daily values may lag by up to seven calendar days for closures and delays. CPI must cover consecutive reference months and reach one of the two previous calendar months, allowing for the publication lag.
- **Report.** [Monthly SQL](monthly.sql) uses the last available daily observation in each closed month. Rate moves compare consecutive months in basis points, FX moves compare consecutive months in percent, and CPI compares the same reference month a year earlier. Missing observations or comparison periods appear as a dash.
- **Recovery.** Quality failures roll back the database transaction and preserve both report files. Each file is replaced atomically, and a successful retry repairs a missing or stale export from the committed data.

## Verification and automation

The bundled acceptance tests cover an unchanged rerun, daily and CPI revisions, CPI release cutoffs, missing reference months, and recovery from quality failures. A synthetic revision from 1.3700 to 1.4000 changes the May USD/CAD monthly move from −1.44% to +0.72% and leaves an audit row in DuckDB.

~~~text
Initial demo   inserted=22 revised=0  report_written=true
Same input     inserted=0  revised=0  report_written=false
Changed input  inserted=1  revised=1  report_written=true
~~~

After running the demo, run the suite with `.venv/bin/python -m unittest discover -s tests -v` on macOS or Linux, or `\.venv\Scripts\python.exe -m unittest discover -s tests -v` on Windows.

GitHub Actions runs the demo and acceptance tests on pushes and pull requests. The refresh workflow runs on weekdays at 22:35 UTC or on manual dispatch from the default branch. Monday runs recheck the full daily history. A successful refresh with changes uploads a DuckDB and report snapshot. The next refresh reuses the most recent retained snapshot. Snapshots expire after 90 days. If all snapshots expire, the workflow rebuilds current observations from the sources and earlier detected revisions are unavailable to that run.

To publish the live report, set the repository’s Pages source to **GitHub Actions** and set the repository Actions variable `PUBLISH_REPORT` to `true`. The refresh deploys the HTML only after quality checks pass and when it differs from the live page. The database and generated files stay in workflow artifacts, with the HTML report also available through Pages.
