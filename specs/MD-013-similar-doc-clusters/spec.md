# Feature Specification: 유사 문서 군집 + 대표 확정 등급 전파

- **Feature ID**: MD-013 · **폴더**: `specs/MD-013-similar-doc-clusters/`
- **작성일**: 2026-12-22 · **상태**: 구현됨 (기본 끔) — 측정 끝 : 문턱 0.70 에서 SC-001 · 002 통과, **SC-003 미달**(40%). 켜기는 사용자 확인 (doc/유사문서군집_평가보고서_20261222.md)
- **기준 커밋**: cli_decide `cf12b7a` (맥북 로컬, 2026-12-22 확인)
- **백로그 ID**: MD-013
- **입력(백로그 원문 요약)**: 판정 · 임베딩이 끝난 문서를 의미가 비슷한 군집으로 묶고, 담당자가 군집 대표 몇 건만 확인하면 그 등급을 군집 전체에 전파한다. 개별 내용 판정이 더 높으면 상향을 유지하고, 전파된 결과는 검토 사유로 표시한다. 근거: Concentric AI Semantic Intelligence(파일 1건에 라벨 → 유사 파일 전체 자동 태깅, 파일별 유사 파일 목록), Cyera Data Security Topics. moai_decide 는 sha256 완전 중복만 제거. 기대 효과: N2SF 초기 대량 분류 때 검토 건수 대폭 절감, 판정 일관성. 구현 방안: bge-m3 임베딩을 result_store 에 저장, `src/server/cluster.py` HDBSCAN(또는 유사도 임계) 군집, `GET /clusters` · `POST /clusters/{id}/confirm`(대표 등급 확정 → 전파, max(전파 등급, 내용 등급)), `review_reason=cluster_propagated`, 군집 단위 표본 점검. 선행: Phase 5 임베딩, MD-003 검토 워크플로. 12-15 동향의 '유사 문서 ≠ 동일 등급' 반론 → 전파는 상향만 자동, 하향은 승인.
- **검토 반영(2026-12-22)**: 조건부 권장, 8~10MD → **1단계 6MD**.
  - 임베딩이 없다: `settings.yaml` 에 `MODELS.EMBEDDING_MODEL: "BAAI/bge-m3"` 이름과 `EMBEDDING.USE_EMBEDDING: false` 만 있고, 글 임베딩을 만드는 코드 · 모델 폴더(`models/` 비어 있음)는 없다(이미지 예시 MD-022 의 이미지 임베딩만 있음). 결과 DB(`classify_results`)에도 벡터 칸이 없다. → **선행 작업으로 '분류 때 임베딩 저장(선택)'** 을 이 스펙 안에 넣는다.
  - 검토 · 승인 흐름은 있다(MD-003 완료): `POST /results/{id}/review` · `/approve`, `TRIAGE.DOWNGRADE_NEEDS_APPROVAL: true`(하향은 승인 뒤), `review_history`. → 전파는 **이 흐름을 그대로 호출**한다(새 등급 변경 경로를 만들지 않음).
  - 의존성: HDBSCAN(scikit-learn) 대신 1단계는 **코사인 유사도 문턱 + 연결 요소(같은 군집이면 대표와 유사도 ≥ 문턱)** 로 표준 라이브러리 + numpy 범위에서 한다(numpy 가 이미 있는지 Phase 0 확인). 문서 수만 건 규모는 2단계.
  - 1단계 범위: **이미 분류된 결과 묶음(batch_id · system_id · 기간)을 골라 군집 만들기 → 보기 → 대표 확정 → 전파**. '앞으로 들어오는 유사 문서 자동 태깅'(Concentric 방식)은 2단계.
  - 임베딩에 쓰는 글: 지금 판정에 쓴 글(앞 1,500자, MD-026 전)과 같다. 긴 문서 뒤쪽 차이는 군집에서 보이지 않는다는 한계를 응답 · 설명서에 밝힌다.

> 이 문서의 응답 예시 값은 설명용이며 실측이 아니다.

## User Scenarios & Testing

### User Story 1 — 분류 결과 묶음을 군집으로 묶어 보기 (Priority: P1)
운영자가 임베딩 저장을 켜고 문서를 분류해 두면, `POST /clusters/build {batch_id 또는 system_id · 기간}` 으로 비슷한 문서끼리 군집을 만들고, `GET /clusters` 로 군집마다 크기 · 대표 후보 3건 · 등급 분포 · 검토 대기 수를 본다.

**Why this priority**: 군집이 있어야 대표 확정이 가능하다. 등급을 바꾸지 않는 읽기 기능이라 위험이 작고 단독으로도 '어디부터 검토할지' 가치가 있다.

