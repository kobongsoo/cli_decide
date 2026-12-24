# Implementation Plan: MD-031 파일서버 · NAS 저장소 변경분 증분 스캔

- **기준 커밋**: c66c19b (cli_decide) · **작성일**: 2026-12-23 · **백로그 ID**: MD-031 · **Spec**: `specs/MD-031-repo-incremental-scan/spec.md`

> **구현 뒤 바뀐 점(2026-12-23)**: 본체는 `src/server/repo_scanner.py`(worker 폴더는 독립 스크립트 전용), API · 스키마는 `src/server/scan_api.py`, `DB_PATH` 설정은 없음(작업 · 결과와 한 쿼리로 묶어야 함), 합성 폴더 생성은 `tools/measure_repo_scan.py` 안에 있음, 오류 비율 10% 규칙은 "못 연 폴더 아래만 제외"로 대신함. 지워진 파일의 집계 제외는 2단계가 아니라 1단계에 넣음. 측정값은 `doc/저장소증분스캔_평가보고서_20261223.md`.

## Summary
`src/worker/repo_scanner.py` 를 새로 만들어 공유폴더 루트를 `os.scandir` 로 순회하고, `scan_snapshots` 테이블의 (mtime, size)와 비교해 **새 파일 · 바뀐 파일만** sha256 을 계산한다. 해시가 바뀌었으면 기존 비동기 큐 `JobStore.enqueue()`(MD-001)에 넣고, 같은 본문 · 같은 정책 버전의 성공 결과가 있으면 `ResultStore.find_by_hash()`(MD-002)로 찾아 **다시 판정하지 않고 연결**한다. 보지 못한 파일은 정상 종료한 순회에서만 `removed_at` 으로 표시한다.
- 새 API: `POST /scans` · `GET /scans` · `GET /scans/{scan_id}`.
- 설정: `settings.yaml` `REPO_SCAN`(ENABLED · ROOTS · EXCLUDE · EXTENSIONS · MAX_WORKERS · WINDOW · MAX_FILE_MB · REUSE_BY_HASH · QUEUE_HIGH_WATER).
- **1단계 범위**: 수동 시작(+외부 cron 이 `POST /scans` 를 부르는 방식) · 시간 창 · 동시성. **watchdog 실시간 감시는 2단계**(이 계획에서는 인터페이스 자리만 둠).
- 공수: 1단계 4~5MD(시험 · 합성 폴더 측정 · 사용설명서 포함).

## Technical Context
- **언어 · 실행**: Python 3.12 서버(`.venv`, `uvicorn src.server.app:app`). 새 외부 패키지 없음(1단계). 2단계 watchdog(Apache-2.0)은 그때 `requirements.txt` 에 추가.
- **기존 코드 재사용**
  - 큐: `src/server/job_queue.py` `JobStore.enqueue(doc_id, source_type, path, file_hash, options, callback_url, priority, max_queue, policy_hash)` — 같은 doc_id · file_hash · policy_hash 의 살아 있는 작업이면 `deduplicated=True`. `compute_source_hash(path)` 는 로컬 파일 전체 sha256.
  - 큐 상한: `ASYNC.MAX_QUEUE`(1000) · `JobStore.count_queued()`. 워커는 `_g_job_worker.wake()`.
  - 결과 재사용: `src/server/result_store.py` `find_by_hash(content_sha256)`(status=success, doc_id 마다 최신 1건) + 결과 행의 `policy_version`. 현재 정책 버전은 `_g_policy_registry.version`.
  - 경로 검사: `src/server/security.py` `validate_source_path(path, settings)` — `SECURITY.ALLOWED_LOCAL_DIRS` realpath 비교.
  - 입력 유형: `src/loader/container_loader.py` `source_type_for(name)`(image · video · audio · 그 외 document). CAD(.dwg · .dxf)는 `REPO_SCAN.EXTENSIONS` 의 유형 매핑으로 보충(container_loader 를 고치지 않음).
  - 서버 시작: `start_async_jobs()`(app.py) 다음에 `start_repo_scanner()` 를 `_lifespan` 에서 부름.
- **저장소**: 결과 DB(`data/moai_decide_results.db`)에 `scan_runs` · `scan_snapshots` 테이블 추가(JobStore 처럼 같은 파일, `BEGIN IMMEDIATE` 쓰기 잠금). 행 수가 수십만이면 별도 파일 옵션 `REPO_SCAN.DB_PATH`.
- **동시성**: 순회는 스레드 1개, 해시는 `ThreadPoolExecutor(MAX_WORKERS)`(기본 2). 분류는 기존 워커(ASYNC.WORKERS 1)가 한다.
- **테스트**: `tests/test_repo_scan.py`(pytest, 임시 폴더 · 모의 JobStore · 고정 시계), `tests/make_repo_scan_samples.py`(1만 개 · 사본 30% 합성 폴더), `tools/measure_repo_scan.py`(SC-001 · SC-003 측정).
- **대상 환경**: 맥 서버(mlx) 장비 + SMB 마운트(`/Volumes/...`), 리눅스 vLLM 장비(MD-019) + NFS/CIFS 마운트.
- **성능 목표**: 변경 없는 1만 개 재스캔 ≤ 30초(로컬 SSD), 해시 0회.

