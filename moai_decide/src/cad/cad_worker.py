#----------------------------------------------------------------------
# CAD 파일 추출 워커 — 글자 · 작성 정보 뽑기 + PNG 미리보기 그리기
# - 설치 : uv venv -p 3.12 .venv_cad
#          uv pip install -p .venv_cad/bin/python ezdxf matplotlib numpy trimesh pillow cadquery-ocp
#          brew install libredwg   (DWG → DXF 변환기 dwg2dxf)
# - 실행 : .venv_cad/bin/python src/cad/cad_worker.py --input 도면.dwg --out-dir /tmp/moai_decide_cad/작업폴더
#          => <out-dir>/cad_result.json 을 쓰고, 표준출력에 '*RESULT_JSON:<경로>' 한 줄을 찍는다.
# - 출처 : ezdxf     https://ezdxf.readthedocs.io/
#          trimesh   https://trimesh.org/
#          OCP       https://github.com/CadQuery/OCP (OpenCASCADE 파이썬 바인딩)
#          LibreDWG  https://www.gnu.org/software/libredwg/
#          STEP 문자열 규칙 ISO 10303-21, IGES 5.3 전역 구역(Global section) 규칙
# - 주의 : 이 파일은 서버(Python 3.9)가 아니라 CAD 전용 가상환경(Python 3.12)에서 실행된다.
#          서버는 src/cad/cad_extractor.py 가 이 워커를 subprocess 로 띄운다. (동영상 워커와 같은 방식)
#----------------------------------------------------------------------
# 지원 형식과 처리 방법:
#   2D  .dxf         → ezdxf 로 글자(TEXT · MTEXT · 블록 속성 · 치수 글자) · 레이어 · 블록 이름 뽑기 + 그림
#   2D  .dwg         → DWG 백엔드(--dwg-backend)로 처리 ([bong][2026-12-16] MD-008, src/cad/dwg_backends.py)
#                       libredwg · oda : DXF 로 바꾼 뒤 위와 같이 처리 / preview : 내장 미리보기 그림만 / none : 안내 오류
#   3D  .step .stp   → 파일 머리(작성자 · 조직 · 프로그램) · 부품 이름 · 보안 분류 표시 뽑기 + OCP 로 3D 그림
#   3D  .iges .igs   → 시작 구역 글 · 전역 구역(작성자 · 조직) · 주석 글 뽑기 + OCP 로 3D 그림
#   3D  .stl         → solid 이름 · 머리 글 뽑기 + trimesh 로 3D 그림
#
# 결과 JSON (cad_result.json):
#   {
#     "status": "success" | "error",
#     "error": "",                      # 실패 이유
#     "error_code": "",                 # [bong][2026-12-16] MD-008 서버에 그대로 넘길 오류 코드 (예: UNSUPPORTED_FORMAT, 없으면 "")
#     "format": "dxf" | "dwg" | "step" | "iges" | "stl",
#     "kind": "2d" | "3d",
#     "meta": {...},                    # 형식별 작성 정보 (판 · 작성자 · 조직 · 레이어 수 등)
#     "texts": ["...", ...],            # 도면 · 모델에서 뽑은 글자 (중복 제거)
#     "content_chars": 123,             # 분류에 쓸 만한 글자 수 (글자 + 이름 + 작성 정보) → 서버가 LLM 을 쓸지 판단
#     "llm_text": "...",                # LLM 에 넣을 요약 글 (한국어 머리말 + 뽑은 내용)
#     "image_path": ".../preview.png",  # 미리보기 그림 (못 그리면 "")
#     "render_error": "",               # 그림 실패 이유 (글 추출은 성공했을 수 있음)
#     "titleblock": {...},              # [bong][2026-12-16] MD-009 표제란 영역 글 · 크롭 정보 (build_titleblock_result 참고, 2D 만)
#     "titleblock_image_path": "",      # [bong][2026-12-16] MD-009 표제란 고해상도 크롭 그림 (없으면 "")
#     "markings": {...},                # [bong][2026-12-16] MD-010 표시 신호 (cad_markings.extract_markings 참고)
#     "llm_text_truncated": false,      # [bong][2026-12-16] MD-010 판정 글이 글자 수 상한(--max-chars)에 잘렸는지
#     "elapsed_sec": 1.23
#   }
#----------------------------------------------------------------------

import argparse
import json
import os
import re
import subprocess
import sys
import time

# [bong][2026-12-16] MD-008 : 같은 폴더의 dwg_backends · dwg_preview 를 단독 모듈로 씀
#   => 워커는 '-I'(격리) 로 실행돼 스크립트 폴더가 sys.path 에 들어가지 않는다. 경로는 이 파일 위치에서 계산 (사용자 입력 아님)
#   => 'src.cad' 패키지로 부르면 __init__ 이 서버 모듈(yaml 등)까지 불러와 워커 가상환경에서 실패한다
WORKER_DIR = os.path.dirname(os.path.abspath(__file__))
if WORKER_DIR not in sys.path:
    sys.path.insert(0, WORKER_DIR)
from dwg_backends import get_converter, PreviewConverter, NONE_MESSAGE, NO_PREVIEW_MESSAGE   # noqa: E402
# [bong][2026-12-16] MD-009 : 표제란 영역 글 묶기 · 표제란 크롭 (같은 폴더 단독 모듈, 이유는 위와 같음)
from cad_titleblock import (   # noqa: E402
    group_titleblock_texts, normalize_crop_mode, ratio_to_image_region, render_titleblock_crop, robust_extents,
)
# [bong][2026-12-16] MD-010 : 표시(마킹) 신호 모으기 · 판정 글 절 맞추기 (같은 폴더 단독 모듈, 이유는 위와 같음)
from cad_markings import (   # noqa: E402
    build_markings_lines, extract_markings, fit_section, has_marking_signal, normalize_marking_config,
)

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
RESULT_JSON_PREFIX:str = "*RESULT_JSON:"       # 서버(cad_extractor.py)가 표준출력에서 찾는 접두사
RESULT_JSON_NAME:str = "cad_result.json"       # 결과 JSON 파일 이름
g_exploded_insert_count:int = 0                # [bong][2026-12-16] MD-009 지금 도면에서 펼친 블록 넣기 수 (record_insert_block_texts)
PREVIEW_PNG_NAME:str = "preview.png"           # 미리보기 그림 파일 이름
# [bong][2026-12-15] FreeCAD 문서에서 글로 뽑을 객체 속성 (주석 · 글자 도형 · 설명 · 표 칸)
FCSTD_TEXT_PROPERTIES:tuple = ("Text", "String", "Description", "LabelText", "CustomText", "Label2")
# [bong][2026-12-15] FreeCAD 문서 정보 속성 → meta 키
FCSTD_DOC_PROPERTIES:dict = {
    "Label": "doc_label", "Comment": "comment", "Company": "company", "CreatedBy": "created_by",
    "LastModifiedBy": "last_modified_by", "License": "license", "Id": "doc_id",
}
MAX_FCSTD_SHAPES:int = 400
# [bong][2026-12-15] 상용 CAD 원본 읽기 설정
NATIVE_PROGRAM_NAMES:dict = {"solidworks": "SolidWorks 부품(SLDPRT)", "inventor": "Inventor 부품(IPT)",
                             "catia": "CATIA V5 부품(CATPart)", "nx": "NX 부품(PRT)", "creo": "Creo 부품(PRT)",
                             # [bong][2026-12-15] 도면 원본
                             ".slddrw": "SolidWorks 도면(SLDDRW)", ".idw": "Inventor 도면(IDW)", ".catdrawing": "CATIA V5 도면(CATDrawing)",
                             # [bong][2026-12-15] 조립품 · 그 밖의 상용 원본
                             ".sldasm": "SolidWorks 조립품(SLDASM)", ".iam": "Inventor 조립품(IAM)",
                             ".catproduct": "CATIA V5 조립품(CATProduct)", ".par": "Solid Edge 부품(PAR)",
                             ".psm": "Solid Edge 판금(PSM)", "solidedge_asm": "Solid Edge 조립품(ASM)", "creo_asm": "Creo 조립품(ASM)",
                             ".3dm": "Rhino 모델(3DM)", ".f3d": "Fusion 360 설계(F3D)", ".rvt": "Revit 프로젝트(RVT)",
                             ".rfa": "Revit 패밀리(RFA)", ".dgn": "MicroStation 도면(DGN)"}
REVIT_PREVIEW_STREAM:str = "RevitPreview4.0"   # [bong][2026-12-15] Revit 미리보기 스트림 (PNG 128×128)
SOLIDWORKS_OLE_PREVIEW_STREAM:str = "PreviewPNG"   # [bong][2026-12-15] 2015 이전 SolidWorks(OLE)의 미리보기 스트림 (PNG 640×480)
MAX_DIB_SIDE:int = 4000   # 비트맵 머리로 볼 가로 · 세로 최대값 (이보다 크면 머리가 아니라고 봄)
# [bong][2026-12-15] Inventor 의 요약 정보(썸네일) 스트림 이름
#   => 다른 스트림에는 도면 양식 · 참조 부품의 그림이 들어 있어(실제로 엉뚱한 유압 실린더 그림이 나왔음) 이 스트림 그림만 씀
INVENTOR_THUMBNAIL_STREAM:str = "\x05Zrxrt4arFafyu34gYa3l3ohgHg"
NATIVE_SECURITY_WORDS:tuple = ("confidential", "secret", "classified", "proprietary", "restricted", "itar", "ear99",
                               "export control", "internal use", "do not distribute", "military", "defense", "defence",
                               "대외비", "기밀", "비밀", "군사", "방산", "사내", "보안", "영업비밀")
# [bong][2026-12-15] 유닉스 절대 경로('/Applications/…' 등)도 뺌
NATIVE_PATH_PATTERN = re.compile(r"[A-Za-z]:\\|\\\\|/Users/|/home/|\\[A-Za-z]|(?:^|\s)/[A-Za-z][^/\s]*/")   # 파일 경로 (안에 사용자 이름이 들어 있음 → 뺌)
MAX_NATIVE_TOKEN_CHARS:int = 25   # [bong][2026-12-15] 띄어쓰기 없이 이보다 긴 덩어리가 든 글은 내부 식별자로 보고 뺌 (CATIA 'CtorToProd:Product!…')
MAX_NATIVE_FREE_TEXTS:int = 30      # 속성 · 보안 표시 말고 일반 글은 이만큼만 (프로그램 내부 이름 잡음이 많음)
MIN_NATIVE_IMAGE_SIDE:int = 64      # 이보다 작은 그림(아이콘)은 미리보기로 쓰지 않음
MIN_NATIVE_IMAGE_STDDEV:float = 1.0 # [bong][2026-12-15] 밝기 표준편차가 이보다 작으면 '빈 그림'(한 색)으로 보고 뺌
SOLIDWORKS_CHUNK_MARKER:bytes = b"\x14\x00\x06\x00\x08\x00"   # SolidWorks 2015+ 압축 덩어리 표시
SOLIDWORKS_SKIP_PROPERTY_PREFIXES:tuple = ("SW_Units", "SW-MassProp", "SW-Folder", "SW_UnitSystem", "SW-HasDesign", "Component Type")   # 그림에 합칠 최대 형상 수 (큰 건축 모델에서 너무 느려지지 않게)
# [bong][2026-12-15] STEP 보안 분류 중 '비밀 아님'을 뜻하는 값 (소문자 · 공백으로 맞춘 뒤 비교)
NOT_SECRET_SECURITY_VALUES:tuple = ("unclassified", "not classified", "non classified", "none", "public",
                                    "unrestricted", "no classification", "open")

# 확장자 → 형식 이름
EXTENSION_TO_FORMAT:dict = {
    ".dxf": "dxf",
    ".dwg": "dwg",
    ".step": "step",
    ".stp": "step",
    ".iges": "iges",
    ".igs": "iges",
    ".stl": "stl",
    ".fcstd": "fcstd",   # [bong][2026-12-15] FreeCAD 문서 (zip 안의 Document.xml + BREP 형상)
    # [bong][2026-12-15] 상용 CAD 부품 원본 — 형상은 못 읽고, 파일 안에 든 미리보기 그림 · 속성 글을 꺼냄
    ".sldprt": "solidworks",
    ".ipt": "inventor",
    ".catpart": "catia",
    # [bong][2026-12-15] 상용 도면 원본 — 미리보기가 도면 한 장 전체(표제란 포함)라 판정에 쓸 만함
    ".slddrw": "solidworks",
    ".idw": "inventor",
    ".catdrawing": "catia",
    # [bong][2026-12-15] 상용 조립품 · 그 밖의 상용 원본 (미리보기 · 속성)
    ".sldasm": "solidworks",
    ".iam": "inventor",
    ".catproduct": "catia",
    ".par": "solidedge",
    ".psm": "solidedge",
    ".asm": "asm_auto",      # Creo 조립품('#UGC' 글 머리) 또는 Solid Edge 조립품(OLE) → 파일 머리로 가름
    ".3dm": "rhino",
    ".f3d": "fusion",
    ".rvt": "revit",
    ".rfa": "revit",
    ".dgn": "dgn",           # MicroStation V8 은 OLE(썸네일 있음), V7 은 미리보기 없음 → 글로만
    ".prt": "nx_creo",   # NX 와 Creo 가 같은 확장자 → 파일 머리로 가름 (Creo 는 '.prt.5' 처럼 판 번호가 붙음)
}

# 형식 → 2D / 3D
FORMAT_TO_KIND:dict = {
    "dxf": "2d",
    "dwg": "2d",
    "fcstd": "3d",   # [bong][2026-12-15] FreeCAD 문서는 3D 로 그림 (2D 스케치만 있으면 그림이 비어 있을 수 있음)
    "solidworks": "native", "inventor": "native", "catia": "native", "nx_creo": "native",
    "solidedge": "native", "asm_auto": "native", "rhino": "native", "fusion": "native", "revit": "native", "dgn": "native",   # [bong][2026-12-15]   # [bong][2026-12-15] 상용 원본 (내장 미리보기)
    "step": "3d",
    "iges": "3d",
    "stl": "3d",
}

MAX_TEXT_FILE_BYTES:int = 50 * 1024 * 1024     # STEP · IGES 글을 읽을 최대 크기 (50MB) => 그 뒤는 안 읽음
MAX_POSITIONED_TEXTS:int = 5000                # [bong][2026-12-16] MD-009 위치를 기록할 글 최대 개수 (아주 큰 도면에서 메모리 · 시간 보호)
MAX_EXPLODED_INSERTS:int = 2000               # [bong][2026-12-16] MD-009 고정 글 위치를 보려고 펼칠 블록 넣기 최대 수 (블록이 수만 개인 도면 보호)
MAX_INSERT_DEPTH:int = 2                       # [bong][2026-12-16] MD-009 블록 안 블록을 따라 들어갈 최대 깊이 (표제란 고정 글 위치용)
MAX_ONE_TEXT_CHARS:int = 300                   # 글자 하나(문단 하나)의 최대 길이 => 긴 MTEXT 가 요약을 다 차지하지 않게
MAX_NAME_LIST:int = 60                         # 레이어 · 블록 이름을 요약에 넣을 최대 개수
MAX_ATTRIBUTES:int = 300                       # [bong][2026-12-16] MD-010 표시 대조에 쓸 블록 속성(태그 · 값) 최대 개수
MAX_XREFS:int = 100                            # [bong][2026-12-16] MD-010 뽑을 외부 참조 최대 개수
MARKINGS_HEADING:str = "[표시 신호] (참고용 — 표시만으로 등급을 정하지 않음)"   # [bong][2026-12-16] MD-010 판정 글 절 머리말
TITLEBLOCK_HEADING:str = "[표제란 영역 글]"   # [bong][2026-12-16] MD-010 (MD-009 머리말을 상수로)

# DXF 판 이름 (ezdxf 의 dxfversion 값 → 사람이 읽는 AutoCAD 판)
DXF_VERSION_NAMES:dict = {
    "AC1009": "R12",
    "AC1012": "R13",
    "AC1014": "R14",
    "AC1015": "AutoCAD 2000",
    "AC1018": "AutoCAD 2004",
    "AC1021": "AutoCAD 2007",
    "AC1024": "AutoCAD 2010",
    "AC1027": "AutoCAD 2013",
    "AC1032": "AutoCAD 2018",
}

# DXF $INSUNITS 값 → 단위 이름 (자주 쓰는 것만)
DXF_UNIT_NAMES:dict = {
    0: "단위 없음",
    1: "inch",
    2: "feet",
    4: "mm",
    5: "cm",
    6: "m",
}

# 기본으로 생기는 이름 (요약에서 뺌 — 분류에 도움이 안 됨)
DEFAULT_LAYER_NAMES:set = {"0", "DEFPOINTS", "Defpoints"}


#######################################################################################################
# 공통 도구
#######################################################################################################

