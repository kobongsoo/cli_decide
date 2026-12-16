# Implementation Plan: MD-001 비동기 분류 API

- **Spec**: `specs/MD-001-async-classify-api/spec.md` · **기준 커밋**: `ea75986`

## Summary
`moai_decide/src/server/job_queue.py`(SQLite 작업 테이블 + 워커 스레드)를 추가하고 FastAPI에 async·jobs 엔드포인트를 연다. 워커는 기존 `_classify_and_save(request, batch_id)`를 호출하고, 끝나면 콜백을 보낸다.

## Technical Context
- **Language/Version**: Python 3.9(서버) — 현재 서버 런타임 기준
- **Primary Dependencies**: FastAPI, sqlite3(표준), threading, requests(콜백), hmac/hashlib(표준)
- **Storage**: 기존 `data/moai_decide_results.db`에 `classify_jobs` 테이블 추가, `classify_results`에 doc_id·job_id 컬럼
- **Testing**: unittest(`tests/test_unit.py` 스타일) — 신규 `tests/test_async_jobs.py`, 가짜 분류 함수 주입, 로컬 http.server로 콜백 수신 시험
- **Constraints**: LLM·VLM 서버가 각 1대라 동시성 기본 1, 동영상·CAD는 워커 타임아웃 설정 준수

## Constitution Check
- [x] 설정 주도: `settings.yaml`에 `ASYNC` 섹션(ENABLED, WORKERS, MAX_QUEUE, CALLBACK_SECRET, CALLBACK_RETRIES, CALLBACK_ALLOW_HOSTS)
- [x] security.py 검사: 경로 검사·API 키·콜백 호스트 검사 재사용
- [x] logits 확률 유지: 결과 형식은 기존 ClassifyResponse 그대로
- [x] 주석 관례 `# [bong][2026-12-xx]`

## Project Structure
```
moai_decide/src/server/job_queue.py     # (신규) JobStore(SQLite), JobWorker(스레드), 재시작 복구
moai_decide/src/server/callback.py      # (신규) 서명·전송·재시도
moai_decide/src/server/app.py           # POST /classify/async, GET /jobs, GET /jobs/{id}, POST /jobs/{id}/callback/retry, startup/shutdown 훅
moai_decide/src/server/schemas.py       # AsyncClassifyRequest, JobResponse, JobListResponse
moai_decide/src/server/result_store.py  # doc_id·job_id 컬럼 추가(ALTER, 없으면 추가)
moai_decide/src/server/security.py      # is_callback_url_allowed()
moai_decide/config/settings.yaml        # ASYNC 섹션
moai_decide/tests/test_async_jobs.py    # (신규)
doc/비동기분류API_사용설명서_202612xx.md   # 문서중앙화 연동 계약 포함
```

## Phase 0: Research
- **결정 1**: SQLite 큐(WAL 모드). **근거**: 이미 SQLite 결과 저장소가 있고 단일 서버. **대안**: Redis+RQ → 설치 구성 증가.
- **결정 2**: 워커는 FastAPI 프로세스 안 스레드. 모델 호출이 I/O 대기라 스레드로 충분.
- **결정 3**: 멱등 키 = (doc_id, file_hash, policy_hash 자리). MD-006에서 정책 해시를 붙인다.

## Phase 1: Design
- **API 계약**
```
POST /classify/async
{ "doc_id":"DOC-123", "source_type":"document", "path":"/data/a.hwpx",
  "options":{}, "callback_url":"https://dms.local/moai/callback", "priority":5 }
→ 202 { "job_id":"j_…", "status":"queued", "doc_id":"DOC-123", "deduplicated":false }

GET /jobs/{job_id} → { "job_id", "doc_id", "status", "attempts", "result": ClassifyResponse|null,
                       "callback_status":"pending|sent|failed|none", "created_at", "finished_at" }
```
- **콜백**: `POST callback_url`, 헤더 `X-Moai-Signature: sha256=<hex(hmac(secret, body))>`, `X-Moai-Job-Id`
- **quickstart**: settings `ASYNC.ENABLED: true` → 서버 재시작 → curl로 async 요청 → `GET /jobs/{id}` 폴링 → 로컬 수신기로 콜백 확인

## Complexity Tracking
| 추가 복잡도 | 이유 | 대안을 버린 이유 |
|---|---|---|
| 백그라운드 워커 스레드 | 접수와 처리를 분리 | 동기 처리로는 저장 흐름 차단 |

## 위험과 대책
- 워커가 모델 오류로 멈춤 → 작업별 try/except, attempts 상한 후 error.
- SQLite 동시 쓰기 → WAL + 짧은 트랜잭션, 결과 저장과 작업 갱신을 같은 연결 순서로.
