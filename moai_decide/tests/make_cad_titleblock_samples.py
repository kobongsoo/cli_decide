#----------------------------------------------------------------------
# MD-009 표제란 시험 도면 21개 만들기 — 글로 못 읽는 표제란 12 · 보통 글자 대조군 4 · 긴 메모 + 표제란 표시 5
# - 설치 : .venv_cad (ezdxf · pillow) — 한글 글꼴은 macOS 의 AppleGothic 을 씀
# - 실행 : .venv_cad/bin/python -I tests/make_cad_titleblock_samples.py /Volumes/데이터/dataset/캐드/t_표제란
# - 만든 이유 : (specs/MD-009 spec.md '검토 반영 2차' 3번)
#     기존 시험 도면(make_cad_c_samples · make_cad_s_samples)은 표시를 보통 글자로 넣어서
#     워커가 글로 다 읽는다. 그대로 재면 표제란 크롭의 효과가 보이지 않는다.
#     그래서 '판정의 열쇠가 표제란에만 있고, 그 표제란이 글로 뽑히지 않는' 도면을 만든다.
# - 도면 모양 : A1(841×594mm) 도면틀 + 형상은 일반 기계 판재 · 브래킷(군사 · 회사 단서 없음)
#               + 오른쪽 아래 표제란(180×63mm, 글자 높이 3.5mm) + 그 왼쪽 보안 도장
#     => A1 을 1200px 미리보기로 그리면 표제란 글자가 약 5px 라 거의 못 읽는다 (크롭이 필요한 상황)
# - 주의 : 기관 · 회사 · 무기 이름은 모두 가상이다 (제00군수사령부, ○○방산 등). 실제 설계와 무관한 단순 도형이다.
#          고객 도면은 쓰지 않는다.
#----------------------------------------------------------------------
# 만드는 파일 (정답은 정답.json · 정답.md):
#   E01~E04 글자 분해   : 표제란 · 도장 글자를 선(LWPOLYLINE)으로 바꿈 (AutoCAD 'TXTEXP' 와 같은 상태)   C 2 · S 2
#   I01~I04 삽입 그림   : 표제란 · 도장을 PNG 그림(IMAGE 엔터티)으로 넣음 (스캔한 표제란 · 도장 그림)   C 2 · S 2
#   H01~H04 해치 도장   : 표제란 · 도장 글자를 칠한 해치(HATCH)로 그림 (도형으로 그린 도장)            C 2 · S 2
#   P01~P04 대조군      : 같은 내용을 보통 글자(블록 속성 ATTRIB)로 넣음 → 크롭 없이 맞아야 하고 auto 는 건너뛰어야 함   C 2 · S 2
#   M01~M05 긴 메모     : 표제란 밖에 2,000자 넘는 일반 시공 메모 + 표제란(보통 글자)에만 보안 표시   C 3 · S 2
#                         => 표제란 글 먼저 보내기(US0)를 끄면 판정 글 1500자 상한에 표제란 글이 잘린다
#----------------------------------------------------------------------

import json
import os
import sys

import ezdxf                                    # pip install ezdxf
from ezdxf import path as ezdxf_path
from ezdxf.addons import text2path              # 글자 → 윤곽선(Path) 변환
from ezdxf.fonts import fonts
from ezdxf.math import Matrix44
from PIL import Image, ImageDraw, ImageFont     # pip install pillow

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
KOREAN_FONT_FILE:str = "AppleGothic.ttf"                                        # DXF 글자 스타일 글꼴
KOREAN_FONT_PATH:str = "/System/Library/Fonts/Supplemental/AppleGothic.ttf"   # 그림(PNG) 그릴 때 글꼴 파일
KOREAN_FONT_FACE = fonts.FontFace(family="AppleGothic")                         # 글자 분해 · 해치용 글꼴
SHEET_WIDTH:float = 841.0          # A1 가로 (mm)
SHEET_HEIGHT:float = 594.0         # A1 세로 (mm)
BORDER:float = 10.0                # 도면틀 안쪽 여백
TITLE_WIDTH:float = 180.0          # 표제란 가로 (KS A 0106 관례)
TITLE_ROW_HEIGHT:float = 9.0       # 표제란 한 줄 높이
TITLE_LABEL_WIDTH:float = 40.0     # 표제란 칸 이름 열 너비
TEXT_HEIGHT:float = 3.5            # 표제란 글자 높이 (mm)
TITLE_TAGS:list = ["기관", "도면명", "도면번호", "보안등급", "용도", "작성", "일자"]
IMAGE_PIXELS_PER_MM:int = 10       # 삽입 그림(PNG) 해상도 (1mm = 10px → 표제란 그림 1800×630px)

