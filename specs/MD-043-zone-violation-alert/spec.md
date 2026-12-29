# Feature Specification: 저장소 망 등급 상한 위반(spill) 경보

- **Feature ID**: MD-043 · **폴더**: `specs/MD-043-zone-violation-alert/`
- **작성일**: 2026-12-29 · **상태**: 구현 · 측정 끝 (2026-12-29). 실제 사내망 수신 서버 확인 남음
- **기준 커밋**: cli_decide `5ba2c94` (맥북 로컬, 2026-12-29 확인)
- **백로그 ID**: MD-043
- **선행**: MD-015(정보시스템 · 저장소 태그 `system_id` · `repository`, `/reports/n2sf`) · MD-031(저장소 증분 스캔 `REPO_SCAN.ROOTS`) · MD-003(트리아지 · 검토 흐름) · MD-001(콜백 서명 · 전송) · **함께 볼 문서**: [plan.md](plan.md) · [tasks.md](tasks.md)
- **입력(백로그 원문 요약)**: 스캔 대상 저장소 · 시스템마다 허용 최고 등급(예: 인터넷망 O, 업무망 S)을 정해 두고, 그보다 높은 등급 문서가 판정되면 바로 경보와 목록을 낸다. 등급은 그대로 두고 위반 사실만 알린다. 근거: Microsoft Purview PSPF 가이드의 SECRET 표시 탐지로 "있으면 안 될 상위 등급 정보" 찾기(유출 · spill 탐지), N2SF 망 구분(12-16 보고서), Zscaler · Thales DSPM의 노출 위험(2026-12-29 경쟁력 보고서). 하 · 상 · 3~4MD.
- **검토 반영(2026-12-29)**: 개발 권장, 3MD.
  - 범위: `REPO_SCAN.ROOTS` 와 `system_id` 에 허용 최고 등급(`max_grade`)을 두고, 트리아지에 `zone_violation` 사유를 붙이고, 기존 콜백 서명 · 전송으로 경보를 보내고, `GET /reports/zone-violations` 를 만든다. PC 에이전트(MD-040) 연동은 이번 범위에서 뺀다.
  - 확인한 사실: `config/settings.yaml` 의 `REPO_SCAN.ROOTS` 항목에 `system_id` · `repository` 태그가 이미 있고(`src/server/security.py` `list_scan_roots`), 스캔 작업은 이 태그를 분류 옵션에 붙인다(`src/server/repo_scanner.py` `_enqueue`). `src/server/report_n2sf.py` 가 `system_id` 로 등급을 집계한다. 하지만 `max_grade` · `zone_violation` 같은 상한 비교 코드는 `src` 어디에도 없다. 스캔 작업은 `callback_url=None` 으로 들어가므로 경보는 새 전송 경로가 필요하다(서명 · 재시도는 `src/server/callback.py` `send_callback` 재사용).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - 허용 등급보다 높은 문서를 검토 목록에 올리고 위반 목록으로 보기 (Priority: P1)

보안 담당자는 저장소마다 허용 최고 등급을 적어 둔다. 판정 결과가 그보다 높으면, 등급은 그대로 두고 결과에 "망 등급 위반" 사실이 붙는다. 검토 목록과 위반 목록(`GET /reports/zone-violations`)에서 저장소별 건수와 파일을 본다.

**Why this priority**: N2SF 망 구분의 사후 검증이 이 기능의 핵심이다. 경보(US2)가 없어도 목록만으로 "인터넷망에 C 문서가 몇 건 있는지"를 답할 수 있다.

**Independent Test**: 모델 서버 없이 가짜 판정 결과로 확인한다. 허용 등급 O 인 시스템 태그로 C 결과를 저장하면 `zone_violation` 이 붙고, 위반 목록에 1건이 나오는지 본다.

**Acceptance Scenarios**:

1. **Given** `REPO_SCAN.ROOTS` 에 `{name: "홍보팀", path: "/Volumes/nas/홍보팀", system_id: "PR-01", max_grade: O}` 가 있고, **When** 그 폴더의 '방산 협력 계약서.hwp' 가 C 로 판정되면, **Then** 최종 등급은 C 그대로이고, 결과에 `zone_check = {max_grade: "O", grade: "C", violated: true}` 가 붙으며, 검토 상태는 `needs_review`, 사유는 `zone_violation` 이다.
2. **Given** 같은 설정에서, **When** '보도자료_2027.hwp' 가 O 로 판정되면, **Then** `zone_check.violated = false` 이고 검토 상태는 원래 규칙대로다.
3. **Given** 위반 1건이 저장된 뒤, **When** `GET /reports/zone-violations` 를 부르면, **Then** `[{system_id: "PR-01", repository: null, max_grade: "O", count: 1, by_grade: {C: 1}, files: [{doc_id, path, grade: "C", review_status, judged_at}]}]` 가 나온다.
4. **Given** 이미 `underclass_risk_c` 로 검토 중인 결과가, **When** 위반도 되면, **Then** 사유는 위험 순서(`REVIEW_REASONS_BY_RISK`)에 따라 더 앞선 것이 남고, `zone_check.violated = true` 는 따로 남아 위반 목록에도 나온다.
5. **Given** 허용 등급을 적지 않은 시스템이면, **When** 판정되면, **Then** `zone_check` 는 `null` 이고 아무 동작도 없다(지금과 같음).

---

### User Story 2 - 위반이 생기면 바로 웹훅 경보 보내기 (Priority: P2)

위반 결과가 저장되는 순간, 정해 둔 사내 주소로 서명된 경보를 보낸다. 같은 문서 · 같은 본문이면 한 번만 보낸다.

**Why this priority**: 목록은 사람이 열어 봐야 보인다. 잘못 올라간 C 문서를 빨리 회수하려면 경보가 필요하다. 다만 목록(US1)이 먼저 있어야 경보의 정확성을 확인할 수 있다.

**Independent Test**: 가짜 수신 서버(테스트 안 HTTP 서버)를 두고 위반 결과를 저장한다. 서명이 맞는 본문이 한 번 오는지, 같은 결과를 다시 저장하면 다시 오지 않는지 본다.

**Acceptance Scenarios**:

1. **Given** `ZONE_CHECK.ALERT_URL` 이 `CALLBACK_ALLOW_HOSTS` 안의 주소이고, **When** 홍보팀(허용 O)에 C 문서가 판정되면, **Then** 본문 `{type: "zone_violation", system_id: "PR-01", max_grade: "O", grade: "C", doc_id, path, request_id, policy_version, sent_at}` 이 `X-Moai-Signature` 서명과 함께 간다. 본문에는 문서 글 · 근거 키워드를 넣지 않는다.
2. **Given** 경보를 보낸 문서가, **When** 증분 스캔에서 본문이 같아 다시 판정되면, **Then** 경보를 다시 보내지 않는다.
3. **Given** 수신 서버가 꺼져 있으면, **When** 경보를 보내면, **Then** 기존 콜백과 같은 재시도(2 · 4 · 8초) 후 실패로 기록하고, 판정 · 저장은 그대로 끝난다.
4. **Given** `ALERT_URL` 이 허용 호스트 밖이면, **When** 서버를 켜면, **Then** 설정 오류로 알리고 경보를 보내지 않는다(위반 표시 · 목록은 동작).

---

### User Story 3 - 이미 저장된 결과를 새 허용 등급으로 다시 점검하기 (Priority: P3)

허용 등급을 나중에 정하거나 바꿔도, 다시 판정하지 않고 저장된 최신 결과로 위반 목록을 만든다. 제출용 N2SF 리포트에도 위반 절을 넣는다.

**Why this priority**: 처음 도입하는 기관은 이미 수만 건을 판정해 둔 상태다. 다시 판정하지 않고 바로 점검할 수 있어야 한다. 경보보다는 덜 급하다.

**Independent Test**: 허용 등급 없이 결과를 저장한 뒤 설정에 `max_grade` 를 넣고 `GET /reports/zone-violations` 를 부른다. 다시 판정하지 않았는데 목록이 나오는지 본다.

