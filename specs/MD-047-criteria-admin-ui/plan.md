# Implementation Plan: 기준 관리 화면 (세부기준 · 보존기간 · 법/지침)

- **Feature ID**: MD-047 · **스펙**: [spec.md](spec.md) · **작업**: [tasks.md](tasks.md)
- **작성일**: 2026-12-29 · **상태**: Draft
- **기준 커밋**: cli_decide `486a408`
- **백로그 ID**: 없음 (사용자 요청)

## Summary

초안을 만드는 규칙은 이미 있다(MD-030 · 032 · 033). 새로 만드는 것은 세 가지다.

1. **화면과 작업 관리** — 문서 받기 · 종류 추정 · 초안 만들기(뒤에서) · 줄 고치기 · 승인
2. **적용과 되돌리기** — 승인한 내용을 바뀌지 않는 '판' 폴더로 굳히고, "지금 쓰는 판"을 가리키는 작은 파일 하나만 바꿔 끼운다. `settings.yaml` 과 원래 기준 파일은 건드리지 않는다.
3. **관리자 구분** — 사람마다 다른 키

명령줄 도구 안에 있는 초안 · 승인 절차는 공용 함수로 옮겨 명령줄과 화면이 같은 코드를 쓴다.

## Technical Context

- **언어 · 버전**: Python 3.12(`moai_decide/.venv`), FastAPI. 화면은 지금처럼 프레임워크 없는 HTML · CSS · JS
- **의존성**: 새 의존성 없음. xlsx 도 Struct-DocParse 로 읽는다(`openpyxl` 은 개발용 묶음에만 있음)
- **저장소**: `data/criteria_admin/` 아래 SQLite 1개(초안 · 줄 · 이력 · 비교 결정)와 판 폴더. 원문 글이 들어가므로 저장소에 넣지 않음
- **모델**: 세부기준 초안과 지침 의견만 `CRITERIA_DRAFT.LLM_BASE_URL`(사내 생성 모델). 기준표는 모델을 쓰지 않음
- **테스트**: `cd moai_decide && .venv/bin/python -m unittest tests.test_criteria_admin -v` (모델 서버 없이, 가짜 모델). 회귀 `tests.test_criteria_draft` · `test_retention_draft` · `test_policy_diff` · `test_agency_criteria` · `test_retention_rules` · `test_web_ui` · `test_policy_version`
- **대상 환경**: 망분리 온프레미스, 맥 · 리눅스
- **성능 목표**: 833줄 표 확인 화면 10초 · 줄 저장 1초 · 되돌리기 5초 (spec SC-006 · 007)
- **제약**: 기본 꺼짐. 꺼져 있으면 설정 읽기 결과와 정책 지문이 한 글자도 바뀌지 않아야 함

## Constitution Check

| 원칙 | 이 설계 | 결과 |
|---|---|---|
| settings.yaml · cso_policy.yaml 로 설정 주도 | 기능 켜기 · 관리자 · 크기는 `CRITERIA_ADMIN` 절. 화면에서 고른 판은 `active.json` 이 덮어쓰며, 덮어쓴 사실을 시작 로그와 화면에 보임 | 통과 (예외는 Complexity 참고) |
| security.py 로 검사 | 저장 폴더는 `is_output_dir_allowed`, 판 경로는 `is_path_inside_dir`. API 키는 앱 전역 검사 그대로 | 통과 |
| logits 확률 유지 | 판정 경로를 건드리지 않음. `INJECT_CSO` 는 화면에서 켤 수 없음 | 통과 |
| 등급을 낮추지 않음 | 등급을 바꾸는 길이 없음. 세부항목 기본 등급은 검토 사유로만 쓰임(MD-016) | 통과 |
| 문서 글을 밖으로 보내지 않음 | 사설망 모델만(`LocalModel` 의 주소 검사), 원본은 작업 뒤 지움 | 통과 |
| 주석 `[bong][날짜]` | 고친 곳마다 `[bong][구현 날짜] MD-047` | 통과 |

## Project Structure

