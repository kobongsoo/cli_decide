#----------------------------------------------------------------------
# moai_decide CAD 분류 블록 시험 — 모델 서버(8082 · 8085) 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 unittest 만 사용)
#          CAD 워커 시험은 .venv_cad 가 있어야 돌고, 없으면 건너뜀
# - 실행 : cd moai_decide && python3 -m unittest tests.test_cad -v
# - 확인하는 것 :
#     1) CAD 확장자 판별 · 판정기 고르기 · 가장 엄한 등급 고르기
#     2) 워커가 작은 DXF · STL 을 실제로 읽고 글 · 그림을 만드는지
#     3) 가짜 LLM/VLM 으로 classify_cad 전체 흐름 (작업 폴더 정리 포함)
#     4) 서버가 .dwg 를 document 로 보내도 CAD 블록으로 보내는지
#----------------------------------------------------------------------

import os
import shutil
import sys
import tempfile
import time
import unittest

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.app as app_module
from src.server.schemas import ClassifyRequest
from src.cad import cad_classifier
from src.cad.cad_extractor import is_cad_path, extract_cad, build_cad_config, remove_cad_work_dir   # [bong][2026-12-15] 작업 폴더 정리
from src.cad.cad_classifier import decide_judges, pick_strictest, classify_cad

WORKER_PYTHON = os.path.join(PROJECT_ROOT, ".venv_cad", "bin", "python")
HAS_WORKER = os.path.exists(WORKER_PYTHON)

# 손으로 쓴 가장 작은 DXF (R12, 글 2개 + 선 1개)
SMALL_DXF = "\n".join([
    "0", "SECTION", "2", "ENTITIES",
    "0", "TEXT", "8", "0", "10", "0", "20", "0", "40", "5", "1", "CONFIDENTIAL - INTERNAL USE ONLY",
    "0", "TEXT", "8", "0", "10", "0", "20", "10", "40", "5", "1", "DRAWING NO. A-101 PUMP HOUSING",
    "0", "LINE", "8", "0", "10", "0", "20", "0", "11", "100", "21", "50",
    "0", "ENDSEC", "0", "EOF", "",
])

# 손으로 쓴 가장 작은 ASCII STL (삼각형 2개, 글 없음)
SMALL_STL = """solid
facet normal 0 0 1
 outer loop
  vertex 0 0 0
  vertex 10 0 0
  vertex 0 10 0
 endloop
endfacet
facet normal 0 0 1
 outer loop
  vertex 10 0 0
  vertex 10 10 0
  vertex 0 10 0
 endloop
endfacet
endsolid
"""


#------------------------------------------------------------------
# 가짜 LLM 분류기 => 글에 CONFIDENTIAL 이 있으면 critical, 아니면 open
#------------------------------------------------------------------
class FakeLlm:
    def __init__(self):
        self.received_texts:list = []   # 받은 글 (시험에서 확인)

    def classify_with_rationale(self, text:str):
        self.received_texts.append(text)
        grade = "critical" if "CONFIDENTIAL" in text else "open"
        code = {"critical": "C", "open": "O"}[grade]
        result = {
            "grade": grade, "code": code, "confidence": 0.9,
            "probs": {"critical": 0.9 if grade == "critical" else 0.05, "secure": 0.05,
                      "open": 0.05 if grade == "critical" else 0.9},
            "rationale": {"primary_reason": "가짜 LLM", "detail": "가짜 근거", "policy_item": code, "keywords": []},
        }
        return result, 0


#------------------------------------------------------------------
# 가짜 정책 (CAD_RULES 확인용)
#------------------------------------------------------------------
class FakePolicy:
    cad_rules = ["CAD 규칙 1"]
    image_rules = ["이미지 규칙 1"]


