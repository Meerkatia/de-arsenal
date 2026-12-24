#!/usr/bin/env bash
# Streaming lab: Seoul bike feed -> Redpanda -> Hasta -> Iceberg -> Spark, checked through fons.
#
#   ./lab.sh all                 # up, mock feed (30 polls x 300 stations), stream, transform, check
#   ./lab.sh up | down | clean   # start / stop / stop and delete every volume
#   ./lab.sh feed [feed.py args] # --mock --polls 30 by default; SEOUL_API_KEY=... ./lab.sh feed --real
#   ./lab.sh stream [N]          # Hasta: topic -> lab.seoul.bike_status_raw, at most N batches (20)
#   ./lab.sh transform           # Spark SQL: sql/bike_station_5m.sql, then sql/bike_shortage.sql
#   ./lab.sh check               # check.py: exactly once, and Spark == DuckDB on the same SQL
#   ./lab.sh libra               # Libra: what changing the shortage threshold does, on Spark and in fons
#   ./lab.sh sql "<query>"       # fons sql against the lab (sources lab and spark)
#
# Needs Docker with compose, uv, and fons with the iceberg kind and the fons-spark plugin on
# PATH (or FONS=/path/to/fons). Everything listens on 127.0.0.1 only.
set -euo pipefail

LAB="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$LAB/../.." && pwd)"
export LAB_STATE_DIR="${LAB_STATE_DIR:-$LAB/.state}"
export KAFKA_BOOTSTRAP="${KAFKA_BOOTSTRAP:-localhost:19092}"
export LAB_CATALOG_URI="${LAB_CATALOG_URI:-http://localhost:8181}"
export LAB_S3_ENDPOINT="${LAB_S3_ENDPOINT:-http://localhost:9000}"
export LAB_S3_KEY="${LAB_S3_KEY:-lab}"
export LAB_S3_SECRET="${LAB_S3_SECRET:-lab-secret-change-me}"
export FONS_HOME="${FONS_HOME:-$LAB_STATE_DIR/fons}"
export FONS="${FONS:-fons}"
ICEBERG_VERSION="${ICEBERG_VERSION:-1.10.1}"
MAVEN_HOSTS=(https://repo1.maven.org/maven2 https://repo.maven.apache.org/maven2)
COMPOSE=(docker compose -f "$LAB/compose.yaml")

say() { printf '\n== %s\n' "$*" >&2; }

jars() {
  mkdir -p "$LAB/jars"
  for artifact in iceberg-spark-runtime-4.0_2.13 iceberg-aws-bundle; do
    local jar="$LAB/jars/$artifact-$ICEBERG_VERSION.jar"
    [[ -s "$jar" ]] && continue
    say "downloading $artifact $ICEBERG_VERSION"
    local path="org/apache/iceberg/$artifact/$ICEBERG_VERSION/$artifact-$ICEBERG_VERSION.jar" ok=""
    # Maven Central's CDN sometimes answers 404 for a file it has; try again, then the mirror.
    for attempt in 1 2 3 4 5 6; do
      local host="${MAVEN_HOSTS[$((attempt % 2))]}"
      if curl -fsSL --retry 3 -o "$jar.part" "$host/$path"; then ok=1; break; fi
      sleep "$attempt"
    done
    [[ -n "$ok" ]] || { echo "could not download $path" >&2; exit 1; }
    mv "$jar.part" "$jar"
  done
}

wait_for() {
  local what=$1; shift
  for _ in $(seq 1 90); do
    "$@" >/dev/null 2>&1 && return 0
    sleep 2
  done
  echo "$what is not ready after 3 minutes; see: docker compose -f $LAB/compose.yaml logs" >&2
  return 1
}

spark_ready() { "${COMPOSE[@]}" logs spark 2>/dev/null | grep -q 'Spark Connect server started'; }

fons_sources() {
  command -v "$FONS" >/dev/null || { echo "fons not found: install it, or set FONS=/path/to/fons" >&2; exit 2; }
  mkdir -p "$FONS_HOME"
  # ${VAR} stays in sources.yaml; fons reads the value from the environment at query time.
  "$FONS" rm lab >/dev/null 2>&1 || true
  "$FONS" rm spark >/dev/null 2>&1 || true
  "$FONS" add lab "iceberg+http://localhost:8181?warehouse=lab&data=s3://warehouse/&s3_endpoint=localhost:9000&s3_key_id=\${LAB_S3_KEY}&s3_secret=\${LAB_S3_SECRET}&s3_url_style=path&s3_use_ssl=false&s3_region=us-east-1" >/dev/null
  "$FONS" add spark "spark://localhost:15002" >/dev/null
}

cmd_up() {
  jars
  mkdir -p "$LAB_STATE_DIR"
  say "starting Redpanda, MinIO, the Iceberg REST catalog and Spark"
  "${COMPOSE[@]}" up -d --wait redpanda minio
  "${COMPOSE[@]}" up -d catalog spark
  wait_for "the Iceberg catalog" curl -sf "$LAB_CATALOG_URI/v1/config"
  wait_for "Spark Connect" spark_ready
  "${COMPOSE[@]}" ps --format '{{.Service}}\t{{.Status}}' >&2
}

cmd_feed() {
  local args=("$@")
  if [[ ${#args[@]} -eq 0 ]]; then args=(--mock --polls 30); fi
  if [[ "${args[0]}" == "--real" ]]; then args=("${args[@]:1}"); fi
  say "feed: ${args[*]:-Seoul API, every 300 s}"
  uv run --project "$REPO" --with confluent-kafka python "$LAB/feed.py" "${args[@]}"
}

cmd_stream() {
  local batches="${1:-20}"
  say "Hasta: seoul.bike_status -> lab.seoul.bike_status_raw (at most $batches batches)"
  uv run --project "$REPO" hasta run "$LAB/stream.yaml" --max-batches "$batches"
}

cmd_transform() {
  for model in bike_station_5m bike_shortage; do
    say "Spark: sql/$model.sql"
    "${COMPOSE[@]}" exec -T spark /opt/spark/bin/spark-sql --silent -f "/lab/sql/$model.sql" \
      2> >(grep -v -E 'WARN|^$|Spark Web UI|Spark master|Spark Connect' >&2 || true)
  done
}

cmd_check() {
  fons_sources
  say "check: exactly once, and Spark == DuckDB"
  uv run --project "$REPO" --with confluent-kafka python "$LAB/check.py"
}

cmd_libra() {
  fons_sources
  local before="$LAB/sql/bike_shortage.sql" after
  after="$(mktemp -d)/bike_shortage.sql"
  sed 's/min_bikes <= 2/min_bikes <= 4/' "$before" >"$after"
  for source in spark lab; do
    say "Libra on $source: shortage threshold 2 -> 4"
    uv run --project "$REPO" libra diff --before "$before" --after "$after" \
      --key station_id --source "$source" || true
  done
}

cmd_all() {
  cmd_up
  cmd_feed --mock --polls 30
  cmd_stream 20
  cmd_transform
  cmd_check
}

case "${1:-}" in
  up) cmd_up ;;
  feed) shift; cmd_feed "$@" ;;
  stream) shift; cmd_stream "$@" ;;
  transform) cmd_transform ;;
  check) cmd_check ;;
  libra) cmd_libra ;;
  sql) shift; fons_sources; "$FONS" sql "$@" ;;
  all) cmd_all ;;
  down) "${COMPOSE[@]}" down ;;
  clean) "${COMPOSE[@]}" down -v; rm -rf "$LAB_STATE_DIR" ;;
  *) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
