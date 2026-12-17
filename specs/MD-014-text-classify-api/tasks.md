# Tasks: MD-014 짧은 텍스트 실시간 등급 판정 API

- **기준 커밋**: 7fe02d4 (cli_decide) · **작성일**: 2026-12-17
- **입력**: `spec.md`(US1~US4), `plan.md`
- 형식: `- [ ] T번호 [P] [US] 설명 — 파일 경로` ([P] = 다른 파일이라 병렬 가능). 경로는 `moai_decide/` 기준.
- 원칙: 각 Phase에서 **테스트 작업을 구현보다 먼저** 하고, 테스트가 실패하는 것을 확인한 뒤 구현한다.

## Phase 1: Setup
- [x] T001 `TEXT_API` 섹션 추가(plan의 기본값, `[bong][2026-12-xx] MD-014` 주석) — config/settings.yaml — 2026-12-17 완료. `JUDGE_MAX_CHARS: 0`(= LIMITS.MAX_DOC_CHARS), 기본값은 T027 결과로 `QUEUE_WAIT_MS: 1500`
- [x] T002 [P] 짧은 텍스트 평가셋 초안 150문항+(prompt·paste·email·주입 시도, 라벨 C/S/O, 출처 메모) — tests/samples/short_text_eval.jsonl — 159문항(C·S·O 각 53, 주입 15). Claude 작성 합성 문항이라 라벨 잠정
- [x] T003 [P] 테스트 파일 골격과 모의 분류기(fixture: 고정 probs 반환, 호출 횟수 기록, 지연 주입) — tests/test_text_api.py

## Phase 2: Foundational (모든 스토리의 선행 조건)
- [x] T004 [P] 테스트: `validate_text_input` — 빈 글·공백만·NUL·최대 길이 초과·정상 — tests/test_text_api.py
- [x] T005 [P] 테스트: `normalize_text`·`cache_key` — NFC, 제어 문자 → 공백, 앞뒤 공백 무시, policy_version·모델 변경 시 키 달라짐 — tests/test_text_api.py
- [x] T006 `validate_text_input(text, settings) -> (ok, code, message)` 추가 — src/server/security.py
- [x] T007 `text_api.py` 신설: `normalize_text()`, `cache_key()` — src/server/text_api.py
- [x] T008 스키마 추가: `TextContext`, `TextClassifyRequest`, `KeywordSpan`, `TextClassifyResult`, `TextClassifyResponse`, `TextApiStats` — src/server/schemas.py
- [x] T009 `LlmClassifier.classify()`·`classify_with_rationale()`에 선택 인자 `timeout`·`max_chars` 추가(기본값 = 지금 동작) 및 `run_cso_logits`로 전달 — src/classifier/llm_classifier.py — 시간 초과는 새 에러코드 5004(`ERROR_TIMEOUT`)로 구분(문서 경로에서는 그대로 MODEL_ERROR)
- [x] T010 회귀 확인: 기존 단위 테스트 통과(문서 경로 결과 불변) — tests/test_unit.py

**의존**: T006·T007·T008·T009 → Phase 3 이후 모두. T009는 T010으로 회귀 확인.

## Phase 3: User Story 1 — 텍스트를 보내 1초 안에 등급 (P1) 🎯 MVP
- [x] T011 [US1] 테스트: 정상 판정 응답 형식(code·probs 합 1·confidence·primary_reason), 오류 코드 매핑(TEXT_EMPTY 400, TEXT_TOO_LONG 413, MODEL_ERROR 503, MODEL_TIMEOUT 504), `TEXT_API.ENABLED=false` → 404, 점검 실패 시 거부, 잘림 표시(truncated·judged_chars) — tests/test_text_api.py
- [x] T012 [US1] `_classify_text()` 구현: 검사 → 정규화 → `_check_llm_ready()` → `classify_with_rationale(judged_text, timeout=TIMEOUT_SEC)` → 응답 조립(세부 호수·택소노미 호출 없음) — src/server/app.py
- [x] T013 [US1] `POST /classify/text` 엔드포인트와 HTTP 상태 코드 매핑 — src/server/app.py
- [x] T014 [US1] 로그 정리: 원문 대신 request_id·client_ref·길이·해시 앞 12자·등급·지연만 — src/server/app.py
- [x] T015 [P] [US1] e2e: 실서버에서 C·O 예문 판정, 같은 텍스트를 txt 파일로 만든 `/classify` 결과와 등급 일치(SC-005) — tests/text_api_e2e_test.py
- [x] T016 [P] [US1] 평가 도구: 평가셋 정확도·C 재현율·혼동행렬·문항별 지연 — tools/text_api_eval.py

**체크포인트(MVP)**: US1만으로 독립 검증된다. `pytest tests/test_text_api.py`, e2e, 동시 1건 미적중 p95 ≤ 1.0초(T026의 동시 1 모드로 먼저 측정 가능).

## Phase 4: User Story 2 — 키워드 위치로 마스킹 (P1)
- [x] T017 [US2] 테스트: 같은 키워드 두 번 → span 두 개, 키워드 없음 → 빈 목록, 잘린 뒤쪽 키워드 `in_judged_part=false`, 이모지 섞인 원문에서 `text[start:end]==keyword`(SC-006) — tests/test_text_api.py
- [x] T018 [US2] `_extract_keywords`의 사전을 모듈 상수 `KEYWORD_LIST`로 분리(동작 불변) + `find_keyword_spans(text, judged_len)` 추가 — src/classifier/llm_classifier.py
- [x] T019 [US2] 응답에 `spans` 채우기(`include_spans`·`TEXT_API.INCLUDE_SPANS` 반영) — src/server/app.py

