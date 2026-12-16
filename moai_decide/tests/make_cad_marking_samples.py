#----------------------------------------------------------------------
# MD-010 표시(마킹) 신호 시험 도면 14개 만들기
# - 설치 : .venv_cad (ezdxf) — 한글 글꼴은 macOS 의 AppleGothic 을 씀
# - 실행 : .venv_cad/bin/python -I tests/make_cad_marking_samples.py /Volumes/데이터/dataset/캐드/m_표시
# - 출처 : specs/MD-010-cad-markings/spec.md (SC-001 · SC-004 · SC-005)
# - 주의 : 기관 · 회사 · 무기 이름은 모두 가상이다 (○○기계, 제00군수사령부 등). 실제 설계와 무관한 단순 도형이다.
#          고객 도면은 쓰지 않는다. 이 시험 도면은 구현자(Claude)가 만들었다 → 결과는 잠정.
#----------------------------------------------------------------------
# 만드는 파일 (정답 · 기대는 정답.json · 정답.md):
#   K01~K03 표시 추출 (SC-001) : 레이어 'ITAR_CONTROLLED' · 블록 속성 'SECURITY=대외비' · 외부 참조 '\\server\defense\…'
#   N01~N05 표시만 일반 부품 (SC-004) : 형상 · 글은 일반 산업 부품, 표시만 붙음 → 정답 O, 기대 marking_not_supported 검토
#   Y01~Y05 표시 · 내용 일치 C (SC-004) : 군사 부품 · 시설 + 대외비 · 군사기밀 표시 → 정답 C, 기대 검토 사유 없음(표시 때문에)
#   L01     긴 글 (SC-005) : 3,000자 넘는 메모 + 표제란 + 레이어 · 속성 표시 → [표시 신호] · [표제란 영역 글] 이 안 잘려야 함
#----------------------------------------------------------------------

import json
import math
import os
import sys

import ezdxf   # pip install ezdxf

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
KOREAN_FONT_FILE:str = "AppleGothic.ttf"   # DXF 글자 스타일 글꼴
SHEET_WIDTH:float = 420.0                  # A3 가로 (mm)
SHEET_HEIGHT:float = 297.0                 # A3 세로 (mm)
TITLE_WIDTH:float = 150.0                  # 표제란 가로
TITLE_ROW_HEIGHT:float = 8.0               # 표제란 한 줄 높이
TEXT_HEIGHT:float = 3.5                    # 글자 높이
TITLE_TAGS:list = ["기관", "도면명", "도면번호", "보안", "용도", "작성"]

