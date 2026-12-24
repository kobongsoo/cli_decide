# Tasks: MD-020 경량 1차 판정기 캐스케이드 (1단계 그림자 모드)

- **기준 커밋**: cli_decide `f1c8c2d` · **작성일**: 2026-12-24 · **백로그 ID**: MD-020
- **MVP**: Phase 1 ~ 5 (US1 → US2 → US3). **US1 에서 자료가 모자라면 거기서 멈추고 보고한다.**
- **표기**: `[P]` 병렬 가능, `[USn]` 사용자 스토리. 시험을 구현보다 먼저. 경로는 `moai_decide/` 기준.
- **의존**: Phase 2 → 모든 스토리. US2 는 자료가 모인 뒤. US3 은 가짜 판정기로 먼저 만들 수 있다.

## Phase 1: Setup
- [ ] T001 `CASCADE` 절 — config/settings.yaml
- [ ] T002 [P] 학습 도구용 numpy — requirements-dev.txt
- [ ] T003 임베딩 시간 재기(지금 서버 · CPU 전용), 자료 모을 계획, plan Phase 0 에 적기 — specs/MD-020-fast-cascade-shadow/plan.md

## Phase 2: Foundational
- [ ] T004 시험 먼저: 판정기 파일 읽기, 모델 이름 · 차원이 다르면 거부, 깨진 파일 — tests/test_fast_classifier.py
- [ ] T005 시험 먼저: 확률 합 1, C 면 맡길 수 없음, 문턱 경계 — tests/test_fast_classifier.py
- [ ] T006 `FastClassifier` — src/classifier/fast_classifier.py

## Phase 3: User Story 1 — 자료 확인 (P1) 🎯 MVP
- [ ] T007 [US1] 시험 먼저: 등급별 수 · 모자란 수, 사람 등급 우선, 규칙 상향은 내용 판정으로, 임베딩 없는 결과 제외 — tests/test_fast_classifier.py
- [ ] T008 [US1] 자료 확인 도구(결과 DB 는 읽기 전용으로 열기) — tools/fast_head_data.py

## Phase 4: User Story 2 — 학습 · 측정 (P1) 🎯 MVP
- [ ] T009 [US2] 시험 먼저: 자료가 모자라면 거부, 같은 문서는 한쪽에만, 같은 입력이면 같은 결과 — tests/test_fast_classifier.py
- [ ] T010 [US2] 학습 · 온도 맞추기 · 문턱별 표(신뢰구간) — tools/fast_head_train.py
- [ ] T011 [US2] 가장 가까운 이웃과 견주기, 출처별 결과 — tools/fast_head_train.py

## Phase 5: User Story 3 — 그림자 기록 (P1) 🎯 MVP
- [ ] T012 [US3] 시험 먼저: 켬 · 끔의 등급 · 확률 · 검토 상태 같음, 임베딩 실패 · 판정기 없음이면 까닭만 남음, 모르는 모드는 시작 거부 — tests/test_fast_classifier.py
- [ ] T013 [US3] 임베딩 만들기와 저장 나누기 — src/server/cluster.py · tests/test_cluster.py
- [ ] T014 [US3] 분류 뒤 그림자 기록 — src/server/app.py · src/server/schemas.py
- [ ] T015 [US3] 판정기 판별 통계 — src/server/result_store.py · src/server/app.py

## Phase 6: Polish
- [ ] T016 그림자 측정과 2단계 여부 판단(SC-002 ~ SC-004) — doc/경량판정기_그림자평가보고서_YYYYMMDD.md
- [ ] T017 [P] 사용설명서(자료 모으기 · 학습 · 통계 읽기) — doc/경량판정기_사용설명서_YYYYMMDD.md
- [ ] T018 전체 시험 회귀, spec.md 상태 — tests/ · specs/MD-020-fast-cascade-shadow/spec.md
