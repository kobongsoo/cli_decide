# Implementation Plan: 정책 · 모델 변경 영향 시뮬레이션 (등급 이동 미리보기)

- **Feature ID**: MD-045 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-30 · **상태**: Draft
- **기준 커밋**: cli_decide `486a408` (맥북 로컬, 2026-12-30 확인)
- **백로그 ID**: MD-045

## Summary
MD-006 재분류의 대상 고르기(`_select_reclassify_targets` → `select_targets`)를 그대로 써서 모집단을 정하고, 새 모듈 `src/server/reclassify_simulate.py`가 층화 표본을 뽑는다. 표본은 작업 큐(MD-001)에 재분류보다 낮은 우선순위로 넣는다. 워커가 작업을 꺼내면 `_run_async_job`이 시뮬레이션 표시를 보고, **후보 정책 · 모델을 끼운 판정기**로 같은 분류 경로를 돌린 뒤 **저장하지 않고** 항목만 별도 저장소(새 파일 `src/server/simulate_store.py`, `data/simulations.db`)에 쓴다. 이를 위해 `_classify_and_save`를 "저장 전까지"(`_classify_pipeline`)와 "저장"으로 나누고, 요청 하나에서만 판정기를 바꾸는 ContextVar `_g_simulation`을 둔다(MD-042 `_g_chunk_overrides`와 같은 방식). 리포트(이동 행렬 · 하향 목록 · 근거 차이 · 재판정 불가)는 항목에서 그때그때 계산해 JSON · md로 낸다. 설정은 `settings.yaml` `RECLASSIFY_SIMULATE` 절이고 기본은 꺼짐이다.

## Technical Context
- **언어 · 버전**: Python 3.11, FastAPI · Pydantic (기존과 같음)
- **의존성**: 새 패키지 없음(`random`, `sqlite3`, `copy`, `contextvars`, `hashlib`, `json`)
- **저장소**: 결과 DB(`classify_results`)는 읽기만. 새 SQLite 파일 `data/simulations.db`(표 `simulations` · `simulation_items`). 작업은 기존 `classify_jobs`에 넣되 결과 본문에는 판정 결과를 넣지 않는다.
- **테스트**: unittest(기존 `tests/test_reclassify.py`와 같은 방식, 모델 서버 없이 가짜 판정기). 새 파일 `tests/test_reclassify_simulate.py`, 합성 데이터 생성기 새 파일 `tests/make_simulate_samples.py`. 회귀: `test_reclassify.py` · `test_policy_version.py` · `test_async_jobs.py` · `test_triage.py`.
- **대상 환경**: 맥북(MLX) · 리눅스(vLLM, MD-019). 후보 모델은 두 번째 LLM 서버 주소로 지정한다.
- **성능**: 문서 한 건 판정 시간은 지금 `/classify`와 같다. 300건 소요 시간은 측정해 보고한다(SC-007). 표본 뽑기 · 집계는 모델 호출 없이 1초 안(모집단 5,000건 기준, `RECLASSIFY.MAX_BATCH`).
- **제약**: 결과 DB에 쓰지 않는다(FR-004). 리포트에 글이 없다(FR-007). 꺼져 있으면 지금과 같다(FR-014).

## Constitution Check
| 원칙 | 확인 |
|---|---|
| settings.yaml · cso_policy.yaml이 설정을 주도 | 켜기 · 표본 크기 · 층 · 우선순위 · 후보 폴더 · 후보 모델 목록은 `settings.yaml` 새 절 `RECLASSIFY_SIMULATE`. 후보 정책은 운영 파일과 같은 형식의 `cso_policy` 파일(후보 폴더 안). 코드에는 기본값만 둔다 ✅ |
| security.py로 입력 검사 | 후보 파일: 파일 이름만 받고 `security.is_path_inside_dir`(225행)로 후보 폴더 안인지 확인. 후보 모델: 설정 이름만 받고 주소는 `security.is_private_host`(43행)로 시작 때 검사. 원본 경로: 재판정 직전 `validate_source_path`를 그대로 탐(`_classify_pipeline` 1단계) ✅ |
| logits 확률 유지 | 후보 판정도 `LlmClassifier.classify_with_rationale`(같은 logits 경로)를 쓰고, 항목에 `probs`를 그대로 남긴다. 상향 사슬 · 트리아지도 같은 함수를 탄다 ✅ |
| 결과를 바꾸지 않음 · 하향 없음 | 시뮬레이션은 저장 · 이력 · 경보를 모두 건너뛴다. 사람 확정 등급(MD-003)은 `find_manual_override`(읽기)로 이어받아 '같음'으로 센다 ✅ |
| 꺼져 있으면 지문 · 결과 불변 | `RECLASSIFY_SIMULATE`는 판정에 영향이 없는 절이라 `PolicyRegistry`에 등록하지 않는다. 후보 정책은 등록부에 넣지 않고 지문만 계산한다(`bundle_version`) ✅ |
| 주석 `[bong][2026-12-30]` | 고치는 곳마다 `[bong][2026-12-30] MD-045 : …`를 단다 ✅ |

