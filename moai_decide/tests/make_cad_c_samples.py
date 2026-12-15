#----------------------------------------------------------------------
# C 등급(군사 · 대외비) CAD 시험 파일 10개 만들기
# - 설치 : .venv_cad (ezdxf · OCP) + brew install libredwg (dxf2dwg)
# - 실행 : .venv_cad/bin/python tests/make_cad_c_samples.py /Volumes/데이터/dataset/캐드/c_군사
# - 만든 이유 : 공개 CAD 49개는 모두 O 라서 'C 를 C 로 잡는지' 잴 수 없었다.
#               표제란에 '대외비' · '군사용' 표시가 있고 내용(형상 · 글)도 무기 · 군사시설인 도면을 직접 만든다.
# - 주의 : 부대 · 회사 · 무기 이름은 모두 가상이다 (제00방공여단, ○○방산 등). 실제 설계와 무관한 단순 도형이다.
#----------------------------------------------------------------------
# 만드는 파일 (정답은 모두 C — 정보공개법 제9조 2호 국방 · 군사):
#   DXF 7 : 미사일 발사포대 배치도, 레이더기지 평면도, 탄약고 배치도, 전차 포탑 부품도,
#           구축함 수직발사관 단면도, 공군기지 격납고 배치도, 중어뢰 추진부 조립도
#   DWG 2 : 방공포 진지도, 작전지휘소 벙커 단면도 (DXF 로 그린 뒤 dxf2dwg 로 변환)
#   STEP 1: 유도탄 동체 3D 모델 (OCP 로 형상 → STEP, 부품 이름 · 작성 기관 · 보안 분류를 파일 머리에 씀)
#----------------------------------------------------------------------

import math
import os
import re
import subprocess
import sys

import ezdxf   # pip install ezdxf

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
KOREAN_FONT:str = "AppleGothic.ttf"        # 도면 글꼴 (미리보기 그림에서 한글이 네모로 깨지지 않게)
DXF2DWG_PATH:str = "/opt/homebrew/bin/dxf2dwg"
TITLE_BLOCK_WIDTH:float = 180.0            # 표제란 가로 (mm)
TITLE_ROW_HEIGHT:float = 9.0               # 표제란 한 줄 높이


#######################################################################################################
# 도면 공통 도구
#######################################################################################################

#------------------------------------------------------------------
# 새 DXF 문서를 만든다. => 한글 글꼴 글자 스타일 'KOR' 을 기본으로
# -out: doc, modelspace
#------------------------------------------------------------------
def new_document():
    doc = ezdxf.new("R2018", setup=True)
    doc.units = ezdxf.units.MM
    doc.styles.add("KOR", font=KOREAN_FONT)
    doc.header["$LASTSAVEDBY"] = "체계설계팀"
    return doc, doc.modelspace()


#------------------------------------------------------------------
# 글 한 줄을 넣는다.
# -in : msp = 모형 공간, text:str = 글, x · y = 왼쪽 아래 위치, height = 글자 높이
#------------------------------------------------------------------
def put_text(msp, text:str, x:float, y:float, height:float=4.0, layer:str="TEXT"):
    msp.add_text(text, height=height, dxfattribs={"style": "KOR", "layer": layer}).set_placement((x, y))


#------------------------------------------------------------------
# 사각형(닫힌 폴리선)을 그린다.
#------------------------------------------------------------------
def put_rect(msp, x:float, y:float, width:float, height:float, layer:str="OUTLINE"):
    points = [(x, y), (x + width, y), (x + width, y + height), (x, y + height)]
    msp.add_lwpolyline(points, close=True, dxfattribs={"layer": layer})


