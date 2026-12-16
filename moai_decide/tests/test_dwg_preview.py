#----------------------------------------------------------------------
# MD-008 US4 시험 — DWG 내장 미리보기 꺼내기 (src/cad/dwg_preview.py)
# - 실행 : cd moai_decide && python3 -m unittest tests.test_dwg_preview -v
# - 합성 DWG(바이트로 직접 만든 최소 파일)로 규칙 · 깨진 파일을, 공개 DWG 10건(있으면)으로 실제 추출을 본다.
#----------------------------------------------------------------------
# 시험하는 것 :
#   SC-003  공개 DWG 10건 추출 10/10 (형식 · 크기가 사전 확인 기록과 같음), 미리보기 없는 정답 도면 6건은 안내
#   US4-2   BMP · PNG 가 함께 있거나 BMP 가 여럿이면 가장 큰 그림, WMF 만 있으면 없음 처리
#   US4-6   깨진 파일(위치값 밖 · 센티널 불일치 · 항목 크기 초과 · 그림 크기 폭탄)은 예외 없이 '미리보기 없음'
#   Edge    R12 이하 판은 미리보기 없음 처리
#----------------------------------------------------------------------

import io
import os
import shutil
import struct
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from PIL import Image                                                                     # noqa: E402
from src.cad.dwg_preview import (read_dwg_previews, extract_best_preview, dib_to_bmp,     # noqa: E402
                                 IMAGE_SENTINEL)

PUBLIC_DWG_DIR = "/Volumes/데이터/dataset/캐드/2d_dwg"
ANSWER_DWG_DIRS = ["/Volumes/데이터/dataset/캐드/c_군사", "/Volumes/데이터/dataset/캐드/s_회사기밀",
                   "/Volumes/데이터/dataset/캐드/h_어려운"]
# 사전 확인 기록 (2026-12-16) : 파일 → (형식, 가로, 세로)
EXPECTED_PUBLIC = {
    "2000_TS1.dwg": ("BMP", 180, 90), "2000_entities-2d.dwg": ("BMP", 180, 92), "2004_HatchG.dwg": ("BMP", 184, 113),
    "2004_Underlay.dwg": ("BMP", 184, 140), "2007_ATMOS-DC22S.dwg": ("BMP", 256, 160), "2010_Leader.dwg": ("BMP", 704, 448),
    "example_2000.dwg": ("BMP", 184, 126), "example_2018.dwg": ("PNG", 852, 448), "example_r14.dwg": ("BMP", 216, 140),
    "sample_2018.dwg": ("PNG", 597, 448),
}


