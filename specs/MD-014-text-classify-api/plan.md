# Implementation Plan: MD-014 짧은 텍스트 실시간 등급 판정 API

- **기준 커밋**: 7fe02d4 (cli_decide) · **작성일**: 2026-12-17 · **Spec**: `specs/MD-014-text-classify-api/spec.md`

## Summary
`POST /classify/text`를 새로 만든다. 이 경로는 받은 텍스트를 정규화·검사한 뒤 기존 `LlmClassifier.classify_with_rationale()`(LLM 8082, 첫 토큰 logits)로 판정한다. 결과에는 등급·확률·근거 요약과 키워드 위치(span)를 담는다.
- 지연을 줄이려고 세부 호수 추정(VLM)과 택소노미 판정은 건너뛴다.
- sha256 키 LRU 캐시와 동시 처리 한도(세마포어 + 대기 제한)를 `src/server/text_api.py`에 모은다.
- 한도·캐시·저장 여부는 `settings.yaml`의 `TEXT_API` 섹션으로 정한다.
- 부하 시험 도구(`tools/text_api_loadtest.py`)로 p50·p95와 동시성 한계를 측정하는 것까지가 완료 조건이다.

## Technical Context
- **언어·버전**: Python 3.12 서버(`.venv`, `uvicorn src.server.app:app`, 포트 9100 — 2026-12-17 3.9 에서 옮김).
- **의존성**: FastAPI ≥ 0.115, pydantic v2(`model_dump` 사용 중). 새 외부 패키지는 없다. 캐시는 `collections.OrderedDict` + `threading.Lock`, 한도는 `threading.BoundedSemaphore`(엔드포인트가 `def`라 스레드풀에서 돈다).
- **모델 서버**: LLM `MODELS.LLM_BASE_URL`(http://localhost:8082, mlx_vlm, Qwen3.5-4B + C/S/O LoRA). VLM 8085는 쓰지 않는다.
- **저장소**: 기본은 저장하지 않는다. `TEXT_API.SAVE_RESULTS: true`일 때만 `result_store.save_result()`(SQLite `data/moai_decide_results.db`)에 원문 없이 저장한다.
- **테스트**: `tests/test_text_api.py`(pytest, 분류기 모의 객체 — 모델 없이 실행), `tests/text_api_e2e_test.py`(실서버), `tools/text_api_loadtest.py`(부하).
- **대상 환경**: 지금 운영하는 macOS(Apple Silicon) mlx 서버 장비.
- **성능 목표**: 캐시 미적중·동시 1건 p95 ≤ 1.0초(1,500자 이하), 캐시 적중 p95 ≤ 50ms, 동시 4건 이하에서 BUSY ≤ 1%.
- **제약**: LLM 입력은 `LIMITS.MAX_DOC_CHARS`(1,500자)를 넘지 않는다. 원문은 캐시·로그·DB에 남기지 않는다. 판정 결과는 문서 경로와 같아야 한다(SC-005).

## Constitution Check (moai_decide 원칙)
| 원칙 | 이 설계에서 | 판정 |
|---|---|---|
| 설정 주도(`settings.yaml`·`cso_policy.yaml`, 코드 하드코딩 금지) | 길이·한도·대기·제한 시간·캐시 크기·저장 여부를 모두 `TEXT_API`에 둔다. 등급 보기·질문은 기존 `cso_policy.yaml` 그대로 | ✅ |
| `security.py` 검사 | 경로가 없어 `validate_source_path`는 쓰지 않는다. 대신 `security.py`에 `validate_text_input()`(길이·NUL·제어 문자)을 같은 `(ok, message)` 반환 형식으로 추가한다. API 키는 앱 전역 `_verify_api_key`가 그대로 막는다 | ✅ |
| logits 확률 유지 | 판정은 `run_cso_logits` 첫 토큰 logprobs와 logit_bias 그대로. 확률(`probs`)을 응답에 담고, 캐시도 확률까지 저장 | ✅ |
| LLM 점검(`LLM_SELFCHECK`) | `_check_llm_ready()`를 그대로 불러 BLOCK_ON_FAIL을 존중 | ✅ |
| 트리아지(MD-003) 일관성 | `triage.decide_review_status()`(순수 함수)로 신호만 계산. 검토 목록에는 올리지 않음(원문이 없어 사람이 검토할 수 없음) | ✅ |
| 정책 묶음 지문(MD-006) | 캐시 키에 `_g_policy_registry.version`과 LLM 모델·LoRA 라벨(`_g_lora_label`)을 넣어 정책 재적재 시 자동 무효화. 응답에 `policy_version` 표시 | ✅ |
| `[bong][날짜]` 주석 관례 | 새·고친 코드 블록마다 `# [bong][2026-12-xx] MD-014 : …` | ✅ |

## Project Structure
```
moai_decide/
├── config/
│   └── settings.yaml                 # 수정 — TEXT_API 섹션 추가
├── src/
│   ├── classifier/
│   │   └── llm_classifier.py         # 수정 — KEYWORD_LIST 상수로 분리, find_keyword_spans() 추가,
│   │                                 #        classify()/classify_with_rationale()에 timeout·max_chars 선택 인자(기본값은 지금 동작)
│   └── server/
│       ├── schemas.py                # 수정 — TextContext, TextClassifyRequest, KeywordSpan, TextClassifyResult,
│       │                             #        TextClassifyResponse, TextApiStats, SourceType.TEXT(저장 시)
│       ├── security.py               # 수정 — validate_text_input(text, settings)
│       ├── text_api.py               # 신설 — normalize_text, cache_key, TextResultCache(LRU+TTL), TextGate(세마포어), TextApiMetrics
│       └── app.py                    # 수정 — POST /classify/text, GET /classify/text/stats, _classify_text(), startup 시 캐시·게이트 생성
├── tests/
│   ├── test_text_api.py              # 신설 — 단위(모의 분류기)
│   ├── text_api_e2e_test.py          # 신설 — 실서버 e2e (SC-005·SC-006)
│   └── samples/short_text_eval.jsonl # 신설 — 짧은 텍스트 평가셋(150문항+, 라벨 C/S/O)
└── tools/
    ├── text_api_loadtest.py          # 신설 — 동시 1/2/4/8, 적중/미적중 p50·p95·BUSY율
    └── text_api_eval.py              # 신설 — 평가셋 정확도·C 재현율·혼동행렬
```

## Phase 0: Research
| # | 결정 | 근거 | 버린 대안 |
|---|---|---|---|
| R1 | 별도 엔드포인트 `POST /classify/text` + 별도 스키마 | `ClassifyRequest.path`가 필수라 기존 경로에 끼우면 모든 하위 분기(`_classify_dispatch`, MD-011 컨테이너 감지, 저장)가 흔들린다 | `ClassifyRequest`에 `text` 필드를 넣고 `path`를 선택으로 바꾸기 — 기존 클라이언트·검증 영향이 큼 |
| R2 | 판정은 `_g_classifier.classify_with_rationale(text, timeout=…)` 재사용 | 문서 경로와 결과가 같아야 한다(SC-005). 프롬프트·logit_bias·확률 계산을 한 곳에 둔다 | 짧은 입력 전용 프롬프트 — 결과가 달라져 평가·보정을 따로 해야 함(2단계 후보로 남김) |
| R3 | 세부 호수 추정·택소노미 생략 | VLM 호출 1번이 0.3~1.5초라 1초 목표를 넘긴다 | 비동기로 붙이기 — 응답 뒤 쓰일 곳이 없음 |
| R4 | 캐시 = 프로세스 메모리 LRU(`OrderedDict`) + TTL, 키 = sha256(정규화 텍스트 ‖ policy_version ‖ LLM 모델 ‖ LoRA 라벨 ‖ max_chars) | 단일 프로세스 uvicorn 운영. 외부 Redis 의존 불필요. 정책·모델 변경 시 키가 달라져 무효화가 자동 | `functools.lru_cache` — 키 구성·크기·지표 제어가 어려움. Redis — 운영 의존성 추가 |
| R5 | 동시 한도 = `BoundedSemaphore(MAX_CONCURRENCY)` + `acquire(timeout=QUEUE_WAIT_MS)` 실패 시 503 `BUSY` + `Retry-After` | FastAPI `def` 엔드포인트는 스레드풀(기본 40)에서 돈다. mlx 서버가 차례로 처리하면 대기열이 길어져 꼬리 지연이 폭증한다 | 한도 없음 — p95 예측 불가 |
| R6 | 정규화 = NFC → NUL 거부 → 다른 제어 문자는 공백 → 앞뒤 공백 제거. 캐시 키는 연속 공백을 하나로 접은 문자열로, 판정 입력은 접지 않은 문자열로 | 키 적중률을 올리면서 판정 입력은 원문에 가깝게 | 판정 입력까지 접기 — 문서 경로와 결과가 달라질 수 있음 |
| R7 | span = `KEYWORD_LIST` 각 키워드를 원문(정규화 전, 코드 포인트 인덱스)에서 겹치지 않게 모두 찾기. 잘린 경우 `in_judged_part` 표시 | 마스킹은 원문 위치가 필요. 지금 `_extract_keywords`는 존재 여부만 줌 | 형태소 분석 — 지연·의존성 증가, 후속 과제 |
| R8 | LLM 제한 시간 `TEXT_API.TIMEOUT_SEC`(기본 3초)를 `run_cso_logits(timeout=…)`에 전달 | 문서 경로 기본 300초는 게이트에 부적합 | 전역 제한 — 문서 경로 회귀 위험 |
| R9 | 결과 저장 기본 끔, 켜면 `source_type=text`, `input_path="text:sha256:<64hex>"`, 원문·발췌 없음 | 붙여넣기·프롬프트는 그 자체가 민감정보일 수 있다(`SECURITY.INCLUDE_EXCERPT` 운영 false 권장과 같은 취지) | 항상 저장 — 개인정보 보관 문제 |

**부하 시험 방법(필수)**: `tools/text_api_loadtest.py`는 `concurrent.futures.ThreadPoolExecutor` + `urllib`(새 의존성 없음)로 동시 1·2·4·8, 각 200건씩 보낸다. 미적중(고유 텍스트)과 적중(같은 텍스트) 두 모드로 서버 `elapsed_ms`와 클라이언트 왕복 시간의 p50·p95·최대, BUSY율을 CSV와 표로 낸다. 결과에서 `MAX_CONCURRENCY` 기본값을 정한다.

## Phase 1: Design

### data-model
- `TextContext(str, Enum)`: `prompt` | `paste` | `email` | `other`
- `TextClassifyRequest`: `text:str`(필수), `context:TextContext = other`, `include_spans:bool = True`, `client_ref:Optional[str]`(호출 측 추적 ID, 최대 128자 — 로그에 남김)
- `KeywordSpan`: `keyword:str`, `start:int`, `end:int`, `in_judged_part:bool`
- `TextClassifyResult`: `label`, `code`, `confidence`, `probs`, `primary_reason`, `detail`, `policy_item`, `keywords:List[str]`, `spans:List[KeywordSpan]`, `truncated:bool`, `judged_chars:int`, `text_length:int`, `review_status:Optional[str]`, `review_reason:Optional[str]`
- `TextClassifyResponse`: `request_id`, `status`, `result:Optional[TextClassifyResult]`, `error:Optional[ErrorInfo]`(기존 재사용), `cached:bool`, `policy_version:Optional[str]`, `model_ms:int`, `elapsed_ms:int`, `timestamp`
- 캐시 값: `TextClassifyResult`에서 span을 뺀 판정 부분(span은 원문으로 매번 계산 — 원문을 캐시에 두지 않기 위해) + `created_at`
- `TEXT_API` 설정:
```yaml
TEXT_API:
  ENABLED: true
  MIN_CHARS: 1              # 정규화 후 최소 길이
  MAX_INPUT_CHARS: 20000    # 이보다 길면 TEXT_TOO_LONG (모델 호출 없음)
  JUDGE_MAX_CHARS: 1500     # LLM 에 넣는 최대 글자 (비면 LIMITS.MAX_DOC_CHARS)
  TIMEOUT_SEC: 3            # LLM 요청 제한 시간
  MAX_CONCURRENCY: 2        # 동시에 LLM 을 부르는 요청 수 (부하 시험 후 확정)
  QUEUE_WAIT_MS: 800        # 자리를 기다리는 최대 시간, 넘으면 BUSY(503)
  RETRY_AFTER_SEC: 1
  CACHE_SIZE: 4096          # 0 이면 캐시 끔
  CACHE_TTL_SEC: 3600
  INCLUDE_SPANS: true
  APPLY_TRIAGE_HINT: true   # review_status 신호만 (검토 목록 등록 안 함)
  SAVE_RESULTS: false       # true 면 원문 없이 해시 키로 classify_results 에 저장
  METRICS_WINDOW: 1000      # 지연 분위수 계산용 최근 표본 수
```

### API 계약
- `POST /classify/text` (헤더 `X-API-Key` — 설정 시)
  - 200: `TextClassifyResponse(status=success)`
  - 400: `TEXT_EMPTY` · `TEXT_INVALID`(NUL) / 413: `TEXT_TOO_LONG` / 503: `BUSY`(헤더 `Retry-After`) · `MODEL_ERROR`(점검 실패·분류기 없음) / 504: `MODEL_TIMEOUT` / 404: `TEXT_API.ENABLED=false`
  - 오류 본문도 `TextClassifyResponse(status=error, error=ErrorInfo{code,message})` 형식으로 통일
- `GET /classify/text/stats` → `TextApiStats{requests, cache_hits, cache_hit_rate, busy_rejects, errors_by_code, p50_ms, p95_ms, cache_entries, max_concurrency}`
- 예:
```json
POST /classify/text
{"text": "이 파일은 영업비밀이며 고객 계좌 목록을 담고 있습니다", "context": "paste"}
→ {"status":"success","cached":false,"result":{"code":"S","label":"secure","confidence":0.91,
   "probs":{"critical":0.05,"secure":0.91,"open":0.04},
   "keywords":["영업비밀","계좌"],
   "spans":[{"keyword":"영업비밀","start":7,"end":11,"in_judged_part":true},
            {"keyword":"계좌","start":21,"end":23,"in_judged_part":true}],
   "truncated":false,"judged_chars":29,"review_status":"auto_confirmed"},
   "policy_version":"…","model_ms":412,"elapsed_ms":431}
```

### 처리 순서 (`_classify_text`)
1. `TEXT_API.ENABLED` 확인 → `security.validate_text_input()`(길이·NUL) → `text_api.normalize_text()`
2. `cache_key()` → 적중이면 span만 다시 계산해 `cached=true`로 바로 응답
3. 분류기 존재·`_check_llm_ready()` 확인
4. `TextGate.acquire(QUEUE_WAIT_MS)` 실패 시 `BUSY`
5. `_g_classifier.classify_with_rationale(judged_text, timeout=TIMEOUT_SEC)` → 오류 코드 5001(시간 초과 포함)·5002를 `MODEL_TIMEOUT`/`MODEL_ERROR`로
6. `find_keyword_spans(original_text, judged_len)`, 트리아지 힌트(`decide_review_status`)
7. 캐시 저장, 지표 기록, (`SAVE_RESULTS`면) `result_store.save_result()` — 원문 없음
8. 로그: `request_id`, `client_ref`, 길이, 해시 앞 12자, 등급, 지연만

### quickstart (검증 절차)
1. `pytest tests/test_text_api.py -q` (모델 없이 통과)
2. 서버 실행: `uvicorn src.server.app:app --host 0.0.0.0 --port 9100`
3. `curl -s -X POST localhost:9100/classify/text -H 'Content-Type: application/json' -d '{"text":"국방 작전계획 대외비"}'` → `code=C`
4. 같은 요청 반복 → `cached=true`, `elapsed_ms` < 50
5. `python tests/text_api_e2e_test.py` → `/classify`(txt 파일)와 등급 일치(SC-005), span 일치(SC-006)
6. `python tools/text_api_eval.py --set tests/samples/short_text_eval.jsonl` → 정확도·C 재현율(SC-004)
7. `python tools/text_api_loadtest.py --concurrency 1,2,4,8 --n 200 --mode miss,hit` → p95·BUSY율 표(SC-001~003), 결과로 `MAX_CONCURRENCY` 확정
8. `GET /classify/text/stats` 값이 부하 시험 집계와 맞는지 확인

## Complexity Tracking
| 추가 복잡도 | 왜 필요한가 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 동시성 게이트(세마포어·대기 제한) | mlx 서버가 몰리면 꼬리 지연이 커져 게이트 제품이 사용자 작업을 막는다 | 한도 없이 두면 p95를 보장할 수 없다 |
| span을 캐시에 넣지 않고 매번 계산 | 원문을 캐시에 두지 않기 위해(FR-007) | span까지 캐시하면 키워드 위치로 원문 일부가 재구성될 수 있음 |
| 별도 스키마 | `path` 필수 계약을 깨지 않기 위해 | 기존 스키마 확장은 회귀 범위가 넓다 |

## 위험과 대책
| 위험 | 영향 | 대책 |
|---|---|---|
| mlx 8082가 직렬 처리라 동시 4건 p95가 1초를 넘음 | SC-003 미달 | 부하 시험으로 실제 한계를 재고 `MAX_CONCURRENCY`·`QUEUE_WAIT_MS`를 조정. 필요하면 BUSY 시 호출 측 기본 정책(경고 후 진행 등) 가이드를 문서화 |
| 짧은 텍스트에서 정확도 저하(LoRA는 문서 위주 학습) | 오판정·과소 분류 | 평가셋으로 측정(SC-004). 미달 시 트리아지 힌트를 보수적으로(짧은 텍스트 전용 C_RISK) 두고, 짧은 텍스트 학습 데이터는 후속 과제로 |
| 문서 분류와 LLM을 같이 써서 문서 배치가 느려짐 | 배치 지연 증가 | 게이트가 텍스트 경로만 제한하므로, 운영에서 배치 시간대·한도를 함께 조정. 지표(`/classify/text/stats`)로 감시 |
| 프롬프트 주입 | 등급 조작 시도 | logit_bias로 첫 토큰을 보기 기호로 강제. 평가셋에 주입 문항 포함해 영향 측정 |
| 원문이 로그·예외 메시지에 섞임 | 민감정보 유출 | 예외 로그에 원문 대신 해시·길이만 남기는 래퍼, SC-007 시험 |
| `classify_with_rationale` 인자 추가로 문서 경로 회귀 | 기존 결과 변화 | 새 인자는 기본값이 지금 동작과 같게(timeout=300, max_chars=0). 기존 `tests/test_unit.py`·`e2e_test.py` 재실행 |

## 부하 시험 결과 (2026-12-17, T027)

- 조건: 시험 서버 9113 · LLM 8082(Qwen3.5-4B + LoRA `qwen35-4b-mc-lora@c1ae5cfceada`), 조건마다 200건, 캐시 미적중(고유 글). 서버 `elapsed_ms` 기준(ms).
- **결론: mlx 8082는 요청을 차례로 처리한다**(한도 1·2·4 모두 성공 처리량 초당 3.6~4.5건). 기본값은 **`MAX_CONCURRENCY=2` · `QUEUE_WAIT_MS=1500`** 으로 정했다(대기 800이면 동시 4건 BUSY 3.5%로 SC-003 미달).

| 한도 · 대기 | 동시 1 p95 | 동시 2 p95 | 동시 4 p95 / BUSY | 동시 8 p95 / BUSY |
|---|---|---|---|---|
| 2 · 800 | 486 | 878 | 1296 / 3.5% | 1585 / 45.0% |
| 1 · 1500 | 506 | 736 | 1587 / 1.5% | 1773 / 25.5% |
| **2 · 1500 (채택)** | **409** | 787 | **1313 / 0%** | 2174 / 7.5% |
| 4 · 1500 | 368 | 796 | 1272 / 0% | 2557 / 4.5% |

- 캐시 적중: 동시 1~8 모두 서버 p95 0ms(왕복 1.0~4.8ms).
- 자세한 표 · 해석 · 원자료: `doc/텍스트판정API_평가보고서_20261217.md`, `/Volumes/데이터/dataset/텍스트판정/평가_20261217/`
