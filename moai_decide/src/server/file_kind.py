#----------------------------------------------------------------------
# 파일 이름 · 서버가 알려 준 형식 · 파일 내용으로 입력 종류를 정한다 (MD-037)
# - 설치 : pip install olefile   (이미 requirements.txt 에 있음. 없으면 옛 오피스 · 한글 파일은 이름으로만 정함)
# - 이름과 내용이 서로 맞지 않으면 내용을 따른다
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시
# from src.server.file_kind import decide_kind
# decide_kind(path="/tmp/raw", names=["download"], content_type="application/pdf", groups=extension_groups(...))
# => ('document', 'download.pdf')      모르면 ('', '')
#--------------------------------------------------------------------------------

import os
import zipfile

from src.cad.cad_extractor import CAD_EXTENSIONS
from src.loader.audio_detect import magic_audio_format
from src.loader.container_loader import CONTAINER_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS

# 전역 변수들 선언
#----------------------------------------------------------------------
DOCUMENT_EXTENSIONS = [".pdf", ".hwp", ".hwpx", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".txt", ".md", ".csv", ".html", ".htm"]
KIND_WEB_PAGE = "web_page"      # 주소에서 받은 것이 웹 페이지일 때 (판정하지 않음)
HEAD_BYTES = 4096
AUDIO_VIDEO = ["audio", "video"]

