#----------------------------------------------------------------------
# CAD 표제란 처리 — 표제란 영역 글 묶기(US0) · 표제란 고해상도 크롭(US1) (specs/MD-009)
# - 설치 : 계산 함수는 표준 라이브러리만 씀 (서버 파이썬 3.9 단위 시험에서도 부를 수 있음)
#          그림 함수(measure_ink_ratio · save_region_png · render_titleblock_crop)는 .venv_cad 의 matplotlib · pillow 필요
# - 실행 : 워커(cad_worker.py)가 단독 모듈로 불러 씀 => from cad_titleblock import group_titleblock_texts, render_titleblock_crop
# - 출처 : specs/MD-009-cad-titleblock-crop/spec.md · plan.md
#          ezdxf bbox https://ezdxf.readthedocs.io/en/stable/bbox.html
# - 주의 : 워커는 '-I'(격리)로 돌아 'src.cad' 패키지를 부르지 못한다 → 이 파일은 같은 폴더 단독 모듈로 쓴다.
#          서버 쪽 시험은 'src.cad.cad_titleblock' 으로 불러도 된다 (무거운 패키지는 함수 안에서만 import).
#----------------------------------------------------------------------
# 좌표 약속:
#   - 도면 좌표 : DXF 단위(mm 등), y 가 위로 커짐
#   - 비율(ratio) : 도면 범위를 0~1 로 본 값 (x0, y0, x1, y1), y 가 위로 커짐 (y0=0 이 도면 맨 아래)
#   - 결과에 남기는 region 은 '그림 기준' 비율 [x0, y0, x1, y1], y 가 아래로 커짐 (plan: 우하단 = [0.70, 0.75, 1.0, 1.0])
#
# 표제란 후보 (FR-002, 순서대로):
#   1) 오른쪽 아래 30% × 25%   (KS/ISO 관례, 국내 도면 대부분)
#   2) 왼쪽 아래 30% × 25%
#   3) 아래쪽 20% 띠 (가로 전체)
# 블록 보정: 후보 영역과 겹치는 블록 넣기(INSERT) 상자가 있으면 그 상자까지 영역을 넓힌다.
#   => A3(420mm) 도면의 KS 표제란은 180mm(가로 43%)라 우하단 30% 에 다 들어가지 않는다.
#      표제란은 거의 늘 블록으로 넣으므로, 겹치는 블록 상자를 합치면 표제란 전체가 영역에 들어온다.
#----------------------------------------------------------------------
#
# 호출 예시
# from cad_titleblock import robust_extents, group_titleblock_texts
# extents = robust_extents(boxes=[(0, 0, 841, 594), (600, 10, 831, 80)])
# titleblock_texts, region = group_titleblock_texts(positions=[{'text': '대외비', 'x': 700, 'y': 30, 'source': 'ATTRIB'}], extents=extents)
# => titleblock_texts = ['대외비'], region['name'] = 'bottom_right'
#----------------------------------------------------------------------

