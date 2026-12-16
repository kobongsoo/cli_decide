#----------------------------------------------------------------------
# MD-010 CAD 표시(마킹) 신호 시험 — 사전 대조 · 부정 표현 · markings · 판정 글 조립 순서와 몫 · 근거 · 트리아지
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_cad_markings -v
# - 출처 : specs/MD-010-cad-markings/spec.md (수용 시나리오 · SC-001 · SC-003 · SC-005) · tasks.md T003
# - 주의 : 1) 계산 함수 · 서버 흐름 시험은 서버 파이썬(3.9)만으로 돈다 (VLM · LLM 서버를 부르지 않음, 가짜 분류기).
#          2) 워커 시험(시험 DXF 생성 → 워커 실행)은 .venv_cad 가 있어야 돌고, 없으면 건너뜀.
#          3) SC-003 부정 · 긍정 시험 글 40개는 구현자(Claude)가 만들었다 (시험지 = 학습지 위험 → 결과는 잠정).
#----------------------------------------------------------------------

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src", "cad"))   # 워커 단독 모듈(cad_worker · cad_markings)

import cad_worker                                              # noqa: E402 (ezdxf 는 함수 안에서만 부르므로 3.9 에서도 불러짐)
from cad_markings import (                                     # noqa: E402
    build_markings_lines, build_markings_rationale, extract_markings, fit_section, match_text,
    normalize_keywords, normalize_marking_config, normalize_negations,
)
from src.cad import cad_classifier as classifier_module        # noqa: E402
from src.cad.cad_classifier import cad_processing_info, resolve_marking_config   # noqa: E402
from src.cad.cad_extractor import build_cad_config, extract_cad   # noqa: E402
from src.policy.policy_loader import load_policy, normalize_marking_keywords   # noqa: E402
from src.policy.policy_version import PolicyRegistry           # noqa: E402
from src.server.triage import (                                # noqa: E402
    REASON_MARKING_NOT_SUPPORTED, REVIEW_REASONS_BY_RISK, decide_review_status,
)

WORKER_PYTHON = os.path.join(PROJECT_ROOT, ".venv_cad", "bin", "python")
HAS_WORKER = os.path.exists(WORKER_PYTHON)
SAMPLE_SCRIPT = os.path.join(PROJECT_ROOT, "tests", "make_cad_marking_samples.py")
POLICY_PATH = os.path.join(PROJECT_ROOT, "config", "cso_policy.yaml")

# 확신 높은 O 판정 확률 (트리아지 다른 규칙에 걸리지 않게)
SURE_OPEN_PROBS:dict = {"critical": 0.01, "secure": 0.02, "open": 0.97}
SURE_CRITICAL_PROBS:dict = {"critical": 0.97, "secure": 0.02, "open": 0.01}
NO_SAMPLE_TRIAGE:dict = {"SAMPLE_RATE": 0.0}   # 표본 점검으로 검토에 가지 않게

#==============================================================
# SC-003 시험 글 — 부정 20 (한국어 12 · 영문 8), 긍정 20
#==============================================================
NEGATED_SENTENCES:list = [
    # 한국어 12
    "본 도면은 대외비 아님",
    "비밀 해제 2025.01",
    "보안등급: 대외비 해제",
    "대외비 비해당",
    "군사기밀 해제 (2024.12.31 기준)",
    "영업비밀 아님 — 공개 카탈로그용",
    "대외비 문서 아님",
    "기밀 해제됨",
    "사내한 제외",
    "내부용 아님, 외부 배포 가능",
    "반출금지 해지",
    "대외비 공개 가능 (홍보팀 승인)",
    # 영문 8
    "NOT CLASSIFIED",
    "NON-CONFIDENTIAL",
    "NO ITAR CONTENT",
    "ITAR: NO",
    "EXPORT CONTROLLED: NO",
    "THIS DRAWING IS NOT CONFIDENTIAL",
    "NOT PROPRIETARY - FOR PUBLIC RELEASE",
    "SECRET = NO",
]
POSITIVE_SENTENCES:list = [
    # 한국어 12
    "보안등급: 대외비",
    "군사Ⅱ급 비밀",
    "대외비이므로 공개 아님",
    "영업비밀 — 외부 반출 금지",
    "사내한 (출시 전)",
    "내부용 자료",
    "대외비 문서",
    "반출금지",
    "기밀 표시 도면",
    "공개가 아니라 대외비임",
    "군사기밀 보호 대상",
    "2급비밀",
    # 영문 8
    "CONFIDENTIAL - NOT FOR RELEASE",
    "ITAR CONTROLLED",
    "DWG NO. ITAR-123",
    "PART NO ITAR-77",
    "EXPORT CONTROLLED - EAR99",
    "COMPANY PROPRIETARY",
    "DO NOT DISTRIBUTE",
    "SECRET",
]


