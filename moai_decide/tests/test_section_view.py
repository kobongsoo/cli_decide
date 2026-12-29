#----------------------------------------------------------------------
# MD-042 구간별 등급 목록 · 부분공개 가림 사본 시험 — 모델 서버 없이 돈다
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_section_view
#----------------------------------------------------------------------

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import HTTPException                                                      # noqa: E402

import src.server.app as app_module                                                    # noqa: E402
import src.server.result_store as store_module                                         # noqa: E402
from src.server import section_view                                                    # noqa: E402
from src.server.schemas import ClassifyRequest, RedactedCopyRequest                    # noqa: E402
from tests.make_long_doc_samples import PLANTS                                         # noqa: E402
from tests.make_section_samples import make_paragraphs, write_document                 # noqa: E402

VIEW_SETTINGS = section_view.merge_section_settings({"SECTION_VIEW": {"ENABLED": True}})
PLANT_LINES = [(line, code) for code, text in PLANTS.values() for line in text.split("\n") if len(line) > 12]


# 심은 글의 줄이 보이면 그 등급을 내는 가짜 판정기 ('약한신호' 가 있으면 문턱에 못 미친 S)
class LineClassifier:
    model = "fake-model"

    def __init__(self):
        self.count = 0
        self.only_long = False      # True 면 긴 글(기준 판정)에서만 알아봄

    def classify_with_rationale(self, text:str, **_options):
        self.count += 1
        codes = {code for line, code in PLANT_LINES if line[:12] in text or line[-12:] in text}
        if self.only_long and len(text) < 1000:
            codes = set()
        code, top = ("C" if "C" in codes else "S" if "S" in codes else "O"), 0.99999
        if code == "O" and "약한신호" in text and len(text) < 1000:
            code, top = "S", 0.9
        labels = {"C": "critical", "S": "secure", "O": "open"}
        probs = {label: top if one == code else (1 - top) / 2 for one, label in labels.items()}
        return {"grade": labels[code], "code": code, "confidence": top, "probs": probs,
                "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "", "keywords": []}}, 0


def section(start, end, code, status="judged", item=None, p_open=1.0):
    return {"index": start, "start": start, "end": end, "page_from": None, "page_to": None, "code": code, "status": status,
            "probs": {"open": p_open}, "item": {"top": item} if item else None}


class SpanTest(unittest.TestCase):

    def spans(self, text, *sections, baseline=None, secrets=None, **changes):
        view = {"sections": list(sections), "baseline": baseline}
        settings = {**VIEW_SETTINGS, **changes}
        spans, count, warnings = section_view.redaction_spans(text=text, view=view, view_settings=settings, secrets=secrets)
        return section_view.redact_text(text, spans, settings), count, warnings

    def test_overlap_keeps_higher_grade(self):
        text = "0123456789abcdefghij"
        self.assertEqual(("01[비공개 C등급]cdefghij", 2, []), self.spans(text, section(2, 8, "S"), section(6, 12, "C"), section(0, 4, "O")))
        self.assertEqual("[비공개 5·6호]cdefghij", self.spans(text, section(0, 8, "S", item="6"), section(6, 12, "S", item="5"))[0])
        self.assertEqual("0[비공개 S등급][비공개 C등급]89abcdefghij", self.spans(text, section(1, 4, "S"), section(4, 8, "C"))[0])

    def test_neighbor_with_blank_only(self):
        self.assertEqual("[비공개 S등급]\n끝", self.spans("가나\n\n다라\n끝", section(0, 2, "S"), section(4, 6, "S"))[0])
        self.assertEqual("[비공개 S등급]중[비공개 S등급]", self.spans("가나중다라", section(0, 2, "S"), section(3, 5, "S"))[0])

    def test_weak(self):
        text, _count, warnings = self.spans("가나다라", section(0, 2, "S", status="weak"))
        self.assertEqual("[비공개 S등급](검토)다라", text)
        self.assertEqual(1, len(warnings))
        self.assertEqual("가나다라", self.spans("가나다라", section(0, 2, "S", status="weak"), INCLUDE_WEAK=False)[0])

    def test_neighbor_with_small_signal(self):
        parts = [section(0, 2, "O", p_open=0.99), section(2, 4, "S", p_open=0.0), section(4, 6, "O", p_open=0.998), section(6, 8, "O", p_open=0.99)]
        text, count, warnings = self.spans("가나다라마바사아", *parts)
        self.assertEqual(("[비공개 S등급]사아", 1, 1), (text, count, len(warnings)))        # 옆이 아닌 마지막 구간은 그대로
        self.assertEqual("가나[비공개 S등급]마바사아", self.spans("가나다라마바사아", *parts, NEIGHBOR_MIN_P=2)[0])

    def test_unlocated_baseline_hides_whole_front(self):
        baseline = {"code": "C", "start": 0, "end": 4}
        self.assertEqual("[비공개 C등급](검토)마바", self.spans("가나다라마바", section(0, 2, "S"), section(4, 6, "O"), baseline=baseline)[0])
        self.assertEqual("[비공개 C등급]다라마바", self.spans("가나다라마바", section(0, 2, "C"), baseline=baseline)[0])

    def test_secret_in_open_section(self):
        finding = SimpleNamespace(start=3, end=7, label_ko="비밀번호 패턴")
        self.assertEqual("abc****(비밀번호 패턴)h", self.spans("abcDEFGh", secrets=[finding])[0])
        self.assertEqual("a[비공개 S등급]****(비밀번호 패턴)h", self.spans("abcDEFGh", section(1, 5, "S"), secrets=[finding])[0])

    def test_wrong_settings(self):
        for wrong in ({"REDACT_GRADES": ["S"]}, {"REDACT_GRADES": []}, {"REDACT_GRADES": "C"}, {"PLACEHOLDER_ITEM": "x"}, {"NEIGHBOR_MIN_P": -1}):
            with self.assertRaises(ValueError, msg=str(wrong)):
                section_view.merge_section_settings({"SECTION_VIEW": {"ENABLED": True, **wrong}})
        section_view.merge_section_settings({"SECTION_VIEW": {"REDACT_GRADES": []}})     # 꺼져 있으면 보지 않음


class ServerTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp())
        self.out_dir = os.path.join(self.work_dir, "out")
        self.settings = {"DOC_CHUNK": {"ENABLED": True, "EARLY_STOP_ON_C": False}, "TRIAGE": {"SAMPLE_RATE": 0},
                         "SECTION_VIEW": {"ENABLED": True, "OUTPUT_DIR": self.out_dir}, "SECURITY": {"ALLOWED_LOCAL_DIRS": [self.work_dir]}}
        self.classifier = LineClassifier()
        self.store = store_module.ResultStore(os.path.join(self.work_dir, "results.db"))
        for name, value in {"_load_settings": lambda: self.settings, "_g_classifier": self.classifier, "_g_llm_selfcheck": None,
                            "_g_item_estimator": None, "get_result_store": lambda: self.store}.items():
            patcher = mock.patch.object(app_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.log_buffer = io.StringIO()
        redirect = contextlib.redirect_stdout(self.log_buffer)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def make(self, number:int = 0, extension:str = "txt"):
        path = os.path.join(self.work_dir, f"사업 추진 보고서_{number}.{extension}")
        paragraphs = make_paragraphs(number)
        write_document(path, paragraphs)
        return path, paragraphs

    def classify(self, path:str) -> str:
        response = app_module._classify_and_save(ClassifyRequest(source_type="document", path=path))
        self.assertIsNone(response.error)
        return response.request_id

    def copy(self, request_id:str, **options):
        return app_module.make_redacted_copy(request_id, RedactedCopyRequest(**{"actor": "담당자", **options}), x_reviewer=None)

    def assert_refused(self, status:int, code:str, function, *arguments, **options):
        with self.assertRaises(HTTPException) as raised:
            function(*arguments, **options)
        self.assertEqual(status, raised.exception.status_code)
        self.assertIn(code, raised.exception.detail)

    #------------------------------------------------------------------
    # US1 구간 목록
    #------------------------------------------------------------------
    def test_sections_match_stored(self):                           # US1-1, SC-001 · SC-005
        for number in range(12):
            path, paragraphs = self.make(number, ["txt", "docx", "hwpx"][number % 3])
            request_id = self.classify(path)
            document = self.store.get_result(request_id)["processing"]["document"]
            view = app_module.get_result_sections(request_id)
            judged = [one for one in view.sections if one["index"] is not None]
            self.assertEqual([(one["index"], one["start"], one["end"], one["code"], one["probs"]) for one in document["chunks"][1:]],
                             [(one["index"], one["start"], one["end"], one["code"], one["probs"]) for one in judged])
            self.assertEqual(("full", True, "C"), (view.coverage, view.can_copy, view.document_code))
            self.assertEqual(sum(view.summary.values()), len(view.sections))
            self.assertEqual({"C", "S", "O"}, {one["code"] for one in view.ranges})
            self.assertEqual(len(judged), sum(one["section_count"] for one in view.ranges))
            dumped = view.model_dump_json() + self.log_buffer.getvalue() + json.dumps(self.store.get_result(request_id), ensure_ascii=False, default=str)
            for paragraph in paragraphs:
                self.assertNotIn(paragraph["text"][-15:], dumped)

    def test_stopped_early(self):                                   # US1-2
        self.settings["DOC_CHUNK"]["EARLY_STOP_ON_C"] = True
        request_id = self.classify(self.make(0)[0])
        view = app_module.get_result_sections(request_id)
        self.assertEqual(("partial", "stopped_early"), (view.coverage, view.coverage_reason))
        self.assertGreater(view.summary["not_judged"], 0)
        self.assertIsNone(view.ranges[-1]["code"])
        waiting = [one for one in view.sections if one["status"] == "not_judged"]
        self.assertTrue(all(one["start"] is not None for one in waiting))

    def test_old_result_without_positions(self):
        self.settings["DOC_CHUNK"]["EARLY_STOP_ON_C"] = True
        row = self.store.get_result(self.classify(self.make(0)[0]))
        document = row["processing"]["document"]
        expected = len(document.pop("skipped_chunks"))
        document.pop("raise_min_p")
        view = section_view.build_sections(row=row, raise_min_p=0.9998)
        self.assertEqual(expected, view["summary"]["not_judged"] + view["summary"]["form_skipped"])

    def test_refusals(self):                                        # US1-3
        short_path = os.path.join(self.work_dir, "short.txt")
        with open(short_path, "w", encoding="utf-8") as text_file:
            text_file.write("봄꽃 축제는 4월 첫째 주에 열리고 누구나 무료로 온다.")
        short_id = self.classify(short_path)
        self.assert_refused(409, "NO_SECTIONS", app_module.get_result_sections, short_id)
        self.assert_refused(409, "NO_SECTIONS", self.copy, short_id)
        self.assert_refused(404, "찾을 수 없습니다", app_module.get_result_sections, "없음")
        self.settings["SECTION_VIEW"]["ENABLED"] = False
        self.assert_refused(503, "꺼져", app_module.get_result_sections, short_id)
        self.assert_refused(503, "꺼져", self.copy, short_id)

    def test_off_adds_nothing(self):                                # 꺼져 있으면 결과 모양이 예전과 같음
        self.settings["SECTION_VIEW"]["ENABLED"] = False
        document = self.store.get_result(self.classify(self.make(0)[0]))["processing"]["document"]
        self.assertFalse({"skipped_chunks", "raise_min_p"} & set(document))

    def test_estimate_items(self):                                  # US1-4
        request_id = self.classify(self.make(0)[0])
        self.assertIn("꺼져", app_module.get_result_sections(request_id, estimate_items=True).warnings[0])
        seen:list = []
        def estimate(grade, text, kind):
            seen.append(text)
            return {"status": "success", "top_item": {"critical": "2", "secure": "6"}[grade], "summary": "2호 81%"}
        with mock.patch.object(app_module, "_g_item_estimator", SimpleNamespace(estimate=estimate)):
            view = app_module.get_result_sections(request_id, estimate_items=True)
            self.assertEqual({"C": {"2"}, "S": {"6"}}, {code: {one["item"]["top"] for one in view.sections if one["code"] == code} for code in "CS"})
            self.assertEqual("C", view.document_code)
            made = self.copy(request_id, estimate_items=True)
        self.assertTrue(all(any(line[:8] in text or line[-8:] in text for line, _code in PLANT_LINES) for text in seen))
        self.assertEqual("item", made.placeholder_kind)
        with open(made.output_path, encoding="utf-8") as copy_file:
            body = copy_file.read()
        self.assertIn("[비공개 2호]", body)
        self.assertIn("[비공개 6호]", body)

    #------------------------------------------------------------------
    # US2 가림 사본
    #------------------------------------------------------------------
    def test_copy_hides_and_keeps(self):                            # US2-1, SC-002 · 003 · 004 · 005
        kept = total = 0
        for number in range(12):
            path, paragraphs = self.make(number, ["txt", "docx", "hwpx"][number % 3])
            with open(path, "rb") as source_file:
                before = hashlib.sha256(source_file.read()).hexdigest()
            request_id = self.classify(path)
            made = self.copy(request_id)
            with open(made.output_path, encoding="utf-8") as copy_file:
                body = copy_file.read()
            self.assertTrue(body.startswith("[자동 생성 초안 — 담당자 확인 필요]"))
            for paragraph in paragraphs:
                for line in paragraph["text"].split("\n"):
                    if paragraph["code"] != "O" and len(line) > 12:
                        self.assertNotIn(line, body, path)
                    if paragraph["code"] == "O":
                        total += len(line)
                        kept += sum(len(sentence) for sentence in line.split(". ") if sentence in body)
            with open(path, "rb") as source_file:
                self.assertEqual(before, hashlib.sha256(source_file.read()).hexdigest())
            history = self.store.list_review_history(request_id)[-1]
            self.assertEqual(("redacted_copy", "담당자"), (history["action"], history["actor"]))
            self.assertEqual({"format": "txt", "redacted": made.redacted_sections, "file": os.path.basename(made.output_path)}, json.loads(history["reason"]))
        self.assertGreater(kept / total, 0.8)                       # 95% 는 실제 판정기로 보고서에서 잼

    def test_no_overwrite(self):                                    # US2-4
        request_id = self.classify(self.make(0)[0])
        names = [os.path.basename(self.copy(request_id).output_path) for _count in range(3)]
        self.assertEqual(["사업 추진 보고서_0_부분공개사본.txt", "사업 추진 보고서_0_부분공개사본_2.txt", "사업 추진 보고서_0_부분공개사본_3.txt"], names)

    def test_source_changed(self):                                  # US2-2
        path, _paragraphs = self.make(0)
        request_id = self.classify(path)
        with mock.patch.object(app_module, "_extract_document_text", return_value=("", {"full_text": "가" * 10}, "", "")):
            self.assert_refused(409, "SOURCE_CHANGED", self.copy, request_id)            # 읽기 프로그램이 바뀐 경우
        with open(path, "a", encoding="utf-8") as text_file:
            text_file.write(" ")
        self.assert_refused(409, "SOURCE_CHANGED", self.copy, request_id)
        os.remove(path)
        self.assert_refused(409, "NO_SOURCE", self.copy, request_id)
        self.assertFalse(app_module.get_result_sections(request_id).can_copy)
        self.assertFalse(os.path.exists(self.out_dir))

    def test_partial_then_rejudge(self):                            # US2-3
        self.settings["DOC_CHUNK"].update(EARLY_STOP_ON_C=True, MAX_CHUNKS=5)
        path, paragraphs = self.make(3)
        request_id = self.classify(path)
        self.assert_refused(409, "PARTIAL_COVERAGE", self.copy, request_id)
        made = self.copy(request_id, rejudge_all=True)
        self.assertEqual(made.request_id, made.rejudged_request_id)
        self.assertNotEqual(request_id, made.request_id)
        self.assertEqual("full", app_module.get_result_sections(made.request_id).coverage)
        with open(made.output_path, encoding="utf-8") as copy_file:
            body = copy_file.read()
        for paragraph in paragraphs:
            if paragraph["code"] != "O":
                self.assertNotIn(paragraph["text"].split("\n")[1], body)
        self.assertIsNone(app_module._g_chunk_overrides.get())
        self.assertEqual("partial", app_module.get_result_sections(self.classify(path)).coverage)   # 다음 요청은 원래 설정
        self.settings["SECTION_VIEW"]["ALLOW_REJUDGE"] = False
        self.assert_refused(409, "PARTIAL_COVERAGE", self.copy, request_id, rejudge_all=True)

    def test_bad_requests(self):
        request_id = self.classify(self.make(0)[0])
        self.assert_refused(400, "FORMAT_NOT_SUPPORTED", self.copy, request_id, format="docx")
        self.assert_refused(400, "actor", self.copy, request_id, actor="")
        self.settings["SECTION_VIEW"]["OUTPUT_DIR"] = "/private/tmp/elsewhere"
        self.assert_refused(400, "OUTPUT_DIR_NOT_ALLOWED", self.copy, request_id)

    def test_sensitive_document_without_section_is_refused(self):   # 사람이 S 로 정했는데 가릴 곳이 없으면 그대로 내보내지 않음
        path = os.path.join(self.work_dir, "open.txt")
        write_document(path, [paragraph for paragraph in make_paragraphs(0) if paragraph["code"] == "O"])
        request_id = self.classify(path)
        self.assertEqual(0, self.copy(request_id).redacted_sections)
        app_module.review_result(request_id, app_module.ReviewRequest(action="change", new_grade="S", reviewer="담당자", reason="확인"), x_reviewer=None)
        self.assert_refused(409, "NOTHING_TO_REDACT", self.copy, request_id)
        self.assertIn("검토로 S", app_module.get_result_sections(request_id).warnings[0])

    def test_front_only_baseline(self):                             # 앞부분 전체로만 민감 → 통째로 가림
        self.classifier.only_long = True
        path, _paragraphs = self.make(0)
        request_id = self.classify(path)
        view = app_module.get_result_sections(request_id)
        if view.baseline["code"] == "O":
            self.skipTest("심은 글이 앞부분에 없음")
        self.assertFalse(view.baseline["is_located"])
        with open(self.copy(request_id).output_path, encoding="utf-8") as copy_file:
            self.assertIn("등급](검토)", copy_file.read()[:200])

    def test_speed(self):                                           # SC-006
        chunk = {"start": 0, "end": 150, "page_from": 1, "page_to": 1, "code": "O", "probs": {"critical": 0.0, "secure": 0.0, "open": 1.0}}
        row = {"code": "O", "processing": {"document": {"baseline_judged": True, "chunks": [{**chunk, "index": index, "start": index * 150, "end": index * 150 + 150}
                                                                                           for index in range(301)]}}}
        started = time.perf_counter()
        self.assertEqual(300, section_view.build_sections(row=row, raise_min_p=0.9998)["summary"]["O"])
        self.assertLess(time.perf_counter() - started, 0.5)


if __name__ == "__main__":
    unittest.main()
