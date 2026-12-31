# Tasks: 워드 작성 시점 등급 권고 애드인 (Office · Outlook)

- **Feature ID**: MD-046 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-30 · **상태**: 구현 끝, 진짜 Word 재시험 남음 (29/33)
- **기준 커밋**: cli_decide `486a408` (맥북 로컬, 2026-12-30 확인)
- **백로그 ID**: MD-046
- **MVP**: Phase 1 ~ Phase 3 (US1)까지(T001 ~ T018). Word 작업창에서 등급 · 확률 · 가린 근거를 보면 혼자서도 쓸 수 있다. 문서 속성 기록(US2)은 그다음이다.

경로는 `moai_decide/` 기준이다. 각 스토리에서 테스트 작업이 구현 작업보다 앞에 온다. 코드 주석은 `[bong][2026-12-30] MD-046 …` 형식이다.

## Phase 1: Setup
- [x] T001 `ADDIN` 절(ENABLED false, plan 설정 계약 그대로)과 `EVIDENCE_REDACT.CHANNELS.addin` 주석 예시 추가 — config/settings.yaml
- [x] T002 [P] 애드인 폴더와 빈 틀 만들기: manifest 틀(`{{BASE_URL}}` · `{{ADDIN_ID}}` · `{{VERSION}}`, 요구 집합 WordApi 1.3), 작업창 HTML · CSS, 아이콘 3개 — addin/word/manifest.template.xml, addin/word/taskpane.html, addin/word/taskpane.css, addin/word/icon-16.png · icon-32.png · icon-80.png
- [ ] T003 [P] 실측: 맥 Word 사이드로드로 `customProperties.add`에 300자 · 1,000자 문자열을 넣고 저장한 docx의 `docProps/custom.xml` 값 길이를 확인. 결과(한도 있음 · 없음)를 plan R5에 적음 — specs/MD-046-office-grade-addin/plan.md
- [ ] T004 [P] 실측 표: 시범 고객 Word 판(영구판 · Microsoft 365)의 WordApi 1.3 지원, 내부 `office.js` 사본 사용 가능 여부, 공유 폴더 카탈로그 사이드로드 — 워드애드인_환경실측_YYYYMMDD.md

## Phase 2: Foundational (모든 스토리의 바탕)
- [x] T005 [P] 설정 검사 시험: https 아닌 주소(localhost 예외) · `MAX_SEND_CHARS > TEXT_API.MAX_INPUT_CHARS` · http `OFFICE_JS_URL`이면 애드인만 꺼지고 서버는 뜸, 꺼져 있으면 `/addin/*` 404 · 기존 `/classify/text` 응답 그대로 — tests/test_addin.py
- [x] T006 `validate_addin_settings()` · `validate_addin_confirm()`(등급 C|S|O, 사유 1~200자, 작성자 이름 64자 · 제어 문자 금지) 추가 — src/server/security.py
- [x] T007 [P] 스키마 추가: `TextContext.OFFICE`, `AddinClassifyRequest` · `AddinClassifyResponse` · `AddinConfirmRequest` · `AddinConfirmResponse` · `AddinConfirmation` · `AddinConfirmStats` — src/server/schemas.py
- [x] T008 `AddinService` 뼈대(설정 합치기 · 켜짐 확인 · 접근 확인 `X-Moai-Addin` · localhost 규칙)와 `register_addin_routes()`, 화면 틀 · `/addin/word/config` · `manifest.xml`(틀 채우기) 라우트, 작업창 전용 보안 헤더(R10 · `script-src`에 `OFFICE_JS_URL` 출처) — src/server/addin_api.py
- [x] T009 `ADDIN_OPEN_PATHS`를 `_verify_api_key` 열린 경로에 더하고, 파일 끝에서 `register_addin_routes` 호출, 시작 로그에 애드인 상태 한 줄 — src/server/app.py

