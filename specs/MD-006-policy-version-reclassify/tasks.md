# Tasks: MD-006 정책 버전·재분류·이력

**MVP**: Phase 1~3(US1, 1단계만으로 독립 가치)

## Phase 1: Setup
- [x] T001 엔진 버전 상수·`RECLASSIFY` 설정 — moai_decide/src/__init__.py, moai_decide/config/settings.yaml

## Phase 2: Foundational
- [x] T002 시험 먼저: 구성 요소 하나만 바꿨을 때 그 지문·묶음 지문만 변함(SC-001a), 설정 절 정렬 JSON 지문, 적용된 구성 요소만 결과에 기록, reload 때 다시 계산 — moai_decide/tests/test_policy_version.py
- [x] T002a 구성 요소 등록부 PolicyRegistry(register·snapshot·reload, 묶음 지문) — moai_decide/src/policy/policy_version.py

## Phase 3: User Story 1 — 정책·모델 기록 (P1) 🎯 MVP
- [x] T003 [US1] load_policy 적재 때 cso_policy 등록, TRIAGE 절 등록(MD-003 구현 시) — moai_decide/src/policy/policy_loader.py
- [x] T004 [US1] ProcessingInfo 필드(policy_version·policy_components·policy_loaded_at·models·engine_version) — moai_decide/src/server/schemas.py
- [x] T005 [US1] 모든 분류 경로 결과에 채움(문서·이미지·동영상·CAD), 적용 구성 요소 표시, LoRA 어댑터 지문, `GET /policy/version` — moai_decide/src/server/app.py
- [x] T006 [US1] result_store 컬럼(policy_version·policy_components_json·models_json)·statistics 집계(묶음 지문·구성 요소별) — moai_decide/src/server/result_store.py
- [x] T006a [US1] 다른 스펙 구현 시 등록 한 줄씩: business_grades(MD-005 T003), taxonomy·synonyms(MD-004 T006·T008), label·callback의 policy_version(MD-002 T003·MD-001 T011) — 각 스펙 작업에 메모

## Phase 4: User Story 2 — 재분류 배치 (P2) — 선행: MD-001
- [x] T007 [US2] 시험 먼저: policy_version_not·component_changed·model_changed 조건 선정(SC-001b), 지문 없는 옛 결과, 작업 등록, manual_override 보호 — moai_decide/tests/test_reclassify.py
- [x] T008 [US2] reclassify.py + `POST /reclassify`, `GET /reclassify/preview`, `GET /reclassify/{id}` — moai_decide/src/server/reclassify.py, moai_decide/src/server/app.py

## Phase 5: User Story 3 — 등급 이력 (P3)
- [x] T009 [US3] grade_history 기록(저장 시 직전 결과와 비교, 바뀐 구성 요소 이름) — moai_decide/src/server/result_store.py
- [x] T010 [US3] `GET /statistics/changes` — moai_decide/src/server/app.py

## Phase 6: Polish
- [x] T011 design.md 7장 출력 스키마 갱신 — doc/design.md

## 구현 메모 (2026-12-16)
- 전부 구현 · 시험 끝: tests/test_policy_version.py(17) · tests/test_reclassify.py(16), 전체 260 OK. 사용설명서 `doc/정책버전재분류_사용설명서_20261216.md`.
- T003: cso_policy 는 policy_loader 가 아니라 app.py startup 에서 등록부에 등록 (load_policy 시그니처 유지).
- T006a: business_grades(_load_business_grades) · taxonomy:<이름> · synonyms(_load_taxonomies) 등록, 라벨 · 콜백 policy_version = 묶음 지문, 비동기 접수 멱등 키(policy_hash)에도 묶음 지문.
- 미확인: SC-002 1,000건 규모 (큐 기반 재시작 시험 5건으로만 확인).