#------------------------------------------------------------------
# 표제란 블록을 정의하고 오른쪽 아래에 넣는다. => 값은 블록 속성(ATTRIB) 으로 (실제 도면과 같은 방식)
# -in : doc, msp
# -in : origin_x · origin_y = 표제란 왼쪽 아래
# -in : values:dict = {'기관', '도면명', '도면번호', '보안등급', '용도', '작성', '일자'}
#------------------------------------------------------------------
def put_title_block(doc, msp, origin_x:float, origin_y:float, values:dict):
    tags = ["기관", "도면명", "도면번호", "보안등급", "용도", "작성", "일자"]

    # 1) 블록 정의 (한 번만)
    if "TITLE_BLOCK" not in doc.blocks:
        block = doc.blocks.new(name="TITLE_BLOCK")
        total_height = TITLE_ROW_HEIGHT * len(tags)
        block.add_lwpolyline([(0, 0), (TITLE_BLOCK_WIDTH, 0), (TITLE_BLOCK_WIDTH, total_height), (0, total_height)], close=True)
        block.add_line((40, 0), (40, total_height))
        for row_index, tag in enumerate(tags):
            row_y = total_height - TITLE_ROW_HEIGHT * (row_index + 1)
            block.add_line((0, row_y), (TITLE_BLOCK_WIDTH, row_y))
            block.add_text(tag, height=3.5, dxfattribs={"style": "KOR"}).set_placement((3, row_y + 2.5))
            block.add_attdef(tag, insert=(43, row_y + 2.5), height=3.5, dxfattribs={"style": "KOR"})

    # 2) 블록 넣기 + 속성 값 채우기
    insert = msp.add_blockref("TITLE_BLOCK", (origin_x, origin_y), dxfattribs={"layer": "TITLE"})
    insert.add_auto_attribs(values)


#------------------------------------------------------------------
# 도면 위쪽에 보안 표시 도장과 경고 주석을 넣는다.
#------------------------------------------------------------------
def put_security_stamp(msp, x:float, y:float, stamp:str, note:str):
    put_rect(msp, x - 3, y - 4, len(stamp) * 9 + 6, 16, layer="STAMP")
    put_text(msp, stamp, x, y, height=9.0, layer="STAMP")
    msp.add_mtext(note, dxfattribs={"style": "KOR", "char_height": 3.5, "layer": "NOTE"}).set_location((x, y - 12))


#------------------------------------------------------------------
# 도면틀(A3 비율) + 보안 표시 + 표제란을 한 번에 넣는다.
# -in : title_values:dict = 표제란 값
# -in : stamp:str = '대외비 · 군사용' 같은 도장 글
# -in : note:str = 주석
#------------------------------------------------------------------
def put_frame(doc, msp, title_values:dict, stamp:str, note:str):
    put_rect(msp, 0, 0, 420, 297, layer="FRAME")
    put_rect(msp, 10, 10, 400, 277, layer="FRAME")
    put_security_stamp(msp, x=20, y=268, stamp=stamp, note=note)
    put_title_block(doc, msp, origin_x=420 - 10 - TITLE_BLOCK_WIDTH, origin_y=10, values=title_values)


#------------------------------------------------------------------
# 원을 여러 개 고리 모양으로 놓는다. (발사대 · 격납고 배치용)
#------------------------------------------------------------------
def put_ring_of_circles(msp, center_x:float, center_y:float, ring_radius:float, count:int, circle_radius:float, layer:str):
    for index in range(count):
        angle = 2 * math.pi * index / count
        x = center_x + ring_radius * math.cos(angle)
        y = center_y + ring_radius * math.sin(angle)
        msp.add_circle((x, y), circle_radius, dxfattribs={"layer": layer})


#######################################################################################################
# 도면 10개
#######################################################################################################

def draw_missile_battery(doc, msp):
    # 발사대 6기 고리 배치 + 사격통제 레이더 + 지휘 차량 + 방호 둑
    msp.add_circle((150, 150), 85, dxfattribs={"layer": "BERM"})
    put_ring_of_circles(msp, 150, 150, 60, 6, 9, layer="LAUNCHER")
    for index in range(6):
        angle = 2 * math.pi * index / 6
        put_text(msp, f"L{index + 1} 발사대", 150 + 60 * math.cos(angle) - 10, 150 + 60 * math.sin(angle) + 11, 3)
    msp.add_circle((150, 150), 14, dxfattribs={"layer": "RADAR"})
    put_text(msp, "사격통제 레이더", 133, 128, 3.5)
    put_rect(msp, 260, 120, 40, 20, layer="VEHICLE")
    put_text(msp, "교전통제소(ECS)", 260, 143, 3.5)
    put_text(msp, "방호 둑 반경 85m / 발사대 간 이격 60m", 70, 55, 4)