#------------------------------------------------------------------
# 시험용 그림 바이트 : 파일 머리 없는 DIB(24비트) · PNG
#------------------------------------------------------------------
def make_dib(width:int, height:int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(buffer, format="BMP")
    return buffer.getvalue()[14:]   # BITMAPFILEHEADER(14바이트) 떼기 = DWG 안 모양


def image_size(path_or_bytes) -> tuple:
    if isinstance(path_or_bytes, bytes):
        path_or_bytes = io.BytesIO(path_or_bytes)
    with Image.open(path_or_bytes) as image:
        return image.size


def make_png(width:int, height:int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (30, 30, 200)).save(buffer, format="PNG")
    return buffer.getvalue()


#------------------------------------------------------------------
# 최소 DWG 바이트 : 판 문자열 · 0x0D 위치값 · 센티널 · 항목 표 · 그림들
# -in : entries:list = [(코드, 바이트), …], version:str = 'AC1015'
# -option : address_override · sentinel_override · size_override = 깨진 파일 만들기
#------------------------------------------------------------------
def make_dwg(entries:list, version:str = "AC1015", address_override=None, sentinel_override=None,
             size_override=None) -> bytes:
    image_address = 0x40
    header = bytearray(version.encode("latin1") + b"\x00" * (image_address - 6))
    table_size = 16 + 5 + 9 * len(entries)
    data_start = image_address + table_size
    table = bytearray(sentinel_override or IMAGE_SENTINEL)
    table += struct.pack("<IB", 0, len(entries))
    payload = bytearray()
    for code, blob in entries:
        start = data_start + len(payload)
        size = len(blob)
        if size_override is not None:
            size = size_override
        table += struct.pack("<BII", code, start, size)
        payload += blob
    struct.pack_into("<I", header, 0x0D, image_address if address_override is None else address_override)
    return bytes(header) + bytes(table) + bytes(payload) + b"\x00" * 32


class SyntheticTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_dwg_preview_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def write(self, name:str, data:bytes) -> str:
        path = os.path.join(self.temp_dir, name)
        with open(path, "wb") as dwg_file:
            dwg_file.write(data)
        return path

    def test_bmp_header_added(self):
        bmp, width, height = dib_to_bmp(make_dib(40, 20))
        self.assertEqual((bmp[:2], width, height), (b"BM", 40, 20))
        self.assertEqual(image_size(bmp), (40, 20))

    def test_largest_of_bmp_and_png(self):   # US4-2
        path = self.write("a.dwg", make_dwg([(1, b"H" * 80), (2, make_dib(180, 90)), (2, make_dib(256, 160)),
                                             (6, make_png(120, 60))]))
        best, message = extract_best_preview(dwg_path=path, png_path=os.path.join(self.temp_dir, "a.png"))
        self.assertEqual(message, "")
        self.assertEqual((best["format"], best["width"], best["height"], best["candidates"]), ("BMP", 256, 160, 3))
        self.assertEqual(image_size(best["png_path"]), (256, 160))

    def test_png_preview(self):
        path = self.write("p.dwg", make_dwg([(1, b"H" * 80), (6, make_png(852, 448))], version="AC1032"))
        best, _ = extract_best_preview(dwg_path=path, png_path=os.path.join(self.temp_dir, "p.png"))
        self.assertEqual((best["format"], best["width"], best["height"]), ("PNG", 852, 448))

    def test_wmf_only_is_not_used(self):   # US4-2
        path = self.write("w.dwg", make_dwg([(1, b"H" * 80), (3, b"\xd7\xcd\xc6\x9a" + b"\x00" * 60)]))
        previews, _ = read_dwg_previews(path)
        self.assertEqual([preview["format"] for preview in previews], ["WMF"])
        best, message = extract_best_preview(dwg_path=path, png_path=os.path.join(self.temp_dir, "w.png"))
        self.assertIsNone(best)
        self.assertIn("WMF", message)

    def test_no_preview_entries(self):   # 미리보기를 저장하지 않은 파일 (정답 도면 6건 모양)
        path = self.write("n.dwg", make_dwg([], version="AC1032"))
        best, message = extract_best_preview(dwg_path=path, png_path=os.path.join(self.temp_dir, "n.png"))
        self.assertIsNone(best)
        self.assertIn("미리보기 그림 없음", message)

    def test_broken_files_are_safe(self):   # US4-6 — 예외 없이 '없음'
        dib = make_dib(50, 50)
        broken_cases = {
            "address_outside": make_dwg([(2, dib)], address_override=0x7FFFFFF0),
            "address_zero": make_dwg([(2, dib)], address_override=0),
            "bad_sentinel": make_dwg([(2, dib)], sentinel_override=b"\x00" * 16),
            "entry_too_big": make_dwg([(2, dib)], size_override=0x7FFFFFFF),
            "huge_bitmap": make_dwg([(2, struct.pack("<IiiHHIIiiII", 40, 100000, 100000, 1, 24, 0, 0, 0, 0, 0, 0))]),
            "truncated": make_dwg([(2, dib)])[:0x30],
            "not_dwg": b"%PDF-1.7 not a dwg" * 4,
            "old_r12": make_dwg([(2, dib)], version="AC1009"),
            "garbage_png": make_dwg([(6, b"\x89PNG\r\n\x1a\n" + b"\xff" * 40)]),
        }
        for case_name, data in broken_cases.items():
            with self.subTest(case=case_name):
                path = self.write(case_name + ".dwg", data)
                best, message = extract_best_preview(dwg_path=path, png_path=os.path.join(self.temp_dir, case_name + ".png"))
                self.assertIsNone(best)
                self.assertTrue(message)

    def test_missing_file(self):
        previews, message = read_dwg_previews(os.path.join(self.temp_dir, "없음.dwg"))
        self.assertEqual(previews, [])
        self.assertIn("읽지 못함", message)


@unittest.skipUnless(os.path.isdir(PUBLIC_DWG_DIR), "공개 DWG 시험 폴더 없음")
class RealFilesTest(unittest.TestCase):   # SC-003

    def test_public_dwg_all_extracted(self):
        temp_dir = tempfile.mkdtemp(prefix="moai_dwg_public_")
        try:
            success_count = 0
            for file_name, expected in sorted(EXPECTED_PUBLIC.items()):
                path = os.path.join(PUBLIC_DWG_DIR, file_name)
                if not os.path.exists(path):
                    continue
                best, message = extract_best_preview(dwg_path=path, png_path=os.path.join(temp_dir, file_name + ".png"))
                with self.subTest(file=file_name):
                    self.assertIsNotNone(best, message)
                    self.assertEqual((best["format"], best["width"], best["height"]), expected)
                    self.assertEqual(image_size(best["png_path"]), (expected[1], expected[2]))   # PNG 로 열림
                    success_count += 1
            self.assertEqual(success_count, 10)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_answer_drawings_have_no_preview(self):
        checked = 0
        for folder in ANSWER_DWG_DIRS:
            if not os.path.isdir(folder):
                continue
            for file_name in sorted(os.listdir(folder)):
                if not file_name.lower().endswith(".dwg"):
                    continue
                previews, message = read_dwg_previews(os.path.join(folder, file_name))
                self.assertEqual(previews, [], file_name)
                self.assertIn("미리보기 그림 없음", message)
                checked += 1
        self.assertEqual(checked, 6)


if __name__ == "__main__":
    unittest.main()
