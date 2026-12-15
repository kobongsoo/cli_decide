#----------------------------------------------------------------------
# Struct-DocParse-OCR-rust 연동 모듈
# - 설치 : lib/ 폴더에 struct_docparse 라이브러리 필요 (release에서 압축 풀기)
# - 실행 : from src.extractor.doc_parser import parse_document
# - 출처 : /project/Struct-DocParse-OCR-rust/dist/struct_docparse-0.7.0-1feb569-macos-arm64/
#         bindings/python/struct_docparse.py (ctypes 래퍼 참조)
#----------------------------------------------------------------------
# 동작 방식:
#   1) Python ctypes 래퍼를 직접(import)하여 DocParser 객체로 파싱
#   2) ctypes 실패 시 → sdp CLI subprocess 호출로 폴백
#   3) 파싱 결과(블록 JSON)를 반환
#
# 파싱 결과 구조:
#   {
#     "format": "structured" | "legacy",
#     "title": "문서 제목",
#     "pages": [...],
#     "blocks": [
#       {"type": "heading", "text": "...", "page": 0, ...},
#       {"type": "paragraph", "text": "...", "page": 0, ...},
#       ...
#     ],
#     "raw_text": "legacy 형식의 평문",
#     ...
#   }
#----------------------------------------------------------------------

import ctypes
import json
import os
import subprocess
import threading   # [bong][2026-12-09] 파서 객체를 여러 요청이 함께 쓸 때 순서대로 쓰도록 잠금
from typing import Dict, List, Optional, Tuple

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# Struct-DocParse-OCR-rust 라이브러리 기본 경로
# [bong][2026-12-09] 서버는 settings.yaml 의 DOCPARSER.LIB_DIR 를 넘기고, 이 값은 settings 가 없을 때만 쓴다 (L4)
# [bong][2026-12-08] 볼륨 이름이 중국어(数据)로 잘못 적혀 라이브러리를 못 찾던 문제 수정 => /Volumes/데이터
_DEFAULT_LIB_DIR = "/Volumes/데이터/project/Struct-DocParse-OCR-rust/dist/struct_docparse-0.7.0-1feb569-macos-arm64/lib"

# ctypes 래퍼 모듈 경로
# [bong][2026-12-08] 볼륨 이름 수정 (数据 → 데이터)
_DEFAULT_BINDING_PATH = "/Volumes/데이터/project/Struct-DocParse-OCR-rust/dist/struct_docparse-0.7.0-1feb569-macos-arm64/bindings/python/struct_docparse.py"

# DocParser 클래스 캐시 (한 번만 로드해서 재사용)
_g_docparser_class = None

# [bong][2026-12-09] DocParser '객체' 캐시 (L6) => dll 경로 → 열어 둔 DocParser
#   => 예전에는 문서마다 DocParser 를 새로 만들어 dylib · OCR 모델을 매번 다시 올렸다 (느림).
#   => 한 번 열어 두고 재사용한다. 파서 안의 '마지막 오류' 값이 공유되므로 parse 는 잠금으로 한 번에 하나씩.
_g_docparser_instances:Dict[str, object] = {}
_g_docparser_lock = threading.Lock()


#------------------------------------------------------------------
# lib 폴더에 맞는 파이썬 바인딩(struct_docparse.py) 경로를 찾는다.
# [bong][2026-12-09] 새로 추가 (L6)
#   => 예전에는 바인딩 경로가 0.7.0 상수로 박혀 있어서, settings 의 LIB_DIR 을 다른 판으로 바꿔도
#      바인딩은 0.7.0 그대로 쓰였다. 릴리스 폴더 구조(lib/ 옆에 bindings/python/)를 따라 찾는다.
# -in : lib_dir = '/.../struct_docparse-0.7.0-1feb569-macos-arm64/lib'
# -out: binding_path:str = '/.../struct_docparse-0.7.0-1feb569-macos-arm64/bindings/python/struct_docparse.py'
#                          (없으면 기본 상수 경로)
#------------------------------------------------------------------
def _find_binding_path(lib_dir:str) -> str:
    release_dir = os.path.dirname(os.path.normpath(lib_dir))   # lib/ 의 상위 = 릴리스 폴더
    candidate = os.path.join(release_dir, "bindings", "python", "struct_docparse.py")
    if os.path.exists(candidate):
        return candidate
    return _DEFAULT_BINDING_PATH