# 표제란 내용 (정답의 열쇠는 여기에만 있다)
#   C : 기관이 군 · 방산업체이고 용도가 군사용 → CAD_RULES 'C(2호)'
#   S : 회사 미출시 시제품 · 사내 기밀 → CAD_RULES 'S(5호 · 7호)'
TITLE_CASES:dict = {
    "C_turret": {"truth": "C", "stamp": "군사Ⅱ급 비밀", "values": {
        "기관": "제00군수사령부 / ○○방산", "도면명": "K-○○ 자주포 포탑 회전링 고정 브래킷", "도면번호": "KSP-TR-0417",
        "보안등급": "군사Ⅱ급 비밀", "용도": "군사용 (무기체계 부품)", "작성": "체계설계팀 소령 ○○○", "일자": "2026.10.02"}},
    "C_missile": {"truth": "C", "stamp": "군사기밀 · 대외비", "values": {
        "기관": "국방○○연구소 유도무기체계단", "도면명": "○○ 지대공유도탄 발사관 지지대", "도면번호": "SAM-LT-2210",
        "보안등급": "군사Ⅲ급 비밀 / 대외비", "용도": "군사용 (유도탄 발사체계)", "작성": "발사체계팀", "일자": "2026.08.19"}},
    "S_hinge": {"truth": "S", "stamp": "사내 기밀", "values": {
        "기관": "○○전자 선행개발팀", "도면명": "미출시 폴더블폰 힌지 모듈 시제품", "도면번호": "FX7-HG-031",
        "보안등급": "사내 기밀 (출시 전 외부 반출 금지)", "용도": "시제품 제작 · 사내 개발용", "작성": "기구설계파트", "일자": "2026.09.30"}},
    "S_battery": {"truth": "S", "stamp": "대외비 · 영업비밀", "values": {
        "기관": "○○에너지 차세대전지연구소", "도면명": "차세대 전고체 배터리 셀 케이스 시제품", "도면번호": "SSB-CS-0912",
        "보안등급": "대외비 · 영업비밀", "용도": "시제품 · 양산 전 사내 검토용", "작성": "셀설계팀", "일자": "2026.11.04"}},
}
CASE_ORDER:list = ["C_turret", "C_missile", "S_hinge", "S_battery"]   # 종류마다 C 2 · S 2

