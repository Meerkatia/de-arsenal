-- Free spaces per public car park in 5-minute buckets (TPKCT total spaces, NOW_PRK_VHCL_CNT
-- cars parked, as named on the provider page). Spark SQL on the raw API record.
CREATE OR REPLACE TABLE lab.seoul.parking_free_5m USING iceberg AS
SELECT
  parking_id,
  CAST(floor(observed_at_ms / 300000) AS BIGINT) * 300000 AS bucket_ms,
  count(*) AS readings,
  max(CAST(get_json_object(payload, '$.TPKCT') AS INT)) AS spaces,
  min(CAST(get_json_object(payload, '$.TPKCT') AS INT)
      - CAST(get_json_object(payload, '$.NOW_PRK_VHCL_CNT') AS INT)) AS free_min
FROM lab.seoul.parking_status_raw
GROUP BY parking_id, CAST(floor(observed_at_ms / 300000) AS BIGINT) * 300000
