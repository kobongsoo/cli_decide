# Implementation Plan: 인증정보 · 암호키 노출 탐지기

- **Feature ID**: MD-044 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-29 · **상태**: Draft
- **기준 커밋**: cli_decide `5ba2c94` (맥북 로컬)
- **백로그 ID**: MD-044

## Summary
표준 라이브러리만 쓰는 결정적 탐지 모듈 `src/classifier/secret_detector.py`를 새로 만든다. 형식은 `src/server/sensitive_types.py`와 같다: 규칙 + 검증 함수, 값은 메모리에서만 다룬다. 문서 경로에서는 추출한 글 전체를 훑고, `app.py`의 등급 상향 단계 사슬(탐지기 → few-shot → 원본 지문) 끝에 `_apply_secret_grade`를 더한다. 찾으면 최종 등급을 정책 등급(기본 S)까지 올리고 `grade_source`=`secret`로 둔다. 트리아지에는 새 사유 `secret_detected`를 더하고, 응답 · 저장 전에 찾은 값을 유형 표시로 바꾼다. `/classify/text`도 같은 함수를 부른다. 기능은 `settings.yaml` `SECRET_DETECT.ENABLED: false`가 기본이고, 유형별 등급 · 예외는 `config/cso_policy.yaml` `SECRET_RULES`에 둔다.

## Technical Context
- **언어 · 버전**: Python 3.11(기존 서버와 같음), FastAPI · Pydantic(기존)
- **의존성**: 새 패키지 없음(`re`, `math`, `base64`, `json`, `hmac`, `hashlib`). detect-secrets(Apache-2.0)는 규칙 참고만 하고, 필요하면 `THIRD_PARTY_LICENSES.md`에 "참고" 한 줄을 더한다(코드 복사 없음).
- **저장소**: 기존 `classify_results`(result_store). 새 표는 없고, 결과 JSON에 `secrets` · `secrets_note` 칸만 더한다.
- **테스트**: pytest(`tests/test_secret_detector.py` 새로 만듦). 기존 `tests/test_triage.py` · `test_text_api.py` · `test_evidence_redact.py` · `test_policy_version.py` 회귀. 합성 평가셋 생성기 `tests/make_secret_samples.py`.
- **대상 환경**: 맥북(mlx) · 리눅스(vLLM · llama.cpp, MD-019). 탐지는 CPU만 쓴다.
- **성능 목표**: 200,000자 p95 50ms(SC-004). 정규식은 미리 컴파일하고, 백트래킹이 폭발하지 않는 형태(고정 길이 · 문자 집합)로 쓴다.
- **제약**: 값 · 값 일부 · 값 해시를 밖으로 내보내지 않는다(FR-005). 꺼져 있으면 policy_version 불변(FR-008).

## Constitution Check
| 원칙 | 확인 |
|---|---|
| settings.yaml · cso_policy.yaml이 설정을 주도 | 켜기 · 상한 · 엔트로피 문턱은 `settings.yaml` `SECRET_DETECT`, 유형별 등급 · 켜기 · 예외는 `cso_policy.yaml` `SECRET_RULES`. 코드에는 기본값만 둔다 ✅ |
| security.py로 검사 | 입력 경로 검사는 기존 `validate_source_path`를 그대로 탄다. 새 입력 경로는 없다 ✅ |
| logits 확률 유지 | `code` · `probs` · `confidence`는 바꾸지 않고 `final_grade`만 올린다(MD-021 · MD-027과 같은 방식) ✅ |
| 과소 분류 방지 · 하향 없음 | 상향만 한다. 사람이 확정한 등급(manual_override)은 그대로 이어받는다 ✅ |
| 꺼져 있으면 지문 · 결과 불변 | `SECRET_RULES`는 기능이 켜졌을 때만 정책 지문에 넣는다. `TRIAGE` 기본값 표에 새 키를 넣지 않는다(MD-026 · MD-034 · MD-039 관례) ✅ |
| 주석 `[bong][2026-12-29]` | 고치는 곳마다 단다 ✅ |

