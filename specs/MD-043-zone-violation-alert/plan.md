# Implementation Plan: 저장소 망 등급 상한 위반(spill) 경보

- **Feature ID**: MD-043 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-29 · **상태**: Draft
- **기준 커밋**: cli_decide `5ba2c94` (맥북 로컬)
- **백로그 ID**: MD-043

## Summary

결과를 저장하기 직전(트리아지 단계)에 결과의 `system_id` · `repository` 로 허용 최고 등급을 찾아 점검 등급과 견준다. 높으면 `zone_check` 를 붙이고 `zone_violation` 검토 사유를 단다. 등급 · 확률은 그대로 둔다. 새로 생긴 위반은 기존 콜백 서명 · 재시도 함수(`send_callback`)로 사내 웹훅에 한 번만 보낸다. 위반 목록은 저장된 '문서 단위 최신 결과'와 지금 설정으로 그때그때 계산해, 설정을 나중에 바꿔도 다시 판정하지 않는다. 새 라이브러리는 없다.

## Technical Context

- **언어 · 버전**: Python 3(맥 `/usr/bin/python3`), FastAPI · Pydantic(기존 서버)
- **의존성**: 새 의존성 없음. `requests`(콜백, 이미 사용), SQLite(`result_store`)
- **저장소**: `classify_results` 테이블에 컬럼 2개 추가(기존 마이그레이션 목록 방식), 경보 기록용 `zone_alerts` 테이블 1개 추가
- **테스트**: `cd moai_decide && /usr/bin/python3 -m unittest tests.test_zone_check -v` (모델 서버 없이), 회귀로 `tests.test_triage` · `tests.test_repo_scan` · `tests.test_n2sf_report`
- **대상 환경**: 망분리 온프레미스, 맥 · 리눅스 서버
- **성능 목표**: 점검은 결과 하나당 사전 조회 1번(1ms 미만). 위반 목록 10,000건 2초 이내(SC-005)
- **제약**: 기본 꺼짐. 꺼져 있으면 트리아지 정책 지문이 바뀌지 않아야 함(MD-026 · MD-034 · MD-039와 같은 방식: 기본값 표에 새 키를 넣지 않음)

## Constitution Check

| 원칙 | 이 설계 | 결과 |
|---|---|---|
| settings.yaml · cso_policy.yaml 로 설정 주도 | `settings.yaml` 에 `ZONE_CHECK` 절, `REPO_SCAN.ROOTS[].max_grade`, `TRIAGE.REVIEW_ZONE_VIOLATION`. 코드에 등급 상수를 박지 않음 | 통과 |
| security.py 로 검사 | 경보 주소는 `security.is_callback_url_allowed`(허용 호스트), 설정 형식 검사는 `security.py` 에 `validate_zone_settings` 추가 | 통과 |
| logits 확률 유지 | 판정 · 최종 등급 · 확률을 건드리지 않음. 검토 사유와 표시만 붙임(FR-003) | 통과 |
| 등급을 낮추지 않음 / 과소 분류 방지 | 검토 중이면 잠정 등급까지 포함해 점검 | 통과 |
| 근거 · 글 비노출 | 경보 본문에 글 · 키워드 없음, `MASK_PATH` 선택 | 통과 |
| 주석 `[bong][날짜]` | 새 코드 · 설정 줄마다 `[bong][2026-12-29] MD-043` | 통과 |

## Project Structure

```text
moai_decide/
├── config/
│   └── settings.yaml                 # 고침: ZONE_CHECK 절 새로, REPO_SCAN.ROOTS 예시에 max_grade, TRIAGE.REVIEW_ZONE_VIOLATION 주석
├── src/server/
│   ├── zone_check.py                 # 새 파일: 허용 등급 규칙 만들기 · 점검 · 경보 페이로드 · 경보 보내기(중복 막기)
│   ├── security.py                   # 고침: validate_zone_settings(형식 · ROOTS 의 system_id 필수 · 경보 주소 허용 호스트)
│   ├── triage.py                     # 고침: REASON_ZONE_VIOLATION 상수, REVIEW_REASONS_BY_RISK 에 끼워 넣기, apply_zone_review()
│   ├── app.py                        # 고침: _triage_for_save 뒤 점검 · 응답에 zone_check, 저장 뒤 경보, GET /reports/zone-violations 라우트, 시작 때 설정 검사
│   ├── schemas.py                    # 고침: ClassifyResult.zone_check, ZoneViolationReportResponse
│   ├── result_store.py               # 고침: 컬럼 zone_max_grade · zone_violated, zone_alerts 테이블, get_zone_candidates()
│   └── report_n2sf.py                # 고침(US3): 리포트에 망 등급 위반 절
└── tests/
    └── test_zone_check.py            # 새 파일: US1~US3 수락 시나리오 · SC-001 · SC-003 · SC-004 · SC-006
```

