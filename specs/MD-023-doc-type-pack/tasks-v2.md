# Tasks: MD-023 공공 · 방산 문서유형 기본 팩 (doc_type 판별)

- **기준 커밋**: cli_decide `4f19c00` · **작성일**: 2026-12-21 · **판**: v2(spec-v2.md 기준) · **백로그 ID**: MD-023
- **MVP**: Phase 1~3(US1) — 2단 YAML 확장 + 문서유형 팩 + 응답 `doc_type`(reference 표시) + 측정 보고서.
- **선행 조건**: 검증 표본(유형당 10건 이상, T003). 표본 없이 구현은 가능하지만 `production` 전환 · SC-001 은 불가.
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저.
- **의존**: T004~T006(PARENT 확장) → 모든 스토리. US2 · US3 는 US1 뒤.

## Phase 1: Setup
- [x] T001 `DOC_TYPE` 절(ENABLED=false · TAXONOMY · PERMUTATIONS_BY_LEVEL=[1,1] · MIN_PROB · RELIABILITY=reference · HINT_TO_REVIEW=false · CAD_TYPE_ID), `TAXONOMY.SETS` 예시 주석 — moai_decide/config/settings.yaml — 2026-12-21 구현 (DOC_TYPE 절 + FILE · EXTENSION_FILE · TAXONOMY · STOP_PROB · SECOND_MIN_PROB · MIN_TEXT_CHARS 추가. 팩은 SETS 가 아니라 DOC_TYPE.FILE 로 읽음 → research.md 3절)
- [x] T002 [P] 유형 목록 · 묶음 설계 — 공공 행정 유형 + 시험평가 보고서(2026-12-21 확정, 시방서 등은 2단계), 묶음 ≤10 · 묶음당 ≤10, 노드 설명 초안, 결정 기록 — specs/MD-023-doc-type-pack/research.md — 2026-12-21 research.md (묶음 7 · 유형 27 + 도면 CAD 전용)
- [x] T003 [P] 검증 표본 수집(유형당 10건+, 공개 문서 우선 · 합성 비율 기록, 경계 쌍 별도) — moai_decide/tests/samples/doc_types/ — 2026-12-21 **합성 100%**(오프라인이라 공개 문서 수집 불가, Claude 가 작성): 사용 중 유형 27종 × syn_ 10건 + 경계 쌍 boundary_syn_ 34건 = 304건, 만든 방법 · 가짜 데이터 규칙은 같은 폴더 SOURCES.md. 실제 공공 문서 표본은 아직 없음

## Phase 2: Foundational — 2단 YAML
- [x] T004 시험 먼저: PARENT 있는 YAML(2단 · 없는 부모 · 순환 · 단계당 11개 거부), PARENT 없는 기존 파일 결과 동일 — moai_decide/tests/test_taxonomy.py — 2026-12-21 LoaderParentTest 4건
- [x] T005 `load_yaml` PARENT 읽기(`_find_cycle` 재사용), `HINT_ONLY` 머리 칸 — moai_decide/src/policy/taxonomy_loader.py — 2026-12-21 load_yaml_data 로 분리 + PARENT · ACTIVE · HINT_ONLY · VERSION
- [x] T006 탐지기 · 택소노미 기존 시험 전부 통과 확인(SC-004) — moai_decide/tests/test_detectors.py · test_taxonomy.py — 2026-12-21 test_taxonomy · test_detectors 69건 OK

