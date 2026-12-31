# Implementation Plan: 사용자 PC 문서 수집 · 분류 에이전트

- **Feature ID**: MD-040 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-31 · **판**: v2 · **기준 커밋**: cli_decide `aaa3eaf` · **백로그 ID**: MD-040
- **v2 바뀐 점**: ① 배포를 MD-049 MSI 의 선택 구성 요소로(PowerShell 은 개발 시험용) ② 관리자 리포트 추가 — `POST /agent/inventory` · `GET /agent/report` · 웹 화면 `/ui/agents` · CSV, 파일 이름은 `REPORT_FILE_NAMES` 일 때만(US5, FR-012~015). 스펙: [spec-v2.md](spec-v2.md) · 작업: [tasks-v2.md](tasks-v2.md)

## Summary

두 부분으로 나눈다. ① **서버**(`moai_decide/src/server/`)에 PC 전용 API 두 개 — 해시로 등급 묻기(`POST /agent/grades/by-hash`)와 파일 올려 판정 맡기기(`POST /agent/upload`, 받은 파일은 임시 폴더 → `/classify/async` 와 같은 작업 큐 → 판정 뒤 삭제) — 와 결과 조회(`GET /agent/jobs/{id}`)를 `PC_AGENT` 설정 절로 더한다. 인증은 MD-048 의 PC 출입증 모델을 PC 에이전트 범위로 넓혀 쓴다. ② **PC 에이전트**(`moai_decide/agent/`, 새 폴더)는 파이썬 단일 실행 파일로, `repo_scanner.py` 의 스냅샷 · 제외 규칙 로직을 가져와 지정 폴더 변경분만 찾고, 해시 조회 → 미판정만 업로드 → 결과를 로컬 SQLite 와 목록 화면(작은 로컬 웹 페이지 또는 트레이 창)에 보인다.

## Technical Context

- **서버**: Python 3.12, FastAPI(`src/server/app.py`), SQLite 결과 저장소(`result_store.py`, `content_sha256` 색인 있음), 작업 큐(`job_queue.py`)
- **PC 에이전트**: Python 3.12 + PyInstaller(윈도우 단일 exe), 표준 라이브러리 + requests + keyring(OS 자격 증명 저장소)
- **재사용**: `repo_scanner.py`(`walk_root` · `is_excluded` · `build_extension_map` · 스냅샷 비교), `grades.py`(`effective_grade` · `build_grade_entry`), `security.py`(API 키 · 경로 허용), `WEB_UI.TMP_DIR` 업로드 임시 폴더 원칙, MD-048 출입증(구현되면 그 모듈, 아니면 이 스펙에서 최소판)
- **설치**: MD-049 MSI 에 `PcAgent` 구성 요소로 넣음(v2 확정). 개발 시험용으로만 `agent/install/moai_agent_setup.ps1`(`addin/install/moai_addin_setup.ps1` 방식)
- **테스트**: 서버 `tests/test_pc_agent_api.py`, 에이전트 `agent/tests/`(pytest, 가짜 서버), 측정 `tools/measure_pc_agent.py`
- **성능 목표**: 변화 없는 1만 파일 다시 스캔 30초 이하, 해시 조회 100건 묶음 요청
- **제약**: 파일 이름 · 경로를 서버로 보내지 않음. 업로드 파일은 판정 뒤 삭제. 원본 파일은 읽기만(1단계).

## Constitution Check

| 원칙 | 이 설계 |
|---|---|
| settings.yaml 로 설정 주도 | 서버 `PC_AGENT` 절(ENABLED: false · TMP_DIR · MAX_FILE_MB · MAX_BATCH · DEVICE_SCOPES), 에이전트 설정은 `agent_settings.yaml`(설치 때 씀) ✅ |
| security.py 로 검사 | 업로드 임시 폴더는 `ALLOWED_LOCAL_DIRS` 안, 확장자 허용 목록, 크기 상한, 출입증 범위 검사 ✅ |
| logits 확률 유지 | 판정 경로는 기존 `/classify/async` 와 같음. 응답에 확률 포함 ✅ |
| 주석 `[bong][날짜]` | `[bong][2026-12-31] MD-040` ✅ |
| 카드 · 색인 공개 원칙 | 카드에 고객 · 사내 주소 · 경로 없음 ✅ |

## Project Structure