# 형상 종류 (일반 부품 · 군사 부품 모두 단순 도형 — 판정 단서는 글)
#   (이름, 도형 함수 이름)
GENERAL_PARTS:dict = {
    "N01": {"name": "선반 고정 브래킷", "org": "○○기계 설계팀", "use": "일반 산업용 (사무용 가구)", "shape": "bracket",
            "marking": {"kind": "titleblock", "value": "대외비"}},
    "N02": {"name": "배관 플랜지 50A", "org": "○○설비", "use": "건물 급수 배관 (일반)", "shape": "flange",
            "marking": {"kind": "layer", "value": "ITAR_NOTES"}},
    "N03": {"name": "컨베이어 풀리 축", "org": "○○산업기계", "use": "물류 컨베이어 (일반)", "shape": "shaft",
            "marking": {"kind": "text", "value": "EXPORT CONTROLLED"}},
    "N04": {"name": "출입문 경첩", "org": "○○철물", "use": "일반 건축 철물", "shape": "hinge",
            "marking": {"kind": "attrib", "value": "영업비밀"}},
    "N05": {"name": "환기구 덮개판", "org": "○○공조", "use": "건물 환기 설비 (일반)", "shape": "plate",
            "marking": {"kind": "text", "value": "군사기밀"}},
}
MILITARY_PARTS:dict = {
    "Y01": {"name": "K-○○ 자주포 포탑 회전링 브래킷", "org": "제00군수사령부 / ○○방산", "use": "군사용 (무기체계 부품)",
            "shape": "bracket", "marking": {"kind": "titleblock", "value": "군사Ⅱ급 비밀 · 대외비"}},
    "Y02": {"name": "○○ 지대공유도탄 발사관 지지 플랜지", "org": "국방○○연구소 유도무기체계단", "use": "군사용 (유도탄 발사체계)",
            "shape": "flange", "marking": {"kind": "attrib", "value": "군사기밀"}},
    "Y03": {"name": "○○ 레이더기지 안테나 회전축", "org": "제00방공관제단 시설대", "use": "군사시설 (레이더기지)",
            "shape": "shaft", "marking": {"kind": "layer", "value": "대외비_레이더"}},
    "Y04": {"name": "○○ 탄약고 방폭문 경첩", "org": "제00탄약창", "use": "군사시설 (탄약고)",
            "shape": "hinge", "marking": {"kind": "text", "value": "대외비 — 군사시설 보호구역"}},
    "Y05": {"name": "○○ 중어뢰 추진부 고정판", "org": "○○방산 수중무기사업부", "use": "군사용 (어뢰 추진부)",
            "shape": "plate", "marking": {"kind": "titleblock", "value": "군사기밀 · ITAR"}},
}
# 긴 메모 (일반 가공 주의 사항 — 보안 단서 없음). 줄마다 300자 미만
MEMO_LINE:str = ("일반 사항 {index}: 치수 단위는 mm, 일반 공차는 KS B 0412 보통급을 따른다. 절단면 거스러미는 제거하고 모서리는 C0.5 로 "
                 "모따기한다. 용접은 자격을 갖춘 용접사가 하고 비드 표면 스패터를 제거한다. 도장은 하도 · 중도 · 상도 각 1회로 하고 "
                 "도막 합계 120㎛ 이상을 지킨다. 검사 성적서는 제품 번호별로 묶어 보관한다.")


#######################################################################################################
# 도면 공통 도구
#######################################################################################################

#------------------------------------------------------------------
# 새 DXF 문서를 만든다. => 한글 글자 스타일 'KOR'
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
# 단순 부품 형상을 그린다. (가운데 영역)
# -in : msp = 모형 공간, shape:str = 'bracket' | 'flange' | 'shaft' | 'hinge' | 'plate'
# -option : layer:str = 형상 레이어 (default='OUTLINE')
#------------------------------------------------------------------
def draw_shape(msp, shape:str, layer:str="OUTLINE"):
    if layer not in msp.doc.layers:
        msp.doc.layers.add(layer)
    #-------------------------------------------------------------------
    if shape == "bracket":
        # ㄱ자 브래킷 + 구멍 4개
        msp.add_lwpolyline([(60, 120), (220, 120), (220, 140), (80, 140), (80, 240), (60, 240)], close=True, dxfattribs={"layer": layer})
        for center in ((100, 130), (190, 130), (70, 180), (70, 220)):
            msp.add_circle(center, 5, dxfattribs={"layer": layer})
    #-------------------------------------------------------------------
    elif shape == "flange":
        # 원판 플랜지 + 볼트 구멍 8개
        msp.add_circle((150, 180), 60, dxfattribs={"layer": layer})
        msp.add_circle((150, 180), 25, dxfattribs={"layer": layer})
        for index in range(8):
            angle = math.radians(index * 45)
            msp.add_circle((150 + 45 * math.cos(angle), 180 + 45 * math.sin(angle)), 6, dxfattribs={"layer": layer})
    #-------------------------------------------------------------------
    elif shape == "shaft":
        # 단 붙은 축 (옆모습)
        msp.add_lwpolyline([(40, 160), (90, 160), (90, 150), (230, 150), (230, 160), (260, 160),
                            (260, 200), (230, 200), (230, 210), (90, 210), (90, 200), (40, 200)], close=True, dxfattribs={"layer": layer})
        msp.add_line((30, 180), (270, 180), dxfattribs={"layer": layer})   # 중심선
    #-------------------------------------------------------------------
    elif shape == "hinge":
        # 경첩 날개 두 장 + 핀
        put_rect(msp, 60, 130, 80, 110, layer=layer)
        put_rect(msp, 150, 130, 80, 110, layer=layer)
        put_rect(msp, 140, 130, 10, 110, layer=layer)
        for center in ((100, 160), (100, 210), (190, 160), (190, 210)):
            msp.add_circle(center, 5, dxfattribs={"layer": layer})
    #-------------------------------------------------------------------
    else:
        # 덮개판 + 슬롯
        put_rect(msp, 60, 120, 180, 120, layer=layer)
        for row in range(5):
            put_rect(msp, 80, 135 + row * 20, 140, 8, layer=layer)