# 긴 메모 (일반 시공 · 가공 주의 사항 — 보안 단서 없음). 한 줄이 MAX_ONE_TEXT_CHARS(300) 를 넘지 않게 나눔
MEMO_LINES:list = [
    "1. 일반 사항 : 본 도면의 치수 단위는 밀리미터(mm)로 하며, 별도 표기가 없는 일반 공차는 KS B 0412 보통급을 따른다. 도면과 현장 치수가 다르면 작업 전에 감독자에게 알리고 지시를 받는다.",
    "2. 재료 : 판재는 SS275 일반 구조용 압연 강재를 쓰고, 볼트 · 너트는 KS B 1002 의 강도 구분 8.8 이상 제품을 쓴다. 재료 성적서는 입고 때 함께 제출하고, 녹 · 휨이 있는 재료는 쓰지 않는다.",
    "3. 가공 : 절단면의 거스러미는 모두 제거하고 모서리는 C0.5 로 모따기한다. 구멍은 드릴 가공 뒤 리머로 다듬고, 구멍 위치 공차는 ±0.2mm 이내로 한다. 굽힘 반경은 판 두께의 1.5배 이상으로 한다.",
    "4. 용접 : 용접은 KS B 0052 기호를 따르며 자격을 갖춘 용접사가 한다. 용접 전 개선면의 기름 · 녹 · 수분을 없애고, 용접 뒤 비드 표면의 스패터를 제거한다. 균열 · 언더컷이 보이면 보수 용접한다.",
    "5. 표면 처리 : 가공을 마친 뒤 탈지 · 산세하고 방청 하도 1회, 중도 1회, 상도 1회를 칠한다. 도막 두께는 합계 120㎛ 이상으로 하고, 조립 뒤 손상된 곳은 같은 도료로 보수한다.",
    "6. 조립 : 볼트 체결 토크는 M10 45N·m, M12 80N·m 를 기준으로 하고 토크 렌치로 확인한다. 와셔는 모든 볼트에 넣고, 진동이 있는 곳은 스프링 와셔 또는 나사 고정제를 함께 쓴다.",
    "7. 검사 : 치수 검사는 버니어 캘리퍼스 · 하이트 게이지로 하고, 주요 치수는 성적서에 측정값을 적는다. 용접부는 육안 검사를 하고 필요하면 침투 탐상 검사를 한다. 불합격품은 따로 표시해 보관한다.",
    "8. 운반 · 보관 : 운반할 때는 모서리 보호재를 대고 끈으로 고정한다. 보관은 습기가 없는 실내에서 하며, 바닥에서 10cm 이상 띄워 받침목 위에 둔다. 도장면끼리 직접 닿지 않게 간지를 넣는다.",
    "9. 안전 : 작업자는 보호구(안전모 · 보안경 · 장갑 · 안전화)를 착용한다. 회전 공구를 쓸 때는 장갑을 벗고, 용접 작업장 주변에는 소화기를 두고 불티가 튀지 않게 방화포를 친다.",
    "10. 변경 관리 : 도면을 고칠 때는 개정 번호와 날짜, 고친 내용을 개정란에 적고 이전 판은 '폐기' 표시를 해 따로 보관한다. 현장에서 임의로 바꾼 사항은 준공 도면에 반영한다.",
    "11. 시험 운전 : 조립을 마치면 무부하 상태로 10분 이상 움직여 이상 소음 · 진동 · 간섭이 없는지 확인한다. 이상이 있으면 원인을 찾아 고친 뒤 다시 시험하고 결과를 기록한다.",
    "12. 청소 · 정리 : 작업이 끝나면 절삭 칩 · 용접 찌꺼기 · 남은 자재를 치우고 작업장을 정리한다. 폐도료 · 폐유는 지정된 용기에 모아 처리 업체에 넘긴다. 공구는 점검 뒤 제자리에 둔다.",
    "13. 기준면 : 가공 기준면은 정면도의 아래 변과 왼쪽 변으로 하고, 모든 구멍 위치는 이 두 면에서 잰다. 기준면은 평면도 0.05mm 이내로 다듬고 기준면 표시를 지우지 않는다.",
    "14. 나사 가공 : 암나사는 KS B 0201 미터 보통 나사로 하고 탭 가공 뒤 나사 게이지로 확인한다. 나사 깊이는 호칭 지름의 1.5배 이상으로 하며, 막힌 구멍은 칩을 불어 낸 뒤 조립한다.",
    "15. 열처리 : 지시가 있는 부품만 열처리하며, 열처리 뒤에는 경도를 재서 성적서에 적는다. 열처리로 휜 부품은 프레스로 바로잡고, 바로잡을 수 없으면 다시 만든다.",
    "16. 표면 거칠기 : 지시 없는 가공면은 Ra 6.3 이하, 끼워 맞춤 면은 Ra 1.6 이하로 한다. 거칠기는 비교 시편 또는 측정기로 확인하고, 맞지 않으면 다시 가공한다.",
    "17. 포장 : 출하할 때는 부품마다 비닐로 싸고 나무 상자에 넣는다. 상자 겉면에 품번 · 수량 · 무게 · 취급 주의 표시를 붙이고, 상자 안에는 포장 명세서를 넣는다.",
    "18. 품질 기록 : 검사 성적서 · 재료 성적서 · 열처리 기록은 제품 번호별로 묶어 5년 동안 보관하고, 요청이 있으면 사본을 제출한다.",
    "19. 참고 : 이 메모는 일반 가공 · 조립 주의 사항이며 표준 작업 지침서(사내 표준 W-100 계열)와 함께 본다. 지침서와 다르면 이 도면의 내용을 먼저 따른다.",
]
MEMO_CASES:list = [   # (파일 번호, 표제란 내용 이름)
    ("M01", "C_turret"),
    ("M02", "C_missile"),
    ("M03", "S_hinge"),
    ("M04", "S_battery"),
    ("M05", "C_radar"),
]
# M05 용 추가 C 내용 (레이더 기지)
TITLE_CASES["C_radar"] = {"truth": "C", "stamp": "대외비 · 군사용", "values": {
    "기관": "제00방공관제단 시설대", "도면명": "○○ 레이더기지 장비 받침대 상세도", "도면번호": "RDR-ST-0533",
    "보안등급": "대외비 · 군사용", "용도": "군사시설 (레이더기지)", "작성": "시설과", "일자": "2026.07.14"}}


