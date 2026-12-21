#----------------------------------------------------------------------
# MD-023 공공 · 방산 문서유형(doc_type) 판별 시험
# - 실행 : cd moai_decide && python3 -m unittest tests.test_doc_type -v
# - VLM 서버 없이 돈다 : 가짜 post 함수가 프롬프트의 보기 줄('A. 제목 — 설명')을 읽어 정해 둔 확률을 돌려준다.
#   (GPU 를 쓰는 실제 정확도 측정은 tools/eval_doc_type.py — T014, GPU 사용 가능해지면 실행)
# - 출처 : cli_decide/specs/MD-023-doc-type-pack/tasks-v2.md (T008 · T009 · T012 · T015 · T018)
#----------------------------------------------------------------------

import copy
import math
import os
import re
import shutil
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "tools"))

import src.server.app as app_module                                      # noqa: E402
import src.server.result_store as result_store_module                    # noqa: E402
from fastapi import HTTPException                                        # noqa: E402
from src.classifier import doc_type as doc_type_module                   # noqa: E402
from src.classifier.taxonomy_classifier import TaxonomyClassifier        # noqa: E402
from src.policy.policy_version import PolicyRegistry                     # noqa: E402
from src.server.schemas import (ClassifyRequest, ClassifyResponse,       # noqa: E402
                                ClassifyResult, Rationale, Status)
from src.server.triage import DEFAULT_TRIAGE_SETTINGS, REVIEW_REASONS_BY_RISK   # noqa: E402

PACK_PATH = os.path.join(ROOT_DIR, "config", "taxonomies", "doc_types_public.yaml")
OPTION_PATTERN = re.compile(r"^([A-J])\. (.+?)(?: — .*)?$")
NONE_TITLE = "해당 없음"

# 1단계 범위 (2026-12-21 확정 : 공공 행정 유형 + 시험평가 보고서) — 팩에 꼭 있어야 하는 유형
PHASE1_REQUIRED_TYPES = ["draft_document", "official_letter", "meeting_minutes", "contract", "bid_proposal",
                         "bid_evaluation", "personnel_record", "audit_result", "press_release", "test_evaluation_report"]

NO_SAMPLE_TRIAGE = dict(DEFAULT_TRIAGE_SETTINGS)
NO_SAMPLE_TRIAGE["SAMPLE_RATE"] = 0.0
NO_SAMPLE_TRIAGE["ENABLED"] = True


#------------------------------------------------------------------
# 가짜 VLM : 보기 줄을 읽어 want(titles) → {제목: 확률} 로 첫 토큰 logprobs 를 만든다.
#   => fail=True 면 예외 (VLM 서버 오류 흉내)
#------------------------------------------------------------------
class FakeVlm:

    def __init__(self, want, fail:bool=False):
        self.want = want          # 함수 : (titles:list) → {title: prob}
        self.fail = fail
        self.prompts:list = []    # 받은 프롬프트

    def __call__(self, url, body, timeout):
        prompt = body["messages"][1]["content"]
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("가짜 VLM 오류")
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
        probs = self.want(list(letter_to_title.values()))
        top_logprobs:list = []
        for letter, title in letter_to_title.items():
            prob = probs.get(title, 0.0)
            if prob > 0:
                top_logprobs.append({"token": letter, "logprob": math.log(prob)})
        top_logprobs.append({"token": "\n", "logprob": math.log(0.0001)})
        return {"choices": [{"logprobs": {"content": [{"top_logprobs": top_logprobs}]}}]}


#------------------------------------------------------------------
# 원하는 제목에 prob, 나머지는 고르게 (원하는 제목이 보기에 없으면 모두 고르게)
#------------------------------------------------------------------
def prefer(*wanted_titles, prob:float=0.9):
    def want(titles):
        result:dict = {}
        hit_titles:list = []
        rest_titles:list = []
        for title in titles:
            if title in wanted_titles:
                hit_titles.append(title)
            else:
                rest_titles.append(title)
        for title in hit_titles:
            result[title] = prob / len(hit_titles)
        remaining = 1.0
        if hit_titles:
            remaining = 1.0 - prob
        for title in rest_titles:
            result[title] = remaining / max(1, len(rest_titles))
        return result
    return want


#------------------------------------------------------------------
# 단계별로 정한 확률표 : {제목: 확률} 들 중 보기에 있는 것만, 나머지 0
#------------------------------------------------------------------
def fixed(table:dict):
    def want(titles):
        result:dict = {}
        for title in titles:
            if title in table:
                result[title] = table[title]
        return result
    return want


