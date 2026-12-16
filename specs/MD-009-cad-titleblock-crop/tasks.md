# Tasks: MD-009 CAD 표제란 크롭

**MVP**: Phase 1~3(US1)

## Phase 1: Setup
- [ ] T001 `CAD.TITLEBLOCK_CROP: false`, `TITLEBLOCK_DPI: 300`, `TITLEBLOCK_MAX_PX: 1600` 설정 — moai_decide/config/settings.yaml
- [ ] T002 [P] 표제란에만 표시가 있는 시험 도면 10건 생성 스크립트 — moai_decide/tests/make_cad_titleblock_samples.py

## Phase 2: Foundational
- [ ] T003 테스트 먼저 작성: 크롭 좌표·잉크 비율·후보 전환 — moai_decide/tests/test_cad_titleblock.py
- [ ] T004 VLM 다중 이미지 입력 지원 확인, 안 되면 이어 붙이기 대체 경로 — moai_decide/src/classifier/vlm_classifier.py

## Phase 3: User Story 1 — 표제란 크롭 (P1) 🎯 MVP
- [ ] T005 [US1] render_titleblock_crop()과 후보 규칙 — moai_decide/src/cad/cad_worker.py
- [ ] T006 [US1] 설정 전달과 결과 경로 연결 — moai_decide/src/cad/cad_extractor.py
- [ ] T007 [US1] combined 판정에 두 번째 이미지와 안내 문구 추가 — moai_decide/src/cad/cad_classifier.py, moai_decide/src/classifier/vlm_prompt.py
- [ ] T008 [US1] 평가: 표제란 10건, 공개 43건, 군사 C 10건을 켜고/끄고 비교 → doc/CAD표제란크롭_평가보고서_202612xx.md

## Phase 4: User Story 2 — 근거 구조화 (P2)
- [ ] T009 [US2] 표제란 필드를 detail에 구조화(VLM 응답 형식 지시) — moai_decide/src/cad/cad_classifier.py

## Phase 5: Polish
- [ ] T010 CAD 사용설명서에 크롭 설정 절 추가 — doc/CAD분류_사용설명서_20261215.md
