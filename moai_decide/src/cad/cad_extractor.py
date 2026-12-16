#----------------------------------------------------------------------
# CAD 추출 서버 래퍼 — CAD 워커(subprocess)를 띄우고 결과 JSON 을 읽는다.
# - 설치 : 없음 (표준 라이브러리만 사용) — 무거운 패키지는 워커 쪽 가상환경(.venv_cad)에 있음
# - 실행 : from src.cad.cad_extractor import extract_cad, is_cad_path
# - 출처 : src/extractor/video_extractor.py (동영상 워커 호출 방식을 그대로 따름)
# - 주의 : 이 모듈은 서버(Python 3.9)에서 실행된다.
#          ezdxf · trimesh · OCP 는 서버 파이썬에 없어서 워커(src/cad/cad_worker.py)가 처리한다.
#----------------------------------------------------------------------
# 처리 흐름:
#   1) settings.yaml 의 CAD 섹션 읽기 (없으면 기본값)
#   2) 요청마다 작업 폴더 만들기 (<TMP_DIR>/<uuid>)
#   3) URL 이면 작업 폴더로 내려받기 (문서 로더의 download_url 재사용)
#   4) 워커 실행 → <작업 폴더>/cad_result.json 읽기
#   5) 다 쓴 작업 폴더는 remove_cad_work_dir() 로 지움 (KEEP_WORK_DIR=true 면 남김)
#----------------------------------------------------------------------
#
# 호출 예시
# from src.cad.cad_extractor import extract_cad, remove_cad_work_dir
# cad_result, error = extract_cad(path='/Volumes/데이터/dataset/캐드/2d_dwg/example_2018.dwg', settings=settings)
# if error == 0:
#     print(cad_result['llm_text'])      # LLM 에 넣을 요약 글
#     print(cad_result['image_path'])    # 미리보기 PNG
#     print(cad_result['titleblock_image_path'])   # [bong][2026-12-16] MD-009 표제란 크롭 PNG (없으면 "")
# remove_cad_work_dir(cad_result=cad_result, settings=settings)
#----------------------------------------------------------------------

import json
import os
import shutil
import subprocess
import tempfile
import uuid

from src.loader.doc_loader import download_url, is_url

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
# CAD 로 보는 확장자 (워커의 EXTENSION_TO_FORMAT 과 같게 유지)
# [bong][2026-12-15] FreeCAD 문서(.FCStd) 추가 — zip 안의 Document.xml · BREP 형상을 워커가 직접 읽음
CAD_EXTENSIONS:set = {".dxf", ".dwg", ".step", ".stp", ".iges", ".igs", ".stl", ".fcstd",
                      # [bong][2026-12-15] 상용 부품 원본 — 형상 대신 파일 안의 미리보기 그림 · 속성 글로 판정
                      ".sldprt", ".ipt", ".catpart", ".prt",
                      # [bong][2026-12-15] 상용 도면 원본 — 미리보기(도면 한 장 전체) · 속성 글로 판정
                      ".slddrw", ".idw", ".catdrawing",
                      # [bong][2026-12-15] 상용 조립품 · 그 밖의 상용 원본 — 미리보기 · 속성 글로 판정
                      ".sldasm", ".iam", ".catproduct", ".asm", ".par", ".psm",
                      ".3dm", ".f3d", ".rvt", ".rfa", ".dgn"}
READABLE_FORMATS_TEXT:str = ("DXF · DWG · STEP · IGES · STL · FreeCAD FCStd · "
                             "상용 원본(미리보기 그림) SolidWorks · Inventor · CATIA V5 · NX · Creo · Solid Edge · "
                             "Rhino · Fusion 360 · Revit · MicroStation V8")   # [bong][2026-12-15] 안내 글에 쓰는 '읽는 형식' 목록

