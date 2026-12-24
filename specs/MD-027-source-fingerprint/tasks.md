# Tasks: MD-027 기밀 원본 지문 등록 + 파생 문서 등급 상속

- **기준 커밋**: cli_decide `cf12b7a` · **작성일**: 2026-12-22 · **백로그 ID**: MD-027
- **MVP**: Phase 1~4(US1 + US2) — 등록 · 승인 · 분류 때 상속. 둘이 함께여야 가치가 생김(SC-001 · SC-002 · SC-004 · SC-005).
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저. 경로는 `moai_decide/` 기준.
- **의존**: Phase 2 → 모든 스토리. US2 는 US1 뒤. US3 는 US1 뒤(US2 와 병렬 가능). 전체 글 추출은 MD-026 T006 · T007 과 같은 작업 — 먼저 끝난 쪽 것을 쓴다.
- **구현 기록(2026-12-22)**: MinHash · LSH 대신 해시 표본 스케치로 만듦(까닭은 plan.md Phase 0 결과). T005 · T007 의 MinHash · 밴드 항목은 스케치 · 색인으로, T012 · T015 의 시험은 `tests/test_fingerprint.py` 에 있음. T021 은 문턱 0.3 유지, `ENABLED` 는 false 그대로.

## Phase 1: Setup
- [x] T001 `FINGERPRINT` 절 · `TRIAGE.REVIEW_FINGERPRINT_RAISE` — config/settings.yaml
- [x] T002 [P] 공통 문구 예시 파일 — config/fingerprint_boilerplate.yaml
- [x] T003 [P] 평가셋 생성기(원본 10 × 변형 4, 무관 100 중 양식 공유 30, 가짜 정보 · SOURCES.md) — tests/make_fingerprint_samples.py · tests/samples/fingerprint/
- [x] T004 shingle 크기 · 밴드 구성 · 포함률 추정 오차 · 저장 위치 · grade_source 우선순위 조사 → plan Phase 0 기록 — specs/MD-027-source-fingerprint/plan.md

## Phase 2: Foundational
- [x] T005 시험 먼저: 정규화 · shingle · MinHash 결정성(같은 글 같은 서명) · 공통 문구 제외 · Jaccard/포함률 추정이 정확 계산과 ±0.05 — tests/test_fingerprint.py
- [x] T006 지문 계산 — src/policy/fingerprint.py
- [x] T007 시험 먼저: 저장소 등록 · 상태 전이(pending → active → disabled) · 지우기(서명 · 밴드 삭제, 이력 남음) · LSH 후보 조회 · DB 에 본문 글 없음(SC-004) — tests/test_fingerprint.py
- [x] T008 `FingerprintStore` — src/server/fingerprint_store.py
- [x] T009 [P] (ec0d5b2 에서 먼저 끝남) 전체 글 추출(MD-026 의 `extract_text(keep_spans=True)` 가 없으면 `max_chars=0` 경로만 먼저) — src/extractor/text_extractor.py

## Phase 3: User Story 1 — 등록 · 승인 (P1) 🎯 MVP
- [x] T010 [US1] 시험 먼저: POST /fingerprints(path · request_id), 짧은 글 400, 승인자 분리, 승인 뒤 policy_version 변경 — tests/test_fingerprint.py
- [x] T011 [US1] 관리 API(등록 · 승인 · 목록 · 이력) · 스키마 — src/server/app.py · src/server/schemas.py
- [x] T012 [US1] active 지문 목록 지문 등록 — src/server/app.py · tests/test_policy_version.py

## Phase 4: User Story 2 — 파생본 탐지 · 상속 (P1) 🎯 MVP
- [x] T013 [US2] 시험 먼저: 파생본 → final_grade C · grade_source fingerprint · probs 그대로, 내용이 이미 C 면 content, 여러 지문 일치 시 하나 + others, 끔 · 지문 0 이면 지금과 같음(SC-005) — tests/test_fingerprint.py
- [x] T014 [US2] `_classify_document` 에 조회 · 상향(업무 기본등급 · 탐지기와 같은 자리) — src/server/app.py
- [x] T015 [P] [US2] 트리아지 사유 `fingerprint_raise` — src/server/triage.py · tests/test_triage.py
- [x] T016 [US2] 측정: 파생 40 · 무관 100 · 지문 1,000개 지연(SC-001~003) — tools/measure_fingerprint.py · doc/원본지문_평가보고서_YYYYMMDD.md

## Phase 5: User Story 3 — 등록 전 시험 · 끄기 (P2)
- [x] T017 [US3] 시험 먼저: /test 파일별 포함률 · `many_matches` 경고, disable 뒤 미사용 · policy_version 변경, DELETE 뒤 서명 없음 · 이력 있음 — tests/test_fingerprint.py
- [x] T018 [US3] `/test` · `/disable` · `DELETE` — src/server/app.py · src/server/fingerprint_store.py

## Phase 6: Polish
- [x] T019 [P] 사용설명서(등록 절차 · 승인 · 문턱 고르기 · 공통 문구 관리) — doc/원본지문_사용설명서_YYYYMMDD.md
- [x] T020 [P] (이 브랜치에 없는 미추적 파일이라 넣을 문장만 전달함) 규칙 적용 순서 설명서에 지문 상향 위치 — report/규칙적용순서_설명서_20261217.md
- [x] T021 측정 결과로 문턱 기본값 갱신(ENABLED 전환은 사용자 확인) · 전체 시험 회귀 · spec.md 상태 갱신 — config/settings.yaml · specs/MD-027-source-fingerprint/spec.md