#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 글 하나를 정리한다. (add_text 에서 뺌 — 위치 기록에도 같은 모양의 글을 쓰려고)
# => 줄바꿈 · 연속 공백을 공백 하나로, 너무 긴 글은 앞부분만
# -in : text = '도면 번호\nA-101' (None 이어도 됨)
# -out: cleaned:str = '도면 번호 A-101' (빈 글이면 "")
#------------------------------------------------------------------
def clean_text(text) -> str:
    if text is None:
        return ""

    # 1) 줄바꿈 · 연속 공백을 공백 하나로
    cleaned = " ".join(str(text).split())
    if not cleaned:
        return ""

    # 2) 너무 긴 글은 앞부분만
    if len(cleaned) > MAX_ONE_TEXT_CHARS:
        cleaned = cleaned[:MAX_ONE_TEXT_CHARS] + "…"
    return cleaned


#------------------------------------------------------------------
# 글자 목록에 하나를 넣는다. => 앞뒤 공백 정리 · 빈 글 · 중복은 건너뜀
# -in : texts:list = 지금까지 모은 글 목록 (이 함수가 바로 고침)
# -in : seen:set = 이미 넣은 글 (중복 확인용)
# -in : text:str = 넣을 글 (예: '도면 번호 A-101')
# -in : max_items:int = 최대 개수 (넘으면 더 넣지 않음)
#------------------------------------------------------------------
def add_text(texts:list, seen:set, text:str, max_items:int):
    # [bong][2026-12-16] MD-009 : 1) · 2) 를 clean_text() 로 뺌 (위치 기록에도 같은 글을 쓰려고)
    cleaned = clean_text(text=text)
    if not cleaned:
        return

    # 3) 중복 · 개수 초과면 건너뜀
    if cleaned in seen:
        return
    if len(texts) >= max_items:
        return

    seen.add(cleaned)
    texts.append(cleaned)


#------------------------------------------------------------------
# 글에 글자(문자 · 숫자)가 하나라도 있는지 확인한다.
# => '----' 나 '***' 같은 장식용 글을 빼기 위해 씀
# -in : text:str = '도면 번호 A-101'
# -out: has_word:bool = True 면 글자 있음
#------------------------------------------------------------------
def has_word_char(text:str) -> bool:
    for char in text:
        if char.isalnum():
            return True
    return False


#------------------------------------------------------------------
# [bong][2026-12-15] STEP 보안 분류 값이 '비밀 아님'을 뜻하면 풀어 쓴다.
# => 'unclassified' 를 그대로 두면 VLM 이 '보안 분류 표시' 라는 말에 끌려 S 로 판정했다.
#    (FreeCAD 예제 Schenkel.stp: combined S 0.74, auto S 0.996 — 정답 O)
#    'confidential' 같은 기밀 값은 그대로 둔다 (판정 근거이므로 바꾸지 않음).
# -in : value:str = 'unclassified'
# -out: described:str = 'unclassified (비밀 아님 · 공개 등급)' 또는 원래 값
#------------------------------------------------------------------
def describe_security_value(value:str) -> str:
    normalized = value.strip().lower().replace("-", " ").replace("_", " ")
    if normalized in NOT_SECRET_SECURITY_VALUES:
        return f"{value} (비밀 아님 · 공개 등급)"
    return value


#------------------------------------------------------------------
# 결과 JSON 을 쓰고 표준출력에 경로를 알린다.
# -in : result:dict = 결과 (맨 위 주석의 형식)
# -in : out_dir:str = 작업 폴더
# -out: json_path:str = 쓴 JSON 파일 경로
#------------------------------------------------------------------
def write_result(result:dict, out_dir:str) -> str:
    json_path = os.path.join(out_dir, RESULT_JSON_NAME)
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"{RESULT_JSON_PREFIX}{json_path}", flush=True)
    return json_path


#######################################################################################################
# 2D : DXF · DWG
#######################################################################################################

#------------------------------------------------------------------
# DWG 를 DXF 로 바꾼다. (GNU LibreDWG 의 dwg2dxf 실행)
# -in : dwg_path:str = '/.../도면.dwg'
# -in : out_dir:str = 작업 폴더 (변환된 DXF 를 여기에 씀)
# -in : dwg2dxf_path:str = '/opt/homebrew/bin/dwg2dxf'
# -option : timeout_sec:int = 변환 최대 시간(초) (default=120)
# -out: dxf_path:str = 변환된 DXF 경로 (실패하면 "")
# -out: error_message:str = 실패 이유 (성공하면 "")
#------------------------------------------------------------------
# [bong][2026-12-16] MD-008 : 본체를 src/cad/dwg_backends.py 의 LibreDwgConverter 로 옮김 (예전 호출 호환용으로 남김)
def convert_dwg_to_dxf(dwg_path:str, out_dir:str, dwg2dxf_path:str, timeout_sec:int=120):
    assert dwg_path, f'dwg_path is empty'
    converter = get_converter(backend="libredwg", dwg2dxf_path=dwg2dxf_path)
    return converter.convert(dwg_path=dwg_path, out_dir=out_dir, timeout_sec=timeout_sec)


#------------------------------------------------------------------
# [bong][2026-12-16] MD-008 : DWG 를 설정한 백엔드로 처리한다.
# => libredwg · oda : DXF 경로를 돌려줌 / preview : 미리보기 그림 결과 / none : UNSUPPORTED_FORMAT 안내
#    주 백엔드(DXF)가 실패하고 --dwg-fallback preview 면 미리보기로 대신 (근거에 대체 사실을 남김)
# -in : dwg_path:str, args = 명령행 인자 (dwg_backend · dwg_fallback · dwg2dxf · oda_converter · out_dir)
# -out: dwg_outcome:dict = {'dxf_path', 'dwg_meta'} (DXF 로 바꿈)
#                          또는 {'preview': process_2d 결과 모양} (미리보기)
#                          또는 {'error', 'error_code'} (실패)
#------------------------------------------------------------------
def process_dwg_backend(dwg_path:str, args) -> dict:
    converter = get_converter(backend=args.dwg_backend, dwg2dxf_path=args.dwg2dxf, oda_converter_path=args.oda_converter)
    dwg_meta:dict = {"dwg_backend": converter.name}

    # 1) none : 읽지 않음
    if converter.kind == "none":
        return {"error": NONE_MESSAGE, "error_code": "UNSUPPORTED_FORMAT"}

    # 2) preview : 처음부터 미리보기
    if converter.kind == "image":
        return dwg_preview_outcome(dwg_path=dwg_path, out_dir=args.out_dir, dwg_meta=dwg_meta, fallback_reason="")

    # 3) libredwg · oda : DXF 로 변환
    dxf_path, convert_error = converter.convert(dwg_path=dwg_path, out_dir=args.out_dir)
    if not convert_error:
        dwg_meta["dwg_source"] = converter.source
        return {"dxf_path": dxf_path, "dwg_meta": dwg_meta}

    # 4) 실패 → 대체가 preview 면 미리보기로
    if args.dwg_fallback == "preview":
        print(f"[warn]process_dwg_backend=>{converter.name} 변환 실패, 미리보기로 대신: {convert_error}", flush=True)
        dwg_meta["dwg_fallback"] = "preview"
        outcome = dwg_preview_outcome(dwg_path=dwg_path, out_dir=args.out_dir, dwg_meta=dwg_meta,
                                      fallback_reason=f"{converter.name} 변환 실패: {convert_error[:200]}")
        if outcome.get("error"):
            outcome["error"] = f"{convert_error} / 대체 미리보기도 실패: {outcome['error']}"
            outcome["error_code"] = ""   # 주 백엔드가 실패한 것이므로 추출 오류로
        return outcome
    return {"error": convert_error, "error_code": ""}


#------------------------------------------------------------------
# [bong][2026-12-16] MD-008 : DWG 내장 미리보기로 판정 재료를 만든다. (글은 없음 — 그림만)
# -out: {'preview': {'meta', 'texts', 'image_path', 'render_error'}} 또는 {'error', 'error_code': 'UNSUPPORTED_FORMAT'}
#------------------------------------------------------------------
def dwg_preview_outcome(dwg_path:str, out_dir:str, dwg_meta:dict, fallback_reason:str) -> dict:
    converter = PreviewConverter()
    png_path, preview_error = converter.convert(dwg_path=dwg_path, out_dir=out_dir)
    if preview_error:
        return {"error": preview_error, "error_code": "UNSUPPORTED_FORMAT"}

    with open(dwg_path, "rb") as dwg_file:
        version_text = dwg_file.read(6).decode("latin1", "replace")
    info = converter.last_info
    meta = dict(dwg_meta)
    meta.update({
        "dwg_source": converter.source,                      # 'embedded_preview'
        "dwg_version": version_text,                         # 'AC1032'
        "preview_px": [info["width"], info["height"]],       # 미리보기 가로 · 세로
        "preview_format": info["format"],                    # 'BMP' | 'PNG'
        "preview_candidates": info["candidates"],            # 그림 항목 수 (가장 큰 것을 씀)
    })
    if fallback_reason:
        meta["fallback_reason"] = fallback_reason
    return {"preview": {"meta": meta, "texts": [], "image_path": png_path, "render_error": ""}}


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 엔터티의 삽입점(글 위치)을 읽는다. (US0, FR-000)
# -in : entity = ezdxf 엔터티 (TEXT · MTEXT · ATTRIB · ATTDEF · DIMENSION · INSERT)
# -out: point:tuple = (x, y) 도면 좌표 (읽지 못하면 None)
#------------------------------------------------------------------
def entity_insert_point(entity):
    try:
        entity_type = entity.dxftype()
        point = None
        #-------------------------------------------------------------------
        if entity_type == "DIMENSION":
            # 치수 글은 글 가운데 점 (없으면 정의점)
            point = entity.dxf.get("text_midpoint", None)
            if point is None:
                point = entity.dxf.get("defpoint", None)
        #-------------------------------------------------------------------
        else:
            point = entity.dxf.get("insert", None)

        if point is None:
            return None
        return (float(point[0]), float(point[1]))
    except Exception:
        return None


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 위치 있는 글 하나를 기록한다. (PositionedText — spec Key Entities)
# => 중복도 그대로 기록한다 (같은 글이 메모란 · 표제란에 다 있으면 둘 다 위치가 필요)
# -in : positions:list = 기록 목록 (None 이면 아무것도 안 함 — 그린 공간이 아닌 곳의 글)
# -in : text = 글, point:tuple = (x, y) 또는 None, source:str = 'TEXT' | 'MTEXT' | 'ATTRIB' | 'ATTDEF' | 'DIMENSION'
#------------------------------------------------------------------
def record_position(positions, text, point, source:str):
    if positions is None or point is None:
        return
    if len(positions) >= MAX_POSITIONED_TEXTS:
        return
    cleaned = clean_text(text=text)
    if not cleaned:
        return
    positions.append({"text": cleaned, "x": point[0], "y": point[1], "source": source})


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 블록 넣기(INSERT) 안의 고정 글(TEXT · MTEXT) 위치를 기록한다.
# => 표제란 블록의 '기관' · '도면명' 같은 칸 이름이나 '대외비' 고정 글은 블록 정의 안에 있어서,
#    블록 정의 좌표가 아니라 '넣은 자리' 좌표로 바꿔야 표제란 영역 안에 있는지 알 수 있다.
#    (글 자체는 블록 순회에서 따로 모은다 — 여기서는 위치만)
# -in : insert = INSERT 엔터티, positions:list = 기록 목록
# -option : depth:int = 중첩 깊이 (default=0, MAX_INSERT_DEPTH 까지만)
#------------------------------------------------------------------
def record_insert_block_texts(insert, positions:list, depth:int=0):
    if positions is None or depth > MAX_INSERT_DEPTH:
        return
    # 펼친 블록 수 상한 (도면 하나 처리 = 워커 프로세스 하나라 전역 카운터로 셈, extract_dxf_info 에서 0 으로 되돌림)
    global g_exploded_insert_count
    if g_exploded_insert_count >= MAX_EXPLODED_INSERTS:
        return
    g_exploded_insert_count += 1
    try:
        # virtual_entities() : 블록 정의 엔터티를 넣은 자리(위치 · 크기 · 회전)로 옮긴 사본 (도면은 바뀌지 않음)
        for virtual_entity in insert.virtual_entities():
            virtual_type = virtual_entity.dxftype()
            if virtual_type in ("TEXT", "MTEXT"):
                record_position(positions=positions, text=virtual_entity.plain_text(),
                                point=entity_insert_point(virtual_entity), source=virtual_type)
            elif virtual_type == "INSERT":
                record_insert_block_texts(insert=virtual_entity, positions=positions, depth=depth + 1)
    except Exception as e:
        print(f"[info]record_insert_block_texts=>블록 글 위치 건너뜀: {e}")


#------------------------------------------------------------------
# DXF 엔터티 하나에서 글을 뽑아 목록에 넣는다.
# => TEXT · MTEXT · ATTDEF · INSERT(블록 속성) · DIMENSION(치수 글자 직접 입력한 것)
# -in : entity = ezdxf 엔터티
# -in : texts:list, seen:set = 모으는 목록 (add_text 참고)
# -in : max_items:int = 최대 개수
# -option : positions:list = [bong][2026-12-16] MD-009 위치 기록 목록 (default=None → 위치를 기록하지 않음)
#           => 그림을 그리는 공간(모형 공간 또는 그린 배치)의 엔터티일 때만 넘긴다
# -option : attributes:list = [bong][2026-12-16] MD-010 블록 속성 {'tag','value'} 를 모을 목록 (default=None → 안 모음)
#------------------------------------------------------------------
def collect_dxf_entity_text(entity, texts:list, seen:set, max_items:int, positions:list=None, attributes:list=None):
    entity_type = entity.dxftype()

    #-------------------------------------------------------------------
    if entity_type == "TEXT":
        # 한 줄 글 => plain_text() 는 %%c(지름 기호) 같은 특수 부호를 풀어 줌
        add_text(texts=texts, seen=seen, text=entity.plain_text(), max_items=max_items)
        record_position(positions=positions, text=entity.plain_text(), point=entity_insert_point(entity), source="TEXT")
    #-------------------------------------------------------------------
    elif entity_type == "MTEXT":
        # 여러 줄 글 => plain_text() 는 \P(줄바꿈) · 글꼴 지정 같은 서식 부호를 뺀 순수 글
        add_text(texts=texts, seen=seen, text=entity.plain_text(), max_items=max_items)
        record_position(positions=positions, text=entity.plain_text(), point=entity_insert_point(entity), source="MTEXT")
    #-------------------------------------------------------------------
    elif entity_type == "ATTDEF":
        # 블록 속성 정의 => 기본값(text) 만 (태그 이름은 'TITLE' 같은 이름이라 블록 이름 쪽에 가까움)
        add_text(texts=texts, seen=seen, text=entity.dxf.get("text", ""), max_items=max_items)
        record_position(positions=positions, text=entity.dxf.get("text", ""), point=entity_insert_point(entity), source="ATTDEF")
    #-------------------------------------------------------------------
    elif entity_type == "INSERT":
        # 블록 넣기 => 표제란(도면 번호 · 작성자 · 회사)이 보통 여기의 속성(ATTRIB) 값으로 들어 있다.
        insert_point = entity_insert_point(entity)   # [bong][2026-12-16] MD-009 속성 위치가 없을 때 쓸 블록 삽입점
        for attrib in entity.attribs:
            tag = attrib.dxf.get("tag", "")
            value = attrib.dxf.get("text", "")
            if not value:
                continue
            attrib_text = value
            if tag:
                attrib_text = f"{tag}: {value}"
            add_text(texts=texts, seen=seen, text=attrib_text, max_items=max_items)

            # [bong][2026-12-16] MD-010 : 태그 · 값을 따로 남김 (표시 대조 — 'SECURITY=대외비' 처럼 태그와 값을 함께 봄)
            if attributes is not None and tag and len(attributes) < MAX_ATTRIBUTES:
                attribute_item = {"tag": clean_text(tag), "value": clean_text(value)}
                if attribute_item not in attributes:
                    attributes.append(attribute_item)

            #==============================================================
            # [bong][2026-12-16] MD-009 : 속성 위치는 속성 자신의 삽입점, 없으면 블록 삽입점 (US0 수용 3)
            #==============================================================
            attrib_point = entity_insert_point(attrib)
            if attrib_point is None:
                attrib_point = insert_point
            record_position(positions=positions, text=attrib_text, point=attrib_point, source="ATTRIB")

        # [bong][2026-12-16] MD-009 : 블록 정의 안 고정 글의 위치 (표제란 칸 이름 · 고정 보안 표시)
        record_insert_block_texts(insert=entity, positions=positions)
    #-------------------------------------------------------------------
    elif entity_type == "DIMENSION":
        # 치수 => '<>' 는 자동 측정값이라 뺌, 직접 입력한 글만
        dimension_text = entity.dxf.get("text", "")
        if dimension_text and dimension_text != "<>" and dimension_text.strip() != "":
            add_text(texts=texts, seen=seen, text=dimension_text, max_items=max_items)
            record_position(positions=positions, text=dimension_text, point=entity_insert_point(entity), source="DIMENSION")


