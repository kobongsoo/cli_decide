# Feature Specification: 기밀 원본 지문 등록 + 파생 문서 등급 상속

- **Feature ID**: MD-027 · **폴더**: `specs/MD-027-source-fingerprint/`
- **작성일**: 2026-12-22 · **상태**: 구현 완료 · 기본 꺼짐 (2026-12-22, SC-002 는 우리 양식 문구를 등록했을 때만 통과)
- **기준 커밋**: cli_decide `cf12b7a` (맥북 로컬, 2026-12-22 확인)
- **백로그 ID**: MD-027
- **입력(백로그 원문 요약)**: 담당자가 등록한 기밀 원본(사업계획서 · 설계 원본 · 계약서 등)의 추출 텍스트로 지문(MinHash/winnowing)을 만들어 두고, 새 문서가 일정 비율 이상 겹치면 원본 등급 이상으로 확정한다. 원문은 저장하지 않고 지문만 보관하며, 근거에 일치 원본 ID 와 겹침 비율을 남긴다. 근거: Palo Alto Enterprise DLP IDM(추출 텍스트로 지문 생성, 원본 복원 불가, 정형 양식 · 특정 계약 · IP 문서에 적합). moai_decide 는 sha256 완전 일치만 처리(MD-013 의미 군집과는 별개). 기대 효과: 원본을 조금 고친 파생본 · 발췌본을 LLM 판정과 무관하게 잡아 C 과소분류 방지. 구현 방안: `src/policy/fingerprint_store.py`(datasketch MinHash LSH, 5-gram 문자 shingle, 지문만 SQLite), `POST/GET/DELETE /fingerprints`, 파이프라인 앞단 LSH 조회 → 겹침 ≥ `FINGERPRINT.MATCH_RATIO`(0.3) 면 max(원본 등급, 내용 판정) · `review_reason=fingerprint_match`, 지문 목록 지문을 policy_version 에 포함. 선행: 지문 등록 권한 · 감사(MD-003 승인 흐름), 파생본 평가셋, datasketch 라이선스(MIT).
- **검토 반영(2026-12-22)**: 조건부 권장, 5~6MD.
  - 지금 있는 것: 본문 해시 `content_sha256`(MD-002) · `GET /label/by-hash/{sha256}` — **완전히 같은 파일만** 찾는다. 지문 · MinHash 코드는 없다.
  - 등록 · 승인 흐름의 본보기가 이미 있다: 사용자 정의 탐지기(MD-021) `src/server/detectors.py` `DetectorStore` — `POST /detectors` → `/test` → `/approve` → `/disable`, 변경 이력(`detector_history`), 최종 등급 출처 `grade_source: detector`, 트리아지 `REVIEW_DETECTOR_RAISE`. → **지문도 같은 모양**(등록 → 승인 → 사용 · 끄기 · 이력)으로 만든다.
  - 의존성: datasketch 대신 **표준 라이브러리(hashlib)로 MinHash · LSH 를 작게 구현**한다(지문 수천 건 규모, 라이선스 · 반입 검토 불필요). 규모가 커지면 2단계에서 datasketch(MIT) 검토.
  - 겹침 비율의 뜻을 분명히 한다: **새 문서 shingle 중 원본에 있는 비율(포함률, containment)** 과 Jaccard 를 함께 계산하고, 판정은 포함률로 한다(발췌본은 Jaccard 가 낮아도 포함률이 높음).
  - 위험: 공통 양식(공문 머리 · 계약서 표준 조항)끼리의 오탐. → 등록 때 **공통 문구 제외 목록(양식 지문)** 과 최소 길이, 등록 전 시험(`/test`)으로 기존 결과와 얼마나 겹치는지 미리 본다.
  - 긴 문서는 지금 앞 1,500자만 추출된다(MD-026 검토). 지문은 **전체 글**로 만들어야 하므로 MD-026 의 `extract_text(keep_spans=True)`(자르지 않는 추출)를 함께 쓴다. MD-026 보다 먼저 구현하면 이 추출 부분만 먼저 만든다.

- **구현 때 달라진 점(2026-12-22)**: FR-001 · FR-002 · FR-004 의 MinHash · LSH 는 발췌본을 놓쳐(0/10) **비밀값을 섞은 해시 표본 스케치**로 바꿨다. `SHINGLE_CHARS` 는 7, `NUM_PERM` · `LSH_BANDS` 대신 `SAMPLE_MODULUS` · `HASH_KEY` · `MAX_PAGES`. 까닭은 `plan.md` Phase 0 결과, 측정은 `doc/원본지문_평가보고서_20261222.md`.

> 이 문서의 응답 예시 값은 설명용이며 실측이 아니다.

## User Scenarios & Testing

### User Story 1 — 원본 지문 등록 · 승인 (Priority: P1)
보안 담당이 기밀 원본 파일(또는 이미 분류한 결과의 `request_id`)과 등급 · 사유를 주면, 서버가 전체 글에서 지문을 만들어 **승인 대기**로 저장한다. 승인자가 승인하면 사용 중이 된다. 원문은 저장하지 않는다.