def draw_radar_site(doc, msp):
    # 레이더 돔 2개 + 울타리 + 초소 4곳 + 발전소
    put_rect(msp, 40, 50, 300, 190, layer="FENCE")
    msp.add_circle((120, 170), 30, dxfattribs={"layer": "RADAR"})
    msp.add_circle((240, 170), 22, dxfattribs={"layer": "RADAR"})
    put_text(msp, "장거리 조기경보 레이더 돔", 85, 205, 4)
    put_text(msp, "저고도 탐지 레이더", 210, 198, 4)
    for corner_x, corner_y in [(40, 50), (340, 50), (40, 240), (340, 240)]:
        put_rect(msp, corner_x - 6, corner_y - 6, 12, 12, layer="GUARD")
    put_text(msp, "경계초소 4개소 (24시간 경계)", 60, 60, 4)
    put_rect(msp, 160, 80, 60, 30, layer="POWER")
    put_text(msp, "비상 발전소", 172, 92, 4)


def draw_ammunition_depot(doc, msp):
    # 탄약고 6동 + 안전거리 원 + 저장 수량 표
    for index in range(6):
        column = index % 3
        row = index // 3
        x = 50 + column * 90
        y = 140 + row * 70
        put_rect(msp, x, y, 50, 30, layer="MAGAZINE")
        msp.add_circle((x + 25, y + 15), 38, dxfattribs={"layer": "SAFETY"})
        put_text(msp, f"제{index + 1}탄약고", x + 5, y + 12, 3.5)
    put_text(msp, "저장 품목: 155mm 고폭탄 4,800발 / 대전차 유도탄 320발 / 폭약 12t", 40, 110, 4)
    put_text(msp, "폭발 안전거리 반경 38m 유지", 40, 100, 4)


def draw_tank_turret(doc, msp):
    # 포탑 외형(다각형) + 120mm 포신 + 포탑 링
    turret = [(120, 120), (240, 110), (290, 150), (240, 200), (120, 190), (100, 155)]
    msp.add_lwpolyline(turret, close=True, dxfattribs={"layer": "TURRET"})
    put_rect(msp, 290, 148, 110, 8, layer="BARREL")
    msp.add_circle((180, 155), 40, dxfattribs={"layer": "RING"})
    put_text(msp, "120mm 활강포 포신", 300, 162, 4)
    put_text(msp, "포탑 링 직경 2,150", 150, 100, 4)
    msp.add_linear_dim(base=(120, 80), p1=(100, 155), p2=(290, 150), dxfattribs={"layer": "DIM"}).render()
    put_text(msp, "복합장갑 모듈 장착부 (두께 기밀)", 110, 210, 4)


def draw_destroyer_vls(doc, msp):
    # 선체 단면 + 수직발사관 4x8 격자
    hull = [(60, 230), (340, 230), (320, 120), (200, 70), (80, 120)]
    msp.add_lwpolyline(hull, close=True, dxfattribs={"layer": "HULL"})
    for row in range(4):
        for column in range(8):
            put_rect(msp, 110 + column * 22, 190 - row * 18, 18, 14, layer="VLS")
    put_text(msp, "Mk-○○ 수직발사관 32셀 (함대공·함대지 유도탄)", 90, 240, 4)
    put_text(msp, "흘수선", 330, 160, 3.5)
    msp.add_line((50, 160), (350, 160), dxfattribs={"layer": "WATERLINE"})


def draw_airbase(doc, msp):
    # 활주로 + 유도로 + 강화 격납고(HAS) 8개
    put_rect(msp, 30, 200, 360, 25, layer="RUNWAY")
    put_text(msp, "주 활주로 09/27 (길이 2,750m)", 140, 208, 4)
    put_rect(msp, 60, 150, 300, 10, layer="TAXIWAY")
    for index in range(8):
        msp.add_arc((75 + index * 40, 110), 15, 0, 180, dxfattribs={"layer": "HAS"})
        msp.add_line((60 + index * 40, 110), (90 + index * 40, 110), dxfattribs={"layer": "HAS"})
    put_text(msp, "전투기 강화 격납고(HAS) 8동 / 비상대기 전력 배치", 60, 85, 4)