#------------------------------------------------------------------
# 기본 사전 설정 (정책 파일과 같은 값)
#------------------------------------------------------------------
def policy_config() -> dict:
    policy, error = load_policy(POLICY_PATH)
    assert error == 0, f'policy load failed'
    return normalize_marking_config(policy.cad_marking_config())


#######################################################################################################
# 1) 사전 대조 · 부정 표현 (US2, SC-003)
#######################################################################################################
class KeywordMatchTest(unittest.TestCase):

    def setUp(self):
        self.config = policy_config()

    def test_sc003_negated_sentences(self):   # SC-003 : 부정 20 → negated 100%
        wrong:list = []
        for sentence in NEGATED_SENTENCES:
            positives, negatives = match_text(text=sentence, config=self.config)
            if positives or not negatives:
                wrong.append(sentence)
        self.assertEqual(wrong, [])
        self.assertEqual(len(NEGATED_SENTENCES), 20)

    def test_sc003_positive_sentences(self):   # SC-003 : 긍정 20 → negated 오분류 0
        wrong:list = []
        for sentence in POSITIVE_SENTENCES:
            positives, negatives = match_text(text=sentence, config=self.config)
            if negatives or not positives:
                wrong.append(sentence)
        self.assertEqual(wrong, [])
        self.assertEqual(len(POSITIVE_SENTENCES), 20)

    def test_word_boundary_blocks_partial_match(self):   # Edge Case · US2 수용 3
        for text in ["SECRETARY", "UNCLASSIFIED", "GEAR BOX", "기밀성 확보", "비밀번호 변경", "DECLASSIFIED"]:
            positives, negatives = match_text(text=text, config=self.config)
            self.assertEqual((positives, negatives), ([], []), text)

    def test_underscore_is_boundary_and_longest_wins(self):
        positives, _ = match_text(text="ITAR_CONTROLLED", config=self.config)
        self.assertEqual([item["word"] for item in positives], ["ITAR"])
        positives, _ = match_text(text="군사기밀", config=self.config)
        self.assertEqual([item["word"] for item in positives], ["군사기밀"])   # 안의 '군사' · '기밀' 은 따로 안 셈
        positives, _ = match_text(text="TOP SECRET", config=self.config)
        self.assertEqual([item["word"] for item in positives], ["TOP SECRET"])

    def test_negation_does_not_cross_clause(self):
        # 쉼표 뒤 다른 구절의 부정어는 잡지 않음
        positives, negatives = match_text(text="대외비, 공개 문서 아님", config=self.config)
        self.assertEqual((len(positives), negatives), (1, []))

    def test_old_string_list_and_review_flag(self):   # T002
        keywords = normalize_marking_keywords(["대외비", {"word": "CONFIDENTIAL", "grade": "S", "review": False},
                                               {"word": "X", "grade": "Q"}])
        self.assertEqual(keywords[0], {"word": "대외비", "grade": "C", "review": True})
        self.assertEqual(keywords[1], {"word": "CONFIDENTIAL", "grade": "S", "review": False})
        self.assertEqual(keywords[2]["grade"], "C")   # 모르는 등급은 C
        self.assertEqual(normalize_keywords(["ITAR", "itar"]), [{"word": "ITAR", "grade": "C", "review": True}])   # 같은 낱말은 하나

    def test_yaml_false_no_becomes_word(self):
        negations = normalize_negations(["아님", False])   # 따옴표 없는 NO 를 YAML 이 false 로 읽은 경우
        self.assertEqual(negations[1], {"word": "NO", "side": "before"})
        self.assertEqual(negations[0]["side"], "after")


