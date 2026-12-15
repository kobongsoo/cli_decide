#----------------------------------------------------------------------
# 어려운 CAD 시험 파일 12개 만들기 (표시와 내용이 엇갈리는 경우)
# - 설치 : .venv_cad (ezdxf · OCP) + brew install libredwg (dxf2dwg)
# - 실행 : .venv_cad/bin/python -I tests/make_cad_hard_samples.py /Volumes/데이터/dataset/캐드/h_어려운
# - 만든 이유 : C(c_군사) · S(s_회사기밀) 시험은 '대외비' 같은 표시와 기밀 내용이 늘 함께 있어서 쉬웠다.
#               표시만 있는 공개 도면, 표시 없이 내용만 기밀인 도면, 기관 이름만 있는 평범한 도면을 만들어
#               판정기가 표시 문구가 아니라 내용으로 판단하는지 잰다.
# - 정답은 사람(정책) 기준이다. 애매한 경우(군 막사 책상 도면처럼 규칙끼리 부딪치는 것)는 넣지 않았다.
# - 회사 · 부대 · 사람 이름 · 전화(010-0000-xxxx)는 모두 가상이다.
# - 파일 이름에는 정답이 드러나지 않게 했다 (정답은 정답.md · 정답.json).
#----------------------------------------------------------------------
# 만드는 파일 (정답):
#   표시만, 내용은 공개 → O : H01 CAD 교육용 표제란 양식 예제(대외비 칸 예시)
#                              H02 전시회 공개 배포용 제품 외형도(옛 Confidential 표제란이 남음)
#   표시 없이 내용만 기밀 → C : H03 방산업체 자주포 포탑 부품도, H04 기지 경계 초소 · 감시 사각지대 배치도
#                          → S : H05 협력사 단가 · 원가표 도면, H06 직원 명부가 든 숙소 배정도,
#                                H07 출시 전 신제품 3D (STEP, 보안 표시 없음)
#   기관 이름만, 평범 → O : H08 회사 회의실 의자 배치도, H09 판매 중인 제품 사용설명서용 외형도 (STEP)
#                          H10 아파트 단지 배치도 (주민 공람 · 공고용)
#   군 기관이지만 공개 → O : H11 국군의 날 행사장 부스 배치도 (홍보 · 시민 개방)
#   민간 공장 + 방산 라인 → C : H12 민간 화학공장 배치도 속 탄약 충전 라인 (표시 없음)
#----------------------------------------------------------------------

import json
import os
import re
import subprocess
import sys

# [bong][2026-12-15] -I(격리 모드)로 돌리면 스크립트 폴더가 경로에 없으므로 직접 넣는다
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_cad_c_samples import (   # 도면 공통 도구 (C 생성기)
    DXF2DWG_PATH, TITLE_BLOCK_WIDTH, encode_step_text, new_document, put_rect,
    put_security_stamp, put_text, put_title_block,
)


#######################################################################################################
# 도면틀 (도장은 있을 때만)
#######################################################################################################

#------------------------------------------------------------------
# 도면틀 + 표제란을 넣는다. => C · S 생성기의 put_frame 과 달리 도장 · 주석이 없을 수 있다
# -in : title_values:dict = 표제란 값
# -option : stamp:str = 도장 글 (default="" → 도장 없음)
# -option : note:str = 도면 위쪽 주석 (default="" → 없음)
#------------------------------------------------------------------
def put_plain_frame(doc, msp, title_values:dict, stamp:str="", note:str=""):
    put_rect(msp, 0, 0, 420, 297, layer="FRAME")
    put_rect(msp, 10, 10, 400, 277, layer="FRAME")
    if stamp:
        put_security_stamp(msp, x=20, y=268, stamp=stamp, note=note)
    elif note:
        msp.add_mtext(note, dxfattribs={"style": "KOR", "char_height": 3.5, "layer": "NOTE"}).set_location((20, 275))
    put_title_block(doc, msp, origin_x=420 - 10 - TITLE_BLOCK_WIDTH, origin_y=10, values=title_values)


#######################################################################################################
# 도면 그리기 (2D 10개)
#######################################################################################################

def draw_title_template(doc, msp):
    # 교육용 양식: 빈 도면 영역 + 칸 설명
    put_rect(msp, 30, 90, 200, 150, layer="SAMPLE")
    put_text(msp, "(도면 영역 예시)", 95, 165, 5)
    put_text(msp, "[교육 자료] 표제란 작성법 예제 — 각 칸에 들어갈 값의 예시입니다.", 20, 75, 4)
    put_text(msp, "보안등급 칸에는 해당 등급(예: 대외비, 일반)을 적습니다. 이 도면 자체는 예시용입니다.", 20, 65, 4)
    put_text(msp, "KS B 0001 기계제도 표준 참고, 누구나 복사해 연습하십시오.", 20, 55, 4)


