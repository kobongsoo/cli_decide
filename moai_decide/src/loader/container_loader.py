#----------------------------------------------------------------------
# 컨테이너(압축파일 · 이메일) 감지와 안전한 풀기 (MD-011)
# - 설치 : pip install olefile tnefparse py7zr   (zip · eml 은 표준 라이브러리만)
# - [bong][2026-12-16] msg 는 extract-msg(GPL) 대신 자체 읽기 모듈 src/loader/msg_reader.py (olefile, BSD)
#          => 세 패키지가 없어도 서버는 돈다. 없는 형식(msg · winmail.dat · 7z)만 '지원 안 함' 으로 표시한다.
# - 실행 : from src.loader.container_loader import detect_container, ContainerExpander
# - 출처 : cli_decide/specs/MD-011-container-recursive/spec.md · plan.md (Phase 0 결정 1~7)
#----------------------------------------------------------------------
# 이 모듈이 하는 일 (분류는 하지 않는다 — 분류는 app.py 의 _classify_container 가 함):
#   1) detect_container() : 파일이 컨테이너(zip · 7z · eml · msg)인지 본다.
#      => zip 매직(PK)이어도 '문서 표지'([Content_Types].xml · mimetype · Document.xml · 3D/3dmodel.model)가
#         있으면 docx · xlsx · pptx · hwpx · odt · FCStd · 3MF 같은 문서다 (결정 4). 이름 목록만 읽으므로 빠르고 안전하다.
#   2) ContainerExpander.expand() : 요청별 작업 폴더에 항목을 하나씩 풀어 '평평한 항목 목록' 을 만든다.
#      => 중첩 컨테이너(zip 안 zip, 메일 안 첨부 메일)는 깊이 상한 안에서 다시 푼다.
#      => 방어 : 경로 탈출(zip slip) · 심볼릭 링크 거부, 깊이 · 개수 · 총량 · 압축비 상한, 암호 항목 표시.
#      => 푼 파일 이름은 항상 이 모듈이 만든 '0001.docx' 같은 이름이다 (원래 이름은 기록만 함)
#         → 항목 이름에 '../' 가 있어도 작업 폴더 밖에 파일이 생길 수 없다.
#----------------------------------------------------------------------
# 호출 예시
# from src.loader.container_loader import detect_container, ContainerExpander, merge_container_settings
# container_settings = merge_container_settings(settings.get("CONTAINER"))
# detection = detect_container(path="/Volumes/데이터/a.zip", container_settings=container_settings)
# => {"container_type": "zip", "document_ext": "", "mismatch": False, "note": ""}
# expander = ContainerExpander(container_settings=container_settings, work_dir="/tmp/moai_decide/container/abc")
# expander.expand(path="/Volumes/데이터/a.zip", container_type="zip")
# for entry in expander.entries: print(entry["path_in_container"], entry["local_path"], entry["skipped"])
#----------------------------------------------------------------------

import email
import email.policy
import hashlib
import html
import os
import re
import shutil
import stat
import zipfile
import zlib
from typing import Optional

# [bong][2026-12-16] 보안 검사 공통 함수 (작업 폴더 안 경로인지 · 압축 항목 이름이 안전한지)
from src.server.security import is_path_inside_dir, is_safe_archive_member
# [bong][2026-12-17] MD-017 : 음성 항목 확장자 기본 목록
from src.loader.audio_detect import DEFAULT_AUDIO_EXTENSIONS

# 선택 패키지 : 없으면 그 형식만 '지원 안 함'
# [bong][2026-12-16] Outlook .msg : extract-msg(GPL) → 자체 모듈(olefile 기반). olefile 이 없으면 msg 만 '지원 안 함'
from src.loader import msg_reader
try:
    from tnefparse import TNEF   # pip install tnefparse   (Outlook winmail.dat)
except Exception:
    TNEF = None
try:
    import py7zr   # pip install py7zr   (7z, 2단계)
except Exception:
    py7zr = None


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
CONTAINER_ZIP = "zip"
CONTAINER_7Z = "7z"
CONTAINER_EML = "eml"
CONTAINER_MSG = "msg"
CONTAINER_TYPES = [CONTAINER_ZIP, CONTAINER_7Z, CONTAINER_EML, CONTAINER_MSG]

# 확장자 → 컨테이너 종류 (rar 는 unrar 라이선스 문제로 넣지 않음 — plan 결정 3)
CONTAINER_EXTENSIONS = {".zip": CONTAINER_ZIP, ".7z": CONTAINER_7Z, ".eml": CONTAINER_EML, ".msg": CONTAINER_MSG}

# 매직 바이트 (파일 맨 앞)
ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")   # 보통 zip · 빈 zip · 분할 표시
SEVENZIP_MAGIC = b"7z\xbc\xaf\x27\x1c"                         # 7z
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"                # OLE 복합 문서 (msg · doc · hwp 등)

# zip 형식인 문서 확장자 => 표지가 없더라도 이 확장자면 컨테이너로 보지 않는다 (지금 동작 그대로 문서 파서로)
ZIP_DOCUMENT_EXTENSIONS = [".docx", ".docm", ".dotx", ".xlsx", ".xlsm", ".xltx", ".pptx", ".pptm", ".potx",
                           ".hwpx", ".odt", ".ods", ".odp", ".odg", ".epub", ".fcstd", ".3mf"]

# mimetype 항목 내용 → 문서 확장자 (ODF · hwpx · epub)
MIMETYPE_TO_EXTENSION = {
    "application/vnd.oasis.opendocument.text": ".odt",
    "application/vnd.oasis.opendocument.spreadsheet": ".ods",
    "application/vnd.oasis.opendocument.presentation": ".odp",
    "application/vnd.oasis.opendocument.graphics": ".odg",
    "application/hwp+zip": ".hwpx",
    "application/epub+zip": ".epub",
}

# 항목 확장자 → 하위 분류 source_type (CAD 는 document 로 보내면 _classify_dispatch 가 CAD 블록으로 보냄)
IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"]
VIDEO_EXTENSIONS = [".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"]
# [bong][2026-12-17] MD-017 : 음성 항목 확장자 (settings AUDIO.EXTENSIONS 기본값과 같게 — audio_detect.DEFAULT_AUDIO_EXTENSIONS)
#   => 예전에는 메일에 붙은 .wav 음성 사서함 파일이 document 로 가서 문서 파서가 실패하고 겉 결과가 partial 이 됐다.
AUDIO_EXTENSIONS = list(DEFAULT_AUDIO_EXTENSIONS)

# 항목을 건너뛴 이유 (children[].skipped)
SKIP_DEPTH = "depth_limit"            # 깊이 상한으로 미검사
SKIP_MAX_ITEMS = "max_items"          # 항목 수 상한으로 미검사
SKIP_TOTAL_SIZE = "max_total_size"    # 해제 총량 상한으로 미검사 (압축 폭탄 방어)
SKIP_RATIO = "ratio_exceeded"         # 압축비가 상한을 넘음 (압축 폭탄 의심)
SKIP_UNSAFE_PATH = "unsafe_path"      # 작업 폴더 밖을 가리키는 경로 (zip slip)
SKIP_SYMLINK = "symlink"              # 심볼릭 링크 항목
SKIP_ENCRYPTED = "encrypted"          # 암호로 잠겨 볼 수 없음
SKIP_INLINE_SMALL = "inline_small"    # 메일 본문의 작은 인라인 이미지 (서명 로고 · 아이콘)
SKIP_UNSUPPORTED = "unsupported"      # 이 서버에 처리 패키지가 없음 (msg · winmail.dat · 7z)

# 이 이유로 건너뛰면 '못 본 내용' 이 있으므로 컨테이너를 partial 로 표시한다 (MD-003 과소 분류 위험 원칙)
#   => inline_small(일부러 거른 서명 로고) · symlink(내용 없음) · encrypted(따로 container_encrypted)는 partial 이 아님
PARTIAL_SKIP_REASONS = [SKIP_DEPTH, SKIP_MAX_ITEMS, SKIP_TOTAL_SIZE, SKIP_RATIO, SKIP_UNSAFE_PATH, SKIP_UNSUPPORTED]

