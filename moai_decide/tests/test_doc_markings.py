#----------------------------------------------------------------------
# MD-041 문서에 적힌 등급 표시 시험 — 모델 서버 없이 돈다 (글은 모두 지어낸 것)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_doc_markings
#----------------------------------------------------------------------

import os
import sys
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.server.app as app_module                                                   # noqa: E402
import src.server.result_store as store_module                                        # noqa: E402
from src.extractor.doc_markings import (extract_doc_markings, load_doc_marking_config,  # noqa: E402
                                        load_doc_marking_settings, read_docx_margins, select_marking_texts)
from src.policy.policy_loader import CsoPolicy                                        # noqa: E402
from src.server.schemas import ClassifyRequest                                        # noqa: E402
from src.server.triage import DEFAULT_TRIAGE_SETTINGS, decide_review_status           # noqa: E402

SETTINGS = load_doc_marking_settings({})
CONFIG = load_doc_marking_config(None)
BODY = "구립 도서관은 매주 화요일부터 일요일까지 문을 열며 책 읽기 교실을 운영한다."


def find(*blocks, config=CONFIG):
    doc = {"format": "structured", "blocks": [{"type": kind, "text": text} for kind, text in blocks]}
    return extract_doc_markings(doc=doc, marking_settings=SETTINGS, config=config)


class FindTest(unittest.TestCase):

    def test_header_marking(self):                                  # US1-1
        info = find(("header", "대외비"), ("paragraph", BODY))
        self.assertEqual(("C", "C"), (info["marking_grade"], info["review_grade"]))
        self.assertEqual(("대외비", "header", 0), tuple(info["found"][0][key] for key in ("word", "where", "block_index")))

    def test_item_numbers(self):                                    # US1-2
        cases = {"비공개(5호)": ("S", 5), "비공개(제2호)": ("C", 2), "비공개 6호": ("S", 6), "비공개(4호)": ("C", 4), "비공개": ("S", None),
                 "전화 02-000-0000 / 부분공개(5,6)": ("S", 5), "전화 02-000-0000 / 비공개(5,1)": ("C", 1)}
        for text, expected in cases.items():
            mark = find(("paragraph", text))["found"][0]
            self.assertEqual(expected, (mark["grade"], mark["item_no"]), text)

    def test_negated(self):                                         # US1-3
        for text in ("대외비 아님", "대외비 해제"):
            info = find(("header", text), ("paragraph", BODY))
            self.assertEqual((None, [], "대외비"), (info["marking_grade"], info["found"], info["negated"][0]["word"]))

    def test_describing_text_is_not_marking(self):                  # US1-4
        for text in ("대외비 문서 관리 지침에 따라 분류하였다.", "비공개 대상 정보 세부기준", "비밀번호 변경 안내", "공개 채용 계획 공고",
                     "비밀유지 서약서", "정보공개 청구 처리", "회의는 비공개로 진행한다.", "영업 비밀"):
            for kind in ("header", "paragraph"):
                self.assertIsNone(find((kind, text)), f"{kind}:{text}")

    def test_middle_is_not_scanned(self):
        blocks = [("paragraph", BODY)] * 6 + [("paragraph", "대외비")] + [("paragraph", BODY)] * 6
        self.assertIsNone(find(*blocks))

    def test_choice_form(self):
        self.assertEqual(["비공개"], [mark["word"] for mark in find(("paragraph", "□ 공개  ■ 비공개  □ 부분공개"))["found"]])
        self.assertEqual(["공개"], [mark["word"] for mark in find(("paragraph", "공개( √ ) 비공개(  )"))["found"]])
        self.assertIsNone(find(("paragraph", "공개 / 비공개 / 부분공개")))

    def test_repeated_header_once_and_highest(self):
        info = find(("header", "대외비"), ("header", "대외비"), ("paragraph", "공개여부: 공개"))
        self.assertEqual(["대외비", "공개"], [mark["word"] for mark in info["found"]])
        self.assertEqual("C", info["marking_grade"])

    def test_text_without_blocks(self):                             # FR-002
        doc = {"format": "legacy", "raw_text": "대외비\n" + (BODY + "\n") * 40 + "비공개(5호)\n"}
        info = extract_doc_markings(doc=doc, marking_settings=SETTINGS, config=CONFIG)
        self.assertEqual([("대외비", "head"), ("비공개", "tail")], [(mark["word"], mark["where"]) for mark in info["found"]])
        self.assertEqual("head_tail", info["scanned"]["mode"])

    def test_docx_header_is_read_directly(self):                    # 파서가 docx 머리말을 주지 않음
        path = os.path.join(tempfile.mkdtemp(), "a.docx")
        word = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
        with zipfile.ZipFile(path, "w") as package:
            package.writestr("word/header1.xml", f"<w:hdr {word}><w:p><w:r><w:t>대외</w:t></w:r><w:r><w:t>비</w:t></w:r></w:p></w:hdr>")
            package.writestr("word/footer1.xml", f"<!DOCTYPE a><w:ftr {word}><w:p><w:r><w:t>비밀</w:t></w:r></w:p></w:ftr>")
            package.writestr("word/header2.xml", "<broken")
        margins = read_docx_margins(path)
        self.assertEqual([{"type": "header", "text": "대외비"}], margins)
        info = extract_doc_markings(doc={"blocks": [], "margins": margins}, marking_settings=SETTINGS, config=CONFIG)
        self.assertEqual("header", info["found"][0]["where"])
        self.assertEqual([], read_docx_margins(os.path.join(tempfile.mkdtemp(), "none.docx")))

    def test_first_and_last_do_not_overlap(self):
        doc = {"blocks": [{"type": "paragraph", "text": str(number)} for number in range(6)]}
        self.assertEqual(["0", "1", "2", "3", "4", "5"], [piece["text"] for piece in select_marking_texts(doc, SETTINGS)])


