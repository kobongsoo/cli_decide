---
type: Spec
title: "MD-001 비동기 분류 API (작업 큐 · 콜백)"
description: 문서 ID 와 경로를 받아 바로 job_id 를 돌려주고 뒤에서 분류한 뒤, 작업 조회나 서명된 콜백으로 결과를 알리는 API.
resource: ../MD-001-async-classify-api/spec.md
sources:
- id: s1
  resource: ../MD-001-async-classify-api/spec.md
  title: MD-001-async-classify-api spec.md
tags:
- 비동기 분류
- 작업 큐
- 콜백
- 웹훅
- 문서중앙화 연동
- 중복 요청
- 재시도
- async
- job queue
- callback
- HMAC
- doc_id
---

# 언제 읽나

* 파일 저장 이벤트로 분류를 요청하고 기다리지 않게 연동할 때
* 콜백이 안 오거나 서명이 안 맞는 문의를 볼 때
* 같은 문서를 다시 보냈는데 새 작업이 안 생기는 이유를 볼 때
* 재분류 · 공유폴더 스캔처럼 작업 큐를 쓰는 기능을 고칠 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /classify/async` | API. 접수만 하고 202 | `moai_decide/src/server/app.py` |
| `GET /jobs` · `GET /jobs/{job_id}` | API. 작업 목록 · 통계, 작업 하나 | `moai_decide/src/server/app.py` |
| `POST /jobs/{job_id}/callback/retry` | API. 콜백 다시 보내기 | `moai_decide/src/server/app.py` |
| `JobStore` · `JobWorker` | SQLite 작업 표(`classify_jobs`) · 처리 스레드 | `moai_decide/src/server/job_queue.py` |
| `compute_source_hash` | 중복 확인용 파일 해시 | `moai_decide/src/server/job_queue.py` |
| `CallbackSender` · `build_payload` · `sign_body` | 콜백 전송 · 본문 · 서명 | `moai_decide/src/server/callback.py` |
| `is_callback_url_allowed` | 콜백 주소 검사 | `moai_decide/src/server/security.py` |
| `ASYNC` | 설정 절 | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본은 꺼짐(`ASYNC.ENABLED: false`)이고, 꺼져 있으면 503 이다. 재분류(MD-006)와 공유폴더 스캔(MD-031)도 이 큐가 켜져 있어야 한다.
* Redis 없이 SQLite 표와 서버 안 스레드로 처리한다. 서버 한 대가 기준이고, 모델 서버가 하나씩이라 동시 처리 기본값은 1이다.
* 문서 ID · 파일 해시 · 정책 묶음 지문이 모두 같으면 새 작업을 만들지 않고 기존 작업을 돌려준다. 실패로 끝난 작업은 예외다.
* URL 입력은 내려받지 않고 ETag · 길이 · 수정 시각으로 해시를 만든다. 접수 응답이 늦어지지 않게 하려는 것이다.
* 콜백은 허용 목록(`CALLBACK_ALLOW_HOSTS`)의 호스트에만, HMAC-SHA256 서명을 붙여 보낸다. 비밀값이나 허용 목록이 비면 거절한다.
* 콜백이 끝내 실패해도 분류 작업은 `done` 이다. 콜백 상태는 따로 남기고 다시 보낼 수 있다.
* 서버가 멈췄다 켜지면 처리 중이던 작업을 대기로 되돌려 다시 처리한다.

# 문서

* [spec](<../MD-001-async-classify-api/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-001-async-classify-api/plan.md>) - 구조와 API 계약
* [tasks](<../MD-001-async-classify-api/tasks.md>) - 작업 목록
* [비동기분류API 사용설명서](<../MD-001-async-classify-api/비동기분류API_사용설명서_20261216.md>) - 켜는 법, 연동 계약, 서명 검증 예제

# 관련 스펙

* [MD-002 등급 라벨](<MD-002-label-writeback.md>) - 콜백 본문에 넣는 서명된 라벨
* [MD-006 정책 버전 · 재분류](<MD-006-policy-version-reclassify.md>) - 중복 확인에 쓰는 정책 지문, 재분류 작업
* [MD-007 문서 ID 등급 조회](<MD-007-grades-lookup-api.md>) - 콜백 뒤 바뀐 등급을 확인하는 길
* [MD-031 공유폴더 증분 스캔](<MD-031-repo-incremental-scan.md>) - 바뀐 파일을 이 큐에 넣음
