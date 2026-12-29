# Tasks: 인증정보 · 암호키 노출 탐지기

- **Feature ID**: MD-044 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-29 · **상태**: 끝 (24/24)
- **기준 커밋**: cli_decide `5ba2c94`
- **백로그 ID**: MD-044
- **MVP**: Phase 1 ~ Phase 3 (US1)까지. 문서 경로에서 탐지 · S 상향 · 검토 · 값 가림이 되면 혼자서도 쓸 수 있다.

경로는 `moai_decide/` 기준이다. 테스트 작업이 구현 작업보다 앞에 온다.

## Phase 1: Setup
- [x] T001 합성 평가셋 생성기 작성: 양성(유형마다 30건 이상, txt · docx · hwpx · 짧은 글) · 음성 300건(비밀번호 안내문, 가린 값, 예시 형식 값, base64 이미지 글, 기존 samples 문서 목록). 값은 실행 때 무작위로 만들고 `values.txt`에만 둔다 — tests/make_secret_samples.py
- [x] T002 [P] `SECRET_DETECT` 절(ENABLED false)과 `TRIAGE.REVIEW_SECRET_DETECTED` 주석 예시 추가 — config/settings.yaml
- [x] T003 [P] `SECRET_RULES` 예시(주석 처리된 기본값)와 설명 추가 — config/cso_policy.yaml

## Phase 2: Foundational (모든 스토리의 바탕)
- [x] T004 [P] 규칙 단위 시험: 유형마다 양성 · 음성, 자리 표시 · 예시 형식 예외, 고유 건수, `SecretFinding` repr에 값 없음, 200,000자 성능(p95 50ms) — tests/test_secret_detector.py
- [x] T005 `SecretRule` · `SecretFinding` · 기본 규칙 6종 · 검증 함수(JWT 머리 조각 JSON `alg`, PEM 머리줄, 키 접두 · 길이, 비밀번호 값 길이 · 엔트로피 · 한글 낱말 제외) · `find_secrets()` · `summarize()` · `highest_grade()` · `mask_values()` 작성 (표준 라이브러리만) — src/classifier/secret_detector.py
- [x] T006 정책 읽기 시험: 잘못된 등급 · 모르는 유형 · 깨진 정규식이면 거부, 꺼져 있으면 policy_version 불변, 켜면 바뀜 — tests/test_secret_detector.py
- [x] T007 `SECRET_RULES` 읽기 · 검사, 코드 기본값 위에 덮어쓰기 — src/policy/policy_loader.py
- [x] T008 `SECRET_DETECT.ENABLED`일 때만 `SECRET_RULES`를 정책 지문에 포함 — src/policy/policy_version.py
- [x] T009 [P] 결과 칸 `secrets` · `secrets_note` 추가, `grade_source` 설명에 `secret` 추가 — src/server/schemas.py

## Phase 3: User Story 1 — 문서 속 비밀값 → S 상향 · 검토 · 값 가림 (P1) 🎯 MVP
- [x] T010 [P] [US1] 트리아지 시험: `secret_grade` 인자가 있으면 `secret_detected`, 잠정 등급 ≥ 비밀값 등급, 표시 등급(2a)보다 뒤 · 과소 분류 위험(3 · 4)보다 앞, `REVIEW_SECRET_DETECTED: false`면 사유 없음 — tests/test_triage.py 에 새 시험 함수 추가(기존 함수는 고치지 않음)
- [x] T011 [P] [US1] 문서 경로 시험: 합성 메모 txt · docx · hwpx → `final_grade` S · `grade_source` secret · `code` 그대로, C 문서는 C 유지, 사람이 확정한 등급 유지, 탐지 예외 시 결과 저장 · `secrets_note=error` — tests/test_secret_detector.py
- [x] T012 [P] [US1] 값 누출 시험: 가짜 LLM 서버(tests/fake_llm_server.py)가 값을 키워드로 돌려줘도 응답 · `classify_results` · 콜백 본문 · 로그에 값 0건, `EVIDENCE_REDACT.ENABLED: false`여도 가림 — tests/test_secret_detector.py
- [x] T013 [US1] `REASON_SECRET_DETECTED` 추가, `decide_review_status(secret_grade=…)` 규칙과 `REVIEW_REASONS_BY_RISK` 자리 반영 — src/server/triage.py
- [x] T014 [US1] `_classify_document`에서 구간 판정이 `full_text`를 지우기 전에 전체 글(`MAX_SCAN_CHARS` 상한)로 `find_secrets()` 실행, 결과를 응답 생성까지 넘김 — src/server/app.py
- [x] T015 [US1] `_apply_secret_grade()` 추가: 상향 사슬 `_g_fingerprint.apply_grade` 뒤 · `apply_public` 앞, 상향만 하고 근거 상세에 "비밀번호 패턴 1건" 덧붙임 — src/server/app.py
- [x] T016 [US1] `_triage_for_save` 경로에 `secret_grade` 넘기기 (app.py 3700행 근처 `decide_review_status` 호출) — src/server/app.py
- [x] T017 [US1] 저장 · 응답 직전 `mask_values()`로 rationale · detail · 발췌 · document.deciding_chunk.excerpt의 값 가림, 이미 가린 자리는 건너뜀 — src/server/app.py, src/server/evidence_redact.py

