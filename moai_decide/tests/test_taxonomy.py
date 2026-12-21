#----------------------------------------------------------------------
# MD-004 택소노미 자동 분류 시험
# - 실행 : cd moai_decide && python3 -m unittest tests.test_taxonomy -v
# - VLM 서버 없이 돈다 : 가짜 post 함수가 프롬프트의 보기를 읽어 정해 둔 확률을 돌려준다.
# - 픽스처 : tests/samples/taxonomy/doc_classification_export.{itsec,commerce,public}.json (MpowerClassify 업종 예시, 가짜 데이터)
#----------------------------------------------------------------------

import json
import math
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.policy.taxonomy_loader import load_taxonomy, load_export_json, load_yaml              # noqa: E402
from src.policy.taxonomy_loader import TaxonomyNode, with_extra_nodes                          # noqa: E402  [bong][2026-12-18] MD-021
from src.policy.taxonomy_describe import (aliases_for, describe_nodes, load_synonyms,          # noqa: E402
                                          prepare_taxonomy)
from src.classifier.taxonomy_classifier import TaxonomyClassifier, NONE_ID                     # noqa: E402

SAMPLES_DIR = os.path.join(ROOT_DIR, "tests", "samples", "taxonomy")
ITSEC_PATH = os.path.join(SAMPLES_DIR, "doc_classification_export.itsec.json")
PUBLIC_PATH = os.path.join(SAMPLES_DIR, "doc_classification_export.public.json")
COMMERCE_PATH = os.path.join(SAMPLES_DIR, "doc_classification_export.commerce.json")
OPTION_PATTERN = re.compile(r"^([A-J])\. (.+?)(?: — .*)?$")


#------------------------------------------------------------------
# 가짜 VLM : 보기 줄('A. 제목 — 설명')을 읽어 want(제목 목록) → {제목: 확률} 로 첫 토큰 logprobs 를 만든다.
#   => '해당 없음' 보기의 제목은 '해당 없음'
#------------------------------------------------------------------
class FakeVlm:

    def __init__(self, want):
        self.want = want          # 함수 : (titles:list, prompt:str) → {title: prob}
        self.prompts:list = []    # 받은 프롬프트 (순서 검사용)

    def __call__(self, url, body, timeout):
        prompt = body["messages"][1]["content"]
        self.prompts.append(prompt)
        letter_to_title:dict = {}
        in_options = False
        for line in prompt.splitlines():
            if line.startswith("보기:"):
                in_options = True
                continue
            if in_options:
                match = OPTION_PATTERN.match(line)
                if match:
                    letter_to_title[match.group(1)] = match.group(2)
        probs = self.want(list(letter_to_title.values()), prompt)
        top_logprobs:list = []
        for letter, title in letter_to_title.items():
            prob = probs.get(title, 0.0)
            if prob > 0:
                top_logprobs.append({"token": letter, "logprob": math.log(prob)})
        top_logprobs.append({"token": "\n", "logprob": math.log(0.0001)})
        return {"choices": [{"logprobs": {"content": [{"top_logprobs": top_logprobs}]}}]}


def prefer(*wanted_titles, prob:float=0.9):
    # 원하는 제목(어느 단계든 보기에 있으면)에 prob, 나머지는 고르게 나눔
    def want(titles, prompt):
        result:dict = {}
        hit = [title for title in titles if title in wanted_titles]
        rest = [title for title in titles if title not in wanted_titles]
        for title in hit:
            result[title] = prob / len(hit)
        remaining = 1.0 - prob if hit else 1.0
        for title in rest:
            result[title] = remaining / max(1, len(rest))
        return result
    return want


def make_classifier(path=ITSEC_PATH, want=None, settings=None):
    taxonomy, warnings, error = prepare_taxonomy(path=path, name="itsec")
    assert taxonomy is not None, error
    fake = FakeVlm(want or prefer())
    classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url="http://fake:1", vlm_model="fake",
                                    settings=settings, post_func=fake)
    return classifier, fake


def write_json(folder:str, data:dict) -> str:
    path = os.path.join(folder, "export.json")
    with open(path, "w", encoding="utf-8") as json_file:
        json.dump(data, json_file, ensure_ascii=False)
    return path


def node(dc_id, parent, title, status=1, order=1):
    return {"dc_id": dc_id, "parent_dc_id": parent, "order_num": order, "title": title, "status": status}


