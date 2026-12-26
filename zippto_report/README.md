# Zippto Night Owl report

This is a static HTML recreation of the four-page Power BI report. It includes
the Executive Overview, Night Operations, Experiment Analysis, and CFO
Recommendations pages, with date and city filters where the source report
supports them.

Live report: <https://zippto-night-owl-dashboard-fx0f.onrender.com/>.

The published `data.json` contains only summarized rows extracted from the
embedded PBIX model. The original `.pbix` file is not included. The HTML report
and its aggregate data are public when deployed from this repository.

## Refresh the extracted data

Install the PBIX reader locally, then pass the original report file to the
extractor:

```powershell
python -m pip install pbixray
python zippto_report\extract_model.py "C:\path\to\Zippto_Night_Owl_Dashboard.pbix"
```

The extractor writes `zippto_report/data.json`. It exports only the report
tables and columns needed by the HTML charts and KPIs.

For a local preview:

```powershell
python -m http.server 8000 --directory zippto_report
```

Open `http://127.0.0.1:8000/`. The report loads Chart.js from jsDelivr.