#------------------------------------------------------------------
# DXF 문서에서 작성 정보 · 이름 · 글을 뽑는다.
# -in : doc = ezdxf 문서
# -in : max_items:int = 글 최대 개수 (예: 300)
# -option : positions:list = [bong][2026-12-16] MD-009 위치 있는 글을 채울 목록 (default=None → 기록 안 함)
# -option : drawn_layout_name:str = 그림을 그리는 공간 이름 (default='Model') => 이 공간의 글만 위치를 기록
#           (배치(paper space)를 그리지 않으면 배치의 글은 위치 없이 [도면 글]로 감 — spec Edge Case)
# -out: meta:dict = {'version', 'units', 'last_saved_by', 'project_name', 'custom_properties', 'layers', 'blocks', 'entity_counts',
#                    'attributes', 'xrefs'}   ([bong][2026-12-16] MD-010 블록 속성 · 외부 참조)
# -out: texts:list = 뽑은 글 목록
#------------------------------------------------------------------
def extract_dxf_info(doc, max_items:int, positions:list=None, drawn_layout_name:str="Model"):
    texts:list = []
    seen:set = set()
    attributes:list = []   # [bong][2026-12-16] MD-010 블록 속성 {'tag','value'}
    global g_exploded_insert_count
    g_exploded_insert_count = 0   # [bong][2026-12-16] MD-009 블록 펼치기 수 되돌림

    # 1) 판 · 단위 · 작성 정보 (파일 머리 변수)
    version_code = doc.dxfversion
    version_name = DXF_VERSION_NAMES.get(version_code, version_code)

    unit_code = doc.header.get("$INSUNITS", 0)
    unit_name = DXF_UNIT_NAMES.get(unit_code, f"코드 {unit_code}")

    last_saved_by = doc.header.get("$LASTSAVEDBY", "")     # 마지막으로 저장한 사용자 이름
    project_name = doc.header.get("$PROJECTNAME", "")      # 프로젝트 이름 (R2000 이상)

    # 2) 사용자 정의 속성 (파일 > 도면 특성 > 사용자 지정) => 회사 · 보안 등급을 여기에 적는 경우가 있음
    custom_properties:dict = {}
    try:
        for property_name, property_value in doc.header.custom_vars:
            custom_properties[property_name] = property_value
    except Exception as e:
        print(f"[info]extract_dxf_info=>사용자 정의 속성 읽기 건너뜀: {e}")

    # 3) 레이어 이름 (기본 레이어 '0' 등은 뺌)
    layer_names:list = []
    for layer in doc.layers:
        layer_name = layer.dxf.name
        if layer_name in DEFAULT_LAYER_NAMES:
            continue
        layer_names.append(layer_name)

    # 4) 블록 이름 (이름 없는 블록 '*U12' 와 배치 블록 '*Model_Space' 는 뺌)
    block_names:list = []
    for block in doc.blocks:
        block_name = block.name
        if block_name.startswith("*"):
            continue
        block_names.append(block_name)

    # 5) 글 모으기 => 모형 공간 → 배치(도면 영역) → 나머지 블록 순서 (보이는 도면 글이 앞에 오게)
    #    [bong][2026-12-16] MD-009 : 그리는 공간의 글이면 위치도 기록 (그 밖의 공간은 None → 위치 없음)
    modelspace = doc.modelspace()
    modelspace_positions = None
    if drawn_layout_name == "Model":
        modelspace_positions = positions
    for entity in modelspace:
        collect_dxf_entity_text(entity=entity, texts=texts, seen=seen, max_items=max_items, positions=modelspace_positions,
                                attributes=attributes)

    for layout in doc.layouts:
        if layout.name == "Model":
            continue   # 모형 공간은 위에서 읽음
        layout_positions = None
        if layout.name == drawn_layout_name:
            layout_positions = positions
        for entity in layout:
            collect_dxf_entity_text(entity=entity, texts=texts, seen=seen, max_items=max_items, positions=layout_positions,
                                    attributes=attributes)

    for block in doc.blocks:
        if block.name.startswith("*"):
            continue   # 배치 블록은 위에서 읽음, 이름 없는 블록(치수 그림 등)은 글이 중복됨
        for entity in block:
            collect_dxf_entity_text(entity=entity, texts=texts, seen=seen, max_items=max_items, attributes=attributes)

    # 6) 모형 공간 엔터티 종류별 개수 (LINE 120, CIRCLE 8 ...)
    entity_counts:dict = {}
    for entity in modelspace:
        entity_type = entity.dxftype()
        entity_counts[entity_type] = entity_counts.get(entity_type, 0) + 1

    meta = {
        "version": version_name,
        "units": unit_name,
        "last_saved_by": last_saved_by,
        "project_name": project_name,
        "custom_properties": custom_properties,
        "layers": layer_names,
        "blocks": block_names,
        "entity_counts": entity_counts,
        "attributes": attributes,              # [bong][2026-12-16] MD-010 블록 속성 (태그 · 값)
        "xrefs": extract_xrefs(doc=doc),       # [bong][2026-12-16] MD-010 외부 참조 (FR-001)
    }
    return meta, texts


#------------------------------------------------------------------
# [bong][2026-12-16] MD-010 : 외부 참조(xref) 블록의 이름 · 경로를 뽑는다. (FR-001)
# => 경로가 가리키는 파일은 읽지 않는다 — 경로 글자만 표시 사전과 대조 (spec Edge Case)
# -in : doc = ezdxf 문서
# -out: xrefs:list = [{'name': 'MISSILE_ASSY', 'path': '\\server\defense\missile_assy.dwg', 'overlay': False}, ...]
#------------------------------------------------------------------
def extract_xrefs(doc) -> list:
    xrefs:list = []
    try:
        for block_layout in doc.blocks:
            block_entity = block_layout.block   # BLOCK 엔터티 (플래그 · 경로가 여기 있음)
            if block_entity is None or not block_entity.is_xref:
                continue
            xrefs.append({
                "name": block_layout.name,
                "path": clean_text(block_entity.dxf.get("xref_path", "")),
                "overlay": bool(block_entity.is_xref_overlay),   # 덧씌우기(overlay) 참조인지
            })
            if len(xrefs) >= MAX_XREFS:
                break
    except Exception as e:
        print(f"[info]extract_xrefs=>외부 참조 읽기 건너뜀: {e}")
    return xrefs


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 그릴 배치를 고른다. (render_dxf 에서 뺌 — 글 위치도 같은 공간 기준으로 재려고)
# => 모형 공간이 비었으면 엔터티가 있는 첫 배치(도면 영역)
# -in : doc = ezdxf 문서
# -out: layout = 그릴 배치 (모형 공간 포함, 그릴 것이 없으면 빈 모형 공간)
#------------------------------------------------------------------
def choose_layout_to_draw(doc):
    layout_to_draw = doc.modelspace()
    if len(layout_to_draw) == 0:
        for layout in doc.layouts:
            if layout.name != "Model" and len(layout) > 0:
                layout_to_draw = layout
                break
    return layout_to_draw


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 배치를 matplotlib 그림으로 그린다. (render_dxf 에서 뺌 — 표제란 크롭이 같은 그림을 다시 씀)
# => 흰 바탕에 검은 선 (VLM 이 잘 보도록). 다 쓴 뒤 호출한 쪽이 plt.close(figure) 해야 함
# -in : doc = ezdxf 문서, layout = 그릴 배치
# -out: figure, axes = 그린 matplotlib 그림 · 축
#------------------------------------------------------------------
def draw_dxf_figure(doc, layout):
    import matplotlib
    matplotlib.use("Agg")   # 화면 없이 파일로만 그림
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    # 1) 흰 바탕 + 검은 선 설정
    #    => 도면 기본색(흰 선/검은 바탕)을 그대로 그리면 흰 바탕에서 선이 안 보이는 경우가 있다.
    config = Configuration(
        background_policy=BackgroundPolicy.WHITE,
        color_policy=ColorPolicy.BLACK,
    )

    # 2) 그리기
    figure = plt.figure(figsize=(10, 10))
    axes = figure.add_axes([0, 0, 1, 1])
    try:
        render_context = RenderContext(doc)
        backend = MatplotlibBackend(axes)
        frontend = Frontend(render_context, backend, config=config)
        frontend.draw_layout(layout, finalize=True)
    except Exception:
        plt.close(figure)   # 실패하면 여기서 정리하고 오류는 그대로 올림
        raise
    return figure, axes


#------------------------------------------------------------------
# DXF 문서를 PNG 로 그린다. => 흰 바탕에 검은 선 (VLM 이 잘 보도록)
# -in : doc = ezdxf 문서
# -in : png_path:str = 저장할 그림 경로
# -option : dpi:int = 해상도 (default=120, 10인치 그림이면 1200px)
# -out: error_message:str = 실패 이유 (성공하면 "")
# => [bong][2026-12-16] MD-009 : 본체를 choose_layout_to_draw · draw_dxf_figure 로 나눔 (동작은 같음)
#------------------------------------------------------------------
def render_dxf(doc, png_path:str, dpi:int=120) -> str:
    import matplotlib.pyplot as plt

    # 1) 그릴 배치 고르기
    layout_to_draw = choose_layout_to_draw(doc=doc)
    if len(layout_to_draw) == 0:
        return "그릴 엔터티가 없음"

    # 2) 그리기 → 저장
    figure, axes = draw_dxf_figure(doc=doc, layout=layout_to_draw)
    try:
        figure.savefig(png_path, dpi=dpi, facecolor="white")
    finally:
        plt.close(figure)   # 메모리 정리

    return ""


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 배치의 도면 범위와 블록 넣기 상자들을 구한다.
# => 범위는 엔터티마다 상자를 구해 외곽 쓰레기 엔터티를 뺀 범위 (cad_titleblock.robust_extents)
# => 블록 넣기(INSERT) 상자는 표제란 후보 영역을 넓히는 데 쓴다 (cad_titleblock 맨 위 '블록 보정')
# -in : layout = ezdxf 배치 (그린 공간)
# -out: extents:tuple = (x0, y0, x1, y1) 도면 좌표 (못 구하면 None)
# -out: block_boxes:list = [(x0, y0, x1, y1), ...] 블록 넣기 상자들
#------------------------------------------------------------------
def layout_extents(layout):
    from ezdxf import bbox   # 엔터티 상자 계산 (ezdxf 내장)

    boxes:list = []
    block_boxes:list = []
    try:
        cache = bbox.Cache()   # 같은 블록을 여러 번 넣은 도면에서 블록 상자를 다시 계산하지 않게
        for entity in layout:
            # extents([엔터티]) : 그 엔터티 하나의 상자 (블록 넣기는 블록 내용 전체), fast=True 는 곡선을 대략 계산 (빠름)
            entity_box = bbox.extents([entity], fast=True, cache=cache)
            if not entity_box.has_data:
                continue
            box = (entity_box.extmin.x, entity_box.extmin.y, entity_box.extmax.x, entity_box.extmax.y)
            boxes.append(box)
            if entity.dxftype() == "INSERT":
                block_boxes.append(box)
    except Exception as e:
        print(f"[info]layout_extents=>도면 범위 계산 실패: {e}")
        return None, []
    return robust_extents(boxes=boxes), block_boxes


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 워커 인자에서 표제란 크롭 설정을 모은다.
# -in : args = 명령행 인자
# -out: options:dict = {'mode', 'dpi', 'max_px', 'auto_max_texts', 'auto_min_ink'} (render_titleblock_crop 형식)
#------------------------------------------------------------------
def titleblock_crop_options(args) -> dict:
    return {
        "mode": normalize_crop_mode(getattr(args, "titleblock_crop", "auto")),
        "dpi": getattr(args, "titleblock_dpi", 300),
        "max_px": getattr(args, "titleblock_max_px", 1600),
        "auto_max_texts": getattr(args, "titleblock_auto_max_texts", 2),
        "auto_min_ink": getattr(args, "titleblock_auto_min_ink", 0.02),
    }


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 표제란 정보(글 묶음 · 크롭)를 결과 JSON 형식으로 만든다. (FR-005)
# -in : titleblock_texts:list = 표제란 영역 글, text_region:dict = 글 묶음 후보 (없으면 None)
# -in : crop_info:dict = render_titleblock_crop() 결과 (그리지 않았으면 {})
# -in : text_first:bool = TITLEBLOCK_TEXT_FIRST
# -in : positioned_count:int = 위치를 기록한 글 수
# -out: titleblock:dict = {'text_first', 'text_count', 'texts', 'text_region', 'positioned_texts', 'crop', 'crop_reason', ...}
#------------------------------------------------------------------
def build_titleblock_result(titleblock_texts:list, text_region, crop_info:dict, text_first:bool, positioned_count:int) -> dict:
    text_region_value:list = []
    if text_region:
        text_region_value = ratio_to_image_region(ratio=text_region["ratio"])

    titleblock = {
        "text_first": bool(text_first),                    # 표제란 영역 글을 판정 글 맨 앞에 두었는지
        "text_count": len(titleblock_texts),               # 표제란 영역 글 수
        "texts": titleblock_texts,                         # 표제란 영역 글 (위→아래 순서)
        "text_region": text_region_value,                  # 글 묶음 후보 영역 (그림 기준 비율)
        "positioned_texts": positioned_count,              # 위치를 기록한 글 수 (0 이면 위치를 모름)
        "crop": bool(crop_info.get("crop", False)),        # 크롭 그림을 만들었는지
        "crop_mode": crop_info.get("mode", ""),            # auto | true | false
        "crop_reason": crop_info.get("reason", ""),        # forced | no_text_high_ink | off | text_available | low_ink | no_extents | error | not_rendered
        "crop_region": crop_info.get("region", []),        # 크롭 영역 (그림 기준 비율 [x0, y0, x1, y1])
        "crop_ink_ratio": crop_info.get("ink_ratio", 0.0), # 크롭 후보의 잉크 비율
        "crop_candidate_rank": crop_info.get("candidate_rank", 0),
        "crop_candidate_name": crop_info.get("candidate_name", ""),
        "crop_candidate_name_ko": crop_info.get("candidate_name_ko", ""),
        "crop_text_count": crop_info.get("text_count", 0), # 크롭 후보 영역 안 글 수
        "crop_size_px": crop_info.get("size_px", []),
        "crop_elapsed_sec": crop_info.get("elapsed_sec", 0.0),
    }
    if crop_info.get("error"):
        titleblock["crop_error"] = crop_info["error"]
    return titleblock


