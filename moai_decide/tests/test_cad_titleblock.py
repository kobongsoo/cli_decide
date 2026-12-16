#----------------------------------------------------------------------
# MD-009 CAD 표제란 시험 — 표제란 영역 글 먼저(US0) · 표제란 크롭(US1) · 판독 근거(US2)
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_cad_titleblock -v
# - 출처 : specs/MD-009-cad-titleblock-crop/spec.md (수용 시나리오) · tasks.md T003
# - 주의 : 1) 계산 함수 · 서버 흐름 시험은 서버 파이썬(3.9)만으로 돈다.
#          2) 워커 시험(실제 도면 생성 → 워커 실행)은 .venv_cad 가 있어야 돌고, 없으면 건너뜀.
#          VLM · LLM 서버는 부르지 않는다 (가짜 분류기).
#----------------------------------------------------------------------

import base64
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src", "cad"))   # 워커 단독 모듈(cad_worker · cad_titleblock)

import cad_worker                                              # noqa: E402 (ezdxf 는 함수 안에서만 부르므로 3.9 에서도 불러짐)
from src.cad import cad_classifier as classifier_module        # noqa: E402
from src.cad.cad_classifier import accepts_keyword, cad_processing_info, judge_with_vlm_combined   # noqa: E402
from src.cad.cad_extractor import build_cad_config, extract_cad, normalize_titleblock_crop       # noqa: E402
from src.cad.cad_titleblock import (                           # noqa: E402
    candidate_regions, choose_candidate_by_ink, crop_pixel_size, group_titleblock_texts, normalize_crop_mode,
    ratio_to_image_region, robust_extents, texts_in_box,
)
from src.classifier.vlm_classifier import stitch_images_vertical   # noqa: E402
from src.classifier.vlm_prompt import build_titleblock_image_note, parse_titleblock_reading   # noqa: E402

WORKER_PYTHON = os.path.join(PROJECT_ROOT, ".venv_cad", "bin", "python")
HAS_WORKER = os.path.exists(WORKER_PYTHON)
SAMPLE_SCRIPT = os.path.join(PROJECT_ROOT, "tests", "make_cad_titleblock_samples.py")

A1_EXTENTS = (0.0, 0.0, 841.0, 594.0)   # A1 도면 범위 (mm)


#------------------------------------------------------------------
# 위치 있는 글 하나 (PositionedText)
#------------------------------------------------------------------
def positioned(text:str, x:float, y:float, source:str="TEXT") -> dict:
    return {"text": text, "x": x, "y": y, "source": source}


#------------------------------------------------------------------
# 작은 PNG(base64) 만들기 — 서버 파이썬의 PIL 사용
#------------------------------------------------------------------
def png_b64(width:int, height:int, color:str) -> str:
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