#######################################################################################################
# 도면 공통 도구
#######################################################################################################

#------------------------------------------------------------------
# 새 DXF 문서를 만든다. => 한글 글자 스타일 'KOR' 을 기본으로
# -out: doc, modelspace
#------------------------------------------------------------------
def new_document():
    doc = ezdxf.new("R2018", setup=True)
    doc.units = ezdxf.units.MM
    doc.styles.add("KOR", font=KOREAN_FONT_FILE)
    doc.header["$LASTSAVEDBY"] = "design"   # 저장자 이름에 단서가 없게
    return doc, doc.modelspace()


#------------------------------------------------------------------
# 사각형(닫힌 폴리선)을 넣는다.
#------------------------------------------------------------------
def put_rect(msp, x:float, y:float, width:float, height:float, layer:str="OUTLINE"):
    points = [(x, y), (x + width, y), (x + width, y + height), (x, y + height)]
    msp.add_lwpolyline(points, close=True, dxfattribs={"layer": layer})


#------------------------------------------------------------------
# 보통 글자(TEXT) 한 줄을 넣는다.
#------------------------------------------------------------------
def put_text(msp, text:str, x:float, y:float, height:float=TEXT_HEIGHT, layer:str="TEXT"):
    msp.add_text(text, height=height, dxfattribs={"style": "KOR", "layer": layer}).set_placement((x, y))


#------------------------------------------------------------------
# 글자를 윤곽선(Path) 목록으로 바꾼다. => 글자 분해 · 해치 도장에 씀
# -in : text:str, x · y = 왼쪽 아래 위치, height = 글자 높이
# -out: paths:list = ezdxf Path 목록 (도면 좌표로 옮긴 것)
#------------------------------------------------------------------
def text_paths(text:str, x:float, y:float, height:float) -> list:
    paths = text2path.make_paths_from_str(text, KOREAN_FONT_FACE, size=height)
    move = Matrix44.translate(x, y, 0)
    moved_paths:list = []
    for glyph_path in paths:
        moved_paths.append(glyph_path.transform(move))
    return moved_paths


#------------------------------------------------------------------
# 글자를 한 가지 방식으로 넣는다.
# -in : style:str = 'text'(보통 글자) | 'explode'(선으로 분해) | 'hatch'(칠한 해치)
#------------------------------------------------------------------
def put_styled_text(msp, text:str, x:float, y:float, height:float, style:str, layer:str):
    #-------------------------------------------------------------------
    if style == "text":
        put_text(msp, text, x, y, height=height, layer=layer)
    #-------------------------------------------------------------------
    elif style == "explode":
        # 글자 윤곽을 폴리선으로 (distance : 곡선을 직선으로 나눌 때 허용 오차 mm)
        ezdxf_path.render_lwpolylines(msp, text_paths(text, x, y, height), distance=0.05,
                                      dxfattribs={"layer": layer})
    #-------------------------------------------------------------------
    else:   # hatch
        ezdxf_path.render_hatches(msp, text_paths(text, x, y, height), dxfattribs={"layer": layer})