## Project Structure
```
moai_decide/
├── src/server/reclassify_simulate.py       # 새 파일 : 후보 읽기 · 층화 표본 · 재판정 불가 사전 분류 · 리포트(JSON · md) 계산 (DB · FastAPI 없음, 순수 함수)
├── src/server/simulate_store.py            # 새 파일 : SimulationStore (data/simulations.db — simulations · simulation_items)
├── src/server/app.py                       # 고침 : _classify_pipeline 분리, _g_simulation ContextVar · _active_classifier(),
│                                           #        _classify_document 의 _g_classifier 3곳(1419 · 1446 · 1450행) 교체, store_embedding(1495행) 건너뛰기,
│                                           #        _run_async_job(3201행) 시뮬레이션 분기, POST/GET /reclassify/simulate*, 머리 주석 엔드포인트 목록
├── src/server/reclassify.py                # 고침(작게) : 시뮬레이션 표시 키 SIMULATE_MARK_KEY · split_simulate_mark() (재분류 표시와 같은 틀)
├── src/server/schemas.py                   # 고침 : SimulateRequest · SimulateCreateResponse, ReclassifyRequest.simulation_id (US3)
├── config/settings.yaml                    # 고침 : RECLASSIFY_SIMULATE 절 (ENABLED false)
├── config/candidates/README.md             # 새 파일 : 후보 정책 파일을 두는 곳 · 이름 규칙 (이 폴더 파일은 지문 · 판정에 쓰이지 않음)
├── tests/make_simulate_samples.py          # 새 파일 : 결과 DB 합성 행 · 원본 txt · 후보 정책 파일 생성
├── tests/test_reclassify_simulate.py       # 새 파일 : 표본 · 집계 · 무저장 · API · 우선순위 · 누출 · 승인 연결 시험
└── 재분류시뮬레이션_평가보고서_YYYYMMDD.md · 재분류시뮬레이션_사용설명서_YYYYMMDD.md   # 새 파일 (Polish)
```
`result_store.py` · `job_queue.py` · `cluster.py`는 고치지 않는다(읽기 함수 · 기존 enqueue만 씀).

## Phase 0 Research

