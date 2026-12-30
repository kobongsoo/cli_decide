# Implementation Plan: MD-029 에이전트 런타임 등급 가드 — MCP 서버 (1단계)

- **기준 커밋**: c66c19b (cli_decide) · **백로그 ID**: MD-029 · **작성일**: 2026-12-23 · **Spec**: `specs/MD-029-agent-grade-guard/spec.md`

## Summary
moai_decide 판정 서버는 그대로 두고, 그 앞에 **MCP 어댑터 프로세스**(`src/server/mcp_server.py`)를 붙인다. 어댑터는 기존 HTTP API(`/classify/text` · `/grades/lookup` · 선택 `/classify`)를 부르는 얇은 클라이언트다. 서버 쪽에는 두 가지만 더한다.
- `/classify/text` 요청의 선택 칸 `agent`
- `AGENT_GUARD` 설정과 원문 없는 가드 기록 표(`agent_guard_events`) · 조회 API

1단계 모드는 observe(기록만)다. LiteLLM 가드레일 · mask · block 은 2단계다. 공수는 3MD다(어댑터 1, 서버 기록 · 조회 1, 시험 · 실측 · 설명서 1).

## Technical Context
- **언어 · 런타임**: Python 3.12 `.venv`(uv), 서버 `uvicorn src.server.app:app`(포트 9100, `SERVER.PORT`).
- **새 의존성**: `mcp`(공식 MCP Python SDK, MIT — `FastMCP` 로 도구 선언, stdio · streamable HTTP). 지금 `.venv` 에 없다(확인: site-packages 에 mcp · httpx 없음, anyio · starlette 있음) → `requirements.txt` 에 추가. moai_decide 서버 프로세스는 mcp 를 import 하지 않는다(어댑터만).
- **판정 경로(바꾸지 않음)**: `app.py` `classify_text()` → `_classify_text()` → `LlmClassifier.classify_with_rationale()` (LLM 8082, 첫 토큰 logits). 캐시 `TextResultCache`, 동시 한도 `TextGate`(MAX_CONCURRENCY 2, QUEUE_WAIT_MS 1500), 지표 `TextApiMetrics` — `src/server/text_api.py`.
- **문서 등급**: `POST /grades/lookup` → `GradesResponse{items:[GradeEntry{doc_id, status, grade, ai_allowed, review_status, …}]}`(MD-007, `src/server/grades.py`).
- **인증**: 앱 전역 `_verify_api_key`(헤더 `X-API-Key`, `SECURITY.API_KEY` 가 비면 검사 안 함). 어댑터는 `MOAI_API_KEY` 환경변수를 붙인다.
- **저장**: SQLite `data/moai_decide_results.db`. 새 표는 `result_store.py` 의 `_init_db` 와 같은 방식(CREATE IF NOT EXISTS). `classify_results` 의 `source_type` 에는 넣지 않는다 — `TEXT_API.SAVE_RESULTS=false`(12-17 사용자 결정)를 존중하고, `REPORT_N2SF.EXCLUDE_SOURCE_TYPES` 를 건드리지 않기 위해서다.
- **실측 한계**: 성공 처리량 초당 약 4건, 동시 1건 p95 0.41초 · 동시 4건 p95 1.31초 · 동시 8건 BUSY 7.5%(채택 설정, `specs/MD-014-text-classify-api/텍스트판정API_평가보고서_20261217.md` 2.1절).
- **시험**: pytest(모델 없이 — 기존 `tests/fake_llm_server.py` 재사용), MCP 클라이언트는 SDK 의 `ClientSession` + stdio 로 시험 안에서 띄움.

## Constitution Check (moai_decide 원칙)
| 원칙 | 이 설계에서 | 판정 |
|---|---|---|
| 설정 주도(`settings.yaml` · `cso_policy.yaml`) | `AGENT_GUARD` · `MCP` 두 섹션에 모드 · 차단 등급 · 실패 동작 · 동시 한도 · 재시도 · 보관 기간 · 노출 도구를 둔다. 등급 기준은 `cso_policy.yaml` 그대로 | ✅ |
| `security.py` 검사 | 텍스트는 기존 `validate_text_input()` 그대로. `agent` 칸 글자(이름 · 도구명 1~64자, 영숫자 · `_-.:/`)를 검사하는 `validate_agent_context()` 추가. `classify_file` 은 기존 `validate_source_path()` 경로 그대로 | ✅ |
| logits 확률 유지 | 판정은 MD-014 경로 그대로 — `probs` 를 MCP 응답 · 기록에 그대로 담음. 가드 판단은 확률을 바꾸지 않음 | ✅ |
| 원문 비저장(MD-014 FR-007) | 기록 · 로그는 해시 앞 12자 · 길이만. 어댑터 로그도 같은 규칙 | ✅ |
| 정책 지문(MD-006) | 기록에 `policy_version` 저장, 캐시 키는 MD-014 그대로 | ✅ |
| 외부 전송 없음(MD-025 모델 카드) | 어댑터 HTTP 바인드는 127.0.0.1 · 사설망만. 모델 카드의 바깥 주소 점검에 `MCP` 섹션 주소 포함 | ✅ |
| `[bong][날짜]` 주석 | 새 · 바뀐 코드에 `[bong][2026-12-23] MD-029` | ✅ |

