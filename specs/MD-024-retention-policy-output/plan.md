# Implementation Plan: MD-024 업무 노드 보존기간 · 처리 권고 출력

- **기준 커밋**: cli_decide `4f19c00` · **작성일**: 2026-12-21 · **백로그 ID**: MD-024 · **스펙**: `spec.md`

## Summary
보존 규칙 파일(`config/retention_rules.yaml`, `business_grades.yaml` 과 같은 BY_CODE · BY_DC_ID · BY_FOLDER 모양)을 읽는 `src/policy/retention_rules.py` 를 만들고, 업무 기본등급을 찾는 **같은 키 · 같은 상속 규칙**으로 보존기간을 찾아 응답 `retention` 에 넣는다(US1). 등록부 점검에 보존기간 열 · `retention_check` 칸을 더한다(US2). 규칙 파일은 정책 지문 구성 요소로 등록한다(US3).
- 공수: US1 1.5MD, US2 1.5MD, US3 0.5MD → **3~4MD**. 모델 호출 없음.

## Technical Context
- **언어 · 버전**: Python 3.12, FastAPI · Pydantic v2, PyYAML (새 패키지 없음)
- **재사용**:
  - `src/policy/business_grades.py` — `BusinessGradeTable.lookup_dc_id`(조상 상속) · `lookup_folder`(가장 긴 접두) · `normalize_folder` · `resolve_business` 우선순위. → 찾기 부분을 **키 종류만 받는 작은 공용 함수**로 떼어 두 파일이 함께 쓴다(동작 변경 없음, 기존 `test_business_grades.py` 회귀).
  - `src/policy/policy_version.py` · app 의 `_g_policy_registry.register_file(name=...)` — 구성 요소 등록
  - `src/server/registry_audit.py` — `find_columns`(열 별칭) · `compare_row` · `summarize_items` · `run_audit`
  - `src/server/audit_report.py` — CSV · HTML 리포트 열
  - `src/server/schemas.py` — 응답 모델(`business_key` 옆에 `retention` · `retention_note`), 점검 행 모델
- **저장소**: SQLite 결과 저장(`result_store.py`) — `retention` 은 결과 JSON 안에만(새 컬럼 없음). 점검 저장(`audit_store.py`)은 행 JSON 에 칸 추가
- **테스트**: pytest — `tests/test_retention_rules.py`(새), `tests/test_audit.py` · `tests/test_business_grades.py` · `tests/test_policy_version.py` 회귀
- **성능 목표**: 추가 지연 p95 < 10ms

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml · 정책 파일 설정 주도 | ✅ 새 `RETENTION` 절(ENABLED=false · FILE · ALLOWED_PERIODS · DISPOSITIONS), 규칙 내용은 YAML |
| security.py 검사 | ✅ 요청 값(business_code · dc_id · folder_path)은 기존 검사 그대로, 규칙 파일은 설정 경로 하나만 읽음 |
| logits 확률 유지 | ✅ 판정 경로를 건드리지 않음(SC-002 시험) |
| 정책 지문(MD-006) | ✅ `register_file(name="retention_rules")`, `_unregistered_policy_files()` 경고 대상에서 빠지게 |
| 권고만(삭제 · 이동 없음) | ✅ FR-009, 파일 시스템 쓰기 코드 없음 |
| `[bong][날짜]` 주석 | ✅ `# [bong][2026-12-21] MD-024 …` |

## Project Structure
```
moai_decide/
├── config/
│   ├── settings.yaml                 # RETENTION 절 추가, AUDIT.COLUMNS 에 retention 별칭
│   └── retention_rules.yaml          # 새: 예시 규칙 (BY_CODE · BY_DC_ID · BY_FOLDER)
├── src/policy/
│   ├── business_grades.py            # 찾기 공용 함수 떼어 냄(동작 동일)
│   ├── rule_lookup.py                # 새: lookup(by_code, by_dc_id, by_folder, taxonomy, keys) → (rule, source, matched, inherited)
│   └── retention_rules.py            # 새: load_retention_rules · resolve_retention · normalize_period
├── src/server/
│   ├── app.py                        # 시작 · reload 적재, 지문 등록, 응답에 retention, GET /policy/retention
│   ├── schemas.py                    # ClassifyResult.retention · retention_note, 점검 행 retention_* 칸
│   ├── registry_audit.py             # 보존기간 열 읽기 · 비교 · 요약
│   └── audit_report.py               # CSV · HTML 보존기간 열 · 집계
└── tests/
    ├── test_retention_rules.py       # 새
    └── samples/retention/registry_retention.csv   # 등록부 20행
../doc/보존기간권고_사용설명서_20261221.md
```

