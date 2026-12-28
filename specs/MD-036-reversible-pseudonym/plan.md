# Implementation Plan: AI 게이트웨이 가역 가명화 + 응답 복원 (1단계)

- **Feature ID**: MD-036 · **스펙**: [spec.md](spec.md)
- **작성일**: 2026-12-28 · **상태**: Draft
- **기준 커밋**: 7e79abc (cli_decide, 맥북 로컬)

> [bong][2026-12-28] 맞춤 메모: 공유 모듈 이름은 MD-038 설계와 같게 `src/server/sensitive_types.py`로 통일했다. MD-038은 유형 정의를 코드(sensitive_types.py)에 두고 설정은 `EVIDENCE_REDACT` 절만 쓴다. 아래 `SENSITIVE_VALUES` 절은 MD-036이 먼저 착수할 때만 새로 만들고, MD-038이 먼저면 코드 정의를 그대로 쓴다.
- **백로그 ID**: MD-036

## Summary

판정 서버(`src/server/app.py`)에 `POST /pseudonymize` · `POST /restore` 두 엔드포인트를 더한다. 값 탐지(인명 · 주민번호 · 금액)는 MD-038과 함께 쓰는 새 모듈 `src/server/sensitive_types.py` 에 두고, 세션 복원 맵은 새 모듈 `src/server/pseudonym.py` 의 메모리 저장소(LRU + TTL)에만 둔다. 등급은 기존 텍스트 판정 경로(MD-014 `classify_text`)를 그대로 불러 C 거부 규칙에 쓴다. MCP 어댑터(`src/server/mcp_server.py`, MD-029)에 두 도구를 선택형으로 더한다. 모든 것은 `settings.yaml` 의 새 절 `PSEUDONYM` 으로 켜고 기본은 꺼짐이다.

## Technical Context

| 항목 | 내용 |
|---|---|
| 언어 | Python 3.12 (저장소 기존 버전), FastAPI · Pydantic v2 (기존) |
| 새 의존성 | 없음 (표준 라이브러리 `re` · `secrets` · `hashlib` · `threading` · `collections.OrderedDict`) |
| 저장 | 복원 맵: 프로세스 메모리만. 기록: 기존 SQLite 파일의 새 표 `pseudonym_events` (원래 값 없음, `agent_guard.py` 의 `AgentGuardStore` 방식) |
| 테스트 | `pytest` — `tests/test_sensitive_types.py` · `tests/test_pseudonym.py`(새), `tests/test_text_api.py` · `tests/test_mcp_server.py` 형식을 따름. 가짜 LLM 서버 `tests/fake_llm_server.py` 재사용 |
| 평가 | `tools/pseudonym_eval.py`(새) — 합성 평가셋으로 SC-001~005, 결과 `doc/가역가명화_평가보고서_YYYYMMDD.md` |
| 대상 환경 | 맥(MLX) · 리눅스(vLLM, MD-019) 동일. 판정 서버 단일 프로세스 |
| 성능 목표 | 가명화 추가 지연 p95 ≤ 50ms (SC-004) |
| 제약 | 원래 값은 응답(복원 결과)과 메모리 외 어디에도 쓰지 않음. stdio MCP 에서 print 금지(MD-029 규칙) |

## Constitution Check

| 원칙 | 이 기능 | 결과 |
|---|---|---|
| 설정 주도(settings.yaml · cso_policy.yaml) | 새 절 `PSEUDONYM` 하나, 기본 `ENABLED: false`. 유형 · 규칙은 `SENSITIVE_VALUES` 절(MD-038과 공유)에 둠. cso_policy.yaml 은 고치지 않음 | ✅ |
| security.py 로 검사 | 입력 글 검사는 기존 `validate_text_input()` 재사용, 세션 ID 형식 · 호출자 검사 함수 `validate_pseudonym_session()` 을 security.py 에 추가 | ✅ |
| logits 확률 유지 | 등급 판정은 기존 `/classify/text` 경로 그대로 — 확률 · 근거 계산 변경 없음. 가명 글을 다시 판정하지 않음 | ✅ |
| 원문 저장 안 함(TEXT_API.SAVE_RESULTS=false 결정, MD-029 원문 없는 기록) | 기록 표에 원래 값 · 원문 없음, 해시 앞 12자 · 개수만 | ✅ |
| 주석 `[bong][날짜]` | 새 파일 머리 주석 형식 · 고친 줄에 `[bong][2026-12-xx] MD-036` | ✅ |
| 공개 저장소 규칙(CLAUDE.md) | 카드 · 색인에 고객 이름 · 사내 주소 없음 | ✅ |

## Project Structure