#------------------------------------------------------------------
# ctypes 래퍼 모듈을 import하고 DocParser 클래스를 반환한다.
# [bong][2026-12-09] lib_dir 인자 추가 => lib 폴더에 맞는 바인딩을 씀 (L6)
# -option : lib_dir = lib/ 폴더 경로 (default=_DEFAULT_LIB_DIR)
# -out: type = DocParser 클래스. 실패하면 None.
#----------------------------------------------------------------------
def _load_docparser_class(lib_dir:str = _DEFAULT_LIB_DIR):
    """ctypes 래퍼 모듈을 import하고 DocParser 클래스를 반환한다."""
    global _g_docparser_class

    # 이미 로드했으면 그대로 반환
    if _g_docparser_class is not None:
        return _g_docparser_class

    # ctypes 래퍼 파일이 있으면 import
    binding_path = _find_binding_path(lib_dir)
    if os.path.exists(binding_path):
        import importlib.util
        spec = importlib.util.spec_from_file_location("struct_docparse", binding_path)
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            _g_docparser_class = getattr(module, "DocParser", None)
            return _g_docparser_class

    return None


#------------------------------------------------------------------
# sdp CLI 경로 반환
# -in : lib_dir = Struct-DocParse-OCR-rust lib/ 폴더 경로
# -out: str = sdp 실행 파일 경로. 없으면 빈 문자열.
#----------------------------------------------------------------------
def _find_sdp_cli(lib_dir:str) -> str:
    """sdp CLI 실행 파일 경로를 반환한다."""
    # 리눅스: lib/sdp
    # Windows: lib/sdp.exe
    for name in ("sdp", "sdp.exe"):
        path = os.path.join(lib_dir, name)
        if os.path.exists(path):
            return path
    return ""


#------------------------------------------------------------------
# sdp CLI로 문서를 파싱한다. (ctypes 래퍼 실패 시 폴백)
# -in : file_path = 파싱할 파일 경로
# -in : lib_dir = Struct-DocParse-OCR-rust lib/ 폴더 경로
# -out: Tuple[dict, int] = (파싱 결과 dict, 에러코드)
#        에러코드: 0=성공, 3001=sdp CLI 없음, 3002= 파싱 실패
#----------------------------------------------------------------------
def _parse_with_cli(file_path:str, lib_dir:str) -> Tuple[dict, int]:
    """sdp CLI로 문서를 파싱한다."""
    sdp_path = _find_sdp_cli(lib_dir)
    if not sdp_path:
        print(f"[error]_parse_with_cli=>sdp CLI를 찾을 수 없음: {lib_dir}")
        return {}, 3001

    try:
        # sdp parse 명령 실행
        # 출력: JSON을 stdout으로 받음
        result = subprocess.run(
            [sdp_path, "parse", file_path],
            capture_output=True,
            text=True,
            timeout=120,  # 2분 타임아웃
            cwd=lib_dir,  # 라이브러리 옆에서 실행 (런타임/모델 찾음)
        )

        if result.returncode != 0:
            # 에러 출력에서 메시지 추출
            error_msg = result.stderr[:500] if result.stderr else "알 수 없는 오류"
            print(f"[error]_parse_with_cli=>sdp CLI 실패: {error_msg}")
            return {}, 3002

        # stdout을 JSON으로 파싱
        doc = json.loads(result.stdout)
        return doc, 0

    except subprocess.TimeoutExpired:
        print(f"[error]_parse_with_cli=>타임아웃: {file_path}")
        return {}, 3002

    except json.JSONDecodeError as e:
        print(f"[error]_parse_with_cli=>JSON 파싱 실패: {e}")
        return {}, 3002

    except Exception as e:
        print(f"[error]_parse_with_cli=>{e}")
        return {}, 3002


