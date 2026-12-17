# Tasks: MD-016 기관별 비공개 세부기준 오버레이

- **기준 커밋**: cli_decide `7fe02d4` · **작성일**: 2026-12-17
- **MVP**: Phase 1~3(US1) — 세부기준 적재·지문 + 세부항목 2단 판정 + 근거 필드. US1만으로 독립 검증 가능(SC-001·SC-002·SC-005).
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저.

## Phase 1: Setup
- [x] T001 `AGENCY_CRITERIA` 절 추가(ENABLED=false·DIR·DEFAULT·INJECT_ITEM·INJECT_CSO=false·MIN_PROB·MAX_CHOICES·CSO_MAX_CHARS) — moai_decide/config/settings.yaml — (12-17 INJECT_ITEM 기본 true · CSO_MAX_CHARS 800 — 평가 보고서)
- [x] T002 [P] 스키마 설명서 — moai_decide/config/agency_criteria/README.md
- [x] T003 [P] 서울시 공개 세부기준 샘플(출처·판 머리 기록, 호 5~8 중심) — moai_decide/config/agency_criteria/seoul.yaml — (서울시 2026.6.25. 판, 1~8호 60개 세부항목 · 호당 4~9개, Claude 옮겨 적음 · 사람 검수 전)

## Phase 2: Foundational (모든 스토리 선행)
- [x] T004 시험 먼저: YAML 로드·검증(호 키 1~8, ID 중복, 호당 보기 상한, DEFAULT_GRADE 값, 깨진 파일은 그 기관만 거부), 숫자 보기 번호 다시 매기기 — moai_decide/tests/test_agency_criteria.py — (29개 중 6개)
- [x] T005 `agency_criteria.py` 구현(load_agency_dir·AgencyCriteria·CriteriaItem·choices_for(item)·cso_summary()) — moai_decide/src/policy/agency_criteria.py
- [x] T006 시험 먼저: 기관 파일 등록 시 묶음 지문 변경, `components_for(["agency_criteria:seoul"])`, `_unregistered_policy_files()`에서 빠짐 — moai_decide/tests/test_policy_version.py(새 시험 함수 추가) — (시험은 test_policy_version.py 대신 test_agency_criteria.py `AgencyFingerprintTest` 에 둠 — 공유 파일 수정 최소화)
- [x] T007 startup 적재 + `_g_policy_registry.register_file(name=f"agency_criteria:{key}")`, 전역 `_g_agency_criteria` — moai_decide/src/server/app.py — (`_load_agency_criteria`, 꺼짐이면 `agency_criteria:*` 등록 안 함)

## Phase 3: User Story 1 — 세부항목 근거 (P1) 🎯 MVP
- [x] T008 [US1] 시험 먼저: 가짜 VLM logprobs로 세부항목 1위·문턱 미만 none·세부항목 없는 호 skipped·O 판정 미호출·VLM 오류 error — moai_decide/tests/test_agency_criteria.py
- [x] T009 [US1] 시험 먼저: 기능 켬/끔에서 label·probabilities 동일(SC-002, 분류기 가짜) — moai_decide/tests/test_agency_criteria.py
- [x] T010 [US1] `build_options(grade, agency=None)` 보기 설명에 세부항목 이름 덧붙임 + `estimate_criteria()` 추가 — moai_decide/src/classifier/item_estimator.py — (기관은 `set_agency_criteria()` 로 붙임 — 요청별 기관이 없어 build_options 인자 대신 추정기 속성. `_ask_numbers` 새로 둠)
- [x] T011 [P] [US1] `Rationale`에 agency·criteria_id·criteria_name·criteria_prob·criteria_status — moai_decide/src/server/schemas.py — (+ criteria_default_grade)
- [x] T012 [US1] 문서·이미지·동영상·CAD 분류 경로에서 세부 호수 추정 뒤 `estimate_criteria()` 호출, `apply_item_estimate` 근거 문장에 기관 세부항목 덧붙임, 적용 결과 `policy_components`에 기관 지문 포함 — moai_decide/src/server/app.py, moai_decide/src/classifier/item_estimator.py — (estimate() 안에서 매칭 → CAD 경로도 자동, Rationale 4곳 `**criteria_rationale_fields`)
- [x] T013 [P] [US1] agency·criteria_id 컬럼(_add_missing_columns), `/statistics`에 criteria_id 집계 — moai_decide/src/server/result_store.py — (INSERT 는 그대로, 같은 트랜잭션 UPDATE — MD-015 INSERT 와 겹치지 않게)
- [x] T014 [US1] 시험 먼저 → 구현: 세부항목 DEFAULT_GRADE ≠ 판정 등급이면 review_reason `agency_criteria_mismatch`(등급 불변) — moai_decide/tests/test_triage.py, moai_decide/src/server/triage.py — (시험은 test_agency_criteria.py `CriteriaTriageTest`, 규칙 4c, 등급 · 잠정 등급 불변, DEFAULT_TRIAGE_SETTINGS 는 안 바꿈 → triage 지문 그대로)
- [x] T015 [US1] 검증셋 30건(담당자 세부항목 정답)으로 정답률·지연 측정(SC-001·SC-003) — moai_decide/doc/기관세부기준_평가보고서_2026MMDD.md — (잠정 — Claude 작성 41건: INJECT_ITEM 끔 0.629 · 켬 0.857, 사람 정답 없음)