#######################################################################################################
# 1) 계산 함수 (cad_titleblock)
#######################################################################################################
class TitleblockGeometryTest(unittest.TestCase):

    def test_robust_extents_drops_far_garbage(self):
        # 도면틀 + 엔터티 30개 + 원점에서 아주 먼 점 하나 (Edge Case: 외곽 쓰레기 엔터티)
        boxes = [(0, 0, 841, 594)]
        for index in range(30):
            boxes.append((100 + index * 10, 100, 105 + index * 10, 105))
        boxes.append((100000, 100000, 100001, 100001))
        self.assertEqual(robust_extents(boxes=boxes), (0.0, 0.0, 841.0, 594.0))

    def test_robust_extents_keeps_all_when_few(self):
        boxes = [(0, 0, 10, 10), (1000, 1000, 1001, 1001)]   # 엔터티가 적으면 거르지 않음
        self.assertEqual(robust_extents(boxes=boxes), (0.0, 0.0, 1001.0, 1001.0))
        self.assertIsNone(robust_extents(boxes=[]))

    def test_candidate_order_and_boxes(self):   # FR-002 : 우하단 → 좌하단 → 하단 띠
        candidates = candidate_regions(extents=A1_EXTENTS)
        names = [candidate["name"] for candidate in candidates]
        self.assertEqual(names, ["bottom_right", "bottom_left", "bottom_band"])
        bottom_right = candidates[0]["box"]
        self.assertAlmostEqual(bottom_right[0], 841 * 0.7)
        self.assertAlmostEqual(bottom_right[3], 594 * 0.25)
        self.assertEqual(ratio_to_image_region(ratio=candidates[0]["ratio"]), [0.7, 0.75, 1.0, 1.0])

    def test_block_box_expands_candidate(self):
        # A3 도면(420mm)의 180mm 표제란 블록 → 우하단 30% 보다 넓음 → 블록 상자까지 넓힘
        extents = (0.0, 0.0, 420.0, 297.0)
        title_block_box = (230.0, 10.0, 410.0, 73.0)
        frame_block_box = (0.0, 0.0, 420.0, 297.0)   # 도면 전체를 감싼 블록은 쓰지 않음
        candidates = candidate_regions(extents=extents, block_boxes=[title_block_box, frame_block_box])
        self.assertAlmostEqual(candidates[0]["box"][0], 230.0)
        self.assertAlmostEqual(candidates[0]["box"][2], 420.0)   # 오른쪽은 원래 경계
        self.assertAlmostEqual(candidates[0]["ratio"][0], 230.0 / 420.0)

    def test_texts_in_box_reading_order_and_dedup(self):
        positions = [positioned("아래 줄", 700, 20), positioned("위 줄 오른쪽", 760, 60), positioned("위 줄 왼쪽", 700, 60),
                     positioned("아래 줄", 710, 20), positioned("밖", 100, 500)]
        found = texts_in_box(positions=positions, box=(588.7, 0, 841, 148.5))
        self.assertEqual(found, ["위 줄 왼쪽", "위 줄 오른쪽", "아래 줄"])

    def test_group_prefers_bottom_right(self):
        positions = [positioned("보안등급: 대외비", 700, 30, "ATTRIB"), positioned("메모", 100, 400)]
        texts, region = group_titleblock_texts(positions=positions, extents=A1_EXTENTS)
        self.assertEqual(texts, ["보안등급: 대외비"])
        self.assertEqual(region["name"], "bottom_right")

    def test_group_falls_back_to_bottom_left(self):
        positions = [positioned("도면번호: L-01", 60, 30), positioned("메모", 400, 400)]
        texts, region = group_titleblock_texts(positions=positions, extents=A1_EXTENTS)
        self.assertEqual(texts, ["도면번호: L-01"])
        self.assertEqual(region["name"], "bottom_left")

    def test_group_empty_when_no_text_in_candidates(self):   # US0 수용 4
        positions = [positioned("메모", 400, 400)]
        self.assertEqual(group_titleblock_texts(positions=positions, extents=A1_EXTENTS), ([], None))
        self.assertEqual(group_titleblock_texts(positions=[], extents=A1_EXTENTS), ([], None))
        self.assertEqual(group_titleblock_texts(positions=positions, extents=None), ([], None))

    def test_crop_pixel_size(self):
        # A1 · 300dpi : 1mm = 3000/841 px, 우하단 252.3×148.5mm → 약 900×530
        width_px, height_px = crop_pixel_size(extents=A1_EXTENTS, box=(588.7, 0, 841, 148.5), dpi=300, max_px=1600)
        self.assertEqual((width_px, height_px), (900, 530))
        # 긴 변 상한
        width_px, height_px = crop_pixel_size(extents=A1_EXTENTS, box=(0, 0, 841, 118.8), dpi=300, max_px=1600)
        self.assertEqual(width_px, 1600)
        # 아주 작은 도면도 긴 변 최소 256px
        width_px, height_px = crop_pixel_size(extents=A1_EXTENTS, box=(0, 0, 10, 5), dpi=300, max_px=1600)
        self.assertEqual(width_px, 256)

    def test_choose_candidate_by_ink(self):   # US1 수용 2 : 우하단 잉크가 모자라면 다음 후보
        candidates = [{"rank": 1, "name": "bottom_right", "ink_ratio": 0.005},
                      {"rank": 2, "name": "bottom_left", "ink_ratio": 0.06},
                      {"rank": 3, "name": "bottom_band", "ink_ratio": 0.04}]
        chosen, is_enough = choose_candidate_by_ink(candidates=candidates, min_ink=0.02)
        self.assertEqual((chosen["name"], is_enough), ("bottom_left", True))
        # 모두 모자라면 가장 많은 후보 + is_enough False
        for candidate in candidates:
            candidate["ink_ratio"] = candidate["ink_ratio"] / 10
        chosen, is_enough = choose_candidate_by_ink(candidates=candidates, min_ink=0.02)
        self.assertEqual((chosen["name"], is_enough), ("bottom_left", False))

    def test_normalize_crop_mode(self):
        for value, expected in [(True, "true"), (False, "false"), ("AUTO", "auto"), ("off", "false"), ("이상한 값", "auto")]:
            self.assertEqual(normalize_crop_mode(value), expected)
            self.assertEqual(normalize_titleblock_crop(value), expected)   # 서버 쪽 같은 규칙