## Phase 5: User Story 3 — 캐시와 바쁨 거절 (P2)
- [x] T020 [US3] 테스트: 두 번째 요청 `cached=true`·분류기 호출 1회, `/policy/reload` 뒤 미적중, LRU 크기 초과 시 오래된 것 제거, TTL 만료, 캐시 내부에 원문 문자열 없음(SC-007) — tests/test_text_api.py
- [x] T021 [US3] 테스트: `MAX_CONCURRENCY=1`, 지연 주입 모의 분류기로 동시 3건 → 1건 이상 `BUSY` 503 + `Retry-After` — tests/test_text_api.py
- [x] T022 [US3] `TextResultCache`(OrderedDict + Lock, 크기·TTL, span 제외 저장) — src/server/text_api.py
- [x] T023 [US3] `TextGate`(BoundedSemaphore, `acquire(timeout)`) + `TextApiMetrics`(요청·적중·거절·오류 코드별·최근 지연 표본 p50·p95) — src/server/text_api.py
- [x] T024 [US3] startup에서 캐시·게이트·지표 생성, `_classify_text`에 캐시 조회·게이트 적용 — src/server/app.py — startup 에서 만들고, 시험 · 첫 요청 때도 없으면 만듦(`_text_api_state`). `/policy/reload` 는 캐시를 비움
- [x] T025 [US3] `GET /classify/text/stats` — src/server/app.py
- [x] T026 [P] [US3] 부하 시험 도구: 동시 1·2·4·8 × 200건, miss/hit 모드, 서버·왕복 p50·p95·최대, BUSY율 CSV/표 — tools/text_api_loadtest.py
- [x] T027 [US3] 부하 시험 실행·기록(SC-001~003), 결과로 `MAX_CONCURRENCY`·`QUEUE_WAIT_MS` 기본값 확정 — config/settings.yaml, specs/MD-014-text-classify-api/plan.md(결과 표 추가)

## Phase 6: User Story 4 — 검토 신호와 선택 저장 (P3)
- [x] T028 [US4] 테스트: P(C)=0.12인 O → `needs_review`/`underclass_risk_c`, `SAVE_RESULTS=false`면 DB 행 0, true면 `source_type=text`·`input_path=text:sha256:…`·원문 없음 — tests/test_text_api.py
- [x] T029 [US4] 트리아지 힌트: `triage.decide_review_status()` 호출해 `review_status`·`review_reason`만 채움(검토 목록 등록 없음) — src/server/app.py — 표본 점검(SAMPLE_RATE)은 이 경로에서 끔(검토 목록이 없어 무작위 신호는 게이트만 흔듦)
- [x] T030 [US4] `SourceType.TEXT` 추가와 저장 분기(원문·발췌 제외) — src/server/schemas.py, src/server/app.py — **바꿔 구현**: `SourceType` 열거형에 TEXT 를 넣으면 `/classify` 가 source_type='text' 를 받게 되므로, 저장 때 문자열 상수 `SOURCE_TYPE_TEXT='text'` 를 씀. 재분류 대상에서 텍스트 결과를 뺌
- [x] T031 [US4] `/statistics`에 text 유형이 섞여도 집계가 깨지지 않는지 확인·보정 — src/server/app.py — 실서버에서 `by_source_type` 에 text 따로 집계 확인, 코드 수정 필요 없음

## Phase 7: Polish
- [x] T032 [P] 평가셋 정확도 측정과 C 재현율 확인(SC-004), 미달 시 결과·원인 기록 — tools/text_api_eval.py — 정확도 0.887, C 재현율 1.0(충족), O→S 과잉 분류 18/53 기록(평가 보고서 4절)
- [x] T033 [P] API 사용 예(curl, 오류 코드 표, BUSY 시 호출 측 권장 정책)를 spec 폴더에 quickstart로 정리 — specs/MD-014-text-classify-api/quickstart.md
- [x] T034 전체 회귀: 기존 테스트(test_unit·test_triage·test_container·test_policy_version) 통과 — tests/
- [x] T035 원문 비노출 점검: 서버 로그·캐시·DB grep으로 평가셋 원문이 없는지(SC-007) — tests/text_api_e2e_test.py

## 의존 관계 요약
- Setup(T001~T003) → Foundational(T004~T010) → US1(T011~T016) → US2·US3 병렬 가능 → US4 → Polish
- US2는 US1의 응답 조립(T012)에만 의존한다. US3는 US1 엔드포인트(T013)에 의존한다.
- T027(부하 시험 실행)은 T024·T026 뒤에 한다. 이 결과가 완료 조건이다.

## MVP 범위
- **US1(T001~T016)**: 텍스트를 받아 등급·확률·근거를 돌려주는 엔드포인트와 e2e·평가 도구. 이것만으로 독립 검증·시연할 수 있다.
- 권장 1차 릴리스: US1 + US2 + US3(부하 시험 포함) ≈ 3~4MD. US4는 [NEEDS CLARIFICATION 1] 답을 받은 뒤 진행한다.
- 작업 수: 35개(Setup 3 · Foundational 7 · US1 6 · US2 3 · US3 8 · US4 4 · Polish 4)

## 진행 기록 (2026-12-17)
- 35개 작업 모두 끝. 단위 시험 `tests/test_text_api.py` 32개, 전체 457 OK(skipped 6).
- 실서버 9113: e2e 15/15, 평가셋 159문항, 부하 시험(plan '부하 시험 결과'). 커밋하지 않음.
- 사용자 결정(12-17): 결과 저장 기본 끔 · 긴 글은 앞부분만 · 1초 목표는 동시 1건 p95.
- 문서: `doc/텍스트판정API_사용설명서_20261217.md`, `doc/텍스트판정API_평가보고서_20261217.md`, `quickstart.md`, `doc/design.md` 8-1 표.