import io
import os
import time

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
# 표제란 후보 (이름, 한국어 이름, 비율 (x0, y0, x1, y1) — y 가 위로 커짐)
TITLEBLOCK_CANDIDATES:list = [
    ("bottom_right", "오른쪽 아래", (0.70, 0.00, 1.00, 0.25)),
    ("bottom_left", "왼쪽 아래", (0.00, 0.00, 0.30, 0.25)),
    ("bottom_band", "아래쪽 띠", (0.00, 0.00, 1.00, 0.20)),
]
CROP_MODES:tuple = ("auto", "true", "false")   # TITLEBLOCK_CROP 값 (auto=조건이 맞을 때만, true=늘, false=끔)
CROP_PNG_NAME:str = "titleblock.png"           # 크롭 그림 파일 이름 (작업 폴더 안)
PREVIEW_CANVAS_INCH:float = 10.0               # 미리보기 그림 한 변 (인치) — cad_worker.render_dxf 의 figsize(10, 10) 과 같게
INK_PROBE_LONG_PX:int = 400                    # 잉크 비율을 잴 때 그리는 작은 그림의 긴 변 (픽셀) => 빠르게 재려고 작게
INK_DARK_LEVEL:int = 160                       # 회색조 밝기가 이 값보다 어두우면 '잉크'(선 · 글자 · 칠)로 셈 (0=검정, 255=흰색)
MIN_CROP_LONG_PX:int = 256                     # 크롭 그림 긴 변 최소 (도면이 아주 작아도 이만큼은 그림)
ROBUST_MIN_ENTITIES:int = 20                   # 엔터티가 이 수 이상일 때만 '외곽 쓰레기 엔터티' 를 걸러 냄 (적으면 전체 범위)
ROBUST_LOW_PERCENT:float = 0.05                # 엔터티 중심 분포의 아래 5% 지점
ROBUST_HIGH_PERCENT:float = 0.95               # 엔터티 중심 분포의 위 95% 지점
ROBUST_MARGIN_RATIO:float = 0.5                # 5~95% 범위 폭의 50% 만큼 바깥까지는 정상으로 봄
MAX_BLOCK_AREA_RATIO:float = 0.5               # 후보 영역을 넓힐 때 쓰는 블록 상자의 최대 넓이 (도면 범위의 50%) => 도면 전체를 감싼 블록은 안 씀
#######################################################################################################


#------------------------------------------------------------------
# TITLEBLOCK_CROP 설정값을 'auto' | 'true' | 'false' 로 맞춘다.
# => YAML 에서 true / false 는 bool 로 읽히고, 'Auto' 처럼 대소문자가 섞일 수 있다.
# -in : value = 'auto' 또는 True 또는 'false'
# -out: mode:str = 'auto' | 'true' | 'false' (모르는 값이면 'auto')
#------------------------------------------------------------------
def normalize_crop_mode(value) -> str:
    # 1) bool 이면 그대로 글로
    if value is True:
        return "true"
    if value is False:
        return "false"

    # 2) 글이면 소문자로
    mode = str(value).strip().lower()
    if mode in ("on", "yes", "1"):
        mode = "true"
    if mode in ("off", "no", "0"):
        mode = "false"

    # 3) 모르는 값이면 기본값 auto
    if mode not in CROP_MODES:
        print(f"[info]normalize_crop_mode=>모르는 값 '{value}' → auto")
        mode = "auto"
    return mode


#------------------------------------------------------------------
# 정렬된 숫자 목록에서 비율 지점의 값을 고른다. (간단한 백분위수)
# -in : sorted_values:list = [1.0, 2.0, 3.0, ...] (작은 순으로 정렬된 목록, 1개 이상)
# -in : percent:float = 0.05 (5% 지점)
# -out: value:float = 그 지점의 값
#------------------------------------------------------------------
def percentile_value(sorted_values:list, percent:float) -> float:
    assert sorted_values, f'sorted_values is empty'
    last_index = len(sorted_values) - 1
    index = int(round(last_index * percent))
    if index < 0:
        index = 0
    if index > last_index:
        index = last_index
    return sorted_values[index]


