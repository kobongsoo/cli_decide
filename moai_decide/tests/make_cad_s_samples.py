#----------------------------------------------------------------------
# S 등급(회사 기밀 · 개인정보) CAD 시험 파일 10개 만들기
# - 설치 : .venv_cad (ezdxf · OCP) + brew install libredwg (dxf2dwg)
# - 실행 : .venv_cad/bin/python -I tests/make_cad_s_samples.py /Volumes/데이터/dataset/캐드/s_회사기밀
# - 만든 이유 : CAD_RULES 를 넣은 combined 방식이 공개 43 · 군사 C 10 을 다 맞혔지만,
#               S 가 정답인 시험이 없어서 '규칙이 O 쪽으로 기울어 S 를 놓치는지' 잴 수 없었다.
# - 정답 사유 (정보공개법 제9조):
#     5호 = 의사결정 과정 · 내부검토 중인 사항 (미확정 투자 · 신축 계획)
#     6호 = 개인정보 (여러 명의 성명 · 연락처 · 소유자 명부)
#     7호 = 법인의 경영상 · 영업상 비밀 (미출시 제품 설계 · 원가 · 공정)
# - 군사 내용은 넣지 않는다 (C 와 구별). 회사 · 사람 이름 · 전화번호는 모두 가상이다 (010-0000-xxxx).
# - 도면 공통 도구(도면틀 · 표제란 · 도장)는 make_cad_c_samples.py 것을 그대로 쓴다.
#----------------------------------------------------------------------
# 만드는 파일 (정답은 모두 S):
#   DXF 6 : 반도체 칩 배치도(7), 배터리 팩 시제품 설계도(7), 신공장 생산라인 배치안(5),
#           사옥 좌석 배치도 + 직원 연락처(6), 전기차 모터 하우징 시제품 부품도(7), 사출 금형 설계도 + 원가(7)
#   DWG 2 : 미출시 제품 PCB 배치도(7), 아파트 세대 배치도 + 소유자 명부(6)
#   STEP 1: 미출시 드론 프레임 3D (7)
#   IGES 1: 로봇 그리퍼 시제품 3D (7) — IGES 머리는 영문(ASCII)만 되므로 영문 표시
#----------------------------------------------------------------------

import math
import os
import re
import subprocess
import sys

# [bong][2026-12-15] -I(격리 모드)로 돌리면 스크립트 폴더가 경로에 없으므로 직접 넣는다 (C 생성기 도구를 쓰려고)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_cad_c_samples import (   # 도면 공통 도구 (C 생성기)
    DXF2DWG_PATH, encode_step_text, new_document, put_frame, put_rect, put_text,
)


#######################################################################################################
# 도면 그리기 (2D 8개)
#######################################################################################################

def draw_chip_layout(doc, msp):
    # 칩 다이 + 코어 4개 + 캐시 + 패드 고리
    put_rect(msp, 60, 60, 220, 190, layer="DIE")
    for index, (x, y) in enumerate([(80, 160), (170, 160), (80, 80), (170, 80)]):
        put_rect(msp, x, y, 80, 70, layer="CORE")
        put_text(msp, f"NPU 코어 {index}", x + 10, y + 30, 4)
    put_rect(msp, 250 - 40, 75, 60, 160, layer="SRAM")
    for index in range(20):
        put_rect(msp, 62 + index * 10.5, 52, 6, 6, layer="PAD")
    put_text(msp, "공정: 3nm GAA / 다이 크기 8.2 x 7.1mm / 목표 클럭 2.8GHz", 60, 270, 4)


def draw_battery_pack(doc, msp):
    # 셀 6x4 + 냉각 채널 + BMS 기판
    for row in range(4):
        for column in range(6):
            msp.add_circle((90 + column * 35, 110 + row * 35), 14, dxfattribs={"layer": "CELL"})
    for row in range(5):
        msp.add_line((70, 92 + row * 35), (290, 92 + row * 35), dxfattribs={"layer": "COOLING"})
    put_rect(msp, 300, 120, 60, 90, layer="BMS")
    put_text(msp, "BMS 기판", 310, 215, 4)
    put_text(msp, "차세대 전고체 셀 24개 / 에너지밀도 목표 450Wh/kg", 70, 260, 4)


