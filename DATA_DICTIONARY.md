# Tomato Boost data dictionary

## Sources and grains

Source files live in `raw/` and are loaded unchanged into DuckDB tables named
`raw_*`. Models are created by `src/build_models.py` using `src/models.sql`.
The default database is `data/tomato.duckdb`.

| Model | Grain / key | Important fields and relationships |
|---|---|---|
| `dim_restaurants` | One row per `restaurant_id` | Restaurant name, canonical city, cuisine, rating, average item price, onboarding date. |
| `dim_cities` | One row per `city` | Canonical city names derived from restaurants. |
| `dim_campaigns` | One row per `campaign_id` | Campaign dates, restaurant, CPC bid, daily budget, objective. References `dim_restaurants`. |
| `dim_dates` | One row per `date` | Dataset-relative week number and Monday-to-Sunday week boundaries. Week 1 starts 2026-04-06. |
| `dim_city_calendar` | One row per `city`, `date` | Rain, festival flag/name, and week fields. |
| `fct_orders` | One row per distinct `order_id` | Order status, restaurant, customer when known, canonical city, order date/time, channel fields, and order values. References restaurant and city/date dimensions. |
| `fct_ad_clicks` | One row per `click_id` | Restaurant, campaign, customer, click date/time, platform, and actual `cost_inr`. References restaurant and campaign dimensions. |
| `fct_attributed_orders` | One row per attributed `order_id` | Nearest eligible prior click, campaign, customer, and delivered-order GMV under the seven-day same-customer/same-restaurant rule. References orders and clicks. |
| `fct_ad_impressions` | One row per `campaign_id`, `date` | Served and viewable impressions. References campaigns. |
| `fct_sessions` | One row per `city`, `date`, `platform`, `app_version` | Session count. References city/date calendar. |

## Cleaning rules

- Source CSVs are not edited. `fct_orders` removes repeated `order_id` rows only
  after verifying their transaction fields agree.
- For duplicate order IDs, a known customer ID is retained when the matching
  duplicate has a missing customer ID. Otherwise-missing customer IDs stay null.
- Order city is taken from the restaurant dimension. Source city remains
  available as `source_city` for lineage.
- `gmv_inr` is populated only for delivered orders and equals
  `items_value_inr`; it excludes delivery fees and discounts. The
  `net_merchandise_value_inr` sensitivity is `items_value_inr - discount_inr`
  for delivered orders.

## Metric definitions

See `src/metric_definitions.yaml` for the canonical metric definitions,
attribution window, rollout treatment, and analysis caveats.

- **Ad spend:** Sum of `fct_ad_clicks.cost_inr`.
- **CTR:** Unique clicks divided by served impressions. Viewable CTR is reported
  separately using `viewable_impressions`.
- **Conversion rate:** Delivered orders attributed under the documented
  click-matching rule divided by unique clicks.
- **Attributed ROAS:** Attributed delivered-order GMV divided by actual ad spend.
- **Incremental ROAS:** Difference-in-differences incremental delivered-order
  GMV divided by ad spend in the treatment period. This is distinct from
  attributed ROAS.