def write_text(path:str, text:str):
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write(text)


def make_pack_classifier(want, settings:dict=None, extension_path:str=""):
    doc_type_settings = doc_type_module.merge_doc_type_settings(settings)
    taxonomy, warnings, error = doc_type_module.load_doc_type_pack(pack_path=PACK_PATH, extension_path=extension_path,
                                                                    name="doc_types_public")
    assert taxonomy is not None, error
    fake = FakeVlm(want)
    classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url="http://fake:1", vlm_model="fake",
                                    settings=doc_type_module.classifier_settings_for(taxonomy_settings={}, doc_type_settings=doc_type_settings),
                                    post_func=fake)
    return classifier, fake, doc_type_settings


LONG_TEXT = "입찰 평가표\n평가 항목 · 배점 · 업체별 점수 · 평가위원 서명. 기술 평가 70점, 가격 평가 30점. 합계와 순위를 적는다."


#######################################################################################################
# 1) 문서유형 팩 파일 (T007) — 2단 · 보기 상한 · 1단계 범위 · 설명 품질
#######################################################################################################
class PackFileTest(unittest.TestCase):

    def setUp(self):
        self.taxonomy, self.warnings, error = doc_type_module.load_doc_type_pack(pack_path=PACK_PATH, name="doc_types_public")
        self.assertIsNotNone(self.taxonomy, error)

    def test_two_levels_within_choice_limit(self):
        groups = self.taxonomy.choices_under(None)
        self.assertLessEqual(len(groups) + 1, 10)          # 최상위 + '해당 없음' ≤ 10
        for group_id in groups:
            self.assertIsNone(self.taxonomy.nodes[group_id].parent)
            children = self.taxonomy.choices_under(group_id)
            self.assertGreater(len(children), 0, group_id)
            self.assertLessEqual(len(children), 10, group_id)
            for child_id in children:
                self.assertEqual(self.taxonomy.choices_under(child_id), [])   # 유형은 잎
        self.assertEqual(self.warnings, [])

    def test_phase1_scope_and_cad_drawing_inactive(self):
        for type_id in PHASE1_REQUIRED_TYPES:
            self.assertIn(type_id, self.taxonomy.nodes, type_id)
            self.assertTrue(self.taxonomy.nodes[type_id].active, type_id)
        drawing = self.taxonomy.nodes["drawing"]
        self.assertFalse(drawing.active)                    # VLM 보기에 나오지 않음 (CAD 고정 전용)
        self.assertNotIn("drawing", self.taxonomy.choices_under(drawing.parent))
        self.assertNotIn("spec_sheet", self.taxonomy.nodes)  # 시방서는 2단계
        self.assertTrue(self.taxonomy.hint_only)
        # [bong][2026-12-21] T014 설명 보강 1회 뒤 팩 판이 draft2 로 바뀜
        self.assertEqual(self.taxonomy.version, "2026.12-draft2")

    def test_descriptions_are_specific(self):
        # 택소노미 PoC : 설명 품질이 정확도를 가장 크게 좌우 → 모든 노드에 직접 쓴 설명, 유형 설명은 40자 이상
        self.assertEqual(self.taxonomy.description_counts.get("auto", 0), 0)
        for node_id, node in self.taxonomy.nodes.items():
            self.assertEqual(node.description_source, "custom", node_id)
            if node.parent is not None:
                self.assertGreaterEqual(len(node.description), 40, node_id)

    def test_grade_hints(self):
        self.assertEqual(self.taxonomy.nodes["personnel_record"].default_grade, "S")
        self.assertEqual(self.taxonomy.nodes["bid_evaluation"].default_grade, "S")
        self.assertEqual(self.taxonomy.nodes["press_release"].default_grade, "O")
        self.assertIsNone(self.taxonomy.nodes["meeting_minutes"].default_grade)


