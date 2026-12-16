#----------------------------------------------------------------------
# DWG 변환 백엔드 — DWG 를 DXF(또는 내장 미리보기 그림)로 바꾸는 방법을 설정으로 고른다 (MD-008)
# - 설치 : 없음 (표준 라이브러리) — preview 만 Pillow 를 씀 (src/cad/dwg_preview.py)
# - 실행 : from src.cad.dwg_backends import get_converter, backend_status
# - 출처 : specs/MD-008-dwg-backend-adapter (FR-001 ~ FR-004)
#          LibreDWG dwg2dxf  https://www.gnu.org/software/libredwg/  (GPLv3 — 고객 배포판에 넣지 않음)
#          ODA File Converter https://www.opendesign.com/guestfiles/oda_file_converter (무료 배포 도구, 명령줄)
#----------------------------------------------------------------------
# 백엔드 (settings CAD.DWG_BACKEND) :
#   libredwg : GNU LibreDWG 의 dwg2dxf 를 별도 프로세스로 실행 (개발 기본값 — 예전과 같음)
#   oda      : ODA File Converter 를 별도 프로세스로 실행 (입력 · 출력 폴더 단위로 동작 → 요청마다 임시 폴더)
#   preview  : 변환기 없이 DWG 안의 미리보기 그림을 꺼냄 (kind='image', DXF 를 만들지 않음)
#   none     : DWG 를 읽지 않음 → UNSUPPORTED_FORMAT 안내
# 대체 (settings CAD.DWG_FALLBACK) : none | preview — 주 백엔드가 실패하면 미리보기로 판정
#
# 공통 규칙 : 변환기는 경고가 있어도 0 이 아닌 종료 코드를 낼 수 있어서, 종료 코드보다 '출력 파일이 생겼는지'로 판단한다.
# 보안 : 변환기 경로는 settings 값만 쓴다 (요청으로 실행 파일을 지정할 수 없음).
#----------------------------------------------------------------------
# 호출 예시
# converter = get_converter(backend='libredwg', dwg2dxf_path='/opt/homebrew/bin/dwg2dxf')
# output_path, error_message = converter.convert(dwg_path='/…/도면.dwg', out_dir='/tmp/작업', timeout_sec=120)
# converter.kind      # 'dxf' 면 output_path 는 DXF, 'image' 면 미리보기 PNG (converter.last_info 에 형식 · 크기)
# backend_status({'CAD': {'DWG_BACKEND': 'oda', 'ODA_CONVERTER': ''}})   # /models 용 상태
#----------------------------------------------------------------------

import glob
import os
import shutil
import subprocess

# 전역 변수들 선언
#----------------------------------------------------------------------
BACKENDS = ["libredwg", "oda", "preview", "none"]
FALLBACKS = ["none", "preview"]
DEFAULT_BACKEND = "libredwg"
DEFAULT_DWG2DXF = "/opt/homebrew/bin/dwg2dxf"
CONVERTED_DXF_NAME = "converted_from_dwg.dxf"
DWG_PREVIEW_PNG_NAME = "dwg_preview.png"
ODA_OUTPUT_VERSION = "ACAD2018"   # ODA 가 쓸 DXF 판
# 결과의 dwg_source 값 (FR-002b)
SOURCE_LIBREDWG = "dxf_libredwg"
SOURCE_ODA = "dxf_oda"
SOURCE_PREVIEW = "embedded_preview"
# none 백엔드 · 미리보기 없음 안내
NONE_MESSAGE = ("DWG 변환기 미설치(배포 구성) — 이 서버는 DWG 를 읽지 않습니다. "
                "CAD 프로그램에서 DXF(.dxf)로 내보내 다시 보내 주세요.")
NO_PREVIEW_MESSAGE = "미리보기 없음 — DXF(.dxf)로 내보내 다시 보내 주세요"


#######################################################################################################
# 백엔드 공통 모양 (FR-001)
#   name : 'libredwg' 등, kind : 'dxf' | 'image' | 'none', source : 결과 dwg_source 값
#   available() : 변환기가 준비됐는지, convert() : (출력 경로, 오류 글)
#######################################################################################################
class DwgConverter:
    name = "base"
    kind = "dxf"
    source = ""

    def __init__(self):
        self.last_info:dict = {}   # 마지막 변환의 추가 정보 (preview : 형식 · 크기)

    def available(self) -> bool:
        return False

    def tool_path(self) -> str:
        return ""

    def convert(self, dwg_path:str, out_dir:str, timeout_sec:int = 120):
        raise NotImplementedError