#------------------------------------------------------------------
# DXF · DWG 파일 하나를 처리한다.
# -in : input_path:str = '/.../도면.dxf' 또는 '.dwg'
# -in : file_format:str = 'dxf' 또는 'dwg'
# -in : args = 명령행 인자 (out_dir · dwg2dxf · max_texts · render · dpi)
# -out: result:dict = 결과 일부 {'meta', 'texts', 'image_path', 'render_error'} 또는 {'error'}
#------------------------------------------------------------------
def process_2d(input_path:str, file_format:str, args) -> dict:
    from ezdxf import recover   # recover : 조금 깨진 DXF 도 고쳐 가며 읽음 (dwg2dxf 결과에 흔함)

    # 1) DWG 면 먼저 DXF 로 바꿈
    # [bong][2026-12-16] MD-008 : 설정한 백엔드로 (none · preview 는 DXF 를 만들지 않음)
    dxf_path = input_path
    dwg_meta:dict = {}
    if file_format == "dwg":
        dwg_outcome = process_dwg_backend(dwg_path=input_path, args=args)
        if dwg_outcome.get("error"):
            return {"error": dwg_outcome["error"], "error_code": dwg_outcome.get("error_code", "")}
        if "preview" in dwg_outcome:
            return dwg_outcome["preview"]   # 미리보기 그림만으로 판정
        dxf_path = dwg_outcome["dxf_path"]
        dwg_meta = dwg_outcome["dwg_meta"]

    # 2) DXF 읽기
    try:
        doc, auditor = recover.readfile(dxf_path)
    except Exception as e:
        return {"error": f"DXF 읽기 실패: {e}"}

    # 3) 글 · 작성 정보 뽑기
    #    [bong][2026-12-16] MD-009 : 그릴 공간의 글은 삽입점도 함께 기록 (표제란 영역 글 묶음용)
    layout_to_draw = choose_layout_to_draw(doc=doc)
    positions:list = []
    meta, texts = extract_dxf_info(doc=doc, max_items=args.max_texts, positions=positions,
                                   drawn_layout_name=layout_to_draw.name)
    meta["repair_count"] = len(auditor.fixes)   # 읽으면서 고친 곳 수 (많으면 파일이 깨진 편)
    meta.update(dwg_meta)   # [bong][2026-12-16] MD-008 : DWG 면 dwg_backend · dwg_source
    #==============================================================
    # [bong][2026-12-16] MD-008 : ODA File Converter 는 변환하면서 DXF 머리를 새로 쓴다 (2026-12-16 실물 확인, 16건 모두)
    #   => $LASTSAVEDBY 를 '변환을 돌린 OS 사용자'(서버 계정)로, $ACADVER 를 출력판(ACAD2018)으로 덮어씀
    #   => 서버 계정 이름이 '마지막 저장자' 로 판정 근거에 들어가면 틀린 정보라 버리고, 판은 원본 DWG 머리 6바이트에서 읽음
    #==============================================================
    if dwg_meta.get("dwg_source") == "dxf_oda":
        meta["last_saved_by"] = ""
        with open(input_path, "rb") as dwg_file:
            original_version = dwg_file.read(6).decode("latin1", "replace")
        meta["version"] = DXF_VERSION_NAMES.get(original_version, original_version)

    #==============================================================
    # 3-1) [bong][2026-12-16] MD-009 : 도면 범위 → 표제란 후보 영역 안의 글 묶기 (US0, 그림 없음)
    #==============================================================
    extents = None
    block_boxes:list = []
    if positions or args.render:
        extents, block_boxes = layout_extents(layout=layout_to_draw)
    titleblock_texts, text_region = group_titleblock_texts(positions=positions, extents=extents, block_boxes=block_boxes)

    # 4) 그림
    #    [bong][2026-12-16] MD-009 : render_dxf() 대신 그림을 직접 그려 미리보기를 저장하고,
    #    같은 그림으로 표제란 크롭(US1)까지 한다 (도면을 두 번 그리지 않음)
    image_path = ""
    render_error = ""
    crop_options = titleblock_crop_options(args=args)
    crop_info:dict = {"mode": crop_options["mode"], "reason": "not_rendered"}
    if args.render:
        png_path = os.path.join(args.out_dir, PREVIEW_PNG_NAME)
        figure = None
        try:
            if len(layout_to_draw) == 0:
                render_error = "그릴 엔터티가 없음"
            else:
                figure, axes = draw_dxf_figure(doc=doc, layout=layout_to_draw)
                figure.savefig(png_path, dpi=args.dpi, facecolor="white")
                image_path = png_path

                # 4-1) 표제란 크롭 (auto · true 일 때, 실패해도 미리보기 판정은 그대로)
                crop_info = render_titleblock_crop(figure=figure, axes=axes, extents=extents, positions=positions,
                                                   options=crop_options, out_dir=args.out_dir, block_boxes=block_boxes)
        except Exception as e:
            render_error = f"DXF 그림 실패: {e}"
        finally:
            if figure is not None:
                import matplotlib.pyplot as plt
                plt.close(figure)   # 메모리 정리

    titleblock = build_titleblock_result(
        titleblock_texts=titleblock_texts, text_region=text_region, crop_info=crop_info,
        text_first=bool(getattr(args, "titleblock_text_first", 1)), positioned_count=len(positions),
    )

    return {"meta": meta, "texts": texts, "image_path": image_path, "render_error": render_error,
            "titleblock": titleblock,                                    # [bong][2026-12-16] MD-009
            "titleblock_image_path": crop_info.get("image_path", "")}   # [bong][2026-12-16] MD-009 크롭 그림 (없으면 "")


#######################################################################################################
# 3D : STEP
#######################################################################################################

# STEP 문자열 '...' 찾기 => 안의 '' 는 작은따옴표 하나를 뜻함
STEP_STRING_PATTERN = re.compile(r"'((?:[^']|'')*)'")


#------------------------------------------------------------------
# STEP 문자열의 특수 부호를 푼다. (ISO 10303-21)
# => \X2\AC00\X0\ : UTF-16 글자 (한글 등)
#    \X\E9        : 한 바이트 글자 (ISO 8859-1)
#    \S\c         : 글자 + 128
#    ''           : 작은따옴표 하나
# -in : raw:str = "\\X2\\B3C4BA74\\X0\\ 01"
# -out: decoded:str = '도면 01'
#------------------------------------------------------------------
def decode_step_string(raw:str) -> str:
    # 1) \X2\....\X0\ (UTF-16 16진수 4자리씩)
    def replace_x2(match):
        hex_text = match.group(1)
        chars:list = []
        for index in range(0, len(hex_text) - 3, 4):
            code_point = int(hex_text[index:index + 4], 16)
            chars.append(chr(code_point))
        return "".join(chars)

    decoded = re.sub(r"\\X2\\([0-9A-Fa-f]*)\\X0\\", replace_x2, raw)

    # 2) \X\hh (한 바이트)
    def replace_x(match):
        return chr(int(match.group(1), 16))

    decoded = re.sub(r"\\X\\([0-9A-Fa-f]{2})", replace_x, decoded)

    # 3) \S\c (글자 + 128)
    def replace_s(match):
        return chr(ord(match.group(1)) + 128)

    decoded = re.sub(r"\\S\\(.)", replace_s, decoded)

    # 4) '' → '
    decoded = decoded.replace("''", "'")
    return decoded


#------------------------------------------------------------------
# STEP 줄 하나(엔터티 하나)에서 문자열 인자들만 뽑는다.
# -in : entity_text:str = "PRODUCT('id','이름','설명',(#2))"
# -out: strings:list = ['id', '이름', '설명']
#------------------------------------------------------------------
def step_strings(entity_text:str) -> list:
    strings:list = []
    for match in STEP_STRING_PATTERN.finditer(entity_text):
        strings.append(decode_step_string(match.group(1)))
    return strings


#------------------------------------------------------------------
# STEP 파일에서 작성 정보 · 부품 이름 · 보안 분류 표시를 뽑는다. (글로 읽음, 형상은 안 봄)
# -in : step_path:str = '/.../부품.stp'
# -in : max_items:int = 글 최대 개수
# -out: meta:dict = {'schema', 'file_name', 'author', 'organization', 'preprocessor', 'originating_system',
#                    'description', 'products', 'security_classification'}
# -out: texts:list = 분류에 쓸 글 (부품 이름 · 설명 · 조직 · 사람 · 주석 글)
#------------------------------------------------------------------
def extract_step_info(step_path:str, max_items:int):
    texts:list = []
    seen:set = set()

    # 1) 파일 읽기 (STEP 은 ASCII 글 파일, 너무 크면 앞부분만)
    with open(step_path, "r", encoding="latin-1", errors="replace") as f:
        content = f.read(MAX_TEXT_FILE_BYTES)

    # 2) 엔터티 단위로 자르기 => STEP 은 ';' 로 엔터티가 끝난다 (줄바꿈은 아무 데나 들어갈 수 있음)
    #    => 문자열 안의 ';' 는 드물어서 무시한다 (잘려도 글자만 조금 깨짐)
    statements = content.split(";")

    meta = {
        "schema": "",                    # AP203 / AP214 / AP242 등
        "file_name": "",                 # 머리의 FILE_NAME 첫 인자
        "author": "",                    # 작성자
        "organization": "",              # 조직
        "preprocessor": "",              # 내보낸 프로그램 (예: 'ST-DEVELOPER v16')
        "originating_system": "",        # 원래 CAD 프로그램 (예: 'SOLIDWORKS 2015')
        "description": "",               # FILE_DESCRIPTION
        "products": [],                  # 부품 이름 목록
        "security_classification": [],   # SECURITY_CLASSIFICATION 표시 (기밀 표시가 STEP 에 들어 있는 경우)
    }

    for statement in statements:
        statement_text = " ".join(statement.split())   # 줄바꿈 정리
        if not statement_text:
            continue

        # 엔터티 이름 찾기 => '#12=PRODUCT(...)' 또는 머리의 'FILE_NAME(...)'
        name_match = re.match(r"^(?:#\d+\s*=\s*)?([A-Z_0-9]+)\s*\(", statement_text)
        if not name_match:
            continue
        entity_name = name_match.group(1)

        #-------------------------------------------------------------------
        if entity_name == "FILE_DESCRIPTION":
            strings = step_strings(statement_text)
            meta["description"] = " / ".join(s for s in strings if s)   # 빈 글은 빼고 이어 붙임
        #-------------------------------------------------------------------
        elif entity_name == "FILE_NAME":
            # FILE_NAME('이름','시각',('작성자'),('조직'),'내보낸 프로그램','원래 프로그램','승인자')
            strings = step_strings(statement_text)
            if len(strings) >= 1:
                meta["file_name"] = strings[0]
            if len(strings) >= 3:
                meta["author"] = strings[2]
            if len(strings) >= 4:
                meta["organization"] = strings[3]
            if len(strings) >= 5:
                meta["preprocessor"] = strings[4]
            if len(strings) >= 6:
                meta["originating_system"] = strings[5]
        #-------------------------------------------------------------------
        elif entity_name == "FILE_SCHEMA":
            strings = step_strings(statement_text)
            meta["schema"] = " ".join(strings)
        #-------------------------------------------------------------------
        elif entity_name == "PRODUCT":
            # PRODUCT('id','이름','설명',...) => 부품 이름
            strings = step_strings(statement_text)
            for value in strings[:3]:
                if value and has_word_char(value):
                    add_text(texts=texts, seen=seen, text=value, max_items=max_items)
            if len(strings) >= 2 and strings[1] and len(meta["products"]) < MAX_NAME_LIST:
                meta["products"].append(strings[1])
        #-------------------------------------------------------------------
        elif entity_name in ("SECURITY_CLASSIFICATION", "SECURITY_CLASSIFICATION_LEVEL"):
            # 보안 분류 표시 => 'confidential' 같은 값이 그대로 들어 있음
            # [bong][2026-12-15] '/' 같은 빈 표시는 뺌 (SECURITY_CLASSIFICATION('/','/',#3) 처럼 자리만 채운 경우가 많음)
            strings = step_strings(statement_text)
            meaningful_values:list = []
            for value in strings:
                if value and has_word_char(value):
                    meaningful_values.append(describe_security_value(value))   # [bong][2026-12-15] 'unclassified' → '… (비밀 아님 · 공개 등급)'
            joined = " / ".join(meaningful_values)
            if joined:
                meta["security_classification"].append(joined)
                add_text(texts=texts, seen=seen, text=f"보안 분류: {joined}", max_items=max_items)
        #-------------------------------------------------------------------
        elif entity_name in ("ORGANIZATION", "PERSON", "APPROVAL_STATUS", "DOCUMENT",
                             "DESCRIPTIVE_REPRESENTATION_ITEM", "TEXT_LITERAL", "PRODUCT_CATEGORY"):
            # 조직 · 사람 · 승인 상태 · 첨부 문서 · 설명 글 · 주석 글 · 부품 분류
            strings = step_strings(statement_text)
            for value in strings:
                if value and has_word_char(value):
                    add_text(texts=texts, seen=seen, text=value, max_items=max_items)

    return meta, texts


#######################################################################################################
# 3D : IGES
#######################################################################################################

# IGES 전역 구역(G) 인자 번호 → 이름 (IGES 5.3, 1부터 셈)
IGES_GLOBAL_FIELDS:dict = {
    3: "product_id",          # 보낸 쪽 제품 id
    4: "file_name",           # 파일 이름
    5: "originating_system",  # 원래 CAD 프로그램
    6: "preprocessor",        # 내보낸 프로그램 판
    12: "receiver_product_id",
    15: "unit_name",          # 단위 이름 (14번은 단위 번호, 15번이 'MM' 같은 이름)
    18: "created_at",         # 파일 만든 시각
    21: "author",             # 작성자
    22: "organization",       # 조직
    25: "modified_at",        # 고친 시각
}


#------------------------------------------------------------------
# IGES 인자 글을 구분자로 나눈다. => '13HFilename.iges' 같은 홀러리스 문자열(길이 H 글) 안의 ',' 는 나누지 않음
# -in : text:str = "1H,,1H;,13HFilename.iges,..."
# -in : delimiter:str = 인자 구분자 (기본 ',')
# -in : record_end:str = 끝 표시 (기본 ';')
# -out: values:list = ['1H,', '1H;', 'Filename.iges', ...] => 홀러리스는 글만, 나머지는 원래 글
#------------------------------------------------------------------
def split_iges_parameters(text:str, delimiter:str=",", record_end:str=";") -> list:
    values:list = []
    position = 0
    length = len(text)

    while position < length:
        # 1) 홀러리스 문자열인지 확인 => 숫자 여러 개 + 'H'
        hollerith_match = re.match(r"\s*(\d+)H", text[position:])
        if hollerith_match:
            char_count = int(hollerith_match.group(1))
            start = position + hollerith_match.end()
            value = text[start:start + char_count]
            values.append(value)
            position = start + char_count
            # 바로 뒤의 구분자 하나 건너뜀
            if position < length and text[position] in (delimiter, record_end):
                position += 1
            continue

        # 2) 보통 인자 => 다음 구분자까지
        next_position = position
        while next_position < length and text[next_position] not in (delimiter, record_end):
            next_position += 1
        values.append(text[position:next_position].strip())
        position = next_position + 1

    return values


#------------------------------------------------------------------
# IGES 파일에서 시작 구역 글 · 전역 정보(작성자 · 조직) · 주석 글을 뽑는다.
# => IGES 는 한 줄 80칸, 73번째 칸이 구역 표시 (S=시작, G=전역, D=목차, P=인자 데이터, T=끝)
# -in : iges_path:str = '/.../모델.iges'
# -in : max_items:int = 글 최대 개수
# -out: meta:dict = IGES_GLOBAL_FIELDS 의 이름들 + 'start_text'
# -out: texts:list = 분류에 쓸 글
#------------------------------------------------------------------
def extract_iges_info(iges_path:str, max_items:int):
    texts:list = []
    seen:set = set()
    meta:dict = {"start_text": ""}

    # 1) 구역별로 줄 모으기
    start_lines:list = []
    global_lines:list = []
    parameter_lines:list = []
    with open(iges_path, "r", encoding="latin-1", errors="replace") as f:
        read_bytes = 0
        for line in f:
            read_bytes += len(line)
            if read_bytes > MAX_TEXT_FILE_BYTES:
                break   # 너무 큰 파일은 앞부분만
            line = line.rstrip("\r\n")
            if len(line) < 73:
                continue
            section = line[72]
            body = line[:72]
            if section == "S":
                start_lines.append(body.rstrip())
            elif section == "G":
                global_lines.append(body)
            elif section == "P":
                parameter_lines.append(body[:64])   # P 구역은 65칸부터 목차 번호라 앞 64칸만

    # 2) 시작 구역 => 사람이 쓴 설명 글 (회사 · 제목이 들어 있는 경우가 많음)
    start_text = " ".join(" ".join(start_lines).split())
    meta["start_text"] = start_text
    if start_text and has_word_char(start_text):
        add_text(texts=texts, seen=seen, text=start_text, max_items=max_items)

    # 3) 전역 구역 => 정해진 순서의 인자 (작성자 · 조직 등)
    global_text = "".join(global_lines)
    delimiter = ","
    record_end = ";"
    if global_text.startswith("1H") and len(global_text) >= 3:
        delimiter = global_text[2]   # 첫 인자가 구분자를 바꿀 수 있음 (거의 항상 ',')
    global_values = split_iges_parameters(text=global_text, delimiter=delimiter, record_end=record_end)
    for field_number, field_name in IGES_GLOBAL_FIELDS.items():
        index = field_number - 1   # 1부터 → 0부터
        if index < len(global_values):
            meta[field_name] = global_values[index]
        else:
            meta[field_name] = ""

    for field_name in ("product_id", "author", "organization"):
        value = meta.get(field_name, "")
        if value and has_word_char(value) and value.lower() != "unknown":
            add_text(texts=texts, seen=seen, text=value, max_items=max_items)

    # 4) 인자 데이터 구역 => 주석(212번 엔터티) · 이름 속성(406번)에 든 홀러리스 글
    #    => 엔터티 종류를 다 풀지 않고, 글자가 있는 홀러리스 문자열만 모은다.
    parameter_text = "".join(parameter_lines)
    for hollerith_match in re.finditer(r"(?<![0-9A-Za-z.])(\d+)H", parameter_text):
        char_count = int(hollerith_match.group(1))
        start = hollerith_match.end()
        value = parameter_text[start:start + char_count]
        if len(value) >= 2 and has_word_char(value):
            add_text(texts=texts, seen=seen, text=value, max_items=max_items)

    return meta, texts


#######################################################################################################
# 3D : 메시 그리기 (STEP · IGES · STL 공통)
#######################################################################################################

#------------------------------------------------------------------
# [bong][2026-12-15] FreeCAD 속성 요소에서 글 값을 모두 꺼낸다.
# => PropertyString 은 <String value=…/> 하나, PropertyStringList 는 여러 개, 표(Spreadsheet)는 <Cell content=…/>
# -in : property_node = <Property name="Text" …> XML 요소
# -out: values:list = ['주석 글', …]
#------------------------------------------------------------------
def fcstd_property_strings(property_node) -> list:
    values:list = []
    for string_node in property_node.iter("String"):
        value = string_node.get("value", "")
        if value:
            values.append(value)
    for cell_node in property_node.iter("Cell"):
        value = cell_node.get("content", "")
        if value:
            values.append(value)
    return values