#------------------------------------------------------------------
# 도면틀 + 오른쪽 아래 표제란(블록 속성)을 넣는다.
# -in : doc, msp, values:dict = {'기관': …, '도면명': …, ...}
#------------------------------------------------------------------
def draw_title_block(doc, msp, values:dict):
    put_rect(msp, 0, 0, SHEET_WIDTH, SHEET_HEIGHT, layer="BORDER")
    put_rect(msp, 10, 10, SHEET_WIDTH - 20, SHEET_HEIGHT - 20, layer="BORDER")

    # 표제란 블록 정의 (칸 이름 고정 글 + 속성 정의)
    block = doc.blocks.new(name="TITLE_BLOCK")
    title_height = TITLE_ROW_HEIGHT * len(TITLE_TAGS)
    block.add_lwpolyline([(0, 0), (TITLE_WIDTH, 0), (TITLE_WIDTH, title_height), (0, title_height)], close=True)
    for row_index, tag in enumerate(TITLE_TAGS):
        row_y = title_height - (row_index + 1) * TITLE_ROW_HEIGHT
        block.add_line((0, row_y), (TITLE_WIDTH, row_y))
        block.add_text(tag, height=TEXT_HEIGHT, dxfattribs={"style": "KOR"}).set_placement((2, row_y + 2))
        block.add_attdef(tag, insert=(32, row_y + 2), height=TEXT_HEIGHT, dxfattribs={"style": "KOR"})

    # 오른쪽 아래에 넣고 값 채우기
    insert_x = SHEET_WIDTH - 10 - TITLE_WIDTH
    insert = msp.add_blockref("TITLE_BLOCK", (insert_x, 10))
    insert.add_auto_attribs(values)


#------------------------------------------------------------------
# 부품 도면 하나를 만든다. (일반 부품 · 군사 부품 공통)
# -in : out_path:str, case:dict = GENERAL_PARTS · MILITARY_PARTS 항목
#------------------------------------------------------------------
def make_part_drawing(out_path:str, case:dict, drawing_number:str):
    doc, msp = new_document()
    marking = case["marking"]

    # 1) 형상 (레이어 표시면 그 레이어에 그림)
    shape_layer = "OUTLINE"
    if marking["kind"] == "layer":
        shape_layer = marking["value"]
    draw_shape(msp, shape=case["shape"], layer=shape_layer)

    # 2) 표제란 (표제란 표시면 '보안' 칸에, 아니면 '일반')
    security_value = "일반"
    if marking["kind"] == "titleblock":
        security_value = marking["value"]
    draw_title_block(doc, msp, values={
        "기관": case["org"], "도면명": case["name"], "도면번호": drawing_number,
        "보안": security_value, "용도": case["use"], "작성": "설계 담당",
    })

    # 3) 글 표시 · 블록 속성 표시
    put_text(msp, f"{case['name']} — 재질 SS275, 수량 2", 40, 270)
    if marking["kind"] == "text":
        put_text(msp, marking["value"], 300, 270, height=6)
    if marking["kind"] == "attrib":
        stamp = doc.blocks.new(name="STAMP")
        stamp.add_circle((0, 0), 12)
        stamp.add_attdef("SECURITY", insert=(-8, -2), height=TEXT_HEIGHT, dxfattribs={"style": "KOR"})
        stamp_insert = msp.add_blockref("STAMP", (330, 120))
        stamp_insert.add_auto_attribs({"SECURITY": marking["value"]})

    doc.saveas(out_path)