# 설정이 빠졌을 때 쓰는 기본값 (settings.yaml CONTAINER 와 같게)
DEFAULT_CONTAINER_SETTINGS = {
    "ENABLED": True,
    "MAX_DEPTH": 2,                 # 바깥 컨테이너 바로 안 항목 = 깊이 1. 이 깊이보다 깊은 항목은 '깊이 제한으로 미검사'
    "MAX_ITEMS": 200,               # 요청 하나에서 풀 최대 항목 수 (모든 깊이 합)
    "SYNC_MAX_ITEMS": 10,           # 동기 /classify 에서 바로 처리할 최대 항목 수 (넘으면 202 + 비동기 안내, ASYNC 가 켜졌을 때만)
    "MAX_TOTAL_MB": 500,            # 요청 하나에서 풀어 쓸 최대 총량 (MB)
    "MAX_RATIO": 200,               # 항목 하나의 최대 압축비 (풀린 크기 / 압축 크기)
    "RATIO_MIN_KB": 1024,           # 이 크기(KB) 이상 항목만 압축비를 봄 (작은 텍스트는 압축비가 커도 정상)
    "ENCRYPTED_AS": "needs_review", # 암호 항목 처리 : needs_review | S | error
    "INLINE_IMAGE_MIN_KB": 20,      # 메일 인라인 이미지가 이 크기 미만이면 건너뜀 (서명 로고)
    "COMBINE_MIN_P": 0.02,          # noisy-OR 합치기에서 이 확률 미만 항목은 뺌 (항목이 많을 때 검토 폭증 방지)
    "MAX_AUDIO_SEC_TOTAL": 3600,    # [bong][2026-12-17] MD-017 : 요청 하나에서 받아쓸 음성 총 길이(초). 다 쓰면 그 뒤 음성 항목은 미검사(partial)
    "DOCUMENT_ZIP_MARKERS": ["[Content_Types].xml", "mimetype", "Document.xml", "3D/3dmodel.model"],
    "TMP_DIR": "/tmp/moai_decide/container",
    "KEEP_WORK_DIR": False,         # true 면 처리 뒤 작업 폴더를 남김 (문제 조사용)
}

READ_CHUNK_BYTES = 1024 * 1024        # 항목을 풀 때 한 번에 읽는 크기 (1MB)
MAGIC_READ_BYTES = 8                  # 매직 바이트를 볼 때 읽는 크기
MIMETYPE_READ_BYTES = 200             # mimetype 항목은 앞 200바이트만 읽음 (선언 크기가 커도 메모리 안전)
MAIL_BODY_NAME = "(본문)"             # 메일 본문 항목 이름
MAX_EXTENSION_CHARS = 10              # 푼 파일 이름에 붙일 확장자 최대 길이


#------------------------------------------------------------------
# 설정 dict 에 빠진 키를 기본값으로 채운 새 dict 를 돌려준다.
# -in : container_settings:dict = settings.yaml 의 CONTAINER 섹션 (None 이어도 됨)
# -out: merged:dict = 모든 키가 있는 설정
#------------------------------------------------------------------
def merge_container_settings(container_settings:Optional[dict]) -> dict:
    merged:dict = dict(DEFAULT_CONTAINER_SETTINGS)
    if container_settings:
        for key, value in container_settings.items():
            if value is not None:
                merged[key] = value
    return merged


#------------------------------------------------------------------
# 항목 이름의 확장자로 하위 분류 source_type 을 정한다.
# -in : name:str = 'photo.JPG'
# -out: source_type:str = 'image' | 'video' | 'audio' | 'document'
#       => CAD(dxf · dwg …)는 document 로 보내면 _classify_dispatch 가 CAD 블록으로 보낸다.
#       => [bong][2026-12-17] MD-017 : 음성 확장자는 'audio' (소리만 든 .mp4 는 'video' 로 보내면 _classify_dispatch 가 스트림 확인 뒤 음성으로)
#------------------------------------------------------------------
def source_type_for(name:str) -> str:
    extension = os.path.splitext(name or "")[1].lower()
    if extension in IMAGE_EXTENSIONS:
        return "image"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in AUDIO_EXTENSIONS:   # [bong][2026-12-17] MD-017
        return "audio"
    return "document"


#------------------------------------------------------------------
# 파일 맨 앞 몇 바이트를 읽는다. (못 읽으면 b"")
#------------------------------------------------------------------
def _read_head(path:str, size:int=MAGIC_READ_BYTES) -> bytes:
    try:
        with open(path, "rb") as head_file:
            return head_file.read(size)
    except Exception:
        return b""


#------------------------------------------------------------------
# zip 의 이름 목록만 읽어 '문서 표지' 가 있는지 보고, 있으면 그 문서의 확장자를 돌려준다. (풀지 않음 — 결정 4)
#   순서 ① [Content_Types].xml → OOXML (word/ → .docx, xl/ → .xlsx, ppt/ → .pptx)
#        ② mimetype 항목 → ODF · hwpx · epub (내용으로 확장자 결정)
#        ③ Document.xml → FreeCAD FCStd
#        ④ 3D/3dmodel.model → 3MF
#   => 표지는 '맨 위 폴더의 정확한 이름' 만 본다 (하위 폴더의 같은 이름은 표지가 아님).
# -in : zip_file:zipfile.ZipFile = 열어 둔 zip
# -in : markers:list = ['[Content_Types].xml', 'mimetype', 'Document.xml', '3D/3dmodel.model']
# -out: document_ext:str = '.docx' 등 (표지가 없으면 "")
#------------------------------------------------------------------
def zip_document_extension(zip_file:zipfile.ZipFile, markers:list) -> str:
    names = zip_file.namelist()   # 중앙 디렉터리의 이름 목록 (내용은 읽지 않음)
    name_set = set(names)

    # ① OOXML
    if "[Content_Types].xml" in markers and "[Content_Types].xml" in name_set:
        has_word = False
        has_excel = False
        has_powerpoint = False
        for name in names:
            if name.startswith("word/"):
                has_word = True
            elif name.startswith("xl/"):
                has_excel = True
            elif name.startswith("ppt/"):
                has_powerpoint = True
        if has_excel:
            return ".xlsx"
        if has_powerpoint:
            return ".pptx"
        if has_word:
            return ".docx"
        return ".docx"   # 어느 쪽인지 모르면 docx (문서 파서가 내용으로 다시 판단)

    # ② ODF · hwpx · epub
    if "mimetype" in markers and "mimetype" in name_set:
        mimetype_text = ""
        try:
            with zip_file.open("mimetype") as mimetype_file:
                mimetype_text = mimetype_file.read(MIMETYPE_READ_BYTES).decode("ascii", errors="ignore").strip()
        except Exception:
            mimetype_text = ""   # 암호 · 깨진 항목이어도 표지는 있으므로 문서로 봄
        return MIMETYPE_TO_EXTENSION.get(mimetype_text, ".odt")

    # ③ FreeCAD
    if "Document.xml" in markers and "Document.xml" in name_set:
        return ".fcstd"

    # ④ 3MF
    if "3D/3dmodel.model" in markers and "3D/3dmodel.model" in name_set:
        return ".3mf"

    return ""


