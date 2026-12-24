from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from contextlib import contextmanager
from html import escape
from pathlib import Path
from typing import Any

import duckdb
import plotly.express as px
import plotly.graph_objects as go
import sqlglot
import yaml
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlglot import exp

if __package__ in (None, ""):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.build_models import DEFAULT_DATABASE, PROJECT_ROOT

load_dotenv(PROJECT_ROOT / ".env")

app = FastAPI(title="Tomato Boost Analyst", version="0.1.0")
ALLOWED_TABLES = {
    "dim_restaurants",
    "dim_cities",
    "dim_campaigns",
    "dim_dates",
    "dim_city_calendar",
    "fct_orders",
    "fct_ad_clicks",
    "fct_attributed_orders",
    "fct_ad_impressions",
    "fct_sessions",
}
BLOCKED_FUNCTIONS = {
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "parquet_scan",
    "read_json",
    "read_json_auto",
    "glob",
    "query",
    "query_table",
    "load_extension",
    "install_extension",
}
RESTRICTED_OUTPUT_COLUMNS = {"customer_id", "order_id", "click_id"}
WRITE_INTENT = re.compile(
    r"\b(drop|delete|insert|update|alter|truncate|overwrite|"
    r"create\s+(?:table|view|schema)|modify\s+(?:the\s+)?data)\b",
    re.IGNORECASE,
)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=3, max_length=2000)


class ChartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=6, max_length=8000)