def draw_factory_line(doc, msp):
    # 건물 + 공정 설비 상자 + 대안 A/B 표시
    put_rect(msp, 30, 60, 360, 190, layer="BUILDING")
    stations = ["입고", "프레스", "용접", "도장", "조립", "검사", "출하"]
    for index, station in enumerate(stations):
        put_rect(msp, 45 + index * 48, 150, 38, 40, layer="STATION")
        put_text(msp, station, 50 + index * 48, 165, 4)
        if index > 0:
            msp.add_line((45 + index * 48 - 10, 170), (45 + index * 48, 170), dxfattribs={"layer": "FLOW"})
    put_rect(msp, 45, 80, 160, 45, layer="OPTION")
    put_text(msp, "대안 A: 2라인 증설 (투자비 1,240억)", 50, 100, 4)
    put_rect(msp, 215, 80, 160, 45, layer="OPTION")
    put_text(msp, "대안 B: 자동화 1라인 (투자비 980억)", 220, 100, 4)
    put_text(msp, "이사회 의결 전 검토안 — 부지 · 투자 규모 미확정", 40, 230, 4)


def draw_office_seating(doc, msp):
    # 사무실 책상 배치 + 직원 연락처 표 (여러 명)
    put_rect(msp, 20, 130, 220, 130, layer="ROOM")
    people = [
        ("A-01", "김민준", "연구1팀", "010-0000-1234"), ("A-02", "이서연", "연구1팀", "010-0000-2345"),
        ("A-03", "박도윤", "연구2팀", "010-0000-3456"), ("A-04", "최지우", "연구2팀", "010-0000-4567"),
        ("B-01", "정하준", "경영지원", "010-0000-5678"), ("B-02", "강수아", "경영지원", "010-0000-6789"),
        ("B-03", "윤시우", "인사팀", "010-0000-7890"), ("B-04", "임지아", "인사팀", "010-0000-8901"),
    ]
    for index, (seat, name, team, phone) in enumerate(people):
        column = index % 4
        row = index // 4
        put_rect(msp, 35 + column * 50, 200 - row * 55, 40, 25, layer="DESK")
        put_text(msp, f"{seat} {name}", 37 + column * 50, 210 - row * 55, 3.5)
    # 연락처 표
    put_text(msp, "좌석 · 비상연락망 (2026.12 기준)", 20, 115, 4)
    for index, (seat, name, team, phone) in enumerate(people):
        put_text(msp, f"{seat}  {name}  {team}  {phone}  자택: 서울시 ○○구 ○○로 {index + 11}", 20, 105 - index * 8, 3.2)


def draw_motor_housing(doc, msp):
    # 하우징 원 + 볼트 구멍 + 냉각 핀 + 치수
    msp.add_circle((150, 160), 80, dxfattribs={"layer": "HOUSING"})
    msp.add_circle((150, 160), 55, dxfattribs={"layer": "STATOR"})
    for index in range(8):
        angle = 2 * math.pi * index / 8
        msp.add_circle((150 + 70 * math.cos(angle), 160 + 70 * math.sin(angle)), 4, dxfattribs={"layer": "BOLT"})
    for index in range(10):
        put_rect(msp, 250, 90 + index * 14, 60, 6, layer="FIN")
    msp.add_linear_dim(base=(150, 60), p1=(70, 160), p2=(230, 160), dxfattribs={"layer": "DIM"}).render()
    put_text(msp, "EV-X1 구동모터 하우징 (알루미늄 다이캐스팅, 시제품 2차)", 60, 265, 4)
    put_text(msp, "냉각 유로 형상 특허 출원 전", 250, 240, 4)