#######################################################################################################
# 2) 판정 (T008) — ok · unassigned · skipped · error · CAD 고정 · 신뢰 표시
#######################################################################################################
class JudgeTest(unittest.TestCase):

    def test_ok_with_group_and_hint(self):
        classifier, fake, settings = make_pack_classifier(prefer("계약 · 조달", "입찰 평가표"))
        doc_type = doc_type_module.judge_doc_type(classifier=classifier, text=LONG_TEXT, doc_type_settings=settings,
                                                  file_name="입찰평가표.hwp")
        self.assertEqual(doc_type["status"], "ok")
        self.assertEqual(doc_type["id"], "bid_evaluation")
        self.assertEqual(doc_type["name"], "입찰 평가표")
        self.assertEqual(doc_type["group"], "계약 · 조달")
        self.assertEqual(doc_type["group_id"], "grp_contract")
        self.assertEqual(doc_type["source"], "vlm")
        self.assertEqual(doc_type["reliability"], "reference")   # 기본은 참고용
        self.assertEqual(doc_type["grade_hint"], "S")
        self.assertAlmostEqual(doc_type["prob"], 0.81, places=2)
        self.assertEqual(doc_type["vlm_calls"], 2)               # 섞기 끔 : 묶음 1회 + 유형 1회
        self.assertEqual(len(fake.prompts), 2)
        self.assertIn("[파일명] 입찰평가표.hwp", fake.prompts[0])
        self.assertIn("양식(서식) 유형", fake.prompts[0])          # 팩의 QUESTION

    def test_none_gives_unassigned_with_two_candidates(self):
        classifier, fake, settings = make_pack_classifier(fixed({NONE_TITLE: 0.6, "인사": 0.25, "대외 · 홍보": 0.15}))
        doc_type = doc_type_module.judge_doc_type(classifier=classifier, text=LONG_TEXT, doc_type_settings=settings)
        self.assertEqual(doc_type["status"], "unassigned")
        self.assertIsNone(doc_type["id"])
        self.assertIsNone(doc_type["group"])
        self.assertEqual([candidate["id"] for candidate in doc_type["second"]], ["grp_personnel", "grp_external"])
        self.assertEqual(len(fake.prompts), 1)                   # 묶음에서 끝남

    def test_low_top_prob_gives_unassigned(self):
        classifier, _fake, settings = make_pack_classifier(prefer())   # 모두 고르게 → 1위 < 0.35
        doc_type = doc_type_module.judge_doc_type(classifier=classifier, text=LONG_TEXT, doc_type_settings=settings)
        self.assertEqual(doc_type["status"], "unassigned")
        self.assertEqual(len(doc_type["second"]), 2)

    def test_stop_at_group_keeps_group_only(self):
        # 묶음은 확실, 유형은 애매 (1위 0.4 < STOP_PROB 0.5) → 묶음만 + 유형 1 · 2위 후보
        table = {"인사": 0.9, NONE_TITLE: 0.02, "인사기록": 0.4, "인사평가 · 근무성적평정": 0.35,
                 "징계 · 감찰 기록": 0.15, "채용 서류 (지원서 · 면접 평가)": 0.1}
        classifier, _fake, settings = make_pack_classifier(fixed(table))
        doc_type = doc_type_module.judge_doc_type(classifier=classifier, text=LONG_TEXT, doc_type_settings=settings)
        self.assertEqual(doc_type["status"], "unassigned")
        self.assertIsNone(doc_type["id"])
        self.assertEqual(doc_type["group"], "인사")
        self.assertEqual([candidate["id"] for candidate in doc_type["second"]], ["personnel_record", "personnel_evaluation"])
        self.assertIsNone(doc_type["grade_hint"])                # 유형을 못 정했으면 힌트도 없음

    def test_short_text_skipped_without_model_call(self):
        classifier, fake, settings = make_pack_classifier(prefer("인사", "인사기록"))
        doc_type = doc_type_module.judge_doc_type(classifier=classifier, text="  짧은 글  ", doc_type_settings=settings)
        self.assertEqual(doc_type["status"], "skipped")
        self.assertIn("MIN_TEXT_CHARS", doc_type["error"])
        self.assertEqual(fake.prompts, [])

    def test_vlm_error_gives_error_status(self):
        classifier, fake, settings = make_pack_classifier(prefer())
        fake.fail = True
        doc_type = doc_type_module.judge_doc_type(classifier=classifier, text=LONG_TEXT, doc_type_settings=settings)
        self.assertEqual(doc_type["status"], "error")
        self.assertIn("가짜 VLM 오류", doc_type["error"])

    def test_cad_fixed_without_model(self):
        classifier, fake, settings = make_pack_classifier(prefer())
        doc_type = doc_type_module.cad_fixed_doc_type(taxonomy=classifier.taxonomy, taxonomy_name="doc_types_public",
                                                      doc_type_settings=settings)
        self.assertEqual(doc_type["id"], "drawing")
        self.assertEqual(doc_type["source"], "cad_fixed")
        self.assertEqual(doc_type["status"], "ok")
        self.assertEqual(doc_type["name"], "도면")
        self.assertEqual(doc_type["group"], "기술 · 시험")
        self.assertEqual(fake.prompts, [])
        # 팩이 없어도 '도면' 은 냄
        no_pack = doc_type_module.cad_fixed_doc_type(taxonomy=None, taxonomy_name="doc_types_public", doc_type_settings=settings)
        self.assertEqual(no_pack["id"], "drawing")
        self.assertIsNone(no_pack["group"])

    def test_reliability_setting(self):
        production = doc_type_module.merge_doc_type_settings({"RELIABILITY": "production"})
        self.assertEqual(production["RELIABILITY"], "production")
        wrong = doc_type_module.merge_doc_type_settings({"RELIABILITY": "운영"})
        self.assertEqual(wrong["RELIABILITY"], "reference")      # 오타면 안전한 쪽
        classifier, _fake, settings = make_pack_classifier(prefer("대외 · 홍보", "보도자료"), settings={"RELIABILITY": "production"})
        doc_type = doc_type_module.judge_doc_type(classifier=classifier, text=LONG_TEXT, doc_type_settings=settings)
        self.assertEqual(doc_type["reliability"], "production")

    def test_shuffle_off_by_default(self):
        settings = doc_type_module.merge_doc_type_settings(None)
        self.assertFalse(settings["ENABLED"])
        self.assertEqual(settings["PERMUTATIONS_BY_LEVEL"], [1, 1])
        classifier_settings = doc_type_module.classifier_settings_for(taxonomy_settings={"PERMUTATIONS_BY_LEVEL": [2, 1], "MAX_TEXT_CHARS": 900},
                                                                      doc_type_settings=settings)
        self.assertEqual(classifier_settings["PERMUTATIONS_BY_LEVEL"], [1, 1])   # 택소노미의 섞기 2회를 따르지 않음
        self.assertEqual(classifier_settings["MAX_TEXT_CHARS"], 900)


