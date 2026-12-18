# Feature Specification: 고객 이미지 유형 few-shot 등록 (1단계 — 사진 판정 보강)

- **Feature ID**: MD-022 · **폴더**: `specs/MD-022-image-fewshot-examples/`
- **작성일**: 2026-12-18 · **상태**: Draft
- **기준 커밋**: `9cbfe52` (cli_decide, 맥북 로컬)
- **입력(백로그 요약)**: 기관 고유 양식 · 장비 · 시설 사진 같은 이미지 유형을 예시 이미지 묶음으로 등록하면, 새 이미지와의 유사도를 VLM 판정의 추가 신호로 쓴다. 고정 IMAGE_RULES 로 못 잡는 고객 고유 대상을 고객이 직접 보강한다. (Netskope Train Your Own Classifier: 양성 이미지 최소 20장, 음성 데이터 추가.)
- **검토 의견 반영(12-18)**: 조건부 권장. 지금 이미지 판정은 `vlm_classifier.classify_image_with_rules()` 가 `cso_policy.yaml IMAGE_RULES` 고정 규칙으로만 한다. 이미지 임베딩 모델은 코드에 없어 **오프라인 반입 · 라이선스 확인이 선행 조건**이다(→ T001 조사 결과 research.md: DINOv2-B/14 기본 · SigLIP2-B/16 비교, transformers 로 적재, 12-18 사용자 승인). 프롬프트에 힌트를 넣을 자리(`vlm_prompt.py`, `rules_override`)는 있다. **1단계 = 사진(이미지 파일) 판정만.** 동영상 장면 · CAD 미리보기 재사용은 2단계.

## User Scenarios & Testing

### User Story 1 — 예시 폴더 등록과 유사 이미지 힌트 (Priority: P1)

운영자가 `config/image_examples/레이더장비/positive/` 에 기관 장비 사진 20장, `negative/` 에 헷갈리는 일반 사진 몇 장과 `meta.yaml`(이름 · 기본 등급 · 설명)을 두고 다시 읽으면, 새 사진이 그 유형과 충분히 비슷할 때 VLM 프롬프트에 "유사 예시 유형: 레이더장비(기본 S)" 힌트가 들어가고 결과 근거에 유사도가 남는다.

**Why this priority**: 고정 규칙에 없는 기관 고유 대상을 놓치는 문제를 바로 줄이고, 고객이 코드 없이 보강하게 한다.

**Independent Test**: 시험 예시 폴더(양성 5 · 음성 3, 원문 없는 합성 이미지)로 양성과 비슷한 사진을 분류 → `rationale.fewshot = {type:"시험유형", sim:…, neg_sim:…, applied:true}` 이고 VLM 요청 본문에 힌트 문장이 들어 있다. 무관한 사진은 `applied:false`.

**Acceptance Scenarios**:
1. **Given** 예시 유형 1개 등록, **When** `/classify` 로 비슷한 사진, **Then** 유사도가 문턱 이상이고 음성보다 충분히 높으면 힌트가 IMAGE_RULES 뒤에 붙고 `rationale.fewshot.applied = true`.
2. **Given** 같은 상황 + `FEWSHOT.RAISE_GRADE: true`, **When** VLM 판정이 O, **Then** 최종 등급 = max(O, 유형 기본 S) = S, review_reason `fewshot_raise`.
3. **Given** 무관한 풍경 사진, **When** 분류, **Then** 힌트 없음, 판정 결과는 기능 끔일 때와 같음.
4. **Given** 기능 끔(기본), **When** 분류, **Then** 모델 적재 · 임베딩 계산을 하지 않는다.

### User Story 2 — 예시 묶음 사전 점검 (Priority: P2)

운영자가 `tools/fewshot_check.py` 로 예시 묶음을 점검하면, 유형별 양성 내부 유사도, 음성과의 분리도, 다른 유형과의 혼동, 장수 부족 경고가 나온다.

**Why this priority**: 예시 품질이 나쁘면 오탐이 늘어난다. 배포 전 점검이 필요하지만 US1 이 먼저 있어야 의미가 있다.

**Independent Test**: 양성 3장(최소 장수 미만) 유형 → `TOO_FEW_POSITIVE` 경고, 두 유형 예시가 거의 같은 사진 → `CONFUSED` 경고.

