# Implementation Plan: MD-038 판정 근거 민감값 비노출 모드 (1단계)

- **기준 커밋**: 7e79abc (cli_decide) · **백로그 ID**: MD-038 · **작성일**: 2026-12-28 · **Spec**: `specs/MD-038-evidence-redact/spec.md`

## Summary
판정(logits)은 건드리지 않고, **근거를 밖으로 내보내는 자리마다** 같은 함수 `redact_rationale()` 을 한 번 부른다. 새 모듈 둘:
- `src/server/sensitive_types.py` — 민감값 유형 정의와 찾기 (MD-036 가명화가 그대로 import)
- `src/server/evidence_redact.py` — 등급 · 채널 설정을 보고 `rationale` 을 가린 사본을 만듦

1단계는 **조회 · 전송 시점 가림**이다. 결과 DB(`classify_results.rationale_json`)는 그대로 둔다(FR-011). 공수 3~4MD(유형 · 찾기 1, 가림 · 채널 연결 1.5, 시험 · 실측 · 설명서 1).

## Technical Context
- **언어 · 런타임**: Python 3.12 `.venv`(uv), 서버 `uvicorn src.server.app:app`(포트 9100).
- **새 의존성**: 없음 (`re` · `hashlib` · `hmac` 표준 라이브러리만).
- **근거가 만들어지는 곳(바꾸지 않음)**: 문서 `llm_classifier.py`(`KEYWORD_LIST`, `_extract_keywords`) · 긴 문서 `text_chunk_judge.py` · 이미지 `app.py` 1612~1620행(`primary_reason` 설명 100자, `INCLUDE_EXCERPT` 추출 200자, `pii_info`) · 동영상 1868 · 2013행 · 음성 `_build_audio_rationale`(2380행) · CAD `src/cad/cad_classifier.py` 207 · 626행.
- **근거가 나가는 곳(여기에 가림을 붙임)**:
  | 채널 | 자리 |
  |---|---|
  | response | `app.py` `_classify_and_save()` 가 `ClassifyResponse` 를 돌려주기 직전 (저장 `result_store.save_result` 859행 **뒤**) |
  | jobs | `app.py` `get_job()`(3128행) → `_job_to_response()` |
  | callback | `src/server/callback.py` `build_payload()`(83행) 호출 앞 (258행) |
  | results_api | `app.py` `get_results()`(2741행) · `/results/{request_id}`(2798행) |
  | web_ui | `src/server/web_ui.py` `WebUiService.view()`(210행) — 화면 `src/web/app.js` 198행은 그대로 받아 그림 |
  | mcp | `src/server/mcp_server.py` `_text_result()`(360행) · `classify_file()`(410행) — 서버가 이미 가렸어도 한 번 더(멱등) |
- **기존 설정과의 관계**: `SECURITY.INCLUDE_EXCERPT`(켜기 · 끄기 하나)는 그대로 둔다. 이 기능이 켜지면 발췌가 남아 있어도 가린다. `REPORT_N2SF.MASK_C_SAMPLES` 는 리포트 전용으로 그대로.
- **테스트**: `pytest tests/test_evidence_redact.py`(단위) · `tests/test_web_ui.py` · `tests/test_mcp_server.py` · `tests/test_async_jobs.py` 에 시나리오 추가. 가짜 LLM `tests/fake_llm_server.py` 로 서버를 띄워 실측.
- **성능 목표**: 가림 1건 중앙값 ≤ 5ms (SC-004). 근거 글은 수백 자라 정규식 몇 개면 충분.
- **제약**: 원래 값 · 전체 해시를 로그에 남기지 않음. 가림 실패는 fail closed.

## Constitution Check
| 원칙 | 확인 |
|---|---|
| 설정 주도 (settings.yaml · cso_policy.yaml) | 새 절 `EVIDENCE_REDACT` 하나. 기본 `ENABLED: false` → 지금 동작 불변. cso_policy.yaml 은 안 건드림 |
| security.py 로 검사 | `validate_redact_settings()` 를 `src/server/security.py` 에 추가 (채널 · 등급 · 모드 값 검사, 잘못되면 가장 강한 값) |
| logits 확률 유지 | 판정 뒤에만 작용. `code` · `probs` · `confidence` · `policy_item` · `estimated_item(s)` 는 복사만 (FR-005, SC-002 로 검증) |
| 원문을 밖으로 보내지 않음 | 가림 대상이 바로 이것. 해시는 HMAC(서버 비밀값, env:) |
| 주석 `[bong][날짜]` | 새 코드 · 연결 자리마다 `# [bong][2026-12-28] MD-038 …` |
| 기존 동작 불변 | 꺼짐이면 `redact_rationale()` 이 입력을 그대로 돌려줌 (같은 객체) |

