# Tasks: MD-026 긴 문서 구간 분할 판정 + 최고 등급 집계

- **기준 커밋**: cli_decide `cf12b7a` · **작성일**: 2026-12-22 · **백로그 ID**: MD-026
- **MVP**: Phase 1~3(US1) — 구간 판정 · 결정 구간 · 응답 `document`, 기본 꺼짐. US1 만으로 독립 검증 가능(SC-002 · SC-005, 가짜 LLM 으로 SC-001 모양).
- **표기**: `[P]` 병렬 가능(다른 파일, 선행 없음), `[USn]` 사용자 스토리. 테스트 작업이 구현보다 먼저. 경로는 `moai_decide/` 기준.
- **의존**: Phase 2 → 모든 스토리. US2 는 US1 뒤(기능이 있어야 잼). US3 는 US1 뒤(US2 와 병렬 가능).
- **2단계(이번 범위 밖)**: MD-020 경량 판정기 · 키워드 사전 필터로 의심 구간 먼저, CAD · 동영상 경로 적용.

## Phase 1: Setup
- [X] T001 `DOC_CHUNK` 절(ENABLED=false · CHUNK_CHARS · OVERLAP_BLOCKS · MAX_CHUNKS · MAX_PAGES · EARLY_STOP_ON_C · COMBINE_MIN_P · INCLUDE_EXCERPT) — config/settings.yaml
- [X] T002 [P] 8082 판정 1회 시간(1500 · 600 · 300자), 블록 위치 보존 방법, 지문 등록 방식 조사 → plan Phase 0 에 기록 — specs/MD-026-long-doc-chunk-judge/plan.md
- [X] T003 [P] 합성 평가셋 생성기(심은 위치 앞 · 중간 · 뒤 × C/S × 길이 3종 + 공개 10, 가짜 정보, SOURCES.md) — tests/make_long_doc_samples.py · tests/samples/long_docs/

## Phase 2: Foundational
- [X] T004 시험 먼저: `pick_deciding_chunk` 를 옮겨도 음성 결과 같음(기존 test_audio 통과) — tests/test_audio.py
- [X] T005 `pick_deciding_chunk` → 공용 모듈, 음성은 import 만 변경 — src/classifier/chunk_common.py · src/classifier/audio_classifier.py
- [X] T006 시험 먼저: `extract_text(keep_spans=True)` 가 자르지 않고 블록 위치(start · end · page)를 돌려줌, 기본 호출은 지금과 같음(structured · legacy) — tests/test_doc_chunks.py
- [X] T007 `extract_text(keep_spans=…)` — src/extractor/text_extractor.py

## Phase 3: User Story 1 — 구간 판정 · 최고 등급 (P1) 🎯 MVP
- [X] T008 [US1] 시험 먼저: 구간 만들기 — 블록 경계 · 긴 블록 쪼개기 · 겹침 · legacy 문단 나누기 · MAX_CHUNKS 상한 — tests/test_doc_chunks.py
- [X] T009 [US1] `build_doc_chunks(spans, text, settings)` — src/classifier/text_chunk_judge.py
- [X] T010 [US1] 시험 먼저: 가짜 LLM 으로 뒤쪽 S → 최종 S · 결정 구간 위치, C 조기 종료, 구간 1개면 지금 확률 그대로, LLM 오류면 전체 실패 — tests/test_doc_chunks.py
- [X] T011 [US1] `classify_doc_chunks(chunks, llm_classifier, settings)` (noisy-OR · 결정 구간 · 키워드 순서) — src/classifier/text_chunk_judge.py
- [X] T012 [US1] 시험 먼저: `/classify` 켬 → 응답 `document` 칸 · truncated=false, 끔 → 칸 없음 · 지금과 같음(FR-010), 구간 글이 DB 에 없음(SC-005) — tests/test_doc_chunks.py
- [X] T013 [US1] `_extract_document_text` 켬 분기(자르지 않음 · DOC_CHUNK.MAX_PAGES) · `_classify_document` 구간 판정 분기 · 후속 단계에 결정 구간 글 전달 — src/server/app.py
- [X] T014 [P] [US1] `ClassifyResult.document` — src/server/schemas.py
- [X] T015 [P] [US1] 트리아지 사유 `doc_chunks_truncated` · 순서 — src/server/triage.py · tests/test_triage.py
- [X] T016 [US1] `DOC_CHUNK` 설정 지문 등록 · 시험 — src/server/app.py · tests/test_policy_version.py