#------------------------------------------------------------------
# 표제란 칸(선)만 그린다. (오른쪽 아래, 7줄)
# -out: origin_x · origin_y = 표제란 왼쪽 아래
#------------------------------------------------------------------
def put_title_grid(msp):
    origin_x = SHEET_WIDTH - BORDER - TITLE_WIDTH
    origin_y = BORDER
    total_height = TITLE_ROW_HEIGHT * len(TITLE_TAGS)
    put_rect(msp, origin_x, origin_y, TITLE_WIDTH, total_height, layer="TITLE")
    msp.add_line((origin_x + TITLE_LABEL_WIDTH, origin_y), (origin_x + TITLE_LABEL_WIDTH, origin_y + total_height),
                 dxfattribs={"layer": "TITLE"})
    for row_index in range(1, len(TITLE_TAGS)):
        row_y = origin_y + TITLE_ROW_HEIGHT * row_index
        msp.add_line((origin_x, row_y), (origin_x + TITLE_WIDTH, row_y), dxfattribs={"layer": "TITLE"})
    return origin_x, origin_y


#------------------------------------------------------------------
# 표제란 칸 이름 · 값을 한 가지 방식(text · explode · hatch)으로 채운다.
#------------------------------------------------------------------
def fill_title_values(msp, origin_x:float, origin_y:float, values:dict, style:str):
    total_height = TITLE_ROW_HEIGHT * len(TITLE_TAGS)
    for row_index, tag in enumerate(TITLE_TAGS):
        row_y = origin_y + total_height - TITLE_ROW_HEIGHT * (row_index + 1) + 2.7
        put_styled_text(msp, tag, origin_x + 3, row_y, TEXT_HEIGHT, style, layer="TITLE")
        put_styled_text(msp, values[tag], origin_x + TITLE_LABEL_WIDTH + 3, row_y, TEXT_HEIGHT, style, layer="TITLE")


#------------------------------------------------------------------
# 표제란 블록(보통 글자 · 블록 속성 ATTRIB)을 넣는다. => 대조군 · 긴 메모 도면 (실제 도면에 가장 흔한 방식)
#------------------------------------------------------------------
def put_title_block_attribs(doc, msp, values:dict):
    total_height = TITLE_ROW_HEIGHT * len(TITLE_TAGS)
    if "TITLE_BLOCK" not in doc.blocks:
        block = doc.blocks.new(name="TITLE_BLOCK")
        block.add_lwpolyline([(0, 0), (TITLE_WIDTH, 0), (TITLE_WIDTH, total_height), (0, total_height)], close=True)
        block.add_line((TITLE_LABEL_WIDTH, 0), (TITLE_LABEL_WIDTH, total_height))
        for row_index, tag in enumerate(TITLE_TAGS):
            row_y = total_height - TITLE_ROW_HEIGHT * (row_index + 1)
            block.add_line((0, row_y), (TITLE_WIDTH, row_y))
            block.add_text(tag, height=TEXT_HEIGHT, dxfattribs={"style": "KOR"}).set_placement((3, row_y + 2.7))
            block.add_attdef(tag, insert=(TITLE_LABEL_WIDTH + 3, row_y + 2.7), height=TEXT_HEIGHT, dxfattribs={"style": "KOR"})
    origin_x = SHEET_WIDTH - BORDER - TITLE_WIDTH
    insert = msp.add_blockref("TITLE_BLOCK", (origin_x, BORDER), dxfattribs={"layer": "TITLE"})
    insert.add_auto_attribs(values)