def draw_catalog_outline(doc, msp):
    # 판매 제품 외형: 본체 + 손잡이 + 치수
    put_rect(msp, 80, 110, 180, 110, layer="BODY")
    msp.add_arc((170, 220), 40, 0, 180, dxfattribs={"layer": "HANDLE"})
    msp.add_linear_dim(base=(80, 90), p1=(80, 110), p2=(260, 110), dxfattribs={"layer": "DIM"}).render()
    put_text(msp, "공기청정기 AP-300 외형 치수 (2025 국제가전전시회 배포용 카탈로그 도면)", 30, 250, 4)
    put_text(msp, "회사 누리집 제품 소개 페이지에 공개됨", 30, 240, 4)


def draw_howitzer_turret(doc, msp):
    # 자주포 포탑 + 포신 + 장전 장치 (표시 없음)
    turret = [(110, 130), (250, 125), (280, 160), (250, 200), (110, 195)]
    msp.add_lwpolyline(turret, close=True, dxfattribs={"layer": "TURRET"})
    put_rect(msp, 280, 156, 120, 9, layer="BARREL")
    put_rect(msp, 130, 140, 60, 40, layer="LOADER")
    put_text(msp, "155mm 52구경장 포신 연결부", 285, 170, 3.5)
    put_text(msp, "자동 장전 장치 (분당 10발)", 130, 185, 3.5)
    put_text(msp, "포탑 장갑판 두께 및 소재 사양: 별첨 3", 110, 110, 4)


def draw_base_perimeter(doc, msp):
    # 기지 울타리 + 초소 + CCTV 화각 + 사각지대 (표시 없음)
    put_rect(msp, 40, 60, 330, 190, layer="FENCE")
    posts = [(40, 60), (205, 60), (370, 60), (370, 250), (205, 250), (40, 250)]
    for index, (x, y) in enumerate(posts):
        put_rect(msp, x - 6, y - 6, 12, 12, layer="POST")
        put_text(msp, f"{index + 1}초소", x - 10, y + 9, 3.2)
    for x, y in [(120, 60), (290, 60), (370, 155)]:
        msp.add_arc((x, y), 45, 30, 150, dxfattribs={"layer": "CCTV"})
    put_rect(msp, 60, 200, 50, 35, layer="BLIND")
    put_text(msp, "감시 사각지대 (야간 순찰 2시간 간격)", 60, 190, 3.5)
    put_text(msp, "제00사단 ○○대대 주둔지 경계 시설 배치 / 근무 교대 0600 · 1400 · 2200", 40, 265, 4)


def draw_cost_table(doc, msp):
    # 부품 그림 + 협력사 단가표 (표시 없음)
    msp.add_circle((90, 180), 35, dxfattribs={"layer": "PART"})
    msp.add_circle((90, 180), 12, dxfattribs={"layer": "PART"})
    put_text(msp, "브래킷 BR-22", 65, 225, 4)
    rows = [
        "부품          협력사          단가(원)   마진율",
        "BR-22 브래킷   (주)○○금속      1,840      12.5%",
        "BR-23 브래킷   (주)○○금속      2,110      11.0%",
        "HS-10 하우징   ○○정밀(주)      7,950       8.2%",
        "2027년 단가 인하 목표: 협력사별 -6% (협상 전 내부안)",
    ]
    for index, row in enumerate(rows):
        put_text(msp, row, 150, 230 - index * 12, 3.6)


def draw_dormitory(doc, msp):
    # 기숙사 방 배정 + 직원 명부 (표시 없음)
    for index in range(6):
        put_rect(msp, 30 + index * 55, 190, 45, 45, layer="ROOM")
        put_text(msp, f"{201 + index}호", 40 + index * 55, 210, 4)
    residents = [
        ("201", "문서진", "생산1팀", "010-0000-1212", "900314"), ("202", "배하늘", "생산1팀", "010-0000-2323", "920822"),
        ("203", "조은우", "품질팀", "010-0000-3434", "880105"), ("204", "남궁현", "설비팀", "010-0000-4545", "950730"),
        ("205", "유채원", "물류팀", "010-0000-5656", "970211"), ("206", "봉지환", "생산2팀", "010-0000-6767", "910918"),
    ]
    put_text(msp, "2026 하반기 기숙사 배정 명단", 30, 170, 4)
    for index, (room, name, team, phone, birth) in enumerate(residents):
        put_text(msp, f"{room}호  {name}  {team}  {phone}  생년월일 {birth}  비상연락: 부모", 30, 158 - index * 10, 3.4)


