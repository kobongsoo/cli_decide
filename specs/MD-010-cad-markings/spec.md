# Feature Specification: CAD 표시(마킹) 신호 구조화

- **Feature ID**: MD-010 · **폴더**: `specs/MD-010-cad-markings/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-010 "CAD 마킹 신호 분리 (레이어명·xref·블록 태그·수출통제 문구)"
  - 근거 1: Sentra는 레이어명, 표제란의 ECCN·ITAR, xref 경로를 민감 신호로 쓴다.
  - 근거 2: Fortra CAD Classifier는 그림과 메타데이터에 라벨을 붙인다.
- **검토 반영**: 범위를 3MD에서 **2MD**로 줄였다. 이미 있는 부분과 남은 부분은 다음과 같다.

| 구분 | 내용 |
|---|---|
| 이미 있음 | `cad_worker.extract_dxf_info()`가 레이어·블록 이름·custom_properties를 뽑는다. |
| 이미 있음 | STEP 보안분류를 뽑고(`describe_security_value`), 상용 원본은 `NATIVE_SECURITY_WORDS`로 검사한다. |
| 이미 있음 | CAD_RULES에 "표시 문구만으로 등급을 정하지 않는다" 규칙이 있다. |
| 이번 범위 | 흩어진 신호를 `markings` 구조로 모은다. |
| 이번 범위 | xref 경로를 추출한다. |
| 이번 범위 | 수출통제·보안 키워드 사전을 정책 파일로 옮긴다. |
| 이번 범위 | 근거에 "표시 신호"를 구분해서 적는다. |

- **검토 반영(2026-12-16, 2차)**: 세 가지를 더한다. 작업량 2MD → **2.5~3MD**.
  1. **표시는 있는데 등급을 올리지 않은 문서는 사람 검토로 보낸다.** "표시만으로 정하지 않는다" 규칙 때문에 표시가 가리키는 등급보다 낮게 판정된 문서는 **과소 분류 위험**이 가장 큰 경우다(템플릿에서 딸려 온 표시일 수도, 진짜 대외비일 수도). 사전의 키워드마다 가리키는 등급을 두고, 표시 등급 > 최종 등급이면 MD-003 검토 사유 `marking_not_supported`를 붙인다.
  2. **판정 글 맨 앞자리 순서와 몫을 정한다.** MD-009 US0의 `[표제란 영역 글]`과 이 스펙의 `[표시 신호]`가 둘 다 맨 앞을 원하고 같은 글자 수 상한(LIMITS 1500자) 안에 들어가야 한다. 순서 = `[표시 신호]` → `[표제란 영역 글]` → `[도면 글]`, 각 절의 상한을 두고 남은 몫은 다음 절로 넘긴다. 조립은 한 함수(`build_llm_text`)에서 한다.
  3. **부정 표현을 구분한다.** "대외비 아님", "보안 해제", "비밀 해제 2025", "NOT CLASSIFIED" 같은 글은 단어 경계로도 키워드에 걸린다. 키워드 앞뒤 가까운 곳의 부정어를 보고 `negated`로 따로 분류하며, 부정 표시는 상향 근거·검토 사유로 세지 않는다(MpowerClassify도 영문 약어 부분일치 오탐 `NDA ⊂ Standard`를 고친 적이 있다).

## User Scenarios & Testing

### User Story 1 — 표시 신호를 따로 모아 판정에 넣기 (Priority: P1)
CAD 추출 결과에 `markings`(layers_flagged, xrefs, attr_tags_flagged, keywords_found, negated, step_security, marking_grade)가 생긴다. VLM·LLM 입력에는 "표시 신호" 절이 따로 들어간다. 근거에도 표시 신호가 구분되어 적힌다.

**Why this priority**: 방산·수출통제 도면 탐지를 강화하고, "표시는 있으나 내용이 뒷받침하지 않음" 같은 판단을 설명할 수 있게 된다.

**Independent Test**: 레이어 "ITAR_CONTROLLED", 블록 속성 "SECURITY=대외비", xref "\\\\server\\defense\\..."를 넣은 DXF 3건으로 markings와 근거 문구를 확인한다.

**Acceptance Scenarios**:
1. **Given** 레이어 이름에 사전 키워드(ITAR)가 있는 DXF, **When** 분류하면, **Then** `markings.layers_flagged`에 그 레이어가 있고 근거 detail에 "표시 신호: 레이어 ITAR_CONTROLLED"가 있다.
2. **Given** 표시만 있고 형상·글이 일반 부품인 도면, **When** 분류하면, **Then** CAD_RULES대로 표시만으로 상향하지 않는다. 근거에는 "표시 신호 있으나 내용 근거 부족"이 남고, **표시 등급(예: 대외비 → C)이 최종 등급(O)보다 높으므로 MD-003 `needs_review`/`marking_not_supported`가 된다.**
3. **Given** 사전을 `cso_policy.yaml`의 `CAD_MARKING_KEYWORDS`에서 고치면, **When** 서버를 재시작하면, **Then** 새 키워드가 반영된다(MD-006 `cso_policy` 지문도 바뀜).
4. **Given** 표시 등급과 최종 등급이 같거나 최종이 더 높으면(예: 대외비 표시 + 내용 판정 C), **Then** 검토 사유를 붙이지 않는다.

### User Story 2 — 부정 표현 구분 (Priority: P1)
키워드 바로 앞뒤(같은 글 안, 기본 앞 6자·뒤 12자)에 부정어가 있으면 그 일치를 `negated`로 분류한다. 부정어는 정책 `CAD_MARKING_NEGATIONS`로 관리한다(초기: 아님, 아니, 해제, 해지, 공개 가능, 공개가능, 제외, 비해당, NOT, DECLASSIFIED, NON-, NO).

**Why this priority**: 부정 표시를 긍정으로 세면 공개 도면이 검토 목록을 채우거나(과잉) 판정 글에서 오해를 부른다.

**Acceptance Scenarios**:
1. **Given** 메모 "본 도면은 대외비 아님", **When** 분류하면, **Then** `markings.negated`에 들어가고 `keywords_found`·`marking_grade`에는 들어가지 않으며, 검토 사유도 붙지 않는다.
2. **Given** "비밀 해제 2025.01", **Then** negated.
3. **Given** "UNCLASSIFIED"(영문 한 단어), **Then** 단어 경계 때문에 CLASSIFIED와 일치하지 않는다(부정어 검사 없이도).
4. **Given** 같은 도면에 긍정 "대외비"(표제란)와 부정 "대외비 아님"(메모)이 함께 있으면, **Then** 긍정이 남고(marking_grade 계산), 근거에 "표시 신호 충돌: 긍정 1 · 부정 1"을 적는다.
5. **Given** `[표시 신호]` 절, **Then** 부정 표시는 "(부정) 대외비 아님 — 메모"처럼 표시를 달아 함께 보여 준다(VLM이 문맥을 알도록).

### Edge Cases
- 레이어 이름 "0", "Defpoints" 같은 기본 레이어는 무시한다.
- 키워드 부분 일치에 따른 오탐(예: "SECRETARY")을 막기 위해 단어 경계로 일치시킨다.
- 같은 표시가 템플릿에서 모든 도면에 딸려 오는 회사(예: 모든 레이어 이름에 회사 보안 접두사)는 검토 사유가 폭증한다 → 키워드마다 `review: false`로 검토 연동을 끌 수 있게 하고, statistics에서 `marking_not_supported` 건수를 따로 본다.
- xref 경로는 다른 서버의 파일을 가리킬 뿐 그 파일을 읽지는 않는다. 경로 글자 자체(예: `\\server\defense\`)만 사전과 대조한다.
- 판정 글 조립 시 `[표시 신호]`가 상한을 넘으면 등급 높은 표시부터 남기고 "…외 N건"으로 줄인다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 DXF·DWG에서 xref(외부 참조 블록 경로)를 추출해야 한다.
- **FR-002**: 시스템은 레이어명·블록 이름·블록 속성 태그와 값·custom_properties·STEP 보안분류·상용 원본 속성을 사전과 대조해 `markings`를 만들어야 한다.
- **FR-003**: 사전은 `cso_policy.yaml`의 `CAD_MARKING_KEYWORDS`(항목: word, grade(C|S), review(기본 true); 대소문자 무시, 단어 경계)로 관리하고, 워커의 하드코딩 목록은 기본값으로만 남겨야 한다.
- **FR-003a**: 시스템은 키워드 앞뒤 창(`CAD_MARKING_NEGATION_WINDOW`, 기본 앞 6·뒤 12자) 안에 `CAD_MARKING_NEGATIONS`의 부정어가 있으면 그 일치를 `negated`로 분류하고 marking_grade 계산에서 빼야 한다.
- **FR-003b**: 시스템은 긍정 일치의 최고 등급을 `marking_grade`(C|S|null)로 계산해야 한다.
- **FR-004**: 시스템은 `build_llm_text()`에서 판정 글을 **`[표시 신호]`(최대 10줄·300자) → `[표제란 영역 글]`(MD-009 US0, 최대 600자) → `[도면 글]`(나머지)** 순서로 조립해야 한다. 각 절은 상한까지만 쓰고 남은 몫은 다음 절로 넘기며, 전체는 LIMITS 글자 수 상한을 넘지 않는다. 상한 값은 `CAD.TEXT_BUDGET`(markings·titleblock)으로 설정한다.
- **FR-004a**: 시스템은 최종 등급(MD-005 업무 상속까지 반영)이 `marking_grade`보다 낮고 일치한 키워드의 `review`가 true이면 MD-003 검토 사유 `marking_not_supported`를 붙여야 한다.
- **FR-005**: 시스템은 결과 rationale에 markings 요약을 적어야 한다.

### Key Entities
- **CadMarkings**: layers_flagged[], xrefs[], attr_tags_flagged[{tag,value}], keywords_found[{word, grade, where, review}], negated[{word, negation, where}], step_security, marking_grade
- **MarkingKeyword**(정책): word, grade(C|S), review(bool)

### Success Criteria
- **SC-001**: 시험 DXF 3건에서 표시 신호를 100% 추출한다.
- **SC-002**: 공개(O) 도면 43건 평가셋에서 오탐이 늘지 않는다.
- **SC-003**: 부정 표현 시험 글 20개(한국어 12·영문 8)에서 negated 분류 정확도 100%, 긍정 시험 글 20개에서 negated 오분류 0건.
- **SC-004**: "표시만 있는 일반 부품" 시험 도면 5건이 모두 `marking_not_supported` 검토로 가고, 표시와 내용이 일치하는 C 도면 5건은 검토 사유가 붙지 않는다.
- **SC-005**: 글이 많은 도면(3,000자 이상)에서 `[표시 신호]`와 `[표제란 영역 글]`이 글자 수 상한에 잘리지 않는다.

## Assumptions
- 사전 초기값은 다음 두 가지를 합친 것이다.
  - 현재 `NATIVE_SECURITY_WORDS`
  - 한국어 표시어(대외비, 군사기밀, 영업비밀, 사내한, 반출금지)
- 초기 등급 매핑: 군사기밀·ITAR·EAR·ECCN·대외비·기밀 → C, 영업비밀·사내한·반출금지·내부용 → S(고객이 정책에서 조정). MpowerClassify `stamp` 신호("대외비/기밀"→C, "내부용"→S)와 같은 방향.
- 검토 사유 `marking_not_supported`는 MD-003 트리아지가 켜져 있을 때만 의미가 있다. 꺼져 있으면 근거 문구만 남는다.
