# Tasks: MD-023 공공 · 방산 문서유형 기본 팩 (doc_type 판별)

- **기준 커밋**: cli_decide `4f19c00` · **작성일**: 2026-12-21 · **백로그 ID**: MD-023
- **MVP**: Phase 1~3(US1) — 2단 YAML 확장 + 문서유형 팩 + 응답 `doc_type`(reference 표시) + 측정 보고서.
- **선행 조건**: 검증 표본(유형당 10건 이상, T003). 표본 없이 구현은 가능하지만 `production` 전환 · SC-001 은 불가.
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저.
- **의존**: T004~T006(PARENT 확장) → 모든 스토리. US2 · US3 는 US1 뒤.

## Phase 1: Setup
- [ ] T001 `DOC_TYPE` 절(ENABLED=false · TAXONOMY · PERMUTATIONS_BY_LEVEL=[1,1] · MIN_PROB · RELIABILITY=reference · HINT_TO_REVIEW=false · CAD_TYPE_ID), `TAXONOMY.SETS` 예시 주석 — moai_decide/config/settings.yaml
- [ ] T002 [P] 유형 목록 · 묶음 설계(묶음 ≤10, 묶음당 ≤10)와 노드 설명 초안, 결정 기록 — specs/MD-023-doc-type-pack/research.md
- [ ] T003 [P] 검증 표본 수집(유형당 10건+, 공개 문서 우선 · 합성 비율 기록, 경계 쌍 별도) — moai_decide/tests/samples/doc_types/

## Phase 2: Foundational — 2단 YAML
- [ ] T004 시험 먼저: PARENT 있는 YAML(2단 · 없는 부모 · 순환 · 단계당 11개 거부), PARENT 없는 기존 파일 결과 동일 — moai_decide/tests/test_taxonomy.py
- [ ] T005 `load_yaml` PARENT 읽기(`_find_cycle` 재사용), `HINT_ONLY` 머리 칸 — moai_decide/src/policy/taxonomy_loader.py
- [ ] T006 탐지기 · 택소노미 기존 시험 전부 통과 확인(SC-004) — moai_decide/tests/test_detectors.py · test_taxonomy.py

## Phase 3: User Story 1 — 응답에 doc_type (P1) 🎯 MVP
- [ ] T007 [US1] 문서유형 팩 파일(T002 결과) — moai_decide/config/taxonomies/doc_types_public.yaml
- [ ] T008 [US1] 시험 먼저: 가짜 VLM logprobs 로 ok · unassigned(문턱 미만) · skipped(글 부족) · error(VLM 오류에도 등급 성공) · CAD 고정 · reliability 표시(FR-003 · 005 · 006 · 007 · 009) — moai_decide/tests/test_doc_type.py
- [ ] T009 [US1] 시험 먼저: 기능 켬/끔 `label` · `probabilities` · 최종 등급 동일(FR-004, SC-002) — moai_decide/tests/test_doc_type.py
- [ ] T010 [US1] `_run_doc_type(text, file_kind)` — 기존 분류기 사전 사용, 섞기 설정 덮어쓰기 — moai_decide/src/server/app.py
- [ ] T011 [US1] 응답 모델 `doc_type`, 문서 · CAD · 컨테이너 하위 항목 조립 — moai_decide/src/server/schemas.py · app.py
- [ ] T012 [US1] 지문 등록 확인(SETS 자동 등록 아니면 `register_file`)(FR-008) — moai_decide/src/server/app.py · tests/test_policy_version.py
- [ ] T013 [P] [US1] 평가 스크립트(top-1 · 묶음 적중 · 2위 포함 적중 · 혼동표 · 문서당 시간) — moai_decide/tools/eval_doc_type.py
- [ ] T014 [US1] 실서버 측정 → 설명 보강 1회 → 재측정, 보고서(SC-001 · SC-003) — ../doc/문서유형판별_평가보고서_2026MMDD.md

## Phase 4: User Story 2 — 등급 힌트 (P2)
- [ ] T015 [US2] 시험 먼저: 힌트 충돌 시 최종 등급 불변 · `grade_hint` · `hint_conflict`, `HINT_TO_REVIEW=true` 면 검토 사유 — moai_decide/tests/test_doc_type.py
- [ ] T016 [US2] 힌트 · 충돌 표시, rationale 문장 — moai_decide/src/server/app.py
- [ ] T017 [US2] 검토 사유 `doc_type_hint_conflict`(기본 끔) — moai_decide/src/server/triage.py

## Phase 5: User Story 3 — 조회 · 고객 확장 (P3)
- [ ] T018 [US3] 고객 파일로 유형 추가 · 끄기 → reload → 보기 · 지문 변경 시험 — moai_decide/tests/test_doc_type.py
- [ ] T019 [US3] 사용설명서(유형 추가 방법 · reference 의미 · 파트너 안내 문구) — ../doc/문서유형판별_사용설명서_2026MMDD.md

## Phase 6: Polish
- [ ] T020 design.md 응답 필드 표에 doc_type — ../doc/design.md
- [ ] T021 측정 결과를 사용자에게 보여 `RELIABILITY` 전환 결정 받기([NEEDS CLARIFICATION] 1) — specs/MD-023-doc-type-pack/spec.md
- [ ] T022 (2단계 메모) MD-022 GPU 단계 뒤 이미지 예시 유형 통합 — specs/MD-023-doc-type-pack/plan.md