#------------------------------------------------------------------
# 엔터티 상자들로 도면 범위를 잡는다. => 멀리 떨어진 쓰레기 엔터티는 뺀다 (Edge Case: 비정상적으로 큰 extents)
# => 방법 : 엔터티 '중심' 의 5~95% 범위를 구하고 그 폭의 50% 만큼 넓힌 '정상 구역' 을 만든 뒤,
#          정상 구역과 겹치는 엔터티 상자만 합친다.
#          (도면틀처럼 큰 엔터티는 중심이 가운데라 남고, 원점에서 수 km 떨어진 점 하나는 빠진다)
# -in : boxes:list = [(x0, y0, x1, y1), ...] 엔터티마다의 도면 좌표 상자
# -out: extents:tuple = (x0, y0, x1, y1) (상자가 없으면 None)
#------------------------------------------------------------------
def robust_extents(boxes:list):
    # 1) 쓸 수 있는 상자만 (크기가 음수인 상자는 뺌)
    valid_boxes:list = []
    for box in boxes:
        x0, y0, x1, y1 = box
        if x1 < x0 or y1 < y0:
            continue
        valid_boxes.append((float(x0), float(y0), float(x1), float(y1)))

    if not valid_boxes:
        return None

    # 2) 엔터티가 적으면 전체 범위 그대로 (걸러 낼 통계가 안 됨)
    kept_boxes = valid_boxes
    if len(valid_boxes) >= ROBUST_MIN_ENTITIES:
        # 3) 중심 좌표 분포의 5~95% 범위 → 폭의 50% 만큼 넓힌 정상 구역
        center_xs:list = []
        center_ys:list = []
        for x0, y0, x1, y1 in valid_boxes:
            center_xs.append((x0 + x1) / 2.0)
            center_ys.append((y0 + y1) / 2.0)
        center_xs.sort()
        center_ys.sort()

        low_x = percentile_value(sorted_values=center_xs, percent=ROBUST_LOW_PERCENT)
        high_x = percentile_value(sorted_values=center_xs, percent=ROBUST_HIGH_PERCENT)
        low_y = percentile_value(sorted_values=center_ys, percent=ROBUST_LOW_PERCENT)
        high_y = percentile_value(sorted_values=center_ys, percent=ROBUST_HIGH_PERCENT)

        margin_x = (high_x - low_x) * ROBUST_MARGIN_RATIO
        margin_y = (high_y - low_y) * ROBUST_MARGIN_RATIO
        normal_x0 = low_x - margin_x
        normal_x1 = high_x + margin_x
        normal_y0 = low_y - margin_y
        normal_y1 = high_y + margin_y

        # 4) 정상 구역과 겹치는(닿는) 상자만 남김
        #    => 중심만 보면 내용이 한 줄 띠에 몰린 도면에서 구역이 얇아져 도면틀까지 빠진다 (단위 시험에서 확인).
        #       겹침으로 보면 도면틀처럼 큰 엔터티는 남고, 멀리 떨어진 점 · 작은 엔터티만 빠진다.
        kept_boxes = []
        for x0, y0, x1, y1 in valid_boxes:
            touches_x = x0 <= normal_x1 and x1 >= normal_x0
            touches_y = y0 <= normal_y1 and y1 >= normal_y0
            if touches_x and touches_y:
                kept_boxes.append((x0, y0, x1, y1))

        # 모두 빠지는 일은 없어야 하지만, 혹시 그러면 전체 범위
        if not kept_boxes:
            kept_boxes = valid_boxes

    # 5) 남은 상자들을 합친 범위
    extent_x0 = min(box[0] for box in kept_boxes)   # 남은 상자들의 가장 왼쪽
    extent_y0 = min(box[1] for box in kept_boxes)   # 가장 아래
    extent_x1 = max(box[2] for box in kept_boxes)   # 가장 오른쪽
    extent_y1 = max(box[3] for box in kept_boxes)   # 가장 위

    # 폭이나 높이가 0 이면(선 하나뿐) 쓸 수 없음
    if extent_x1 - extent_x0 <= 0 or extent_y1 - extent_y0 <= 0:
        return None
    return (extent_x0, extent_y0, extent_x1, extent_y1)


#------------------------------------------------------------------
# 두 상자가 겹치는지 확인한다. (넓이가 있는 겹침만, 변만 닿으면 아님)
# -in : box_a · box_b = (x0, y0, x1, y1)
# -out: is_overlap:bool
#------------------------------------------------------------------
def boxes_overlap(box_a:tuple, box_b:tuple) -> bool:
    overlap_width = min(box_a[2], box_b[2]) - max(box_a[0], box_b[0])
    overlap_height = min(box_a[3], box_b[3]) - max(box_a[1], box_b[1])
    return overlap_width > 0 and overlap_height > 0