### User Story 3 — 정책 버전 · 이력 (Priority: P2)

예시 폴더가 바뀌면 정책 버전이 바뀌어 재분류 미리보기(MD-006)에 잡힌다.

**Independent Test**: 양성 사진 1장 추가 후 `/policy/reload` → `policy_version` 변경, 구성 요소 `image_examples` 지문 변경.

### Edge Cases

- 임베딩 모델 파일이 없음(반입 전) → 기능 켬이어도 시작 로그 오류 + 기능 자동 끔(판정은 계속).
- 예시 이미지가 HEIC 등 못 여는 형식 → 그 파일만 건너뛰고 점검 경고.
- 개인정보 사진(얼굴)을 예시로 등록 → 예시 폴더는 고객 내부 보관, 임베딩 캐시만 만들고 외부 전송 없음. 설명서에 주의.
- 같은 사진이 두 유형 양성에 모두 있음 → 점검 `CONFUSED`, 판정 때는 유사도 높은 쪽 하나만 힌트.
- 내용 우선 규칙: IMAGE_RULES 가 C 인데 유형 기본 S → 상향만 하므로 C 유지.

## Functional Requirements

- **FR-001**: 시스템은 폴더 구조(유형 / positive · negative / meta.yaml)로 이미지 유형 예시를 읽어야 한다.
- **FR-002**: 시스템은 예시 임베딩을 미리 계산해 캐시하고, 폴더 지문이 바뀌면 다시 계산해야 한다.
- **FR-003**: 시스템은 새 이미지와 유형별 양성 top-k 평균 유사도 · 음성 최대 유사도를 구해, 문턱과 차이 기준을 모두 넘을 때만 힌트를 적용해야 한다.
- **FR-004**: 시스템은 힌트를 VLM 판정 프롬프트(IMAGE_RULES 뒤)에 덧붙이고, 판정 방식(첫 토큰 A/B/C 확률)은 바꾸지 않아야 한다.
- **FR-005**: 시스템은 설정으로 켰을 때만 유형 기본 등급을 상향으로 반영해야 한다.
- **FR-006**: 시스템은 결과 근거에 유형 · 유사도 · 음성 유사도 · 적용 여부를 남겨야 한다.
- **FR-007**: 시스템은 예시 폴더를 정책 버전 구성 요소로 등록해야 한다.
- **FR-008**: 시스템은 기능 끔일 때 모델을 적재하지 않아야 한다.

## Key Entities

- **이미지 유형(example type)**: 이름 · 기본 등급 · 설명 · 양성 이미지들 · 음성 이미지들.
- **임베딩 캐시**: 유형 · 파일 sha256 · 벡터 · 모델 이름 · 폴더 지문.
- **few-shot 근거**: type · sim · neg_sim · applied · raised.

## Success Criteria

- **SC-001**: 고객 고유 대상 시험 표본(유형당 양성 평가 사진 10장 이상)에서 기능 켬이 끔보다 기대 등급 적중 수를 늘리고, 무관 사진 표본의 등급 변화(오탐)는 측정해 보고한다.
- **SC-002**: 이미지 1장당 추가 시간(임베딩 + 비교) 측정 기록 — VLM 판정 시간 대비 비율로 보고.
- **SC-003**: 기능 끔일 때 기존 이미지 시험(`image_e2e_test.py`) 결과 · 시간 변화 없음.

## Assumptions

- 임베딩 모델(DINOv2-B/14 기본, SigLIP2-B/16 비교 후보 — 둘 다 Apache-2.0, transformers 로 로컬 적재)을 오프라인 반입할 수 있고 라이선스가 납품에 맞다 — Phase 0(T001)에서 확인, 속도 실측만 남음.
- 예시는 고객이 마련한다(유형당 양성 20장 권장, Netskope 최소 장수 참고).
- 1단계 판정 대상은 이미지 파일만.

## 불명확한 점

- [NEEDS CLARIFICATION: 첫 적용 고객과 예시 유형 후보(장비 · 시설 · 양식 등)가 정해져 있나요? 평가 표본(SC-001)을 그 유형으로 만들어야 합니다.]
- [NEEDS CLARIFICATION: 유형 기본 등급을 최종 등급에 반영(상향)할지, 힌트만 줄지? 설계 기본값은 '힌트만'입니다.]
