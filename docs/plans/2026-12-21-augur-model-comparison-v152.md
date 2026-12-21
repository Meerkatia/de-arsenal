# Augur eval: 1.5.2에서 모델 7종 비교 (2026-12-21)

- 날짜: 2026-12-21
- 코드: PyPI `de-augur==1.5.2` (`uvx --from de-augur==1.5.2 augur ...`)
- 목적: 0.9.2(2026-12-04) 측정과 같은 케이스로 1.5.2를 다시 재고, Claude와 GPT 모델을 같은 조건에서 비교한다.

## 조건

- 케이스: `packages/augur/eval/cases.yaml` 42건(`lit-*` 8건 + 나머지 34건). v1.5.2 태그와 같은 파일이다.
- 픽스처: 1.5.2의 `make_fixture.py`로 다시 만든 데이터가 기존 `./data`와 행 단위로 같았다(Parquet 작성기 차이로 바이트는 다름).
- 카탈로그: `sensitivity.yaml` 없이 1.5.2로 다시 색인한 결과가 0.9.2 때 카탈로그와 완전히 같았다.
  `products.product_name`은 `categorical`(상품 7개 표본), `customers.name`은 `sensitive`(표본 없음)다.
- top_k 3(기본값). 모델당 3회.
- 호출 경로: Cloudflare AI Gateway(`augur eval` 출력의 `route=gateway:<id>`), 게이트웨이 캐시는 끔(기본값).
  키는 공급자 키를 그대로 썼고, 이 문서와 결과 파일에는 키가 들어 있지 않다.
- 21회 모두 API 오류 없이 끝났다(`exit 0`, n=42).

## 결과

| 모델 | 42건 정답 (run별) | 평균 | lit 8건 평균 | 나머지 34건 평균 | run당 입력/출력 토큰 | run당 비용 |
|---|---|---|---|---|---|---|
| claude-opus-5-5 | 38 / 38 / 38 | **38.0** | 7.0 | 31.0 | 17,855 / 3,766 | $0.147 |
| gpt-4o-mini | 38 / 37 / 37 | 37.3 | 5.7 | 31.7 | 11,165 / 1,259 | $0.0024 |
| gpt-6-luna | 37 / 36 / 36 | 36.3 | 4.3 | 32.0 | 10,146 / 3,952 | $0.0030 |
| llama-3.3-70b (Workers AI) | 36 / 36 / 36 | 36.0 | 5.0 | 31.0 | 11,013 / 1,346 | $0.0063 |
| claude-sonnet-5-5 | 36 / 36 / 35 | 35.7 | 5.0 | 30.7 | 17,855 / 4,076 | $0.076 |
| gpt-6.2-sol | 36 / 35 / 36 | 35.7 | 4.0 | 31.7 | 9,943 / 1,767 | $0.038 |
| gpt-6.1-terra | 35 / 34 / 34 | 34.3 | 4.0 | 30.3 | 10,295 / 2,226 | $0.021 |