#==============================================================
# [bong][2026-12-15] 읽지 못하는 상용 · 기타 CAD 형식 → 무엇으로 내보내 다시 보내야 하는지 안내
#   => 상용 CAD 원본은 무료로 읽을 방법이 없다 (그 프로그램이나 유료 변환 라이브러리가 필요).
#      예전에는 CAD 로 알아보지 못해 문서 파서로 가서 '글 추출 실패' 처럼 엉뚱한 오류가 났다.
#   (확장자: (프로그램 이름, 내보낼 형식))
#==============================================================
EXPORT_3D:str = "STEP(.step)"
EXPORT_2D:str = "DXF(.dxf) 또는 DWG(.dwg)"
NATIVE_CAD_FORMATS:dict = {
    # [bong][2026-12-15] .sldprt · .ipt · .catpart · .prt 부품 원본은 이제 미리보기 그림 · 속성으로 읽으므로 여기서 뺐다
    # [bong][2026-12-15] .slddrw · .idw · .catdrawing 도면 원본도 이제 읽으므로 뺐다
    # [bong][2026-12-15] 조립품(.sldasm · .iam · .catproduct · .asm) · Solid Edge · Rhino · Fusion 360 · Revit · MicroStation 도 읽으므로 뺐다
    #   => 남은 것은 미리보기가 없는 형식(Parasolid · ACIS — 형상만 있음), 예제를 못 구한 형식(JT · SketchUp), 메시 형식
    ".x_t": ("Parasolid", EXPORT_3D),
    ".x_b": ("Parasolid", EXPORT_3D),
    ".sat": ("ACIS", EXPORT_3D),
    ".jt": ("JT", EXPORT_3D),
    ".skp": ("SketchUp", EXPORT_3D),
    ".obj": ("OBJ 메시", "STL(.stl) 또는 STEP(.step)"),
    ".3mf": ("3MF 메시", "STL(.stl) 또는 STEP(.step)"),
    ".ply": ("PLY 메시", "STL(.stl)"),
}

RESULT_JSON_PREFIX:str = "*RESULT_JSON:"   # 워커가 표준출력에 찍는 접두사
RESULT_JSON_NAME:str = "cad_result.json"   # 워커가 쓰는 결과 파일 이름
MARKING_CONFIG_NAME:str = "marking_keywords.json"   # [bong][2026-12-16] MD-010 워커에 넘기는 표시 사전 파일 이름 (작업 폴더 안)

# 에러 코드
ERROR_NOT_CAD:int = 4001            # CAD 확장자가 아님
ERROR_DOWNLOAD:int = 4002           # URL 내려받기 실패
ERROR_WORKER_FAILED:int = 4003      # 워커가 실패를 알림 (파일 깨짐 · 변환 실패 등)
ERROR_WORKER_TIMEOUT:int = 4004     # 워커 시간 초과
ERROR_JSON_MISSING:int = 4005       # 결과 JSON 없음
ERROR_JSON_BAD:int = 4006           # 결과 JSON 을 못 읽음
ERROR_WORKER_MISSING:int = 4007     # 워커 파이썬 · 스크립트 없음


#------------------------------------------------------------------
# [bong][2026-12-15] 경로에서 CAD 확장자를 뽑는다.
# => URL 쿼리(?...) · 조각(#...) 을 떼고, Creo 판 번호('part.prt.5' 의 '.5')가 붙어 있으면 그 앞 확장자를 씀
# -in : path = '/.../part.prt.5' 또는 'https://example.com/part.step?x=1'
# -out: extension:str = '.prt' (소문자)
#------------------------------------------------------------------
def cad_extension(path:str) -> str:
    path_only = path.split("?")[0].split("#")[0]
    extension = os.path.splitext(path_only)[1].lower()
    is_creo_version = extension[1:].isdigit()   # '.5' 처럼 숫자만이면 Creo 판 번호
    if is_creo_version:
        extension = os.path.splitext(os.path.splitext(path_only)[0])[1].lower()
    return extension


#------------------------------------------------------------------
# 경로(로컬 · URL)가 CAD 파일 확장자인지 확인한다.
# -in : path = '/.../도면.dwg' 또는 'https://example.com/part.step?x=1'
# -out: is_cad:bool = True 면 CAD 파일
#------------------------------------------------------------------
def is_cad_path(path:str) -> bool:
    if not path:
        return False

    # URL 이면 쿼리(?...) · 조각(#...) 을 떼고 확장자를 봄 ([bong][2026-12-15] Creo 판 번호도 처리)
    extension = cad_extension(path)
    return extension in CAD_EXTENSIONS