## Project Structure
```
moai_decide/
├── config/settings.yaml                 # EVIDENCE_REDACT 절 추가 (주석 포함)
├── src/server/
│   ├── sensitive_types.py               # 새로: 유형 정의 · find_sensitive(text) → [Match]
│   ├── evidence_redact.py               # 새로: redact_rationale(rationale, code, channel, settings) · summarize()
│   ├── security.py                      # validate_redact_settings() 추가
│   ├── schemas.py                       # Rationale 에 redacted · redaction(선택 칸) 추가
│   ├── app.py                           # response · jobs · results_api 연결, 시작 시 설정 검사
│   ├── callback.py                      # build_payload 앞에서 가림
│   ├── web_ui.py                        # view() 에서 가림
│   └── mcp_server.py                    # _text_result · classify_file 결과 가림 (MCP.REDACT 따름)
├── src/web/app.js                       # 'redacted' 요약 표시(근거 칸 아래 "원문은 가림") — 작은 변경
└── tests/
    ├── test_evidence_redact.py          # 새로
    ├── test_sensitive_types.py          # 새로
    └── samples/redact/                  # 지어낸 민감값 시험 문서 30건 (tests/make_redact_samples.py 로 생성)
report/근거가림_평가보고서_2026MMDD.md     # 실측 결과 (구현 때)
```

## Phase 0 Research
| 결정 | 근거 | 버린 대안 |
|---|---|---|
| 조회 · 전송 시점에 가림 (1단계) | DB 를 바꾸면 재분류(MD-006) · 군집(MD-013) · N2SF 리포트가 옛 근거와 섞임. 호환 확인 전에는 위험 | 저장 전 가림 — 2단계(`STORE: redact`)로 미룸 |
| 정규식 + 검증 숫자 | 주민번호(생년월일 · 성별 자리 · 검증 숫자), 카드(Luhn), 계좌(은행별 자리 수 범위), 전화(010 · 지역번호), 이메일 | 개체명 인식 모델 — 망분리 · 속도 · 라이선스 부담, 2단계 검토 |
| 인명은 '칸 · 직함' 규칙만 | "성명 :", "이름 :", "담당자 :", "<2~4자> (과장|대리|주무관|…)" — 오탐을 줄임 (SC-005 따로 잼) | 성씨 사전 전체 대조 — 오탐 많음 |
| 해시 = HMAC-SHA256 앞 12자 | 같은 값인지 견줄 수 있고(검토 편의) 되찾을 수 없음. 비밀값 `env:MOAI_REDACT_SECRET` | 평문 SHA256 — 주민번호는 경우의 수가 작아 사전 공격으로 되찾힘 |
| 위치 `where` | 문서는 쪽 · 문단(추출 블록 번호), 음성 · 동영상은 구간 시간, 모르면 "알 수 없음" | 글자 위치 — 근거 글 안 위치라 사용자에게 뜻 없음 |
| MD-036 과 공유 | `SensitiveType` 에 가명 머리말(`token_prefix`)을 미리 둠. MD-036 은 같은 `find_sensitive()` 로 가명 토큰을 만듦 | 따로 정의 — 두 기능의 유형이 어긋남 |

## Phase 1 Design

### data-model
```python
# src/server/sensitive_types.py
@dataclass(frozen=True)
class SensitiveType:
    name: str            # 'rrn' | 'foreigner_rn' | 'account' | 'card' | 'phone' | 'email' | 'person'
    label_ko: str        # '주민등록번호'
    token_prefix: str    # '주민번호' (MD-036 가명 토큰 <주민번호_1>)
    pattern: re.Pattern
    validator: Callable[[str], bool] | None

@dataclass
class SensitiveMatch:
    type: str; start: int; end: int; value: str   # value 는 메모리에서만, 밖으로 내보내지 않음

def find_sensitive(text: str, types: list[str]) -> list[SensitiveMatch]: ...
```
```python
# src/server/evidence_redact.py
def redact_rationale(rationale: dict, code: str, channel: str, settings: dict) -> dict:
    """가린 사본을 돌려줌. 꺼짐 · 대상 아님이면 입력 그대로."""
def redact_response_dict(response: dict, channel: str, settings: dict) -> dict:   # result.rationale + 컨테이너 items[] 까지
```
- `rationale.redacted: list[{type, count, where, hash}]`
- `rationale.redaction: {applied: bool, reason: 'grade'|'channel'|'disabled'|'error', policy: '<설정 지문 8자>'}`
- 가린 `detail` 예: `"C 등급 확률 0.91 | 추출 텍스트: [주민등록번호 1건 · 인명 1건 가림]"`