#------------------------------------------------------------------
# [bong][2026-12-15] FreeCAD 문서(.FCStd)에서 작성 정보 · 객체 이름 · 주석 글 · 보이는 형상 파일을 뽑는다.
# => .FCStd 는 zip 이다. Document.xml (문서 정보 · 객체 속성) + 객체별 '이름.Shape.brp' (BREP 형상)
#    보이기 여부는 Document.xml 에 있거나(새 판), GuiDocument.xml 의 ViewProvider 에 있다(옛 판 · 조립품).
#    FreeCAD 프로그램 없이 읽으므로 STEP 으로 바꿀 때 사라지는 작성자 · 설명 글도 남는다.
# -in : fcstd_path:str = '/.../모델.FCStd'
# -in : max_items:int = 뽑을 글 최대 개수
# -out: meta:dict, texts:list, shape_files:list = 그림에 쓸 BREP 파일 이름 (zip 안 경로)
#------------------------------------------------------------------
def extract_fcstd_info(fcstd_path:str, max_items:int):
    import zipfile
    import xml.etree.ElementTree as ElementTree

    meta:dict = {"program_version": "", "objects": 0, "object_types": {}, "visible_shapes": 0}
    texts:list = []
    seen:set = set()

    with zipfile.ZipFile(fcstd_path) as archive:
        archive_names = set(archive.namelist())
        root = ElementTree.fromstring(archive.read("Document.xml"))
        meta["program_version"] = root.get("ProgramVersion", "")

        # 1) 문서 정보 (작성자 · 회사 · 설명 · 라이선스)
        document_properties = root.find("Properties")
        if document_properties is not None:
            for property_node in document_properties:
                meta_key = FCSTD_DOC_PROPERTIES.get(property_node.get("name", ""), "")
                if not meta_key:
                    continue
                values = fcstd_property_strings(property_node)
                if values:
                    meta[meta_key] = values[0]

        # 2) 객체 종류 (Objects 목록)
        object_types:dict = {}
        objects_node = root.find("Objects")
        if objects_node is not None:
            for object_node in objects_node:
                object_types[object_node.get("name", "")] = object_node.get("type", "")
        meta["objects"] = len(object_types)

        # 3) GuiDocument.xml 의 보이기 정보 (있으면)
        gui_visibility:dict = {}
        if "GuiDocument.xml" in archive_names:
            gui_root = ElementTree.fromstring(archive.read("GuiDocument.xml"))
            for provider_node in gui_root.iter("ViewProvider"):
                for property_node in provider_node.iter("Property"):
                    if property_node.get("name", "") == "Visibility":
                        bool_node = property_node.find("Bool")
                        if bool_node is not None:
                            gui_visibility[provider_node.get("name", "")] = bool_node.get("value", "") == "true"

        # 4) 객체마다 이름 · 글 · 형상 파일
        shape_entries:list = []   # [(보이는지, 형상 파일), …]
        object_data = root.find("ObjectData")
        if object_data is not None:
            for object_node in object_data:
                object_name = object_node.get("name", "")
                object_type = object_types.get(object_name, "")
                meta["object_types"][object_type] = meta["object_types"].get(object_type, 0) + 1

                label = ""
                is_visible = gui_visibility.get(object_name, True)   # Document.xml 에 없으면 GuiDocument.xml 값
                shape_file = ""
                for property_node in object_node.iter("Property"):
                    property_name = property_node.get("name", "")
                    #-------------------------------------------------------------------
                    if property_name == "Label":
                        values = fcstd_property_strings(property_node)
                        if values:
                            label = values[0]
                    #-------------------------------------------------------------------
                    elif property_name == "Visibility":
                        bool_node = property_node.find("Bool")
                        if bool_node is not None:
                            is_visible = bool_node.get("value", "") == "true"
                    #-------------------------------------------------------------------
                    elif property_name == "Shape":
                        part_node = property_node.find("Part")
                        if part_node is not None:
                            shape_file = part_node.get("file", "")
                    #-------------------------------------------------------------------
                    elif property_name in FCSTD_TEXT_PROPERTIES or property_name == "cells":
                        for value in fcstd_property_strings(property_node):
                            if has_word_char(value):
                                add_text(texts=texts, seen=seen, text=value, max_items=max_items)

                # 사람이 붙인 이름만 글로 씀 (객체 기본 이름 'Sketch001' 과 같으면 뺌)
                if label and label != object_name and has_word_char(label):
                    add_text(texts=texts, seen=seen, text=label, max_items=max_items)
                if shape_file and shape_file in archive_names:
                    shape_entries.append((is_visible, shape_file))

    # 5) 그림에 쓸 형상: 보이는 것, 없으면 전부 (FEM 처럼 결과 메시만 보이는 문서)
    visible_files:list = []
    for is_visible, shape_file in shape_entries:
        if is_visible:
            visible_files.append(shape_file)
    meta["visible_shapes"] = len(visible_files)
    shape_files = visible_files
    if not shape_files:
        for is_visible, shape_file in shape_entries:
            shape_files.append(shape_file)
    return meta, texts, shape_files[:MAX_FCSTD_SHAPES]


#------------------------------------------------------------------
# [bong][2026-12-15] OCP 형상을 삼각형으로 나눠 STL 로 쓴다. (STEP · IGES · FCStd 공통)
# -in : shape = OCP TopoDS_Shape
# -in : stl_path:str = 저장할 STL 경로
# -out: error_message:str = 실패 이유 (성공하면 "")
#------------------------------------------------------------------
def write_shape_stl(shape, stl_path:str) -> str:
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StlAPI import StlAPI_Writer

    # 0.01 : 허용 오차(모서리 크기에 대한 비율), 0.5 : 각도 허용 오차(라디안)
    BRepMesh_IncrementalMesh(shape, 0.01, True, 0.5, True)
    writer = StlAPI_Writer()
    is_written = writer.Write(shape, stl_path)
    if not is_written or not os.path.exists(stl_path):
        return "메시 STL 쓰기 실패"
    return ""


#------------------------------------------------------------------
# [bong][2026-12-15] FreeCAD 문서 안의 BREP 형상들을 하나로 합쳐 STL 로 바꾼다.
# -in : fcstd_path:str, shape_files:list = ['Body.Shape.brp', …], work_dir:str, stl_path:str
# -out: error_message:str = 실패 이유 (성공하면 ""), used_count:int = 합친 형상 수
#------------------------------------------------------------------
def convert_fcstd_to_stl(fcstd_path:str, shape_files:list, work_dir:str, stl_path:str):
    import zipfile
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape

    if not shape_files:
        return "형상 파일이 없음 (스케치 · 주석만 있는 문서)", 0

    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    used_count:int = 0

    with zipfile.ZipFile(fcstd_path) as archive:
        for index, shape_file in enumerate(shape_files):
            # zip 안 BREP 를 작업 폴더에 꺼내 읽음 (OCP 는 파일 경로로 읽음, 이름은 ASCII 로)
            brep_path = os.path.join(work_dir, f"fcstd_shape_{index:04d}.brp")
            with open(brep_path, "wb") as f:
                f.write(archive.read(shape_file))
            shape = TopoDS_Shape()
            try:
                BRepTools.Read_s(shape, brep_path, builder)
            except Exception:
                continue   # 한 형상이 깨져도 나머지로 그림
            finally:
                os.remove(brep_path)
            if shape.IsNull():
                continue
            has_face = TopExp_Explorer(shape, TopAbs_FACE).More()   # 면이 없는 선 · 스케치는 그림에서 뺌
            if not has_face:
                continue
            builder.Add(compound, shape)
            used_count += 1

    if used_count == 0:
        return "면이 있는 형상이 없음 (선 · 스케치만 있는 문서)", 0
    return write_shape_stl(shape=compound, stl_path=stl_path), used_count


#------------------------------------------------------------------
# STEP · IGES 를 OCP 로 읽어 삼각형 메시(STL)로 바꾼다.
# -in : cad_path:str = '/.../부품.stp'
# -in : file_format:str = 'step' 또는 'iges'
# -in : stl_path:str = 저장할 STL 경로
# -out: error_message:str = 실패 이유 (성공하면 "")
#------------------------------------------------------------------
def convert_brep_to_stl(cad_path:str, file_format:str, stl_path:str) -> str:
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.StlAPI import StlAPI_Writer

    # 1) 읽기 도구 고르기
    if file_format == "step":
        from OCP.STEPControl import STEPControl_Reader
        reader = STEPControl_Reader()
    else:
        from OCP.IGESControl import IGESControl_Reader
        reader = IGESControl_Reader()

    # 2) 읽기 → 형상으로 옮기기
    read_status = reader.ReadFile(cad_path)
    if read_status != IFSelect_RetDone:
        return f"{file_format.upper()} 형상 읽기 실패 (status={read_status})"
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape is None or shape.IsNull():
        return "형상이 비어 있음"

    # 3) 삼각형으로 나누기
    #    => 0.01 : 허용 오차, isRelative=True 면 모서리 크기에 대한 비율 (작을수록 촘촘 · 느림)
    #    => 0.5  : 각도 허용 오차(라디안)
    BRepMesh_IncrementalMesh(shape, 0.01, True, 0.5, True)

    # 4) STL 로 쓰기
    writer = StlAPI_Writer()
    is_written = writer.Write(shape, stl_path)
    if not is_written or not os.path.exists(stl_path):
        return "메시 STL 쓰기 실패"
    return ""


#------------------------------------------------------------------
# 삼각형 메시를 네 방향(입체 · 정면 · 윗면 · 오른쪽)으로 그려 PNG 한 장에 담는다.
# -in : vertices = numpy (N, 3) 꼭짓점
# -in : faces = numpy (M, 3) 삼각형 꼭짓점 번호
# -in : png_path:str = 저장할 그림 경로
# -option : dpi:int = 해상도 (default=120)
# -option : max_faces:int = 그릴 최대 삼각형 수 (default=60000, 넘으면 고르게 솎아 냄 → 구멍이 보일 수 있음)
#------------------------------------------------------------------
def render_mesh_views(vertices, faces, png_path:str, dpi:int=120, max_faces:int=60000):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    # 1) 삼각형이 너무 많으면 고르게 솎아 냄 (matplotlib 은 수십만 개면 매우 느림)
    face_count = len(faces)
    if face_count > max_faces:
        step = int(np.ceil(face_count / max_faces))
        faces = faces[::step]

    # 2) 삼각형 좌표 (M, 3, 3)
    triangles = vertices[faces]

    # 3) 명암 => 면의 법선과 빛 방향의 내적 (밝을수록 빛을 정면으로 받는 면)
    edge_a = triangles[:, 1] - triangles[:, 0]
    edge_b = triangles[:, 2] - triangles[:, 0]
    normals = np.cross(edge_a, edge_b)
    normal_lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normal_lengths[normal_lengths == 0] = 1.0   # 넓이 0 인 삼각형 → 0 나누기 방지
    normals = normals / normal_lengths
    light_direction = np.array([0.4, -0.5, 0.75])
    light_direction = light_direction / np.linalg.norm(light_direction)
    brightness = np.abs(normals @ light_direction)        # 0~1 (뒷면도 밝게 보이도록 절댓값)
    gray_levels = 0.25 + 0.65 * brightness                 # 0.25~0.9 회색
    face_colors = np.stack([gray_levels, gray_levels, gray_levels * 1.05], axis=1).clip(0, 1)

    # 4) 축 범위 (모양이 찌그러지지 않게 세 축 같은 비율)
    lower = vertices.min(axis=0)
    upper = vertices.max(axis=0)
    center = (lower + upper) / 2.0
    half_size = float((upper - lower).max()) / 2.0
    if half_size <= 0:
        half_size = 1.0

    # 5) 네 방향 (제목, 위아래 각도, 좌우 각도)
    #    => 제목은 영어로 씀 (matplotlib 기본 글꼴에 한글이 없어 네모로 깨짐)
    views = [
        ("iso", 25, -60),
        ("front", 0, -90),
        ("top", 90, -90),
        ("right", 0, 0),
    ]

    figure = plt.figure(figsize=(10, 10))
    try:
        for view_index, (title, elevation, azimuth) in enumerate(views):
            axes = figure.add_subplot(2, 2, view_index + 1, projection="3d")
            collection = Poly3DCollection(triangles, facecolors=face_colors, edgecolors="none", linewidths=0)
            axes.add_collection3d(collection)
            axes.set_xlim(center[0] - half_size, center[0] + half_size)
            axes.set_ylim(center[1] - half_size, center[1] + half_size)
            axes.set_zlim(center[2] - half_size, center[2] + half_size)
            axes.set_box_aspect((1, 1, 1), zoom=1.35)   # zoom : 칸 안에서 모델을 크게 (기본 1 이면 여백이 큼)
            axes.view_init(elev=elevation, azim=azimuth)
            axes.set_axis_off()
            axes.set_title(title, fontsize=9)
        figure.tight_layout()
        figure.savefig(png_path, dpi=dpi, facecolor="white")
    finally:
        plt.close(figure)


#------------------------------------------------------------------
# STL 파일에서 이름 · 머리 글을 읽는다.
# => ASCII STL 은 첫 줄 'solid 이름', 바이너리 STL 은 앞 80바이트가 자유 머리 글
# -in : stl_path:str = '/.../모델.stl'
# -out: is_ascii:bool = ASCII 형식인지
# -out: header_text:str = 이름 또는 머리 글 (없으면 "")
#------------------------------------------------------------------
def read_stl_header(stl_path:str):
    with open(stl_path, "rb") as f:
        head = f.read(1024)

    # ASCII 판별 => 'solid' 로 시작하고 'facet' 이 앞부분에 있으면 ASCII
    #   (바이너리도 머리가 'solid' 로 시작하는 경우가 있어서 'facet' 까지 확인)
    is_ascii = head.lstrip().lower().startswith(b"solid") and b"facet" in head.lower()

    if is_ascii:
        first_line = head.split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
        header_text = first_line[5:].strip()   # 'solid' 뒤
    else:
        header_text = head[:80].decode("latin-1", errors="replace")
        header_text = header_text.replace("\x00", " ").strip()

    return is_ascii, header_text


#------------------------------------------------------------------
# 3D 파일(STEP · IGES · STL) 하나를 처리한다.
# -in : input_path:str = '/.../부품.stp'
# -in : file_format:str = 'step' | 'iges' | 'stl'
# -in : args = 명령행 인자
# -out: result:dict = {'meta', 'texts', 'image_path', 'render_error'} 또는 {'error'}
#------------------------------------------------------------------
def process_3d(input_path:str, file_format:str, args) -> dict:
    texts:list = []
    seen:set = set()

    #==============================================================
    # 1) 글 · 작성 정보
    #==============================================================
    if file_format == "step":
        meta, texts = extract_step_info(step_path=input_path, max_items=args.max_texts)
    #-------------------------------------------------------------------
    elif file_format == "iges":
        meta, texts = extract_iges_info(iges_path=input_path, max_items=args.max_texts)
    #-------------------------------------------------------------------
    elif file_format == "fcstd":
        # [bong][2026-12-15] FreeCAD 문서
        meta, texts, fcstd_shape_files = extract_fcstd_info(fcstd_path=input_path, max_items=args.max_texts)
    #-------------------------------------------------------------------
    else:
        is_ascii, header_text = read_stl_header(stl_path=input_path)
        meta = {"stl_type": "ASCII" if is_ascii else "binary", "header": header_text}
        # 머리 글이 프로그램 이름뿐인 경우가 많지만, 'solid 회사_부품명' 처럼 이름이 들어 있기도 함
        if header_text and has_word_char(header_text):
            add_text(texts=texts, seen=seen, text=header_text, max_items=args.max_texts)

    #==============================================================
    # 2) 메시 준비 → 크기 정보 → 그림
    #==============================================================
    image_path = ""
    render_error = ""
    try:
        import trimesh

        # 2-1) 메시 파일 정하기 (STEP · IGES 는 STL 로 바꿈)
        mesh_path = input_path
        if file_format in ("step", "iges"):
            mesh_path = os.path.join(args.out_dir, "converted_mesh.stl")
            convert_error = convert_brep_to_stl(cad_path=input_path, file_format=file_format, stl_path=mesh_path)
            if convert_error:
                raise RuntimeError(convert_error)
        #-------------------------------------------------------------------
        elif file_format == "fcstd":
            # [bong][2026-12-15] FreeCAD 문서 안 BREP 형상을 합쳐 STL 로
            mesh_path = os.path.join(args.out_dir, "converted_mesh.stl")
            convert_error, used_count = convert_fcstd_to_stl(
                fcstd_path=input_path, shape_files=fcstd_shape_files, work_dir=args.out_dir, stl_path=mesh_path,
            )
            meta["used_shapes"] = used_count
            if convert_error:
                raise RuntimeError(convert_error)

        # 2-2) 메시 읽기 => force='mesh' : 여러 물체(Scene)여도 하나로 합침
        mesh = trimesh.load(mesh_path, force="mesh")
        if mesh is None or len(mesh.faces) == 0:
            raise RuntimeError("메시에 삼각형이 없음")

        # 2-3) 크기 정보 (가로 · 세로 · 높이, 삼각형 수)
        extents = mesh.extents
        meta["mesh_faces"] = int(len(mesh.faces))
        meta["bounding_box"] = [round(float(value), 3) for value in extents]   # 세 축 길이 (파일 단위)

        # 2-4) 그림
        if args.render:
            png_path = os.path.join(args.out_dir, PREVIEW_PNG_NAME)
            render_mesh_views(
                vertices=mesh.vertices, faces=mesh.faces, png_path=png_path,
                dpi=args.dpi, max_faces=args.max_faces,
            )
            image_path = png_path

    except Exception as e:
        render_error = f"3D 형상 처리 실패: {e}"

    return {"meta": meta, "texts": texts, "image_path": image_path, "render_error": render_error}