#------------------------------------------------------------------
# 가짜 VLM 분류기
#   - classify_image (그림만, auto · always 방식) => 항상 secure
#   - classify_image_with_rules (그림 + 글, combined 방식) => 글에 'MILITARY' 가 있으면 critical, 아니면 open
#     (손으로 쓴 R12 DXF 는 기본 글자 코드가 cp1252 라 한글을 넣으면 깨지므로 영문 표시어를 씀)
#------------------------------------------------------------------
class FakeVlm:
    def __init__(self):
        self.call_count:int = 0
        self.combined_calls:list = []   # (context_text, rules_override, rules_title)
        self.policy = FakePolicy()

    def classify_image_with_rules(self, image_b64:str, mime_type:str, context_text:str="",
                                  rules_override=None, rules_title:str="이미지 판단 규칙"):
        self.combined_calls.append((context_text, rules_override, rules_title))
        grade = "critical" if "MILITARY" in context_text else "open"
        code = {"critical": "C", "open": "O"}[grade]
        return {"status": "success", "label": grade, "code": code, "confidence": 0.8,
                "probs": {"critical": 0.8 if grade == "critical" else 0.1, "secure": 0.1,
                          "open": 0.1 if grade == "critical" else 0.8}}

    def classify_image(self, image_b64:str, mime_type:str):
        self.call_count += 1
        return {
            "status": "success",
            "image_analysis": {"description": "기계 부품 3D 모델", "text": "", "pii": "없음"},
            "classification": {"grade": "secure", "label": "secure", "code": "S", "confidence": 0.7,
                               "probs": {"critical": 0.1, "secure": 0.7, "open": 0.2}},
        }


#######################################################################################################
# 1) 순수 함수
#######################################################################################################
class CadRuleTest(unittest.TestCase):

    def test_is_cad_path(self):
        self.assertTrue(is_cad_path("/a/b/도면.DWG"))
        self.assertTrue(is_cad_path("https://example.com/part.step?download=1"))
        self.assertTrue(is_cad_path("/a/model.stl"))
        self.assertFalse(is_cad_path("/a/report.pdf"))
        self.assertFalse(is_cad_path(""))

    def test_decide_judges_auto(self):
        # 글이 충분 → LLM 만
        self.assertEqual(decide_judges("auto", True, True, True, True), (True, False))
        # 글이 모자람 + 그림 있음 → VLM 만
        self.assertEqual(decide_judges("auto", False, True, True, True), (False, True))
        # 글이 모자람 + VLM 없음 → LLM 으로 대신
        self.assertEqual(decide_judges("auto", False, True, True, False), (True, False))
        # LLM 점검 실패 + 그림 있음 → VLM 으로 대신
        self.assertEqual(decide_judges("auto", True, True, False, True), (False, True))

    def test_decide_judges_combined(self):
        # 그림 있음 → VLM 통합 판정만 (글 양과 상관없음)
        self.assertEqual(decide_judges("combined", True, True, True, True), (False, True))
        self.assertEqual(decide_judges("combined", False, True, True, True), (False, True))
        # 그림 없음 → LLM
        self.assertEqual(decide_judges("combined", True, False, True, True), (True, False))
        # VLM 없음 → LLM
        self.assertEqual(decide_judges("combined", True, True, True, False), (True, False))

    def test_default_mode_is_combined(self):
        self.assertEqual(build_cad_config(settings={})["vlm_mode"], "combined")

    def test_decide_judges_always_never(self):
        self.assertEqual(decide_judges("always", True, True, True, True), (True, True))
        self.assertEqual(decide_judges("never", False, True, True, True), (True, False))

    def test_pick_strictest(self):
        open_judgement = {"source": "llm", "grade": "open", "confidence": 0.99}
        secure_judgement = {"source": "vlm", "grade": "secure", "confidence": 0.6}
        self.assertEqual(pick_strictest([open_judgement, secure_judgement])["source"], "vlm")
        surer = {"source": "vlm", "grade": "open", "confidence": 0.999}
        self.assertEqual(pick_strictest([open_judgement, surer])["source"], "vlm")