```text
moai_decide/
├── config/settings.yaml                   # 고침: CRITERIA_ADMIN 절
├── src/policy/
│   ├── criteria_draft/build.py            # 새 파일: tools/criteria_draft.py 의 make_draft · approve_draft 알맹이를 옮긴 공용 함수
│   ├── retention_draft.py                 # 고침: tools/retention_draft.py 의 초안 · 승인 알맹이를 공용 함수로, 채우기 함수
│   ├── policy_diff.py                     # 고침: tools/policy_diff.py 의 비교 실행 알맹이를 공용 함수로
│   ├── criteria_kind.py                   # 새 파일: 문서 종류 추정
│   └── active_criteria.py                 # 새 파일: 판 폴더 · active.json 읽기 / 바꾸기 / 설정에 덮어쓰기
├── src/server/
│   ├── criteria_admin.py                  # 새 파일: CriteriaAdminService(작업 · 줄 · 승인 · 적용 · 이력) + /ui/criteria 라우트
│   ├── criteria_admin_store.py            # 새 파일: SQLite
│   ├── web_ui.py                          # 고침: 설정 응답에 criteria_admin 여부, 정적 파일 1개 더, 접수 본문 받기 함수를 함께 쓰게
│   ├── security.py                        # 고침: 관리자 키 확인 · CRITERIA_ADMIN 설정 검사
│   └── app.py                             # 고침: 설정 읽을 때 덮어쓰기, 적용 함수(기존 다시 읽기 재사용), 라우트 붙이기
├── src/web/
│   ├── index.html · app.js · style.css    # 고침: [기준] 탭
│   └── criteria.js                        # 새 파일: [기준] 탭 (app.js 가 700줄이라 나눔)
├── tools/
│   ├── criteria_draft.py · retention_draft.py · policy_diff.py   # 고침: 공용 함수를 부르는 얇은 껍데기 (명령 · 출력 그대로)
│   └── make_manager_key.py                # 새 파일: 관리자 키 만들기 (키는 한 번만 보이고 지문을 설정에 적음)
└── tests/test_criteria_admin.py           # 새 파일
.gitignore                                 # 고침: moai_decide/data/criteria_admin/
```

## Phase 0: Research

### 코드에서 확인한 사실 (기준 커밋)

- 승인본은 덮어쓰지 않는다(`--as` 로 새 이름). 적용하려면 `settings.yaml` 을 고쳐야 한다.
- `_load_settings()` 는 처음 읽은 값을 메모리에 두고 다시 읽지 않는다. 그래서 `POST /policy/reload` 로는 `AGENCY_CRITERIA.DEFAULT` · `RETENTION.FILE` 이 바뀌지 않아 재시작이 필요했다.
- `AGENCY_CRITERIA.DIR` 의 `*.yaml` 은 모두 읽히고 하나하나 정책 지문에 들어간다. 옛 판을 같은 폴더에 쌓으면 지문이 바뀌고, 하나만 깨져도 오류가 난다.
- `_reload_agency_criteria()` 와 `RetentionService.reload()` 는 실패하면 전 상태로 되돌린다. 다만 전에 꺼져 있던 보존기간은 되돌릴 표가 없으므로, 적용 함수가 설정까지 함께 되돌려야 한다.
- 웹 화면에는 로그인이 없고 적은 이름을 믿는다. 판정 API 의 키는 하나를 모두가 함께 쓴다.

### 종류 추정을 실제 문서로 재 봄 (2026-12-29, 파서와 기존 읽기 규칙만, 모델 없음)

| 문서 | 기준표로 읽힌 줄 | 세부기준으로 읽힌 줄 (호가 적힌 줄) | 모양 |
|---|---|---|---|
| 기록관리기준표 xlsx 3개 | 764 · 779 · 833 | 0 | — |
| 세부기준 6개 (pdf 4 · hwpx 1 · txt 1) | 0 | 43~457 (95~100%) | 표 5, 글 줄 1 |
| 정보공개법 (txt · pdf · hwpx) | 0 | 168 (3) | 조문 |
| N2SF 보안가이드라인 1.0 본문 | 0 | 0 | 글 |
| 조문형 정보공개 규정 2개 | 0 | 91 (0) · 161 (1) | 조문 |
| 상관없는 규정 4개 (감사규정 · 학칙 등) | 0 | 114~714 (0) | 조문 |

읽는 시간은 파일마다 0.2초 이하였고, N2SF 본문만 4.6초였다. 기준표 3개의 모든 줄은 업무 코드와 처리가 비어 있었다.

→ 규칙: 기준표 줄이 있으면 기준표, 호가 적힌 줄이 10줄 이상이고 절반을 넘으면 세부기준, 법률 이름 · 등급 틀(C/S/O) 낱말이 있으면 지침, 나머지는 **추정하지 않고 고르게** 한다.

### 결정