#------------------------------------------------------------------
# 후보 영역을 겹치는 블록 상자까지 넓힌다. (블록 보정 — 맨 위 주석 참고)
# -in : box:tuple = 후보 영역 (도면 좌표)
# -in : block_boxes:list = [(x0, y0, x1, y1), ...] 블록 넣기 상자들 (없으면 [])
# -in : extents:tuple = 도면 범위 (넓힌 영역도 이 범위 밖으로는 나가지 않음)
# -out: expanded_box:tuple = 넓힌 영역
#------------------------------------------------------------------
def expand_box_with_blocks(box:tuple, block_boxes:list, extents:tuple) -> tuple:
    extent_area = (extents[2] - extents[0]) * (extents[3] - extents[1])
    expanded_x0, expanded_y0, expanded_x1, expanded_y1 = box

    for block_box in block_boxes:
        # 1) 도면 전체를 감싸는 큰 블록(도면틀 블록 등)은 쓰지 않음
        block_area = (block_box[2] - block_box[0]) * (block_box[3] - block_box[1])
        if extent_area > 0 and block_area > extent_area * MAX_BLOCK_AREA_RATIO:
            continue
        # 2) 원래 후보 영역과 겹치는 블록만 합침 (넓힌 영역끼리 꼬리를 물고 커지지 않게 원래 영역 기준)
        if not boxes_overlap(box_a=box, box_b=block_box):
            continue
        expanded_x0 = min(expanded_x0, block_box[0])
        expanded_y0 = min(expanded_y0, block_box[1])
        expanded_x1 = max(expanded_x1, block_box[2])
        expanded_y1 = max(expanded_y1, block_box[3])

    # 3) 도면 범위 안으로 자르기
    expanded_x0 = max(expanded_x0, extents[0])
    expanded_y0 = max(expanded_y0, extents[1])
    expanded_x1 = min(expanded_x1, extents[2])
    expanded_y1 = min(expanded_y1, extents[3])
    return (expanded_x0, expanded_y0, expanded_x1, expanded_y1)


#------------------------------------------------------------------
# 도면 범위로 표제란 후보 영역 목록을 만든다. (FR-002 순서)
# -in : extents:tuple = (x0, y0, x1, y1) 도면 좌표 범위
# -option : block_boxes:list = 블록 넣기 상자들 (default=None → 블록 보정 안 함)
# -out: candidates:list = [{'rank':1, 'name':'bottom_right', 'name_ko':'오른쪽 아래',
#                           'ratio':(0.7, 0.0, 1.0, 0.25), 'box':(도면 좌표 x0, y0, x1, y1)}, ...]
#        => 블록 보정으로 넓어졌으면 ratio · box 모두 넓힌 값
#------------------------------------------------------------------
def candidate_regions(extents:tuple, block_boxes:list=None) -> list:
    assert extents, f'extents is empty'
    extent_x0, extent_y0, extent_x1, extent_y1 = extents
    width = extent_x1 - extent_x0
    height = extent_y1 - extent_y0
    if block_boxes is None:
        block_boxes = []

    candidates:list = []
    rank = 0
    for name, name_ko, ratio in TITLEBLOCK_CANDIDATES:
        rank += 1
        ratio_x0, ratio_y0, ratio_x1, ratio_y1 = ratio
        # 1) 비율 → 도면 좌표
        box = (
            extent_x0 + width * ratio_x0,
            extent_y0 + height * ratio_y0,
            extent_x0 + width * ratio_x1,
            extent_y0 + height * ratio_y1,
        )
        # 2) [블록 보정] 겹치는 블록 상자까지 넓힘 → 비율도 다시 계산
        if block_boxes:
            box = expand_box_with_blocks(box=box, block_boxes=block_boxes, extents=extents)
            ratio = (
                (box[0] - extent_x0) / width,
                (box[1] - extent_y0) / height,
                (box[2] - extent_x0) / width,
                (box[3] - extent_y0) / height,
            )
        candidates.append({"rank": rank, "name": name, "name_ko": name_ko, "ratio": ratio, "box": box})
    return candidates


