from pathlib import Path

import duckdb
import pytest

from src.build_models import PROJECT_ROOT, build_database


@pytest.fixture(scope="session")
def database_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    database = tmp_path_factory.mktemp("tomato-models") / "test.duckdb"
    build_database(database_path=database)
    return database


@pytest.fixture()
def connection(database_path: Path):
    con = duckdb.connect(str(database_path), read_only=True)
    try:
        yield con
    finally:
        con.close()


def _count(connection: duckdb.DuckDBPyConnection, query: str) -> int:
    return connection.execute(query).fetchone()[0]


@pytest.mark.parametrize(
    ("table", "keys"),
    [
        ("dim_restaurants", ["restaurant_id"]),
        ("dim_cities", ["city"]),
        ("dim_campaigns", ["campaign_id"]),
        ("dim_dates", ["date"]),
        ("dim_city_calendar", ["city", "date"]),
        ("fct_orders", ["order_id"]),
        ("fct_ad_clicks", ["click_id"]),
        ("fct_attributed_orders", ["order_id"]),
        ("fct_ad_impressions", ["campaign_id", "date"]),
        ("fct_sessions", ["city", "date", "platform", "app_version"]),
    ],
)
def test_model_keys_are_not_null_and_unique(
    connection: duckdb.DuckDBPyConnection,
    table: str,
    keys: list[str],
) -> None:
    key_expression = ", ".join(keys)
    assert _count(
        connection,
        f"SELECT COUNT(*) FROM {table} WHERE "
        + " OR ".join(f"{key} IS NULL" for key in keys),
    ) == 0
    assert _count(
        connection,
        f"""
        SELECT COUNT(*) FROM (
            SELECT {key_expression}
            FROM {table}
            GROUP BY {key_expression}
            HAVING COUNT(*) > 1
        )
        """,
    ) == 0


@pytest.mark.parametrize(
    "query",
    [
        """
        SELECT COUNT(*) FROM dim_campaigns c
        LEFT JOIN dim_restaurants r USING (restaurant_id)
        WHERE r.restaurant_id IS NULL
        """,
        """
        SELECT COUNT(*) FROM dim_city_calendar c
        LEFT JOIN dim_cities city USING (city)
        WHERE city.city IS NULL
        """,
        """
        SELECT COUNT(*) FROM dim_city_calendar c
        LEFT JOIN dim_dates d USING (date)
        WHERE d.date IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_orders f
        LEFT JOIN dim_restaurants d USING (restaurant_id)
        WHERE d.restaurant_id IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_ad_clicks f
        LEFT JOIN dim_restaurants d USING (restaurant_id)
        WHERE d.restaurant_id IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_ad_clicks f
        LEFT JOIN dim_campaigns d USING (campaign_id)
        WHERE d.campaign_id IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_attributed_orders a
        LEFT JOIN fct_ad_clicks c USING (click_id)
        WHERE c.click_id IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_ad_clicks f
        JOIN dim_campaigns c USING (campaign_id)
        WHERE f.restaurant_id <> c.restaurant_id
        """,
        """
        SELECT COUNT(*) FROM fct_ad_impressions f
        LEFT JOIN dim_campaigns d USING (campaign_id)
        WHERE d.campaign_id IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_orders f
        LEFT JOIN dim_city_calendar d ON f.city = d.city AND f.order_date = d.date
        WHERE d.city IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_sessions f
        LEFT JOIN dim_city_calendar d ON f.city = d.city AND f.date = d.date
        WHERE d.city IS NULL
        """,
        """
        SELECT COUNT(*) FROM fct_sessions f
        LEFT JOIN dim_cities d USING (city)
        WHERE d.city IS NULL
        """,
    ],
)
def test_fact_relationships_resolve(
    connection: duckdb.DuckDBPyConnection,
    query: str,
) -> None:
    assert _count(connection, query) == 0


def test_orders_are_deduplicated_and_city_is_canonical(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM raw_orders
        """,
    ) > _count(connection, "SELECT COUNT(*) FROM fct_orders")
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM fct_orders f
        JOIN dim_restaurants r USING (restaurant_id)
        WHERE f.city <> r.city
        """,
    ) == 0
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM fct_orders f
        WHERE f.customer_id IS NULL
          AND EXISTS (
              SELECT 1 FROM raw_orders r
              WHERE r.order_id = f.order_id AND r.customer_id IS NOT NULL
          )
        """,
    ) == 0


def test_measures_and_statuses_are_valid(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM fct_orders
        WHERE status NOT IN ('delivered', 'cancelled', 'payment_failed')
           OR items_value_inr < 0
           OR delivery_fee_inr < 0
           OR discount_inr < 0
        """,
    ) == 0
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM fct_ad_clicks WHERE cost_inr <= 0
        """,
    ) == 0
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM fct_ad_impressions
        WHERE impressions < 0
           OR viewable_impressions < 0
           OR viewable_impressions > impressions
        """,
    ) == 0
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM dim_campaigns
        WHERE end_date < start_date
           OR cpc_bid_inr < 0
           OR daily_budget_inr < 0
        """,
    ) == 0


def test_attribution_is_one_valid_click_per_delivered_order(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM fct_attributed_orders a
        JOIN fct_orders o USING (order_id)
        JOIN fct_ad_clicks c USING (click_id)
        WHERE o.status <> 'delivered'
           OR a.customer_id IS NULL
           OR o.restaurant_id <> c.restaurant_id
           OR o.customer_id <> c.customer_id
           OR c.click_ts > o.order_ts
           OR c.click_ts < o.order_ts - INTERVAL '7 days'
        """,
    ) == 0


def test_date_week_definition_is_consistent(
    connection: duckdb.DuckDBPyConnection,
) -> None:
    week = connection.execute(
        """
        SELECT week_start, week_end
        FROM dim_dates
        WHERE week_number = 21
        ORDER BY date
        LIMIT 1
        """
    ).fetchone()
    assert tuple(str(value) for value in week) == ("2026-08-24", "2026-08-30")
    assert _count(
        connection,
        """
        SELECT COUNT(*) FROM dim_dates
        WHERE week_end - week_start <> 6
        """,
    ) == 0


def test_metric_definitions_file_exists() -> None:
    assert (PROJECT_ROOT / "src" / "metric_definitions.yaml").is_file()
