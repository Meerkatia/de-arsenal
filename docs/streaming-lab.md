# Streaming lab: Seoul bike feed to Iceberg, Spark and fons

[한국어](streaming-lab.ko.md)

One command starts a small streaming platform on one machine and checks it end to end:

```text
Seoul bike feed ──► Redpanda ──► Hasta ──► Iceberg (REST catalog on MinIO) ──► Spark SQL
 (or --mock)        topic         offsets in its         lab.seoul.bike_status_raw     bike_station_5m
                    seoul.        checkpoint, one        one snapshot per batch        bike_shortage
                    bike_status   snapshot per batch            │                          │
                                                                └──── fons (DuckDB) ◄──────┘
                                                                      Libra: what a SQL change does
```

- **Feed** ([feed.py](../examples/streaming-lab/feed.py)): station status from the Seoul Open
  Data API (`bikeList`, public data, a key from data.seoul.go.kr), or `--mock` stations that
  need no network. One JSON message per station per poll, keyed by station.
- **Hasta** ([stream.yaml](../examples/streaming-lab/stream.yaml)): Kafka source into an
  Iceberg sink. Offsets live in Hasta's checkpoint; each batch is one Iceberg snapshot tagged
  with the batch id, so a runner killed after the commit does not append the batch twice.
- **Spark** ([sql/](../examples/streaming-lab/sql/)): Spark 4 with the Iceberg runtime,
  catalog `lab`. `bike_station_5m.sql` recomputes 5-minute buckets per station from the raw
  table; `bike_shortage.sql` keeps stations nearly empty in their latest bucket.
- **fons**: source `lab` is the same Iceberg catalog (`iceberg+http://...`), source `spark`
  is Spark Connect. Because the fons source and the Spark catalog share the name `lab`, one
  SQL file runs in both engines unchanged.
- **Check** ([check.py](../examples/streaming-lab/check.py)): every topic message is in the
  raw table exactly once, and Spark's tables equal DuckDB running the same SELECT through fons.
- **Libra**: `./lab.sh libra` changes the shortage threshold and reports what the change does,
  once on Spark and once in fons.

## Run it

You need Docker with Compose, [uv](https://docs.astral.sh/uv/), a checkout of this repository,
and fons with the `iceberg` kind and the `fons-spark` plugin on `PATH` (or `FONS=/path/to/fons`).

```bash
cd examples/streaming-lab
./lab.sh all        # up, mock feed (30 polls x 300 stations), stream, transform, check
./lab.sh libra      # what moving the shortage threshold from 2 to 4 bikes does
./lab.sh sql "select station_id, min_bikes from lab.seoul.bike_shortage order by 2 limit 5"
./lab.sh down       # stop (data kept); ./lab.sh clean deletes the volumes too
```

Result in a 4 vCPU cloud container, 2026-12-24 (first run, images already pulled):

```text
{"polls": 30, "messages": 9000}
{"committed": 3, "quarantined": 0, ...}
{"topic_messages": 9000, "raw_rows": 9000, "raw_distinct_offsets": 9000,
 "bike_station_5m_rows_spark": 1800, "bike_station_5m_rows_duckdb": 1800, "bike_station_5m_same": true,
 "bike_shortage_rows_spark": 94, "bike_shortage_rows_duckdb": 94, "bike_shortage_same": true, "ok": true}
```

`./lab.sh all` took 57 s. Idle memory: Spark 570 MB, catalog 215 MB, Redpanda 150 MB, MinIO
75 MB; `./lab.sh transform` starts a second Spark driver (1 GB cap) while it runs. Every image
has an `arm64` build, so the lab runs on an ARM server (Oracle Ampere) as well as on x86.

The first version of `bike_station_5m.sql` used `sum(bikes)` and the check failed: DuckDB sums
BIGINT into HUGEINT, which comes back as DOUBLE, while Spark keeps BIGINT. The file now casts
the sum. Pin result types in SQL meant to run on more than one engine.

## Real Seoul data

```bash
export SEOUL_API_KEY=...            # data.seoul.go.kr, 일반 인증키
./lab.sh feed --real                # every 300 s (about 860 API calls a day)
./lab.sh stream 1000000             # or run Hasta under a supervisor
```

A plain key allows about 1,000 calls a day; each poll takes about 3 calls (1,000 stations a
call), hence the 300 s default (`--interval`). The data is public. Do not put personal data
(app events, locations of users) in this lab's MinIO if the machine or bucket is shared.

## Writing the transforms

- One `CREATE OR REPLACE TABLE <catalog>.<namespace>.<table> USING iceberg AS SELECT ...` per
  file, with catalog-qualified names. Libra accepts such a file (it runs only the SELECT), and
  arche reads it: the lab's three tables show in arche's Data flow tab as raw → 5m → shortage.
  arche does not read Hasta's YAML yet, so the raw table shows as "comes from outside the
  repository".
- Use SQL both engines read the same way (`floor`, `CAST`, window functions), and cast
  aggregates to the type you want.

## Not covered

- The REST catalog is Apache's test fixture with a SQLite file on a volume: fine for a lab,
  not for a shared catalog. Point Hasta, Spark and fons at R2 Data Catalog, Polaris or
  Lakekeeper instead (only the URLs and keys change).
- Spark runs in local mode in one container. Spark on Kubernetes is the
  [Ballista lab](local-lab.md).
- No compaction or snapshot expiry job. A long-running append stream makes many small files;
  expire snapshots only for older batches than a crashed runner could replay.