#######################################################################################################
# [bong][2026-12-15] 상용 CAD 원본 (SolidWorks · Inventor · CATIA V5 · NX · Creo 부품)
#   => 형상(B-rep)은 무료로 읽을 수 없다. 대신 저장할 때 프로그램이 파일 안에 넣어 둔 '미리보기 그림'
#      (PNG · JPEG)과 속성 글(작성자 · 설명 · 부품 번호 · 주석)을 꺼내 판정에 쓴다.
#   => 확인한 판: SolidWorks 2018 · Inventor 2021 · CATIA V5-6R2019 · NX 1980 · Creo 4/10 (NIST 공개 시험 모델)
#   => 미리보기 크기는 형식마다 다르다 (CATIA 130×110 ~ SolidWorks 640×480). STEP 으로 내보내면 더 정확하다.
#######################################################################################################

#------------------------------------------------------------------
# 바이트 덩어리 안의 PNG · JPEG 그림을 모두 찾는다.
# -in : blob:bytes = 파일 전체 또는 압축을 푼 덩어리
# -out: images:list = PIL 그림 목록 (작은 아이콘은 뺌)
#------------------------------------------------------------------
def find_embedded_images(blob:bytes) -> list:
    import io
    from PIL import Image

    images:list = []
    # 1) PNG : 시작 표시 ~ IEND
    for match in re.finditer(rb"\x89PNG\r\n\x1a\n", blob):
        end = blob.find(b"IEND", match.start())
        if end < 0:
            continue
        try:
            image = Image.open(io.BytesIO(blob[match.start():end + 8]))
            image.load()
            images.append(image)
        except Exception:
            pass

    # 2) JPEG : 시작 표시 ~ 끝 표시(FFD9). 그림 안에 FFD9 가 또 나올 수 있어 열릴 때까지 다음 끝 표시로 넘어감
    for match in re.finditer(rb"\xff\xd8\xff[\xe0\xe1\xdb\xc0]", blob):
        end = blob.find(b"\xff\xd9", match.start())
        while 0 < end and end - match.start() < 5_000_000:
            try:
                image = Image.open(io.BytesIO(blob[match.start():end + 2]))
                image.load()
                images.append(image)
                break
            except Exception:
                end = blob.find(b"\xff\xd9", end + 2)

    return keep_usable_images(images=images)


#------------------------------------------------------------------
# [bong][2026-12-15] 미리보기로 쓸 만한 그림만 남긴다 (작은 아이콘 · 빈 그림을 뺌)
# -in : images:list = PIL 그림 목록
# -out: usable_images:list
#------------------------------------------------------------------
def keep_usable_images(images:list) -> list:
    # 작은 아이콘과 빈 그림은 뺌
    # [bong][2026-12-15] SolidWorks 조립품 등에는 같은 크기(640×480)의 빈 그림이 실제 미리보기보다 먼저 들어 있는 일이 있음
    #   => 크기만 보고 고르면 빈 흰 그림을 VLM 에 보내게 되어, 밝기가 한 색인 그림은 뺀다
    from PIL import ImageStat
    big_images:list = []
    for image in images:
        is_big_enough = min(image.size) >= MIN_NATIVE_IMAGE_SIDE
        if not is_big_enough:
            continue
        brightness_stddev = ImageStat.Stat(image.convert("L")).stddev[0]   # 0 이면 한 색
        if brightness_stddev < MIN_NATIVE_IMAGE_STDDEV:
            continue
        big_images.append(image)
    return big_images


#------------------------------------------------------------------
# [bong][2026-12-15] 윈도 비트맵(DIB: 40바이트 BITMAPINFOHEADER + 팔레트 + 화소)을 PIL 그림으로 바꾼다.
# => Solid Edge · MicroStation V8 · Rhino 미리보기가 이 꼴이다. BMP 파일 머리(14바이트)를 붙여 PIL 로 연다.
# -in : blob:bytes = 비트맵 머리부터 시작하는 바이트
# -option : pixel_bytes = 화소를 따로 줄 때 (Rhino V5 는 화소가 zlib 로 압축되어 있음, default=None)
# -out: image = PIL 그림 (실패하면 None)
#------------------------------------------------------------------
def dib_to_image(blob:bytes, pixel_bytes:bytes=None):
    import io
    import struct
    from PIL import Image

    if len(blob) < 40:
        return None
    header_size, width, height, planes, bit_count, compression, image_size, _, _, colors_used, _ = struct.unpack_from("<IiiHHIIiiII", blob, 0)
    is_header = header_size == 40 and 0 < width <= MAX_DIB_SIDE and 0 < abs(height) <= MAX_DIB_SIDE and planes == 1
    if not is_header or bit_count not in (1, 4, 8, 24, 32):
        return None

    # 팔레트 크기 : 8비트 이하만 팔레트가 있음
    palette_count = colors_used
    if palette_count == 0 and bit_count <= 8:
        palette_count = 1 << bit_count
    pixel_offset = 14 + 40 + palette_count * 4

    if pixel_bytes is None:
        body = blob
    else:
        body = blob[:40 + palette_count * 4] + pixel_bytes
    file_header = b"BM" + struct.pack("<IHHI", 14 + len(body), 0, 0, pixel_offset)
    try:
        image = Image.open(io.BytesIO(file_header + body))
        image.load()
        return image.convert("RGB")
    except Exception:
        return None


#------------------------------------------------------------------
# [bong][2026-12-15] 바이트 덩어리 안에서 비트맵 머리를 찾아 그림으로 바꾼다.
# -in : blob:bytes
# -option : max_tries = 머리 후보를 볼 최대 횟수 (default=200)
# -out: images:list = 쓸 만한 그림 목록
#------------------------------------------------------------------
def find_dib_images(blob:bytes, max_tries:int=200) -> list:
    images:list = []
    position = blob.find(b"\x28\x00\x00\x00")
    tries = 0
    while position >= 0 and tries < max_tries:
        tries += 1
        image = dib_to_image(blob[position:])
        if image is not None:
            images.append(image)
            break
        position = blob.find(b"\x28\x00\x00\x00", position + 1)
    return keep_usable_images(images=images)


#------------------------------------------------------------------
# [bong][2026-12-15] Rhino(.3dm) 미리보기 : 파일 앞쪽의 비트맵.
# => Rhino 8 은 화소가 그대로, Rhino 5 는 머리 뒤 몇십 바이트 안에서 zlib 압축으로 시작
# -in : data:bytes = 파일 전체
# -out: images:list
#------------------------------------------------------------------
def rhino_preview_images(data:bytes) -> list:
    import struct
    import zlib

    head = data[:200000]
    position = head.find(b"\x28\x00\x00\x00")
    while position >= 0:
        header = head[position:position + 40]
        if len(header) == 40:
            _, width, height, planes, bit_count, _, image_size, _, _, _, _ = struct.unpack_from("<IiiHHIIiiII", header, 0)
            is_header = 0 < width <= MAX_DIB_SIDE and 0 < abs(height) <= MAX_DIB_SIDE and planes == 1 and bit_count in (24, 32)
            if is_header:
                # 1) 머리 뒤에서 zlib 시작 표시(78 01 / 78 9C / 78 DA)를 찾아 풂 (Rhino 5)
                #    [bong][2026-12-15] 이것을 먼저 해야 함 — 압축 바이트를 화소로 읽어도 그림이 '열려' 엉터리 그림이 나옴
                after_header = data[position + 40:position + 40 + 64]
                for match in re.finditer(rb"\x78[\x01\x5e\x9c\xda]", after_header):
                    try:
                        decompressor = zlib.decompressobj()
                        pixels = decompressor.decompress(data[position + 40 + match.start():position + 40 + match.start() + 50_000_000])
                    except Exception:
                        continue
                    if image_size and len(pixels) != image_size:
                        continue   # 화소 수가 머리와 다르면 다른 압축 덩어리
                    image = dib_to_image(header, pixel_bytes=pixels)
                    if image is not None:
                        return keep_usable_images(images=[image])
                # 2) 압축 안 된 화소 (Rhino 8) : 머리 바로 뒤에 화소가 그대로 있음
                image = dib_to_image(data[position:])
                if image is not None:
                    return keep_usable_images(images=[image])
        position = head.find(b"\x28\x00\x00\x00", position + 1)
    return []


#------------------------------------------------------------------
# [bong][2026-12-15] OLE 복합 파일(Inventor · Solid Edge · Revit · MicroStation V8 · 옛 SolidWorks)의 요약 정보 속성을 읽는다.
# -in : ole = olefile.OleFileIO
# -out: properties:dict = {'title': …, 'author': …}
#------------------------------------------------------------------
def ole_summary_properties(ole) -> dict:
    properties:dict = {}
    try:
        summary = ole.get_metadata()
    except Exception:
        return properties
    for attribute in ("title", "subject", "author", "keywords", "comments", "last_saved_by", "company", "manager", "category"):
        value = getattr(summary, attribute, None)
        if isinstance(value, bytes):
            # [bong][2026-12-15] 값 뒤에 NUL 과 깨진 바이트가 붙는 파일이 있음 (Solid Edge · MicroStation) → NUL 앞까지만
            value = value.split(b"\x00")[0].decode("utf-8", "ignore")
        if isinstance(value, str):
            value = value.split("\x00")[0]   # 문자열로 와도 NUL 앞까지만
        if value and str(value).strip():
            properties[attribute] = str(value).strip()
    return properties


#------------------------------------------------------------------
# [bong][2026-12-15] OLE 요약 정보의 썸네일(속성 17번, 클립보드 비트맵)을 그림으로 바꾼다. (MicroStation V8 등)
# -in : ole = olefile.OleFileIO
# -out: images:list
#------------------------------------------------------------------
def ole_summary_thumbnail(ole) -> list:
    if not ole.exists("\x05SummaryInformation"):
        return []
    try:
        thumbnail = ole.getproperties("\x05SummaryInformation").get(17)
    except Exception:
        return []
    if not isinstance(thumbnail, bytes):
        return []
    images = find_embedded_images(thumbnail)
    if not images:
        images = find_dib_images(thumbnail, max_tries=10)
    return images


#------------------------------------------------------------------
# [bong][2026-12-15] OLE 파일에서 그림 · 속성을 뽑는다.
# => 먼저 정해 둔 미리보기 스트림, 없으면 요약 썸네일, 그래도 없으면 모든 스트림의 PNG · JPEG(· 비트맵)
# -in : input_path:str
# -in : preferred_streams:list = 미리보기가 든 스트림 이름 (맨 끝 이름) 예: ['RevitPreview4.0']
# -option : scan_dib = True 면 모든 스트림에서 비트맵도 찾음 (Solid Edge, default=False)
# -out: properties:dict, images:list, stream_strings:list = 작은 스트림(BasicFileInfo 등)의 글
#------------------------------------------------------------------
def read_ole_native(input_path:str, preferred_streams:list, scan_dib:bool=False):
    import olefile   # pip install olefile

    properties:dict = {}
    images:list = []
    stream_strings:list = []
    ole = olefile.OleFileIO(input_path)
    properties = ole_summary_properties(ole)

    # 1) 정해 둔 미리보기 스트림
    for stream_path in ole.listdir():
        if stream_path[-1] in preferred_streams:
            images += find_embedded_images(ole.openstream(stream_path).read())

    # 2) 요약 정보 썸네일
    if not images:
        images = ole_summary_thumbnail(ole)

    # 3) 모든 스트림
    if not images:
        for stream_path in ole.listdir():
            blob = ole.openstream(stream_path).read()
            images += find_embedded_images(blob)
            if scan_dib and not images:
                images += find_dib_images(blob)

    # 작은 정보 스트림의 글 (Revit 의 BasicFileInfo : 판 · 원래 경로 · 저장자)
    for stream_path in ole.listdir():
        if stream_path[-1] in ("BasicFileInfo", "PartitionInfo"):
            stream_strings += printable_strings(ole.openstream(stream_path).read())
    ole.close()
    return properties, images, stream_strings


#------------------------------------------------------------------
# [bong][2026-12-15] Fusion 360(.f3d = zip) : Previews/*.png 그림과 속성 파일 글
# -in : input_path:str
# -out: images:list, strings:list
#------------------------------------------------------------------
def read_fusion_native(input_path:str):
    import zipfile

    images:list = []
    strings:list = []
    with zipfile.ZipFile(input_path) as archive:
        for member in archive.infolist():
            name = member.filename
            lowered = name.lower()
            if "/previews/" in lowered and lowered.endswith(".png"):
                images += find_embedded_images(archive.read(name))
            is_text_member = lowered.endswith((".json", "properties.dat", "manifest.dat"))
            if is_text_member and member.file_size <= 5_000_000:
                strings += printable_strings(archive.read(name))
    return images, strings


#------------------------------------------------------------------
# 바이트 덩어리에서 사람이 읽을 글(ASCII · UTF-16LE)을 뽑는다.
# -in : blob:bytes
# -out: strings:list
#------------------------------------------------------------------
def printable_strings(blob:bytes, limit:int=6_000_000) -> list:
    strings:list = []
    part = blob[:limit]
    for match in re.finditer(rb"[\x20-\x7e]{6,}", part):
        strings.append(match.group().decode("ascii"))
    # UTF-16LE : 영문(글자 + 00) 또는 한글(AC00~D7A3 의 아래 바이트 + 위 바이트)
    for match in re.finditer(rb"(?:[\x20-\x7e]\x00|[\x00-\xff][\xac-\xd7]){4,}", part):
        try:
            strings.append(match.group().decode("utf-16le"))
        except Exception:
            pass
    return strings


#------------------------------------------------------------------
# 상용 원본에서 뽑은 글이 판정에 쓸 만한지 본다.
# => 파일 경로 · 프로그램 내부 이름(UGS::… · PTC_… · CamelCase) · 한 낱말 · 기호 덩어리는 뺀다.
# -in : text:str
# -option : extra_words:tuple = [bong][2026-12-16] MD-010 정책 표시 사전 낱말 (default=() → 기본 NATIVE_SECURITY_WORDS 만)
#           => 정책에 새 키워드를 넣으면 상용 원본 글에서도 그 낱말이 든 글을 살린다 (워커 목록은 기본값으로만)
# -out: kind:str = 'security' (보안 표시 — 늘 넣음) | 'free' (일반 글) | '' (뺌)
#------------------------------------------------------------------
def classify_native_text(text:str, extra_words:tuple=()) -> str:
    if not (4 <= len(text) <= 200):
        return ""
    if NATIVE_PATH_PATTERN.search(text):
        return ""
    # 1) 보안 표시 : 한글은 그대로 찾고, 영어는 낱말 단위로 찾음
    #    => 'PerUnitArea' 안의 'itar' 처럼 낱말 속에 우연히 든 것을 잡지 않으려고 (2026-12-15 실제로 걸렸음)
    lowered = text.lower()
    for word in tuple(NATIVE_SECURITY_WORDS) + tuple(extra_words):   # [bong][2026-12-16] MD-010 정책 낱말도
        word = word.lower()
        is_korean_word = re.search(r"[가-힣]", word) is not None
        if is_korean_word and word in text:
            return "security"
        if not is_korean_word and re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", lowered):
            return "security"

    # 2) 프로그램 내부 이름 · 코드 · XML 은 뺌 (밑줄이 든 식별자 'TOL_FEAT' · '?EUUS_SCF' 도)
    if "::" in text or "{" in text or "_" in text or ("<" in text and ">" in text) or text.startswith("<"):
        return ""
    # [bong][2026-12-15] 띄어쓰기 없는 아주 긴 덩어리(암호화된 식별자 · 경로)가 들면 뺌
    for token in text.split():
        if len(token) > MAX_NATIVE_TOKEN_CHARS:
            return ""

    # 3) 한글 : 깨진 바이트가 한글처럼 읽히는 일이 많아 '띄어 쓴 한글 낱말 2개 이상' 일 때만
    korean_words = re.findall(r"[가-힣]{2,}", text)
    if korean_words:
        if len(korean_words) >= 2 and " " in text:
            return "free"
        return ""
    words = re.findall(r"[A-Za-z]{2,}", text)
    letter_count = 0
    for char in text:
        if char.isalpha() or char == " ":
            letter_count += 1
    is_sentence_like = len(words) >= 3 and len(text) >= 15 and " " in text
    is_mostly_letters = letter_count / len(text) >= 0.75
    if is_sentence_like and is_mostly_letters:
        return "free"
    return ""


