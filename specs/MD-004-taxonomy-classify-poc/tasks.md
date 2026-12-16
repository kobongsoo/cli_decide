# Tasks: MD-004 택소노미 자동 분류 PoC — 엠파워 문서분류체계 기준

**MVP**: Phase 1~4(US1·US2·US3) — 정답지 1차 평가 보고서까지
**데이터**: 실제 분류체계·정답지는 `MpowerClassify/resources/`에서 경로로만 읽는다(cli_decide에 복사·커밋 금지)

## Phase 1: Setup
- [x] T001 `TAXONOMY` 설정 섹션(SETS·SYNONYMS_DIR·INDUSTRY·PERMUTATIONS_BY_LEVEL·MIN_PROB·STOP_PROB·SECOND_MIN_PROB·MAX_CHOICES·MODE) — moai_decide/config/settings.yaml
- [x] T002 [P] 업종 예시 JSON 3종(itsec·commerce·public, 가짜 데이터) 픽스처로 복사 — moai_decide/tests/samples/taxonomy/
- [x] T003 [P] 평가 스크립트용 openpyxl 개발 의존 추가(서버 의존 아님) — moai_decide/requirements-dev.txt

## Phase 2: Foundational
- [x] T004 MpowerClassify 로더의 폐지 처리(부모째 폐지 갈래) 확인 → 결정 6 확정 — 메모: doc/택소노미PoC_평가보고서_20261216.md
- [x] T005 시험 먼저: export JSON 검증(node_count 불일치·dc_id 중복·부모 없음·순환), 폐지 노드 제외, 단계 보기 상한(10, NONE 포함), 1차 YAML 계속 로드 — moai_decide/tests/test_taxonomy.py
- [x] T006 taxonomy_loader 구현(트리, 활성 자식, path) — moai_decide/src/policy/taxonomy_loader.py

## Phase 3: User Story 2 — 노드 설명 자동 생성 (P1)
- [x] T007 [US2] 시험 먼저: 경로·별칭·자식 목록 설명, descriptions.yaml 덮어쓰기, 사전 없을 때 경고 — moai_decide/tests/test_taxonomy.py
- [x] T008 [US2] taxonomy_describe 구현(유의어 사전 tails·aliases 읽기 전용) — moai_decide/src/policy/taxonomy_describe.py

## Phase 4: User Story 1 — 단계별 판정 (P1) 🎯 MVP
- [x] T009 [US1] 시험 먼저: 가짜 VLM logprobs로 단계별 정규화·최종 확률 곱·STOP_PROB 멈춤·NONE/MIN_PROB unassigned·second·섞기 평균 — moai_decide/tests/test_taxonomy.py
- [x] T010 [US1] TaxonomyClassifier(단계별 보기 A~J, item_estimator 방식 재사용, 파일명·첫 줄·앞부분 입력) — moai_decide/src/classifier/taxonomy_classifier.py
- [x] T011 [US1] 스키마·app 연결·`GET /taxonomies/{name}`·result_store `taxonomy_json` — moai_decide/src/server/schemas.py, moai_decide/src/server/app.py, moai_decide/src/server/result_store.py
- [x] T012 [US1] `rule_candidates` 옵션·`MODE=fallback` — moai_decide/src/server/app.py

## Phase 5: User Story 3 — 정답지 평가 (P1)
- [x] T013 [US3] 시험 먼저: 작은 가짜 xlsx(10행)로 채점 규칙(정답1·정답2, 중간 노드 경로 적중, 분류대상아님·체계에없음 → unassigned, ref_현행엔진 파싱) — moai_decide/tests/test_taxonomy.py
- [x] T014 [US3] taxonomy_eval.py: 정답지 읽기 → VLM 판정 → 규칙 단독·VLM 단독·규칙+VLM 비교표, dc_id별 혼동표, 지연(이름 없이 dc_id) — moai_decide/tools/taxonomy_eval.py
- [x] T015 [US3] 업종 예시 8종 로드·설명·판정 견고성 시험(SC-006) — moai_decide/tests/test_taxonomy.py
- [x] T016 [US3] 실측 1차(발췌 기준, 8085 단독) → 평가 보고서(SC-001~005, 문턱 STOP_PROB·MIN_PROB 조정 기록) — doc/택소노미PoC_평가보고서_20261216.md

## Phase 6: User Story 4 — C/S/O 동시 (P2)
- [x] T017 [US4] 추출 1회 재사용으로 등급·노드 함께 반환 — moai_decide/src/server/app.py

## Phase 7: Polish
- [ ] T018 (미실시 — 원문 폴더 없음, 보고서 6.2) 원문 폴더 확보 시 `--docs-root` 2차 측정 — doc/택소노미PoC_평가보고서_20261216.md
- [x] T019 2단계 결정 메모(규칙 점수 융합·빔 2·잎 수백 개 임베딩 후보 축소·descriptions.yaml 보강 목록) — doc/택소노미PoC_평가보고서_20261216.md
