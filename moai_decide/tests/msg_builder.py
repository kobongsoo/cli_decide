#######################################################################################################
# 시험용 Outlook .msg 만들기 (OLE 복합 문서 쓰기 — 표준 라이브러리만)
# - [bong][2026-12-16] MD-011 : extract-msg 를 빼면서 실제 .msg 파일로 시험하려고 만듦.
#   => 공개 사양 [MS-CFB](복합 문서 파일 형식) · [MS-OXMSG](.msg 안 구조)만 보고 썼다. GPL 도구는 쓰지 않음.
#
# 쓰는 법
#   message = {"subject": "제목", "sender_name": "김", "sender_email": "kim@example.com", "to": "이",
#              "body": "본문", "html": b"<p>..</p>", "rtf": b"{\\rtf1 ...}",
#              "attachments": [{"name": "a.txt", "data": b"..", "content_id": "logo1"},
#                              {"name": "안쪽.msg", "message": {...같은 모양...}}]}
#   write_msg(path, message)            # 파일로
#   data = build_msg_bytes(message)     # 바이트로 (잘린 파일 시험용)
#
# CFB 쓰기 방식 (v3, 섹터 512바이트)
#   - 4096 바이트보다 작은 스트림은 mini stream(64바이트 단위)에, 큰 것은 일반 섹터에 둔다.
#   - 형제 디렉터리 항목은 이름 순서(길이 → 대문자 비교)로 정렬해 균형 이진 나무로 잇는다. (색은 모두 검정)
#######################################################################################################
import struct

try:
    from compressed_rtf import compress as rtf_compress   # (선택) RTF 본문 시험용 — MIT
except Exception:
    rtf_compress = None


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
SECTOR_SIZE = 512
MINI_SECTOR_SIZE = 64
MINI_STREAM_CUTOFF = 4096
FREESECT = 0xFFFFFFFF
ENDOFCHAIN = 0xFFFFFFFE
FATSECT = 0xFFFFFFFD
NOSTREAM = 0xFFFFFFFF
TYPE_STORAGE = 1
TYPE_STREAM = 2
TYPE_ROOT = 5


#######################################################################################################
# .msg 나무 만들기
#######################################################################################################

#------------------------------------------------------------------
# 메시지 dict → 디렉터리 나무 (storage = dict, stream = bytes)
# -in : message:dict, is_top:bool
# -out: tree:dict = {이름: bytes | dict}
#------------------------------------------------------------------
def _message_tree(message:dict, is_top:bool) -> dict:
    tree:dict = {}

    def put_text(tag:str, text:str):
        if text:
            tree[f"__substg1.0_{tag}001F"] = text.encode("utf-16-le")

    put_text("0037", message.get("subject", ""))
    put_text("0C1A", message.get("sender_name", ""))
    put_text("5D01", message.get("sender_email", ""))
    put_text("0E04", message.get("to", ""))
    put_text("0E03", message.get("cc", ""))
    put_text("1000", message.get("body", ""))
    if message.get("body_8bit"):   # 8비트 본문 (코드페이지 cp949) 시험용
        tree["__substg1.0_1000001E"] = message["body_8bit"].encode("cp949")
    if message.get("html"):
        tree["__substg1.0_10130102"] = message["html"]
    if message.get("rtf") and rtf_compress is not None:
        tree["__substg1.0_10090102"] = rtf_compress(message["rtf"])

    attachments = message.get("attachments", [])
    # __properties_version1.0 : 최상위 머리 32 · 첨부 메일 24 바이트 + 고정 길이 속성
    header = struct.pack("<8sIIII", b"\x00" * 8, 0, len(attachments), 0, len(attachments))
    if is_top:
        header += b"\x00" * 8
    fixed = b""
    if message.get("codepage"):
        fixed += struct.pack("<HHIi4x", 0x0003, 0x3FFD, 0, message["codepage"])
    if message.get("filetime"):
        fixed += struct.pack("<HHIQ", 0x0040, 0x0039, 0, message["filetime"])
    tree["__properties_version1.0"] = header + fixed
    tree["__nameid_version1.0"] = {} if is_top else None
    if tree["__nameid_version1.0"] is None:
        del tree["__nameid_version1.0"]

    for index, attachment in enumerate(attachments):
        attach_tree:dict = {}
        name = attachment.get("name", "")
        if name:
            attach_tree["__substg1.0_3707001F"] = name.encode("utf-16-le")
            attach_tree["__substg1.0_3001001F"] = name.encode("utf-16-le")
        if attachment.get("content_id"):
            attach_tree["__substg1.0_3712001F"] = attachment["content_id"].encode("utf-16-le")
        method = 1
        if "message" in attachment:
            method = 5
            attach_tree["__substg1.0_3701000D"] = _message_tree(attachment["message"], is_top=False)
        else:
            attach_tree["__substg1.0_37010102"] = attachment.get("data", b"")
        attach_tree["__properties_version1.0"] = b"\x00" * 8 + struct.pack("<HHIi4x", 0x0003, 0x3705, 0, method)
        tree[f"__attach_version1.0_#{index:08X}"] = attach_tree
    return tree


