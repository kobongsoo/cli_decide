# Tasks: MD-025 AI 모델 카드 · 데이터 처리 고지 자동 생성

- **기준 커밋**: cli_decide `4f19c00` · **작성일**: 2026-12-21 · **백로그 ID**: MD-025
- **MVP**: Phase 1~4(US1 + US2) — 모델 카드 JSON · HTML + 나가는 주소 점검. 이것만으로 보안성검토 서류 초안이 된다(SC-001 · SC-002 · SC-003).
- **진행 (2026-12-21)**: T001~T015 · T017 · T018 끝 (시험 `tests/test_model_card.py` 27개, 전체 783 통과). T016 실서버 확인 끝(12-21). 남은 것 T019(사람 확인). 시험은 pytest 대신 unittest.
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저.
- **의존**: Phase 2 → 모든 스토리. US2 는 US1 과 병렬 가능(같은 build_card 에 합침). US3 는 US1 뒤.

## Phase 1: Setup
- [x] T001 settings.yaml 의 주소 키 전수 조사, 결과를 plan Phase 0-1 에 — specs/MD-025-model-card/plan.md — 결과는 plan-v2.md Phase 0-1 에 적음 (2026-12-21)
- [x] T002 [P] `MODEL_CARD` 절(ENABLED · FILE · DOC_DIR · FORMATS) — moai_decide/config/settings.yaml
- [x] T003 [P] 예시 `model_card.yaml`(수치는 보고서에서 사람이 고르고 kind 표시, 학습 데이터는 "법무 검토 후 확정" 자리) — moai_decide/config/model_card.yaml — 수치 9개는 doc/ 보고서 구절 검사 통과, LEGAL_REVIEWED: false

## Phase 2: Foundational
- [x] T004 시험 먼저: YAML 로드(필수 키 · kind 허용값 · 깨진 파일은 카드에 경고만) — moai_decide/tests/test_model_card.py
- [x] T005 `load_card_source` — moai_decide/src/server/model_card.py

## Phase 3: User Story 1 — 모델 카드 받기 (P1) 🎯 MVP
- [x] T006 [US1] 시험 먼저: 가짜 분류기 상태로 `build_card` → 필수 절 7개, 지문이 `/policy/version` 과 같음(FR-001 · 002 · 008, SC-001) — moai_decide/tests/test_model_card.py
- [x] T007 [US1] `build_card(state, source, settings)` — moai_decide/src/server/model_card.py
- [x] T008 [US1] 시험 먼저: html 은 외부 자원 없음 · 모든 값 escape(`<script>` 든 YAML), md 출력, 모의 수치 표시(FR-004 · 007) — moai_decide/tests/test_model_card.py
- [x] T009 [US1] `render_html` · `render_md`(report_n2sf 방식) — moai_decide/src/server/model_card.py
- [x] T010 [US1] `GET /models/card`, format 검사 · 503 · `_unregistered_policy_files` 제외 — moai_decide/src/server/app.py · schemas.py — 라우트는 model_card.register_model_card_routes() 로 붙임 (app.py 는 작은 블록만)

## Phase 4: User Story 2 — 데이터 처리 고지 점검 (P1) 🎯 MVP
- [x] T011 [US2] 시험 먼저: 주소 설정 3종(localhost · 사설 · 공인) → scope · 고지 문구 · 경고, userinfo · query 제거(FR-003 · 006, SC-002) — moai_decide/tests/test_model_card.py
- [x] T012 [US2] `scan_outbound(settings)`(`*_URL` 키 훑기, ipaddress 분류, 이름 해석 없이 호스트 글자로 판단 + 사설 대역 · localhost 규칙) — moai_decide/src/server/model_card.py

## Phase 5: User Story 3 — 수치 검증 · 갱신 이력 (P2)
- [x] T013 [US3] 시험 먼저: 수치 3개(맞음 · 구절 없음 · 파일 없음) → 경고 2, 보고서보다 YAML 이 오래됨 경고(FR-005) — moai_decide/tests/test_model_card.py
- [x] T014 [US3] `check_evidence`(DOC_DIR 아래 파일 이름만) — moai_decide/src/server/model_card.py
- [x] T015 [US3] 결과 저장소 models 기록에서 지문별 처음 · 마지막 날 → history — moai_decide/src/server/model_card.py · result_store.py(읽기 함수만) — result_store.get_model_history() 읽기 함수 추가

## Phase 6: Polish
- [x] T016 quickstart 1~4 실서버 확인, 생성 시간(SC-003) — ../doc/모델카드_사용설명서_20261221.md — **12-21 실서버 확인**: 8082(mlx_vlm + LoRA, 점검 통과) · 8085 · 시험 서버(설정 사본)로 1) 고지 "주소 2개 모두 이 컴퓨터" · 경고 0 · LoRA 지문 c1ae5cfceada · policy_version 채워짐, 생성 왕복 0.08초 2) HTML 10KB · 외부 자원 0 3) VLM 10.20.30.40 → "기관 내부망 서버로만 보냄" 4) 틀린 구절 → 경고 1건
- [x] T017 [P] 사용설명서(YAML 작성법 · 수치 고르는 규칙 · 법무 검토 절차) — ../doc/모델카드_사용설명서_20261221.md
- [x] T018 [P] design.md API 표에 `/models/card` — ../doc/design.md
- [ ] T019 보안성검토 담당 1인에게 카드 확인(SC-004), 고객 양식 확보 시 절 대응표 — ../doc/ — 미실시 (사람 확인 · 고객 양식 확보 필요)