#######################################################################################################
# 2) 워커 · 3) classify_cad 전체 흐름 (.venv_cad 필요)
#######################################################################################################
@unittest.skipUnless(HAS_WORKER, ".venv_cad 가 없어 CAD 워커 시험을 건너뜀")
class CadWorkerTest(unittest.TestCase):

    def setUp(self):
        self.input_dir = tempfile.mkdtemp(prefix="cad_input_")
        self.tmp_dir = tempfile.mkdtemp(prefix="cad_work_")
        # 예전 방식(auto) 시험이 기본. combined 시험은 각 시험에서 바꿈
        self.settings = {"CAD": {"TMP_DIR": self.tmp_dir, "VLM_MODE": "auto", "MIN_TEXT_CHARS": 20}}

        self.dxf_path = os.path.join(self.input_dir, "small.dxf")
        with open(self.dxf_path, "w", encoding="ascii") as f:
            f.write(SMALL_DXF)

        self.stl_path = os.path.join(self.input_dir, "small.stl")
        with open(self.stl_path, "w", encoding="ascii") as f:
            f.write(SMALL_STL)

    def tearDown(self):
        shutil.rmtree(self.input_dir, ignore_errors=True)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_worker_reads_dxf_text_and_renders(self):
        cad_result, error = extract_cad(path=self.dxf_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertEqual(cad_result["format"], "dxf")
        self.assertIn("CONFIDENTIAL - INTERNAL USE ONLY", cad_result["texts"])
        self.assertIn("DRAWING NO. A-101 PUMP HOUSING", cad_result["llm_text"])
        self.assertGreaterEqual(cad_result["content_chars"], 20)
        self.assertTrue(os.path.exists(cad_result["image_path"]))

    def test_worker_describes_unclassified_security_mark(self):
        # [bong][2026-12-15] STEP 'unclassified' 는 '비밀 아님'으로 풀어 쓰고, 'confidential' 은 그대로 둠
        step_text = (
            "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('test part'),'2;1');\n"
            "FILE_NAME('mini.step','2026-12-15T00:00:00',(''),(''),'','','');\n"
            "FILE_SCHEMA(('CONFIG_CONTROL_DESIGN'));\nENDSEC;\nDATA;\n"
            "#1=SECURITY_CLASSIFICATION_LEVEL('unclassified');\n"
            "#2=SECURITY_CLASSIFICATION_LEVEL('confidential');\n"
            "#3=PRODUCT('P1','BRACKET','',(#4));\nENDSEC;\nEND-ISO-10303-21;\n"
        )
        step_path = os.path.join(self.input_dir, "mini.step")
        with open(step_path, "w", encoding="ascii") as f:
            f.write(step_text)
        cad_result, error = extract_cad(path=step_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertIn("보안 분류 표시: unclassified (비밀 아님 · 공개 등급) ; confidential", cad_result["llm_text"])
        self.assertIn("보안 분류: confidential", cad_result["texts"])

    def test_worker_reads_fcstd_document(self):
        # [bong][2026-12-15] FreeCAD 문서(.FCStd = zip)의 작성 정보 · 이름 · 주석 글을 읽음 (형상이 없으면 그림 실패만 알림)
        import zipfile
        document_xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<Document SchemaVersion="4" ProgramVersion="1.0">'
            '<Properties Count="2">'
            '<Property name="CreatedBy" type="App::PropertyString"><String value="Design Team"/></Property>'
            '<Property name="Comment" type="App::PropertyString"><String value="MILITARY USE ONLY"/></Property>'
            '</Properties>'
            '<Objects Count="2"><Object type="App::Annotation" name="Annotation"/><Object type="Part::Box" name="Box"/></Objects>'
            '<ObjectData Count="2">'
            '<Object name="Annotation"><Properties Count="2">'
            '<Property name="Label" type="App::PropertyString"><String value="Annotation"/></Property>'
            '<Property name="LabelText" type="App::PropertyStringList"><StringList count="2">'
            '<String value="LAUNCHER BAY"/><String value="GRID 7"/></StringList></Property>'
            '</Properties></Object>'
            '<Object name="Box"><Properties Count="1">'
            '<Property name="Label" type="App::PropertyString"><String value="Turret housing"/></Property>'
            '</Properties></Object>'
            '</ObjectData></Document>'
        )
        fcstd_path = os.path.join(self.input_dir, "mini.FCStd")
        with zipfile.ZipFile(fcstd_path, "w") as archive:
            archive.writestr("Document.xml", document_xml)
        self.assertTrue(is_cad_path(fcstd_path))
        cad_result, error = extract_cad(path=fcstd_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertEqual(cad_result["format"], "fcstd")
        self.assertIn("형식: FreeCAD(FCStd) 3D 모델", cad_result["llm_text"])
        self.assertIn("작성자: Design Team", cad_result["llm_text"])
        self.assertIn("설명: MILITARY USE ONLY", cad_result["llm_text"])
        self.assertIn("LAUNCHER BAY", cad_result["texts"])
        self.assertIn("Turret housing", cad_result["texts"])      # 사람이 붙인 이름
        self.assertNotIn("Annotation", cad_result["texts"])       # 기본 이름은 뺌
        self.assertIn("형상", cad_result["render_error"])         # 형상 파일이 없으니 그림만 실패

    def test_native_cad_format_gets_export_hint(self):
        # [bong][2026-12-15] 상용 CAD 원본은 STEP · DXF 로 내보내 달라는 오류
        from src.cad.cad_extractor import native_cad_hint
        # [bong][2026-12-15] 부품 원본(.sldprt · .ipt · .catpart · .prt)은 이제 읽으므로 안내 대상은 조립품 · 도면 등
        from src.cad.cad_extractor import is_cad_path
        # [bong][2026-12-15] 조립품 · Rhino · Revit · MicroStation 도 읽음 → 안내는 Parasolid · ACIS · JT · SketchUp · 메시만
        self.assertIn("STEP(.step)", native_cad_hint("/x/모델.x_t"))
        self.assertEqual(native_cad_hint("/x/조립.SLDASM"), "")
        self.assertEqual(native_cad_hint("/x/도면.dgn"), "")
        self.assertTrue(is_cad_path("/x/조립.iam"))
        self.assertTrue(is_cad_path("/x/creo_assy.asm.3"))
        self.assertEqual(native_cad_hint("/x/도면.CATDrawing"), "")   # [bong][2026-12-15] 도면 원본도 읽음
        self.assertTrue(is_cad_path("/x/도면.SLDDRW"))
        self.assertTrue(is_cad_path("/x/도면.idw"))
        self.assertEqual(native_cad_hint("/x/부품.step"), "")
        self.assertEqual(native_cad_hint("/x/브래킷.SLDPRT"), "")
        self.assertTrue(is_cad_path("/x/브래킷.SLDPRT"))
        self.assertTrue(is_cad_path("/x/creo_part.prt.12"))   # Creo 판 번호
        self.assertFalse(is_cad_path("/x/note.12"))
        for source_type in ("cad", "document"):
            request = ClassifyRequest(source_type=source_type, path="/tmp/없는폴더/모델.x_t")
            response = app_module._classify_dispatch(request, "req-native", time.time())
            self.assertEqual(response.error.code, "UNSUPPORTED_FORMAT")
            self.assertIn("Parasolid(.x_t) 원본은 읽지 못합니다", response.error.message)

    #------------------------------------------------------------------
    # [bong][2026-12-15] 시험용 그림(PNG · JPEG) 바이트를 만든다
    #------------------------------------------------------------------
    # => 서버 쪽 python(3.9)에는 PIL 이 없어 워커 환경(.venv_cad) python 으로 만든다
    # -option : blank = True 면 한 색 그림, False 면 가운데에 사각형을 그린 그림 (default=False)
    def make_image_bytes(self, image_format:str, size:tuple, blank:bool=False) -> bytes:
        import subprocess
        draw_code = "" if blank else f"ImageDraw.Draw(im).rectangle((10,10,{size[0]//2},{size[1]//2}),fill=(250,250,250));"
        script = ("import io,sys;from PIL import Image,ImageDraw;b=io.BytesIO();"
                  f"im=Image.new('RGB',({size[0]},{size[1]}),(90,120,160));" + draw_code +
                  f"im.save(b,format='{image_format}');"
                  "sys.stdout.buffer.write(b.getvalue())")
        completed = subprocess.run([WORKER_PYTHON, "-I", "-c", script], capture_output=True, check=True)
        return completed.stdout

    @unittest.skipUnless(HAS_WORKER, "CAD 워커 환경(.venv_cad) 없음")
    def test_worker_reads_solidworks_preview_and_properties(self):
        # [bong][2026-12-15] SolidWorks 2015+ : 덩어리 표시 뒤 raw deflate 안의 PNG · 문서 속성 XML
        import zlib
        core_xml = (b'<cp:coreProperties xmlns:cp="x" xmlns:dc="y"><dc:creator>Kim Design</dc:creator>'
                    b'<dc:description>EXPORT CONTROLLED ITAR DATA</dc:description></cp:coreProperties>')
        # [bong][2026-12-15] 같은 크기의 빈 그림(한 색)을 먼저 넣어, 빈 그림을 고르지 않는지도 봄
        payloads = [self.make_image_bytes("PNG", (320, 240), blank=True), self.make_image_bytes("PNG", (320, 240)), core_xml]
        body = b"SWFAKE" + b"\x00" * 64
        for payload in payloads:
            compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
            packed = compressor.compress(payload) + compressor.flush()
            body += b"\x14\x00\x06\x00\x08\x00" + b"\x00" * 20 + packed + b"\x00" * 16
        sw_path = os.path.join(self.input_dir, "bracket.SLDPRT")
        with open(sw_path, "wb") as f:
            f.write(body)
        cad_result, error = extract_cad(path=sw_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertEqual(cad_result["kind"], "native")
        self.assertEqual(cad_result["meta"]["preview_size"], [320, 240])
        self.assertEqual(cad_result["meta"]["embedded_images"], 1)   # 빈 그림은 빠짐
        self.assertTrue(os.path.exists(cad_result["image_path"]))
        self.assertIn("SolidWorks 부품(SLDPRT)", cad_result["llm_text"])
        self.assertIn("creator: Kim Design", cad_result["llm_text"])
        self.assertIn("EXPORT CONTROLLED ITAR DATA", cad_result["llm_text"])
        remove_cad_work_dir(cad_result, self.settings)

        # [bong][2026-12-15] 같은 구조의 SolidWorks 도면(.SLDDRW) → '도면 · 2D 도면' 으로 표시
        drawing_path = os.path.join(self.input_dir, "bracket.SLDDRW")
        with open(drawing_path, "wb") as f:
            f.write(body)
        cad_result, error = extract_cad(path=drawing_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertIn("형식: SolidWorks 도면(SLDDRW) 2D 도면", cad_result["llm_text"])
        remove_cad_work_dir(cad_result, self.settings)

    @unittest.skipUnless(HAS_WORKER, "CAD 워커 환경(.venv_cad) 없음")
    def test_worker_reads_rhino_compressed_bitmap(self):
        # [bong][2026-12-15] Rhino 5 : 비트맵 머리(40바이트) 뒤 몇 바이트 다음에 zlib 압축 화소
        import struct
        import zlib
        width, height = 80, 64
        pixels = bytearray()
        for row in range(height):
            for column in range(width):
                if column < width // 2:
                    pixels += bytes((200, 50, 50))   # 왼쪽 반 : 파랑(BGR)
                else:
                    pixels += bytes((40, 200, 40))   # 오른쪽 반 : 초록
        header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 0, 0, 0, 0)
        body = (b"3D Geometry File Format 50\x00" + b"\x00" * 64 + header + b"\x11" * 21
                + zlib.compress(bytes(pixels)) + b"\x00Teacup prototype for export customer\x00")
        rhino_path = os.path.join(self.input_dir, "cup.3dm")
        with open(rhino_path, "wb") as f:
            f.write(body)
        cad_result, error = extract_cad(path=rhino_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertEqual(cad_result["meta"]["program"], "Rhino 모델(3DM)")
        self.assertEqual(cad_result["meta"]["preview_size"], [80, 64])
        self.assertIn("Teacup prototype for export customer", cad_result["llm_text"])
        remove_cad_work_dir(cad_result, self.settings)

    @unittest.skipUnless(HAS_WORKER, "CAD 워커 환경(.venv_cad) 없음")
    def test_worker_errors_when_native_has_nothing(self):
        # [bong][2026-12-15] 미리보기도 글도 없는 파일(MicroStation V7 등) → 내보내기 안내 오류
        dgn_path = os.path.join(self.input_dir, "old.dgn")
        with open(dgn_path, "wb") as f:
            f.write(bytes(range(256)) * 8)
        cad_result, error = extract_cad(path=dgn_path, settings=self.settings)
        self.assertNotEqual(error, 0)
        self.assertIn("미리보기 그림도 글도 찾지 못했습니다", cad_result["error"])

    @unittest.skipUnless(HAS_WORKER, "CAD 워커 환경(.venv_cad) 없음")
    def test_worker_reads_creo_preview_and_filters_noise(self):
        # [bong][2026-12-15] Creo('#UGC' 머리, '.prt.3') : JPEG 미리보기 + 글. 경로 · 내부 이름 · 'PerUnitArea' 는 빠져야 함
        body = (b"#UGC:2 PART 1 \n"
                + b"DESCRIPTION\x00Turret mount bracket for launcher\x00"
                + b"C:\\Users\\hong\\Desktop\\secret_part.prt\x00"
                + b"PTC_MATERIAL_NAME\x00PerUnitAreaLength\x00TOL_FEAT - SF lcompare\x00"
                + b"\x00" * 32 + self.make_image_bytes("JPEG", (256, 256)) + b"\x00" * 32
                + self.make_image_bytes("JPEG", (40, 40)))
        creo_path = os.path.join(self.input_dir, "mount.prt.3")
        with open(creo_path, "wb") as f:
            f.write(body)
        cad_result, error = extract_cad(path=creo_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertEqual(cad_result["meta"]["program"], "Creo 부품(PRT)")
        self.assertEqual(cad_result["meta"]["preview_size"], [256, 256])
        text = cad_result["llm_text"]
        self.assertIn("Turret mount bracket for launcher", text)
        self.assertNotIn("hong", text)          # 파일 경로(사용자 이름) 빠짐
        self.assertNotIn("PerUnitArea", text)   # 'itar' 가 낱말 속에 든 것을 보안 표시로 잡지 않음
        self.assertNotIn("TOL_FEAT", text)      # 프로그램 내부 이름 빠짐
        remove_cad_work_dir(cad_result, self.settings)

    def test_worker_reads_stl_and_renders(self):
        cad_result, error = extract_cad(path=self.stl_path, settings=self.settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        self.assertEqual(cad_result["kind"], "3d")
        self.assertEqual(cad_result["content_chars"], 0)
        self.assertEqual(cad_result["meta"]["mesh_faces"], 2)
        self.assertTrue(os.path.exists(cad_result["image_path"]))

    def test_worker_reports_broken_file(self):
        broken_path = os.path.join(self.input_dir, "broken.dwg")
        with open(broken_path, "wb") as f:
            f.write(b"not a dwg file")
        cad_result, error = extract_cad(path=broken_path, settings=self.settings)
        self.assertNotEqual(error, 0)
        self.assertTrue(cad_result["error"])

    def test_classify_dxf_uses_llm_and_cleans_work_dir(self):
        fake_llm = FakeLlm()
        fake_vlm = FakeVlm()
        outcome, error_code, error_message = classify_cad(
            path=self.dxf_path, settings=self.settings, llm_classifier=fake_llm, vlm_classifier=fake_vlm,
        )
        self.assertEqual(error_code, "", error_message)
        self.assertEqual(outcome["label"], "critical")
        self.assertEqual(outcome["used"], ["llm"])
        self.assertEqual(fake_vlm.call_count, 0)
        self.assertIn("[CAD 파일] 형식: DXF 2D 도면", fake_llm.received_texts[0])
        self.assertEqual(os.listdir(self.tmp_dir), [])   # 작업 폴더가 지워졌는지

    def test_classify_stl_uses_vlm(self):
        fake_llm = FakeLlm()
        fake_vlm = FakeVlm()
        outcome, error_code, error_message = classify_cad(
            path=self.stl_path, settings=self.settings, llm_classifier=fake_llm, vlm_classifier=fake_vlm,
        )
        self.assertEqual(error_code, "", error_message)
        self.assertEqual(outcome["label"], "secure")
        self.assertEqual(outcome["used"], ["vlm"])
        self.assertEqual(fake_llm.received_texts, [])

    def test_classify_always_picks_stricter(self):
        self.settings["CAD"]["VLM_MODE"] = "always"
        fake_llm = FakeLlm()
        fake_vlm = FakeVlm()
        # 글에 CONFIDENTIAL 이 없는 DXF → LLM=open, VLM=secure → secure
        plain_dxf = SMALL_DXF.replace("CONFIDENTIAL - INTERNAL USE ONLY", "GENERAL ARRANGEMENT SHEET 1")
        plain_path = os.path.join(self.input_dir, "plain.dxf")
        with open(plain_path, "w", encoding="ascii") as f:
            f.write(plain_dxf)
        outcome, error_code, error_message = classify_cad(
            path=plain_path, settings=self.settings, llm_classifier=fake_llm, vlm_classifier=fake_vlm,
        )
        self.assertEqual(error_code, "", error_message)
        self.assertEqual(outcome["label"], "secure")
        self.assertEqual(sorted(outcome["used"]), ["llm", "vlm"])
        self.assertIn("더 엄한 secure", outcome["detail"])

    def test_classify_combined_sends_text_and_cad_rules(self):
        self.settings["CAD"]["VLM_MODE"] = "combined"
        military_dxf = SMALL_DXF.replace("DRAWING NO. A-101 PUMP HOUSING", "USE: MILITARY")
        military_path = os.path.join(self.input_dir, "military.dxf")
        with open(military_path, "w", encoding="ascii") as f:
            f.write(military_dxf)

        fake_llm = FakeLlm()
        fake_vlm = FakeVlm()
        outcome, error_code, error_message = classify_cad(
            path=military_path, settings=self.settings, llm_classifier=fake_llm, vlm_classifier=fake_vlm,
        )
        self.assertEqual(error_code, "", error_message)
        self.assertEqual(outcome["label"], "critical")
        self.assertEqual(outcome["used"], ["vlm_combined"])
        self.assertEqual(fake_llm.received_texts, [])          # LLM 은 안 씀
        context_text, rules_override, rules_title = fake_vlm.combined_calls[0]
        self.assertIn("[CAD 파일] 형식: DXF 2D 도면", context_text)   # 뽑은 글이 함께 감
        self.assertEqual(rules_override, ["CAD 규칙 1"])        # IMAGE_RULES 대신 CAD_RULES
        self.assertEqual(rules_title, "CAD 판단 규칙")
        self.assertIn("VLM 통합 판정", outcome["detail"])

    def test_classify_combined_falls_back_to_llm_when_vlm_fails(self):
        self.settings["CAD"]["VLM_MODE"] = "combined"

        class BrokenVlm(FakeVlm):
            def classify_image_with_rules(self, *args, **kwargs):
                return {"status": "error", "error": "VLM 응답의 후보 토큰에 A/B/C 가 없습니다"}

        fake_llm = FakeLlm()
        outcome, error_code, error_message = classify_cad(
            path=self.dxf_path, settings=self.settings, llm_classifier=fake_llm, vlm_classifier=BrokenVlm(),
        )
        self.assertEqual(error_code, "", error_message)
        self.assertEqual(outcome["used"], ["llm"])
        self.assertEqual(outcome["label"], "critical")   # 가짜 LLM: CONFIDENTIAL → critical

    def test_classify_passes_image_to_item_estimator(self):
        # [bong][2026-12-15] 세부 호수 추정기에 등급 · 글 · 미리보기 그림이 넘어가는지
        self.settings["CAD"]["VLM_MODE"] = "combined"
        military_dxf = SMALL_DXF.replace("DRAWING NO. A-101 PUMP HOUSING", "USE: MILITARY")
        military_path = os.path.join(self.input_dir, "military_item.dxf")
        with open(military_path, "w", encoding="ascii") as f:
            f.write(military_dxf)

        class FakeEstimator:
            def __init__(self):
                self.calls:list = []
            def estimate(self, grade, text, kind, image_b64=None, mime_type="image/png"):
                self.calls.append((grade, text, kind, image_b64))
                return {"status": "success", "summary": "2호 90%", "top_item": "2", "items": [{"item": "2", "prob": 0.9}]}

        estimator = FakeEstimator()
        outcome, error_code, error_message = classify_cad(
            path=military_path, settings=self.settings, llm_classifier=FakeLlm(), vlm_classifier=FakeVlm(),
            item_estimator=estimator,
        )
        self.assertEqual(error_code, "", error_message)
        grade, text, kind, image_b64 = estimator.calls[0]
        self.assertEqual(grade, "critical")
        self.assertIn("MILITARY", text)
        self.assertTrue(image_b64)                         # 작업 폴더를 지우기 전에 그림을 넘김
        self.assertEqual(outcome["item_estimate"]["top_item"], "2")

    def test_classify_without_models_is_model_error(self):
        outcome, error_code, error_message = classify_cad(
            path=self.dxf_path, settings=self.settings, llm_classifier=None, vlm_classifier=None,
        )
        self.assertEqual(error_code, "MODEL_ERROR")
        self.assertEqual(outcome, {})


#######################################################################################################
# 4) 서버 분기
#######################################################################################################
class CadDispatchTest(unittest.TestCase):

    def test_dwg_sent_as_document_goes_to_cad(self):
        called_paths:list = []

        def fake_classify_cad(request, request_id, start_time):
            called_paths.append(request.path)
            return "cad-response"

        original = app_module._classify_cad
        app_module._classify_cad = fake_classify_cad
        try:
            request = ClassifyRequest(source_type="document", path="/Volumes/데이터/a.dwg")
            response = app_module._classify_dispatch(request=request, request_id="r1", start_time=time.time())
            self.assertEqual(response, "cad-response")
            request = ClassifyRequest(source_type="cad", path="/Volumes/데이터/a.step")
            app_module._classify_dispatch(request=request, request_id="r2", start_time=time.time())
        finally:
            app_module._classify_cad = original

        self.assertEqual(called_paths, ["/Volumes/데이터/a.dwg", "/Volumes/데이터/a.step"])


if __name__ == "__main__":
    unittest.main()
