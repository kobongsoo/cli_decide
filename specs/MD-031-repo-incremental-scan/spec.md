# Feature Specification: 파일서버 · NAS 저장소 변경분 증분 스캔

- **Feature ID**: MD-031 · **폴더**: `specs/MD-031-repo-incremental-scan/`
- **작성일**: 2026-12-23 · **상태**: 1단계 구현 · 측정 끝 (2026-12-23, 실제 SMB · NFS 확인 남음)
- **기준 커밋**: c66c19b (cli_decide)
- **백로그 ID**: MD-031
- **입력**: 백로그 MD-031 (2026-12-23 등록, 난이도 중 · 우선순위 중 · 5~6MD)
  - 문서중앙화 저장 훅이 없는 공유폴더(SMB/NFS 마운트)를 순회해 경로 · 수정시각 · 크기 스냅샷과 비교하고, 새로 생기거나 바뀐 파일만 비동기 분류 큐에 넣는다. 실시간 감시(inotify) 옵션과 업무시간 외 스캔 · 동시성 제한을 둔다.
  - 근거: Spirion Sensitive Data Platform(Differential Scanning · 대규모 병렬 스캔), Varonis(2026-03 기술 해설: 주기 재스캔 대신 파일 활동 감시로 신규 · 변경 파일만 분류), Netwrix · Forcepoint 파일서버 커넥터. moai_decide 는 문서중앙화 이벤트(MD-001) · 정책 변경 재분류(MD-006)만 있음.
  - 기대 효과: 문서중앙화 미도입 기관 · 부서 공유폴더의 N2SF 초기 분류와 지속 분류 지원, 재스캔 비용 절감.
- **검토 반영(2026-12-23)** — 개발 권장, 공수 5~6MD → **1단계 4~5MD**
  1. 큐는 이미 있다. `POST /classify/async`(MD-001)가 경로 검사(`validate_source_path`) → 파일 sha256(`compute_source_hash`) → `JobStore.enqueue`(같은 doc_id · 같은 파일 · 같은 정책이면 기존 작업, 멱등) → 워커 순서로 처리한다. 스캐너는 **이 큐에 넣기만** 한다.
  2. 같은 내용 재사용 근거도 있다. `result_store.classify_results.content_sha256` 인덱스와 `find_by_hash()`(MD-002)로 같은 본문의 최근 성공 결과를 찾을 수 있다. 같은 정책 버전이면 다시 판정하지 않는다.
  3. 폴더를 순회하는 코드는 없다(`doc_loader` 는 파일 한 개 단위). 확장자 → 입력 유형은 `container_loader.source_type_for()` 가 이미 있다.
  4. **1단계는 주기 스캔만** 한다(수동 실행 + 시간 창). watchdog(inotify) 실시간 감시는 2단계로 미룬다.
  5. 스캐너는 원본 파일을 읽기만 한다(열기 · 해시 · 분류). 이동 · 삭제 · 속성 쓰기를 하지 않는다. 대상 폴더는 `SECURITY.ALLOWED_LOCAL_DIRS` 아래여야 한다.

> 이 문서의 요청 · 응답 예시는 구현 전에 쓴 예시이며 실제 결과가 아니다.

## 한눈에 보기

```
POST /scans {"root":"/Volumes/nas/설계팀"}
→ 202 {"scan_id":"s_…","status":"running"}

GET /scans/s_…   (첫 회)
→ {"status":"done","seen":10234,"new":10234,"changed":0,"removed":0,"queued":9871,"reused":363,"skipped":0}

(다음 날 같은 root 로 다시)
GET /scans/s_…
→ {"status":"done","seen":10248,"new":12,"changed":3,"removed":1,"queued":14,"reused":1,"skipped":0}
```

## User Scenarios & Testing

### User Story 1 — 공유폴더를 처음 스캔해 모든 파일을 분류 큐에 넣는다 (Priority: P1)
운영자가 공유폴더 루트를 주고 스캔을 시작한다. 시스템은 폴더를 순회해 지원 형식 파일을 모두 기록하고, 비동기 분류 큐에 넣는다. 진행률과 건수를 조회할 수 있다.

**Why this priority**: 문서중앙화가 없는 기관의 N2SF 초기 분류가 이 기능의 첫 목적이다. 증분(US2)도 첫 스냅샷이 있어야 가능하다.

**Independent Test**: 임시 폴더에 문서 5개(하위 폴더 포함) + 제외 패턴 파일 1개 + 지원하지 않는 확장자 1개를 만든다. 모의 분류기로 서버를 띄워 `POST /scans` → `GET /scans/{id}` 가 `new=5, queued=5, skipped=2` 를 보이고, `/jobs` 에 작업 5건이 생기는지 확인한다.