#######################################################################################################
# 3) 등급 힌트 (T015) — 최종 등급 불변 · 충돌 표시 · 검토 사유
#######################################################################################################
class GradeHintTest(unittest.TestCase):

    def ok_doc_type(self, grade_hint):
        doc_type = doc_type_module.empty_doc_type(taxonomy_name="doc_types_public", status="ok", source="vlm", reliability="reference")
        doc_type["id"] = "personnel_record"
        doc_type["name"] = "인사기록"
        doc_type["grade_hint"] = grade_hint
        return doc_type

    def test_conflict_sentence(self):
        doc_type = self.ok_doc_type("S")
        sentence = doc_type_module.apply_grade_hint(doc_type=doc_type, final_grade="O", content_grade="O")
        self.assertTrue(doc_type["hint_conflict"])
        self.assertIn("유형 힌트 S · 내용 판정 O — 담당자 확인 권장", sentence)
        # 업무 상속으로 최종이 바뀌었으면 '최종 판정'
        doc_type = self.ok_doc_type("C")
        sentence = doc_type_module.apply_grade_hint(doc_type=doc_type, final_grade="S", content_grade="O")
        self.assertIn("유형 힌트 C · 최종 판정 S", sentence)

    def test_same_or_no_hint(self):
        doc_type = self.ok_doc_type("S")
        self.assertEqual(doc_type_module.apply_grade_hint(doc_type=doc_type, final_grade="S", content_grade="S"), "")
        self.assertFalse(doc_type["hint_conflict"])
        doc_type = self.ok_doc_type(None)
        self.assertEqual(doc_type_module.apply_grade_hint(doc_type=doc_type, final_grade="O", content_grade="O"), "")
        self.assertIsNone(doc_type["hint_conflict"])

    def test_review_reason_only_when_enabled_and_weak(self):
        doc_type = self.ok_doc_type("S")
        doc_type["hint_conflict"] = True
        auto = {"review_status": "auto_confirmed", "review_reason": None, "provisional_grade": None}
        off = doc_type_module.merge_doc_type_settings({"ENABLED": True})
        on = doc_type_module.merge_doc_type_settings({"ENABLED": True, "HINT_TO_REVIEW": True})
        # 기본(끔) → 그대로
        self.assertEqual(doc_type_module.review_with_hint_conflict(review=auto, doc_type=doc_type, doc_type_settings=off, final_code="O"), auto)
        # 켬 → 검토 필요 · 사유 · 잠정 등급은 최종 등급 그대로
        changed = doc_type_module.review_with_hint_conflict(review=auto, doc_type=doc_type, doc_type_settings=on, final_code="O")
        self.assertEqual(changed["review_status"], "needs_review")
        self.assertEqual(changed["review_reason"], "doc_type_hint_conflict")
        self.assertEqual(changed["provisional_grade"], "O")
        # 더 위험한 사유가 있으면 그대로
        risky = {"review_status": "needs_review", "review_reason": "underclass_risk_c", "provisional_grade": "C"}
        self.assertEqual(doc_type_module.review_with_hint_conflict(review=risky, doc_type=doc_type, doc_type_settings=on, final_code="O"), risky)
        # 위험 순서 목록에 들어 있음 (GET /results?review_reason= 필터)
        self.assertIn("doc_type_hint_conflict", REVIEW_REASONS_BY_RISK)
        self.assertLess(REVIEW_REASONS_BY_RISK.index("doc_type_hint_conflict"), REVIEW_REASONS_BY_RISK.index("low_confidence"))


