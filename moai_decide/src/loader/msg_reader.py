#######################################################################################################
# Outlook .msg 읽기 (olefile 기반 자체 구현)
# - 설치 : pip install olefile   (BSD) · 선택 pip install compressed-rtf (MIT, 글 · HTML 본문이 없고 RTF 본문만 있을 때)
# - [bong][2026-12-16] MD-011 : extract-msg(GPL)를 서버에서 빼기 위해 새로 만듦.
#   => Microsoft 공개 사양 [MS-OXMSG] · [MS-OXPROPS] 만 보고 썼다. (extract-msg 소스는 참고하지 않음)
#
# .msg 파일 구조 (OLE 복합 문서 = 폴더(storage) · 파일(stream) 나무)
#   __substg1.0_<태그4자리><형식4자리>   : 속성 값 하나 (예: __substg1.0_0037001F = 제목, UTF-16LE)
#       형식 001F = UTF-16LE 글 · 001E = 8비트 글(코드페이지) · 0102 = 바이너리 · 000D = 객체(하위 storage)
#   __properties_version1.0              : 고정 길이 속성(숫자 · 날짜) 표 — 첨부 방식(0x3705) · 보낸 시각(0x0039) 등
#   __recip_version1.0_#XXXXXXXX         : 받는 사람 (이 모듈은 메시지의 표시용 받는 사람 0x0E04 · 0x0E03 만 씀)
#   __attach_version1.0_#XXXXXXXX        : 첨부 하나
#       0x3707 긴 파일 이름 · 0x3704 짧은 이름 · 0x3001 표시 이름 · 0x3701 데이터(바이너리)
#       0x3701 이 storage(형식 000D)이면 첨부 메일(.msg 안 .msg) → 같은 구조를 다시 읽음
#       0x3712 Content-ID (본문 HTML 의 cid: 참조 — 인라인 그림 거르기용)
#
# 쓰는 곳 : src/loader/container_loader.py (ContainerExpander._expand_msg · count_top_level_items)
#   => 예전 extract-msg 객체와 같은 이름의 속성(subject · sender · to · date · body · htmlBody · attachments,
#      첨부의 longFilename · data · contentId)을 주므로 컨테이너 쪽 코드는 거의 그대로다.
#
# 안전 장치
#   - 손상 · 잘린 파일 : olefile 이 예외를 냄 → 부르는 쪽에서 '열 수 없음' 으로 처리 (서버 오류 아님)
#   - 첨부 메일 깊이 : max_depth 를 넘는 첨부 메일은 안을 읽지 않음 (부르는 쪽이 깊이 상한도 따로 검사)
#   - 크기 : 스트림 하나를 읽기 전에 크기를 보고 max_stream_bytes 보다 크면 읽지 않음 (data=None, too_large=True)
#######################################################################################################
import datetime
import re
import struct
from typing import Optional

try:
    import olefile   # pip install olefile   (BSD)
except Exception:
    olefile = None
try:
    from compressed_rtf import decompress as rtf_decompress   # pip install compressed-rtf   (MIT, 선택)
except Exception:
    rtf_decompress = None


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
SUBSTG_PREFIX = "__substg1.0_"
PROPERTIES_STREAM = "__properties_version1.0"
ATTACH_PREFIX = "__attach_version1.0_#"

# 속성 형식 (PropertyType)
TYPE_UNICODE = "001F"   # UTF-16LE 글
TYPE_STRING8 = "001E"   # 8비트 글 (메시지 코드페이지)
TYPE_BINARY = "0102"    # 바이너리
TYPE_OBJECT = "000D"    # 객체 (첨부 메일 storage)

# 속성 태그 (PropertyId, 16진 4자리)
TAG_SUBJECT = "0037"
TAG_SENDER_NAME = "0C1A"
TAG_SENDER_EMAIL = "0C1F"
TAG_SENDER_SMTP = "5D01"
TAG_DISPLAY_TO = "0E04"
TAG_DISPLAY_CC = "0E03"
TAG_BODY = "1000"
TAG_HTML = "1013"
TAG_RTF_COMPRESSED = "1009"
TAG_ATTACH_DATA = "3701"
TAG_ATTACH_SHORT_NAME = "3704"
TAG_ATTACH_LONG_NAME = "3707"
TAG_ATTACH_DISPLAY_NAME = "3001"
TAG_ATTACH_CONTENT_ID = "3712"