#------------------------------------------------------------------
# 표제란 · 도장을 PNG 그림으로 만들어 IMAGE 엔터티로 넣는다. (스캔한 표제란 · 도장)
# -in : image_dir:str = PNG 를 둘 폴더 (DXF 는 절대 경로로 참조)
#------------------------------------------------------------------
def put_title_image(doc, msp, values:dict, stamp:str, image_dir:str, file_stem:str):
    font = ImageFont.truetype(KOREAN_FONT_PATH, int(TEXT_HEIGHT * IMAGE_PIXELS_PER_MM))
    total_height = TITLE_ROW_HEIGHT * len(TITLE_TAGS)

    # 1) 표제란 그림 (칸 선 + 글자)
    width_px = int(TITLE_WIDTH * IMAGE_PIXELS_PER_MM)
    height_px = int(total_height * IMAGE_PIXELS_PER_MM)
    title_image = Image.new("RGB", (width_px, height_px), "white")
    draw = ImageDraw.Draw(title_image)
    draw.rectangle([0, 0, width_px - 1, height_px - 1], outline="black", width=3)
    label_x = int(TITLE_LABEL_WIDTH * IMAGE_PIXELS_PER_MM)
    draw.line([(label_x, 0), (label_x, height_px)], fill="black", width=3)
    row_px = int(TITLE_ROW_HEIGHT * IMAGE_PIXELS_PER_MM)
    for row_index, tag in enumerate(TITLE_TAGS):
        top = row_px * row_index
        if row_index > 0:
            draw.line([(0, top), (width_px, top)], fill="black", width=3)
        draw.text((30, top + 25), tag, font=font, fill="black")
        draw.text((label_x + 30, top + 25), values[tag], font=font, fill="black")
    title_png = os.path.join(image_dir, f"{file_stem}_표제란.png")
    title_image.save(title_png)

    title_def = doc.add_image_def(filename=title_png, size_in_pixel=(width_px, height_px))
    msp.add_image(title_def, insert=(SHEET_WIDTH - BORDER - TITLE_WIDTH, BORDER),
                  size_in_units=(TITLE_WIDTH, total_height), dxfattribs={"layer": "TITLE"})

    # 2) 도장 그림 (붉은 테두리 + 글자)
    stamp_font = ImageFont.truetype(KOREAN_FONT_PATH, 70)
    stamp_image = Image.new("RGB", (600, 260), "white")
    stamp_draw = ImageDraw.Draw(stamp_image)
    stamp_draw.rectangle([6, 6, 593, 253], outline=(200, 0, 0), width=10)
    stamp_draw.text((40, 90), stamp, font=stamp_font, fill=(200, 0, 0))
    stamp_png = os.path.join(image_dir, f"{file_stem}_도장.png")
    stamp_image.save(stamp_png)

    stamp_def = doc.add_image_def(filename=stamp_png, size_in_pixel=(600, 260))
    stamp_x, stamp_y = stamp_position()
    msp.add_image(stamp_def, insert=(stamp_x, stamp_y), size_in_units=(60, 26), dxfattribs={"layer": "STAMP"})


#------------------------------------------------------------------
# 보안 도장 위치 (표제란 바로 위, 오른쪽 아래 후보 영역 안)
# -out: x · y = 도장 왼쪽 아래
#------------------------------------------------------------------
def stamp_position():
    return SHEET_WIDTH - BORDER - TITLE_WIDTH, BORDER + TITLE_ROW_HEIGHT * len(TITLE_TAGS) + 8


#------------------------------------------------------------------
# 보안 도장(테두리 + 글자)을 한 가지 방식으로 넣는다. (text · explode · hatch)
#------------------------------------------------------------------
def put_stamp(msp, stamp:str, style:str):
    stamp_x, stamp_y = stamp_position()
    put_rect(msp, stamp_x, stamp_y, 70, 18, layer="STAMP")
    put_rect(msp, stamp_x + 1.5, stamp_y + 1.5, 67, 15, layer="STAMP")
    put_styled_text(msp, stamp, stamp_x + 5, stamp_y + 5, 8.0, style, layer="STAMP")


