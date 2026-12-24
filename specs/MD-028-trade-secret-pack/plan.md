# Implementation Plan: MD-028 영업비밀 등급 정책 팩 (PoC)

- **기준 커밋**: cli_decide `f1c8c2d` · **작성일**: 2026-12-24 · **백로그 ID**: MD-028 · **스펙**: `spec.md`

## Summary
정책 파일을 하나 더 만들고 설정 `POLICY.PROFILE` 로 고른다. 코드에 박힌 정보공개법 문장(등급 설명 · 근거 한 줄)을 정책 파일에서 읽을 수 있게 하되, 기본 정책은 지금 값을 그대로 쓴다. PoC 는 문서와 짧은 글만 열고, 측정 도구로 LoRA 있음 · 없음을 견준다. 공수 **PoC 3MD**.

## Technical Context
- **언어**: Python 3.12, PyYAML (새 패키지 없음)
- **지금 코드 (`f1c8c2d` 확인)**
  - `src/policy/policy_loader.py`
    - `load_policy(path)` — `critical` · `secure` · `open` 세 라벨이 있어야 함. 내부 코드를 C/S/O 로 두면 그대로 읽힘
    - `GRADE_DESCRIPTIONS` · `GRADE_ITEM_RANGE` · `build_policy_reason` · `build_grade_detail` — **정보공개법 문장이 모듈 상수로 박혀 있음**. 근거에 '제9조'가 나오는 곳
  - `src/classifier/llm_classifier.py`
    - `run_cso_logits(policy, text, base_url, model, …)` — 정책 · 주소 · 모델을 인자로 받음. 측정 도구가 두 서버를 견줄 수 있음
    - `KEYWORD_LIST` — '보도자료' · '공고' 같은 공공용 근거 낱말
  - `config/settings.yaml` — `MODELS.LLM_BASE_URL`(8082, Qwen3.5-4B + C/S/O LoRA), `VLM_BASE_URL`(8085, LoRA 없음). 택소노미 판정은 이미 8085 를 글 판정에 씀
  - `src/server/app.py` `startup_event` 468행 — 정책을 한 번 읽음. `_used_component_names` 는 이름을 `cso_policy` 로 고정
  - 공공 전용: `ITEM_ESTIMATE`(호수 추정) · `AGENCY_CRITERIA` · `report_n2sf.py` · `registry_audit.py`
- **왜 문구를 못 바꾸나**: `cso_policy.yaml` 의 `OPTION_TEXT` 는 학습 프롬프트와 같은 글이다. 그래서 기본 정책은 한 글자도 바꾸지 않는다

## Constitution Check
| 원칙 | 정합 |
|---|---|
| settings.yaml · 정책 파일이 설정을 주도 | ✅ 기준 글 · 표시 이름 · 근거 문장 모두 정책 파일 |
| security.py 검사 | ✅ 입력 경로 검사 그대로 |
| logits 확률 유지 | ✅ `code` · `probs` 이름과 계산 그대로, 표시 이름만 더함 |
| 정책 판(MD-006) | ✅ 고른 정책 파일로 지문. 이름은 기존 재분류 조건이 깨지지 않게 `cso_policy` 유지 |
| 주석 `[bong][날짜]` | ✅ `# [bong][YYYY-MM-DD] MD-028 …` |

## Project Structure
```
moai_decide/
├── config/
│   ├── settings.yaml                     # 고침: POLICY.PROFILE · PROFILES
│   └── policies/trade_secret.yaml        # 새로: 영업비밀 기준 (초안)
├── src/
│   ├── policy/policy_loader.py           # 고침: 정책 파일의 근거 문장 · 표시 이름 읽기
│   ├── classifier/llm_classifier.py      # 고침: 근거 낱말을 정책에서 (없으면 지금 목록)
│   └── server/
│       ├── app.py                        # 고침: 프로파일 고르기 · 기능 막기 · 응답 칸
│       └── schemas.py                    # 고침: result.display
├── tools/policy_profile_eval.py          # 새로: 두 모델 견주기
└── tests/
    ├── test_policy_profile.py            # 새로
    └── samples/trade_secret/             # 새로: 조정용 · 측정용, SOURCES.md
doc/영업비밀정책팩_PoC평가보고서_YYYYMMDD.md
```

## Phase 0: Research
1. **기준 자료**: 영업비밀보호센터 공개 안내와 관리 가이드에서 등급 · 범주를 찾는다. 찾지 못한 부분은 초안이라고 표시한다. 공개 자료의 이용 조건도 확인한다.
2. **기준 글 길이**: 보기 설명은 한 줄이 좋다(공공용과 비슷한 길이). 범주는 근거 문장에만 쓴다.
3. **LoRA 의 영향**: 조정용 문서 15건으로 8082 와 8085 의 확률이 한쪽으로 쏠리는지 먼저 본다.

