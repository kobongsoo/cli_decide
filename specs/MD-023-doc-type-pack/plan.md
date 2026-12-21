# Implementation Plan: MD-023 공공 · 방산 문서유형 기본 팩 (doc_type 판별)

- **기준 커밋**: cli_decide `4f19c00` · **작성일**: 2026-12-21 · **백로그 ID**: MD-023 · **스펙**: `spec.md`

## Summary
① `taxonomy_loader.load_yaml` 이 노드의 `PARENT` 칸을 읽어 2단 구조를 만들게 넓힌다(기존 단층 · 탐지기 파일 동작 동일). ② 2단 문서유형 팩 `config/taxonomies/doc_types_public.yaml`(상위 묶음 ≤10, 묶음당 유형 ≤10, 노드 설명 · 등급 힌트)을 만든다. ③ 새 `DOC_TYPE` 설정이 켜지면 문서 분류마다 **기존 `TaxonomyClassifier` 를 이 팩으로 한 번 더** 돌려 응답 `doc_type` 에 넣는다(섞기 끔). ④ 등급 힌트는 근거 · 검토 표시만. 공수: US1 3.5MD(팩 작성 · 측정 포함), US2 1MD, US3 0.5MD → **5~7MD**(표본 수집 별도).

## Technical Context
- **언어 · 버전**: Python 3.12, FastAPI · Pydantic v2, PyYAML (새 패키지 없음)
- **재사용**:
  - `src/policy/taxonomy_loader.py` — `TaxonomyNode`(dc_id · parent · default_grade · keywords · description), `load_yaml`(지금 단층만: `parent=None` 고정), `_check_choice_limit`(단계별 10개 상한)
  - `src/policy/taxonomy_describe.py` · app `prepare_taxonomy` — 노드 설명 · 별칭
  - `src/classifier/taxonomy_classifier.py` — 단계별 첫 토큰 logits 판정, `PERMUTATIONS_BY_LEVEL`, `MIN_PROB` · `STOP_PROB` · `SECOND_MIN_PROB`
  - `src/server/app.py` — `_run_taxonomy(request, text)` 가 `options.taxonomy` 하나만 돌림 → 문서유형은 **별도 함수 `_run_doc_type(text, file_kind)`** 로 같은 분류기 사전(`_g_taxonomy_classifiers`)을 씀. 응답 조립 지점(892 · 1123행 부근 `taxonomy_result=` 옆)에 `doc_type=`
  - `src/server/triage.py`(MD-003) — 검토 사유 추가(US2, 기본 끔)
  - 정책 지문: TAXONOMY.SETS 에 등록되면 `taxonomy:<이름>` 으로 이미 지문 등록됨 → 문서유형 팩을 SETS 에 넣으면 FR-008 자동 충족(확인 필요)
- **테스트**: pytest — `tests/test_taxonomy.py`(PARENT 확장 · 회귀), `tests/test_doc_type.py`(새, VLM 가짜 logprobs), `tests/test_detectors.py` 회귀
- **측정**: `tests/samples/doc_types/`(유형당 10건+), 평가 스크립트 `tools/eval_doc_type.py`

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml · 정책 파일 설정 주도 | ✅ 새 `DOC_TYPE` 절(ENABLED=false · TAXONOMY · PERMUTATIONS · MIN_PROB · RELIABILITY · HINT_TO_REVIEW=false), 유형 정의는 YAML |
| security.py 검사 | ✅ 요청에서 팩 이름을 받지 않음(설정으로만 지정) |
| logits 확률 유지 | ✅ C/S/O 판정과 별도 VLM 호출, 등급 · 확률 무변경(SC-002). 유형 판정도 첫 토큰 logits 확률을 그대로 냄 |
| 정책 지문(MD-006) | ✅ `taxonomy:doc_types_public` 구성 요소 |
| 내용 판정 우선 | ✅ 등급 힌트는 최종 등급에 반영하지 않음(FR-004) |
| `[bong][날짜]` 주석 | ✅ `# [bong][2026-12-21] MD-023 …` |

## Project Structure
```
moai_decide/
├── config/
│   ├── settings.yaml                         # DOC_TYPE 절, TAXONOMY.SETS 에 doc_types_public 예시
│   └── taxonomies/doc_types_public.yaml      # 새: 2단 문서유형 팩 (PARENT · DESCRIPTION · DEFAULT_GRADE 힌트)
├── src/policy/taxonomy_loader.py             # load_yaml: PARENT 읽기, 순환 · 없는 부모 검사(_find_cycle 재사용)
├── src/server/
│   ├── app.py                                # _run_doc_type, 응답 doc_type, CAD 고정
│   ├── schemas.py                            # ClassifyResult.doc_type
│   └── triage.py                             # (US2) doc_type_hint_conflict 사유
├── tools/eval_doc_type.py                    # 새: 표본 폴더 → top-1 · 묶음 적중 · 시간 · 혼동표
└── tests/
    ├── test_taxonomy.py                      # PARENT 확장 · 단층 회귀
    ├── test_doc_type.py                      # 새
    └── samples/doc_types/<유형ID>/*.{hwp,hwpx,docx,pdf}
../doc/문서유형판별_평가보고서_2026MMDD.md · ../doc/문서유형판별_사용설명서_2026MMDD.md
```