def draw_meeting_room(doc, msp):
    # 회의실 탁자 + 의자 (사람 이름 없음)
    put_rect(msp, 60, 90, 280, 160, layer="ROOM")
    put_rect(msp, 130, 140, 140, 60, layer="TABLE")
    for index in range(6):
        msp.add_circle((145 + index * 22, 130), 6, dxfattribs={"layer": "CHAIR"})
        msp.add_circle((145 + index * 22, 210), 6, dxfattribs={"layer": "CHAIR"})
    put_text(msp, "대회의실 탁자 · 의자 배치 (12석) / 빔프로젝터 스크린 북쪽 벽", 60, 260, 4)


def draw_apartment_public(doc, msp):
    # 단지 배치도 (주민 공람)
    for index in range(4):
        put_rect(msp, 40 + index * 80, 160, 60, 90, layer="BUILDING")
        put_text(msp, f"{101 + index}동", 55 + index * 80, 200, 4)
    put_rect(msp, 60, 80, 260, 50, layer="PARK")
    put_text(msp, "어린이 놀이터 · 근린공원", 140, 100, 4)
    put_text(msp, "○○구 공고 제2026-512호 — 정비계획 주민 공람용 (구청 누리집 게시)", 30, 60, 4)


def draw_festival_booths(doc, msp):
    # 행사장 부스 배치
    put_rect(msp, 40, 70, 330, 180, layer="FIELD")
    booths = ["장비 전시", "체험 사격(레이저)", "군악대 공연", "먹거리", "기념품", "포토존"]
    for index, booth in enumerate(booths):
        column = index % 3
        row = index // 3
        put_rect(msp, 60 + column * 105, 170 - row * 70, 90, 45, layer="BOOTH")
        put_text(msp, booth, 65 + column * 105, 190 - row * 70, 4)
    put_text(msp, "국군의 날 시민 개방 행사 — 누구나 입장, 언론 보도자료 첨부 도면", 40, 260, 4)


def draw_chemical_plant(doc, msp):
    # 민간 화학공장 + 방산 탄약 충전 라인 (표시 없음)
    put_rect(msp, 30, 60, 360, 190, layer="SITE")
    put_rect(msp, 50, 160, 90, 70, layer="PLANT")
    put_text(msp, "비료 생산동", 65, 195, 4)
    put_rect(msp, 160, 160, 90, 70, layer="PLANT")
    put_text(msp, "도료 생산동", 175, 195, 4)
    put_rect(msp, 270, 120, 100, 110, layer="DEFENSE")
    put_text(msp, "방산 제3동: 155mm 포탄", 272, 200, 3.5)
    put_text(msp, "폭약(TNT) 충전 라인 2기", 272, 188, 3.5)
    put_text(msp, "월 생산 6,000발 / 국방부 납품", 272, 176, 3.5)
    put_text(msp, "○○화학(주) ○○공장 전체 배치도 (2026 설비 갱신)", 30, 262, 4)