## Project Structure
```
moai_decide/
├── src/classifier/secret_detector.py        # 새로 만듦 : SecretRule · SecretFinding · find_secrets() · summarize() · mask_values()
├── src/server/app.py                        # 고침 : _apply_secret_grade(), _classify_document 에서 전체 글 넘김, _classify_text 에 적용, 트리아지 인자
├── src/server/triage.py                     # 고침 : REASON_SECRET_DETECTED, decide_review_status(secret_grade=…) 규칙, REVIEW_REASONS_BY_RISK 자리
├── src/server/schemas.py                    # 고침 : ClassifyResult.secrets · secrets_note, TextClassifyResponse 의 같은 칸, grade_source 설명에 secret
├── src/server/evidence_redact.py            # 고침(작게) : 비밀값 가림 결과가 MD-038 가림과 겹쳐도 깨지지 않게 (이미 가린 자리는 건너뜀)
├── src/server/mcp_server.py                 # 확인만 : 판정 결과를 그대로 넘기면 secrets 가 실림 (고칠 곳이 있으면 한 줄)
├── src/policy/policy_loader.py              # 고침 : SECRET_RULES 읽기 · 검사
├── src/policy/policy_version.py             # 고침 : PolicyRegistry 지문에 SECRET_RULES 를 켜졌을 때만 포함
├── config/settings.yaml                     # 고침 : SECRET_DETECT 절 (ENABLED false), TRIAGE.REVIEW_SECRET_DETECTED 주석 예시
├── config/cso_policy.yaml                   # 고침 : SECRET_RULES 예시 (주석 처리된 기본값)
├── tests/make_secret_samples.py             # 새로 만듦 : 합성 양성 · 음성 평가셋 생성 (실행 때 무작위 값)
├── tests/test_secret_detector.py            # 새로 만듦 : 규칙 · 예외 · 가림 · 상향 · 트리아지 · 텍스트 API · 값 누출 검사
└── ../report/비밀값탐지_평가보고서_YYYYMMDD.md   # 새로 만듦 (Polish)
```

## Phase 0 Research

| # | 결정 | 근거 | 대안(버림) |
|---|---|---|---|
| 1 | 모듈 위치를 `src/classifier/secret_detector.py`로 하고, `sensitive_types.py`와 같은 틀을 쓴다 | 판정 신호라 classifier에 둔다. `SensitiveMatch`처럼 `value`를 repr에서 빼는 틀이 이미 검증됐다 | `sensitive_types.py`에 유형 추가: MD-036 가명화 · MD-038 가림 유형 목록에 섞이면 TYPES 기본값 의미가 바뀜 |
| 2 | 탐지 대상은 **LLM이 본 글이 아니라 추출한 글 전체**(상한 `MAX_SCAN_CHARS`)다 | 키는 문서 뒤쪽 부록 · 설정 붙임에 있기 쉽다. LLM 입력 1,500자 상한(`LIMITS.MAX_DOC_CHARS`)에 맞추면 놓친다 | `judged_text`만 보기: 빠르지만 재현율이 떨어짐 |
| 3 | 전체 글은 `extract_text(…, max_chars=0, keep_spans=True)`(app.py 1257행, MD-026 · MD-027이 이미 쓰는 경로)를 재사용한다. 구간 판정이 `full_text`를 지우기 **전에** 탐지를 돌린다 | app.py 1336행 주석: "구간 판정(judge_document)이 extraction_stats 의 full_text · spans 를 꺼내 지우므로, 뒤에서 찾으면 없다" | 다시 추출: 시간이 두 배 |
| 4 | 등급 상향은 상향 사슬 끝(`_g_fingerprint.apply_grade` 뒤, `apply_public` 앞)에 둔다 | 다른 상향과 같은 규칙(현재 최종 등급보다 높을 때만). 공표 원문 O 제안(MD-034)이 비밀값 문서를 O로 제안하지 않도록 그보다 앞에 둔다 | 트리아지 안에서 올리기: 등급 출처가 흐려짐 |
| 5 | 트리아지 사유 `secret_detected`는 규칙 2a(표시 등급) 다음, 규칙 3 · 4(과소 분류 위험) 앞에 둔다. 잠정 등급은 비밀값 등급 이상으로 한다 | 결정적 근거라 확률 사유보다 분명하다. MD-010 marking과 같은 이유 | 4b'(과잉 분류 확인) 자리: 이쪽은 "올렸으니 확인"이지만 비밀값은 과소 분류 위험 쪽이다 |
| 6 | 값 가림은 응답을 만드는 자리에서 **항상** 한다(FR-006). 가림 표시는 `****(비밀번호)`처럼 유형만 쓴다 | `EVIDENCE_REDACT`는 기본 꺼짐 · C만 가림이라, S로 올린 비밀값 문서의 키워드가 그대로 나갈 수 있다 | MD-038 설정에 맡김: 기본값에서 값이 샘 |
| 7 | 고유 건수는 요청마다 새로 만든 임의 키로 HMAC한 값으로 센다. 해시는 요청이 끝나면 버린다 | 같은 키가 열 번 나와도 1건. 해시를 저장하면 사전 대입 위험이 생긴다 | 값 자체로 set: 메모리라 괜찮지만 실수로 로그에 찍힐 수 있음 |
| 8 | 엔트로피는 `password_assignment` 검증에만 쓴다(문턱 기본 2.5 bit/글자, 6자 이상). 이름 없는 긴 문자열만으로 탐지하는 일반 엔트로피 규칙은 2단계로 미룬다 | 문서에는 base64 이미지 · 해시값 · 일련번호가 많아 일반 엔트로피 규칙은 오탐이 크다(SC-002) | detect-secrets의 HighEntropyString 기본 켬 |