## Phase 0: Research
1. **유형 목록 · 묶음 설계**: 백로그 유형 + 행정 업무관리 서식 · 조달 서식을 참고해 묶음 ≤10 · 묶음당 ≤10. 노드 설명은 "무엇이 들어 있으면 이 유형인가"로 쓴다(PoC 결론: 설명 보강이 가장 큰 개선 수단).
2. **검증 표본**: 유형당 10건 이상, 공개 공공 문서 우선 · 부족분 합성(합성 비율 기록). 유형 경계가 흐린 쌍(기안문 ↔ 보고서, 입찰 제안 ↔ 계약서)을 따로 모은다.
3. **SETS 등록 시 지문 자동 등록 여부** 확인 → 아니면 `register_file` 직접.
4. **시간**: 섞기 끔(단계당 1회) 2단계 = VLM 2회. PoC 0.75초(섞기 끔, 단층 기준)를 참고값으로 실측.

## Phase 1: Design

### data-model — `config/taxonomies/doc_types_public.yaml`
```yaml
# [bong][2026-12-21] MD-023 공공 · 방산 문서유형 기본 팩 (2단: 묶음 → 유형). 등급 힌트는 근거용, 최종 등급에 쓰지 않음
NAME: doc_types_public
VERSION: "2026.12-draft"
QUESTION: "이 문서의 양식 유형은 무엇인가?"
NODES:
  - {ID: grp_contract, TITLE: "계약 · 조달", DESCRIPTION: "…"}
  - {ID: bid_evaluation, PARENT: grp_contract, TITLE: "입찰 평가표", DESCRIPTION: "평가 항목 · 배점 · 업체별 점수가 표로 …", DEFAULT_GRADE: S}
  - {ID: grp_personnel, TITLE: "인사"}
  - {ID: personnel_record, PARENT: grp_personnel, TITLE: "인사기록", DEFAULT_GRADE: S}
```
- 단층 파일(PARENT 없음)은 지금과 같은 결과(FR-002).
- `DEFAULT_GRADE` 는 문서유형 팩에서는 **힌트**로만 읽힌다(탐지기 custom.yaml 의 상향 규칙과 구분: 팩 머리 `HINT_ONLY: true`).

### settings.yaml
```yaml
# [bong][2026-12-21] MD-023 문서유형 판별 (응답 doc_type, 등급은 바꾸지 않음)
DOC_TYPE:
  ENABLED: false
  TAXONOMY: "doc_types_public"        # TAXONOMY.SETS 의 이름
  PERMUTATIONS_BY_LEVEL: [1, 1]       # 섞기 끔 (택소노미 PoC: 섞기 이득 없음)
  MIN_PROB: 0.35                      # 묶음 1위 확률 문턱 (미만이면 unassigned) — 측정 뒤 조정
  RELIABILITY: "reference"            # reference | production (측정 뒤 사용자 결정)
  HINT_TO_REVIEW: false               # true 면 힌트 충돌을 트리아지 검토 사유로
  CAD_TYPE_ID: "drawing"
```

### API · 계약
- 응답 `doc_type`: `{taxonomy, id, name, group, path_text, prob, second: [{id, prob}], status: ok|unassigned|skipped|error, source: vlm|cad_fixed, reliability, grade_hint?, hint_conflict?}` | null(꺼짐)
- `GET /taxonomies` 에 팩 표시(기존 엔드포인트)

### quickstart 검증 절차
1. settings `DOC_TYPE.ENABLED: true`, `TAXONOMY.SETS.doc_types_public: config/taxonomies/doc_types_public.yaml`
2. 서버 재시작 → `GET /taxonomies` 에 doc_types_public(노드 수 · 경고 없음)
3. 입찰 평가표 표본 분류 → `doc_type.id == "bid_evaluation"`, `label` 은 끔과 같음
4. DWG 하나 분류 → `doc_type.source == "cad_fixed"`
5. `python tools/eval_doc_type.py tests/samples/doc_types` → 적중률 · 혼동표 · 문서당 시간

## Complexity Tracking
| 더한 복잡도 | 이유 | 버린 더 단순한 안 |
|---|---|---|
| YAML 에 PARENT | 30종 단층은 MAX_CHOICES 10 에 걸려 거부됨 | 단층 30종 → 로드 실패 / 후보 축소(임베딩) → Phase 5 미구현 |
| 신뢰 표시(reference) | PoC 정확도가 목표 미달이라 파트너가 정책 조건으로 오용하지 않게 | 그냥 내보냄 → 오분류가 DLP 차단으로 이어짐 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 유형 정확도가 택소노미 PoC 수준(63~77%)에 머묾 | 설명 보강 → 재측정 반복, 목표 미달이면 reference 유지 · 힌트 기능만 사용 |
| VLM 호출 증가로 처리량 감소 | 기본 끔, 섞기 끔, 시간 측정(SC-003), 배치에서는 옵션으로 끌 수 있게 |
| PARENT 확장이 탐지기(MD-021) 파일을 깨뜨림 | 기존 test_detectors · test_taxonomy 전부 통과를 관문으로 |
| 등급 힌트가 등급 상향 규칙(탐지기)과 섞임 | `HINT_ONLY` 표시와 별도 경로, 시험으로 최종 등급 불변 확인 |