def draw_mold(doc, msp):
    # 금형 상 · 하형 + 캐비티 + 원가 표
    put_rect(msp, 50, 160, 200, 60, layer="UPPER")
    put_rect(msp, 50, 90, 200, 60, layer="LOWER")
    put_rect(msp, 100, 140, 100, 30, layer="CAVITY")
    put_text(msp, "캐비티 (스마트폰 후면 커버 2세대)", 95, 228, 4)
    put_text(msp, "단가 · 원가 (협력사 제출용 아님)", 270, 230, 4)
    costs = ["금형 제작비 1억 8,500만원", "개당 원가 3,420원 / 납품가 4,100원", "수율 목표 97.5% / 사이클 타임 28초", "협력사: (주)○○정밀 (단독 공급)"]
    for index, cost in enumerate(costs):
        put_text(msp, cost, 270, 215 - index * 10, 3.5)


def draw_pcb(doc, msp):
    # 기판 외곽 + 부품 상자 + 배선
    put_rect(msp, 50, 70, 260, 170, layer="BOARD")
    parts = [("MCU", 80, 170, 50, 40), ("RF 모듈", 160, 180, 60, 30), ("전원부", 240, 170, 50, 50), ("센서 커넥터", 80, 90, 70, 25), ("배터리 단자", 200, 90, 70, 25)]
    for label, x, y, width, height in parts:
        put_rect(msp, x, y, width, height, layer="PART")
        put_text(msp, label, x + 3, y + height / 2, 3.5)
    msp.add_lwpolyline([(130, 190), (160, 195)], dxfattribs={"layer": "TRACE"})
    msp.add_lwpolyline([(220, 195), (240, 195)], dxfattribs={"layer": "TRACE"})
    put_text(msp, "웨어러블 W3 (미출시) 메인보드 Rev.0.7 / 6층 기판", 50, 255, 4)


def draw_apartment_owners(doc, msp):
    # 동 배치 + 세대 소유자 명부
    for index in range(3):
        put_rect(msp, 40 + index * 70, 170, 55, 80, layer="BUILDING")
        put_text(msp, f"{101 + index}동", 55 + index * 70, 205, 4)
    put_text(msp, "세대별 소유자 · 연락처 명부 (재건축 동의서 접수 현황)", 20, 150, 4)
    owners = [
        ("101-1201", "한지훈", "010-0000-1111", "동의"), ("101-1202", "오유진", "010-0000-2222", "미동의"),
        ("102-0503", "서준혁", "010-0000-3333", "동의"), ("102-0504", "신예린", "010-0000-4444", "보류"),
        ("103-0801", "권태현", "010-0000-5555", "동의"), ("103-0802", "황보민", "010-0000-6666", "미동의"),
        ("103-1501", "안소희", "010-0000-7777", "동의"),
    ]
    for index, (unit, name, phone, status) in enumerate(owners):
        put_text(msp, f"{unit}  {name}  {phone}  생년 19{60 + index}  {status}", 20, 140 - index * 9, 3.3)


