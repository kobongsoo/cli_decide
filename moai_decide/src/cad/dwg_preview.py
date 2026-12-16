#----------------------------------------------------------------------
# DWG 내장 미리보기 그림 꺼내기 — 변환기(GPL 도구) 없이 DWG 안에 저장된 미리보기를 PNG 로 (MD-008 US4)
# - 설치 : pip install pillow   (서버 · CAD 워커 가상환경 둘 다 이미 있음)
# - 실행 : from src.cad.dwg_preview import read_dwg_previews, extract_best_preview
#          python3 tools/dwg_preview_probe.py 도면.dwg   (사전 확인 도구)
# - 출처 : Open Design Alliance, "Open Design Specification for .dwg files" (공개 사양)
#          — R13 이후 파일 머리 0x0D 의 미리보기 위치값, IMAGE DATA 시작 센티널, 항목 코드(1 머리 · 2 BMP · 3 WMF · 6 PNG)
# - 주의 : ODA 공개 사양 문서만 보고 구현했다. GNU LibreDWG(GPLv3) 소스는 참고하지 않았다 (GPL 의무와 무관하게 하려고, plan 결정 6).
#----------------------------------------------------------------------
# DWG 미리보기 구조 (R13 AC1012 ~ 2018 AC1032 공통) :
#   파일 0x0D 에 4바이트(little-endian) 위치값 → 그 위치에
#     16바이트 시작 센티널 1F 25 6D 07 D4 36 28 28 9D 57 CA 3F 9D 44 10 2B
#     4바이트 전체 크기 · 1바이트 항목 수
#     항목마다 : 1바이트 코드 · 4바이트 시작 위치(파일 기준) · 4바이트 크기
#        코드 1 = 머리 정보(그림 아님), 2 = BMP(파일 머리 없는 DIB), 3 = WMF, 6 = PNG(2013 이후)
#   => BMP 는 BITMAPFILEHEADER(14바이트) 없이 BITMAPINFOHEADER 부터 들어 있어서 머리를 붙여 Pillow 로 연다.
#   => WMF 는 벡터 메타파일이라 바꾸려면 다른 도구가 필요해 쓰지 않는다 (범위 밖).
#   => R12 이하(AC1009 등)는 미리보기 위치가 달라 '미리보기 없음' 으로 처리한다.
#
# 깨진 · 악의적 파일 대비 :
#   위치 · 크기가 파일 밖이면 그 항목을 버림, 센티널이 다르면 미리보기 없음, 항목 수 상한, 그림 가로 · 세로 상한(MAX_PREVIEW_SIDE)
#----------------------------------------------------------------------
# 호출 예시
# previews, message = read_dwg_previews('/Volumes/데이터/dataset/캐드/2d_dwg/example_2018.dwg')
# for preview in previews: print(preview['format'], preview['width'], preview['height'])   # 'PNG' 850 448
# best, message = extract_best_preview(dwg_path='…/example_2018.dwg', png_path='/tmp/preview.png')
# best['png_path']   # '/tmp/preview.png'
#----------------------------------------------------------------------

import io
import os
import struct

# 전역 변수들 선언
#----------------------------------------------------------------------
IMAGE_SENTINEL = bytes.fromhex("1F256D07D43628289D57CA3F9D44102B")   # IMAGE DATA 시작 센티널 (ODA 사양)
PREVIEW_ADDRESS_OFFSET = 0x0D      # 파일 머리에서 미리보기 위치값이 있는 곳
SUPPORTED_VERSION_PREFIX = "AC10"  # AC1012(R13) ~ AC1032(2018)
MIN_SUPPORTED_VERSION = 1012       # R13
CODE_HEADER = 1
CODE_BMP = 2
CODE_WMF = 3
CODE_PNG = 6
FORMAT_BY_CODE = {CODE_BMP: "BMP", CODE_WMF: "WMF", CODE_PNG: "PNG"}
MAX_ENTRIES = 16                   # 항목 수 상한 (보통 2~3개)
MAX_PREVIEW_SIDE = 4096            # 그림 가로 · 세로 상한 (깨진 머리로 큰 메모리를 잡지 않게)
MAX_ENTRY_BYTES = 64 * 1024 * 1024 # 항목 하나 최대 크기
BITMAPFILEHEADER_SIZE = 14


