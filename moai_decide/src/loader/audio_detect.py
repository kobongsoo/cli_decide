#----------------------------------------------------------------------
# 음성 파일 형식 판별 — 확장자 · 파일 맨 앞 표지(매직 바이트)로 음성 경로로 보낼지 정한다 (MD-017)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.loader.audio_detect import detect_audio_format
# - 출처 : cli_decide/specs/MD-017-audio-classify/spec.md '지원 형식' 1) · 2) · 3), plan.md 결정 5
#----------------------------------------------------------------------
# 왜 이렇게 판별하나:
#   => 확장자만 믿으면 '.mp3 인데 실제로는 PDF' 같은 파일을 음성 워커로 보내 엉뚱한 디코딩 오류가 난다.
#      그래서 파일 맨 앞 몇 바이트(표지)를 같이 본다.
#   => MP4(ftyp) · ASF(WMA) · Matroska(WebM) 는 같은 표지로 영상도 담는다.
#      표지만으로는 음성인지 영상인지 모르므로 needs_stream_check=True 로 돌려주고,
#      부르는 쪽(app.py)이 워커의 스트림 확인(ffmpeg -i)으로 영상 스트림이 있는지 본다.
#   => .gsm(GSM 06.10 원시)은 머리말이 없어 표지가 없다 → 확장자로만 판별한다.
#   => 프레임 동기(FF Ex)만 보이는 MP3 · AAC 는 표지가 약하다 (다른 이진 파일도 우연히 FF 로 시작할 수 있음).
#      그래서 약한 표지는 확장자가 음성 목록에 있거나 확장자가 없을 때만 믿는다.
#----------------------------------------------------------------------
# 호출 예시
# from src.loader.audio_detect import detect_audio_format, DEFAULT_AUDIO_EXTENSIONS
# detection = detect_audio_format(path="/data/회의.mp3", extensions=DEFAULT_AUDIO_EXTENSIONS)
# => {"is_audio": True, "format": "mp3", "by": "magic", "needs_stream_check": False,
#     "unsupported": False, "extension": ".mp3", "mismatch_note": ""}
#----------------------------------------------------------------------

