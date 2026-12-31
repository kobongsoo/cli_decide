# Tasks: 사용자 PC 문서 수집 · 분류 에이전트

- **Feature ID**: MD-040 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-31 · **판**: v2 · **기준 커밋**: cli_decide `aaa3eaf` · **백로그 ID**: MD-040
- **v2 바뀐 점**: 배포를 MD-049 MSI 구성 요소로(T022 바뀜, T031 추가), 관리자 리포트(Phase 5b, T032~T037) 추가. 스펙: [spec-v2.md](spec-v2.md) · 계획: [plan-v2.md](plan-v2.md)
- **상태**: 1단계 구현 · 측정 끝(2026-12-31). T022 는 만들지 않음(MSI 로 대신), T026 은 2단계. T023 은 ARM64 가상 윈도우에서 x64 exe 로 확인, 실제 x64 업무 PC 는 남음
- **MVP**: Phase 1 ~ 4 (US1 변경분 → 해시 조회 → 업로드 → 목록, US2 등록 · 최소 권한)

## Phase 1: Setup

- [x] T001 MD-048 출입증 구현 여부 확인 — 있으면 그 모듈을 범위 확장, 없으면 최소판 — `specs/MD-048-addin-keyless-auth/plan.md`, `moai_decide/src/server/addin_api.py`
- [x] T002 [P] `repo_scanner.py` 스냅샷 · 제외 로직 중 PC 로 옮길 함수 목록 확정 — `moai_decide/src/server/repo_scanner.py`
- [x] T003 [P] `PC_AGENT` 절(ENABLED: false · TMP_DIR · MAX_FILE_MB · MAX_BATCH · PRIORITY) — `moai_decide/config/settings.yaml`
- [x] T004 [P] 에이전트 폴더 뼈대 · PyInstaller 설정 — `moai_decide/agent/moai_agent/__main__.py`, `moai_decide/agent/build.spec`

## Phase 2: Foundational (서버)

- [x] T005 [P] 시험 먼저: 해시 조회(있음 · 없음 · 옛 정책) · 묶음 상한 — `moai_decide/tests/test_pc_agent_api.py`
- [x] T006 [P] 시험 먼저: 업로드 → 작업 → 판정 뒤 임시 파일 삭제(오류 포함, SC-005) · 같은 sha256 은 같은 작업 — `moai_decide/tests/test_pc_agent_api.py`
- [x] T007 `latest_by_sha256` (`[bong][2026-12-31] MD-040`) — `moai_decide/src/server/result_store.py`
- [x] T008 `/agent/grades/by-hash` · `/agent/upload` · `/agent/jobs/{id}` — `moai_decide/src/server/pc_agent_api.py`, `moai_decide/src/server/schemas.py`
- [x] T009 작업 끝 임시 파일 정리 훅 — `moai_decide/src/server/job_queue.py`
- [x] T010 라우트 등록 · 시작 검사(TMP_DIR 이 ALLOWED_LOCAL_DIRS 안) — `moai_decide/src/server/app.py`

## Phase 3: User Story 1 — 바뀐 파일만 등급 받아 목록으로 (P1) 🎯 MVP

- [x] T011 [P] [US1] 시험 먼저: 5건 중 2건 기존 판정 → 업로드 3, 두 번째 스캔 업로드 0 · 해시 0 — `moai_decide/agent/tests/test_agent_scan.py`
- [x] T012 [P] [US1] 시험 먼저: 서버 끊김 → 대기 목록 → 다음 스캔에 재시도 · 잠긴 파일 · 임시 파일 · 자리 표시 파일 건너뜀 — `moai_decide/agent/tests/test_agent_scan.py`
- [x] T013 [P] [US1] 시험 먼저: 요청에 경로 · 이름 없음(SC-003) — `moai_decide/agent/tests/test_agent_scan.py`
- [x] T014 [US1] 스냅샷 · 로컬 SQLite — `moai_decide/agent/moai_agent/snapshot.py`
- [x] T015 [US1] 서버 클라이언트 — `moai_decide/agent/moai_agent/client.py`
- [x] T016 [US1] 한 번 스캔 흐름 — `moai_decide/agent/moai_agent/scanner.py`
- [x] T017 [US1] 목록 화면(127.0.0.1) — `moai_decide/agent/moai_agent/ui.py`
- [x] T018 [US1] 측정 SC-001 · SC-002 — `moai_decide/tools/measure_pc_agent.py`

## Phase 4: User Story 2 — 배포 · 등록 · 최소 권한 (P1) 🎯 MVP

