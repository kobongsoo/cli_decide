# Implementation Plan: MD-016 기관별 비공개 세부기준 오버레이

- **기준 커밋**: cli_decide `7fe02d4` · **작성일**: 2026-12-17 · **스펙**: `spec.md`

## Summary
기관별 세부기준 YAML(`config/agency_criteria/{기관}.yaml`)을 시작 시 읽어 `PolicyRegistry`에 `agency_criteria:<기관>` 구성 요소로 등록한다(MD-006 방식).
- **US1(MVP)**: C·S 판정 뒤 `ItemEstimator.estimate()`가 고른 호 안에서 기관 세부항목을 VLM 숫자 첫 토큰 logits로 한 번 더 고른다(`estimate_criteria()`). `Rationale`에 `criteria_id`·`criteria_name`·`criteria_prob`을 채운다. C/S/O 판정 경로(`run_cso_logits`)는 건드리지 않는다.
- **US2**: `INJECT_CSO=true`일 때만 `build_cso_messages()`의 보기 설명에 기관 요약을 덧붙인다. 평가셋 켬/끔 비교 뒤에 켠다.
- **US3**: 요청 `options.agency`, `GET /policy/agency-criteria`, `POST /policy/reload` 확장을 추가한다.
- 공수: US1 2.5MD, US2 1MD(측정 포함), US3 1MD → **4~5MD**.

## Technical Context
- **언어·버전**: Python 3.12 (moai_decide 서버 전용 `.venv`, 2026-12-17 3.9 에서 옮김), FastAPI·Pydantic v2, PyYAML
- **의존성**: 새 패키지 없음. VLM 서버(settings `MODELS` VLM, 8085)와 `src/classifier/logits.py`의 `label_variants`·`score` 재사용
- **저장소**: SQLite `data/moai_decide_results.db`(`result_store.py`, `_add_missing_columns` 자동 마이그레이션)
- **테스트**: pytest — `moai_decide/tests/test_agency_criteria.py`(새 파일, VLM은 가짜 응답), 기존 `test_item_estimate.py`·`test_policy_version.py` 회귀
- **대상 환경**: macOS(mlx) 개발, 고객사 리눅스 설치형
- **성능 목표**: 세부항목 매칭 추가 지연 p95 ≤ 3초(VLM 1회, 글은 `ITEM_ESTIMATE.MAX_TEXT_CHARS` 재사용)
- **제약**: 본 판정 logits 확률 불변(US1), 기관 이름은 적재 목록과만 대조(경로 구성 금지), 세부기준은 등급을 낮추지 않음

## Constitution Check
| 원칙 | 정합 여부 |
|---|---|
| settings.yaml·cso_policy.yaml 설정 주도 | ✅ 새 `AGENCY_CRITERIA` 절(ENABLED·DIR·DEFAULT·INJECT_ITEM·INJECT_CSO·MIN_PROB·MAX_CHOICES·CSO_MAX_CHARS), 기본 `ENABLED: false`. 기준 내용은 코드가 아닌 YAML |
| security.py 검사 | ✅ 요청 `agency`는 적재 목록 키와 정확히 일치할 때만 사용(400 `UNKNOWN_AGENCY`). 파일은 시작·reload 때 `DIR` 아래 `*.yaml`만 읽고 심볼릭 링크·하위 폴더는 무시 |
| logits 확률 유지 | ✅ US1은 별도 VLM 호출이며 C/S/O 확률 무변경(SC-002 시험). US2 주입은 기본 끔 + 측정 조건(SC-004) |
| 정책 지문(MD-006) | ✅ `register_file(name=f"agency_criteria:{key}")`, 적용 결과에만 `components_for([...])`로 포함, `_unregistered_policy_files()` 경고 대상에서 빠지도록 등록 |
| [bong][날짜] 주석 관례 | ✅ 모든 수정 지점에 `# [bong][2026-12-xx] MD-016 …` |

## Project Structure
```
moai_decide/
├── config/
│   ├── settings.yaml                       # 수정: AGENCY_CRITERIA 절 추가
│   └── agency_criteria/
│       ├── README.md                       # 새: 스키마 설명
│       └── seoul.yaml                      # 새: 서울시 공개 세부기준 샘플
├── src/
│   ├── policy/
│   │   ├── agency_criteria.py              # 새: 로드·검증·AgencyCriteria/CriteriaItem, cso_summary()
│   │   └── policy_loader.py                # (변경 최소) GRADE_ITEMS 참조만, CsoPolicy 그대로
│   ├── classifier/
│   │   ├── item_estimator.py               # 수정: build_options(agency=) 보기 설명 보강, estimate_criteria() 추가
│   │   └── llm_classifier.py               # 수정(US2): build_cso_messages(…, agency_summary=None)
│   └── server/
│       ├── schemas.py                      # 수정: ClassifyOptions.agency, Rationale.criteria_id/criteria_name/criteria_prob/agency
│       ├── app.py                          # 수정: startup 적재·등록, 분류 경로 연결, GET /policy/agency-criteria, reload 확장
│       ├── triage.py                       # 수정: review_reason agency_criteria_mismatch
│       └── result_store.py                 # 수정: agency·criteria_id 컬럼(자동 추가), statistics 집계
└── tests/
    └── test_agency_criteria.py             # 새
```