**Acceptance Scenarios**:

1. **Given** 허용 등급 없이 저장된 C 결과 3건이 있고, **When** 설정에 `PR-01: O` 를 넣고 위반 목록을 부르면, **Then** 3건이 나오고 각 행에 `checked_by: "report"` 가 표시된다(저장 때 판정한 것과 구분).
2. **Given** 위반이 있는 시스템이면, **When** `GET /reports/n2sf?system_id=PR-01&format=html` 을 부르면, **Then** 리포트에 "망 등급 상한 위반" 절(건수 · 등급별 수 · 표본)이 들어간다.

### Edge Cases

- **검토 중(잠정 등급)**: 결과가 `needs_review` 이고 잠정 등급이 허용 등급보다 높으면 위반으로 본다(과소 분류 방지 원칙, `REPORT_N2SF.PENDING_POLICY: provisional` 과 같은 기준). 사람이 확정해 등급을 낮추면 다음 목록에서 빠진다.
- **사람 확정 결과**: 사람이 확정한 등급이 허용 등급보다 높아도 위반이다(확정했다고 망이 바뀌지 않음). 사유는 바꾸지 않고 `zone_check` 만 붙인다.
- **태그 없는 결과**: `system_id` 가 없으면 점검하지 않는다.
- **같은 system_id 에 저장소가 여럿**: `repository` 까지 적은 허용 등급이 있으면 그것을, 없으면 `system_id` 의 허용 등급을 쓴다.
- **설정 오류**: `max_grade` 가 C/S/O 가 아니거나, `ROOTS` 항목에 `max_grade` 만 있고 `system_id` 가 없으면 서버 시작 때 거부한다(조용히 무시하지 않음).
- **분류 실패 결과**: 실패(status=error)는 위반으로 보지 않는다. 대신 위반 목록에 "판정 실패 n건(점검 못 함)"을 따로 센다.
- **경보 폭주**: 첫 스캔에서 위반이 수천 건이면 분당 상한(`ALERT_MAX_PER_MIN`)을 넘는 경보는 보내지 않고 "보류"로 기록한다. 목록에는 모두 나온다.
- **경로 노출**: 경보 · 목록의 파일 경로가 민감할 수 있어 `MASK_PATH` 를 켜면 파일 이름만 남긴다.
- **컨테이너(압축 · 메일)**: 컨테이너 결과의 최종 등급(하위 최고값) 하나로 점검한다.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: 시스템은 `system_id`(선택: `repository` 까지)마다 허용 최고 등급(O · S · C)을 설정으로 받아야 한다. `REPO_SCAN.ROOTS` 항목의 `max_grade` 는 그 항목의 `system_id` · `repository` 에 대한 허용 등급으로 본다.
- **FR-002**: 시스템은 결과를 저장할 때 점검 등급(검토 중이면 최종 등급과 잠정 등급 중 높은 쪽, 아니면 최종 등급)이 허용 등급보다 높으면 `zone_check = {max_grade, grade, violated: true}` 를 결과에 붙여야 한다.
- **FR-003**: 시스템은 판정 등급 · 최종 등급 · 확률을 바꾸지 않아야 한다.
- **FR-004**: 시스템은 위반 결과를 `needs_review` / `zone_violation` 으로 보내야 하며, 이미 더 위험한 사유가 있으면 그 사유를 남기고 `zone_check` 만 붙여야 한다. `TRIAGE.REVIEW_ZONE_VIOLATION: false` 면 검토로 보내지 않고 표시만 한다.
- **FR-005**: 시스템은 `GET /reports/zone-violations` 로 시스템 · 저장소별 허용 등급, 위반 건수, 등급별 수, 파일 목록(쪽 나눔), 점검 못 한 실패 건수를 돌려줘야 한다. 목록은 저장된 '문서 단위 최신 결과'와 지금 설정으로 계산한다.
- **FR-006**: 시스템은 위반이 새로 생기면 `ZONE_CHECK.ALERT_URL` 로 서명된 경보를 보내야 한다. 서명 · 재시도 · 허용 호스트 검사는 기존 콜백 규칙과 같아야 한다.
- **FR-007**: 시스템은 같은 (doc_id, 본문 sha256, 허용 등급, 점검 등급)에는 경보를 한 번만 보내야 하고, 전송 결과(보냄 · 실패 · 보류)를 기록해야 한다.
- **FR-008**: 경보 본문에는 문서 글 · 근거 키워드 · 근거 문장을 넣지 않아야 한다.
- **FR-009**: 시스템은 설정 형식이 틀리면 시작 때 거부하고 이유를 알려야 한다.
- **FR-010**: `ZONE_CHECK.ENABLED: false`(기본값)면 지금과 똑같이 동작해야 하고, 트리아지 정책 지문도 바뀌지 않아야 한다.
- **FR-011**: 시스템은 N2SF 리포트(JSON · HTML · CSV)에 위반 절을 넣어야 한다(US3).
- **FR-012**: 위반 목록 API는 다른 `/reports/*` 와 같은 API 키 검사를 받아야 한다.

