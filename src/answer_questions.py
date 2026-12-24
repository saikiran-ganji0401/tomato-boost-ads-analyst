from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

import duckdb

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.build_models import DEFAULT_DATABASE, PROJECT_ROOT


QUESTION_SQL = {
    1: """
        SELECT SUM(gmv_inr) AS gmv_inr
        FROM fct_orders
    """,
    2: """
        SELECT COUNT(DISTINCT restaurant_id) AS restaurants
        FROM dim_campaigns
        WHERE start_date <= DATE '2026-10-04'
          AND end_date >= DATE '2026-04-06'
    """,
    3: """
        WITH clicks AS (
            SELECT COUNT(DISTINCT click_id) AS click_count
            FROM fct_ad_clicks
        ),
        impressions AS (
            SELECT SUM(impressions) AS impression_count
            FROM fct_ad_impressions
        )
        SELECT
            clicks.click_count::DOUBLE
                / NULLIF(impressions.impression_count, 0) AS ctr,
            clicks.click_count AS clicks,
            impressions.impression_count AS impressions
        FROM clicks
        CROSS JOIN impressions
    """,
    4: """
        SELECT
            COUNT(DISTINCT a.click_id)::DOUBLE
            / NULLIF((SELECT COUNT(*) FROM fct_ad_clicks), 0) AS click_to_order_share,
            COUNT(DISTINCT a.click_id) AS converted_clicks,
            (SELECT COUNT(*) FROM fct_ad_clicks) AS total_clicks
        FROM fct_attributed_orders a
    """,
    5: """
        SELECT SUM(cost_inr) AS ad_spend_inr
        FROM fct_ad_clicks
    """,
    6: """
        SELECT
            SUM(a.attributed_gmv_inr)
            / NULLIF((SELECT SUM(cost_inr) FROM fct_ad_clicks), 0) AS roas,
            SUM(a.attributed_gmv_inr) AS attributed_gmv_inr,
            (SELECT SUM(cost_inr) FROM fct_ad_clicks) AS ad_spend_inr
        FROM fct_attributed_orders a
    """,
    7: """
        WITH clicks AS (
            SELECT r.city, COUNT(*) AS click_count
            FROM fct_ad_clicks c
            JOIN dim_restaurants r USING (restaurant_id)
            GROUP BY r.city
        ),
        impressions AS (
            SELECT r.city, SUM(i.impressions) AS impression_count
            FROM fct_ad_impressions i
            JOIN dim_campaigns c USING (campaign_id)
            JOIN dim_restaurants r USING (restaurant_id)
            GROUP BY r.city
        )
        SELECT
            city.city,
            COALESCE(clicks.click_count, 0) AS clicks,
            COALESCE(impressions.impression_count, 0) AS impressions,
            COALESCE(clicks.click_count, 0)::DOUBLE
                / NULLIF(impressions.impression_count, 0) AS ctr
        FROM dim_cities city
        LEFT JOIN clicks USING (city)
        LEFT JOIN impressions USING (city)
        WHERE COALESCE(impressions.impression_count, 0) > 0
        ORDER BY ctr DESC, city.city
        LIMIT 1
    """,
    8: """
        WITH clicks AS (
            SELECT r.cuisine, COUNT(*) AS click_count
            FROM fct_ad_clicks c
            JOIN dim_restaurants r USING (restaurant_id)
            GROUP BY r.cuisine
        ),
        attributed AS (
            SELECT r.cuisine, COUNT(*) AS attributed_orders
            FROM fct_attributed_orders a
            JOIN dim_restaurants r USING (restaurant_id)
            GROUP BY r.cuisine
        )
        SELECT
            clicks.cuisine,
            COALESCE(attributed.attributed_orders, 0) AS attributed_orders,
            clicks.click_count AS clicks,
            COALESCE(attributed.attributed_orders, 0)::DOUBLE
                / NULLIF(clicks.click_count, 0) AS conversion_rate
        FROM clicks
        LEFT JOIN attributed USING (cuisine)
        ORDER BY conversion_rate DESC, clicks.cuisine
        LIMIT 1
    """,
    9: """
        WITH advertisers AS (
            SELECT DISTINCT
                r.restaurant_id,
                CASE
                    WHEN r.city IN ('Bengaluru', 'Hyderabad', 'Pune', 'Chennai')
                    THEN DATE '2026-06-01'
                    ELSE DATE '2026-07-27'
                END AS rollout_date
            FROM dim_campaigns c
            JOIN dim_restaurants r USING (restaurant_id)
        ),
        period_orders AS (
            SELECT
                CASE WHEN o.order_date < a.rollout_date THEN 'before' ELSE 'after' END AS period,
                o.order_id,
                o.gmv_inr
            FROM fct_orders o
            JOIN advertisers a USING (restaurant_id)
            WHERE o.status = 'delivered'
        )
        SELECT
            SUM(gmv_inr) FILTER (WHERE period = 'before')
                / NULLIF(COUNT(*) FILTER (WHERE period = 'before'), 0) AS before_aov_inr,
            SUM(gmv_inr) FILTER (WHERE period = 'after')
                / NULLIF(COUNT(*) FILTER (WHERE period = 'after'), 0) AS after_aov_inr,
            COUNT(*) FILTER (WHERE period = 'before') AS before_orders,
            COUNT(*) FILTER (WHERE period = 'after') AS after_orders
        FROM period_orders
    """,
    10: """
        WITH weekly_gmv AS (
            SELECT
                cal.week_number,
                cal.week_start,
                cal.week_end,
                SUM(COALESCE(o.gmv_inr, 0)) AS gmv_inr
            FROM dim_city_calendar cal
            LEFT JOIN fct_orders o
              ON o.city = cal.city AND o.order_date = cal.date
            WHERE cal.city = 'Kolkata'
            GROUP BY cal.week_number, cal.week_start, cal.week_end
        ),
        with_previous AS (
            SELECT
                *,
                LAG(gmv_inr) OVER (ORDER BY week_number) AS previous_week_gmv_inr
            FROM weekly_gmv
        )
        SELECT
            week_number,
            week_start,
            week_end,
            gmv_inr,
            previous_week_gmv_inr,
            previous_week_gmv_inr - gmv_inr AS fall_from_previous_week_inr
        FROM with_previous
        ORDER BY gmv_inr, week_number
        LIMIT 1
    """,
    11: """
        SELECT
            COUNT(*) AS order_attempts,
            COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled_orders,
            COUNT(*) FILTER (WHERE status = 'payment_failed') AS payment_failed_orders,
            COUNT(*) FILTER (WHERE status = 'cancelled')::DOUBLE / COUNT(*) AS cancelled_share,
            COUNT(*) FILTER (WHERE status = 'payment_failed')::DOUBLE / COUNT(*) AS payment_failed_share
        FROM fct_orders
    """,
    12: """
        SELECT
            r.restaurant_id,
            r.name AS restaurant_name,
            r.city,
            SUM(c.cost_inr) AS ad_spend_inr
        FROM fct_ad_clicks c
        JOIN dim_restaurants r USING (restaurant_id)
        GROUP BY r.restaurant_id, r.name, r.city
        ORDER BY ad_spend_inr DESC, r.restaurant_id
        LIMIT 1
    """,
    13: """
        WITH restaurant_spend AS (
            SELECT restaurant_id, SUM(cost_inr) AS spend_inr
            FROM fct_ad_clicks
            GROUP BY restaurant_id
            HAVING SUM(cost_inr) > 0
        ),
        ranked AS (
            SELECT
                spend_inr,
                ROW_NUMBER() OVER (ORDER BY spend_inr DESC, restaurant_id) AS spend_rank,
                COUNT(*) OVER () AS advertiser_count,
                SUM(spend_inr) OVER () AS total_spend_inr
            FROM restaurant_spend
        )
        SELECT
            SUM(spend_inr) FILTER (
                WHERE spend_rank <= CEIL(advertiser_count * 0.10)
            ) AS top_decile_spend_inr,
            MAX(total_spend_inr) AS total_spend_inr,
            SUM(spend_inr) FILTER (
                WHERE spend_rank <= CEIL(advertiser_count * 0.10)
            ) / NULLIF(MAX(total_spend_inr), 0) AS top_decile_share,
            MAX(advertiser_count) AS advertisers,
            CEIL(MAX(advertiser_count) * 0.10) AS top_decile_advertisers
        FROM ranked
    """,
    14: """
        WITH weekly AS (
            SELECT
                d.week_number,
                SUM(o.gmv_inr) AS gmv_inr
            FROM fct_orders o
            JOIN dim_dates d ON d.date = o.order_date
            WHERE d.week_number IN (20, 21)
            GROUP BY d.week_number
        ),
        comparison AS (
            SELECT
                MAX(gmv_inr) FILTER (WHERE week_number = 20) AS week_20_gmv_inr,
                MAX(gmv_inr) FILTER (WHERE week_number = 21) AS week_21_gmv_inr
            FROM weekly
        )
        SELECT
            week_20_gmv_inr,
            week_21_gmv_inr,
            week_21_gmv_inr - week_20_gmv_inr AS change_inr,
            (week_21_gmv_inr - week_20_gmv_inr)
                / NULLIF(week_20_gmv_inr, 0) AS change_share
        FROM comparison
    """,
    15: """
        SELECT COUNT(DISTINCT customer_id) AS distinct_customers
        FROM fct_attributed_orders
        WHERE customer_id IS NOT NULL
    """,
}


