# Feature Specification: 공공 · 방산 문서유형 기본 팩 (doc_type 판별)

- **Feature ID**: MD-023 · **폴더**: `specs/MD-023-doc-type-pack/`
- **작성일**: 2026-12-21 · **상태**: Draft v2 (2026-12-21 확인 질문에 추천안대로 답함 — v1: [spec.md](spec.md))
- **기준 커밋**: cli_decide `4f19c00` (맥북 로컬, 2026-12-21 확인. 처음 작성은 GitHub master `ac43332` 기준이며 인용한 코드 위치는 같음)
- **백로그 ID**: MD-023
- **입력(백로그 원문 요약)**: 등급과 별도로 문서 양식 유형(기안문 · 회의록 · 계약서 · 입찰 제안/평가 · 인사기록 · 감사 결과 · 보도자료 · 도면 · 시방서 · 시험평가 보고서 등)을 판별해 결과에 doc_type과 확률로 낸다. 유형별 기본 등급은 힌트로만 쓰고 최종 등급은 내용 판정을 따른다. 근거: Netskope One DLP(사전 정의 문서 분류기 15종 · 이미지 11종을 DLP 정책 조건으로), Egnyte(계약 · 송장 · 이력서 · AEC 문서유형 자동 판별), Nightfall(기본 22종). 국내 C/S/O 제품의 문서유형 기본 팩 사례는 미확인. 기대 효과: DLP · 문서중앙화가 '유형 + 등급' 조건으로 정책 설정, 등급 근거 구체화, 자동 폴더 분류 활용. 구현 방안: `config/taxonomies/doc_types_public.yaml`, MD-004 taxonomy_classifier 재사용, CAD는 '도면' 고정, 이미지는 MD-022와 통합. 선행: MD-004, 유형당 10건 이상 검증 표본.
- **검토 반영(2026-12-21)**: 조건부 권장, 5~7MD.
  - `taxonomy_classifier.py` 를 재사용하지만 한 단계 보기 상한이 10개다(`TAXONOMY.MAX_CHOICES: 10`, 넘으면 분류체계를 거부 — `taxonomy_loader._check_choice_limit`). 백로그의 "30 이내라 후보 축소 불필요"는 단층으로는 성립하지 않는다 → **상위 묶음(행정 · 계약 · 인사 · 기술 · 대외 등) 2단 구조**로 만들고, 지금 단층만 읽는 `load_yaml` 에 부모 칸(PARENT)을 더한다.
  - 택소노미 PoC는 최상위 적중 63~77%(목표 90%)로 운영 판정에 채택하지 않았고, 가장 큰 개선 수단은 노드 설명 보강이었다(specs/MD-004-taxonomy-classify-poc/택소노미PoC_평가보고서_20261216.md 1절 · 6절). → **유형별 검증 표본으로 정확도를 재고, 목표에 닿기 전까지는 `doc_type` 을 '참고' 상태로만 낸다.** DLP 파트너에 정책 조건으로 권할지는 측정 뒤 결정.
  - 보기 순서 섞기는 이득이 없었다(같은 보고서) → 문서유형 판정은 섞기 끔(단계당 1회)으로 시간을 줄인다.
  - 이미지(MD-022) 통합은 MD-022 GPU 단계가 끝난 뒤 2단계. CAD 는 '도면' 고정.

## User Scenarios & Testing

### User Story 1 — 분류 결과에 문서유형 내기 (Priority: P1)
운영자가 문서유형 판별을 켜면, 문서 분류 응답에 `doc_type`(유형 ID · 이름 · 상위 묶음 · 확률 · 상태)이 붙는다. 등급 · 확률은 바뀌지 않는다.

**Why this priority**: DLP · 문서중앙화가 '유형 + 등급'으로 정책을 세우는 출발점이며, 기존 택소노미 엔진을 그대로 쓴다.

**Independent Test**: 유형당 10건(30종 중 1단계 대상 유형) 검증 표본으로 top-1 · 상위 묶음 적중 · 문서당 시간을 재고, 기능 켬 · 끔에서 `label` · `probabilities` 가 같음을 확인한다.

**Acceptance Scenarios** (확률 값은 설명하지 않음):
1. **Given** 기능 켬, **When** `입찰평가표.hwp` 를 분류, **Then** `{"grade": "S", "doc_type": {"id": "bid_evaluation", "name": "입찰 평가표", "group": "계약 · 조달", "prob": …, "status": "ok"}}`.
2. **Given** 1위 확률이 문턱 미만, **When** 분류, **Then** `doc_type.status: "unassigned"` 와 2위 후보만 남기고 유형을 단정하지 않는다.
3. **Given** CAD 파일, **When** 분류, **Then** 모델 호출 없이 `doc_type.id: "drawing"`, `source: "cad_fixed"`.
4. **Given** 측정 정확도가 목표 미만으로 설정(`DOC_TYPE.RELIABILITY: "reference"`), **When** 분류, **Then** `doc_type.reliability: "reference"`(참고용)가 함께 나간다.

### User Story 2 — 유형별 등급 힌트를 근거에 쓰기 (Priority: P2)
유형 노드에 기본 등급 힌트(예: 인사기록 → S)가 있으면, 응답에 `doc_type.grade_hint` 를 내고, 내용 판정 등급과 다르면 `rationale` 에 "유형 힌트 S · 내용 판정 O — 담당자 확인 권장"을 남긴다. **최종 등급은 바꾸지 않는다.**

**Why this priority**: 등급 근거를 구체화하지만, 유형 판정 정확도가 확인되기 전에는 등급에 영향을 주면 안 된다.