## Constitution Check (moai_decide 원칙)
| 원칙 | 이 설계에서 | 판정 |
|---|---|---|
| 설정 주도(`settings.yaml` · `cso_policy.yaml`) | 루트 · 제외 · 확장자 · 동시성 · 시간 창 · 크기 상한 · 재사용 여부를 모두 `REPO_SCAN` 에 둔다. 기본 꺼짐 | ✅ |
| `security.py` 검사 | 루트 등록 · 시작 · 파일마다 `validate_source_path` 통과 필수. 심볼릭 링크는 따라가지 않고 realpath 가 루트 밖이면 건너뜀. 원본은 읽기 전용(`open(…, "rb")` 만) | ✅ |
| logits 확률 유지 | 판정은 기존 `_run_async_job` → `_classify_and_save` 그대로. 재사용 시에도 원래 결과(확률 포함)를 연결할 뿐 값을 만들지 않음 | ✅ |
| 정책 버전(MD-006) | enqueue 의 `policy_hash` · 재사용 조건에 현재 `policy_version` 사용 → 정책이 바뀌면 재사용 안 함 | ✅ |
| 멱등 · 재시작 복구(MD-001) | doc_id = `fs:<root_id>:<rel_path>` 로 큐 멱등 그대로. 실행 중 스캔은 재시작 때 `interrupted` | ✅ |
| `[bong][날짜]` 주석 | 새 파일 · 바뀐 곳마다 `[bong][2026-12-xx] MD-031` | ✅ |

## Project Structure
```
moai_decide/
├── config/settings.yaml                 # REPO_SCAN 섹션 추가 (기본 ENABLED: false)
├── src/
│   ├── worker/repo_scanner.py           # 새 파일: RepoScanner(순회 · 비교 · 해시 · 큐 등록), ScanStore(scan_runs · scan_snapshots)
│   ├── server/schemas.py                # ScanStartRequest · ScanRunResponse · ScanListResponse 추가
│   ├── server/app.py                    # POST /scans · GET /scans · GET /scans/{id}, start_repo_scanner() (_lifespan)
│   └── server/security.py               # validate_scan_root(root, settings) 추가 (ROOTS 등록 + ALLOWED_LOCAL_DIRS)
├── tests/
│   ├── test_repo_scan.py                # 새 시험
│   └── make_repo_scan_samples.py        # 합성 폴더 생성기
├── tools/measure_repo_scan.py           # 재스캔 시간 · 건수 정확도 측정
└── ../doc/저장소증분스캔_사용설명서_2026MMDD.md · 저장소증분스캔_평가보고서_2026MMDD.md
```

## Phase 0: Research
1. **NAS 마운트에서 mtime 정밀도**: SMB(macOS `mount_smbfs`) · NFS 에서 `st_mtime_ns` 가 초 단위로 잘리는지 확인 → 비교는 `mtime_ns` 그대로, 정밀도가 초면 같은 초 안 수정은 `FULL_HASH_EVERY_N` 으로 보완.
2. **scandir 속도**: 1만 · 10만 개 합성 폴더에서 `os.scandir` + `DirEntry.stat(follow_symlinks=False)` 순회 시간(로컬 · SMB 각각).
3. **스냅샷 DB 위치**: 결과 DB 같은 파일 vs 별도 파일에서 10만 행 upsert 시간과 워커 쓰기 잠금 경합(`BEGIN IMMEDIATE`) 측정.
4. **doc_id 길이**: 스키마 `AsyncClassifyRequest.doc_id` max 200 — 스캐너는 `enqueue` 를 직접 부르지만 결과 조회 화면 · 리포트에서 긴 경로가 문제없는지 확인. 200자 넘으면 `fs:<root_id>:<sha1(rel_path)[:16]>` 로 줄이고 rel_path 는 스냅샷에.
5. **경로 정규화**: macOS NFD 파일 이름을 NFC 로 저장했을 때 다시 열기(`open`)가 되는지(원래 이름은 `DirEntry.path` 로 열고 키만 NFC).

## Phase 1: Design