```
moai_decide/
├── config/settings.yaml               # 고침: PC_AGENT 절 (ENABLED: false)
├── src/web/agent_report.js            # 새로(v2): 관리자 리포트 화면 (기존 src/web 화면 방식)
├── src/server/
│   ├── pc_agent_api.py                # 새로: /agent/grades/by-hash · /agent/upload · /agent/jobs/{id} · /agent/inventory(v2), 출입증 범위 검사
│   ├── pc_agent_report.py             # 새로(v2): 관리자 리포트 — GET /agent/report(JSON · CSV), PC 별 건수 · 스캔 멈춤 · C/S 목록
│   ├── web_ui.py                      # 고침(v2): /ui/agents 화면 라우트
│   ├── pc_agent_store.py              # (v2) agent_inventory 표 추가
│   ├── pc_agent_store.py              # 새로(MD-048 미구현이면): 등록 코드 · PC 출입증 최소판 (해시만 저장)
│   ├── result_store.py                # 고침: latest_by_sha256(hashes) 조회 함수
│   ├── job_queue.py                   # 고침: 작업 끝나면 임시 업로드 파일 지우기 훅(source="pc_agent")
│   ├── app.py                         # 고침: 라우트 등록 · 시작 검사
│   └── schemas.py                     # 고침: HashGradesRequest/Response · AgentUploadResponse
├── agent/                             # 새로: PC 에이전트
│   ├── moai_agent/
│   │   ├── __main__.py                # 실행: scan · status · ui
│   │   ├── config.py                  # agent_settings.yaml 읽기 (서버 주소 · 폴더 · 확장자 · 시간대)
│   │   ├── snapshot.py                # repo_scanner 로직 이식: 폴더 훑기 · 제외 · (path,mtime,size) 비교 · 로컬 SQLite
│   │   ├── client.py                  # 서버 API (해시 조회 · 업로드 · 결과), 출입증은 keyring
│   │   ├── scanner.py                 # 한 번 스캔: 변경분 → 해시 → 조회 → 업로드 대기열 → 결과 반영
│   │   └── ui.py                      # 목록 화면 (127.0.0.1 로컬 페이지, 경로는 PC 안에서만)
│   ├── install/
│   │   ├── moai_agent_setup.ps1       # 개발 시험용 설치 · 등록 · 작업 스케줄러 등록
│   │   ├── pc_agent.wxs               # 새로(v2): MD-049 MSI 에 넣을 PcAgent 구성 요소 조각 (exe · 설정 · 작업 스케줄러 · 제거 정리)
│   │   └── 설치.bat
│   ├── build.spec                     # PyInstaller
│   └── tests/
│       └── test_agent_scan.py
├── tests/test_pc_agent_api.py         # 새로: 서버 API 시험
└── tools/measure_pc_agent.py          # 새로: SC-001 · SC-002 · SC-003 측정
```

## Phase 0: Research

| 결정 | 근거 | 버린 대안 |
|---|---|---|
| 해시 조회 API 신설 | 결과 저장소에 `content_sha256` 색인은 있으나 API 없음. 업로드를 줄이는 핵심 | 매번 업로드 — 망 · 서버 부하 |
| 업로드 전용 API 신설 | `/classify/async` 는 서버가 읽는 경로 · URL 만 받음 | PC 를 공유 폴더로 열기 — 기관 보안상 불가 |
| 판정 뒤 업로드 파일 삭제 | 웹 화면 업로드(`WEB_UI.TMP_DIR`) 와 같은 원칙, 문서 원본을 서버에 쌓지 않음 | 보관 — 문서 사본이 서버에 남음 |
| 경로 · 이름 비전송, PC 별 무작위 doc_key | 개인 PC 파일 이름도 민감할 수 있음 | 경로 전송 — 리포트에는 편하지만 노출 |
| 파이썬 + PyInstaller | 서버 스냅샷 로직 그대로 이식, 개발 빠름 | Rust — 성능 문제 확인 뒤 |
| 인증은 MD-048 출입증 모델 | 키 입력 없는 PC 등록이 이미 설계됨, 범위만 다름 | 공용 API 키를 PC 에 심기 — 유출 시 전체 API 노출 |
| 1단계는 작업 스케줄러로 주기 실행 | 상주 서비스보다 단순, 실패 복구 쉬움 | 윈도우 서비스 · 실시간 감시 — 2단계 |
| (v2) MD-049 MSI 의 선택 구성 요소 | 사용자 확정. 기관은 설치 파일 하나로 반입 · 배포, 워드 등급 확인과 등록 코드 · 서버 주소를 같이 씀 | 별도 설치 파일 |
| (v2) 관리자 리포트는 PC 가 알린 목록 요약으로 | 해시 조회만으로는 어느 PC 에 무엇이 있는지 서버가 모름 | 서버가 PC 를 훑기 — 불가 |
| (v2) 리포트 파일 이름은 설정으로만 | 직원 PC 파일 이름도 민감할 수 있음, 기관이 정하게 | 늘 싣기 · 늘 빼기 |