**Independent Test**: 힌트 S 유형 문서 중 내용 판정 O 인 것 → `label` 은 O 그대로, 근거 문장 · `review_reason` 후보 표시.

**Acceptance Scenarios**:
1. **Given** 유형 `personnel_record`(힌트 S), 내용 판정 O, **When** 분류, **Then** 최종 O, `doc_type.grade_hint: "S"`, `doc_type.hint_conflict: true`.
2. **Given** 트리아지(MD-003) 켬 · `DOC_TYPE.HINT_TO_REVIEW: true`, **When** 힌트 충돌, **Then** `review_status` 가 '검토 필요'로(사유 `doc_type_hint_conflict`). 기본은 false.

### User Story 3 — 유형 팩 조회 · 고객 확장 (Priority: P3)
`GET /taxonomies` 에 문서유형 팩이 보이고, 고객은 같은 형식 파일로 유형을 더하거나 끌 수 있다(정책 지문에 포함).

**Why this priority**: 납품 맞춤화. P1 이 먼저다.

**Independent Test**: 고객 파일로 유형 하나 추가 → reload → 그 유형이 보기에 나오고 `/policy/version` 지문이 바뀜.

### Edge Cases
- 글이 거의 없는 문서(스캔 이미지 PDF) → 유형 판정을 하지 않고 `status: "skipped"`(글 부족).
- 한 파일에 여러 유형(공문 + 붙임 계약서) → 1단계는 앞부분 기준 하나만, 2위 후보를 남긴다.
- 컨테이너(압축 · 메일) → 하위 항목마다 따로, 컨테이너 자체는 유형 없음.
- 택소노미 요청(`options.taxonomy`)과 함께 오면 두 판정이 각각 돈다(VLM 호출이 늘어남 → 시간 기록).
- VLM 서버 오류 → `doc_type.status: "error"`, 등급 판정은 그대로 성공.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 문서유형 팩(2단: 상위 묶음 → 유형)을 설정 파일로 읽어야 하며, 기능 기본값은 꺼짐이어야 한다.
- **FR-002**: 택소노미 YAML 형식은 부모 칸을 받아 2단 이상 구조를 읽을 수 있어야 하며, 기존 단층 파일은 그대로 읽혀야 한다.
- **FR-003**: 시스템은 문서 분류 응답에 `doc_type`(id · name · group · prob · second · status · source · reliability)을 넣어야 한다.
- **FR-004**: 문서유형 판정은 C/S/O 등급 · 확률 · 최종 등급을 바꾸지 않아야 한다(힌트는 근거와 검토 표시만).
- **FR-005**: CAD 는 모델 호출 없이 '도면'으로 정해야 한다.
- **FR-006**: 1위 확률이 문턱 미만이면 유형을 단정하지 않아야 한다.
- **FR-007**: 시스템은 운영자가 정한 신뢰 표시(`reference` | `production`)를 응답에 함께 내야 한다.
- **FR-008**: 문서유형 팩 파일은 정책 지문(MD-006) 구성 요소여야 한다.
- **FR-009**: 문서유형 판정 실패는 등급 판정 성공에 영향을 주지 않아야 한다.

### Key Entities
- **문서유형 팩**: 이름 · 판 · 상위 묶음 노드 · 유형 노드(ID · 이름 · 설명 · 예시 표현 · 등급 힌트).
- **문서유형 판정**: 유형 · 묶음 · 확률 · 2위 · 상태 · 출처(vlm | cad_fixed) · 신뢰 표시 · 힌트 충돌.

## Success Criteria
- **SC-001**: 검증 표본(유형당 10건 이상)에서 상위 묶음 적중률과 유형 top-1 을 재어 보고서에 남긴다. **운영(`production`) 전환 기준: 상위 묶음 적중 90% 이상 · 유형 top-1 80% 이상**(둘 다 넘으면 사용자 확인 후 전환, 못 넘으면 `reference` 유지).
- **SC-002**: 기능 켬 · 끔에서 `label` · `probabilities` · 최종 등급이 같다(시험).
- **SC-003**: 문서유형 판정 추가 시간을 문서당 측정해 보고(섞기 끔 기준). 택소노미 PoC의 문서당 1.2초(섞기 2회 평균)보다 짧아야 한다.
- **SC-004**: 기존 단층 택소노미 · 탐지기(custom.yaml) 시험이 모두 통과한다(FR-002 회귀 없음).

## Assumptions
- 1단계 유형 목록은 공공 행정 유형(기안문 · 회의록 · 계약서 · 입찰 제안/평가 · 인사기록 · 감사 결과 · 보도자료 등) + 시험평가 보고서, 상위 묶음 10개 이하 · 묶음당 10개 이하. 도면은 CAD 고정, 시방서 등 다른 방산 유형은 2단계.
- 판정 입력은 택소노미와 같은 본문 앞부분(`TAXONOMY.MAX_TEXT_CHARS`, 1500자).
- 검증 표본은 공개 공공 문서 · 합성 문서로 만들고, 합성 비율을 보고서에 적는다.

## Clarifications (2026-12-21 확정)

- `production` 전환 기준: 검증 표본에서 **상위 묶음 적중 90% 이상 · 유형 top-1 80% 이상**. 둘 다 넘으면 사용자 확인 후 `RELIABILITY: production` 으로 바꾼다. 못 넘으면 `reference` 유지. (질문 1, 추천안)
- 1단계 유형 범위: **공공 행정 유형 + 시험평가 보고서**. 도면은 CAD 고정(`drawing`), 시방서 등 다른 방산 유형은 2단계. (질문 2, 추천안)

남은 [NEEDS CLARIFICATION]: 없음
