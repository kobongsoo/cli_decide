# Tasks: MD-003 트리아지와 검토 API

**MVP**: Phase 1~4(US1·US2)

## Phase 1: Setup
- [x] T001 `TRIAGE` 설정(기본 ENABLED true, AUTO_CONFIRM_THRESHOLD 0.9, MIN_MARGIN 0.2, C_RISK_THRESHOLD 0.1, S_RISK_THRESHOLD 0.2, LOW_CONFIDENCE_SKIP_GRADES [C], ALWAYS_REVIEW_GRADES [], SAMPLE_RATE 0.05, DOWNGRADE_NEEDS_APPROVAL true) — moai_decide/config/settings.yaml

## Phase 2: Foundational
- [x] T002 시험 먼저: 상태 계산 규칙(US1 표의 5개 예시·규칙 순서·C 0.95 자동 확정·상향 위험 C·S·항상 검토 켰을 때), provisional_grade, 표본 선택 재현성·비율, 전이 규칙 — moai_decide/tests/test_triage.py
- [x] T003 triage.py 규칙 구현 — moai_decide/src/server/triage.py
- [x] T004 result_store 컬럼·review_history·update_review — moai_decide/src/server/result_store.py

## Phase 3: User Story 1 — 트리아지 (P1) 🎯 MVP
- [x] T005 [US1] 저장 직전 트리아지, 응답 스키마 필드 — moai_decide/src/server/app.py, moai_decide/src/server/schemas.py
- [x] T006 [US1] `GET /results?review_status=&review_reason=` 필터(사유별로 위험한 것부터 볼 수 있게) — moai_decide/src/server/app.py

## Phase 4: User Story 2 — 검토·승인 (P1)
- [x] T007 [US2] 시험 먼저: 상향 즉시, 하향 사유 필수, 승인 대기·승인 — moai_decide/tests/test_triage.py
- [x] T008 [US2] review·approve 엔드포인트 — moai_decide/src/server/app.py

## Phase 5: User Story 3 — 수동 등급 보호 (P2)
- [x] T009 [US3] manual_override 결과 재분류 시 덮어쓰기 금지(참고 판정만 저장) — moai_decide/src/server/app.py

## Phase 5b: User Story 4 — 표본 점검 (P2)
- [x] T009a [US4] is_sampled(request_id 해시), SAMPLE_RATES 등급별 비율 — moai_decide/src/server/triage.py
- [x] T009b [US4] `GET /triage/stats`(사유별 대기 수, 표본 검토 결과의 등급별 오분류율·C 놓침률) — moai_decide/src/server/app.py

## Phase 6: Polish
- [x] T010 보정 스크립트 + 세부호수·CAD 평가셋으로 문턱 결정(AUTO_CONFIRM·MIN_MARGIN·C_RISK·S_RISK 조합별 검토 비율·자동 확정 오분류율·**C 놓침률** 표, SC-001a 우선) → doc/트리아지_보정_202612xx.md — moai_decide/tools/triage_calibrate.py
- [x] T011 [P] settings의 옛 THRESHOLD 주석 정리 — moai_decide/config/settings.yaml