def _number(value: Any) -> float:
    return float(value or 0)


def _inr(value: Any) -> str:
    return f"INR {_number(value):,.2f}"


def _percent(value: Any) -> str:
    return f"{_number(value) * 100:.2f}%"


def _format_result(question_id: int, result: dict[str, Any]) -> tuple[str, Any]:
    if question_id == 1:
        return f"Delivered-order GMV is {_inr(result['gmv_inr'])}.", result["gmv_inr"]
    if question_id == 2:
        return f"{result['restaurants']} restaurants have a campaign record.", result["restaurants"]
    if question_id == 3:
        return (
            f"CTR is {_percent(result['ctr'])} "
            f"({result['clicks']:,} clicks / {result['impressions']:,} served impressions).",
            result["ctr"],
        )
    if question_id == 4:
        return (
            f"{_percent(result['click_to_order_share'])} of clicks were credited with at least one "
            f"delivered order ({result['converted_clicks']:,} of {result['total_clicks']:,}).",
            result["click_to_order_share"],
        )
    if question_id == 5:
        return f"Boost click spend is {_inr(result['ad_spend_inr'])}.", result["ad_spend_inr"]
    if question_id == 6:
        return (
            f"Attributed ROAS is {_number(result['roas']):.2f}x "
            f"({_inr(result['attributed_gmv_inr'])} attributed GMV / "
            f"{_inr(result['ad_spend_inr'])} spend).",
            result["roas"],
        )
    if question_id == 7:
        return (
            f"{result['city']} has the highest city CTR at {_percent(result['ctr'])} "
            f"({result['clicks']:,} clicks / {result['impressions']:,} impressions).",
            result["city"],
        )
    if question_id == 8:
        return (
            f"{result['cuisine']} has the highest attributed conversion rate at "
            f"{_percent(result['conversion_rate'])} "
            f"({result['attributed_orders']:,} delivered orders / {result['clicks']:,} clicks).",
            result["cuisine"],
        )
    if question_id == 9:
        change = _number(result["after_aov_inr"]) - _number(result["before_aov_inr"])
        relative = change / _number(result["before_aov_inr"]) if result["before_aov_inr"] else None
        return (
            f"For restaurants with a campaign record, delivered AOV was "
            f"{_inr(result['before_aov_inr'])} before city rollout and "
            f"{_inr(result['after_aov_inr'])} after rollout "
            f"({change:+,.2f} INR; {(_percent(relative) if relative is not None else 'n/a')}). "
            "This is descriptive, not a causal estimate.",
            relative,
        )
    if question_id == 10:
        previous = result["previous_week_gmv_inr"]
        fall = result["fall_from_previous_week_inr"]
        return (
            f"Kolkata's lowest week was week {result['week_number']} "
            f"({result['week_start']} to {result['week_end']}) at {_inr(result['gmv_inr'])}. "
            f"Versus the prior week, the change was {_inr(fall)} "
            f"(prior-week GMV {_inr(previous)}).",
            result["week_number"],
        )
    if question_id == 11:
        return (
            f"Cancelled: {_percent(result['cancelled_share'])} "
            f"({result['cancelled_orders']:,}/{result['order_attempts']:,}); "
            f"payment failed: {_percent(result['payment_failed_share'])} "
            f"({result['payment_failed_orders']:,}/{result['order_attempts']:,}).",
            None,
        )
    if question_id == 12:
        return (
            f"{result['restaurant_name']} ({result['restaurant_id']}, {result['city']}) spent "
            f"the most: {_inr(result['ad_spend_inr'])}.",
            result["restaurant_name"],
        )
    if question_id == 13:
        return (
            f"The top 10% of spend-positive advertisers "
            f"({result['top_decile_advertisers']} of {result['advertisers']}) account for "
            f"{_percent(result['top_decile_share'])} of spend "
            f"({_inr(result['top_decile_spend_inr'])} / {_inr(result['total_spend_inr'])}).",
            result["top_decile_share"],
        )
    if question_id == 14:
        direction = "increased" if _number(result["change_inr"]) >= 0 else "decreased"
        return (
            f"All-India GMV {direction} by {_inr(result['change_inr'])} "
            f"({_percent(result['change_share'])}) from week 20 "
            f"({_inr(result['week_20_gmv_inr'])}) to week 21 "
            f"({_inr(result['week_21_gmv_inr'])}).",
            result["change_share"],
        )
    if question_id == 15:
        return (
            f"{result['distinct_customers']:,} distinct known customers clicked a Boost ad "
            "and then placed a delivered order at that restaurant within 7 days.",
            result["distinct_customers"],
        )
    raise ValueError(f"No formatter configured for question {question_id}")