## Phase 0: Research
| 결정 | 근거 | 대안 |
|---|---|---|
| 1. 세부기준은 **세부 호수 추정 뒤 2단 판정**으로 붙인다 | 호(1~8) → 세부항목은 이미 있는 2단 패턴(`ItemEstimator`, taxonomy 단계 판정)과 같다. 보기 수가 작아 숫자 첫 토큰 logits가 안정적 | 처음부터 '호-세부' 전체 보기(수십 개) 한 번에 → 보기 상한 10 초과, 위치 편향 |
| 2. 본 판정(C/S/O) 주입은 기본 끔 | LoRA 어댑터가 고정 보기 문구로 학습되어 문구 변경 시 확률 분포가 이동할 수 있음 | 처음부터 주입 → 오분류 원인 추적 불가 |
| 3. 기관 선택 = 설정 `DEFAULT` + 요청 `options.agency`(적재 목록 키만) | 설치형은 단일 기관이 일반적, 컨설팅용 다기관 대비 | 요청에서 파일 경로 받기 → 경로 조작 위험 |
| 4. 세부항목 기본 등급은 검토 신호만 | 등급 결정 규칙을 늘리면 MD-005·MD-003과 상호작용이 복잡 | max 규칙 상향(→ Clarification 2) |
| 5. 세부항목 보기 ID는 `1`~`9` 숫자로 다시 매긴다(원 ID는 표에 보관) | 숫자 첫 토큰 판정(`label_variants(number)`)을 그대로 씀. '해당 없음'은 `0` | 원 ID(`5-2`) 그대로 → 여러 토큰 |
| 6. 서울시 샘플은 사람이 옮겨 적고 출처·판을 파일 머리에 기록 | 자동 추출은 범위 밖, 감사 추적에 출처 필요 | PDF 자동 파싱 |

## Phase 1: Design

### data-model — `config/agency_criteria/seoul.yaml`
```yaml
AGENCY: seoul
NAME: "서울특별시"
SOURCE: "서울특별시 정보공개 비공개 대상 정보 세부기준"   # 원문 제목
SOURCE_VERSION: "YYYY-MM-DD"                                # [NEEDS CLARIFICATION 1]
ITEMS:
  "5":
    - ID: "5-1"
      NAME: "감사·감독·검사 관련 정보"
      DESCRIPTION: "…"
      EXAMPLES: ["…", "…"]
      DEFAULT_GRADE: "S"        # 선택
  "6":
    - ID: "6-1"
      NAME: "…"
```
검증: 키 `"1"`~`"8"`, ID 중복 없음, 호당 ≤ `MAX_CHOICES - 1`, `DEFAULT_GRADE ∈ {C,S,O}`.

### settings.yaml
```yaml
# [bong][2026-12-xx] MD-016 기관별 비공개 세부기준 오버레이
AGENCY_CRITERIA:
  ENABLED: false
  DIR: "config/agency_criteria"
  DEFAULT: "seoul"
  INJECT_ITEM: true       # 세부 호수 보기 설명에 세부항목 이름 덧붙임 + 세부항목 2단 판정
  INJECT_CSO: false       # US2 — 본 판정 보기에 요약 주입 (측정 후)
  MIN_PROB: 0.4           # 세부항목 1위 확률이 이 미만이면 criteria_id 비움
  MAX_CHOICES: 10         # '해당 없음' 포함 보기 상한
  CSO_MAX_CHARS: 600      # US2 요약 최대 글자 수
```

### API·계약
- `POST /classify` `options.agency: Optional[str]` — 없으면 `DEFAULT`, 목록에 없으면 400 `UNKNOWN_AGENCY`.
- 응답 `result.rationale`에 필드 추가: `agency`, `criteria_id`(`"seoul:5-2"`), `criteria_name`, `criteria_prob`, `criteria_status`(matched/none/skipped/error).
- `GET /policy/agency-criteria` → `{enabled, default, agencies:[{key,name,source,source_version,item_counts:{"5":3,…},fingerprint,error}]}`
- `POST /policy/reload` — 기존 업무 매핑 다시 읽기에 기관 기준 다시 읽기를 더함. 오류 시 이전 기준 유지·409.
- `ItemEstimator.estimate_criteria(grade, item, text, kind, agency) -> dict{status, criteria_id, name, prob, items, coverage, elapsed_sec}`.

### quickstart 검증 절차
1. `AGENCY_CRITERIA.ENABLED: true` 설정 후 서버를 재시작하고, 시작 로그 `*기관 세부기준 적재: seoul (세부항목 N개)`를 확인한다.
2. `GET /policy/version`의 components에 `agency_criteria:seoul`이 있는지 확인한다.
3. `tests/samples`의 S 문서로 `POST /classify`를 보내 `rationale.criteria_id`를 확인한다.
4. 같은 문서를 `ENABLED: false`로 다시 돌려 `probabilities`가 같은지 비교한다.
5. `pytest moai_decide/tests/test_agency_criteria.py -q`

## Complexity Tracking
| 추가 복잡도 | 이유 | 더 단순한 대안을 버린 이유 |
|---|---|---|
| VLM 호출 1회 추가(C·S 문서) | 세부항목을 확률과 함께 고르기 | 키워드 매칭 → 예시 문구와 다른 표현을 못 잡음, 확률 없음 |
| 요청별 기관 선택 | 다기관 처리 | Clarification 3에서 불필요하면 삭제 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 세부항목 정답률이 낮아 근거가 틀림 | `MIN_PROB` 문턱 + `criteria_status=none`, SC-001 미달 시 근거 표시를 '후보'로 낮춤 |
| US2 주입으로 확률 분포 이동·과잉 분류 | 기본 끔, SC-004 측정 통과 시만 켬, 결과 지문에 구성 요소 기록으로 재분류 가능 |
| 서울시 샘플 저작·판 불명 | 파일 머리에 출처·판 기록, 사용자 확인(Clarification 1) |
| 지연 증가 | 세부항목 없는 호·O 판정은 호출 생략, 타임아웃 시 skip |
| 다기관 경로 조작 | 적재 목록 키 대조만 허용(security 원칙) |