### 설정 계약 (settings.yaml)
```yaml
# [bong][2026-12-28] MD-038 판정 근거 민감값 비노출 (src/server/evidence_redact.py)
EVIDENCE_REDACT:
  ENABLED: false                 # true 여야 가림. false 면 응답이 지금과 같음
  GRADES: ["C"]                  # 가릴 등급
  TYPES: ["rrn", "foreigner_rn", "account", "card", "phone", "email", "person"]
  KEYWORDS: "custom_only"        # none | custom_only(탐지기 · 지문 · CAD 표시 낱말) | all
  CHANNELS:                      # redact | raw. 빠진 채널은 redact
    response: redact
    jobs: redact
    callback: redact
    results_api: redact
    web_ui: redact
    mcp: redact
  STORE: raw                     # 2단계에서 redact 지원 (1단계에서 redact 면 시작 경고 후 raw)
  HASH_SECRET: "env:MOAI_REDACT_SECRET"   # 없으면 시작할 때 임의 값(메모리만)
  ON_ERROR: "placeholder"        # 가림 실패 시 근거를 고정 문구로 (원문 내보내지 않음)
```
`MCP` 절에 `REDACT: true`(기본, 어댑터 쪽 한 번 더 가림)를 더한다.

### 응답 계약 (변경 칸만, 하위 호환)
- `result.rationale.detail` · `primary_reason` — 가린 글
- `result.rationale.keywords` — `KEYWORDS` 설정대로 사용자 낱말이 `"사용자 정의 낱말"` 으로
- `result.rationale.redacted` (새 선택 칸), `result.rationale.redaction` (새 선택 칸)
- 꺼짐이면 새 칸이 없다 (기존 고객 파서 영향 없음)

### quickstart (검증 절차)
1. `python tests/make_redact_samples.py` → `tests/samples/redact/` 30건 (지어낸 값).
2. `EVIDENCE_REDACT.ENABLED: true` 로 서버 시작 (`start-moai-decide.command`).
3. `curl -s localhost:9100/classify -d '{"source_type":"document","path":".../rrn_01.docx"}' | grep -c 800101` → 0.
4. `/ui` 에서 같은 파일을 넣어 근거 칸이 "주민등록번호 1건 · 인명 1건 가림" 인지 본다.
5. `pytest tests/test_evidence_redact.py tests/test_sensitive_types.py -q`.
6. `python tools/measure_redact.py`(구현 때) — SC-001 · SC-002 · SC-004 · SC-005 표.

## Complexity Tracking
| 늘어나는 것 | 왜 필요한가 | 더 단순한 안을 버린 이유 |
|---|---|---|
| 채널 7곳에 한 줄씩 연결 | 근거가 나가는 길이 여러 곳 | 응답 미들웨어 하나로 JSON 을 훑는 안 — 콜백 · 웹 화면 내부 호출을 놓치고, 모든 응답을 파싱해 느림 |
| MCP 어댑터 이중 가림 | 어댑터가 다른 서버 설정과 붙을 수 있음 | 서버만 믿기 — 판정 서버를 예전 판으로 쓰면 원문이 샘 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 정규식이 놓친 값이 샘 | `INCLUDE_EXCERPT: false` 와 함께 쓰라고 설명서에 권고. 놓침률을 SC-001 · SC-005 로 측정, 표본을 늘려 회귀 시험 |
| 근거가 빈약해져 검토가 느려짐 | 유형 · 개수 · 위치 + 해시 비교 제공, SC-003 사람 시험. 채널별 `raw` 로 감사 담당만 원문 |
| 옛 결과 DB 에는 원문이 남음 | 1단계는 조회 시 가림으로 막고, DB 파일 접근 권한을 운영 설명서에 명시. 2단계 저장 전 가림 |
| 해시 비밀값 없음 → 재시작마다 해시 달라짐 | 시작 로그에 경고, 운영 설명서에 env: 설정 안내 |
| 컨테이너 · 긴 문서 구간 결과의 중첩 근거 누락 | `redact_response_dict` 가 `items[]` · `chunks[]` 를 재귀로 돈다. 시험 표본에 컨테이너 · 긴 문서 포함 |
