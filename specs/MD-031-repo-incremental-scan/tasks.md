# Tasks: MD-031 파일서버 · NAS 저장소 변경분 증분 스캔

- **기준 커밋**: c66c19b (cli_decide) · **백로그 ID**: MD-031 · **작성일**: 2026-12-23
- **입력**: `spec.md`(US1~US4), `plan.md`
- 형식: `- [ ] T번호 [P] [US] 설명 — 파일 경로` ([P] = 다른 파일이라 병렬 가능). 경로는 `moai_decide/` 기준.
- 원칙: 각 Phase에서 **테스트 작업을 구현보다 먼저** 하고, 테스트가 실패하는 것을 확인한 뒤 구현한다.
- **MVP**: Phase 1~4(US1 첫 스캔 + US2 변경분). US3 재사용 · US4 시간 창은 그다음. watchdog 실시간 감시는 2단계(이 목록 밖).
- **의존**: MD-001 비동기 큐(`JobStore` · `JobWorker`), MD-002 `content_sha256` · `find_by_hash`, MD-006 `policy_version`.

## Phase 1: Setup
- [ ] T001 (일부: 로컬 1만 · 10만 개 시간만 잼. SMB · NFS 정밀도와 DB 경합은 남음) Phase 0 조사: SMB · NFS 마운트의 `st_mtime_ns` 정밀도, 1만 · 10만 개 scandir 시간, 스냅샷 DB 위치(같은 파일 vs 분리) 경합 측정 결과를 plan 에 적음 — specs/MD-031-repo-incremental-scan/plan.md
- [x] T002 [P] `REPO_SCAN` 섹션 추가(plan 기본값, ENABLED: false, `[bong][2026-12-xx] MD-031` 주석) — config/settings.yaml
- [x] T003 [P] 합성 폴더 생성기(파일 수 · 사본 비율 · 하위 폴더 깊이 · 제외 패턴 파일 · 지원 안 되는 확장자) — tools/measure_repo_scan.py
- [x] T004 [P] 시험 파일 골격: 임시 폴더 fixture, 모의 JobStore(enqueue 호출 기록 · count_queued 조절), 고정 시계 — tests/test_repo_scan.py

## Phase 2: Foundational (모든 스토리의 선행 조건)
- [x] T005 [P] 테스트: `validate_scan_root` — ROOTS 에 없는 경로 · ALLOWED_LOCAL_DIRS 밖 · `..` · 심볼릭 링크 루트 거부, 이름(`"설계팀"`)으로 찾기 — tests/test_repo_scan.py
- [x] T006 [P] 테스트: `ScanStore` — scan_runs · scan_snapshots 생성, upsert, last_seen 갱신, removed 표시 쿼리, 재시작 시 running → interrupted — tests/test_repo_scan.py
- [x] T007 [P] 테스트: 순회 `walk()` — 재귀, 심볼릭 링크 안 따라감, EXCLUDE glob, EXTENSIONS → source_type(cad 포함), MAX_FILE_MB 초과 skipped, 하위 폴더 권한 거부는 errors 에 적고 계속, 경로 NFC 키 — tests/test_repo_scan.py
- [x] T008 `validate_scan_root(root, settings) -> (ok, root_id, message)` 추가 — src/server/security.py
- [x] T009 `ScanStore` (테이블 생성 · 배치 upsert 500행 · removed 표시 · interrupted 복구) — src/server/repo_scanner.py
- [x] T010 `walk(root, settings)` 생성기(DirEntry · stat(follow_symlinks=False) · 유형 결정) — src/server/repo_scanner.py
- [x] T011 [P] 스키마 `ScanStartRequest` · `ScanRunResponse` · `ScanListResponse` — src/server/schemas.py

## Phase 3: US1 — 첫 스캔으로 전부 큐에 넣기 (P1) 🎯 MVP
- [x] T012 [US1] 테스트: 첫 스캔 — 문서 5 + 제외 1 + 미지원 1 → new=5 · queued=5 · skipped=2, enqueue 의 doc_id `fs:<root_id>:<rel>` · priority=PRIORITY · callback_url=None · policy_hash=현재 정책 — tests/test_repo_scan.py
- [x] T013 [US1] 테스트: API — `POST /scans` 202, ROOTS 밖 400 `PATH_NOT_ALLOWED`, 같은 루트 실행 중 409 `SCAN_RUNNING`, `REPO_SCAN.ENABLED` · `ASYNC.ENABLED` 꺼짐 503, `GET /scans/{id}` 404 — tests/test_repo_scan.py
- [x] T014 [US1] `RepoScanner.run(scan_id)` 첫 스캔 경로(해시 → enqueue → wake), 해시 전후 stat 이 다르면 이번 회 건너뜀 — src/server/repo_scanner.py
- [x] T015 [US1] `POST /scans` · `GET /scans` · `GET /scans/{scan_id}`, 백그라운드 스레드 실행, 루트별 잠금 — src/server/app.py
- [x] T016 [US1] `start_repo_scanner()` 를 `_lifespan` 에서 `start_async_jobs()` 다음에 부름(interrupted 복구 포함) — src/server/app.py
- [x] T017 [US1] 회귀 확인: 기존 비동기 큐 시험 · 단위 시험 통과(SC-006) — tests/test_async_jobs.py · tests/test_unit.py

