# Implementation Plan: 등급별 보호 조치 자동 연결

- **Feature ID**: MD-050 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-31 · **판**: v2 · **기준 커밋**: cli_decide `aaa3eaf` · **백로그 ID**: MD-048
- **v2 바뀐 점**: 문서중앙화 암호화는 지금 적용 불가 → PoC 데모용 `local_encrypt` 어댑터(원본은 그대로, 암호화 사본) · 데모 복호화 도구 추가(US5, FR-012~015). 문서중앙화 API 는 다음 단계. 스펙: [spec-v2.md](spec-v2.md) · 작업: [tasks-v2.md](tasks-v2.md)

## Summary

판정 저장 직후(`src/server/app.py` `_classify_and_save`, 사람 확정 뒤에는 MD-003 확정 처리 끝) 새 모듈 `src/server/actions/dispatcher.py` 를 불러 규칙표(`config/grade_actions.yaml`)에서 맞는 조치를 찾고, 조치 기록(SQLite)에 넣은 뒤 뒤에서 어댑터(1단계 `webhook`)로 보낸다. 웹훅 전송은 `callback.py` 의 `sign_body` · `send_callback` 을 다시 쓴다. 사전 시험은 결과 저장소를 읽어 규칙을 대어 보기만 하고(모델 호출 없음), 다시 적용 계획은 규칙표 지문 · 문서 등급 변화를 조치 기록과 비교해 만든다. 설정은 `settings.yaml` `GRADE_ACTIONS` 절, 기본 꺼짐.

## Technical Context

- **언어**: Python 3.12, FastAPI(기존 `src/server/app.py`), SQLite(기존 저장소 관례)
- **재사용**: `src/server/callback.py`(`sign_body` · `send_callback`), `src/server/security.py`(`is_callback_url_allowed`), `src/server/result_store.py`(최신 결과 조회), `src/server/zone_check.py`(zone_violation), `src/server/job_queue.py`(US3 낮은 우선순위 작업), `src/server/evidence_redact.py`(본문에 근거 미포함 원칙)
- **새 의존성**: 없음(requests · PyYAML 이미 사용, v2 데모 암호화는 `.venv` 에 이미 있는 cryptography 51 의 AESGCM)
- **테스트**: `tests/test_grade_actions.py`(pytest, 가짜 웹훅 수신기 — `tests/test_async_jobs.py` 의 콜백 시험 방식), 측정 `tools/measure_grade_actions.py`
- **성능 목표**: `/classify` 응답 중앙값 +20ms 이하(조치는 뒤 스레드), 사전 시험 1만 건 10초 이하
- **제약**: 조치 본문에 근거 글 · 경로 금지. `type: command` 거부. 비밀값은 환경 변수 이름만 설정에.

## Constitution Check

| 원칙 | 이 설계 |
|---|---|
| settings.yaml · 정책 파일로 설정 주도 | `GRADE_ACTIONS` 절(ENABLED · ACTIONS_FILE · TARGETS · LIST_LIMIT · WORKERS) + 규칙표 `config/grade_actions.yaml` ✅ |
| security.py 로 검사 | 대상 URL 은 `is_callback_url_allowed` 와 같은 검사(허용 호스트 `GRADE_ACTIONS.ALLOW_HOSTS`), 시작 때 · 보내기 직전 두 번 ✅ |
| logits 확률 유지 | 판정 경로 · 확률은 건드리지 않음. 조치 본문에 확률을 담을 수 있음 ✅ |
| 주석 `[bong][날짜]` | `[bong][2026-12-31] MD-050(백로그 MD-048)` ✅ |
| 카드 · 색인 공개 저장소 원칙 | 카드에 사내 주소 · 고객 이름 · 경로 없음 ✅ |

## Project Structure

