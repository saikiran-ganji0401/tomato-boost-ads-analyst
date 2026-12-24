from __future__ import annotations

import argparse
from pathlib import Path

import duckdb


PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "raw"
DEFAULT_DATABASE = PROJECT_ROOT / "data" / "tomato.duckdb"

SOURCE_FILES = {
    "orders": "orders.csv",
    "clicks": "ad_clicks.csv",
    "impressions": "ad_impressions.csv",
    "campaigns": "campaigns.csv",
    "restaurants": "restaurants.csv",
    "calendar": "calendar.csv",
    "sessions": "sessions.csv",
}

REQUIRED_COLUMNS = {
    "orders": {
        "order_id", "restaurant_id", "customer_id", "city", "order_ts",
        "platform", "app_version", "payment_method", "items_value_inr",
        "delivery_fee_inr", "discount_inr", "status",
    },
    "clicks": {
        "click_id", "restaurant_id", "customer_id", "click_ts",
        "campaign_id", "cost_inr", "platform",
    },
    "impressions": {"campaign_id", "date", "impressions", "viewable_impressions"},
    "campaigns": {
        "campaign_id", "restaurant_id", "start_date", "end_date",
        "cpc_bid_inr", "daily_budget_inr", "objective",
    },
    "restaurants": {
        "restaurant_id", "name", "city", "cuisine", "rating",
        "avg_item_price", "onboarded_at",
    },
    "calendar": {"date", "city", "rain_mm", "is_festival", "festival_name"},
    "sessions": {"city", "date", "platform", "app_version", "sessions"},
}

SOURCE_RELATIONSHIPS = {
    "orders reference a known restaurant": """
        SELECT COUNT(*) FROM raw_orders o
        LEFT JOIN raw_restaurants r USING (restaurant_id)
        WHERE r.restaurant_id IS NULL
    """,
    "campaigns reference a known restaurant": """
        SELECT COUNT(*) FROM raw_campaigns c
        LEFT JOIN raw_restaurants r USING (restaurant_id)
        WHERE r.restaurant_id IS NULL
    """,
    "clicks reference a known campaign": """
        SELECT COUNT(*) FROM raw_clicks c
        LEFT JOIN raw_campaigns p USING (campaign_id)
        WHERE p.campaign_id IS NULL
    """,
    "clicks reference a known restaurant": """
        SELECT COUNT(*) FROM raw_clicks c
        LEFT JOIN raw_restaurants r USING (restaurant_id)
        WHERE r.restaurant_id IS NULL
    """,
    "click restaurant matches campaign restaurant": """
        SELECT COUNT(*) FROM raw_clicks c
        JOIN raw_campaigns p USING (campaign_id)
        WHERE c.restaurant_id <> p.restaurant_id
    """,
    "impressions reference a known campaign": """
        SELECT COUNT(*) FROM raw_impressions i
        LEFT JOIN raw_campaigns c USING (campaign_id)
        WHERE c.campaign_id IS NULL
    """,
}


def _load_sources(connection: duckdb.DuckDBPyConnection, raw_dir: Path) -> None:
    for table, filename in SOURCE_FILES.items():
        path = raw_dir / filename
        if not path.is_file():
            raise FileNotFoundError(f"Required source file not found: {path}")
        connection.execute(
            f"""
            CREATE OR REPLACE TABLE raw_{table} AS
            SELECT * FROM read_csv_auto(?, sample_size=-1)
            """,
            [str(path)],
        )


def _validate_source_columns(connection: duckdb.DuckDBPyConnection) -> None:
    for table, required in REQUIRED_COLUMNS.items():
        actual = {
            row[0]
            for row in connection.execute(f"DESCRIBE raw_{table}").fetchall()
        }
        missing = sorted(required - actual)
        if missing:
            raise ValueError(f"raw_{table} is missing required columns: {missing}")


def _validate_source_relationships(connection: duckdb.DuckDBPyConnection) -> None:
    for label, query in SOURCE_RELATIONSHIPS.items():
        invalid_rows = connection.execute(query).fetchone()[0]
        if invalid_rows:
            raise ValueError(f"Source relationship failed: {label} ({invalid_rows} rows)")


def _validate_order_deduplication(connection: duckdb.DuckDBPyConnection) -> None:
    conflicts = connection.execute(
        """
        SELECT COUNT(*)
        FROM (
            SELECT order_id
            FROM stg_orders
            GROUP BY order_id
            HAVING COUNT(DISTINCT restaurant_id) > 1
                OR COUNT(DISTINCT customer_id) > 1
                OR COUNT(DISTINCT city) > 1
                OR COUNT(DISTINCT order_ts) > 1
                OR COUNT(DISTINCT platform) > 1
                OR COUNT(DISTINCT app_version) > 1
                OR COUNT(DISTINCT payment_method) > 1
                OR COUNT(DISTINCT items_value_inr) > 1
                OR COUNT(DISTINCT delivery_fee_inr) > 1
                OR COUNT(DISTINCT discount_inr) > 1
                OR COUNT(DISTINCT status) > 1
        )
        """
    ).fetchone()[0]
    if conflicts:
        raise ValueError(
            f"Found {conflicts} order IDs with conflicting transaction fields; "
            "refusing to deduplicate them."
        )


def build_database(
    raw_dir: Path = RAW_DIR,
    database_path: Path = DEFAULT_DATABASE,
) -> dict[str, int]:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = duckdb.connect(str(database_path))
    try:
        _load_sources(connection, raw_dir)
        _validate_source_columns(connection)
        _validate_source_relationships(connection)
        models_sql = (PROJECT_ROOT / "src" / "models.sql").read_text(encoding="utf-8")
        connection.execute(models_sql)
        _validate_order_deduplication(connection)

        model_tables = [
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
        ]
        return {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in model_tables
        }
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Tomato Boost DuckDB models.")
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help="Destination DuckDB file (default: data/tomato.duckdb).",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=RAW_DIR,
        help="Directory containing the source CSV files (default: raw/).",
    )
    args = parser.parse_args()
    counts = build_database(args.raw_dir, args.database)
    print(f"Built DuckDB models at {args.database}")
    for table, row_count in counts.items():
        print(f"{table}: {row_count:,} rows")


if __name__ == "__main__":
    main()
