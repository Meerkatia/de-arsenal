# 스트리밍 실습: 서울 따릉이 피드에서 Iceberg, Spark, fons까지

[English](streaming-lab.md)

명령 하나로 한 대의 머신에 작은 스트리밍 플랫폼을 띄우고 처음부터 끝까지 검증합니다.

```text
따릉이 피드 ──► Redpanda ──► Hasta ──► Iceberg (MinIO 위 REST 카탈로그) ──► Spark SQL
 (또는 --mock)   토픽          오프셋은 자기       lab.seoul.bike_status_raw        bike_station_5m
                 seoul.        체크포인트에,       배치 하나 = 스냅샷 하나           bike_shortage
                 bike_status   배치마다 스냅샷 하나        │                          │
                                                          └──── fons (DuckDB) ◄──────┘
                                                                Libra: SQL 변경이 바꾸는 것
```

- **피드**([feed.py](../examples/streaming-lab/feed.py)): 서울 열린데이터광장 `bikeList` API(공공 데이터, data.seoul.go.kr 인증키)에서 대여소 상태를 읽거나, `--mock`으로 네트워크 없이 가짜 대여소를 만듭니다. 폴링마다 대여소 하나당 JSON 메시지 하나, 키는 대여소 ID입니다.
- **Hasta**([stream.yaml](../examples/streaming-lab/stream.yaml)): Kafka 소스에서 Iceberg 싱크로 바로 씁니다. 오프셋은 Hasta 체크포인트에 있고, 배치마다 배치 ID가 붙은 Iceberg 스냅샷 하나를 만들기 때문에 커밋 직후 죽은 러너가 같은 배치를 두 번 넣지 않습니다.
- **Spark**([sql/](../examples/streaming-lab/sql/)): Iceberg 런타임을 넣은 Spark 4, 카탈로그 이름 `lab`. `bike_station_5m.sql`은 원천 테이블에서 대여소별 5분 집계를 전부 다시 계산하고, `bike_shortage.sql`은 가장 최근 5분에 자전거가 거의 없는 대여소만 남깁니다.
- **fons**: 소스 `lab`은 같은 Iceberg 카탈로그(`iceberg+http://...`), 소스 `spark`는 Spark Connect입니다. fons 소스 이름과 Spark 카탈로그 이름이 둘 다 `lab`이라 SQL 파일 하나가 두 엔진에서 그대로 돕니다.
- **검증**([check.py](../examples/streaming-lab/check.py)): 토픽의 모든 메시지가 원천 테이블에 정확히 한 번 들어갔는지, Spark가 만든 테이블과 fons로 DuckDB에서 같은 SELECT를 돌린 결과가 같은지 봅니다.
- **Libra**: `./lab.sh libra`가 부족 기준을 바꾸고, 그 변경이 결과를 어떻게 바꾸는지 Spark에서 한 번, fons에서 한 번 보여 줍니다.

## 실행

Docker(Compose 포함), [uv](https://docs.astral.sh/uv/), 이 저장소 체크아웃, 그리고 `iceberg` 종류와 `fons-spark` 플러그인이 있는 fons가 `PATH`에 있어야 합니다(또는 `FONS=/path/to/fons`).

```bash
cd examples/streaming-lab
./lab.sh all        # 띄우기, 가짜 피드(30번 x 300개 대여소), 스트림, 변환, 검증
./lab.sh libra      # 부족 기준을 2대에서 4대로 바꾸면 무엇이 달라지는지
./lab.sh sql "select station_id, min_bikes from lab.seoul.bike_shortage order by 2 limit 5"
./lab.sh down       # 멈추기(데이터는 남음). ./lab.sh clean은 볼륨까지 지웁니다
```

2026-12-24, 4 vCPU 클라우드 컨테이너에서 처음 돌린 결과(이미지는 미리 받아 둠):

```text
{"polls": 30, "messages": 9000}
{"committed": 3, "quarantined": 0, ...}
{"topic_messages": 9000, "raw_rows": 9000, "raw_distinct_offsets": 9000,
 "bike_station_5m_rows_spark": 1800, "bike_station_5m_rows_duckdb": 1800, "bike_station_5m_same": true,
 "bike_shortage_rows_spark": 94, "bike_shortage_rows_duckdb": 94, "bike_shortage_same": true, "ok": true}
```

`./lab.sh all`은 57초 걸렸습니다. 대기 중 메모리는 Spark 570 MB, 카탈로그 215 MB, Redpanda 150 MB, MinIO 75 MB이고, `./lab.sh transform`이 도는 동안 Spark 드라이버가 하나 더(최대 1 GB) 뜹니다. 모든 이미지에 `arm64` 빌드가 있어 x86뿐 아니라 ARM 서버(Oracle Ampere)에서도 돕니다.

처음 만든 `bike_station_5m.sql`은 `sum(bikes)`를 썼고 검증이 실패했습니다. DuckDB는 BIGINT 합계를 HUGEINT로 만들어 DOUBLE로 돌려주고, Spark는 BIGINT로 둡니다. 지금은 합계를 CAST합니다. 여러 엔진에서 돌릴 SQL은 결과 타입을 SQL에서 고정하세요.

## 실제 서울 데이터

```bash
export SEOUL_API_KEY=...            # data.seoul.go.kr 일반 인증키
./lab.sh feed --real                # 300초마다(하루 API 호출 약 860번)
./lab.sh stream 1000000             # 또는 Hasta를 서비스 관리자 아래에서 계속 실행
```

일반 인증키는 하루 약 1,000번 호출할 수 있고, 폴링 한 번에 약 3번(호출당 대여소 1,000개)을 쓰므로 기본 간격이 300초입니다(`--interval`). 공공 데이터입니다. 머신이나 버킷을 다른 사람과 함께 쓴다면 이 실습의 MinIO에 개인 데이터(앱 이벤트, 사용자 위치)를 넣지 마세요.

## 변환 SQL 쓰는 법

- 파일 하나에 `CREATE OR REPLACE TABLE <카탈로그>.<네임스페이스>.<테이블> USING iceberg AS SELECT ...` 하나, 이름은 카탈로그까지 적습니다. Libra는 이런 파일을 받아 SELECT만 돌리고, arche는 이 파일을 읽어 데이터 흐름 탭에 원천 → 5분 집계 → 부족 목록 세 테이블을 그립니다. arche는 아직 Hasta YAML을 읽지 않아 원천 테이블은 "저장소 밖에서 오는 테이블"로 나옵니다.
- 두 엔진이 똑같이 읽는 SQL(`floor`, `CAST`, 윈도 함수)을 쓰고, 집계 결과는 원하는 타입으로 CAST합니다.

## 다루지 않는 것

- REST 카탈로그는 Apache의 테스트용 fixture이고 볼륨 위 SQLite 파일에 저장합니다. 실습에는 충분하지만 여럿이 쓰는 카탈로그로는 쓰지 마세요. Hasta, Spark, fons를 R2 Data Catalog, Polaris, Lakekeeper로 돌리면 됩니다(주소와 키만 바뀝니다).
- Spark는 컨테이너 하나에서 로컬 모드로 돕니다. Kubernetes 위 Spark는 [Ballista 실습](local-lab.ko.md)입니다.
- 컴팩션과 스냅샷 만료 작업은 없습니다. 오래 도는 append 스트림은 작은 파일을 많이 만듭니다. 스냅샷은 죽은 러너가 다시 재생할 수 있는 기간보다 오래된 것만 만료하세요.