| # | 결정 | 근거 | 대안(버림) |
|---|---|---|---|
| 1 | "새 정책"은 **후보 폴더 안의 정책 파일 이름**으로 지정한다(`config/candidates/cso_policy_2027.yaml`) | 지문은 파일 바이트 sha256이고(MD-006), 옛 정책 판은 서버에 남아 있지 않아 "정책 버전"으로는 파일을 되찾을 수 없다. 운영자가 고친 파일을 운영 자리에 넣기 전에 옆에 두는 흐름과 맞다 | 요청 본문에 YAML 통째: 크기 · 검사 부담, 감사 때 무엇을 돌렸는지 남기기 어려움. 임의 경로: 경로 검사 범위가 넓어짐 |
| 2 | 후보 판정기는 `copy.copy(_g_classifier)` 뒤 `policy`(· 모델이면 `base_url` · `model` · `profile`)만 바꾼다 | `_selfcheck_classifier`(1668행)가 이미 같은 방식으로 다른 정책 판정기를 만든다. LLM 서버 연결은 요청마다 새로 하므로 얕은 복사로 충분하다 | `LlmClassifier`를 새로 만듦: 시작 점검 · 모델 자동 감지를 다시 함 |
| 3 | 판정기 교체는 ContextVar `_g_simulation`(작업 하나 동안만)으로 한다. `_classify_document`는 `_active_classifier()`를 부른다 | 전역 `_g_classifier`를 바꾸면 같은 시각의 실시간 요청이 후보 정책으로 판정된다. MD-042가 `_g_chunk_overrides`로 같은 문제를 풀었다 | 전역 바꿔치기 + 잠금: 실시간 요청을 막음 |
| 4 | `_classify_and_save`를 `_classify_pipeline`(입력 검사 → 판정 → 상향 사슬 → 트리아지 → 지문 기록, 응답 · dict · review 반환)과 저장 · 이력 · 경보로 나눈다. 기존 함수는 둘을 차례로 부른다 | 시뮬레이션은 상향 사슬(MD-005 · 021 · 027 · 044)과 트리아지까지 같아야 "새 최종 등급"이 맞다. 함수를 나누면 중복 없이 같은 경로를 탄다 | `save=False` 인자: 함수 안에 분기가 흩어져 놓치기 쉬움 |
| 5 | 시뮬레이션 작업은 **기존 작업 큐**에 `PRIORITY` 0(재분류 1, 실시간 5보다 낮게)으로 넣는다. `ASYNC.ENABLED`가 꺼져 있으면 503 | 워커가 하나(`ASYNC.WORKERS: 1`)라 LLM 서버를 동시에 두 번 부르지 않고, 재시작 복구(`recover_running`) · 재시도도 그대로 얻는다. 재분류와 같은 규칙이다 | 따로 스레드: 우선순위 · 재시작 복구를 새로 만들어야 하고 LLM 서버를 동시에 부름 |
| 6 | 시뮬레이션 작업의 응답은 판정 결과를 뺀 얇은 응답(`result: null`, status success)으로 돌려준다 | `JobWorker.process_one`(766행)은 받은 응답을 `classify_jobs.result_json`에 통째로 저장한다. 결과를 빼야 FR-004를 지킨다 | job_queue 고치기: 공통 모듈을 건드림 |
| 7 | 층은 지금 등급 × 업무 코드(`options.business_code`, 없으면 `(없음)`) × 확장자. 비례 배분 + 층 최소 `MIN_PER_STRATUM`(3), 넘치면 큰 층부터 줄인다. 뽑기는 `random.Random(seed)` | 백로그의 "등급 · 업무 · 포맷별 층화". 작은 층(C · 드문 업무)이 표본에서 빠지지 않게 최소를 둔다. seed로 재현(SC-003) | 단순 무작위: C처럼 적은 등급이 빠짐. C 과다 표집만: 행렬 해석이 어려움(가중 추정으로 보완) |
| 8 | 재판정 불가는 작업을 만들기 **전에** 가린다: 텍스트 · URL → `unsupported_source`, 문서 외 유형 → `unsupported_type`, `reclassify.source_exists` 실패 → `missing_source`, `compute_source_hash` 값이 저장된 `content_sha256`과 다르면 `content_changed` | `enqueue_targets`가 같은 두 함수로 원본을 확인한다. 본문이 바뀐 문서는 "정책 탓"과 "내용 탓"이 섞여 행렬을 흐린다 | 다 판정하고 나중에 거름: 쓸모없는 LLM 호출 |
| 9 | 비교 대상(from)은 기본 **저장된 판정**이다. `baseline: "rerun"`이면 지금 기준으로도 같은 표본을 판정해 그것을 from으로 쓴다(US2) | 저장된 판정이 가장 싸다. 다만 그 뒤 다른 기준이 바뀌었으면 섞이므로, 기록 지문이 지금과 다른 표본 수를 안내하고 rerun을 고를 수 있게 한다 | 늘 rerun: 비용 두 배 |
| 10 | 리포트는 저장하지 않고 항목에서 계산한다. 형식은 `cluster._confirm_response(dry_run=True)`처럼 건수 + `items`, 그리고 `dry_run: true` | 미리보기 응답 모양이 저장소 안에서 같아진다. 항목만 있으면 언제든 같은 리포트가 나온다 | 리포트 JSON 저장: 집계 규칙을 고치면 옛 리포트와 달라짐 |
| 11 | 근거 차이는 `policy_item` · `criteria_id` · `grade_source` · `review_reason` 네 칸만 견준다. 키워드 · 상세 · 발췌는 견주지도 싣지도 않는다 | MD-038 근거 가림 원칙: 리포트는 결재 문서로 돌 수 있다. 네 칸은 정책 항목 값이라 문서 글이 아니다 | 키워드 집합 차이: 문서 글이 리포트에 실림 |
| 12 | 후보 모델은 `CANDIDATE_MODELS`의 이름으로만 고른다(주소를 요청에 받지 않음). 주소는 시작 때 `is_private_host`로 검사 | 요청으로 주소를 받으면 SSRF 통로가 된다. `DISCOVERY`(MD-035) · `CRITERIA_DRAFT`(MD-030)의 `LLM_BASE_URL`도 같은 규칙(이 컴퓨터 · 사설망만) | 요청 본문 URL 허용 |

