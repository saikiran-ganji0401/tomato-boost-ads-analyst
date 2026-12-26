import argparse
import json
from pathlib import Path

from pbixray import PBIXRay


TABLE_COLUMNS = {
    "vw_daily_city_performance": [
        "order_date",
        "city",
        "total_orders",
        "net_gmv",
        "night_orders",
        "day_orders",
    ],
    "vw_night_operations": [
        "order_date",
        "city",
        "daypart",
        "total_orders",
        "gross_merchandise_value",
        "on_time_orders",
        "refunded_gmv",
        "contribution_before_store_cost",
    ],
    "vw_night_city_profitability": [
        "order_date",
        "city",
        "night_orders",
        "contribution_before_store_cost",
        "fixed_night_store_cost",
        "contribution_after_store_cost",
    ],
    "vw_experiment_performance": [
        "experiment_group",
        "assigned_users",
        "total_night_orders",
        "night_orders_per_assigned_user",
        "night_order_conversion_percentage",
        "night_aov",
        "total_contribution_before_store_cost",
        "contribution_per_assigned_user",
    ],
    "vw_weekly_experiment_trends": [
        "experiment_week",
        "experiment_group",
        "total_night_orders",
        "night_orders_per_assigned_user",
        "weekly_conversion_percentage",
    ],
}


def main():
    parser = argparse.ArgumentParser(
        description="Export summarized report tables from a Power BI PBIX file."
    )
    parser.add_argument("pbix_path", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).with_name("data.json"),
    )
    args = parser.parse_args()

    if not args.pbix_path.is_file():
        parser.error(f"PBIX file does not exist: {args.pbix_path}")

    model = PBIXRay(str(args.pbix_path))
    available_tables = set(model.tables)
    missing_tables = set(TABLE_COLUMNS) - available_tables
    if missing_tables:
        raise ValueError(f"PBIX is missing expected tables: {sorted(missing_tables)}")

    tables = {}
    for table_name, columns in TABLE_COLUMNS.items():
        frame = model.get_table(table_name, columns=columns)
        missing_columns = set(columns) - set(frame.columns)
        if missing_columns:
            raise ValueError(
                f"{table_name} is missing expected columns: {sorted(missing_columns)}"
            )
        records = json.loads(
            frame[columns].to_json(orient="records", date_format="iso")
        )
        tables[table_name] = records

    dates = [
        record["order_date"][:10]
        for record in tables["vw_daily_city_performance"]
        if record["order_date"]
    ]
    if not dates:
        raise ValueError("PBIX daily performance table contains no dates.")

    payload = {
        "report": "Zippto | Night Owl",
        "dateRange": {"start": min(dates), "end": max(dates)},
        "tables": tables,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    print(
        f"Exported {sum(map(len, tables.values())):,} summarized rows "
        f"to {args.output}"
    )


if __name__ == "__main__":
    main()
