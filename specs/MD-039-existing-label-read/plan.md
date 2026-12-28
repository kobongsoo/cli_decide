# Implementation Plan: 파일 내장 기존 라벨 읽기 + 판정 불일치 검토

- **Feature ID**: MD-039 · **스펙**: [spec.md](spec.md) · **작성일**: 2026-12-28
- **기준 커밋**: cli_decide `7e79abc`
- **백로그 ID**: MD-039

## Summary

로컬 Office 파일의 `docProps/custom.xml` 에서 `MSIP_Label_*` 와 `Moai*` 속성을 읽는 **새 모듈 `src/label/reader.py`** 를 만들고, `_classify_and_save`(src/server/app.py) 가 판정 직후 · 트리아지 직전에 이를 불러 `result.existing_labels` 에 넣는다. 트리아지(`src/server/triage.py`)에는 `label_grade` 인자와 사유 `label_mismatch` 를 더한다. 매핑과 켜기는 `config/settings.yaml` 의 새 절 `EXISTING_LABEL` 과 `TRIAGE.REVIEW_LABEL_MISMATCH` 로 한다. 판정 등급 · logits 확률은 건드리지 않는다.

## Technical Context

- **언어**: Python 3.12 (서버 · 시험 지금 판), FastAPI · pydantic (src/server)
- **새 의존성**: 없음. 표준 `zipfile` · `xml.etree.ElementTree` (writer.py 와 같은 방식). DOCTYPE · 엔티티가 들어간 custom.xml 은 파싱 전에 거른다.
- **재사용**
  - `src/label/writer.py` : `CUSTOM_PROPS_NS`, `_find_custom_part`, `detect_protected`, `OFFICE_EXTENSIONS`, `MOAI_PROPERTY_PREFIX` — 읽기 전용 함수만 가져다 씀(writer.py 자체는 고치지 않음).
  - `src/label/bundle.py` : `verify_bundle`, `load_label_keys` (US3 서명 확인)
  - `src/label/tag.py` : `read_tag` (US3 보조 꼬리표)
  - `src/server/triage.py` : `decide_review_status`, `REVIEW_REASONS_BY_RISK`, `higher_grade`
- **입력 범위**: `_classify_and_save` 의 `request.path` 가 로컬 파일일 때만(지금 `_content_sha256_of` 와 같은 조건). URL · 텍스트 API · 컨테이너 하위 항목은 1단계 제외.
- **테스트**: `pytest tests/test_existing_labels.py`, 회귀 `tests/test_label.py` · `tests/test_triage*.py` · `tests/e2e_test.py`
- **성능 목표**: 파일당 중앙 20ms 이하 (zip 목차 + custom.xml 하나만 읽음)
- **제약**: 원본 읽기만, 응답에는 정해진 칸만, 기능 기본 꺼짐

## Constitution Check

| 원칙 | 이 기능 |
|---|---|
| 설정 주도(settings.yaml · cso_policy.yaml) | 켜기 · 매핑 · 읽을 형식 · 상한은 `EXISTING_LABEL` 절, 검토 연결은 `TRIAGE.REVIEW_LABEL_MISMATCH`. cso_policy.yaml 은 바꾸지 않음 ✅ |
| security.py 로 검사 | 경로는 지금 `/classify` 의 `SECURITY.ALLOWED_LOCAL_DIRS` 검사를 통과한 파일만 읽음. zip 항목 크기 상한 · DOCTYPE 거름은 reader.py 안에서 ✅ |
| logits 확률 유지 | `code` · `probs` · `confidence` · `final_grade` 를 바꾸지 않음. 잠정 등급 · 검토 사유만 ✅ |
| 주석 `[bong][날짜]` | 고치는 곳마다 `# [bong][2026-12-xx] MD-039` ✅ |
| 원본 읽기만(MD-002) | 읽기 함수만, 쓰기 없음 ✅ |
| 기능 끄면 예전 응답 그대로(MD-026 · MD-034 관례) | `existing_labels` 가 None 이면 `_drop_empty_document` 직렬화에서 칸 제거, `REVIEW_LABEL_MISMATCH` 는 기본값 표(DEFAULT_TRIAGE_SETTINGS)에 넣지 않음 → 트리아지 지문 불변 ✅ |

