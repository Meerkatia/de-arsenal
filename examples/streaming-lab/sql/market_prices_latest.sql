-- Everyday goods prices by market in the latest daily snapshot, to put a won value on a
-- discount. Spark SQL on the raw API record (M_NAME market, A_NAME item, A_UNIT, A_PRICE,
-- P_YEAR_MONTH as named on the provider page).
CREATE OR REPLACE TABLE lab.seoul.market_prices_latest USING iceberg AS
SELECT
  record_id,
  get_json_object(payload, '$.M_NAME') AS market,
  get_json_object(payload, '$.A_NAME') AS item,
  get_json_object(payload, '$.A_UNIT') AS unit,
  CAST(get_json_object(payload, '$.A_PRICE') AS BIGINT) AS price_won,
  get_json_object(payload, '$.P_YEAR_MONTH') AS year_month
FROM lab.seoul.market_prices_raw
WHERE observed_at_ms = (SELECT max(observed_at_ms) FROM lab.seoul.market_prices_raw)