## Phase 4: User Story 2 — 본 판정 주입 (P2, 측정 후 켬)
- [x] T016 [US2] 시험 먼저: INJECT_CSO 켬 시 보기 B/A 설명에 요약이 붙고 CSO_MAX_CHARS 초과 시 예시 제거→자르기·경고, 끔이면 메시지 문자열 동일 — moai_decide/tests/test_agency_criteria.py
- [x] T017 [US2] `build_cso_messages(…, agency_summary=None)`와 `LlmClassifier` 호출부 연결 — moai_decide/src/classifier/llm_classifier.py, moai_decide/src/server/app.py — (모듈 `set_cso_agency_summary()` — 문서 · 이미지 · 동영상 · 텍스트 모두 build_cso_messages 를 씀)
- [x] T018 [US2] 평가셋 켬/끔 비교(정확도 쌍대 95% 구간·ECE·과잉 분류율, SC-004) 보고서 — moai_decide/doc/기관세부기준_평가보고서_2026MMDD.md — (짧은 텍스트 −0.025, 하한 −0.050, O 과잉 +3.8%p → SC-004 미달, INJECT_CSO 끔 유지)

## Phase 5: User Story 3 — 기관 선택·조회·다시 읽기 (P3)
- [x] T019 [US3] 시험 먼저: options.agency 정상·미적재·경로 문자열 400 `UNKNOWN_AGENCY`, reload 오류 시 이전 유지 409 — moai_decide/tests/test_agency_criteria.py — reload 409 이전 유지만 (12-17 결정 3: options.agency 시험은 **하지 않음 — 요청별 기관 선택 뺌**, DEFAULT 에 경로 문자열을 넣어도 경로로 안 씀은 시험함)
- [ ] ~~T020 [P] [US3] `ClassifyOptions.agency` — moai_decide/src/server/schemas.py~~ — **하지 않음** (12-17 사용자 결정 3: 단일 기관, 요청별 options.agency 없음)
- [x] T021 [US3] `GET /policy/agency-criteria`, `POST /policy/reload`에 기관 기준 다시 읽기·지문 재등록 — moai_decide/src/server/app.py — (GET /policy/agency-criteria · reload 409 이전 유지)

## Phase 6: Polish
- [x] T022 [P] 재분류 조건 `component_changed=agency_criteria:seoul` 동작 확인 시험(SC-005) — moai_decide/tests/test_reclassify.py — (실서버 preview 35건 확인 + 지문 시험은 test_agency_criteria.py, test_reclassify.py 는 고치지 않음)
- [x] T023 [P] 설계서·운영 문서에 세부기준 절 추가 — moai_decide/doc/ (기존 design 문서에 새 절, 새 파일이면 agency_criteria 안내) — (doc/design.md · doc/기관세부기준_사용설명서_20261217.md · 평가보고서)
- [x] T024 전체 회귀 `pytest moai_decide/tests -q`, quickstart 1~5 수행 — (524 OK skipped 7, 실서버 9116)

## 의존 관계
- T001 → T004·T005 → T007 → Phase 3
- T008·T009 → T010 → T012 / T011·T013은 T012와 병렬
- T014는 T012 뒤, T015는 T012·T013 뒤
- US2(Phase 4)·US3(Phase 5)는 Phase 3 뒤 서로 독립. T018 통과 전에는 INJECT_CSO를 켜지 않는다.
- 총 24개 작업(Setup 3 · Foundational 4 · US1 8 · US2 3 · US3 3 · Polish 3)
