# Implementation Plan: MD-034 공개 자료 예외 레지스트리

- **기준 커밋**: cli_decide `f1c8c2d` · **작성일**: 2026-12-24 · **백로그 ID**: MD-034 · **스펙**: `spec.md`

## Summary
MD-027 의 지문 계산 · 저장 · 승인 흐름에 종류(`kind`)를 더하고, 공표 원문은 **별도 색인**에 둔다. 분류 때 S 로 끝난 문서만 공표 원문 색인과 견주어 검토 사유와 제안을 붙인다. 등급은 바꾸지 않는다. 공수: 저장 · API 1MD, 분류 연결 1MD, 평가 · 문서 1MD → **3MD**.

## Technical Context
- **언어**: Python 3.12, FastAPI · Pydantic v2, sqlite3 (새 패키지 없음)
- **지금 코드 (`f1c8c2d` 확인)**
  - `src/policy/fingerprint.py` — 계산은 그대로 쓴다. `Sketch.body_count`(공통 문구를 뺀 글자 자리 수)와 겹침 비율로 겹치지 않은 글자 수를 어림할 수 있다
  - `src/server/fingerprint_store.py`
    - `REGISTER_GRADES = ["C", "S"]` — O 는 등록할 수 없게 막혀 있음
    - `match_document` — 색인 하나에서 가장 높은 등급을 고름. 공표 원문을 같은 색인에 넣으면 기밀 일치와 섞인다 → 색인을 나눔
    - `apply_grade` — 상향만. 건드리지 않음
    - `_rebuild` — 0건이면 정책 판에 등록하지 않는 규칙. 똑같이 따름
    - 표는 `CREATE TABLE IF NOT EXISTS` 라 칸을 더하려면 `ALTER TABLE` 이 필요
  - `src/server/app.py` `_classify_and_save` — 상향 순서: 업무 → 탐지기 → 이미지 예시 → 원본 지문 → 문서유형 힌트 → 저장 직전 검토 판정. 제안은 원본 지문 **뒤**, 검토 판정 **앞**
  - `src/server/app.py` `_classify_document` — 원본 지문이 하나도 없으면 전체 글을 뽑지 않음(`is_active()`). 공표 원문만 있어도 뽑게 해야 함
  - `src/server/triage.py` `decide_review_status` — 사유를 위에서부터 고름. `REVIEW_REASONS_BY_RISK` 가 목록 순서
  - 검토 하향: `POST /results/{id}/review` → 승인자 `/approve` (MD-003)
- **지난 측정(MD-027)**: 고친 문서 40/40, 양식 문구를 등록하지 않으면 무관 문서 오탐 3/100, 등록하면 0/100. 문턱 0.3 기준이며 이번 문턱 0.8 과 다르다

## Constitution Check
| 원칙 | 정합 |
|---|---|
| settings.yaml · 정책 파일이 설정을 주도 | ✅ `PUBLIC_REGISTRY` 절, 기본 꺼짐 |
| security.py 검사 | ✅ 등록 · 일괄 등록 모두 `validate_source_path` |
| logits 확률 유지 | ✅ `code` · `probs` · `confidence` · `final_grade` 모두 그대로 |
| 정책 판(MD-006) | ✅ 구성 요소 `public_fingerprints` 를 따로 |
| 사람 승인(MD-003) | ✅ 등록 승인 + 기존 하향 승인 |
| 원문 미보관 | ✅ 해시 숫자만 |
| 주석 `[bong][날짜]` | ✅ `# [bong][YYYY-MM-DD] MD-034 …` |

## Project Structure
```
moai_decide/
├── config/settings.yaml                  # 고침: PUBLIC_REGISTRY 절, TRIAGE.REVIEW_PUBLIC_MATCH
├── src/server/
│   ├── fingerprint_store.py              # 고침: kind 칸 · 공표 원문 색인 · match_public
│   ├── app.py                            # 고침: 전체 글 조건 · 제안 붙이기 · 구성 요소 이름
│   ├── schemas.py                        # 고침: 등록 칸 · result.public_match
│   └── triage.py                         # 고침: public_match 사유
├── tools/
│   ├── public_registry_import.py         # 새로: CSV 일괄 등록
│   └── measure_public_registry.py        # 새로: SC-001 ~ 005
└── tests/
    ├── test_public_registry.py           # 새로
    └── make_public_samples.py            # 새로: 고친 40 · 민감 문단 끼운 30 · 무관 100
doc/공개자료레지스트리_사용설명서_YYYYMMDD.md · 공개자료레지스트리_평가보고서_YYYYMMDD.md
```

## Phase 0: Research
1. **문턱**: 0.7 · 0.8 · 0.9 에서 고친 문서를 놓치는 수와, 민감 문단(100 · 300자)을 끼운 문서가 걸리는 수. 문턱을 정하는 묶음과 재는 묶음을 나눈다.
2. **겹치지 않은 글자 수 어림**: `body_count × (1 − 겹침)` 과 정확 계산의 차이.
3. **공통 문구**: 보도자료 머리 · 문의처 문구가 겹침을 부풀리는 정도.