## Phase 4: US2 — 변경분만 넣기 · 삭제 표시 (P1) 🎯 MVP
- [x] T018 [US2] 테스트: 변경 없는 재스캔 — 파일 열기 0회(`open` · `compute_source_hash` 호출 0), queued=0 (FR-005, SC-001) — tests/test_repo_scan.py
- [x] T019 [US2] 테스트: 수정 1 · 추가 1 · 삭제 1 · touch 1 → new=1 · changed=2(수정+touch 해시 계산) · queued=2 · removed=1, touch 파일은 큐에 안 넣고 스냅샷만 갱신 (SC-002) — tests/test_repo_scan.py
- [x] T020 [US2] 테스트: 루트 열기 실패 · 오류 비율 > 10% · 중단(interrupted) 때 removed 표시 0건 (FR-008, SC-004) — tests/test_repo_scan.py
- [x] T021 [US2] 스냅샷 비교 · touch 처리 · 정상 종료 시 removed 표시 · FULL_HASH_EVERY_N — src/server/repo_scanner.py
- [x] T022 [US2] 실측: 1만 개 합성 폴더 첫 스캔 · 무변경 재스캔 시간, 섞인 변경 건수 정확도 — tools/measure_repo_scan.py

## Phase 5: US3 — 같은 본문 결과 재사용 (P2)
- [x] T023 [US3] 테스트: 같은 sha256 · 같은 policy_version 성공 결과 있으면 enqueue 안 함 · reused 증가 · 스냅샷 request_id 연결, 정책이 다르면 enqueue, `REUSE_BY_HASH: false` 면 enqueue (FR-007) — tests/test_repo_scan.py
- [x] T024 [US3] `find_reusable(sha256, policy_version)` — `ResultStore.find_by_hash()` 결과에서 policy_version 일치 최신 1건 — src/server/repo_scanner.py
- [x] T025 [US3] 실측: 사본 30% 합성 폴더에서 queued = 전체 − 사본 (SC-003) — tools/measure_repo_scan.py

## Phase 6: US4 — 시간 창 · 동시성 · 큐 수위 (P3)
- [x] T026 [US4] 테스트: WINDOW "22:00-06:00" — 창 밖 시작 409 `OUT_OF_WINDOW`(force=true 면 실행), 도중 창 끝나면 paused → 다음 창에 같은 scan_id 로 이어감 — tests/test_repo_scan.py
- [x] T027 [US4] 테스트: count_queued ≥ MAX_QUEUE×QUEUE_HIGH_WATER 이면 넣기 멈춤 · waiting_queue=true, 429 로 실패하지 않음; MAX_WORKERS 넘는 동시 해시 없음 — tests/test_repo_scan.py
- [x] T028 [US4] 시간 창 · paused 재개 · 큐 수위 대기 · ThreadPoolExecutor(MAX_WORKERS) — src/server/repo_scanner.py

## Phase 7: Polish
- [x] T029 [P] 원본 불변 확인: 스캔 전후 대상 폴더 (mtime, size, sha256) 목록 비교, 새 파일 0개 (FR-009, SC-005) — tools/measure_repo_scan.py
- [ ] T030 (일부: exFAT 디스크 이미지 해제로 확인. 실제 SMB 는 남음) [P] 실제 SMB 마운트(맥) 1회 실기: 마운트 해제 중 스캔 → error · removed 0 — doc/저장소증분스캔_평가보고서_2026MMDD.md
- [x] T031 [P] 사용설명서(켜기 · 루트 등록 · 외부 cron 으로 POST /scans · 건수 읽는 법 · 업무 기본등급 사용 시 REUSE_BY_HASH 주의) — doc/저장소증분스캔_사용설명서_2026MMDD.md
- [x] T032 평가보고서(SC-001~006 결과, 한계: watchdog 미구현 · mtime 정밀도) — doc/저장소증분스캔_평가보고서_2026MMDD.md

## 의존 관계
- T002~T004 → Phase 2. T008 · T009 · T010 → T014. T014 · T015 → Phase 4. T021 → T024 · T028.
- Phase 5 · 6 은 서로 독립(병렬 가능), 둘 다 Phase 4 뒤.
- 2단계(watchdog 실시간 감시)는 Phase 4 의 `process_path()` 를 재사용해 별도 스펙 판(-v2)으로.