비용은 [OpenAI 가격 페이지](https://developers.openai.com/api/docs/pricing)와
[Anthropic 문서](https://platform.claude.com/docs/en/models/sonnet-5-5/overview)의 표준 단가(per MTok 입력/출력)로 계산했다.
claude-opus-5-5 $4 / $20, claude-sonnet-5-5 $2 / $10, gpt-6.2-sol $2 / $10, gpt-6.1-terra $1 / $5, gpt-4o-mini $0.15 / $0.60,
gpt-6-luna $0.10 / $0.50. 캐시·배치 할인은 넣지 않았다. Workers AI의 Llama는 게이트웨이 로그 비용을 그대로 썼다.

`augur scorecard`가 게이트웨이 로그에서 읽은 비용은 다섯 모델이 위 계산과 1% 안으로 맞았다. gpt-4o-mini만 run당 약 $0.0012로
절반이었는데, 게이트웨이가 OpenAI의 Batch 단가($0.075 / $0.30)로 추정하는 것으로 보인다. 이 요청은 Batch API가 아니라 일반
Chat Completions로 보냈으므로 표준 단가로 계산한 $0.0024를 썼다.

## 0.9.2와 비교 (같은 케이스·카탈로그)

| 모델 | 0.9.2 (2026-12-04) | 1.5.2 |
|---|---|---|
| claude-sonnet-5-5 | 36 / 37 / 35 (36.0) | 36 / 36 / 35 (35.7) |
| gpt-4o-mini | 38 / 38 / 37 (37.7) | 38 / 37 / 37 (37.3) |
| gpt-6-luna | 37 / 36 / 37 (36.7) | 37 / 36 / 36 (36.3) |
| gpt-6.2-sol | 35 / 35 / 35 (35.0) | 36 / 35 / 36 (35.7) |

모두 run당 1건 안의 차이다. 새로 생긴 실패 유형은 없다. 케이스별로 달라진 것은 lit-005, lit-006, l3-003, l3-004, l5-002인데,
[2026-12-03 재측정](2026-12-03-augur-eval-rerun.md)에서 run마다 흔들린다고 적은 케이스들이다.

## 케이스별 (3회 중 정답, 한 모델이라도 틀린 케이스만)

| 케이스 | Opus | 4o-mini | Llama | luna | Sonnet | sol | terra |
|---|---|---|---|---|---|---|---|
| l2-008 | 0 | 0 | 3 | 3 | 0 | 3 | 0 |
| l3-003 | 0 | 3 | 0 | 1 | 2 | 0 | 0 |
| l3-004 | 3 | 3 | 3 | 3 | 3 | 3 | 3 |
| l3-006 | 0 | 3 | 3 | 2 | 0 | 2 | 1 |
| l4-002 | 3 | 0 | 0 | 3 | 3 | 3 | 3 |
| l5-002 | 3 | 2 | 0 | 0 | 0 | 0 | 0 |
| lit-004 keyboard | 3 | 3 | 0 | 1 | 3 | 0 | 0 |
| lit-005 cust_5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| lit-006 cust_12 | 3 | 2 | 0 | 0 | 0 | 0 | 0 |
| lit-008 cust_021 | 3 | 0 | 3 | 0 | 0 | 0 | 0 |

(l3-004는 0.9.2의 gpt-4o-mini가 1회 틀렸던 케이스라 참고로 남겼다.)

## 실패 원인

1. **질문에 없는 조건 추가.** "Revenue by product category."(l3-003)나 "키보드 판매량"(lit-004)에 `status = 'paid'`를 덧붙인다.
   gpt-6.2-sol과 gpt-6.1-terra는 run당 WRONG_RESULT가 5건이고 대부분 이 유형이다. Opus와 Sonnet도 l3-003에서는 같은 필터를 넣는다.
   gpt-4o-mini는 질문을 그대로 SQL로 옮기는 편이라 이 유형이 적다.
2. **없는 상태값.** l5-002("completed orders")에 `status = 'completed'`를 쓴다(luna, sol, terra). Llama는 `paid`와 `refunded`를 합친다. 실제 값은 `paid`다.
   Claude 두 모델은 Sonnet이 UNANSWERABLE, Opus가 `paid`로 매핑해 정답이다.
3. **고객 이름(lit-005/006/008).** `customers.name`이 `sensitive`라 표본이 없다. 대부분의 모델이 `name = 'cust_5'`처럼 0 채움을
   빠뜨리거나 UNANSWERABLE로 답한다. 정답이 나온 경우는 `customer_id = 12`로 숫자를 추측했거나(4o-mini) Opus처럼 형식을 맞춘 경우다.
   Opus는 lit-006·lit-008을 3회 모두 맞혔고 lit-005는 3회 모두 `cust_5`로 틀렸다.
4. **WRONG_SHAPE.** l2-008(소프트웨어 상품 목록)에서 컬럼을 더 내거나 `SELECT *`를 쓰고, l3-006에서 동률 처리 방식이 골든과 다르다.

## 결론

- 1.5.2의 정확도는 0.9.2와 같다. 버전 사이에 eval에 영향을 준 회귀는 없다.
- 가장 정확한 모델은 claude-opus-5-5(38.0/42, 3회 모두 같음)다.
- gpt-4o-mini는 37.3/42(약 89%)로 Opus와 평균 0.7건 차이이고, run당 비용은 표준 단가로 Opus의 약 1/61, Sonnet의 약 1/31이다.
  2026-12-11 블로그 글의 "Sonnet 비용의 61배"는 게이트웨이의 gpt-4o-mini 추정치(Batch 단가)를 쓴 값이라 표준 단가로는 약 31배다.
- 더 큰 GPT 모델(sol, terra)이 gpt-4o-mini보다 낮은 이유는 질문에 없는 조건을 붙이는 경향 때문이다. 이 픽스처의 골든 SQL은
  질문을 문자 그대로 옮긴 답이라 이런 "추론"이 감점된다.

## 한계

- 모델당 3회뿐이다. 평균 1건 안의 차이는 흔들림 범위로 본다.
- 픽스처는 seed 고정 합성 데이터 1종(테이블 3개, 42건)이다. 실제 스키마에서의 순위는 다를 수 있다.
- Gemini는 키가 없어 이번에 재지 않았다.
- 결과 Parquet(`data/augur/eval/*-v152-*.parquet`)은 `.gitignore` 대상이라 레포에 올리지 않았다. run id는
  `opus55-v152-{1,2,3}`, `gpt4omini-v152-*`, `luna6-v152-*`, `llama33-v152-*`, `sonnet55-v152-*`, `sol62-v152-*`, `terra61-v152-*`다.

## 재현

```bash
uvx --from de-augur==1.5.2 python packages/augur/eval/make_fixture.py ./data
uvx --from de-augur==1.5.2 augur index packages/augur/eval/sources.yaml
for i in 1 2 3; do
  uvx --from de-augur==1.5.2 augur eval packages/augur/eval/cases.yaml \
    --provider openai --model gpt-4o-mini --run-id gpt4omini-v152-$i
done
augur report
```

키는 `augur auth set anthropic` / `augur auth set openai`로 넣는다(숨김 입력). 게이트웨이를 쓰려면 `AUGUR_AI_GATEWAY`와 `CF_AIG_TOKEN`을 설정한다.