#------------------------------------------------------------------
# ctypes 래퍼로 문서를 파싱한다.
# -in : file_path = 파싱할 파일 경로
# -in : lib_dir = Struct-DocParse-OCR-rust lib/ 폴더 경로
# -out: Tuple[dict, int] = (파싱 결과 dict, 에러코드)
#        에러코드: 0=성공, 3001=래퍼 없음, 3002= DLL 없음, 3003=파싱 실패
#----------------------------------------------------------------------
def _parse_with_ctypes(file_path:str, lib_dir:str) -> Tuple[dict, int]:
    """ctypes 래퍼로 문서를 파싱한다."""
    # DocParser 클래스 로드
    DocParser = _load_docparser_class(lib_dir)   # [bong][2026-12-09] lib_dir 에 맞는 바인딩
    if DocParser is None:
        return {}, 3001

    # 라이브러리 경로 찾기 (macOS: libstruct_docparse.dylib, 리눅스: libstruct_docparse.so, Windows: struct_docparse.dll)
    dll_path = ""
    for name in ("libstruct_docparse.dylib", "libstruct_docparse.so", "struct_docparse.dll"):
        candidate = os.path.join(lib_dir, name)
        if os.path.exists(candidate):
            dll_path = candidate
            break

    if not dll_path:
        print(f"[error]_parse_with_ctypes=>DLL을 찾을 수 없음: {lib_dir}")
        return {}, 3002

    #==============================================================
    # [bong][2026-12-09] 파서 객체를 한 번만 만들고 재사용 (L6)
    #   => 예전 : 문서마다 'with DocParser(...)' 로 열고 닫아 dylib · OCR 모델을 매번 다시 올렸다.
    #   => 파싱이 실패하면 그 객체는 버리고 다음 요청에서 새로 연다 (망가진 상태를 계속 쓰지 않도록).
    #==============================================================
    with _g_docparser_lock:
        try:
            parser = _g_docparser_instances.get(dll_path)
            if parser is None:
                # DocParser 생성 (OCR 켬, inline 모드)
                parser = DocParser(dll_path, {"ocr": {"enabled": True, "mode": "inline"}})
                _g_docparser_instances[dll_path] = parser
                print(f"*DocParser 생성 (이후 재사용): {dll_path}")

            # 문서 파싱
            doc = parser.parse(file_path)
            return doc, 0

        except Exception as e:
            print(f"[error]_parse_with_ctypes=>{e}")
            _close_cached_parser(dll_path)
            return {}, 3003


#------------------------------------------------------------------
# 캐시해 둔 DocParser 객체를 닫고 캐시에서 뺀다.
# [bong][2026-12-09] 새로 추가 (L6)
# -in : dll_path = 캐시 키 (dll 경로)
# -out: 없음
#------------------------------------------------------------------
def _close_cached_parser(dll_path:str):
    parser = _g_docparser_instances.pop(dll_path, None)
    if parser is None:
        return
    try:
        parser.close()
    except Exception as e:
        print(f"[error]_close_cached_parser=>{e}")


#------------------------------------------------------------------
# 캐시해 둔 DocParser 객체를 모두 닫는다. (서버 종료 때 호출)
# [bong][2026-12-09] 새로 추가 (L6)
# -out: 없음
#------------------------------------------------------------------
def close_all_parsers():
    with _g_docparser_lock:
        dll_paths = list(_g_docparser_instances.keys())
        for dll_path in dll_paths:
            _close_cached_parser(dll_path)


#------------------------------------------------------------------
# 문서를 파싱한다. (ctypes 우선, 실패 시 CLI 폴백)
# -in : file_path = 파싱할 파일 경로 (로컬 파일만)
# -option : lib_dir = Struct-DocParse-OCR-rust lib/ 폴더 경로
# -out: Tuple[dict, int] = (파싱 결과 dict, 에러코드)
#        에러코드: 0=성공, 1001=파일 없음, 3001~3003=파싱 실패 종류별
#
# 파싱 결과 dict 구조:
#   {
#     "format": "structured" | "legacy",
#     "title": "문서 제목",
#     "pages": [{"page": 0, "width": ..., "height": ...}, ...],
#     "blocks": [
#       {"type": "heading"|"paragraph"|"list_item"|"table"|"caption"|"code"|
#        "header"|"footer"|"page_number"|"toc"|"note",
#        "text": "블록 텍스트",
#        "page": 페이지번호,
#        "source": "body"|"extra"|"ocr"|"ocr_fix",
#        ...
#       },
#       ...
#     ],
#     "raw_text": "legacy 형식의 평문 텍스트",
#     "warnings": [...],
#   }
#----------------------------------------------------------------------
def parse_document(
    file_path:str,
    lib_dir:str = _DEFAULT_LIB_DIR,
) -> Tuple[dict, int]:
    """문서를 파싱한다. (ctypes 우선, 실패 시 CLI 폴백)"""
    assert file_path, "file_path is empty"
    assert os.path.exists(file_path), f"file not found: {file_path}"

    # 1) ctypes 래퍼로 시도
    doc, error = _parse_with_ctypes(file_path, lib_dir)
    if error == 0:
        return doc, 0

    # 2) ctypes 실패 → CLI 폴백
    print(f"[info]parse_document=>ctypes 실패(code={error}), CLI 폴백 시도")
    doc, error = _parse_with_cli(file_path, lib_dir)
    if error == 0:
        return doc, 0

    # 3) 둘 다 실패
    print(f"[error]parse_document=>모든 파싱 방식 실패: {file_path}")
    return {}, error