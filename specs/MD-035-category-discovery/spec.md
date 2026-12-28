# Feature Specification: 미분류 문서 군집에서 새 문서 범주 발견 · 자동 명명 → 탐지기 초안 제안

- **Feature ID**: MD-035 · **폴더**: `specs/MD-035-category-discovery/`
- **작성일**: 2026-12-28 · **상태**: 구현 끝(2026-12-28), SC-001 은 문턱 0.65(기본값)에서 충족, SC-005 측정 남음
- **기준 커밋**: `7e79abc` (cli_decide, 맥북 로컬)
- **백로그 ID**: MD-035
- **입력(백로그 요약)**: 택소노미 '기타'(해당 없음) · 저확신으로 남은 문서를 임베딩 군집으로 묶고, 군집 대표 문서를 로컬 LLM이 읽어 범주 이름 · 설명 · 키워드 · 예외 초안을 만든다. 초안은 사용자 정의 탐지기(MD-021)의 미승인(draft) 상태로만 등록하고, 사람이 사전 시험 · 승인해야 운영 판정에 쓰인다.
- **검토 의견 반영(12-28, 조건부 권장)**:
  - 선행 조건은 저장소에 있다: 군집(`src/server/cluster.py` · `cluster_store.py`, MD-013), 탐지기(`src/server/detectors.py`, MD-021), 택소노미 판정의 `unassigned` 표시(`src/classifier/taxonomy_classifier.py`, MD-004), 로컬 LLM 호출(`src/policy/criteria_draft/llm.py`, MD-030).
  - 없는 것: '기타 · 저확신' 문서만 골라 묶는 경로, 군집 대표로 이름 · 설명을 짓는 단계, 제안 → 탐지기 초안 연결.
  - **고객 미분류 문서 표본 확보가 선행 조건**이다. 표본이 없으면 합성 표본으로 기능만 확인하고 품질 수치는 내지 않는다.
  - 1단계: 기타 · 저확신만 군집 → 대표 3건으로 초안 → MD-021 draft 탐지기로 등록. **자동 승인 · 자동 적용 없음.**

## User Scenarios & Testing

### User Story 1 — 미분류 문서 묶음과 이름 초안 보기 (Priority: P1)

운영자가 기간(또는 배치)을 정해 "미분류 범주 찾기"를 실행하면, 택소노미 판정에서 '해당 없음'이거나 확률이 낮았던 문서만 모아 비슷한 것끼리 묶고, 묶음마다 이름 · 설명 · 키워드 초안과 대표 문서 3건, 문서 수를 보여 준다.

**Why this priority**: 담당자가 300건을 하나씩 여는 일을 "묶음 5개를 훑는 일"로 바꾸는 것이 이 기능의 핵심 가치다. 등록(US2) 없이도 "새 범주가 있다"는 사실과 규모를 알려 준다.

**Independent Test**: 합성 표본(새 범주 3종 × 각 15건 + 흩어진 문서 30건)을 택소노미 판정 → 실행 → 묶음 3개 안팎이 나오고, 각 묶음의 이름 초안이 그 범주를 가리키며, 흩어진 문서는 묶음 밖(남은 문서)으로 남는다. 결과 DB의 등급 · 검토 상태는 바뀌지 않는다.

**Acceptance Scenarios**:
1. **Given** 택소노미 `custom`으로 판정된 문서 중 300건이 `unassigned`(해당 없음 또는 1위 확률 0.35 미만), **When** 운영자가 `POST /discovery/runs {"since":"2026-12-01","taxonomy":"custom"}`, **Then** `{"run_id":"dsc_…","target_count":300,"proposals":[{"proposal_id":"…","name":"시험평가 결과서","size":42,"description":"…","keywords":["시험평가","운용시험",…],"representative_ids":[3건],"common_grade":"S"},…],"leftover_count":…}`가 오고, 지금은 "기타 300건을 하나씩 열어 봄" → 적용 후 "묶음 5개와 이름 초안을 훑음"이 된다.
2. **Given** 대상 문서가 `CLUSTER.MIN_SIZE`(5) 미만으로만 모이는 경우, **When** 실행, **Then** 제안 0건과 "묶일 만큼 비슷한 문서가 없습니다" 안내가 온다(오류 아님).
3. **Given** 실행 결과, **When** `GET /discovery/runs/{run_id}`, **Then** 같은 제안 목록을 다시 볼 수 있고, 문서 글은 응답 · DB에 저장되지 않는다(대표 문서는 요청 ID · 파일 이름만).

---

### User Story 2 — 제안을 탐지기 초안으로 등록 (Priority: P2)

운영자가 마음에 드는 제안을 골라 이름 · 설명 · 키워드 · 기본 등급을 고친 뒤 "초안 등록"을 누르면, MD-021 탐지기 초안(draft)이 만들어지고 바로 사전 시험(양성 = 묶음 대표, 음성 = 다른 묶음 대표)을 돌려 경고를 보여 준다.