import os

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 음성 경로로 받는 기본 확장자 10개 (settings.yaml AUDIO.EXTENSIONS 기본값과 같게, spec '지원 형식' 1))
DEFAULT_AUDIO_EXTENSIONS = [".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".amr", ".gsm"]

# 음성 형식인 줄은 알지만 기본 목록에 넣지 않은 확장자 (spec '지원 형식' 3))
#   => AUDIO.EXTENSIONS 에 없으면 UNSUPPORTED_FORMAT 으로 거부하면서 지원 목록을 알려 준다 (FR-014)
#   => .aiff · .aif · .ac3 는 시험상 읽히므로 AUDIO.EXTENSIONS 에 넣기만 하면 받는다
KNOWN_AUDIO_EXTENSIONS = [".vox", ".aiff", ".aif", ".aifc", ".ac3", ".mid", ".midi", ".m4p", ".au", ".snd",
                          ".ra", ".ram", ".wv", ".ape", ".caf", ".dss", ".ds2", ".3ga", ".mka", ".m4b"]

# 확장자는 영상이지만 소리만 들었을 수 있는 것 (spec '지원 형식' 2) — 스트림 확인 대상)
VIDEO_CONTAINER_EXTENSIONS = [".mp4", ".m4v", ".mov", ".3gp", ".3g2", ".webm", ".mkv", ".wmv", ".asf"]

# 영상도 담을 수 있는 음성 형식 → 표지만으로는 모름, 스트림 확인 필요
STREAM_CHECK_FORMATS = ["mp4", "asf", "matroska"]

# ISO-BMFF(ftyp) 중 그림 형식 브랜드 → 음성 · 영상이 아님 (HEIC 사진 등)
IMAGE_FTYP_BRANDS = [b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis", b"crx "]

# 맨 앞에서 읽을 바이트 수 (OggS 머리말 뒤 OpusHead 까지 보려면 40바이트 남짓이 필요 → 넉넉히 64)
HEAD_READ_BYTES = 64

# ASF(WMA · WMV) 머리말 GUID 앞 8바이트
ASF_GUID_HEAD = bytes([0x30, 0x26, 0xB2, 0x75, 0x8E, 0x66, 0xCF, 0x11])

# 문서 형식 표지 → 음성 확장자여도 음성이 아님 (확장자와 내용 불일치)
#   (표지 바이트, 사람이 읽는 이름)
DOCUMENT_MAGICS = [
    (b"%PDF", "PDF"),
    (b"PK\x03\x04", "zip 형식 문서(OOXML · hwpx 등)"),
    (bytes([0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1]), "OLE 문서(doc · xls · hwp 등)"),
    (b"{\\rtf", "RTF"),
    (b"<?xml", "XML"),
    (b"<!DOCTYPE", "HTML"),
    (b"<html", "HTML"),
]


#------------------------------------------------------------------
# 파일 맨 앞 몇 바이트를 읽는다. (못 읽으면 b"")
# -in : path:str = '/data/회의.mp3'
# -option : size:int = 읽을 바이트 수 (default=HEAD_READ_BYTES)
# -out: head:bytes = 맨 앞 바이트
#------------------------------------------------------------------
def read_head(path:str, size:int=HEAD_READ_BYTES) -> bytes:
    try:
        with open(path, "rb") as head_file:
            return head_file.read(size)
    except Exception:
        return b""


#------------------------------------------------------------------
# 확장자 목록을 소문자 · 점 붙은 모양으로 정리한다. (설정에 'MP3' · 'mp3' 로 적어도 같게)
# -in : extensions:list = ['.mp3', 'WAV']
# -out: normalized:list = ['.mp3', '.wav']
#------------------------------------------------------------------
def normalize_extensions(extensions) -> list:
    normalized:list = []
    if not extensions:
        return normalized
    for extension in extensions:
        text = str(extension).strip().lower()
        if not text:
            continue
        if not text.startswith("."):
            text = "." + text
        normalized.append(text)
    return normalized


#------------------------------------------------------------------
# 맨 앞 바이트가 문서 형식 표지인지 본다.
# -in : head:bytes = 맨 앞 바이트
# -out: document_name:str = 'PDF' 등 (문서가 아니면 "")
#------------------------------------------------------------------
def document_magic_name(head:bytes) -> str:
    stripped_head = head.lstrip(b"\xef\xbb\xbf")   # UTF-8 BOM 이 붙은 XML · HTML 도 같게 봄
    for magic_bytes, document_name in DOCUMENT_MAGICS:
        if stripped_head.startswith(magic_bytes):
            return document_name
    return ""


#------------------------------------------------------------------
# 맨 앞 바이트로 음성(또는 음성 · 영상 공용) 형식을 알아본다.
# -in : head:bytes = 맨 앞 바이트 (64바이트 정도)
# -out: audio_format:str = 'mp3' · 'wav' · 'aac' · 'flac' · 'ogg' · 'opus' · 'amr' · 'mp4' · 'asf' · 'matroska' · ''
# -out: is_strong:bool = True 면 다른 형식과 헷갈릴 일이 없는 표지 (ID3 · RIFF/WAVE · fLaC …),
#                        False 면 프레임 동기(FF Ex)처럼 약한 표지
#------------------------------------------------------------------
def magic_audio_format(head:bytes):
    # 너무 짧으면 판별 못 함
    if len(head) < 4:
        return "", False

    #-------------------------------------------------------------------
    # 1) 강한 표지 — 머리말 글자가 분명함
    #-------------------------------------------------------------------
    if head.startswith(b"ID3"):
        return "mp3", True                                  # ID3 태그가 붙은 MP3
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav", True                                  # RIFF WAVE (PCM · μ-law · A-law · ADPCM · gsm_ms)
    if head.startswith(b"fLaC"):
        return "flac", True
    if head.startswith(b"OggS"):
        if b"OpusHead" in head:
            return "opus", True                             # Ogg 안의 Opus
        return "ogg", True                                  # Ogg 안의 Vorbis (등)
    if head.startswith(b"#!AMR"):
        return "amr", True                                  # '#!AMR\n' (AMR-NB) · '#!AMR-WB\n'
    if head.startswith(ASF_GUID_HEAD):
        return "asf", True                                  # WMA · WMV 공용 → 스트림 확인
    if head.startswith(bytes([0x1A, 0x45, 0xDF, 0xA3])):
        return "matroska", True                             # WebM · MKV 공용 → 스트림 확인

    #-------------------------------------------------------------------
    # 2) ISO-BMFF : 4~8바이트가 'ftyp' (m4a · mp4 · 3gp · mov 공용) → 그림 브랜드(HEIC)는 뺌
    #-------------------------------------------------------------------
    if head[4:8] == b"ftyp":
        major_brand = head[8:12]
        if major_brand in IMAGE_FTYP_BRANDS:
            return "", False                                # HEIC · AVIF 사진
        return "mp4", True                                  # 스트림 확인 필요

    #-------------------------------------------------------------------
    # 3) 약한 표지 — 프레임 동기 11비트(FF Ex · FF Fx)
    #    ADTS AAC 는 레이어 비트가 00 이라 두 번째 바이트가 F0 · F1 · F8 · F9 꼴 (1111 x00x)
    #-------------------------------------------------------------------
    first_byte = head[0]
    second_byte = head[1]
    has_frame_sync = first_byte == 0xFF and (second_byte & 0xE0) == 0xE0
    if has_frame_sync:
        is_adts_aac = (second_byte & 0xF6) == 0xF0
        if is_adts_aac:
            return "aac", False
        layer_bits = (second_byte >> 1) & 0x03             # 01=Layer III, 10=Layer II, 11=Layer I, 00=예약
        if layer_bits != 0:
            return "mp3", False
    return "", False


#------------------------------------------------------------------
# 파일 하나가 음성 경로 대상인지 판별한다. (서버에서 바로 — 서브프로세스 없음)
#   판정 순서
#   1) 맨 앞이 문서 표지(PDF · OOXML · OLE …) → 음성 아님. 확장자가 음성이면 '확장자와 내용 형식 불일치' 메모
#   2) 강한 음성 표지 → 음성 (MP4 · ASF · Matroska 는 needs_stream_check)
#   3) 약한 표지(프레임 동기) → 확장자가 음성 목록에 있거나 확장자가 없을 때만 음성
#   4) 표지 없음 → 확장자가 목록에 있으면 음성(확장자로만 — .gsm 등)
#   5) 목록 밖이지만 음성 형식으로 알려진 확장자(.vox 등) → unsupported (거부 + 지원 목록 안내)
# -in : path:str = '/data/회의.mp3' (로컬 파일)
# -option : extensions:list = 음성 경로로 받는 확장자 (default=DEFAULT_AUDIO_EXTENSIONS)
# -out: detection:dict = {
#         "is_audio": bool,              # 음성 경로 후보인지
#         "format": str,                 # 'mp3' · 'wav' · 'mp4' · 'gsm' …
#         "by": 'magic' | 'extension' | '',
#         "needs_stream_check": bool,    # 영상도 담는 형식 → 워커 스트림 확인 필요
#         "unsupported": bool,           # 목록 밖 음성 확장자 (.vox 등)
#         "extension": str,              # 소문자 확장자 '.mp3'
#         "mismatch_note": str,          # 확장자와 내용이 다를 때 근거에 붙일 문장 (아니면 "")
#         "document_name": str,          # 내용이 문서면 그 이름 'PDF' 등 (아니면 "")
#       }
#------------------------------------------------------------------
def detect_audio_format(path:str, extensions=None) -> dict:
    assert path, f'path is empty'

    # 0) 기본값 · 확장자 정리
    allowed_extensions = normalize_extensions(extensions)
    if not allowed_extensions:
        allowed_extensions = list(DEFAULT_AUDIO_EXTENSIONS)
    extension = os.path.splitext(path)[1].lower()
    is_listed_extension = extension in allowed_extensions          # 음성 목록에 있는 확장자인지
    is_known_unlisted = (extension in KNOWN_AUDIO_EXTENSIONS) and not is_listed_extension   # .vox 같은 목록 밖 음성

    detection:dict = {
        "is_audio": False,
        "format": "",
        "by": "",
        "needs_stream_check": False,
        "unsupported": False,
        "extension": extension,
        "mismatch_note": "",
        "document_name": "",
    }

    head = read_head(path)

    #-------------------------------------------------------------------
    # 1) 문서 표지 → 음성 아님 (확장자가 음성이면 불일치 메모 — MD-011 과 같은 문구)
    #-------------------------------------------------------------------
    document_name = document_magic_name(head)
    if document_name:
        detection["document_name"] = document_name
        if is_listed_extension or is_known_unlisted:
            detection["mismatch_note"] = f"확장자와 내용 형식 불일치 (확장자 {extension} · 내용 {document_name}) — 문서로 판정함"
        return detection

    #-------------------------------------------------------------------
    # 2) 강한 · 약한 음성 표지
    #-------------------------------------------------------------------
    audio_format, is_strong = magic_audio_format(head)
    has_no_extension = extension == ""
    if audio_format:
        trust_magic = is_strong or is_listed_extension or has_no_extension
        if trust_magic:
            detection["is_audio"] = True
            detection["format"] = audio_format
            detection["by"] = "magic"
            detection["needs_stream_check"] = audio_format in STREAM_CHECK_FORMATS
            # 표지는 음성인데 확장자가 엉뚱한 경우 (예: 녹음.txt) → 근거에 불일치 메모
            #   => 영상 확장자(.mp4 등)는 음성 · 영상 공용이라 불일치가 아님
            is_expected_extension = is_listed_extension or has_no_extension or extension in VIDEO_CONTAINER_EXTENSIONS
            if not is_expected_extension and not is_known_unlisted:
                detection["mismatch_note"] = f"확장자와 내용 형식 불일치 (확장자 {extension} · 내용 {audio_format} 음성) — 음성으로 판정함"
            # 표지는 음성인데 확장자가 목록 밖 음성(.vox 등)이면 거부
            if is_known_unlisted:
                detection["is_audio"] = False
                detection["unsupported"] = True
            return detection

    #-------------------------------------------------------------------
    # 3) 표지 없음 → 확장자로만 (.gsm 은 원래 머리말이 없음)
    #-------------------------------------------------------------------
    if is_listed_extension:
        detection["is_audio"] = True
        detection["format"] = extension.lstrip(".")
        detection["by"] = "extension"
        return detection

    #-------------------------------------------------------------------
    # 4) 목록 밖 음성 확장자 (.vox 등) → 거부 대상
    #-------------------------------------------------------------------
    if is_known_unlisted:
        detection["unsupported"] = True
    return detection


#------------------------------------------------------------------
# URL 경로의 확장자가 음성 목록에 있는지 본다. (URL 은 내려받기 전이라 확장자로만)
# -in : url_path:str = '/files/회의.mp3' (urllib.parse.urlparse(url).path)
# -option : extensions:list = 음성 경로로 받는 확장자
# -out: is_audio_url:bool = True 면 음성 파일 직링크로 봄
#------------------------------------------------------------------
def is_audio_url_path(url_path:str, extensions=None) -> bool:
    allowed_extensions = normalize_extensions(extensions)
    if not allowed_extensions:
        allowed_extensions = list(DEFAULT_AUDIO_EXTENSIONS)
    extension = os.path.splitext(url_path or "")[1].lower()
    return extension in allowed_extensions


#------------------------------------------------------------------
# 목록 밖 음성 형식을 거부할 때 쓸 안내 문장을 만든다. (FR-014)
# -in : extension:str = '.vox'
# -option : extensions:list = 지원 확장자 목록
# -out: message:str = '지원하지 않는 음성 형식입니다 (.vox). 지원 형식: .mp3 .wav …'
#------------------------------------------------------------------
def unsupported_audio_message(extension:str, extensions=None) -> str:
    allowed_extensions = normalize_extensions(extensions)
    if not allowed_extensions:
        allowed_extensions = list(DEFAULT_AUDIO_EXTENSIONS)
    supported_text = " ".join(allowed_extensions)
    message = f"지원하지 않는 음성 형식입니다 ({extension}). 지원 형식: {supported_text}"
    if extension == ".vox":
        message += " — .vox 는 머리말이 없는 원시 데이터라 표본율을 알 수 없어 받지 않습니다. WAV 로 바꿔 보내 주세요."
    return message