## 계약 — deepagent DA-015(DP-013)와 함께 쓰는 부분
- deepagent DA-015 는 `create_document` · `mpower_save` 실행 직전에 본문을 판정해 승인 창에 예상 등급을 보인다. 1단계에서 DA-015 는 **HTTP `/classify/text` 를 바로 부르거나 이 MCP 서버를 부를 수 있다.** 어느 쪽이든 아래 요청 칸을 쓴다.
- 요청(추가 칸만):
```json
{"text": "…", "context": "other",
 "agent": {"name": "deepagent", "tool_name": "mpower_save", "direction": "save"},
 "client_ref": "run_20261223_0001"}
```
- 응답(추가 칸만): `"guard": {"mode": "observe", "would_block": true, "decision": "allow", "status": "ok"}`
- 상한: 원문 20,000자(`TEXT_TOO_LONG` 413), 판정은 앞 1,500자(`truncated`). 긴 본문의 자르기 · 구간 판정은 호출 측 책임(DA-015 plan 에서 정함).
- 실패: 503 BUSY(Retry-After) · 504 MODEL_TIMEOUT · 연결 실패 → 호출 측은 "등급 확인 못 함"으로 표시하고 원래 흐름을 이어 감(observe · fail-open).

## Project Structure
```
moai_decide/
├── config/settings.yaml               # + AGENT_GUARD · MCP 섹션 [bong][2026-12-23] MD-029
├── requirements.txt                   # + mcp>=1.x (MIT)
├── src/server/
│   ├── mcp_server.py                  # 신설: FastMCP 도구 classify_text · get_grade · (선택) classify_file, 재시도 · 동시 한도 · 실패 동작
│   ├── agent_guard.py                 # 신설: 가드 판단 decide_guard(code, settings) · 기록 표 AgentGuardStore(쓰기 · 조회 · 집계 · 보관 기간 정리)
│   ├── app.py                         # /classify/text 에 agent 칸 처리 + guard 응답 칸, GET /agent-guard/events · /agent-guard/stats
│   ├── schemas.py                     # + AgentContext · GuardDecision · AgentGuardEvent · AgentGuardStatsResponse, TextClassifyRequest.agent · TextClassifyResponse.guard (선택 칸)
│   └── security.py                    # + validate_agent_context()
├── tests/
│   ├── test_agent_guard.py            # 신설: 판단 · 기록 · 조회 · 원문 없음 · 기존 응답 불변
│   └── test_mcp_server.py             # 신설: stdio MCP 클라이언트로 도구 목록 · 호출 · BUSY 재시도 · fail-open/closed
└── tools/
    └── mcp_guard_loadtest.py          # 신설: MCP 경로 동시 1·2·4·8 부하, 직접 API 와 등급 일치 비교
doc/
├── 에이전트등급가드_사용설명서_2026MMDD.md   # 신설: Claude Code · deepagent 연결 설정 예, 설정 표, 문제 해결
└── 에이전트등급가드_평가보고서_2026MMDD.md   # 신설: SC-001~006 실측
```

## Phase 0 Research
1. **MCP SDK 버전 · 파이썬 3.12 호환**: `mcp` 최신 안정판에서 `FastMCP` stdio · streamable HTTP 둘 다 쓰는지, 의존(httpx · anyio · starlette · pydantic v2)이 기존 `.venv` 와 충돌하지 않는지 확인(starlette 1.10 이 이미 있음 — FastAPI 와 같은 판을 쓰는지).
2. **어댑터를 별도 프로세스로 둘지, 앱에 붙일지**: 1단계는 별도 프로세스로 정한다. 이유는 셋이다. ① stdio 클라이언트(Claude Code 등)는 에이전트마다 프로세스를 띄움 ② 앱이 모델 · 파서를 적재하므로 앱을 두 번 띄우면 안 됨 ③ 서버 코드에 mcp 의존을 넣지 않음. 앱 안 `/mcp` 마운트는 2단계에 다시 검토.
3. **HTTP 클라이언트**: 이미 쓰는 `requests` 를 `anyio.to_thread` 로 감쌀지, httpx(mcp 가 끌고 옴) 비동기를 쓸지 — 동시 한도 구현이 쉬운 쪽(httpx `AsyncClient` + `asyncio.Semaphore`) 우선.
4. **도구 설명 문구**: 에이전트가 언제 부를지 정확히 판단하도록 설명을 쓴다("외부 모델 · 웹 · 파일로 보내기 직전에 부른다, 결과는 참고이고 1단계는 막지 않는다"). Claude Code · deepagent 에서 호출이 실제로 일어나는지 확인.
5. **LiteLLM(2단계 준비)**: `CustomGuardrail.async_pre_call_hook` 시그니처와 라이선스(MIT)만 확인하고 기록해 둔다. 구현하지 않음.

