# Tasks: MD-008 DWG 변환 백엔드 분리

**MVP**: Phase 1~3(US1) + Phase 5(US3 라이선스)

## Phase 1: Setup
- [x] T001 `CAD.DWG_BACKEND: libredwg`, `CAD.DWG_FALLBACK: none`, `CAD.ODA_CONVERTER: ""`, `CAD.PREVIEW_MIN_PX: 300` 추가 — moai_decide/config/settings.yaml

## Phase 2: Foundational
- [x] T002 테스트 먼저 작성: 가짜 변환기로 성공·실패·시간 초과·출력 파일 판단 규칙을 시험 — moai_decide/tests/test_dwg_backends.py
- [x] T003 백엔드 클래스(libredwg·oda·none, preview 자리)와 get_converter(), DWG_FALLBACK — moai_decide/src/cad/dwg_backends.py

## Phase 3: User Story 1 — 설정으로 선택 (P1) 🎯 MVP
- [x] T004 [US1] 워커가 백엔드를 통해 변환하도록 수정하고, 인자 추가 — moai_decide/src/cad/cad_worker.py
- [x] T005 [US1] build_cad_config에서 설정 전달 — moai_decide/src/cad/cad_extractor.py
- [x] T006 [US1] none일 때 UNSUPPORTED_FORMAT 안내 — moai_decide/src/server/app.py
- [x] T007 [US1] /models에 변환기 상태 표시 — moai_decide/src/server/app.py
- [x] T008 [US1] 회귀 확인: tests/test_cad.py 실행

## Phase 4: User Story 2 — ODA (P2)
- [x] T009 [US2] OdaConverter(임시 입력·출력 폴더, 버전 인자) 구현 및 실물 변환기로 DWG 3건 검증 — moai_decide/src/cad/dwg_backends.py

## Phase 4b: User Story 4 — 내장 미리보기 판정 (P2)
- [x] T012 [US4] 시험 먼저: 공개 DWG 10건 추출(형식·크기), 가장 큰 그림 선택, WMF만 있으면 없음 처리, 깨진 파일(위치값 밖·센티널 불일치·크기 초과) 안전 처리, 미리보기 없는 파일 안내 — moai_decide/tests/test_dwg_preview.py
- [x] T013 [US4] dwg_preview.py(ODA 공개 사양만 보고 구현, BMP DIB → 머리 붙여 PNG, 그림 크기 상한) — moai_decide/src/cad/dwg_preview.py
- [x] T014 [US4] PreviewConverter(kind=image)와 워커의 그림 판정 경로 연결, 근거 문구·dwg_source·preview_px 기록 — moai_decide/src/cad/dwg_backends.py, moai_decide/src/cad/cad_worker.py
- [x] T015 [US4] 저해상도 검토 사유 low_resolution_preview(MD-003 연동) — moai_decide/src/server/triage.py
- [x] T016 [US4] 사전 확인 도구 — moai_decide/tools/dwg_preview_probe.py
- [ ] T017 [US4] 미리보기 있는 정답 도면 세트 마련(확인 필요 항목) 뒤 preview·libredwg 판정 비교, C 놓침률(SC-004) — doc/CAD분류_DWG미리보기_평가_202612xx.md

## Phase 5: User Story 3 — 라이선스 목록 (P1)
- [x] T010 [US3] 의존성 라이선스 조사(pip-licenses 포함, 네이티브 도구·모델 가중치), 배포 구성별 포함 표 작성 — moai_decide/THIRD_PARTY_LICENSES.md

## Phase 6: Polish
- [x] T011 CAD 사용설명서에 백엔드 선택 절 추가(libredwg·oda·preview·none 비교, 미리보기 한계·AutoCAD 미리보기 저장 설정) — doc/CAD분류_사용설명서_20261215.md

## 구현 메모 (2026-12-16)
- 구현: `src/cad/dwg_backends.py`(libredwg · oda · preview · none, get_converter, backend_status), `src/cad/dwg_preview.py`(ODA 공개 사양만 참고), 워커 `--dwg-backend --dwg-fallback --oda-converter` · `error_code`, 서버 `processing.cad` · 근거 문구 · `/models` 의 `cad_dwg_converter` · 트리아지 `low_resolution_preview`, `tools/dwg_preview_probe.py`, `THIRD_PARTY_LICENSES.md`.
- 시험: `tests/test_dwg_preview.py`(9) · `tests/test_dwg_backends.py`(15), 전체 284 통과. 실서버 preview · none · libredwg 검증. 설명서 `doc/DWG백엔드_사용설명서_20261216.md`.
- T009: ODA File Converter 27.11(macOS arm64)을 ~/Applications 에 설치해 검증 — 워커 16/16, 실서버 4건(C08=C, S08=S, H06=S). ODA 가 $LASTSAVEDBY 를 서버 계정으로 · $ACADVER 를 출력판으로 덮어써서 oda 경로는 저장자 버리고 판은 원본 머리에서 읽음.
- T017: 미리보기 있는 정답 도면 세트가 없어 미실시 (정답 도면 6건 모두 미리보기 없음).
- 라이선스 조사에서 찾은 것: 동영상 워커의 `imageio-ffmpeg` 동봉 ffmpeg 가 GPL 빌드(`--enable-gpl`, x264 · x265) — DWG 와 별개로 고객판 GPL 0개(SC-002)를 막는 항목.