#######################################################################################################
# 로더 (T005 · T006)
#######################################################################################################
class LoaderTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_itsec_loads_and_drops_inactive_leaf(self):
        taxonomy, error = load_taxonomy(path=ITSEC_PATH, name="itsec")
        self.assertEqual(error, "")
        self.assertEqual(len(taxonomy.nodes), 31)
        self.assertEqual(taxonomy.choices_under(None), ["DC_001", "DC_002", "DC_003", "DC_004", "DC_005"])
        self.assertNotIn("DC_002_005", taxonomy.choices_under("DC_002"))     # 폐지 노드는 보기에서 빠짐
        self.assertEqual(taxonomy.path_text("DC_002_001_001"), "제품/기술 > 매뉴얼 > 사용자매뉴얼")

    def test_inactive_parent_promotes_children(self):
        # public : 최상위 DC_006(종이민원) 폐지 → 자식 DC_006_001 이 최상위 보기로 올라옴 (plan 결정 6)
        taxonomy, error = load_taxonomy(path=PUBLIC_PATH, name="public")
        self.assertEqual(error, "")
        top_choices = taxonomy.choices_under(None)
        self.assertNotIn("DC_006", top_choices)
        self.assertIn("DC_006_001", top_choices)
        self.assertEqual(taxonomy.path_ids("DC_006_001"), ["DC_006", "DC_006_001"])   # 실제 경로는 그대로

    def test_node_count_mismatch(self):
        path = write_json(self.temp_dir, {"node_count": 3, "nodes": [node("A", None, "가"), node("B", None, "나")]})
        taxonomy, error = load_export_json(path=path, name="x")
        self.assertIsNone(taxonomy)
        self.assertIn("node_count", error)

    def test_duplicate_id(self):
        path = write_json(self.temp_dir, {"nodes": [node("A", None, "가"), node("A", None, "나")]})
        self.assertIn("중복", load_export_json(path=path, name="x")[1])

    def test_missing_parent(self):
        path = write_json(self.temp_dir, {"nodes": [node("A", None, "가"), node("B", "Z", "나")]})
        self.assertIn("부모 Z", load_export_json(path=path, name="x")[1])

    def test_cycle(self):
        path = write_json(self.temp_dir, {"nodes": [node("R", None, "루트"), node("A", "B", "가"), node("B", "A", "나")]})
        self.assertIn("순환", load_export_json(path=path, name="x")[1])

    def test_too_many_choices(self):
        # 최상위 10개 + '해당 없음' = 11 > 10 → 거부 (FR-008)
        nodes = [node(f"N{index}", None, f"분류{index}", order=index) for index in range(10)]
        path = write_json(self.temp_dir, {"node_count": 10, "nodes": nodes})
        taxonomy, error = load_export_json(path=path, name="x")
        self.assertIsNone(taxonomy)
        self.assertIn("10개 초과", error)
        # 9개면 통과
        path = write_json(self.temp_dir, {"nodes": nodes[:9]})
        self.assertEqual(load_export_json(path=path, name="x")[1], "")

    def test_yaml_flat(self):
        yaml_path = os.path.join(self.temp_dir, "dept.yaml")
        with open(yaml_path, "w", encoding="utf-8") as yaml_file:
            yaml_file.write("NAME: 부서\nQUESTION: 어느 부서 문서인가?\nNODES:\n"
                            "  - {ID: HR, TITLE: 인사, DESCRIPTION: 채용 평가}\n  - {ID: FIN, TITLE: 재무}\n")
        taxonomy, error = load_yaml(path=yaml_path)
        self.assertEqual(error, "")
        self.assertEqual(taxonomy.name, "부서")
        self.assertEqual(taxonomy.choices_under(None), ["HR", "FIN"])
        self.assertEqual(taxonomy.nodes["HR"].description_source, "custom")

    def test_unknown_extension(self):
        self.assertIn("모르는", load_taxonomy(path="a.xml", name="x")[1])


