# Tasks: MD-007 문서 ID 기준 등급 조회 API

- **기준 커밋**: 7fe02d4 · **작성일**: 2026-12-17
- **입력**: `spec.md`, `plan.md` (같은 폴더)
- 형식: `- [x] T### [P] [US#] 설명 — 파일 경로` ([P] = 다른 파일이라 병렬 가능). 테스트를 먼저 쓰고 실패를 확인한 뒤 구현한다.

## Phase 1: Setup
- [x] T001 settings.yaml 에 `GRADES_API` 섹션(ENABLED·MAX_IDS·AI_ALLOWED_GRADES·BLOCK_WHEN_REVIEW_PENDING) 추가, `[bong][2026-12-17] MD-007` 주석 — moai_decide/config/settings.yaml
- [x] T002 [P] 테스트 뼈대: 임시 DB fixture, `save_result`로 doc_id 행 넣는 헬퍼 — moai_decide/tests/test_grades_api.py

## Phase 2: Foundational (모든 스토리의 전제)
- [x] T003 `ResultStore.get_latest_by_doc_ids(doc_ids)` 테스트 작성(최신 1건·실패 행·없음) — moai_decide/tests/test_grades_api.py
- [x] T004 `get_latest_by_doc_ids` 구현: `WHERE doc_id IN (…)` 문서별 MAX(id), dict 반환 — moai_decide/src/server/result_store.py
- [x] T005 [P] `GradeEntry`·`GradesResponse`·`GradesLookupRequest` 스키마 — moai_decide/src/server/schemas.py

## Phase 3: User Story 1 — 문서 ID 묶음 등급 조회 (P1) 🎯 MVP
**독립 검증**: 3건 분류(1건 사람 확정) + 없는 ID 1건 조회 → 등급·사람 확정·not_found 확인
- [x] T006 [US1] 테스트: 최신 결과만, 사람 확정 우선, not_found·error 표시, 중복 ID 제거, 요청 순서 유지 — moai_decide/tests/test_grades_api.py
- [x] T007 [US1] 테스트: ID 0개·MAX_IDS 초과·ID 256자 초과 → 400, ENABLED=false → 503 — moai_decide/tests/test_grades_api.py
- [x] T008 [US1] `effective_grade(row)` (final_grade→code, 검토 대기면 provisional과 높은 쪽) · `build_grade_entry(doc_id, row)` — moai_decide/src/server/grades.py
- [x] T009 [US1] `GET /grades`·`POST /grades/lookup` 엔드포인트, 입력 정리·상한 검사 — moai_decide/src/server/app.py
- [x] T010 [US1] 성능 확인: 100건 조회 p95 측정 스크립트(SC-001) — moai_decide/tests/test_grades_api.py

**Checkpoint**: US1만으로 인덱서가 등급을 조회할 수 있다(MVP).

## Phase 4: User Story 2 — 외부 AI 전송 허용 여부 (P1)
**독립 검증**: O 자동확정·O 검토대기·S·C·없음 → 허용/거부·사유 매트릭스
- [x] T011 [US2] 테스트: 사유 코드 5종(grade_o·grade_not_o·review_pending·not_classified·classify_failed), C·S 허용 0건(SC-004) — moai_decide/tests/test_grades_api.py
- [x] T012 [US2] `ai_gate(row, settings)` 구현, `build_grade_entry`에 `ai_allowed`·`ai_reason` 연결 — moai_decide/src/server/grades.py

## Phase 5: User Story 3 — 콜백 정합·연동 계약 (P2)
**독립 검증**: 비동기 분류 콜백 본문과 조회 값 비교
- [x] T013 [US3] 테스트: `callback.build_payload` 결과의 `result.code`·`policy_version`·`result.request_id`와 조회 응답 일치(SC-003) — moai_decide/tests/test_grades_api.py
- [x] T014 [P] [US3] 연동 계약 문서: 필드 의미, 조회·콜백 사용 시점, '모르면 막음', 인덱서 청크 메타(`grade`·`policy_version`·`classified_at`) 권장, AI 프록시 흐름 — moai_decide/doc/MD-007_등급조회_연동계약.md
  - 실제 위치: `doc/MD-007_등급조회_연동계약.md` (다른 설명서와 같은 저장소 최상위 doc/ — moai_decide/doc 는 비어 있음)

## Phase 6: Polish
- [x] T015 [P] README/API 문서에 `/grades` 추가 — moai_decide/README 또는 doc/ API 목록
  - `doc/design.md` 8-1 엔드포인트 표 · app.py 머리 주석에 추가 (moai_decide/README 없음)
- [x] T016 전체 회귀 `pytest tests/test_triage.py tests/test_async_jobs.py tests/test_grades_api.py -q`
  - 실제: `.venv/bin/python -m unittest discover -s tests -p 'test_*.py'` → 425 OK (skipped 6) (2026-12-17)
- [x] T017 quickstart(plan.md) 수동 검증 후 결과 메모
  - 2026-12-17 임시 DB · 포트 9111 · 실제 LLM: T-1 O 허용 · T-2 C 거부 · NOPE not_found, 콜백 값 2/2 일치, T-1 → S 상향 뒤 S · manual · 거부, 최신 실패 → error · classify_failed, 400 · 401 · 503 확인, 100건 HTTP p95 2.4ms. 기록은 `doc/등급조회API_사용설명서_20261217.md` 7장

## 의존 관계
- T001·T002 → T003 → T004 → (T005 병렬) → US1(T006~T010) → US2(T011~T012) → US3(T013~T014) → Polish
- US2는 US1의 `build_grade_entry`에 필드를 더하므로 US1 뒤. T014(문서)는 T005 이후 언제든 병렬.
- **MVP 범위**: Phase 1~3(T001~T010). US1만으로 독립 검증 가능.

## 구현 메모 (2026-12-17)
- 미정 항목 결정: 최신 결과가 실패면 `status=error` · `ai_allowed=false` · `ai_reason=classify_failed`, 직전 성공 등급은 `last_success_grade` 로 참고만 (안전한 쪽 — 사용자가 다시 정할 수 있음)
- 응답에 `error_code` · `last_success_grade` · `last_success_request_id` 필드 추가 (plan 데이터 모델 외), 설정에 `MAX_ID_LENGTH` 추가
- `grade_source` 는 저장 컬럼값 그대로 (`content` · `business` · `business_inferred` · `manual`), 비어 있으면 `content` — plan 의 `classify`·`business_default` 표기는 기존 컬럼 값에 맞춤
- 테스트는 httpx 가 없어 TestClient 대신 서버 함수 직접 호출 (기존 test_triage 와 같은 방식). 실제 HTTP 는 실서버로 확인