# 고정 길이 속성 (__properties_version1.0 안, 숫자 태그)
PROP_ID_CLIENT_SUBMIT_TIME = 0x0039   # 보낸 시각 (PT_SYSTIME)
PROP_ID_MESSAGE_DELIVERY_TIME = 0x0E06   # 받은 시각 (PT_SYSTIME)
PROP_ID_ATTACH_METHOD = 0x3705        # 첨부 방식 (PT_LONG) : 1=일반 파일 · 5=첨부 메일 · 6=OLE 개체
PROP_ID_MESSAGE_CODEPAGE = 0x3FFD     # 8비트 글 코드페이지 (PT_LONG)
PROP_ID_INTERNET_CPID = 0x3FDE        # 인터넷 코드페이지 (PT_LONG, HTML 본문 해석용)
PROP_TYPE_LONG = 0x0003
PROP_TYPE_SYSTIME = 0x0040

ATTACH_METHOD_EMBEDDED_MESSAGE = 5

# __properties_version1.0 머리 크기 : 최상위 메시지 32 · 첨부 메일 24 · 첨부 · 받는 사람 8 ([MS-OXMSG] 2.4)
HEADER_SIZE_TOP_MESSAGE = 32
HEADER_SIZE_EMBEDDED_MESSAGE = 24
HEADER_SIZE_ATTACHMENT = 8

DEFAULT_CODEPAGE = "cp949"   # 코드페이지 속성이 없을 때 8비트 글 해석 (한국어 Outlook 기본)
CODEPAGE_TO_PYTHON = {949: "cp949", 65001: "utf-8", 1252: "cp1252", 932: "cp932", 936: "gbk", 950: "big5",
                      51949: "euc-kr", 20127: "ascii", 28591: "latin-1", 1200: "utf-16-le"}


#######################################################################################################
# 첨부 · 메시지 객체
#######################################################################################################
class MsgAttachment:
    #------------------------------------------------------------------
    # 첨부 하나 (extract-msg 첨부와 같은 이름의 속성)
    #   longFilename · shortFilename · displayName:str
    #   data : bytes (일반 첨부) | MsgMessage (첨부 메일) | None (데이터 없음 · 너무 큼)
    #   contentId:str, too_large:bool
    #------------------------------------------------------------------
    def __init__(self):
        self.longFilename:str = ""
        self.shortFilename:str = ""
        self.displayName:str = ""
        self.data = None
        self.contentId:str = ""
        self.too_large:bool = False
        self.attach_method:int = 0


class MsgMessage:
    #------------------------------------------------------------------
    # 메시지 하나 (.msg 파일 또는 .msg 안 첨부 메일)
    #   subject · sender · to · cc · date · body:str, htmlBody:bytes, attachments:list[MsgAttachment]
    #   depth_limited:bool = 깊이 상한 때문에 첨부를 읽지 않았는지
    #------------------------------------------------------------------
    def __init__(self):
        self.subject:str = ""
        self.sender:str = ""
        self.to:str = ""
        self.cc:str = ""
        self.date:str = ""
        self.body:str = ""
        self.htmlBody:bytes = b""
        self.attachments:list = []
        self.depth_limited:bool = False
        self._ole = None

    #------------------------------------------------------------------
    # 열린 OLE 파일을 닫는다. (최상위 메시지만 파일을 가짐)
    #------------------------------------------------------------------
    def close(self):
        if self._ole is not None:
            try:
                self._ole.close()
            except Exception:
                pass
            self._ole = None


#######################################################################################################
# 공개 함수
#######################################################################################################

#------------------------------------------------------------------
# .msg 파일을 읽는다.
# -in : path:str = '/tmp/a.msg'
# -option : max_depth:int = 첨부 메일을 몇 단계까지 읽을지 (0 이면 첨부 메일 안을 읽지 않음) (default=2)
# -option : max_stream_bytes:int = 스트림 하나 최대 바이트 (넘으면 읽지 않음) (default=500MB)
# -out: message:MsgMessage  — 다 쓰면 message.close()
#   => OLE 파일이 아니거나 손상이면 예외 (ValueError · OSError 등) — 부르는 쪽에서 잡음
#------------------------------------------------------------------
def open_msg(path:str, max_depth:int=2, max_stream_bytes:int=500 * 1024 * 1024) -> MsgMessage:
    assert path, "path 가 비었습니다."
    if olefile is None:
        raise RuntimeError("msg 처리 패키지(olefile)가 설치되지 않았습니다.")
    if not olefile.isOleFile(path):
        raise ValueError("OLE 복합 문서가 아닙니다 (.msg 아님).")

    ole = olefile.OleFileIO(path)
    # 잘린 파일은 olefile 이 빈 나무로 열기도 함 → .msg 라면 맨 위에 있어야 할 속성 스트림이 없으면 손상으로 봄
    if not _looks_like_msg(ole):
        ole.close()
        raise ValueError(".msg 구조가 없습니다 (손상 · 잘린 파일이거나 다른 OLE 문서).")
    try:
        reader = _MsgTreeReader(ole=ole, max_stream_bytes=max_stream_bytes)
        message = reader.read_message(base=[], header_size=HEADER_SIZE_TOP_MESSAGE, depth_left=max_depth)
    except Exception:
        ole.close()
        raise
    message._ole = ole
    return message