#######################################################################################################
# 설명 생성 (T007 · T008)
#######################################################################################################
class DescribeTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        with open(os.path.join(self.temp_dir, "doc_synonyms.core.yaml"), "w", encoding="utf-8") as core_file:
            core_file.write("aliases:\n  매뉴얼: [사용설명서, 가이드]\n  제안: [제안서]\n"
                            "tails:\n  확인서: [확인 문서]\n")
        with open(os.path.join(self.temp_dir, "doc_synonyms.itsec.yaml"), "w", encoding="utf-8") as layer_file:
            layer_file.write("aliases:\n  매뉴얼: [메뉴얼]\n")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_layers_merge_later_first(self):
        synonyms, warnings = load_synonyms(synonyms_dir=self.temp_dir, industries=["itsec"])
        self.assertEqual(synonyms["aliases"]["매뉴얼"], ["메뉴얼", "사용설명서", "가이드"])
        self.assertEqual(warnings, [])

    def test_aliases_exact_slash_and_tail(self):
        synonyms, _ = load_synonyms(synonyms_dir=self.temp_dir)
        self.assertEqual(aliases_for("매뉴얼", synonyms), ["사용설명서", "가이드"])
        self.assertEqual(aliases_for("영업/제안", synonyms), ["제안서"])          # '/' 조각
        self.assertEqual(aliases_for("설치확인서", synonyms), ["설치확인 문서"])   # 끝말 바꾸기
        self.assertEqual(aliases_for("매뉴얼", synonyms, max_aliases=1), ["사용설명서"])

    def test_missing_dictionary_warns(self):
        synonyms, warnings = load_synonyms(synonyms_dir=os.path.join(self.temp_dir, "없음"))
        self.assertTrue(warnings)
        self.assertEqual(synonyms["aliases"], {})

    def test_auto_description_and_override(self):
        with open(os.path.join(self.temp_dir, "itsec.descriptions.yaml"), "w", encoding="utf-8") as override_file:
            override_file.write("DC_003_001: 고객사 설치 완료 확인\nDC_004_005: {description: 회의 기록, examples: [주간회의록]}\n")
        shutil.copy(ITSEC_PATH, os.path.join(self.temp_dir, "itsec.json"))
        taxonomy, warnings, error = prepare_taxonomy(path=os.path.join(self.temp_dir, "itsec.json"), name="itsec",
                                                     synonyms_dir=self.temp_dir)
        self.assertEqual(error, "")
        self.assertEqual(taxonomy.description_counts, {"auto": 29, "custom": 2})
        self.assertEqual(taxonomy.nodes["DC_003_001"].description, "고객사 설치 완료 확인")
        self.assertEqual(taxonomy.nodes["DC_004_005"].description, "회의 기록 (예: 주간회의록)")
        manual = taxonomy.nodes["DC_002_001"].description
        self.assertIn("경로: 제품/기술 > 매뉴얼", manual)
        self.assertIn("하위: 사용자매뉴얼, 관리자매뉴얼, API매뉴얼", manual)
        self.assertIn("별칭: 사용설명서, 가이드", manual)
        self.assertNotIn("경로:", taxonomy.nodes["DC_001"].description)   # 최상위는 경로 줄 없음