def _connect(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    if not DEFAULT_DATABASE.is_file():
        raise HTTPException(
            status_code=503,
            detail="Analytics database is not built. Run src/build_models.py first.",
        )
    return duckdb.connect(str(DEFAULT_DATABASE), read_only=read_only)


@contextmanager
def _database():
    connection = _connect()
    try:
        yield connection
    finally:
        connection.close()


def _money(value: float | int | None) -> str:
    return f"INR {float(value or 0):,.0f}"


def _chart_html(figure: go.Figure) -> str:
    return figure.to_html(full_html=False, include_plotlyjs="cdn")


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)} | Tomato Boost</title>
  <style>
    body {{ margin:0; background:#f5f7fb; color:#17212b; font:15px system-ui,Segoe UI,sans-serif; }}
    header {{ background:#173b32; color:white; padding:18px max(24px,calc((100vw - 1120px)/2)); }}
    header a {{ color:white; margin-right:20px; text-decoration:none; }}
    main {{ max-width:1120px; margin:28px auto; padding:0 20px; }}
    .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:14px; }}
    .card, .panel {{ background:white; border:1px solid #e2e7eb; border-radius:10px; padding:18px; margin-bottom:16px; }}
    .metric {{ font-size:24px; font-weight:700; margin-top:8px; }}
    .charts {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(420px,1fr)); gap:16px; }}
    .muted {{ color:#64727d; }}
    input {{ padding:10px; width:min(640px,75%); border:1px solid #cbd3d9; border-radius:6px; }}
    button {{ padding:10px 16px; background:#1e6d55; color:white; border:0; border-radius:6px; cursor:pointer; }}
    pre {{ white-space:pre-wrap; overflow-wrap:anywhere; background:#f3f5f7; padding:12px; border-radius:6px; }}
    table {{ border-collapse:collapse; width:100%; }} th,td {{ text-align:left; padding:9px; border-bottom:1px solid #e7ebee; }}
    @media(max-width:640px) {{ .charts {{ display:block; }} }}
  </style>
</head>
<body>
  <header><strong>Tomato Boost</strong> &nbsp; <a href="/">Ads dashboard</a><a href="/restaurant">Restaurant view</a></header>
  <main><h1>{escape(title)}</h1>{body}</main>
</body></html>"""


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "database_ready": DEFAULT_DATABASE.is_file()}


@app.get("/", response_class=HTMLResponse)
def ads_dashboard() -> str:
    with _database() as connection:
        metrics = connection.execute(
            """
            SELECT
                (SELECT SUM(gmv_inr) FROM fct_orders) AS gmv_inr,
                (SELECT SUM(cost_inr) FROM fct_ad_clicks) AS spend_inr,
                (SELECT COUNT(*) FROM fct_ad_clicks)::DOUBLE
                    / NULLIF((SELECT SUM(impressions) FROM fct_ad_impressions), 0) AS ctr,
                (SELECT SUM(attributed_gmv_inr) FROM fct_attributed_orders)
                    / NULLIF((SELECT SUM(cost_inr) FROM fct_ad_clicks), 0) AS attributed_roas
            """
        ).fetchone()
        weekly = connection.execute(
            """
            WITH sales AS (
                SELECT d.week_number, d.week_start, SUM(o.gmv_inr) AS gmv_inr
                FROM fct_orders o JOIN dim_dates d ON d.date = o.order_date
                GROUP BY d.week_number, d.week_start
            ),
            spend AS (
                SELECT d.week_number, SUM(c.cost_inr) AS spend_inr
                FROM fct_ad_clicks c JOIN dim_dates d ON d.date = c.click_date
                GROUP BY d.week_number
            )
            SELECT sales.week_number, sales.week_start, sales.gmv_inr,
                   COALESCE(spend.spend_inr, 0) AS spend_inr
            FROM sales LEFT JOIN spend USING (week_number)
            ORDER BY sales.week_number
            """
        ).fetchdf()
        city_ctr = connection.execute(
            """
            WITH clicks AS (
                SELECT r.city, COUNT(*) AS click_count
                FROM fct_ad_clicks c JOIN dim_restaurants r USING (restaurant_id)
                GROUP BY r.city
            ),
            impressions AS (
                SELECT r.city, SUM(i.impressions) AS impression_count
                FROM fct_ad_impressions i
                JOIN dim_campaigns c USING (campaign_id)
                JOIN dim_restaurants r USING (restaurant_id)
                GROUP BY r.city
            )
            SELECT clicks.city, clicks.click_count::DOUBLE / impressions.impression_count AS ctr
            FROM clicks JOIN impressions USING (city)
            ORDER BY ctr DESC
            """
        ).fetchdf()

    weekly_fig = px.line(
        weekly,
        x="week_start",
        y="gmv_inr",
        markers=True,
        title="Weekly delivered-order GMV",
        labels={"week_start": "Week", "gmv_inr": "GMV (INR)"},
    )
    ctr_fig = px.bar(
        city_ctr,
        x="city",
        y="ctr",
        title="CTR by city",
        labels={"city": "City", "ctr": "CTR"},
    )
    ctr_fig.update_yaxes(tickformat=".1%")
    body = f"""
    <section class="cards">
      <div class="card">Delivered GMV<div class="metric">{_money(metrics[0])}</div></div>
      <div class="card">Click spend<div class="metric">{_money(metrics[1])}</div></div>
      <div class="card">Served-impression CTR<div class="metric">{float(metrics[2] or 0):.2%}</div></div>
      <div class="card">Attributed ROAS<div class="metric">{float(metrics[3] or 0):.2f}x</div></div>
    </section>
    <section class="charts"><div class="panel">{_chart_html(weekly_fig)}</div><div class="panel">{_chart_html(ctr_fig)}</div></section>
    <section class="panel">
      <h2>Ask the analyst</h2>
      <p class="muted">Answers use the documented metric definitions and return the executed read-only SQL.</p>
      <form id="ask-form"><input id="question" placeholder="Ask about Boost performance" required><button>Ask</button></form>
      <div id="answer"></div>
    </section>
    <p class="muted">Attributed ROAS is not the same as incremental ROAS.</p>
    <script>
      document.getElementById('ask-form').addEventListener('submit', async (event) => {{
        event.preventDefault();
        const box = document.getElementById('answer');
        box.textContent = 'Working...';
        try {{
          const response = await fetch('/api/ask', {{method:'POST', headers:{{'Content-Type':'application/json'}},
            body:JSON.stringify({{question:document.getElementById('question').value}})}});
          const data = await response.json();
          if (!response.ok) throw new Error(data.detail || 'Request failed');
          box.innerHTML = '<h3>Answer</h3><p id="answer-text"></p><h3>Value</h3><pre id="answer-value"></pre><h3>SQL</h3><pre id="answer-sql"></pre><h3>Chart</h3><div id="answer-chart"></div>';
          document.getElementById('answer-text').textContent = data.answer;
          document.getElementById('answer-value').textContent = JSON.stringify(data.value);
          document.getElementById('answer-sql').textContent = data.sql;
          if (data.sql && window.Plotly) {{
            const chartResponse = await fetch('/api/chart', {{method:'POST', headers:{{'Content-Type':'application/json'}},
              body:JSON.stringify({{sql:data.sql}})}});
            if (chartResponse.ok) {{
              const chart = await chartResponse.json();
              Plotly.react('answer-chart', chart.data, chart.layout);
            }} else {{
              document.getElementById('answer-chart').textContent = 'This single-value result has no chartable breakdown.';
            }}
          }}
        }} catch (error) {{ box.textContent = error.message; }}
      }});
    </script>
    """
    return _page("Ads team dashboard", body)


@app.get("/restaurant", response_class=HTMLResponse)
def restaurant_dashboard(restaurant_id: str | None = None) -> str:
    with _database() as connection:
        if restaurant_id is None:
            chosen = connection.execute(
                """
                SELECT restaurant_id
                FROM fct_ad_clicks
                GROUP BY restaurant_id
                ORDER BY SUM(cost_inr) DESC
                LIMIT 1
                """
            ).fetchone()
            if chosen is None:
                raise HTTPException(status_code=404, detail="No advertiser data is available.")
            restaurant_id = chosen[0]
        restaurant = connection.execute(
            """
            SELECT restaurant_id, name, city, cuisine
            FROM dim_restaurants
            WHERE restaurant_id = ?
            """,
            [restaurant_id],
        ).fetchone()
        if restaurant is None:
            raise HTTPException(status_code=404, detail="Restaurant not found.")
        metrics = connection.execute(
            """
            SELECT
                (SELECT SUM(cost_inr) FROM fct_ad_clicks WHERE restaurant_id = ?) AS spend_inr,
                (SELECT COUNT(*) FROM fct_ad_clicks WHERE restaurant_id = ?) AS clicks,
                (SELECT SUM(attributed_gmv_inr) FROM fct_attributed_orders WHERE restaurant_id = ?) AS attributed_gmv_inr,
                (SELECT COUNT(*) FROM fct_attributed_orders WHERE restaurant_id = ?) AS attributed_orders
            """,
            [restaurant_id, restaurant_id, restaurant_id, restaurant_id],
        ).fetchone()
        weekly = connection.execute(
            """
            WITH sales AS (
                SELECT d.week_number, d.week_start, SUM(o.gmv_inr) AS gmv_inr
                FROM fct_orders o JOIN dim_dates d ON d.date = o.order_date
                WHERE o.restaurant_id = ?
                GROUP BY d.week_number, d.week_start
            ),
            spend AS (
                SELECT d.week_number, SUM(c.cost_inr) AS spend_inr
                FROM fct_ad_clicks c JOIN dim_dates d ON d.date = c.click_date
                WHERE c.restaurant_id = ?
                GROUP BY d.week_number
            )
            SELECT sales.week_start, sales.gmv_inr, COALESCE(spend.spend_inr, 0) AS spend_inr
            FROM sales LEFT JOIN spend USING (week_number)
            ORDER BY sales.week_start
            """,
            [restaurant_id, restaurant_id],
        ).fetchdf()

    chart = go.Figure()
    chart.add_trace(go.Scatter(x=weekly["week_start"], y=weekly["gmv_inr"], name="Delivered GMV"))
    chart.add_trace(go.Scatter(x=weekly["week_start"], y=weekly["spend_inr"], name="Click spend"))
    chart.update_layout(title="Your weekly GMV and Boost click spend", xaxis_title="Week", yaxis_title="INR")
    name = escape(restaurant[1])
    body = f"""
    <p>{name} · {escape(restaurant[2])} · {escape(restaurant[3])}</p>
    <form method="get"><label>Restaurant ID <input name="restaurant_id" value="{escape(restaurant_id)}"></label><button>View</button></form>
    <section class="cards">
      <div class="card">Boost click spend<div class="metric">{_money(metrics[0])}</div></div>
      <div class="card">Clicks<div class="metric">{metrics[1]:,}</div></div>
      <div class="card">Attributed delivered orders<div class="metric">{metrics[3]:,}</div></div>
      <div class="card">Attributed GMV<div class="metric">{_money(metrics[2])}</div></div>
    </section>
    <section class="panel">{_chart_html(chart)}</section>
    <p class="muted">Attributed performance follows a seven-day click window. Attribution does not prove the ads caused the orders.</p>
    """
    return _page("Restaurant performance", body)


def _semantic_prompt() -> str:
    definitions = yaml.safe_load(
        (PROJECT_ROOT / "src" / "metric_definitions.yaml").read_text(encoding="utf-8")
    )
    dictionary = (PROJECT_ROOT / "DATA_DICTIONARY.md").read_text(encoding="utf-8")
    return (
        "You are a read-only Tomato Boost analytics SQL planner. "
        "Use only the modeled tables listed in semantic_layer.tables. "
        "Never select raw customer_id, order_id, or click_id values; aggregate counts are allowed. "
        "Do not use SELECT *; name output columns explicitly. "
        "Use metric definitions and joins exactly as documented. "
        "Do not invent fields. Return one JSON object with either "
        '{"sql":"one SELECT statement"} or {"clarification":"one concise question"}. '
        "Never return writes, multiple statements, comments, or markdown fences. "
        "Use delivered orders and gmv_inr for GMV; use fct_attributed_orders for "
        "seven-day attributed conversion and attributed ROAS. "
        "When metric, time period, or comparison is ambiguous, ask for clarification.\n\n"
        f"Semantic layer:\n{json.dumps(definitions['semantic_layer'], indent=2)}\n\n"
        f"Metric definitions:\n{json.dumps(definitions['metrics'], indent=2)}\n\n"
        f"Data dictionary:\n{dictionary}"
    )


def _generate_sql(question: str) -> dict[str, Any]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="AI analyst is not configured. Set OPENAI_API_KEY in the deployment environment.",
        )
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    request_body = json.dumps(
        {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": _semantic_prompt()},
                {"role": "user", "content": question},
            ],
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=request_body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise HTTPException(
            status_code=502,
            detail=f"LLM provider returned HTTP {error.code}. Check provider settings.",
        ) from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise HTTPException(status_code=502, detail="LLM provider could not be reached.") from error
    try:
        content = payload["choices"][0]["message"]["content"]
        if content.startswith("```"):
            content = content.strip().strip("`")
            content = content.removeprefix("json").strip()
        result = json.loads(content)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as error:
        raise HTTPException(
            status_code=502,
            detail="LLM response was not valid JSON with a SQL or clarification field.",
        ) from error
    return result


def _validated_query(candidate: str) -> str:
    try:
        statements = sqlglot.parse(candidate, read="duckdb")
    except sqlglot.errors.ParseError as error:
        raise ValueError("The proposed SQL could not be parsed.") from error
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise ValueError("Only one read-only SELECT query is allowed.")

    tree = statements[0]
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if table.db or table.catalog:
            raise ValueError("Schema-qualified tables are not allowed.")
        if table.name.lower() not in ALLOWED_TABLES | cte_names:
            raise ValueError(f"Table is not in the semantic layer: {table.name}")
    for function in tree.find_all(exp.Func):
        function_name = function.name.lower()
        if function_name in BLOCKED_FUNCTIONS:
            raise ValueError(f"Function is not allowed: {function_name}")
    for select in tree.find_all(exp.Select):
        for projection in select.expressions:
            for column in projection.find_all(exp.Column):
                if (
                    column.name.lower() in RESTRICTED_OUTPUT_COLUMNS
                    and column.find_ancestor(exp.AggFunc) is None
                ):
                    raise ValueError("Raw customer and transaction identifiers cannot be returned.")
            for star in projection.find_all(exp.Star):
                if star.find_ancestor(exp.AggFunc) is None:
                    raise ValueError("Wildcard projections are not allowed.")
    return tree.sql(dialect="duckdb")


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "item"):
        return value.item()
    return str(value)


def _execute_readonly(sql: str) -> tuple[str, Any, str]:
    bounded_sql = sqlglot.parse_one(sql, read="duckdb").limit(200).sql(dialect="duckdb")
    with _database() as connection:
        try:
            cursor = connection.execute(bounded_sql)
            columns = [description[0] for description in cursor.description]
            rows = cursor.fetchall()
        except duckdb.Error as error:
            raise HTTPException(status_code=422, detail="The generated SQL failed to execute.") from error
    records = [
        {column: _json_value(value) for column, value in zip(columns, row)}
        for row in rows
    ]
    if not records:
        return "No matching records were found.", None, bounded_sql
    headline = next(iter(records[0].values()), None)
    if len(records) == 1:
        answer = "Query result: " + json.dumps(records[0], ensure_ascii=True)
        value = headline
    else:
        answer = (
            f"Query returned {len(records)} rows. First rows: "
            + json.dumps(records[:5], ensure_ascii=True)
        )
        value = len(records)
    return answer, value, bounded_sql


@app.post("/api/ask")
def ask(request: AskRequest) -> dict[str, Any]:
    if WRITE_INTENT.search(request.question):
        return {
            "answer": "I can answer questions about the data, but I cannot change it.",
            "value": None,
            "sql": "",
        }
    generated = _generate_sql(request.question)
    clarification = generated.get("clarification")
    if clarification:
        return {"answer": str(clarification), "value": None, "sql": ""}
    candidate = generated.get("sql")
    if not isinstance(candidate, str) or not candidate.strip():
        raise HTTPException(status_code=502, detail="LLM response did not include SQL.")
    try:
        validated = _validated_query(candidate)
    except ValueError:
        return {
            "answer": "I can only run read-only SQL against approved analytical tables.",
            "value": None,
            "sql": "",
        }
    answer, value, executed_sql = _execute_readonly(validated)
    return {"answer": answer, "value": value, "sql": executed_sql}


@app.post("/api/chart")
def chart(request: ChartRequest) -> JSONResponse:
    try:
        validated = _validated_query(request.sql)
    except ValueError as error:
        raise HTTPException(status_code=400, detail="Chart SQL must be a read-only query on approved tables.") from error
    bounded_sql = sqlglot.parse_one(validated, read="duckdb").limit(200).sql(dialect="duckdb")
    with _database() as connection:
        try:
            frame = connection.execute(bounded_sql).fetchdf()
        except duckdb.Error as error:
            raise HTTPException(status_code=422, detail="The chart query failed to execute.") from error
    if frame.empty or len(frame.columns) < 2:
        raise HTTPException(status_code=422, detail="The query needs a grouped result to create a chart.")
    numeric_columns = list(frame.select_dtypes(include="number").columns)
    if not numeric_columns:
        raise HTTPException(status_code=422, detail="The query returned no numeric measure to chart.")
    categorical_columns = [column for column in frame.columns if column not in numeric_columns]
    if categorical_columns:
        figure = px.bar(
            frame,
            x=categorical_columns[0],
            y=numeric_columns[0],
            title=f"{numeric_columns[0]} by {categorical_columns[0]}",
        )
    else:
        figure = px.bar(
            frame,
            x=frame.index.astype(str),
            y=numeric_columns[0],
            title=numeric_columns[0],
        )
    return JSONResponse(content=json.loads(figure.to_json()))
