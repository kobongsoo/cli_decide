# Feature Specification: 기관별 비공개 세부기준 오버레이

- **Feature ID**: MD-016 · **폴더**: `specs/MD-016-agency-criteria-overlay/`
- **작성일**: 2026-12-17 · **상태**: Draft
- **기준 커밋**: cli_decide `7fe02d4`
- **입력(백로그 원문 요약)**: 정보공개법 제9조 호수 아래에 기관이 정해 둔 비공개 세부기준(항목·예시)을 설정 파일로 얹어 프롬프트와 근거에 반영하고, 근거에 매칭된 세부항목 ID를 남긴다. 근거: 엔플러스랩(서울시처럼 공개된 비공개 세부기준이 출발점, 2026-04 워크숍), X-Suite CX('수립된 등급분류 세부기준'에 따라 자동 분류). 기대 효과: 기관마다 다른 판단 기준 반영 → 오분류·담당자 이견 감소, 납품 시 맞춤화 근거.
- **검토 반영(2026-12-17)**: 개발 권장, 4~5MD.
  - 판정 기준 파일을 지문으로 남기는 구조(MD-006 `PolicyRegistry` — `cso_policy`·`taxonomy:*`·`business_grades`)가 이미 있어, 세부기준 파일은 **구성 요소 하나를 더 등록**하면 된다.
  - 세부기준이 가장 자연스럽게 들어갈 자리는 **세부 호수 추정(`ItemEstimator`, ITEM_ESTIMATE)**이다. 호 보기 설명에 기관 세부항목을 붙이고, 고른 호 안에서 세부항목을 한 번 더 고른다.
  - C/S/O 본 판정(첫 토큰 logits, LoRA가 고정 프롬프트로 학습됨)의 보기 글을 바꾸면 **확률 분포가 흔들릴 수 있다**. 본 판정 주입은 기본 끔으로 두고, 평가셋으로 영향을 잰 뒤 켠다(US2).
  - 첫 샘플은 **공개된 서울시 비공개 세부기준**으로 만든다.

## User Scenarios & Testing

### User Story 1 — 기관 세부기준으로 세부 호수·세부항목 근거 남기기 (Priority: P1)
운영자가 `config/agency_criteria/seoul.yaml`(호수 → 세부항목 ID·이름·예시)을 두고 기능을 켜면, C·S 판정 문서의 근거에 "6호 — 서울시 세부기준 6-3 '…'"처럼 **기관 세부항목 ID와 이름**이 남는다. 등급(C/S/O)과 확률은 바뀌지 않는다.

**Why this priority**: 담당자가 판정 결과를 기관 자신의 기준 문서와 바로 대조할 수 있어 이견이 줄고, 납품 시 '귀 기관 기준을 반영했다'는 근거가 된다. 본 판정을 건드리지 않아 위험이 가장 작다.

**Independent Test**: 서울시 샘플 기준 + S 판정 문서 10건(개인정보·입찰·인사 등)으로 응답 `rationale.criteria_id`·`criteria_name`이 채워지고, 같은 문서를 기능을 끈 상태로 돌렸을 때와 `label`·`probabilities`가 같음을 확인한다.

**Acceptance Scenarios**:
1. **Given** 세부기준 켬·기관 `seoul`, 인사 평가 결과가 담긴 문서(S 판정, 추정 5호), **When** 분류하면, **Then** `rationale.criteria_id`에 5호 아래 세부항목 ID(예 `seoul:5-2`)와 이름, `detail`에 "서울시 세부기준 5-2 …" 문장이 붙는다.
2. **Given** 고른 호에 해당 기관 세부항목이 없거나 세부항목 확률이 문턱 미만, **When** 분류하면, **Then** `criteria_id`는 빈 값이고 근거에 "기관 세부기준 매칭 없음"이 적힌다(호 추정은 그대로).
3. **Given** O 판정, **When** 분류하면, **Then** 세부기준 매칭을 하지 않는다(세부 호수 추정과 같은 규칙).
4. **Given** 기능 켬, **When** 같은 문서를 기능 끔과 비교하면, **Then** `label`·`code`·`probabilities`가 같다.

### User Story 2 — C/S/O 본 판정 프롬프트에 기관 기준 주입(선택) (Priority: P2)
기관 기준이 일반 제9조 문구보다 넓거나 좁을 때(예: 기관이 특정 업무 자료를 일괄 비공개로 정함) 본 판정 보기 설명에 기관 세부항목 요약을 붙여 판정에 반영한다. 기본은 끔이며 평가셋으로 정확도 변화를 잰 뒤에만 켠다.

