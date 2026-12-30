# Feature Specification: 업무 노드 보존기간 · 처리 권고 출력

- **Feature ID**: MD-024 · **폴더**: `specs/MD-024-retention-policy-output/`
- **작성일**: 2026-12-21 · **상태**: Draft v2 (2026-12-21 확인 질문에 추천안대로 답함 — v1: [spec.md](spec.md))
- **기준 커밋**: cli_decide `4f19c00` (맥북 로컬, 2026-12-21 확인. 처음 작성은 GitHub master `ac43332` 기준이며 인용한 코드 위치는 같음)
- **백로그 ID**: MD-024
- **입력(백로그 원문 요약)**: 기록물 분류기준표(단위과제)나 문서중앙화 폴더 노드에 보존기간 · 처리(이관 · 폐기) 속성을 두고, 분류 결과에 해당 노드의 보존기간 · 처리 권고를 함께 돌려준다. 실제 삭제는 하지 않고 권고와 등록부 불일치 점검만 한다. 근거: Egnyte(분류 결과 → Content Lifecycle Policies), OpenText Magellan(파일 플랜 · 보존 지식베이스), 유락 디파스 아크(만료 데이터 승인 후 삭제 · 감사 5년), 정보관리학회지 2025(보존기간 자동 점검 일치 약 99%). 기대 효과: 등급 + 업무분류 + 보존기간을 한 번에 제공, MD-012 등록부 점검 확장. 선행: MD-004 · MD-005 · MD-012, 고객 기록관리기준표 샘플.
- **검토 반영(2026-12-21)**: 개발 권장, 3~4MD.
  - 업무 기본등급(MD-005)은 `config/business_grades.yaml` 의 **BY_CODE > BY_DC_ID > BY_FOLDER** 순서로 이미 상속된다(`src/policy/business_grades.py` `resolve_business`). 보존기간도 **같은 찾기 규칙**을 쓴다.
  - 등록부 점검(MD-012, `src/server/registry_audit.py`)은 행마다 불일치 유형 하나(`TYPE_*`)를 매긴다 → 보존기간은 이 유형을 바꾸지 않고 **별도 칸(`retention_check`)** 으로 더한다.
  - AI 업무 추정은 택소노미 PoC에서 업무 정확도 0.689(기본) · 0.761(보강)로 목표 0.95에 닿는 문턱이 없어 `BUSINESS_GRADE.INFER=false` 를 유지했다(specs/MD-004-taxonomy-classify-poc/택소노미PoC_평가보고서_20261216.md 6.4). → **1단계는 업무 코드 · dc_id · 폴더가 주어진 문서만** 보존기간을 내고, AI 추정 업무에서는 내지 않는다.

## User Scenarios & Testing

### User Story 1 — 분류 결과에 보존기간 · 처리 권고 붙이기 (Priority: P1)
운영자가 보존 규칙 파일(업무 코드 · dc_id · 폴더별 보존기간과 처리)을 두고 기능을 켜면, `/classify` 응답에 `retention`(보존기간 · 처리 · 어느 키에서 찾았는지)이 붙는다. 등급 · 확률은 바뀌지 않는다.

**Why this priority**: 기록관 · 정보공개 담당이 등급과 보존기간을 한 번에 받는 핵심 가치이고, 기존 업무 찾기 경로를 재사용해 위험이 작다.

**Independent Test**: 보존 규칙 샘플 + 업무 코드 · dc_id · 폴더를 준 문서 10건 → `retention` 이 규칙과 일치, 기능 끔과 `label` · `probabilities` 동일.

**Acceptance Scenarios** (예시 값은 설명용):
1. **Given** 규칙 `BY_CODE "A1234567": {period: 10년, disposition: 이관}`, **When** `options.business_code="A1234567"` 로 분류, **Then** `{"retention": {"period": "10년", "disposition": "이관", "source": "code", "matched": "A1234567"}}`.
2. **Given** `BY_DC_ID "DC_004": 5년 · 폐기`, 문서 dc_id `DC_004_002`(규칙 없음), **When** 분류, **Then** 가장 가까운 조상 `DC_004` 값을 물려받고 `inherited: true`.
3. **Given** 업무 정보 없이 AI 추정만 있는 문서, **When** 분류, **Then** `retention` 은 null 이고 `retention_note` 에 "업무 정보가 없어 보존기간을 정하지 않음".
4. **Given** 규칙이 없는 업무 코드, **When** 분류, **Then** `retention` null, `retention_note` "보존 규칙 없음".

### User Story 2 — 등록부 점검에 보존기간 불일치 추가 (Priority: P2)
등록부 CSV에 보존기간 열이 있으면, 점검(`POST /audit/batch`) 결과의 행마다 `retention_check`(일치 · 불일치 · 규칙 없음 · 등록부 빈 값)와 기대 보존기간이 붙고, 요약 · CSV · HTML 리포트에 보존기간 불일치 수가 나온다.

**Why this priority**: 정보관리학회지 연구처럼 보존기간 점검은 공개구분보다 맞히기 쉬워(약 99% 일치) 도입 효과가 빨리 보이지만, US1의 찾기 규칙이 먼저 있어야 한다.

**Independent Test**: 등록부 샘플 20행(보존기간 일치 15 · 불일치 3 · 빈 값 2) → 건수가 손으로 센 값과 같고, 기존 공개구분 유형(`type`) 결과는 기능 끔과 같다.

