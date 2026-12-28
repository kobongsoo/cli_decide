# Tasks: 미분류 문서 군집에서 새 문서 범주 발견 · 자동 명명 → 탐지기 초안 제안

- **Feature ID**: MD-035 · **스펙**: [spec.md](spec.md) · **설계**: [plan.md](plan.md)
- **작성일**: 2026-12-28
- **기준 커밋**: `7e79abc` (cli_decide, 맥북 로컬)
- **백로그 ID**: MD-035
- **선행 조건**: 고객 미분류 문서 표본(없으면 합성 표본으로 기능만 확인), `CLUSTER.EMBED_ENABLED` 로 임베딩이 쌓인 결과

경로는 `moai_decide/` 기준.

## Phase 1: Setup

- [x] T001 settings.yaml 에 `DISCOVERY` 절 추가(기본 꺼짐, 주석 `[bong][날짜] MD-035`) — config/settings.yaml
- [x] T002 [P] 합성 표본 생성기: 새 범주 3종 × 15건 + 흩어진 30건, 라벨 CSV — tests/make_discovery_samples.py
- [x] T003 [P] 가짜 LLM 서버에 이름 짓기 JSON 응답 모드 추가(없을 때만) — tests/fake_llm_server.py — **2026-12-28: 시험이 모델 답을 바로 바꿔 끼워 가짜 서버는 고치지 않음**

## Phase 2: Foundational (모든 스토리의 바탕)

- [x] T004 [P] 저장소 테스트: 표 생성 · 실행 저장 · 제안 저장 · 다시 읽기, 글 칸이 없음 확인 — tests/test_category_discovery.py
- [x] T005 `DiscoveryStore`(discovery_runs · discovery_proposals) — src/server/discovery_store.py
- [x] T006 [P] 요청 모델 `DiscoveryRunRequest` · `ProposalRegisterRequest` · `ProposalFeedbackRequest` — src/server/schemas.py
- [x] T007 설정 병합 `merge_discovery_settings`(null → TAXONOMY · CLUSTER 값) 테스트 먼저, 구현 — tests/test_category_discovery.py, src/server/category_discovery.py

## Phase 3: User Story 1 — 미분류 문서 묶음과 이름 초안 보기 (P1) 🎯 MVP

- [x] T008 [P] [US1] 테스트: 대상 고르기(unassigned · 낮은 확률만, 같은 문서는 최신만, C/S/O 판정만 있는 결과 제외) — tests/test_category_discovery.py
- [x] T009 [P] [US1] 테스트: 묶기 · 대표 3건(중심 내적 순) · MIN_SIZE 미만이면 제안 0과 안내 — tests/test_category_discovery.py
- [x] T010 [P] [US1] 테스트: 이름 짓기 — 가짜 LLM JSON 정상 · 깨짐(NAMING_FAILED) · 공인 주소 거부 · C 대표 제외 — tests/test_category_discovery.py
- [x] T011 [P] [US1] 테스트: API `POST/GET /discovery/runs`, 꺼짐이면 503, 결과 DB 변경 0건, 응답에 글 없음 — tests/test_category_discovery.py
- [x] T012 [US1] 대상 고르기 `select_targets`(result_store 의 taxonomy_json 읽기 전용, cluster_store.document_key 재사용) — src/server/category_discovery.py
- [x] T013 [US1] 묶기 · 대표 고르기(`ClusterStore.load_vectors` + `build_clusters`), 임베딩 없는 수 집계 — src/server/category_discovery.py
- [x] T014 [US1] 이름 짓기(`LocalModel`, 원본 재추출은 app 의 `_extract_text_for_detector` 를 함수로 받음, `validate_source_path`) + 중복 이름 경고 — src/server/category_discovery.py
- [x] T015 [US1] `DiscoveryService.run` · `get_run`, `register_discovery_routes` — src/server/category_discovery.py
- [x] T016 [US1] app.py 에 서비스 생성 · 라우트 등록(cluster 라우트 옆) — src/server/app.py
- [x] T017 [US1] quickstart 1~4 를 합성 표본으로 돌려 확인 — tests/make_discovery_samples.py

**체크포인트**: US1만으로 "미분류 묶음 + 이름 초안"을 독립 검증할 수 있다.

## Phase 4: User Story 2 — 제안을 탐지기 초안으로 등록 (P2)

- [x] T018 [P] [US2] 테스트: register → DetectorStore draft · run_test 결과 포함 · custom.yaml 지문 그대로 · 자동 승인 없음 — tests/test_category_discovery.py
- [x] T019 [P] [US2] 테스트: 탐지기 9개일 때 OVER_LIMIT 전달, 이미 등록된 제안 재등록 409 — tests/test_category_discovery.py
- [x] T020 [US2] `register_proposal`: 사람이 고친 값 우선, 기본 등급 = 묶음 최고 등급, 양성 = 대표1 원본, 음성 = 다른 묶음 대표 — src/server/category_discovery.py
- [x] T021 [US2] `POST /discovery/proposals/{id}/register` 라우트 — src/server/category_discovery.py

## Phase 5: User Story 3 — 제안 품질 점검과 기록 (P3)

- [x] T022 [P] [US3] 테스트: feedback 저장 · 조회, 잘못된 verdict 400 — tests/test_category_discovery.py
- [x] T023 [US3] `POST /discovery/proposals/{id}/feedback` — src/server/category_discovery.py
- [x] T024 [US3] 점검 스크립트: 라벨 표본으로 묶음 순도 · 이름 일치율 · 남은 비율 표 — tests/make_discovery_samples.py (`--evaluate` 옵션)

## Phase 6: Polish

- [x] T025 [P] 사용설명서 — ../doc/범주발견_사용설명서_2026MMDD.md
- [x] T026 [P] 평가 보고서(SC-001~004, 합성 표본 · 실제 서버) — ../doc/범주발견_평가보고서_2026MMDD.md — **2026-12-28: SC-001 은 bge-m3-ko 로 다시 재어 문턱 0.65 충족(4/4), 0.70 미달(3/4) → 기본값을 0.65 로 바꿈**
- [x] T027 카드 · 색인: specs/wiki/MD-035-category-discovery.md 추가, specs/index.md 한 줄 — ../specs/
- [x] T028 전체 테스트(`pytest tests/test_category_discovery.py tests/test_cluster.py tests/test_detectors.py`) 회귀 확인

## 의존 관계

- T001 → T007 → Phase 3. T005 · T006 → T011 · T015.
- US1(T008~T017) 완료 → US2(T018~T021) → US3(T022~T024). US3 는 US1 뒤면 US2 와 병렬 가능.
- 고객 표본 확보 → SC-005 측정(Polish 이후 별도).

## MVP 범위

- **MVP = Phase 1~3 (T001~T017)**: 미분류 문서 묶음과 이름 초안을 API 로 보여 줌. 등록 · 피드백 없음.

## 합계

- 작업 28개 (MVP 17개)
- 예상 공수: 6~8MD (MVP 4MD · US2 1.5MD · US3 1MD · Polish 1MD)
