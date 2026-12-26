# Tomato Boost Ads Analysis

Analytics project for the six-month Tomato Boost dataset. Source files and
dataset documentation are in `raw/`; derived models and reports are generated
locally.

## Local setup (Windows PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Build and analyze

Run these from the project root:

```powershell
python src\build_models.py
python src\answer_questions.py
python src\analyze_incrementality.py
python src\analyze_week21.py
python src\create_readout.py
python -m pytest -q
```

The build creates `data/tomato.duckdb`. The 15-question answer table, causal
analysis, week-21 analysis, and two-page PDF are written to `outputs/`.

## Run the dashboards and API

```powershell
python -m uvicorn src.app:app --reload
```

- Ads dashboard: `http://127.0.0.1:8000/`
- Restaurant view: `http://127.0.0.1:8000/restaurant`
- Health check: `http://127.0.0.1:8000/health`
- Analyst API: `POST http://127.0.0.1:8000/api/ask` with `{"question":"..."}`
- Chart API: `POST http://127.0.0.1:8000/api/chart` with an approved read-only `sql` query

The API uses a read-only DuckDB connection and permits only SELECT queries
against modeled tables. The LLM integration is OpenAI-compatible but is not
configured by default. To enable it, copy `.env.example` to `.env` and set the
key locally; never commit `.env`. Without a key, `/api/ask` returns HTTP 503.
LLM calls send the question and schema/metric instructions, not the source rows.

## Zippto Night Owl Power BI report

Live report: <https://zippto-night-owl-dashboard-fx0f.onrender.com/>.

The four-page HTML recreation is in [`zippto_report/`](zippto_report/). It
includes the report's summarized model data in `data.json`; the original PBIX
file is excluded and is not published. The report data and HTML are public in
this repository. See [`zippto_report/README.md`](zippto_report/README.md) for
local preview and data-refresh instructions.

## Metric and analysis choices

See `src/metric_definitions.yaml` and `DATA_DICTIONARY.md`. Headline GMV counts
delivered merchandise value before discounts and excludes delivery fees.
Attributed ROAS is not incremental ROAS. The difference-in-differences estimate
uses the early city rollout and has only nine city clusters; its uncertainty is
material. The week-21 app-version comparison is observational, not proof of a
software defect.

## Docker

The Docker image includes `raw/`, builds the DuckDB models, and serves the
FastAPI app:

```powershell
docker build -t tomato-boost .
docker run --rm -p 8000:8000 --env-file .env tomato-boost
```

Do not publish the image with an API key embedded in it; configure secrets in
the hosting provider instead.