**Independent Test**: 가짜 임베딩 서버(글 앞 낱말로 정한 벡터) + 같은 양식 회의록 30건 · 계약서 20건 · 잡다한 10건 결과 → 군집 2개 + 낱개 10, 군집마다 대표 후보 3건(중심에 가까운 순).

**Acceptance Scenarios**:
1. **Given** 임베딩 저장 켬, '주간 공정회의록' 300건 분류됨, **When** `POST /clusters/build {batch_id}`, **Then** `{build_id, clusters: [{id, size: 300, representatives: [3건], grades: {S: 280, O: 20}, needs_review: 37}]}`.
2. **Given** 임베딩이 없는 예전 결과, **When** build, **Then** 그 결과는 `unembedded` 수로만 보이고 군집에 들지 않는다(원문이 없어 지금 다시 만들 수 없음).
3. **Given** 군집 크기가 `MIN_SIZE`(기본 5) 미만, **When** build, **Then** 낱개로 두고 군집을 만들지 않는다.

### User Story 2 — 대표 확정 → 군집 전파 (상향만 자동, 하향은 승인) (Priority: P1)
검토 담당이 군집 대표 N건(기본 3)을 확인하고 `POST /clusters/{id}/confirm {grade, reviewer, representative_ids}` 를 보내면, 군집 구성원마다 **max(확정 등급, 내용 판정 등급)** 을 제안하고: 지금 최종 등급보다 높으면 바로 반영(상향), 낮으면 하향 승인 대기(`pending_approval`)로 둔다. 구성원 모두 `review_reason=cluster_propagated` 와 군집 ID 를 남긴다.

**Why this priority**: 검토 건수 절감이라는 목적 그 자체. US1 과 함께 MVP.

**Independent Test**: 군집 50건(내용 판정 O 40 · S 8 · C 2) → 대표 3건 S 확정 → O 40 은 S 로 상향 반영, S 8 그대로, C 2 는 C 유지(내용이 더 높음), 하향 0. 이력(review_history)에 50줄 중 바뀐 40줄.

**Acceptance Scenarios**:
1. **Given** 군집 300건, 대표 3건 S 확정, **When** confirm, **Then** O 판정 20건은 S 로 올라가고(`final_grade: S`, `grade_source: cluster`), C 판정 문서는 C 유지, 응답에 `{raised: 20, kept: 280, pending_downgrade: 0}`.
2. **Given** 대표 확정 등급 O, 군집에 S 판정 문서 5건, **When** confirm, **Then** 그 5건은 내용이 더 높으므로 S 유지(하향 제안 없음 — max 규칙). 이미 사람이 S→… 로 정한 문서(manual_override)는 건드리지 않는다.
3. **Given** 대표 확정 C, 구성원 중 사람이 이미 S 로 확정한 문서, **When** confirm, **Then** 사람 결정을 덮지 않고 `conflict_manual` 로 목록에만 보인다.
4. **Given** 대표 수가 `MIN_REPRESENTATIVES` 미만, **When** confirm, **Then** 400.
5. **Given** confirm 뒤, **When** `GET /triage/stats`, **Then** 전파로 반영된 건이 `cluster_propagated` 사유로 집계되고, 군집별 표본 점검 비율(`SAMPLE_RATE`)만큼 표본 검토 대상으로 뽑힌다.

### User Story 3 — 군집 단위 표본 점검 · 되돌리기 (Priority: P2)
전파 뒤 군집마다 표본 몇 건을 검토 목록에 올리고, 표본에서 전파 등급이 틀린 것이 나오면 `POST /clusters/{id}/revert` 로 그 군집의 전파 반영을 되돌린다(이력으로).

**Why this priority**: '유사 문서 ≠ 같은 등급' 반론에 대한 안전장치. 전파(P1) 뒤.

**Acceptance Scenarios**:
1. **Given** 전파한 군집, **When** revert, **Then** 전파로 바뀐 결과만 이전 최종 등급으로 돌아가고(하향이 되면 승인 규칙 그대로), 이력에 revert 남음.

### Edge Cases
- 한 문서가 여러 군집 기준에 걸림 → 대표 유사도가 가장 높은 군집 하나에만 넣는다.
- 컨테이너(압축 · 메일)의 하위 문서 → 1단계는 최상위 결과만 군집에 넣는다.
- 이미지 · CAD · 음성 · 동영상 결과 → 1단계 범위 밖(글 임베딩만).
- 군집을 만든 뒤 구성원이 재분류됨(MD-006) → confirm 때 지금 등급으로 다시 계산.
- 임베딩 서버 꺼짐 → 분류는 계속, 그 결과는 unembedded.
- 같은 build 를 두 번 → 새 build_id, 앞 build 의 confirm 기록은 그대로.

## Requirements