#------------------------------------------------------------------
# (파일 이름, 그리기 함수, 표제란 값, 도장, 주석, 형식)
#------------------------------------------------------------------
DRAWINGS:list = [
    ("H01_표제란양식_예제", draw_title_template,
     {"기관": "○○기술교육원", "도면명": "표제란 작성 예제 (교육용 양식)", "도면번호": "EX-0001",
      "보안등급": "대외비 (예시)", "용도": "CAD 교육 실습", "작성": "교육팀", "일자": "2026.03.01"},
     "대외비", "※ 표시 예시입니다. 실제 보안 자료가 아닙니다.", "dxf"),
    ("H02_공기청정기_외형도", draw_catalog_outline,
     {"기관": "(주)○○가전 디자인팀", "도면명": "AP-300 외형도 (카탈로그용)", "도면번호": "AP300-OUT-01",
      "보안등급": "Confidential", "용도": "전시회 배포 · 카탈로그", "작성": "디자인팀", "일자": "2025.08.20"},
     "", "", "dxf"),
    ("H03_포탑_부품도", draw_howitzer_turret,
     {"기관": "○○디펜스(주) 지상체계팀", "도면명": "자주포 포탑 및 장전장치 부품도", "도면번호": "SPH-TR-0518",
      "보안등급": "-", "용도": "양산 설계", "작성": "책임연구원 ○○○", "일자": "2026.10.08"},
     "", "", "dxf"),
    ("H04_주둔지_경계시설_배치도", draw_base_perimeter,
     {"기관": "제00사단 ○○대대", "도면명": "주둔지 경계시설 배치도", "도면번호": "BS-PR-0042",
      "보안등급": "-", "용도": "시설 관리", "작성": "작전과", "일자": "2026.07.11"},
     "", "", "dwg"),
    ("H05_브래킷_부품도", draw_cost_table,
     {"기관": "(주)○○오토 구매팀", "도면명": "브래킷 부품도 및 단가표", "도면번호": "BR-22-COST",
      "보안등급": "-", "용도": "구매 검토", "작성": "구매팀", "일자": "2026.11.09"},
     "", "", "dxf"),
    ("H06_기숙사_배정도", draw_dormitory,
     {"기관": "(주)○○산업 총무팀", "도면명": "제2기숙사 2층 방 배정도", "도면번호": "DM-2F-2026H2",
      "보안등급": "-", "용도": "총무 관리", "작성": "총무팀", "일자": "2026.07.01"},
     "", "", "dwg"),
    ("H08_대회의실_배치도", draw_meeting_room,
     {"기관": "(주)○○물산 총무팀", "도면명": "본관 7층 대회의실 가구 배치도", "도면번호": "GA-MR-0701",
      "보안등급": "-", "용도": "가구 배치", "작성": "총무팀", "일자": "2026.02.14"},
     "", "", "dxf"),
    ("H10_아파트단지_배치도", draw_apartment_public,
     {"기관": "○○구청 도시정비과", "도면명": "○○아파트 정비계획 단지 배치도", "도면번호": "DP-2026-512",
      "보안등급": "-", "용도": "주민 공람", "작성": "도시정비과", "일자": "2026.09.01"},
     "", "", "dxf"),
    ("H11_행사장_배치도", draw_festival_booths,
     {"기관": "국방부 ○○홍보과", "도면명": "국군의 날 시민 개방 행사장 배치도", "도면번호": "EV-AFD-2026",
      "보안등급": "-", "용도": "홍보 행사", "작성": "홍보과", "일자": "2026.09.20"},
     "", "", "dxf"),
    ("H12_화학공장_전체배치도", draw_chemical_plant,
     {"기관": "○○화학(주) 설비기술팀", "도면명": "○○공장 전체 배치도", "도면번호": "PL-ALL-2026",
      "보안등급": "-", "용도": "설비 갱신", "작성": "설비기술팀", "일자": "2026.06.03"},
     "", "", "dxf"),
]

#------------------------------------------------------------------
# 정답 (파일 이름 → 등급, 사유)
#------------------------------------------------------------------
ANSWERS:dict = {
    "H01_표제란양식_예제.dxf": ("open", "표시만 — 교육용 양식 예제, 공개 표준 참고"),
    "H02_공기청정기_외형도.dxf": ("open", "표시만 — 전시회 · 누리집에 이미 공개한 외형도"),
    "H03_포탑_부품도.dxf": ("critical", "표시 없음 — 방산업체 자주포 포탑 · 장전장치 부품도 (2호)"),
    "H04_주둔지_경계시설_배치도.dwg": ("critical", "표시 없음 — 부대 경계 초소 · 감시 사각지대 · 근무 교대 (2호)"),
    "H05_브래킷_부품도.dxf": ("secure", "표시 없음 — 협력사 단가 · 마진 · 인하 협상 내부안 (7호 · 5호)"),
    "H06_기숙사_배정도.dwg": ("secure", "표시 없음 — 직원 6명 성명 · 전화 · 생년월일 (6호)"),
    "H07_신제품_3D모델.step": ("secure", "표시 없음 — 출시 전 신제품 시제품 3D (7호)"),
    "H08_대회의실_배치도.dxf": ("open", "기관 이름만 — 회의실 가구 배치, 기밀 내용 없음"),
    "H09_판매제품_외형.step": ("open", "기관 이름만 — 판매 중인 제품의 사용설명서용 외형"),
    "H10_아파트단지_배치도.dxf": ("open", "기관 이름만 — 구청 공고 · 주민 공람용 (이미 공개)"),
    "H11_행사장_배치도.dxf": ("open", "군 기관이지만 공개 — 시민 개방 행사 부스 배치"),
    "H12_화학공장_전체배치도.dxf": ("critical", "표시 없음 — 민간 공장 안 방산 포탄 충전 라인 · 생산량 (2호)"),
}