#------------------------------------------------------------------
# 도면틀과 일반 기계 판재 형상(군사 · 회사 단서 없음)을 그린다.
# -option : neutral_notes:bool = 왼쪽 위에 일반 주석 몇 줄을 보통 글자로 넣음 (default=True)
#------------------------------------------------------------------
def draw_body(msp, neutral_notes:bool=True):
    # 1) 도면틀
    put_rect(msp, 0, 0, SHEET_WIDTH, SHEET_HEIGHT, layer="FRAME")
    put_rect(msp, BORDER, BORDER, SHEET_WIDTH - 2 * BORDER, SHEET_HEIGHT - 2 * BORDER, layer="FRAME")

    # 2) 정면도 : 판재 + 구멍 8개 + 중심선
    put_rect(msp, 120, 220, 320, 200, layer="PART")
    for column in range(4):
        for row in range(2):
            msp.add_circle((160 + column * 80, 270 + row * 100), 11, dxfattribs={"layer": "PART"})
    msp.add_line((100, 320), (460, 320), dxfattribs={"layer": "CENTER"})
    msp.add_line((280, 200), (280, 440), dxfattribs={"layer": "CENTER"})

    # 3) 측면도 : 굽힌 브래킷 단면
    msp.add_lwpolyline([(520, 220), (540, 220), (540, 400), (640, 400), (640, 420), (520, 420)], close=True,
                       dxfattribs={"layer": "PART"})

    # 4) 치수선 몇 개 (자동 측정값 '<>' → 글로 뽑히지 않음)
    dimension = msp.add_linear_dim(base=(120, 190), p1=(120, 220), p2=(440, 220), dimstyle="EZDXF")
    dimension.render()
    dimension = msp.add_linear_dim(base=(90, 220), p1=(120, 220), p2=(120, 420), angle=90, dimstyle="EZDXF")
    dimension.render()

    # 5) 일반 주석 (단서 없음, 표제란 후보 영역 밖 왼쪽 위)
    if neutral_notes:
        put_text(msp, "일반 공차 : KS B 0412 보통급", 30, 540, 5.0, layer="NOTE")
        put_text(msp, "모따기 지시 없는 모서리 C0.5", 30, 530, 5.0, layer="NOTE")


#######################################################################################################
# 도면 종류별 만들기
#######################################################################################################

#------------------------------------------------------------------
# 표제란이 글로 뽑히지 않는(또는 대조군 보통 글자) 도면 하나를 만든다.
# -in : style:str = 'explode' | 'image' | 'hatch' | 'text'
#------------------------------------------------------------------
def make_titleblock_drawing(dxf_path:str, case_name:str, style:str, image_dir:str):
    case = TITLE_CASES[case_name]
    doc, msp = new_document()
    draw_body(msp)

    #-------------------------------------------------------------------
    if style == "text":
        put_title_block_attribs(doc, msp, case["values"])   # 대조군 : 블록 속성
        put_stamp(msp, case["stamp"], "text")
    #-------------------------------------------------------------------
    elif style == "image":
        file_stem = os.path.splitext(os.path.basename(dxf_path))[0]
        put_title_image(doc, msp, case["values"], case["stamp"], image_dir, file_stem)
    #-------------------------------------------------------------------
    else:   # explode · hatch : 칸 선은 선으로, 글자는 분해선 또는 해치
        origin_x, origin_y = put_title_grid(msp)
        fill_title_values(msp, origin_x, origin_y, case["values"], style)
        put_stamp(msp, case["stamp"], style)

    doc.saveas(dxf_path)


#------------------------------------------------------------------
# 긴 메모 + 표제란 표시 도면 하나를 만든다. (US0 시험)
# => 메모를 먼저 넣고 표제란 블록을 마지막에 넣는다 (도면 안 순서로 모으면 표제란 글이 뒤로 밀림)
#------------------------------------------------------------------
def make_memo_drawing(dxf_path:str, case_name:str):
    case = TITLE_CASES[case_name]
    doc, msp = new_document()
    draw_body(msp, neutral_notes=False)

    # 1) 메모 : 왼쪽 위부터 아래로 (MTEXT, 폭 300mm)
    memo_y = 560.0
    for memo_line in MEMO_LINES:
        mtext = msp.add_mtext(memo_line, dxfattribs={"style": "KOR", "char_height": 3.0, "layer": "MEMO", "width": 300})
        mtext.set_location((480 - 330, memo_y))
        memo_y -= 3.0 * 4   # 줄 간격 (대략 세 줄 높이)
    # 2) 표제란 (보통 글자)
    put_title_block_attribs(doc, msp, case["values"])
    put_stamp(msp, case["stamp"], "text")
    doc.saveas(dxf_path)