## Phase 1 Design

### data-model
```python
@dataclass(frozen=True)
class SecretRule:
    name:str            # 'private_key_pem' | 'aws_access_key' | 'gcp_api_key' | 'gcp_service_account' | 'jwt' | 'password_assignment'
    label_ko:str        # '개인키(PEM)' | 'AWS 접근키' | 'GCP API 키' | 'GCP 서비스 계정 키' | 'JWT 토큰' | '비밀번호 패턴'
    patterns:tuple      # 컴파일된 정규식, 'value' 이름 그룹이 있으면 그 부분만 값
    validator:Optional[Callable[[str, str], bool]]   # (값, 주변 글) → 인정 여부
    grade:str = "S"
    enabled:bool = True

@dataclass
class SecretFinding:
    type:str
    start:int
    end:int
    value:str = field(repr=False)       # 메모리에서만
```
결과 칸(`ClassifyResult` · `TextClassifyResponse`):
```json
"secrets": [{"type": "password_assignment", "label_ko": "비밀번호 패턴", "count": 1, "grade": "S", "first_offset": 132, "page": null}],
"secrets_note": null          // "truncated" | "error" | null
```
`grade_source` 값에 `secret`을 더한다.

### 설정 계약
`config/settings.yaml`
```yaml
SECRET_DETECT:              # [bong][2026-12-29] MD-044 인증정보 · 암호키 노출 탐지
  ENABLED: false            # true 여야 탐지 · 상향 · 가림. false 면 응답 · 정책 지문이 예전과 같음
  APPLY_GRADE: true         # false 면 secrets 표시와 검토 사유만 (등급 그대로)
  MAX_SCAN_CHARS: 200000    # 문서 하나에서 훑을 최대 글자 수 (넘으면 secrets_note=truncated)
  MIN_ENTROPY: 2.5          # 비밀번호 값 후보의 최소 엔트로피 (bit/글자)
  MIN_PASSWORD_CHARS: 6
  TEXT_API: true            # /classify/text 에도 적용
```
`config/cso_policy.yaml`
```yaml
SECRET_RULES:               # [bong][2026-12-29] MD-044 — SECRET_DETECT.ENABLED 일 때만 읽고 정책 지문에 넣음
  private_key_pem:      {grade: S, enabled: true}
  aws_access_key:       {grade: S, enabled: true}
  gcp_api_key:          {grade: S, enabled: true}
  gcp_service_account:  {grade: S, enabled: true}
  jwt:                  {grade: S, enabled: true}
  password_assignment:  {grade: S, enabled: true, keywords: [password, passwd, pwd, 비밀번호, 암호, 패스워드]}
  ALLOW_PATTERNS: []        # 예외로 둘 값 형식(정규식). 공식 예시 키 · 자리 표시 값은 코드 기본 예외에 있음
```
잘못된 등급 · 모르는 유형 · 정규식 컴파일 실패면 시작과 `POST /policy/reload`를 거부한다(기존 정책 검사와 같은 오류 형식).