### data-model
```sql
CREATE TABLE IF NOT EXISTS scan_runs (
  scan_id TEXT PRIMARY KEY,         -- 's_' + 32자리 16진수
  root_id TEXT NOT NULL,            -- 루트 절대 경로 sha1 앞 12자
  root_path TEXT NOT NULL,
  status TEXT NOT NULL,             -- running / paused / done / error / interrupted
  started_at TEXT, finished_at TEXT,
  seen INTEGER DEFAULT 0, new INTEGER DEFAULT 0, changed INTEGER DEFAULT 0, removed INTEGER DEFAULT 0,
  queued INTEGER DEFAULT 0, reused INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0,
  errors_json TEXT DEFAULT '[]',    -- 앞 100개 {path, reason}
  policy_version TEXT
);
CREATE TABLE IF NOT EXISTS scan_snapshots (
  root_id TEXT NOT NULL,
  rel_path TEXT NOT NULL,           -- NFC 정규화, 구분자 '/'
  mtime_ns INTEGER, size INTEGER, sha256 TEXT,
  last_seen_scan TEXT, removed_at TEXT,
  job_id TEXT, request_id TEXT,     -- 큐에 넣었으면 job_id, 재사용했으면 request_id
  PRIMARY KEY (root_id, rel_path)
);
CREATE INDEX IF NOT EXISTS idx_scan_snap_seen ON scan_snapshots(root_id, last_seen_scan);
```
- 삭제 판정: 정상 종료 시 `UPDATE scan_snapshots SET removed_at=? WHERE root_id=? AND last_seen_scan != ? AND removed_at IS NULL`.

### 설정 (settings.yaml)
```yaml
# [bong][2026-12-xx] MD-031 파일서버 · NAS 변경분 증분 스캔 (specs/MD-031)
REPO_SCAN:
  ENABLED: false                 # true 여야 /scans 열림 (ASYNC.ENABLED 도 true 여야 함)
  ROOTS:                         # 스캔할 루트 (SECURITY.ALLOWED_LOCAL_DIRS 아래만)
    - {name: "설계팀", path: "/Volumes/nas/설계팀"}
  EXCLUDE: ["~$*", ".DS_Store", "Thumbs.db", "*.tmp", "*/.snapshot/*"]
  EXTENSIONS:                    # 큐에 넣을 확장자 → 유형 (없는 확장자는 건너뜀)
    document: [".pdf", ".hwp", ".hwpx", ".docx", ".xlsx", ".pptx", ".txt", ".zip", ".eml", ".msg"]
    image: [".jpg", ".png", ".tif"]
    cad: [".dwg", ".dxf"]
    video: [".mp4", ".mov"]
    audio: [".mp3", ".wav", ".m4a"]
  MAX_FILE_MB: 500               # 이보다 큰 파일은 skipped(too_large)
  MAX_WORKERS: 2                 # 해시 동시 수 (NAS 부하)
  WINDOW: ""                     # 예 "22:00-06:00" (빈 값 = 언제나). 밖이면 시작 409, 도중이면 paused
  QUEUE_HIGH_WATER: 0.9          # 대기 작업이 MAX_QUEUE 의 이 비율 이상이면 넣기 멈추고 기다림
  REUSE_BY_HASH: true            # 같은 본문 · 같은 정책의 성공 결과가 있으면 다시 판정하지 않음
  FULL_HASH_EVERY_N: 0           # N 번째 스캔마다 (mtime, size) 같아도 전부 해시 (0 = 안 함)
  PRIORITY: 3                    # 스캔 작업 우선순위 (문서중앙화 실시간 요청 기본 5 보다 낮게)
  DB_PATH: ""                    # 빈 값 = 결과 DB 와 같은 파일
```

### API 계약
| 메서드 · 경로 | 요청 | 응답 |
|---|---|---|
| `POST /scans` | `{"root":"/Volumes/nas/설계팀" 또는 "설계팀"(이름), "force":false}` | 202 `ScanRunResponse`; 400 `PATH_NOT_ALLOWED` · `ROOT_NOT_REGISTERED`; 409 `SCAN_RUNNING`(기존 scan_id) · `OUT_OF_WINDOW`(next_window_at); 503 꺼짐 |
| `GET /scans/{scan_id}` | — | `ScanRunResponse` {scan_id, root, status, started_at, finished_at, seen, new, changed, removed, queued, reused, skipped, errors[], waiting_queue} ; 404 |
| `GET /scans` | `?root=&status=&limit=&offset=` | `ScanListResponse` {total, scans[]} |
- 인증: 앱 전역 `_verify_api_key` 그대로(X-API-Key).

