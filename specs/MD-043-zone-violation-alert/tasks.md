# Tasks: 저장소 망 등급 상한 위반(spill) 경보

- **Feature ID**: MD-043 · **스펙**: [spec.md](spec.md) · **계획**: [plan.md](plan.md)
- **작성일**: 2026-12-29 · **상태**: 끝 (20/20)
- **기준 커밋**: cli_decide `5ba2c94`
- **백로그 ID**: MD-043
- **시험 실행**: `cd moai_decide && /usr/bin/python3 -m unittest tests.test_zone_check -v`

## Phase 1: Setup

- [x] T001 `ZONE_CHECK` 절(ENABLED false · LIMITS · ALERT_URL · ALERT_MAX_PER_MIN · MASK_PATH)과 ROOTS 예시 `max_grade` 주석, `TRIAGE.REVIEW_ZONE_VIOLATION` 주석 추가 — moai_decide/config/settings.yaml
- [x] T002 [P] 시험 파일 뼈대와 가짜 결과 · 가짜 수신 서버(HTTPServer) 도우미 만들기 — moai_decide/tests/test_zone_check.py

## Phase 2: Foundational (모든 스토리의 바탕)

- [x] T003 [P] 설정 검사 시험: 틀린 등급 · system_id 없는 max_grade · 허용 호스트 밖 ALERT_URL 을 거부 — moai_decide/tests/test_zone_check.py
- [x] T004 `validate_zone_settings()` 추가(형식 · ROOTS 의 system_id 필수 · `is_callback_url_allowed` 로 주소 확인) — moai_decide/src/server/security.py
- [x] T005 [P] 규칙 만들기 시험: LIMITS + ROOTS 의 max_grade 합치기, repository 규칙이 system_id 규칙보다 앞섬 — moai_decide/tests/test_zone_check.py
- [x] T006 `build_zone_rules()` · `find_limit(system_id, repository)` · `check_grade(final, provisional, review_status, limit)` 구현 — moai_decide/src/server/zone_check.py
- [x] T007 컬럼 `zone_max_grade` · `zone_violated` 마이그레이션, `zone_alerts` 테이블 만들기 — moai_decide/src/server/result_store.py

## Phase 3: User Story 1 - 위반 표시 · 검토 사유 · 위반 목록 (P1) 🎯 MVP

**목표**: 허용 등급보다 높은 결과에 `zone_check` 와 `zone_violation` 사유가 붙고, 위반 목록이 나온다. 등급은 그대로.
**독립 확인**: 모델 서버 없이 가짜 결과 저장 → `GET /reports/zone-violations` 1건.

- [x] T008 [P] [US1] 수락 시나리오 1~5 시험(C→위반, O→아님, 목록 1건, 더 위험한 사유 유지, 규칙 없으면 null) — moai_decide/tests/test_zone_check.py
- [x] T009 [P] [US1] 경계 시험: 검토 중 잠정 등급 · 사람 확정 · 분류 실패 · 태그 없음 · 컨테이너 최종 등급 — moai_decide/tests/test_zone_check.py
- [x] T010 [US1] `REASON_ZONE_VIOLATION` 상수, `REVIEW_REASONS_BY_RISK` 에서 marking_not_supported 다음에 넣기, `apply_zone_review(review, zone)` — moai_decide/src/server/triage.py
- [x] T011 [US1] `ClassifyResult.zone_check` 칸, `ZoneViolationReportResponse` 모델 — moai_decide/src/server/schemas.py
- [x] T012 [US1] `_triage_for_save` 뒤 점검 연결, 저장에 zone 컬럼 넣기, 시작 때 `validate_zone_settings` 호출 — moai_decide/src/server/app.py
- [x] T013 [US1] `get_zone_candidates()`(문서 단위 최신 결과 + system_id 있음) 와 `GET /reports/zone-violations` 라우트(API 키 · 태그 형식 검사 · 쪽 나눔 · MASK_PATH) — moai_decide/src/server/result_store.py, moai_decide/src/server/app.py
- [x] T014 [US1] SC-004 회귀: 꺼진 상태로 기존 시험 3개 통과 · triage 정책 지문 불변 확인 — moai_decide/tests/test_triage.py, moai_decide/tests/test_repo_scan.py, moai_decide/tests/test_n2sf_report.py (실행만, 고치지 않음)

**Checkpoint**: 여기까지로 MVP. 위반을 검토 목록 · 위반 목록으로 확인할 수 있다.

## Phase 4: User Story 2 - 웹훅 경보 (P2)

- [x] T015 [P] [US2] 경보 시험: 서명 확인 · 본문에 글 · 키워드 없음(SC-006) · 같은 위반 3번 저장해도 1번(SC-003) · 수신 서버 꺼짐이면 재시도 후 failed · 분당 상한 넘으면 suppressed — moai_decide/tests/test_zone_check.py
- [x] T016 [US2] `build_alert_payload()` · `dispatch_alert()`(alert_key 고유 · `callback.send_callback` 재사용 · 스레드 · 분당 상한) — moai_decide/src/server/zone_check.py
- [x] T017 [US2] 저장 뒤 경보 호출 연결(실패해도 응답 불변) — moai_decide/src/server/app.py

## Phase 5: User Story 3 - 저장된 결과 다시 점검 · N2SF 리포트 절 (P3)

- [x] T018 [P] [US3] 시험: 설정을 나중에 넣어도 목록이 나오고 `checked_by: "report"`, HTML 리포트에 위반 절 — moai_decide/tests/test_zone_check.py
- [x] T019 [US3] `build_full_report` 에 망 등급 위반 절(건수 · 등급별 · 표본, MASK_C_SAMPLES 존중) — moai_decide/src/server/report_n2sf.py

## Phase 6: Polish

- [x] T020 합성 60건 측정(SC-001 · SC-002 · SC-005)과 평가보고서 · 사용설명서 작성 — report/망등급위반경보_평가보고서_YYYYMMDD.md, report/망등급위반경보_사용설명서_YYYYMMDD.md

## 의존 관계

- T001 → T003~T007 → US1(T008~T014) → US2(T015~T017), US3(T018~T019) → T020
- US2 와 US3 은 US1 이 끝나면 서로 독립(병렬 가능)
- 같은 파일 `app.py` 를 고치는 T012 · T013 · T017 은 차례로

## 합계

- 작업 20개 (MVP = T001~T014, 14개)
- 예상 공수: 3MD (MVP 2MD · US2 0.5MD · US3 · 측정 0.5MD)

## 구현하며 달라진 것 (2026-12-29)

- 보내지 못한 경보(failed)는 그 문서를 다음에 저장할 때 다시 보냄
- 사람이 검토로 등급을 올려 위반이 된 순간에는 경보가 가지 않음 (목록에는 나옴)
- T020: 정답 위반이 20건이 아니라 15건이 됨