#------------------------------------------------------------------
# .msg 의 첨부 개수만 센다. (동기 요청 항목 수 미리 세기용 — 첨부 메일 안은 세지 않음)
# -in : path:str
# -out: count:int = 첨부 개수 (열 수 없으면 예외)
#------------------------------------------------------------------
def count_msg_attachments(path:str) -> int:
    assert path, "path 가 비었습니다."
    if olefile is None:
        raise RuntimeError("msg 처리 패키지(olefile)가 설치되지 않았습니다.")
    ole = olefile.OleFileIO(path)
    try:
        if not _looks_like_msg(ole):
            raise ValueError(".msg 구조가 없습니다 (손상 · 잘린 파일이거나 다른 OLE 문서).")
        return len(_child_storages(ole=ole, base=[], prefix=ATTACH_PREFIX))
    finally:
        ole.close()


#------------------------------------------------------------------
# 맨 위에 .msg 속성 스트림(__properties_version1.0 또는 __substg1.0_…)이 있는지
# -in : ole:olefile.OleFileIO
# -out: is_msg:bool
#------------------------------------------------------------------
def _looks_like_msg(ole) -> bool:
    for entry_path in ole.listdir(streams=True, storages=False):
        if len(entry_path) != 1:
            continue
        name = entry_path[0].lower()
        if name == PROPERTIES_STREAM or name.startswith(SUBSTG_PREFIX.lower()):
            return True
    return False


