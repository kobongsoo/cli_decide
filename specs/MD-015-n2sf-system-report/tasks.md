# Tasks: MD-015 정보시스템 단위 등급 집계·N2SF 리포트

- **기준 커밋**: cli_decide `7fe02d4` · **작성일**: 2026-12-17
- 형식: `- [ ] T번호 [P]=병렬 가능 [US#] 설명 — 파일 경로`. 테스트를 구현보다 먼저 쓰고 실패를 확인한다.
- **MVP 범위**: Phase 1~4(US1 태그 + US2 JSON 집계). US1만으로도 "태그가 저장·재분류 유지된다"를 독립 검증할 수 있다.

## Phase 1: Setup
- [x] T001 settings.yaml에 `REPORT_N2SF` 절 추가(SAMPLE_PER_GRADE: 10, MAX_HISTORY: 500, PENDING_POLICY: provisional, ORG_NAME: "", MASK_C_SAMPLES: false) — `moai_decide/config/settings.yaml` (12-17 : `ENABLED: true`, `EXCLUDE_SOURCE_TYPES: ["text"]` 추가 — MD-014 텍스트 결과는 집계에서 뺌)
- [x] T002 [P] 시험용 픽스처: 임시 DB 경로로 `ResultStore` 생성, 시스템 2개·문서 20건·검토/하향 이력 주입 헬퍼 — `moai_decide/tests/test_n2sf_report.py`

## Phase 2: Foundational
- [x] T003 `ADDED_COLUMNS`에 `("system_id","TEXT")`, `("repository","TEXT")`, `ADDED_INDEX_SQL`에 `idx_system_id` 추가(`[bong][날짜] MD-015` 주석) — `moai_decide/src/server/result_store.py`
- [x] T004 `ClassifyOptions`에 `system_id`·`repository`(Optional, pattern·길이 검증) 추가 — `moai_decide/src/server/schemas.py`

## Phase 3: User Story 1 — 태그 붙이기 (P1) 🎯 MVP
- [x] T005 [P] [US1] 테스트: 마이그레이션(컬럼 자동 추가·기존 행 NULL), 태그 저장·조회, 잘못된 태그 422, 태그 없는 요청 결과 불변 — `moai_decide/tests/test_n2sf_report.py`
- [x] T006 [P] [US1] 테스트: 재분류 후 태그 유지(`/reclassify` → 새 결과 system_id 동일) — `moai_decide/tests/test_reclassify.py`에 사례 추가 대신 `test_n2sf_report.py`에 작성(기존 파일 불변)
- [x] T007 [US1] `save_result`에서 `options`의 system_id·repository를 컬럼에 저장, `get_result`·`list_results` 응답에 노출 — `moai_decide/src/server/result_store.py`
- [x] T008 [US1] `/classify`·`/classify/batch`·비동기 작업 저장 경로에서 options 전달 확인(이미 options 전달 시 추가 수정 없음) — `moai_decide/src/server/app.py`, `moai_decide/src/server/job_queue.py` (12-17 : 저장 경로는 그대로, 응답 `ClassifyResponse.system_id · repository` 만 app.py 에서 채움)

## Phase 4: User Story 2 — 시스템별 집계 (P1) 🎯 MVP
- [x] T009 [P] [US2] 테스트: 최신 결과만 집계, final_grade 우선, 미확정은 provisional_grade·pending 건수, 실패 분리, "(미지정)" 묶음, 빈 시스템 → total 0 — `moai_decide/tests/test_n2sf_report.py`
- [x] T010 [US2] `get_system_summary()`·`get_system_aggregate(system_id, repository, since, until, pending_policy)` 구현(GROUP BY SQL, `GRADE_RANK`로 후보 등급) — `moai_decide/src/server/result_store.py`
- [x] T011 [US2] `report_n2sf.build_report()` 중 summary·policy 부분 — `moai_decide/src/server/report_n2sf.py`
- [x] T012 [US2] `GET /reports/n2sf`(JSON, system_id 유무 분기) + 응답 모델 — `moai_decide/src/server/app.py`, `moai_decide/src/server/schemas.py` (12-17 : `format=html·csv` 는 US3 전까지 400)

## Phase 5: User Story 3 — HTML/CSV 리포트 (P2)
- [x] T013 [P] [US3] 테스트: 표본 확률순·상한, 하향 이력(review_history + grade_history 합침) 누락 없음, HTML 이스케이프·4개 절, CSV BOM·머리글, 기간 필터 — `moai_decide/tests/test_n2sf_report.py` (12-17 : 11개 추가 — SQL 현재 등급 식 625조합 대조 포함)
- [x] T014 [US3] `get_grade_samples(system_id, grade, limit)`, `get_lowering_history(system_id, since, until, limit)` — `moai_decide/src/server/result_store.py` (12-17 : + `get_document_rows`(CSV) · `get_model_counts`, 범위 조건은 `_system_scope_where` 하나로 모음)
- [x] T015 [US3] `render_html(report)`(단일 파일·인라인 CSS·`html.escape`·"시스템 등급 후보(사람 확정 필요)" 문구), `render_csv(rows)` — `moai_decide/src/server/report_n2sf.py` (12-17 : 머리에 '이 리포트의 취급 등급', CSV 수식 주입 막기, 머리글 끝에 `status`)
- [x] T016 [US3] `format=html|csv` 응답(Content-Type·Content-Disposition 파일명) — `moai_decide/src/server/app.py` (12-17 : + `X-Report-Handling-Grade`, `samples` 인자, system_id 없는 html/csv 는 400)
- [x] T017 [US3] 성능 시험: 10만 건 합성 DB로 JSON p95 ≤ 2초, HTML ≤ 5초 측정 기록 — `moai_decide/tests/test_n2sf_report.py`(마커 `slow`) (12-17 : unittest 라 마커 대신 `MOAI_SLOW_TESTS=1` 일 때만. HTTP p95 JSON 0.50초 · HTML 0.50초 — `doc/시스템등급리포트_성능평가보고서_20261217.md`)