#------------------------------------------------------------------
# 도면 비율(y 위로)을 그림 기준 비율(y 아래로)로 바꾼다. => 결과 JSON 의 titleblock_region 형식
# -in : ratio:tuple = (0.70, 0.00, 1.00, 0.25)
# -out: region:list = [0.70, 0.75, 1.00, 1.00]
#------------------------------------------------------------------
def ratio_to_image_region(ratio:tuple) -> list:
    ratio_x0, ratio_y0, ratio_x1, ratio_y1 = ratio
    image_y0 = 1.0 - ratio_y1   # 도면 위쪽 경계 → 그림에서는 위쪽(작은 y)
    image_y1 = 1.0 - ratio_y0
    return [round(ratio_x0, 4), round(image_y0, 4), round(ratio_x1, 4), round(image_y1, 4)]


#------------------------------------------------------------------
# 점이 상자 안에 있는지 확인한다. (경계 포함)
# -in : x · y = 점 좌표, box:tuple = (x0, y0, x1, y1)
# -out: is_inside:bool
#------------------------------------------------------------------
def point_in_box(x:float, y:float, box:tuple) -> bool:
    box_x0, box_y0, box_x1, box_y1 = box
    is_inside_x = box_x0 <= x <= box_x1
    is_inside_y = box_y0 <= y <= box_y1
    return is_inside_x and is_inside_y


#------------------------------------------------------------------
# 위치 있는 글 중 상자 안에 있는 글(중복 없이, 위→아래 · 왼쪽→오른쪽 순서)을 고른다.
# -in : positions:list = [{'text':'대외비', 'x':700.0, 'y':30.0, 'source':'ATTRIB'}, ...]
# -in : box:tuple = (x0, y0, x1, y1) 도면 좌표
# -out: texts_in_box:list = ['도면번호: C-09', '대외비', ...]
#------------------------------------------------------------------
def texts_in_box(positions:list, box:tuple) -> list:
    # 1) 상자 안 글만
    inside_items:list = []
    for item in positions:
        if point_in_box(x=item["x"], y=item["y"], box=box):
            inside_items.append(item)

    # 2) 사람이 읽는 순서 : 위(y 큰 쪽) → 아래, 같은 줄이면 왼쪽 → 오른쪽
    sorted_items = sorted(inside_items, key=lambda item: (-item["y"], item["x"]))

    # 3) 같은 글은 한 번만
    unique_texts:list = []
    seen:set = set()
    for item in sorted_items:
        text = item["text"]
        if text in seen:
            continue
        seen.add(text)
        unique_texts.append(text)
    return unique_texts


#------------------------------------------------------------------
# 표제란 후보 영역 안의 글을 묶는다. (US0, FR-000)
# => 후보 순서대로 보고, 글이 하나라도 있는 첫 후보를 표제란 영역으로 본다.
# -in : positions:list = 위치 있는 글 목록 (texts_in_box 참고)
# -in : extents:tuple = 도면 범위 (None 이면 묶지 않음)
# -option : block_boxes:list = 블록 넣기 상자들 (default=None → 블록 보정 안 함)
# -out: titleblock_texts:list = 표제란 영역 글 (없으면 [])
# -out: region:dict = 고른 후보 (candidate_regions 의 한 항목, 없으면 None)
#------------------------------------------------------------------
def group_titleblock_texts(positions:list, extents, block_boxes:list=None):
    if not positions or not extents:
        return [], None

    for candidate in candidate_regions(extents=extents, block_boxes=block_boxes):
        found_texts = texts_in_box(positions=positions, box=candidate["box"])
        if found_texts:
            return found_texts, candidate

    return [], None   # 후보 영역 어디에도 글이 없음 → 묶음 없이 예전처럼 (US0 수용 4)