#######################################################################################################
# 단계별 분류기 (T009 · T010)
#######################################################################################################
class ClassifierTest(unittest.TestCase):

    def test_descends_to_leaf(self):
        classifier, fake = make_classifier(want=prefer("제품/기술", "매뉴얼", "사용자매뉴얼"))
        result = classifier.classify(text="엠파워 사용자 매뉴얼\n설치와 로그인", file_name="사용자매뉴얼.pdf")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["dc_id"], "DC_002_001_001")
        self.assertEqual(result["path"], ["DC_002", "DC_002_001", "DC_002_001_001"])
        self.assertAlmostEqual(result["prob"], 0.9 ** 3, places=2)   # 단계 1위 곱
        self.assertFalse(result["unassigned"])
        self.assertIsNone(result["stopped_at_level"])
        self.assertEqual(result["vlm_calls"], 2 + 1 + 1)              # 최상위 2회 섞기 + 아래 1회씩
        self.assertEqual(len(result["levels"]), 3)
        self.assertIn("[파일명] 사용자매뉴얼.pdf", fake.prompts[0])
        self.assertIn("[첫 줄(제목)] 엠파워 사용자 매뉴얼", fake.prompts[0])

    def test_none_gives_unassigned(self):
        classifier, _ = make_classifier(want=prefer("해당 없음"))
        result = classifier.classify(text="오늘 날씨 맑음")
        self.assertTrue(result["unassigned"])
        self.assertIsNone(result["dc_id"])
        self.assertEqual(result["levels"][0]["chosen"], NONE_ID)
        self.assertEqual(result["vlm_calls"], 2)    # 아래로 내려가지 않음

    def test_low_top_prob_gives_unassigned(self):
        # 6개 보기(최상위 5 + 없음)에 고르게 → 1위 0.17 < MIN_PROB 0.35
        classifier, _ = make_classifier(want=prefer())
        result = classifier.classify(text="애매한 문서")
        self.assertTrue(result["unassigned"])
        self.assertIn("분류하지 않음", result["rationale"])

    def test_stop_prob_stops_at_parent(self):
        # 최상위는 확실(0.9), 아래 단계는 매뉴얼 · 설치가이드 반반 → 1위 < STOP_PROB → DC_002 에서 멈춤
        def want(titles, prompt):
            if "매뉴얼" in titles:
                return {"매뉴얼": 0.45, "설치가이드": 0.45, "기술검토서": 0.05, "아키텍처설계서": 0.05}
            return prefer("제품/기술")(titles, prompt)
        classifier, _ = make_classifier(want=want)
        result = classifier.classify(text="설치 매뉴얼")
        self.assertEqual(result["dc_id"], "DC_002")
        self.assertEqual(result["stopped_at_level"], 1)
        self.assertIn("상위 분류에서 멈춤", result["rationale"])
        self.assertEqual(result["second"]["dc_id"], "DC_002_002")    # 2위 = 설치가이드 (0.9 × 0.45)

    def test_permutation_order_and_none_last(self):
        classifier, fake = make_classifier(want=prefer("고객지원"))
        classifier.classify(text="설치 확인서")
        first_options = [line for line in fake.prompts[0].splitlines() if OPTION_PATTERN.match(line)]
        second_options = [line for line in fake.prompts[1].splitlines() if OPTION_PATTERN.match(line)]
        self.assertTrue(first_options[0].startswith("A. 영업/제안"))
        self.assertTrue(second_options[0].startswith("A. 대외/마케팅"))   # 두 번째는 뒤집은 순서
        self.assertTrue(first_options[-1].startswith("F. 해당 없음"))    # '해당 없음' 은 늘 맨 뒤
        self.assertTrue(second_options[-1].startswith("F. 해당 없음"))

    def test_position_bias_is_averaged(self):
        # 늘 'A' 를 고르는 가짜 → 두 순서의 1위가 달라 평균하면 1위 확률이 반으로 줄어 unassigned (편향을 그대로 믿지 않음)
        def always_first(titles, prompt):
            result = {title: 0.02 for title in titles}
            result[titles[0]] = 0.9
            return result
        classifier, _ = make_classifier(want=always_first)
        result = classifier.classify(text="아무 문서")
        top_level = result["levels"][0]
        self.assertEqual(len(set(top_level["perm_top"])), 2)
        self.assertLess(max(top_level["probs"].values()), 0.5)

    def test_settings_permutations(self):
        classifier, _ = make_classifier(want=prefer("제품/기술", "매뉴얼", "사용자매뉴얼"),
                                        settings={"PERMUTATIONS_BY_LEVEL": [1]})
        result = classifier.classify(text="매뉴얼")
        self.assertEqual(result["vlm_calls"], 3)

    def test_vlm_failure_returns_error(self):
        def broken(url, body, timeout):
            raise ConnectionError("서버 꺼짐")
        taxonomy, _, _ = prepare_taxonomy(path=ITSEC_PATH, name="itsec")
        classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url="http://fake:1", vlm_model="fake", post_func=broken)
        result = classifier.classify(text="문서")
        self.assertEqual(result["status"], "error")
        self.assertIn("서버 꺼짐", result["error"])

    def test_spreadsheet_first_line_not_title(self):
        classifier, fake = make_classifier(want=prefer("해당 없음"))
        classifier.classify(text="번호,품명,단가\n1,볼트,100", file_name="단가표.xlsx")
        self.assertNotIn("[첫 줄(제목)]", fake.prompts[0])


#######################################################################################################
# 업종 예시 견고성 (T015 · SC-006) : 픽스처 3종 모두 로드 · 설명 · 단계 판정이 오류 없이 돈다
#   => 8종 전체 + 실제 VLM 은 tools/taxonomy_eval.py robust 로 잼 (평가 보고서)
#######################################################################################################
class RobustTest(unittest.TestCase):

    def test_fixtures_classify_to_a_leaf(self):
        for path in [ITSEC_PATH, COMMERCE_PATH, PUBLIC_PATH]:
            taxonomy, warnings, error = prepare_taxonomy(path=path, name="x")
            self.assertEqual(error, "", path)
            # 늘 첫 보기를 확실히 고르는 가짜 → 첫 잎까지 내려가야 함 (섞기 1회로 순서 영향 없앰)
            def first_choice(titles, prompt):
                result = {title: 0.01 for title in titles}
                result[titles[0]] = 0.95
                return result
            classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url="http://fake:1", vlm_model="fake",
                                            settings={"PERMUTATIONS_BY_LEVEL": [1]}, post_func=FakeVlm(first_choice))
            result = classifier.classify(text="문서")
            self.assertEqual(result["status"], "success", path)
            self.assertEqual(taxonomy.choices_under(result["dc_id"]), [], path)   # 잎에 닿음