## Phase 1: Design

### 서버 API

| 메서드 · 경로 | 입력 | 출력 |
|---|---|---|
| POST /agent/grades/by-hash | `{"sha256": ["…", …]}` (최대 MAX_BATCH) | `[{sha256, grade, item_no, probability, policy_version, is_current_policy, classified_at} | {sha256, status:"unknown"}]` |
| POST /agent/upload | multipart: file, `doc_key`, `ext`, `sha256` | `{job_id, status:"queued"}` · 같은 sha256 이 판정 중이면 그 job_id |
| GET /agent/jobs/{job_id} | — | `{status, grade, item_no, probability}` (자기 PC 작업만) |

| POST /agent/inventory (v2) | `{"scanned_at", "items": [{doc_key, ext, sha256, grade, item_no, status, file_name?}]}` | `{received}` |
| GET /agent/report (v2, 관리자) | `?device=&grade=&format=json|csv` | PC 별 `{device, name, last_scan, counts{C,S,O,unknown}, stale, items[C/S]}` |
| GET /ui/agents (v2, 관리자) | — | 관리자 리포트 화면 |

`/agent/*`(report 제외)는 PC 출입증 헤더(`X-Moai-Device`)만 받고 다른 경로는 이 출입증으로 거부. `/agent/report` · `/ui/agents` 는 관리자(API 키 · 관리자 역할)만. `PC_AGENT.ENABLED=false` 면 404.

### PC 로컬 DB (agent SQLite)

```
files(path PRIMARY KEY, mtime, size, sha256, doc_key, grade, item_no, status, checked_at, job_id)
```

### agent_settings.yaml (설치 때 생성)

```yaml
server: "https://moai.example:9100"
folders: ["%USERPROFILE%\\Desktop", "%USERPROFILE%\\Documents"]
extensions: [".hwp", ".hwpx", ".docx", ".xlsx", ".pptx", ".pdf", ".txt", ".dwg", ".dxf"]
exclude: ["~$*", "*.tmp", "*/AppData/*"]
upload_window: "18:00-08:00"
max_file_mb: 200
max_uploads_per_run: 50
```

### quickstart

```bash
cd moai_decide
.venv/bin/python -m pytest tests/test_pc_agent_api.py agent/tests -q
# settings.yaml: PC_AGENT.ENABLED: true, 서버 실행 (가짜 LLM)
.venv/bin/python -m agent.moai_agent scan --config agent/tests/sample_settings.yaml
.venv/bin/python -m agent.moai_agent ui          # 127.0.0.1 목록 화면
.venv/bin/python tools/measure_pc_agent.py
```

## Complexity Tracking

| 늘어나는 것 | 왜 | 단순한 안을 버린 까닭 |
|---|---|---|
| 새 실행 파일 · 새 폴더 `agent/` | PC 에서 돌아야 함 | 서버 스캔 확장 — PC 에 닿을 수 없음 |
| 서버 API 3개 · 출입증 범위 | PC 는 최소 권한이어야 함 | 공용 API 키 — 권한 과다 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| MD-049 MSI 가 아직 구현 전 | 에이전트 기능(US1)은 PowerShell 시험 설치로 먼저 만들고, MSI 구성 요소 조각(pc_agent.wxs)은 MD-049 구현 때 합침 |
| 리포트로 파일 이름 노출 | 기본 끔, 켜도 이름만(경로 없음), SC-003 측정에 inventory 포함 |
| 업로드가 서버 판정 큐를 메움 | `PRIORITY` 낮게(스캔과 같은 3), 서버 `MAX_QUEUE` 429 면 에이전트는 다음 창에 다시 |
| PC 성능 부하 | 변경분만 해시, 한 번 업로드 수 상한, 시간대 |
| 경로 · 이름 유출 | 요청 필드 화이트리스트, SC-003 측정 |
| 업로드 파일 잔존 | 작업 끝 · 오류 · 서버 재시작 때 임시 폴더 정리, SC-005 측정 |