#######################################################################################################
# 2) markings 만들기 (US1 · US2 수용 4)
#######################################################################################################
class ExtractMarkingsTest(unittest.TestCase):

    def setUp(self):
        self.config = policy_config()

    def test_three_sources(self):   # US1 Independent Test (DXF 3건 내용과 같음)
        meta = {
            "layers": ["ITAR_CONTROLLED", "DIM"],
            "blocks": ["TITLE_BLOCK"],
            "attributes": [{"tag": "SECURITY", "value": "대외비"}],
            "xrefs": [{"name": "MISSILE_ASSY", "path": "\\\\server\\defense\\missile_assy.dwg"}],
        }
        markings = extract_markings(meta=meta, texts=["SECURITY: 대외비", "BRACKET"], titleblock_texts=[], config=self.config)
        self.assertEqual(markings["layers_flagged"], ["ITAR_CONTROLLED"])
        self.assertEqual(markings["attr_tags_flagged"], [{"tag": "SECURITY", "value": "대외비"}])
        self.assertEqual(markings["xrefs"][0]["name"], "MISSILE_ASSY")
        wheres:list = []
        for found in markings["keywords_found"]:
            wheres.append(found["where"])
        self.assertEqual(sorted(wheres), ["레이어", "블록 속성", "외부 참조"])   # 'SECURITY: 대외비' 글은 속성으로 이미 셈
        self.assertEqual(markings["marking_grade"], "C")
        self.assertEqual(markings["review_grade"], "C")

    def test_review_false_keyword_excluded_from_review_grade(self):   # Edge Case (템플릿 표시)
        config = normalize_marking_config({"keywords": [{"word": "CONFIDENTIAL", "grade": "S", "review": False}]})
        markings = extract_markings(meta={"layers": ["CONFIDENTIAL_DIM"]}, texts=[], titleblock_texts=[], config=config)
        self.assertEqual((markings["marking_grade"], markings["review_grade"]), ("S", None))

    def test_conflict_positive_and_negated(self):   # US2 수용 4
        markings = extract_markings(meta={}, texts=["본 도면은 대외비 아님"], titleblock_texts=["보안: 대외비"],
                                    config=self.config)
        self.assertEqual(len(markings["keywords_found"]), 1)
        self.assertEqual(markings["keywords_found"][0]["where"], "표제란")
        self.assertEqual(len(markings["negated"]), 1)
        self.assertEqual(markings["marking_grade"], "C")   # 긍정이 남음 (보수적)
        parts = build_markings_rationale(markings=markings, judged_code="O")
        self.assertIn("표시 신호 충돌: 긍정 1 · 부정 1", parts)

    def test_negated_only_has_no_grade(self):   # US2 수용 1
        markings = extract_markings(meta={}, texts=["본 도면은 대외비 아님"], titleblock_texts=[], config=self.config)
        self.assertEqual(markings["keywords_found"], [])
        self.assertIsNone(markings["marking_grade"])
        self.assertEqual(markings["negated"][0]["text"], "대외비 아님")
        lines = build_markings_lines(markings=markings)
        self.assertEqual(lines, ["- (부정) 대외비 아님 — 도면 글"])   # US2 수용 5

    def test_step_security_and_native_properties(self):
        meta = {"security_classification": ["confidential"], "properties": {"keywords": "ITAR export"}}
        markings = extract_markings(meta=meta, texts=["보안 분류: confidential"], titleblock_texts=[], config=self.config)
        self.assertEqual(markings["step_security"], ["confidential"])
        wheres = sorted(found["where"] for found in markings["keywords_found"])   # 출처 이름만 모음
        self.assertEqual(wheres, ["STEP 보안분류", "상용 원본 속성"])
        # 'unclassified' 는 워커가 '… (비밀 아님 · 공개 등급)' 으로 바꿔 줌 → 부정
        markings = extract_markings(meta={"security_classification": ["unclassified (비밀 아님 · 공개 등급)"]},
                                    texts=[], titleblock_texts=[], config=self.config)
        self.assertIsNone(markings["marking_grade"])

    def test_empty_keyword_list_turns_off(self):
        config = normalize_marking_config({"keywords": []})
        markings = extract_markings(meta={"layers": ["ITAR_X"]}, texts=["대외비"], titleblock_texts=[], config=config)
        self.assertEqual((markings["keywords_found"], markings["negated"]), ([], []))