### Phase 0 결과 (2026-12-23, 구현하며 확인)
- `mcp` 2.4.0(MIT) 설치 — 새 패키지 16개만 더해지고 기존 판(starlette · pydantic · fastapi)은 그대로. **2.x 에서 `FastMCP` 가 `MCPServer` 로 바뀜** → 위 글의 FastMCP 는 MCPServer 로 읽는다. HTTP 클라이언트도 httpx 가 아니라 `httpx2`.
- 계획과 달라진 것: 기록 표에 `error_code` 칸을 더함(stats 의 errors_by_code 용), 오류 코드 `AGENT_INVALID`(400) 추가, `client_ref` 는 식별자 모양일 때만 기록(원문이 섞이는 것을 막음), `MCP.FILE_TIMEOUT_SEC` 추가. BUSY · 시간 초과 · 서버 꺼짐은 도구 오류가 아니라 `guard.status` 로 돌려줌(spec US3 을 따름).
- deepagent 에는 일반 MCP 서버를 붙이는 설정이 없음(문서중앙화 전용 연결만) → DA-015 는 HTTP `/classify/text` + agent 칸을 쓴다.
- LiteLLM 훅 조사(5번)는 하지 않음 → 2단계 시작할 때.

## Phase 1 Design
### data-model
- `agent_guard_events`(SQLite): `event_id TEXT PK, created_at TEXT, agent TEXT, tool_name TEXT, direction TEXT, mode TEXT, code TEXT, confidence REAL, would_block INTEGER, decision TEXT, status TEXT, text_sha12 TEXT, text_len INTEGER, cached INTEGER, policy_version TEXT, request_id TEXT, client_ref TEXT, elapsed_ms INTEGER`. 인덱스: created_at · (agent, tool_name) · code. 서버 시작 · 하루 한 번 `KEEP_DAYS` 지난 행 삭제.
- 기록은 서버가 `/classify/text` 응답을 만든 뒤 남긴다(성공 · BUSY · 오류 모두, BUSY 는 code 없음). 어댑터 쪽 연결 실패(서버 꺼짐)는 서버에 남길 수 없으므로 **어댑터 로그(원문 없음)** 에만 남는다 — 설명서에 적는다.

### 설정(`settings.yaml`, 예시 값)
```yaml
# [bong][2026-12-23] MD-029 에이전트 런타임 등급 가드 (1단계 observe 만)
AGENT_GUARD:
  ENABLED: true              # false 면 agent 칸을 무시(기록 안 함, guard 칸 없음)
  MODE: "observe"            # 1단계는 observe 만. mask · block 은 2단계(시작 시 거부)
  BLOCK_GRADES: ["C"]        # would_block 기준 등급 [NEEDS CLARIFICATION 1]
  FAIL_MODE: "open"          # 판정 못 할 때: open = allow + status 표시 / closed = deny_unverified
  KEEP_DAYS: 90              # 가드 기록 보관 기간 [NEEDS CLARIFICATION 3]
  EVENTS_LIMIT: 1000         # /agent-guard/events 기본 최대 건수
MCP:
  TRANSPORT: "stdio"         # stdio | http
  HTTP_HOST: "127.0.0.1"     # http 일 때. 공인 주소면 시작 거부
  HTTP_PORT: 9130
  AUTH_TOKEN: "env:MOAI_MCP_TOKEN"   # http 일 때 필수
  MOAI_URL: "env:MOAI_URL"           # 판정 서버 주소 (기본 http://127.0.0.1:9100)
  MOAI_API_KEY: "env:MOAI_API_KEY"
  TOOLS: ["classify_text", "get_grade"]   # classify_file 은 넣을 때만 노출
  MAX_INFLIGHT: 2            # = TEXT_API.MAX_CONCURRENCY
  MAX_QUEUE: 8               # 넘으면 바로 busy
  RETRY: 1                   # BUSY 재시도 횟수 (Retry-After 존중)
  TIMEOUT_SEC: 5             # 도구 한 번의 최대 시간
```