```
moai_decide/
├── config/
│   ├── grade_actions.yaml            # 새로: 예시 규칙표(모두 주석) — targets · rules · conflict
│   └── settings.yaml                 # 고침: GRADE_ACTIONS 절 추가 (ENABLED: false)
├── src/server/
│   ├── actions/
│   │   ├── __init__.py               # 새로
│   │   ├── rules.py                  # 새로: 규칙표 읽기 · 검사 · 지문(actions_version) · match(row) · conflict 처리
│   │   ├── store.py                  # 새로: ActionStore (SQLite action_log · dry_runs · reapply_plans)
│   │   ├── dispatcher.py             # 새로: on_result_saved(row) · on_review_confirmed(row) → 기록 → 뒤 스레드 전송
│   │   ├── webhook.py                # 새로: 웹훅 어댑터 (callback.sign_body · send_callback 재사용)
│   │   ├── local_encrypt.py          # 새로(v2): PoC 데모 — 로컬 파일 AES-256-GCM 사본(.moaienc), 원본 그대로
│   │   ├── dry_run.py                # 새로: 저장 결과 × 규칙표 → 건수 · 겹침 · 규칙 없는 C/S · 목록, md 리포트
│   │   └── reapply.py                # 새로(US3): 지문 · 등급 변화 → 계획, 승인 → job_queue 로 보냄
│   ├── actions_api.py                # 새로: /actions/rules · /actions/log · /actions/dry-run · /actions/reapply/plan · /actions/reapply · /actions/runs/{id}
│   ├── app.py                        # 고침: _classify_and_save 끝 · 사람 확정 처리 끝에 dispatcher 호출, 라우트 등록, 시작 때 규칙 검사
│   └── schemas.py                    # 고침: DryRunRequest/Response · ActionLogItem · ReapplyPlan
├── tests/
│   └── test_grade_actions.py         # 새로
└── tools/
    ├── measure_grade_actions.py      # 새로: SC-001~007 측정 (지어낸 판정 · 가짜 수신기 · 데모 폴더)
    └── demo_decrypt.py               # 새로(v2): 데모 사본 복호화 (키는 환경 변수)
```

## Phase 0: Research

| 결정 | 근거 | 버린 대안 |
|---|---|---|
| 1단계 어댑터는 웹훅 | 문서중앙화는 이미 서명된 콜백을 받음. API 규격 미확인 | MPower API 직접 — 규격 확인 전 |
| 서명 · 재전송은 callback.py 재사용 | 같은 받는 쪽 · 같은 보안 규칙 | 새 전송기 |
| 판정 저장 뒤 뒤 스레드 전송 | 응답 시간 영향 최소(SC-004), 콜백과 같은 방식 | 판정 안에서 동기 전송 |
| 사람 확인 대기면 기본 wait | 잘못된 자동 판정에 암호화가 걸리는 일을 막음(MD-003 원칙) | 바로 전송 |
| 조치 키로 중복 방지 | 재분류 · 재시작 때 같은 조치가 다시 나가는 것 방지 | 받는 쪽 멱등에만 기댐 |
| 규칙 겹침 = strictest | 보호 조치는 강한 쪽이 안전 | 첫 규칙 우선 — 규칙 순서 실수에 약함 |
| command 조치 금지 | 서버에서 임의 명령 실행 위험 | 허용 목록 명령 — 2단계 검토 |
| (v2) PoC 는 로컬 암호화 사본으로 보여 줌 | 문서중앙화 암호화를 지금 적용할 수 없음(사용자 확인). 사본이면 원본 손상 위험 없음 | 원본 바꿔치기 — 데모에서 원본을 잃을 위험 |
| (v2) AES-256-GCM · 키는 환경 변수 | 인증 암호화로 사본 변조도 드러남, 의존성 추가 없음 | 자체 형식 · 비밀번호 zip — 약함 |

## Phase 1: Design

### config/grade_actions.yaml (예시)

```yaml
version: 1
conflict: strictest            # strictest | first
targets:
  dms_protect: {type: webhook, url: "https://dms.example/moai/protect", secret_env: "MOAI_ACTIONS_SECRET"}
  poc_encrypt: {type: local_encrypt}          # v2: GRADE_ACTIONS.LOCAL_ENCRYPT.ENABLED 일 때만
rules:
  - id: s-encrypt
    when: {grade: [S], repository: ["설계"]}
    do:   [{target: dms_protect, action: encrypt, params: {export: deny}}]
    on_review: wait
  - id: c-noexport
    when: {grade: [C]}
    do:   [{target: dms_protect, action: export_deny}]
  - id: s-poc-demo                            # v2: PoC 시연용
    when: {grade: [S, C]}
    do:   [{target: poc_encrypt, action: encrypt}]
```

### settings.yaml 의 데모 절 (v2)