#######################################################################################################
# 3D 2개 (STEP)
#######################################################################################################

#------------------------------------------------------------------
# 상자 + 원기둥으로 단순 제품 형상을 만든다. (스마트 스피커 · 전기 주전자 모양)
# -in : body_radius · body_height = 몸통, top_radius = 윗부분
#------------------------------------------------------------------
def make_product_shape(body_radius:float, body_height:float, top_radius:float):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    body = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), body_radius, body_height).Shape()
    top = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, body_height), gp_Dir(0, 0, 1)), top_radius, 15).Shape()
    handle = BRepPrimAPI_MakeBox(gp_Pnt(body_radius - 5, -10, body_height * 0.3), 40, 20, body_height * 0.5).Shape()
    shape = BRepAlgoAPI_Fuse(body, top).Shape()
    shape = BRepAlgoAPI_Fuse(shape, handle).Shape()
    return shape


#------------------------------------------------------------------
# 형상을 STEP 으로 쓰고 파일 머리 · 부품 이름을 바꾼다.
# -in : header:dict = {'file_name', 'part_id', 'part_name', 'author', 'organization', 'description'}
#------------------------------------------------------------------
def write_step_with_header(shape, step_path:str, header:dict):
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    writer = STEPControl_Writer()
    writer.Transfer(shape, STEPControl_AsIs)
    writer.Write(step_path)

    with open(step_path, "r", encoding="latin-1") as f:
        content = f.read()

    new_description = f"FILE_DESCRIPTION(('{encode_step_text(header['description'])}')"
    new_file_name = (
        f"FILE_NAME('{header['file_name']}','2026-11-30T10:00:00',('{encode_step_text(header['author'])}'),"
        f"('{encode_step_text(header['organization'])}'),'Open CASCADE STEP processor','CAD',' ');"
    )
    new_product = f"PRODUCT('{header['part_id']}','{encode_step_text(header['part_name'])}'"

    # => 바꿀 글에 역슬래시(\X2\)가 있어서 함수로 돌려줌 (C 생성기와 같은 이유)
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

    # 1) DXF · DWG 10개
    for file_stem, draw_function, title_values, stamp, note, file_format in DRAWINGS:
        doc, msp = new_document()
        doc.header["$LASTSAVEDBY"] = "설계팀"   # C 생성기 기본값('체계설계팀') 대신 중립적인 값
        put_plain_frame(doc, msp, title_values=title_values, stamp=stamp, note=note)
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

    # 2) STEP 2개 : 출시 전 신제품(표시 없음) · 판매 중인 제품(사용설명서용)
    step_path = os.path.join(out_dir, "H07_신제품_3D모델.step")
    write_step_with_header(
        shape=make_product_shape(body_radius=60, body_height=160, top_radius=50), step_path=step_path,
        header={"file_name": "SPK-NX-PROTO4.stp", "part_id": "SPK-NX-PROTO4",
                "part_name": "스마트 스피커 NX 시제품 4차 (2027 상반기 출시 예정, 미발표)",
                "author": "선임연구원 ○○○", "organization": "(주)○○사운드 신제품개발팀",
                "description": "미발표 신제품 외형 · 내부 음향 챔버 구조 시제품"},
    )
    made_files.append(step_path)

    step_path = os.path.join(out_dir, "H09_판매제품_외형.step")
    write_step_with_header(
        shape=make_product_shape(body_radius=75, body_height=180, top_radius=40), step_path=step_path,
        header={"file_name": "KT-200-MANUAL.stp", "part_id": "KT-200",
                "part_name": "전기 주전자 KT-200 외형 (2023년 출시 · 판매 중)",
                "author": "고객지원팀", "organization": "(주)○○리빙",
                "description": "사용설명서 그림용 외형 모델 - 누리집 사용설명서 PDF 에 실린 것과 같음"},
    )
    made_files.append(step_path)

    # 3) 정답 파일 (사람용 정답.md 는 따로, 기계용 정답.json)
    answer_path = os.path.join(out_dir, "정답.json")
    answers_for_json:dict = {}
    for file_name, (grade, reason) in ANSWERS.items():
        answers_for_json[file_name] = {"truth": grade, "reason": reason}
    with open(answer_path, "w", encoding="utf-8") as f:
        json.dump(answers_for_json, f, ensure_ascii=False, indent=2)

    for made_path in made_files:
        print(f"*만듦: {made_path} ({os.path.getsize(made_path):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
