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

## User Scenarios & Testing

### User Story 1 — 표시 신호를 따로 모아 판정에 넣기 (Priority: P1)
CAD 추출 결과에 `markings`(layers_flagged, xrefs, attr_tags_flagged, keywords_found, step_security)가 생긴다. VLM·LLM 입력에는 "표시 신호" 절이 따로 들어간다. 근거에도 표시 신호가 구분되어 적힌다.

**Why this priority**: 방산·수출통제 도면 탐지를 강화하고, "표시는 있으나 내용이 뒷받침하지 않음" 같은 판단을 설명할 수 있게 된다.

**Independent Test**: 레이어 "ITAR_CONTROLLED", 블록 속성 "SECURITY=대외비", xref "\\\\server\\defense\\..."를 넣은 DXF 3건으로 markings와 근거 문구를 확인한다.

**Acceptance Scenarios**:
1. **Given** 레이어 이름에 사전 키워드(ITAR)가 있는 DXF, **When** 분류하면, **Then** `markings.layers_flagged`에 그 레이어가 있고 근거 detail에 "표시 신호: 레이어 ITAR_CONTROLLED"가 있다.
2. **Given** 표시만 있고 형상·글이 일반 부품인 도면, **When** 분류하면, **Then** CAD_RULES대로 표시만으로 상향하지 않는다. 근거에는 "표시 신호 있으나 내용 근거 부족"이 남는다.
3. **Given** 사전을 `cso_policy.yaml`의 `CAD_MARKING_KEYWORDS`에서 고치면, **When** 서버를 재시작하면, **Then** 새 키워드가 반영된다.

### Edge Cases
- 레이어 이름 "0", "Defpoints" 같은 기본 레이어는 무시한다.
- 키워드 부분 일치에 따른 오탐(예: "SECRETARY")을 막기 위해 단어 경계로 일치시킨다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 DXF·DWG에서 xref(외부 참조 블록 경로)를 추출해야 한다.
- **FR-002**: 시스템은 레이어명·블록 이름·블록 속성 태그와 값·custom_properties·STEP 보안분류·상용 원본 속성을 사전과 대조해 `markings`를 만들어야 한다.
- **FR-003**: 사전은 `cso_policy.yaml`의 `CAD_MARKING_KEYWORDS`(목록, 대소문자 무시, 단어 경계)로 관리하고, 워커의 하드코딩 목록은 기본값으로만 남겨야 한다.
- **FR-004**: 시스템은 `build_llm_text()` 출력에 "[표시 신호]" 절을 별도로 넣어야 한다.
- **FR-005**: 시스템은 결과 rationale에 markings 요약을 적어야 한다.

### Key Entities
- **CadMarkings**: layers_flagged[], xrefs[], attr_tags_flagged[{tag,value}], keywords_found[], step_security

### Success Criteria
- **SC-001**: 시험 DXF 3건에서 표시 신호를 100% 추출한다.
- **SC-002**: 공개(O) 도면 43건 평가셋에서 오탐이 늘지 않는다.

## Assumptions
- 사전 초기값은 다음 두 가지를 합친 것이다.
  - 현재 `NATIVE_SECURITY_WORDS`
  - 한국어 표시어(대외비, 군사기밀, 영업비밀, 사내한, 반출금지)