#######################################################################################################
# 내부 : OLE 나무 읽기
#######################################################################################################
class _MsgTreeReader:
    #------------------------------------------------------------------
    # -in : ole:olefile.OleFileIO, max_stream_bytes:int
    #------------------------------------------------------------------
    def __init__(self, ole, max_stream_bytes:int):
        self.ole = ole
        self.max_stream_bytes = max_stream_bytes

    #------------------------------------------------------------------
    # 메시지 하나를 읽는다. (최상위 · 첨부 메일 공통)
    # -in : base:list[str] = 메시지 storage 경로 ([] 이면 최상위), header_size:int, depth_left:int
    # -out: message:MsgMessage
    #------------------------------------------------------------------
    def read_message(self, base:list, header_size:int, depth_left:int) -> MsgMessage:
        message = MsgMessage()
        fixed_props = self._read_fixed_properties(base=base, header_size=header_size)
        codepage = _python_codepage(fixed_props.get(PROP_ID_MESSAGE_CODEPAGE))
        html_codepage = _python_codepage(fixed_props.get(PROP_ID_INTERNET_CPID)) or codepage

        # 1) 머리글
        message.subject = self._read_text(base=base, tag=TAG_SUBJECT, codepage=codepage)
        sender_name = self._read_text(base=base, tag=TAG_SENDER_NAME, codepage=codepage)
        sender_email = (self._read_text(base=base, tag=TAG_SENDER_SMTP, codepage=codepage)
                        or self._read_text(base=base, tag=TAG_SENDER_EMAIL, codepage=codepage))
        if sender_name and sender_email and sender_email != sender_name:
            message.sender = f"{sender_name} <{sender_email}>"
        else:
            message.sender = sender_name or sender_email
        message.to = self._read_text(base=base, tag=TAG_DISPLAY_TO, codepage=codepage)
        message.cc = self._read_text(base=base, tag=TAG_DISPLAY_CC, codepage=codepage)
        filetime = fixed_props.get(PROP_ID_CLIENT_SUBMIT_TIME) or fixed_props.get(PROP_ID_MESSAGE_DELIVERY_TIME)
        message.date = _filetime_to_text(filetime)

        # 2) 본문 : 글 → HTML → (둘 다 없으면) 압축 RTF 를 글로
        message.body = self._read_text(base=base, tag=TAG_BODY, codepage=codepage)
        html_bytes = self._read_binary(base=base, tag=TAG_HTML)
        if html_bytes is None:
            html_text = self._read_text(base=base, tag=TAG_HTML, codepage=codepage)
            html_bytes = html_text.encode("utf-8") if html_text else b""
        elif html_codepage and html_codepage not in ("utf-8",):
            html_bytes = _recode_to_utf8(data=html_bytes, codepage=html_codepage)
        message.htmlBody = html_bytes or b""
        if not message.body.strip() and not message.htmlBody:
            message.body = self._read_rtf_body_text(base=base, codepage=codepage)

        # 3) 첨부
        for attach_name in _child_storages(ole=self.ole, base=base, prefix=ATTACH_PREFIX):
            attachment = self._read_attachment(base=base + [attach_name], codepage=codepage, depth_left=depth_left)
            if attachment is None:
                continue
            if attachment.attach_method == ATTACH_METHOD_EMBEDDED_MESSAGE and attachment.data is None:
                message.depth_limited = True
            message.attachments.append(attachment)
        return message

    #------------------------------------------------------------------
    # 첨부 하나를 읽는다.
    # -in : base:list[str] = 첨부 storage 경로, codepage:str, depth_left:int
    # -out: attachment:MsgAttachment
    #------------------------------------------------------------------
    def _read_attachment(self, base:list, codepage:str, depth_left:int) -> MsgAttachment:
        attachment = MsgAttachment()
        fixed_props = self._read_fixed_properties(base=base, header_size=HEADER_SIZE_ATTACHMENT)
        attachment.attach_method = int(fixed_props.get(PROP_ID_ATTACH_METHOD) or 0)
        attachment.longFilename = self._read_text(base=base, tag=TAG_ATTACH_LONG_NAME, codepage=codepage)
        attachment.shortFilename = self._read_text(base=base, tag=TAG_ATTACH_SHORT_NAME, codepage=codepage)
        attachment.displayName = self._read_text(base=base, tag=TAG_ATTACH_DISPLAY_NAME, codepage=codepage)
        attachment.contentId = self._read_text(base=base, tag=TAG_ATTACH_CONTENT_ID, codepage=codepage).strip("<>")

        # 1) 첨부 메일 : 0x3701 이 storage (형식 000D)
        embedded_path = base + [SUBSTG_PREFIX + TAG_ATTACH_DATA + TYPE_OBJECT]
        if self.ole.exists("/".join(embedded_path)) and self.ole.get_type("/".join(embedded_path)) == olefile.STGTY_STORAGE:
            attachment.attach_method = ATTACH_METHOD_EMBEDDED_MESSAGE
            if depth_left <= 0:
                attachment.data = None   # 깊이 상한 — 안을 읽지 않음 (부르는 쪽이 depth_limit 로 표시)
                return attachment
            attachment.data = self.read_message(base=embedded_path, header_size=HEADER_SIZE_EMBEDDED_MESSAGE,
                                                depth_left=depth_left - 1)
            if not attachment.longFilename:
                attachment.longFilename = (attachment.data.subject or "첨부메일") + ".msg"
            return attachment

        # 2) 일반 첨부 : 0x3701 바이너리
        data_path = "/".join(base + [SUBSTG_PREFIX + TAG_ATTACH_DATA + TYPE_BINARY])
        if self.ole.exists(data_path) and self.ole.get_type(data_path) == olefile.STGTY_STREAM:   # 손상 파일은 storage 일 수도 있음
            if self.ole.get_size(data_path) > self.max_stream_bytes:
                attachment.too_large = True
                attachment.data = None
            else:
                attachment.data = self.ole.openstream(data_path).read()
        return attachment

    #------------------------------------------------------------------
    # 글 속성 하나를 읽는다. (UTF-16LE 먼저, 없으면 8비트)
    # -in : base:list[str], tag:str = '0037', codepage:str
    # -out: text:str = 없으면 ""
    #------------------------------------------------------------------
    def _read_text(self, base:list, tag:str, codepage:str) -> str:
        unicode_bytes = self._read_stream(base=base, name=SUBSTG_PREFIX + tag + TYPE_UNICODE)
        if unicode_bytes is not None:
            return unicode_bytes.decode("utf-16-le", errors="replace").rstrip("\x00")
        string8_bytes = self._read_stream(base=base, name=SUBSTG_PREFIX + tag + TYPE_STRING8)
        if string8_bytes is not None:
            return _decode_8bit(data=string8_bytes, codepage=codepage).rstrip("\x00")
        return ""

    #------------------------------------------------------------------
    # 바이너리 속성 하나를 읽는다.
    # -out: data:bytes | None (없음)
    #------------------------------------------------------------------
    def _read_binary(self, base:list, tag:str) -> Optional[bytes]:
        return self._read_stream(base=base, name=SUBSTG_PREFIX + tag + TYPE_BINARY)

    #------------------------------------------------------------------
    # 스트림 하나를 읽는다. (없거나 너무 크면 None)
    #------------------------------------------------------------------
    def _read_stream(self, base:list, name:str) -> Optional[bytes]:
        stream_path = "/".join(base + [name])
        if not self.ole.exists(stream_path):
            return None
        if self.ole.get_type(stream_path) != olefile.STGTY_STREAM:
            return None
        if self.ole.get_size(stream_path) > self.max_stream_bytes:
            return None
        return self.ole.openstream(stream_path).read()

    #------------------------------------------------------------------
    # 압축 RTF 본문(0x1009)을 풀어 글만 뽑는다. (compressed-rtf 가 없으면 "")
    #------------------------------------------------------------------
    def _read_rtf_body_text(self, base:list, codepage:str) -> str:
        if rtf_decompress is None:
            return ""
        compressed = self._read_binary(base=base, tag=TAG_RTF_COMPRESSED)
        if not compressed:
            return ""
        try:
            rtf_bytes = rtf_decompress(compressed)
        except Exception as e:
            print(f"[error]_read_rtf_body_text=>{e}")
            return ""
        return rtf_to_text(rtf_bytes=rtf_bytes, codepage=codepage)

    #------------------------------------------------------------------
    # __properties_version1.0 의 고정 길이 속성을 읽는다. ([MS-OXMSG] 2.4.2)
    #   한 줄 16바이트 = 태그(4: 형식 하위 2 · id 상위 2) + 플래그(4) + 값(8)
    # -in : base:list[str], header_size:int = 32 | 24 | 8
    # -out: props:dict = {속성 id(int): 값} — 지금은 PT_LONG(int) · PT_SYSTIME(FILETIME int) 만
    #------------------------------------------------------------------
    def _read_fixed_properties(self, base:list, header_size:int) -> dict:
        props:dict = {}
        data = self._read_stream(base=base, name=PROPERTIES_STREAM)
        if not data or len(data) <= header_size:
            return props
        offset = header_size
        while offset + 16 <= len(data):
            property_type, property_id, _flags = struct.unpack_from("<HHI", data, offset)
            value_bytes = data[offset + 8: offset + 16]
            if property_type == PROP_TYPE_LONG:
                props[property_id] = struct.unpack("<i", value_bytes[:4])[0]
            elif property_type == PROP_TYPE_SYSTIME:
                props[property_id] = struct.unpack("<Q", value_bytes)[0]
            offset += 16
        return props