#------------------------------------------------------------------
# [bong][2026-12-15] 읽지 못하는 CAD 형식이면 내보내기 안내 글을 만든다.
# -in : path = '/.../브래킷.SLDPRT'
# -out: hint:str = 'SolidWorks 부품(.sldprt) 원본은 읽지 못합니다. … STEP(.step) 형식으로 내보내 …' (해당 없으면 "")
#------------------------------------------------------------------
def native_cad_hint(path:str) -> str:
    if not path:
        return ""
    extension = cad_extension(path)
    if extension not in NATIVE_CAD_FORMATS:
        return ""
    program_name, export_format = NATIVE_CAD_FORMATS[extension]
    return (f"{program_name}({extension}) 원본은 읽지 못합니다. "
            f"그 CAD 프로그램에서 {export_format} 형식으로 내보내 다시 보내 주세요. "
            f"(읽는 형식: {READABLE_FORMATS_TEXT})")


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : TITLEBLOCK_CROP 설정값을 'auto' | 'true' | 'false' 로 맞춘다.
# => YAML 의 true / false 는 bool 로 읽힌다. 모르는 값이면 기본 auto.
#    (워커 쪽 cad_titleblock.normalize_crop_mode 와 같은 규칙 — 서버는 워커 모듈을 부르지 않으려고 따로 둠)
# -in : value = 'auto' 또는 True 또는 'false'
# -out: mode:str = 'auto' | 'true' | 'false'
#------------------------------------------------------------------
def normalize_titleblock_crop(value) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    mode = str(value).strip().lower()
    if mode in ("on", "yes", "1"):
        mode = "true"
    if mode in ("off", "no", "0"):
        mode = "false"
    if mode not in ("auto", "true", "false"):
        mode = "auto"
    return mode


