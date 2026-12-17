# Tasks: MD-012 기록물 등록부 공개구분 점검 모드

- **기준 커밋**: cli_decide `7fe02d4` · **작성일**: 2026-12-17
- **입력**: `specs/MD-012-registry-audit/spec.md`, `plan.md`
- **형식**: `[P]` = 다른 파일이라 병렬 가능, `[USn]` = 사용자 스토리. 시험 작업을 구현 앞에 둔다.
- **MVP**: Phase 1~3 (US1 — `POST /audit/batch` 가 행별 불일치 유형을 JSON으로 돌려줌). US1만으로 독립 검증 가능.

## Phase 1: Setup
- [x] T001 `AUDIT` 설정 절 추가(ENABLED · MAX_ROWS · REUSE_EXISTING · ENCODINGS · COLUMNS · DISCLOSURE_MAP · ITEM_TO_GRADE · PARTIAL_WITHOUT_ITEM · MIN_GRADE_PROB), `[bong][2026-12-17]` 주석 — moai_decide/config/settings.yaml
- [x] T002 [P] 표본 등록부 20행(일부러 틀린 행 5개, 부분공개 · 여러 호수 · 해석 불가 · 허용 폴더 밖 경로 포함) UTF-8 · CP949 두 판 — moai_decide/tests/samples/audit/registry_sample.csv, registry_sample_cp949.csv

## Phase 2: Foundational
- [x] T003 시험 먼저: 열 이름 별칭 · 인코딩 자동 판별 · 공개구분 정규화 · 호수 파싱("5,7호", "제7호", 빈칸) · 기대 등급 계산 — moai_decide/tests/test_audit.py
- [x] T004 등록부 읽기 `read_registry()` · `normalize_disclosure()` · `parse_items()` · `expected_grade()` — moai_decide/src/server/audit.py
- [x] T005 시험 먼저: audits · audit_items 생성 · 저장 · 조회, 기존 DB 자동 마이그레이션 — moai_decide/tests/test_audit.py
- [x] T006 `audits` · `audit_items` 테이블과 `save_audit()` · `get_audit()` · `list_audit_items()` — moai_decide/src/server/result_store.py
- [x] T007 [P] `AuditRequest` · `AuditItem` · `AuditResponse` 스키마 — moai_decide/src/server/schemas.py

## Phase 3: User Story 1 — 등록부와 판정 비교 (P1) 🎯 MVP
- [x] T008 [US1] 시험 먼저: `compare_row()` 유형 판정(match · under_disclosure · over_restriction · item_mismatch · register_unparsed · judge_failed), 우선순위, coverage 낮은 추정은 호수 비교 생략 — moai_decide/tests/test_audit.py
- [x] T009 [US1] `compare_row()` — `rationale.estimated_item` · `estimated_items` · `probs` 사용 — moai_decide/src/server/audit.py
- [x] T010 [US1] 시험 먼저: `run_audit()` 가 판정 함수(가짜)를 행마다 부르고, 경로 거부 · 판정 예외 행이 다른 행을 막지 않음(FR-007), 같은 파일 중복 행은 한 번만 판정 — moai_decide/tests/test_audit.py
- [x] T011 [US1] `run_audit()` — `validate_source_path()` 검사 → `_classify_and_save(request, batch_id=audit_id, history_cause="audit")` 주입형 호출 → `compare_row()` → `save_audit()` — moai_decide/src/server/audit.py
- [x] T012 [US1] 시험 먼저: 점검 전후 `classify_results` 의 기존 행 label · review_status · manual_override 변화 0 (SC-002) — moai_decide/tests/test_audit.py
- [x] T013 [US1] `POST /audit/batch`(multipart · JSON), `GET /audit/{audit_id}`, 503(ENABLED=false) · 400(열 누락 · MAX_ROWS 초과) — moai_decide/src/server/app.py
- [x] T014 [US1] 표본 20행 E2E: 실제 LLM · VLM 서버로 유형별 건수 확인, 결과를 spec SC-001 기준값으로 기록 — moai_decide/tests/test_audit.py (e2e 표시, 기본 건너뜀)