#------------------------------------------------------------------
# 크롭 그림의 픽셀 크기를 정한다.
# => 미리보기는 도면 전체를 10인치 × RENDER_DPI 로 그린다. 크롭은 같은 축척을 TITLEBLOCK_DPI 로 키운 크기로 그린다.
#    (예: A1 841mm 도면 · 300dpi → 1mm 당 3.57px, 우하단 30%×25% 영역 → 900×637px)
#    긴 변이 TITLEBLOCK_MAX_PX 를 넘으면 줄이고, MIN_CROP_LONG_PX 보다 작으면 키운다.
# -in : extents:tuple = 도면 범위, box:tuple = 크롭 영역 (도면 좌표)
# -in : dpi:int = 300 (TITLEBLOCK_DPI), max_px:int = 1600 (TITLEBLOCK_MAX_PX)
# -out: width_px:int, height_px:int
#------------------------------------------------------------------
def crop_pixel_size(extents:tuple, box:tuple, dpi:int, max_px:int):
    assert dpi > 0, f'dpi is wrong'
    assert max_px > 0, f'max_px is wrong'

    # 1) 미리보기와 같은 방식의 축척 (도면의 긴 변이 10인치 캔버스에 꽉 참)
    extent_width = extents[2] - extents[0]
    extent_height = extents[3] - extents[1]
    longest_extent = max(extent_width, extent_height)
    pixels_per_unit = PREVIEW_CANVAS_INCH * dpi / longest_extent

    # 2) 영역 크기 × 축척
    box_width = box[2] - box[0]
    box_height = box[3] - box[1]
    width_px = box_width * pixels_per_unit
    height_px = box_height * pixels_per_unit

    # 3) 긴 변 상한 · 하한
    long_side = max(width_px, height_px)
    scale = 1.0
    if long_side > max_px:
        scale = max_px / long_side
    elif long_side < MIN_CROP_LONG_PX:
        scale = MIN_CROP_LONG_PX / long_side
    width_px = max(1, int(round(width_px * scale)))
    height_px = max(1, int(round(height_px * scale)))
    return width_px, height_px


#------------------------------------------------------------------
# 잉크 비율로 크롭할 후보를 고른다. (FR-002 · US1 수용 2)
# => 순서대로 보고 잉크 비율이 min_ink 이상인 첫 후보. 하나도 없으면 잉크가 가장 많은 후보와 is_enough=False.
# -in : candidates:list = [{'rank', 'name', ..., 'ink_ratio':0.08}, ...] (잉크 비율을 잰 후보들, 1개 이상)
# -in : min_ink:float = 0.02 (TITLEBLOCK_AUTO_MIN_INK)
# -out: chosen:dict = 고른 후보
# -out: is_enough:bool = True 면 잉크 기준을 넘음
#------------------------------------------------------------------
def choose_candidate_by_ink(candidates:list, min_ink:float):
    assert candidates, f'candidates is empty'

    # 1) 기준을 넘는 첫 후보
    for candidate in candidates:
        if candidate["ink_ratio"] >= min_ink:
            return candidate, True

    # 2) 없으면 잉크가 가장 많은 후보 (true 모드에서만 씀)
    best_candidate = candidates[0]
    for candidate in candidates[1:]:
        if candidate["ink_ratio"] > best_candidate["ink_ratio"]:
            best_candidate = candidate
    return best_candidate, False


#######################################################################################################
# 그림 함수 (.venv_cad 의 matplotlib · pillow 필요)
#######################################################################################################

#------------------------------------------------------------------
# 이미 그려 둔 그림(figure)의 보이는 범위를 상자로 바꾼다. => 도면을 다시 그리지 않고 보는 곳 · 크기만 바꿈
# -in : figure · axes = matplotlib (도면 전체가 그려져 있음)
# -in : box:tuple = 보일 영역 (도면 좌표)
# -in : width_px · height_px = 저장할 그림 크기
#------------------------------------------------------------------
def set_view_box(figure, axes, box:tuple, width_px:int, height_px:int):
    pixel_per_inch = 100   # savefig dpi 를 100 으로 두고 인치 크기로 픽셀 수를 맞춤
    figure.set_size_inches(width_px / pixel_per_inch, height_px / pixel_per_inch)
    axes.set_position([0, 0, 1, 1])   # 여백 없이 그림 전체를 축으로
    axes.set_autoscale_on(False)      # 자동 범위 조정 끔 (아래 범위를 그대로 씀)
    axes.set_aspect("auto")           # 그림 크기를 영역 비율에 맞췄으므로 '같은 비율' 보정이 필요 없음
    axes.set_xlim(box[0], box[2])
    axes.set_ylim(box[1], box[3])