| 결정 | 근거 | 버린 대안 |
|---|---|---|
| 판마다 폴더 하나, `active.json` 이 가리킴 | 옛 판이 지문 · 읽기 오류에 끼지 않음. 되돌리기 = 가리키는 곳만 바꾸기. 파일 바꾸기 한 번이라 도중에 꺼져도 안전 | `settings.yaml` 고치기: 주석이 지워지고 다른 설정까지 망칠 수 있음. 승인본 덮어쓰기: 되돌릴 수 없음 |
| `active.json` 이 `settings.yaml` 보다 앞섬 | 재시작 뒤에도 승인한 판을 써야 함 | 메모리에만: 재시작하면 옛 기준으로 돌아감 |
| 관리자마다 키, 설정에는 sha256 만 | 두 사람 승인을 실제로 지킬 수 있는 가장 작은 방법. 키는 도구가 만든 256비트 무작위라 느린 해시가 필요 없음 | 이름만 적기: 스스로 승인 가능. 사내 계정 연동: 기관마다 달라 따로 할 일 |
| 줄은 SQLite, 굳힐 때 기존 검토표 규칙을 통과 | 여러 사람이 고칠 때 줄마다 판 번호로 겹침을 막음. `approved_section` · `approved_rules` 가 검사를 이미 함 | csv 를 바로 고치기: 겹쳐 쓰기를 못 막음 |
| 초안 일꾼은 하나 | 같은 모델 서버를 판정과 나눠 씀. 자주 하는 일이 아님 | 여러 개: 이미지 판정이 시간 한도를 넘길 수 있음(MD-037 실측) |
| 되돌리기는 한 사람으로 가능 | 이미 두 사람이 승인한 판으로만 돌아가고, 급할 때 필요함 | 승인 필요: 잘못된 기준이 더 오래 쓰임 |
| 새 판 이어받기는 업무 이름과 보존기간이 모두 같을 때만 | 비슷한 이름을 이으면 다른 업무의 처리가 붙음 | 비슷한 이름 잇기: MD-032 도 단정하지 않음 |

## Phase 1: Design

### 파일과 데이터

```text
data/criteria_admin/
├── admin.db
├── active.json                              # {"agency": {"mode":"version","key":"busan","version":3}, "retention": {"mode":"settings"}}
├── versions/agency/busan/0003/busan.yaml    # AGENCY_CRITERIA.DIR 이 이 폴더를 가리킴
├── versions/retention/kma/0001/kma.yaml     # RETENTION.FILE 이 이 파일을 가리킴
└── uploads/ca_<초안 id>/                     # 원본. 초안이 끝나거나 취소하면 지움 (폴더 0700)
```

`mode`: `version`(이 판) · `settings`(설정 파일 값 그대로) · `off`(쓰지 않음). 파일이 없으면 모두 `settings`.

SQLite 표:
- `drafts`: id, kind(agency|retention|guideline), agency_key, name, edition, file_name, source_sha256, state(queued|building|stopped|editing|submitted|applied|cancelled), created_by, revision, content_sha256, base_active, message, created_at, updated_at
- `draft_rows`: draft_id, row_no, row_kind(item|row), values_json, source_json(쪽 · 블록 · 줄 · 글), flags, origin(source|model|human|rule|carried), confirmed_by, revision
- `draft_editors`: draft_id, manager — 고친 사람 (승인할 수 없음)
- `versions`: kind, key, version, sha256, draft_id, created_by, approved_by, created_at
- `guideline_decisions`: draft_id, row_no, decision(keep|change|na), memo, manager, at
- `audit`: at, manager, action, kind, target, detail_json — 더하기만 함. 원문 글은 넣지 않음

### 설정

```yaml
# [bong][…] MD-047 기준 관리 화면
CRITERIA_ADMIN:
  ENABLED: false
  DIR: "data/criteria_admin"
  MANAGERS: []            # - {NAME: "김담당", KEY_SHA256: "…"}   키는 tools/make_manager_key.py 로 만듦. 적용하려면 2명 이상
  MAX_FILE_MB: 50
```

`WEB_UI.ENABLED` 도 켜져 있어야 한다. 관리자 이름 · 키 지문이 겹치면 서버가 시작할 때 알리고 이 기능만 끈다.

### API (화면 전용, 모두 `/ui/criteria` 아래)

공통: `check_access` + 화면 전용 헤더 + `X-Moai-Manager-Key`. 키가 틀리면 401, 1분에 5번 틀리면 429, 기능이 꺼지면 404.

| 부르는 법 | 하는 일 |
|---|---|
| `GET /` | 지금 쓰는 판 · 진행 중인 초안 · 내 이름 |
| `POST /files` | 문서 받기 → 종류 추정과 근거 |
| `POST /drafts/{id}/build` | 종류 · 기관 · 판을 정해 초안 만들기 |
| `GET /drafts/{id}` · `GET /drafts/{id}/rows?filter=&offset=` | 상태 · 줄 |
| `PATCH /drafts/{id}/rows/{no}` | 줄 고치기. `revision` 이 다르면 409 |
| `POST /drafts/{id}/fill` | 보존기간 한꺼번에 채우기: `rule` · `codes`(표 파일) · `carry`(지난 판) |
| `GET` · `POST /drafts/{id}/review.csv` | 검토표 내려받기 · 올리기 |
| `GET /drafts/{id}/diff` | 지금 판과 달라지는 점, 켜지는 기능, 알릴 것 |
| `POST /drafts/{id}/submit` · `/return` · `/cancel` · `/resume` | 승인 요청 · 돌려보내기 · 취소 · 이어서 |
| `POST /drafts/{id}/approve` | `{content_sha256}` 이 화면에서 본 것과 같아야 함 → 굳히기 → 적용 |
| `GET /versions?kind=` · `POST /active` | 이력 · 되돌리기 / 쓰지 않기 / 설정 파일 값으로 (`reason` 필수) |
| `PUT /drafts/{id}/decisions/{no}` · `GET /drafts/{id}/request.md` | 지침 결정 · 변경 요청서 |