## Phase 1 Design

### data-model
`data/simulations.db` (새 파일, `SimulationStore`)
```sql
CREATE TABLE IF NOT EXISTS simulations (
  simulation_id TEXT PRIMARY KEY,          -- 'sim_' + 32자리 16진수
  status TEXT NOT NULL,                    -- queued | running | done | cancelled | stale | error
  candidate_json TEXT NOT NULL,            -- {policy_file, policy_sha256, candidate_policy_version, model, model_label}
  current_policy_version TEXT,             -- 만든 때 지금 묶음 지문
  criteria_json TEXT, seed INTEGER, baseline TEXT,   -- 'stored' | 'rerun'
  population INTEGER, sample INTEGER, strata_json TEXT,
  created_by TEXT, created_at TEXT NOT NULL, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS simulation_items (
  simulation_id TEXT NOT NULL, source_request_id TEXT NOT NULL, role TEXT NOT NULL,   -- 'candidate' | 'baseline'
  doc_key TEXT, key_weak INTEGER, stratum TEXT, job_id TEXT,
  status TEXT NOT NULL,                    -- pending | judged | unjudgeable
  unjudgeable_reason TEXT,                 -- missing_source | content_changed | unsupported_source | unsupported_type | error
  from_grade TEXT, from_probs_json TEXT, from_evidence_json TEXT,   -- 기록(또는 baseline) 값
  to_grade TEXT, to_code TEXT, to_probs_json TEXT, to_evidence_json TEXT, review_reason TEXT, manual_kept INTEGER,
  PRIMARY KEY (simulation_id, source_request_id, role)
);
```
`*_evidence_json` = `{policy_item, criteria_id, grade_source, review_reason}` 네 칸만. 글 · 키워드 칸은 없다.

### 설정 계약 (`config/settings.yaml`, 새 절)
```yaml
RECLASSIFY_SIMULATE:               # [bong][2026-12-30] MD-045 정책 · 모델 변경 영향 시뮬레이션 (판정에 영향 없음 — 정책 지문에 넣지 않음)
  ENABLED: false                   # true 여야 /reclassify/simulate* 가 열림 (false 면 503). ASYNC.ENABLED 도 true 여야 함
  CANDIDATE_DIR: "config/candidates"   # 후보 정책 파일을 두는 폴더 (moai_decide 기준). 요청은 이 안의 파일 이름만
  SAMPLE_SIZE: 300                 # 기본 표본 수 (요청 sample_size 로 바꿈)
  MAX_SAMPLE: 500                  # 표본 상한 (baseline=rerun 이면 작업은 두 배)
  MIN_PER_STRATUM: 3               # 층마다 최소 표본 (층 모집단이 더 작으면 전부)
  PRIORITY: 0                      # 작업 우선순위 (재분류 RECLASSIFY.PRIORITY 1 · 실시간 5 보다 낮게)
  DB_PATH: "data/simulations.db"
  KEEP_DAYS: 30                    # 지난 시뮬레이션 기록 지우기
  LIST_LIMIT: 200                  # 하향 · 근거 바뀐 목록 최대 행 (건수는 모두 셈)
  CANDIDATE_MODELS: {}             # 예: {lora-2027a: {LLM_BASE_URL: "http://127.0.0.1:8083", LLM_MODEL: "", LLM_BACKEND: "mlx", LLM_ADAPTER_PATH: "…"}}
  REQUIRE_FOR_RECLASSIFY: false    # (US3) true 면 POST /reclassify 에 끝난 simulation_id 필요
  APPROVAL_TTL_HOURS: 72           # (US3) 시뮬레이션이 끝난 뒤 재분류 승인에 쓸 수 있는 시간
```