**조사 결과 (2026-12-24)**
- 웹 검색으로는 기술 · 경영 정보별 등급 예시를 담은 공식 안내를 찾지 못했다. 등급 이름(극비 · 대외비)은 오래된 기사와 민간 글에서 쓰임만 확인했다. 그래서 기준 글은 모두 우리 초안이고 남의 글을 옮기지 않았다(이용 조건 문제 없음).
- 뜻(비공지성 · 경제적 유용성 · 비밀관리성)은 「부정경쟁방지 및 영업비밀보호에 관한 법률」 제2조 제2호에서 가져왔다. 현행 조문 문구는 원문 대조가 남아 있다.
- 조정용 15건에서 한쪽 쏠림은 없었다(1판 14/15 · 15/15, 2판 15/15 · 15/15).

## Phase 1: Design

### 정책 파일
```yaml
PROFILE: trade_secret
NAME: "영업비밀 등급 (PoC 초안)"
DISPLAY: {C: "극비", S: "대외비", O: "일반"}
FEATURES: [document, text]              # 이 정책에서 쓸 수 있는 입력
QUESTION: "회사의 영업비밀 관리 기준에 따르면 이 문서의 보안 등급은 무엇인가?"
LABELS:
  critical: {CODE: "C", OPTION_TEXT: "…", ITEMS: {T1: "…", M1: "…"}}
  secure:   {CODE: "S", OPTION_TEXT: "…", ITEMS: {T2: "…", M2: "…", P1: "개인정보 …"}}
  open:     {CODE: "O", OPTION_TEXT: "…", ITEMS: {O: "이미 공개된 특허 · 카탈로그 · 채용 공고 …"}}
RULES: ["여러 사유가 섞이면 가장 높은 등급을 따른다", "표시 문구가 아니라 실제 내용으로 판단한다", …]
REASONS: {critical: "…", secure: "…", open: "…"}      # 근거 한 줄 (없으면 지금 상수)
KEYWORDS: ["공정", "원가", "거래처", "배합", "도면", …]
```
T = 기술정보, M = 경영정보. 지금 1단계는 범주를 판정하지 않으므로 응답에 범주 번호를 지어내지 않는다.

### 함수 계약
```python
load_policy(path) -> (CsoPolicy, 에러코드)          # 새 칸이 없으면 지금과 같음
CsoPolicy.reason_text(grade) -> str                 # REASONS 있으면 그 글, 없으면 build_policy_reason
CsoPolicy.display_of(code) -> dict | None           # {'profile','code','label'} · 기본 정책이면 None
```

### 응답 (영업비밀 정책일 때만)
```json
"code": "S", "display": {"profile": "trade_secret", "label": "대외비"}
```
`policy_item` 은 빈 글로 둔다.

### 설정
```yaml
POLICY:
  PATH: "config/cso_policy.yaml"
  PROFILE: ""                       # [bong][YYYY-MM-DD] MD-028. 비면 위 PATH (지금과 같음)
  PROFILES: {trade_secret: "config/policies/trade_secret.yaml"}
```
바꾸면 서버를 다시 켜야 한다. PoC 서버는 포트와 결과 DB 를 따로 쓴다.

### 측정 도구
```bash
.venv/bin/python tools/policy_profile_eval.py --profile trade_secret --split tune
.venv/bin/python tools/policy_profile_eval.py --profile trade_secret --split eval --out 결과.json
#  → 모델(8082 LoRA · 8085 기본) × 등급별 맞음 · 극비→일반 · 일반→극비 · 시간
```

### quickstart
```bash
.venv/bin/python -m unittest tests.test_policy_profile tests.test_unit tests.test_text_api tests.test_policy_version
```

## Complexity Tracking
| 선택 | 이유 | 버린 대안 |
|---|---|---|
| 내부 코드 C/S/O 유지 | 등급 코드를 직접 쓰는 곳이 라벨 · 검토 · 군집 · 리포트 등 10여 파일 | 등급 이름을 일반화 — PoC 범위를 넘음 |
| 근거 문장만 정책 파일로 | 민간 응답에 정보공개법이 나오는 직접 원인 | 응답 뒤에서 글자 바꾸기 — 빠뜨리기 쉬움 |
| 두 모델 견주기 | LoRA 가 공공 기준으로 쏠릴 수 있음 | 8082 만 재기 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 지어낸 샘플에서만 잘 나옴 | 보고서 첫 줄에 밝힘. 고객 문서 확보를 다음 단계 조건으로 |
| 공공용 문구가 실수로 바뀜 | 프롬프트 글 스냅숏 시험을 가장 먼저 |
| 공공 전용 기능이 섞여 잘못된 근거가 나감 | `FEATURES` 에 없는 입력은 거부 |
| PoC 결과를 영업에서 성능으로 인용 | 보고서 · 응답에 PoC 표시, 측정 전 약속 금지 |