### 도구 계약(MCP)
| 도구 | 입력 | 출력 | 내부 호출 |
|---|---|---|---|
| `classify_text` | text(필수), tool_name, agent, direction, context, client_ref | code · label · confidence · probs · keywords · truncated · judged_chars · cached · policy_version · guard{mode, would_block, decision, status} | `POST /classify/text` (+agent 칸) |
| `get_grade` | doc_ids(1~500) | items[{doc_id, status, grade, ai_allowed, review_status}] | `POST /grades/lookup` |
| `classify_file`(선택) | path | /classify 응답의 code · probs · rationale 요약 | `POST /classify` |
- 오류는 MCP 도구 오류(isError)로 돌려주고, 코드는 서버 코드 그대로(TEXT_EMPTY · TEXT_TOO_LONG · AUTH_FAILED · BUSY · MODEL_TIMEOUT · UNAVAILABLE).

### 서버 API(추가)
- `GET /agent-guard/events?since&until&agent&tool_name&code&would_block&limit` → `{count, items:[AgentGuardEvent]}`
- `GET /agent-guard/stats?since&until` → `{total, by_agent_tool:{…}, by_code:{C,S,O}, would_block, busy, errors_by_code}`
- 둘 다 `AGENT_GUARD.ENABLED=false` 면 503, API 키 검사 아래.

### quickstart 검증 절차
1. `.venv/bin/pip install -r requirements.txt` → `.venv/bin/python -c "import mcp"`.
2. 서버 시작(`uvicorn src.server.app:app --port 9100`) → `MOAI_URL=http://127.0.0.1:9100 .venv/bin/python -m src.server.mcp_server` (stdio).
3. MCP Inspector 또는 Claude Code `claude mcp add moai-guard -- …` 로 도구 목록에 classify_text · get_grade 둘이 보이는지 확인.
4. 대외비 문장 · 공개 공지 문장으로 `classify_text` → C(would_block=true, decision=allow) · O.
5. `curl -H "X-API-Key: …" localhost:9100/agent-guard/stats` 로 2건 · would_block 1 확인, DB 에서 원문 조각 검색 0건.
6. `tools/mcp_guard_loadtest.py --concurrency 1,2,4,8 --n 200` → SC-001 · SC-004 표.
7. deepagent 쪽(DA-015)에서 같은 요청 형식으로 1회 호출 → 기록에 agent=deepagent · tool_name=mpower_save 확인.

## Complexity Tracking
| 추가 복잡도 | 이유 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 별도 어댑터 프로세스 | stdio MCP 는 클라이언트가 프로세스를 띄움 · 앱 이중 적재 방지 | 앱 안 마운트는 stdio 를 못 하고 서버에 mcp 의존이 생김 |
| 별도 기록 표 | 원문 비저장 · N2SF 집계 분리 | `classify_results` 에 source_type='agent' 로 넣으면 SAVE_RESULTS 결정과 충돌, 집계 제외 목록 관리가 늘어남 |
| 어댑터 쪽 동시 한도 · 대기열 | 초당 약 4건 한계에서 에이전트를 멈추지 않게 | 서버 BUSY 만 믿으면 에이전트가 1.5초씩 기다린 뒤 실패 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 처리량 초당 약 4건 — 에이전트 여러 대 · 도구 호출마다 검사하면 BUSY 증가 | 캐시(적중 0ms), 어댑터 MAX_INFLIGHT · MAX_QUEUE · 재시도 1회, fail-open + 기록. 규모가 커지면 MD-019 vLLM 백엔드로. 부하 결과를 보고서에 |
| 에이전트가 도구를 안 부름(설명만으로는 호출 보장 안 됨) | 1단계는 observe · 선택 호출임을 명시. 강제 검사는 2단계 게이트웨이(LiteLLM pre-call hook) · deepagent DA-015 처럼 앱이 직접 부르는 방식으로 |
| 1,500자만 판정(truncated) — 긴 프롬프트 뒤쪽 기밀 놓침 | 응답 truncated 표시, spans 의 in_judged_part 로 뒤쪽 키워드 노출. 구간 판정(MD-026)을 텍스트 경로에 붙이는 것은 2단계 검토 |
| 프롬프트 주입으로 판정 왜곡 | MD-014 주입 평가 문항 그대로 회귀 확인, 도구 설명에 "판정은 서버" 명시 |
| MCP SDK 판 변화 | requirements 에 하한 · 상한 고정, 시험에 도구 목록 계약 검사 |
| 기록 표 증가 | KEEP_DAYS 정리, 인덱스, events 조회 limit |
