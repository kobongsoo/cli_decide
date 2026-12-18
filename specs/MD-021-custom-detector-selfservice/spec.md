# Feature Specification: 사용자 정의 문서유형 탐지기 셀프서비스 (1단계 — API)

- **Feature ID**: MD-021 · **폴더**: `specs/MD-021-custom-detector-selfservice/`
- **작성일**: 2026-12-18 · **상태**: Draft
- **기준 커밋**: `9cbfe52` (cli_decide, 맥북 로컬)
- **입력(백로그 요약)**: 고객 담당자가 YAML 을 고치지 않고 이름 · 설명 · 키워드 · 예시 문서 1건으로 새 분류 대상(예: 무기체계 시험평가 보고서)을 등록한다. 등록 전 예시 · 음성 예시로 확률을 시험하고, 문턱 미달이나 다른 노드와 혼동되면 경고한다. (Nightfall AI File Classifier: 예시 1건 + Test Prompt, 신뢰도 문턱 75%. Netskope: 성능 미달 경고.)
- **검토 의견 반영(12-18)**: 개발 권장. `taxonomy_classifier.py`(logits 다지선다), `GET /taxonomies`, `POST /policy/reload`, `policy_version`(MD-006)이 이미 있어 탐지기는 이를 묶는 얇은 층이다. 다만
  - `settings.yaml TAXONOMY.SETS` 가 비어 있고(`{}`), 단층 YAML(NAME · QUESTION · NODES[ID, TITLE, DESCRIPTION]) 로더는 있으나 **직접 쓰는 custom 분류체계 파일이 없다** → 탐지기 저장소를 이 YAML 로 만든다.
  - `/policy/reload` 는 업무 매핑 · 기관 기준만 다시 읽고 **택소노미는 다시 읽지 않는다** → 택소노미 다시 읽기를 더한다.
  - 한 단계 보기 `MAX_CHOICES` 10 (최상위는 '해당 없음' 포함) → **1단계 탐지기 최대 9개**, 그 이상은 2단 묶음(2단계).
  - 관리 화면은 범위 밖(API 만). 문서중앙화 관리 화면 연동은 2단계.

## User Scenarios & Testing

### User Story 1 — 탐지기 등록과 사전 시험 (Priority: P1)

운영자가 `POST /detectors` 로 이름 · 설명 · 키워드 · 예시 문서 경로 · 기본 등급을 보내 초안을 만들고, `POST /detectors/{id}/test` 로 예시(양성)와 다른 문서(음성)를 넣어 확률과 경고를 본다.

**Why this priority**: "배포 전에 잘 잡히는지 확인"이 이 기능의 핵심 가치이고, 고객 담당자가 개발자 없이 정의 품질을 판단하게 한다.

**Independent Test**: 시험용 시험평가 보고서 예시 1건 + 음성 문서 2건으로 등록 · 시험 → 양성 확률 · 음성 확률 · 혼동 노드 top-3 · 경고 코드가 응답에 나오고, 아직 운영 판정에는 쓰이지 않는다(상태 draft).

**Acceptance Scenarios**:
1. **Given** 빈 탐지기 목록, **When** `POST /detectors {"name":"무기체계 시험평가 보고서","description":"…","keywords":["시험평가","운용시험"],"sample_path":"/data/samples/te.hwp","default_grade":"S"}`, **Then** `{"id":"det_001","status":"draft","description_final":"…"}` 이 오고 설명이 비면 기존 설명 자동 생성(MD-004 taxonomy_describe)으로 채운다.
2. **Given** draft 탐지기, **When** `POST /detectors/det_001/test {"negative_paths":["…/memo.hwp","…/budget.xlsx"]}`, **Then** `{"positive":{"prob":…,"rank":1},"negatives":[{"path","prob"}],"confused_with":[{"id","title","prob"}],"warnings":["LOW_POSITIVE"|"NEGATIVE_HIT"|"CONFUSED"]}` 가 온다.
3. **Given** 양성 확률이 문턱(설정, 기본 `TAXONOMY.MIN_PROB` 0.35) 미만, **When** 시험, **Then** `LOW_POSITIVE` 경고와 "설명 · 키워드를 보강하세요" 안내가 온다.
4. **Given** sample_path 가 허용 폴더 밖, **When** 등록, **Then** 기존 `security.validate_source_path` 와 같은 거부.

### User Story 2 — 승인 · 배포 · 되돌리기 (Priority: P1)

운영자가 시험을 통과한 탐지기를 승인하면 custom 분류체계 파일이 갱신되고 택소노미가 다시 읽혀, 이후 `options.taxonomy = "custom"` 판정에 쓰인다. 정책 버전이 바뀌고 이력이 남으며, 끄면 바로 빠진다.

**Why this priority**: 등록만 하고 반영이 안 되면 쓸모가 없다. 정책 버전 · 이력은 재분류(MD-006) 근거다.

**Independent Test**: 승인 → `GET /taxonomies/custom` 에 노드가 보이고 `policy_version` 이 바뀜 → 끄기 → 노드가 사라지고 버전이 다시 바뀜. 이력 3줄.