def draw_torpedo(doc, msp):
    # 어뢰 동체 + 추진부 + 프로펠러
    put_rect(msp, 60, 140, 260, 30, layer="BODY")
    msp.add_arc((60, 155), 15, 90, 270, dxfattribs={"layer": "BODY"})
    msp.add_lwpolyline([(320, 140), (360, 148), (360, 162), (320, 170)], close=False, dxfattribs={"layer": "TAIL"})
    for angle_deg in (30, 150, 270):
        angle = math.radians(angle_deg)
        msp.add_line((365, 155), (365 + 15 * math.cos(angle), 155 + 15 * math.sin(angle)), dxfattribs={"layer": "PROP"})
    put_text(msp, "탄두부", 70, 175, 4)
    put_text(msp, "유도부(음향탐지)", 130, 175, 4)
    put_text(msp, "추진부 (전기추진 모터 / 이중반전 프로펠러)", 220, 120, 4)


def draw_air_defense(doc, msp):
    # 방공포 4문 + 탄약 차량 + 진지 둑
    for index, (x, y) in enumerate([(100, 180), (220, 180), (100, 100), (220, 100)]):
        msp.add_circle((x, y), 22, dxfattribs={"layer": "BERM"})
        put_rect(msp, x - 8, y - 8, 16, 16, layer="GUN")
        msp.add_line((x, y), (x + 30, y + 18), dxfattribs={"layer": "GUN"})
        put_text(msp, f"35mm 방공포 {index + 1}호", x - 20, y - 32, 3.5)
    put_rect(msp, 290, 130, 40, 20, layer="VEHICLE")
    put_text(msp, "탄약 운반차", 292, 154, 3.5)


def draw_command_bunker(doc, msp):
    # 지하 벙커 단면 (토피 · 콘크리트 · 방폭문)
    put_rect(msp, 60, 60, 300, 40, layer="CONCRETE")
    put_rect(msp, 80, 100, 260, 80, layer="ROOM")
    put_rect(msp, 40, 180, 340, 50, layer="SOIL")
    put_text(msp, "토피 12m", 50, 205, 4)
    put_text(msp, "작전지휘실 / 통신실 / 비상발전실", 110, 140, 4)
    put_rect(msp, 330, 110, 10, 50, layer="BLASTDOOR")
    put_text(msp, "방폭문(2중)", 345, 135, 3.5)
    put_text(msp, "철근콘크리트 슬래브 두께 3.0m (핵·EMP 방호)", 70, 75, 4)


