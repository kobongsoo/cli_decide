# Tasks: 파일 내장 기존 라벨 읽기 + 판정 불일치 검토

- **Feature ID**: MD-039 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md) · **작성일**: 2026-12-28
- **기준 커밋**: cli_decide `7e79abc`
- **백로그 ID**: MD-039
- 경로는 `moai_decide/` 기준(보고서만 저장소 `report/`). [P] = 다른 파일이라 함께 할 수 있음.

## Phase 1: Setup

- [x] T001 settings.yaml 에 `EXISTING_LABEL` 절(기본 꺼짐) · `TRIAGE.REVIEW_LABEL_MISMATCH` 추가, 주석 `[bong][날짜] MD-039` — config/settings.yaml
- [x] T002 [P] 시험 파일 생성기: MSIP 속성(지어낸 GUID · 이름, Enabled true/false, 다중 라벨) · LabelInfo.xml · Moai 사본(서명 유효 · 위조) · 암호화 흉내(zip 아님) · 깨진 custom.xml — tests/make_label_samples.py

## Phase 2: Foundational

- [x] T003 시험 먼저: reader 단위 시험(FR-001~004 · 011 · 012, 라벨 ID 우선 매핑, Enabled=false 제외, 상한 초과 · DOCTYPE 거름) — tests/test_existing_labels.py
- [x] T004 `/classify` · `/classify/batch` · `/classify/async` · REPO_SCAN 이 `_classify_and_save` 를 지나는지 확인해 시험 파일 상단 주석에 목록화 — src/server/app.py (읽기만)
- [x] T005 `read_existing_labels` · `compare_labels` 구현 (writer.py 의 상수 · `_find_custom_part` · `detect_protected` 재사용) — src/label/reader.py
- [x] T006 `ClassifyResult.existing_labels` · `existing_labels_note` 칸, None 이면 직렬화에서 제거 — src/server/schemas.py

**Checkpoint**: reader 단위 시험 통과, 기능 꺼짐 상태 응답 불변.

## Phase 3: User Story 1 - 기존 MS 보안 라벨 읽어 보이기 (P1) 🎯 MVP

- [x] T007 [US1] 시험 먼저: `/classify` 응답에 existing_labels(시나리오 1~5) — tests/test_existing_labels.py
- [x] T008 [US1] `_attach_existing_labels(response, response_dict, request)` — 로컬 경로 · 형식 · 켜짐일 때만, 실패해도 분류 계속 — src/server/app.py (`_classify_and_save`, 판정 뒤 · `_triage_for_save` 앞)
- [x] T009 [US1] 결과 저장 · 비동기 콜백에 같은 값이 들어가는지 확인(FR-010) — src/server/app.py · src/server/result_store.py (저장 구조는 결과 JSON 그대로, 고칠 것 없으면 시험만)

## Phase 4: User Story 2 - 불일치면 검토로 (P1) 🎯 MVP

- [x] T010 [US2] 시험 먼저: 시나리오 1~6(lower · higher · same · 더 위험한 사유 우선 · 사람 확정 우선 · 끄기) — tests/test_existing_labels.py
- [x] T011 [US2] `REASON_LABEL_MISMATCH`, `decide_review_status(label_grade=…)` 규칙 2b, `REVIEW_REASONS_BY_RISK` 에서 marking_not_supported 뒤 — src/server/triage.py
- [x] T012 [US2] `_triage_for_save` 에 비교용 최고 등급 전달 — src/server/app.py
- [x] T013 [P] [US2] 사유 문구 `label_mismatch` · 기존 라벨 줄 — src/web/app.js

**Checkpoint (MVP)**: SC-001 · SC-002 · SC-003 측정 가능.

## Phase 5: User Story 3 - 이전 Moai 라벨 · 서명 (P2)

- [x] T014 [US3] 시험 먼저: 서명 유효 · 위조 · 정책 판 차이 · 사이드카(시나리오 1~4) — tests/test_existing_labels.py
- [x] T015 [US3] Moai* 속성 → `verify_bundle`(MoaiLabelJson), `READ_MOAI_TAG` 면 `read_tag` — src/label/reader.py

## Phase 6: User Story 4 - 불일치 모아 보기 (P3)

- [x] T016 [US4] 시험 먼저: GET /results?review_reason=label_mismatch 정렬(higher 먼저) — tests/test_existing_labels.py
- [x] T017 [US4] 같은 사유 안에서 relation=higher 를 앞에 두는 정렬 키 — src/server/app.py (결과 목록 정렬부)

## Phase 7: Polish

- [x] T018 [P] SC-004 시간 측정(파일 100건 중앙값) · SC-005 위조 10건 — tests/test_existing_labels.py
- [x] T019 [P] health · doctor 에 "켜짐 · 매핑 0건" 경고 — src/server/app.py (health) — **2026-12-28: 이 저장소에 doctor 명령이 없어 `/health` 에만 넣음**
- [x] T020 [P] 평가 보고서(SC-001~005, 불일치 비율, 남은 일: PDF XMP · hwpx · DRM 헤더 · URL · 컨테이너 하위) — 기존라벨읽기_평가보고서_YYYYMMDD.md
- [x] T021 [P] 웹 화면 사용설명서에 매핑 채우는 법 한 절 — specs/MD-037-minimal-web-ui/웹화면_사용설명서_* 는 고치지 않고 새 문서 기존라벨읽기_사용설명서_YYYYMMDD.md

## 의존 관계

- T001 · T002 → T003 → T005 → T006 → US1(T007~T009) → US2(T010~T013) → US3 · US4(서로 독립) → Polish
- T013 은 T011 의 사유 이름만 정해지면 병렬 가능

## MVP 범위

US1 + US2 (T001~T013). Office MSIP 라벨을 읽어 보이고, 불일치를 검토 목록에 올린다.

## 합계

- 작업 21개 (MVP 13개)
- 예상 공수: MVP 3MD, 전체 4.5MD (spec 범위 4~5MD 안)