**Acceptance Scenarios**:
1. **Given** `REPO_SCAN.ROOTS` 에 등록되고 `ALLOWED_LOCAL_DIRS` 아래인 루트, **When** `POST /scans {"root": …}`, **Then** 202 와 `scan_id` 를 받고, 끝나면 `status=done`, `seen · new · queued` 건수가 맞다.
2. **Given** `ALLOWED_LOCAL_DIRS` 밖이거나 `ROOTS` 에 없는 경로, **When** `POST /scans`, **Then** 400 `PATH_NOT_ALLOWED` 이고 순회하지 않는다.
3. **Given** `EXCLUDE` 에 `~$*`, `.DS_Store`, `*/백업/*` 가 있음, **When** 스캔, **Then** 그 파일은 큐에 넣지 않고 `skipped` 로 센다.
4. **Given** 같은 루트의 스캔이 이미 실행 중, **When** 다시 `POST /scans`, **Then** 409 `SCAN_RUNNING` 과 기존 `scan_id` 를 돌려준다.

---

### User Story 2 — 다음 스캔에서는 새로 생기거나 바뀐 파일만 넣는다 (Priority: P1)
두 번째 스캔부터는 지난 스냅샷과 (경로, 수정시각, 크기)를 비교해 새 파일 · 바뀐 파일만 해시하고 큐에 넣는다. 지워진 파일은 `removed` 로 표시한다.

**Why this priority**: "변경분만"이 백로그의 핵심 가치(재스캔 비용 절감)다. US1 과 같은 MVP 에 들어간다.

**Independent Test**: US1 폴더를 스캔한 뒤 파일 1개 내용 수정, 1개 새로 추가, 1개 삭제, 1개는 `touch` 만(내용 그대로) 한 뒤 다시 스캔 → `new=1, changed=2, removed=1, queued=2, reused=1`(touch 파일은 해시가 같아 재분류 안 함).

**Acceptance Scenarios**:
1. **Given** 첫 스캔이 끝난 루트, **When** 아무것도 바꾸지 않고 다시 스캔, **Then** `new=0, changed=0, queued=0`, 파일을 해시하지 않는다(열지 않음).
2. **Given** 내용이 바뀐 파일, **When** 스캔, **Then** sha256 을 새로 계산해 큐에 넣고 `changed` 로 센다.
3. **Given** 수정시각만 바뀌고 내용은 같은 파일, **When** 스캔, **Then** 해시는 다시 계산하지만 해시가 같으면 큐에 넣지 않고 스냅샷만 갱신한다.
4. **Given** 지난 스냅샷에 있고 지금 없는 파일, **When** 스캔, **Then** 스냅샷에 `removed_at` 을 기록하고 `removed` 로 세며, 분류 결과는 지우지 않는다.

---

### User Story 3 — 같은 내용의 파일은 이미 있는 판정을 다시 쓴다 (Priority: P2)
다른 폴더에 복사된 같은 파일, 이름만 바뀐 파일은 같은 정책 버전으로 이미 성공한 판정이 있으면 LLM 을 다시 부르지 않고 그 결과를 연결한다.

**Why this priority**: 공유폴더에는 사본이 많다. 재분류를 줄이면 LLM 서버(동시 1대) 부하가 크게 준다. 다만 큐에 넣는 기본 동작만으로도 기능은 성립하므로 P2.

**Independent Test**: 같은 내용 파일 2개(다른 이름)를 둔 폴더를 스캔 → 첫 파일만 큐, 두 번째는 `reused` 로 세고 스냅샷에 첫 파일의 `request_id` 가 연결된다.

**Acceptance Scenarios**:
1. **Given** 같은 `content_sha256` · 같은 `policy_version` 의 성공 결과, **When** 스캔, **Then** 큐에 넣지 않고 `reused` 로 세며, 스냅샷 행에 그 결과의 `request_id` 를 적는다.
2. **Given** 같은 본문이지만 정책이 바뀐 뒤(`policy_version` 다름), **When** 스캔, **Then** 재사용하지 않고 큐에 넣는다.
3. **Given** `REPO_SCAN.REUSE_BY_HASH: false`, **When** 스캔, **Then** 같은 본문이라도 모두 큐에 넣는다(재사용 끔).

---

### User Story 4 — 업무시간 외에만, 정해진 동시성으로 돈다 (Priority: P3)
운영자는 스캔이 돌 수 있는 시간 창과 해시 동시성을 정한다. 창 밖에서는 스캔이 시작되지 않거나 멈췄다가 다음 창에서 이어간다. 큐가 가득하면 잠시 쉰다.

**Why this priority**: 운영 NAS 부하를 피하기 위한 안전장치다. 수동 실행만으로도 1단계 효과는 나므로 P3.

