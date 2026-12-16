# Tasks: MD-008 DWG 변환 백엔드 분리

**MVP**: Phase 1~3(US1) + Phase 5(US3 라이선스)

## Phase 1: Setup
- [ ] T001 `CAD.DWG_BACKEND: libredwg`, `CAD.ODA_CONVERTER: ""` 추가 — moai_decide/config/settings.yaml

## Phase 2: Foundational
- [ ] T002 테스트 먼저 작성: 가짜 변환기로 성공·실패·시간 초과·출력 파일 판단 규칙을 시험 — moai_decide/tests/test_dwg_backends.py
- [ ] T003 백엔드 클래스 3종과 get_converter() — moai_decide/src/cad/dwg_backends.py

## Phase 3: User Story 1 — 설정으로 선택 (P1) 🎯 MVP
- [ ] T004 [US1] 워커가 백엔드를 통해 변환하도록 수정하고, 인자 추가 — moai_decide/src/cad/cad_worker.py
- [ ] T005 [US1] build_cad_config에서 설정 전달 — moai_decide/src/cad/cad_extractor.py
- [ ] T006 [US1] none일 때 UNSUPPORTED_FORMAT 안내 — moai_decide/src/server/app.py
- [ ] T007 [US1] /models에 변환기 상태 표시 — moai_decide/src/server/app.py
- [ ] T008 [US1] 회귀 확인: tests/test_cad.py 실행

## Phase 4: User Story 2 — ODA (P2)
- [ ] T009 [US2] OdaConverter(임시 입력·출력 폴더, 버전 인자) 구현 및 실물 변환기로 DWG 3건 검증 — moai_decide/src/cad/dwg_backends.py

## Phase 5: User Story 3 — 라이선스 목록 (P1)
- [ ] T010 [US3] 의존성 라이선스 조사(pip-licenses 포함, 네이티브 도구·모델 가중치), 배포 구성별 포함 표 작성 — moai_decide/THIRD_PARTY_LICENSES.md

## Phase 6: Polish
- [ ] T011 CAD 사용설명서에 백엔드 선택 절 추가 — doc/CAD분류_사용설명서_20261215.md
