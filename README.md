# Canadian Economic Data Pipeline

Track Canadian inflation, monetary policy and the US dollar exchange rate in one monthly report. The pipeline combines daily Bank of Canada observations with Statistics Canada’s monthly CPI, records revisions in DuckDB, and preserves the last successful report when a quality check fails. Durable checkpoints retain the revision history if short-lived workflow artifacts expire.

[Live data report](https://andrew-bro2022.github.io/canadian-economic-data-pipeline/) · [Sample report](examples/demo-trends.md) · [Acceptance tests](tests/test_pipeline.py) · [Scheduled refresh](.github/workflows/refresh.yml)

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

### dbt analytics build

The dbt project reads the validated ingestion database and materializes a monthly model in a separate DuckDB file. It builds and tests the model, reconciles the most recent 12 closed months against the existing report SQL, and then exports all modeled months for Power BI.

From the repository root on Windows:

~~~powershell
python run.py
python -m venv output\analytics-venv
.\output\analytics-venv\Scripts\python.exe -m pip install -r analytics/requirements.txt
.\output\analytics-venv\Scripts\python.exe analytics\build.py
~~~

The CSV is written to `output/analytics/canada_economy_monthly.csv`. To reproduce the analytics build with the bundled synthetic data, run `python run.py --demo` and pass `--source output/demo.duckdb --output output/analytics-demo --as-of 2025-06-04` to `analytics/build.py`. The CI workflow checks this fixture build.

The refresh workflow validates the dbt model before staging updates. When Pages publishing is enabled, it publishes the CSV alongside the web report and compares both files with their live versions. [Power Query import definition](analytics/power_query.m) uses a configurable CSV location and explicit types for the dates and metrics.

### Power BI Desktop

Open [Canadian Economy.pbip](powerbi/Canadian%20Economy.pbip) from Power BI Desktop. The report has three monthly trend charts and one shared date range slicer. For a local build, use **Transform data → Manage Parameters**, set `CsvLocation` to the full path of your generated CSV, and refresh. After the first analytics deployment, the parameter can point to the Pages CSV at `https://andrew-bro2022.github.io/canadian-economic-data-pipeline/canada_economy_monthly.csv`. Power BI's local model cache and per-user settings are excluded from Git.

![Power BI Desktop showing monthly CPI, policy rate and USD/CAD](powerbi/preview.png)

*Power BI Desktop preview from the local dbt export through November 2026.*

### Ingestion and publishing

~~~mermaid
flowchart TB
    accTitle: Canadian Economic Data Pipeline
    accDescr: Daily rates and monthly CPI enter a validated DuckDB transaction. Committed data becomes Markdown and HTML reports, with optional GitHub Pages deployment. Failed checks preserve the last successful report.

    subgraph sources["Official data sources"]
        boc("Bank of Canada · Valet<br/>Daily policy rate and USD/CAD")
        statcan("Statistics Canada · WDS<br/>Monthly all-items CPI")
    end

    subgraph warehouse["Validated load and modeling · DuckDB transaction"]
        stage("Stage source observations<br/>Daily overlap · full CPI history")
        quality{"All series pass<br/>quality checks?"}
        merge[("Merge new and revised values<br/>Current observations · revision history")]
        model("Build the monthly report in SQL<br/>CPI year-over-year · policy rate and USD/CAD")
        commit(["Commit data and report text"])

        stage --> quality
        quality -->|Pass| merge --> model --> commit
    end

    subgraph publish["Report delivery"]
        export("Export changed report files<br/>Markdown · standalone HTML")
        snapshot("GitHub Actions<br/>Store changed snapshot")
        backup("GitHub Releases<br/>Back up revision history")
        pages("GitHub Pages · when enabled<br/>Deploy changed HTML")

        export --> snapshot
        export --> pages
        snapshot -->|New revision history| backup
    end

    boc --> stage
    statcan --> stage
    quality -. Fail .-> rollback("Roll back transaction<br/>Preserve the last successful report")
    commit --> export

    classDef source fill:#E8F1FC,stroke:#46739F,color:#123452,stroke-width:1.4px
    classDef process fill:#F0F4FA,stroke:#617A98,color:#19344E,stroke-width:1.4px
    classDef decision fill:#FFF3D7,stroke:#A66B15,color:#553405,stroke-width:1.6px
    classDef committed fill:#234968,stroke:#234968,color:#FFFFFF,stroke-width:1.4px
    classDef delivery fill:#E4F4EF,stroke:#337B6A,color:#163F37,stroke-width:1.4px
    classDef failure fill:#FBECE9,stroke:#A75347,color:#682E26,stroke-width:1.4px
    class boc,statcan source
    class stage,merge,model process
    class quality decision
    class commit committed
    class export,snapshot,backup,pages delivery
    class rollback failure
    style sources fill:none,stroke:#46739F,stroke-width:1px
    style warehouse fill:none,stroke:#617A98,stroke-width:1px
    style publish fill:none,stroke:#337B6A,stroke-width:1px
~~~

- **Incremental load.** Daily requests overlap the latest stored observation by 45 calendar days. Each run rechecks the small CPI history. The key is `(series_id, observed_on)`, where CPI uses the first day of its reference month. Only new keys and changed values are written. A revision records the prior value, new value, and UTC detection time. Run `python run.py --reconcile` to recheck the full daily history.
- **Quality checks.** All three series must pass value, key, coverage and freshness checks before commit. Daily values may lag by up to seven calendar days for closures and delays. CPI must cover consecutive reference months and reach one of the two previous calendar months, allowing for the publication lag. Transient source requests get up to two retries before the refresh fails.
- **Report.** [Monthly SQL](monthly.sql) uses the last available daily observation in each closed month. Rate moves compare consecutive months in basis points, FX moves compare consecutive months in percent, and CPI compares the same reference month a year earlier. Missing observations or comparison periods appear as a dash.
- **Trend charts.** The HTML report plots CPI year over year, the month-end policy rate and USD/CAD on aligned month axes. Unavailable values appear as gaps, and the monthly table lists exact values.
- **Observability.** The report lists the latest validated observation for each source and the UTC time its content was last validated for publication. An unchanged refresh leaves that report timestamp intact. Actions records the validation time in each successful run’s summary and the individual source checks in its load log.
- **Recovery.** Quality failures roll back the database transaction and preserve both report files. Each file is replaced atomically, and a successful retry repairs a missing or stale export from the committed data.

## Verification and automation

The bundled acceptance tests cover an unchanged rerun, daily and CPI revisions, CPI release cutoffs, missing reference months, and recovery from quality failures. A synthetic revision from 1.3700 to 1.4000 changes the May USD/CAD monthly move from −1.44% to +0.72% and leaves an audit row in DuckDB.

~~~text
Initial demo   inserted=22 revised=0  report_written=true
Same input     inserted=0  revised=0  report_written=false
Changed input  inserted=1  revised=1  report_written=true
~~~

After running the demo, run the suite with `.venv/bin/python -m unittest discover -s tests -v` on macOS or Linux, or `\.venv\Scripts\python.exe -m unittest discover -s tests -v` on Windows.

GitHub Actions runs the demo and acceptance tests on pushes and pull requests. The refresh workflow runs on weekdays at 22:35 UTC or on manual dispatch from the default branch. Monday runs recheck the full daily history. Successful refreshes save changed DuckDB and report files as 90-day Actions artifacts.

The [versioned monthly report](reports/monthly.md) is committed by GitHub Actions when its table changes after a successful validation. It records closed calendar months, so ordinary intramonth observations and refresh timestamps do not trigger commits. The live report continues to show the latest validated observations.

To publish the live report, set the repository’s Pages source to **GitHub Actions** and set the repository Actions variable `PUBLISH_REPORT` to `true`. The refresh deploys the HTML only after quality checks pass and when it differs from the live page. The database and generated files stay in workflow artifacts, with the HTML report also available through Pages.

## Backup and recovery

Run [Recovery drill](.github/workflows/recovery-drill.yml) from the Actions tab to restore the latest release checkpoint in an isolated runner directory. The run verifies the checkpoint against its revision tag, reconciles with the official sources, checks retained observations and revisions, and attaches the rebuilt reports. Its summary shows counts by series. The drill uses read-only repository access and leaves the live site and stored checkpoints intact.

The first successful refresh creates a GitHub prerelease checkpoint containing `economics.duckdb`. Subsequent checkpoints are created when the revision log changes. Each tag identifies the revision history in its database, so unchanged runs reuse the existing checkpoint. These are recovery assets and do not have the Actions artifact expiration window.

The workflow first restores the most recent available Actions artifact. When none remains, it downloads the latest published recovery checkpoint and reconciles the full source history before publishing again. If both stores are empty, it initializes from the source data. A failed download aborts the run so it cannot silently replace a database with an empty one.

| Recovery drill | Verified behavior |
| --- | --- |
| Record a synthetic USD/CAD revision from 1.3700 to 1.4000 | The report updates and the DuckDB checkpoint contains the first audit row. |
| Introduce a duplicate observation | The quality check fails and the prior successful HTML stays byte-for-byte intact. |
| Restore just the checkpoint into a fresh output directory and correct the input | A new observation and a second revision are loaded. Both audit rows survive and the HTML is regenerated. |
| Repeat the successful run with identical data | The change count returns to zero and both the report and checkpoint tag are reused. |

To replay the drill, run the acceptance suite above. To recover a live run locally, download `economics.duckdb` from the newest available checkpoint under [GitHub Releases](https://github.com/Andrew-bro2022/canadian-economic-data-pipeline/releases), put it in a new output directory, and run `python run.py --reconcile --output <directory>`.