**Why this priority**: 지문이 있어야 탐지가 된다. 등록 자체가 '이 문서는 C' 라는 강한 정책이라 승인이 필요하다(MD-003 원칙).

**Independent Test**: 시험 문서 1건 등록 → DB 에 지문(해시 숫자 목록) · 등급 · 사유 · 등록자 · 상태 pending, 원문 글 · 파일 경로 외 본문 조각이 DB 에 없음. 승인 → active, 이력 2줄.

**Acceptance Scenarios**:
1. **Given** 기밀 사업계획서.docx(본문 12,000자), **When** `POST /fingerprints {path, grade: "C", reason: "2027 사업계획 원본", registered_by}`, **Then** `{id: "fp_…", status: "pending_approval", shingle_count: …, sha256: …}`, DB 에 본문 글 없음.
2. **Given** pending 지문, **When** `POST /fingerprints/{id}/approve {approver}`, **Then** status active, 정책 지문(policy_version)이 바뀐다.
3. **Given** 본문이 `MIN_CHARS`(기본 300자)보다 짧은 파일, **When** 등록, **Then** 400 "지문을 만들기에 글이 짧음".
4. **Given** 등록자와 승인자가 같음, **When** approve, **Then** `REQUIRE_SEPARATE_APPROVER=true` 면 거부.

### User Story 2 — 파생본 탐지 · 등급 상속 (Priority: P1)
사용 중인 지문이 있으면, 문서 분류 때 새 문서 글로 지문 후보를 찾고 포함률이 문턱 이상이면 최종 등급을 **max(원본 등급, 내용 판정)** 으로 올린다. 근거에 일치 원본 ID · 포함률을 남기고 검토 목록에 보낸다. 내용 판정 확률은 바꾸지 않는다.

**Why this priority**: 기능의 목적 그 자체. US1 과 함께 MVP.

**Independent Test**: 원본 등록 · 승인 → 원본에서 표 2개를 고치고 제목을 바꾼 파생본 분류(가짜 LLM 은 O) → `final_grade C`, `grade_source: fingerprint`, `fingerprint: {id, containment ≥ 0.3}`, `review_reason: fingerprint_raise`, `probs` 는 가짜 LLM 값 그대로.

**Acceptance Scenarios**:
1. **Given** 원본 C 지문, 파생본(원본 문장 70% 포함, 앞 1,500자는 평범), **When** 분류, **Then** `code` · `probs` 는 내용 판정(O) 그대로, `final_grade: "C"`, `grade_source: "fingerprint"`, `fingerprint: {id, name, containment: 0.7, jaccard: …}`.
2. **Given** 원본에서 한 쪽만 발췌한 문서(새 문서 글의 대부분이 원본에 있음), **When** 분류, **Then** 포함률이 높아 C 로 상속.
3. **Given** 같은 공문 양식만 공유하는 무관 문서, **When** 분류, **Then** 양식 문구 제외 뒤 포함률이 문턱 아래 → 상속 없음.
4. **Given** 내용 판정이 이미 C, **When** 지문도 일치, **Then** 최종 C, `grade_source: content`, `fingerprint` 칸은 참고로 남김.
5. **Given** 기능 끔(기본) 또는 사용 중 지문 0, **When** 분류, **Then** 지금과 같음.

### User Story 3 — 등록 전 시험 · 목록 · 끄기 (Priority: P2)
`POST /fingerprints/{id}/test` 는 지난 결과 중 표본(또는 주어진 파일 목록)과의 포함률 상위를 보여 오탐 위험을 미리 알린다. `GET /fingerprints` 목록, `POST /fingerprints/{id}/disable`, 이력 조회.

**Why this priority**: 운영 안전장치. 탐지(P1)가 먼저.

**Acceptance Scenarios**:
1. **Given** pending 지문, **When** `/test {paths:[…]}`, **Then** 파일별 포함률 · 문턱 넘음 여부 · 경고(`many_matches` — 무관 문서 표본의 10% 이상이 넘음).
2. **Given** active 지문, **When** disable, **Then** 다음 분류부터 쓰지 않고 policy_version 이 바뀐다. 지문 자체는 이력과 함께 남는다(DELETE 는 지문 해시까지 지움 — 감사 기록은 남김).

### Edge Cases
- 원본이 스캔 PDF(OCR) → OCR 글로 지문, 등록 응답에 `source: ocr` 표시(OCR 오차로 포함률이 낮게 나올 수 있음).
- 새 문서가 매우 짧음(MIN_CHARS 미만) → 지문 조회 안 함(짧은 글은 우연 겹침이 큼).
- 한 문서가 지문 여러 개와 일치 → 등급 높은 것, 같으면 포함률 높은 것 하나를 근거로, 나머지는 `fingerprint.others` 에 ID 만.
- 컨테이너(압축 · 메일) 하위 문서 → 하위마다 조회(문서 경로를 타므로 자동).
- 한글 띄어쓰기 · 줄바꿈 · 표 서식 차이 → 정규화(공백 압축 · NFC · 숫자 그대로) 뒤 shingle.
- 지문 DB 가 깨짐 → 기능만 끄고 경고(분류는 계속).

## Requirements

