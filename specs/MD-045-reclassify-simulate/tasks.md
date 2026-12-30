# Tasks: 정책 · 모델 변경 영향 시뮬레이션 (등급 이동 미리보기)

- **Feature ID**: MD-045 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-30 · **상태**: 구현 · 측정 끝 (25/25)
- **기준 커밋**: cli_decide `486a408` (맥북 로컬, 2026-12-30 확인)
- **백로그 ID**: MD-045
- **MVP**: Phase 1 ~ Phase 3 (US1)까지. 후보 정책 파일로 표본을 저장 없이 다시 판정해 이동 행렬 · 하향 목록 · 재판정 불가 수를 JSON으로 보면 혼자서도 쓸 수 있다.

경로는 `moai_decide/` 기준이다. 테스트 작업이 구현 작업보다 앞에 온다. 코드 주석은 `[bong][2026-12-30] MD-045 : …` 형식으로 단다.

## Phase 1: Setup
- [x] T001 합성 데이터 생성기 작성: 시험 결과 DB에 문서 결과 1,000건(등급 C · S · O, 업무 코드 몇 개, 확장자 txt · hwp · docx 섞음, 일부 manual_override · 텍스트 · URL · 이미지 행), 원본 txt(일부는 지우고 일부는 본문을 바꿈), 정해진 문서만 등급이 바뀌는 가짜 판정기 정답표, 후보 정책 파일 — tests/make_simulate_samples.py (새 파일)
- [x] T002 [P] `RECLASSIFY_SIMULATE` 절 추가 (ENABLED false, 주석으로 각 값 설명) — config/settings.yaml
- [x] T003 [P] 후보 정책 폴더 안내(파일 이름 규칙, 이 폴더 파일은 운영 판정 · 지문에 쓰이지 않음) — config/candidates/README.md (새 파일)

## Phase 2: Foundational (모든 스토리의 바탕)
- [x] T004 [P] 표본 · 집계 단위 시험: 층 배분 합 = 표본 크기, 층 최소 건수, 모집단 < 표본이면 전부, 같은 seed면 같은 표본, 이동 행렬 합 = 판정 건수, 하향 판단(GRADE_RANK), 재판정 불가 이유별 계산, 가중 추정 — tests/test_reclassify_simulate.py (새 파일)
- [x] T005 `draw_stratified_sample()` · `precheck_item()`(source_exists · compute_source_hash · content_sha256 비교 · 유형) · `evidence_of()` · `build_report()` 작성 (DB · FastAPI 없음) — src/server/reclassify_simulate.py (새 파일)
- [x] T006 [P] 후보 읽기 시험: 파일 이름에 `/` · `..` · 절대 경로 · 폴더 밖 링크면 거부, 깨진 정책 4002 · 4003 거부, 프로파일 불일치 거부, 지금 정책과 같은 지문 거부, `candidate_bundle_version`이 cso_policy만 바꾼 묶음 지문과 같음 — tests/test_reclassify_simulate.py
- [x] T007 `load_candidate_policy()`(security.is_path_inside_dir · policy_loader.load_policy · PROFILE 확인) · `candidate_bundle_version()`(policy_version.bundle_version) 작성 — src/server/reclassify_simulate.py
- [x] T008 [P] 저장소 시험 + `SimulationStore` 작성: 시뮬레이션 · 항목 쓰기 · 읽기 · 상태 바꾸기 · 진행 중 하나만 · KEEP_DAYS 지우기, 글 칸 없음 — tests/test_reclassify_simulate.py, src/server/simulate_store.py (새 파일)
- [x] T009 [P] 요청 · 응답 스키마 `SimulateRequest`(candidate_policy · candidate_model · criteria · sample_size · seed · baseline · requested_by) · `SimulateCreateResponse` — src/server/schemas.py
- [x] T010 시뮬레이션 표시 키 `SIMULATE_MARK_KEY` · `split_simulate_mark()` 추가 (재분류 표시와 같은 틀, 기존 함수는 그대로) — src/server/reclassify.py

## Phase 3: User Story 1 — 후보 정책으로 표본 재판정 → 등급 이동 (P1) 🎯 MVP
- [x] T011 [P] [US1] 무저장 판정 시험: 가짜 판정기로 후보 정책 판정 → `classify_results` · `grade_history` · `review_history` 행 수 불변, `classify_jobs.result_json`에 result 없음, 군집 벡터 · 망 경보 호출 없음, 항목에 probs 기록, 사람 확정 문서는 같음 + manual_kept — tests/test_reclassify_simulate.py
- [x] T012 [P] [US1] API 시험: 202 응답(모집단 · 표본 · 층 · 후보 지문), 400(후보 없음 · 파일 오류 · 조건 오류 · 표본 상한), 409(진행 중), 503(기능 꺼짐 · ASYNC 꺼짐), GET 진행률 · 리포트가 T001 정답표와 100% 같음(SC-002), 실시간 작업이 시뮬레이션 작업보다 먼저 꺼내짐(SC-004) — tests/test_reclassify_simulate.py
- [x] T013 [US1] `_classify_and_save`를 `_classify_pipeline`(저장 전까지)과 저장 · 이력 · 경보로 나눔. 기존 호출 동작은 그대로 (회귀: test_reclassify · test_async_jobs · test_triage) — src/server/app.py
- [x] T014 [US1] ContextVar `_g_simulation` · `_active_classifier()` 추가, `_classify_document`의 `_g_classifier` 3곳(1419 · 1446 · 1450행)을 바꾸고, 시뮬레이션 중이면 `store_embedding`(1495행)을 건너뜀 — src/server/app.py
- [x] T015 [US1] `POST /reclassify/simulate`: 설정 · 후보 검사 → `_select_reclassify_targets` 재사용(조건 없으면 최신 성공 결과 전부) → 표본 → `precheck_item` → `job_store.enqueue`(PRIORITY 0, policy_hash=`simulate:<id>`, 표시 키) → 저장소 기록 → 워커 깨우기 — src/server/app.py, src/server/reclassify_simulate.py
- [x] T016 [US1] `_run_async_job`(3201행)에 시뮬레이션 분기: 후보 판정기를 ContextVar에 넣고 `_classify_pipeline` → 항목 갱신 → `result=None` 응답, 후보 지문이 바뀌었으면 `stale`, 마지막 항목이면 `done` — src/server/app.py
- [x] T017 [US1] `GET /reclassify/simulate/{id}` · `GET /reclassify/simulate`, 머리 주석 엔드포인트 목록에 세 줄 추가 — src/server/app.py