#######################################################################################################
# 도움 함수
#######################################################################################################

#------------------------------------------------------------------
# storage 바로 아래에서 이름이 prefix 로 시작하는 하위 storage 이름들 (번호순)
# -in : ole, base:list[str], prefix:str = '__attach_version1.0_#'
# -out: names:list[str]
#------------------------------------------------------------------
def _child_storages(ole, base:list, prefix:str) -> list:
    names:set = set()
    depth = len(base)
    for entry_path in ole.listdir(streams=False, storages=True):
        if len(entry_path) != depth + 1:
            continue
        if [part.lower() for part in entry_path[:depth]] != [part.lower() for part in base]:
            continue
        if entry_path[depth].lower().startswith(prefix.lower()):
            names.add(entry_path[depth])
    return sorted(names)


#------------------------------------------------------------------
# Windows 코드페이지 번호 → 파이썬 이름 (모르면 "")
#------------------------------------------------------------------
def _python_codepage(codepage_number) -> str:
    if not codepage_number:
        return ""
    if codepage_number in CODEPAGE_TO_PYTHON:
        return CODEPAGE_TO_PYTHON[codepage_number]
    return f"cp{codepage_number}"


#------------------------------------------------------------------
# 8비트 글을 푼다. (코드페이지 → utf-8 → cp949 순서로 시도)
#------------------------------------------------------------------
def _decode_8bit(data:bytes, codepage:str) -> str:
    candidates = []
    if codepage:
        candidates.append(codepage)
    candidates.extend(["utf-8", DEFAULT_CODEPAGE])
    for candidate in candidates:
        try:
            return data.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode(DEFAULT_CODEPAGE, errors="replace")