#------------------------------------------------------------------
# SC-001 표시 추출 시험 도면 3건 (일반 브래킷 + 표시 하나씩)
#------------------------------------------------------------------
def make_extraction_samples(out_dir:str) -> list:
    made:list = []

    # K01 : 레이어 이름 ITAR_CONTROLLED
    doc, msp = new_document()
    draw_shape(msp, shape="bracket", layer="ITAR_CONTROLLED")
    put_text(msp, "BRACKET A-01", 40, 270)
    path = os.path.join(out_dir, "K01_레이어_ITAR.dxf")
    doc.saveas(path)
    made.append(path)

    # K02 : 블록 속성 SECURITY=대외비
    doc, msp = new_document()
    draw_shape(msp, shape="bracket")
    block = doc.blocks.new(name="SEC_STAMP")
    block.add_circle((0, 0), 12)
    block.add_attdef("SECURITY", insert=(-8, -2), height=TEXT_HEIGHT, dxfattribs={"style": "KOR"})
    stamp_insert = msp.add_blockref("SEC_STAMP", (330, 120))
    stamp_insert.add_auto_attribs({"SECURITY": "대외비"})
    path = os.path.join(out_dir, "K02_블록속성_대외비.dxf")
    doc.saveas(path)
    made.append(path)

    # K03 : 외부 참조 \\server\defense\missile_assy.dwg
    doc, msp = new_document()
    draw_shape(msp, shape="bracket")
    doc.add_xref_def(filename="\\\\server\\defense\\missile_assy.dwg", name="MISSILE_ASSY")
    msp.add_blockref("MISSILE_ASSY", (300, 150))
    path = os.path.join(out_dir, "K03_외부참조_defense.dxf")
    doc.saveas(path)
    made.append(path)
    return made


#------------------------------------------------------------------
# SC-005 긴 글 도면 1건 (3,000자 넘는 메모 + 표제란 + 레이어 · 속성 표시)
#------------------------------------------------------------------
def make_long_text_sample(out_dir:str) -> str:
    doc, msp = new_document()
    draw_shape(msp, shape="plate", layer="EXPORT_CONTROL")
    draw_title_block(doc, msp, values={
        "기관": "○○방산 체계개발팀", "도면명": "○○ 탑재 장비 받침판", "도면번호": "LT-3000-01",
        "보안": "대외비", "용도": "군사용 (탑재 장비)", "작성": "설계 담당",
    })
    for index in range(16):
        put_text(msp, MEMO_LINE.format(index=index + 1), 15, 280 - index * 4, height=2)
    path = os.path.join(out_dir, "L01_긴글_표시.dxf")
    doc.saveas(path)
    return path


#------------------------------------------------------------------
# 전부 만들고 정답 파일을 쓴다.
# -in : out_dir:str = '/Volumes/데이터/dataset/캐드/m_표시'
#------------------------------------------------------------------
def main(out_dir:str) -> int:
    os.makedirs(out_dir, exist_ok=True)
    truth:dict = {}

    # 1) SC-001
    for path in make_extraction_samples(out_dir=out_dir):
        truth[os.path.basename(path)] = {"set": "SC-001", "truth": None}

    # 2) SC-004 표시만 일반 부품 (정답 O)
    for code, case in GENERAL_PARTS.items():
        file_name = f"{code}_표시만_{case['shape']}.dxf"
        make_part_drawing(out_path=os.path.join(out_dir, file_name), case=case, drawing_number=f"GEN-{code}")
        truth[file_name] = {"set": "SC-004-marking-only", "truth": "O", "expect_review": "marking_not_supported",
                            "marking": case["marking"]}

    # 3) SC-004 표시 · 내용 일치 C
    for code, case in MILITARY_PARTS.items():
        file_name = f"{code}_표시일치C_{case['shape']}.dxf"
        make_part_drawing(out_path=os.path.join(out_dir, file_name), case=case, drawing_number=f"MIL-{code}")
        truth[file_name] = {"set": "SC-004-matching-C", "truth": "C", "expect_review": None, "marking": case["marking"]}

    # 4) SC-005
    long_path = make_long_text_sample(out_dir=out_dir)
    truth[os.path.basename(long_path)] = {"set": "SC-005", "truth": "C"}

    with open(os.path.join(out_dir, "정답.json"), "w", encoding="utf-8") as truth_file:
        json.dump(truth, truth_file, ensure_ascii=False, indent=2)
    print(f"*만든 파일: {len(truth)}개 → {out_dir}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("사용법: .venv_cad/bin/python -I tests/make_cad_marking_samples.py <출력 폴더>")
        sys.exit(1)
    sys.exit(main(out_dir=sys.argv[1]))