#######################################################################################################
# 2) 판정 글 (cad_worker.build_llm_text · 글 위치 기록) — US0
#######################################################################################################
class _FakeDxf:
    # ezdxf 엔터티의 dxf 속성 흉내 (get 만)
    def __init__(self, values:dict):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


class _FakeEntity:
    def __init__(self, entity_type:str, values:dict, attribs:list=None):
        self.entity_type = entity_type
        self.dxf = _FakeDxf(values)
        self.attribs = attribs or []

    def dxftype(self):
        return self.entity_type

    def plain_text(self):
        return self.dxf.get("text", "")

    def virtual_entities(self):
        return []


class TextFirstTest(unittest.TestCase):

    def test_titleblock_texts_come_first_and_survive_truncation(self):   # US0 수용 1
        memo_texts = [f"메모 {index} " + "가" * 280 for index in range(12)]   # 3,000자 넘는 메모
        llm_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={"version": "AutoCAD 2018"},
                                                texts=memo_texts + ["보안등급: 대외비"], titleblock_texts=["보안등급: 대외비"])
        self.assertGreater(len(llm_text), 3000)
        self.assertIn("[표제란 영역 글]\n- 보안등급: 대외비", llm_text[:1500])   # 1500자로 잘려도 남음
        self.assertEqual(llm_text.count("보안등급: 대외비"), 1)                   # 같은 글을 두 번 넣지 않음
        self.assertIn("[도면 글]", llm_text)

        # 끄면(예전 모양) 표제란 글이 뒤로 밀려 잘림
        old_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={}, texts=memo_texts + ["보안등급: 대외비"])
        self.assertNotIn("대외비", old_text[:1500])
        self.assertIn("[도면 · 모델 속 글]", old_text)

    def test_memo_and_titleblock_are_separate_groups(self):   # US0 수용 2
        llm_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={},
                                                texts=["대외비 아님 — 공개 가능", "보안등급: 공개"], titleblock_texts=["보안등급: 공개"])
        titleblock_part, drawing_part = llm_text.split("[도면 글]")
        self.assertIn("보안등급: 공개", titleblock_part)
        self.assertNotIn("대외비 아님", titleblock_part)
        self.assertIn("대외비 아님 — 공개 가능", drawing_part)

    def test_no_group_keeps_old_shape(self):   # US0 수용 4 (회귀 없음)
        new_text, new_chars = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={}, texts=["A-101"], titleblock_texts=[])
        old_text, old_chars = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={}, texts=["A-101"])
        self.assertEqual((new_text, new_chars), (old_text, old_chars))

    def test_attrib_position_falls_back_to_block_insert(self):   # US0 수용 3
        with_point = _FakeEntity("ATTRIB", {"tag": "보안등급", "text": "대외비", "insert": (700.0, 30.0)})
        without_point = _FakeEntity("ATTRIB", {"tag": "도면번호", "text": "C-09"})
        insert = _FakeEntity("INSERT", {"insert": (650.0, 10.0)}, attribs=[with_point, without_point])
        texts:list = []
        positions:list = []
        cad_worker.collect_dxf_entity_text(entity=insert, texts=texts, seen=set(), max_items=300, positions=positions)
        self.assertEqual(texts, ["보안등급: 대외비", "도면번호: C-09"])
        self.assertEqual(positions[0], {"text": "보안등급: 대외비", "x": 700.0, "y": 30.0, "source": "ATTRIB"})
        self.assertEqual((positions[1]["x"], positions[1]["y"]), (650.0, 10.0))   # 속성 위치가 없으면 블록 삽입점

    def test_positions_only_for_drawn_space(self):
        # positions=None 이면(그리지 않는 공간) 위치를 기록하지 않음
        texts:list = []
        cad_worker.collect_dxf_entity_text(entity=_FakeEntity("TEXT", {"text": "배치 글", "insert": (1.0, 2.0)}),
                                           texts=texts, seen=set(), max_items=300, positions=None)
        self.assertEqual(texts, ["배치 글"])