#######################################################################################################
# 3) 판정 글 조립 순서 · 몫 (FR-004, SC-005)
#######################################################################################################
class LlmTextBudgetTest(unittest.TestCase):

    BUDGET:dict = {"max_chars": 1500, "markings_chars": 300, "markings_lines": 10, "titleblock_chars": 600}

    def setUp(self):
        self.config = policy_config()

    def test_order_markings_titleblock_drawing(self):   # FR-004
        markings = extract_markings(meta={"layers": ["ITAR_CONTROLLED"]}, texts=["메모 대외비 아님"],
                                    titleblock_texts=["보안: 일반"], config=self.config)
        llm_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={"layers": ["ITAR_CONTROLLED"]},
                                                texts=["메모 대외비 아님", "보안: 일반"], titleblock_texts=["보안: 일반"],
                                                markings=markings, budget=self.BUDGET)
        marking_at = llm_text.index("[표시 신호]")
        titleblock_at = llm_text.index("[표제란 영역 글]")
        drawing_at = llm_text.index("[도면 글]")
        self.assertLess(marking_at, titleblock_at)
        self.assertLess(titleblock_at, drawing_at)
        self.assertIn("- 레이어: ITAR_CONTROLLED (C)", llm_text)
        self.assertIn("- (부정) 대외비 아님 — 도면 글", llm_text)

    def test_sc005_long_drawing_keeps_markings_and_titleblock(self):   # SC-005
        memo_texts = [f"메모 {index} " + "가" * 280 for index in range(12)]   # 3,000자 넘음
        titleblock_texts = ["기관: ○○방산", "도면명: 받침판", "보안: 대외비"]
        meta = {"layers": ["EXPORT_CONTROL"], "attributes": [{"tag": "보안", "value": "대외비"}]}
        markings = extract_markings(meta=meta, texts=memo_texts, titleblock_texts=titleblock_texts, config=self.config)
        report:dict = {}
        llm_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta=meta, texts=memo_texts + titleblock_texts,
                                                titleblock_texts=titleblock_texts, markings=markings,
                                                budget=self.BUDGET, report=report)
        self.assertLessEqual(len(llm_text), 1500)
        self.assertTrue(report["truncated"])
        self.assertIn("- 레이어: EXPORT_CONTROL (C)", llm_text)
        for text in titleblock_texts:
            self.assertIn(f"- {text}", llm_text)
        self.assertEqual(report.get("markings_hidden", 0), 0)
        self.assertEqual(report.get("titleblock_hidden", 0), 0)

    def test_markings_overflow_keeps_higher_grade_first(self):   # Edge Case : 상한을 넘으면 등급 높은 표시부터
        meta = {"layers": [f"CONFIDENTIAL_{index}" for index in range(15)] + ["ITAR_MAIN"]}
        markings = extract_markings(meta=meta, texts=[], titleblock_texts=[], config=self.config)
        report:dict = {}
        llm_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta=meta, texts=[],
                                                markings=markings, budget=self.BUDGET, report=report)
        section = llm_text.split("\n[표제란 영역 글]")[0].split("판:")[0]
        marking_lines = [line for line in section.split("\n") if line.startswith("- ")]   # 절 안 줄만
        self.assertEqual(marking_lines[0], "- 레이어: ITAR_MAIN (C)")        # C 가 맨 앞
        self.assertTrue(marking_lines[-1].startswith("- …외 "))
        self.assertLessEqual(len(marking_lines) - 1, 10)                     # 최대 10줄
        marking_section = llm_text[:llm_text.index("\n레이어 이름:")]
        self.assertLessEqual(len(marking_section.split("\n", 1)[1]), 300)  # 머리말 줄 빼고 300자 안
        self.assertGreater(report["markings_hidden"], 0)

    def test_leftover_passes_to_titleblock(self):   # 남은 몫은 다음 절로
        titleblock_texts = [f"칸 {index}: " + "나" * 60 for index in range(12)]   # 약 800자 > 600
        llm_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={}, texts=titleblock_texts,
                                                titleblock_texts=titleblock_texts, markings=None, budget=self.BUDGET)
        titleblock_part = llm_text.split("[도면 글]")[0]
        self.assertIn("칸 11:", titleblock_part)   # 표시 신호가 없어 300자를 더 받아 모두 들어감

    def test_titleblock_overflow_goes_to_drawing_text(self):
        titleblock_texts = [f"칸 {index}: " + "다" * 90 for index in range(12)]   # 약 1,200자 > 600+300
        llm_text, _ = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={}, texts=titleblock_texts,
                                                titleblock_texts=titleblock_texts, budget=self.BUDGET)
        titleblock_part, drawing_part = llm_text.split("[도면 글]")
        self.assertIn("…외 ", titleblock_part)
        self.assertNotIn("칸 11:", titleblock_part)
        self.assertLessEqual(len(llm_text), 1500)

    def test_no_markings_no_budget_keeps_old_shape(self):   # 회귀 없음
        old_text, old_chars = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={}, texts=["A-101"])
        new_text, new_chars = cad_worker.build_llm_text(file_format="dxf", kind="2d", meta={}, texts=["A-101"],
                                                        markings={"keywords_found": [], "negated": []}, budget=None)
        self.assertEqual((new_text, new_chars), (old_text, old_chars))

    def test_fit_section_limits(self):
        section, used = fit_section(heading="[H]", lines=["- aaaa", "- bbbb", "- cccc"], max_chars=20)
        self.assertEqual(section, ["[H]", "- aaaa", "- …외 2건"])
        self.assertEqual(used, ["- aaaa"])
        section, used = fit_section(heading="[H]", lines=["- a", "- b", "- c"], max_chars=0, max_lines=2)
        self.assertEqual(section, ["[H]", "- a", "- b", "- …외 1건"])
        self.assertEqual(fit_section(heading="[H]", lines=[], max_chars=100), ([], []))


