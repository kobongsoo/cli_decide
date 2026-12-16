# Feature Specification: 정책 버전 기록, 재분류 배치, 등급 이력

- **Feature ID**: MD-006 · **폴더**: `specs/MD-006-policy-version-reclassify/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986` / GitHub `0c1396a`
- **입력**: 백로그 MD-006(근거: Varonis 정책 변경 시 재라벨, Purview 분류기 갱신 시 자동 재분류, 한컴위드×커넥셔너리 등급 변동 관리)
- **검토 반영**: 2단계로 나눈다. **1단계(P1, 약 1~2MD)**: 결과마다 정책 파일 해시·모델 버전을 지금 바로 기록. **2단계(P2·P3)**: doc_id가 생긴 뒤(MD-001) 조건별 재분류 배치와 등급 변경 이력.
- **검토 반영(2026-12-16, 2차)**: 판정에 영향을 주는 기준이 `cso_policy.yaml` 하나가 아니다. MD-003 검토 문턱(`TRIAGE`), MD-004 택소노미(분류체계 JSON·노드 설명 YAML), MD-005 업무 기본등급 매핑(`business_grades.yaml`)도 결과를 바꾼다. 그래서 `policy_hash` 하나 대신 **구성 요소별 지문(`policy_components`)**과 이를 묶은 **정책 묶음 지문(`policy_version`)**을 기록한다. 어느 구성 요소가 바뀌었는지로 재분류 대상을 고를 수 있다(예: 업무 매핑만 바뀐 결과). 모델은 정책과 따로 `models`(LLM·LoRA 어댑터·VLM)로 기록한다. `policy_version`은 MD-002 라벨 묶음과 MD-001 콜백의 `policy_version` 칸에 그대로 쓴다. 1단계 작업량 1~2MD → **2MD**.

## User Scenarios & Testing

### User Story 1 — 결과에 어떤 정책·모델로 판정했는지 남기기 (Priority: P1)
모든 분류 결과에 다음이 저장되고 응답에도 나온다.
- `policy_version`: 정책 묶음 지문(서버에 적재된 모든 판정 구성 요소 지문을 이름순으로 이어 붙인 sha256)
- `policy_components`: **이 결과에 실제로 적용된** 구성 요소별 지문 `{이름: "sha256:…"}`

| 구성 요소 이름 | 대상 | 지문 계산 | 언제 결과에 들어가나 |
|---|---|---|---|
| `cso_policy` | `cso_policy.yaml` | 파일 바이트 sha256 | 항상 |
| `triage` | settings `TRIAGE` 절(MD-003) | 정렬 JSON sha256 | 트리아지를 켰을 때 |
| `business_grades` | `business_grades.yaml`(MD-005) | 파일 바이트 sha256 | 업무 상속을 적용했을 때(매핑 조회가 일어난 경우) |
| `taxonomy:<이름>` | 분류체계 JSON + 설명 YAML(MD-004) | 두 파일 바이트를 이어 sha256 | 택소노미 판정을 했을 때, 또는 MD-005가 dc_id 조상 상속에 썼을 때 |
| `synonyms` | 유의어 사전 폴더(MD-004 설명 생성) | 파일 이름순 바이트 sha256 | 택소노미 설명을 자동 생성했을 때 |

- `models`: `{llm: 모델 이름, lora: 어댑터 이름·지문, vlm: 모델 이름}` — 판정에 실제로 부른 모델만
- `engine_version`: moai_decide 판
- `policy_loaded_at`: 이 지문들을 적재한 시각(시작 또는 `POST /policy/reload`)

**Why this priority**: N2SF 참조가이드 1.0(2027-01) 등 기준이 바뀌었을 때 어떤 결과를 다시 봐야 하는지 알 수 있다. 감사 대응의 기본 자료다.

**Independent Test**: 정책 파일을 한 줄 바꾸고 서버 재시작 → 이전·이후 결과의 policy_hash가 다르다.

**Acceptance Scenarios**:
1. **Given** 서버 시작 시 정책을 로드하면, **When** 분류하면, **Then** 결과 `processing.policy_components.cso_policy`가 현재 파일 지문과 같고 `policy_version`이 `GET /policy/version`의 값과 같다.
2. **Given** `business_grades.yaml`만 한 줄 바꾸고 `POST /policy/reload`(MD-005)를 하면, **When** 분류하면, **Then** `policy_version`과 `policy_components.business_grades`는 바뀌고 `cso_policy` 지문은 그대로다(재시작 없이도 반영).
3. **Given** taxonomy 옵션 없는 요청, **Then** `policy_components`에 `taxonomy:*`가 없다(적용 안 된 구성 요소는 기록하지 않음).
4. **Given** `GET /statistics`, **When** 호출하면, **Then** policy_version별, 구성 요소 지문별 결과 수가 나온다.
5. **Given** `GET /policy/version`, **Then** 현재 묶음 지문, 구성 요소별 지문·파일 경로·적재 시각, 모델 정보가 나온다.

### User Story 2 — 조건으로 골라 다시 분류 (Priority: P2)
운영자가 `POST /reclassify`(조건: 옛 policy_hash, 기간, 등급, doc_id 목록)로 대상만 골라 다시 분류한다. 내부적으로 MD-001 비동기 작업으로 넣는다.

