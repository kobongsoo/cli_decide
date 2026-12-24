# Tasks: MD-029 에이전트 런타임 등급 가드 — MCP 서버 (1단계)

- **기준 커밋**: c66c19b (cli_decide) · **백로그 ID**: MD-029 · **작성일**: 2026-12-23
- **입력**: `spec.md`(US1~US5), `plan.md`
- **MVP**: Phase 1~4 (US1 + US2) — MCP `classify_text` + observe 기록 · 조회. 3MD 중 약 2MD.
- **뒤로 미룸(2단계)**: LiteLLM 가드레일(`tools/litellm_guardrail.py`), mask · block 모드, 앱 안 `/mcp` 마운트, 텍스트 경로 구간 판정.
- **함께 볼 것**: deepagent DA-015(DP-013) — plan.md "계약" 절의 요청 · 응답 칸을 같이 쓴다. T012 가 끝나면 DA-015 가 이 칸으로 호출할 수 있다.
- 형식: `- [ ] T번호 [P] [US] 설명 — 파일 경로` ([P] = 다른 파일이라 병렬 가능). 경로는 `moai_decide/` 기준. 각 Phase 에서 **테스트를 구현보다 먼저** 쓰고 실패를 확인한다.

## Phase 1: Setup
- [x] T001 Phase 0 조사: mcp SDK 판 · 의존 충돌(starlette · pydantic) · FastMCP stdio/HTTP · LiteLLM 훅 시그니처(기록만) — specs/MD-029-agent-grade-guard/plan.md
- [x] T002 `mcp` 의존성 추가(판 범위 고정, 라이선스 주석) — requirements.txt
- [x] T003 [P] `AGENT_GUARD` · `MCP` 섹션 예시 값(`[bong][2026-12-23] MD-029` 주석, 주소 · 키는 env:) — config/settings.yaml
- [x] T004 [P] 시험 골격: 가짜 moai_decide 응답(고정 code · probs, BUSY · 연결 거부 주입), stdio MCP 클라이언트 fixture — tests/test_mcp_server.py

## Phase 2: Foundational (모든 스토리의 선행)
- [x] T005 [P] 테스트: `validate_agent_context` — 빈 값 · 64자 초과 · 허용 밖 문자 · 정상 — tests/test_agent_guard.py
- [x] T006 [P] 테스트: `decide_guard` — observe 에서 C → would_block=true · decision=allow, O → false, mode=mask/block 은 설정 오류, FAIL_MODE open/closed 의 unavailable 결정 — tests/test_agent_guard.py
- [x] T007 `validate_agent_context()` 추가 (`(ok, code, message)` 형식) — src/server/security.py
- [x] T008 스키마 추가: `AgentContext` · `GuardDecision` · `AgentGuardEvent` · `AgentGuardStatsResponse`, `TextClassifyRequest.agent`(선택) · `TextClassifyResponse.guard`(선택) — src/server/schemas.py
- [x] T009 `agent_guard.py` 신설: `merge_agent_guard_settings()` · `decide_guard()` · 설정 검사(mode 가 observe 아니면 시작 거부) — src/server/agent_guard.py
- [x] T010 회귀: 기존 텍스트 API · 등급 조회 시험 전부 통과(agent 칸 없는 응답 불변, SC-005) — tests/test_text_api.py · tests/test_grades_api.py

## Phase 3: US1 — MCP `classify_text` (P1) 🎯 MVP
- [x] T011 [US1] 테스트: `/classify/text` 에 agent 칸 → 응답에 guard, 칸 없음 → guard 없음, ENABLED=false → 무시 — tests/test_agent_guard.py
- [x] T012 [US1] `/classify/text` 에 agent 처리 + guard 응답 칸(판정 로직 변경 없음) — src/server/app.py
- [x] T013 [US1] 테스트: MCP 도구 목록에 classify_text · get_grade 만(TOOLS 기본), classify_text 결과 형식 · 확률 합 1 · TEXT_EMPTY/TEXT_TOO_LONG 도구 오류 · truncated 표시 — tests/test_mcp_server.py
- [x] T014 [US1] `mcp_server.py` 신설: FastMCP, 도구 classify_text(설명 문구 포함), httpx AsyncClient, X-API-Key, 원문 없는 로그 — src/server/mcp_server.py
- [x] T015 [US1] 실행 진입점 `python -m src.server.mcp_server` (stdio 기본, http 는 127.0.0.1 · 사설망 · 토큰 필수, 공인 주소 시작 거부) — src/server/mcp_server.py