#######################################################################################################
# [bong][2026-12-18] MD-021 T003 : 단층 YAML 확장 칸(DEFAULT_GRADE · KEYWORDS) · 메모리 노드 추가 (탐지기 사전 시험용)
#######################################################################################################
class LoaderExtensionTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def write_yaml(self, text:str) -> str:
        path = os.path.join(self.temp_dir, "custom.yaml")
        with open(path, "w", encoding="utf-8") as yaml_file:
            yaml_file.write(text)
        return path

    def test_extension_fields_read(self):
        path = self.write_yaml("NAME: custom\nNODES:\n"
                               "  - {ID: det_001, TITLE: 시험평가 보고서, DESCRIPTION: 시험평가 결과, DEFAULT_GRADE: s, KEYWORDS: [시험평가, 운용시험]}\n"
                               "  - {ID: det_002, TITLE: 회의록, KEYWORDS: '회의, 안건'}\n")
        taxonomy, error = load_yaml(path=path)
        self.assertEqual(error, "")
        self.assertEqual(taxonomy.nodes["det_001"].default_grade, "S")          # 소문자도 받아 대문자로
        self.assertEqual(taxonomy.nodes["det_001"].keywords, ["시험평가", "운용시험"])
        self.assertEqual(taxonomy.nodes["det_002"].keywords, ["회의", "안건"])  # 글 하나로 적은 키워드
        self.assertIsNone(taxonomy.nodes["det_002"].default_grade)
        self.assertEqual(taxonomy.nodes["det_001"].to_dict()["default_grade"], "S")

    def test_old_yaml_unchanged(self):
        # 확장 칸이 없는 예전 파일은 예전과 똑같이 읽힘 (설명 출처 custom, 등급 없음)
        path = self.write_yaml("NAME: 부서\nNODES:\n  - {ID: HR, TITLE: 인사, DESCRIPTION: 채용}\n  - {ID: FIN, TITLE: 재무}\n")
        taxonomy, error = load_yaml(path=path)
        self.assertEqual(error, "")
        self.assertEqual(taxonomy.choices_under(None), ["HR", "FIN"])
        self.assertEqual(taxonomy.nodes["HR"].description_source, "custom")
        self.assertIsNone(taxonomy.nodes["FIN"].default_grade)
        self.assertEqual(taxonomy.nodes["FIN"].keywords, [])

    def test_bad_default_grade_rejected(self):
        path = self.write_yaml("NODES:\n  - {ID: det_001, TITLE: 가, DEFAULT_GRADE: X}\n")
        taxonomy, error = load_yaml(path=path)
        self.assertIsNone(taxonomy)
        self.assertIn("DEFAULT_GRADE", error)

    def test_with_extra_nodes_keeps_original(self):
        path = self.write_yaml("NAME: custom\nQUESTION: 어떤 유형?\nNODES:\n  - {ID: det_001, TITLE: 가}\n  - {ID: det_002, TITLE: 나}\n")
        original, _ = load_yaml(path=path)
        draft = TaxonomyNode(dc_id="det_003", parent=None, order=0, title="다", active=True)
        draft.description = "초안 설명"
        extended = with_extra_nodes(taxonomy=original, nodes=[draft])
        self.assertEqual(extended.choices_under(None), ["det_001", "det_002", "det_003"])   # 초안은 맨 뒤
        self.assertEqual(extended.question, "어떤 유형?")
        self.assertEqual(extended.nodes["det_003"].description, "초안 설명")
        # 원래 분류체계 · 노드 객체는 그대로
        self.assertEqual(original.choices_under(None), ["det_001", "det_002"])
        self.assertNotIn("det_003", original.nodes)
        self.assertIsNot(extended.nodes["det_001"], original.nodes["det_001"])

    def test_with_extra_nodes_replaces_same_id_and_none_base(self):
        path = self.write_yaml("NODES:\n  - {ID: det_001, TITLE: 옛 이름}\n  - {ID: det_002, TITLE: 나}\n")
        original, _ = load_yaml(path=path, name="custom")
        renamed = TaxonomyNode(dc_id="det_001", parent=None, order=0, title="새 이름", active=True)
        extended = with_extra_nodes(taxonomy=original, nodes=[renamed])
        self.assertEqual(extended.choices_under(None), ["det_002", "det_001"])
        self.assertEqual(extended.nodes["det_001"].title, "새 이름")
        self.assertEqual(original.nodes["det_001"].title, "옛 이름")
        # 운영 분류체계가 없으면 더하는 노드만으로
        alone = with_extra_nodes(taxonomy=None, nodes=[renamed], name="custom")
        self.assertEqual(alone.name, "custom")
        self.assertEqual(alone.choices_under(None), ["det_001"])


