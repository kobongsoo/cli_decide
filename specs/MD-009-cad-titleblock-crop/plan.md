# Implementation Plan: MD-009 CAD 표제란 크롭

- **Spec**: `specs/MD-009-cad-titleblock-crop/spec.md` · **기준 커밋**: `ea75986`

## Summary
- **워커(`cad_worker.py`)**: `render_dxf()` 뒤에 `render_titleblock_crop()`을 추가한다. 이 함수는 ezdxf의 렌더 범위를 후보 영역으로 좁혀 고해상도로 다시 그린다.
- **분류기(`cad_classifier.py`)**: `judge_with_vlm_combined()`가 이미지 목록을 받도록 바꾼다.
- **`vlm_classifier`**: 여러 이미지를 넣을 수 있는지 확인하고, 안 되면 보강한다.

## Technical Context
- **Language/Version**: 워커는 `.venv_cad`(ezdxf, matplotlib, pillow), 서버는 Python 3.9
- **Primary Dependencies**: ezdxf drawing add-on, matplotlib, PIL(잉크 비율 계산)
- **Testing**
  - unittest로 합성 도면의 크롭 좌표·잉크 비율·후보 전환을 검증한다.
  - CAD 평가셋으로 정확도를 재측정한다.

## Constitution Check
- [x] 설정 주도: `CAD.TITLEBLOCK_CROP`, `TITLEBLOCK_DPI`, `TITLEBLOCK_MAX_PX`
- [x] logits 확률 유지: 판정 방식은 그대로 두고 입력 이미지만 추가한다.
- [x] CAD_RULES 불변: "표시 문구만으로 정하지 않는다" 규칙을 유지한다.

## Project Structure
```
moai_decide/src/cad/cad_worker.py         # render_titleblock_crop(), result["titleblock_image_path"], --titleblock 인자
moai_decide/src/cad/cad_extractor.py      # build_cad_config에 크롭 설정 전달, 결과 경로 넘김
moai_decide/src/cad/cad_classifier.py     # judge_with_vlm_combined(image_paths=[full, crop])
moai_decide/src/classifier/vlm_classifier.py  # 다중 이미지 메시지 지원 확인·보강
moai_decide/src/classifier/vlm_prompt.py  # 두 번째 이미지 안내 문구
moai_decide/config/settings.yaml          # CAD.TITLEBLOCK_*
moai_decide/tests/test_cad_titleblock.py  # (신규)
```

## Phase 0: Research
- **결정 1**: 1단계는 규칙 크롭이다. **근거**: 검증셋 없이 학습 모델을 들이면 효과를 측정할 수 없다. **대안**: RF-DETR은 2단계에서 검토한다.
- **결정 2**: 표제란은 전체 이미지를 잘라 확대하지 않고 고해상도로 다시 그린다. **근거**: 잘라서 늘리면 해상도가 그대로라 글씨가 안 보인다.

## Phase 1: Design
- **워커 결과 추가 필드**: `"titleblock_image_path": ".../titleblock.png", "titleblock_region": [0.70, 0.75, 1.0, 1.0], "titleblock_ink_ratio": 0.08`
- **quickstart**
  1. `TITLEBLOCK_CROP: true`로 켠다.
  2. 시험 도면을 분류한다.
  3. `KEEP_WORK_DIR: true`로 크롭 PNG를 직접 확인한다.
  4. `tools/cad_viewer.py`로 근거를 확인한다.

## Complexity Tracking
해당 없음.

## 위험과 대책
- 다중 이미지 입력을 VLM 서버(mlx_vlm)가 지원하지 않을 수 있다. 이 경우 두 이미지를 세로로 이어 붙인 한 장으로 대체한다.