# 파일 첫머리 → 확장자 (이것만으로 분명한 형식)
MAGIC_EXTENSIONS = [(b"%PDF-", ".pdf"), (b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"), (b"GIF87a", ".gif"),
                    (b"GIF89a", ".gif"), (b"II*\x00", ".tif"), (b"MM\x00*", ".tif"), (b"ISO-10303-21", ".step"),
                    (b"7z\xbc\xaf\x27\x1c", ".7z")]
# zip 안에 있는 파일 → 확장자
ZIP_MEMBERS = [("word/document.xml", ".docx"), ("xl/workbook.xml", ".xlsx"), ("ppt/presentation.xml", ".pptx"),
               ("Contents/header.xml", ".hwpx")]
# OLE(옛 오피스 · 한글) 안에 있는 스트림 → 확장자
OLE_STREAMS = [("FileHeader", ".hwp"), ("WordDocument", ".doc"), ("Workbook", ".xls"), ("Book", ".xls"),
               ("PowerPoint Document", ".ppt"), ("__properties_version1.0", ".msg")]
# 서버가 알려 준 형식 → 확장자 (이름 · 내용으로 모를 때만)
CONTENT_TYPES = {"text/plain": ".txt", "text/csv": ".csv", "text/markdown": ".md", "audio/mpeg": ".mp3", "audio/mp4": ".m4a",
                 "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm", "message/rfc822": ".eml",
                 "image/vnd.dxf": ".dxf", "application/dxf": ".dxf", "model/stl": ".stl"}


#------------------------------------------------------------------
# 종류별 확장자 목록
# -in : audio_extensions:list = 설정 AUDIO.EXTENSIONS, documents_only:bool = 정책 프로파일(문서만 받음)
# -out: groups:dict = {'document': ['.pdf', …], 'image': […], 'cad': […], 'audio': […], 'video': […]}
#------------------------------------------------------------------
def extension_groups(audio_extensions:list, documents_only:bool = False) -> dict:
    if documents_only:
        return {"document": list(DOCUMENT_EXTENSIONS)}
    return {"document": DOCUMENT_EXTENSIONS + sorted(CONTAINER_EXTENSIONS), "image": list(IMAGE_EXTENSIONS),
            "cad": sorted(CAD_EXTENSIONS), "audio": [str(extension).lower() for extension in audio_extensions],
            "video": list(VIDEO_EXTENSIONS)}


def extension_of(name:str) -> str:
    return os.path.splitext(name)[1].lower()


# 확장자가 어느 종류인지 (모르면 '')
def kind_of_extension(extension:str, groups:dict) -> str:
    for kind, extensions in groups.items():
        if extension in extensions:
            return kind
    return ""


# 웹 페이지(HTML)인지 — 앞의 BOM · 빈칸 · 주석 · xml 선언은 건너뜀
def looks_like_html(head:bytes) -> bool:
    text = head.decode("utf-8", errors="ignore")
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = head.decode("utf-16", errors="ignore")
    text = text.lstrip("\ufeff \t\r\n").lower()
    while text.startswith(("<!--", "<?xml")):
        end_mark = "-->" if text.startswith("<!--") else "?>"
        _skipped, found, text = text.partition(end_mark)
        if not found:
            return False
        text = text.lstrip()
    return text.startswith(("<!doctype html", "<html", "<head", "<body", "<script", "<meta", "<title"))


#------------------------------------------------------------------
# 파일 내용만 보고 확장자를 알아낸다. (모르면 '')
#------------------------------------------------------------------
def sniff_extension(path:str) -> str:
    with open(path, "rb") as raw_file:
        head = raw_file.read(HEAD_BYTES)

    # 1) 첫머리 표지
    for magic, extension in MAGIC_EXTENSIONS:
        if head.startswith(magic):
            return extension
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return ".avi"
    if head[:2] == b"BM" and head[6:10] == b"\x00\x00\x00\x00":
        return ".bmp"
    if head[:4] == b"AC10" and head[4:6].isdigit():
        return ".dwg"

    # 2) zip · OLE 는 안을 들여다봄
    if head.startswith(b"PK\x03\x04"):
        return sniff_zip(path)
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return sniff_ole(path)

    # 3) 웹 페이지
    if looks_like_html(head):
        return ".html"

    # 4) 음성 · 동영상 (둘 다 담는 형식은 .mp4 로 부르고, 이름이 음성 · 동영상이면 decide_kind 가 이름을 따름)
    audio_format, is_strong = magic_audio_format(head)
    if audio_format == "mp4":                        # HEIC 사진은 여기서 '' 가 되어 걸러짐
        return ".m4a" if head[8:11] == b"M4A" else ".mp4"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return ".webm"
    if audio_format and is_strong and ("." + audio_format) in (".mp3", ".wav", ".flac", ".ogg", ".opus", ".amr"):
        return "." + audio_format
    return ""


def sniff_zip(path:str) -> str:
    try:
        with zipfile.ZipFile(path) as zip_file:
            members = set(zip_file.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return ""
    for member, extension in ZIP_MEMBERS:
        if member in members:
            return extension
    return ".zip"


def sniff_ole(path:str) -> str:
    try:
        import olefile   # pip install olefile
        with olefile.OleFileIO(path) as ole_file:
            for stream, extension in OLE_STREAMS:
                if ole_file.exists(stream):
                    return extension
    except Exception as e:   # 깨진 파일은 '모름' 으로 (이름을 따라가고, 판정 단계에서 읽기 오류가 남)
        print(f"[warn]sniff_ole=>{type(e).__name__}")
    return ""


#------------------------------------------------------------------
# 입력 종류와, 판정기에 넘길 파일 이름을 정한다. (판정기는 확장자로 읽는 방법을 고름)
# -in : path:str = 받은 파일, names:list = 이름 후보 (앞의 것이 먼저), content_type:str = 'application/pdf' (올린 파일이면 '')
# -in : groups:dict = extension_groups() 결과
# -option : from_url = True 면 웹 페이지를 거부 (KIND_WEB_PAGE)
# -out: kind:str = 'document' … | 'web_page' | '' (모름), name:str = '공고.pdf'
#------------------------------------------------------------------
def decide_kind(path:str, names:list, content_type:str, groups:dict, from_url:bool = False) -> tuple:
    # 1) 이름에서 : 아는 확장자가 있는 첫 이름. 없으면 첫 이름을 그대로 씀
    named = ""
    for candidate in names:
        if kind_of_extension(extension_of(candidate), groups):
            named = candidate
            break
    named_extension = extension_of(named)
    named_kind = kind_of_extension(named_extension, groups)
    base_name = named or (names[0] if names else "") or "파일"

    # 2) 내용에서
    sniffed = sniff_extension(path)
    if from_url and (sniffed == ".html" or (not sniffed and "html" in content_type)):
        return KIND_WEB_PAGE, ""
    sniffed_kind = kind_of_extension(sniffed, groups)

    # 3) 둘을 맞춰 봄
    if named_kind:
        is_unknown_content = sniffed == ""
        is_same_kind = sniffed_kind == named_kind
        is_shared_media = named_kind in AUDIO_VIDEO and sniffed_kind in AUDIO_VIDEO      # .m4a 와 .mp4 는 같은 그릇
        is_named_archive = sniffed == ".zip"                                            # .fcstd 처럼 zip 으로 싼 형식
        if is_unknown_content or is_same_kind or is_shared_media or is_named_archive:
            return named_kind, base_name
    if sniffed:
        # 내용은 알지만 받지 않는 종류(정책 프로파일의 그림 등)면 '' — 이름만 문서인 그림을 문서로 보내지 않음
        return sniffed_kind, base_name + sniffed if sniffed_kind else ""

    # 4) 마지막으로 서버가 알려 준 형식
    typed_extension = CONTENT_TYPES.get(content_type, "")
    typed_kind = kind_of_extension(typed_extension, groups)
    if typed_kind:
        return typed_kind, base_name + typed_extension
    return "", ""
