# Tasks: MD-016 기관별 비공개 세부기준 오버레이

- **기준 커밋**: cli_decide `7fe02d4` · **작성일**: 2026-12-17
- **MVP**: Phase 1~3(US1) — 세부기준 적재·지문 + 세부항목 2단 판정 + 근거 필드. US1만으로 독립 검증 가능(SC-001·SC-002·SC-005).
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저.

## Phase 1: Setup
- [ ] T001 `AGENCY_CRITERIA` 절 추가(ENABLED=false·DIR·DEFAULT·INJECT_ITEM·INJECT_CSO=false·MIN_PROB·MAX_CHOICES·CSO_MAX_CHARS) — moai_decide/config/settings.yaml
- [ ] T002 [P] 스키마 설명서 — moai_decide/config/agency_criteria/README.md
- [ ] T003 [P] 서울시 공개 세부기준 샘플(출처·판 머리 기록, 호 5~8 중심) — moai_decide/config/agency_criteria/seoul.yaml

## Phase 2: Foundational (모든 스토리 선행)
- [ ] T004 시험 먼저: YAML 로드·검증(호 키 1~8, ID 중복, 호당 보기 상한, DEFAULT_GRADE 값, 깨진 파일은 그 기관만 거부), 숫자 보기 번호 다시 매기기 — moai_decide/tests/test_agency_criteria.py
- [ ] T005 `agency_criteria.py` 구현(load_agency_dir·AgencyCriteria·CriteriaItem·choices_for(item)·cso_summary()) — moai_decide/src/policy/agency_criteria.py
- [ ] T006 시험 먼저: 기관 파일 등록 시 묶음 지문 변경, `components_for(["agency_criteria:seoul"])`, `_unregistered_policy_files()`에서 빠짐 — moai_decide/tests/test_policy_version.py(새 시험 함수 추가)
- [ ] T007 startup 적재 + `_g_policy_registry.register_file(name=f"agency_criteria:{key}")`, 전역 `_g_agency_criteria` — moai_decide/src/server/app.py

## Phase 3: User Story 1 — 세부항목 근거 (P1) 🎯 MVP
- [ ] T008 [US1] 시험 먼저: 가짜 VLM logprobs로 세부항목 1위·문턱 미만 none·세부항목 없는 호 skipped·O 판정 미호출·VLM 오류 error — moai_decide/tests/test_agency_criteria.py
- [ ] T009 [US1] 시험 먼저: 기능 켬/끔에서 label·probabilities 동일(SC-002, 분류기 가짜) — moai_decide/tests/test_agency_criteria.py
- [ ] T010 [US1] `build_options(grade, agency=None)` 보기 설명에 세부항목 이름 덧붙임 + `estimate_criteria()` 추가 — moai_decide/src/classifier/item_estimator.py
- [ ] T011 [P] [US1] `Rationale`에 agency·criteria_id·criteria_name·criteria_prob·criteria_status — moai_decide/src/server/schemas.py
- [ ] T012 [US1] 문서·이미지·동영상·CAD 분류 경로에서 세부 호수 추정 뒤 `estimate_criteria()` 호출, `apply_item_estimate` 근거 문장에 기관 세부항목 덧붙임, 적용 결과 `policy_components`에 기관 지문 포함 — moai_decide/src/server/app.py, moai_decide/src/classifier/item_estimator.py
- [ ] T013 [P] [US1] agency·criteria_id 컬럼(_add_missing_columns), `/statistics`에 criteria_id 집계 — moai_decide/src/server/result_store.py
- [ ] T014 [US1] 시험 먼저 → 구현: 세부항목 DEFAULT_GRADE ≠ 판정 등급이면 review_reason `agency_criteria_mismatch`(등급 불변) — moai_decide/tests/test_triage.py, moai_decide/src/server/triage.py
- [ ] T015 [US1] 검증셋 30건(담당자 세부항목 정답)으로 정답률·지연 측정(SC-001·SC-003) — moai_decide/doc/기관세부기준_평가보고서_2026MMDD.md

## Phase 4: User Story 2 — 본 판정 주입 (P2, 측정 후 켬)
- [ ] T016 [US2] 시험 먼저: INJECT_CSO 켬 시 보기 B/A 설명에 요약이 붙고 CSO_MAX_CHARS 초과 시 예시 제거→자르기·경고, 끔이면 메시지 문자열 동일 — moai_decide/tests/test_agency_criteria.py
- [ ] T017 [US2] `build_cso_messages(…, agency_summary=None)`와 `LlmClassifier` 호출부 연결 — moai_decide/src/classifier/llm_classifier.py, moai_decide/src/server/app.py
- [ ] T018 [US2] 평가셋 켬/끔 비교(정확도 쌍대 95% 구간·ECE·과잉 분류율, SC-004) 보고서 — moai_decide/doc/기관세부기준_평가보고서_2026MMDD.md

## Phase 5: User Story 3 — 기관 선택·조회·다시 읽기 (P3)
- [ ] T019 [US3] 시험 먼저: options.agency 정상·미적재·경로 문자열 400 `UNKNOWN_AGENCY`, reload 오류 시 이전 유지 409 — moai_decide/tests/test_agency_criteria.py
- [ ] T020 [P] [US3] `ClassifyOptions.agency` — moai_decide/src/server/schemas.py
- [ ] T021 [US3] `GET /policy/agency-criteria`, `POST /policy/reload`에 기관 기준 다시 읽기·지문 재등록 — moai_decide/src/server/app.py

## Phase 6: Polish
- [ ] T022 [P] 재분류 조건 `component_changed=agency_criteria:seoul` 동작 확인 시험(SC-005) — moai_decide/tests/test_reclassify.py
- [ ] T023 [P] 설계서·운영 문서에 세부기준 절 추가 — moai_decide/doc/ (기존 design 문서에 새 절, 새 파일이면 agency_criteria 안내)
- [ ] T024 전체 회귀 `pytest moai_decide/tests -q`, quickstart 1~5 수행

## 의존 관계
- T001 → T004·T005 → T007 → Phase 3
- T008·T009 → T010 → T012 / T011·T013은 T012와 병렬
- T014는 T012 뒤, T015는 T012·T013 뒤
- US2(Phase 4)·US3(Phase 5)는 Phase 3 뒤 서로 독립. T018 통과 전에는 INJECT_CSO를 켜지 않는다.
- 총 24개 작업(Setup 3 · Foundational 4 · US1 8 · US2 3 · US3 3 · Polish 3)