### Functional Requirements
- **FR-001**: `settings.yaml` 새 절 `FINGERPRINT`(ENABLED=false · DB_PATH · SHINGLE_CHARS=5 · NUM_PERM=128 · LSH_BANDS · MATCH_CONTAINMENT=0.3 · MIN_CHARS=300 · BOILERPLATE_FILE · REQUIRE_SEPARATE_APPROVER).
- **FR-002**: 지문 = 정규화한 전체 글의 문자 n-gram shingle 해시 집합에서 만든 MinHash 서명 + LSH 밴드 키. **원문 · shingle 글은 저장하지 않는다**(해시 숫자만).
- **FR-003**: `POST /fingerprints`(path 또는 request_id, grade, reason, registered_by) → pending. `POST /fingerprints/{id}/approve` · `/disable` · `DELETE /fingerprints/{id}` · `GET /fingerprints` · `GET /fingerprints/{id}/history`.
- **FR-004**: 분류 때(문서 경로, 기능 켬, active ≥ 1) LSH 로 후보를 찾고, 후보마다 포함률(새 문서 shingle 중 원본 서명과 겹치는 추정 비율)과 Jaccard 를 계산한다.
- **FR-005**: 포함률 ≥ 문턱이면 최종 등급 = max(원본 등급, 내용 판정 등급). `code` · `probs` · `confidence` 는 바꾸지 않는다(logits 확률 유지).
- **FR-006**: 응답 `fingerprint`(새 칸): `{id, name, grade, containment, jaccard, others:[id]}`, `grade_source: fingerprint`(상향했을 때).
- **FR-007**: 트리아지 사유 `fingerprint_raise`(설정 `TRIAGE.REVIEW_FINGERPRINT_RAISE`, 기본 true) — 상향한 결과를 검토 목록에.
- **FR-008**: 공통 문구 제외 파일(BOILERPLATE_FILE)의 문장 shingle 은 등록 · 조회 모두에서 뺀다.
- **FR-009**: active 지문 목록(ID · 등급 · 상태)의 지문을 정책 지문(MD-006)에 넣는다.
- **FR-010**: 등록 · 승인 · 끄기 · 지우기는 이력에 누가 · 언제 · 무엇을 남긴다.

### Key Entities
- **원본 지문**: id · 이름 · 등급 · 사유 · 상태(pending_approval | active | disabled) · 서명(정수 배열) · LSH 키 · shingle 수 · 원본 sha256 · 등록자 · 승인자 · 시각.
- **지문 일치**: 원본 id · 포함률 · Jaccard · 상향 여부.
- **지문 이력**: 지문 id · 동작 · 사람 · 시각 · 사유.

## Success Criteria
- **SC-001**: 파생본 평가셋(원본 10건 × 변형 4종: 표 수정 · 문단 삭제 · 발췌 · 제목 · 서식 변경 = 40건)에서 원본 등급 상속 **36/40(90%) 이상**.
- **SC-002**: 무관 문서 100건(같은 양식 공유 30건 포함)에서 잘못 상속 **2건 이하**.
- **SC-003**: 지문 1,000개일 때 문서 1건 조회 추가 지연 p95 **50ms 이하**(LLM 판정 시간 제외).
- **SC-004**: DB 를 열어도 원본 글을 복원할 수 없다 — 저장 칸이 해시 숫자뿐임을 시험으로 확인.
- **SC-005**: 기능 끔 · 지문 0 일 때 결과가 지금과 같다(회귀 0).

## Assumptions
- 평가셋은 합성 · 공개 문서로 만든다(가짜 정보).
- 등록은 보안 담당 몇 명이 하는 관리 API 다. 인증은 지금 서버의 관리 API 와 같은 방식을 따른다.
- 이미지 · CAD 원본의 지문(이미지 해시)은 범위 밖이다. 글이 있는 문서만.

## Clarifications (2026-12-22, 스펙 추천안대로 정함 — 사용자가 바꾸면 고친다)
1. 지문 일치는 등급을 **올리기만** 한다. 원본이 S 이고 내용 판정이 C 면 C 를 유지한다.
2. 등록자와 다른 승인자를 **기본으로 요구**한다(`REQUIRE_SEPARATE_APPROVER: true`). 1인 운영 고객은 설정으로 끈다.
3. 포함률 0.3 에서 시작해 평가셋으로 조정한다. **놓침을 더 피하고**, 올린 결과는 모두 검토 목록에 보낸다.

## 처음 확인 질문 (위에서 정함)
1. 상향만 할지: 지문 일치로 **등급을 올리기만** 하고(추천), 원본이 S 인데 내용 판정이 C 면 C 유지 — 맞는지?
2. 등록 승인: 등록자와 다른 승인자를 **꼭 요구**할지(추천: 기본 true, 1인 운영 고객은 설정으로 끔)?
3. 문턱 기본값: 포함률 0.3(백로그)으로 시작해 평가셋으로 조정 — 발췌본(짧은 문서가 원본의 일부)과 양식 오탐 중 **어느 쪽을 더 피할지**? (추천: 과소분류 방지가 목적이므로 놓침을 더 피함, 대신 상향 결과는 모두 검토 목록)