## Project Structure

```
moai_decide/
├── src/label/
│   └── reader.py                  # 새 파일 — read_existing_labels(path, settings, label_keys) → (labels, note)
├── src/server/
│   ├── app.py                     # 고침 — _classify_and_save: 판정 뒤 _attach_existing_labels(), _triage_for_save 에 label_grade 전달
│   ├── triage.py                  # 고침 — REASON_LABEL_MISMATCH, decide_review_status(label_grade=…) 규칙 2b, REVIEW_REASONS_BY_RISK 자리
│   └── schemas.py                 # 고침 — ClassifyResult.existing_labels · existing_labels_note (없으면 칸 제거)
├── src/web/app.js                 # 고침 — 사유 문구 label_mismatch, 기존 라벨 표시 줄
├── config/settings.yaml           # 고침 — EXISTING_LABEL 절(기본 꺼짐), TRIAGE.REVIEW_LABEL_MISMATCH
└── tests/
    ├── make_label_samples.py      # 새 파일 — MSIP · Moai 속성을 넣은 시험용 Office 파일 생성 (지어낸 라벨 ID)
    └── test_existing_labels.py    # 새 파일 — US1~US4 · SC-001~005
report/
└── 기존라벨읽기_평가보고서_YYYYMMDD.md   # 새 파일 — 측정 결과
```

## Phase 0: Research

| 결정 | 근거 | 대안(버림) |
|---|---|---|
| custom.xml 을 zipfile 로 직접 읽음 | writer.py 가 이미 같은 방식으로 씀 · 새 의존성 없음 · 서식 영향 없음 | python-docx/openpyxl(형식마다 다름, 느림), MIP SDK(윈도우 · 라이선스) |
| LabelInfo.xml(docMetadata) 도 있으면 읽음 | 최신 Office 는 라벨을 여기에도 씀 — 한쪽만 있는 파일 대비 | custom.xml 만(최신 파일에서 놓칠 수 있음) |
| 매핑은 라벨 ID 먼저, 이름 다음 | 이름은 고객이 바꿀 수 있음, ID 는 고정 | 이름만 |
| 비교는 매핑된 라벨 중 최고 등급 하나 | 하위 · 다중 라벨에서 과소 판단 방지 | 첫 라벨 |
| 등급 자동 변경 없이 검토 신호만 | MD-016 · MD-023 과 같은 원칙, 라벨이 낡았을 수 있음 | 기존 라벨로 최종 등급 상향 (NEEDS CLARIFICATION 2) |
| 사유 자리: marking_not_supported 뒤 | 둘 다 "사람이 붙인 표시" 근거 — 확률 사유보다 구체적 | 맨 뒤(약한 사유로 가려짐) |
| 판정 뒤 · 트리아지 앞에서 붙임(_classify_and_save) | 로컬 경로 · 본문 해시를 이미 다루는 곳, 문서 · 이미지 · CAD 경로 모두 지남 | _classify_document 안(문서 경로만, 이미지 Office 누락은 없지만 비동기 · 일괄과 갈림) |

확인할 것: `/classify/async` · `/classify/batch` · REPO_SCAN 이 모두 `_classify_and_save` 를 지나는지(지나지 않는 경로는 T004 에서 목록화).

## Phase 1: Design

### data-model

`result.existing_labels: list[ExistingLabel] | 칸 없음`