#------------------------------------------------------------------
# 파일이 컨테이너인지 감지한다. (확장자 + 매직 바이트 + zip 문서 표지)
# -in : path:str = '/Volumes/데이터/a.zip' (로컬 파일)
# -in : container_settings:dict = 기본값이 채워진 CONTAINER 설정
# -out: detection:dict = {
#         "container_type": 'zip'|'7z'|'eml'|'msg'|"" ("" 이면 컨테이너 아님),
#         "document_ext": '.docx' 등 (zip 형식 문서로 판별했을 때),
#         "mismatch": True 면 확장자와 내용 형식이 다름 (예: .zip 인데 docx) → 문서 확장자로 바꿔 분류해야 함,
#         "note": 근거에 적을 설명 }
#------------------------------------------------------------------
def detect_container(path:str, container_settings:dict) -> dict:
    assert path, f'path is empty'

    detection:dict = {"container_type": "", "document_ext": "", "mismatch": False, "note": ""}
    extension = os.path.splitext(path)[1].lower()
    head = _read_head(path=path)
    if not head:
        return detection   # 못 읽는 파일 · 빈 파일 → 지금 동작 그대로 (문서 파서가 오류를 냄)

    markers = container_settings.get("DOCUMENT_ZIP_MARKERS") or DEFAULT_CONTAINER_SETTINGS["DOCUMENT_ZIP_MARKERS"]

    #==============================================================
    # 1) zip 매직 : 문서 표지가 있으면 문서, 없으면 컨테이너
    #==============================================================
    if head.startswith(ZIP_MAGICS):
        document_ext = ""
        try:
            with zipfile.ZipFile(path) as zip_file:
                document_ext = zip_document_extension(zip_file=zip_file, markers=markers)
        except Exception:
            document_ext = ""   # 깨진 zip : 확장자가 .zip 이면 컨테이너로 보내 '열 수 없음' 오류를 냄

        if document_ext:
            detection["document_ext"] = document_ext
            # 확장자가 zip 형식 문서가 아니면(.zip · .bin · 확장자 없음) 문서 파서가 형식을 모르므로 확장자를 바꿔야 함
            if extension not in ZIP_DOCUMENT_EXTENSIONS:
                detection["mismatch"] = True
                shown_extension = extension or "(확장자 없음)"
                detection["note"] = f"확장자와 내용 형식 불일치: {shown_extension} 이지만 내용은 {document_ext} 문서 — 문서로 분류함"
            return detection

        if extension in ZIP_DOCUMENT_EXTENSIONS:
            return detection   # 표지 없는 docx 등 : 지금 동작 그대로 문서 파서에 맡김

        detection["container_type"] = CONTAINER_ZIP
        return detection

    #==============================================================
    # 2) 7z 매직
    #==============================================================
    if head.startswith(SEVENZIP_MAGIC):
        detection["container_type"] = CONTAINER_7Z
        return detection

    #==============================================================
    # 3) 확장자로만 아는 것 : msg(OLE 매직 확인) · eml(글 형식이라 매직 없음)
    #==============================================================
    if extension == ".msg" and head.startswith(OLE_MAGIC):
        detection["container_type"] = CONTAINER_MSG
        return detection
    if extension == ".eml":
        detection["container_type"] = CONTAINER_EML
        return detection

    # 4) 확장자는 .zip · .7z 인데 매직이 다름 → 컨테이너로 보내 '열 수 없음' 오류 (문서 파서의 엉뚱한 오류 대신)
    if extension in [".zip", ".7z"]:
        detection["container_type"] = CONTAINER_EXTENSIONS[extension]
        return detection

    return detection


#------------------------------------------------------------------
# zip 항목 이름을 사람이 읽을 수 있게 고친다.
#   => 윈도우에서 만든 한글 이름 zip 은 UTF-8 표시(0x800)가 없고 cp949 로 적혀 있는데,
#      파이썬 zipfile 은 cp437 로 읽어 글자가 깨진다 → cp437 로 되돌린 뒤 cp949 로 다시 읽음.
# -in : info:zipfile.ZipInfo
# -out: name:str = '보고서.docx'
#------------------------------------------------------------------
def _zip_member_name(info:zipfile.ZipInfo) -> str:
    name = info.filename
    is_utf8_flagged = bool(info.flag_bits & 0x800)
    if is_utf8_flagged:
        return name
    try:
        raw_bytes = name.encode("cp437")
    except Exception:
        return name
    for encoding in ["utf-8", "cp949"]:
        try:
            return raw_bytes.decode(encoding)
        except Exception:
            continue
    return name


#------------------------------------------------------------------
# HTML 을 글로 바꾼다. (태그 · style · script 제거, &amp; 같은 문자 참조 풀기)
# -in : html_text:str = '<p>안녕&nbsp;하세요</p>'
# -out: plain_text:str = '안녕 하세요'
#------------------------------------------------------------------
def html_to_text(html_text:str) -> str:
    if not html_text:
        return ""
    without_scripts = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html_text)   # 스크립트 · 스타일 블록 통째로 제거
    with_breaks = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", without_scripts)   # 줄 바꿈 태그는 줄 바꿈으로
    without_tags = re.sub(r"<[^>]+>", " ", with_breaks)                                     # 나머지 태그 제거
    unescaped = html.unescape(without_tags)                                                 # &nbsp; · &lt; 등 풀기
    lines:list = []
    for line in unescaped.splitlines():
        compact_line = re.sub(r"[ \t ]+", " ", line).strip()   # 줄 안의 연속 공백을 하나로
        if compact_line:
            lines.append(compact_line)
    return "\n".join(lines)


#------------------------------------------------------------------
# 메일 머리글과 본문으로 분류할 글을 만든다. (LLM 이 메일이라는 것과 제목 · 보낸이를 보게)
# -in : subject:str, sender:str, recipients:str, date_text:str, body_text:str
# -out: text:str = '[메일]\n제목: …\n보낸이: …\n받는이: …\n날짜: …\n\n본문…'
#------------------------------------------------------------------
def build_mail_body_text(subject:str, sender:str, recipients:str, date_text:str, body_text:str) -> str:
    lines:list = ["[메일]"]
    if subject:
        lines.append(f"제목: {subject}")
    if sender:
        lines.append(f"보낸이: {sender}")
    if recipients:
        lines.append(f"받는이: {recipients}")
    if date_text:
        lines.append(f"날짜: {date_text}")
    lines.append("")
    lines.append((body_text or "").strip())
    return "\n".join(lines).strip() + "\n"