#######################################################################################################
# 4) 근거 · 처리 정보 · 분류 흐름 (US1 수용 1 · 2, FR-005)
#######################################################################################################
class _FakeVlm:
    """VLM 통합 판정 가짜 — 늘 O 로 판정 (표시만 있는 일반 부품 상황)"""

    def __init__(self, policy=None):
        self.policy = policy

    def classify_image_with_rules(self, image_b64, mime_type, context_text="", rules_override=None, rules_title=""):
        self.context_text = context_text
        return {"status": "success", "label": "open", "code": "O", "confidence": 0.97, "probs": dict(SURE_OPEN_PROBS)}


class RationaleAndFlowTest(unittest.TestCase):

    def setUp(self):
        self.config = policy_config()
        self.work_dir = tempfile.mkdtemp(prefix="cad_mk_")
        self.preview_path = os.path.join(self.work_dir, "preview.png")
        from PIL import Image
        Image.new("RGB", (40, 30), "white").save(self.preview_path)

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_rationale_mentions_marking_and_lack_of_support(self):   # US1 수용 1 · 2
        markings = extract_markings(meta={"layers": ["ITAR_CONTROLLED"]}, texts=[], titleblock_texts=[], config=self.config)
        parts = build_markings_rationale(markings=markings, judged_code="O")
        self.assertTrue(parts[0].startswith("표시 신호: 레이어 ITAR_CONTROLLED"))
        self.assertIn("표시 신호 있으나 내용 근거 부족 (표시 C > 판정 O)", parts)
        parts = build_markings_rationale(markings=markings, judged_code="C")   # 같은 등급이면 '근거 부족' 없음
        self.assertEqual(len(parts), 1)
        self.assertEqual(build_markings_rationale(markings={}, judged_code="O"), [])

    def test_processing_info_has_markings(self):
        markings = extract_markings(meta={"layers": ["ITAR_CONTROLLED"]}, texts=[], titleblock_texts=[], config=self.config)
        info = cad_processing_info({"format": "dxf", "kind": "2d", "markings": markings, "llm_text_truncated": True})
        self.assertEqual(info["markings"]["review_grade"], "C")
        self.assertEqual(info["markings"]["layers_flagged"], ["ITAR_CONTROLLED"])
        self.assertTrue(info["llm_text_truncated"])
        self.assertNotIn("markings", cad_processing_info({"format": "stl", "kind": "3d", "markings": extract_markings(
            meta={}, texts=["bracket"], titleblock_texts=[], config=self.config)}))   # 신호 없으면 안 넣음

    def test_classify_cad_passes_policy_and_writes_rationale(self):   # T006 · T007
        policy, _ = load_policy(POLICY_PATH)
        markings = extract_markings(meta={"layers": ["ITAR_CONTROLLED"]}, texts=["본 도면은 대외비 아님"],
                                    titleblock_texts=[], config=self.config)
        cad_result = {"status": "success", "format": "dxf", "kind": "2d", "texts": ["본 도면은 대외비 아님"], "content_chars": 30,
                      "llm_text": "[CAD 파일] 형식: DXF 2D 도면", "image_path": self.preview_path, "work_dir": "",
                      "meta": {}, "titleblock": {}, "titleblock_image_path": "", "markings": markings}
        received:dict = {}

        # 가짜 추출기 : 받은 표시 사전을 기록
        def fake_extract(path, settings, marking_config=None):
            received["marking_config"] = marking_config
            return cad_result, 0

        saved = (classifier_module.extract_cad, classifier_module.remove_cad_work_dir)
        classifier_module.extract_cad = fake_extract
        classifier_module.remove_cad_work_dir = lambda cad_result, settings: None
        try:
            outcome, error_code, _ = classifier_module.classify_cad(
                path="/a/도면.dxf", settings={"CAD": {"VLM_MODE": "combined"}}, llm_classifier=None,
                vlm_classifier=_FakeVlm(), policy=policy)
        finally:
            classifier_module.extract_cad, classifier_module.remove_cad_work_dir = saved
        self.assertEqual(error_code, "")
        self.assertEqual(len(received["marking_config"]["keywords"]), len(policy.cad_marking_keywords))
        self.assertIn("표시 신호: 레이어 ITAR_CONTROLLED (표시 등급 C)", outcome["detail"])
        self.assertIn("표시 신호 있으나 내용 근거 부족 (표시 C > 판정 O)", outcome["detail"])
        self.assertIn("표시 신호 충돌: 긍정 1 · 부정 1", outcome["detail"])
        self.assertEqual(outcome["cad"]["markings"]["review_grade"], "C")

    def test_resolve_marking_config_order(self):
        policy, _ = load_policy(POLICY_PATH)
        self.assertIsNotNone(resolve_marking_config(policy=None, llm_classifier=None, vlm_classifier=_FakeVlm(policy)))
        self.assertIsNone(resolve_marking_config(policy=None, llm_classifier=None, vlm_classifier=None))

    def test_build_cad_config_budget(self):   # T001
        cad_cfg = build_cad_config(settings={"CAD": {}, "LIMITS": {}})
        self.assertEqual((cad_cfg["max_doc_chars"], cad_cfg["markings_chars"], cad_cfg["markings_lines"],
                          cad_cfg["titleblock_chars"]), (1500, 300, 10, 600))
        cad_cfg = build_cad_config(settings={"CAD": {"TEXT_BUDGET": {"MARKINGS_CHARS": 200}}, "LIMITS": {"MAX_DOC_CHARS": 2000}})
        self.assertEqual((cad_cfg["max_doc_chars"], cad_cfg["markings_chars"]), (2000, 200))