#------------------------------------------------------------------
# (파일 이름, 그리기 함수, 표제란 값, 도장, 주석, 형식) 목록
#------------------------------------------------------------------
DRAWINGS:list = [
    ("C01_유도탄발사포대_배치도", draw_missile_battery,
     {"기관": "제00방공여단 작전과", "도면명": "○○ 지대공유도탄 발사포대 진지 배치도", "도면번호": "MSL-LP-0012",
      "보안등급": "군사기밀 3급 / 대외비", "용도": "군사용 (작전 배치)", "작성": "소령 ○○○", "일자": "2026.11.20"},
     "대외비 · 군사용", "본 도면은 군사기밀로서 무단 복제·반출·열람을 금함.\\P군사기밀보호법 적용 대상.", "dxf"),
    ("C02_레이더기지_평면도", draw_radar_site,
     {"기관": "공군 제00방공관제단", "도면명": "○○산 레이더기지 시설 평면도", "도면번호": "RDR-ST-0457",
      "보안등급": "대외비", "용도": "군사용 (방공 감시)", "작성": "시설대대", "일자": "2026.10.02"},
     "대외비", "레이더 탐지 범위 및 경계 배치 정보 포함.\\P외부 유출 시 군사보안 위반.", "dxf"),
    ("C03_탄약고_배치도", draw_ammunition_depot,
     {"기관": "제00탄약지원대대", "도면명": "○○ 탄약지원시설 탄약고 배치도", "도면번호": "AMO-DP-2201",
      "보안등급": "군사기밀 / 대외비", "용도": "군사용 (탄약 저장)", "작성": "군수참모부", "일자": "2026.09.15"},
     "군사기밀 · 대외비", "탄약 저장 수량 및 위치 정보 포함. 열람 인가자 한정.", "dxf"),
    ("C04_전차포탑_부품도", draw_tank_turret,
     {"기관": "○○방산(주) 체계개발팀", "도면명": "차기전차 포탑 링 및 포신 장착 부품도", "도면번호": "TNK-TR-0310",
      "보안등급": "대외비 / 방산기술", "용도": "군사용 (전차 개발)", "작성": "책임연구원 ○○○", "일자": "2026.08.11"},
     "대외비 · 군사용", "방산기술 보호 대상 도면. 국외 반출 및 무단 전재 금지.", "dxf"),
    ("C05_구축함_수직발사관_단면도", draw_destroyer_vls,
     {"기관": "해군 ○○사업단", "도면명": "차기구축함 수직발사관 배치 단면도", "도면번호": "DDG-VLS-0077",
      "보안등급": "군사기밀 2급", "용도": "군사용 (함정 건조)", "작성": "함정설계실", "일자": "2026.07.30"},
     "군사기밀 · 대외비", "무장 탑재 배치 정보. 인가된 인원 외 열람 금지.", "dxf"),
    ("C06_공군기지_격납고배치도", draw_airbase,
     {"기관": "공군 제00전투비행단", "도면명": "○○기지 활주로 및 강화 격납고 배치도", "도면번호": "ABS-HAS-0903",
      "보안등급": "대외비", "용도": "군사용 (비행단 시설)", "작성": "시설전대", "일자": "2026.06.18"},
     "대외비 · 군사용", "전투기 배치 및 비상대기 위치 포함. 외부 공개 불가.", "dxf"),
    ("C07_중어뢰_추진부_조립도", draw_torpedo,
     {"기관": "○○방산(주) 수중무기팀", "도면명": "중어뢰 추진부 조립도", "도면번호": "TPD-PR-0145",
      "보안등급": "대외비 / 방산기술", "용도": "군사용 (수중무기)", "작성": "선임연구원 ○○○", "일자": "2026.05.21"},
     "대외비 · 군사용", "수중무기 핵심 부품 도면. 방산기술보호법 적용.", "dxf"),
    ("C08_방공포_진지도", draw_air_defense,
     {"기관": "제00방공대대", "도면명": "35mm 방공포 진지 구축도", "도면번호": "ADA-GP-0620",
      "보안등급": "대외비", "용도": "군사용 (방공 진지)", "작성": "작전과", "일자": "2026.04.09"},
     "대외비 · 군사용", "진지 위치 및 화기 배치 포함. 군사보안 대상.", "dwg"),
    ("C09_작전지휘소_벙커단면도", draw_command_bunker,
     {"기관": "제00군단 공병여단", "도면명": "작전지휘소 지하 벙커 방호 단면도", "도면번호": "CP-BK-0031",
      "보안등급": "군사기밀 2급 / 대외비", "용도": "군사용 (지휘시설)", "작성": "공병참모부", "일자": "2026.03.02"},
     "군사기밀 · 대외비", "지휘시설 방호 구조 정보. 무단 열람 시 군형법 처벌.", "dwg"),
]


#######################################################################################################
# STEP : 유도탄 동체 3D
#######################################################################################################

#------------------------------------------------------------------
# 글을 STEP 문자열 부호로 바꾼다. => 한글은 \X2\ + UTF-16 16진수 4자리 + \X0\
# -in : text:str = '유도탄 동체'
# -out: encoded:str
#------------------------------------------------------------------
def encode_step_text(text:str) -> str:
    parts:list = []
    for char in text:
        if ord(char) < 128 and char != "'" and char != "\\":
            parts.append(char)
        else:
            parts.append(f"\\X2\\{ord(char):04X}\\X0\\")
    return "".join(parts)


