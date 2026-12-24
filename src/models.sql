CREATE OR REPLACE TABLE dim_restaurants AS
SELECT
    restaurant_id,
    name,
    city,
    cuisine,
    rating,
    avg_item_price,
    onboarded_at
FROM raw_restaurants;

CREATE OR REPLACE TABLE dim_cities AS
SELECT DISTINCT city
FROM dim_restaurants;

CREATE OR REPLACE TABLE dim_campaigns AS
SELECT
    campaign_id,
    restaurant_id,
    start_date,
    end_date,
    cpc_bid_inr,
    daily_budget_inr,
    objective
FROM raw_campaigns;

CREATE OR REPLACE TABLE dim_dates AS
SELECT
    date,
    CAST(FLOOR(DATE_DIFF('day', DATE '2026-04-06', date) / 7.0) + 1 AS INTEGER) AS week_number,
    CAST(DATE '2026-04-06' + CAST(FLOOR(DATE_DIFF('day', DATE '2026-04-06', date) / 7.0) AS INTEGER) * 7 AS DATE) AS week_start,
    CAST(DATE '2026-04-06' + CAST(FLOOR(DATE_DIFF('day', DATE '2026-04-06', date) / 7.0) AS INTEGER) * 7 + 6 AS DATE) AS week_end
FROM (SELECT DISTINCT date FROM raw_calendar);

CREATE OR REPLACE TABLE dim_city_calendar AS
SELECT
    c.city,
    c.date,
    d.week_number,
    d.week_start,
    d.week_end,
    c.rain_mm,
    c.is_festival,
    c.festival_name
FROM raw_calendar c
JOIN dim_dates d USING (date);

CREATE OR REPLACE TEMP VIEW stg_orders AS
SELECT
    o.order_id,
    o.restaurant_id,
    COALESCE(o.customer_id, MAX(o.customer_id) OVER (PARTITION BY o.order_id)) AS customer_id,
    r.city,
    o.city AS source_city,
    o.order_ts,
    CAST(o.order_ts AS DATE) AS order_date,
    o.platform,
    o.app_version,
    o.payment_method,
    o.items_value_inr,
    o.delivery_fee_inr,
    o.discount_inr,
    o.status
FROM raw_orders o
JOIN dim_restaurants r USING (restaurant_id);

CREATE OR REPLACE TABLE fct_orders AS
WITH ranked AS (
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY order_id
            ORDER BY (source_city = city) DESC, (customer_id IS NOT NULL) DESC, order_ts
        ) AS duplicate_rank
    FROM stg_orders
)
SELECT
    order_id,
    restaurant_id,
    customer_id,
    city,
    source_city,
    order_date,
    order_ts,
    platform,
    app_version,
    payment_method,
    items_value_inr,
    delivery_fee_inr,
    discount_inr,
    status,
    CASE WHEN status = 'delivered' THEN items_value_inr ELSE 0 END AS gmv_inr,
    CASE WHEN status = 'delivered' THEN items_value_inr - discount_inr ELSE 0 END AS net_merchandise_value_inr
FROM ranked
WHERE duplicate_rank = 1;

CREATE OR REPLACE TABLE fct_ad_clicks AS
SELECT
    click_id,
    restaurant_id,
    customer_id,
    campaign_id,
    CAST(click_ts AS DATE) AS click_date,
    click_ts,
    platform,
    cost_inr
FROM raw_clicks;

CREATE OR REPLACE TABLE fct_attributed_orders AS
WITH eligible_clicks AS (
    SELECT
        o.order_id,
        o.restaurant_id,
        o.customer_id,
        o.city,
        o.order_date,
        o.order_ts,
        o.gmv_inr,
        c.click_id,
        c.campaign_id,
        c.click_ts,
        ROW_NUMBER() OVER (
            PARTITION BY o.order_id
            ORDER BY c.click_ts DESC, c.click_id
        ) AS attribution_rank
    FROM fct_orders o
    JOIN fct_ad_clicks c
      ON c.restaurant_id = o.restaurant_id
     AND c.customer_id = o.customer_id
     AND c.click_ts <= o.order_ts
     AND c.click_ts >= o.order_ts - INTERVAL '7 days'
    WHERE o.status = 'delivered'
      AND o.customer_id IS NOT NULL
)
SELECT
    order_id,
    restaurant_id,
    customer_id,
    city,
    order_date,
    order_ts,
    gmv_inr AS attributed_gmv_inr,
    click_id,
    campaign_id,
    click_ts
FROM eligible_clicks
WHERE attribution_rank = 1;

CREATE OR REPLACE TABLE fct_ad_impressions AS
SELECT
    campaign_id,
    date,
    impressions,
    viewable_impressions
FROM raw_impressions;

CREATE OR REPLACE TABLE fct_sessions AS
SELECT
    city,
    date,
    platform,
    app_version,
    sessions
FROM raw_sessions;