## Phase 3: User Story 1 — 작업창에서 등급 권고 보기 (P1) 🎯 MVP
- [x] T010 [P] [US1] 판정 입구 시험: 가짜 LLM(tests/fake_llm_server.py)으로 합성 글 50건을 `/addin/classify`와 `/classify/text`에 보내 등급 · 확률 100% 같음(SC-001), spans 없음, `recommendation_id` 있음, `X-Moai-Addin` 없으면 403, `BUSY` · `MODEL_TIMEOUT` · `TEXT_EMPTY` 상태 코드 그대로 — tests/test_addin.py
- [x] T011 [P] [US1] 가림 시험: `EVIDENCE_REDACT.ENABLED` 켜고 C 판정이면 근거 값이 유형 · 개수로 바뀜, `CHANNELS.addin: raw`면 원래 근거, 비밀값(MD-044)은 설정과 상관없이 가려짐 — tests/test_addin.py
- [x] T012 [P] [US1] 원문 누출 시험: 응답 · 서버 로그 · 결과 DB · 가드 기록에서 합성 본문 문장 · `doc_name` 0건(SC-003 일부) — tests/test_addin.py
- [x] T013 [P] [US1] 순수 함수 시험: 등급 표시 글("등급 S (0.82) · 근거: …"), 프로파일 등급 이름, 보낼 글 자르기와 잘림 안내 — tests/addin/test_grade_view.mjs
- [x] T014 [US1] evidence_redact 채널 목록에 `"addin"` 추가 — src/server/evidence_redact.py
- [x] T015 [US1] `POST /addin/classify`: `TextClassifyRequest(context=OFFICE, include_spans=False)`로 `_classify_text` 호출 → 텍스트 결과를 rationale 모양으로 옮겨 `redact_result(channel="addin")` → 권고 TTL 사전에 넣고(최대 `MAX_RECOMMENDATIONS`) 응답. 텍스트 지표 기록 · 원문 없는 로그 한 줄 — src/server/addin_api.py, src/server/app.py(넘길 함수 연결)
- [x] T016 [US1] 순수 함수 작성: `gradeText()` · `labelsFor()` · `cutForSend()` — addin/word/grade_view.js
- [x] T017 [US1] 작업창: `Office.onReady` · WordApi 1.3 검사 · 키 입력 · '등급 확인'(본문 앞 `MAX_SEND_CHARS`자) · 등급 · 확률 막대 · 근거 · 잘림 · 바쁨 안내 — addin/word/taskpane.js, addin/word/taskpane.html, addin/word/taskpane.css
- [ ] T018 [US1] 맥 Word 사이드로드 손 점검(quickstart 1~5의 '등급 확인'까지)과 결과 기록 — 워드애드인_환경실측_YYYYMMDD.md

**Checkpoint**: 여기까지가 MVP다. 작업창에서 권고를 보고, 서버 시험 SC-001 · SC-003(판정 경로)을 1차로 확인한다.

## Phase 4: User Story 2 — 확정 → 서명된 문서 속성 · 확정 기록 (P2)
- [x] T019 [P] [US2] 확정 시험: 같음 · 상향 · 하향(사유 없으면 422 · 있으면 기록), 만료 권고 410, 키 없음 503(`REQUIRE_SIGNATURE`) · false면 `signed=false`, 돌려준 속성이 `verify_bundle` 통과, 확정 기록 한 줄(원문 · 문서 이름 원문 없음), `written` 갱신 — tests/test_addin.py
- [x] T020 [P] [US2] 라벨 왕복 시험: 받은 속성을 `src/label/writer.py`의 `build_custom_xml`로 시험 docx 30건에 넣고 `read_existing_labels`로 읽어 30건 `signature: valid` · 등급 일치(SC-002). R5 결과에 따라 나눈 `MoaiLabelJson_2…`도 포함 — tests/test_addin.py
- [x] T021 [P] [US2] 순수 함수 시험: `isDowngrade()`, `splitLongValue()`(R5 한도로 나누기 · 이어 붙이면 원래 값) — tests/addin/test_grade_view.mjs
- [x] T022 [US2] 확정 기록 저장소: 표 만들기 · 넣기 · `written` 고치기 · 보관 기간 정리 — src/server/addin_store.py
- [x] T023 [US2] `POST /addin/confirm` · `POST /addin/confirm/{confirm_id}/written`: 권고 꺼내기 → 변화 계산 → 결과 dict 만들어 `build_label_bundle` · `build_copy_properties` → 확정 기록 — src/server/addin_api.py
- [x] T024 [US2] (R5에서 한도가 있을 때만) 나뉜 `MoaiLabelJson`을 이어 붙여 읽기, 보이는 속성 비교에서 나눈 조각은 이어 붙인 값으로 견줌 — src/label/reader.py
- [x] T025 [US2] 작업창: 등급 고르기 · 하향 사유 칸 · 확정 · `customProperties.add` · `context.sync()` · 기록 결과 알리기 · 실패 안내 — addin/word/taskpane.js, addin/word/grade_view.js, addin/word/taskpane.html

## Phase 5: User Story 3 — 다시 열 때 표시 · 확정 기록 조회 (P3)
- [x] T026 [P] [US3] 조회 시험: `/addin/label/verify`(valid · invalid · unknown_key · none), `/addin/confirmations` 거르기 · 최대 건수, `/addin/confirmations/stats` 건수 · 변화별 · 권고 × 확정 표 — tests/test_addin.py
- [x] T027 [P] [US3] 순수 함수 시험: `changeRatio()`와 `RECHECK_CHANGE_RATIO` 경계 — tests/addin/test_grade_view.mjs
- [x] T028 [US3] `POST /addin/label/verify` · `GET /addin/confirmations` · `GET /addin/confirmations/stats` — src/server/addin_api.py, src/server/addin_store.py
- [x] T029 [US3] 작업창 첫 화면: `Moai*` 읽기 → 서명 확인 → "확정 등급 S · 날짜", `MoaiBodyChars`와 견줘 다시 확인 안내 — addin/word/taskpane.js, addin/word/grade_view.js