**Acceptance Scenarios**:
1. **Given** 경고 없는 draft, **When** `POST /detectors/det_001/approve`, **Then** `config/taxonomies/custom.yaml` 에 노드가 쓰이고 택소노미가 다시 읽혀 응답에 새 `policy_version` 이 온다.
2. **Given** 경고 있는 draft, **When** approve, **Then** `force=true` 없이는 409.
3. **Given** active 탐지기 9개, **When** 10번째 approve, **Then** 409 "한 단계 보기 한도(MAX_CHOICES) 초과".
4. **Given** active 탐지기, **When** `POST /detectors/det_001/disable`, **Then** 파일에서 빠지고(이력은 남음) 다시 읽기.

### User Story 3 — 판정 결과에 탐지 표시 · 등급 반영 (Priority: P2)

문서를 분류할 때 custom 분류체계 판정 결과가 rationale 에 나오고, 설정으로 켜면 탐지기 기본 등급을 내용 판정과 max 로 합친다(상향만).

**Why this priority**: 탐지 표시만으로도 검토 · 리포트(MD-015)에 쓸 수 있고, 등급 반영은 정책 결정이 필요하다.

**Independent Test**: active 탐지기 1개, 예시 문서 분류 → `taxonomy_result.dc_id = det_001`. `DETECTORS.APPLY_GRADE: true` 면 내용 O · 탐지기 S → 최종 S, review_reason `detector_raise`.

### Edge Cases

- 같은 이름 탐지기 두 번 등록 → 409.
- 예시 문서에서 글이 거의 안 나옴(`MIN_DOC_CHARS` 미만) → 등록 거부.
- custom.yaml 을 사람이 손으로 고친 뒤 API 로 쓰기 → 파일 지문이 마지막 API 쓰기와 다르면 409(덮어쓰기 방지).
- 서버 여러 개(워커) → 1단계는 단일 프로세스 가정, 파일 잠금으로 동시 쓰기 방지.
- 다시 읽기 실패 → 이전 분류체계 유지(기존 `/policy/reload` 와 같은 규칙).

## Functional Requirements

- **FR-001**: 시스템은 이름 · 설명 · 키워드 · 예시 문서 · 기본 등급으로 탐지기 초안을 만들 수 있어야 한다.
- **FR-002**: 시스템은 설명이 비면 기존 설명 자동 생성으로 채우고, 키워드를 설명에 반영해야 한다.
- **FR-003**: 시스템은 초안 탐지기를 운영에 넣지 않은 채 양성 · 음성 예시로 확률을 시험하고 경고 코드(LOW_POSITIVE · NEGATIVE_HIT · CONFUSED · OVER_LIMIT)를 돌려줘야 한다.
- **FR-004**: 시스템은 승인 때 custom 분류체계 파일을 쓰고 택소노미를 다시 읽고 정책 버전을 갱신해야 하며, 실패하면 이전 상태를 유지해야 한다.
- **FR-005**: 시스템은 탐지기 생성 · 시험 · 승인 · 끄기 이력을 남겨야 한다.
- **FR-006**: 시스템은 한 단계 보기 한도를 넘는 승인을 막아야 한다.
- **FR-007**: 시스템은 예시 · 음성 문서 경로에 기존 허용 폴더 검사를 적용하고, 관리 API 에 기존 API 키 검사를 적용해야 한다.
- **FR-008**: 시스템은 설정으로 켰을 때만 탐지기 기본 등급을 최종 등급에 상향으로만 반영해야 한다.

## Key Entities

- **탐지기(detector)**: id · name · description · keywords · sample_path · sample_sha256 · default_grade · status(draft/active/disabled) · created_at · approved_at.
- **시험 결과(test run)**: detector id · positive prob/rank · negatives · confused_with · warnings · policy_version.
- **custom 분류체계 파일**: NAME · QUESTION · NODES[ID, TITLE, DESCRIPTION, + DEFAULT_GRADE · KEYWORDS].
- **이력(detector_history)**: detector id · action · at · by · before/after 지문.

## Success Criteria

- **SC-001**: 개발자 도움 없이 API 호출 3번(등록 · 시험 · 승인)으로 새 문서유형이 판정에 반영된다.
- **SC-002**: 등록 전 시험 응답이 문서 3건 기준 1분 안(VLM 판정 시간 포함, 측정 기록).
- **SC-003**: 승인 · 끄기 때마다 `policy_version` 이 바뀌고 `/statistics/changes` · 재분류 미리보기에 잡힌다.
- **SC-004**: 기존 택소노미 · 텍스트 판정 시험(`test_taxonomy.py`, `test_text_api.py`) 회귀 없음.

## Assumptions

- custom 분류체계 판정은 기존 택소노미 엔진(VLM 8085 logits 다지선다)을 그대로 쓴다.
- 탐지기 수는 1단계에서 9개 이하로 충분하다.
- 관리 API 사용자는 운영자(API 키 보유)다.

## 불명확한 점

- [NEEDS CLARIFICATION: 탐지기 기본 등급을 최종 등급에 반영(상향)할지, 표시 · 검토 사유로만 쓸지? 설계는 설정으로 고르게 했고 기본은 '표시만'입니다.]
- [NEEDS CLARIFICATION: 첫 고객 적용 때 탐지기를 10개 넘게 등록할 가능성이 있나요? 있으면 2단 묶음을 1단계에 넣어야 합니다.]
