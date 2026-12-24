from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import duckdb
import numpy as np
import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.build_models import DEFAULT_DATABASE, PROJECT_ROOT


CITY_WEEK_SQL = """
WITH sales AS (
    SELECT
        o.city,
        d.week_number,
        SUM(o.gmv_inr) AS gmv_inr,
        COUNT(*) FILTER (WHERE o.status = 'delivered') AS delivered_orders
    FROM fct_orders o
    JOIN dim_dates d ON d.date = o.order_date
    WHERE d.week_number IN (20, 21)
    GROUP BY o.city, d.week_number
),
traffic AS (
    SELECT s.city, d.week_number, SUM(s.sessions) AS sessions
    FROM fct_sessions s
    JOIN dim_dates d ON d.date = s.date
    WHERE d.week_number IN (20, 21)
    GROUP BY s.city, d.week_number
)
SELECT
    sales.city,
    sales.week_number,
    sales.gmv_inr,
    sales.delivered_orders,
    traffic.sessions,
    sales.delivered_orders::DOUBLE / NULLIF(traffic.sessions, 0) AS conversion_rate,
    sales.gmv_inr / NULLIF(sales.delivered_orders, 0) AS aov_inr
FROM sales
JOIN traffic USING (city, week_number)
ORDER BY sales.city, sales.week_number
"""

APP_VERSION_SQL = """
WITH sessions AS (
    SELECT
        city,
        platform,
        app_version,
        d.week_number,
        SUM(s.sessions) AS sessions
    FROM fct_sessions s
    JOIN dim_dates d ON d.date = s.date
    WHERE d.week_number IN (20, 21)
    GROUP BY city, platform, app_version, d.week_number
),
orders AS (
    SELECT
        city,
        platform,
        app_version,
        d.week_number,
        COUNT(*) FILTER (WHERE o.status = 'delivered') AS delivered_orders,
        SUM(o.gmv_inr) AS gmv_inr
    FROM fct_orders o
    JOIN dim_dates d ON d.date = o.order_date
    WHERE d.week_number IN (20, 21)
    GROUP BY city, platform, app_version, d.week_number
)
SELECT
    COALESCE(s.city, o.city) AS city,
    COALESCE(s.platform, o.platform) AS platform,
    COALESCE(s.app_version, o.app_version) AS app_version,
    COALESCE(s.week_number, o.week_number) AS week_number,
    COALESCE(s.sessions, 0) AS sessions,
    COALESCE(o.delivered_orders, 0) AS delivered_orders,
    COALESCE(o.gmv_inr, 0) AS gmv_inr,
    COALESCE(o.delivered_orders, 0)::DOUBLE / NULLIF(s.sessions, 0) AS conversion_rate,
    COALESCE(o.gmv_inr, 0) / NULLIF(o.delivered_orders, 0) AS aov_inr
FROM sessions s
FULL OUTER JOIN orders o
  ON s.city = o.city
 AND s.platform = o.platform
 AND s.app_version = o.app_version
 AND s.week_number = o.week_number
"""

CALENDAR_SQL = """
SELECT
    week_number,
    SUM(rain_mm) AS rain_mm,
    SUM(CASE WHEN is_festival THEN 1 ELSE 0 END) AS festival_days
FROM dim_city_calendar
WHERE city = ? AND week_number IN (20, 21)
GROUP BY week_number
ORDER BY week_number
"""


def _row_dict(cursor: duckdb.DuckDBPyConnection, row: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip((column[0] for column in cursor.description), row))