#------------------------------------------------------------------
# HTML 바이트를 utf-8 로 바꾼다. (컨테이너 쪽이 htmlBody 를 utf-8 로 읽으므로)
#------------------------------------------------------------------
def _recode_to_utf8(data:bytes, codepage:str) -> bytes:
    try:
        data.decode("utf-8")
        return data   # 이미 utf-8 로 읽히면 그대로
    except UnicodeDecodeError:
        pass
    return _decode_8bit(data=data, codepage=codepage).encode("utf-8")


#------------------------------------------------------------------
# FILETIME(1601-01-01 부터 100ns 단위) → '2026-12-16 09:30:00' (UTC)
#------------------------------------------------------------------
def _filetime_to_text(filetime) -> str:
    if not filetime:
        return ""
    try:
        moment = datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=filetime // 10)
    except (OverflowError, ValueError):
        return ""
    return moment.strftime("%Y-%m-%d %H:%M:%S") + " UTC"


#------------------------------------------------------------------
# RTF 를 글로 바꾼다. (간단판 : 제어 단어 · 숨은 그룹 제거, \'hh · \uN 글자 복원)
# -in : rtf_bytes:bytes, codepage:str
# -out: text:str
#------------------------------------------------------------------
def rtf_to_text(rtf_bytes:bytes, codepage:str="") -> str:
    rtf_text = rtf_bytes.decode("latin-1", errors="replace")
    encoding = codepage or DEFAULT_CODEPAGE
    output:list = []
    pending_bytes = bytearray()   # \'hh 로 나온 바이트 (2바이트 한글은 둘을 모아서 풂)
    group_depth = 0
    skip_until_depth = -1         # 건너뛰는 그룹의 깊이 ({\* ...} · fonttbl · colortbl 등, -1 = 안 건너뜀)
    unicode_skip = 0
    index = 0
    length = len(rtf_text)

    def flush_pending():
        if pending_bytes:
            output.append(bytes(pending_bytes).decode(encoding, errors="replace"))
            pending_bytes.clear()

    while index < length:
        char = rtf_text[index]
        if char == "{":
            group_depth += 1
            index += 1
            continue
        if char == "}":
            if group_depth == skip_until_depth:
                skip_until_depth = -1
            group_depth -= 1
            index += 1
            continue
        if skip_until_depth != -1:
            index += 2 if char == "\\" else 1   # 건너뛰는 중에도 \{ \} 는 괄호로 세지 않음
            continue
        if char == "\\":
            next_char = rtf_text[index + 1] if index + 1 < length else ""
            # 1) \'hh : 바이트 하나
            if next_char == "'" and unicode_skip > 0:   # \uN 의 대체 글자가 \'hh 인 경우
                unicode_skip -= 1
                index += 4
                continue
            if next_char == "'":
                hex_text = rtf_text[index + 2: index + 4]
                try:
                    pending_bytes.append(int(hex_text, 16))
                except ValueError:
                    pass
                index += 4
                continue
            flush_pending()
            # 2) \* : 숨은 그룹 → 그룹 끝까지 건너뜀
            if next_char == "*":
                skip_until_depth = group_depth
                index += 2
                continue
            # 3) 이스케이프 글자 \\ \{ \}
            if next_char in "\\{}":
                output.append(next_char)
                index += 2
                continue
            # 4) 제어 단어 \word-123 + 공백 하나
            word_match = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?", rtf_text[index:])
            if word_match is None:
                index += 2
                continue
            word = word_match.group(1)
            number = word_match.group(2)
            index += len(word_match.group(0))
            if word in ("fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer"):
                skip_until_depth = group_depth
            elif word in ("par", "line", "row"):
                output.append("\n")
            elif word == "tab" or word == "cell":
                output.append("\t")
            elif word == "u" and number is not None:
                code_point = int(number)
                if code_point < 0:
                    code_point += 65536
                output.append(chr(code_point))
                unicode_skip = 1   # \uN 뒤의 대체 글자 하나 건너뜀
            continue
        if char in "\r\n":
            index += 1
            continue
        if unicode_skip > 0:
            unicode_skip -= 1
            index += 1
            continue
        flush_pending()
        output.append(char)
        index += 1
    flush_pending()
    return "".join(output).strip()
