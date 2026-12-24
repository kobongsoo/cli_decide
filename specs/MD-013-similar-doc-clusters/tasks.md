# Tasks: MD-013 유사 문서 군집 + 대표 확정 등급 전파

- **기준 커밋**: cli_decide `cf12b7a` · **작성일**: 2026-12-22 · **백로그 ID**: MD-013
- **MVP**: Phase 1~5(임베딩 저장 + US1 + US2) — 군집 만들기 · 보기 · 대표 확정 전파. 전파까지 있어야 검토 절감 가치가 생김(SC-001~003 · SC-005).
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저. 경로는 `moai_decide/` 기준.
- **의존**: Phase 2(임베딩 저장) → US1 → US2 → US3.
- **2단계(이번 범위 밖)**: 새로 들어오는 문서를 기존 군집에 자동으로 붙여 등급 제안, HDBSCAN, 이미지 · 동영상 군집, 임베딩 보관 기간.

## Phase 1: Setup
- [x] T001 `CLUSTER` 절(EMBED_ENABLED=false · EMBED_URL · SIM_THRESHOLD · MIN_SIZE · MIN_REPRESENTATIVES · SAMPLE_RATE · MAX_DOCS_PER_BUILD · BLOCK_GRADES) — config/settings.yaml
- [x] T002 [P] 임베딩 서버 · numpy · 군집 방법 · 문턱 후보 · review 함수 호출 방식 조사 → plan Phase 0 기록 — specs/MD-013-similar-doc-clusters/plan.md (임베딩 서버 실측 · 문턱별 실제 순도는 T016 에서)
- [x] T003 [P] 가짜 임베딩 서버 — tests/fake_embed_server.py
- [x] T004 [P] 합성 평가셋 생성기(양식 5종 × 40, 양식 안에 등급이 다른 문서 섞기, 잡다한 100, 가짜 정보) — tests/make_cluster_samples.py · tests/samples/cluster/ (문서 300개를 `cluster_eval.jsonl` 한 파일로, 측정 도구가 파일로 풀어 씀)

## Phase 2: Foundational — 분류 때 임베딩 저장
- [x] T005 시험 먼저: 임베딩 클라이언트(외부 주소 거부 · 서버 꺼짐이면 None · 점검), 저장소(벡터만 · 글 없음) — tests/test_cluster.py
- [x] T006 [P] 임베딩 클라이언트 — src/classifier/text_embedder.py
- [x] T007 [P] `cluster.db` 저장소 — src/server/cluster_store.py
- [x] T008 시험 먼저: EMBED_ENABLED 면 문서 분류 뒤 벡터 1줄, 끄면 0 · 결과 동일, 서버 오류여도 분류 성공(SC-005) — tests/test_cluster.py
- [x] T009 `_classify_document` 판정 뒤 임베딩 저장 — src/server/app.py

## Phase 3: User Story 1 — 군집 만들기 · 보기 (P1) 🎯 MVP
- [x] T010 [US1] 시험 먼저: 대표 중심 군집(순도 · MIN_SIZE · 한 문서 한 군집 · unembedded 수), 대표 후보 3건 — tests/test_cluster.py
- [x] T011 [US1] `build_clusters` · 대표 후보 — src/server/cluster.py
- [x] T012 [US1] `POST /clusters/build` · `GET /clusters` · `GET /clusters/{id}` · 스키마 — src/server/app.py · src/server/schemas.py

## Phase 4: User Story 2 — 대표 확정 → 전파 (P1) 🎯 MVP
- [x] T013 [US2] 시험 먼저: max 규칙, 상향 바로 반영 · 하향 pending_approval · manual_override 보존(conflict) · BLOCK_GRADES 거부 · 대표 수 부족 400 · 이력 · 표본 — tests/test_cluster.py
- [x] T014 [US2] confirm 계산 · 기존 review/approve 내부 함수로 반영(`dry_run` 옵션) — src/server/cluster.py · src/server/app.py
- [x] T015 [P] [US2] 트리아지 사유 `cluster_propagated` · 통계 — src/server/triage.py · tests/test_triage.py

## Phase 5: 측정
- [x] T016 실서버(임베딩 서버 + 9119) 평가셋으로 SC-001 검토 절감 · SC-002 오류 · SC-003 순도 · SC-004 1만 건 시간, 문턱 3가지 비교 — tools/measure_cluster.py · doc/유사문서군집_평가보고서_YYYYMMDD.md (2026-12-22 추가함)

## Phase 6: User Story 3 — 표본 점검 · 되돌리기 (P2)
- [x] T017 [US3] 시험 먼저: revert 가 전파 반영만 되돌림(하향이면 승인 규칙), 이력 — tests/test_cluster.py
- [x] T018 [US3] `POST /clusters/{id}/revert` — src/server/cluster.py · src/server/app.py

## Phase 7: Polish
- [x] T019 [P] 사용설명서(켜는 법 · 군집 읽는 법 · 확정 절차 · 한계: 앞 1,500자 임베딩) — doc/유사문서군집_사용설명서_YYYYMMDD.md
- [x] T020 [P] 규칙 적용 순서 설명서에 군집 전파(검토 경로) 한 줄 — report/규칙적용순서_설명서_20261217.md (2026-12-22 추가함)
- [x] T021 측정 결과로 SIM_THRESHOLD 기본값 갱신(EMBED_ENABLED 전환은 사용자 확인) · 전체 시험 회귀 · spec.md 상태 갱신 — config/settings.yaml · specs/MD-013-similar-doc-clusters/spec.md — **일부** : 전체 시험 회귀 891개 통과 · spec 상태 갱신 끝. SIM_THRESHOLD 는 T016 측정 뒤