```
moai_decide/
├── config/settings.yaml                 # (고침) PSEUDONYM 절 추가, SENSITIVE_VALUES 절(MD-038이 먼저 만들면 재사용), MCP.TOOLS 주석에 두 도구
├── src/server/
│   ├── sensitive_types.py              # (새, MD-038과 공유) 유형 정의 · 값 탐지 find_sensitive_types(text) -> [{type,start,end,value}]
│   ├── pseudonym.py                     # (새) PseudonymStore(LRU+TTL, 메모리) · pseudonymize() · restore() · 토큰 이스케이프 · PseudonymEventStore(SQLite, 원문 없음)
│   ├── security.py                      # (고침) validate_pseudonym_session()
│   ├── schemas.py                       # (고침) PseudonymizeRequest/Response · RestoreRequest/Response · PseudonymEvent*
│   ├── app.py                           # (고침) POST /pseudonymize · POST /restore · GET /pseudonym/events, lifespan 에서 저장소 준비
│   └── mcp_server.py                    # (고침) pseudonymize_text · restore_text 도구 (MCP.TOOLS 에 있을 때만)
├── tests/
│   ├── test_sensitive_types.py         # (새) 유형별 탐지 · 오탐 · 변형 표기
│   ├── test_pseudonym.py                # (새) 일관성 · 이스케이프 · TTL · 호출자 · C 거부 · 원래 값 비저장
│   ├── test_mcp_server.py               # (고침, 시험 추가) 두 도구
│   └── make_pseudonym_samples.py        # (새) 합성 평가셋 생성
└── tools/pseudonym_eval.py              # (새) SC-001~005 측정
doc/가역가명화_평가보고서_YYYYMMDD.md     # (새) 평가 결과
doc/가역가명화_사용설명서_YYYYMMDD.md     # (새) 게이트웨이 연동 예
specs/wiki/MD-036-reversible-pseudonym.md # (새) 카드
```

## Phase 0 Research

| 결정 | 근거 | 대안(버린 이유) |
|---|---|---|
| 값 탐지는 규칙(정규식) + 직함 패턴 + 고객 사전으로 시작 | 새 의존성 없음, 지연 50ms 안, 망분리 설치 쉬움. 기존 `form_chunk_filter.py` 도 규칙 방식 | 4B LLM 으로 값 뽑기 — 판정 서버 처리량이 초당 약 4건(MD-014 보고서)이라 게이트웨이 경로에 부담. 형태소 분석기 — 라이선스 · 설치 확인 필요(NEEDS CLARIFICATION) |
| 주민번호: `\d{6}[-\s]?[1-8]\d{6}` + 생년월일 유효성 · 체크섬(2020년 이전 형식만) 보조 | 오탐을 줄이고 누락 0%(SC-001) 목표 | 체크섬 필수 — 2020-10 이후 발급분은 체크섬이 없어 누락 위험 → 보조 신호로만 |
| 금액: 숫자(쉼표 · 소수) + 단위(원 · 만 · 억 · 조 · 천만) 또는 `₩` 접두 | 공문 · 계약서 표기 대부분 | 한글 수사(삼억) — 1단계 제외 |
| 인명: `(성씨 목록)[가-힣]{1,3}` + 뒤 직함 · 호칭(과장 · 부장 · 님 · 씨 · 대표 · 주무관 …) 또는 고객 사전 일치 | 직함 없는 이름은 오탐이 큼 → 사전으로 보충 | 성씨만으로 모든 2~3자 — 오탐 과다 |
| 토큰 모양 `<인물_1>` (유형 한글 이름 + 밑줄 + 번호) | 외부 LLM 이 의미를 짐작해 문장을 자연스럽게 씀, 백로그 예시와 같음 | 무작위 문자열 — LLM 이 그대로 옮기지 못하는 경우가 많음 |
| 복원 맵은 메모리 전용, TTL 30분(마지막 사용 기준), 최대 세션 1,000 | 디스크에 남지 않는 것이 핵심 요구(FR-003) | Redis · SQLite — 원래 값이 디스크에 남음 |
| 세션 소유자 = API 키 해시 + `client_ref`(또는 MCP `agent.name`) 지문 | 지금 `SECURITY.API_KEY` 가 하나라 키만으로는 호출자 구분이 안 됨 | 별도 인증 체계 — 1단계 범위 밖 |
| MD-038 과 유형 모듈 공유: `SENSITIVE_VALUES` 절 · `sensitive_types.py` | 같은 값을 MD-038 은 '가리기', MD-036 은 '바꿨다 되돌리기' → 탐지 규칙이 갈라지면 한쪽만 고쳐지는 사고가 남 | 각자 구현 — 중복 · 불일치 |

## Phase 1 Design

