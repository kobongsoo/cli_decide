# Tasks: MD-001 비동기 분류 API

**MVP**: Phase 1~4(US1·US2 — 둘 다 P1)

## Phase 1: Setup
- [x] T001 `ASYNC` 섹션 추가(기본 ENABLED false) — moai_decide/config/settings.yaml

## Phase 2: Foundational
- [x] T002 시험 먼저: 작업 저장·상태 전이·재시작 복구·멱등 — moai_decide/tests/test_async_jobs.py
- [x] T003 JobStore(SQLite WAL, classify_jobs 테이블) — moai_decide/src/server/job_queue.py
- [x] T004 result_store에 doc_id·job_id 컬럼 추가(기존 DB 자동 ALTER) — moai_decide/src/server/result_store.py
- [x] T005 [P] 스키마 AsyncClassifyRequest·JobResponse — moai_decide/src/server/schemas.py

## Phase 3: User Story 1 — 접수·처리 (P1) 🎯 MVP
- [x] T006 [US1] JobWorker 스레드(_classify_and_save 재사용, attempts) — moai_decide/src/server/job_queue.py
- [x] T007 [US1] `POST /classify/async`, `GET /jobs/{id}`, startup·shutdown 훅 — moai_decide/src/server/app.py
- [x] T008 [US1] 경로 검사·API 키·MAX_QUEUE 429 — moai_decide/src/server/app.py
- [x] T009 [US1] 접수 응답 시간·중복 100건 시험 — moai_decide/tests/test_async_jobs.py

## Phase 4: User Story 2 — 콜백 (P1)
- [x] T010 [US2] 시험 먼저: 로컬 http.server 수신, 서명 검증, 500 재시도 — moai_decide/tests/test_async_jobs.py
- [x] T011 [US2] 서명·전송·지수 백오프 — moai_decide/src/server/callback.py
- [x] T012 [US2] 콜백 호스트 허용 목록 검사 — moai_decide/src/server/security.py
- [x] T013 [US2] `POST /jobs/{id}/callback/retry` — moai_decide/src/server/app.py

## Phase 5: User Story 3 — 목록·통계 (P2)
- [x] T014 [US3] `GET /jobs`(status·doc_id·기간 필터, 페이지), 대기 길이·평균 처리 시간 — moai_decide/src/server/app.py

## Phase 6: Polish
- [x] T015 연동 계약 문서(요청·응답·콜백·서명 검증 예제 코드) — doc/비동기분류API_사용설명서_202612xx.md
- [x] T016 [P] design.md 8장 API 표 갱신 — doc/design.md