def build_answers(
    database_path: Path = DEFAULT_DATABASE,
    output_path: Path = PROJECT_ROOT / "outputs" / "answers.csv",
) -> list[dict[str, Any]]:
    if not database_path.is_file():
        raise FileNotFoundError(
            f"Database not found: {database_path}. Run src/build_models.py first."
        )
    question_file = PROJECT_ROOT / "raw" / "questions.md"
    questions: dict[int, str] = {}
    for line in question_file.read_text(encoding="utf-8").splitlines():
        number, separator, text = line.partition(". ")
        if separator and number.isdigit():
            questions[int(number)] = text.strip()
    if set(questions) != set(QUESTION_SQL):
        raise ValueError("Question list and SQL definitions must contain the same 15 IDs.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    answers = []
    with duckdb.connect(str(database_path), read_only=True) as connection:
        for question_id, query in QUESTION_SQL.items():
            cursor = connection.execute(query)
            columns = [column[0] for column in cursor.description]
            row = cursor.fetchone()
            if row is None:
                raise ValueError(f"Question {question_id} returned no result row.")
            result = dict(zip(columns, row))
            answer, value = _format_result(question_id, result)
            answers.append(
                {
                    "question_id": question_id,
                    "question": questions[question_id],
                    "answer": answer,
                    "value": value,
                    "sql": " ".join(query.split()),
                }
            )

    with output_path.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(
            output,
            fieldnames=["question_id", "question", "answer", "value", "sql"],
        )
        writer.writeheader()
        writer.writerows(
            {
                **answer,
                "value": json.dumps(answer["value"], default=str),
            }
            for answer in answers
        )
    return answers


if __name__ == "__main__":
    for answer in build_answers():
        print(f"{answer['question_id']:>2}. {answer['answer']}")
    print(f"\nSaved 15 answers with SQL to {PROJECT_ROOT / 'outputs' / 'answers.csv'}")