#######################################################################################################
# 3) 서버 쪽 : 설정 · processing · VLM 다중 그림 · 판독 (가짜 분류기)
#######################################################################################################
class _FakePolicy:
    cad_rules = ["CAD 규칙 1"]
    image_rules = []


class _FakeMultiImageVlm:
    # 새 인자(extra_images · image_note)를 받는 VLM 분류기 흉내
    def __init__(self):
        self.policy = _FakePolicy()
        self.calls:list = []
        self.read_calls:int = 0

    def classify_image_with_rules(self, image_b64, mime_type, context_text="", rules_override=None,
                                  rules_title="이미지 판단 규칙", extra_images=None, image_note=""):
        self.calls.append({"extra_images": extra_images, "image_note": image_note, "context_text": context_text})
        return {"status": "success", "label": "critical", "code": "C", "confidence": 0.9,
                "probs": {"critical": 0.9, "secure": 0.05, "open": 0.05}}

    def read_titleblock(self, image_b64, mime_type="image/png"):
        self.read_calls += 1
        return {"status": "success", "fields_text": "기관: 제00군수사령부 / 보안 표시: 군사Ⅱ급 비밀", "field_count": 2,
                "elapsed_sec": 0.5}


class _FakeOldVlm:
    # 새 인자를 모르는 예전 분류기 흉내
    def __init__(self):
        self.policy = _FakePolicy()
        self.call_count:int = 0

    def classify_image_with_rules(self, image_b64, mime_type, context_text="", rules_override=None, rules_title=""):
        self.call_count += 1
        return {"status": "success", "label": "open", "code": "O", "confidence": 0.9,
                "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9}}


class ServerSideTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="cad_tb_")
        self.preview_path = os.path.join(self.work_dir, "preview.png")
        self.crop_path = os.path.join(self.work_dir, "titleblock.png")
        for path, color in [(self.preview_path, "white"), (self.crop_path, "gray")]:
            with open(path, "wb") as f:
                f.write(base64.b64decode(png_b64(40, 30, color)))

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_build_cad_config_titleblock_defaults(self):   # FR-004
        cad_cfg = build_cad_config(settings={"CAD": {}})
        self.assertEqual(cad_cfg["titleblock_crop"], "auto")
        self.assertTrue(cad_cfg["titleblock_text_first"])
        self.assertEqual((cad_cfg["titleblock_dpi"], cad_cfg["titleblock_max_px"]), (300, 1600))
        self.assertEqual((cad_cfg["titleblock_auto_max_texts"], cad_cfg["titleblock_auto_min_ink"]), (2, 0.02))
        cad_cfg = build_cad_config(settings={"CAD": {"TITLEBLOCK_CROP": False, "TITLEBLOCK_TEXT_FIRST": False}})
        self.assertEqual(cad_cfg["titleblock_crop"], "false")
        self.assertFalse(cad_cfg["titleblock_text_first"])

    def test_processing_info_crop_and_skip(self):   # FR-005 · US1 수용 1a · 1b
        cropped = cad_processing_info({"format": "dxf", "kind": "2d", "titleblock": {
            "text_count": 0, "crop": True, "crop_reason": "no_text_high_ink", "crop_region": [0.7, 0.75, 1.0, 1.0],
            "crop_ink_ratio": 0.07, "crop_candidate_name": "bottom_right"}})
        self.assertEqual(cropped["titleblock_crop_reason"], "no_text_high_ink")
        self.assertEqual(cropped["titleblock_region"], [0.7, 0.75, 1.0, 1.0])
        skipped = cad_processing_info({"format": "dxf", "kind": "2d", "titleblock": {
            "text_count": 14, "crop": False, "crop_reason": "text_available", "text_region": [0.55, 0.75, 1.0, 1.0]}})
        self.assertEqual(skipped["titleblock_crop_skipped"], "text_available")
        self.assertFalse(skipped["titleblock_crop"])
        self.assertNotIn("titleblock_crop", cad_processing_info({"format": "stl", "kind": "3d"}))   # 3D 는 표제란 없음

    def test_combined_sends_second_image_when_supported(self):   # FR-003
        fake_vlm = _FakeMultiImageVlm()
        judgement, failure = judge_with_vlm_combined(
            vlm_classifier=fake_vlm, image_path=self.preview_path, llm_text="[CAD 파일]", max_chars=1500,
            extra_image_paths=[self.crop_path], image_note=build_titleblock_image_note(region_name="bottom_right"))
        self.assertEqual(failure, "")
        self.assertEqual(judgement["images"], 2)
        self.assertEqual(len(fake_vlm.calls[0]["extra_images"]), 1)
        self.assertIn("두 번째 그림은 표제란 후보 영역(오른쪽 아래)", fake_vlm.calls[0]["image_note"])

    def test_combined_skips_second_image_for_old_classifier(self):
        fake_vlm = _FakeOldVlm()
        self.assertFalse(accepts_keyword(function=fake_vlm.classify_image_with_rules, keyword="extra_images"))
        judgement, failure = judge_with_vlm_combined(
            vlm_classifier=fake_vlm, image_path=self.preview_path, llm_text="[CAD 파일]", max_chars=1500,
            extra_image_paths=[self.crop_path], image_note="안내")
        self.assertEqual((failure, judgement["images"], fake_vlm.call_count), ("", 1, 1))

    def test_classify_cad_with_crop_reads_titleblock(self):   # US1 수용 1 · US2
        cad_result = {"status": "success", "format": "dxf", "kind": "2d", "texts": [], "content_chars": 0,
                      "llm_text": "[CAD 파일] 형식: DXF 2D 도면", "image_path": self.preview_path, "work_dir": "",
                      "meta": {}, "titleblock_image_path": self.crop_path,
                      "titleblock": {"text_count": 0, "crop": True, "crop_reason": "no_text_high_ink",
                                     "crop_region": [0.7, 0.75, 1.0, 1.0], "crop_ink_ratio": 0.07,
                                     "crop_candidate_name": "bottom_right", "crop_candidate_name_ko": "오른쪽 아래"}}
        fake_vlm = _FakeMultiImageVlm()
        saved = (classifier_module.extract_cad, classifier_module.remove_cad_work_dir)
        classifier_module.extract_cad = lambda path, settings: (cad_result, 0)
        classifier_module.remove_cad_work_dir = lambda cad_result, settings: None
        try:
            outcome, error_code, _ = classifier_module.classify_cad(
                path="/a/도면.dxf", settings={"CAD": {"VLM_MODE": "combined"}}, llm_classifier=None, vlm_classifier=fake_vlm)
        finally:
            classifier_module.extract_cad, classifier_module.remove_cad_work_dir = saved
        self.assertEqual(error_code, "")
        self.assertEqual(len(fake_vlm.calls[0]["extra_images"]), 1)   # VLM 요청에 그림 2장
        self.assertIn("표제란 판독: 기관: 제00군수사령부 / 보안 표시: 군사Ⅱ급 비밀", outcome["detail"])
        self.assertIn("표제란 확대 그림(오른쪽 아래, no_text_high_ink)을 함께 봄", outcome["detail"])
        self.assertTrue(outcome["cad"]["titleblock_crop_used"])
        self.assertEqual(outcome["cad"]["titleblock_reading"], "기관: 제00군수사령부 / 보안 표시: 군사Ⅱ급 비밀")

        # 판독을 끄면 VLM 판독을 부르지 않음
        classifier_module.extract_cad = lambda path, settings: (cad_result, 0)
        classifier_module.remove_cad_work_dir = lambda cad_result, settings: None
        try:
            outcome, _, _ = classifier_module.classify_cad(
                path="/a/도면.dxf", settings={"CAD": {"VLM_MODE": "combined", "TITLEBLOCK_READ": False}},
                llm_classifier=None, vlm_classifier=fake_vlm)
        finally:
            classifier_module.extract_cad, classifier_module.remove_cad_work_dir = saved
        self.assertEqual(fake_vlm.read_calls, 1)
        self.assertNotIn("표제란 판독", outcome["detail"])

    def test_parse_titleblock_reading(self):
        fields_text, count = parse_titleblock_reading("기관: ○○방산 / 부서: 없음 / 도면명: 브래킷 / 도번: 없음 / 작성자: 없음 / 보안 표시: 대외비")
        self.assertEqual((fields_text, count), ("기관: ○○방산 / 도면명: 브래킷 / 보안 표시: 대외비", 3))
        self.assertEqual(parse_titleblock_reading("기관: 없음\n보안 표시: 없음"), ("", 0))   # 판독 불가

    def test_stitch_images_vertical(self):   # 다중 그림을 못 받는 VLM 서버용 대체 경로
        from PIL import Image
        stitched = stitch_images_vertical(images=[(png_b64(100, 50, "white"), "image/png"), (png_b64(60, 40, "gray"), "image/png")])
        with Image.open(io.BytesIO(base64.b64decode(stitched))) as image:
            self.assertEqual(image.size, (100, 50 + 8 + 40))


