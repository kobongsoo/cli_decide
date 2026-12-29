# Tasks: 문서 본문 등급 표시 문구 검출 + 표시·판정 불일치 검토

- **Feature ID**: MD-041 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-29 · **상태**: 끝 (18/18)
- **기준 커밋**: cli_decide `5ba2c94`
- **백로그 ID**: MD-041

## Phase 1: Setup
- [x] T001 settings.yaml 에 `DOC_MARKING` 절(ENABLED false, FIRST_BLOCKS, LAST_BLOCKS, HEAD_CHARS, TAIL_CHARS)과 `TRIAGE.REVIEW_MARKING_MISMATCH` 주석 추가 — moai_decide/config/settings.yaml
- [x] T002 [P] cso_policy.yaml 에 `DOC_MARKING_KEYWORDS` · `DOC_MARKING_NEGATIONS` · `DOC_MARKING_NEGATION_WINDOW` 기본 사전 추가 — moai_decide/config/cso_policy.yaml
- [x] T003 [P] 합성 평가셋 생성기(표시 있음 40 · 없음 40, docx·hwpx·pdf·txt, 머리말·첫 쪽·꼬리말·부정어·설명 문장 포함) — moai_decide/tests/make_doc_marking_samples.py

## Phase 2: Foundational
- [x] T004 [P] 시험 먼저: 사전 읽기(키 없음 = 기본, [] = 끔, 옛 문자열 목록), 블록 고르기(header·footer·첫·끝, legacy 앞뒤) 단위 시험 — moai_decide/tests/test_doc_markings.py
- [x] T005 `load_doc_marking_config()` · `select_marking_texts()` 구현 (cad_markings.normalize_marking_config 재사용) — moai_decide/src/extractor/doc_markings.py
- [x] T006 `ProcessingInfo.text_markings` 칸 추가 — moai_decide/src/server/schemas.py

## Phase 3: User Story 1 - 문서 표시 문구를 읽어 결과에 보이기 (P1) 🎯 MVP
- [x] T007 [P] [US1] 시험 먼저: 머리말 대외비 · 첫 쪽 비공개(5호) 호수 · '대외비 아님' 부정 · 본문 설명 문장 무시 · 반복 머리말 한 번만 — moai_decide/tests/test_doc_markings.py
- [x] T008 [US1] `extract_doc_markings()` 구현(match_text 재사용, 호수 추출, 최고 등급 집계, snippet 길이 상한) — moai_decide/src/extractor/doc_markings.py
- [x] T009 [US1] `_extract_document_text()` 에서 파싱 블록(또는 legacy 글)으로 검출해 stats 에 넣고 응답 `processing.text_markings` 로 옮김, 기능 꺼짐이면 건너뜀 — moai_decide/src/server/app.py

## Phase 4: User Story 2 - 표시와 판정이 다르면 검토 목록으로 (P1) 🎯 MVP
- [x] T010 [P] [US2] 시험 먼저: over(C 표시 · O 판정) · under(S 표시 · C 판정) · 같음 · 끔 · 표시 없음 · CAD 사유와 함께일 때 우선순위 — moai_decide/tests/test_triage.py
- [x] T011 [US2] `REASON_MARKING_MISMATCH_OVER/UNDER`, `text_marking_grade` 인자, 규칙 2a' 와 머리 주석 우선순위 표 갱신 — moai_decide/src/server/triage.py
- [x] T012 [US2] `_text_marking_review_grade()` 추가, 단일 문서·압축 하위 항목 두 호출부에 인자 연결 — moai_decide/src/server/app.py
- [x] T013 [US2] 사유 정렬 CASE 에 두 사유 추가 — moai_decide/src/server/result_store.py

## Phase 5: User Story 3 - 기관마다 표시 사전 바꾸기 (P2)
- [x] T014 [P] [US3] 시험 먼저: 낱말 추가 후 검출 · review:false 는 검토 안 함 · cso_policy 지문 변경 확인 — moai_decide/tests/test_doc_markings.py
- [x] T015 [US3] review:false 처리와 서버 시작 시 사전 경고(형식 오류는 기본 사전 + 경고) — moai_decide/src/extractor/doc_markings.py

## Phase 6: User Story 4 - 불일치 모아 보기 (P3)
- [x] T016 [US4] `/triage/stats` 에 두 사유 건수, `GET /results?review_reason=` 필터 확인 시험 — moai_decide/tests/test_triage.py

## Phase 7: Polish
- [x] T017 [P] MD-038 근거 가림 모드에서 text_markings.snippet 가림 — moai_decide/src/server/evidence_redact.py
- [x] T018 합성 80건 평가(SC-001~004), 끈 상태 회귀(SC-005), 평가 보고서·사용설명서 작성 — report/문서표시검출_평가보고서_<날짜>.md

## 의존 관계
- T001·T002 → T005 → T008 → T009 → T012
- T006 → T009
- T011 → T012 → T013 · T016
- 시험 작업(T004·T007·T010·T014)은 같은 Phase 구현보다 먼저

## MVP 범위
- US1 + US2 (T001~T013). 기본 사전으로 머리말 표시를 읽고 불일치를 검토로 보내는 데까지. US3(사전 셀프서비스 확장)·US4(통계)·Polish 는 MVP 뒤.

## 합계
- 작업 18개 (MVP 13개) · 예상 공수 3MD (MVP 2MD + 평가·보고서 1MD)

## 구현하며 달라진 것 (2026-12-29)

- T002: 기본 사전은 cso_policy.yaml 이 아니라 코드(doc_markings.py)에 둠. 그 파일은 주석만 고쳐도 정책 지문이 바뀌기 때문
- '비공개(n호)' 는 지금 정책과 같게 1~4호 = C (`DOC_MARKING.C_ITEMS`). 확인 2 의 기본안(1~3호)과 다름
- docx 머리말 · 꼬리말은 파서가 주지 않아 파일에서 직접 읽음
- T018: 표본에 hwp 없음 (만들 도구가 없음)
- 기본값을 켜짐으로 바꿈 (사용자 결정). 설정 파일에 절이 없으면 여전히 꺼짐. 웹 화면에 찾은 표시 문구 을 한 줄로 보여 줌
