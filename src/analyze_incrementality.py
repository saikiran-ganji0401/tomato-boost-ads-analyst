from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

import duckdb
import pandas as pd
import statsmodels.formula.api as smf
from scipy.stats import t

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.build_models import DEFAULT_DATABASE, PROJECT_ROOT


EARLY_CITIES = {"Bengaluru", "Hyderabad", "Pune", "Chennai"}
FIRST_TREATED_WEEK = 9
LAST_CLEAN_CONTROL_WEEK = 16
CITY_COUNT = 9

PANEL_SQL = """
WITH sales AS (
    SELECT
        o.city,
        d.week_number,
        SUM(o.gmv_inr) AS gmv_inr,
        COUNT(*) FILTER (WHERE o.status = 'delivered') AS delivered_orders
    FROM fct_orders o
    JOIN dim_dates d ON d.date = o.order_date
    GROUP BY o.city, d.week_number
),
calendar AS (
    SELECT
        city,
        week_number,
        SUM(rain_mm) AS rain_mm,
        SUM(CASE WHEN is_festival THEN 1 ELSE 0 END) AS festival_days
    FROM dim_city_calendar
    GROUP BY city, week_number
)
SELECT
    c.city,
    c.week_number,
    COALESCE(s.gmv_inr, 0) AS gmv_inr,
    COALESCE(s.delivered_orders, 0) AS delivered_orders,
    c.rain_mm,
    c.festival_days
FROM calendar c
LEFT JOIN sales s USING (city, week_number)
ORDER BY c.city, c.week_number
"""


def _fit_clustered(frame: pd.DataFrame, formula: str):
    return smf.ols(formula, data=frame).fit(
        cov_type="cluster",
        cov_kwds={"groups": frame["city"], "use_correction": True},
        use_t=True,
    )


def _effect_summary(model, term: str, clusters: int) -> dict[str, float]:
    estimate = float(model.params[term])
    standard_error = float(model.bse[term])
    critical_value = float(t.ppf(0.975, df=clusters - 1))
    statistic = estimate / standard_error
    p_value = float(2 * t.sf(abs(statistic), df=clusters - 1))
    return {
        "estimate": estimate,
        "standard_error": standard_error,
        "ci_95_low": estimate - critical_value * standard_error,
        "ci_95_high": estimate + critical_value * standard_error,
        "p_value_t_clusters_minus_1_df": p_value,
    }


def _build_panel(
    database_path: Path,
) -> tuple[pd.DataFrame, float, float, float]:
    with duckdb.connect(str(database_path), read_only=True) as connection:
        panel = connection.execute(PANEL_SQL).fetchdf()
        spend = connection.execute(
            """
            SELECT SUM(cost_inr)
            FROM fct_ad_clicks c
            JOIN dim_restaurants r USING (restaurant_id)
            WHERE r.city IN ('Bengaluru', 'Hyderabad', 'Pune', 'Chennai')
              AND c.click_date BETWEEN DATE '2026-06-01' AND DATE '2026-07-26'
            """
        ).fetchone()[0]
        naive = connection.execute(
            """
            WITH attributed AS (
                SELECT SUM(a.attributed_gmv_inr) AS attributed_gmv_inr
                FROM fct_attributed_orders a
                JOIN fct_ad_clicks c USING (click_id)
                WHERE a.city IN ('Bengaluru', 'Hyderabad', 'Pune', 'Chennai')
                  AND c.click_date BETWEEN DATE '2026-06-01' AND DATE '2026-07-26'
            ),
            spend AS (
                SELECT SUM(cost_inr) AS spend_inr
                FROM fct_ad_clicks c
                JOIN dim_restaurants r USING (restaurant_id)
                WHERE r.city IN ('Bengaluru', 'Hyderabad', 'Pune', 'Chennai')
                  AND c.click_date BETWEEN DATE '2026-06-01' AND DATE '2026-07-26'
            )
            SELECT attributed.attributed_gmv_inr, spend.spend_inr
            FROM attributed CROSS JOIN spend
            """
        ).fetchone()
    panel["early_city"] = panel["city"].isin(EARLY_CITIES).astype(int)
    panel["post"] = (panel["week_number"] >= FIRST_TREATED_WEEK).astype(int)
    panel["treated_post"] = panel["early_city"] * panel["post"]
    return panel, float(spend or 0), float(naive[0] or 0), float(naive[1] or 0)


