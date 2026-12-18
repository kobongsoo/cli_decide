# Implementation Plan: MD-021 사용자 정의 문서유형 탐지기 셀프서비스 (1단계 — API)

- **Feature ID**: MD-021 · **Spec**: `specs/MD-021-custom-detector-selfservice/spec.md`
- **작성일**: 2026-12-18 · **기준 커밋**: `9cbfe52`

## Summary

`src/server/detectors.py` 에 탐지기 CRUD · 시험 · 승인 API 를 만들고, 저장소는 `config/taxonomies/custom.yaml`(기존 단층 YAML 로더 형식 + DEFAULT_GRADE · KEYWORDS) 과 결과 DB 의 `detectors` · `detector_history` 표로 한다. 시험은 초안 노드를 넣은 **임시 Taxonomy 객체**로 기존 `TaxonomyClassifier` 를 돌려 운영 상태를 건드리지 않는다. 승인 때 파일을 쓰고 `_load_taxonomies` 를 다시 호출하며 `/policy/reload` 에도 택소노미 다시 읽기를 더한다. 백로그 5~7 MD 유지(관리 화면 제외, reload 보강 포함).

## Technical Context

- **언어 · 버전**: Python 3.12 (`.venv`), FastAPI · pydantic 2 (기존)
- **의존성**: 새 의존성 없음 (PyYAML 기존)
- **저장소**: `config/taxonomies/custom.yaml`(정책 파일, 지문 대상), SQLite `data/moai_decide_results.db` 에 `detectors` · `detector_history`
- **테스트**: pytest + TestClient, VLM 호출은 기존 `test_taxonomy.py` 방식의 가짜 post_func
- **대상 환경**: 기존 분류 서버(9100)
- **성능 목표**: 시험 = 문서 수 × 기존 택소노미 판정 시간(VLM 1~2회/단계)
- **제약**: 운영 분류체계는 승인 전까지 불변, 등급 반영은 설정으로만, logits 판정 유지

## Constitution Check

| 원칙 | 이 기능 | 결과 |
|---|---|---|
| settings.yaml 설정 주도 | `DETECTORS: {ENABLED, FILE, TEST_MIN_PROB, CONFUSED_MARGIN, NEGATIVE_MAX_PROB, APPLY_GRADE: false}`, `TAXONOMY.SETS.custom` 자동 등록 | ✅ |
| cso_policy.yaml | 바꾸지 않음 (C/S/O 판정 규칙 불변) | ✅ |
| security.py 검사 | `validate_source_path`(예시 · 음성 경로), `is_api_key_valid`(관리 API) 재사용 | ✅ |
| logits 확률 유지 | 시험 · 판정 모두 기존 택소노미 logits 다지선다 | ✅ |
| 정책 버전(MD-006) | custom.yaml 을 `taxonomy:custom` 구성 요소로 등록 → 승인 · 끄기마다 버전 변경 | ✅ |
| [bong][날짜] 주석 | 바뀌는 줄마다 `# [bong][2026-12-xx] MD-021 …` | ✅ |

## Project Structure

```
moai_decide/
├── config/
│   ├── settings.yaml                 # (수정) DETECTORS 섹션
│   └── taxonomies/custom.yaml        # (신규, API 가 씀) NAME · QUESTION · NODES
├── src/policy/taxonomy_loader.py     # (수정) 단층 YAML 의 DEFAULT_GRADE · KEYWORDS 읽기(없으면 무시), 메모리 노드 추가로 임시 Taxonomy 만들기
├── src/server/
│   ├── detectors.py                  # (신규) DetectorStore · build_test_taxonomy · run_detector_test · approve/disable
│   ├── schemas.py                    # (수정) DetectorCreate · DetectorTestRequest/Response · DetectorItem
│   ├── result_store.py               # (수정) detectors · detector_history 표
│   └── app.py                        # (수정) 라우트 등록, /policy/reload 에 택소노미 다시 읽기, APPLY_GRADE 합치기
├── tests/
│   ├── test_detectors.py             # (신규)
│   └── samples/detectors/            # (신규) 원문 없는 시험 문서 3건
└── ../doc/사용자정의탐지기_사용설명서_2026MMDD.md   # (신규)
```

## Phase 0 — Research (결정 · 근거 · 대안)