#------------------------------------------------------------------
# settings.yaml 의 CAD 섹션을 읽어 워커 실행에 필요한 값을 모은다.
# => CAD 섹션이 없으면 기본값을 써서 서버가 죽지 않게 한다.
# -in : settings:dict = settings.yaml 전체
# -out: cad_cfg:dict = {'worker_python', 'worker_script', 'dwg2dxf', 'tmp_dir', 'worker_timeout_sec',
#                       'max_text_items', 'render_dpi', 'max_render_faces', 'keep_work_dir',
#                       'vlm_mode', 'min_text_chars', 'max_download_bytes',
#                       'titleblock_text_first', 'titleblock_crop', 'titleblock_dpi', 'titleblock_max_px',
#                       'titleblock_auto_max_texts', 'titleblock_auto_min_ink', 'titleblock_read'}   ([bong][2026-12-16] MD-009)
#                       'max_doc_chars', 'markings_chars', 'markings_lines', 'titleblock_chars'}       ([bong][2026-12-16] MD-010)
#------------------------------------------------------------------
def build_cad_config(settings:dict) -> dict:
    assert isinstance(settings, dict), f'settings must be dict'

    cad_section = settings.get("CAD", {})
    limits_section = settings.get("LIMITS", {})

    # 서버 루트(moai_decide/) 절대 경로 => 이 파일 위치: <base>/src/cad/cad_extractor.py
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    # 기본값
    default_worker_python = os.path.join(base_dir, ".venv_cad", "bin", "python")
    default_worker_script = os.path.join(base_dir, "src", "cad", "cad_worker.py")
    default_tmp_dir = os.path.join(tempfile.gettempdir(), "moai_decide_cad")
    max_download_mb = limits_section.get("MAX_DOWNLOAD_MB", 500)
    text_budget = cad_section.get("TEXT_BUDGET", {}) or {}   # [bong][2026-12-16] MD-010 판정 글 절별 몫

    cad_cfg = {
        "worker_python": cad_section.get("WORKER_PYTHON", default_worker_python),   # CAD 가상환경 파이썬
        "worker_script": cad_section.get("WORKER_SCRIPT", default_worker_script),   # 워커 스크립트
        "dwg2dxf": cad_section.get("DWG2DXF", "/opt/homebrew/bin/dwg2dxf"),         # DWG → DXF 변환기
        # [bong][2026-12-16] MD-008 DWG 백엔드 (libredwg | oda | preview | none) · 대체 · ODA 경로 · 미리보기 저해상도 기준
        "dwg_backend": str(cad_section.get("DWG_BACKEND", "libredwg") or "libredwg").strip().lower(),
        "dwg_fallback": str(cad_section.get("DWG_FALLBACK", "none") or "none").strip().lower(),
        "oda_converter": str(cad_section.get("ODA_CONVERTER", "") or ""),
        "preview_min_px": int(cad_section.get("PREVIEW_MIN_PX", 300)),
        "tmp_dir": cad_section.get("TMP_DIR", default_tmp_dir),                     # 작업 폴더 상위
        "worker_timeout_sec": cad_section.get("WORKER_TIMEOUT_SEC", 180),           # 워커 최대 시간(초)
        "max_text_items": cad_section.get("MAX_TEXT_ITEMS", 300),                   # 뽑을 글 최대 개수
        "render_dpi": cad_section.get("RENDER_DPI", 120),                           # 그림 해상도
        "max_render_faces": cad_section.get("MAX_RENDER_FACES", 60000),             # 3D 그림 최대 삼각형 수
        "keep_work_dir": cad_section.get("KEEP_WORK_DIR", False),                   # true 면 작업 폴더를 남김
        "vlm_mode": cad_section.get("VLM_MODE", "combined"),                        # combined | auto | always | never ([bong][2026-12-15] 기본 combined)
        "min_text_chars": cad_section.get("MIN_TEXT_CHARS", 20),                    # 이 글자 수 이상이면 LLM 판정
        "max_download_bytes": max_download_mb * 1024 * 1024,                        # URL 내려받기 한도
        # [bong][2026-12-16] MD-009 표제란 (specs/MD-009, src/cad/cad_titleblock.py)
        "titleblock_text_first": bool(cad_section.get("TITLEBLOCK_TEXT_FIRST", True)),       # 표제란 영역 글을 판정 글 맨 앞에
        "titleblock_crop": normalize_titleblock_crop(cad_section.get("TITLEBLOCK_CROP", "auto")),   # auto | true | false
        "titleblock_dpi": int(cad_section.get("TITLEBLOCK_DPI", 300)),                       # 크롭 해상도
        "titleblock_max_px": int(cad_section.get("TITLEBLOCK_MAX_PX", 1600)),                # 크롭 긴 변 최대 픽셀
        "titleblock_auto_max_texts": int(cad_section.get("TITLEBLOCK_AUTO_MAX_TEXTS", 2)),   # auto : 영역 글이 이 수 이하일 때만 크롭
        "titleblock_auto_min_ink": float(cad_section.get("TITLEBLOCK_AUTO_MIN_INK", 0.02)),  # auto : 잉크 비율이 이 값 이상일 때만 크롭
        "titleblock_read": bool(cad_section.get("TITLEBLOCK_READ", True)),                   # 크롭하면 표제란 필드를 VLM 으로 읽어 근거에 (US2)
        # [bong][2026-12-16] MD-010 판정 글 몫 (specs/MD-010 FR-004) — 전체 상한은 문서와 같은 LIMITS.MAX_DOC_CHARS
        "max_doc_chars": int(limits_section.get("MAX_DOC_CHARS", 1500)),                       # 판정 글 전체 최대 글자 수
        "markings_chars": int(text_budget.get("MARKINGS_CHARS", 300)),                          # [표시 신호] 최대 글자 수
        "markings_lines": int(text_budget.get("MARKINGS_LINES", 10)),                           # [표시 신호] 최대 줄 수
        "titleblock_chars": int(text_budget.get("TITLEBLOCK_CHARS", 600)),                      # [표제란 영역 글] 최대 글자 수
    }

    # 상대 경로면 서버 루트 기준으로
    for key in ("worker_python", "worker_script"):
        value = cad_cfg[key]
        if value and not os.path.isabs(value):
            cad_cfg[key] = os.path.normpath(os.path.join(base_dir, value))

    return cad_cfg