def analyze_week21(
    database_path: Path = DEFAULT_DATABASE,
    output_dir: Path = PROJECT_ROOT / "outputs",
) -> dict[str, Any]:
    if not database_path.is_file():
        raise FileNotFoundError(f"DuckDB database not found: {database_path}")
    output_dir.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(database_path), read_only=True) as connection:
        city_weeks = connection.execute(CITY_WEEK_SQL).fetchdf()
        if city_weeks.empty:
            raise ValueError("No city-week observations found for weeks 20 and 21.")
        wide = city_weeks.pivot(index="city", columns="week_number")
        wide.columns = [f"{metric}_week_{week}" for metric, week in wide.columns]
        wide = wide.reset_index()
        wide["gmv_change_inr"] = wide["gmv_inr_week_21"] - wide["gmv_inr_week_20"]
        wide["sessions_change"] = wide["sessions_week_21"] - wide["sessions_week_20"]
        wide["orders_change"] = (
            wide["delivered_orders_week_21"] - wide["delivered_orders_week_20"]
        )
        wide = wide.sort_values(["gmv_change_inr", "city"])
        city = str(wide.iloc[0]["city"])

        metrics = {
            int(row["week_number"]): row
            for row in city_weeks[city_weeks["city"] == city].to_dict("records")
        }
        before, after = metrics[20], metrics[21]
        traffic_effect = (
            (after["sessions"] - before["sessions"])
            * before["conversion_rate"]
            * before["aov_inr"]
        )
        conversion_effect = (
            after["sessions"]
            * (after["conversion_rate"] - before["conversion_rate"])
            * before["aov_inr"]
        )
        aov_effect = (
            after["sessions"]
            * after["conversion_rate"]
            * (after["aov_inr"] - before["aov_inr"])
        )
        gmv_change = after["gmv_inr"] - before["gmv_inr"]
        if not np.isclose(traffic_effect + conversion_effect + aov_effect, gmv_change):
            raise ArithmeticError("Traffic/conversion/AOV decomposition does not reconcile to GMV.")

        app_versions = connection.execute(APP_VERSION_SQL).fetchdf()
        city_app_versions = app_versions[app_versions["city"] == city].copy()
        calendar_rows = connection.execute(CALENDAR_SQL, [city]).fetchall()
        calendar = {
            int(row[0]): {"rain_mm": float(row[1]), "festival_days": int(row[2])}
            for row in calendar_rows
        }

    city_app_versions.to_csv(output_dir / "week21_app_version_breakdown.csv", index=False)
    wide.to_csv(output_dir / "week21_city_decomposition.csv", index=False)

    control = city_app_versions[
        (city_app_versions["week_number"] == 21)
        & (city_app_versions["platform"] == "android")
        & (city_app_versions["app_version"] == "7.3.5")
    ]
    suspect = city_app_versions[
        (city_app_versions["week_number"] == 21)
        & (city_app_versions["platform"] == "android")
        & (city_app_versions["app_version"] == "7.4.0")
    ]
    version_benchmark: dict[str, Any] | None = None
    if not control.empty and not suspect.empty:
        control_row = control.iloc[0]
        suspect_row = suspect.iloc[0]
        expected_orders = suspect_row["sessions"] * control_row["conversion_rate"]
        order_shortfall = expected_orders - suspect_row["delivered_orders"]
        gmv_shortfall = order_shortfall * suspect_row["aov_inr"]
        version_benchmark = {
            "platform": "android",
            "comparison_app_version": "7.3.5",
            "suspect_app_version": "7.4.0",
            "comparison_conversion_rate": float(control_row["conversion_rate"]),
            "suspect_conversion_rate": float(suspect_row["conversion_rate"]),
            "suspect_sessions": int(suspect_row["sessions"]),
            "suspect_delivered_orders": int(suspect_row["delivered_orders"]),
            "estimated_order_shortfall": float(order_shortfall),
            "estimated_gmv_shortfall_inr": float(gmv_shortfall),
            "share_of_city_week_gmv_decline": float(gmv_shortfall / abs(gmv_change)),
            "interpretation": (
                "Benchmark estimate, not a causal effect: applies the same-city, same-week "
                "Android 7.3.5 conversion rate to Android 7.4.0 sessions."
            ),
        }

    summary = {
        "affected_city": city,
        "week_20": {
            "gmv_inr": float(before["gmv_inr"]),
            "sessions": int(before["sessions"]),
            "delivered_orders": int(before["delivered_orders"]),
            "conversion_rate": float(before["conversion_rate"]),
            "aov_inr": float(before["aov_inr"]),
        },
        "week_21": {
            "gmv_inr": float(after["gmv_inr"]),
            "sessions": int(after["sessions"]),
            "delivered_orders": int(after["delivered_orders"]),
            "conversion_rate": float(after["conversion_rate"]),
            "aov_inr": float(after["aov_inr"]),
        },
        "gmv_change_inr": float(gmv_change),
        "decomposition_inr": {
            "traffic": float(traffic_effect),
            "conversion": float(conversion_effect),
            "average_order_value": float(aov_effect),
        },
        "calendar": {"week_20": calendar.get(20), "week_21": calendar.get(21)},
        "app_version_benchmark": version_benchmark,
        "caveat": (
            "The version comparison is observational and may reflect differences in users "
            "or app-version assignment; no client-side error logs are present in the data."
        ),
    }
    (output_dir / "week21_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    return summary


if __name__ == "__main__":
    result = analyze_week21()
    print(json.dumps(result, indent=2))
