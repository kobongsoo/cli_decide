# Tasks: MD-021 사용자 정의 문서유형 탐지기 셀프서비스 (1단계 — API)

- 기준 커밋: `9cbfe52` · 입력: `spec.md`, `plan.md`
- 형식: `- [ ] T번호 [P] [US#] 설명 — 파일 경로` (경로는 `moai_decide/` 기준, [P] = 다른 파일이라 병렬 가능). 테스트를 구현보다 먼저 쓰고 실패를 확인한다.
- **MVP 범위**: Phase 1~3 (US1 등록 · 사전 시험) — 운영 분류체계를 건드리지 않고 독립 검증.

## Phase 1 — Setup

- [x] T001 [P] `DETECTORS` 섹션(ENABLED · FILE="config/taxonomies/custom.yaml" · TEST_MIN_PROB · NEGATIVE_MAX_PROB · CONFUSED_MARGIN · APPLY_GRADE=false), [bong][날짜] MD-021 주석 — config/settings.yaml
- [x] T002 [P] 원문 없는 시험 문서 3건(양성 1 · 음성 2) 만들기 — tests/samples/detectors/

## Phase 2 — Foundational

- [x] T003 [P] 시험 먼저: 단층 YAML 에 DEFAULT_GRADE · KEYWORDS 가 있어도 기존처럼 읽힘, 메모리 노드 추가 함수 — tests/test_taxonomy.py
- [x] T004 `load_yaml` 확장 필드 읽기(없으면 무시) · `with_extra_nodes(taxonomy, nodes)` — src/policy/taxonomy_loader.py
- [x] T005 [P] 시험 먼저: detectors · detector_history 표 생성 · 저장 · 조회 — tests/test_detectors.py
- [x] T006 결과 DB 표 추가 — src/server/result_store.py
- [x] T007 [P] 스키마 DetectorCreate · DetectorItem · DetectorTestRequest/Response — src/server/schemas.py

## Phase 3 — US1 등록 · 사전 시험 (P1) 🎯 MVP

- [x] T008 [US1] 시험 먼저: 등록(중복 이름 409, 허용 폴더 밖 거부, 글 부족 거부, 빈 설명 자동 생성), 시험(가짜 VLM 으로 LOW_POSITIVE · NEGATIVE_HIT · CONFUSED · OVER_LIMIT 각 경우) — tests/test_detectors.py
- [x] T009 [US1] `DetectorStore` · 등록 · 설명 자동 생성(taxonomy_describe 재사용 + 키워드) — src/server/detectors.py
- [x] T010 [US1] `build_test_taxonomy()` · `run_detector_test()`(기존 추출기로 글 → TaxonomyClassifier, 운영 객체 무변경) — src/server/detectors.py
- [x] T011 [US1] 라우트 `POST/GET /detectors`, `GET /detectors/{id}`, `POST /detectors/{id}/test` + API 키 검사 — src/server/app.py

## Phase 4 — US2 승인 · 배포 · 끄기 (P1)

- [x] T012 [US2] 시험 먼저: 승인 → 파일 · 다시 읽기 · 버전 변경 · 이력, 경고 있으면 force 없이 409, 9개 초과 409, 손으로 고친 파일이면 409, 다시 읽기 실패 시 이전 유지, 끄기 — tests/test_detectors.py
- [x] T013 [US2] `approve()` · `disable()` (파일 잠금 · 지문 대조 · 원자적 쓰기) — src/server/detectors.py
- [x] T014 [US2] `custom` 을 TAXONOMY.SETS 에 자동 등록(파일 있을 때), 정책 구성 요소 `taxonomy:custom` — src/server/app.py (`_load_taxonomies`)
- [x] T015 [US2] `/policy/reload` 가 택소노미도 다시 읽게 보강(실패 시 이전 유지 · 409) — src/server/app.py
- [x] T016 [US2] 라우트 approve · disable — src/server/app.py

## Phase 5 — US3 판정 반영 (P2)

- [x] T017 [US3] 시험 먼저: APPLY_GRADE false = 표시만, true = max 상향 + `detector_raise`, 하향 없음 — tests/test_detectors.py
- [x] T018 [US3] 분류 응답 합치기(문서 · 텍스트 API 공통 지점) — src/server/app.py
- [x] T019 [US3] N2SF 리포트 · 태그(MD-015) 에 탐지기 이름 열 노출 여부 확인(필요 시 열 추가) — src/server/report_n2sf.py
  - (2026-12-18) 확인 결과 열 추가 안 함 : N2SF 리포트는 등급 · 검토 상태 기준이고 택소노미 칸을 쓰지 않음. 탐지 정보는 결과의 taxonomy_result.detector(DB taxonomy_json)에 저장되므로 2단계 관리 화면에서 필요하면 노출

## Phase 6 — Polish

- [x] T020 [P] 사용설명서(등록 → 시험 → 승인 흐름, 경고 뜻, 9개 한도, 음성 예시 권장) — ../doc/사용자정의탐지기_사용설명서_2026MMDD.md
- [ ] T021 [P] 실서버 e2e: 시험 문서로 3단계 + 분류 + 끄기, 시간 기록(SC-001 · SC-002) — tests/detectors_e2e_test.py
  - **GPU 사용 가능해지면 실행** (2026-12-18 맥북 GPU 가 다른 학습 중이라 VLM 8085 를 띄우지 않음). 같은 흐름은 가짜 VLM 으로 tests/test_detectors.py 에서 검증함
- [x] T022 회귀 `pytest tests/test_taxonomy.py tests/test_text_api.py tests/test_policy_version.py tests/test_reclassify.py`(SC-004) — tests/

## 의존 관계

- T003 → T004 → T010. T005 → T006 → T009. T007 → T011.
- US1 완료 → US2(T012~T016). US3 는 US2 의 파일 반영 이후.
- 2단계(별도): 관리 화면 · 문서중앙화 관리 화면 연동, 10개 이상 2단 묶음, 시험 비동기화.

## 진행 기록

- 2026-12-18 : T001~T020 · T022 구현 (브랜치 `md021-custom-detector`). 가짜 VLM 단위 시험 `tests/test_detectors.py` 28개 + `tests/test_taxonomy.py` 확장 5개.
  전체 `python -m unittest discover -s tests` 668개 통과(건너뜀 42, 구현 전 635개 통과와 같음). `.venv` 에 pytest 가 없어 unittest 로 실행.
- 구현 중 정한 것 :
  - 시험을 한 번도 안 한 탐지기 승인은 409 (force=true 면 허용). 시험 경고가 남아 있어도 force=true 면 승인, 한도 초과는 force 로도 불가.
  - 마지막 탐지기를 끄면 custom.yaml 을 지움 (빈 NODES 는 로더가 거부) → custom 분류체계 · 지문이 빠짐.
  - APPLY_GRADE 상향 시 grade_source = `detector`, 트리아지 규칙 4b' 로 review_reason `detector_raise` (TRIAGE.REVIEW_DETECTOR_RAISE, 기본 켬). 트리아지가 꺼져 있으면 검토 사유는 남지 않음.
  - 텍스트 API(MD-014)는 택소노미 판정을 하지 않아 등급 합치기는 문서 · CAD 분류(_classify_and_save) 한 곳에만 넣음.
- 남은 것 : T021 실서버 e2e (GPU 사용 가능해지면 실행), spec 의 불명확한 점 2건(등급 반영 기본값, 10개 초과 가능성)은 사용자 결정 대기 — 지금 기본은 '표시만' · 9개 한도.
