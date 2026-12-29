# Tasks: 구간(문단)별 등급 표시 + 부분공개 가림 사본

- **Feature ID**: MD-042 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-29 · **상태**: 끝 (22/22)
- **기준 커밋**: cli_decide `5ba2c94`
- **백로그 ID**: MD-042
- **MVP**: Phase 1 · 2 · 3 (US1 구간 목록 API) — 이것만으로 담당자가 구간 위치를 확인할 수 있다.

## Phase 1: Setup

- [x] T001 settings.yaml 에 `SECTION_VIEW` 절 추가(ENABLED false · REDACT_GRADES [C, S] · INCLUDE_WEAK true · PLACEHOLDER_ITEM "[비공개 {item}호]" · PLACEHOLDER_GRADE "[비공개 {code}등급]" · OUTPUT_DIR "data/section_copy" · ALLOW_REJUDGE true) — moai_decide/config/settings.yaml
- [x] T002 [P] 합성 긴 문서 생성기: hwpx · docx · txt 각 4건, 문단별 정답 등급 표(C · S 문단이 앞 · 가운데 · 뒤, 겹침 경계 포함) — moai_decide/tests/make_section_samples.py

## Phase 2: Foundational

- [x] T003 [P] 구간 상태 판정 · 묶음 · 겹침 합집합 단위 시험(저장된 chunks 모양을 그대로 넣어 봄) — moai_decide/tests/test_section_view.py
- [x] T004 구간 요약에 `status`(form_skipped) 칸을 남기고, `judge_document` 에 전 구간 판정 인자(early_stop 끄기) 추가 — 기존 결과는 칸이 없으면 judged 로 읽음 — moai_decide/src/classifier/text_chunk_judge.py
- [x] T005 `section_view.py` 뼈대: settings 병합, `build_sections(result, settings)`, `merge_ranges()`, `redaction_spans()` — moai_decide/src/server/section_view.py
- [x] T006 [P] 자리표시 문구 함수 공개 `placeholder_text(code, item, settings)` (MD-038 과 같은 규칙) — moai_decide/src/server/evidence_redact.py

## Phase 3: User Story 1 — 구간별 등급 목록 (P1) 🎯 MVP

- [x] T007 [US1] 시험 먼저: `/sections` 200 · 409(NO_SECTIONS · 하위 문서) · 503(꺼짐) · 404, 응답에 구간 글 없음, stopped_early → coverage partial — moai_decide/tests/test_section_view.py
- [x] T008 [P] [US1] 스키마 `SectionsResponse` · `Section` · `SectionRange` — moai_decide/src/server/schemas.py
- [x] T009 [US1] `GET /results/{request_id}/sections` 라우트 + 머리말 라우트 목록 갱신, MD-038 채널 가림 통과 — moai_decide/src/server/app.py
- [x] T010 [US1] `estimate_items=true`: 원본 다시 뽑기 → C · S 구간 글만 `ItemEstimator.estimate()` 로 참고 호수(등급 불변) — moai_decide/src/server/section_view.py
- [x] T011 [US1] 합성 20건으로 SC-001(저장값과 20/20 일치) · SC-006(0.5초) 측정 스크립트 — moai_decide/tests/test_section_view.py

## Phase 4: User Story 2 — txt 가림 사본 (P2)

- [x] T012 [US2] 시험 먼저: 누출 0(정답 C · S 문단 글이 사본에 없음) · O 문단 보존 95% · 원본 해시 불변 · SOURCE_CHANGED · PARTIAL_COVERAGE · 덮어쓰기 금지(_2) · 출력 폴더 밖 거절 · FORMAT_NOT_SUPPORTED — moai_decide/tests/test_section_view.py
- [x] T013 [P] [US2] 스키마 `RedactedCopyRequest` · `RedactedCopyResponse` — moai_decide/src/server/schemas.py
- [x] T014 [US2] 원본 검증(validate_source_path · 해시 · 다시 뽑은 길이 · 파서 버전) — moai_decide/src/server/section_view.py
- [x] T015 [US2] 가림 · 머리말 · 파일 쓰기(is_output_dir_allowed · is_path_inside_dir · 이름 충돌 _N) — moai_decide/src/server/section_view.py
- [x] T016 [US2] `rejudge_all` 경로: 전 구간 다시 판정 → 새 결과 저장 → 사본 — moai_decide/src/server/section_view.py
- [x] T017 [US2] `POST /results/{request_id}/redacted-copy` 라우트 + 검토 이력(action redacted_copy, 글 · 해시 없음) — moai_decide/src/server/app.py

## Phase 5: User Story 3 — 웹 화면 (P3)

- [x] T018 [US3] 결과 상세 구간 띠(C 빨강 · S 주황 · O 회색 · 판정 안 함 빗금) · 요약 · 사본 단추(원본 없으면 비활성) — moai_decide/src/web/app.js · moai_decide/src/web/style.css
- [x] T019 [US3] 웹 화면 수동 확인(합성 3건) 결과를 보고서에 기록 — report/구간보기_평가보고서_<날짜>.md

## Phase 6: Polish

- [x] T020 [P] 로그 · 이력 · 응답에 구간 글이 없는지 자동 검사(SC-005), 기존 시험 묶음 회귀(test_doc_chunks · test_evidence_redact · test_triage) — moai_decide/tests/test_section_view.py
- [x] T021 [P] 평가 보고서(SC-001~006, 과다 가림률, 남는 글자 수) — report/구간보기_평가보고서_<날짜>.md
- [x] T022 [P] 사용설명서(켜는 법 · 두 API · 사본은 초안이라는 안내 · 2단계 docx · hwpx 계획) — report/구간보기_사용설명서_<날짜>.md

## 의존 관계

- T001 → T005 → (T007~T011) → (T012~T017) → T018
- T004 는 T010(estimate) · T016(rejudge) 앞
- T006 은 T015 앞
- [P] 표시 작업은 같은 Phase 안에서 동시에 할 수 있음

## 합계

- 작업 22개 (MVP T001~T011 = 11개)
- 예상 공수: MVP 1.5MD · US2 1.5MD · US3 · Polish 1MD → 1단계 합계 약 4MD (백로그 1단계 2~3MD + 웹 화면 · 평가 포함). docx · hwpx 사본(2단계)은 별도 1.5~2MD.

## 구현하며 달라진 것 (2026-12-29)

- T006: 자리표시 함수는 evidence_redact.py 가 아니라 section_view.py 에 둠
- 가린 구간 바로 옆 구간에 민감 신호가 조금이라도 있으면 함께 가림 (`NEIGHBOR_MIN_P`). 첫 측정에서 문단 끝 문장이 12건 중 5건에 남아 더한 규칙
- 앞부분 전체(기준 판정)만 민감하면 그 앞부분을 통째로 가림. 민감 문서인데 가릴 구간이 없으면 409 NOTHING_TO_REDACT
- 비밀값 탐지(MD-044)가 켜져 있으면 공개 구간의 비밀값도 가림
- T011: 20건 대신 24건으로 잼