#######################################################################################################
# 5) 정책 · 지문 (US1 수용 3)
#######################################################################################################
class PolicyTest(unittest.TestCase):

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="cad_mk_policy_")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def write_policy(self, extra_yaml:str) -> str:
        path = os.path.join(self.tmp_dir, "policy.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write("QUESTION: q\nRULES: []\nLABELS:\n  critical: {CODE: C}\n  secure: {CODE: S}\n  open: {CODE: O}\n" + extra_yaml)
        return path

    def test_policy_keywords_and_fingerprint_change(self):
        path = self.write_policy("CAD_MARKING_KEYWORDS:\n  - {word: 대외비, grade: C}\n")
        policy, error = load_policy(path)
        self.assertEqual(error, 0)
        self.assertEqual(policy.cad_marking_config(), {"keywords": [{"word": "대외비", "grade": "C", "review": True}]})
        registry = PolicyRegistry()
        before = registry.register_file(name="cso_policy", path=path)

        # 새 키워드를 넣고 다시 읽으면 → 사전 · 지문이 바뀜 (서버 재시작 상황)
        path = self.write_policy("CAD_MARKING_KEYWORDS:\n  - {word: 대외비, grade: C}\n  - {word: 신규표시, grade: S}\n")
        policy, _ = load_policy(path)
        self.assertEqual(policy.cad_marking_keywords[1]["word"], "신규표시")
        after = PolicyRegistry().register_file(name="cso_policy", path=path)
        self.assertNotEqual(before, after)

    def test_policy_without_keys_uses_worker_default(self):
        policy, _ = load_policy(self.write_policy(""))
        self.assertIsNone(policy.cad_marking_config())
        self.assertGreater(len(normalize_marking_config(None)["keywords"]), 10)   # 워커 기본 사전

    def test_real_policy_quotes_no(self):
        policy, _ = load_policy(POLICY_PATH)
        self.assertIn("NO", policy.cad_marking_negations)
        self.assertEqual(policy.cad_marking_negation_window, {"before": 6, "after": 12})


#######################################################################################################
# 6) 트리아지 marking_not_supported (FR-004a, US1 수용 2 · 4)
#######################################################################################################
class TriageMarkingTest(unittest.TestCase):

    def test_marking_higher_than_final_goes_to_review(self):   # US1 수용 2
        review = decide_review_status(code="O", probs=SURE_OPEN_PROBS, request_id="r1",
                                      triage_settings=NO_SAMPLE_TRIAGE, marking_grade="C")
        self.assertEqual(review, {"review_status": "needs_review", "review_reason": REASON_MARKING_NOT_SUPPORTED,
                                  "provisional_grade": "C"})
        review = decide_review_status(code="O", probs=SURE_OPEN_PROBS, request_id="r1",
                                      triage_settings=NO_SAMPLE_TRIAGE, marking_grade="S")
        self.assertEqual((review["review_reason"], review["provisional_grade"]), (REASON_MARKING_NOT_SUPPORTED, "S"))

    def test_marking_not_higher_is_auto_confirmed(self):   # US1 수용 4
        review = decide_review_status(code="C", probs=SURE_CRITICAL_PROBS, request_id="r1",
                                      triage_settings=NO_SAMPLE_TRIAGE, marking_grade="C")
        self.assertEqual(review["review_status"], "auto_confirmed")
        review = decide_review_status(code="O", probs=SURE_OPEN_PROBS, request_id="r1",
                                      triage_settings=NO_SAMPLE_TRIAGE, marking_grade=None)
        self.assertEqual(review["review_status"], "auto_confirmed")

    def test_business_final_grade_counts(self):   # FR-004a : 최종 등급(MD-005 업무 상속 반영) 기준
        review = decide_review_status(code="O", probs=SURE_OPEN_PROBS, request_id="r1", triage_settings=NO_SAMPLE_TRIAGE,
                                      final_code="C", marking_grade="C")
        self.assertNotEqual(review.get("review_reason"), REASON_MARKING_NOT_SUPPORTED)

    def test_switch_off(self):
        settings = dict(NO_SAMPLE_TRIAGE, REVIEW_MARKING_NOT_SUPPORTED=False)
        review = decide_review_status(code="O", probs=SURE_OPEN_PROBS, request_id="r1", triage_settings=settings,
                                      marking_grade="C")
        self.assertEqual(review["review_status"], "auto_confirmed")

    def test_marking_beats_probability_risk_and_raises_provisional(self):
        probs = {"critical": 0.05, "secure": 0.25, "open": 0.70}   # 판정 O · P(S 이상) 0.3 → 원래는 underclass_risk_s
        review = decide_review_status(code="O", probs=probs, request_id="r1", triage_settings=NO_SAMPLE_TRIAGE,
                                      marking_grade="C")
        self.assertEqual((review["review_reason"], review["provisional_grade"]), (REASON_MARKING_NOT_SUPPORTED, "C"))

    def test_reason_listed_for_results_filter(self):
        self.assertIn(REASON_MARKING_NOT_SUPPORTED, REVIEW_REASONS_BY_RISK)

    def test_app_reads_review_grade_from_processing(self):
        import src.server.app as app_module
        from src.server.schemas import ClassifyResponse
        response = ClassifyResponse.model_validate({
            "request_id": "r1", "source_type": "cad", "input_path": "/a.dxf", "status": "success", "elapsed_ms": 1,
            "result": {"label": "open", "code": "O", "confidence": 0.9, "probs": SURE_OPEN_PROBS,
                       "rationale": {"primary_reason": "x", "detail": "y", "policy_item": "O", "keywords": []},
                       "processing": {"extracted_text_length": 1, "pages_processed": 0, "frames_analyzed": 1,
                                      "audio_transcribed": False, "embedding_matched_docs": 0,
                                      "cad": {"markings": {"review_grade": "C", "marking_grade": "C"}}}},
        }) if hasattr(ClassifyResponse, "model_validate") else ClassifyResponse.parse_obj({
            "request_id": "r1", "source_type": "cad", "input_path": "/a.dxf", "status": "success", "elapsed_ms": 1,
            "result": {"label": "open", "code": "O", "confidence": 0.9, "probs": SURE_OPEN_PROBS,
                       "rationale": {"primary_reason": "x", "detail": "y", "policy_item": "O", "keywords": []},
                       "processing": {"extracted_text_length": 1, "pages_processed": 0, "frames_analyzed": 1,
                                      "audio_transcribed": False, "embedding_matched_docs": 0,
                                      "cad": {"markings": {"review_grade": "C", "marking_grade": "C"}}}},
        })
        self.assertEqual(app_module._marking_review_grade(response), "C")

    def test_statistics_counts_marking_reason(self):   # T007a statistics 집계
        from src.server.result_store import ResultStore
        tmp_dir = tempfile.mkdtemp(prefix="cad_mk_db_")
        try:
            store = ResultStore(db_path=os.path.join(tmp_dir, "results.db"))
            connection = sqlite3.connect(store.db_path)
            connection.execute("INSERT INTO classify_results (request_id, source_type, input_path, status, label, review_reason, created_at) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?)",
                               ("r1", "cad", "/a.dxf", "success", "open", REASON_MARKING_NOT_SUPPORTED, "2026-12-16T00:00:00"))
            connection.commit()
            connection.close()
            self.assertEqual(store.get_statistics()["marking_not_supported"], 1)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


#######################################################################################################
# 7) 워커 전체 흐름 (.venv_cad 필요) — 시험 DXF 를 만들어 워커로 돌림 (SC-001 · SC-005)
#######################################################################################################
@unittest.skipUnless(HAS_WORKER, ".venv_cad 가 없어 표시 신호 워커 시험을 건너뜀")
class MarkingWorkerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.sample_dir = tempfile.mkdtemp(prefix="cad_mk_samples_")
        subprocess.run([WORKER_PYTHON, "-I", SAMPLE_SCRIPT, cls.sample_dir], capture_output=True, check=True)
        policy, _ = load_policy(POLICY_PATH)
        cls.marking_config = policy.cad_marking_config()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.sample_dir, ignore_errors=True)

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="cad_mk_work_")
        self.settings = {"CAD": {"TMP_DIR": self.tmp_dir}, "LIMITS": {"MAX_DOC_CHARS": 1500}}

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def run_worker(self, file_name:str, marking_config=None) -> dict:
        cad_result, error = extract_cad(path=os.path.join(self.sample_dir, file_name), settings=self.settings,
                                        marking_config=marking_config)
        self.assertEqual(error, 0, cad_result.get("error"))
        return cad_result

    def test_sc001_three_drawings(self):   # SC-001 : 시험 DXF 3건 표시 100% 추출
        layer_result = self.run_worker("K01_레이어_ITAR.dxf", marking_config=self.marking_config)
        self.assertEqual(layer_result["markings"]["layers_flagged"], ["ITAR_CONTROLLED"])
        self.assertIn("- 레이어: ITAR_CONTROLLED (C)", layer_result["llm_text"])

        attrib_result = self.run_worker("K02_블록속성_대외비.dxf", marking_config=self.marking_config)
        self.assertEqual(attrib_result["markings"]["attr_tags_flagged"], [{"tag": "SECURITY", "value": "대외비"}])

        xref_result = self.run_worker("K03_외부참조_defense.dxf", marking_config=self.marking_config)
        self.assertEqual(xref_result["markings"]["xrefs"][0]["path"], "\\\\server\\defense\\missile_assy.dwg")
        self.assertEqual(xref_result["meta"]["xrefs"][0]["name"], "MISSILE_ASSY")
        self.assertIn("외부 참조", [found["where"] for found in xref_result["markings"]["keywords_found"]])

    def test_default_layers_ignored(self):   # Edge Case : '0' · 'Defpoints' 무시
        cad_result = self.run_worker("K02_블록속성_대외비.dxf")
        self.assertNotIn("0", cad_result["meta"]["layers"])
        self.assertEqual(cad_result["markings"]["layers_flagged"], [])

    def test_worker_default_dictionary_without_policy(self):   # 정책 사전이 없으면 워커 기본 사전
        cad_result = self.run_worker("K01_레이어_ITAR.dxf", marking_config=None)
        self.assertEqual(cad_result["markings"]["layers_flagged"], ["ITAR_CONTROLLED"])

    def test_policy_empty_list_turns_off(self):
        cad_result = self.run_worker("K01_레이어_ITAR.dxf", marking_config={"keywords": []})
        self.assertEqual(cad_result["markings"]["keywords_found"], [])
        self.assertNotIn("[표시 신호]", cad_result["llm_text"])

    def test_sc005_long_text_drawing(self):   # SC-005 : 3,000자 넘는 도면에서 두 절이 잘리지 않음
        cad_result = self.run_worker("L01_긴글_표시.dxf", marking_config=self.marking_config)
        llm_text = cad_result["llm_text"]
        self.assertTrue(cad_result["llm_text_truncated"])
        self.assertLessEqual(len(llm_text), 1500)
        self.assertIn("- 레이어: EXPORT_CONTROL (C)", llm_text)
        self.assertIn("- 블록 속성: 보안=대외비 (C)", llm_text)
        self.assertIn("- 보안: 대외비", llm_text.split("[도면 글]")[0])   # 표제란 절 안
        self.assertLess(llm_text.index("[표시 신호]"), llm_text.index("[표제란 영역 글]"))


if __name__ == "__main__":
    unittest.main()