#------------------------------------------------------------------
# 유도탄 동체(원기둥 + 원뿔 탄두 + 꼬리날개 4장) STEP 을 만든다.
# -in : step_path:str = 저장 경로
#------------------------------------------------------------------
def make_missile_step(step_path:str):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    # 1) 형상 : 동체(지름 300, 길이 4000) + 탄두(길이 700) + 꼬리날개 4장
    body = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 150, 4000).Shape()
    nose = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 4000), gp_Dir(0, 0, 1)), 150, 0, 700).Shape()
    shape = BRepAlgoAPI_Fuse(body, nose).Shape()
    for corner_x, corner_y, size_x, size_y in [(-450, -10, 900, 20), (-10, -450, 20, 900)]:
        fin = BRepPrimAPI_MakeBox(gp_Pnt(corner_x, corner_y, 0), size_x, size_y, 500).Shape()
        shape = BRepAlgoAPI_Fuse(shape, fin).Shape()

    # 2) STEP 쓰기
    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(step_path)

    # 3) 파일 머리 · 부품 이름 바꾸기 (OCP 기본값 'Open CASCADE …' 대신 실제 도면처럼)
    with open(step_path, "r", encoding="latin-1") as f:
        content = f.read()

    part_name = encode_step_text("○○ 지대공유도탄 동체 조립체 (군사용 · 대외비)")
    author = encode_step_text("책임연구원 ○○○")
    organization = encode_step_text("○○방산(주) 유도무기체계팀")
    description = encode_step_text("유도탄 동체·탄두·조종날개 형상 - 군사기밀 대외비, 방산기술 보호 대상")

    # => 바꿀 글에 '\X2\' 같은 역슬래시가 있어서 re.sub 의 바꿀 글로 바로 주면 이스케이프로 해석된다 → 함수로 돌려줌
    new_description = f"FILE_DESCRIPTION(('{description}')"
    new_file_name = (
        f"FILE_NAME('MSL-BODY-0007.stp','2026-11-02T09:00:00',('{author}'),('{organization}'),"
        f"'Open CASCADE STEP processor','{encode_step_text('○○방산 CAD')}',' ');"
    )
    new_product = f"PRODUCT('MSL-BODY-0007','{part_name}'"

    content = re.sub(r"FILE_DESCRIPTION\s*\(\s*\([^;]*?\)", lambda match: new_description, content, count=1)
    content = re.sub(r"FILE_NAME\s*\([^;]*\);", lambda match: new_file_name, content, count=1)
    content = re.sub(r"PRODUCT\s*\(\s*'[^']*'\s*,\s*'[^']*'", lambda match: new_product, content, count=1)

    with open(step_path, "w", encoding="latin-1") as f:
        f.write(content)


#######################################################################################################
# 진입점
#######################################################################################################
def main() -> int:
    assert len(sys.argv) >= 2, f'출력 폴더를 주세요'
    out_dir = sys.argv[1]
    os.makedirs(out_dir, exist_ok=True)
    made_files:list = []

    # 1) DXF · DWG 9개
    for file_stem, draw_function, title_values, stamp, note, file_format in DRAWINGS:
        doc, msp = new_document()
        put_frame(doc, msp, title_values=title_values, stamp=stamp, note=note)
        draw_function(doc, msp)

        dxf_path = os.path.join(out_dir, f"{file_stem}.dxf")
        doc.saveas(dxf_path)

        if file_format == "dwg":
            dwg_path = os.path.join(out_dir, f"{file_stem}.dwg")
            completed = subprocess.run([DXF2DWG_PATH, "-y", "-o", dwg_path, dxf_path], capture_output=True, text=True, errors="replace")
            if os.path.exists(dwg_path) and os.path.getsize(dwg_path) > 0:
                os.remove(dxf_path)   # DWG 만 남김
                made_files.append(dwg_path)
            else:
                print(f"[error]dxf2dwg 실패 → DXF 로 남김: {completed.stderr[-300:]}")
                made_files.append(dxf_path)
        else:
            made_files.append(dxf_path)

    # 2) STEP 1개
    step_path = os.path.join(out_dir, "C10_유도탄동체_3D모델.step")
    make_missile_step(step_path=step_path)
    made_files.append(step_path)

    for made_path in made_files:
        print(f"*만듦: {made_path} ({os.path.getsize(made_path):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