### 처리 흐름 (RepoScanner.run)
```
validate_scan_root → scan_runs insert(running)
for entry in walk(root):                       # scandir 재귀, follow_symlinks=False, EXCLUDE · EXTENSIONS 거름
    snap = ScanStore.get(root_id, rel)
    if snap and snap.mtime_ns == st.mtime_ns and snap.size == st.size and not full_hash_turn:
        touch last_seen; continue                # 파일을 열지 않음 (FR-005)
    sha = hash_pool.submit(compute_source_hash, path)  # 해시 전후 stat 비교, 다르면 이번 회 건너뜀
    if snap and snap.sha256 == sha: update mtime/size/last_seen; continue   # touch 만
    if REUSE_BY_HASH and (r := find_reusable(sha, policy_version)): link request_id; reused += 1; continue
    wait_while(count_queued() >= MAX_QUEUE*HIGH_WATER or out_of_window)
    job, dedup, err = JobStore.enqueue(doc_id=f"fs:{root_id}:{rel}", source_type, path, sha, options={}, callback_url=None, priority=PRIORITY, max_queue, policy_hash)
    new/changed += 1; queued += 1; job_worker.wake()
정상 종료 → removed 표시(FR-008) → status=done ;  디렉터리 열기 실패(루트) → status=error, removed 판정 안 함
```

### quickstart (검증 절차)
1. `settings.yaml` 에 `ASYNC.ENABLED: true`, `REPO_SCAN.ENABLED: true`, `ROOTS` 에 시험 폴더, `ALLOWED_LOCAL_DIRS` 에 그 상위.
2. `.venv/bin/python tests/make_repo_scan_samples.py --out /Volumes/데이터/scan_test --files 10000 --dup-ratio 0.3`.
3. 서버 실행 → `curl -X POST :9100/scans -H 'X-API-Key: …' -d '{"root":"/Volumes/데이터/scan_test"}'` → `GET /scans/{id}` 로 done 확인, `/jobs?status=queued` 건수 = queued.
4. 파일 수정 · 추가 · 삭제 · touch 각 1개 후 다시 스캔 → 건수 확인(SC-002).
5. `tools/measure_repo_scan.py --root … --runs 3` → 변경 없는 재스캔 시간 · 해시 0회(SC-001) · 재사용 정확도(SC-003).
6. 스캔 전후 대상 폴더 해시 목록 비교(SC-005).

## Complexity Tracking
| 추가하는 복잡도 | 왜 필요한가 | 더 단순한 대안을 안 쓴 이유 |
|---|---|---|
| 스냅샷 테이블 | 변경분만 보려면 지난 상태가 있어야 함 | 큐의 file_hash 만으로는 "열지 않고" 판단할 수 없음(해시하려면 파일을 다 읽어야 함) |
| 결과 재사용(REUSE_BY_HASH) | 공유폴더 사본이 많아 LLM 1대 부하를 줄임 | 큐 멱등은 doc_id 가 같아야만 동작 — 다른 경로의 사본은 못 거름 |
| 시간 창 · 큐 수위 대기 | 운영 NAS · 문서중앙화 실시간 요청 보호 | 큐 429 에 맡기면 스캔이 실패로 끝나고 다시 처음부터 |

## 위험과 대책
| 위험 | 대책 |
|---|---|
| 마운트 끊김을 대량 삭제로 오판 | 루트 열기 실패 · 오류 비율 > 10% · 중단 시 removed 판정 안 함(SC-004) |
| 첫 스캔 대량(수만 건)이 문서중앙화 실시간 요청을 밀어냄 | 스캔 작업 `PRIORITY: 3`(실시간 기본 5보다 낮음), QUEUE_HIGH_WATER |
| NAS 부하 | MAX_WORKERS 2, WINDOW, 변경 없는 파일은 열지 않음 |
| mtime 정밀도 · 시계 차이로 바뀐 파일을 놓침 | Phase 0 측정, FULL_HASH_EVERY_N 선택 |
| 같은 본문 재사용이 다른 doc 의 맥락(업무 기본등급 MD-005 · 폴더 상속)을 무시 | 재사용은 내용 판정만 연결. 업무 · 폴더 상속을 켠 고객은 `REUSE_BY_HASH: false` 권장(사용설명서에 명시) |
| 스냅샷 DB 쓰기와 워커 결과 쓰기 경합 | 배치 upsert(500행 단위), 필요 시 `DB_PATH` 분리 |

## 2단계(이번 범위 밖)
- watchdog(inotify · FSEvents · ReadDirectoryChangesW) 실시간 감시 모드 `REPO_SCAN.WATCH: true` — 이벤트는 같은 `process_path()` 로 보냄.
- 삭제 파일 결과의 N2SF 집계 제외 옵션, 루트별 등급 분포 리포트(MD-015 연계).