#------------------------------------------------------------------
# 영역의 잉크 비율(어두운 픽셀 비율)을 잰다. => 작은 그림(긴 변 400px)으로 빠르게
# -in : figure · axes = 도면 전체가 그려진 matplotlib
# -in : box:tuple = 영역 (도면 좌표)
# -out: ink_ratio:float = 0~1 (0.03 이면 3% 가 선 · 글자 · 칠)
#------------------------------------------------------------------
def measure_ink_ratio(figure, axes, box:tuple) -> float:
    from PIL import Image   # pip install pillow (.venv_cad)

    # 1) 작은 그림 크기 (영역 비율 유지)
    box_width = box[2] - box[0]
    box_height = box[3] - box[1]
    if box_width <= 0 or box_height <= 0:
        return 0.0
    if box_width >= box_height:
        width_px = INK_PROBE_LONG_PX
        height_px = max(1, int(round(INK_PROBE_LONG_PX * box_height / box_width)))
    else:
        height_px = INK_PROBE_LONG_PX
        width_px = max(1, int(round(INK_PROBE_LONG_PX * box_width / box_height)))

    # 2) 메모리에 PNG 로 그림
    set_view_box(figure=figure, axes=axes, box=box, width_px=width_px, height_px=height_px)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=100, facecolor="white")
    buffer.seek(0)

    # 3) 회색조 히스토그램으로 어두운 픽셀 수 세기
    with Image.open(buffer) as image:
        gray_image = image.convert("L")
        histogram = gray_image.histogram()   # 밝기 0~255 마다 픽셀 수
    dark_pixels = sum(histogram[:INK_DARK_LEVEL])
    total_pixels = sum(histogram)
    if total_pixels == 0:
        return 0.0
    return dark_pixels / total_pixels


#------------------------------------------------------------------
# 영역을 고해상도 PNG 로 저장한다. (도면을 다시 그린 것과 같음 — 벡터라 확대해도 선명)
# -in : figure · axes = 도면 전체가 그려진 matplotlib
# -in : box:tuple = 영역 (도면 좌표), png_path:str = 저장 경로
# -in : width_px · height_px = 그림 크기
#------------------------------------------------------------------
def save_region_png(figure, axes, box:tuple, png_path:str, width_px:int, height_px:int):
    set_view_box(figure=figure, axes=axes, box=box, width_px=width_px, height_px=height_px)
    figure.savefig(png_path, dpi=100, facecolor="white")