#------------------------------------------------------------------
# DWG 판 문자열 ('AC1032') 과 판 번호 (1032) — DWG 가 아니면 ('', 0)
#------------------------------------------------------------------
def dwg_version(data:bytes):
    version_text = data[:6].decode("latin1", "replace")
    if not version_text.startswith("AC") or not version_text[2:].isdigit():
        return "", 0
    return version_text, int(version_text[2:])


#------------------------------------------------------------------
# 파일 머리 없는 DIB(BITMAPINFOHEADER …) 앞에 BITMAPFILEHEADER 를 붙여 .bmp 바이트로 만든다.
# => 픽셀 시작 위치 = 14 + 정보 머리 크기 + 팔레트 크기 (색 수 × 4)
# -in : dib:bytes = DWG 항목 바이트 (BITMAPINFOHEADER 부터)
# -out: (bmp:bytes, width:int, height:int) — 머리가 이상하면 (b'', 0, 0)
#------------------------------------------------------------------
def dib_to_bmp(dib:bytes):
    if len(dib) < 40:
        return b"", 0, 0
    header_size, width, height, _planes, bit_count = struct.unpack_from("<IiiHH", dib, 0)
    colors_used = struct.unpack_from("<I", dib, 32)[0]
    if header_size < 40 or header_size > len(dib):
        return b"", 0, 0
    width = abs(width)
    height = abs(height)   # 음수 높이 = 위에서 아래로 저장 (크기는 절댓값)
    if width == 0 or height == 0 or width > MAX_PREVIEW_SIDE or height > MAX_PREVIEW_SIDE:
        return b"", 0, 0

    # 팔레트 색 수 : 지정돼 있으면 그 수, 아니면 8비트 이하일 때 2^비트
    palette_colors = colors_used
    if palette_colors == 0 and bit_count <= 8:
        palette_colors = 1 << bit_count
    pixel_offset = BITMAPFILEHEADER_SIZE + header_size + palette_colors * 4
    file_size = BITMAPFILEHEADER_SIZE + len(dib)
    file_header = b"BM" + struct.pack("<IHHI", file_size, 0, 0, pixel_offset)
    return file_header + dib, width, height


