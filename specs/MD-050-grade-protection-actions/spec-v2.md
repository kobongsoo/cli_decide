# Feature Specification: 등급별 보호 조치 자동 연결 (규칙표 · 사전 시험 · 정책 변경 시 다시 적용)

- **Feature ID**: MD-050 · **폴더**: `specs/MD-050-grade-protection-actions/`
- **작성일**: 2026-12-31 · **판**: v2 · **상태**: 구현 · 측정 끝(2026-12-31, US1 · US2 · US3 · US5). US4 는 문서중앙화 API 규격 확인 뒤. 실제 문서중앙화 연동 확인 남음
- **v2 (2026-12-31, 사용자 답변 반영)**: 문서중앙화 암호화 방식은 지금 바로 적용할 수 없다. 그래서 1단계에 **PoC 데모용 로컬 암호화 조치(`local_encrypt`)** 를 더한다. 설정을 켜면 S · C 로 판정된 로컬 문서의 **암호화 사본**을 만들어 PoC 에서 "등급이 붙으면 문서가 암호화된다" 를 보여 준다. 원본은 고치지 않는다(US5, FR-012~015). 문서중앙화 API 를 불러 실제로 적용하는 것은 그 뒤 단계(US4)로 둔다. 남은 열린 질문 1개(등급 하향 시 해제)는 1단계 기본값 '사람 확인' 으로 진행한다. 1판: [spec.md](spec.md)
- **기준 커밋**: cli_decide `aaa3eaf` (맥북 로컬, 2026-12-31 확인)
- **백로그 ID**: MD-048
- **번호 메모**: 백로그 시트의 ID 는 MD-048 이지만 저장소의 `specs/MD-048-addin-keyless-auth/` 가 같은 번호를 이미 쓴다(다른 기능, 백로그 ID 없음). 저장소 규칙(`specs/index.md` "번호": 다음 새 스펙은 MD-050)에 따라 스펙 번호는 **MD-050** 으로 하고 백로그 ID 는 MD-048 로 적는다.
- **선행**: MD-001(비동기 분류 · 콜백 `src/server/callback.py`) · MD-002(등급 라벨) · MD-003(트리아지 · 사람 확정) · MD-006(정책 지문 · 재분류) · MD-043(저장소 허용 등급 `src/server/zone_check.py`) · MD-045(영향 시뮬레이션 `src/server/reclassify_simulate.py`) · **함께 볼 문서**: [plan.md](plan.md) · [tasks.md](tasks.md)
- **입력(백로그 원문 요약)**: `config/grade_actions.yaml`(조건: grade · doc_type · system_id · repository → actions[type: webhook | dms_api | command, params]), `src/server/actions/`(dispatcher + 어댑터 webhook · dms_mpower), 판정 뒤 조치 실행, 사전 시험(dry-run) 결과, 정책이 바뀌면 다시 적용, MD-006 재분류 · MD-045 시뮬레이션과 연결. 근거: Ohalo Data X-Ray × Virtru(2026-07-14, 분류 태그 → TDF 암호화 · ABAC 자동 적용, dry-run, 정책 변경 시 다시 크롤링해 재암호화), 한컴 엑사임스(분류 → 암호화 대상 선정), 디파스 아크 · Seclore(등급별 암호화 · EDRM). 선행: 문서중앙화(MPower) 암호화 · 권한 API 규격 확인. 중 · 상 · 6~8MD.
- **검토 반영(2026-12-31)**: 개발 권장, 6~8MD.
  - **1단계는 `grade_actions.yaml` + 웹훅 어댑터 + 사전 시험(dry-run) 리포트까지**다.
  - **문서중앙화(MPower) 암호화 API 어댑터는 규격 확인 뒤 2단계**다.
  - 확인한 사실: `src/server/callback.py` 는 HMAC 서명(`sign_body`) · 지수 백오프 재전송(`send_callback`) · 보낼 호스트 확인(`security.is_callback_url_allowed`, `ASYNC.CALLBACK_ALLOW_HOSTS`)을 갖췄다. 판정 저장은 `src/server/app.py` `_classify_and_save`(869행) 한 곳에서 `result_store.save_result` 를 부른다. 등급별 조치를 정하는 설정 · `src/server/actions/` 는 없다. 저장 없이 판정만 하는 `_classify_pipeline`(909행)과 층화 표본 시뮬레이션(MD-045)이 있다.