#------------------------------------------------------------------
# 메시지 dict → .msg 바이트
#------------------------------------------------------------------
def build_msg_bytes(message:dict) -> bytes:
    return build_cfb_bytes(_message_tree(message, is_top=True))


#------------------------------------------------------------------
# 메시지 dict → .msg 파일
#------------------------------------------------------------------
def write_msg(path:str, message:dict) -> str:
    assert path, "path 가 비었습니다."
    with open(path, "wb") as msg_file:
        msg_file.write(build_msg_bytes(message))
    return path


#######################################################################################################
# CFB 쓰기
#######################################################################################################

#------------------------------------------------------------------
# 형제 정렬 순서 : 이름 길이 먼저, 같으면 대문자로 비교 ([MS-CFB] 2.6.4)
#------------------------------------------------------------------
def _sibling_key(name:str):
    return (len(name), name.upper())


#------------------------------------------------------------------
# 디렉터리 나무 → CFB 바이트
# -in : tree:dict = {이름: bytes(스트림) | dict(storage)}
# -out: data:bytes
#------------------------------------------------------------------
def build_cfb_bytes(tree:dict) -> bytes:
    # 1) 디렉터리 항목 평평하게 (0 = Root Entry)
    entries:list = [{"name": "Root Entry", "type": TYPE_ROOT, "data": None, "children": [],
                     "left": NOSTREAM, "right": NOSTREAM, "child": NOSTREAM, "start": ENDOFCHAIN, "size": 0}]

    def add_children(parent_index:int, subtree:dict):
        for name in sorted(subtree.keys(), key=_sibling_key):
            value = subtree[name]
            entry = {"name": name, "type": TYPE_STORAGE if isinstance(value, dict) else TYPE_STREAM,
                     "data": None if isinstance(value, dict) else value, "children": [],
                     "left": NOSTREAM, "right": NOSTREAM, "child": NOSTREAM, "start": ENDOFCHAIN, "size": 0}
            entries.append(entry)
            entry_index = len(entries) - 1
            entries[parent_index]["children"].append(entry_index)
            if isinstance(value, dict):
                add_children(entry_index, value)

    add_children(0, tree)

    # 2) 형제를 균형 이진 나무로 (정렬된 목록의 가운데가 뿌리)
    def link_balanced(indexes:list) -> int:
        if not indexes:
            return NOSTREAM
        middle = len(indexes) // 2
        root = indexes[middle]
        entries[root]["left"] = link_balanced(indexes[:middle])
        entries[root]["right"] = link_balanced(indexes[middle + 1:])
        return root

    for entry in entries:
        entry["child"] = link_balanced(entry["children"])

    # 3) 작은 스트림 → mini stream, 큰 스트림 → 일반 섹터
    mini_stream = bytearray()
    mini_fat:list = []
    big_streams:list = []   # (entry, data)
    for entry in entries:
        if entry["type"] != TYPE_STREAM:
            continue
        data = entry["data"]
        entry["size"] = len(data)
        if len(data) == 0:
            entry["start"] = ENDOFCHAIN
            continue
        if len(data) < MINI_STREAM_CUTOFF:
            first_mini = len(mini_stream) // MINI_SECTOR_SIZE
            sector_count = (len(data) + MINI_SECTOR_SIZE - 1) // MINI_SECTOR_SIZE
            entry["start"] = first_mini
            for offset in range(sector_count):
                mini_fat.append(first_mini + offset + 1 if offset < sector_count - 1 else ENDOFCHAIN)
            mini_stream += data + b"\x00" * (sector_count * MINI_SECTOR_SIZE - len(data))
        else:
            big_streams.append((entry, data))

    # 4) 섹터 배치 : [FAT …][디렉터리 …][mini FAT …][mini stream …][큰 스트림 …]
    def sectors_for(byte_count:int) -> int:
        return (byte_count + SECTOR_SIZE - 1) // SECTOR_SIZE

    directory_bytes_len = ((len(entries) + 3) // 4) * 4 * 128
    directory_sectors = sectors_for(directory_bytes_len)
    mini_fat_sectors = sectors_for(len(mini_fat) * 4)
    mini_stream_sectors = sectors_for(len(mini_stream))
    big_sectors = sum(sectors_for(len(data)) for _, data in big_streams)
    content_sectors = directory_sectors + mini_fat_sectors + mini_stream_sectors + big_sectors
    fat_sectors = 1
    while (fat_sectors + content_sectors) > fat_sectors * (SECTOR_SIZE // 4):
        fat_sectors += 1
    assert fat_sectors <= 109, "시험용 쓰기는 FAT 섹터 109개(약 7MB)까지만"

    fat:list = []
    for _ in range(fat_sectors):
        fat.append(FATSECT)

    def allocate_chain(count:int) -> int:
        if count == 0:
            return ENDOFCHAIN
        first = len(fat)
        for offset in range(count):
            fat.append(first + offset + 1 if offset < count - 1 else ENDOFCHAIN)
        return first

    first_directory = allocate_chain(directory_sectors)
    first_mini_fat = allocate_chain(mini_fat_sectors)
    first_mini_stream = allocate_chain(mini_stream_sectors)
    for entry, data in big_streams:
        entry["start"] = allocate_chain(sectors_for(len(data)))
    entries[0]["start"] = first_mini_stream if mini_stream else ENDOFCHAIN
    entries[0]["size"] = len(mini_stream)
    while len(fat) < fat_sectors * (SECTOR_SIZE // 4):
        fat.append(FREESECT)

    # 5) 머리 (512바이트)
    difat = list(range(fat_sectors)) + [FREESECT] * (109 - fat_sectors)
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16
    header += struct.pack("<HHHHH", 0x003E, 0x0003, 0xFFFE, 9, 6) + b"\x00" * 6
    header += struct.pack("<IIIIIIIII", 0, fat_sectors, first_directory, 0, MINI_STREAM_CUTOFF,
                          first_mini_fat if mini_fat else ENDOFCHAIN, mini_fat_sectors, ENDOFCHAIN, 0)
    header += struct.pack("<109I", *difat)
    assert len(header) == SECTOR_SIZE

    # 6) 디렉터리 항목 (128바이트씩)
    directory = bytearray()
    for entry in entries:
        name_bytes = entry["name"].encode("utf-16-le") + b"\x00\x00"
        assert len(name_bytes) <= 64, f"이름이 너무 깁니다: {entry['name']}"
        directory += name_bytes + b"\x00" * (64 - len(name_bytes))
        directory += struct.pack("<HBB", len(name_bytes), entry["type"], 1)
        directory += struct.pack("<III", entry["left"], entry["right"], entry["child"])
        directory += b"\x00" * 16 + b"\x00" * 4 + b"\x00" * 16   # CLSID · 상태 · 만든 · 고친 시각
        directory += struct.pack("<IQ", entry["start"], entry["size"])
    while len(directory) < directory_sectors * SECTOR_SIZE:   # 빈 항목
        directory += b"\x00" * 64 + struct.pack("<HBB", 0, 0, 0) + struct.pack("<III", NOSTREAM, NOSTREAM, NOSTREAM)
        directory += b"\x00" * 36 + struct.pack("<IQ", 0, 0)

    def pad(data:bytes) -> bytes:
        remainder = len(data) % SECTOR_SIZE
        return bytes(data) + (b"\x00" * (SECTOR_SIZE - remainder) if remainder else b"")

    body = struct.pack(f"<{len(fat)}I", *fat)
    body += bytes(directory)
    if mini_fat:   # 남는 mini FAT 칸은 FREESECT 로 채움
        mini_fat_slots = mini_fat_sectors * (SECTOR_SIZE // 4)
        body += struct.pack(f"<{mini_fat_slots}I", *(mini_fat + [FREESECT] * (mini_fat_slots - len(mini_fat))))
    body += pad(bytes(mini_stream)) if mini_stream else b""
    for _, data in big_streams:
        body += pad(data)
    return header + body