1. **저장 형식 = 기존 단층 YAML + 확장 필드** — 근거: `load_yaml()` 이 이미 NAME · QUESTION · NODES 를 읽음, 사람이 열어 볼 수 있음. 대안: DB 만(정책 지문 · 사람 검토 어려움), 엠파워 JSON(계층 · dc_id 체계가 고객 시스템 것).
2. **시험 = 임시 Taxonomy** — 운영 custom 노드 + 초안 노드로 메모리 Taxonomy 를 만들어 `TaxonomyClassifier` 에 넣고 양성 · 음성 문서 글(기존 추출기)로 판정. 근거: 운영 상태 무변경(FR-003). 대안: 파일에 draft 로 쓰고 필터(동시성 · 지문 혼란).
3. **경고 규칙** — LOW_POSITIVE: 양성 확률 < `TEST_MIN_PROB`(기본 = TAXONOMY.MIN_PROB 0.35) 또는 1위 아님 / NEGATIVE_HIT: 음성 문서가 이 노드를 1위로 · 확률 ≥ `NEGATIVE_MAX_PROB` / CONFUSED: 양성 문서에서 2위 노드와 확률 차 < `CONFUSED_MARGIN` / OVER_LIMIT: 노드 수가 MAX_CHOICES 초과. 근거: Nightfall · Netskope 의 사전 시험 · 성능 경고 개념을 기존 확률로 표현.
4. **반영 = 파일 쓰기 + `_load_taxonomies` 재호출** — 실패 시 이전 객체 유지. `/policy/reload` 도 택소노미를 다시 읽게 보강(지금은 안 함).
5. **등급 반영 = 설정(APPLY_GRADE, 기본 false)** — MD-005 와 같은 max 상향 규칙, 하향 없음. 근거: 정책 결정이 필요(clarification 1).

## Phase 1 — Design

### data-model

`detectors(id TEXT PK, name TEXT UNIQUE, description TEXT, keywords JSON, sample_path TEXT, sample_sha256 TEXT, default_grade TEXT, status TEXT, last_test JSON, created_at, approved_at)`
`detector_history(id INTEGER PK, detector_id, action, at, by, file_sha_before, file_sha_after, policy_version)`

custom.yaml:
```yaml
NAME: custom
QUESTION: "이 문서는 다음 중 어떤 문서유형에 해당합니까?"
NODES:
  - ID: det_001
    TITLE: 무기체계 시험평가 보고서
    DESCRIPTION: "무기체계의 개발 · 운용 시험평가 결과를 적은 보고서 (키워드: 시험평가, 운용시험)"
    DEFAULT_GRADE: S
    KEYWORDS: [시험평가, 운용시험]
```

### API 계약

```
POST   /detectors                     DetectorCreate → DetectorItem(status=draft)
GET    /detectors                     → [DetectorItem]
GET    /detectors/{id}                → DetectorItem + last_test + history
POST   /detectors/{id}/test           {"negative_paths":[...], "extra_positive_paths":[...]} → DetectorTestResponse
POST   /detectors/{id}/approve?force= → {"status":"active","policy_version":"…"}  (경고 있으면 force 없이는 409)
POST   /detectors/{id}/disable        → {"status":"disabled","policy_version":"…"}
```
- 모두 API 키 필요(기존 `is_api_key_valid`).
- 판정: 요청 `options.taxonomy = "custom"` 이면 기존 `taxonomy_result` 에 결과. `APPLY_GRADE` 면 `final_grade = max(content, default_grade)` · `review_reasons += ["detector_raise"]`.

### quickstart (검증 절차)

1. `pytest tests/test_detectors.py` (가짜 VLM).
2. 실서버: 시험 문서 3건으로 등록 → 시험 → 승인 → `GET /taxonomies/custom` → `/classify` 에 `options.taxonomy="custom"` → `taxonomy_result.dc_id`.
3. 끄기 → 다시 분류 → 미탐지, `/policy/version` 변화 확인.

## Complexity Tracking

| 항목 | 왜 필요한가 | 더 단순한 대안을 안 쓴 이유 |
|---|---|---|
| 임시 Taxonomy 로 시험 | 운영 무변경 사전 시험 | 파일에 draft 를 쓰면 지문 · 동시성 혼란 |
| 파일 지문 대조(덮어쓰기 방지) | 사람이 손으로 고친 내용 보호 | 무조건 덮어쓰기는 정책 사고 위험 |

## 위험과 대책

- **예시 1건으로는 설명이 과적합/과소** → 시험 경고 + `extra_positive_paths` 로 추가 양성 허용, 설명서에 "음성 예시 2건 이상" 권장.
- **VLM 판정 시간** → 시험 응답에 문서별 시간 표시, 비동기화는 2단계.
- **9개 한도** → OVER_LIMIT 경고와 409, 2단 묶음은 2단계(clarification 2).
- **등급 반영이 기존 판정과 충돌** → 기본 끔, 켜도 상향만 + 검토 사유.