## 1. 한눈에 보기

```
지금   "설계도_v3.dwg" 판정 → S (비공개 · 영업비밀)
       → 결과 저장 · 콜백 통보로 끝. 암호화 · 반출 금지는 담당자가 문서중앙화에서 따로 걺

적용 후 config/grade_actions.yaml
         - when: {grade: S, repository: 설계 저장소}
           do:   [{type: webhook, target: dms_protect, params: {encrypt: true, export: deny}}]
       ① 사전 시험  POST /actions/dry-run   → "이 규칙표면 312건에 조치 · S 암호화 290 · C 반출 금지 22 · 겹침 0"
       ② 승인 뒤 켬                         → 새 판정마다 규칙대로 웹훅 전송(서명 · 재전송), 결과는 조치 기록에
       ③ 규칙표가 바뀌면                     → 바뀐 규칙에 걸리는 문서만 다시 적용 목록으로(사전 시험 → 승인 → 적용)
```

## User Scenarios & Testing *(mandatory)*

### User Story 1 — 판정이 끝나면 등급 규칙표대로 보호 조치를 요청한다 (Priority: P1)

보안 담당자가 `config/grade_actions.yaml` 에 "등급 · 문서유형 · 시스템 · 저장소 → 조치" 규칙을 적어 두면, 판정 결과가 저장될 때마다 맞는 규칙의 조치(웹훅)가 서명과 함께 문서중앙화 · DRM 쪽으로 나간다.

**Why this priority**: "분류만 하는 엔진" 에서 벗어나는 최소 기능이다. 받는 쪽은 이미 콜백을 받는 문서중앙화이므로 웹훅만으로 1단계를 시험할 수 있다.

**Independent Test**: 가짜 웹훅 수신기를 띄우고 S · C · O 문서 3건을 판정해, S · C 건만 규칙대로 본문 · 서명이 도착하고 O 는 아무것도 나가지 않는지 본다.

**Acceptance Scenarios**:

1. **Given** 규칙 `grade: S → webhook dms_protect {encrypt: true, export: deny}`, **When** "설계도_v3.dwg" 가 S 로 판정되면, **Then** 수신기에 `{doc_id, grade: "S", action: "dms_protect", params, rule_id, policy_version, actions_version}` 이 `X-Moai-Signature` 와 함께 도착한다.
2. **Given** 받는 쪽이 500 을 돌려줌, **When** 전송, **Then** 콜백과 같은 백오프로 다시 보내고 끝내 실패하면 조치 기록에 `failed` 와 까닭을 남긴다.
3. **Given** 판정이 `review_status = needs_review`(사람 확인 대기), **When** 저장, **Then** 규칙의 `on_review`(기본 `wait`)에 따라 사람이 확정할 때까지 조치를 보내지 않는다.
4. **Given** 사람이 등급을 바꿔 확정(MD-003), **When** 확정, **Then** 확정 등급으로 다시 규칙을 찾아 조치한다.
5. **Given** `GRADE_ACTIONS.ENABLED: false`(기본), **When** 판정, **Then** 지금과 동작이 같다.

---

### User Story 2 — 켜기 전에 사전 시험으로 몇 건에 무슨 조치가 걸릴지 본다 (Priority: P1)

담당자가 규칙표를 바꾸거나 처음 켜기 전에 사전 시험을 돌리면, 저장된 판정 결과에 규칙표를 대어 보고 "조치별 건수 · 규칙이 겹치는 문서 · 아무 규칙에도 안 걸리는 C/S 문서" 를 리포트로 받는다. 아무것도 보내지 않는다.

**Why this priority**: 잘못된 규칙이 수백 건에 암호화를 거는 사고를 막는 안전장치다. Ohalo × Virtru 도 본 적용 전에 dry-run 을 요구한다.

**Independent Test**: 결과 저장소에 지어낸 판정 500건을 넣고 사전 시험을 돌려 건수가 손으로 센 값과 같고 웹훅 수신기에 아무것도 오지 않는지 본다.

**Acceptance Scenarios**:

1. **Given** 판정 500건, **When** `POST /actions/dry-run {"actions_file": "grade_actions.yaml"}`, **Then** "S 암호화 290 · C 반출 금지 22 · 규칙 겹침 0 · 규칙 없는 C/S 3" 과 문서 목록(최대 `LIST_LIMIT`) JSON · md 가 나온다.
2. **Given** 한 문서에 두 규칙이 걸림, **When** 사전 시험, **Then** 겹침 목록에 나오고 `conflict` 규칙(기본 `strictest` — 더 강한 조치)대로 무엇이 적용될지 보여 준다.
3. **Given** 사전 시험 ID, **When** 실제 적용(US3)을 시작, **Then** 그 ID 의 규칙표 지문과 지금 규칙표 지문이 같아야만 시작된다.

---

### User Story 3 — 규칙표나 정책이 바뀌면 바뀐 부분만 다시 적용한다 (Priority: P2)

규칙표(`grade_actions.yaml`)가 바뀌거나 재분류(MD-006)로 등급이 바뀐 문서가 생기면, 새로 조치가 필요하거나 조치가 달라진 문서만 "다시 적용 목록" 으로 모아 사전 시험 → 승인 → 적용한다.

**Why this priority**: 정책이 파일을 따라가게 하는 기능(재암호화)이다. 1단계 조치(US1)와 사전 시험(US2)이 먼저 있어야 한다.

**Independent Test**: 규칙표에서 C 조치를 하나 더한 뒤 다시 적용 목록을 만들어 C 문서만 나오고, 이미 같은 조치를 받은 문서는 빠지는지 본다.

**Acceptance Scenarios**:

1. **Given** 규칙표 v1 로 조치를 마친 문서들, **When** v2(C 에 `watermark` 추가)로 바꾸고 `POST /actions/reapply/plan`, **Then** C 문서만 "추가 조치 watermark" 로 나온다.
2. **Given** 재분류로 S → O 가 된 문서, **When** 다시 적용 계획, **Then** "조치 해제 요청(release)" 항목으로 나오고, 해제 규칙이 없으면 "사람 확인" 으로 둔다.
3. **Given** 승인된 계획, **When** `POST /actions/reapply {plan_id}`, **Then** 비동기 작업 큐(MD-001)로 낮은 우선순위로 보내고 진행 · 실패를 `GET /actions/runs/{id}` 로 본다.

---

### User Story 4 — 문서중앙화(MPower) 암호화 · 권한 API 로 직접 적용한다 (Priority: P3, 다음 단계)

웹훅 대신 문서중앙화의 암호화 · 권한 API 를 직접 부르는 어댑터(`dms_mpower`)로 조치한다.

**Why this priority**: 문서중앙화 암호화를 지금 바로 적용할 수 없다(v2 사용자 확인). 1단계는 웹훅 · 로컬 암호화 데모(US5)로 흐름을 보이고, API 규격이 정해지면 붙인다.

---

### User Story 5 — PoC 데모: 등급이 붙은 로컬 문서가 암호화되는 것을 보여 준다 (Priority: P2, v2 추가)

PoC 담당자가 `GRADE_ACTIONS.LOCAL_ENCRYPT.ENABLED` 를 켜면, 규칙표에서 `target: local_encrypt` 인 조치가 걸린 로컬 문서(S · C)의 암호화 사본(`설계도_v3.dwg.moaienc`)이 만들어진다. 사본은 열 수 없고, 데모 도구로 키를 넣어야만 원래 파일로 돌아온다. 원본 파일은 그대로 둔다.

**Why this priority**: 문서중앙화 암호화를 붙이기 전에 PoC 에서 "분류 → 보호 조치" 흐름을 눈으로 보여 줄 수 있는 유일한 방법이다. 실제 보호 수단이 아니라 데모임을 화면 · 리포트에 밝힌다.

**Independent Test**: 시험 폴더의 S 문서 2건 · O 문서 1건을 판정해 S 2건의 `.moaienc` 사본만 생기고, 사본은 원본과 바이트가 다르며, 데모 복호화 도구로 원본과 sha256 이 같게 돌아오는지 본다.

**Acceptance Scenarios**:

1. **Given** 규칙 `grade: S → target: local_encrypt`, 켜짐, **When** 로컬 파일 "설계도_v3.dwg" 가 S 로 판정, **Then** `LOCAL_ENCRYPT.OUTPUT_DIR` 에 `설계도_v3.dwg.moaienc` 가 생기고 조치 기록에 `sent`(local_encrypt) 로 남는다. 원본은 그대로다.
2. **Given** 같은 사본, **When** `tools/demo_decrypt.py 설계도_v3.dwg.moaienc`(키는 환경 변수), **Then** 원본과 sha256 이 같은 파일이 나온다.
3. **Given** 문서중앙화에서 받은 문서(doc_id 만 있고 서버가 읽을 로컬 경로가 없음), **When** local_encrypt 조치, **Then** `skipped`(로컬 파일 아님)로 기록한다.
4. **Given** 꺼짐(기본), **When** 규칙표에 local_encrypt 가 있음, **Then** 시작 때 그 규칙을 거부하고 까닭을 `/actions/rules` 에 보인다.
5. **Given** 사전 시험(US2), **When** local_encrypt 규칙, **Then** 몇 건의 사본이 생길지 건수만 보이고 사본은 만들지 않는다.

### Edge Cases

- 받는 쪽 호스트가 허용 목록에 없으면 그 규칙은 시작 때 거부하고 서버 로그와 `/actions/rules` 에 까닭을 보인다.
- 같은 문서 · 같은 조치는 한 번만 보낸다(조치 키 = doc_id + 조치 이름 + params 지문 + actions_version). 받는 쪽도 멱등하게 처리한다는 계약을 적는다.
- doc_id 가 없는 판정(파일 경로 직접 판정)은 조치 대상이 아니다(문서중앙화 문서가 아님).
- `type: command` 조치는 1단계에서 받지 않는다(서버에서 임의 명령 실행 위험).
- 근거 가림(MD-038)이 켜져 있으면 조치 본문에는 등급 · 호수 · 규칙만 넣고 근거 글을 넣지 않는다.
- 판정 오류(status=error)는 조치하지 않고, 규칙 `on_error`(기본 `none`)를 따른다.
- 저장소 허용 등급 위반(MD-043 zone_violation)은 조치 조건으로 쓸 수 있다(`when.zone_violation: true`).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 시스템은 `GRADE_ACTIONS.ENABLED` 가 켜졌을 때만 조치를 실행해야 하고 기본은 꺼짐이어야 한다.
- **FR-002**: 시스템은 `config/grade_actions.yaml` 의 규칙(조건: grade · doc_type · system_id · repository · zone_violation, 조치: type · target · params)을 읽고 시작 때 형식 · 대상 호스트를 검사해야 한다. 틀린 규칙표면 조치 기능만 끄고 까닭을 남긴다.
- **FR-003**: 시스템은 판정 저장 직후(사람 확정 대기면 확정 직후) 맞는 규칙을 찾아 조치를 비동기로 보내야 한다. 판정 응답 시간에 영향을 주지 않는다.
- **FR-004**: 웹훅 조치는 콜백과 같은 서명 · 재전송 · 허용 호스트 규칙을 따라야 한다.
- **FR-005**: 시스템은 조치마다 기록(조치 키 · 문서 · 규칙 · 상태 sent/failed/skipped · 시도 수 · 시각 · actions_version)을 남기고 `GET /actions/log` 로 보여야 한다.
- **FR-006**: 시스템은 같은 조치 키를 두 번 보내지 않아야 한다(재시도 제외).
- **FR-007**: 시스템은 저장된 결과에 규칙표를 대어 보는 사전 시험(`POST /actions/dry-run`)을 제공해야 하고, 아무것도 보내지 않아야 한다. 결과는 조치별 건수 · 겹침 · 규칙 없는 C/S · 문서 목록이다.
- **FR-008**: 실제 다시 적용은 같은 규칙표 지문의 사전 시험 ID 가 있을 때만 시작해야 한다.
- **FR-009**: (US3) 규칙표 지문이나 문서 등급이 바뀐 문서만 다시 적용 계획에 넣고, 등급이 내려간 문서는 해제 요청 또는 사람 확인으로 둬야 한다.
- **FR-010**: 조치 본문에 근거 글 · 파일 경로를 넣지 않아야 한다(등급 · 호수 · 규칙 · 문서 ID 만).
- **FR-011**: `type: command` 는 1단계에서 거부해야 한다.
- **FR-012**: (v2) 시스템은 PoC 데모용 `local_encrypt` 조치를 제공해야 하고, `GRADE_ACTIONS.LOCAL_ENCRYPT.ENABLED`(기본 false)가 켜졌을 때만 받아야 한다.
- **FR-013**: (v2) local_encrypt 는 서버가 읽을 수 있는 로컬 파일(`SECURITY.ALLOWED_LOCAL_DIRS` 아래)만 대상으로, 원본을 고치지 않고 `OUTPUT_DIR`(ALLOWED_LOCAL_DIRS 안)에 인증 암호화(AES-256-GCM) 사본을 써야 한다. 사본 머리에는 형식 표시 · 원본 sha256 · 등급 · 규칙 ID 만 넣는다.
- **FR-014**: (v2) 암호 키는 환경 변수(`LOCAL_ENCRYPT.KEY_ENV`)에서만 읽고 설정 파일 · 로그 · 응답에 남기지 않아야 한다. 키가 없으면 데모 조치만 끄고 까닭을 남긴다.
- **FR-015**: (v2) 데모 복호화 도구(`tools/demo_decrypt.py`)를 제공하고, 사본 · 리포트 · 화면에 "PoC 데모용 암호화 — 문서중앙화 보호가 아님" 을 밝혀야 한다.