## Phase 6: Polish
- [x] T030 [P] 꺼짐 회귀: `ADDIN.ENABLED: false`에서 `tests.test_text_api` · `test_web_ui` · `test_label` · `test_existing_labels` · `test_evidence_redact` · `test_policy_version` 통과 확인(SC-005), 결과를 tasks.md 끝에 적음 — specs/MD-046-office-grade-addin/tasks.md
- [x] T031 [P] 설치 안내: 사내 인증서로 HTTPS 띄우기, manifest 받기, 공유 폴더 카탈로그 · 사이드로드, 내부 office.js, 지원 Word 판, API 키 운영 주의, HWP 미지원 · 문서중앙화 판정으로 보완 — 워드애드인_설치안내_YYYYMMDD.md
- [x] T032 [P] 사내 시범 집계 양식: 2주 동안 `/addin/confirmations/stats`로 일치율 · 하향 건수 · 작업창 지연을 모으는 절차(SC-004 · SC-006) — 워드애드인_시범집계_YYYYMMDD.md

## Phase 7: 진짜 Word 시험에서 나온 것
- [ ] T033 [US2] 고친 뒤 진짜 Word 에서 윈도우 시험 안내 5 · 6 · 7번 다시 확인 — 워드애드인_윈도우시험_안내_20261230.md

## 의존 관계
- T001 → T005 ~ T009. T006 · T007 → T008 → T009
- T003 → T020 · T021 · T024 (나눠 쓰기 여부). T004 → T018 · T031
- T014 → T015. T016 → T017. T015 · T017 → T018
- US2는 US1(T015 · T017) 뒤에 한다. T022 → T023 → T025. US3는 T022 · T023 뒤에 한다.
- [P] 작업은 파일이 겹치지 않아 동시에 해도 된다.
- 2단계(이 작업 목록 밖): Outlook OnMessageSend 발송 경고, Excel · PowerPoint 작업창, 하향 확정의 검토 · 승인 연결, 로그인 연동. HWP는 지원하지 않는다.

## 합계
- 작업 33개 (Setup 4 · Foundational 5 · US1 9 · US2 7 · US3 4 · Polish 3 · 재시험 1)
- 예상 공수: 약 8인일 (MVP T001 ~ T018 약 4.5인일, US2 약 2인일, US3 · Polish 약 1.5인일). 검토 추정 6~10MD 안이며, 고객 환경 실측(T004)에서 office.js · 인증서 문제가 나오면 늘어난다.

## 결과 (2026-12-30)
- 시험: `tests.test_addin` 20개 통과(작업창 순수 함수 포함). 꺼짐 회귀(SC-005)를 포함한 전체 시험 통과.
- 화면: 가짜 office.js(`tests/addin/fake_office.js`)로 권고 · 하향 사유 · 확정 · 읽기 전용 · 위조 · 다시 확인 안내를 확인. 작업창이 더하는 지연 없음.
- 남은 일 T003 · T004 · T018: 개발 컴퓨터에 Word 가 없어 하지 못했다. `워드애드인_설치안내_20261230.md` 5절 확인표를 시범 PC 에서 채운다.

## 진짜 Word 첫 시험과 고침 (2026-12-30)
- 시험: 윈도우 Word 16. 1 ~ 4 · 7번 정상, **5번(확정 기록) · 6번(다시 열기) 실패**. 확정 2건이 서버에는 남았고 둘 다 `written=0`.
- 원인: Word 가 글자로 쓴 확정 시각 `MoaiDecidedAt`을 날짜 형식으로 바꿨다(시험 영상의 설명. 서버 기록 · 화면 문구 · 재현 결과와 맞음). 다시 읽은 값이 달라 작업창은 '기록하지 못했습니다'(5번), 서버는 서명한 값과 다르다고 보아 '문서 속성이 바뀌어 믿을 수 없습니다'(6번)를 냈다. 6번에 등급이 보인 것은 실패한 뒤에도 쓴 속성이 문서에 남았기 때문이다.
- 놓친 까닭: 가짜 Word 가 글을 그대로 돌려줘 시험에 걸리지 않았다.
- 고침: plan R5a. 쓰기는 `addin/word/word_properties.js`로 빼고, 어긋나면 쓴 것을 지우고 속성 이름을 알린다. 가짜 Word 도 날짜를 바꾸게 했다.
- 확인: 고치기 전 코드로 같은 실패(`property_changed`, 등급이 문서에 남음)를 재현했고, 고친 뒤 브라우저 + 가짜 Word 에서 확정 → 다시 열기까지 경고 없음. 전체 시험 실패 0. **진짜 Word 는 아직(T033).**
