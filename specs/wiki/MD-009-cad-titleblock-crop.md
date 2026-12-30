---
type: Spec
title: "MD-009 CAD 표제란 먼저 읽기와 확대 그림"
description: 2D 도면(DXF · DWG)의 표제란 글을 판정 글 앞쪽에 두고, 글로 읽을 수 없는 표제란은 고해상도로 다시 그려 VLM 에 두 번째 그림으로 넣음.
resource: ../MD-009-cad-titleblock-crop/spec.md
sources:
- id: s1
  resource: ../MD-009-cad-titleblock-crop/spec.md
  title: MD-009-cad-titleblock-crop spec.md
tags:
- 표제란
- 도각
- CAD
- 도면
- 크롭
- 확대 그림
- title block
- titleblock
- crop
- DXF
- 도장
- 보안 표시
- VLM
---

# 언제 읽나

* 도면 표제란의 '대외비' 표시나 도번 · 부서를 판정에 어떻게 쓰는지 볼 때
* 표제란 확대 그림이 언제 만들어지는지, 왜 건너뛰었는지 볼 때
* CAD 판정이 느려 확대 그림을 끄거나 조절할 때

# 주요 이름

| 이름 | 종류 | 있는 곳 |
|---|---|---|
| `TITLEBLOCK_TEXT_FIRST` · `TITLEBLOCK_CROP` · `TITLEBLOCK_READ` | 설정 (`CAD` 절) | `moai_decide/config/settings.yaml` |
| `TITLEBLOCK_DPI` · `TITLEBLOCK_MAX_PX` · `TITLEBLOCK_AUTO_MAX_TEXTS` · `TITLEBLOCK_AUTO_MIN_INK` | 설정 (크기 · 자동 판단 문턱) | 같은 파일 |
| `candidate_regions` · `group_titleblock_texts` | 표제란 후보 영역, 영역 안 글 묶기 | `moai_decide/src/cad/cad_titleblock.py` |
| `render_titleblock_crop` | 표제란만 고해상도로 다시 그리기 | 같은 파일 |
| `build_llm_text` | 판정 글 조립 | `moai_decide/src/cad/cad_worker.py` |
| `judge_with_vlm_combined` | 그림 여러 장 + 글 판정 | `moai_decide/src/cad/cad_classifier.py` |
| `titleblock_crop_reason` · `titleblock_crop_skipped` | 결과 `processing.cad` 칸. 확대한 이유 · 건너뛴 이유 | 같은 파일 |

# 핵심 결정

* 글을 먼저 쓴다. 표제란 영역 글을 `[표제란 영역 글]` 로 묶어 앞에 두면 글자 수 상한에 잘리지 않고, 그림을 더 그리지 않아 빠르다(기본 켜짐).
* 확대 그림은 기본 `auto`. 영역 안 글이 2개 이하이고 잉크 비율이 0.02 이상일 때만 만든다. 글자를 선으로 분해한 도면이나 그림 도장을 위한 것이다.
* 잉크 문턱은 스펙의 0.03 이 아니라 0.02 이다. 그림으로 넣은 표제란이 0.03 근처에 걸려 낮췄다.
* 미리보기를 잘라 늘리지 않고 그 영역만 다시 그린다. 늘리기만 하면 글씨가 보이지 않는다.
* 후보 순서는 오른쪽 아래 → 왼쪽 아래 → 아래쪽 띠다. 위치를 학습한 검출 모델은 쓰지 않는다.
* 2D 도면과 `combined` 판정에서만 확대 그림을 쓴다. 3D 모델 · 상용 CAD 원본은 대상이 아니다.
* 표제란에서 읽은 기관 · 부서 · 도번 등은 근거 글에만 쓰고 등급을 직접 바꾸지 않는다.

# 문서

* [spec](<../MD-009-cad-titleblock-crop/spec.md>) - 무엇을 왜 만드는지, 요구사항 · 성공 기준
* [plan](<../MD-009-cad-titleblock-crop/plan.md>) - 설계와 결정 근거
* [tasks](<../MD-009-cad-titleblock-crop/tasks.md>) - 작업 목록과 구현 때 달라진 점
* [CAD표제란 사용설명서](<../MD-009-cad-titleblock-crop/CAD표제란_사용설명서_20261216.md>) - 설정과 결과 보는 법
* [CAD표제란크롭 평가보고서](<../MD-009-cad-titleblock-crop/CAD표제란크롭_평가보고서_20261216.md>) - 켬 · 끔 · 자동 비교
* [CAD분류 사용설명서](<../../doc/CAD분류_사용설명서_20261215.md>) - CAD 분류 전체

# 관련 스펙

* [MD-010 CAD 표시 신호](<MD-010-cad-markings.md>) - 같은 판정 글 안의 순서와 글자 몫
* [MD-008 DWG 변환기 고르기](<MD-008-dwg-backend-adapter.md>) - DWG 를 DXF 로 바꾸는 앞 단계