#------------------------------------------------------------------
# 출력 파일이 생겼는지 (크기 0 보다 큼)
#------------------------------------------------------------------
def _has_output(path:str) -> bool:
    return bool(path) and os.path.exists(path) and os.path.getsize(path) > 0


#######################################################################################################
# libredwg : dwg2dxf -y -o <출력.dxf> <입력.dwg>
#######################################################################################################
class LibreDwgConverter(DwgConverter):
    name = "libredwg"
    kind = "dxf"
    source = SOURCE_LIBREDWG

    def __init__(self, dwg2dxf_path:str = DEFAULT_DWG2DXF):
        super().__init__()
        self.dwg2dxf_path = dwg2dxf_path

    def tool_path(self) -> str:
        return self.dwg2dxf_path or ""

    def available(self) -> bool:
        return bool(self.dwg2dxf_path) and os.path.exists(self.dwg2dxf_path)

    #------------------------------------------------------------------
    # -in : dwg_path · out_dir, -option : timeout_sec (default=120)
    # -out: (dxf_path:str, error_message:str) — 실패하면 ('', 이유)
    #------------------------------------------------------------------
    def convert(self, dwg_path:str, out_dir:str, timeout_sec:int = 120):
        assert dwg_path, f'dwg_path is empty'
        if not self.available():
            return "", f"dwg2dxf 변환기가 없습니다: {self.dwg2dxf_path} (brew install libredwg)"

        dxf_path = os.path.join(out_dir, CONVERTED_DXF_NAME)
        command = [self.dwg2dxf_path, "-y", "-o", dxf_path, dwg_path]   # -y : 있으면 덮어씀, -o : 출력 파일
        try:
            # errors="replace" : 변환기가 UTF-8 이 아닌 바이트를 찍어도 죽지 않게
            completed = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            return "", f"DWG 변환 시간 초과 ({timeout_sec}초)"

        if not _has_output(dxf_path):
            stderr_tail = completed.stderr.strip()[-300:]   # 오류 메시지 끝부분만
            return "", f"DWG 변환 실패 (code={completed.returncode}): {stderr_tail}"
        return dxf_path, ""


#######################################################################################################
# oda : ODAFileConverter <입력폴더> <출력폴더> <출력판> DXF <재귀 0> <검사 1> <파일 거르개>
#   => 폴더 단위로 동작하므로 요청마다 작업 폴더 안에 oda_in · oda_out 을 따로 만든다 (동시 요청 충돌 방지)
#######################################################################################################
class OdaConverter(DwgConverter):
    name = "oda"
    kind = "dxf"
    source = SOURCE_ODA

    def __init__(self, converter_path:str = "", output_version:str = ODA_OUTPUT_VERSION):
        super().__init__()
        self.converter_path = converter_path
        self.output_version = output_version

    def tool_path(self) -> str:
        return self.converter_path or ""

    def available(self) -> bool:
        return bool(self.converter_path) and os.path.exists(self.converter_path)

    def convert(self, dwg_path:str, out_dir:str, timeout_sec:int = 120):
        assert dwg_path, f'dwg_path is empty'
        if not self.available():
            return "", f"ODA File Converter 가 없습니다: {self.converter_path or '(CAD.ODA_CONVERTER 비어 있음)'}"

        # 1) 이 요청만의 입력 · 출력 폴더 (입력은 복사 — 원본 폴더의 다른 DWG 까지 변환하지 않게)
        input_dir = os.path.join(out_dir, "oda_in")
        output_dir = os.path.join(out_dir, "oda_out")
        os.makedirs(input_dir, exist_ok=True)
        os.makedirs(output_dir, exist_ok=True)
        input_copy = os.path.join(input_dir, "input.dwg")
        shutil.copyfile(dwg_path, input_copy)

        # 2) 실행
        command = [self.converter_path, input_dir, output_dir, self.output_version, "DXF", "0", "1", "*.DWG"]
        try:
            completed = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            return "", f"DWG 변환 시간 초과 ({timeout_sec}초, ODA)"

        # 3) 출력 폴더에서 DXF 찾기 (대소문자 무관)
        found_paths = sorted(glob.glob(os.path.join(output_dir, "*.dxf")) + glob.glob(os.path.join(output_dir, "*.DXF")))
        for found_path in found_paths:
            if _has_output(found_path):
                dxf_path = os.path.join(out_dir, CONVERTED_DXF_NAME)
                shutil.move(found_path, dxf_path)
                return dxf_path, ""
        stderr_tail = (completed.stderr or completed.stdout or "").strip()[-300:]
        return "", f"DWG 변환 실패 (ODA, code={completed.returncode}): {stderr_tail}"