## Phase 4: User Story 2 — 구간 크기 · 상한 측정 (P2)
- [X] T017 [US2] 측정 스크립트(크기 목록 → 적중 · 오탐 · 판정 수 · 시간 표, 끔 기준값 비교) — tools/measure_doc_chunks.py
- [x] T018 [US2] 실서버(8082 + 9119) 측정 SC-001 · SC-003 · SC-004, 1,500자 이하 50건 켬 · 끔 비교 SC-002 → 기본값 추천 — doc/긴문서구간판정_평가보고서_YYYYMMDD.md
- [x] T019 [US2] 측정 결과로 `CHUNK_CHARS` · `MAX_CHUNKS` 기본값 갱신(ENABLED 전환은 사용자 확인) — config/settings.yaml

## Phase 5: User Story 3 — 쪽 번호 · 발췌 (P3)
- [X] T020 [US3] 시험 먼저: INCLUDE_EXCERPT=false 면 발췌 없음, true 면 응답에만 200자 · DB 에 없음 — tests/test_doc_chunks.py
- [X] T021 [US3] 발췌 · 쪽 범위 채우기 — src/classifier/text_chunk_judge.py · src/server/app.py

## Phase 6: Polish
- [X] T022 [P] 사용설명서(켜는 법 · 응답 칸 · 시간 · 비동기 권장) — doc/긴문서구간판정_사용설명서_YYYYMMDD.md
- [x] T023 [P] 규칙 적용 순서 설명서에 구간 판정 위치 한 줄 — report/규칙적용순서_설명서_20261217.md
- [X] T024 전체 시험 회귀 · spec.md 상태 갱신 — specs/MD-026-long-doc-chunk-judge/spec.md

## 진행 기록 (2026-12-22)
- T001~T017 · T020~T022 · T024 끝. 시험 892건 OK(건너뜀 42). T006 · T007 의 시험은 `tests/test_full_text_extract.py`(ec0d5b2). T015 · T016 의 시험은 `tests/test_doc_chunks.py` 에 넣음(다른 기능과 같은 파일을 고치지 않으려고). 측정 도구 시험은 `tests/test_measure_doc_chunks.py`.
- **T018 · T019 끝 (2026-12-22)**: 300자 · 상한 200개. SC-004 는 미달(75.6초). 켤지는 사용자 결정.
- **T025 (2026-12-22 추가, 사용자 결정)**: 짧은 문서도 나누기 — `SPLIT_SHORT_DOCS`(기본 true), 글 전체 판정과 함께. 시험 3건 추가, 전체 978건 OK. 측정은 평가 보고서 8장.
- **T026 (2026-12-22 추가, 사용자 결정)**: 확률 문턱 `RAISE_MIN_P` + 기준 판정. 새 자료로 재서 150자 · 0.9998 · 상한 320개. 시험 984건. 측정은 평가 보고서 9장. 긴 문서 오탐 때문에 켜지 않음.
- **T027 (2026-12-22 추가, 사용자 결정)**: 결재란 · 빈 서식 구간 빼기 `SKIP_FORM_CHUNKS`(`form_chunk_filter.py`). 실제 공개 오탐 짧은 6 → 4/141 · 긴 6 → 4/25, 민감 적중 그대로 15/30. 시험 988건. 평가 보고서 10장.
- **T028 (2026-12-22 추가, 사용자 결정)**: 150자 조각 추가 학습 자료 (학습 2,610 · 검증 288). 설명 `doc/긴문서구간판정_학습자료설명서_20261222.md`. 학습 전 검증 201/288.
- [x] **T029 (2026-12-22)**: 추가 학습 실행(286분) → 별도 공개 글 62건으로 문턱 0.99 · 1,200회째 LoRA 를 고르고 시험 자료로 전후 비교. 민감 15 → 30/30, 실제 공개 오탐 짧은 4/141 · 긴 4/25 그대로(SC-006 미달), cso_eval 0.994 → 0.990. 평가 보고서 11장.
- [x] **T030 (2026-12-23)**: 운영 LoRA 교체 — 사용자가 승인했으나 교체 직전 확인에서 짧은 텍스트 민감 글 23/106 을 O 로 놓쳐(기존 0) **중단, 기존 LoRA 유지**. 평가 보고서 11.9.
- [x] **T031 (2026-12-23)**: 짧은 글 학습 자료 (학습 794 · 검증 96). 설명 학습자료 설명서 9장. 학습 전 검증 71/96.
- [x] **T032**: `settings_short.yaml` 로 다시 학습(5 ~ 6시간 어림) → 합격 기준 6가지(짧은 텍스트 159 · 세부기준 41 · 도면 · 음성 포함) 확인 → 교체 결정. → **끝 (2026-12-23): 6가지 중 3가지 미달(실제 긴 공개 2/25 · cso_eval 0.988 · 짧은 민감 놓침 3건) → 교체하지 않음**, `doc/짧은글재학습_평가보고서_20261223.md`.