**Why this priority**: 오분류를 실제로 줄이는 효과는 여기서 나오지만, logits 확률과 LoRA 학습 분포를 흔들 위험이 있어 측정이 먼저다.

**Independent Test**: 기존 평가셋(C/S/O 정답)으로 켬/끔 정확도·ECE·O→S 과잉 비율을 비교하는 보고서 1건.

**Acceptance Scenarios**:
1. **Given** `INJECT_CSO: true`, **When** 분류하면, **Then** 프롬프트 보기 B(secure) 설명 뒤에 기관 세부항목 요약(최대 글자 수 제한)이 붙고, 결과 `processing.policy_components`에 `agency_criteria:seoul` 지문이 들어간다.
2. **Given** 요약이 최대 길이를 넘으면, **Then** 세부항목 이름만 남기고 예시는 뺀 뒤 그래도 넘으면 앞에서 자르고 경고를 남긴다.

### User Story 3 — 기관 선택·조회·다시 읽기 (Priority: P3)
요청 `options.agency`로 기관을 고르거나(없으면 `DEFAULT`), 운영자가 `GET /policy/agency-criteria`로 적재된 기관·세부항목 수·지문을 보고, 파일을 고친 뒤 `POST /policy/reload`로 다시 읽는다.

**Why this priority**: 설치형은 대부분 한 기관이라 `DEFAULT`만으로 충분하다. 여러 기관을 한 서버에서 처리하는 경우(컨설팅·통합사업)를 위한 편의 기능.

**Independent Test**: 기관 2개 파일 적재 후 요청별 `agency` 값에 따라 다른 세부항목이 매칭되는지, 없는 기관 이름은 400인지 확인.

**Acceptance Scenarios**:
1. **Given** 적재된 기관 `seoul`·`mois`, **When** `options.agency="mois"`, **Then** mois 기준으로 매칭되고 결과에 `agency=mois`가 저장된다.
2. **Given** `options.agency="../etc"` 또는 적재되지 않은 이름, **When** 요청하면, **Then** 400 `UNKNOWN_AGENCY`(파일 경로로 쓰지 않음).
3. **Given** 세부기준 파일을 고친 뒤 `POST /policy/reload`, **Then** 새 지문이 `GET /policy/version`에 보이고, 새 파일에 오류가 있으면 이전 기준을 유지하고 409.

### Edge Cases
- 세부기준 파일의 호수 키가 1~8이 아니거나, 세부항목 ID가 중복되면 그 파일 적재를 거부하고 시작 로그에 오류(다른 기관은 계속 적재).
- 세부항목이 한 호에 10개를 넘으면(보기 상한) 그 호만 매칭을 건너뛰고 경고한다.
- 세부항목에 기관이 정한 '기본 등급'이 있고 판정 등급과 다르면(예: 세부항목은 C인데 판정 S) 등급은 바꾸지 않고 MD-003 검토 사유 `agency_criteria_mismatch`로 표시한다.
- 세부 호수 추정이 꺼져 있으면(`ITEM_ESTIMATE.ENABLED=false`) US1 매칭도 하지 않고 시작 로그에 경고한다.
- VLM 오류·시간 초과면 세부항목 매칭만 실패 처리하고 분류 결과는 정상 반환한다.
- 재분류(MD-006): 세부기준 파일 지문이 바뀌면 `component_changed=agency_criteria:seoul` 조건으로 해당 결과만 고를 수 있어야 한다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 `config/agency_criteria/` 아래 기관별 YAML(호수 → 세부항목 ID·이름·설명·예시·선택적 기본 등급)을 시작 시 읽고 형식을 검증해야 한다.
- **FR-002**: 시스템은 적재한 기관 파일마다 정책 묶음 지문의 구성 요소(`agency_criteria:<기관>`)로 등록해야 하고, 그 기관 기준을 쓴 결과의 `policy_components`에 해당 지문을 남겨야 한다.
- **FR-003**: 시스템은 C·S 판정 문서의 세부 호수 추정 뒤, 고른 호에 기관 세부항목이 있으면 세부항목 하나를 확률과 함께 골라야 한다(보기 10개 이내 + '해당 없음').
- **FR-004**: 시스템은 세부항목 확률이 설정 문턱 이상일 때만 `rationale.criteria_id`·`criteria_name`·`criteria_prob`을 채우고 근거 `detail`에 기관명·세부항목을 적어야 한다.
- **FR-005**: 시스템은 US1(세부항목 매칭)에서 C/S/O 등급과 확률을 바꾸지 않아야 한다.
- **FR-006**: 시스템은 설정(`INJECT_CSO`)이 켜졌을 때만 본 판정 보기 설명에 기관 세부항목 요약을 길이 제한 안에서 붙여야 한다.
- **FR-007**: 시스템은 요청 `options.agency`를 적재된 기관 이름 목록과만 대조하고, 목록에 없으면 400으로 거부해야 한다(파일 경로 구성에 쓰지 않음).
- **FR-008**: 시스템은 세부항목 기본 등급과 판정 등급이 다르면 등급은 그대로 두고 검토 사유로 표시해야 한다.
- **FR-009**: 시스템은 적재된 기관 목록·세부항목 수·지문·오류를 조회 API로 보여 주고, 다시 읽기 시 오류가 있으면 이전 기준을 유지해야 한다.
- **FR-010**: 시스템은 결과 저장소에 기관 이름과 세부항목 ID를 남겨 통계·재분류 조건으로 쓸 수 있어야 한다.

