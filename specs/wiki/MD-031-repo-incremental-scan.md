---
type: Spec
title: "MD-031 공유폴더 변경분 증분 스캔"
description: 파일서버 · NAS 폴더를 돌며 새로 생기거나 바뀐 파일만 비동기 분류 큐에 넣는 /scans API. 같은 내용은 이미 있는 판정을 다시 씀.
resource: ../MD-031-repo-incremental-scan/spec.md
sources:
- id: s1
  resource: ../MD-031-repo-incremental-scan/spec.md
  title: MD-031-repo-incremental-scan spec.md
tags:
- 공유폴더
- 파일서버
- NAS
- SMB
- NFS
- 증분 스캔
- 변경분
- incremental scan
- repo scan
- 스냅샷
- 재사용
- scans
---

# 언제 읽나

* 문서중앙화가 없는 공유폴더를 한꺼번에 분류할 때
* 다시 스캔했는데 파일이 큐에 안 들어간 까닭을 볼 때
* 삭제된 파일 · 사본 · 되돌린 파일의 처리를 볼 때
* 스캔 시간대와 NAS 부하를 조절할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `POST /scans` · `GET /scans` · `GET /scans/{scan_id}` | API. 시작 · 목록 · 진행 | `moai_decide/src/server/scan_api.py` |
| `RepoScanService` · `ScanRunner` | 스캔 관리 · 한 번의 스캔 | `moai_decide/src/server/repo_scanner.py` |
| `ScanStore` | 표 `scan_runs` · `scan_snapshots` (결과 DB 와 같은 파일) | 같은 파일 |
| `walk_root` · `hash_stable` | 폴더 순회 · 쓰는 중인 파일 거르기 | 같은 파일 |
| `find_reusable` | 다시 쓸 판정 찾기 | 같은 파일 |
| `REPO_SCAN` | 설정 절 (`ROOTS` · `WINDOW` · `REUSE_BY_HASH` 등) | `moai_decide/config/settings.yaml` |

# 핵심 결정

* 기본 꺼짐. `REPO_SCAN.ENABLED` 와 `ASYNC.ENABLED` 가 모두 켜져야 하고, 아니면 503 이다.
* 스캐너는 큐에 넣기만 한다. 원본은 읽기만 하고, `ROOTS` 에 등록되고 허용 폴더 안인 곳만 돈다. 심볼릭 링크는 따라가지 않는다.
* 수정시각 · 크기가 같으면 파일을 열지 않는다. 달라졌을 때만 해시를 계산한다.
* 재사용은 본문 · 정책 버전 · 입력 유형 · 시스템 태그가 모두 같을 때만. 업무 기본등급을 쓰는 곳은 `REUSE_BY_HASH: false` 를 권한다.
* 자기 판정이 있는 파일의 내용이 바뀌면 재사용하지 않고 새로 판정한다(되돌린 파일의 최신 등급이 틀리지 않게).
* 지워진 파일은 결과를 남기고 N2SF 집계에서만 뺀다. 마운트가 끊긴 것을 삭제로 보지 않는다.
* 서버 안 예약과 실시간 감시는 없다. 주기 실행은 외부 cron 이 `POST /scans` 를 부른다.

# 문서

* [spec](<../MD-031-repo-incremental-scan/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-031-repo-incremental-scan/plan.md>) - 구조와 결정, 고치는 곳
* [tasks](<../MD-031-repo-incremental-scan/tasks.md>) - 작업 목록
* [사용설명서](<../MD-031-repo-incremental-scan/저장소증분스캔_사용설명서_20261223.md>) - 설정 · 실행
* [평가보고서](<../MD-031-repo-incremental-scan/저장소증분스캔_평가보고서_20261223.md>) - 재스캔 시간 · 건수 확인

# 관련 스펙

* [MD-001 비동기 분류 API](<MD-001-async-classify-api.md>) - 스캔이 넣는 작업 큐
* [MD-006 정책 버전과 재분류](<MD-006-policy-version-reclassify.md>) - 재사용을 가르는 정책 버전
* [MD-015 시스템 등급 집계](<MD-015-n2sf-system-report.md>) - 삭제된 파일을 빼는 집계