#------------------------------------------------------------------
# DWG 안의 미리보기 항목을 모두 읽는다. (그림은 아직 열지 않음 — 크기만)
# -in : path:str = '/…/도면.dwg'
# -out: previews:list = [{'format': 'BMP'|'PNG'|'WMF', 'width', 'height', 'byte_size', 'start', 'data': bytes}]
#        (WMF 는 width · height 0) — 없으면 []
# -out: message:str = 미리보기가 없을 때 이유 ('' 이면 하나 이상 있음)
#------------------------------------------------------------------
def read_dwg_previews(path:str):
    assert path, f'path is empty'
    previews:list = []
    try:
        with open(path, "rb") as dwg_file:
            data = dwg_file.read()
    except Exception as e:
        return [], f"파일을 읽지 못함: {e}"

    # 1) 판 확인 (R13 이상만)
    version_text, version_number = dwg_version(data)
    if not version_text:
        return [], "DWG 파일이 아님 (머리 'AC10xx' 없음)"
    if version_number < MIN_SUPPORTED_VERSION:
        return [], f"{version_text}(R12 이하) 판은 미리보기를 읽지 않음"

    # 2) 미리보기 위치 → 센티널
    if len(data) < PREVIEW_ADDRESS_OFFSET + 4:
        return [], "파일이 너무 짧음"
    image_address = struct.unpack_from("<I", data, PREVIEW_ADDRESS_OFFSET)[0]
    header_end = image_address + len(IMAGE_SENTINEL) + 5   # 센티널 + 전체 크기(4) + 항목 수(1)
    if image_address == 0 or header_end > len(data):
        return [], "미리보기 위치값이 파일 밖"
    if data[image_address:image_address + len(IMAGE_SENTINEL)] != IMAGE_SENTINEL:
        return [], "미리보기 센티널이 맞지 않음"
    entry_count = data[image_address + len(IMAGE_SENTINEL) + 4]
    if entry_count > MAX_ENTRIES:
        return [], f"미리보기 항목 수가 이상함 ({entry_count})"

    # 3) 항목마다 (코드 1바이트 · 시작 4바이트 · 크기 4바이트)
    entry_position = header_end
    for _index in range(entry_count):
        if entry_position + 9 > len(data):
            break
        code, start, size = struct.unpack_from("<BII", data, entry_position)
        entry_position += 9
        if code not in FORMAT_BY_CODE:
            continue   # 머리 정보(1) 등 그림이 아닌 항목
        inside_file = start > 0 and size > 0 and size <= MAX_ENTRY_BYTES and start + size <= len(data)
        if not inside_file:
            continue   # 깨진 항목 — 버림
        blob = data[start:start + size]
        preview = {"format": FORMAT_BY_CODE[code], "width": 0, "height": 0, "byte_size": size, "start": start, "data": blob}
        if code == CODE_BMP:
            bmp_bytes, width, height = dib_to_bmp(blob)
            if not bmp_bytes:
                continue
            preview.update({"width": width, "height": height, "data": bmp_bytes})
        elif code == CODE_PNG:
            is_png = blob[:8] == b"\x89PNG\r\n\x1a\n" and len(blob) >= 24
            if not is_png:
                continue
            width, height = struct.unpack_from(">II", blob, 16)   # IHDR 의 가로 · 세로
            if width == 0 or height == 0 or width > MAX_PREVIEW_SIDE or height > MAX_PREVIEW_SIDE:
                continue
            preview.update({"width": width, "height": height})
        previews.append(preview)

    if not previews:
        return [], "미리보기 그림 없음 (미리보기를 저장하지 않은 파일)"
    return previews, ""


#------------------------------------------------------------------
# 가장 큰 BMP · PNG 미리보기를 골라 PNG 파일로 저장한다. (WMF 만 있으면 없음 처리)
# -in : dwg_path:str = '/…/도면.dwg'
# -in : png_path:str = 저장할 PNG 경로
# -out: best:dict|None = {'format', 'width', 'height', 'byte_size', 'png_path', 'candidates': 그림 항목 수}
# -out: message:str = 실패 이유 ('' 이면 성공)
#------------------------------------------------------------------
def extract_best_preview(dwg_path:str, png_path:str):
    from PIL import Image   # pip install pillow

    previews, message = read_dwg_previews(dwg_path)
    if not previews:
        return None, message

    # 1) 그림 항목(BMP · PNG)만, 가장 큰 것
    raster_previews:list = []
    for preview in previews:
        if preview["format"] in ("BMP", "PNG"):
            raster_previews.append(preview)
    if not raster_previews:
        return None, "미리보기가 WMF(벡터 메타파일)만 있어 쓰지 않음"
    best = max(raster_previews, key=lambda preview: preview["width"] * preview["height"])

    # 2) 열어서 PNG 로 저장 (Pillow 가 못 열면 깨진 그림)
    try:
        Image.MAX_IMAGE_PIXELS = MAX_PREVIEW_SIDE * MAX_PREVIEW_SIDE   # 압축 폭탄 막기
        image = Image.open(io.BytesIO(best["data"]))
        image.load()
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        os.makedirs(os.path.dirname(os.path.abspath(png_path)), exist_ok=True)
        image.save(png_path, format="PNG")
    except Exception as e:
        return None, f"미리보기 그림을 열지 못함 ({best['format']}): {e}"

    return {"format": best["format"], "width": image.size[0], "height": image.size[1],
            "byte_size": best["byte_size"], "png_path": png_path, "candidates": len(raster_previews)}, ""