#######################################################################################################
# [bong][2026-12-21] MD-023 T004 : YAML PARENT · ACTIVE · HINT_ONLY (2단 구조) + 단층 파일 회귀
#######################################################################################################
class LoaderParentTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def write_yaml(self, text:str) -> str:
        path = os.path.join(self.temp_dir, "tree.yaml")
        with open(path, "w", encoding="utf-8") as yaml_file:
            yaml_file.write(text)
        return path

    def test_two_levels(self):
        path = self.write_yaml("NAME: 유형\nVERSION: v1\nHINT_ONLY: true\nNODES:\n"
                               "  - {ID: g1, TITLE: 계약}\n"
                               "  - {ID: t1, PARENT: g1, TITLE: 계약서, DEFAULT_GRADE: S}\n"
                               "  - {ID: g2, TITLE: 인사}\n"
                               "  - {ID: t2, PARENT: g1, TITLE: 견적서}\n"
                               "  - {ID: t3, PARENT: g2, TITLE: 인사기록}\n"
                               "  - {ID: t4, PARENT: g2, TITLE: 끈 유형, ACTIVE: false}\n")
        taxonomy, error = load_yaml(path=path)
        self.assertEqual(error, "")
        self.assertEqual(taxonomy.choices_under(None), ["g1", "g2"])
        self.assertEqual(taxonomy.choices_under("g1"), ["t1", "t2"])        # 파일에 적은 순서
        self.assertEqual(taxonomy.choices_under("g2"), ["t3"])              # ACTIVE: false 는 보기에서 빠짐
        self.assertEqual(taxonomy.path_text("t1"), "계약 > 계약서")
        self.assertEqual(taxonomy.nodes["t1"].parent, "g1")
        self.assertTrue(taxonomy.hint_only)
        self.assertEqual(taxonomy.version, "v1")
        summary = taxonomy.summary()
        self.assertEqual(summary["depth_counts"], {1: 2, 2: 4})
        self.assertTrue(summary["hint_only"])

    def test_missing_parent_and_cycle(self):
        path = self.write_yaml("NODES:\n  - {ID: t1, PARENT: 없음, TITLE: 가}\n")
        taxonomy, error = load_yaml(path=path)
        self.assertIsNone(taxonomy)
        self.assertIn("부모 없음 가 없습니다", error)
        path = self.write_yaml("NODES:\n  - {ID: r, TITLE: 뿌리}\n  - {ID: a, PARENT: b, TITLE: 가}\n  - {ID: b, PARENT: a, TITLE: 나}\n")
        taxonomy, error = load_yaml(path=path)
        self.assertIsNone(taxonomy)
        self.assertIn("순환", error)

    def test_eleven_children_rejected(self):
        lines = ["NODES:", "  - {ID: g, TITLE: 묶음}"]
        for index in range(11):
            lines.append(f"  - {{ID: t{index}, PARENT: g, TITLE: 유형{index}}}")
        taxonomy, error = load_yaml(path=self.write_yaml("\n".join(lines) + "\n"))
        self.assertIsNone(taxonomy)
        self.assertIn("g 아래 11개", error)
        # 10개는 통과
        taxonomy, error = load_yaml(path=self.write_yaml("\n".join(lines[:-1]) + "\n"))
        self.assertEqual(error, "")

    def test_flat_yaml_same_as_before(self):
        # PARENT 가 없는 예전 단층 파일 : 모두 최상위, 순서 · 요약 모양 그대로 (version · hint_only 키 없음)
        path = self.write_yaml("NAME: 부서\nNODES:\n  - {ID: HR, TITLE: 인사, DESCRIPTION: 채용}\n  - {ID: FIN, TITLE: 재무}\n")
        taxonomy, error = load_yaml(path=path)
        self.assertEqual(error, "")
        self.assertEqual([taxonomy.nodes[node_id].parent for node_id in ["HR", "FIN"]], [None, None])
        self.assertEqual([taxonomy.nodes[node_id].order for node_id in ["HR", "FIN"]], [1, 2])
        self.assertEqual(sorted(taxonomy.summary().keys()),
                         ["active_count", "depth_counts", "leaf_count", "max_choices_per_level", "name", "node_count", "source"])
        self.assertFalse(taxonomy.hint_only)