**Why this priority**: 제안을 실제 분류 대상으로 이어 주는 단계다. US1만으로도 가치가 있지만, 등록이 있어야 "담당자는 승인만"이 된다.

**Independent Test**: US1의 제안 하나를 `POST /discovery/proposals/{id}/register` → `GET /detectors/{det_id}`의 상태가 `draft`, 시험 결과에 양성 확률 · 경고 코드가 있고, custom 분류체계 파일(`config/taxonomies/custom.yaml`)은 바뀌지 않는다.

**Acceptance Scenarios**:
1. **Given** 제안 "시험평가 결과서(42건)", **When** `POST /discovery/proposals/p_01/register {"name":"시험평가 결과서","default_grade":"S","reviewer":"kim"}`, **Then** `{"detector_id":"det_007","status":"draft","test":{"positive":{…},"negatives":[…],"warnings":[…]}}`가 온다.
2. **Given** 활성 탐지기가 이미 9개(한 단계 보기 한도 `TAXONOMY.MAX_CHOICES` 10 − '해당 없음'), **When** 등록, **Then** 초안은 만들되 `OVER_LIMIT` 경고와 "승인하려면 쓰지 않는 탐지기를 끄세요" 안내를 준다.
3. **Given** 등록된 초안, **When** 아무도 승인하지 않음, **Then** 운영 판정 결과는 그대로다(자동 승인 없음).

---

### User Story 3 — 제안 품질 점검과 기록 (Priority: P3)

운영자가 각 제안에 "쓸모 있음 / 이름 틀림 / 섞인 묶음"을 표시하면 실행 기록에 남고, 점검 명령이 제안 채택률 · 묶음 순도(합성 · 라벨 표본 기준)를 보고서로 낸다.

**Why this priority**: 이름이 엉뚱하거나 묶음이 섞이는 위험을 수치로 관리하기 위한 것으로, 기능 동작에는 필수가 아니다.

**Independent Test**: 라벨이 있는 합성 표본으로 점검 스크립트를 돌려 묶음 순도 · 이름 일치율이 담긴 보고서가 `doc/`에 생긴다.

**Acceptance Scenarios**:
1. **Given** 제안 5개, **When** `POST /discovery/proposals/{id}/feedback {"verdict":"mixed"}`, **Then** 기록되고 `GET /discovery/runs/{run_id}`에 표시가 보인다.
2. **Given** 라벨 표본, **When** 점검 스크립트 실행, **Then** 묶음 순도 · 이름 일치율 · 남은 문서 비율이 표로 나온다.

### Edge Cases

- 대상 문서에 임베딩이 없다(`CLUSTER.EMBED_ENABLED` false였던 기간) → 임베딩 없는 문서 수를 응답에 보이고, 원본 파일을 다시 읽어 임베딩을 채울지 옵션(`backfill`)으로 고르게 한다. 원본이 없으면 건너뛴다.
- 대표 문서 원본이 지워졌거나 경로 검사(`security.validate_source_path`)에 걸림 → 그 문서를 빼고 다음 대표를 쓴다. 3건을 못 채우면 제안에 `few_samples` 표시.
- C 등급 문서가 섞인 묶음 → 이름 초안은 만들되 응답 · 화면에 대표 문서 글 일부를 보이지 않고, 기본 등급 제안은 묶음 최고 등급으로 둔다.
- 로컬 LLM이 응답하지 않거나 JSON이 깨짐 → 제안은 남기고 이름을 "이름 없음(키워드: …)"으로, `naming_failed` 표시.
- LLM이 지은 이름이 기존 택소노미 노드 · 탐지기 이름과 같음 → `duplicate_name` 경고(합쳐야 할지 담당자가 판단).
- 대상이 `CLUSTER.MAX_DOCS_PER_BUILD`(20000)를 넘음 → 400과 기간을 줄이라는 안내.
- 같은 문서가 여러 실행에 들어감 → 실행마다 독립, 이전 실행의 제안은 그대로 남음.

## Requirements

### Functional Requirements