#------------------------------------------------------------------
# SolidWorks 압축 덩어리들을 푼다. (덩어리 표시 뒤 18~600 바이트 사이에서 raw deflate 가 시작)
# -in : data:bytes = 파일 전체
# -out: blobs:list = 풀린 덩어리 목록
#------------------------------------------------------------------
def solidworks_blobs(data:bytes) -> list:
    import zlib

    blobs:list = []
    for match in re.finditer(re.escape(SOLIDWORKS_CHUNK_MARKER), data):
        for skip in range(18, 600):
            try:
                decompressor = zlib.decompressobj(-15)
                out = decompressor.decompress(data[match.start() + skip:match.start() + skip + 3_000_000])
            except Exception:
                continue
            if len(out) > 64 and decompressor.eof:
                blobs.append(out)
                break
    return blobs


#------------------------------------------------------------------
# SolidWorks 문서 속성(XML: core · custom) 에서 이름 → 값 을 뽑는다.
# -in : blobs:list
# -out: properties:dict = {'Comments': 'NIST PMI test model …', 'Author': '…', …}
#------------------------------------------------------------------
def solidworks_properties(blobs:list) -> dict:
    properties:dict = {}
    for blob in blobs:
        if b"<cp:coreProperties" not in blob and b"<Properties" not in blob:
            continue
        xml_text = blob.decode("utf-8", "ignore")
        for tag in ("dc:title", "dc:subject", "dc:creator", "cp:keywords", "dc:description", "cp:lastModifiedBy", "cp:category"):
            match = re.search(rf"<{tag}[^>]*>([^<]+)</{tag}>", xml_text)
            if match:
                properties[tag.split(":")[-1]] = match.group(1).strip()
        for match in re.finditer(r'<property[^>]*name="([^"]+)"[^>]*>\s*<vt:\w+>([^<]*)</vt:\w+>', xml_text):
            name = match.group(1)
            is_skipped = name.startswith(SOLIDWORKS_SKIP_PROPERTY_PREFIXES)
            if not is_skipped:
                properties[name.replace("SW-", "")] = match.group(2).strip()
    return properties


#------------------------------------------------------------------
# 상용 CAD 원본에서 미리보기 그림 · 속성 · 글을 뽑는다.
# -in : input_path:str, file_format:str = 'solidworks' | 'inventor' | 'catia' | 'nx_creo'
# -in : args = 명령행 인자 (out_dir · max_texts · render)
# -out: part:dict = {meta, texts, image_path, render_error} (process_2d · process_3d 와 같은 모양)
#------------------------------------------------------------------
def process_native(input_path:str, file_format:str, args) -> dict:
    with open(input_path, "rb") as f:
        data = f.read()

    properties:dict = {}
    raw_strings:list = []
    images:list = []
    program = file_format
    # [bong][2026-12-15] 도면 · 조립품 원본이면 확장자별 이름을 씀 (형식 처리는 부품과 같음)
    extension = os.path.splitext(input_path)[1].lower()
    if extension[1:].isdigit():   # Creo 판 번호 'x.asm.3'
        extension = os.path.splitext(os.path.splitext(input_path)[0])[1].lower()
    if extension in NATIVE_PROGRAM_NAMES:
        program = extension
    is_ole_file = data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # OLE 복합 파일 표시

    # [bong][2026-12-15] '.asm' 은 Creo(글 머리 '#UGC') 와 Solid Edge(OLE) 가 함께 씀
    if file_format == "asm_auto":
        if is_ole_file:
            file_format = "solidedge"
            program = "solidedge_asm"
        else:
            file_format = "creo_raw"
            program = "creo_asm"

    #==============================================================
    # 1) 형식별로 그림 · 글이 든 곳 찾기
    #==============================================================
    if file_format == "inventor":
        # Inventor : OLE 복합 파일. 요약 정보 + 스트림마다 그림
        import olefile   # pip install olefile
        if olefile.isOleFile(input_path):
            ole = olefile.OleFileIO(input_path)
            summary = ole.get_metadata()
            for attribute in ("title", "subject", "author", "keywords", "comments", "last_saved_by", "company", "manager", "category"):
                value = getattr(summary, attribute, None)
                if isinstance(value, bytes):
                    value = value.decode("utf-8", "ignore")
                if value and str(value).strip():
                    properties[attribute] = str(value).strip()
            # [bong][2026-12-15] 그림은 요약 정보(썸네일) 스트림에서만. 없을 때만 다른 스트림을 봄
            for stream_path in ole.listdir():
                if stream_path[-1] == INVENTOR_THUMBNAIL_STREAM:
                    images += find_embedded_images(ole.openstream(stream_path).read())
            if not images:
                for stream_path in ole.listdir():
                    images += find_embedded_images(ole.openstream(stream_path).read())
            ole.close()
        raw_strings = printable_strings(data)
    #-------------------------------------------------------------------
    elif file_format == "solidworks" and is_ole_file:
        # [bong][2026-12-15] 2015 이전 SolidWorks : OLE. 'PreviewPNG' 스트림(640×480) + 요약 정보
        properties, images, stream_strings = read_ole_native(input_path, preferred_streams=[SOLIDWORKS_OLE_PREVIEW_STREAM])
        raw_strings = stream_strings + printable_strings(data)
    #-------------------------------------------------------------------
    elif file_format in ("solidedge", "revit", "dgn") and is_ole_file:
        # [bong][2026-12-15] Solid Edge(스트림 속 비트맵) · Revit('RevitPreview4.0' PNG) · MicroStation V8(요약 썸네일)
        properties, images, stream_strings = read_ole_native(
            input_path, preferred_streams=[REVIT_PREVIEW_STREAM], scan_dib=(file_format == "solidedge"))
        raw_strings = stream_strings + printable_strings(data)
    #-------------------------------------------------------------------
    elif file_format == "rhino":
        # [bong][2026-12-15] Rhino : 파일 앞쪽 비트맵 + 글
        images = rhino_preview_images(data)
        raw_strings = printable_strings(data)
    #-------------------------------------------------------------------
    elif file_format == "fusion":
        # [bong][2026-12-15] Fusion 360 : zip 안 Previews/small.png + 속성 파일
        images, raw_strings = read_fusion_native(input_path)
    #-------------------------------------------------------------------
    elif file_format == "solidworks":
        # SolidWorks : 압축 덩어리 안에 그림(PNG) · 문서 속성(XML) · 글
        blobs = solidworks_blobs(data)
        for blob in blobs:
            images += find_embedded_images(blob)
            raw_strings += printable_strings(blob)
        properties = solidworks_properties(blobs)
    #-------------------------------------------------------------------
    else:
        # CATIA · NX · Creo (· MicroStation V7 처럼 미리보기가 없는 파일) : 그림(JPEG)과 속성 글이 파일에 그대로 들어 있음
        if file_format == "nx_creo":
            if data[:4] == b"#UGC":
                program = "creo"
            else:
                program = "nx"
        images = find_embedded_images(data)
        raw_strings = printable_strings(data)

    #==============================================================
    # 2) 글 고르기 : 속성 → 보안 표시 → 일반 글(최대 MAX_NATIVE_FREE_TEXTS)
    #==============================================================
    texts:list = []
    seen:set = set()
    for name, value in properties.items():
        value_text = " ".join(value.split())
        if value_text and not NATIVE_PATH_PATTERN.search(value_text) and has_word_char(value_text):
            add_text(texts=texts, seen=seen, text=f"{name}: {value_text}", max_items=args.max_texts)

    free_texts:list = []
    for raw_text in raw_strings:
        cleaned = " ".join(raw_text.split())
        text_kind = classify_native_text(cleaned, extra_words=getattr(args, "marking_words", ()))   # [bong][2026-12-16] MD-010
        if text_kind == "security":
            add_text(texts=texts, seen=seen, text=cleaned, max_items=args.max_texts)
        elif text_kind == "free" and cleaned not in free_texts:
            free_texts.append(cleaned)
    for cleaned in free_texts[:MAX_NATIVE_FREE_TEXTS]:
        add_text(texts=texts, seen=seen, text=cleaned, max_items=args.max_texts)

    #==============================================================
    # 3) 미리보기 그림 : 가장 큰 것 하나를 PNG 로 저장
    #==============================================================
    image_path = ""
    render_error = ""
    best_image = None
    for image in images:
        if best_image is None or image.size[0] * image.size[1] > best_image.size[0] * best_image.size[1]:
            best_image = image
    if best_image is None:
        render_error = "파일 안에 미리보기 그림이 없음 — STEP 으로 내보내면 그림으로도 판정할 수 있음"
    # [bong][2026-12-15] 그림도 글도 없으면 판정할 거리가 없음 → 내보내기 안내 오류 (MicroStation V7 등)
    if best_image is None and not texts:
        return {"error": "파일 안에서 미리보기 그림도 글도 찾지 못했습니다 — 그 CAD 프로그램에서 STEP(3D) 또는 DXF · DWG(2D)로 내보내 다시 보내 주세요",
                "meta": {}, "texts": [], "image_path": "", "render_error": render_error}
    elif args.render:
        image_path = os.path.join(args.out_dir, PREVIEW_PNG_NAME)
        best_image.convert("RGB").save(image_path)

    meta:dict = {
        "program": NATIVE_PROGRAM_NAMES.get(program, program),
        "preview_size": list(best_image.size) if best_image is not None else [],
        "embedded_images": len(images),
        "properties": properties,
        "free_text_total": len(free_texts),   # 거른 뒤 일반 글 수 (그중 MAX_NATIVE_FREE_TEXTS 개만 씀)
    }
    return {"meta": meta, "texts": texts, "image_path": image_path, "render_error": render_error}


#######################################################################################################
# LLM 에 넣을 요약 글 만들기
#######################################################################################################

#------------------------------------------------------------------
# 이름 목록을 '이름1, 이름2, ... (외 N개)' 글로 만든다.
# -in : names:list = ['벽체', '문', ...]
# -out: joined:str
#------------------------------------------------------------------
def join_names(names:list) -> str:
    shown = names[:MAX_NAME_LIST]
    joined = ", ".join(shown)
    hidden_count = len(names) - len(shown)
    if hidden_count > 0:
        joined += f" (외 {hidden_count}개)"
    return joined


