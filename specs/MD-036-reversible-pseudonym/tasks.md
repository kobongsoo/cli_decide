# Tasks: AI 게이트웨이 가역 가명화 + 응답 복원 (1단계)

- **Feature ID**: MD-036 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-28 · **상태**: Draft (착수 조건: 외부 LLM 사용 고객 요구 확인)
- **기준 커밋**: 7e79abc (cli_decide, 맥북 로컬)
- **백로그 ID**: MD-036

형식: `- [ ] T번호 [P] [스토리] 설명 — 파일 경로` · [P] = 다른 작업과 동시에 해도 됨 · 테스트를 구현보다 먼저 쓴다.
경로는 `moai_decide/` 기준.

## Phase 1: Setup
- [ ] T001 착수 조건 확인: 외부 LLM 사용 고객 · 게이트웨이 제품, 인명 탐지 방식(spec NEEDS CLARIFICATION 3건) 답 받기 — specs/MD-036-reversible-pseudonym/spec.md
- [ ] T002 [P] 합성 평가셋 생성기(인명 · 주민번호 · 금액 섞인 업무 글 200건 + 복원 응답 100건, 실제 개인정보 없음) — tests/make_pseudonym_samples.py
- [ ] T003 [P] `PSEUDONYM` 절(기본 ENABLED false)과 `SENSITIVE_VALUES` 절 추가 — config/settings.yaml

## Phase 2: Foundational (MD-038 과 공유, 모든 스토리의 바탕)
- [ ] T004 [P] 값 탐지 시험: 주민번호 변형(공백 · 별표 일부) · 금액 표기 5종 · 직함 앞 인명 · 오탐 낱말 — tests/test_sensitive_types.py
- [ ] T005 유형 정의 · `find_sensitive_types(text)` 구현 (MD-038 이 먼저 만들었으면 재사용 · 유형 표만 맞춤) — src/server/sensitive_types.py
- [ ] T006 [P] 세션 ID 형식 · 소유자 지문 검사 시험 — tests/test_pseudonym.py
- [ ] T007 `validate_pseudonym_session()` 추가 — src/server/security.py

## Phase 3: User Story 1 — 민감값을 가명 토큰으로 바꾸기 (P1) 🎯 MVP
- [ ] T008 [P] [US1] 시험: 같은 값 같은 토큰 · 세션 넘어 일관 · 토큰 모양 이스케이프 · C 거부 · TOO_MANY_VALUES · 응답에 원래 값 없음 — tests/test_pseudonym.py
- [ ] T009 [P] [US1] 요청 · 응답 스키마 — src/server/schemas.py
- [ ] T010 [US1] `PseudonymStore`(메모리 LRU + TTL, 잠금) · `pseudonymize()` — src/server/pseudonym.py
- [ ] T011 [US1] `POST /pseudonymize` — 기존 텍스트 판정 경로로 등급 확인 후 C_POLICY · FAIL_MODE 적용, lifespan 에서 저장소 준비 — src/server/app.py
- [ ] T012 [US1] 측정: SC-001(누락률) · SC-004(지연) · SC-005(인명 오탐) — tools/pseudonym_eval.py

**체크포인트**: US1 만으로 "가명 글을 받아 외부로 보낼 수 있음"이 독립 검증된다.

## Phase 4: User Story 2 — 응답을 원래 값으로 되돌리기 (P2)
- [ ] T013 [P] [US2] 시험: 재배열 · 반복 토큰 복원, 모르는 토큰 유지, 모양 바뀐 토큰 집계, TTL 만료, 다른 호출자 거부 — tests/test_pseudonym.py
- [ ] T014 [US2] `restore()` — src/server/pseudonym.py
- [ ] T015 [US2] `POST /restore` (SESSION_EXPIRED · SESSION_OWNER_MISMATCH) — src/server/app.py
- [ ] T016 [US2] 측정: SC-002(복원 정확도) — tools/pseudonym_eval.py

## Phase 5: User Story 3 — MCP 도구 · 감사 기록 (P3)
- [ ] T017 [P] [US3] 시험: 기록 표에 원래 값 없음(DB grep), MCP 두 도구 노출 조건 — tests/test_pseudonym.py · tests/test_mcp_server.py
- [ ] T018 [US3] `PseudonymEventStore`(원문 없는 기록, KEEP_DAYS 정리) · `GET /pseudonym/events` — src/server/pseudonym.py · src/server/app.py
- [ ] T019 [US3] `pseudonymize_text` · `restore_text` 도구 (MCP.TOOLS 에 있을 때만, print 금지) — src/server/mcp_server.py
- [ ] T020 [US3] 측정: SC-003(DB · 로그 · 캐시 전체 grep 0건) — tools/pseudonym_eval.py

## Phase 6: Polish
- [ ] T021 [P] 평가 보고서(SC 표 · 인명 탐지 한계 · 다중 프로세스 미지원) — ../doc/가역가명화_평가보고서_YYYYMMDD.md
- [ ] T022 [P] 사용설명서(게이트웨이 연동 예 · 재시작 시 복원 불가 안내) — ../doc/가역가명화_사용설명서_YYYYMMDD.md
- [ ] T023 [P] 스펙 머리말 상태 갱신 · 카드 확인 — specs/MD-036-reversible-pseudonym/spec.md · specs/wiki/MD-036-reversible-pseudonym.md

## 의존 관계
- T001 → 전부 (착수 조건).
- T005 → T010 · T014 (탐지가 있어야 가명화). MD-038 T(탐지 모듈)가 먼저 끝났으면 T005 는 재사용 · 시험 추가만.
- US1(T008~T012) → US2(T013~T016) → US3(T017~T020). US3 의 기록(T018)은 US1 끝난 뒤 언제든.
- 다른 스펙: MD-014(텍스트 판정) · MD-029(MCP 어댑터) 완료 전제. MD-029 의 `MODE: mask` 연결과 LiteLLM 가드레일은 2단계.

## MVP 범위
Phase 1~3 (T001~T012): 3종 값 가명화 + `/pseudonymize` + 누락률 측정.

## 합계
- 작업 23개 (MVP 12개)
- 예상 공수: 1단계 전체 4~5MD (MVP 2.5MD, US2 1MD, US3 · 마무리 1MD). MD-038 과 탐지 모듈을 공유하면 0.5MD 줄어듦.