## Phase 4: US2 — 가드 기록 · 조회 (P1) 🎯 MVP
- [x] T016 [US2] 테스트: 성공 · BUSY · 오류 호출마다 기록 한 줄, 원문 8자 이상 조각이 DB · 로그에 없음(SC-003), KEEP_DAYS 정리 — tests/test_agent_guard.py
- [x] T017 [US2] `AgentGuardStore`: 표 생성 · 쓰기 · 조회 · 집계 · 보관 기간 정리 — src/server/agent_guard.py
- [x] T018 [US2] `/classify/text` 응답 뒤 기록 호출(실패해도 응답은 그대로, 오류는 종류만 로그) — src/server/app.py
- [x] T019 [US2] 테스트 → 구현: `GET /agent-guard/events` · `GET /agent-guard/stats`(거르기 · limit · 503 꺼짐 · API 키) — tests/test_agent_guard.py · src/server/app.py

## Phase 5: US3 — 바쁨 · 꺼짐 대응 (P2)
- [x] T020 [US3] 테스트: 503 BUSY + Retry-After → 1회 재시도, 재실패 → status=busy · decision=allow, 연결 실패 + FAIL_MODE=closed → deny_unverified, 동시 8건에서 MAX_INFLIGHT · MAX_QUEUE 지킴 · TIMEOUT_SEC 안에 모두 반환 — tests/test_mcp_server.py
- [x] T021 [US3] 재시도 · 세마포어 · 대기열 · 시간 제한 · 실패 동작 — src/server/mcp_server.py

## Phase 6: US4 — `get_grade` (P2)
- [x] T022 [P] [US4] 테스트 → 구현: get_grade 가 /grades/lookup 결과를 그대로(found · not_found · ai_allowed), 500 초과 오류 — tests/test_mcp_server.py · src/server/mcp_server.py

## Phase 7: US5 — `classify_file` (P3, 선택)
- [x] T023 [P] [US5] 테스트 → 구현: TOOLS 에 있을 때만 노출, /classify 경로 검사 오류 그대로 — tests/test_mcp_server.py · src/server/mcp_server.py

## Phase 8: Polish · 실측
- [x] T024 부하 · 일치 도구: MCP 경로 동시 1·2·4·8 × 200건, 직접 API 와 등급 일치(159문항) — tools/mcp_guard_loadtest.py
- [x] T025 실서버 측정: SC-001(p95 차이 ≤ 50ms) · SC-002(159/159) · SC-004(busy 비율 · 재시도 성공률) — doc/에이전트등급가드_평가보고서_2026MMDD.md
- [ ] T026 [P] 클라이언트 실기: Claude Code(또는 MCP Inspector) · deepagent 설정 한 줄로 도구 목록 · 호출 재현(SC-006) — doc/에이전트등급가드_사용설명서_2026MMDD.md
- [x] T027 [P] 모델 카드 바깥 주소 점검에 MCP 섹션 주소 포함 확인 — src/server/model_card.py
- [x] T028 사용설명서: 연결 예(Claude Code · deepagent), 설정 표, 기록 조회, 문제 해결(BUSY · 키 · 서버 꺼짐은 어댑터 로그에만) — doc/에이전트등급가드_사용설명서_2026MMDD.md
- [ ] T029 2단계 메모: LiteLLM 훅 · mask(keywords span) · block 설계 메모와 observe 기록으로 본 would_block 비율 — specs/MD-029-agent-grade-guard/plan.md

## 의존 관계
- T002 → T014. T008 → T011 · T012 · T017. T009 → T012. T012 → T018 → T019.
- T014 → T015 → T020 · T022 · T023. T018 · T021 → T024 → T025.
- deepagent DA-015 실연동 확인(plan quickstart 7)은 T012 이후 언제든 가능.
- 작업 수: 29개 (MVP T001~T019 = 19개)

## 진행 기록 (2026-12-23)
- T001~T025 · T027 · T028 끝. 시험 1,028건 통과. SC-001~005 통과(평가 보고서).
- **T026 일부**: Claude Code 는 확인. deepagent 는 일반 MCP 서버를 붙이는 설정이 없어 그 환경의 MCP 라이브러리로만 확인 → 실제 연동은 DA-015(HTTP + agent 칸)에서.
- **T029 남음**: LiteLLM 훅 조사와 2단계 설계는 운영 기록의 would_block 비율을 본 뒤.
- 부하: 에이전트 8개(동시 16건)면 busy 18%, 재시도로 살아난 것은 59건 중 1건.