#------------------------------------------------------------------
# 표제란 크롭 여부를 정하고, 하면 고해상도 크롭 그림을 만든다. (US1, FR-001 · FR-002 · FR-005)
# => auto  : 표제란 영역 글이 max_texts 이하이고 잉크 비율이 min_ink 이상일 때만 크롭
#            (글이 넉넉하면 그림을 그리지 않고 바로 건너뜀 → 지연 거의 없음)
#    true  : 늘 크롭 (잉크 기준을 넘는 첫 후보, 없으면 잉크가 가장 많은 후보)
#    false : 끔
# -in : figure · axes = 도면 전체가 그려진 matplotlib (미리보기를 저장한 뒤의 그림 — 이 함수가 보는 곳을 바꿈)
# -in : extents:tuple = 도면 범위 (robust_extents 결과, None 이면 크롭 못 함)
# -in : positions:list = 위치 있는 글 (그린 공간의 글)
# -in : options:dict = {'mode':'auto', 'dpi':300, 'max_px':1600, 'auto_max_texts':2, 'auto_min_ink':0.02}
# -in : out_dir:str = 작업 폴더 (titleblock.png 를 씀)
# -option : block_boxes:list = 블록 넣기 상자들 (default=None → 블록 보정 안 함)
# -out: info:dict = {'mode', 'crop':bool, 'reason', 'image_path', 'region', 'ink_ratio', 'candidate_rank',
#                    'candidate_name', 'candidate_name_ko', 'text_count', 'size_px', 'elapsed_sec'}
#        => reason : 크롭하면 forced | no_text_high_ink, 안 하면 off | text_available | low_ink | no_extents | error
#------------------------------------------------------------------
def render_titleblock_crop(figure, axes, extents, positions:list, options:dict, out_dir:str, block_boxes:list=None) -> dict:
    start_time = time.time()
    mode = normalize_crop_mode(options.get("mode", "auto"))
    info:dict = {"mode": mode, "crop": False, "reason": "", "image_path": "", "region": [], "ink_ratio": 0.0,
                 "candidate_rank": 0, "candidate_name": "", "candidate_name_ko": "", "text_count": 0, "size_px": []}

    try:
        # 1) 꺼져 있거나 범위를 모르면 끝
        if mode == "false":
            info["reason"] = "off"
            return info
        if not extents:
            info["reason"] = "no_extents"
            return info

        max_texts = int(options.get("auto_max_texts", 2))
        min_ink = float(options.get("auto_min_ink", 0.02))

        #==============================================================
        # 2) auto : 표제란 영역 글이 넉넉하면 그림 없이 바로 건너뜀 (SC-003 : 건너뛴 도면 0.2초 이하)
        #==============================================================
        titleblock_texts, text_region = group_titleblock_texts(positions=positions, extents=extents, block_boxes=block_boxes)
        if mode == "auto" and len(titleblock_texts) > max_texts:
            info["reason"] = "text_available"
            info["text_count"] = len(titleblock_texts)
            info["region"] = ratio_to_image_region(ratio=text_region["ratio"])
            info["candidate_rank"] = text_region["rank"]
            info["candidate_name"] = text_region["name"]
            info["candidate_name_ko"] = text_region["name_ko"]
            return info

        # 3) 후보마다 잉크 비율 재기 (작은 그림)
        candidates = candidate_regions(extents=extents, block_boxes=block_boxes)
        for candidate in candidates:
            candidate["ink_ratio"] = measure_ink_ratio(figure=figure, axes=axes, box=candidate["box"])

        # 4) 잉크 비율로 후보 고르기
        chosen, is_enough = choose_candidate_by_ink(candidates=candidates, min_ink=min_ink)
        chosen_text_count = len(texts_in_box(positions=positions, box=chosen["box"]))
        info["region"] = ratio_to_image_region(ratio=chosen["ratio"])
        info["ink_ratio"] = round(chosen["ink_ratio"], 4)
        info["candidate_rank"] = chosen["rank"]
        info["candidate_name"] = chosen["name"]
        info["candidate_name_ko"] = chosen["name_ko"]
        info["text_count"] = chosen_text_count

        # 5) auto 판단 (고른 후보 기준 : 글이 적고 잉크가 많아야 크롭)
        #-------------------------------------------------------------------
        if mode == "auto":
            if not is_enough:
                info["reason"] = "low_ink"          # 후보 영역이 비어 있음 (읽을 것이 없음)
                return info
            if chosen_text_count > max_texts:
                info["reason"] = "text_available"   # 이 후보에는 글이 넉넉함
                return info
            info["reason"] = "no_text_high_ink"
        #-------------------------------------------------------------------
        else:   # true
            info["reason"] = "forced"

        # 6) 고해상도 크롭 저장
        width_px, height_px = crop_pixel_size(extents=extents, box=chosen["box"],
                                              dpi=int(options.get("dpi", 300)), max_px=int(options.get("max_px", 1600)))
        png_path = os.path.join(out_dir, CROP_PNG_NAME)
        save_region_png(figure=figure, axes=axes, box=chosen["box"], png_path=png_path,
                        width_px=width_px, height_px=height_px)
        info["crop"] = True
        info["image_path"] = png_path
        info["size_px"] = [width_px, height_px]

    except Exception as e:
        # 크롭 실패는 판정을 막지 않음 (미리보기 한 장으로 예전처럼 판정)
        print(f"[error]render_titleblock_crop=>{e}")
        info["crop"] = False
        info["image_path"] = ""
        info["reason"] = "error"
        info["error"] = str(e)[:200]

    finally:
        info["elapsed_sec"] = round(time.time() - start_time, 3)

    return info
