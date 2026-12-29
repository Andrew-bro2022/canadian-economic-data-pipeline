"""Render the same economic indicators as Markdown and a standalone HTML report."""

from html import escape


TITLE = "Canadian Economic Trends"
DEMO_NOTICE = "Synthetic demo data for pipeline verification."
SOURCE_HEADERS = ("Indicator", "Latest observation", "Source release", "Value")
WORKFLOW_URL = "https://github.com/Andrew-bro2022/canadian-economic-data-pipeline/actions/workflows/refresh.yml"
MONTHLY_HEADERS = (
    "Month", "Policy rate (%)", "Rate move (bp)", "USD/CAD", "FX move (%)",
    "CPI index", "CPI YoY (%)", "CPI source release",
)
NOTES = (
    "Market series use the last available observation in each closed calendar month. "
    "Their moves compare consecutive months. A higher USD/CAD means more CAD per USD.",
    "CPI is Canada's all-items index (2002 = 100, not seasonally adjusted). "
    "Year-over-year change compares the same reference month a year earlier. "
    "The source release date is the date supplied with the current value and may reflect an update.",
    "A dash indicates an unavailable observation or comparison, including CPI awaiting release.",
)
SOURCES = (
    ("Bank of Canada Valet", "https://www.bankofcanada.ca/valet/docs"),
    ("Statistics Canada, table 18-10-0004-01", "https://www150.statcan.gc.ca/t1/tbl1/en/tv.action?pid=1810000401"),
)


def metric(value, spec):
    return "—" if value is None else format(value, spec)


def markdown_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def html_table(headers, rows):
    head = "".join(f'<th scope="col">{escape(header)}</th>' for header in headers)
    body = "\n".join(
        "<tr>" + f'<th scope="row">{escape(row[0])}</th>'
        + "".join(f"<td>{escape(cell)}</td>" for cell in row[1:]) + "</tr>"
        for row in rows
    )
    return f'<div class="table-frame"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def render_reports(latest, months, demo, validated_at):
    monthly = [
        (
            month.strftime("%Y-%m"), metric(rate, ".2f"), metric(rate_move, "+.0f"),
            metric(fx, ".4f"), metric(fx_move, "+.2f"), metric(cpi, ".1f"),
            metric(cpi_yoy, "+.2f"), release.isoformat() if release else "—",
        )
        for month, rate, rate_move, fx, fx_move, cpi, cpi_yoy, release in months
    ]
    sections = (
        ("Latest validated observations", SOURCE_HEADERS, latest),
        ("Closed-month trends", MONTHLY_HEADERS, monthly),
    )
    md = [f"# {TITLE}"]
    if demo:
        md.append(f"*{DEMO_NOTICE}*")
    stamp = validated_at.strftime("%Y-%m-%d %H:%M UTC")
    status = f"**Report validated** {stamp} · All three sources passed quality checks."
    if not demo:
        status += f" [Latest workflow runs]({WORKFLOW_URL})"
    md.append(status)
    for title, headers, rows in sections:
        md.extend((f"## {title}", markdown_table(headers, rows)))
    md.extend(NOTES)
    md.append("Sources: " + " · ".join(f"[{label}]({url})" for label, url in SOURCES))

    blocks = "\n".join(
        f"<section><h2>{title}</h2>{html_table(headers, rows)}</section>"
        for title, headers, rows in sections
    )
    notice = f'<p class="notice">{DEMO_NOTICE}</p>' if demo else ""
    runs = "" if demo else f'<a href="{WORKFLOW_URL}">Latest workflow runs</a>'
    notes = "".join(f"<p>{escape(note)}</p>" for note in NOTES)
    sources = " · ".join(f'<a href="{escape(url)}">{escape(label)}</a>' for label, url in SOURCES)
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE}</title>
<style>
  :root {{ color-scheme: light; background: #f5f7fa; color: #172a3a; }}
  body {{ margin: 0; font: 1rem/1.55 system-ui, sans-serif; }}
  header {{ background: #122c40; color: white; border-bottom: 4px solid #188979; }}
  h1 {{ margin: 0; font-size: clamp(2rem, 5vw, 3.25rem); line-height: 1.1; }}
  header p {{ margin: .75rem 0 0; color: #dce8ef; }}
  .wrap {{ max-width: 76rem; margin: auto; padding: 2rem clamp(1rem, 4vw, 3rem); }}
  section + section {{ margin-top: 2rem; }}
  h2 {{ margin: 0 0 .65rem; font-size: 1.25rem; }}
  .notice {{ display: inline-block; margin: 0 0 1.25rem; padding: .4rem .7rem; background: #fff0cc; }}
  .status {{ display: flex; flex-wrap: wrap; align-items: baseline; gap: .35rem 1rem; margin: 0 0 1.5rem;
             padding: .7rem .9rem; border-left: 4px solid #188979; background: #e8f4f0; color: #1c5146; }}
  .status time {{ font-variant-numeric: tabular-nums; }}
  .status a {{ margin-inline-start: auto; }}
  .table-frame {{ overflow-x: auto; border: 1px solid #cddbe4; border-radius: .55rem; background: white; }}
  table {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }}
  th, td {{ padding: .62rem .8rem; text-align: right; border-bottom: 1px solid #dce5eb; white-space: nowrap; }}
  thead {{ background: #e9f1f6; }}
  th:first-child {{ text-align: left; }}
  tbody tr:nth-child(even) {{ background: #f7fafc; }}
  tbody tr:last-child > * {{ border-bottom: 0; }}
  footer {{ margin-top: 1.75rem; color: #3c5364; font-size: .9rem; }}
  footer p {{ max-width: 90ch; }}
  a {{ color: #075e70; text-underline-offset: .18em; }}
</style>
</head>
<body>
<header><div class="wrap"><h1>{TITLE}</h1><p>Policy rates, exchange rates and consumer prices</p></div></header>
<main class="wrap">
{notice}
<div class="status"><strong>Report validated</strong> <time datetime="{validated_at.isoformat()}">{stamp}</time>
  <span>All three sources passed quality checks.</span> {runs}</div>
{blocks}
<footer>{notes}<p>{sources}</p></footer>
</main>
</body>
</html>
"""
    return "\n\n".join(md) + "\n", html