#######################################################################################################
# 4) 워커 전체 흐름 (.venv_cad 필요) — 실제 도면을 만들어 워커로 돌림
#######################################################################################################
@unittest.skipUnless(HAS_WORKER, ".venv_cad 가 없어 표제란 워커 시험을 건너뜀")
class TitleblockWorkerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.sample_dir = tempfile.mkdtemp(prefix="cad_tb_samples_")
        subprocess.run([WORKER_PYTHON, "-I", SAMPLE_SCRIPT, cls.sample_dir], capture_output=True, check=True)
        # 왼쪽 아래 표제란(글자 분해) 도면 하나 더 (US1 수용 2)
        script = (
            "import sys; sys.path.insert(0, sys.argv[2]); import make_cad_titleblock_samples as m\n"
            "doc, msp = m.new_document(); m.draw_body(msp, neutral_notes=False)\n"
            "m.put_rect(msp, 10, 10, 180, 63, layer='TITLE')\n"
            "m.put_styled_text(msp, '보안등급 대외비 군사용', 15, 30, 3.5, 'explode', layer='TITLE')\n"
            "m.put_styled_text(msp, '도면명 ○○ 발사관 지지대', 15, 45, 3.5, 'explode', layer='TITLE')\n"
            "doc.saveas(sys.argv[1])\n"
        )
        cls.left_path = os.path.join(cls.sample_dir, "L01_left.dxf")
        subprocess.run([WORKER_PYTHON, "-I", "-c", script, cls.left_path, os.path.join(PROJECT_ROOT, "tests")],
                       capture_output=True, check=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.sample_dir, ignore_errors=True)

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="cad_tb_work_")
        self.settings = {"CAD": {"TMP_DIR": self.tmp_dir, "VLM_MODE": "combined"}}

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def run_worker(self, file_name:str, **cad_overrides) -> dict:
        settings = {"CAD": dict(self.settings["CAD"], **cad_overrides)}
        path = file_name if os.path.isabs(file_name) else os.path.join(self.sample_dir, file_name)
        cad_result, error = extract_cad(path=path, settings=settings)
        self.assertEqual(error, 0, cad_result.get("error"))
        return cad_result

    def test_exploded_titleblock_crops_in_auto(self):   # US1 수용 1b
        cad_result = self.run_worker("E01_C_turret.dxf")
        titleblock = cad_result["titleblock"]
        self.assertEqual(titleblock["text_count"], 0)              # 분해 글자는 글로 안 나옴
        self.assertTrue(titleblock["crop"])
        self.assertEqual(titleblock["crop_reason"], "no_text_high_ink")
        self.assertEqual(titleblock["crop_region"], [0.7, 0.75, 1.0, 1.0])
        self.assertTrue(os.path.exists(cad_result["titleblock_image_path"]))
        self.assertLessEqual(max(titleblock["crop_size_px"]), 1600)
        self.assertGreater(titleblock["crop_size_px"][0], 800)     # 미리보기(약 360px)보다 2배 넘게 큼

    def test_image_and_hatch_titleblocks_crop_in_auto(self):
        for file_name in ["I01_C_turret.dxf", "H03_S_hinge.dxf"]:
            titleblock = self.run_worker(file_name)["titleblock"]
            self.assertEqual(titleblock["crop_reason"], "no_text_high_ink", file_name)

    def test_text_titleblock_skips_crop_in_auto(self):   # US1 수용 1a · SC-001 대조군
        cad_result = self.run_worker("P01_C_turret.dxf")
        titleblock = cad_result["titleblock"]
        self.assertFalse(titleblock["crop"])
        self.assertEqual(titleblock["crop_reason"], "text_available")
        self.assertEqual(cad_result["titleblock_image_path"], "")
        self.assertIn("보안등급: 군사Ⅱ급 비밀", titleblock["texts"])

    def test_forced_and_off_modes(self):
        self.assertEqual(self.run_worker("P01_C_turret.dxf", TITLEBLOCK_CROP=True)["titleblock"]["crop_reason"], "forced")
        off = self.run_worker("E01_C_turret.dxf", TITLEBLOCK_CROP="false")
        self.assertEqual((off["titleblock"]["crop"], off["titleblock"]["crop_reason"]), (False, "off"))

    def test_left_titleblock_uses_next_candidate(self):   # US1 수용 2
        titleblock = self.run_worker(self.left_path)["titleblock"]
        self.assertTrue(titleblock["crop"])
        self.assertEqual(titleblock["crop_candidate_name"], "bottom_left")

    def test_long_memo_titleblock_first(self):   # US0 수용 1 · SC-000
        cad_result = self.run_worker("M01_긴메모_C_turret.dxf")
        # [bong][2026-12-16] MD-010 : 워커가 판정 글을 LIMITS.MAX_DOC_CHARS(1500)에 맞춰 조립하므로 '2000자 넘음' 대신 '잘렸음' 을 봄
        self.assertTrue(cad_result["llm_text_truncated"])
        self.assertLessEqual(len(cad_result["llm_text"]), 1500)
        head = cad_result["llm_text"][:1500]
        self.assertIn("[표제란 영역 글]", head)
        self.assertIn("보안등급: 군사Ⅱ급 비밀", head)
        self.assertNotIn("일반 사항", cad_result["llm_text"].split("[도면 글]")[0])   # 메모는 표제란 묶음에 안 들어감

        old = self.run_worker("M01_긴메모_C_turret.dxf", TITLEBLOCK_TEXT_FIRST=False)
        # [bong][2026-12-16] MD-010 : 끄면 [표제란 영역 글] 절은 없지만, 보안 표시는 이제 [표시 신호] 절로 맨 앞에 남는다
        #   => 예전 단언 '끄면 1500자 안에 없음' 은 MD-010 의도(표시 신호 맨 앞)와 맞지 않아 바꿈
        self.assertNotIn("[표제란 영역 글]", old["llm_text"])
        self.assertIn("[표시 신호]", old["llm_text"][:300])
        self.assertIn("군사Ⅱ급 비밀", old["llm_text"][:1500])

    def test_3d_has_no_titleblock(self):   # US1 수용 3
        stl_path = os.path.join(self.sample_dir, "small.stl")
        with open(stl_path, "w", encoding="ascii") as f:
            f.write("solid t\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid t\n")
        cad_result = self.run_worker(stl_path)
        self.assertEqual(cad_result["titleblock"], {})
        self.assertEqual(cad_result["titleblock_image_path"], "")


if __name__ == "__main__":
    unittest.main()