### Key Entities
- **AgencyCriteria**: 기관 하나의 세부기준 묶음 — 기관 키(`seoul`), 표시 이름(서울특별시), 기준 출처·판(공포일 등), 호수별 세부항목 목록, 파일 지문.
- **CriteriaItem**: 세부항목 — ID(`5-2`), 상위 호(`5`), 이름, 설명, 예시 목록, 선택적 기본 등급(C/S/O).
- **CriteriaMatch**: 판정 결과에 붙는 매칭 — 기관 키, 세부항목 ID·이름, 확률, 보기 범위 비율(coverage), 상태(matched/none/skipped/error).

## Success Criteria
- **SC-001**: 서울시 샘플 기준으로 C·S 판정 문서 검증셋(30건 이상, 담당자가 세부항목 정답 표시)에서 세부항목 1위 정답률 70% 이상(세부 호수 추정 정답 86%를 기준선으로 그 아래 단계).
- **SC-002**: 기능 켬/끔에서 C/S/O 라벨·확률이 100% 동일(US1).
- **SC-003**: 세부항목 매칭이 추가하는 지연은 문서 1건당 p95 3초 이하(VLM 1회).
- **SC-004**: US2를 켜는 조건 — 평가셋 정확도가 끔 대비 떨어지지 않고(쌍대 비교 95% 구간 하한 ≥ −0.01) O→S/C 과잉 분류 비율 증가가 2%p 이하.
- **SC-005**: 세부기준 파일 1바이트 변경 시 `GET /policy/version`의 묶음 지문이 바뀌고 `/reclassify/preview?component_changed=agency_criteria:seoul`이 해당 결과 수를 돌려준다.

## Assumptions
- 첫 기관 샘플은 공개된 서울특별시 정보공개 비공개 세부기준 문서를 사람이 옮겨 적어 만든다(자동 추출 아님).
- 세부항목 매칭은 세부 호수 추정과 같은 VLM 서버(8085)와 숫자 첫 토큰 logits 방식을 쓴다.
- 설치형 고객은 대부분 한 기관이므로 기본 운영은 `DEFAULT` 하나로 한다.
- 세부기준은 등급을 낮추는 데 쓰지 않는다(상향·검토 신호만).

## Clarifications
- [NEEDS CLARIFICATION: 서울시 세부기준 샘플의 원문 — 어느 판(공포·개정일)을 기준으로 하고, 원문 파일을 사용자가 제공하나요, 아니면 공개 웹 문서를 옮겨 적나요?]
- [NEEDS CLARIFICATION: 세부항목에 기관이 정한 기본 등급(C/S)이 있을 때, 지금처럼 '검토 사유 표시'만 할지, MD-005처럼 max(기본 등급, 내용 등급)로 상향까지 할지?]
- [NEEDS CLARIFICATION: 한 서버에서 여러 기관을 동시에 처리할 필요가 있나요? 없으면 US3의 요청별 `options.agency`는 빼고 설정 `DEFAULT`만 둡니다.]
