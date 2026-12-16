# Implementation Plan: MD-009 CAD 표제란 크롭

- **Spec**: `specs/MD-009-cad-titleblock-crop/spec.md` · **기준 커밋**: `ea75986`

## Summary
- **표제란 글 먼저(US0)**: `collect_dxf_entity_text()`가 글마다 삽입점을 함께 남기고, `extract_dxf_info()` 뒤에서 도면 범위 기준 표제란 후보 영역 안의 글을 `[표제란 영역 글]`로 묶어 앞에 둔다. 그림 추가 없음.
- **워커(`cad_worker.py`)**: `render_dxf()` 뒤에 `render_titleblock_crop()`을 추가한다. `auto`면 후보 영역의 추출 글 수·잉크 비율로 크롭 여부를 정한다. 이 함수는 ezdxf의 렌더 범위를 후보 영역으로 좁혀 고해상도로 다시 그린다.
- **분류기(`cad_classifier.py`)**: `judge_with_vlm_combined()`가 이미지 목록을 받도록 바꾼다.
- **`vlm_classifier`**: 여러 이미지를 넣을 수 있는지 확인하고, 안 되면 보강한다.

## Technical Context
- **Language/Version**: 워커는 `.venv_cad`(ezdxf, matplotlib, pillow), 서버는 Python 3.9
- **Primary Dependencies**: ezdxf drawing add-on, matplotlib, PIL(잉크 비율 계산)
- **Testing**
  - unittest로 합성 도면의 크롭 좌표·잉크 비율·후보 전환을 검증한다.
  - CAD 평가셋으로 정확도를 재측정한다.

## Constitution Check
- [x] 설정 주도: `CAD.TITLEBLOCK_TEXT_FIRST`, `CAD.TITLEBLOCK_CROP`(auto|true|false), `TITLEBLOCK_DPI`, `TITLEBLOCK_MAX_PX`, `TITLEBLOCK_AUTO_MAX_TEXTS`, `TITLEBLOCK_AUTO_MIN_INK`
- [x] logits 확률 유지: 판정 방식은 그대로 두고 입력 이미지만 추가한다.
- [x] CAD_RULES 불변: "표시 문구만으로 정하지 않는다" 규칙을 유지한다.

## Project Structure
```
moai_decide/src/cad/cad_worker.py         # 글 삽입점 기록·표제란 영역 글 묶음(US0), render_titleblock_crop()·auto 판단(US1), result["titleblock_image_path"], --titleblock 인자
moai_decide/src/cad/cad_extractor.py      # build_cad_config에 크롭 설정 전달, 결과 경로 넘김
moai_decide/src/cad/cad_classifier.py     # judge_with_vlm_combined(image_paths=[full, crop])
moai_decide/src/classifier/vlm_classifier.py  # 다중 이미지 메시지 지원 확인·보강
moai_decide/src/classifier/vlm_prompt.py  # 두 번째 이미지 안내 문구
moai_decide/config/settings.yaml          # CAD.TITLEBLOCK_*
moai_decide/tests/test_cad_titleblock.py  # (신규)
moai_decide/tests/make_cad_titleblock_samples.py  # (신규) 분해 글자·그림 도장·도형 도장·대조군·긴 메모 도면 생성
```

## Phase 0: Research
- **결정 1**: 1단계는 규칙 크롭이다. **근거**: 검증셋 없이 학습 모델을 들이면 효과를 측정할 수 없다. **대안**: RF-DETR은 2단계에서 검토한다.
- **결정 2**: 표제란은 전체 이미지를 잘라 확대하지 않고 고해상도로 다시 그린다. **근거**: 잘라서 늘리면 해상도가 그대로라 글씨가 안 보인다.
- **결정 3 (2차)**: 크롭보다 먼저 **표제란 글 먼저 보내기(US0)**. **근거**: DXF 워커는 표제란 글(ATTRIB 포함)을 이미 글로 읽는다. 문제는 글 순서·글자 수 상한(1500자)·위치 정보 없음이므로, 그림 없이 글 정렬만으로 대부분 풀린다. 크롭의 효과도 US0 위에서 재야 순수하게 보인다.
- **결정 4 (2차)**: 크롭 기본값 `auto` = 후보 영역의 추출 글 ≤ 2개이고 잉크 비율 ≥ 0.03이면 크롭. **근거**: 글로 읽히는 도면에 그림을 더 넣으면 지연·토큰만 늘고, 글로 못 읽는 도면(분해·그림·도형)에서만 크롭이 판독 수단이 된다. 문턱은 시험 도면으로 보정.
- **결정 5 (2차)**: 시험 도면은 크롭이 필요한 경우(분해·그림·도형)와 대조군(보통 글자)을 나눠 만든다. 글자 분해는 ezdxf로 글을 선(path)으로 바꿔 넣고, 그림 도장은 IMAGE 엔터티(PNG 참조)로, 도형 도장은 해치·폴리라인으로 그린다.

## Phase 1: Design
- **워커 결과 추가 필드**: `"titleblock_text_count": 6, "titleblock_crop_reason": "no_text_high_ink", "titleblock_image_path": ".../titleblock.png", "titleblock_region": [0.70, 0.75, 1.0, 1.0], "titleblock_ink_ratio": 0.08`
- **판정 글 모양(US0)**
```
[표제란 영역 글]
DWG_NO: C-09 · 작성: ○○설계팀 · 대외비
[도면 글]
벙커 단면 A-A · 철근 D19 @200 · …
```
- **quickstart**
  1. `TITLEBLOCK_CROP: true`로 켠다.
  2. 시험 도면을 분류한다.
  3. `KEEP_WORK_DIR: true`로 크롭 PNG를 직접 확인한다.
  4. `tools/cad_viewer.py`로 근거를 확인한다.

## Complexity Tracking
해당 없음.

## 위험과 대책
- 다중 이미지 입력을 VLM 서버(mlx_vlm)가 지원하지 않을 수 있다. 이 경우 두 이미지를 세로로 이어 붙인 한 장으로 대체한다.
- 도면 범위가 비정상(외곽 쓰레기 엔터티)이면 표제란 영역 글 판정도 빗나감 → US1과 같은 엔터티 밀도 경계 보정을 글 위치 판정에도 쓴다.
- 합성 시험 도면이 실제 도면과 다를 수 있음 → 고객 도면 검증셋이 생기면 재측정(검출 모델 2단계와 함께).