#######################################################################################################
# 서버 연결 (T011 · T012)
#######################################################################################################
class ServerTest(unittest.TestCase):

    def setUp(self):
        import src.server.app as app_module
        from src.server.result_store import ResultStore
        self.app = app_module
        self.temp_dir = tempfile.mkdtemp()
        self.settings = {"TAXONOMY": {"ENABLED": True, "SETS": {"itsec": ITSEC_PATH, "broken": os.path.join(self.temp_dir, "x.json")},
                                      "MODE": "always", "PERMUTATIONS_BY_LEVEL": [2, 1]},
                         "MODELS": {"VLM_BASE_URL": "http://fake:1", "VLM_MODEL": "fake"}}
        self.saved_loader = app_module._load_settings
        app_module._load_settings = lambda: self.settings
        app_module._load_taxonomies(settings=self.settings)
        self.fake = FakeVlm(prefer("고객지원", "설치확인서"))
        app_module._g_taxonomy_classifiers["itsec"].post_func = self.fake
        self.store = ResultStore(db_path=os.path.join(self.temp_dir, "results.db"))

    def tearDown(self):
        self.app._load_settings = self.saved_loader
        self.app._g_taxonomy_classifiers = {}
        self.app._g_taxonomy_errors = {}
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def request(self, **options):
        from src.server.schemas import ClassifyRequest
        return ClassifyRequest(source_type="document", path="/data/설치확인서_2023.hwp", options=options)

    def test_load_reports_errors(self):
        self.assertIn("itsec", self.app._g_taxonomy_classifiers)
        self.assertIn("broken", self.app._g_taxonomy_errors)
        listing = self.app.list_taxonomies()
        self.assertEqual(listing["count"], 1)
        self.assertIn("broken", listing["errors"])

    def test_get_taxonomy_and_404_409(self):
        from fastapi import HTTPException
        detail = self.app.get_taxonomy("itsec")
        self.assertEqual(detail["top_choices"], ["DC_001", "DC_002", "DC_003", "DC_004", "DC_005"])
        self.assertEqual(len(detail["nodes"]), 31)
        with self.assertRaises(HTTPException) as missing:
            self.app.get_taxonomy("없음")
        self.assertEqual(missing.exception.status_code, 404)
        with self.assertRaises(HTTPException) as broken:
            self.app.get_taxonomy("broken")
        self.assertEqual(broken.exception.status_code, 409)

    def test_run_taxonomy_vlm(self):
        result = self.app._run_taxonomy(request=self.request(taxonomy="itsec"), text="설치 확인서\n납품 완료")
        self.assertEqual(result["dc_id"], "DC_003_001")
        self.assertEqual(result["source"], "vlm")
        self.assertIn("[파일명] 설치확인서_2023.hwp", self.fake.prompts[0])

    def test_no_option_no_result(self):
        self.assertIsNone(self.app._run_taxonomy(request=self.request(), text="글"))

    def test_unknown_and_disabled(self):
        self.assertEqual(self.app._run_taxonomy(request=self.request(taxonomy="없음"), text="글")["status"], "error")
        self.settings["TAXONOMY"]["ENABLED"] = False
        self.assertEqual(self.app._run_taxonomy(request=self.request(taxonomy="itsec"), text="글")["status"], "skipped")

    def test_fallback_mode_uses_rule(self):
        self.settings["TAXONOMY"]["MODE"] = "fallback"
        result = self.app._run_taxonomy(request=self.request(taxonomy="itsec", rule_candidates=["DC_002_002", "DC_X"]), text="글")
        self.assertEqual(result["source"], "rule")
        self.assertEqual(result["dc_id"], "DC_002_002")
        self.assertEqual(result["rule_candidates_unknown"], ["DC_X"])
        self.assertEqual(self.fake.prompts, [])                         # VLM 안 부름
        # 규칙 후보가 없으면 VLM
        result = self.app._run_taxonomy(request=self.request(taxonomy="itsec"), text="설치 확인서")
        self.assertEqual(result["source"], "vlm")

    def test_skip_for_image(self):
        from src.server.schemas import ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale, Status
        request = ClassifyRequest(source_type="image", path="/a.png", options={"taxonomy": "itsec"})
        response = ClassifyResponse(request_id="r1", source_type="image", input_path="/a.png", status=Status.SUCCESS,
                                    result=ClassifyResult(label="open", code="O", confidence=0.9,
                                                          probs={"critical": 0.05, "sensitive": 0.05, "open": 0.9},
                                                          rationale=Rationale(primary_reason="공개", detail="", policy_item="O")),
                                    error=None, elapsed_ms=1)
        self.app._mark_taxonomy_skipped(request=request, response=response)
        self.assertEqual(response.result.taxonomy_result["status"], "skipped")

    def test_store_roundtrip(self):
        taxonomy_result = {"status": "success", "taxonomy": "itsec", "dc_id": "DC_003_001", "prob": 0.8}
        response_dict = {"request_id": "tx-1", "source_type": "document", "input_path": "/a.hwp", "status": "success",
                         "result": {"label": "open", "code": "O", "confidence": 0.9,
                                    "probs": {"critical": 0.05, "sensitive": 0.05, "open": 0.9},
                                    "taxonomy_result": taxonomy_result},
                         "error": None, "elapsed_ms": 5}
        self.store.save_result(response_dict)
        self.assertEqual(self.store.get_result("tx-1")["taxonomy_result"], taxonomy_result)
        listed = self.store.list_results(limit=5)
        self.assertEqual(listed[0]["taxonomy_result"]["dc_id"], "DC_003_001")