#######################################################################################################
# preview : DWG 내장 미리보기 → PNG (kind='image')
#######################################################################################################
class PreviewConverter(DwgConverter):
    name = "preview"
    kind = "image"
    source = SOURCE_PREVIEW

    def available(self) -> bool:
        return True   # 외부 도구 없음

    #------------------------------------------------------------------
    # -out: (png_path:str, error_message:str) — 성공하면 self.last_info = {format, width, height, byte_size, candidates}
    #------------------------------------------------------------------
    def convert(self, dwg_path:str, out_dir:str, timeout_sec:int = 120):
        assert dwg_path, f'dwg_path is empty'
        # Pillow 가 필요한 때만 import. 서버에서는 src.cad 패키지 안, 워커에서는 같은 폴더의 단독 모듈
        if __package__:
            from .dwg_preview import extract_best_preview
        else:
            from dwg_preview import extract_best_preview

        png_path = os.path.join(out_dir, DWG_PREVIEW_PNG_NAME)
        best, message = extract_best_preview(dwg_path=dwg_path, png_path=png_path)
        if best is None:
            return "", f"{NO_PREVIEW_MESSAGE} ({message})"
        self.last_info = best
        return png_path, ""


#######################################################################################################
# none : DWG 를 읽지 않음
#######################################################################################################
class NoneConverter(DwgConverter):
    name = "none"
    kind = "none"
    source = ""

    def available(self) -> bool:
        return False

    def convert(self, dwg_path:str, out_dir:str, timeout_sec:int = 120):
        return "", NONE_MESSAGE


#------------------------------------------------------------------
# 이름으로 백엔드를 만든다. (모르는 이름이면 ValueError — 설정 오타를 조용히 넘기지 않음)
# -in : backend:str = 'libredwg' | 'oda' | 'preview' | 'none'
# -option : dwg2dxf_path · oda_converter_path:str = 변환기 경로 (settings 값)
# -out: converter:DwgConverter
#------------------------------------------------------------------
def get_converter(backend:str, dwg2dxf_path:str = DEFAULT_DWG2DXF, oda_converter_path:str = "") -> DwgConverter:
    backend = (backend or DEFAULT_BACKEND).strip().lower()
    if backend == "libredwg":
        return LibreDwgConverter(dwg2dxf_path=dwg2dxf_path)
    elif backend == "oda":
        return OdaConverter(converter_path=oda_converter_path)
    elif backend == "preview":
        return PreviewConverter()
    elif backend == "none":
        return NoneConverter()
    raise ValueError(f"알 수 없는 CAD.DWG_BACKEND: {backend} (쓸 수 있는 값: {BACKENDS})")


#------------------------------------------------------------------
# settings 의 CAD 절로 변환기 상태를 만든다. (/models 응답용, FR-004)
# -out: status:dict = {'backend', 'fallback', 'tool_path', 'available', 'gpl', 'error'}
#------------------------------------------------------------------
def backend_status(settings:dict) -> dict:
    cad_section = (settings or {}).get("CAD") or {}
    backend = str(cad_section.get("DWG_BACKEND") or DEFAULT_BACKEND).strip().lower()
    fallback = str(cad_section.get("DWG_FALLBACK") or "none").strip().lower()
    status = {"backend": backend, "fallback": fallback, "tool_path": "", "available": False,
              "gpl": backend == "libredwg", "error": ""}
    try:
        converter = get_converter(backend=backend, dwg2dxf_path=str(cad_section.get("DWG2DXF") or DEFAULT_DWG2DXF),
                                  oda_converter_path=str(cad_section.get("ODA_CONVERTER") or ""))
        status["tool_path"] = converter.tool_path()
        status["available"] = converter.available()
    except ValueError as e:
        status["error"] = str(e)
    if fallback not in FALLBACKS:
        status["error"] = (status["error"] + " " if status["error"] else "") + f"알 수 없는 CAD.DWG_FALLBACK: {fallback}"
    return status