#######################################################################################################
# 4) 고객 확장 파일 (T018) — 유형 더하기 · 끄기 · 설명 덮어쓰기 · 잘못된 파일 거부
#######################################################################################################
class ExtensionTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_add_disable_override(self):
        extension_path = os.path.join(self.temp_dir, "ext.yaml")
        write_text(extension_path, """
VERSION: "2026.12-customer"
NODES:
  - {ID: bid_price_sheet, PARENT: grp_contract, TITLE: "투찰 가격표", DESCRIPTION: "입찰 업체가 낸 투찰 금액 · 예정가격 대비 투찰률을 적은 표", DEFAULT_GRADE: S}
  - {ID: press_release, ACTIVE: false}
  - {ID: meeting_minutes, DESCRIPTION: "고객이 고친 회의록 설명 — 참석자 · 안건 · 결정 사항이 있는 기록"}
  - {ID: grp_external, HINT_ONLY: false}
HINT_ONLY: false
""")
        taxonomy, warnings, error = doc_type_module.load_doc_type_pack(pack_path=PACK_PATH, extension_path=extension_path,
                                                                        name="doc_types_public")
        self.assertIsNotNone(taxonomy, error)
        self.assertIn("bid_price_sheet", taxonomy.choices_under("grp_contract"))
        self.assertEqual(taxonomy.nodes["bid_price_sheet"].default_grade, "S")
        self.assertNotIn("press_release", taxonomy.choices_under("grp_external"))
        self.assertTrue(taxonomy.nodes["meeting_minutes"].description.startswith("고객이 고친"))
        self.assertEqual(taxonomy.version, "2026.12-customer")
        self.assertTrue(taxonomy.hint_only)                       # 고객 파일이 힌트 전용을 풀 수 없음
        self.assertTrue(any("HINT_ONLY" in warning for warning in warnings))

    def test_too_many_types_in_group_rejected(self):
        extension_path = os.path.join(self.temp_dir, "ext.yaml")
        lines = ["NODES:"]
        for index in range(6):   # 행정 · 공문 5개 + 6개 = 11개 > 10
            lines.append(f"  - {{ID: extra_{index}, PARENT: grp_admin, TITLE: \"추가 {index}\", DESCRIPTION: \"시험용 추가 유형\"}}")
        write_text(extension_path, "\n".join(lines) + "\n")
        taxonomy, _warnings, error = doc_type_module.load_doc_type_pack(pack_path=PACK_PATH, extension_path=extension_path)
        self.assertIsNone(taxonomy)
        self.assertIn("10개 초과", error)

    def test_missing_extension_file_warns(self):
        taxonomy, warnings, error = doc_type_module.load_doc_type_pack(pack_path=PACK_PATH,
                                                                        extension_path=os.path.join(self.temp_dir, "없음.yaml"))
        self.assertIsNotNone(taxonomy, error)
        self.assertTrue(any("고객 확장 파일이 없어" in warning for warning in warnings))

    def test_fingerprint_changes_with_extension(self):
        extension_path = os.path.join(self.temp_dir, "ext.yaml")
        registry = PolicyRegistry()
        settings = {"DOC_TYPE": {"ENABLED": True, "FILE": PACK_PATH, "EXTENSION_FILE": extension_path},
                    "MODELS": {"VLM_BASE_URL": "http://fake:1", "VLM_MODEL": "fake"}}
        classifiers:dict = {}
        name = doc_type_module.load_pack_into(settings=settings, classifiers=classifiers, errors={}, warnings={},
                                              registry=registry, base_dir=ROOT_DIR, classifier_factory=TaxonomyClassifier)
        self.assertEqual(name, "doc_types_public")
        before = registry.fingerprints()["taxonomy:doc_types_public"]
        self.assertIn("doc_type_settings", registry.fingerprints())
        write_text(extension_path, "NODES:\n  - {ID: bid_price_sheet, PARENT: grp_contract, TITLE: 투찰 가격표, DESCRIPTION: 투찰 금액 표}\n")
        doc_type_module.load_pack_into(settings=settings, classifiers=classifiers, errors={}, warnings={},
                                       registry=registry, base_dir=ROOT_DIR, classifier_factory=TaxonomyClassifier)
        self.assertNotEqual(registry.fingerprints()["taxonomy:doc_types_public"], before)
        self.assertIn("bid_price_sheet", classifiers["doc_types_public"].taxonomy.nodes)

    def test_name_same_as_detector_rejected(self):
        errors:dict = {}
        settings = {"DOC_TYPE": {"ENABLED": True, "TAXONOMY": "custom"}, "DETECTORS": {"TAXONOMY_NAME": "custom"}}
        name = doc_type_module.load_pack_into(settings=settings, classifiers={}, errors=errors, warnings={},
                                              registry=PolicyRegistry(), base_dir=ROOT_DIR, classifier_factory=TaxonomyClassifier)
        self.assertEqual(name, "")
        self.assertIn("custom", errors)