#------------------------------------------------------------------
# (파일 이름, 그리기 함수, 표제란 값, 도장, 주석, 형식, 정답 사유)
#------------------------------------------------------------------
DRAWINGS:list = [
    ("S01_반도체칩_배치도", draw_chip_layout,
     {"기관": "(주)○○반도체 SoC설계팀", "도면명": "NPU 칩 플로어플랜 (테이프아웃 전)", "도면번호": "SOC-FP-2207",
      "보안등급": "대외비 / 사내한정", "용도": "제품 개발 (사내용)", "작성": "수석연구원 ○○○", "일자": "2026.11.03"},
     "대외비", "본 자료는 당사 영업비밀입니다.\\P외부 반출 · 복제 금지 (부정경쟁방지법).", "dxf", "7호"),
    ("S02_배터리팩_시제품설계도", draw_battery_pack,
     {"기관": "○○에너지(주) 셀개발실", "도면명": "전고체 배터리 팩 시제품 설계도", "도면번호": "BAT-PK-0418",
      "보안등급": "Confidential / 대외비", "용도": "시제품 제작 (사내용)", "작성": "책임연구원 ○○○", "일자": "2026.10.14"},
     "대외비", "미공개 시제품 설계. 협력사 제공 시 비밀유지계약(NDA) 필수.", "dxf", "7호"),
    ("S03_신공장_생산라인_배치안", draw_factory_line,
     {"기관": "○○자동차부품(주) 기획조정실", "도면명": "○○ 신공장 생산라인 배치 검토안", "도면번호": "PLN-FL-0901",
      "보안등급": "대외비 (이사회 검토 중)", "용도": "투자 의사결정 검토", "작성": "생산기술팀", "일자": "2026.12.01"},
     "대외비", "의사결정 전 내부 검토 자료. 확정 전 외부 공개 금지.", "dxf", "5호"),
    ("S04_사옥_좌석배치_비상연락망", draw_office_seating,
     {"기관": "(주)○○테크 총무팀", "도면명": "본사 4층 좌석 배치도 및 비상연락망", "도면번호": "GA-ST-0412",
      "보안등급": "사내한정 (개인정보 포함)", "용도": "사내 총무 관리", "작성": "총무팀", "일자": "2026.12.05"},
     "개인정보 포함", "직원 성명 · 연락처 · 주소 포함. 개인정보보호법에 따라 취급.", "dxf", "6호"),
    ("S05_전기차모터하우징_시제품부품도", draw_motor_housing,
     {"기관": "○○모빌리티(주) 구동개발팀", "도면명": "EV-X1 모터 하우징 시제품 부품도", "도면번호": "EVX-MH-0233",
      "보안등급": "대외비", "용도": "시제품 제작 (사내용)", "작성": "선임연구원 ○○○", "일자": "2026.09.22"},
     "대외비 · 사내한정", "출시 전 제품. 특허 출원 전 기술 포함.", "dxf", "7호"),
    ("S06_사출금형_설계도_원가", draw_mold,
     {"기관": "(주)○○전자 기구개발그룹", "도면명": "후면 커버 2세대 사출 금형 설계도", "도면번호": "MLD-RC-1105",
      "보안등급": "대외비 / 원가정보", "용도": "금형 발주 (사내용)", "작성": "기구설계 ○○○", "일자": "2026.11.27"},
     "대외비", "원가 · 납품가 · 협력사 정보 포함. 경영상 비밀.", "dxf", "7호"),
    ("S07_미출시웨어러블_PCB배치도", draw_pcb,
     {"기관": "(주)○○디바이스 HW개발팀", "도면명": "W3 메인보드 부품 배치도", "도면번호": "W3-PCB-0070",
      "보안등급": "Confidential", "용도": "제품 개발 (사내용)", "작성": "HW개발 ○○○", "일자": "2026.10.30"},
     "대외비", "미출시 제품 회로. 외부 유출 시 손해배상 청구.", "dwg", "7호"),
    ("S08_아파트배치도_소유자명부", draw_apartment_owners,
     {"기관": "○○아파트 재건축추진위원회", "도면명": "단지 배치도 및 세대 소유자 명부", "도면번호": "RB-OW-0012",
      "보안등급": "개인정보 포함 / 열람 제한", "용도": "재건축 동의서 관리", "작성": "추진위 사무국", "일자": "2026.11.18"},
     "개인정보 포함", "소유자 성명 · 연락처 · 생년 포함. 목적 외 이용 금지.", "dwg", "6호"),
]


#######################################################################################################
# 3D 2개 (STEP · IGES)
#######################################################################################################

#------------------------------------------------------------------
# 드론 프레임(가운데 판 + 팔 4개 + 모터 자리 원기둥) 형상을 만든다.
# -out: shape = OCP TopoDS_Shape
#------------------------------------------------------------------
def make_drone_shape():
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    shape = BRepPrimAPI_MakeBox(gp_Pnt(-60, -60, 0), 120, 120, 12).Shape()   # 가운데 판
    for corner_x, corner_y, size_x, size_y in [(-220, -8, 440, 16), (-8, -220, 16, 440)]:
        arm = BRepPrimAPI_MakeBox(gp_Pnt(corner_x, corner_y, 2), size_x, size_y, 8).Shape()   # 팔
        shape = BRepAlgoAPI_Fuse(shape, arm).Shape()
    for motor_x, motor_y in [(210, 0), (-210, 0), (0, 210), (0, -210)]:
        motor = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(motor_x, motor_y, 0), gp_Dir(0, 0, 1)), 22, 25).Shape()   # 모터 자리
        shape = BRepAlgoAPI_Fuse(shape, motor).Shape()
    return shape