**Acceptance Scenarios**:
1. **Given** 옛 묶음 지문 결과 120건, **When** `{"policy_version_not":"<현재>"}`로 요청하면, **Then** 120건 작업이 생기고 진행률을 `GET /reclassify/{batch_id}`로 본다.
2. **Given** 업무 매핑만 바뀌었고, **When** `{"component_changed":["business_grades"]}`로 요청하면, **Then** `policy_components.business_grades`가 현재와 다른 결과만 고른다(업무 상속을 적용하지 않은 결과는 대상 아님).
3. **Given** LoRA 어댑터를 바꿨고, **When** `{"model_changed":["lora"]}`로 요청하면, **Then** 옛 어댑터로 판정한 결과만 고른다.
4. **Given** manual_override(MD-003) 결과, **When** 재분류하면, **Then** 최종 등급은 유지되고 새 자동 판정은 참고로만 저장.

### User Story 3 — 등급 변경 이력과 변경 리포트 (Priority: P3)
같은 doc_id의 등급이 바뀌면 이전→이후·사유(정책 변경·재분류·사람 검토)와 **바뀐 구성 요소 이름**(예: business_grades)이 이력에 남고, `GET /statistics/changes`로 기간별 변경 리포트를 받는다.

### Edge Cases
- doc_id 없는 옛 결과는 input_path를 대체 키로 쓰되 리포트에 "키 약함" 표시.
- 원본 파일이 사라진 대상은 재분류 실패로 남기고 배치는 계속.
- 1단계 이전의 옛 결과(지문 없음)는 `policy_version_not` 조건에 걸린다(지문 없음 = 현재와 다름). 리포트에는 "지문 없음"으로 따로 센다.
- 주석·공백만 고쳐도 파일 지문이 바뀐다(바이트 기준). 의미 없는 변경으로 대량 재분류가 일어나지 않게, 재분류 요청 전에 `GET /reclassify/preview`(대상 수만 계산)로 확인한다.
- 같은 서버에서 요청마다 적용 구성 요소가 다를 수 있으므로 `policy_version`은 "서버에 적재된 전체" 지문이고, 정밀한 재분류는 `policy_components`로 한다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 정책 적재(시작·`POST /policy/reload`) 때 구성 요소별 지문과 묶음 지문을 계산해야 한다. 구성 요소는 US1 표와 같고, 새 판정 기준 파일이 생기면 같은 등록 방식(이름·대상·계산법)으로 추가한다(1단계).
- **FR-001a**: 시스템은 각 결과에 `policy_version`과 그 결과에 **실제로 적용된** 구성 요소의 지문만 `policy_components`로 기록해야 한다(1단계).
- **FR-002**: 시스템은 실제로 부른 모델(`loaded_model` 조회 결과, LoRA 어댑터 이름·지문, VLM)과 엔진 버전을 `models`·`engine_version`으로 기록해야 한다(1단계).
- **FR-002a**: 시스템은 `GET /policy/version`으로 현재 지문들을 제공해야 한다(1단계).
- **FR-002b**: MD-002 라벨 묶음과 MD-001 콜백의 `policy_version`은 이 묶음 지문을 그대로 쓴다.
- **FR-003**: 시스템은 `POST /reclassify`(조건: policy_version_not, component_changed[], model_changed[], 기간, 등급, doc_id 목록) → 대상 선정 → MD-001 작업 등록, `GET /reclassify/preview`(대상 수), `GET /reclassify/{batch_id}` 진행률을 제공해야 한다(2단계).
- **FR-004**: 시스템은 등급 변화가 있을 때 grade_history에 기록해야 한다(2단계).
- **FR-005**: 시스템은 기간별 변경 리포트를 제공해야 한다(2단계).

### Key Entities
- **결과 메타**: policy_version, policy_components{이름: 지문}, policy_loaded_at, models{llm, lora, vlm}, engine_version
- **PolicyComponent**(적재 정보): name, kind(file|settings|dir), source_path, sha256, loaded_at
- **ReclassifyBatch**: batch_id, criteria_json, total, done, failed, created_at
- **GradeHistory**: doc_id, from_grade, to_grade, cause(policy_change|reclassify|review|model_change), changed_components[], request_id, created_at

### Success Criteria
- **SC-001**: 1단계 적용 후 새 결과 100%에 policy_version·policy_components(cso_policy 포함)·models가 있다.
- **SC-001a**: 구성 요소 하나만 바꾼 시험 5종(cso_policy·triage·business_grades·taxonomy·synonyms)에서 그 구성 요소 지문과 묶음 지문만 바뀌고 나머지는 그대로다(100%).
- **SC-001b**: `component_changed` 조건 재분류의 대상 선정이 시험 데이터에서 100% 정확하다(그 구성 요소를 적용한 결과만).
- **SC-002**: 재분류 1,000건 배치가 서버 재시작에도 이어서 끝난다(MD-001 큐 기반).

## Assumptions
- 2단계는 MD-001(doc_id·작업 큐) 완료 후 진행.
- 1단계의 구성 요소 중 triage·business_grades·taxonomy·synonyms는 MD-003·004·005가 구현될 때 각각 등록한다. 1단계 시점에 없는 구성 요소는 기록하지 않는다.