**Checkpoint**: T001 평가셋의 문서 양성 · 음성으로 SC-001 · SC-002 · SC-003를 1차 측정한다. 여기까지가 MVP다.

## Phase 4: User Story 2 — 짧은 글 API · 에이전트 가드 (P2)
- [x] T018 [P] [US2] 텍스트 API 시험: 합성 JWT · 비밀번호 글 → `secrets` · 상향 · `secret_detected`, 캐시 두 번째 응답에도 `secrets`, 응답에 원문 없음, 에이전트 가드 기록에 값 없음 — tests/test_text_api.py 에 새 시험 함수 추가
- [x] T019 [US2] `_classify_text`에 탐지 · 상향 · 가림 적용(`SECRET_DETECT.TEXT_API`), 캐시에는 값 없이 요약만 넣음 — src/server/app.py
- [x] T020 [US2] MCP 판정 도구 결과에 `secrets`가 실리는지 확인하고, 빠져 있으면 넘기기 — src/server/mcp_server.py

## Phase 5: User Story 3 — 유형별 등급 · 예외 정책 (P3)
- [x] T021 [P] [US3] 정책 조정 시험: `private_key_pem: C` → C 상향, `jwt.enabled: false` → JWT만 빠짐, `ALLOW_PATTERNS` 일치 값 제외, `POST /policy/reload` 뒤 policy_version 변경 — tests/test_secret_detector.py
- [x] T022 [US3] 유형별 등급 · 켜기 · `ALLOW_PATTERNS`를 탐지에 반영하고 다시 읽기 때 갱신 — src/classifier/secret_detector.py, src/server/app.py

## Phase 6: Polish
- [x] T023 [P] 평가 실행 후 보고서 작성: 재현율 · 오탐 · 시간 · 누출 0건, 유형별 표, 오탐 사례(값 없이 유형 · 이유만) — ../report/비밀값탐지_평가보고서_YYYYMMDD.md
- [x] T024 [P] 사용설명서 작성: 켜는 법, 유형별 등급, 예외, 켤 때 재분류 안내(MD-006), detect-secrets 참고 표기 — ../report/비밀값탐지_사용설명서_YYYYMMDD.md, THIRD_PARTY_LICENSES.md(참고 한 줄)

## 의존 관계
- T001 → T004 · T011 · T012 · T023
- T005 → T010 ~ T022 전부. T007 → T008 → T006 통과
- T013 → T016. T014 → T015 → T017
- US2 · US3는 US1(T014 ~ T017) 뒤에 한다. US2와 US3는 서로 독립이다.
- [P] 작업은 파일이 겹치지 않아 동시에 해도 된다.

## 합계
- 작업 24개 (Setup 3 · Foundational 6 · US1 8 · US2 3 · US3 2 · Polish 2)
- 예상 공수: 약 3.5인일 (MVP T001 ~ T017 약 2.5인일, US2 · US3 · Polish 약 1인일)

## 구현하며 달라진 것 (2026-12-29)

- T003: SECRET_RULES 예시는 cso_policy.yaml 이 아니라 설명서에 적음. 그 파일은 주석만 고쳐도 정책 지문이 바뀌기 때문
- 20자보다 짧은 문서는 추출 오류로 끝나 탐지하지 않음
- 기본값을 켜짐으로 바꿈 (사용자 결정). 설정 파일에 절이 없으면 여전히 꺼짐. 웹 화면에 찾은 비밀값의 종류 · 건수 을 한 줄로 보여 줌
- 실제 문서 3,623건에서 나온 헛검출 1종류(FTP 응답 번호 '230-Last')를 거르게 함