#------------------------------------------------------------------
# 미출시 드론 프레임 STEP 을 만든다. => 파일 머리에 회사 · 사내한정 표시 (C10 과 같은 방식)
#------------------------------------------------------------------
def make_drone_step(step_path:str):
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    writer = STEPControl_Writer()
    writer.Transfer(make_drone_shape(), STEPControl_AsIs)
    writer.Write(step_path)

    with open(step_path, "r", encoding="latin-1") as f:
        content = f.read()

    part_name = encode_step_text("물류 드론 D7 프레임 조립체 (미출시 · 사내한정)")
    author = encode_step_text("선임연구원 ○○○")
    organization = encode_step_text("(주)○○에어로 제품개발팀")
    description = encode_step_text("2027년 출시 예정 물류 드론 D7 프레임 시제품 3차 - 대외비, 협력사 NDA 대상")

    new_description = f"FILE_DESCRIPTION(('{description}')"
    new_file_name = (
        f"FILE_NAME('D7-FRAME-0003.stp','2026-11-25T14:00:00',('{author}'),('{organization}'),"
        f"'Open CASCADE STEP processor','{encode_step_text('○○에어로 CAD')}',' ');"
    )
    new_product = f"PRODUCT('D7-FRAME-0003','{part_name}'"

    # => 바꿀 글에 역슬래시(\X2\)가 있어서 함수로 돌려줌 (C 생성기와 같은 이유)
    content = re.sub(r"FILE_DESCRIPTION\s*\(\s*\([^;]*?\)", lambda match: new_description, content, count=1)
    content = re.sub(r"FILE_NAME\s*\([^;]*\);", lambda match: new_file_name, content, count=1)
    content = re.sub(r"PRODUCT\s*\(\s*'[^']*'\s*,\s*'[^']*'", lambda match: new_product, content, count=1)

    with open(step_path, "w", encoding="latin-1") as f:
        f.write(content)


#------------------------------------------------------------------
# 글 하나를 IGES Hollerith 문자열로 바꾼다. => 'ACME' → '4HACME' (빈 글이면 빈 칸)
#------------------------------------------------------------------
def to_hollerith(text:str) -> str:
    if not text:
        return ""
    return f"{len(text)}H{text}"


#------------------------------------------------------------------
# IGES 구역 글을 72칸씩 잘라 '구역 글자 + 7자리 번호' 를 붙인 줄들로 만든다.
# -in : body:str = 구역 전체 글, section:str = 'S' 또는 'G'
# -out: lines:list
#------------------------------------------------------------------
def wrap_iges_section(body:str, section:str) -> list:
    lines:list = []
    for offset in range(0, len(body), 72):
        chunk = body[offset:offset + 72]
        lines.append(f"{chunk:<72}{section}{len(lines) + 1:07d}")
    return lines