## Phase 0: Research
1. 기록관리기준표의 보존기간 값 종류 확인(1 · 3 · 5 · 10 · 30년 · 준영구 · 영구) → `ALLOWED_PERIODS` 기본값.
2. 표기 정규화 규칙: 공백 제거, "Y" · "년" 통일, "준영구" · "영구" 그대로.
3. `business_grades.py` 의 찾기 코드를 떼어 내도 `resolve_business` 결과가 같은지 — 기존 시험 전부 통과로 확인.
4. 등록부 CSV 의 보존기간 열 이름 후보(보존기간 · 보존연한 · retention).

## Phase 1: Design

### data-model — `config/retention_rules.yaml`
```yaml
# [bong][2026-12-21] MD-024 보존기간 · 처리 권고 — 예시. 기관 기록관리기준표에서 옮겨 쓴다.
#   => 우선순위 : BY_CODE > BY_DC_ID > BY_FOLDER (업무 기본등급과 같음). 권고만, 파일을 지우지 않는다.
BY_CODE:
  "A1234567": {period: "10년", disposition: "이관", name: "인사평가 운영"}
BY_DC_ID:
  "DC_004": {period: "5년", disposition: "폐기", name: "사내행정"}
BY_FOLDER:
  - {prefix: "/홍보/보도자료/", period: "3년", disposition: "재검토"}
```

### settings.yaml
```yaml
# [bong][2026-12-21] MD-024 보존기간 · 처리 권고 (분류 결과 retention, 등록부 점검 retention_check)
RETENTION:
  ENABLED: false
  FILE: "config/retention_rules.yaml"
  TAXONOMY: ""                         # dc_id 조상 상속에 쓸 분류체계 (비면 BUSINESS_GRADE.TAXONOMY)
  ALLOWED_PERIODS: ["1년", "3년", "5년", "10년", "30년", "준영구", "영구"]
  DISPOSITIONS: ["이관", "폐기", "재검토"]
AUDIT:
  COLUMNS:
    retention: ["보존기간", "보존연한", "retention"]   # 있으면 보존기간 점검
```

### API · 계약
- `/classify` · `/classify/batch` · 비동기 결과: `retention: {period, disposition, source: code|dc_id|folder, matched, name, inherited}` | null, `retention_note: str`
- `GET /policy/retention` → `{enabled, file, rule_counts: {code, dc_id, folder}, warnings: [...]}`
- `POST /policy/reload` — 보존 규칙도 다시 읽음
- 점검 행: `retention_register`, `retention_expected`, `retention_check: match|mismatch|no_rule|register_empty|not_checked`, 요약 `retention_summary: {match, mismatch, …}`

### quickstart 검증 절차
1. settings `RETENTION.ENABLED: true`, 예시 규칙 그대로
2. `curl -F file=@sample.docx -F 'options={"business_code":"A1234567"}' http://localhost:9100/classify` → `retention.period == "10년"`
3. `options.dc_id="DC_004_002"` → `inherited: true`
4. `POST /audit/batch` 에 `tests/samples/retention/registry_retention.csv` → `retention_summary.mismatch == 3`
5. `GET /policy/version` → components 에 `retention_rules`

## Complexity Tracking
| 더한 복잡도 | 이유 | 버린 더 단순한 안 |
|---|---|---|
| 찾기 코드를 공용 함수로 떼어 냄 | 등급과 보존기간이 같은 키 규칙을 따라야 어긋나지 않음 | 복사 → 상속 규칙이 갈라짐 |
| 별도 규칙 파일 | 등급 없이 보존기간만 정하는 업무가 있음 | business_grades.yaml 칸 → grade 필수 규칙과 충돌 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 떼어 내기로 업무 기본등급 동작이 바뀜 | 기존 `test_business_grades.py` 전부 통과를 첫 관문으로 |
| 규칙 표기 오류(예: "10 년") | 정규화 + 허용 목록 밖은 그 줄만 무시하고 `/policy/retention` 경고 |
| 사용자가 권고를 실제 삭제 지시로 오해 | 응답 칸 이름 `disposition` + 사용설명서 · 리포트에 "권고" 표기 |
| AI 추정 업무로 보존기간을 내 달라는 요구 | 1단계 불가(FR-004), PoC 정확도 근거를 사용설명서에 |