## Phase 6: User Story 4 — 기존 결과 태그 일괄 지정 (P3)
- [x] T018 [P] [US4] 테스트: path_prefix·doc_ids 매칭, dry_run, 등급·grade_history 불변 — `moai_decide/tests/test_n2sf_report.py` (12-17 : 5개 — 안전 장치 · 되돌리기 · 재분류 뒤 태그 유지 포함)
- [x] T019 [US4] `assign_tags()` + `POST /reports/tags` — `moai_decide/src/server/result_store.py`, `moai_decide/src/server/app.py` (12-17 : dry_run 기본 · expected_updates 확인 · 실행자 필수 · overwrite · TAG_MAX_ROWS, 되돌리기 `POST /reports/tags/{batch_id}/undo` · 기록 `GET /reports/tags`, 테이블 tag_assignments · tag_assignment_items)

## Phase 7: Polish
- [x] T020 [P] README/API 문서에 태그 옵션·리포트 API·quickstart 추가 — `moai_decide/doc/`(해당 API 문서) (12-17 : `moai_decide/doc/` 는 없음 → `doc/design.md` 8-1 · options 표, `doc/server_guide.md` 엔드포인트 표, quickstart 는 사용설명서 3 · 8 · 9장)
- [x] T021 [P] NEEDS CLARIFICATION 답 반영(다중 태그·식별자 체계·C 표본 가리기) 후 spec-v2 — `specs/MD-015-n2sf-system-report/` (12-17 : `spec-v2.md`, v1 spec.md 는 그대로)
- [x] T022 전체 회귀: `pytest tests/test_triage.py tests/test_reclassify.py tests/test_policy_version.py tests/test_async_jobs.py tests/test_n2sf_report.py` (12-17 : pytest 대신 unittest 로 142 OK (skipped 1), 전체 568 OK (skipped 7))

## 의존 관계
- T003·T004 → US1(T005~T008) → US2(T009~T012) → US3(T013~T017). US4는 T003 이후 언제든.
- [P] 표시 작업은 서로 다른 파일이거나 테스트 작성이라 병렬 가능.
- 범위 밖: hwpx 제출 양식 렌더러(실제 보안성검토 산출물 양식 확보 후 별도 항목).

## 진행 기록
- 2026-12-17 Phase 1~4(US1 · US2, MVP) 구현 · 커밋 전. 시험 `tests/test_n2sf_report.py` 27개, 전체 484 OK (skipped 6). 실서버 9115 검증 · 사용설명서 `doc/시스템등급집계_사용설명서_20261217.md`.
  - 결정 : 다중 태그 없음(최신 결과의 태그 하나), 식별자 체계 검사 안 함(형식만), `MASK_C_SAMPLES` 기본 false(plan 값).
  - 남은 것 : Phase 5(US3 HTML/CSV · 표본 · 하향 이력 · T017 성능), Phase 6(US4 일괄 태그), Phase 7(T020 일부는 design.md 8-1 · 설명서로 함, T021 spec-v2, T022).
- 2026-12-17 Phase 5(US3) 구현 · 커밋 전 (US1 · US2 는 05e44de). 시험 38개(느린 성능 1 건너뜀), 전체 495 OK (skipped 7). 실서버 9115 에서 JSON · HTML · CSV · MASK_C_SAMPLES=true 확인, 설명서 8장 · 성능 평가 보고서.
  - 결정 : 표본 '확률' = 그 등급에 AI 가 준 확률(없으면 confidence) + 'AI 판정' 칸을 함께 보임 / 하향 이력 기간은 이력 시각에 적용, 대상 문서는 기간 없이 최신 결과의 시스템 / 사람 검토 하향이 두 표에 남긴 같은 사건은 한 줄로 합침(sources 둘) / 취급 등급 = 경로 · 근거가 그대로 실린 문서의 최고 등급(자동, 사람 확정) / CSV 머리글 끝에 `status` 추가 · 취급 등급은 응답 머리로 / MASK_C_SAMPLES 는 표본 · 이력 · CSV 모두에 적용, 기본 false.
  - 남은 것 : Phase 6(US4 일괄 태그), Phase 7(T020 일부, T021 spec-v2, T022), 컨테이너(MD-011) 자식 항목을 표본 근거로 보이기는 안 함.
- 2026-12-17 Phase 6(US4) · Phase 7(Polish) 구현 · 커밋 전 (US3 는 c5d4c0f). 시험 43개(+5), 전체 568 OK (skipped 7). 실서버 9115 에서 운영 DB 복사본 130행으로 미리보기 → 적용(72행) → 등급 · 검토 칸 · 이력 불변 확인 → 되돌리기. 설명서 9장, spec-v2.md.
  - 결정 : dry_run 기본 true / 적용은 expected_updates + 실행자 필수 / 다른 태그는 overwrite 일 때만 / repository 생략이면 저장소 그대로 / 같은 문서의 옛 결과 행도 함께 / options_json 의 태그 키도 고침(재분류 이어짐) / 되돌리기는 그 뒤 또 바뀐 행을 덮지 않음.
  - 남은 것 : SC-005 사람 시연, hwpx 양식, 컨테이너 자식 항목 표본 노출.