- [x] T019 [P] [US2] 시험 먼저: PC 출입증으로 허용 3개 외 API 거부(SC-004) · 막은 PC 업로드 거부 — `moai_decide/tests/test_pc_agent_api.py`
- [x] T020 [US2] 출입증 범위(pc_agent) · 등록 — `moai_decide/src/server/pc_agent_store.py` 또는 MD-048 모듈
- [x] T021 [US2] 출입증 keyring 저장 · 등록 흐름 — `moai_decide/agent/moai_agent/client.py`, `moai_decide/agent/moai_agent/config.py`
- [ ] T022 [US2] 개발 시험용 설치 스크립트(서버 · 등록 코드 · 폴더 인자, 작업 스케줄러 등록) — `moai_decide/agent/install/moai_agent_setup.ps1`, `moai_decide/agent/install/설치.bat`
- [x] T031 [US2] (v2) MD-049 MSI 에 넣을 PcAgent 구성 요소 조각(설치 속성 · 작업 스케줄러 · 제거 정리) — `moai_decide/addin/word-native/installer/build_msi.py`, `moai_decide/agent/install/pc_agent_task.xml`, `specs/MD-049-addin-offline-installer/plan.md` 와 맞춤(MD-049 구현 때 합침)
- [x] T023 [US2] 윈도우 PC 한 대에서 MSI 설치 · 등록 · 스캔 · 제거 확인(SC-007) — 수동 시험

## Phase 5: User Story 3 — 시간대 · 크기 · 개수 한도 (P2)

- [x] T024 [P] [US3] 시험 먼저: 시간대 밖 조회만 · 큰 파일 표시 · 한 번 개수 상한 — `moai_decide/agent/tests/test_agent_scan.py`
- [x] T025 [US3] 한도 처리 — `moai_decide/agent/moai_agent/scanner.py`, `moai_decide/agent/moai_agent/config.py`

## Phase 5b: User Story 5 — 관리자 PC별 리포트 (P2, v2 추가)

- [x] T032 [P] [US5] 시험 먼저: inventory 받기 · PC 별 건수가 PC 목록과 같음(SC-006) · 30일 스캔 없으면 멈춤 · 관리자만 조회 · 기본은 파일 이름 없음 — `moai_decide/tests/test_pc_agent_api.py`
- [x] T033 [US5] agent_inventory 표 · `/agent/inventory` — `moai_decide/src/server/pc_agent_store.py`, `moai_decide/src/server/pc_agent_api.py`
- [x] T034 [US5] 스캔 끝에 목록 요약 알리기(REPORT_FILE_NAMES 일 때만 이름) — `moai_decide/agent/moai_agent/scanner.py`, `moai_decide/agent/moai_agent/client.py`
- [x] T035 [US5] 관리자 리포트 JSON · CSV — `moai_decide/src/server/pc_agent_report.py`
- [x] T036 [US5] 관리자 화면 `/ui/agents` — `moai_decide/src/server/web_ui.py`, `moai_decide/src/web/agent_report.js`
- [x] T037 [US5] `PC_AGENT.REPORT_FILE_NAMES · STALE_DAYS` — `moai_decide/config/settings.yaml`

## Phase 6: User Story 4 — 파일에 라벨 남기기 (P3, 2단계)

- [ ] T026 [US4] MD-002 라벨 규격으로 속성 · 꼬리표 쓰기 — `moai_decide/agent/moai_agent/label.py`

## Phase 7: Polish

- [x] T027 [P] 사용 설명서(관리자 배포 · 직원 화면) — `specs/MD-040-pc-endpoint-agent/PC에이전트_사용설명서_20261231.md`
- [x] T028 [P] 평가 보고서 — `specs/MD-040-pc-endpoint-agent/PC에이전트_평가보고서_20261231.md`
- [x] T029 색인 한 줄 · "번호" 의 MD-040 메모 정리 · 카드 확인 — `specs/index.md`, `specs/wiki/MD-040-pc-endpoint-agent.md`
- [x] T030 spec.md 머리말 상태 갱신 — `specs/MD-040-pc-endpoint-agent/spec.md`

## 의존 관계

- T001 → 서버(T005~T010) → US1 에이전트(T011~T018) → US2(T019~T023, T031 은 MD-049 구현과 함께) → US5 리포트(T032~T037) → US3. US4 는 2단계.
- T034 는 T016 뒤, T035 · T036 은 T033 뒤.
- T008 은 T007 뒤, T016 은 T014 · T015 뒤, T022 는 T021 뒤.

## 합계

- 작업 37개 (MVP 24개). 예상 공수: 서버 2MD, 에이전트 US1 3MD, US2 2MD(MSI 조각 포함), US5 리포트 1.5MD, US3 0.5MD, Polish 1MD — 약 10MD(US4 별도).