#######################################################################################################
# ContainerExpander — 요청 하나의 컨테이너를 작업 폴더에 안전하게 풀어 평평한 항목 목록을 만든다
#######################################################################################################
class ContainerExpander:

    #------------------------------------------------------------------
    # 클래스 초기화
    # -in : container_settings:dict = 기본값이 채워진 CONTAINER 설정
    # -in : work_dir:str = 요청별 작업 폴더 (이미 만들어져 있어야 함, 이 폴더 밖에는 쓰지 않음)
    #------------------------------------------------------------------
    def __init__(self, container_settings:dict, work_dir:str):
        assert isinstance(container_settings, dict), f'container_settings must be dict'
        assert work_dir and os.path.isdir(work_dir), f'work_dir is wrong: {work_dir}'

        self.settings = container_settings
        self.work_dir = os.path.realpath(work_dir)                                      # 작업 폴더 (realpath 로 비교)
        self.max_depth = int(container_settings.get("MAX_DEPTH", 2))                    # 최대 깊이
        self.max_items = int(container_settings.get("MAX_ITEMS", 200))                  # 최대 항목 수 (모든 깊이 합)
        self.max_total_bytes = int(float(container_settings.get("MAX_TOTAL_MB", 500)) * 1024 * 1024)   # 최대 해제 총량
        self.max_ratio = float(container_settings.get("MAX_RATIO", 200))                # 최대 압축비
        self.ratio_min_bytes = int(float(container_settings.get("RATIO_MIN_KB", 1024)) * 1024)          # 압축비를 볼 최소 크기
        self.inline_min_bytes = int(float(container_settings.get("INLINE_IMAGE_MIN_KB", 20)) * 1024)    # 인라인 이미지 최소 크기

        self.entries:list = []          # 평평한 항목 목록 (아래 _new_entry 형식)
        self.total_bytes:int = 0        # 지금까지 푼 바이트 수
        self.item_count:int = 0         # 지금까지 센 항목 수 (상한 비교용)
        self.file_sequence:int = 0      # 푼 파일 이름 번호 (0001, 0002, …)
        self.partial:bool = False       # 못 본 내용이 있는지
        self.skipped_counts:dict = {}   # 건너뛴 이유별 수 {'depth_limit': 1, …}
        self.encrypted_count:int = 0    # 암호 항목 수
        self.warnings:list = []         # 경고 (zip slip 등)
        self.max_depth_seen:int = 0     # 실제로 본 가장 깊은 깊이
        self.stopped:bool = False       # 총량 · 개수 상한으로 더 풀지 않기로 했는지

    #------------------------------------------------------------------
    # 항목 하나의 기본 dict 를 만든다.
    # -in : name:str = 'a.docx' (원래 이름), path_in_container:str = 'inner.zip/a.docx', depth:int = 1
    # -out: entry:dict
    #------------------------------------------------------------------
    def _new_entry(self, name:str, path_in_container:str, depth:int) -> dict:
        entry = {
            "name": name,                              # 원래 항목 이름 (폴더 빼고)
            "path_in_container": path_in_container,    # 컨테이너 안 전체 경로 (중첩이면 'inner.zip/a.docx')
            "depth": depth,                            # 깊이 (바깥 컨테이너 바로 안 = 1)
            "kind": "file",                            # file(분류 대상) | container(다시 푼 중첩 컨테이너) | body(메일 본문)
            "container_type": "",                      # kind=container 일 때 종류
            "source_type": source_type_for(name),      # 분류할 때 쓸 source_type
            "local_path": "",                          # 작업 폴더에 푼 파일 경로 (못 풀었으면 "")
            "size": 0,                                 # 푼 크기 (바이트)
            "sha256": "",                              # 내용 sha256 (중복 제거용)
            "skipped": None,                           # 건너뛴 이유 (SKIP_*)
            "encrypted": False,                        # 암호 항목인지
            "error": None,                             # 풀기 오류 메시지
            "note": "",                                # 참고 (확장자 불일치 등)
        }
        if depth > self.max_depth_seen:
            self.max_depth_seen = depth
        return entry

    #------------------------------------------------------------------
    # 건너뛴 항목을 기록한다. (partial 이유면 partial 표시)
    # -in : entry:dict, reason:str = SKIP_*
    #------------------------------------------------------------------
    def _mark_skipped(self, entry:dict, reason:str):
        entry["skipped"] = reason
        self.skipped_counts[reason] = self.skipped_counts.get(reason, 0) + 1
        if reason in PARTIAL_SKIP_REASONS:
            self.partial = True
        self.entries.append(entry)

    #------------------------------------------------------------------
    # 항목 개수 상한을 넘었는지. 넘었으면 남은 항목 수만 세고 partial 로 둔다.
    # -in : remaining:int = 처리하지 못하고 남은 항목 수 (기록용)
    # -out: is_full:bool
    #------------------------------------------------------------------
    def _count_item_or_stop(self, remaining:int) -> bool:
        if self.stopped:
            self._add_unlisted_skips(reason=SKIP_MAX_ITEMS if self.item_count >= self.max_items else SKIP_TOTAL_SIZE,
                                     count=remaining)
            return True
        if self.item_count >= self.max_items:
            self.stopped = True
            self._add_unlisted_skips(reason=SKIP_MAX_ITEMS, count=remaining)
            return True
        self.item_count += 1
        return False

    #------------------------------------------------------------------
    # 목록에 하나하나 올리지 않는 '남은 항목' 수를 센다. (상한 뒤 항목이 수만 개일 수 있어 children 에는 안 넣음)
    #------------------------------------------------------------------
    def _add_unlisted_skips(self, reason:str, count:int):
        if count <= 0:
            return
        self.skipped_counts[reason] = self.skipped_counts.get(reason, 0) + count
        self.partial = True

    #------------------------------------------------------------------
    # 작업 폴더 안에 새 파일 경로를 만든다. => 이름은 '0001.docx' 처럼 이 모듈이 정함 (원래 이름은 쓰지 않음)
    # -in : original_name:str = '../../etc/passwd.txt' 이어도 확장자 '.txt' 만 씀
    # -option : forced_ext:str = '.docx' (확장자 불일치 문서를 바로잡을 때)
    # -out: local_path:str
    #------------------------------------------------------------------
    def _new_local_path(self, original_name:str, forced_ext:str="") -> str:
        self.file_sequence += 1
        extension = forced_ext
        if not extension:
            extension = os.path.splitext(original_name or "")[1].lower()
        # 확장자는 영문 · 숫자만, 길이 제한 (이상한 글자로 경로를 만들지 않게)
        is_plain_extension = re.fullmatch(r"\.[a-z0-9]{1," + str(MAX_EXTENSION_CHARS) + r"}", extension or "") is not None
        if not is_plain_extension:
            extension = ".bin"
        local_path = os.path.join(self.work_dir, f"{self.file_sequence:04d}{extension}")
        # 이 경로는 항상 작업 폴더 바로 아래지만, 혹시 모를 실수를 막으려고 한 번 더 확인
        assert is_path_inside_dir(path=local_path, base_dir=self.work_dir), f'local_path escapes work_dir: {local_path}'
        return local_path

    #------------------------------------------------------------------
    # 스트림을 작업 폴더 파일로 쓰면서 실제 바이트를 센다. (선언 크기를 믿지 않음 — 결정 2)
    # -in : source_stream = read(n) 이 있는 객체 (zip 항목 · BytesIO)
    # -in : local_path:str = 쓸 파일
    # -out: size:int = 쓴 바이트 수
    # -out: sha256:str = 내용 해시
    # -out: over_budget:bool = True 면 총량 상한을 넘어 멈춤 (파일은 지움)
    #------------------------------------------------------------------
    def _write_stream(self, source_stream, local_path:str):
        hasher = hashlib.sha256()
        written:int = 0
        over_budget:bool = False
        with open(local_path, "wb") as output_file:
            while True:
                chunk = source_stream.read(READ_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if self.total_bytes + written > self.max_total_bytes:
                    over_budget = True   # 풀다가 상한을 넘음 → 여기서 멈춤
                    break
                hasher.update(chunk)
                output_file.write(chunk)
        if over_budget:
            os.remove(local_path)
            return 0, "", True
        self.total_bytes += written
        return written, hasher.hexdigest(), False

    #------------------------------------------------------------------
    # 메모리에 있는 바이트를 작업 폴더 파일로 쓴다. (메일 첨부용)
    # -out: (size, sha256, over_budget) — _write_stream 과 같음
    #------------------------------------------------------------------
    def _write_bytes(self, data:bytes, local_path:str):
        if self.total_bytes + len(data) > self.max_total_bytes:
            return 0, "", True
        with open(local_path, "wb") as output_file:
            output_file.write(data)
        self.total_bytes += len(data)
        return len(data), hashlib.sha256(data).hexdigest(), False

    #------------------------------------------------------------------
    # 푼 파일을 마무리한다 : 중첩 컨테이너면 다시 풀고, zip 형식 문서의 확장자 불일치는 바로잡고, 아니면 분류 대상으로 둠
    # -in : entry:dict = 푼 항목 (local_path · size · sha256 이 채워짐)
    #------------------------------------------------------------------
    def _finish_file_entry(self, entry:dict):
        detection = detect_container(path=entry["local_path"], container_settings=self.settings)

        # 1) 확장자 불일치 zip 형식 문서 (예: 안의 report.zip 이 사실 docx) → 문서 확장자로 바꿈 (깊이마다 같은 판별)
        if detection["mismatch"]:
            fixed_path = os.path.splitext(entry["local_path"])[0] + detection["document_ext"]
            os.replace(entry["local_path"], fixed_path)
            entry["local_path"] = fixed_path
            entry["source_type"] = "document"
            entry["note"] = detection["note"]
            self.entries.append(entry)
            return

        # 2) 컨테이너가 아니면 분류 대상
        container_type = detection["container_type"]
        if not container_type:
            self.entries.append(entry)
            return

        # 3) 중첩 컨테이너 : 그 안 항목은 깊이 +1. 상한을 넘으면 '깊이 제한으로 미검사'
        entry["kind"] = "container"
        entry["container_type"] = container_type
        entry["source_type"] = "container"
        child_depth = entry["depth"] + 1
        if child_depth > self.max_depth:
            self._mark_skipped(entry=entry, reason=SKIP_DEPTH)
            return
        self.entries.append(entry)
        self.expand(path=entry["local_path"], container_type=container_type,
                    depth=child_depth, prefix=entry["path_in_container"] + "/")

    #------------------------------------------------------------------
    # 컨테이너 하나를 푼다. (종류별 함수로 보냄, 중첩이면 재귀)
    # -in : path:str = 컨테이너 파일 (바깥은 원본 경로, 중첩은 작업 폴더 안 경로)
    # -in : container_type:str = 'zip' | '7z' | 'eml' | 'msg'
    # -option : depth:int = 이 컨테이너 안 항목의 깊이 (default=1, 바깥 컨테이너)
    # -option : prefix:str = path_in_container 앞에 붙일 경로 (default="", 중첩이면 'inner.zip/')
    # -out: 없음 (self.entries 등에 쌓임). 바깥 컨테이너를 아예 못 열면 예외를 던짐 → 부르는 쪽이 오류 응답
    #------------------------------------------------------------------
    def expand(self, path:str, container_type:str, depth:int=1, prefix:str=""):
        assert path, f'path is empty'
        assert container_type in CONTAINER_TYPES, f'container_type is wrong: {container_type}'

        is_outer = depth == 1
        try:
            #-------------------------------------------------------------------
            if container_type == CONTAINER_ZIP:
                self._expand_zip(path=path, depth=depth, prefix=prefix)
            #-------------------------------------------------------------------
            elif container_type == CONTAINER_7Z:
                self._expand_7z(path=path, depth=depth, prefix=prefix)
            #-------------------------------------------------------------------
            elif container_type == CONTAINER_EML:
                self._expand_eml(path=path, depth=depth, prefix=prefix)
            #-------------------------------------------------------------------
            elif container_type == CONTAINER_MSG:
                self._expand_msg(path=path, depth=depth, prefix=prefix)
        except Exception as e:
            if is_outer:
                raise   # 바깥 컨테이너를 못 열면 요청 전체 오류
            # 중첩 컨테이너를 못 열면 그 컨테이너 항목에 오류를 적고 계속
            print(f"[error]ContainerExpander.expand=>{prefix}{e}")
            for entry in reversed(self.entries):
                if entry["kind"] == "container" and entry["local_path"] == path:
                    entry["error"] = f"중첩 컨테이너를 열 수 없음: {e}"
                    break

    #######################################################################################################
    # zip
    #######################################################################################################

    #------------------------------------------------------------------
    # zip 을 푼다. (zip slip · 심볼릭 링크 · 암호 · 압축비 · 총량 · 개수 검사)
    # -in : path:str, depth:int, prefix:str
    #------------------------------------------------------------------
    def _expand_zip(self, path:str, depth:int, prefix:str):
        with zipfile.ZipFile(path) as zip_file:
            # 폴더 항목은 빼고 파일 항목만
            file_infos:list = []
            for info in zip_file.infolist():
                if not info.is_dir():
                    file_infos.append(info)

            for index, info in enumerate(file_infos):
                remaining = len(file_infos) - index
                if self._count_item_or_stop(remaining=remaining):
                    return

                member_name = _zip_member_name(info)
                base_name = os.path.basename(member_name.replace("\\", "/")) or member_name
                entry = self._new_entry(name=base_name, path_in_container=prefix + member_name, depth=depth)

                # 1) 경로 탈출(zip slip) : 절대 경로 · '..' · 드라이브 문자 → 건너뛰고 경고 (수용 시나리오 4)
                is_safe, unsafe_reason = is_safe_archive_member(name=member_name)
                if not is_safe:
                    self.warnings.append(f"작업 폴더 밖을 가리키는 항목을 건너뜀: {prefix}{member_name} ({unsafe_reason})")
                    self._mark_skipped(entry=entry, reason=SKIP_UNSAFE_PATH)
                    continue

                # 2) 심볼릭 링크 (유닉스 zip 의 파일 모드) → 건너뜀
                unix_mode = info.external_attr >> 16
                if unix_mode and stat.S_ISLNK(unix_mode):
                    self.warnings.append(f"심볼릭 링크 항목을 건너뜀: {prefix}{member_name}")
                    self._mark_skipped(entry=entry, reason=SKIP_SYMLINK)
                    continue

                # 3) 암호 항목 (flag bit 0)
                if info.flag_bits & 0x1:
                    entry["encrypted"] = True
                    self.encrypted_count += 1
                    self._mark_skipped(entry=entry, reason=SKIP_ENCRYPTED)
                    continue

                # 4) 압축비 (풀기 전 선언 크기로 먼저, 결정 2) — 큰 항목만
                compressed_size = max(int(info.compress_size), 1)
                is_big_enough = int(info.file_size) >= self.ratio_min_bytes
                if is_big_enough and int(info.file_size) / compressed_size > self.max_ratio:
                    self.warnings.append(f"압축비가 상한({self.max_ratio:g})을 넘어 건너뜀: {prefix}{member_name} "
                                         f"({info.file_size}/{info.compress_size} 바이트)")
                    self._mark_skipped(entry=entry, reason=SKIP_RATIO)
                    continue

                # 5) 총량 (선언 크기로 먼저) → 넘으면 여기서 멈춤 (수용 시나리오 3)
                if self.total_bytes + int(info.file_size) > self.max_total_bytes:
                    self.stopped = True
                    self._mark_skipped(entry=entry, reason=SKIP_TOTAL_SIZE)
                    self._add_unlisted_skips(reason=SKIP_TOTAL_SIZE, count=remaining - 1)
                    return

                # 6) 풀기 (실제 바이트를 세며)
                local_path = self._new_local_path(original_name=base_name)
                try:
                    with zip_file.open(info) as member_stream:
                        size, sha256, over_budget = self._write_stream(source_stream=member_stream, local_path=local_path)
                except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError, EOFError, OSError) as e:
                    if os.path.exists(local_path):
                        os.remove(local_path)
                    entry["error"] = f"항목을 풀 수 없음: {e}"
                    self.entries.append(entry)
                    continue

                if over_budget:
                    # 선언 크기는 작았는데 실제로는 더 큼 (선언 크기를 속인 압축 폭탄) → 멈춤
                    self.stopped = True
                    self.warnings.append(f"실제 풀린 크기가 총량 상한을 넘어 멈춤: {prefix}{member_name}")
                    self._mark_skipped(entry=entry, reason=SKIP_TOTAL_SIZE)
                    self._add_unlisted_skips(reason=SKIP_TOTAL_SIZE, count=remaining - 1)
                    return

                entry["local_path"] = local_path
                entry["size"] = size
                entry["sha256"] = sha256
                self._finish_file_entry(entry=entry)

    #######################################################################################################
    # 7z (2단계)
    #######################################################################################################

    #------------------------------------------------------------------
    # 7z 를 푼다. => py7zr 이 직접 폴더에 풀기 때문에, 선언 크기로 먼저 검사하고(총량 · 압축비),
    #               안전한 이름만 골라 새 하위 폴더에 푼 뒤, 실제 파일을 다시 확인해 작업 파일로 옮긴다.
    # -in : path:str, depth:int, prefix:str
    #------------------------------------------------------------------
    def _expand_7z(self, path:str, depth:int, prefix:str):
        if py7zr is None:
            entry = self._new_entry(name=os.path.basename(path), path_in_container=prefix + "(7z)", depth=depth)
            entry["error"] = "7z 처리 패키지(py7zr)가 설치되지 않았습니다."
            self._mark_skipped(entry=entry, reason=SKIP_UNSUPPORTED)
            return

        # 1) 목록 읽기 (머리글까지 암호화되어 있으면 목록도 못 읽음 → 통째로 암호 항목 하나)
        try:
            with py7zr.SevenZipFile(path, mode="r") as archive:
                needs_password = archive.needs_password()
                file_infos = []
                for info in archive.list():
                    if not info.is_directory:
                        file_infos.append(info)
        except py7zr.exceptions.PasswordRequired:
            entry = self._new_entry(name=os.path.basename(path), path_in_container=prefix + "(7z 전체)", depth=depth)
            entry["encrypted"] = True
            self.encrypted_count += 1
            self._mark_skipped(entry=entry, reason=SKIP_ENCRYPTED)
            return

        # 2) 항목마다 검사해 풀 대상을 고름
        targets:list = []
        target_entries:dict = {}   # 7z 안 이름 → entry
        for index, info in enumerate(file_infos):
            remaining = len(file_infos) - index
            if self._count_item_or_stop(remaining=remaining):
                break

            member_name = info.filename
            base_name = os.path.basename(member_name.replace("\\", "/")) or member_name
            entry = self._new_entry(name=base_name, path_in_container=prefix + member_name, depth=depth)

            is_safe, unsafe_reason = is_safe_archive_member(name=member_name)
            if not is_safe:
                self.warnings.append(f"작업 폴더 밖을 가리키는 항목을 건너뜀: {prefix}{member_name} ({unsafe_reason})")
                self._mark_skipped(entry=entry, reason=SKIP_UNSAFE_PATH)
                continue

            if needs_password:
                # 7z 는 압축 묶음(folder) 단위로 암호가 걸리므로 항목별로 구분할 수 없음 → 모두 암호 항목
                entry["encrypted"] = True
                self.encrypted_count += 1
                self._mark_skipped(entry=entry, reason=SKIP_ENCRYPTED)
                continue

            uncompressed_size = int(info.uncompressed or 0)
            compressed_size = max(int(info.compressed or 0), 1)
            is_big_enough = uncompressed_size >= self.ratio_min_bytes
            # 7z 는 여러 파일을 한 묶음으로 압축(solid)해 항목별 압축 크기가 없을 수 있음 → 있을 때만 압축비 검사
            has_compressed_size = bool(info.compressed)
            if has_compressed_size and is_big_enough and uncompressed_size / compressed_size > self.max_ratio:
                self.warnings.append(f"압축비가 상한({self.max_ratio:g})을 넘어 건너뜀: {prefix}{member_name}")
                self._mark_skipped(entry=entry, reason=SKIP_RATIO)
                continue

            if self.total_bytes + uncompressed_size > self.max_total_bytes:
                self.stopped = True
                self._mark_skipped(entry=entry, reason=SKIP_TOTAL_SIZE)
                self._add_unlisted_skips(reason=SKIP_TOTAL_SIZE, count=remaining - 1)
                break

            self.total_bytes += uncompressed_size   # 선언 크기로 먼저 예약 (아래에서 실제 크기로 고침)
            targets.append(member_name)
            target_entries[member_name] = entry

        if not targets:
            return

        # 3) 새 하위 폴더에 고른 항목만 풂
        self.file_sequence += 1
        extract_dir = os.path.join(self.work_dir, f"7z_{self.file_sequence:04d}")
        os.makedirs(extract_dir)
        with py7zr.SevenZipFile(path, mode="r") as archive:
            archive.extract(path=extract_dir, targets=targets)

        # 4) 풀린 파일 확인 → 작업 파일로 옮김 (심볼릭 링크 · 폴더 밖 경로 거부, 실제 크기로 총량 고침)
        for member_name in targets:
            entry = target_entries[member_name]
            reserved_size = 0
            for info in file_infos:
                if info.filename == member_name:
                    reserved_size = int(info.uncompressed or 0)
                    break
            self.total_bytes -= reserved_size

            extracted_path = os.path.join(extract_dir, member_name)
            if os.path.islink(extracted_path):
                self.warnings.append(f"심볼릭 링크 항목을 건너뜀: {prefix}{member_name}")
                self._mark_skipped(entry=entry, reason=SKIP_SYMLINK)
                continue
            if not is_path_inside_dir(path=extracted_path, base_dir=extract_dir) or not os.path.isfile(extracted_path):
                entry["error"] = "항목을 풀 수 없음"
                self.entries.append(entry)
                continue

            local_path = self._new_local_path(original_name=entry["name"])
            with open(extracted_path, "rb") as extracted_stream:
                size, sha256, over_budget = self._write_stream(source_stream=extracted_stream, local_path=local_path)
            if over_budget:
                self.stopped = True
                self._mark_skipped(entry=entry, reason=SKIP_TOTAL_SIZE)
                break
            entry["local_path"] = local_path
            entry["size"] = size
            entry["sha256"] = sha256
            self._finish_file_entry(entry=entry)

        shutil.rmtree(extract_dir, ignore_errors=True)   # 옮겼으므로 하위 폴더는 지움

    #######################################################################################################
    # 메일 (eml · msg)
    #######################################################################################################

    #------------------------------------------------------------------
    # 메일 본문 항목을 만든다. (머리글 + 본문 글 → .txt 파일 → 문서로 분류)
    # -in : subject · sender · recipients · date_text · body_text:str, depth:int, prefix:str
    #------------------------------------------------------------------
    def _add_mail_body(self, subject:str, sender:str, recipients:str, date_text:str, body_text:str,
                       depth:int, prefix:str):
        if self._count_item_or_stop(remaining=1):
            return
        entry = self._new_entry(name=MAIL_BODY_NAME, path_in_container=prefix + MAIL_BODY_NAME, depth=depth)
        entry["kind"] = "body"
        entry["source_type"] = "document"
        text = build_mail_body_text(subject=subject, sender=sender, recipients=recipients,
                                    date_text=date_text, body_text=body_text)
        local_path = self._new_local_path(original_name="body.txt")
        size, sha256, over_budget = self._write_bytes(data=text.encode("utf-8"), local_path=local_path)
        if over_budget:
            self.stopped = True
            self._mark_skipped(entry=entry, reason=SKIP_TOTAL_SIZE)
            return
        entry["local_path"] = local_path
        entry["size"] = size
        entry["sha256"] = sha256
        self.entries.append(entry)

    #------------------------------------------------------------------
    # 메일 첨부 하나를 항목으로 만든다. (인라인 작은 이미지 거르기 · TNEF 풀기 · 첨부 메일은 중첩 컨테이너)
    # -in : name:str = 'a.hwpx', data:bytes, depth:int, prefix:str
    # -option : is_inline_image:bool = 본문에서 cid 로 참조하는 이미지인지 (default=False)
    # -option : attached_mail_ext:str = 첨부 메일이면 '.eml' 또는 '.msg' (default="")
    #------------------------------------------------------------------
    def _add_mail_attachment(self, name:str, data:bytes, depth:int, prefix:str,
                             is_inline_image:bool=False, attached_mail_ext:str=""):
        if self._count_item_or_stop(remaining=1):
            return
        if not name:
            name = f"attachment{attached_mail_ext or '.bin'}"
        entry = self._new_entry(name=name, path_in_container=prefix + name, depth=depth)

        # 1) 작은 인라인 이미지 (서명 로고 · 아이콘) → 건너뜀 (분류 안 함, partial 아님 — 수용 시나리오 2)
        if is_inline_image and len(data) < self.inline_min_bytes:
            entry["size"] = len(data)
            self._mark_skipped(entry=entry, reason=SKIP_INLINE_SMALL)
            return

        # 2) Outlook winmail.dat (TNEF) → 안의 첨부를 같은 깊이 항목으로 (TNEF 는 포장일 뿐이라 깊이를 늘리지 않음)
        is_tnef = name.lower() == "winmail.dat"
        if is_tnef:
            self._expand_tnef(entry=entry, data=data, depth=depth, prefix=prefix + name + "/")
            return

        # 3) 파일로 씀 → 중첩 컨테이너 · 확장자 불일치 처리
        forced_ext = attached_mail_ext
        local_path = self._new_local_path(original_name=name, forced_ext=forced_ext)
        size, sha256, over_budget = self._write_bytes(data=data, local_path=local_path)
        if over_budget:
            self.stopped = True
            self._mark_skipped(entry=entry, reason=SKIP_TOTAL_SIZE)
            return
        entry["local_path"] = local_path
        entry["size"] = size
        entry["sha256"] = sha256
        self._finish_file_entry(entry=entry)

    #------------------------------------------------------------------
    # winmail.dat(TNEF)을 풀어 안의 첨부를 항목으로 만든다. (FR-008)
    # -in : entry:dict = winmail.dat 항목, data:bytes, depth:int, prefix:str = '…/winmail.dat/'
    #------------------------------------------------------------------
    def _expand_tnef(self, entry:dict, data:bytes, depth:int, prefix:str):
        if TNEF is None:
            entry["error"] = "winmail.dat 처리 패키지(tnefparse)가 설치되지 않았습니다."
            self._mark_skipped(entry=entry, reason=SKIP_UNSUPPORTED)
            return
        try:
            tnef = TNEF(data)
        except Exception as e:
            entry["error"] = f"winmail.dat 를 열 수 없음: {e}"
            self.entries.append(entry)
            return

        # winmail.dat 자체는 포장 → kind=container 로 기록 (분류 안 함)
        entry["kind"] = "container"
        entry["container_type"] = "tnef"
        entry["source_type"] = "container"
        entry["size"] = len(data)
        self.entries.append(entry)

        self.item_count -= 1   # 포장 항목은 항목 수에서 뺌 (안의 첨부를 셈)
        for attachment in tnef.attachments:
            attachment_name = ""
            try:
                attachment_name = attachment.long_filename() or ""
            except Exception:
                attachment_name = ""
            if not attachment_name:
                raw_name = attachment.name or b""
                if isinstance(raw_name, bytes):
                    attachment_name = raw_name.decode("cp949", errors="replace")
                else:
                    attachment_name = str(raw_name)
            attachment_name = attachment_name.strip("\x00 ")
            attachment_data = attachment.data or b""
            self._add_mail_attachment(name=attachment_name, data=attachment_data, depth=depth, prefix=prefix)

    #------------------------------------------------------------------
    # eml 을 푼다. (본문 1건 + 첨부들, 첨부 메일 message/rfc822 는 중첩 컨테이너)
    # -in : path:str, depth:int, prefix:str
    #------------------------------------------------------------------
    def _expand_eml(self, path:str, depth:int, prefix:str):
        # 메일 파일 크기도 총량 상한 안이어야 함 (통째로 메모리에 읽으므로)
        file_size = os.path.getsize(path)
        if file_size > self.max_total_bytes:
            raise ValueError(f"메일 파일이 총량 상한보다 큽니다 ({file_size} 바이트)")

        with open(path, "rb") as mail_file:
            message = email.message_from_binary_file(mail_file, policy=email.policy.default)
        self._expand_email_message(message=message, depth=depth, prefix=prefix)

    #------------------------------------------------------------------
    # email.message 객체 하나를 푼다. (eml 파일 · 첨부 메일 공통)
    # -in : message:email.message.EmailMessage, depth:int, prefix:str
    #------------------------------------------------------------------
    def _expand_email_message(self, message, depth:int, prefix:str):
        # 1) 본문 고르기 : text/plain 우선, 없으면 text/html 을 글로
        plain_part = None
        html_part = None
        try:
            plain_part = message.get_body(preferencelist=("plain",))
            html_part = message.get_body(preferencelist=("html",))
        except Exception:
            plain_part = None
            html_part = None

        body_text = ""
        html_text = ""
        if html_part is not None:
            html_text = _safe_part_text(html_part)
        if plain_part is not None:
            body_text = _safe_part_text(plain_part)
        if not body_text.strip() and html_text:
            body_text = html_to_text(html_text)

        self._add_mail_body(subject=str(message.get("Subject", "") or ""), sender=str(message.get("From", "") or ""),
                            recipients=str(message.get("To", "") or ""), date_text=str(message.get("Date", "") or ""),
                            body_text=body_text, depth=depth, prefix=prefix)

        # 2) 본문 HTML 이 cid: 로 참조하는 인라인 이미지 id 모음 (서명 로고 거르기용)
        referenced_cids:set = set()
        for cid_match in re.findall(r"(?i)cid:([^\"'\s>)]+)", html_text or ""):
            referenced_cids.add(cid_match.strip("<>").lower())

        # 3) 첨부 · 인라인 부분
        body_parts = [plain_part, html_part]
        for part in _mail_leaf_parts(message):
            is_body_part = False
            for body_part in body_parts:
                if body_part is not None and part is body_part:
                    is_body_part = True
            if is_body_part:
                continue

            content_type = part.get_content_type()
            filename = part.get_filename() or ""
            disposition = part.get_content_disposition()   # 'attachment' | 'inline' | None

            # 3-1) 첨부 메일 (message/rfc822) → 중첩 컨테이너 (깊이 +1 — US2 시나리오 5)
            if content_type == "message/rfc822":
                attached_bytes = _attached_message_bytes(part)
                self._add_mail_attachment(name=filename or "첨부메일.eml", data=attached_bytes, depth=depth,
                                          prefix=prefix, attached_mail_ext=".eml")
                continue

            # 3-2) 이름 없는 글 부분 (대체 본문 등) → 본문에 이미 들어감
            is_text_part = content_type.startswith("text/")
            if not filename and disposition != "attachment" and is_text_part:
                continue

            data = part.get_payload(decode=True) or b""
            content_id = str(part.get("Content-ID", "") or "").strip().strip("<>").lower()
            # 인라인 이미지 = 그림이면서 ① 본문 HTML 이 cid 로 참조하거나 ② 첨부 방식이 inline
            is_image = content_type.startswith("image/")
            is_referenced_in_body = bool(content_id) and content_id in referenced_cids
            is_inline_disposition = disposition == "inline"
            is_inline_image = is_image and (is_referenced_in_body or is_inline_disposition)
            if not filename:
                extension = _extension_for_content_type(content_type)
                filename = f"inline{extension}" if is_inline_image else f"attachment{extension}"
            if content_type == "application/ms-tnef":
                filename = "winmail.dat"
            self._add_mail_attachment(name=filename, data=data, depth=depth, prefix=prefix,
                                      is_inline_image=is_inline_image)

    #------------------------------------------------------------------
    # Outlook msg 를 푼다. (자체 모듈 msg_reader — olefile)
    # -in : path:str, depth:int, prefix:str
    #------------------------------------------------------------------
    def _expand_msg(self, path:str, depth:int, prefix:str):
        if msg_reader.olefile is None:
            raise RuntimeError("msg 처리 패키지(olefile)가 설치되지 않았습니다.")
        file_size = os.path.getsize(path)
        if file_size > self.max_total_bytes:
            raise ValueError(f"메일 파일이 총량 상한보다 큽니다 ({file_size} 바이트)")

        # 첨부 메일은 깊이 상한까지만 읽음 (그보다 깊은 것은 data=None 으로 와서 depth_limit 로 표시)
        message = msg_reader.open_msg(path, max_depth=max(self.max_depth - depth, 0),
                                      max_stream_bytes=self.max_total_bytes)
        try:
            self._expand_msg_object(message=message, depth=depth, prefix=prefix)
        finally:
            try:
                message.close()
            except Exception:
                pass

    #------------------------------------------------------------------
    # msg 메시지 객체를 푼다. (msg 파일 · msg 안 첨부 메일 공통)
    # -in : message = msg_reader.MsgMessage, depth:int, prefix:str
    #------------------------------------------------------------------
    def _expand_msg_object(self, message, depth:int, prefix:str):
        # 1) 본문 (글 본문이 없으면 HTML 을 글로)
        body_text = ""
        html_text = ""
        try:
            body_text = message.body or ""
        except Exception:
            body_text = ""
        try:
            raw_html = message.htmlBody or b""
            if isinstance(raw_html, bytes):
                html_text = raw_html.decode("utf-8", errors="replace")
            else:
                html_text = str(raw_html)
        except Exception:
            html_text = ""
        if not body_text.strip() and html_text:
            body_text = html_to_text(html_text)

        self._add_mail_body(subject=str(getattr(message, "subject", "") or ""), sender=str(getattr(message, "sender", "") or ""),
                            recipients=str(getattr(message, "to", "") or ""), date_text=str(getattr(message, "date", "") or ""),
                            body_text=body_text, depth=depth, prefix=prefix)

        referenced_cids:set = set()
        for cid_match in re.findall(r"(?i)cid:([^\"'\s>)]+)", html_text or ""):
            referenced_cids.add(cid_match.strip("<>").lower())

        # 2) 첨부
        for attachment in getattr(message, "attachments", []) or []:
            name = ""
            for attribute_name in ["longFilename", "shortFilename", "displayName"]:
                try:
                    name = getattr(attachment, attribute_name, "") or ""
                except Exception:
                    name = ""
                if name:
                    break
            data = None
            try:
                data = attachment.data
            except Exception as e:
                print(f"[error]_expand_msg_object=>{name}:{e}")
                data = None

            # 2-1) 첨부 메일 (msg 안 msg) → 중첩 컨테이너 : 파일로 쓸 수 없으므로 객체 그대로 다시 품
            is_embedded_message = data is not None and not isinstance(data, (bytes, bytearray)) and hasattr(data, "attachments")
            # [bong][2026-12-16] 깊이 상한 때문에 안을 읽지 않은 첨부 메일 (data=None, 첨부 방식 5)
            is_unread_embedded = data is None and getattr(attachment, "attach_method", 0) == msg_reader.ATTACH_METHOD_EMBEDDED_MESSAGE
            if is_unread_embedded:
                if self._count_item_or_stop(remaining=1):
                    return
                mail_name = name or "첨부메일.msg"
                entry = self._new_entry(name=mail_name, path_in_container=prefix + mail_name, depth=depth)
                entry["kind"] = "container"
                entry["container_type"] = CONTAINER_MSG
                entry["source_type"] = "container"
                self._mark_skipped(entry=entry, reason=SKIP_DEPTH)
                continue
            # [bong][2026-12-16] 스트림 하나가 총량 상한보다 커서 읽지 않은 첨부
            if data is None and getattr(attachment, "too_large", False):
                if self._count_item_or_stop(remaining=1):
                    return
                entry = self._new_entry(name=name or "attachment.bin", path_in_container=prefix + (name or "attachment.bin"),
                                        depth=depth)
                self.stopped = True
                self._mark_skipped(entry=entry, reason=SKIP_TOTAL_SIZE)
                return
            if is_embedded_message:
                if self._count_item_or_stop(remaining=1):
                    return
                mail_name = name or (str(getattr(data, "subject", "") or "첨부메일") + ".msg")
                entry = self._new_entry(name=mail_name, path_in_container=prefix + mail_name, depth=depth)
                entry["kind"] = "container"
                entry["container_type"] = CONTAINER_MSG
                entry["source_type"] = "container"
                if depth + 1 > self.max_depth:
                    self._mark_skipped(entry=entry, reason=SKIP_DEPTH)
                    continue
                self.entries.append(entry)
                self._expand_msg_object(message=data, depth=depth + 1, prefix=prefix + mail_name + "/")
                continue

            if data is None:
                continue
            content_id = ""
            try:
                content_id = str(getattr(attachment, "contentId", "") or getattr(attachment, "cid", "") or "").strip("<>").lower()
            except Exception:
                content_id = ""
            is_image = os.path.splitext(name)[1].lower() in IMAGE_EXTENSIONS
            is_inline_image = is_image and bool(content_id) and content_id in referenced_cids
            self._add_mail_attachment(name=name, data=bytes(data), depth=depth, prefix=prefix,
                                      is_inline_image=is_inline_image)