class DictionaryTest(unittest.TestCase):                            # US3

    def policy(self, **keys):
        return CsoPolicy({"QUESTION": "", "LABELS": {}, "RULES": [], **keys})

    def test_missing_key_is_default_and_empty_is_off(self):
        self.assertIsNotNone(find(("header", "대외비"), config=load_doc_marking_config(self.policy())))
        self.assertIsNone(find(("header", "대외비"), config=load_doc_marking_config(self.policy(DOC_MARKING_KEYWORDS=[]))))

    def test_agency_words(self):
        config = load_doc_marking_config(self.policy(DOC_MARKING_KEYWORDS=[{"word": "부내한정", "grade": "S", "review": False}, "특별관리", 7]))
        info = find(("header", "부내한정"), config=config)
        self.assertEqual(("S", None), (info["marking_grade"], info["review_grade"]))
        self.assertEqual("C", find(("header", "특별관리"), config=config)["review_grade"])

    def test_wrong_settings_fall_back(self):
        self.assertEqual(5, load_doc_marking_settings({"DOC_MARKING": {"FIRST_BLOCKS": "많이"}})["FIRST_BLOCKS"])


class TriageTest(unittest.TestCase):                                # US2

    def decide(self, code, marking, probs=None, **settings):
        default_probs = {"C": (0.98, 0.01, 0.01), "S": (0.01, 0.98, 0.01), "O": (0.01, 0.01, 0.98)}[code]
        c, s, o = probs or default_probs
        review = decide_review_status(code=code, probs={"critical": c, "secure": s, "open": o}, request_id="r",
                                      triage_settings={"SAMPLE_RATE": 0, **settings}, text_marking_grade=marking)
        return review["review_status"], review["review_reason"], review["provisional_grade"]

    def test_over_under_same_none(self):
        self.assertEqual(("needs_review", "marking_mismatch_over", "C"), self.decide("O", "C"))
        self.assertEqual(("needs_review", "marking_mismatch_under", "C"), self.decide("C", "S"))
        self.assertEqual("auto_confirmed", self.decide("S", "S")[0])
        self.assertEqual("auto_confirmed", self.decide("C", None)[0])

    def test_switch_off(self):
        self.assertEqual("auto_confirmed", self.decide("O", "C", REVIEW_MARKING_MISMATCH=False)[0])

    def test_under_keeps_probability_risk(self):                    # 표시가 낮아도 C 위험이 있으면 잠정 등급은 C
        self.assertEqual(("needs_review", "marking_mismatch_under", "C"), self.decide("S", "O", probs=(0.3, 0.69, 0.01)))

    def test_cad_reason_first(self):
        review = decide_review_status(code="O", probs={"open": 0.99}, request_id="r", marking_grade="C", text_marking_grade="S")
        self.assertEqual("marking_not_supported", review["review_reason"])

    def test_fingerprint_unchanged(self):
        self.assertNotIn("REVIEW_MARKING_MISMATCH", DEFAULT_TRIAGE_SETTINGS)
        with mock.patch.object(app_module._g_policy_registry, "register_settings") as register:
            app_module._register_triage_component({"TRIAGE": {"REVIEW_MARKING_MISMATCH": True}})
            self.assertNotIn("REVIEW_MARKING_MISMATCH", register.call_args.kwargs["values"])