### 적용 순서 (자물쇠 하나로 한 번에 하나씩)

1. 작성자 · 고친 사람이 아닌지, 관리자가 2명 이상인지, 지문이 같은지, 그사이 지금 판이 바뀌지 않았는지 확인
2. 줄 → 기존 승인 함수 → yaml → 서버 로더로 검사
3. 새 판 폴더에 쓰기. 임시 이름으로 다 쓴 뒤 이름을 바꿈
4. 메모리 설정의 `AGENCY_CRITERIA`(`ENABLED` · `DIR` · `DEFAULT`) 또는 `RETENTION`(`ENABLED` · `FILE`)만 새 값으로 바꾸고, 기존 다시 읽기 함수로 읽기. 짧은 글 판정 캐시도 비움
5. 성공하면 `active.json` 을 임시 파일로 쓴 뒤 바꿔치기하고 이력에 남김
6. 4 · 5 가 실패하면 설정 · 메모리 · 지문을 전으로 되돌리고 초안은 '승인 대기'로 둠

재시작할 때는 `_load_settings()` 가 처음 읽은 직후 `active.json` 을 덮어쓴다. 판 파일의 지문이 기록과 다르면 쓰지 않는다. 이때는 설정 파일 값으로 조용히 넘어가지 않고, 그 기능을 끈 채 화면과 시작 로그에 오류를 보인다.

### quickstart (검증 절차)

1. `tools/make_manager_key.py` 로 키 2개를 만들고 지문을 시험용 설정에 적는다.
2. 시험 서버를 저장소의 `moai_decide` 폴더에서 켠다(운영 결과 DB 와 섞이지 않게).
3. 공개 세부기준 문서를 넣어 1번 키로 승인 요청, 2번 키로 승인 → `GET /policy/agency-criteria` 에 새 기관이 나오는지 본다.
4. 기준표 두 판을 차례로 넣어 채우기 · 이어받기를 확인한다.
5. 정보공개법을 넣어 1~8호 비교 · 결정 · 요청서를 확인한다.
6. 되돌리기 · 재시작 뒤 정책 지문을 견준다.

## Complexity Tracking

| 늘어나는 것 | 왜 필요한가 | 더 단순한 안을 버린 이유 |
|---|---|---|
| 설정 파일 위에 덮는 `active.json` | 화면에서 고른 기준이 재시작 뒤에도 남아야 함 | `settings.yaml` 자동 수정은 다른 설정 · 주석을 망칠 수 있음 |
| SQLite 표 6개 | 겹쳐 쓰기 막기 · 두 사람 승인 · 이력 | csv 파일만으로는 셋 다 지킬 수 없음 |
| 명령줄 도구 알맹이 옮기기 | 화면과 명령줄이 같은 결과(FR-004) | 복사하면 규칙이 둘로 갈라짐 |

## 위험과 대책

| 위험 | 대책 |
|---|---|
| 잘못된 초안이 승인돼 모든 판정에 쓰임 | 확인할 것이 남으면 요청 불가, 다른 사람 승인, 달라지는 점 보기, 바로 되돌리기. 등급은 원래 안 바뀜 |
| 설정 파일과 실제로 쓰는 기준이 달라 헷갈림 | 시작 로그 · 화면에 "화면에서 정한 판" 표시, 설정 파일 값으로 돌아가는 단추 |
| 적용 도중 판정이 옛 기준과 새 기준을 섞어 씀 | 기준 객체를 통째로 바꿔 끼움. 결과마다 정책 지문이 남으므로 시험에서 섞임을 확인 |
| 명령줄 도구를 옮기다 결과가 달라짐 | 옮기기 전에 결과를 저장해 두고 글자까지 견줌(T004) |
| 기준표에 업무 코드가 없어 쓸모가 없음 | 코드 표 올리기 · 이어받기, 쓸 수 있는 줄 수를 맨 위에 보임. 고객 문서에 무엇이 실려 오는지 먼저 확인(spec 8절 2번) |
| 문서 속 글이 모델에게 지시처럼 읽힘 | 모델은 정해진 보기에서 고르기만 함(MD-030). 고른 값은 사람이 확인 |
| 엑셀로 연 csv 가 수식으로 실행됨 | 기존 `escape_cell` 을 그대로 씀 |