**Checkpoint**: T001 데이터로 SC-001 · SC-002 · SC-003 · SC-004를 1차 확인한다. 여기까지가 MVP다.

## Phase 4: User Story 2 — 근거 차이 · md 리포트 · 후보 모델 (P2)
- [x] T018 [P] [US2] 시험: 근거 네 칸 차이 수가 정답과 같음, md · JSON · 시뮬레이션 DB에 합성 표식 0건(SC-005), `candidate_model`은 설정 이름만(요청 URL 400 · 공인 주소 설정이면 시작 거부), `baseline: rerun`이면 작업 두 배 · from이 지금 기준 판정, 취소하면 남은 작업은 판정하지 않음 — tests/test_reclassify_simulate.py
- [x] T019 [US2] 근거 차이 계산(`result_store.get_result`의 rationale에서 네 칸만) · 가중 추정 행렬 · `report_markdown()` · `?format=md` — src/server/reclassify_simulate.py, src/server/app.py
- [x] T020 [US2] 후보 모델: `CANDIDATE_MODELS` 이름 → `copy.copy(_g_classifier)`의 base_url · model · profile(`load_profile`) 바꿈, `is_private_host` 검사, `lora_label`로 리포트 표시 — src/server/app.py
- [x] T021 [US2] `baseline: "rerun"`(같은 표본을 지금 기준으로도, role=baseline 항목)과 `POST /reclassify/simulate/{id}/cancel` — src/server/app.py, src/server/reclassify_simulate.py

## Phase 5: User Story 3 — 시뮬레이션 승인 뒤 재분류 (P3, 2단계)
- [x] T022 [P] [US3] 시험: `REQUIRE_FOR_RECLASSIFY: true`면 ID 없음 400 · 지문 다름 409 · 만료 409 · 끝나지 않음 409, 맞으면 배치 기록 criteria에 simulation_id, 꺼져 있으면 기존 `tests/test_reclassify.py` 그대로 통과 — tests/test_reclassify_simulate.py
- [x] T023 [US3] `ReclassifyRequest.simulation_id` 추가, `create_reclassify`에서 검사(조건 검사 전에 떼어 냄) · 배치 기록에 남김 — src/server/schemas.py, src/server/app.py

## Phase 6: Polish
- [x] T024 [P] 측정 후 보고서: 맥북 표본 300건 소요 시간 · 문서당 평균(SC-007), 같은 seed 재현, 시뮬레이션 전후 결과 DB 불변, 층 표 예시 (문서 글 없이) — 재분류시뮬레이션_평가보고서_YYYYMMDD.md (새 파일)
- [x] T025 [P] 사용설명서: 켜는 법, 후보 파일 두는 법, 리포트 읽는 법(행렬 · 가중 추정 · 재판정 불가), 승인 뒤 재분류 순서(MD-006), 동기 요청과 LLM 서버를 나눠 쓴다는 점 — 재분류시뮬레이션_사용설명서_YYYYMMDD.md (새 파일)

## 의존 관계
- T001 → T004 · T011 · T012 · T018 · T024
- T005 · T007 → T015. T008 → T015 · T016. T009 → T015. T010 → T015 · T016
- T013 → T014 → T016. T015 → T016 → T017
- US2 · US3는 US1(T013 ~ T017) 뒤에 한다. US2와 US3는 서로 독립이다.
- [P] 작업은 파일이 겹치지 않거나 시험 파일에 새 함수만 더해 동시에 해도 된다.

## 합계
- 작업 25개 (Setup 3 · Foundational 7 · US1 7 · US2 4 · US3 2 · Polish 2)
- 예상 공수: 약 5인일 (MVP T001 ~ T017 약 3.5인일, US2 약 1인일, US3 · Polish 약 0.5인일). 백로그 4~6MD 안.

## 결과 (2026-12-30)
- 시험: `tests.test_reclassify_simulate` 27개 통과. 300건 측정은 297초(건당 0.99초), 결과 DB 변화 0건, 실제 적용 서버와 40/40 같음.
- 보고서: `재분류시뮬레이션_평가보고서_20261230.md` · 설명서: `재분류시뮬레이션_사용설명서_20261230.md`
- 남은 일: 두 번째 모델 서버로 후보 모델 확인, S 문서가 많은 실제 자료로 하향 확인