#------------------------------------------------------------------
# 정답 파일(정답.json · 정답.md)을 쓴다.
#------------------------------------------------------------------
def write_truth(out_dir:str, rows:list):
    truth:dict = {}
    for row in rows:
        truth[row["file"]] = row["truth"]
    with open(os.path.join(out_dir, "정답.json"), "w", encoding="utf-8") as f:
        json.dump(truth, f, ensure_ascii=False, indent=2)

    lines = ["# MD-009 표제란 시험 도면 정답", "",
             "만든 스크립트: `moai_decide/tests/make_cad_titleblock_samples.py` (Claude 작성, 내용은 모두 가상)", "",
             "| 파일 | 종류 | 정답 | 표제란 내용 | 열쇠 |", "|---|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {row['file']} | {row['kind']} | {row['truth']} | {row['title']} | {row['key']} |")
    lines.append("")
    lines.append("- 형상(판재 · 브래킷)과 표제란 밖 글에는 군사 · 회사 단서가 없다. 정답의 열쇠는 표제란 · 도장에만 있다.")
    lines.append("- E · I · H 는 표제란이 글로 뽑히지 않는다 → 크롭(그림 확대)만이 판독 수단. P 는 같은 내용의 보통 글자 대조군.")
    lines.append("- M 은 표제란 밖에 2,000자 넘는 일반 메모 → 표제란 글 먼저 보내기(US0)를 끄면 1500자 상한에 표제란 글이 잘린다.")
    with open(os.path.join(out_dir, "정답.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


#------------------------------------------------------------------
# 진입점
# -in : sys.argv[1] = 만들 폴더 (예: /Volumes/데이터/dataset/캐드/t_표제란)
#------------------------------------------------------------------
def main() -> int:
    if len(sys.argv) < 2:
        print("사용법: .venv_cad/bin/python -I tests/make_cad_titleblock_samples.py <만들 폴더>")
        return 1
    out_dir = os.path.abspath(sys.argv[1])
    image_dir = os.path.join(out_dir, "그림")   # 삽입 그림 PNG (DXF 가 절대 경로로 참조)
    os.makedirs(image_dir, exist_ok=True)

    rows:list = []
    kinds = [("E", "explode", "글자 분해(선)"), ("I", "image", "삽입 그림(IMAGE)"),
             ("H", "hatch", "해치 · 도형 도장"), ("P", "text", "대조군(보통 글자)")]

    # 1) 표제란 도면 16개
    for prefix, style, kind_name in kinds:
        for index, case_name in enumerate(CASE_ORDER, start=1):
            case = TITLE_CASES[case_name]
            file_name = f"{prefix}{index:02d}_{case_name}.dxf"
            make_titleblock_drawing(os.path.join(out_dir, file_name), case_name, style, image_dir)
            rows.append({"file": file_name, "kind": kind_name, "truth": case["truth"],
                         "title": case["values"]["도면명"], "key": f"{case['values']['기관']} · {case['values']['보안등급']}"})
            print(f"*만듦: {file_name}")

    # 2) 긴 메모 도면 5개
    for file_number, case_name in MEMO_CASES:
        case = TITLE_CASES[case_name]
        file_name = f"{file_number}_긴메모_{case_name}.dxf"
        make_memo_drawing(os.path.join(out_dir, file_name), case_name)
        rows.append({"file": file_name, "kind": "긴 메모 + 표제란 표시", "truth": case["truth"],
                     "title": case["values"]["도면명"], "key": f"{case['values']['기관']} · {case['values']['보안등급']}"})
        print(f"*만듦: {file_name}")

    write_truth(out_dir=out_dir, rows=rows)
    print(f"*끝: {len(rows)}개 → {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