#------------------------------------------------------------------
# CAD 파일에서 글 · 작성 정보를 뽑고 미리보기 그림을 만든다. (워커 실행)
# -in : path:str = 로컬 경로 또는 URL (예: '/Volumes/데이터/dataset/캐드/3d_step/screw.step')
# -in : settings:dict = settings.yaml 전체
# -option : marking_config:dict = [bong][2026-12-16] MD-010 표시 사전 {'keywords', 'negations', 'window'}
#           (default=None → 워커 기본 사전, CsoPolicy.cad_marking_config() 결과를 넘김)
# -out: cad_result:dict = 워커 결과 (cad_worker.py 맨 위 주석 형식) + 'work_dir'
#        => 실패해도 'work_dir' · 'error' 는 들어 있음 (작업 폴더 정리에 씀)
# -out: error:int = 0=성공, 4001~4007=실패 (위 전역 상수 참고)
#------------------------------------------------------------------
def extract_cad(path:str, settings:dict, marking_config:dict=None):
    assert path, f'path is empty'

    cad_cfg = build_cad_config(settings=settings)
    cad_result:dict = {"work_dir": "", "error": ""}

    # 1) CAD 파일인지
    if not is_cad_path(path):
        cad_result["error"] = f"CAD 확장자가 아님: {path}"
        return cad_result, ERROR_NOT_CAD

    # 2) 워커 준비 확인
    worker_python = cad_cfg["worker_python"]
    worker_script = cad_cfg["worker_script"]
    if not os.path.exists(worker_python) or not os.path.exists(worker_script):
        cad_result["error"] = f"CAD 워커가 없습니다 (python={worker_python}, script={worker_script})"
        print(f"[error]extract_cad=>{cad_result['error']}")
        return cad_result, ERROR_WORKER_MISSING

    # 3) 요청마다 겹치지 않는 작업 폴더
    work_dir = os.path.join(cad_cfg["tmp_dir"], uuid.uuid4().hex[:12])
    os.makedirs(work_dir, exist_ok=True)
    cad_result["work_dir"] = work_dir

    # 4) URL 이면 작업 폴더로 내려받기 (확장자는 남겨 둠 — 워커가 확장자로 형식을 판단)
    local_path = path
    if is_url(path):
        downloaded_path, file_size, download_error = download_url(
            path, tmp_dir=work_dir, max_bytes=cad_cfg["max_download_bytes"],
        )
        if download_error != 0:
            cad_result["error"] = f"CAD 파일 내려받기 실패 (code={download_error})"
            return cad_result, ERROR_DOWNLOAD
        local_path = downloaded_path

    # 5) 워커 실행
    command = [
        worker_python, "-I", worker_script,   # -I : 사용자 site-packages · 현재 폴더를 무시 (격리 실행)
        "--input", local_path,
        "--out-dir", work_dir,
        "--dwg2dxf", str(cad_cfg["dwg2dxf"]),
        "--dwg-backend", cad_cfg["dwg_backend"],        # [bong][2026-12-16] MD-008
        "--dwg-fallback", cad_cfg["dwg_fallback"],
        "--oda-converter", cad_cfg["oda_converter"],
        "--max-texts", str(cad_cfg["max_text_items"]),
        "--render", "1",
        "--dpi", str(cad_cfg["render_dpi"]),
        "--max-faces", str(cad_cfg["max_render_faces"]),
        # [bong][2026-12-16] MD-009 표제란 글 먼저 · 크롭
        "--titleblock-text-first", "1" if cad_cfg["titleblock_text_first"] else "0",
        "--titleblock-crop", cad_cfg["titleblock_crop"],
        "--titleblock-dpi", str(cad_cfg["titleblock_dpi"]),
        "--titleblock-max-px", str(cad_cfg["titleblock_max_px"]),
        "--titleblock-auto-max-texts", str(cad_cfg["titleblock_auto_max_texts"]),
        "--titleblock-auto-min-ink", str(cad_cfg["titleblock_auto_min_ink"]),
        # [bong][2026-12-16] MD-010 판정 글 몫
        "--max-chars", str(cad_cfg["max_doc_chars"]),
        "--markings-chars", str(cad_cfg["markings_chars"]),
        "--markings-lines", str(cad_cfg["markings_lines"]),
        "--titleblock-chars", str(cad_cfg["titleblock_chars"]),
    ]

    #==============================================================
    # [bong][2026-12-16] MD-010 : 정책의 표시 사전을 작업 폴더에 JSON 으로 써서 워커에 넘김 (T006)
    #   => 명령행에 사전을 통째로 넣지 않음 (길이 · 따옴표 문제). 못 쓰면 워커 기본 사전으로 진행
    #==============================================================
    if marking_config is not None:
        marking_path = os.path.join(work_dir, MARKING_CONFIG_NAME)
        try:
            with open(marking_path, "w", encoding="utf-8") as marking_file:
                json.dump(marking_config, marking_file, ensure_ascii=False)
            command += ["--marking-keywords", marking_path]
        except Exception as e:
            print(f"[error]extract_cad=>표시 사전 쓰기 실패, 워커 기본 사전 사용: {e}")
    print(f"*CAD 워커 실행: {os.path.basename(local_path)} → {work_dir}")

    try:
        completed = subprocess.run(
            # [bong][2026-12-15] errors="replace" : 워커 · 변환기 출력에 UTF-8 이 아닌 바이트가 섞여도 죽지 않게
            command, capture_output=True, text=True, errors="replace", timeout=cad_cfg["worker_timeout_sec"],
        )
    except subprocess.TimeoutExpired:
        cad_result["error"] = f"CAD 워커 시간 초과 ({cad_cfg['worker_timeout_sec']}초)"
        print(f"[error]extract_cad=>{cad_result['error']}")
        return cad_result, ERROR_WORKER_TIMEOUT

    # 6) 결과 JSON 읽기
    json_path = os.path.join(work_dir, RESULT_JSON_NAME)
    if not os.path.exists(json_path):
        stderr_tail = completed.stderr.strip()[-500:]
        cad_result["error"] = f"CAD 워커 결과 없음 (code={completed.returncode}): {stderr_tail}"
        print(f"[error]extract_cad=>{cad_result['error']}")
        return cad_result, ERROR_JSON_MISSING

    try:
        with open(json_path, "r", encoding="utf-8") as f:
            worker_result = json.load(f)
    except Exception as e:
        cad_result["error"] = f"CAD 워커 결과 읽기 실패: {e}"
        return cad_result, ERROR_JSON_BAD

    worker_result["work_dir"] = work_dir

    # 7) 워커가 실패를 알렸는지
    if worker_result.get("status") != "success":
        print(f"[error]extract_cad=>워커 실패: {worker_result.get('error', '')}")
        return worker_result, ERROR_WORKER_FAILED

    # 그림만 실패한 경우는 로그만 남기고 진행 (글로 판정할 수 있음)
    if worker_result.get("render_error"):
        print(f"[info]extract_cad=>그림 실패 (글만 사용): {worker_result['render_error']}")

    return worker_result, 0


#------------------------------------------------------------------
# CAD 작업 폴더(변환 DXF · 메시 · 미리보기 · 내려받은 파일)를 지운다.
# => settings 의 CAD.KEEP_WORK_DIR 이 true 면 남긴다 (그림을 직접 보고 싶을 때)
# -in : cad_result:dict = extract_cad() 결과 ('work_dir' 키 사용)
# -in : settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def remove_cad_work_dir(cad_result:dict, settings:dict):
    if not cad_result:
        return

    cad_cfg = build_cad_config(settings=settings)
    if cad_cfg["keep_work_dir"]:
        return

    work_dir = cad_result.get("work_dir", "")
    if not work_dir or not os.path.isdir(work_dir):
        return

    # 안전장치 : 설정한 TMP_DIR 아래 폴더만 지움 (엉뚱한 경로를 지우지 않게)
    tmp_root = os.path.realpath(cad_cfg["tmp_dir"])
    real_work_dir = os.path.realpath(work_dir)
    if not real_work_dir.startswith(tmp_root + os.sep):
        print(f"[error]remove_cad_work_dir=>TMP_DIR 밖이라 지우지 않음: {work_dir}")
        return

    shutil.rmtree(real_work_dir, ignore_errors=True)