#------------------------------------------------------------------
# 메일 부분의 글을 안전하게 꺼낸다. (문자셋이 이상하면 바이트를 utf-8 · cp949 로 시도)
# -in : part = email.message.EmailMessage 부분
# -out: text:str
#------------------------------------------------------------------
def _safe_part_text(part) -> str:
    try:
        return part.get_content() or ""
    except Exception:
        pass
    raw_bytes = part.get_payload(decode=True) or b""
    for encoding in ["utf-8", "cp949"]:
        try:
            return raw_bytes.decode(encoding)
        except Exception:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


#------------------------------------------------------------------
# 메일의 '끝 부분' 목록을 만든다. (multipart 는 펼치고, 첨부 메일 message/rfc822 는 펼치지 않고 그 부분 하나로)
#   => email 의 walk() 는 첨부 메일 안까지 내려가서 안쪽 첨부가 바깥 메일 항목처럼 보이고,
#      첨부 메일 자신은 multipart 로 취급돼 빠졌다 → 직접 순회한다.
# -in : part = email.message.EmailMessage (메일 전체 또는 부분)
# -out: leaf_parts:list = 본문 · 첨부 · 첨부 메일 부분들 (순서 그대로)
#------------------------------------------------------------------
def _mail_leaf_parts(part) -> list:
    leaf_parts:list = []
    content_type = part.get_content_type()
    if content_type == "message/rfc822":
        leaf_parts.append(part)
        return leaf_parts
    if part.is_multipart():
        for sub_part in part.iter_parts():
            leaf_parts.extend(_mail_leaf_parts(sub_part))
        return leaf_parts
    leaf_parts.append(part)
    return leaf_parts