### API 계약
`POST /reclassify/simulate` → 202 (400 입력 오류 · 409 진행 중 · 503 꺼짐)
```json
// 요청
{"candidate_policy": "cso_policy_2027.yaml", "candidate_model": null,
 "criteria": {"grades": ["S", "C"]},            // 선택, ReclassifyRequest 와 같은 키 (없으면 최신 성공 결과 전부)
 "sample_size": 300, "seed": 20261230, "baseline": "stored", "requested_by": "정책담당"}
// 응답
{"simulation_id": "sim_3f…", "status": "queued", "dry_run": true,
 "candidate": {"policy_file": "cso_policy_2027.yaml", "policy_sha256": "sha256:…", "candidate_policy_version": "sha256:…", "model": null},
 "current_policy_version": "sha256:…", "population": 1240, "sample": 300, "queued": 291,
 "strata": [{"grade": "S", "business_code": "(없음)", "ext": "hwp", "population": 610, "sample": 147}, …],
 "unjudgeable": {"missing_source": 5, "content_changed": 2, "unsupported_source": 0, "unsupported_type": 2}}
```
`GET /reclassify/simulate/{id}` (`?format=md`면 `text/markdown`, `?items=200`)
```json
{"simulation_id": "sim_3f…", "status": "done", "dry_run": true, "baseline": "stored",
 "progress": {"total": 300, "judged": 289, "pending": 0, "unjudgeable": 11},
 "matrix": {"C": {"C": 40, "S": 0, "O": 0}, "S": {"C": 12, "S": 180, "O": 3}, "O": {"C": 0, "S": 2, "O": 52}},
 "matrix_estimated": {"S": {"O": 13}, …},
 "raised": 14, "lowered": 3, "unchanged": 272, "manual_kept": 4, "evidence_changed": 27, "stored_version_differs": 0,
 "lowered_items": [{"doc_key": "DOC-881", "key_weak": false, "source_request_id": "…", "from_grade": "S", "to_grade": "O",
                    "from_probs": {"critical": 0.02, "secure": 0.61, "open": 0.37}, "to_probs": {…}, "review_reason": "…"}],
 "evidence_changed_items": [{"doc_key": "DOC-12", "grade": "S", "changed": ["policy_item"], "from": {"policy_item": "5~8"}, "to": {"policy_item": "1~4"}}],
 "unjudgeable": {"missing_source": 5, "content_changed": 2, "unsupported_type": 2, "error": 2},
 "notes": []}
```
`GET /reclassify/simulate` — 최근 목록(상태 · 후보 · 건수). `POST /reclassify/simulate/{id}/cancel`(US2).
US3: `ReclassifyRequest.simulation_id` (선택). 요구 설정이 켜져 있으면 400 · 409 규칙(spec US3). 배치 기록의 `criteria`에 `simulation_id`를 함께 남긴다(표 구조는 그대로).

### 함수 계약
```python
# src/server/reclassify_simulate.py (새 파일)
load_candidate_policy(file_name:str, candidate_dir:str, profile:str) -> tuple[CsoPolicy|None, str, str]   # (정책, sha256, 오류)
candidate_bundle_version(current_fingerprints:dict, policy_sha256:str) -> str
draw_stratified_sample(rows:list, size:int, min_per_stratum:int, seed:int) -> tuple[list, list]           # (표본 행, 층 표)
precheck_item(row:dict, hash_func) -> str          # '' 이면 판정 가능, 아니면 재판정 불가 이유
evidence_of(rationale:dict, grade_source, review_reason) -> dict   # 네 칸만
build_report(simulation:dict, items:list, list_limit:int) -> dict
report_markdown(report:dict) -> str
```
```python
# src/server/app.py
_g_simulation:contextvars.ContextVar   # {"classifier": 후보 판정기, "simulation_id": …} 또는 None
_active_classifier() -> LlmClassifier|None   # 시뮬레이션 중이면 후보, 아니면 _g_classifier
_classify_pipeline(request, request_id, …) -> (response, response_dict, review, override_source, saved_content_sha256)
_run_simulation_job(job, mark) -> ClassifyResponse   # 판정 → simulation_items 갱신 → result=None 응답
```
시뮬레이션 중(`_g_simulation.get()`이 값이 있을 때)에는 `_g_cluster.store_embedding`, `save_result`, `add_review_history`, `_send_zone_alert`를 부르지 않는다.