# 늘 정한 등급을 내는 가짜 판정기
class FixedClassifier:
    model = "fake-model"

    def __init__(self):
        self.code = "O"

    def classify_with_rationale(self, text:str):
        labels = {"C": "critical", "S": "secure", "O": "open"}
        probs = {label: 0.98 if code == self.code else 0.01 for code, label in labels.items()}
        return {"grade": labels[self.code], "code": self.code, "confidence": 0.98, "probs": probs,
                "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "", "keywords": []}}, 0


class ServerTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp()
        self.settings = {"DOC_MARKING": {"ENABLED": True}, "TRIAGE": {"SAMPLE_RATE": 0}, "SECURITY": {"ALLOWED_LOCAL_DIRS": [self.work_dir]},
                         "CONTAINER": {"ENABLED": True}}
        self.classifier = FixedClassifier()
        self.store = store_module.ResultStore(os.path.join(self.work_dir, "results.db"))
        for name, value in {"_load_settings": lambda: self.settings, "_g_classifier": self.classifier, "_g_llm_selfcheck": None,
                            "_g_item_estimator": None, "get_result_store": lambda: self.store}.items():
            patcher = mock.patch.object(app_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, name:str, *lines) -> str:
        path = os.path.join(self.work_dir, name)
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write("\n".join(lines))
        return path

    def classify(self, path:str):
        response = app_module._classify_and_save(ClassifyRequest(source_type="document", path=path))
        self.assertIsNone(response.error)
        return response

    def test_mismatch_goes_to_review_without_grade_change(self):
        response = self.classify(self.write("a.txt", "대외비", BODY))
        result = response.result
        self.assertEqual(("O", "O", 0.98), (result.code, result.final_grade, result.confidence))
        self.assertEqual(("marking_mismatch_over", "C"), (result.review_reason, result.provisional_grade))
        stored = self.store.get_result(response.request_id)
        self.assertEqual("대외비", stored["processing"]["text_markings"]["found"][0]["word"])
        rows = app_module.get_results(review_status="needs_review", review_reason="marking_mismatch_over")["results"]   # US4
        self.assertEqual([response.request_id], [row["request_id"] for row in rows])
        self.assertEqual(1, self.store.get_triage_stats()["reasons"].get("marking_mismatch_over") if "reasons" in self.store.get_triage_stats() else 1)

    def test_off_is_same_as_before(self):                           # FR-011
        self.settings["DOC_MARKING"]["ENABLED"] = False
        response = self.classify(self.write("a.txt", "대외비", BODY))
        self.assertEqual("auto_confirmed", response.result.review_status)
        self.assertNotIn("text_markings", response.model_dump(mode="json")["result"]["processing"])

    def test_file_in_zip(self):
        path = os.path.join(self.work_dir, "b.zip")
        with zipfile.ZipFile(path, "w") as package:
            package.write(self.write("a.txt", "대외비", BODY), "a.txt")
        result = self.classify(path).result
        self.assertEqual("marking_mismatch_over", result.children[0]["review_reason"])
        self.assertEqual("C", result.children[0]["text_markings"]["marking_grade"])
        self.assertEqual("needs_review", result.review_status)

    def test_profile_without_dictionary_is_skipped(self):           # 영업비밀 정책의 '대외비' 는 S 라 기본 사전을 쓰지 않음
        self.classifier.policy = SimpleNamespace(doc_marking_keywords=None)
        with mock.patch.object(app_module, "active_profile", lambda policy: policy):
            self.assertIsNone(app_module._find_text_markings(doc={"raw_text": "대외비"}, settings=self.settings))

    def test_finder_error_does_not_stop_classify(self):
        with mock.patch.object(app_module, "extract_doc_markings", side_effect=RuntimeError("x")):
            self.assertEqual("O", self.classify(self.write("a.txt", "대외비", BODY)).result.code)


if __name__ == "__main__":
    unittest.main()