## Phase 4: User Story 2 — CSV · HTML 리포트 (P2)
- [x] T015 [P] [US2] 시험 먼저: CSV 행 수 = 등록부 행 수, HTML 유형별 합계 = CSV 합계, "참고용" 문구 포함(FR-009) — moai_decide/tests/test_audit.py
- [x] T016 [US2] `build_csv()`(utf-8-sig) · `build_html()`(유형별 표 · 과소 의심 먼저 · 호수 분포 · 행별 근거, `html.escape`) — moai_decide/src/server/audit_report.py
- [x] T017 [US2] `GET /audit/{audit_id}/report?format=csv|html` — moai_decide/src/server/app.py

## Phase 5: User Story 3 — 기존 판정 재사용 (P3)
- [x] T018 [US3] 시험 먼저: 같은 sha256 + 같은 policy_version + success 면 재사용(reused=1), 정책 지문이 바뀌면 새 판정 — moai_decide/tests/test_audit.py
- [x] T019 [US3] `ResultStore.find_by_hash()` 결과에서 현재 정책 지문(`_g_policy_registry`)과 같은 최신 성공 결과 고르기, `reuse_existing` 옵션 — moai_decide/src/server/audit.py
- [x] T020 [US3] 재사용 100행 5초 이내 측정(SC-003) — moai_decide/tests/test_audit.py

## Phase 6: Polish
- [x] T021 [P] README · 설계 문서에 점검 모드 사용법 · 대응 규칙 설명 추가 — moai_decide/doc/ (기존 API 문서 옆에 새 절)
- [x] T022 [P] 대응 규칙 기관별 예시(부분공개 처리 2안) — moai_decide/config/settings.yaml 주석
- [x] T023 quickstart 1~5 수행 후 결과를 spec 성공 기준 표에 기록 — specs/MD-012-registry-audit/spec.md(새 판으로)

## 의존 관계
- T001 → T003·T004 → T008·T009 → T010·T011 → T013 (MVP)
- T005·T006 → T011, T007 → T013
- US2(T015~T017)는 T006 · T013 뒤, US3(T018~T020)는 T011 뒤 — US2와 US3은 서로 독립(병렬 가능)
- T014 · SC-001 최종 검증은 실제 등록부 샘플 확보(NEEDS CLARIFICATION 1) 뒤

## 작업 수
- 전체 23개 (Setup 2 · Foundational 5 · US1 7 · US2 3 · US3 3 · Polish 3), MVP = T001~T014

## 구현 기록 (2026-12-17, 계획과 다른 점)
- T006 저장소는 `result_store.py` 대신 새 파일 `src/server/audit_store.py`(AuditStore, 같은 DB 파일) — 여러 기능이 함께 고치는 파일을 건드리지 않으려고.
- T007 · T013 · T017 스키마 · 라우트는 `src/server/audit_api.py`(Pydantic 모델 + `register_audit_routes`), `app.py` 에는 머리 주석과 파일 끝 등록 블록만.
- T004 · T009 · T011 · T019 은 `src/server/registry_audit.py` (plan 의 `audit.py`).
- 업로드는 multipart 대신 JSON(`registry_path` · `csv_text` · `rows`) — 서버 환경에 `python-multipart` 없음.
- `_classify_and_save` 에 `history_cause="audit"` 은 넘기지 않음 (등급 이력 원인이 덮이지 않게), 점검 출처는 `batch_id='audit-…'`.
- T014 E2E 는 시험 파일 대신 실서버 9117 로 서울 99행 · 20행(틀린 5행) 실행 → `doc/등록부점검_평가보고서_20261217.md`. 시험 파일에는 서울 등록부 읽기 시험만(폴더 없으면 건너뜀).
- T021 은 `doc/design.md` 8-1 표 · 안내 + `doc/등록부점검_사용설명서_20261217.md`, T022 는 settings.yaml `PARTIAL_WITHOUT_ITEM` 주석.
- 시험: `tests/test_audit.py` 39개, 전체 563 OK (skipped 7).