**Independent Test**: `WINDOW: "22:00-06:00"` 으로 두고 시계를 모의해 12:00 에 `POST /scans` → 409 `OUT_OF_WINDOW`(또는 `force=true` 이면 실행). 05:59 에 실행 중이면 06:00 에 `paused` 로 바뀌고 다음 창에 같은 `scan_id` 로 이어간다.

**Acceptance Scenarios**:
1. **Given** 시간 창 밖, **When** `POST /scans`(force 없음), **Then** 409 `OUT_OF_WINDOW` 와 다음 시작 가능 시각.
2. **Given** 스캔 도중 창이 끝남, **When** 끝나는 시각, **Then** `status=paused`, 이미 넣은 작업은 그대로 처리되고 다음 창에 이어서 순회한다.
3. **Given** 대기 작업이 `ASYNC.MAX_QUEUE` 의 90% 이상, **When** 스캔, **Then** 큐에 넣기를 멈추고 기다린다(429 로 실패하지 않음). 진행 응답에 `waiting_queue=true`.

### Edge Cases
- 마운트가 끊긴 루트(디렉터리 열기 실패): 스캔을 `error` 로 끝내고, **스냅샷의 파일을 removed 로 바꾸지 않는다**(끊김을 삭제로 오판하지 않음).
- 하위 폴더 하나의 권한 거부: 그 폴더만 `errors` 에 적고 계속한다.
- 심볼릭 링크: 따라가지 않는다(루트 밖으로 나가는 것을 막음). realpath 가 루트 밖이면 건너뜀.
- 스캔 중 파일이 바뀌는 중(쓰기 중): 해시 전후 크기 · 수정시각이 다르면 이번 회는 건너뛰고 다음 회에 다시 본다.
- 아주 큰 파일(`LIMITS` 의 파일 크기 상한 초과): 큐에 넣지 않고 `skipped(too_large)`.
- 파일 수가 매우 많은 루트(수십만): 스냅샷 비교는 DB 에서 하고 전체 목록을 메모리에 올리지 않는다.
- 서버 재시작: 실행 중이던 스캔은 `interrupted` 로 표시하고, 다시 시작하면 스냅샷 기준으로 처음부터 비교한다(이미 넣은 작업은 큐의 멱등으로 중복되지 않음).
- 경로 이름 인코딩: macOS NFD · 윈도우 공유 NFC 차이로 같은 파일이 새 파일처럼 보이지 않도록 경로를 NFC 로 정규화해 저장한다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 `POST /scans {"root", "force"?}` 로 스캔을 시작하고 202 와 `scan_id` 를 돌려줘야 한다. 루트는 `REPO_SCAN.ROOTS` 목록에 있고 `validate_source_path`(ALLOWED_LOCAL_DIRS)를 통과해야 한다.
- **FR-002**: 시스템은 `GET /scans/{scan_id}` 로 상태(running/paused/done/error/interrupted) · 진행(seen) · 건수(new · changed · removed · queued · reused · skipped · errors)를, `GET /scans` 로 최근 스캔 목록을 돌려줘야 한다.
- **FR-003**: 시스템은 루트를 `os.scandir` 로 재귀 순회하고 심볼릭 링크를 따라가지 않으며, `EXCLUDE` glob 패턴과 지원 확장자(`source_type_for` 로 유형을 정하지 못하면 제외)로 거른다.
- **FR-004**: 시스템은 파일마다 (루트, 상대 경로, 수정시각, 크기, sha256, 마지막 본 시각, removed_at, job_id, request_id)를 스냅샷 테이블에 둬야 한다.
- **FR-005**: 시스템은 (수정시각, 크기)가 지난 스냅샷과 같은 파일을 열지 않아야 한다. 다르거나 새 파일만 sha256 을 계산한다.
- **FR-006**: 시스템은 해시가 바뀌었거나 새 파일인 경우에만 기존 비동기 큐(`JobStore.enqueue`, doc_id = 루트 ID + 상대 경로)에 넣어야 한다. 콜백은 쓰지 않는다.
- **FR-007**: `REUSE_BY_HASH` 가 켜져 있으면, 같은 `content_sha256` 과 현재 `policy_version` 의 성공 결과가 있을 때 큐에 넣지 않고 그 `request_id` 를 연결해야 한다.
- **FR-008**: 시스템은 이번 순회에서 보지 못한 파일에 `removed_at` 을 기록해야 한다. 단, 순회가 정상 종료됐을 때만 한다(오류 · 중단 시 removed 판정 안 함).
- **FR-009**: 시스템은 원본 파일을 읽기만 해야 한다(쓰기 · 이동 · 삭제 · 속성 변경 없음).
- **FR-010**: 시스템은 해시 동시성(`MAX_WORKERS`), 시간 창(`WINDOW`), 큐 여유(`ASYNC.MAX_QUEUE` 기준)를 지켜야 한다. 같은 루트의 동시 스캔은 하나만 허용한다.
- **FR-011**: 모든 설정은 `settings.yaml` 의 `REPO_SCAN` 섹션에서 읽고, 기본은 꺼짐(`ENABLED: false`, 꺼지면 `/scans` 는 503)이어야 한다. `ASYNC.ENABLED` 가 꺼져 있으면 시작하지 않는다.
- **FR-012**: 스캔 결과로 큐에 넣은 작업은 기존 `/jobs` · 결과 조회 · N2SF 리포트(MD-015)에 다른 작업과 같은 형식으로 나타나야 한다.