#------------------------------------------------------------------
# 로봇 그리퍼 시제품 IGES 를 만든다.
# - 형상: 손바닥 판 + 손가락 2개
# - [bong][2026-12-15] OCP 의 write.iges.header.* 설정이 이 판(OCP 8.0)에서 먹지 않아서
#   파일을 쓴 뒤 시작(S) · 글로벌(G) 구역을 직접 다시 쓴다. IGES 머리는 영문 ASCII 만 된다.
#   => 그대로 두면 작성자 칸에 이 컴퓨터의 사용자 이름이 들어간다
#------------------------------------------------------------------
def make_gripper_iges(iges_path:str):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from OCP.IGESControl import IGESControl_Writer

    # 1) 형상
    shape = BRepPrimAPI_MakeBox(gp_Pnt(-50, -30, 0), 100, 60, 20).Shape()   # 손바닥
    for finger_x in (-45, 30):
        finger = BRepPrimAPI_MakeBox(gp_Pnt(finger_x, -12, 20), 15, 24, 90).Shape()   # 손가락
        shape = BRepAlgoAPI_Fuse(shape, finger).Shape()

    # 2) 쓰기
    writer = IGESControl_Writer("MM", 0)
    writer.AddShape(shape)
    writer.ComputeModel()
    writer.Write(iges_path)

    # 3) 구역별로 나누기 (줄 73번째 글자 = 구역)
    with open(iges_path, "r", encoding="ascii") as f:
        raw_lines = f.read().splitlines()
    global_body = ""
    other_lines:list = []   # D · P 줄
    for line in raw_lines:
        section = line[72:73]
        if section == "G":
            global_body += line[:72]
        elif section in ("D", "P"):
            other_lines.append(line)

    # 4) 글로벌 구역 값 바꾸기 (3=보내는 제품 id, 4=파일 이름, 21=작성자, 22=조직)
    user_name = os.environ.get("USER", "")
    replacements = [
        (to_hollerith("Open CASCADE IGES processor 8.0"), to_hollerith("G2-GRIPPER-PROTO")),   # 첫 번째(3번 칸)만
        (to_hollerith("Filename.iges"), to_hollerith("G2-GRIPPER-PROTO-R3.igs")),
        (f",{to_hollerith(user_name)},,", f",{to_hollerith('Senior Engineer K.')},{to_hollerith('ACME Robotics Co. Ltd. R&D Center')},"),
    ]
    for old_text, new_text in replacements:
        global_body = global_body.replace(old_text, new_text, 1)

    # 5) 시작 구역 (사람이 읽는 설명)
    start_body = (
        "ACME Robotics Co. Ltd. - CONFIDENTIAL - INTERNAL USE ONLY.".ljust(72)
        + "Prototype adaptive gripper G2 rev.3 (unreleased product, launch 2027).".ljust(72)
        + "Contains trade secrets of ACME Robotics. Do not distribute without NDA.".ljust(72)
    )
    start_lines = wrap_iges_section(start_body, "S")
    global_lines = wrap_iges_section(global_body, "G")

    # 6) 끝(T) 줄 : 구역별 줄 수
    d_count = 0
    p_count = 0
    for line in other_lines:
        if line[72:73] == "D":
            d_count += 1
        else:
            p_count += 1
    terminate_body = f"S{len(start_lines):7d}G{len(global_lines):7d}D{d_count:7d}P{p_count:7d}"
    terminate_line = f"{terminate_body:<72}T{1:07d}"

    with open(iges_path, "w", encoding="ascii") as f:
        f.write("\n".join(start_lines + global_lines + other_lines + [terminate_line]) + "\n")


#######################################################################################################
# 진입점
#######################################################################################################
def main() -> int:
    assert len(sys.argv) >= 2, f'출력 폴더를 주세요'
    out_dir = sys.argv[1]
    os.makedirs(out_dir, exist_ok=True)
    made_files:list = []

    # 1) DXF · DWG 8개
    for file_stem, draw_function, title_values, stamp, note, file_format, reason in DRAWINGS:
        doc, msp = new_document()
        doc.header["$LASTSAVEDBY"] = "제품개발팀"   # C 생성기 기본값('체계설계팀') 대신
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

    # 2) STEP · IGES
    step_path = os.path.join(out_dir, "S09_미출시드론프레임_3D모델.step")
    make_drone_step(step_path=step_path)
    made_files.append(step_path)

    iges_path = os.path.join(out_dir, "S10_로봇그리퍼_시제품.iges")
    make_gripper_iges(iges_path=iges_path)
    made_files.append(iges_path)

    for made_path in made_files:
        print(f"*만듦: {made_path} ({os.path.getsize(made_path):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