def analyze_incrementality(
    database_path: Path = DEFAULT_DATABASE,
    output_dir: Path = PROJECT_ROOT / "outputs",
) -> dict[str, Any]:
    if not database_path.is_file():
        raise FileNotFoundError(f"DuckDB database not found: {database_path}")
    output_dir.mkdir(parents=True, exist_ok=True)
    panel, treatment_spend, attributed_gmv, attributed_spend = _build_panel(database_path)

    clean = panel[panel["week_number"] <= LAST_CLEAN_CONTROL_WEEK].copy()
    clean["city"] = clean["city"].astype("category")
    clean["week_number"] = clean["week_number"].astype("category")
    city_clusters = clean["city"].nunique()
    if city_clusters != CITY_COUNT:
        raise ValueError(f"Expected {CITY_COUNT} city clusters, found {city_clusters}.")
    if set(clean.loc[clean["post"] == 1, "week_number"].astype(int)) != set(range(9, 17)):
        raise ValueError("The clean post period must include weeks 9 through 16.")

    effects: dict[str, Any] = {}
    for outcome in ("gmv_inr", "delivered_orders"):
        model = _fit_clustered(
            clean,
            f"{outcome} ~ treated_post + C(city) + C(week_number) + rain_mm + festival_days",
        )
        coefficient = _effect_summary(model, "treated_post", city_clusters)
        multiplier = len(EARLY_CITIES) * (LAST_CLEAN_CONTROL_WEEK - FIRST_TREATED_WEEK + 1)
        total_effect = coefficient["estimate"] * multiplier
        effects[outcome] = {
            **coefficient,
            "treated_city_weeks": multiplier,
            "estimated_total_increment": total_effect,
            "estimated_total_ci_95": [
                coefficient["ci_95_low"] * multiplier,
                coefficient["ci_95_high"] * multiplier,
            ],
        }

    pre = panel[panel["week_number"] < FIRST_TREATED_WEEK].copy()
    pre["city"] = pre["city"].astype("category")
    pre["week_number"] = pre["week_number"].astype("category")
    pre["week_index"] = pre["week_number"].astype(int)
    trend_model = _fit_clustered(
        pre,
        "gmv_inr ~ early_city:week_index + C(city) + C(week_number) + rain_mm",
    )
    pretrend = _effect_summary(trend_model, "early_city:week_index", city_clusters)

    gmv_effect = effects["gmv_inr"]
    incremental_roas = {
        "estimate": gmv_effect["estimated_total_increment"] / treatment_spend,
        "ci_95_low": gmv_effect["estimated_total_ci_95"][0] / treatment_spend,
        "ci_95_high": gmv_effect["estimated_total_ci_95"][1] / treatment_spend,
    }
    summary = {
        "design": "Early-city versus not-yet-launched-city difference-in-differences",
        "treatment_cities": sorted(EARLY_CITIES),
        "control_cities": sorted(set(panel["city"]) - EARLY_CITIES),
        "pre_period_weeks": [1, 8],
        "clean_post_period_weeks": [FIRST_TREATED_WEEK, LAST_CLEAN_CONTROL_WEEK],
        "treatment_date": "2026-06-01",
        "late_city_rollout_date": "2026-07-27",
        "city_clusters": int(city_clusters),
        "controls": ["city fixed effects", "week fixed effects", "rainfall", "festival days"],
        "inference": (
            "City-clustered standard errors with t critical values using 8 degrees of freedom; "
            "only nine city clusters, so intervals and p-values are approximate."
        ),
        "pretrend_differential_gmv_per_week": pretrend,
        "pretrend_specification": (
            "City and week fixed effects plus rainfall; festival days are omitted because "
            "they are collinear with fixed effects in the pre-period."
        ),
        "incremental_orders": effects["delivered_orders"],
        "incremental_gmv_inr": effects["gmv_inr"],
        "treatment_period_ad_spend_inr": treatment_spend,
        "incremental_roas": incremental_roas,
        "attributed_roas_same_click_window": (
            attributed_gmv / attributed_spend if attributed_spend else None
        ),
        "attributed_gmv_inr_same_click_window": attributed_gmv,
        "attributed_ad_spend_inr_same_click_window": attributed_spend,
        "interpretation": (
            "The DID coefficient is an intention-to-treat effect of city rollout availability, "
            "not the effect on restaurants that chose to advertise. The pretrend estimate is "
            "a diagnostic; a non-significant result does not prove parallel trends."
        ),
    }
    (output_dir / "incrementality_summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8"
    )
    panel.to_csv(output_dir / "incrementality_city_week_panel.csv", index=False)
    return summary


if __name__ == "__main__":
    print(json.dumps(analyze_incrementality(), indent=2))