### Key Entities
- **ScanRoot**: 등록된 스캔 대상(이름, 절대 경로, 루트 ID = 경로 해시 앞 12자). `REPO_SCAN.ROOTS` 에서 온다.
- **ScanRun**: 한 번의 스캔(scan_id, root_id, 시작 · 끝 시각, 상태, 건수, 오류 목록 앞 100개).
- **FileSnapshot**: 파일별 마지막 상태(root_id, rel_path, mtime_ns, size, sha256, last_seen_scan, removed_at, job_id, request_id).

## Success Criteria
- **SC-001**: 변경 없는 재스캔에서 파일을 하나도 열지 않는다(해시 계산 0회). 1만 개 합성 폴더 로컬 SSD 기준 재스캔 30초 이내.
- **SC-002**: 수정 · 추가 · 삭제 · touch 섞인 시험 폴더에서 new · changed · removed · queued · reused 건수가 정답과 100% 같다.
- **SC-003**: 같은 내용 사본 비율이 30% 인 합성 폴더에서 큐에 넣는 건수가 (전체 − 사본 수)와 같다(재사용 정확).
- **SC-004**: 마운트 끊김 시나리오에서 removed 로 잘못 바뀐 파일 0건.
- **SC-005**: 스캔이 원본을 바꾸지 않는다: 스캔 전후 대상 폴더 모든 파일의 (mtime, size, sha256) 동일, 새 파일 0개.
- **SC-006**: 기존 비동기 큐 시험(`tests/test_async_jobs.py`) · 단위 시험 전부 통과(회귀 없음).

## Assumptions
- 공유폴더는 moai_decide 서버 장비에 읽기 전용 계정으로 마운트된다(SMB/NFS 접속 자체는 이 기능 밖).
- 수정시각 · 크기가 같은데 내용이 바뀌는 경우는 드물다고 보고, 주기적 전수 해시(`FULL_HASH_EVERY_N`)를 선택으로 둔다(기본 0 = 안 함).
- 분류 자체 성능 · 결과 형식은 기존 `_classify_and_save` 그대로다. 대량 초기 분류의 처리량은 LLM 서버 1대(ASYNC.WORKERS 1)에 묶인다 — 스캐너가 이를 빠르게 하지는 않는다.
- doc_id 는 문서중앙화 ID가 아니라 `"fs:<root_id>:<상대경로>"` 형식을 쓴다.

## 결정 (2026-12-23 사용자 확인)
1. 첫 실사용 NAS 는 미정 → 합성 파일 1만 개로 먼저 검증한다. 스캔 기록은 결과 DB 와 같은 파일에 둔다.
2. 스캔 시작은 수동 `POST /scans` + 외부 cron 으로 충분하다. 서버 안 예약 기능은 만들지 않는다.
3. 지워진 파일은 결과를 남기고 "삭제됨"으로 표시하되 N2SF 집계에서는 뺀다. 옮긴 파일 · 사본이 기대는 판정은 남긴다.

## 구현하며 바꾼 규칙 (위 내용보다 우선)
- **FR-006 · FR-007**: 자기 판정이 있는 파일의 내용이 바뀌면 재사용하지 않고 늘 새 작업으로 넣는다(A→B→A 로 되돌린 파일의 최신 등급이 틀리지 않게).
- **FR-007**: 재사용은 입력 유형 · `system_id` · `repository` 도 같을 때만. 같은 스캔 안의 사본은 기다리는 작업에 연결한다. 원본이 바뀌면 사본을 자기 작업으로 다시 넣는다.
- **FR-008**: 못 연 폴더 아래 파일은 삭제로 보지 않는다. 파일이 있던 루트에서 하나도 못 찾거나 도중에 마운트가 바뀌면 `error` 로 끝낸다.
- 스캔 작업의 본문 해시는 접수 때가 아니라 판정할 때의 파일로 저장한다.
- `POST /scans` 에 `retry_failed`(판정이 실패한 파일 다시 넣기)를 더했다.