`src/server/repo_scanner.py` 는 고치지 않는다. 이미 루트의 `system_id` · `repository` 를 분류 옵션에 붙이므로(`_enqueue`), 허용 등급은 `system_id` 로 찾으면 된다.

## Phase 0: Research

| 결정 | 근거 | 버린 대안 |
|---|---|---|
| 허용 등급을 **system_id(+repository) 기준**으로 찾음. ROOTS 의 `max_grade` 는 그 항목 태그의 줄임말 | 결과에는 루트 ID가 남지 않고 `system_id` · `repository` 만 남음(`result_store` 컬럼). 일괄 태그 지정(MD-015 US4) · 직접 분류 요청도 같은 규칙으로 점검됨 | 루트 경로 접두로 찾기: 스캔이 아닌 요청 · 나중에 붙인 태그를 못 봄 |
| 점검 등급 = 검토 중이면 max(최종, 잠정), 아니면 최종 | `REPORT_N2SF.PENDING_POLICY: provisional` 과 같은 과소 분류 방지 기준 | 확정 등급만: 검토 대기 C 후보가 빠짐 (질문으로 남김) |
| 저장 때 표시 + 목록은 **조회 때 다시 계산** | 설정을 바꿔도 다시 판정하지 않음(US3). 저장 때 표시는 경보 · 검토 사유용 | 저장 때 표시만 믿기: 설정 변경 뒤 목록이 낡음 |
| 경보는 `callback.send_callback` 재사용, 비밀값은 `ASYNC.CALLBACK_SECRET` | 서명 형식(`X-Moai-Signature`) · 재시도 · 허용 호스트 검사가 이미 시험됨(MD-001) | 새 전송 모듈: 같은 보안 검사를 두 번 유지 |
| 경보 중복 막기: `zone_alerts` 의 `alert_key` 고유 키 | 증분 스캔 · 재분류에서 같은 결과가 다시 저장됨(MD-031 `REUSE_BY_HASH`) | 메모리 집합: 서버를 다시 켜면 중복 경보 |
| 검토 사유 순서: `marking_not_supported` 다음, `label_mismatch` 앞 | 망 위반은 이미 높은 등급이 확인된 '배치 오류'라 과소 분류 위험 다음으로 급함 | 맨 앞: 과소 분류 위험(C 확률 높음)을 가림 |

## Phase 1: Design

### data-model

- `classify_results` 새 컬럼(마이그레이션 목록에 추가, 옛 DB는 NULL):
  - `zone_max_grade TEXT` — 저장 때 적용한 허용 등급(없으면 NULL)
  - `zone_violated INTEGER` — 0/1/NULL
- 새 테이블 `zone_alerts`:
  `id INTEGER PK, alert_key TEXT UNIQUE, request_id TEXT, doc_id TEXT, system_id TEXT, repository TEXT, max_grade TEXT, grade TEXT, status TEXT(sent|failed|suppressed|pending), attempts INTEGER, error TEXT, created_at TEXT, sent_at TEXT`
- 응답 칸 `result.zone_check`: `{"max_grade": "O", "grade": "C", "violated": true, "rule": "PR-01"}` 또는 `null`

### 설정 (settings.yaml)