### quickstart (검증 절차)
1. `python tests/make_simulate_samples.py --out /tmp/md045` → 시험 결과 DB(1,000건) · 원본 txt · 후보 정책 `config/candidates/cso_policy_test.yaml`
2. `settings.yaml`에서 `ASYNC.ENABLED: true`, `RECLASSIFY_SIMULATE.ENABLED: true` → 서버 시작
3. `curl -X POST /reclassify/simulate -d '{"candidate_policy": "cso_policy_test.yaml", "seed": 1}'` → 202, `simulation_id`
4. `curl /reclassify/simulate/<id>` 를 `status: done` 까지 → `matrix` · `lowered_items` 확인, `?format=md` 확인
5. 시작 전후 `sqlite3 data/moai_decide_results.db "select count(*) from classify_results; select count(*) from grade_history"` 같음(SC-001)
6. `python3 -m unittest tests.test_reclassify_simulate tests.test_reclassify tests.test_policy_version tests.test_async_jobs -v` 통과

## Complexity Tracking
| 항목 | 왜 필요한가 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| `_classify_and_save` 둘로 나누기 | 상향 사슬 · 트리아지까지 같은 경로로 새 최종 등급을 내려면 | 판정기만 따로 부르기: 업무 상속 · 탐지기 · 비밀값 상향이 빠져 행렬이 틀림 |
| ContextVar 판정기 교체 | 실시간 요청과 섞이지 않게 | 전역 교체: 동시 요청이 후보 정책으로 판정됨 |
| 별도 시뮬레이션 DB | 결과 DB를 건드리지 않음을 구조로 보장 | 결과 DB에 표 추가: 백업 · 감사 대상이 섞이고 실수로 이력과 엮일 수 있음 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 시뮬레이션 중 실수로 결과가 저장됨 | 저장 · 이력 · 경보 호출을 `_g_simulation` 검사로 막고, 시험에서 전후 행 수를 비교(SC-001) |
| 실시간 요청이 느려짐 | 우선순위 0 · 워커 하나 · 한 번에 시뮬레이션 하나. 동기 `/classify`는 작업 큐 밖이라 재분류와 같은 영향이 있음을 설명서에 적음 |
| `_g_classifier`를 직접 쓰는 다른 경로(CAD 1147행 · 음성 2724행 · 텍스트 6801행)가 후보를 안 씀 | 1단계는 문서 경로만 대상, 다른 유형은 `unsupported_type`으로 셈. 2단계에서 `_active_classifier()`로 넓힘 |
| 재시작 뒤 후보 파일이 바뀜 | 작업마다 후보 지문을 확인, 다르면 시뮬레이션을 `stale`로 끝내고 남은 작업은 판정하지 않음 |
| 표본이 작아 드문 하향을 놓침 | 층 최소 건수, 가중 추정치, md에 "표본 n건 중 하향 0건이어도 없다는 뜻은 아님" 안내 |
| 리포트로 문서 내용이 샘 | 항목 · 리포트에 글 칸 자체가 없음(근거 네 칸만), 합성 표식 grep(SC-005) |

## 구현하면서 달라진 점 (2026-12-30)
- 시뮬레이션 흐름은 `app.py` 가 아니라 새 모듈 `src/server/simulate_api.py` 에 두었다. `app.py` 에는 연결만 있다.
- `baseline: "rerun"` 은 작업을 두 배로 만들지 않고, 작업 하나가 지금 기준과 후보 기준으로 두 번 판정한다. 그래서 `role` 칸이 없다.
- 짧은 글 · 주소 · 문서 외 유형은 표본에서 처음부터 빼고 `excluded` 로 센다. `unjudgeable` 은 원본 없음 · 내용 바뀜 · 판정 실패만이다.
- 대기열의 30% 를 실시간 작업 몫으로 비운다. 모자라면 429 다.
- 도는 중에 후보 파일이나 지금 정책이 바뀌면 `stale` 로 끝낸다.
- 저장 해시가 없는 옛 결과는 판정하되 안내를 붙인다.
- 모르는 요청 칸(모델 주소 등)은 거절한다. `CANDIDATE_MODELS` 에 공인 주소가 있으면 서버 시작을 막지 않고 이 기능만 503 이다.
- 목록 `GET /reclassify/simulate` 와 취소 `POST /reclassify/simulate/{id}/cancel` 을 함께 만들었다.
- 보고서와 설명서는 이 스펙 폴더에 둔다.
