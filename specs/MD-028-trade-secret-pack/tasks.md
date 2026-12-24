# Tasks: MD-028 영업비밀 등급 정책 팩 (PoC)

- **기준 커밋**: cli_decide `f1c8c2d` · **작성일**: 2026-12-24 · **백로그 ID**: MD-028
- **MVP**: Phase 1 ~ 5 전부. PoC 는 측정 보고서까지 나와야 끝난다.
- **표기**: `[P]` 병렬 가능, `[USn]` 사용자 스토리. 시험을 구현보다 먼저. 경로는 `moai_decide/` 기준.
- **의존**: US2 의 스냅숏(T004)을 가장 먼저. US1 은 Phase 2 뒤, US3 은 US1 뒤.

## Phase 1: Setup
- [x] T001 영업비밀 등급 · 범주 공개 자료 조사와 이용 조건, plan Phase 0 에 적기 — specs/MD-028-trade-secret-pack/plan.md
- [x] T002 기준 글 초안(출처와 초안 표시) — config/policies/trade_secret.yaml
- [x] T003 [P] 샘플 만들기: 조정용 15 · 측정용 90(등급마다 30), 모두 지어낸 글 — tests/samples/trade_secret/

## Phase 2: Foundational
- [x] T004 시험 먼저: 기본 정책의 프롬프트 글 · 근거 글 · 응답 칸 스냅숏(고치기 전에 만듦) — tests/test_policy_profile.py
- [x] T005 시험 먼저: 새 칸 읽기, 빠진 칸 · 모르는 이름은 오류 — tests/test_policy_profile.py
- [x] T006 `REASONS` · `DISPLAY` · `KEYWORDS` · `FEATURES` 읽기 — src/policy/policy_loader.py

## Phase 3: User Story 1 — 영업비밀 기준 판정 (P1) 🎯 MVP
- [x] T007 [US1] 시험 먼저: 프롬프트에 새 기준 글, 표시 이름, '제9조' 없음(문서 · 짧은 글) — tests/test_policy_profile.py
- [x] T008 [US1] `POLICY.PROFILE` 로 고르기, 모르면 시작 거부 — src/server/app.py · config/settings.yaml
- [x] T009 [US1] 근거 문장 · 낱말을 정책에서 — src/classifier/llm_classifier.py
- [x] T010 [US1] 응답 `display` 칸 — src/server/schemas.py · src/server/app.py

## Phase 4: User Story 2 — 공공용은 그대로 (P1) 🎯 MVP
- [x] T011 [US2] 시험 먼저: 다른 정책에서 이미지 · CAD · 음성 · 동영상 · N2SF 리포트 · 등록부 점검 거부, 호수 추정 안 함 — tests/test_policy_profile.py
- [x] T012 [US2] `FEATURES` 로 막기 — src/server/app.py
- [x] T013 [US2] 정책을 바꾸면 정책 판이 바뀌고, 기본이면 그대로 — tests/test_policy_version.py

## Phase 5: User Story 3 — 측정 (P1) 🎯 MVP
- [x] T014 [US3] 시험 먼저: 답을 아는 묶음에서 셈이 맞음 — tests/test_policy_profile.py
- [x] T015 [US3] 두 모델 견주는 도구 — tools/policy_profile_eval.py
- [x] T016 [US3] 조정용으로 기준 글을 고친 뒤 고정하고, 측정용으로 한 번 재기 — config/policies/trade_secret.yaml
- [x] T017 [US3] PoC 보고서: 결과표 · 틀린 사례 · 다음 단계 권고 — doc/영업비밀정책팩_PoC평가보고서_YYYYMMDD.md

## Phase 6: Polish
- [x] T018 [P] 전체 시험 회귀 — tests/
- [x] T019 spec.md 상태와 결정 기록 — specs/MD-028-trade-secret-pack/spec.md