### Key Entities

- **ActionRule**: `id`, `when`{grade, doc_type, system_id, repository, zone_violation}, `do`[{type, target, params}], `on_review`(wait · send), `priority`.
- **ActionTarget**: `name`, `type`(webhook · dms_mpower), `url`, `secret_env`(비밀값은 환경 변수 이름만).
- **ActionLog**: `action_key`, `doc_id`, `request_id`, `rule_id`, `target`, `status`, `attempts`, `last_error`, `actions_version`, `sent_at`.
- **DryRun / ReapplyPlan**: `id`, `actions_version`, 건수 요약, 항목 목록, 만든 시각.
- **EncryptedCopy**(v2): `path`(OUTPUT_DIR 안), `source_sha256`, `grade`, `rule_id`, `made_at` — 머리 + 암호문(nonce · tag 포함).

## Success Criteria *(mandatory)*

- **SC-001**: 지어낸 판정 30건(S · C · O · 사람 확인 대기 · 오류 섞음)에서 조치가 규칙대로 나간 비율 30/30, 나가지 말아야 할 건 0.
- **SC-002**: 사전 시험 500건의 조치별 건수가 손으로 센 값과 같고, 사전 시험 중 웹훅 수신 0.
- **SC-003**: 받는 쪽 500 세 번 뒤 200 이면 한 번만 성공으로 기록된다(중복 전송 0).
- **SC-004**: 조치를 켜도 `/classify` 응답 시간 중앙값 증가가 20ms 이하다.
- **SC-005**: 규칙표 v1 → v2 다시 적용 계획이 바뀐 문서만 담는다(지어낸 200건, 정답과 일치).
- **SC-006**: (v2) 데모 시험 폴더에서 S · C 문서만 사본이 생기고(정답과 일치), 복호화한 파일의 sha256 이 원본과 모두 같으며, 원본 파일의 수정시각 · sha256 변화 0.
- **SC-007**: (v2) 서버 로그 · DB · 응답에서 데모 키 값 0건.

## Assumptions

- 문서중앙화 쪽은 1단계에서 웹훅을 받아 자체 암호화 · 권한을 거는 방식으로 연동한다고 본다(MD-001 콜백을 받는 쪽과 같음).
- 조치 이름(`encrypt` · `export` · `watermark` · `release`)은 받는 쪽과 합의하는 값이며 moai_decide 는 전달만 한다.
- 규칙 겹침 기본은 "더 강한 조치"(strictest)다.
- (v2) 로컬 암호화 데모는 보호 수단이 아니라 PoC 시연용이다. 실제 보호는 문서중앙화 API 연동(US4)으로 한다.
- (v2) 등급이 내려간 문서의 보호 해제는 1단계에서 항상 사람 확인으로 둔다(사용자 답 전까지 기본값).

[NEEDS CLARIFICATION: 등급이 내려간 문서(S → O)의 보호 조치 해제를 자동으로 요청할지, 항상 사람 확인으로 둘지 — 1단계 기본은 사람 확인]