- **FR-001**: 시스템은 결과 DB에서 지정한 기간 · 배치 · 시스템 태그 · 택소노미 이름에 해당하는 문서 중 택소노미 결과가 `unassigned`이거나 1위 확률이 설정 문턱(`DISCOVERY.LOW_PROB`, 기본 `TAXONOMY.MIN_PROB`) 미만인 최신 결과만 대상으로 골라야 한다.
- **FR-002**: 시스템은 대상 문서의 저장된 임베딩(MD-013 `data/cluster.db`)으로 기존 군집 방식(대표 유사도 문턱 · 최소 크기)을 재사용해 묶어야 한다. 문턱은 요청 값 → `DISCOVERY.SIM_THRESHOLD` → `CLUSTER.SIM_THRESHOLD` 순으로 정한다.
- **FR-003**: 시스템은 묶음마다 중심에 가까운 대표 문서 3건(`DISCOVERY.REPRESENTATIVES`)을 고르고, 원본에서 글을 다시 추출해 앞부분(`DISCOVERY.MAX_CHARS_PER_DOC`)만 로컬 LLM에 보내 이름(20자 이내) · 설명(2~3문장) · 키워드(3~8개) · 제외 조건 초안을 JSON으로 받아야 한다.
- **FR-004**: 시스템은 이 LLM 호출을 이 컴퓨터 · 사설망 주소로만 보내야 하며(기존 `criteria_draft/llm.py`의 주소 검사와 같은 규칙), 외부 주소면 실행을 거부해야 한다.
- **FR-005**: 시스템은 문서 글을 실행 기록 · 응답에 저장하지 않고, 요청 ID · 파일 이름 · 등급 · 크기 · 초안 글만 남겨야 한다.
- **FR-006**: 시스템은 제안을 MD-021 `DetectorStore.register`로 draft 탐지기로 등록하고, 묶음 대표를 양성, 다른 묶음 대표를 음성으로 사전 시험(`run_test`)을 돌려 결과를 함께 돌려줘야 한다.
- **FR-007**: 시스템은 어떤 경우에도 탐지기를 자동 승인하거나 결과 DB의 등급 · 검토 상태를 바꾸지 않아야 한다.
- **FR-008**: 시스템은 제안마다 묶음 등급 분포와 최고 등급을 보이고, 기본 등급 제안은 최고 등급으로 해야 한다(낮추는 제안 없음).
- **FR-009**: 시스템은 기존 노드 · 탐지기 이름과 겹치는 초안, 대표 3건 미만, 이름 짓기 실패를 경고 코드로 표시해야 한다.
- **FR-010**: 시스템은 `DISCOVERY.ENABLED`가 false면 API를 503으로 막아야 한다(기본 false).
- **FR-011**: 시스템은 실행 · 등록 · 피드백을 감사 기록(누가 · 언제 · 어떤 제안)으로 남겨야 한다.

### Key Entities

- **DiscoveryRun**: run_id, 조건(기간 · 배치 · 시스템 · 택소노미), 대상 수, 임베딩 없는 수, 문턱, 모델 이름, 시작 · 끝 시각, 실행자.
- **CategoryProposal**: proposal_id, run_id, 크기, 구성원 요청 ID 목록, 대표 요청 ID 3건, 이름 · 설명 · 키워드 · 제외 조건 초안, 등급 분포, 기본 등급 제안, 경고, 등록된 detector_id, 피드백.
- **Detector(draft)**: MD-021의 기존 엔터티. 이 기능은 만들기만 하고 승인은 기존 API로.

## Success Criteria

- **SC-001**: 라벨이 있는 합성 표본(새 범주 3종 이상)에서 묶음 순도(묶음 안 같은 범주 비율) 중앙값 0.9 이상, 새 범주의 80% 이상이 제안 하나로 나온다.
- **SC-002**: 같은 표본에서 이름 초안이 정답 범주를 가리킨다고 사람이 판정한 비율 70% 이상.
- **SC-003**: 실행 · 등록 뒤 결과 DB의 등급 · 검토 상태와 custom 분류체계 파일이 바뀐 건수 0.
- **SC-004**: 대상 1,000건 실행(임베딩 있음)이 LLM 호출 포함 5분 안에 끝난다(묶음 10개 이하 기준).
- **SC-005**: 고객 미분류 표본 확보 뒤 담당자가 "쓸모 있음"으로 표시한 제안 비율을 처음 측정해 보고서에 남긴다(목표치는 측정 뒤 정함).

## Assumptions

- 대상 문서는 택소노미 판정(`options.taxonomy`)을 거쳐 `taxonomy_json`이 있는 결과다. 택소노미 없이 C/S/O만 판정한 문서는 1단계 대상이 아니다.
- 임베딩은 MD-013 설정(`CLUSTER.EMBED_ENABLED`, bge-m3)으로 저장된 것을 쓴다.
- 이름 짓기 모델은 MD-030이 쓰는 로컬 OpenAI 호환 서버를 그대로 쓴다.
- 화면은 범위 밖이다(API만). MD-037 웹 화면에 붙이는 것은 2단계.
- [NEEDS CLARIFICATION: 고객 미분류 문서 표본을 어디서(어느 기관 · 몇 건) 언제 받을 수 있나? 받기 전에는 합성 표본으로만 측정한다.]
- [NEEDS CLARIFICATION: '저확신' 문턱을 택소노미 최소 확률(0.35)과 같게 둘지, 더 넓게(예: 0.5 미만) 잡을지?]
- [NEEDS CLARIFICATION: C 문서가 섞인 묶음도 이름 짓기에 쓸지(로컬 LLM이라도 대표 글을 읽음), 아니면 C 문서는 대표에서 뺄지?]