```yaml
# [bong][2026-12-29] MD-043 저장소 망 등급 상한 위반(spill) 경보
ZONE_CHECK:
  ENABLED: false
  LIMITS: []                  # 예: - {system_id: "PR-01", max_grade: O}   - {system_id: "HR-01", repository: "nas1", max_grade: S}
  ALERT_URL: ""               # 비우면 경보 없이 표시 · 목록만. 호스트는 ASYNC.CALLBACK_ALLOW_HOSTS 안이어야 함
  ALERT_MAX_PER_MIN: 60       # 넘으면 suppressed 로 기록 (목록에는 모두 나옴)
  MASK_PATH: false            # true 면 경보 · 목록에 파일 이름만
REPO_SCAN:
  ROOTS:
  #  - {name: "홍보팀", path: "/Volumes/nas/홍보팀", system_id: "PR-01", max_grade: O}   # max_grade 는 system_id 가 있어야 함
TRIAGE:
  # REVIEW_ZONE_VIOLATION: true   # 기본값 표에는 넣지 않음 (넣으면 기능을 안 켜도 triage 지문이 바뀜)
```

### API 계약

- `GET /reports/zone-violations?system_id=&repository=&limit=100&offset=0`
  - 200: `{"enabled": true, "systems": [{"system_id", "repository", "max_grade", "count", "by_grade": {"C": n, "S": n}, "failed_unchecked": n}], "files": [{"request_id", "doc_id", "path", "grade", "review_status", "judged_at", "checked_by": "save"|"report"}], "total": n}`
  - 503: `ZONE_CHECK.ENABLED=false` · 401: API 키 · 422: 태그 형식(`report_n2sf.is_valid_tag_query` 재사용)
- 경보 본문(POST `ALERT_URL`, 헤더 `X-Moai-Signature`, `X-Moai-Job-Id` 자리에 request_id):
  `{"type": "zone_violation", "system_id", "repository", "max_grade", "grade", "doc_id", "path", "request_id", "policy_version", "review_status", "sent_at"}`

### 처리 순서 (app.py)

1. 지금처럼 `response.system_id` · `repository` 를 채운다(873행 부근).
2. `_triage_for_save` 가 검토 상태를 정한 뒤, `zone_check.check(response, review, zone_settings)` 로 점검하고 `triage.apply_zone_review(review, zone)` 로 사유를 합친다.
3. 저장(`save_result`)에 `zone_max_grade` · `zone_violated` 를 넣는다.
4. 저장이 끝난 뒤 `violated` 이고 `ALERT_URL` 이 있으면 `zone_check.dispatch_alert(...)` 를 뒤(스레드)에서 부른다. 실패해도 응답은 그대로.

### quickstart (검증 절차)

1. `settings.yaml` 에 `ZONE_CHECK.ENABLED: true`, `LIMITS: [{system_id: "PR-01", max_grade: O}]`.
2. `POST /classify` 에 `options.system_id = "PR-01"` 로 C 가 나올 시험 문서를 보낸다 → 응답 `result.zone_check.violated = true`, `review_reason = zone_violation`.
3. `GET /reports/zone-violations` → PR-01 1건.
4. 가짜 수신 서버(`python3 -m http.server` 아님, 시험 안 HTTPServer)로 서명 확인, 같은 요청을 다시 보내 경보가 다시 오지 않는지 확인.
5. `ENABLED: false` 로 되돌리고 회귀 시험 3개 통과 확인.

## Complexity Tracking

| 늘어나는 것 | 왜 필요한가 | 더 단순한 안을 버린 이유 |
|---|---|---|
| `zone_alerts` 테이블 | 중복 경보 막기 · 전송 결과 기록 | 메모리만: 재시작하면 같은 경보가 다시 감 |
| 조회 때 다시 계산 | 설정 변경 뒤에도 맞는 목록 | 저장 때 값만: 설정 바꾸면 전부 재판정 필요 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| 첫 스캔에서 경보 폭주 | `ALERT_MAX_PER_MIN` 상한, 넘은 것은 suppressed 로 기록하고 목록으로 확인 |
| 경보에 민감 경로가 실림 | `MASK_PATH`, 본문에 글 · 키워드 없음(SC-006 시험) |
| 사람 확정 등급을 위반으로 계속 알림 | 같은 alert_key 면 한 번만, 확정 등급이 바뀔 때만 새 경보 |
| 트리아지 지문이 기능을 안 켜도 바뀜 | 기본값 표에 새 키를 넣지 않음, SC-004 회귀 시험 |
| 태그가 잘못 붙어 오탐 | 목록에 `rule`(어느 규칙) 표시, 태그 일괄 지정(MD-015) 되돌리기로 정정 |