```yaml
GRADE_ACTIONS:
  LOCAL_ENCRYPT:
    ENABLED: false                 # PoC 데모만. 켜면 S · C 로컬 문서의 암호화 사본을 만듦 (원본은 그대로)
    OUTPUT_DIR: "data/poc_encrypted" # SECURITY.ALLOWED_LOCAL_DIRS 안
    KEY_ENV: "MOAI_POC_ENCRYPT_KEY"  # 32바이트 키(base64)를 담은 환경 변수 이름
```

### 사본 형식 (.moaienc)

```
머리(JSON 한 줄): {"format": "moai-poc-enc/1", "note": "PoC 데모용 — 문서중앙화 보호가 아님", "source_sha256": "…", "grade": "S", "rule_id": "s-poc-demo"}
본문: nonce(12바이트) + AES-256-GCM 암호문(+태그), 머리는 연관 데이터(AAD)로 묶음
```

### 웹훅 본문 계약

```
POST <target.url>   X-Moai-Signature: sha256=<HMAC>   X-Moai-Action-Key: <조치 키>
{"doc_id": "DOC-123", "request_id": "...", "grade": "S", "item_no": "7", "action": "encrypt",
 "params": {"export": "deny"}, "rule_id": "s-encrypt", "policy_version": "sha256:…",
 "actions_version": "sha256:…", "sent_at": "2026-12-31T09:00:00+09:00"}
2xx = 성공. 같은 X-Moai-Action-Key 는 멱등하게 처리.
```

### API

| 메서드 · 경로 | 하는 일 |
|---|---|
| GET /actions/rules | 읽은 규칙 · 대상 · 지문 · 거부된 규칙과 까닭 |
| GET /actions/log?doc_id=&status=&limit= | 조치 기록 |
| POST /actions/dry-run {actions_file?, scope?} | 사전 시험 → {dry_run_id, counts, conflicts, uncovered, items} (+ md) |
| POST /actions/reapply/plan {dry_run_id} | (US3) 다시 적용 계획 |
| POST /actions/reapply {plan_id} | (US3) 승인된 계획 실행(job_queue, 낮은 우선순위) |
| GET /actions/runs/{id} | (US3) 진행 · 실패 |

모든 `/actions/*` 는 `SECURITY.API_KEY` 검사(기존 미들웨어), `GRADE_ACTIONS.ENABLED=false` 면 404.

### quickstart

```bash
cd moai_decide
.venv/bin/python -m pytest tests/test_grade_actions.py -q
# settings.yaml: GRADE_ACTIONS.ENABLED: true, ALLOW_HOSTS: ["localhost"], 가짜 수신기 띄우기
curl -s -X POST localhost:9100/actions/dry-run -H "X-API-Key: $KEY" -d '{}' | jq .counts
.venv/bin/python tools/measure_grade_actions.py
```

## Complexity Tracking

| 늘어나는 것 | 왜 | 단순한 안을 버린 까닭 |
|---|---|---|
| actions/ 하위 모듈 7개 | 규칙 · 기록 · 전송 · 사전 시험 · 다시 적용을 따로 시험 | app.py 에 넣기 — 이미 7천 줄 넘음 |
| 조치 기록 DB | 중복 방지 · 다시 적용 계획 · 감사 | 로그 파일 — 조회 · 비교 불가 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| 잘못된 규칙이 대량 조치 | 처음 켤 때 · 규칙표가 바뀔 때 사전 시험 ID 필수(FR-008), 사람 확인 대기 기본 wait |
| 받는 쪽 장애로 기록이 쌓임 | 재전송 상한 후 failed, `/actions/log?status=failed` 와 다시 보내기(US3 계획) |
| 등급 하향 시 보호 해제 자동화 위험 | 기본 사람 확인(NEEDS CLARIFICATION) |
| 근거 · 경로 유출 | 본문 필드 화이트리스트, 시험으로 근거 글 미포함 확인 |
| 번호 혼동(MD-048) | 머리말 번호 메모 + 카드 · 색인에 백로그 ID 표기 |
| (v2) 데모를 실제 보호로 오해 | 사본 머리 · 리포트 · 화면에 'PoC 데모용' 표시(FR-015), 기본 꺼짐 |
| (v2) 데모 키 유출 | 환경 변수만, 로그 · 응답 마스킹 시험(SC-007) |