**결과 (2026-12-24, 자세한 표는 `doc/공개자료레지스트리_평가보고서_20261224.md`)**
1. 문턱 0.8 유지. 조정용 고친 문서는 0.7 → 40/40, 0.8 → 31/40, 0.9 → 27/40 이지만, 0.7 은 실제 짧은 공문 44건 중 3건이 다른 문서와 걸렸다. 놓치면 S 로 남을 뿐이라 안전한 쪽을 골랐다.
2. 어림과 정확 계산의 차이는 중앙 12자 · 최대 58자(측정용). 0 이어도 같은 글이라는 뜻은 아니다.
3. 양식 문구를 등록해도 무관 문서는 0/100 그대로, 겹침은 0.01쯤만 달라졌다.

## Phase 1: Design

### data-model
```sql
ALTER TABLE fingerprints ADD COLUMN kind TEXT NOT NULL DEFAULT 'source';   -- source | public
ALTER TABLE fingerprints ADD COLUMN published_ref TEXT;                    -- 공표처 (주소 · 문서 번호)
ALTER TABLE fingerprints ADD COLUMN published_on TEXT;                     -- 'YYYY-MM-DD'
```
- 칸이 없을 때만 더한다(`PRAGMA table_info`). 예전 줄은 모두 `source`.
- 공표 원문은 ID 앞머리를 `pub_` 로, 등급 칸은 `O` 로 저장한다. `REGISTER_GRADES` 는 `source` 에만 적용한다.
- `ActiveState` 에 `public_index` · `public_sources` 를 더한다.

### API 계약
```
POST /fingerprints        {…, kind: "public", published_ref, published_on, reason, registered_by}
                          → 400 공표처 없음 · 409 기밀 원본으로 등록된 파일
POST /fingerprints/{id}/approve   → 409 사용 중인 기밀 원본과 문턱(FINGERPRINT.MATCH_CONTAINMENT) 이상 겹침
GET  /fingerprints?kind=public&status=active
GET  /triage/stats        → "public_match": {"suggested": 10, "accepted": 8, "kept": 2}
```
`kind` 를 주지 않으면 지금과 같은 `source` 다.

### 분류 응답
```json
"final_grade": "S",
"public_match": {"id": "pub_3a91", "name": "12월 보도자료", "containment": 0.86, "rest_chars": 210, "suggested_grade": "O"},
"review_status": "needs_review", "review_reason": "public_match"
```

### 검토 사유 순서
과소분류 위험(C) → 표시 불일치 → … → 원본 지문 상향 → … → **public_match** → 확신 낮음 → 표본. 확신이 높아 자동 확정될 S 도 검토로 보낸다.

### 설정
```yaml
# [bong][YYYY-MM-DD] MD-034 공표 원문 (기본 끔). 지문 DB · 비밀값 · 조각 크기는 FINGERPRINT 절을 함께 씀
PUBLIC_REGISTRY:
  ENABLED: false
  MATCH_CONTAINMENT: 0.8
  MODE: "suggest"            # 1단계는 suggest 만. 다른 값이면 서버가 시작하지 않음
```
`FINGERPRINT.ENABLED` 가 꺼져 있어도 공표 원문만 쓸 수 있게, 서비스를 여는 조건은 둘 중 하나로 한다.

### quickstart
```bash
cd moai_decide
.venv/bin/python -m unittest tests.test_public_registry tests.test_fingerprint tests.test_triage tests.test_policy_version
.venv/bin/python tools/public_registry_import.py --csv 보도자료목록.csv --registered-by kim
.venv/bin/python tools/measure_public_registry.py --out 결과.json
```

## Complexity Tracking
| 선택 | 이유 | 버린 대안 |
|---|---|---|
| 같은 표 + `kind`, 색인은 둘 | 승인 · 이력 코드를 다시 쓰면서 판정은 섞이지 않음 | 별도 DB — 같은 코드가 두 벌 |
| 제안만 | 민감 문단이 끼어도 겹침은 높음 | 바로 O 확정 |
| 판정 뒤에 견줌 | C · 과소분류 위험을 먼저 볼 수 있음 | LLM 앞에서 확정 — 빠르지만 C 를 놓칠 수 있음 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 잘못 등록된 원문이 여러 문서를 낮춤 | 두 사람 승인 · 기밀 원본과 겹침 검사 · 제안만 · 하향 승인 |
| 담당자가 확인 없이 O 로 바꿈 | 겹치지 않은 글자 수를 근거 맨 앞에. 표본 점검 유지 |
| 검토 목록이 늘어남 | S 로 끝난 문서만. 제안 수를 통계로 확인 |
| 기존 지문 DB 가 깨짐 | 칸 더하기만 함. 예전 DB 로 여는 시험 |