### Functional Requirements
- **FR-001**: `settings.yaml` 새 절 `CLUSTER`(EMBED_ENABLED=false · EMBED_URL · EMBED_MODEL · DB_PATH · SIM_THRESHOLD · MIN_SIZE · MIN_REPRESENTATIVES · SAMPLE_RATE · MAX_DOCS_PER_BUILD).
- **FR-002**: EMBED_ENABLED 면 문서 분류 때 판정에 쓴 글의 임베딩을 별도 DB 에 `request_id` 와 함께 저장한다. **글은 저장하지 않는다.**
- **FR-003**: `POST /clusters/build`(batch_id | system_id | 기간, 상한 MAX_DOCS_PER_BUILD) → 군집 목록. 군집 = 유사도 문턱 이상으로 이어진 문서 묶음, 크기 MIN_SIZE 이상.
- **FR-004**: `GET /clusters?build_id=` · `GET /clusters/{id}`(구성원 · 등급 분포 · 대표 후보 · 구성원별 대표와의 유사도).
- **FR-005**: `POST /clusters/{id}/confirm {grade, reviewer, representative_ids}` — 구성원마다 max(확정, 내용 판정) 제안 → 상향은 기존 review 경로로 바로 반영, 하향은 기존 승인 대기, 사람이 이미 정한 문서는 건드리지 않음.
- **FR-006**: 전파된 결과는 `review_reason=cluster_propagated`, `grade_source: cluster`, `cluster: {build_id, id, similarity}` 를 남긴다. 확률 · code 는 바꾸지 않는다.
- **FR-007**: 전파 뒤 군집별 SAMPLE_RATE 만큼 표본을 검토 대기에 올린다.
- **FR-008**: (P2) `POST /clusters/{id}/revert` — 전파 반영만 되돌림.
- **FR-009**: 모든 확정 · 전파 · 되돌리기는 review_history 에 남는다.

### Key Entities
- **문서 임베딩**: request_id · 모델 이름 · 차원 · 벡터 · 만든 시각.
- **군집 빌드**: build_id · 조건 · 문턱 · 시각 · 군집 수.
- **군집**: id · build_id · 구성원(request_id · 대표와 유사도) · 대표 후보 · 등급 분포.
- **군집 확정**: 군집 id · 확정 등급 · 대표 ID · 검토자 · 반영 수(상향 · 유지 · 하향 대기 · 충돌).

## Success Criteria
- **SC-001**: 합성 대량 평가셋(같은 양식 묶음 5종 × 40건 + 잡다한 100건)에서 대표 3건씩 확인으로 **검토 건수가 개별 검토 대비 70% 이상 줄어든다**(검토한 문서 수 ÷ 전체).
- **SC-002**: 전파 뒤 등급이 정답과 다른 문서 비율(군집 안) **5% 이하**, 그중 **하향(과소분류) 자동 반영 0건**.
- **SC-003**: 군집 순도 — 같은 양식 묶음 문서의 90% 이상이 한 군집에 들어간다.
- **SC-004**: 결과 1만 건 build 가 60초 안에 끝난다(임베딩 저장 끝난 뒤, 잠정).
- **SC-005**: 임베딩 저장 끔(기본) · 군집 미사용 시 분류 결과 · 시간 회귀 0.

## Assumptions
- 임베딩은 사내 OpenAI 호환 임베딩 서버(bge-m3 계열)로 만든다. 외부 서버 주소는 거부한다(loopback · 사설망만).
- 평가셋은 합성 문서(가짜 정보)로 만든다.
- 앞으로 들어오는 문서를 기존 군집에 자동으로 붙이는 일, 이미지 · 동영상 군집, HDBSCAN 은 2단계.

## Clarifications (2026-12-22, 스펙 추천안대로 정함 — 사용자가 바꾸면 고친다)
1. 임베딩 서버는 **설정으로 주소만 받는다**(사내 bge-m3 계열 서버와 같이 써도 됨). 모델을 안에 올리지 않는다.
2. 상향 전파는 **바로 반영**한다. 하향은 승인 대기.
3. `ALWAYS_REVIEW_GRADES` 에 있는 등급(C 등)으로는 **전파를 막고** 개별 검토한다(`BLOCK_GRADES`).

## 처음 확인 질문 (위에서 정함)
1. 임베딩 서버: deepagent 가 쓰는 사내 bge-m3-ko 임베딩 서버를 **같이 쓸지**(추천: 설정으로 주소만 받음, 같은 서버여도 됨), moai_decide 안에 모델을 직접 올릴지?
2. 상향 전파를 **바로 반영**(추천, 백로그 '상향만 자동')할지, 상향도 한 번에 승인 버튼을 거칠지?
3. 대표 수 기본값 3건이 고객 검토 규정(예: 'C 는 사람이 모두 확정')과 맞는지 — `ALWAYS_REVIEW_GRADES` 에 C 가 있으면 C 전파는 막을지?(추천: 막고 개별 검토)
