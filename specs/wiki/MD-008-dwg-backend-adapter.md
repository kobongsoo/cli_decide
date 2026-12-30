---
type: Spec
title: "MD-008 DWG 변환기 고르기와 라이선스 정리"
description: DWG 도면을 읽는 방법(LibreDWG · ODA · 내장 미리보기 · 안 읽음)을 설정으로 골라, 고객 배포판에 GPL 변환기를 넣지 않게 함. 서드파티 라이선스 목록 포함.
resource: ../MD-008-dwg-backend-adapter/spec.md
sources:
- id: s1
  resource: ../MD-008-dwg-backend-adapter/spec.md
  title: MD-008-dwg-backend-adapter spec.md
tags:
- DWG
- DXF
- 도면 변환
- CAD
- LibreDWG
- ODA File Converter
- 미리보기
- GPL
- 라이선스
- third party license
- converter backend
- dwg2dxf
---

# 언제 읽나

* 고객 배포판에서 DWG 를 어떻게 읽을지 정할 때
* DWG 를 넣었더니 `UNSUPPORTED_FORMAT` 이 나올 때
* 결과의 `dwg_source` 나 검토 사유 `low_resolution_preview` 의 뜻을 볼 때
* 배포 묶음의 서드파티 라이선스를 확인할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `DWG_BACKEND` · `DWG_FALLBACK` · `ODA_CONVERTER` · `DWG2DXF` · `PREVIEW_MIN_PX` | 설정 (`CAD` 절) | `moai_decide/config/settings.yaml` |
| `DwgConverter` · `get_converter` · `backend_status` | 변환기 공통 모양 · 고르기 · 상태 | `moai_decide/src/cad/dwg_backends.py` |
| `LibreDwgConverter` · `OdaConverter` · `PreviewConverter` · `NoneConverter` | 백엔드 4종 | 같은 파일 |
| `read_dwg_previews` · `extract_best_preview` | DWG 안의 미리보기 그림 꺼내기 | `moai_decide/src/cad/dwg_preview.py` |
| `process_dwg_backend` | 워커에서 백엔드 부르기 | `moai_decide/src/cad/cad_worker.py` |
| `GET /models` | API. `cad_dwg_converter` 칸에 변환기 상태 | `moai_decide/src/server/app.py` |
| `dwg_source` · `preview_px` | 결과 `processing.cad` 칸 | `moai_decide/src/cad/cad_classifier.py` |
| `dwg_preview_probe.py` | 도구. DWG 에 미리보기가 있는지 확인 | `moai_decide/tools/dwg_preview_probe.py` |
| `THIRD_PARTY_LICENSES.md` | 배포 구성별 라이선스 표 | `moai_decide/THIRD_PARTY_LICENSES.md` |

# 핵심 결정

* 기본은 `libredwg`(개발용). GPLv3 이라 고객 배포판에는 넣지 않고 `oda` · `preview` · `none` 중에서 고른다.
* 변환 성공은 종료 코드가 아니라 출력 파일이 생겼는지로 판단한다. 경고만 있어도 종료 코드가 0이 아닐 수 있다.
* 변환기 경로는 설정값만 쓴다. 요청으로 실행 파일을 지정할 수 없다.
* `preview` 는 저장할 때 화면을 담은 작은 그림만 본다. 짧은 변이 300px 보다 작으면 검토로 보낸다.
* 미리보기가 없거나 WMF 만 있으면 판정하지 않고 DXF 로 내보내 달라고 안내한다. R12 이하 옛 형식도 미리보기를 읽지 않는다.
* 주 백엔드가 실패할 때 미리보기로 대신하는 `DWG_FALLBACK` 은 기본 `none` 이다.
* 미리보기 읽기는 ODA 공개 사양만 보고 만들었다. LibreDWG 소스를 참고하지 않는다(GPL 오염 방지).

# 문서

* [spec](<../MD-008-dwg-backend-adapter/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-008-dwg-backend-adapter/plan.md>) - 설계와 결정 근거
* [tasks](<../MD-008-dwg-backend-adapter/tasks.md>) - 작업 목록과 구현 때 달라진 점
* [DWG백엔드 사용설명서](<../MD-008-dwg-backend-adapter/DWG백엔드_사용설명서_20261216.md>) - 백엔드별 설정과 한계
* [CAD분류 사용설명서](<../../doc/CAD분류_사용설명서_20261215.md>) - CAD 분류 전체

# 관련 스펙

* [MD-009 CAD 표제란](<MD-009-cad-titleblock-crop.md>) - 변환한 도면의 표제란 읽기
* [MD-010 CAD 표시 신호](<MD-010-cad-markings.md>) - 도면 안의 보안 표시 모으기
* [MD-003 트리아지 검토](<MD-003-triage-review.md>) - 저해상도 미리보기의 검토 사유
* [MD-011 압축 · 메일 분류](<MD-011-container-recursive.md>) - GPL 패키지를 뺀 다른 사례