**Acceptance Scenarios**:
1. **Given** 등록부 행 보존기간 "3년", 규칙 "10년", **When** 점검, **Then** `retention_check: "mismatch"`, `retention_expected: "10년"`, `retention_register: "3년"`.
2. **Given** 등록부에 보존기간 열이 없음, **When** 점검, **Then** 보존기간 칸은 모두 `not_checked` 이고 오류가 아니다.
3. **Given** "10 년", "10년", "10Y" 처럼 표기가 다름, **When** 점검, **Then** 표기 정규화 뒤 같으면 일치.

### User Story 3 — 규칙 조회 · 다시 읽기 · 정책 지문 (Priority: P3)
`GET /policy/retention` 으로 적재된 규칙 수 · 경고를 보고, `POST /policy/reload` 로 다시 읽는다. 결과의 정책 지문(MD-006)에 보존 규칙 파일이 포함돼, 규칙을 바꾸면 재분류 대상 선정에 쓰인다.

**Why this priority**: 운영 편의와 감사 추적. P1 · P2 가 있으면 동작은 된다.

**Independent Test**: 규칙 파일 수정 → reload → `/policy/version` 의 `retention_rules` 지문이 바뀜.

### Edge Cases
- 규칙의 보존기간 값이 허용 목록(1 · 3 · 5 · 10 · 30년 · 준영구 · 영구) 밖 → 그 줄만 무시하고 경고(서버는 뜸).
- dc_id 가 분류체계에 없음 · 폐지 → 업무 기본등급과 같은 경고 규칙.
- 업무 코드 · dc_id · 폴더가 함께 오면 업무 기본등급과 같은 우선순위로 하나만 쓴다(근거에 어느 키인지).
- 보존기간은 등급과 무관하게 정해진다(등급이 C여도 보존기간 규칙 그대로).
- 처리(disposition) 권고는 권고일 뿐, 시스템은 파일을 지우거나 옮기지 않는다.
- 컨테이너(압축 · 메일) 하위 항목은 부모 요청의 업무 정보를 물려받는다(MD-005와 같음).

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 업무 코드 · dc_id · 폴더별 보존기간 · 처리 규칙을 설정 파일로 읽어야 하며, 기본은 꺼짐이어야 한다.
- **FR-002**: 시스템은 업무 기본등급과 같은 우선순위(code > dc_id > folder)와 상속 규칙(dc_id 조상, 폴더 가장 긴 접두)으로 보존 규칙을 찾아야 한다.
- **FR-003**: 시스템은 분류 응답에 `retention`(period · disposition · source · matched · name · inherited)과 정하지 않은 이유(`retention_note`)를 넣어야 한다.
- **FR-004**: 시스템은 AI 추정 업무만 있을 때 보존기간을 내지 않아야 한다(설정으로도 1단계에서는 켤 수 없음).
- **FR-005**: 보존 규칙 기능은 C/S/O 등급 · 확률 · 업무 기본등급 결과를 바꾸지 않아야 한다.
- **FR-006**: 등록부 점검은 보존기간 열이 있을 때 행마다 `retention_check` 와 기대 · 등록 값을 남기고, 요약 · 리포트에 집계해야 한다. 기존 `type` 판정은 바꾸지 않아야 한다.
- **FR-007**: 시스템은 보존기간 표기를 정규화해 비교해야 한다.
- **FR-008**: 보존 규칙 파일은 정책 지문(MD-006)의 구성 요소로 등록돼야 한다.
- **FR-009**: 시스템은 어떤 경우에도 파일을 지우거나 옮기지 않아야 한다(권고만).

### Key Entities
- **보존 규칙**: 키 종류(code · dc_id · folder) · 키 값 · 보존기간 · 처리(이관 · 폐기 · 재검토) · 이름.
- **보존 판정**: 문서별 보존기간 · 처리 · 출처 키 · 상속 여부 · 메모.
- **등록부 보존 점검**: 행별 기대 · 등록 보존기간 · 점검 결과.

## Success Criteria
- **SC-001**: 업무 정보가 주어진 시험 문서 10건에서 `retention` 이 규칙과 100% 일치.
- **SC-002**: 기능 켬 · 끔에서 `label` · `probabilities` · `grade_source` 가 같다(시험 10건).
- **SC-003**: 등록부 샘플 20행의 보존기간 점검 건수가 손 계산과 같고, 기존 `type` 집계는 기능 끔과 같다.
- **SC-004**: 응답 지연 증가 p95 10ms 미만(모델 호출 없음, 표 찾기만).

## Assumptions
- 보존기간 규칙의 원천은 고객 기록관리기준표(단위과제별 보존기간)를 운영자가 YAML로 옮긴 것이다.
- 처리 값은 이관 · 폐기 · 재검토 세 가지로 시작한다.
- 1단계는 권고 출력과 점검까지. 만료 알림 · 승인 후 삭제 같은 수명주기 실행은 범위 밖.

## Clarifications (2026-12-21 확정)

- 보존 규칙은 **별도 파일 `config/retention_rules.yaml`**(BY_CODE · BY_DC_ID · BY_FOLDER 모양)에 둔다. (질문 1, 추천안 — plan 그대로)
- 첫 샘플은 **기록관리기준표를 공개한 기관**의 단위과제 보존기간으로 만든다. 기관 선정 · 옮겨 적기는 T022(선행 조건)에서 하고, 출처 · 판을 파일 머리에 적는다. (질문 2, 추천안)

남은 [NEEDS CLARIFICATION]: 없음