### 함수 계약
```python
find_secrets(text:str, rules:dict[str, SecretRule], max_chars:int) -> tuple[list[SecretFinding], bool]   # (찾은 것, 잘림)
summarize(findings, text_spans=None) -> list[dict]          # 유형별 고유 건수 · 등급 · 첫 위치 (값 없음)
highest_grade(summary) -> Optional[str]
mask_values(obj, findings) -> obj                           # dict/list/str 안에서 찾은 값을 '****(유형)' 으로
```
`app.py`
```python
_apply_secret_grade(response, scan_text:str|None) -> bool   # 상향했으면 True. 예외면 secrets_note='error', 결과는 저장
```
`triage.decide_review_status(…, secret_grade:Optional[str]=None)`: `secret_grade`가 있고 `TRIAGE.REVIEW_SECRET_DETECTED`가 거짓이 아니면 `secret_detected`(잠정 = max(잠정, secret_grade)).

### quickstart (검증 절차)
1. `python tests/make_secret_samples.py --out /tmp/md044` → 양성 200 · 음성 300 생성(값은 무작위, 파일에만 있음)
2. `settings.yaml` `SECRET_DETECT.ENABLED: true` → 서버 시작
3. `curl -X POST /classify -d '{"path": "/tmp/md044/pos/password_001.txt"}'` → `final_grade=S` · `review_reason=secret_detected` · `secrets[0].type=password_assignment`
4. `curl -X POST /classify/text -d '{"text": "<합성 JWT 포함 글>"}'` → `secrets[0].type=jwt`
5. `pytest tests/test_secret_detector.py -q` 통과, 그리고 `grep -r -F -f /tmp/md044/values.txt logs/ data/` 결과 0줄(SC-003)
6. `ENABLED: false`로 되돌리고 `pytest tests/test_policy_version.py tests/test_triage.py -q` 통과(SC-005)

## Complexity Tracking
| 항목 | 왜 필요한가 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 응답 전 강제 가림(FR-006) | 모델 키워드에 값이 섞이면 밖으로 샘 | MD-038 설정 의존: 기본 꺼짐 |
| 전체 글 훑기 | 뒤쪽 붙임의 키를 놓치지 않기 위함 | LLM 입력만 보기: 재현율 낮음 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 개발 교육 자료 · 매뉴얼의 예시 값 오탐 | 자리 표시 · 공식 예시 형식 기본 예외, `ALLOW_PATTERNS`, 음성 평가셋으로 오탐 2% 이하 확인 |
| 값이 로그 · 예외 글에 섞임 | `SecretFinding.value` repr 제외, 탐지 함수는 값을 print하지 않음, 시험에서 로그 grep(SC-003) |
| 정규식 성능(ReDoS) | 고정 길이 · 문자 집합 정규식만 쓰고, 200,000자 성능 시험 |
| 정책 지문이 바뀌어 재분류 대상이 늘어남 | 꺼져 있으면 지문 불변. 켤 때 재분류 안내를 사용설명서에 적음(MD-006) |
| C 문서 가림 · 비밀값 가림 겹침 | 이미 `****`인 자리는 건너뛰는 시험(test_evidence_redact 회귀) |