## Phase 3: User Story 1 — 응답에 doc_type (P1) 🎯 MVP
- [x] T007 [US1] 문서유형 팩 파일(T002 결과) — moai_decide/config/taxonomies/doc_types_public.yaml — 2026-12-21
- [x] T008 [US1] 시험 먼저: 가짜 VLM logprobs 로 ok · unassigned(문턱 미만) · skipped(글 부족) · error(VLM 오류에도 등급 성공) · CAD 고정 · reliability 표시(FR-003 · 005 · 006 · 007 · 009) — moai_decide/tests/test_doc_type.py — 2026-12-21 JudgeTest 9건 (판정 로직은 src/classifier/doc_type.py)
- [x] T009 [US1] 시험 먼저: 기능 켬/끔 `label` · `probabilities` · 최종 등급 동일(FR-004, SC-002) — moai_decide/tests/test_doc_type.py — 2026-12-21 ServerFlowTest.test_on_off_same_grade
- [x] T010 [US1] `_run_doc_type(text, file_kind)` — 기존 분류기 사전 사용, 섞기 설정 덮어쓰기 — moai_decide/src/server/app.py — 2026-12-21 (app 은 한 줄 연결, 로직은 doc_type.run_for_request · load_pack_into)
- [x] T011 [US1] 응답 모델 `doc_type`, 문서 · CAD · 컨테이너 하위 항목 조립 — moai_decide/src/server/schemas.py · app.py — 2026-12-21 (컨테이너는 children[].doc_type, 꺼짐이면 칸 없음)
- [x] T012 [US1] 지문 등록 확인(SETS 자동 등록 아니면 `register_file`)(FR-008) — moai_decide/src/server/app.py · tests/test_policy_version.py — 2026-12-21 SETS 자동 등록을 쓰지 않아 직접 register_files('taxonomy:doc_types_public', [팩, 확장]) + register_settings('doc_type_settings')
- [x] T013 [P] [US1] 평가 스크립트(top-1 · 묶음 적중 · 2위 포함 적중 · 혼동표 · 문서당 시간) — moai_decide/tools/eval_doc_type.py — 2026-12-21 (채점 로직 시험만, 실측은 T014)
- [x] T014 [US1] 실서버 측정 → 설명 보강 1회 → 재측정, 보고서(SC-001 · SC-003) — ../doc/문서유형판별_평가보고서_20261221.md — 2026-12-21 합성 304건(잠정): 묶음 · top-1 90.8% → 보강(팩 draft2) 뒤 94.7%, 둘 다 목표 넘음. 문서당 중앙 2.17초 · p90 3.56초(M5 Pro)로 SC-003 비교 기준 1.2초보다 김. 기안문 회귀(11→8) 남음. RELIABILITY 는 reference 유지(T021 사용자 확인 대기)

## Phase 4: User Story 2 — 등급 힌트 (P2)
- [x] T015 [US2] 시험 먼저: 힌트 충돌 시 최종 등급 불변 · `grade_hint` · `hint_conflict`, `HINT_TO_REVIEW=true` 면 검토 사유 — moai_decide/tests/test_doc_type.py — 2026-12-21 GradeHintTest · ServerFlowTest
- [x] T016 [US2] 힌트 · 충돌 표시, rationale 문장 — moai_decide/src/server/app.py — 2026-12-21 (비교는 최종 등급 기준, doc_type.apply_hint_to_response)
- [x] T017 [US2] 검토 사유 `doc_type_hint_conflict`(기본 끔) — moai_decide/src/server/triage.py — 2026-12-21 (사유 상수 · 위험 순서만 triage.py, 판정은 doc_type.review_with_hint_conflict)

## Phase 5: User Story 3 — 조회 · 고객 확장 (P3)
- [x] T018 [US3] 고객 파일로 유형 추가 · 끄기 → reload → 보기 · 지문 변경 시험 — moai_decide/tests/test_doc_type.py — 2026-12-21 ExtensionTest · ServerFlowTest reload 2건
- [x] T019 [US3] 사용설명서(유형 추가 방법 · reference 의미 · 파트너 안내 문구) — ../doc/문서유형판별_사용설명서_2026MMDD.md — 2026-12-21 doc/문서유형판별_사용설명서_20261221.md (실제 모델 단계는 미검증 표시)

## Phase 6: Polish
- [x] T020 design.md 응답 필드 표에 doc_type — ../doc/design.md — 2026-12-21
- [ ] T021 측정 결과가 상위 묶음 적중 90% · 유형 top-1 80% 를 모두 넘으면 사용자 확인 후 `RELIABILITY: production`, 못 넘으면 `reference` 유지 · 설명 보강 계획 기록 — moai_decide/config/settings.yaml · specs/MD-023-doc-type-pack/spec-v2.md — T014 합성 표본 측정은 목표를 넘었으나(잠정) 합성뿐이라 RELIABILITY: reference 유지 중 — 전환은 사용자 확인 필요(실제 문서 표본 측정 뒤 권장)
- [ ] T022 (2단계 메모) MD-022 GPU 단계 뒤 이미지 예시 유형 통합 — specs/MD-023-doc-type-pack/plan.md — 2단계
