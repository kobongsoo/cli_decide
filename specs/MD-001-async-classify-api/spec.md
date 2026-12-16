# Feature Specification: 문서중앙화 연동용 비동기 분류 API

- **Feature ID**: MD-001 · **폴더**: `specs/MD-001-async-classify-api/`
- **작성일**: 2026-12-16 · **상태**: Draft
- **기준 커밋**: cli_decide `ea75986`(로컬) / GitHub `0c1396a` — 코드는 `moai_decide/` 아래
- **입력**: 백로그 MD-001 "문서중앙화 저장 시점 비동기 분류 API"(근거: 국내 문서중앙화는 등급을 통제 키로 쓰지만 자동 판정 엔진이 없음, Purview·Varonis의 저장소 연동 자동 분류)
- **검토 반영**: 현재는 동기 `POST /classify`·`/classify/batch`만 있고 `result_store`(SQLite)에 doc_id·작업 상태가 없다. 큐는 **SQLite 작업 테이블 + 서버 내 워커 스레드**로 시작한다(Redis 불필요). 문서중앙화 쪽 저장 훅·문서 ID 제공 여부는 미확인이라 콜백 규격을 먼저 계약으로 고정한다. MD-002·006·007의 선행 과제.

## User Scenarios & Testing

### User Story 1 — 저장 이벤트로 분류 요청, 즉시 접수 응답 (Priority: P1)
문서중앙화가 파일 저장 직후 `POST /classify/async`로 문서 ID와 경로를 보내면, 서버는 바로 job_id를 돌려주고 뒤에서 분류한다.

**Why this priority**: 동기 분류는 CAD·동영상에서 수십 초~수 분 걸려 저장 흐름을 막는다. OEM 연동의 전제 조건이다.

**Independent Test**: 동영상 1건·문서 3건을 async로 보내고 응답 시간(< 200ms)과 `GET /jobs/{id}` 상태 변화(queued → running → done)를 확인한다.

**Acceptance Scenarios**:
1. **Given** 유효한 요청(doc_id, source_type, path), **When** 보내면, **Then** 202와 `{job_id, status:"queued"}`를 200ms 안에 받는다.
2. **Given** 처리가 끝나면, **When** `GET /jobs/{job_id}`를 호출하면, **Then** `status:"done"`과 기존 `/classify`와 같은 `ClassifyResponse`가 들어 있다.
3. **Given** 같은 doc_id와 같은 파일 해시로 다시 요청하면, **When** 보내면, **Then** 새 작업을 만들지 않고 기존 job_id를 돌려준다(멱등).

### User Story 2 — 결과 콜백 (Priority: P1)
요청에 `callback_url`이 있으면 분류가 끝난 뒤 서버가 결과를 서명(HMAC)해 POST하고, 실패하면 정해진 횟수만큼 재시도한다.

**Why this priority**: 문서중앙화가 폴링 없이 등급 메타를 반영할 수 있어야 한다.

**Acceptance Scenarios**:
1. **Given** callback_url, **When** 작업이 끝나면, **Then** 콜백 본문에 doc_id·job_id·결과·`X-Moai-Signature` 헤더가 실린다.
2. **Given** 콜백 서버가 500을 3번 반환하면, **When** 재시도가 끝나면, **Then** 작업은 `done`, `callback_status:"failed"`로 남고 `POST /jobs/{id}/callback/retry`로 다시 보낼 수 있다.

### User Story 3 — 작업 목록·통계 (Priority: P2)
운영자가 `GET /jobs?status=failed&doc_id=…`로 작업을 조회하고 대기 길이·평균 처리 시간을 본다.

### Edge Cases
- 서버 재시작 시 `running` 작업은 `queued`로 되돌려 다시 처리한다.
- 대기열 상한(`ASYNC.MAX_QUEUE`) 초과 시 429.
- callback_url은 `SECURITY.BLOCK_PRIVATE_URLS` 규칙의 예외 목록(`ASYNC.CALLBACK_ALLOW_HOSTS`)에 있는 호스트만 허용(SSRF 방지).
- 입력 경로 검사는 기존 `validate_source_path`를 그대로 쓴다.

## Requirements

### Functional Requirements
- **FR-001**: 시스템은 `POST /classify/async`(doc_id, source_type, path, options, callback_url?, priority?)를 받아 작업을 저장하고 202를 반환해야 한다.
- **FR-002**: 시스템은 doc_id + 파일 해시(로컬은 sha256, URL은 ETag/길이 또는 다운로드 후 해시)로 멱등성을 보장해야 한다.
- **FR-003**: 시스템은 설정된 동시성(`ASYNC.WORKERS`, 기본 1 — 모델 서버 1대 기준)으로 작업을 처리하고 기존 `_classify_and_save` 경로를 재사용해야 한다.
- **FR-004**: 시스템은 `GET /jobs/{job_id}`, `GET /jobs`(필터·페이지)를 제공해야 한다.
- **FR-005**: 시스템은 콜백을 HMAC-SHA256(`ASYNC.CALLBACK_SECRET`)으로 서명하고 지수 백오프로 최대 N회 재시도해야 한다.
- **FR-006**: 시스템은 `classify_results`에 doc_id·job_id 컬럼을 추가하고 기존 행과 호환되어야 한다(마이그레이션).
- **FR-007**: 시스템은 API_KEY 검사를 async·jobs 엔드포인트에도 적용해야 한다.

### Key Entities
- **ClassifyJob**: job_id, doc_id, source_type, path, file_hash, options_json, status(queued|running|done|error), priority, attempts, request_id(결과 연결), callback_url, callback_status, created_at, started_at, finished_at
- **CallbackPayload**: doc_id, job_id, status, result(ClassifyResponse), policy_version(MD-006 정책 묶음 지문, MD-006 1단계 이후)

### Success Criteria
- **SC-001**: 접수 응답 p95 < 200ms.
- **SC-002**: 서버 강제 종료 후 재시작 시 유실 작업 0건.
- **SC-003**: 동일 문서 중복 요청 100건에 작업 1건만 생성.
- **SC-004**: 기존 `/classify`·`/classify/batch` 단위 시험(tests/test_unit.py) 모두 통과.

## Assumptions
- 문서중앙화는 저장·수정 시 HTTP 호출을 할 수 있고, 문서 고유 ID(향후 '지식 ID')를 보낸다.
- 1단계는 단일 서버 프로세스. 다중 노드 확장은 범위 밖.

[NEEDS CLARIFICATION: 문서중앙화(엠파워 등)가 보내는 문서 ID의 형식과, 원본 파일을 경로로 줄지 다운로드 URL(서명된)로 줄지?]