### Key Entities

- **허용 등급 규칙 (Zone limit)**: `system_id`, `repository`(선택), `max_grade`(O|S|C), `name`(표시용).
- **망 등급 점검 결과 (zone_check)**: 결과 안의 칸. `max_grade`, `grade`(점검 등급), `violated`, `rule`(어느 규칙으로 판단했는지).
- **경보 기록 (zone alert)**: `alert_key`(doc_id · sha256 · 허용 등급 · 점검 등급의 해시), `request_id`, `status`(sent|failed|suppressed), `attempts`, `error`, `created_at`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 합성 결과 60건(허용 O · S 시스템, 등급 C · S · O 섞음, 정답 위반 20건)에서 위반 표시 · 목록이 20/20을 찾고, 위반이 아닌 것을 위반이라고 한 것은 0건이다.
- **SC-002**: 위반 결과 저장부터 경보가 수신 서버에 닿기까지 p95 5초 이내(로컬 가짜 수신 서버 기준).
- **SC-003**: 같은 위반을 3번 저장해도 경보는 1번만 간다(중복 0건).
- **SC-004**: `ZONE_CHECK.ENABLED: false` 일 때 기존 시험(`tests.test_triage` · `tests.test_repo_scan` · `tests.test_n2sf_report`)이 모두 그대로 통과하고 트리아지 정책 지문이 바뀌지 않는다.
- **SC-005**: 저장된 결과 10,000건에서 `GET /reports/zone-violations` 응답이 2초 이내다.
- **SC-006**: 경보 본문 · 목록 응답에 문서 글 · 근거 키워드가 들어간 경우 0건(시험으로 확인).

## Assumptions

- 허용 등급은 망 구분 담당자가 정한다. 이 기능은 등급을 바꾸지 않고 사실만 알린다.
- 점검은 `system_id` 태그가 붙은 결과만 한다. 태그는 스캔 루트(MD-031), 분류 요청 옵션, 일괄 태그 지정(`POST /reports/tags`, MD-015)으로 붙는다.
- 경보 수신자는 문서중앙화 · 관제 쪽 사내 웹훅이다. 서명 비밀값은 기존 `ASYNC.CALLBACK_SECRET` 을 쓴다.
- PC 에이전트(MD-040) 결과는 같은 태그를 붙이면 자동으로 점검되지만, 이번 범위에서 따로 시험하지 않는다.
- [NEEDS CLARIFICATION: 경보를 받는 곳이 웹훅(HTTP)만이면 되는지, 관제(syslog) · 메일도 1단계에 필요한지]
- [NEEDS CLARIFICATION: 검토 중인 결과의 잠정 등급으로 위반을 판단하는 것(과소 분류 방지)이 맞는지, 아니면 확정된 등급만 볼지]
- [NEEDS CLARIFICATION: 경보 본문에 파일 전체 경로를 넣어도 되는지, 파일 이름만 넣을지(MASK_PATH 기본값)]