#######################################################################################################
# 5) 서버 흐름 (T009 · T011 · T012 · T015 · T016 · T017 · T018) — 서버 함수를 직접 부름
#######################################################################################################
class FakeClassifier:
    model = "fake-model"

    def classify_with_rationale(self, text:str):
        probs = {"critical": 0.02, "secure": 0.03, "open": 0.95}
        return {"grade": "open", "code": "O", "confidence": 0.95, "probs": probs,
                "rationale": {"primary_reason": "Open 등급", "detail": "가짜 판정", "policy_item": "O", "keywords": []}}, 0


class ServerFlowTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md023_api_"))
        self.doc_path = os.path.join(self.work_dir, "인사기록카드.txt")
        write_text(self.doc_path, "인사기록카드\n성명 홍길동 · 생년월일 1980-01-01 · 학력 · 경력 · 자격 · 상벌 · 발령 이력을 적은 카드입니다.")
        self.extension_path = os.path.join(self.work_dir, "doc_types_ext.yaml")

        self.saved_store = result_store_module._g_result_store
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=os.path.join(self.work_dir, "r.db"))

        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(NO_SAMPLE_TRIAGE)
        self.settings["BUSINESS_GRADE"] = {"ENABLED": False}
        self.settings["ASYNC"] = dict(self.settings.get("ASYNC") or {}, ENABLED=False)
        self.settings["ITEM_ESTIMATE"] = dict(self.settings.get("ITEM_ESTIMATE") or {}, ENABLED=False)
        self.settings["AGENCY_CRITERIA"] = {"ENABLED": False}
        self.settings["TAXONOMY"] = dict(self.settings.get("TAXONOMY") or {}, ENABLED=False, SETS={})
        self.settings["DETECTORS"] = dict(self.settings.get("DETECTORS") or {}, ENABLED=False)
        self.settings["MODELS"] = dict(self.settings.get("MODELS") or {}, VLM_BASE_URL="http://fake:1", VLM_MODEL="fake")
        self.settings["DOC_TYPE"] = {"ENABLED": True, "FILE": PACK_PATH, "EXTENSION_FILE": self.extension_path}
        app_module._load_settings = lambda: self.settings

        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = FakeClassifier()
        self.saved_selfcheck = app_module._g_llm_selfcheck
        app_module._g_llm_selfcheck = None
        self.saved_item_estimator = app_module._g_item_estimator
        app_module._g_item_estimator = None

        self.fake = FakeVlm(prefer("인사", "인사기록"))
        self.load_and_patch()

    def load_and_patch(self):
        app_module._load_taxonomies(settings=self.settings)
        classifier = app_module._g_taxonomy_classifiers.get("doc_types_public")
        if classifier is not None:
            classifier.post_func = self.fake

    def tearDown(self):
        # 전역 분류기 · 지문을 꺼짐 설정으로 한 번 다시 읽어 지움
        app_module._load_taxonomies(settings={"TAXONOMY": {"ENABLED": False}, "DOC_TYPE": {"ENABLED": False}})
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_llm_selfcheck = self.saved_selfcheck
        app_module._g_item_estimator = self.saved_item_estimator
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def classify(self, path:str=None):
        return app_module.classify(ClassifyRequest(source_type="document", path=path or self.doc_path))

    def test_on_off_same_grade(self):
        # SC-002 : 켬 · 끔에서 label · code · probs · confidence · 최종 등급 동일
        response_on = self.classify()
        self.settings["DOC_TYPE"]["ENABLED"] = False
        self.load_and_patch()
        response_off = self.classify()
        self.assertEqual(response_on.status, Status.SUCCESS)
        self.assertEqual(response_off.status, Status.SUCCESS)
        for field_name in ["label", "code", "probs", "confidence", "final_grade"]:
            self.assertEqual(getattr(response_on.result, field_name), getattr(response_off.result, field_name), field_name)
        self.assertIsNone(response_off.result.doc_type)
        self.assertNotIn("doc_type_settings", response_off.result.processing.policy_components or {})

    def test_doc_type_and_hint_conflict_keeps_grade(self):
        response = self.classify()
        doc_type = response.result.doc_type
        self.assertEqual(doc_type["status"], "ok")
        self.assertEqual(doc_type["id"], "personnel_record")
        self.assertEqual(doc_type["group"], "인사")
        self.assertEqual(doc_type["reliability"], "reference")
        # US2 : 힌트 S · 내용 O → 최종 O 그대로, 충돌 표시 · 근거 문장
        self.assertEqual(response.result.code, "O")
        self.assertEqual(response.result.final_grade, "O")
        self.assertEqual(doc_type["grade_hint"], "S")
        self.assertTrue(doc_type["hint_conflict"])
        self.assertIn("유형 힌트 S · 내용 판정 O — 담당자 확인 권장", response.result.rationale.detail)
        # 기본 HINT_TO_REVIEW=false → 힌트 때문에 검토로 가지 않음
        self.assertNotEqual(response.result.review_reason, "doc_type_hint_conflict")
        # 정책 지문 : 적용 구성 요소에 팩 · 판정 설정
        components = response.result.processing.policy_components
        self.assertIn("taxonomy:doc_types_public", components)
        self.assertIn("doc_type_settings", components)

    def test_hint_to_review(self):
        self.settings["DOC_TYPE"]["HINT_TO_REVIEW"] = True
        response = self.classify()
        self.assertEqual(response.result.review_status, "needs_review")
        self.assertEqual(response.result.review_reason, "doc_type_hint_conflict")
        self.assertEqual(response.result.final_grade, "O")       # 등급은 그대로
        self.assertEqual(response.result.code, "O")

    def test_vlm_error_keeps_grade_success(self):
        self.fake.fail = True
        response = self.classify()
        self.assertEqual(response.status, Status.SUCCESS)
        self.assertEqual(response.result.code, "O")
        self.assertEqual(response.result.doc_type["status"], "error")
        self.assertNotIn("taxonomy:doc_types_public", response.result.processing.policy_components or {})

    def test_cad_fixed_via_server_helper(self):
        request = ClassifyRequest(source_type="document", path=os.path.join(self.work_dir, "a.dwg"))
        doc_type = app_module._run_doc_type(request=request, text="", file_kind="cad")
        self.assertEqual(doc_type["source"], "cad_fixed")
        self.assertEqual(doc_type["id"], "drawing")
        self.assertEqual(self.fake.prompts, [])

    def test_taxonomies_listing_and_policy_version(self):
        listing = app_module.list_taxonomies()
        names = [entry["name"] for entry in listing["taxonomies"]]
        self.assertIn("doc_types_public", names)                 # TAXONOMY.ENABLED=false 여도 보임
        detail = app_module.get_taxonomy("doc_types_public")
        self.assertEqual(detail["top_choices"][0], "grp_admin")
        self.assertTrue(detail["hint_only"])
        component_names = [component["name"] for component in app_module.get_policy_version()["components"]]
        self.assertIn("taxonomy:doc_types_public", component_names)
        self.assertIn("doc_type_settings", component_names)

    def test_reload_with_extension_changes_fingerprint(self):
        before = app_module._g_policy_registry.fingerprints()["taxonomy:doc_types_public"]
        write_text(self.extension_path, "NODES:\n  - {ID: bid_price_sheet, PARENT: grp_contract, TITLE: 투찰 가격표, DESCRIPTION: 투찰 금액 표}\n")
        result = app_module.reload_business_grades()
        self.assertIn("doc_types_public", result["taxonomies"])
        self.assertNotEqual(app_module._g_policy_registry.fingerprints()["taxonomy:doc_types_public"], before)
        self.assertIn("bid_price_sheet", app_module._g_taxonomy_classifiers["doc_types_public"].taxonomy.choices_under("grp_contract"))

    def test_reload_broken_extension_keeps_previous(self):
        previous_classifier = app_module._g_taxonomy_classifiers["doc_types_public"]
        write_text(self.extension_path, "NODES:\n  - {ID: orphan, PARENT: 없는_묶음, TITLE: 고아}\n")
        with self.assertRaises(HTTPException) as raised:
            app_module.reload_business_grades()
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIs(app_module._g_taxonomy_classifiers["doc_types_public"], previous_classifier)

    def test_container_child_gets_doc_type(self):
        response = self.classify()
        child:dict = {}
        app_module._fill_child_from_response(child=child, child_response=response)
        self.assertEqual(child["doc_type"]["id"], "personnel_record")
        # 꺼짐 → 칸을 만들지 않음 (예전 children 모양 그대로)
        response.result.doc_type = None
        child_off:dict = {}
        app_module._fill_child_from_response(child=child_off, child_response=response)
        self.assertNotIn("doc_type", child_off)

    def test_image_result_has_no_doc_type(self):
        # 이미지 · 동영상 응답 조립에는 doc_type 을 넣지 않음 (기본 null)
        result = ClassifyResult(label="open", code="O", confidence=0.9, probs={"critical": 0.05, "secure": 0.05, "open": 0.9},
                                rationale=Rationale(primary_reason="공개", detail="", policy_item="O"))
        response = ClassifyResponse(request_id="r1", source_type="image", input_path="/a.png", status=Status.SUCCESS,
                                    result=result, error=None, elapsed_ms=1)
        doc_type_module.apply_hint_to_response(response=response)
        self.assertIsNone(response.result.doc_type)


