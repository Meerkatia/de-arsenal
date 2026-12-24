"""Seoul public bike (따릉이) station status into a Redpanda topic, for the streaming lab.

    uv run --with confluent-kafka python examples/streaming-lab/feed.py --mock --polls 12
    SEOUL_API_KEY=... uv run --with confluent-kafka python examples/streaming-lab/feed.py

Each poll reads every station once and writes one JSON message per station:
station_id, station_name, racks, bikes, lat, lon, observed_at_ms, feed.

- Real mode calls the Seoul Open Data API (`bikeList`, 1,000 stations a call, about 3 calls
  a poll). A plain key allows about 1,000 calls a day, so the default interval is 300 s
  (288 polls, about 860 calls a day). Public data only: nothing here is personal.
- `--mock` makes up the same shape for a fixed set of stations, with bikes drifting from poll
  to poll, and does not touch the network. `--polls N` stops after N polls; mock polls are
  stamped one minute apart from `--start-ms`, so 30 polls fill six 5-minute buckets at once.

Messages are keyed by station_id, so one station's readings stay in order on one partition.
Standard library plus confluent-kafka.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import urllib.request
from collections.abc import Iterator
from typing import Any

from confluent_kafka import Producer
from confluent_kafka.admin import AdminClient, NewTopic

API = "http://openapi.seoul.go.kr:8088/{key}/json/bikeList/{start}/{end}/"
PAGE = 1000
MOCK_STEP_MS = 60_000


def ensure_topic(bootstrap: str, topic: str, partitions: int) -> None:
    admin = AdminClient({"bootstrap.servers": bootstrap})
    if topic in admin.list_topics(timeout=10).topics:
        return
    for future in admin.create_topics([NewTopic(topic, partitions, 1)]).values():
        future.result()
    print(f"created topic {topic} with {partitions} partitions", file=sys.stderr)


def _int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def seoul_stations(key: str) -> Iterator[dict[str, Any]]:
    """Every station from the Seoul API, one page of 1,000 at a time."""

    start = 1
    while True:
        url = API.format(key=key, start=start, end=start + PAGE - 1)
        with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed http host
            body = json.load(response)
        status = body.get("rentBikeStatus")
        if status is None:
            # The API answers errors as {"CODE": ..., "MESSAGE": ...}; never print the key.
            result = body.get("RESULT", body)
            raise RuntimeError(f"Seoul API: {result.get('CODE')} {result.get('MESSAGE')}")
        rows = status.get("row", [])
        for row in rows:
            yield {
                "station_id": row.get("stationId"),
                "station_name": row.get("stationName"),
                "racks": _int(row.get("rackTotCnt")),
                "bikes": _int(row.get("parkingBikeTotCnt")),
                "lat": _float(row.get("stationLatitude")),
                "lon": _float(row.get("stationLongitude")),
            }
        if len(rows) < PAGE:
            return
        start += PAGE


class MockStations:
    """A fixed set of stations around Seoul whose bike counts drift between polls."""

    def __init__(self, count: int, seed: int) -> None:
        self.rng = random.Random(seed)
        self.stations = []
        for i in range(1, count + 1):
            racks = self.rng.choice([10, 15, 20, 30])
            self.stations.append(
                {
                    "station_id": f"ST-{i}",
                    "station_name": f"{i}. Mock station",
                    "racks": racks,
                    "bikes": self.rng.randint(0, racks),
                    "lat": round(37.45 + self.rng.random() * 0.2, 6),
                    "lon": round(126.85 + self.rng.random() * 0.3, 6),
                }
            )

    def poll(self) -> list[dict[str, Any]]:
        for station in self.stations:
            change = self.rng.randint(-3, 3)
            station["bikes"] = max(0, min(station["racks"], station["bikes"] + change))
        return [dict(s) for s in self.stations]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bootstrap", default=os.environ.get("KAFKA_BOOTSTRAP", "localhost:19092"))
    parser.add_argument("--topic", default="seoul.bike_status")
    parser.add_argument("--partitions", type=int, default=3)
    parser.add_argument("--mock", action="store_true", help="made-up stations, no network")
    parser.add_argument("--stations", type=int, default=300, help="mock stations")
    parser.add_argument("--seed", type=int, default=20261224)
    parser.add_argument("--interval", type=float, default=None, help="seconds between polls")
    parser.add_argument("--polls", type=int, default=0, help="stop after N polls (0: run on)")
    parser.add_argument("--start-ms", type=int, default=1_798_675_200_000, help="mock clock")
    args = parser.parse_args()

    key = os.environ.get("SEOUL_API_KEY", "")
    if not args.mock and not key:
        parser.error("set SEOUL_API_KEY, or pass --mock")
    interval = args.interval if args.interval is not None else (0.0 if args.mock else 300.0)

    ensure_topic(args.bootstrap, args.topic, args.partitions)
    producer = Producer({"bootstrap.servers": args.bootstrap, "linger.ms": 20})
    mock = MockStations(args.stations, args.seed) if args.mock else None
    polls = sent = 0
    while args.polls == 0 or polls < args.polls:
        if mock is not None:
            observed = args.start_ms + polls * MOCK_STEP_MS
            stations = mock.poll()
        else:
            observed = int(time.time() * 1000)
            stations = list(seoul_stations(key))
        for station in stations:
            message = {**station, "observed_at_ms": observed, "feed": "mock" if mock else "seoul"}
            producer.produce(
                args.topic,
                json.dumps(message, ensure_ascii=False).encode(),
                key=str(station["station_id"]).encode(),
            )
            sent += 1
        producer.flush()
        polls += 1
        print(f"poll {polls}: {len(stations)} stations, {sent} messages in total", file=sys.stderr)
        if args.polls and polls >= args.polls:
            break
        time.sleep(interval)
    print(json.dumps({"polls": polls, "messages": sent}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