```json
[{"source": "msip", "label_id": "00000000-aaaa-…", "name": "일반", "method": "Standard",
  "set_at": "2026-11-02T09:10:00Z", "grade": "O", "relation": "lower"},
 {"source": "moai", "grade": "S", "policy_version": "a1b2c3", "decided_at": "2026-12-20", "signature": "valid", "relation": "same"}]
```
`result.existing_labels_note`: `null | "protected" | "url_input" | "too_large" | "bad_xml" | "not_office"`

### reader.py 계약

```python
read_existing_labels(path:str, label_settings:dict, label_keys:dict) -> tuple[list[dict], Optional[str]]
compare_labels(labels:list[dict], final_code:str) -> tuple[list[dict], Optional[str]]   # relation 채움, 비교용 최고 등급 돌려줌
```

### 트리아지

`decide_review_status(..., label_grade:Optional[str]=None)` — `label_grade` 가 있고 ≠ final_code 이며 `REVIEW_LABEL_MISMATCH` 가 참이면 `_needs_review(REASON_LABEL_MISMATCH, higher_grade(provisional, label_grade))`. 규칙 2a(표시) 바로 뒤.

### 설정

```yaml
EXISTING_LABEL:            # [bong][2026-12-xx] MD-039 파일에 이미 붙은 라벨 읽기 (기본 꺼짐)
  ENABLED: false
  FORMATS: [".docx", ".xlsx", ".pptx"]
  MAX_PART_BYTES: 1048576  # custom.xml · LabelInfo.xml 하나의 상한
  READ_MOAI: true          # MD-002 사본의 Moai* 속성
  READ_MOAI_TAG: false     # ADS · 사이드카 꼬리표 (LABEL.TAG_MODE 설정을 씀)
  MSIP_MAP:
    BY_ID: {}              # {"<라벨 GUID>": "C"}
    BY_NAME: {}            # {"대외비": "C", "내부용": "S", "일반": "O"} — 예시, 고객이 채움
TRIAGE:
  REVIEW_LABEL_MISMATCH: true   # 기본값 표에는 넣지 않음 (트리아지 지문 불변)
```

### quickstart (검증 절차)

1. `python tests/make_label_samples.py` → `tests/samples/labels/` 에 시험 파일 생성
2. settings.yaml 에 `EXISTING_LABEL.ENABLED: true`, BY_NAME 예시 채움, 서버 재시작
3. `curl -s localhost:9100/classify -d '{"source_type":"document","path":".../계약서_일반.docx"}'` → `existing_labels` · `review_reason=label_mismatch` 확인
4. `/ui` 검토 탭에서 문구 확인
5. ENABLED false 로 되돌려 `pytest tests/test_label.py tests/e2e_test.py` 회귀

## Complexity Tracking

| 늘어나는 것 | 왜 필요한가 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| 트리아지 인자 하나 · 사유 하나 | 불일치를 검토 목록에 올리는 유일한 길 | 응답에만 보이기 — 아무도 안 봄 |
| LabelInfo.xml 읽기 | 최신 Office 파일 대비 | 없으면 SC-001 실파일에서 놓칠 수 있음 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| 라벨 속성에 사용자 식별 값이 있어 저장 · 로그로 샘 | 정해진 칸만 복사(FR-011), 시험으로 확인 |
| 악성 custom.xml(엔티티 폭탄 · 거대 파일) | MAX_PART_BYTES, DOCTYPE 거름, 예외 시 note 만 |
| 매핑이 비어 모든 라벨이 unmapped → 효과 없음 | doctor/health 에 "EXISTING_LABEL 켜짐 · 매핑 0건" 경고, 사용설명서에 매핑 예 |
| 낡은 라벨이 많아 검토 목록이 넘침 | `REVIEW_LABEL_MISMATCH` 로 끌 수 있음, 방향(higher 먼저) 정렬, 첫 측정에서 불일치 비율 보고 |
| 트리아지 지문이 바뀌어 기존 결과 재검토 | 기본값 표에 넣지 않음(MD-026 · MD-034 관례), SC-003 회귀 |
