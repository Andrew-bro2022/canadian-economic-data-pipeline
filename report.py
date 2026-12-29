"""Render the same economic indicators as Markdown and a standalone HTML report."""

from html import escape
import json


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

CHART_SCRIPT = """
const { months, series } = JSON.parse(document.getElementById("chart-data").textContent);
const charts = document.querySelectorAll(".trend-chart");
function draw(canvas, values) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width || !height) return;
  const dpi = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * dpi);
  canvas.height = Math.round(height * dpi);
  const ctx = canvas.getContext("2d");
  ctx.scale(dpi, dpi);
  const available = values.filter(value => value !== null);
  if (!available.length) {
    ctx.font = "14px system-ui";
    ctx.fillStyle = "#3c5364";
    ctx.fillText("No observations for this period", 16, 32);
    return;
  }

  const left = 57, right = width - 28, top = 15, bottom = height - 30;
  const min = Math.min(...available), max = Math.max(...available);
  const rawStep = (max - min || Math.max(Math.abs(max) * .08, .1)) / 3;
  const magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const step = [1, 2, 2.5, 5, 10].find(n => n * magnitude >= rawStep) * magnitude;
  const low = Math.floor(min / step), high = Math.max(low + 2, Math.ceil(max / step));
  const x = i => months.length === 1 ? (left + right) / 2 : left + i * (right - left) / (months.length - 1);
  const y = value => bottom - (value / step - low) * (bottom - top) / (high - low);
  const digits = Math.min(6, Math.max(0, 1 - Math.floor(Math.log10(step))));
  ctx.font = "12px system-ui";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let tick = low; tick <= high; tick++) {
    const position = y(tick * step);
    ctx.strokeStyle = tick === 0 ? "#9aadb9" : "#dae5ec";
    ctx.beginPath();
    ctx.moveTo(left, position);
    ctx.lineTo(right, position);
    ctx.stroke();
    ctx.fillStyle = "#3c5364";
    ctx.fillText((tick * step).toFixed(digits), left - 9, position);
  }
  ctx.textAlign = "center";
  const stride = width < 580 ? 4 : 2;
  months.forEach((month, i) => {
    const last = months.length - 1;
    if (i === last || (i % stride === 0 && last - i > stride / 2)) {
      ctx.fillText(month, x(i), bottom + 16);
    }
  });

  ctx.strokeStyle = ctx.fillStyle = canvas.dataset.color;
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  values.forEach((value, i) => {
    if (value === null) return;
    if (i === 0 || values[i - 1] === null) ctx.moveTo(x(i), y(value));
    else ctx.lineTo(x(i), y(value));
  });
  ctx.stroke();
  values.forEach((value, i) => {
    if (value === null) return;
    ctx.beginPath();
    ctx.arc(x(i), y(value), 3, 0, 2 * Math.PI);
    ctx.fill();
  });
}
charts.forEach((canvas, i) => {
  new ResizeObserver(() => draw(canvas, series[i])).observe(canvas);
});
"""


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


def trend_charts(rows):
    metrics = (
        ("Inflation · CPI year over year (%)", "#077568", 6),
        ("Monetary policy · month-end rate (%)", "#315da4", 1),
        ("Foreign exchange · month-end USD/CAD (CAD per USD)", "#9a4b26", 3),
    )
    by_month = {row[0].year * 12 + row[0].month - 1: row for row in rows}
    months = range(min(by_month), max(by_month) + 1) if by_month else range(0)
    payload = {"months": [f"{month // 12:04}-{month % 12 + 1:02}" for month in months], "series": []}
    cards = []
    for title, color, column in metrics:
        values = [by_month[month][column] if month in by_month else None for month in months]
        payload["series"].append([float(value) if value is not None else None for value in values])
        cards.append(
            f'<figure class="chart-card"><figcaption>{escape(title)}</figcaption>'
            f'<canvas class="trend-chart" data-color="{color}" role="img" aria-label="{escape(title)}" '
            'aria-describedby="chart-note">See the monthly data table below.</canvas></figure>'
        )
    return (
        '<section><h2>Monthly trends</h2>'
        '<p id="chart-note">Closed calendar months. Gaps indicate unavailable values. '
        '<a href="#monthly-data">View exact values in the monthly table</a>.</p>'
        + "\n".join(cards)
        + f'<script type="application/json" id="chart-data">{json.dumps(payload, allow_nan=False)}</script>'
    ) + "</section>"


def monthly_cells(months):
    return [
        (
            month.strftime("%Y-%m"), metric(rate, ".2f"), metric(rate_move, "+.0f"),
            metric(fx, ".4f"), metric(fx_move, "+.2f"), metric(cpi, ".1f"),
            metric(cpi_yoy, "+.2f"), release.isoformat() if release else "—",
        )
        for month, rate, rate_move, fx, fx_move, cpi, cpi_yoy, release in months
    ]


def versioned_monthly_report(months):
    headers = MONTHLY_HEADERS[:-1]
    rows = [row[:-1] for row in monthly_cells(months)]
    return "\n\n".join([
        "# Canadian Economic Trends · Monthly Report",
        markdown_table(headers, rows),
        "Closed calendar months. Rates and USD/CAD use month-end observations. "
        "CPI is Canada's all-items index and year-over-year change. Dashes mark unavailable values.",
    ]) + "\n"


def render_reports(latest, months, demo, validated_at):
    monthly = monthly_cells(months)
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

    blocks = (
        f"<section><h2>{sections[0][0]}</h2>{html_table(SOURCE_HEADERS, latest)}</section>"
        + trend_charts(months)
        + f'<section id="monthly-data"><h2>Closed-month data table</h2>{html_table(MONTHLY_HEADERS, monthly)}</section>'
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
  #chart-note {{ color: #3c5364; margin: 0 0 .85rem; }}
  .chart-card {{ margin: 0 0 .65rem; padding: .75rem .25rem .2rem; background: white;
                 border: 1px solid #cddbe4; border-radius: .55rem; }}
  .chart-card figcaption {{ margin-inline: .8rem; font-weight: 650; }}
  .trend-chart {{ display: block; width: 100%; height: 155px; }}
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
<script>{CHART_SCRIPT}</script>
</body>
</html>
"""
    return "\n\n".join(md) + "\n", html
