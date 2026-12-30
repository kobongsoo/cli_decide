# Tasks: MD-005 업무 기본등급 상속

**MVP**: Phase 1~3(US1) · **US3 선행**: MD-004 택소노미 분류(TaxonomyClassifier)

## Phase 1: Setup
- [x] T001 `BUSINESS_GRADE` 설정(TAXONOMY·INFER=false·INFER_MIN_PROB 포함), 예시 매핑(BY_CODE·BY_DC_ID·BY_FOLDER) — moai_decide/config/settings.yaml, moai_decide/config/business_grades.yaml

## Phase 2: Foundational
- [x] T002 시험 먼저: 12조합 규칙표, 최장 접두, 키 우선순위(code > dc_id > folder), dc_id 조상 상속, 잘못된 등급 거부, 폐지·없는 dc_id 경고 — moai_decide/tests/test_business_grades.py
- [x] T003 business_grades.py 구현(resolve_business·decide_final_grade) — moai_decide/src/policy/business_grades.py

## Phase 3: User Story 1 — 상속·상향 (P1) 🎯 MVP
- [x] T004 [US1] 스키마 옵션(business_code·dc_id·folder_path)·결과 필드(final_grade·grade_source·business_default·business_key) — moai_decide/src/server/schemas.py
- [x] T005 [US1] 저장 직전 적용 + 근거 문구 — moai_decide/src/server/app.py
- [x] T006 [US1] result_store 컬럼, statistics에 grade_source 집계 — moai_decide/src/server/result_store.py

## Phase 3b: MD-003 연동
- [x] T006a 시험 먼저: 상향 위험을 최종 등급 기준으로(내용 O·업무 S → P(C)만), 업무 상속 C는 상향 위험 검사 제외, manual_override 우선 — moai_decide/tests/test_triage.py
- [x] T006b triage.py가 final_grade 기준으로 계산 — moai_decide/src/server/triage.py

## Phase 4: User Story 3 — AI 추정 업무 상속 (P2, MD-004 뒤)
- [x] T009 [US3] 시험 먼저: 가짜 택소노미 결과로 확률 문턱 위·아래, unassigned, 시스템 업무 우선, business_inferred_candidate, 검토 사유 inferred_business_raise — moai_decide/tests/test_business_grades.py
- [x] T010 [US3] resolve_business에 추정 단계 추가(택소노미 결과 재사용, 없으면 판정 호출) — moai_decide/src/policy/business_grades.py, moai_decide/src/server/app.py
- [x] T011 [US3] triage에 inferred_business_raise 사유(TRIAGE.REVIEW_INFERRED_RAISE) — moai_decide/src/server/triage.py
- [x] T012 [US3] MD-004 정답지로 INFER_MIN_PROB별 상속 정확도 측정(SC-001b) — specs/MD-004-taxonomy-classify-poc/택소노미PoC_평가보고서_20261216.md

## Phase 5: User Story 2 — 관리 API (P2)
- [x] T007 [US2] `GET /policy/business-grades`, `POST /policy/reload` — moai_decide/src/server/app.py

## Phase 6: Polish
- [x] T008 사용설명서(N2SF 가이드 대응, 업무를 시스템이 줄 때와 AI가 추정할 때의 차이, statistics의 grade_source 보는 법) — 업무기본등급_사용설명서_20261216.md
