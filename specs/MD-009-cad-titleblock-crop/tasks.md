# Tasks: MD-009 CAD 표제란 크롭

**MVP**: Phase 1~3b(US0 + US1)

## Phase 1: Setup
- [x] T001 `CAD.TITLEBLOCK_TEXT_FIRST: true`, `TITLEBLOCK_CROP: auto`, `TITLEBLOCK_DPI: 300`, `TITLEBLOCK_MAX_PX: 1600`, `TITLEBLOCK_AUTO_MAX_TEXTS: 2`, `TITLEBLOCK_AUTO_MIN_INK: 0.03` 설정 — moai_decide/config/settings.yaml
  - 2026-12-16 구현: MIN_INK 은 시험 도면으로 **0.02 로 보정**(삽입 그림 표제란이 0.030~0.031), 판독 켜기 `TITLEBLOCK_READ: true` 추가 (US2)
- [x] T002 [P] 시험 도면 생성 스크립트: 글자 분해 4·삽입 그림 도장 4·해치/도형 도장 4·보통 글자 대조군 4·긴 메모 + 표제란 표시 5 — moai_decide/tests/make_cad_titleblock_samples.py

## Phase 2: Foundational
- [x] T003 테스트 먼저 작성: 글 삽입점 기록(TEXT·MTEXT·ATTRIB·ATTDEF), 표제란 영역 글 묶음·순서·잘림 방지, 크롭 좌표·잉크 비율·후보 전환, auto 판단(text_available·no_text_high_ink) — moai_decide/tests/test_cad_titleblock.py
- [x] T004 VLM 다중 이미지 입력 지원 확인, 안 되면 이어 붙이기 대체 경로 — moai_decide/src/classifier/vlm_classifier.py

## Phase 3: User Story 0 — 표제란 글 먼저 (P1) 🎯 MVP
- [x] T004a [US0] collect_dxf_entity_text가 삽입점·출처를 함께 기록, 표제란 영역 글 묶음을 판정 글 앞에(조립 순서·몫은 MD-010 T005와 같은 build_llm_text — 먼저 하는 쪽이 조립 틀을 만든다) — moai_decide/src/cad/cad_worker.py
- [x] T004b [US0] 평가: 긴 메모 + 표제란 표시 5건 켜고/끄고(SC-000), 기존 CAD 평가셋 회귀 — doc/CAD표제란크롭_평가보고서_20261216.md

## Phase 3b: User Story 1 — 표제란 크롭 (P1) 🎯 MVP
- [x] T005 [US1] render_titleblock_crop()과 후보 규칙, auto 판단(영역 글 수·잉크 비율) — moai_decide/src/cad/cad_worker.py
- [x] T006 [US1] 설정 전달과 결과 경로 연결 — moai_decide/src/cad/cad_extractor.py
- [x] T007 [US1] combined 판정에 두 번째 이미지와 안내 문구 추가 — moai_decide/src/cad/cad_classifier.py, moai_decide/src/classifier/vlm_prompt.py
- [x] T008 [US1] 평가(US0 켠 상태에서): 글로 못 읽는 표제란 12건·대조군 4건(SC-001), 공개 43건(SC-002), 군사 C 10건을 크롭 auto·true·false로 비교, 지연(SC-003) → doc/CAD표제란크롭_평가보고서_20261216.md

## Phase 4: User Story 2 — 근거 구조화 (P2)
- [x] T009 [US2] 표제란 필드를 detail에 구조화(VLM 응답 형식 지시) — moai_decide/src/cad/cad_classifier.py

## Phase 5: Polish
- [x] T010 CAD 사용설명서에 크롭 설정 절 추가 — doc/CAD분류_사용설명서_20261215.md (4.6절) + 새 설명서 doc/CAD표제란_사용설명서_20261216.md