### data-model
```
SensitiveValueType  : code(person|rrn|amount) · token_name(인물|주민번호|금액) · enabled · rules
SensitiveHit        : type · start · end · value(메모리 안에서만)
PseudonymSession    : session_id(secrets.token_urlsafe(18)) · owner_fp(sha256 앞 16자) · created_at · last_used_at
                      · counters{type:int} · forward{value->token} · reverse{token->value}
pseudonym_events(표): event_id · created_at · action(pseudonymize|restore) · owner_fp · session_id · code · status
                      · counts_json{person,rrn,amount} · unknown_tokens · malformed_tokens · text_sha12 · text_len · elapsed_ms
```

### API 계약 (예시)
```
POST /pseudonymize
  req : {"text":"홍길동 과장 계약금 3억 검토", "session_id":null, "client_ref":"gw-01"}
  res : {"ok":true, "result":{"text":"<인물_1> 과장 계약금 <금액_1> 검토", "session_id":"Qm…", "expires_in_sec":1800,
          "grade":{"code":"S","confidence":0.91}, "counts":{"person":1,"rrn":0,"amount":1}, "escaped":0}}
  오류: PSEUDONYM_DISABLED(404) · C_NOT_ALLOWED(403) · TOO_MANY_VALUES(413) · TEXT_TOO_LONG(413) · BUSY(503, FAIL_MODE 따름)

POST /restore
  req : {"text":"<인물_1> 과장의 <금액_1> 계약은 …", "session_id":"Qm…", "client_ref":"gw-01"}
  res : {"ok":true, "result":{"text":"홍길동 과장의 3억 계약은 …", "restored":2, "unknown_tokens":0, "malformed_tokens":0}}
  오류: SESSION_EXPIRED(404) · SESSION_OWNER_MISMATCH(403)

GET /pseudonym/events?since=…&limit=…   # 원래 값 없음
```

### settings.yaml 절 (예시)
```yaml
PSEUDONYM:
  ENABLED: false
  TYPES: ["person", "rrn", "amount"]   # SENSITIVE_VALUES 의 유형 중 가명화할 것
  C_POLICY: "deny"                     # deny = C 글은 가명 글을 주지 않음
  SESSION_TTL_SEC: 1800
  MAX_SESSIONS: 1000
  MAX_TOKENS_PER_TEXT: 200
  FAIL_MODE: "closed"                  # 등급을 못 낼 때 closed = 거부 / open = 가명화만 하고 grade 없음
  KEEP_DAYS: 90
```

### MCP 도구
- `pseudonymize_text(text, session_id?)` → 위 결과 · `restore_text(text, session_id)` → 위 결과. `MCP.TOOLS` 에 넣을 때만.

### quickstart (검증 절차)
1. `PSEUDONYM.ENABLED: true` 로 서버 시작 → `POST /pseudonymize` 에 예시 글 → 토큰 글 확인.
2. 받은 session_id 로 `POST /restore` → 원문 복원 확인.
3. `sqlite3 <DB> "select * from pseudonym_events"` → 원래 값 없는지 확인, `grep -r 홍길동 data/ logs/` 0건.
4. `python tools/pseudonym_eval.py` → SC 표 출력.

## Complexity Tracking

| 늘어난 복잡도 | 왜 필요한가 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 메모리 세션 저장소(LRU+TTL, 잠금) | 복원은 같은 맵이 있어야 함 + 디스크 금지 | 상태 없는(토큰에 암호화 값 포함) 방식 — 토큰이 길어져 외부 LLM 이 깨뜨림, 키 관리 부담 |
| 공유 모듈 sensitive_types.py | MD-038 과 탐지 규칙 일치 | 중복 구현 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| 인명 누락 → 외부로 유출 | SC-001 · SC-005 측정, 미달이면 사전 방식만 켜고 보고서에 한계 명시. 응답에 `counts` 를 줘 게이트웨이가 0건일 때 사람 확인을 걸 수 있게 |
| 세션 탈취(같은 API 키 공유) | owner 지문 검사 + 세션 ID 무작위 144비트 + TTL. 2단계에 호출자별 키 |
| 서버 재시작 시 복원 불가 | 정상 동작으로 문서화(SESSION_EXPIRED), 게이트웨이는 가명 답을 그대로 보이거나 다시 질문 |
| 외부 LLM 이 토큰 모양을 바꿈 | malformed_tokens 로 알림, 2단계에서 느슨한 맞춤 검토 |
| 원래 값이 예외 메시지 · 로그로 샘 | 로그에 원문 · 값 금지 규칙, 시험에서 로그 grep(SC-003) |
| MD-038 일정과 엇갈림 | 먼저 착수하는 쪽이 `sensitive_types.py` 를 만들고, 다른 쪽은 재사용. 유형 코드 · 토큰 이름은 이 plan 의 표로 고정 |
