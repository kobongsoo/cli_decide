# Tasks: MD-034 공개 자료 예외 레지스트리

- **기준 커밋**: cli_decide `f1c8c2d` · **작성일**: 2026-12-24 · **백로그 ID**: MD-034
- **MVP**: Phase 1 ~ 4 (US1 + US2) — 등록 · 승인 · 검토 제안.
- **표기**: `[P]` 병렬 가능, `[USn]` 사용자 스토리. 시험을 구현보다 먼저. 경로는 `moai_decide/` 기준.
- **의존**: Phase 2 → 모든 스토리. US2 는 US1 뒤. US3 의 일괄 등록은 US1 뒤, 통계는 US2 뒤.

> 2026-12-24 모두 끝. T014 · T015 시험은 `tests/test_public_registry.py` 에 함께 두었다.

## Phase 1: Setup
- [x] T001 `PUBLIC_REGISTRY` 절 · `TRIAGE.REVIEW_PUBLIC_MATCH` — config/settings.yaml
- [x] T002 [P] 평가 자료 만들기: 고친 40 · 민감 문단 끼운 30 · 무관 100, 문턱용과 측정용 나누기 — tests/make_public_samples.py
- [x] T003 문턱 · 겹치지 않은 글자 수 어림 조사, plan Phase 0 에 적기 — specs/MD-034-public-registry/plan.md

## Phase 2: Foundational
- [x] T004 시험 먼저: 예전 지문 DB 를 열면 칸이 더해지고 기존 지문은 `source`, 두 번 열어도 같음 — tests/test_public_registry.py
- [x] T005 `kind` · 공표처 · 공표일 칸 — src/server/fingerprint_store.py
- [x] T006 시험 먼저: 색인이 섞이지 않음, 공표 원문 0건이면 정책 판 그대로 — tests/test_public_registry.py
- [x] T007 공표 원문 색인 · 정책 판 구성 요소 — src/server/fingerprint_store.py

## Phase 3: User Story 1 — 등록 · 승인 (P1) 🎯 MVP
- [x] T008 [US1] 시험 먼저: 공표처 없음 400, 기밀 원본과 같은 파일 409, 겹치는 글 승인 409, 같은 사람 승인 403, DB 에 본문 없음 — tests/test_public_registry.py
- [x] T009 [US1] 요청 · 응답 모양 — src/server/schemas.py
- [x] T010 [US1] 등록 · 승인 · 목록 — src/server/fingerprint_store.py

## Phase 4: User Story 2 — 검토 제안 (P1) 🎯 MVP
- [x] T011 [US2] 시험 먼저: S 면 제안, C · 기밀 원본 일치 · 업무 상향이면 제안 없음, O 면 근거만, 압축 겉 결과 제안 없음, 등급 · 확률 그대로 — tests/test_public_registry.py
- [x] T012 [US2] `match_public` · 제안 붙이기 — src/server/fingerprint_store.py · src/server/app.py
- [x] T013 [US2] 공표 원문만 있어도 전체 글 뽑기 — src/server/app.py
- [x] T014 [P] [US2] 검토 사유 `public_match` 와 순서 — src/server/triage.py · tests/test_triage.py
- [x] T015 [US2] 끔 · 0건이면 결과와 정책 판 차이 0 — tests/test_policy_version.py

## Phase 5: User Story 3 — 일괄 등록 · 통계 (P2)
- [x] T016 [US3] 시험 먼저: 줄마다 성공 · 실패 이유, 허용 폴더 밖 거부 — tests/test_public_registry.py
- [x] T017 [US3] 일괄 등록 도구 — tools/public_registry_import.py
- [x] T018 [US3] 제안 · 받아들임 수 — src/server/result_store.py · src/server/app.py

## Phase 6: Polish
- [x] T019 측정 SC-001 ~ SC-005 — tools/measure_public_registry.py · doc/공개자료레지스트리_평가보고서_YYYYMMDD.md
- [x] T020 [P] 사용설명서(등록 기준 · 거둬들인 자료 끄기 · 겹치지 않은 부분 보는 법) — doc/공개자료레지스트리_사용설명서_YYYYMMDD.md
- [x] T021 전체 시험 회귀, spec.md 상태 — tests/ · specs/MD-034-public-registry/spec.md
