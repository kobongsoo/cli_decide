# Tasks: MD-038 판정 근거 민감값 비노출 모드 (1단계)

- **기준 커밋**: 7e79abc (cli_decide) · **백로그 ID**: MD-038 · **작성일**: 2026-12-28
- **입력**: `spec.md`(US1~US3), `plan.md`
- **MVP**: Phase 1~3 (US1) — C 판정의 `detail` · `primary_reason` 가림 + `/classify` 응답 채널. 약 2MD.
- **뒤로 미룸(2단계)**: 결과 DB 저장 전 가림(`STORE: redact`), 개체명 인식 모델로 인명 탐지, 원문 보기 관리자 키.
- **함께 볼 것**: MD-036 — T005 의 `sensitive_types.py` 를 그대로 쓴다.
- 형식: `- [ ] T번호 [P] [US] 설명 — 파일 경로` ([P] = 다른 파일이라 병렬 가능). 경로는 `moai_decide/` 기준. 각 Phase 에서 **테스트를 구현보다 먼저** 쓰고 실패를 확인한다.

## Phase 1: Setup
- [x] T001 근거가 만들어지는 자리 목록 확인(문서 · 긴 문서 · 이미지 · 동영상 · 음성 · CAD · 컨테이너)과 실제 근거 글 예 수집 — specs/MD-038-evidence-redact/plan.md
- [x] T002 [P] `EVIDENCE_REDACT` 절 예시 값 (`[bong][2026-12-28] MD-038` 주석, 기본 꺼짐, 비밀값 env:) — config/settings.yaml
- [x] T003 [P] 지어낸 민감값 시험 문서 30건 생성기 (docx · pdf · hwpx · 이미지 · 음성 대본 · zip) — tests/make_redact_samples.py — **2026-12-28: pdf · hwpx 대신 txt · docx · xlsx · 그림 · 음성 · 도면 · zip**

## Phase 2: Foundational (모든 스토리의 선행)
- [x] T004 [P] 테스트: 유형별 찾기 — 주민번호(검증 숫자 맞음 · 틀림 · 뒷자리 * 가림), 카드(Luhn), 계좌, 전화, 이메일, 인명(성명 칸 · 직함 앞 · 일반 낱말 오탐 없음) — tests/test_sensitive_types.py
- [x] T005 `SensitiveType` · `SensitiveMatch` · `find_sensitive()` 구현 (MD-036 용 `token_prefix` 포함) — src/server/sensitive_types.py
- [x] T006 [P] 테스트: `validate_redact_settings` — 잘못된 채널 · 모드 · 등급 → 오류 + 가장 강한 값 — tests/test_evidence_redact.py
- [x] T007 `validate_redact_settings()` 추가 (`(ok, code, message)` 형식) — src/server/security.py
- [x] T008 `Rationale` 에 선택 칸 `redacted` · `redaction` 추가 (꺼짐이면 안 나옴) — src/server/schemas.py

## Phase 3: User Story 1 — C 판정 근거의 원문 값을 가린다 (P1) 🎯 MVP
- [x] T009 [P] [US1] 테스트: `redact_rationale` — C 는 가림 · O 는 그대로 · 꺼짐이면 같은 객체 · 등급 · 확률 불변 · 해시 12자 · 같은 값 같은 해시 · 가림 실패 시 고정 문구 — tests/test_evidence_redact.py
- [x] T010 [P] [US1] 테스트: 서버 통합 — 가짜 LLM 으로 `/classify` 응답 JSON 전체에 원래 값 문자열 0건 (문서 · 이미지 · 음성 · CAD · 컨테이너) — tests/test_evidence_redact.py
- [x] T011 [US1] `redact_rationale()` · `redact_response_dict()`(컨테이너 `items[]` · 구간 재귀) · `where` 만들기 구현 — src/server/evidence_redact.py
- [x] T012 [US1] `_classify_and_save()` 저장 뒤 · 응답 직전에 `response` 채널 가림 연결, 시작 시 설정 검사 로그(원문 없음) — src/server/app.py
- [x] T013 [US1] 실측: SC-001 · SC-002 · SC-004 표 — tools/measure_redact.py, report/근거가림_평가보고서_2026MMDD.md

## Phase 4: User Story 2 — 나가는 길마다 가림 여부 (P2)
- [x] T014 [P] [US2] 테스트: 채널별 redact/raw — `/jobs/{id}` · 콜백 본문 · `/results` · `/results/{id}` · `/ui` 작업 보기 — tests/test_async_jobs.py, tests/test_web_ui.py
- [x] T015 [P] [US2] 테스트: MCP `classify_text` · `classify_file` 결과 가림 (서버가 raw 여도 어댑터 `MCP.REDACT: true` 면 가림) — tests/test_mcp_server.py
- [x] T016 [US2] `get_job()` · `get_results()` · `/results/{request_id}` 연결 — src/server/app.py
- [x] T017 [P] [US2] `build_payload()` 앞 가림 — src/server/callback.py
- [x] T018 [P] [US2] `WebUiService.view()` 가림 + 화면에 "원문은 가림" 표시 — src/server/web_ui.py, src/web/app.js
- [x] T019 [P] [US2] `_text_result()` · `classify_file()` 가림, `MCP.REDACT` 설정 — src/server/mcp_server.py, config/settings.yaml

## Phase 5: User Story 3 — 고객 등록 기밀 낱말 가림 (P3)
- [x] T020 [P] [US3] 테스트: 탐지기 · 지문 · CAD 표시 출처 낱말이 `KEYWORDS` 설정대로 바뀜, 사전 낱말은 `custom_only` 에서 그대로 — tests/test_evidence_redact.py
- [x] T021 [US3] 낱말 출처 구분(사전 `KEYWORD_LIST` 와 대조, 탐지기 ID · 지문 ID 붙이기) — src/server/evidence_redact.py

## Phase 6: Polish
- [x] T022 [P] 인명 규칙 놓침 · 오탐 측정 (SC-005) — tools/measure_redact.py — **2026-12-28: 이름칸 · 직함 옆 기준 충족, 문장 속까지 넣으면 놓침 15% 로 미달**
- [ ] T023 [P] 검토 담당자 3명 사람 시험 기록 (SC-003) — report/근거가림_평가보고서_2026MMDD.md — **남음: 사람이 필요**
- [x] T024 [P] 운영 설명: `INCLUDE_EXCERPT: false` 함께 권고, 비밀값 env:, 옛 결과 DB 주의 — report/근거가림_사용설명서_2026MMDD.md
- [x] T025 wiki 카드 · 색인 한 줄 (CLAUDE.md 규칙, 진행 상태는 적지 않음) — specs/wiki/MD-038-evidence-redact.md, specs/index.md

## 의존 관계
- T005 → T009~T011 → T012 (MVP). T007 · T008 은 T011 앞.
- US2(T014~T019)는 T011 뒤. 서로 다른 파일이라 T017 · T018 · T019 병렬.
- US3(T020~T021)는 T011 뒤, US2 와 병렬 가능.
- MD-036 은 T005 가 끝나면 시작할 수 있다.

## 합계
- 작업 25개 (Setup 3 · Foundational 5 · US1 5 · US2 6 · US3 2 · Polish 4)
- 예상 공수 3.5MD (MVP 2MD)