#------------------------------------------------------------------
# message/rfc822 부분에서 첨부 메일 바이트를 꺼낸다.
#------------------------------------------------------------------
def _attached_message_bytes(part) -> bytes:
    payload = part.get_payload()
    if isinstance(payload, list) and payload:
        return payload[0].as_bytes()
    raw_bytes = part.get_payload(decode=True)
    if raw_bytes:
        return raw_bytes
    return part.as_bytes()


#------------------------------------------------------------------
# 이름 없는 첨부의 확장자를 내용 형식으로 정한다. ('image/png' → '.png')
#------------------------------------------------------------------
def _extension_for_content_type(content_type:str) -> str:
    known = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/bmp": ".bmp",
             "image/webp": ".webp", "application/pdf": ".pdf", "text/plain": ".txt", "text/html": ".html"}
    return known.get(content_type, ".bin")


#------------------------------------------------------------------
# 바깥 컨테이너 바로 안 항목 수를 빨리 센다. (동기 요청을 비동기로 안내할지 정할 때, 풀지 않음)
#   => 중첩 컨테이너 안은 세지 않는다 (대략 값이면 충분).
# -in : path:str, container_type:str
# -out: count:int = 항목 수 (못 세면 0 → 안내하지 않고 그대로 처리)
#------------------------------------------------------------------
def count_top_level_items(path:str, container_type:str) -> int:
    count:int = 0
    try:
        #-------------------------------------------------------------------
        if container_type == CONTAINER_ZIP:
            with zipfile.ZipFile(path) as zip_file:
                for info in zip_file.infolist():
                    if not info.is_dir():
                        count += 1
        #-------------------------------------------------------------------
        elif container_type == CONTAINER_7Z and py7zr is not None:
            with py7zr.SevenZipFile(path, mode="r") as archive:
                for info in archive.list():
                    if not info.is_directory:
                        count += 1
        #-------------------------------------------------------------------
        elif container_type == CONTAINER_EML:
            with open(path, "rb") as mail_file:
                message = email.message_from_binary_file(mail_file, policy=email.policy.default)
            count = 1   # 본문
            for part in _mail_leaf_parts(message):
                if part.get_filename() or part.get_content_type() == "message/rfc822":
                    count += 1
        #-------------------------------------------------------------------
        elif container_type == CONTAINER_MSG and msg_reader.olefile is not None:
            count = 1 + msg_reader.count_msg_attachments(path)   # 본문 + 첨부
    except Exception as e:
        print(f"[error]count_top_level_items=>{e}")
        return 0
    return count