#------------------------------------------------------------------
# 추출 결과로 LLM 에 넣을 요약 글과 '쓸 만한 글자 수'를 만든다.
# => 형식 · 작성 정보 · 이름 · 도면 글을 한국어 머리말과 함께 줄로 나열
# => content_chars 는 사람이 넣은 글(도면 글 · 작성자 · 조직 · 레이어/블록 이름)만 센다.
#    (형식 이름 'DXF' 나 판 'AutoCAD 2018' 처럼 늘 들어가는 글은 세지 않음 → 서버가 'LLM 으로 볼 만한가' 판단)
# => [bong][2026-12-16] MD-010 : 조립 순서와 절별 몫 (FR-004, plan 결정 4)
#      [CAD 파일] 머리말
#      → [표시 신호]      (budget 'markings_chars' 자 · 'markings_lines' 줄까지, 등급 높은 표시부터)
#      → [표제란 영역 글]  (budget 'titleblock_chars' 자 + 표시 신호가 남긴 몫)
#      → 작성 정보 · 레이어 · 블록 이름 · [도면 글]  (전체 'max_chars' 에서 앞 절이 쓰고 남은 몫, 넘치면 뒤를 자름)
#    => 앞 절이 짧으면 남은 몫이 다음 절로 넘어가 짧은 도면에서는 낭비가 없다.
#    => budget 이 없으면(None) 글자 수 상한 없이 예전처럼 전부 (시험 · 뷰어 호환)
# -in : file_format:str = 'dxf'
# -in : kind:str = '2d'
# -in : meta:dict = 형식별 작성 정보
# -in : texts:list = 뽑은 글
# -option : titleblock_texts:list = [bong][2026-12-16] MD-009 표제란 영역 글 (default=None → 예전 모양)
#           => 있으면 '[표제란 영역 글]' 묶음을 머리말 다음에 두고, 나머지 글은 '[도면 글]' 로 붙인다.
# -option : markings:dict = [bong][2026-12-16] MD-010 표시 신호 (default=None → [표시 신호] 절 없음)
# -option : budget:dict = [bong][2026-12-16] MD-010 {'max_chars':1500, 'markings_chars':300, 'markings_lines':10,
#                                                    'titleblock_chars':600} (default=None → 상한 없음)
# -option : report:dict = [bong][2026-12-16] MD-010 채워 돌려받을 dict (default=None)
#           => {'truncated': bool, 'markings_chars', 'titleblock_chars', 'rest_chars', 'markings_hidden', 'titleblock_hidden'}
# -out: llm_text:str = 요약 글
# -out: content_chars:int = 쓸 만한 글자 수
#------------------------------------------------------------------
def build_llm_text(file_format:str, kind:str, meta:dict, texts:list, titleblock_texts:list=None,
                   markings:dict=None, budget:dict=None, report:dict=None):
    content_chars:int = 0
    if titleblock_texts is None:
        titleblock_texts = []
    if report is None:
        report = {}

    # 0) 글자 수 몫 (budget 이 없으면 0 = 상한 없음)
    max_chars:int = 0
    markings_chars:int = 0
    markings_lines:int = 0
    titleblock_chars:int = 0
    if budget:
        max_chars = int(budget.get("max_chars", 0) or 0)
        markings_chars = int(budget.get("markings_chars", 0) or 0)
        markings_lines = int(budget.get("markings_lines", 0) or 0)
        titleblock_chars = int(budget.get("titleblock_chars", 0) or 0)
    has_limit = max_chars > 0

    #==============================================================
    # 1) 머리말 (형식 · 종류)
    #==============================================================
    kind_name = "2D 도면" if kind == "2d" else "3D 모델"
    format_name = file_format.upper()
    if file_format == "fcstd":
        format_name = "FreeCAD(FCStd)"   # [bong][2026-12-15] 'FCSTD' 보다 알아보기 쉽게
    if kind == "native":
        format_name = meta.get("program", file_format)   # [bong][2026-12-15] 상용 원본
        # [bong][2026-12-15] 상용 도면 원본은 '2D 도면' 으로 표시 (프로그램 이름에 '도면' 이 들어 있음)
        if "도면" in format_name:
            kind_name = "2D 도면"
    head_lines:list = [f"[CAD 파일] 형식: {format_name} {kind_name}"]
    used_chars = len(head_lines[0])

    #==============================================================
    # 2) [bong][2026-12-16] MD-010 : [표시 신호] — 맨 앞 (US1, FR-004)
    #==============================================================
    markings_section:list = []
    if has_marking_signal(markings):
        marking_item_lines = build_markings_lines(markings=markings)
        section_limit = 0
        if has_limit:
            section_limit = min(markings_chars, max_chars - used_chars - 1) if markings_chars > 0 else max_chars - used_chars - 1
        markings_section, used_marking_lines = fit_section(heading=MARKINGS_HEADING, lines=marking_item_lines,
                                                           max_chars=section_limit, max_lines=markings_lines)
        report["markings_hidden"] = len(marking_item_lines) - len(used_marking_lines)
    markings_used = len("\n".join(markings_section))
    if markings_section:
        used_chars += markings_used + 1
    report["markings_chars"] = markings_used

    #==============================================================
    # 3) [bong][2026-12-16] MD-009 : [표제란 영역 글] — 표시 신호 다음 (US0, FR-000)
    #    [bong][2026-12-16] MD-010 : 몫 = titleblock_chars + 표시 신호가 남긴 몫, 넘친 글은 [도면 글] 로 돌려보냄
    #==============================================================
    titleblock_section:list = []
    titleblock_set:set = set()
    if titleblock_texts:
        titleblock_item_lines:list = []
        for text in titleblock_texts:
            titleblock_item_lines.append(f"- {text}")
        section_limit = 0
        if has_limit:
            leftover_from_markings = max(0, markings_chars - markings_used)
            section_limit = titleblock_chars + leftover_from_markings if titleblock_chars > 0 else max_chars
            section_limit = min(section_limit, max_chars - used_chars - 1)
        titleblock_section, used_titleblock_lines = fit_section(heading=TITLEBLOCK_HEADING, lines=titleblock_item_lines,
                                                                max_chars=section_limit)
        report["titleblock_hidden"] = len(titleblock_item_lines) - len(used_titleblock_lines)
        # 절에 들어간 글만 '[도면 글]' 에서 뺌 (못 들어간 글은 뒤에서라도 보이게)
        for line in used_titleblock_lines:
            titleblock_set.add(line[2:])
    titleblock_used = len("\n".join(titleblock_section))
    if titleblock_section:
        used_chars += titleblock_used + 1
    report["titleblock_chars"] = titleblock_used

    #==============================================================
    # 4) 형식별 작성 정보
    #==============================================================
    rest_lines:list = []
    info_pairs:list = []   # (이름, 값, 글자 수에 셀지)
    if file_format in ("dxf", "dwg"):
        info_pairs.append(("판", meta.get("version", ""), False))
        info_pairs.append(("단위", meta.get("units", ""), False))
        info_pairs.append(("마지막 저장자", meta.get("last_saved_by", ""), True))
        info_pairs.append(("프로젝트", meta.get("project_name", ""), True))
        for property_name, property_value in meta.get("custom_properties", {}).items():
            info_pairs.append((f"도면 특성 {property_name}", property_value, True))
    #-------------------------------------------------------------------
    elif file_format == "step":
        info_pairs.append(("스키마", meta.get("schema", ""), False))
        info_pairs.append(("파일 이름", meta.get("file_name", ""), True))
        info_pairs.append(("설명", meta.get("description", ""), True))
        info_pairs.append(("작성자", meta.get("author", ""), True))
        info_pairs.append(("조직", meta.get("organization", ""), True))
        info_pairs.append(("원래 CAD 프로그램", meta.get("originating_system", ""), False))
        info_pairs.append(("내보낸 프로그램", meta.get("preprocessor", ""), False))
        security_marks = meta.get("security_classification", [])
        if security_marks:
            info_pairs.append(("보안 분류 표시", " ; ".join(security_marks), True))
    #-------------------------------------------------------------------
    elif kind == "native":
        # [bong][2026-12-15] 상용 원본 : 형상이 아니라 내장 미리보기 · 속성으로 판정함을 밝힘
        preview_size = meta.get("preview_size", [])
        preview_text = f"{preview_size[0]}×{preview_size[1]}" if preview_size else "없음"
        info_pairs.append(("읽은 방법", f"상용 원본의 내장 미리보기 그림({preview_text}) · 속성 글 (형상은 읽지 않음)", False))
    #-------------------------------------------------------------------
    elif file_format == "fcstd":
        # [bong][2026-12-15] FreeCAD 문서 정보
        info_pairs.append(("문서 이름", meta.get("doc_label", ""), True))
        info_pairs.append(("설명", meta.get("comment", ""), True))
        info_pairs.append(("작성자", meta.get("created_by", ""), True))
        info_pairs.append(("마지막 수정자", meta.get("last_modified_by", ""), True))
        info_pairs.append(("회사", meta.get("company", ""), True))
        info_pairs.append(("라이선스", meta.get("license", ""), False))
        info_pairs.append(("FreeCAD 판", meta.get("program_version", ""), False))
        object_count_text = f"{meta.get('objects', 0)}개 (보이는 형상 {meta.get('visible_shapes', 0)}개)"
        info_pairs.append(("객체 수", object_count_text, False))
    #-------------------------------------------------------------------
    elif file_format == "iges":
        info_pairs.append(("제품 id", meta.get("product_id", ""), True))
        info_pairs.append(("파일 이름", meta.get("file_name", ""), True))
        info_pairs.append(("작성자", meta.get("author", ""), True))
        info_pairs.append(("조직", meta.get("organization", ""), True))
        info_pairs.append(("원래 CAD 프로그램", meta.get("originating_system", ""), False))
        info_pairs.append(("단위", meta.get("unit_name", ""), False))
    #-------------------------------------------------------------------
    else:
        info_pairs.append(("STL 종류", meta.get("stl_type", ""), False))

    if "bounding_box" in meta:
        box = meta["bounding_box"]
        info_pairs.append(("크기(가로×세로×높이)", f"{box[0]} × {box[1]} × {box[2]}", False))

    for info_name, info_value, is_counted in info_pairs:
        value_text = " ".join(str(info_value).split())
        if not value_text or value_text.lower() in ("unknown", "none"):
            continue
        rest_lines.append(f"{info_name}: {value_text}")
        if is_counted and has_word_char(value_text):
            content_chars += len(value_text)

    #==============================================================
    # 5) 레이어 · 블록 이름 (2D)
    #==============================================================
    layer_names = meta.get("layers", [])
    if layer_names:
        joined = join_names(layer_names)
        rest_lines.append(f"레이어 이름: {joined}")
        content_chars += len(joined)

    block_names = meta.get("blocks", [])
    if block_names:
        joined = join_names(block_names)
        rest_lines.append(f"블록 이름: {joined}")
        content_chars += len(joined)

    #==============================================================
    # 6) 도면 · 모델 속 글
    #    [bong][2026-12-16] MD-009 : 표제란 묶음이 있으면 나머지 글만 '[도면 글]' 로 (같은 글을 두 번 넣지 않음)
    #==============================================================
    if titleblock_texts:
        for text in titleblock_texts:
            content_chars += len(text)
        remaining_texts:list = []
        for text in texts:
            if text in titleblock_set:
                continue
            remaining_texts.append(text)
        if remaining_texts:
            rest_lines.append("[도면 글]")
            for text in remaining_texts:
                rest_lines.append(f"- {text}")
                if text not in titleblock_texts:
                    content_chars += len(text)
        else:
            rest_lines.append("[도면 글] 없음")
    #-------------------------------------------------------------------
    elif texts:
        rest_lines.append("[도면 · 모델 속 글]")
        for text in texts:
            rest_lines.append(f"- {text}")
            content_chars += len(text)
    #-------------------------------------------------------------------
    else:
        rest_lines.append("[도면 · 모델 속 글] 없음")

    #==============================================================
    # 7) [bong][2026-12-16] MD-010 : 합치기 — 나머지 절은 남은 몫만큼 (넘치면 뒤를 자름)
    #==============================================================
    front_text = "\n".join(head_lines + markings_section + titleblock_section)
    rest_text = "\n".join(rest_lines)
    report["truncated"] = False
    if has_limit:
        rest_budget = max_chars - len(front_text) - 1   # 줄바꿈 1자
        if rest_budget < len(rest_text):
            report["truncated"] = True
            rest_text = rest_text[:max(0, rest_budget)]
    report["rest_chars"] = len(rest_text)

    llm_text = front_text
    if rest_text:
        llm_text = front_text + "\n" + rest_text
    return llm_text, content_chars


#######################################################################################################
# 진입점
#######################################################################################################

#------------------------------------------------------------------
# 명령행 인자를 읽는다.
# -out: args = argparse 결과
#------------------------------------------------------------------
def parse_args():
    parser = argparse.ArgumentParser(description="CAD 파일에서 글 · 작성 정보를 뽑고 미리보기 그림을 만든다.")
    parser.add_argument("--input", required=True, help="CAD 파일 경로 (.dxf .dwg .step .stp .iges .igs .stl .FCStd)")
    parser.add_argument("--out-dir", required=True, help="작업 폴더 (결과 JSON · 그림을 씀)")
    parser.add_argument("--dwg2dxf", default="/opt/homebrew/bin/dwg2dxf", help="LibreDWG 의 dwg2dxf 경로")
    # [bong][2026-12-16] MD-008 DWG 백엔드
    parser.add_argument("--dwg-backend", default="libredwg", choices=["libredwg", "oda", "preview", "none"],
                        help="DWG 처리 방법 (settings CAD.DWG_BACKEND)")
    parser.add_argument("--dwg-fallback", default="none", choices=["none", "preview"],
                        help="주 백엔드 변환 실패 때 대체 (settings CAD.DWG_FALLBACK)")
    parser.add_argument("--oda-converter", default="", help="ODA File Converter 실행 파일 경로 (settings CAD.ODA_CONVERTER)")
    parser.add_argument("--max-texts", type=int, default=300, help="뽑을 글 최대 개수")
    parser.add_argument("--render", type=int, default=1, help="1=미리보기 그림 만듦, 0=안 만듦")
    parser.add_argument("--dpi", type=int, default=120, help="그림 해상도 (10인치 그림 기준, 120 이면 1200px)")
    parser.add_argument("--max-faces", type=int, default=60000, help="3D 그림에 그릴 최대 삼각형 수")
    # [bong][2026-12-16] MD-009 표제란 (settings CAD.TITLEBLOCK_*)
    parser.add_argument("--titleblock-text-first", type=int, default=1,
                        help="1=표제란 영역 글을 판정 글 맨 앞에 묶음, 0=예전처럼 도면 안 순서 (TITLEBLOCK_TEXT_FIRST)")
    parser.add_argument("--titleblock-crop", default="auto", choices=["auto", "true", "false"],
                        help="표제란 고해상도 크롭 : auto=글이 적고 잉크가 많을 때만, true=늘, false=끔 (TITLEBLOCK_CROP)")
    parser.add_argument("--titleblock-dpi", type=int, default=300, help="크롭 해상도 (미리보기와 같은 10인치 축척 기준, TITLEBLOCK_DPI)")
    parser.add_argument("--titleblock-max-px", type=int, default=1600, help="크롭 그림 긴 변 최대 픽셀 (TITLEBLOCK_MAX_PX)")
    parser.add_argument("--titleblock-auto-max-texts", type=int, default=2,
                        help="auto 에서 표제란 영역 글이 이 수 이하일 때만 크롭 (TITLEBLOCK_AUTO_MAX_TEXTS)")
    parser.add_argument("--titleblock-auto-min-ink", type=float, default=0.02,
                        help="auto 에서 후보 영역 잉크 비율이 이 값 이상일 때만 크롭 (TITLEBLOCK_AUTO_MIN_INK)")
    # [bong][2026-12-16] MD-010 표시 신호 · 판정 글 몫 (정책 CAD_MARKING_* · settings LIMITS.MAX_DOC_CHARS · CAD.TEXT_BUDGET)
    parser.add_argument("--marking-keywords", default="",
                        help="표시 사전 JSON 파일 {keywords, negations, window} (서버가 정책에서 만들어 줌, 없으면 워커 기본 사전)")
    parser.add_argument("--max-chars", type=int, default=0, help="판정 글 전체 최대 글자 수 (0=상한 없음, LIMITS.MAX_DOC_CHARS)")
    parser.add_argument("--markings-chars", type=int, default=300, help="[표시 신호] 절 최대 글자 수 (TEXT_BUDGET.MARKINGS_CHARS)")
    parser.add_argument("--markings-lines", type=int, default=10, help="[표시 신호] 절 최대 줄 수 (TEXT_BUDGET.MARKINGS_LINES)")
    parser.add_argument("--titleblock-chars", type=int, default=600, help="[표제란 영역 글] 절 최대 글자 수 (TEXT_BUDGET.TITLEBLOCK_CHARS)")
    return parser.parse_args()


#------------------------------------------------------------------
# [bong][2026-12-16] MD-010 : 표시 사전 설정을 읽는다. (서버가 준 JSON 파일, 없거나 못 읽으면 워커 기본 사전)
# -in : config_path:str = '<작업 폴더>/marking_keywords.json' (빈 글이면 기본)
# -out: config:dict = cad_markings.normalize_marking_config 결과
#------------------------------------------------------------------
def load_marking_config(config_path:str) -> dict:
    raw_config = None
    if config_path:
        try:
            with open(config_path, "r", encoding="utf-8") as config_file:
                raw_config = json.load(config_file)
        except Exception as e:
            print(f"[error]load_marking_config=>표시 사전 읽기 실패, 기본 사전 사용: {e}")
            raw_config = None
    return normalize_marking_config(raw_config)


#------------------------------------------------------------------
# 워커 본체 : 형식 판별 → 2D/3D 처리 → 요약 글 → 결과 JSON
# -out: exit_code:int = 0=성공, 1=실패 (실패해도 결과 JSON 은 씀)
#------------------------------------------------------------------
def main() -> int:
    start_time = time.time()
    args = parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    result = {
        "status": "error",
        "error": "",
        "error_code": "",   # [bong][2026-12-16] MD-008
        "format": "",
        "kind": "",
        "meta": {},
        "texts": [],
        "content_chars": 0,
        "llm_text": "",
        "image_path": "",
        "render_error": "",
        "titleblock": {},                # [bong][2026-12-16] MD-009 표제란 영역 글 · 크롭 정보
        "titleblock_image_path": "",     # [bong][2026-12-16] MD-009 표제란 크롭 그림 (없으면 "")
        "markings": {},                  # [bong][2026-12-16] MD-010 표시 신호
        "llm_text_truncated": False,     # [bong][2026-12-16] MD-010 판정 글이 글자 수 상한에 잘렸는지
        "elapsed_sec": 0.0,
    }

    # [bong][2026-12-16] MD-010 : 표시 사전 (상용 원본 글 고르기에도 정책 낱말을 씀)
    marking_config = load_marking_config(config_path=args.marking_keywords)
    marking_words:list = []
    for keyword in marking_config["keywords"]:
        marking_words.append(keyword["word"])
    args.marking_words = tuple(marking_words)

    try:
        # 1) 형식 판별 (확장자)
        extension = os.path.splitext(args.input)[1].lower()
        # [bong][2026-12-15] Creo 는 'part.prt.5' 처럼 판 번호가 붙음 → 숫자 확장자면 그 앞 확장자를 씀
        if extension[1:].isdigit():
            extension = os.path.splitext(os.path.splitext(args.input)[0])[1].lower()
        file_format = EXTENSION_TO_FORMAT.get(extension, "")
        if not file_format:
            result["error"] = f"지원하지 않는 CAD 확장자: {extension}"
            write_result(result=result, out_dir=args.out_dir)
            return 1
        if not os.path.isfile(args.input):
            result["error"] = f"파일 없음: {args.input}"
            write_result(result=result, out_dir=args.out_dir)
            return 1

        kind = FORMAT_TO_KIND[file_format]
        result["format"] = file_format
        result["kind"] = kind

        # 2) 2D / 3D 처리
        if kind == "2d":
            part = process_2d(input_path=args.input, file_format=file_format, args=args)
        elif kind == "native":
            part = process_native(input_path=args.input, file_format=file_format, args=args)   # [bong][2026-12-15]
        else:
            part = process_3d(input_path=args.input, file_format=file_format, args=args)

        if part.get("error"):
            result["error"] = part["error"]
            result["error_code"] = part.get("error_code", "")   # [bong][2026-12-16] MD-008 (예: UNSUPPORTED_FORMAT)
            write_result(result=result, out_dir=args.out_dir)
            return 1

        # 3) 요약 글
        #    [bong][2026-12-16] MD-009 : 표제란 영역 글을 맨 앞에 (TITLEBLOCK_TEXT_FIRST 가 켜져 있을 때만)
        titleblock = part.get("titleblock", {})
        titleblock_texts_first:list = []
        if titleblock.get("text_first"):
            titleblock_texts_first = titleblock.get("texts", [])
        #==============================================================
        # [bong][2026-12-16] MD-010 : 표시 신호 모으기 → 판정 글 맨 앞 [표시 신호] (절별 몫 · 글자 수 상한)
        #   => 표제란 영역 글은 TITLEBLOCK_TEXT_FIRST 와 상관없이 '표제란' 출처로 대조 (위치를 알면)
        #==============================================================
        markings = extract_markings(meta=part["meta"], texts=part["texts"], titleblock_texts=titleblock.get("texts", []),
                                    config=marking_config)
        budget = {
            "max_chars": args.max_chars,
            "markings_chars": args.markings_chars,
            "markings_lines": args.markings_lines,
            "titleblock_chars": args.titleblock_chars,
        }
        text_report:dict = {}
        llm_text, content_chars = build_llm_text(
            file_format=file_format, kind=kind, meta=part["meta"], texts=part["texts"],
            titleblock_texts=titleblock_texts_first,
            markings=markings, budget=budget, report=text_report,
        )
        result["markings"] = markings
        result["llm_text_truncated"] = bool(text_report.get("truncated", False))

        result["status"] = "success"
        result["meta"] = part["meta"]
        result["texts"] = part["texts"]
        result["content_chars"] = content_chars
        result["llm_text"] = llm_text
        result["image_path"] = part["image_path"]
        result["render_error"] = part["render_error"]
        # [bong][2026-12-16] MD-009 : 표제란 정보 · 크롭 그림 (2D DXF · DWG 변환본만, 그 밖에는 빈 값)
        result["titleblock"] = titleblock
        result["titleblock_image_path"] = part.get("titleblock_image_path", "")

    except Exception as e:
        result["status"] = "error"
        result["error"] = f"CAD 처리 중 오류: {e}"

    result["elapsed_sec"] = round(time.time() - start_time, 2)
    write_result(result=result, out_dir=args.out_dir)

    if result["status"] == "success":
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