#######################################################################################################
# 평가 도구 (T013 · T015) : 가짜 xlsx 정답지로 채점 로직 확인
#######################################################################################################
class EvalToolTest(unittest.TestCase):

    def test_golden_scoring(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl 없음 (requirements-dev.txt)")
        import openpyxl
        sys.path.insert(0, os.path.join(ROOT_DIR, "tools"))
        import taxonomy_eval

        temp_dir = tempfile.mkdtemp()
        try:
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.title = "평가셋"
            sheet.append(["no", "파일명", "첫 줄", "앞부분 발췌(300자)", "정답1_dc_id", "정답2_dc_id", "판정", "ref_현행엔진", "ref_상대경로"])
            sheet.append([1, "사용자매뉴얼.pdf", "사용자 매뉴얼", "설치 로그인", "DC_002_001_001", None, "정답있음", "DC_002_001_001", ""])
            sheet.append([2, "설치확인서.hwp", "설치 확인서", "납품 완료", "DC_003_001", None, "정답있음", None, ""])
            sheet.append([3, "날씨.txt", "날씨", "맑음", None, None, "분류대상아님", "DC_001_001", ""])
            sheet.append([4, "기술검토.docx", "기술 검토", "검토", "DC_002_003", "DC_002_004", "정답있음", "DC_002_004;DC_002_003", ""])
            golden_path = os.path.join(temp_dir, "golden.xlsx")
            workbook.save(golden_path)

            rows = taxonomy_eval.load_golden(golden_path)
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[3]["rule"], ["DC_002_004", "DC_002_003"])

            taxonomy, _, _ = prepare_taxonomy(path=ITSEC_PATH, name="itsec")
            # 경로 적중 : 예측 DC_002 는 정답 DC_002_001_001 의 조상
            marks = taxonomy_eval.mark(taxonomy=taxonomy, predicted="DC_002", second=None, row=rows[0])
            self.assertEqual((marks["top1"], marks["root"], marks["path"]), (False, True, True))
            # 정답2 적중
            marks = taxonomy_eval.mark(taxonomy=taxonomy, predicted="DC_002_004", second=None, row=rows[3])
            self.assertTrue(marks["top1"])
            # 2위 적중
            marks = taxonomy_eval.mark(taxonomy=taxonomy, predicted="DC_002_002", second="DC_002_003", row=rows[3])
            self.assertEqual((marks["top1"], marks["top2"]), (False, True))
            # 무판정
            self.assertTrue(taxonomy_eval.mark(taxonomy=taxonomy, predicted=None, second=None, row=rows[1])["unassigned"])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