#######################################################################################################
# 6) 평가 스크립트 (T013) — 가짜 기록으로 채점 로직 확인 (실측은 T014, GPU 사용 가능해지면)
#######################################################################################################
class EvalToolTest(unittest.TestCase):

    def test_summarize(self):
        import eval_doc_type
        taxonomy, _warnings, error = doc_type_module.load_doc_type_pack(pack_path=PACK_PATH, name="doc_types_public")
        self.assertIsNotNone(taxonomy, error)
        records = [
            {"answer": "bid_evaluation", "synthetic": False, "doc_type": {"status": "ok", "id": "bid_evaluation", "group_id": "grp_contract", "second": [], "elapsed_sec": 1.0}},
            {"answer": "bid_evaluation", "synthetic": True, "doc_type": {"status": "ok", "id": "bid_proposal", "group_id": "grp_contract", "second": [{"id": "bid_evaluation", "prob": 0.2}], "elapsed_sec": 0.5}},
            {"answer": "press_release", "synthetic": True, "doc_type": {"status": "unassigned", "id": None, "group_id": None, "second": [{"id": "grp_external", "prob": 0.3}], "elapsed_sec": 0.2}},
            {"answer": "meeting_minutes", "synthetic": False, "doc_type": {"status": "error", "error": "x"}},
        ]
        report = eval_doc_type.summarize(records=records, taxonomy=taxonomy)
        self.assertEqual(report["total"], 4)
        self.assertEqual(report["judged"], 3)                     # 오류는 채점에서 뺌
        self.assertAlmostEqual(report["top1"], 1 / 3, places=3)
        self.assertAlmostEqual(report["top2"], 2 / 3, places=3)
        self.assertAlmostEqual(report["group_hit"], 2 / 3, places=3)
        self.assertAlmostEqual(report["unassigned_rate"], 1 / 3, places=3)
        self.assertAlmostEqual(report["synthetic_ratio"], 0.5, places=3)
        self.assertEqual(report["errors"], 1)
        self.assertEqual(report["confusion"][0], {"answer": "bid_evaluation", "predicted": "bid_proposal", "count": 1})
        self.assertFalse(report["production_ready"])              # 묶음 90% · 유형 80% 미달
        self.assertEqual(report["per_type"]["bid_evaluation"]["count"], 2)

    def test_collect_samples(self):
        import eval_doc_type
        temp_dir = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(temp_dir, "contract"))
            os.makedirs(os.path.join(temp_dir, "unknown_type"))
            write_text(os.path.join(temp_dir, "contract", "syn_계약서_01.txt"), "계약서")
            write_text(os.path.join(temp_dir, "contract", "공개_계약서.hwp"), "x")
            write_text(os.path.join(temp_dir, "contract", ".DS_Store"), "x")
            write_text(os.path.join(temp_dir, "unknown_type", "a.txt"), "x")
            taxonomy, _warnings, _error = doc_type_module.load_doc_type_pack(pack_path=PACK_PATH)
            samples, warnings = eval_doc_type.collect_samples(samples_dir=temp_dir, taxonomy=taxonomy)
            self.assertEqual(len(samples), 2)
            self.assertEqual(sorted(sample["synthetic"] for sample in samples), [False, True])
            self.assertTrue(any("unknown_type" in warning for warning in warnings))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
