-- Card payments per business type (대분류 / 중분류) and area, in 10-minute buckets: the
-- table to line up with Picca's benefit categories (카페, 편의점, 영화 ...). Spark SQL.
CREATE OR REPLACE TABLE lab.seoul.commerce_type_10m USING iceberg AS
WITH types AS (
  SELECT
    area,
    CAST(floor(observed_at_ms / 600000) AS BIGINT) * 600000 AS bucket_ms,
    explode(from_json(
      get_json_object(payload, '$.CMRCL_RSB'),
      'array<struct<RSB_LRG_CTGR:string,RSB_MID_CTGR:string,RSB_SH_PAYMENT_CNT:string>>'
    )) AS t
  FROM lab.seoul.commerce_status_raw
)
SELECT
  area,
  bucket_ms,
  t.RSB_LRG_CTGR AS category,
  t.RSB_MID_CTGR AS subcategory,
  max(CAST(t.RSB_SH_PAYMENT_CNT AS BIGINT)) AS payments_max
FROM types
GROUP BY area, bucket_ms, t.RSB_LRG_CTGR, t.RSB_MID_CTGR
