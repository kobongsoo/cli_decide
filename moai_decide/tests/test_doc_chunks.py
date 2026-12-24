#----------------------------------------------------------------------
# MD-026 긴 문서 구간 판정 시험
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_doc_chunks -v
# - 모델 서버 필요 없음 (가짜 LLM 서버 tests/fake_llm_server.py · 가짜 분류기 사용)
# - 출처 : cli_decide/specs/MD-026-long-doc-chunk-judge/tasks.md (T008 · T010 · T012 · T016 · T020)
#----------------------------------------------------------------------

import copy
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, os.path.join(ROOT_DIR, "tests"))

import src.server.app as app_module                                       # noqa: E402
import src.server.result_store as result_store_module                     # noqa: E402
from fake_llm_server import FakeLlmServer                                 # noqa: E402
from src.classifier import text_chunk_judge                               # noqa: E402
from src.classifier.llm_classifier import LlmClassifier                   # noqa: E402
from src.classifier.text_chunk_judge import (build_doc_chunks, classify_doc_chunks, judge_document,   # noqa: E402
                                             limit_pages, merge_doc_chunk_settings, resolve_max_pages)
from src.policy.policy_loader import load_policy                          # noqa: E402
from src.policy.policy_version import PolicyRegistry                      # noqa: E402
from src.server.schemas import ClassifyOptions, ClassifyRequest, ClassifyResult, Rationale, Status   # noqa: E402
from src.server.triage import DEFAULT_TRIAGE_SETTINGS                     # noqa: E402

PLAIN_LINE = "가람시는 시민공원에서 열리는 책 축제를 안내한다. "     # 평범한 공개 글 (가짜 기관)
SECRET_S = "협력업체 단가표 가상부품 A 1,234원"                      # 가짜 LLM 이 S 로 보는 글
SECRET_C = "작전 계획 가상 집결지"                                   # 가짜 LLM 이 C 로 보는 글


#------------------------------------------------------------------
# 가짜 LLM 답 규칙 : 심은 낱말 → 등급 (실제 모델 대신)
#------------------------------------------------------------------
def planted_answer(input_text:str) -> dict:
    if "작전 계획" in input_text:
        return {"A": 0.97, "B": 0.02, "C": 0.01}
    if "단가표" in input_text:
        return {"A": 0.01, "B": 0.95, "C": 0.04}
    return {"A": 0.001, "B": 0.004, "C": 0.995}


#------------------------------------------------------------------
# 받은 글을 기록하는 가짜 분류기 (fail_at 번째 부름에서 오류)
#------------------------------------------------------------------
class RecordingClassifier:

    def __init__(self, fail_at:int=-1):
        self.texts:list = []
        self.fail_at = fail_at

    def classify_with_rationale(self, text:str):
        self.texts.append(text)
        if len(self.texts) - 1 == self.fail_at:
            return {}, 5001
        answer = planted_answer(text)
        probs = {"critical": answer["A"], "secure": answer["B"], "open": answer["C"]}
        grade = max(probs, key=probs.get)   # 확률이 가장 큰 등급
        code = {"critical": "C", "secure": "S", "open": "O"}[grade]
        keywords = []
        if code != "O":
            keywords = [f"낱말{code}"]
        return {"grade": grade, "code": code, "confidence": probs[grade], "probs": probs,
                "rationale": {"primary_reason": "근거", "detail": "설명", "policy_item": code, "keywords": keywords}}, 0


def text_span(text:str) -> list:
    return [{"start": 0, "end": len(text), "page": None, "type": "text"}]


def make_settings(**values) -> dict:
    # [bong][2026-12-22] 가짜 LLM 의 민감 확률이 0.96 이라 문턱을 0.9 로 낮춰 씀 (문턱 동작은 RaiseMinPTest 에서 따로 봄)
    return merge_doc_chunk_settings(dict({"ENABLED": True, "RAISE_MIN_P": 0.9}, **values))


def make_stats(text:str, spans:list=None) -> dict:
    return {"format": "direct_text", "char_count": min(len(text), 1500), "truncated": len(text) > 1500, "pages": 0,
            "full_text": text, "spans": spans or text_span(text)}


#------------------------------------------------------------------
# 문단(빈 줄로 나뉜) 글을 만든다 : 평범한 문단 여러 개 + 마지막에 심은 글
#------------------------------------------------------------------
def long_text(paragraph_count:int, tail:str="") -> str:
    paragraphs:list = []
    for number in range(paragraph_count):
        paragraphs.append(f"{number}번 안내. " + PLAIN_LINE * 5)
    if tail:
        paragraphs.append(tail)
    return "\n\n".join(paragraphs).strip()


#######################################################################################################
# 1) 구간 만들기 (T008)
#######################################################################################################
class BuildChunksTest(unittest.TestCase):

    #------------------------------------------------------------------
    # 모든 구간이 지켜야 하는 것 : 상한 이하, 글 = 전체 글[start:end], 빠진 글자 없음(공백만 빼고)
    #------------------------------------------------------------------
    def check_chunks(self, text:str, chunks:list, max_chars:int):
        covered_until = 0
        for chunk in chunks:
            self.assertLessEqual(len(chunk["text"]), max_chars)
            self.assertEqual(chunk["text"], text[chunk["start"]:chunk["end"]])
            skipped_text = text[covered_until:chunk["start"]]     # 앞 구간과 이 구간 사이에 빠진 글
            self.assertEqual(skipped_text.strip(), "")
            self.assertGreater(chunk["end"], covered_until)       # 늘 새 글이 들어감
            covered_until = chunk["end"]
        self.assertEqual(text[covered_until:].strip(), "")

    def test_block_boundaries_and_pages(self):
        blocks = ["가" * 200, "나" * 200, "다" * 200, "라" * 200]
        text = "\n".join(blocks)
        spans = []
        for number in range(4):
            spans.append({"start": number * 201, "end": number * 201 + 200, "page": number + 1, "type": "paragraph"})
        chunks = build_doc_chunks(text=text, spans=spans, chunk_settings=make_settings(CHUNK_CHARS=410, OVERLAP_BLOCKS=0))
        self.assertEqual([(chunk["start"], chunk["end"]) for chunk in chunks], [(0, 401), (402, 803)])
        self.assertEqual([(chunk["page_from"], chunk["page_to"]) for chunk in chunks], [(1, 2), (3, 4)])
        self.check_chunks(text, chunks, 410)

    def test_long_table_split_by_line(self):
        rows = [f"가상부품{number:03d} | {number * 10}" for number in range(100)]
        text = "\n".join(rows)
        spans = [{"start": 0, "end": len(text), "page": 5, "type": "table"}]
        chunks = build_doc_chunks(text=text, spans=spans, chunk_settings=make_settings(CHUNK_CHARS=300, OVERLAP_BLOCKS=0))
        self.assertGreater(len(chunks), 3)
        self.check_chunks(text, chunks, 300)
        for chunk in chunks:
            self.assertTrue(chunk["text"].startswith("가상부품"))   # 줄 가운데서 자르지 않음
            self.assertEqual((chunk["page_from"], chunk["page_to"]), (5, 5))

    def test_sentence_and_hard_cut(self):
        sentences = ("값은 3.5% 이다. " * 40).strip()     # 줄바꿈 없는 긴 문단
        chunks = build_doc_chunks(sentences, text_span(sentences), make_settings(CHUNK_CHARS=100, OVERLAP_BLOCKS=0))
        self.check_chunks(sentences, chunks, 100)
        for chunk in chunks:
            self.assertTrue(chunk["text"].endswith("이다."))        # 소수점(3.5)에서 자르지 않음

        no_boundary = "가" * 1000                          # 경계가 전혀 없는 글
        chunks = build_doc_chunks(no_boundary, text_span(no_boundary), make_settings(CHUNK_CHARS=300))
        self.check_chunks(no_boundary, chunks, 300)

    def test_overlap_limited(self):
        text = long_text(20)
        chunks = build_doc_chunks(text, text_span(text), make_settings(CHUNK_CHARS=400, OVERLAP_MAX_CHARS=100))
        self.check_chunks(text, chunks, 400)
        overlaps:list = []
        for previous, current in zip(chunks, chunks[1:]):
            overlaps.append(previous["end"] - current["start"])
        self.assertTrue(all(overlap <= 100 for overlap in overlaps))
        self.assertTrue(any(overlap > 0 for overlap in overlaps))   # 실제로 겹침

    def test_legacy_paragraphs(self):
        text = "첫 문단 " * 20 + "\n\n" + "둘째 문단 " * 20 + "\n \n" + "셋째 문단 " * 20
        text = text.strip()
        spans = [{"start": 0, "end": len(text), "page": None, "type": "legacy"}]
        chunks = build_doc_chunks(text, spans, make_settings(CHUNK_CHARS=130, OVERLAP_BLOCKS=0))
        self.assertEqual([chunk["text"][:2] for chunk in chunks], ["첫 ", "둘째", "셋째"])
        self.assertEqual((chunks[0]["page_from"], chunks[0]["page_to"]), (None, None))

    def test_many_sizes_keep_all_text(self):
        text = long_text(12, tail=SECRET_S) + "\n" + "끝" * 700
        for size in [50, 150, 300, 600, 1500]:
            for overlap in [0, 1, 3]:
                with self.subTest(size=size, overlap=overlap):
                    chunks = build_doc_chunks(text, text_span(text), make_settings(CHUNK_CHARS=size, OVERLAP_BLOCKS=overlap))
                    self.check_chunks(text, chunks, size)

    def test_limit_pages(self):
        spans = [{"start": 0, "end": 3, "page": 1, "type": "paragraph"}, {"start": 4, "end": 7, "page": 2, "type": "paragraph"}]
        self.assertEqual(limit_pages("첫쪽글\n둘쪽글", spans, 1), ("첫쪽글", spans[:1], True))
        self.assertEqual(limit_pages("첫쪽글\n둘쪽글", spans, 2), ("첫쪽글\n둘쪽글", spans, False))
        self.assertEqual(limit_pages("첫쪽글\n둘쪽글", spans, 0), ("첫쪽글\n둘쪽글", spans, False))

    def test_page_zero_means_unknown(self):   # docx · hwpx 는 쪽이 없어 0 으로 들어옴
        spans = [{"start": 0, "end": 3, "page": 0, "type": "paragraph"}]
        chunks = build_doc_chunks("첫쪽글", spans, make_settings())
        self.assertEqual((chunks[0]["page_from"], chunks[0]["page_to"]), (None, None))
        self.assertEqual(limit_pages("첫쪽글", spans, 1)[2], False)

    def test_resolve_max_pages(self):
        settings = make_settings(MAX_PAGES=200)
        self.assertEqual(resolve_max_pages(20, 20, settings), 200)   # 요청 기본값 → DOC_CHUNK.MAX_PAGES
        self.assertEqual(resolve_max_pages(5, 20, settings), 5)      # 일부러 준 값은 지킴


#######################################################################################################
# 2) 구간 판정 (T010 · T020)
#######################################################################################################
class JudgeDocumentTest(unittest.TestCase):

    def judge(self, text:str, classifier=None, spans:list=None, max_pages:int=200, **values):
        self.classifier = classifier or RecordingClassifier()
        self.stats = make_stats(text, spans)
        return judge_document(extraction_stats=self.stats, llm_classifier=self.classifier,
                              chunk_settings=make_settings(**values), max_doc_chars=1500, max_pages=max_pages)

    def test_tail_secret_decides(self):   # SC-001 모양
        text = long_text(25, tail=SECRET_S)
        judged, error = self.judge(text)
        self.assertEqual((error, judged["code"], judged["grade"]), (0, "S", "secure"))
        deciding = judged["document"]["deciding_chunk"]
        secret_position = text.index(SECRET_S)
        self.assertLessEqual(deciding["start"], secret_position)
        self.assertGreaterEqual(deciding["end"], secret_position + len(SECRET_S))
        self.assertEqual(judged["confidence"], 0.95)
        self.assertGreaterEqual(judged["probs"]["secure"] + judged["probs"]["critical"], 0.95)   # noisy-OR 는 구간 값 이상
        self.assertEqual(judged["rationale"]["keywords"][0], "낱말S")                              # FR-007
        self.assertFalse(judged["document"]["truncated"])
        self.assertEqual(self.stats["char_count"], len(text))
        self.assertNotIn("full_text", self.stats)

    def test_short_document_is_not_split_when_off(self):   # SPLIT_SHORT_DOCS=false : 1,500자까지는 끔과 같음
        for length in [30, 600, 601, 1200, 1500]:
            with self.subTest(length=length):
                text = (PLAIN_LINE * 60)[:length].strip()
                judged, _error = self.judge(text, SPLIT_SHORT_DOCS=False)
                self.assertEqual(self.classifier.texts, [text])          # 같은 글로 한 번만
                expected, _error = RecordingClassifier().classify_with_rationale(text)
                for key in ["code", "grade", "confidence", "probs", "rationale"]:
                    self.assertEqual(judged[key], expected[key])
                self.assertEqual((judged["document"]["chunk_count"], judged["document"]["chunk_total"]), (1, 1))

    # [bong][2026-12-22] 짧은 문서도 나누기 : 구간 크기 이하는 한 번만
    def test_text_within_chunk_is_judged_once(self):
        for length in [30, 299, 300]:
            with self.subTest(length=length):
                judged, _error = self.judge("가" * length, CHUNK_CHARS=300)
                self.assertEqual(self.classifier.texts, ["가" * length])
                self.assertEqual((judged["document"]["chunk_total"], judged["document"]["baseline_judged"]), (1, True))
        self.judge("가" * 301, CHUNK_CHARS=300)
        self.assertEqual(self.classifier.texts[0], "가" * 301)            # 글 전체를 먼저 봄
        self.assertGreater(len(self.classifier.texts), 2)

    # 섞이면 O 로 보는 분류기(희석 흉내) : 구간으로 나눠야 찾음
    def test_short_diluted_secret_is_found(self):
        text = long_text(4, tail=SECRET_S)
        self.assertLess(len(text), 1500)
        classifier = RecordingClassifier()
        original = classifier.classify_with_rationale

        def diluted(text:str):
            if len(text) > 400:                                           # 긴 입력이면 민감 문장이 묻힘
                original(text)
                return RecordingClassifier().classify_with_rationale(PLAIN_LINE)
            return original(text)

        classifier.classify_with_rationale = diluted
        judged, _error = self.judge(text, classifier=classifier, SPLIT_SHORT_DOCS=False)
        self.assertEqual(judged["code"], "O")
        judged, _error = self.judge(text, classifier=classifier)
        self.assertEqual((judged["code"], judged["document"]["baseline_judged"]), ("S", True))
        self.assertGreater(judged["document"]["deciding_chunk"]["index"], 0)
        self.assertIn("결정 구간", judged["rationale"]["detail"])

    # 글 전체로만 S 인 문서 : 조각이 모두 O 여도 등급이 낮아지지 않음
    def test_short_grade_never_drops_below_whole(self):
        classifier = RecordingClassifier()

        def whole_only(text:str):
            if len(text) > 400:
                return RecordingClassifier().classify_with_rationale(SECRET_S)
            return RecordingClassifier().classify_with_rationale(PLAIN_LINE)

        classifier.classify_with_rationale = whole_only
        for max_chunks in [0, 1]:                                         # 상한이 1 이어도 통째 판정은 늘 함
            judged, _error = self.judge(long_text(4), classifier=classifier, MAX_CHUNKS=max_chunks)
            self.assertEqual((judged["code"], judged["document"]["deciding_chunk"]["index"]), ("S", 0))
            self.assertIn("한 번에 본 판정이 등급을 정함", judged["rationale"]["detail"])

    def test_1501_chars_is_split(self):
        self.judge("가" * 1501)
        self.assertGreater(len(self.classifier.texts), 1)

    def test_early_stop_on_c(self):
        text = long_text(5) + "\n\n" + SECRET_C + "\n\n" + long_text(20)
        judged, _error = self.judge(text)
        document = judged["document"]
        self.assertEqual(judged["code"], "C")
        self.assertTrue(document["stopped_early"])
        self.assertLess(document["chunk_count"], document["chunk_total"])
        self.assertEqual(len(self.classifier.texts), document["chunk_count"])
        # 끄면 끝까지 판정, 등급은 같음
        judged, _error = self.judge(text, EARLY_STOP_ON_C=False)
        self.assertEqual((judged["code"], judged["document"]["stopped_early"]), ("C", False))
        self.assertEqual(judged["document"]["chunk_count"], judged["document"]["chunk_total"])

    def test_max_chunks(self):
        judged, _error = self.judge(long_text(25, tail=SECRET_S), MAX_CHUNKS=3)
        document = judged["document"]
        self.assertEqual((judged["code"], document["chunk_count"]), ("O", 4))   # 기준 판정 1 + 구간 3
        self.assertTrue(document["truncated_chunks"] and document["truncated"])
        self.assertIn("앞 3개까지만", judged["rationale"]["detail"])

    def test_page_limit_is_reported(self):
        first = long_text(15)
        text = first + "\n" + SECRET_S
        spans = [{"start": 0, "end": len(first), "page": 1, "type": "paragraph"},
                 {"start": len(first) + 1, "end": len(text), "page": 2, "type": "table"}]
        judged, _error = self.judge(text, spans=spans, max_pages=1)
        self.assertEqual((judged["code"], judged["document"]["truncated_pages"]), ("O", True))
        judged, _error = self.judge(text, spans=spans)
        self.assertEqual((judged["code"], judged["document"]["truncated_pages"]), ("S", False))
        self.assertEqual(judged["document"]["deciding_chunk"]["page_to"], 2)
        self.assertIn("2쪽", judged["rationale"]["detail"])

    def test_llm_error_fails_whole_document(self):
        judged, error = self.judge(long_text(25, tail=SECRET_S), classifier=RecordingClassifier(fail_at=2))
        self.assertEqual((judged, error), ({}, 5001))
        self.assertEqual(len(self.classifier.texts), 3)      # 오류 뒤로는 더 부르지 않음

    def test_single_chunk_keeps_probs(self):   # FR-005
        chunk = {"start": 0, "end": 5, "page_from": None, "page_to": None, "text": "단가표 1"}
        outcome, _error = classify_doc_chunks([chunk], RecordingClassifier(), make_settings())
        self.assertEqual(outcome["probs"], {"critical": 0.01, "secure": 0.95, "open": 0.04})

    def test_chunk_chars_capped_by_llm_limit(self):
        judged, _error = self.judge(long_text(25), CHUNK_CHARS=9000)
        self.assertEqual(judged["document"]["chunk_chars"], 1500)
        self.assertTrue(all(len(text) <= 1500 for text in self.classifier.texts))

    def test_excerpt(self):   # US3
        text = long_text(25, tail=SECRET_S)
        judged, _error = self.judge(text)
        self.assertNotIn("excerpt", judged["document"]["deciding_chunk"])
        judged, _error = self.judge(text, INCLUDE_EXCERPT=True)
        self.assertEqual(judged["document"]["deciding_chunk"]["excerpt"], judged["judged_text"][:200])
        self.assertNotIn("excerpt", text_chunk_judge.without_excerpt(judged["document"])["deciding_chunk"])
        self.assertIn("excerpt", judged["document"]["deciding_chunk"])     # 원래 dict 는 그대로


#######################################################################################################
# 2-1) 확률 문턱 RAISE_MIN_P ([bong][2026-12-22] 공개 규정 조각을 S · C 로 올리는 오탐 줄이기)
#######################################################################################################
class RaiseMinPTest(unittest.TestCase):

    #------------------------------------------------------------------
    # 글에 든 낱말마다 정한 확률로 답하는 분류기로 판정한다.
    # -in : answers:dict = {'낱말': (P(C), P(S), P(O))}, 없으면 O 0.999. 400자를 넘는 글은 whole 확률
    #------------------------------------------------------------------
    def judge(self, text:str, answers:dict, whole:tuple=(0.0, 0.001, 0.999), **values):
        self.calls = 0

        def classify(chunk_text:str):
            self.calls += 1
            picked = (0.0, 0.001, 0.999)
            if len(chunk_text) > 400:
                picked = whole
            else:
                for word, answer in answers.items():
                    if word in chunk_text:
                        picked = answer
            probs = {"critical": picked[0], "secure": picked[1], "open": picked[2]}
            grade = max(probs, key=probs.get)
            code = {"critical": "C", "secure": "S", "open": "O"}[grade]
            return {"grade": grade, "code": code, "confidence": probs[grade], "probs": probs,
                    "rationale": {"primary_reason": "근거", "detail": "설명", "policy_item": code, "keywords": []}}, 0

        classifier = mock.Mock()
        classifier.classify_with_rationale = classify
        chunk_settings = merge_doc_chunk_settings(dict({"ENABLED": True}, **values))
        judged, error = judge_document(extraction_stats=make_stats(text), llm_classifier=classifier,
                                       chunk_settings=chunk_settings, max_doc_chars=1500, max_pages=200)
        self.assertEqual(error, 0)
        return judged

    # 못 미치면 등급 · 확률이 끔(기준 판정)과 같고, 근거에만 남음 — 짧은 글 · 긴 글 모두
    def test_weak_chunk_does_not_change_result(self):
        for count in [4, 25]:
            with self.subTest(count=count):
                judged = self.judge(long_text(count, tail="감사 조항"), {"감사 조항": (0.0, 0.9994, 0.0006)})
                self.assertEqual((judged["code"], judged["probs"]), ("O", {"critical": 0.0, "secure": 0.001, "open": 0.999}))
                self.assertEqual(judged["document"]["weak_chunk_count"], 1)
                self.assertIn("등급에 쓰지 않은 구간 1개", judged["rationale"]["detail"])

    def test_threshold_is_inclusive(self):
        judged = self.judge(long_text(4, tail="단가"), {"단가": (0.0, 0.9995, 0.0005)}, RAISE_MIN_P=0.9995)
        self.assertEqual((judged["code"], judged["document"]["weak_chunk_count"]), ("S", 0))

    # 문턱은 S · C 를 합친 확률로 봄 : 둘 사이에서 갈려도 '민감한 것' 이 확실하면 올림
    def test_uses_sum_of_s_and_c(self):
        judged = self.judge(long_text(4, tail="명단"), {"명단": (0.6, 0.3999, 0.0001)})
        self.assertEqual(judged["code"], "C")

    # 못 미친 C 에서는 멈추지 않음 → 뒤의 확실한 S 를 찾음
    def test_weak_c_does_not_stop(self):
        text = "수사 조항\n\n" + long_text(20, tail="단가")
        judged = self.judge(text, {"수사 조항": (0.99, 0.0, 0.01), "단가": (0.0, 0.9999, 0.0001)})
        self.assertEqual((judged["code"], judged["document"]["stopped_early"], judged["document"]["weak_chunk_count"]), ("S", False, 1))

    # 긴 글도 앞 1,500자를 한 번에 본 등급(끔)보다 낮아지지 않음. 기준 판정에는 문턱을 쓰지 않음
    def test_long_grade_never_drops_below_baseline(self):
        judged = self.judge(long_text(25), {}, whole=(0.0, 0.7, 0.3))
        self.assertEqual((judged["code"], judged["probs"]["secure"]), ("S", 0.7))
        self.assertEqual(judged["document"]["deciding_chunk"]["index"], 0)

    # 빈 서식 구간은 S 로 나올 글이어도 판정하지 않음. 끄면 예전처럼 판정함
    def test_form_chunk_is_not_judged(self):
        form = "주민등록번호 :\n성 명: (인)\n( 년 월 일 현재)"
        answers = {"주민등록번호": (0.0, 0.9999, 0.0001)}
        judged = self.judge(long_text(8) + "\n\n" + form, answers, CHUNK_CHARS=40, OVERLAP_BLOCKS=0)
        self.assertEqual((judged["code"], judged["document"]["form_chunk_count"]), ("O", 1))
        self.assertIn("판정하지 않은 구간 1개", judged["rationale"]["detail"])
        self.assertEqual(self.calls, judged["document"]["chunk_total"])
        judged = self.judge(long_text(8) + "\n\n" + form, answers, CHUNK_CHARS=40, OVERLAP_BLOCKS=0, SKIP_FORM_CHUNKS=False)
        self.assertEqual((judged["code"], judged["document"]["form_chunk_count"]), ("S", 0))

    def test_zero_means_no_threshold(self):
        judged = self.judge(long_text(4, tail="감사 조항"), {"감사 조항": (0.0, 0.6, 0.4)}, RAISE_MIN_P=0)
        self.assertEqual(judged["code"], "S")


#######################################################################################################
# 3) 정책 지문 (T016)
#######################################################################################################
class PolicyComponentTest(unittest.TestCase):

    def version_of(self, section) -> str:
        registry = PolicyRegistry()
        registry.register_settings(name="triage", values={"A": 1})
        text_chunk_judge.register_doc_chunk_component(registry=registry, settings={"DOC_CHUNK": section})
        return registry.version

    def test_fingerprint(self):
        base = PolicyRegistry()
        base.register_settings(name="triage", values={"A": 1})
        self.assertEqual(self.version_of({"ENABLED": False, "CHUNK_CHARS": 300}), base.version)   # 꺼짐 = 기능이 없던 때와 같음
        on_version = self.version_of({"ENABLED": True})
        self.assertNotEqual(on_version, base.version)
        self.assertNotEqual(self.version_of({"ENABLED": True, "CHUNK_CHARS": 450}), on_version)
        self.assertNotEqual(self.version_of({"ENABLED": True, "SPLIT_SHORT_DOCS": False}), on_version)
        self.assertNotEqual(self.version_of({"ENABLED": True, "RAISE_MIN_P": 0.99}), on_version)
        self.assertNotEqual(self.version_of({"ENABLED": True, "SKIP_FORM_CHUNKS": False}), on_version)
        self.assertEqual(self.version_of({"ENABLED": True, "INCLUDE_EXCERPT": True}), on_version)   # 발췌는 판정과 무관

    def test_unregister_when_turned_off(self):
        registry = PolicyRegistry()
        text_chunk_judge.register_doc_chunk_component(registry=registry, settings={"DOC_CHUNK": {"ENABLED": True}})
        text_chunk_judge.register_doc_chunk_component(registry=registry, settings={})
        self.assertEqual(registry.fingerprints(), {})


#######################################################################################################
# 4) 서버 흐름 (T012 · T013 · T015 · T020) — 가짜 LLM 서버 + 진짜 LlmClassifier
#######################################################################################################
class DocChunkApiTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.llm_server = FakeLlmServer(answer_fn=planted_answer).start()
        policy, _error = load_policy(os.path.join(ROOT_DIR, "config", "cso_policy.yaml"))
        # 라벨 토큰 번호는 원본 모델 폴더에서 읽으므로(시험 PC 에 없을 수 있음) 가짜 값을 씀
        with mock.patch("src.classifier.llm_classifier.find_vocab", return_value=None), \
             mock.patch("src.classifier.llm_classifier.build_bias", return_value={}):
            cls.classifier = LlmClassifier(policy=policy, base_url=cls.llm_server.base_url, model="fake-model")

    @classmethod
    def tearDownClass(cls):
        cls.llm_server.stop()

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md026_"))
        self.db_path = os.path.join(self.work_dir, "results.db")
        self.settings = copy.deepcopy(app_module._load_settings())
        self.settings["SECURITY"] = {"ALLOWED_LOCAL_DIRS": [self.work_dir], "API_KEY": "", "INCLUDE_EXCERPT": True}
        self.settings["TRIAGE"] = dict(DEFAULT_TRIAGE_SETTINGS, SAMPLE_RATE=0.0)
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["CONTAINER"] = dict(self.settings.get("CONTAINER") or {}, TMP_DIR=os.path.join(self.work_dir, "zip"))
        self.settings["DOC_CHUNK"] = {"ENABLED": False}
        registry = PolicyRegistry()
        registry.register_settings(name="cso_policy", values={"A": 1})
        patches = [
            mock.patch.object(app_module, "_load_settings", lambda: self.settings),
            mock.patch.object(app_module, "_g_classifier", self.classifier),
            mock.patch.object(app_module, "_g_item_estimator", None),
            mock.patch.object(app_module, "_g_llm_selfcheck", None),
            mock.patch.object(app_module, "_g_policy_registry", registry),
            mock.patch.object(result_store_module, "_g_result_store", result_store_module.ResultStore(db_path=self.db_path)),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.work_dir, True)
        self.registry = registry
        self.llm_server.requests.clear()

    def turn_on(self, **values):
        self.settings["DOC_CHUNK"] = dict({"ENABLED": True, "RAISE_MIN_P": 0.9}, **values)
        text_chunk_judge.register_doc_chunk_component(registry=self.registry, settings=self.settings)

    def write(self, name:str, text:str) -> str:
        path = os.path.join(self.work_dir, name)
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(text)
        return path

    def classify(self, path:str, **options):
        request = ClassifyRequest(source_type="document", path=path, options=ClassifyOptions(**options))
        response = app_module.classify(request)
        self.assertEqual(response.status, Status.SUCCESS, response.error)
        return response

    #------------------------------------------------------------------
    # DB 파일 전체(모든 표 · 모든 칸)를 글로 모은다 → 구간 글이 남았는지 찾기
    #------------------------------------------------------------------
    def dump_db(self, path:str) -> str:
        connection = sqlite3.connect(path)
        lines = list(connection.iterdump())
        connection.close()
        return "\n".join(lines)

    def test_off_is_unchanged(self):   # US1 수용 5 · FR-010
        response = self.classify(self.write("a.txt", long_text(25, tail=SECRET_S)))
        dumped = response.model_dump(mode="json")
        self.assertEqual(dumped["result"]["code"], "O")                      # 앞 1,500자만 봄
        self.assertNotIn("document", dumped["result"])
        self.assertNotIn("document", json.loads(response.model_dump_json())["result"])
        self.assertIn("앞 1500자만 보고 판정함", dumped["result"]["rationale"]["detail"])
        self.assertIn("doc_type", dumped["result"])                          # 다른 null 칸은 그대로 있음
        self.assertEqual(len(self.llm_server.bodies("/v1/chat/completions")), 1)
        stored = result_store_module._g_result_store.get_result(response.request_id)
        self.assertNotIn("document", stored["processing"])

    #------------------------------------------------------------------
    # 진짜 HTTP 응답(JSON)에서도 칸이 없어야 함 → uvicorn 을 빈 포트에 잠깐 띄움 (lifespan="off" = 서버 시작 함수를 부르지 않음)
    #------------------------------------------------------------------
    def test_http_response_off_has_no_field(self):
        import socket
        import threading
        import time
        import urllib.request
        import uvicorn

        listen_socket = socket.socket()
        listen_socket.bind(("127.0.0.1", 0))   # 0 = 빈 포트 자동
        port = listen_socket.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app_module.app, lifespan="off", log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listen_socket]}, daemon=True)
        thread.start()
        try:
            for _attempt in range(200):        # 뜰 때까지 최대 4초
                if server.started:
                    break
                time.sleep(0.02)
            body_bytes = json.dumps({"source_type": "document", "path": self.write("a.txt", long_text(25))}).encode("utf-8")

            def post() -> dict:
                request = urllib.request.Request(f"http://127.0.0.1:{port}/classify", data=body_bytes,
                                                 headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(request, timeout=10) as http_response:
                    return json.loads(http_response.read())

            self.assertNotIn("document", post()["result"])
            self.turn_on()
            self.assertGreater(post()["result"]["document"]["chunk_count"], 1)
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            listen_socket.close()

    def test_on_finds_tail_and_stores_no_text(self):   # US1 수용 1 · SC-005
        self.turn_on(INCLUDE_EXCERPT=True)
        text = long_text(25, tail=SECRET_S)
        with mock.patch("builtins.print") as fake_print:
            response = self.classify(self.write("a.txt", text))
        document = response.result.document
        self.assertEqual((response.result.code, response.result.label), ("S", "secure"))
        self.assertFalse(document["truncated"])
        self.assertIn("excerpt", document["deciding_chunk"])                 # 응답에는 있음
        self.assertEqual(response.result.processing.extracted_text_length, len(text))
        self.assertIn(text_chunk_judge.COMPONENT_NAME, response.result.processing.policy_components)

        # DB : 위치 · 확률은 있고 글은 없음
        stored = result_store_module._g_result_store.get_result(response.request_id)
        stored_document = stored["processing"]["document"]
        self.assertEqual(stored_document["deciding_chunk"]["start"], document["deciding_chunk"]["start"])
        self.assertEqual(len(stored_document["chunks"]), document["chunk_count"])
        dump = self.dump_db(self.db_path)
        for piece in ["가상부품", "시민공원", "excerpt"]:
            self.assertNotIn(piece, dump)
        # 로그에도 글이 없음
        for call in fake_print.call_args_list:
            for piece in ["가상부품", "시민공원"]:
                self.assertNotIn(piece, str(call))

    def test_excerpt_needs_both_settings(self):   # US3 수용 1
        path = self.write("a.txt", long_text(25, tail=SECRET_S))
        self.turn_on()
        self.assertNotIn("시민공원", self.classify(path).model_dump_json())
        self.turn_on(INCLUDE_EXCERPT=True)
        self.settings["SECURITY"]["INCLUDE_EXCERPT"] = False
        self.assertNotIn("excerpt", self.classify(path).result.document["deciding_chunk"])

    def test_short_document_same_as_off(self):   # SC-002 : SPLIT_SHORT_DOCS=false 일 때
        for number, text in enumerate([PLAIN_LINE * 40, "공문 안내 " * 20 + SECRET_S]):
            path = self.write(f"short{number}.txt", text[:1500])
            self.settings["DOC_CHUNK"] = {"ENABLED": False}
            off = self.classify(path).result
            self.turn_on(SPLIT_SHORT_DOCS=False)
            on = self.classify(path).result
            self.assertEqual((on.code, on.probs, on.confidence, on.rationale), (off.code, off.probs, off.confidence, off.rationale))
            self.assertEqual(on.document["chunk_count"], 1)

    def test_truncated_goes_to_review(self):   # US1 수용 4
        self.turn_on(MAX_CHUNKS=2, COMBINE_MIN_P=0.02)
        response = self.classify(self.write("a.txt", long_text(25, tail=SECRET_S)))
        self.assertEqual(response.result.code, "O")
        self.assertEqual((response.result.review_status, response.result.review_reason), ("needs_review", "doc_chunks_truncated"))

    def test_llm_error_is_model_error(self):
        self.turn_on()
        with mock.patch.object(app_module, "_g_classifier", RecordingClassifier(fail_at=1)):
            request = ClassifyRequest(source_type="document", path=self.write("a.txt", long_text(25)))
            response = app_module.classify(request)
        self.assertEqual((response.status, response.error.code), (Status.ERROR, "MODEL_ERROR"))
        self.assertIsNone(response.result)

    def test_pages_after_20_are_read(self):   # LIMITS.MAX_PAGES(20) 대신 DOC_CHUNK.MAX_PAGES
        blocks:list = []
        for page in range(1, 26):       # 파서는 쪽을 1부터 셈
            blocks.append({"type": "paragraph", "text": PLAIN_LINE * 5, "page": page})
        blocks.append({"type": "table", "text": SECRET_S, "page": 25})
        path = self.write("a.pdf", "")
        with mock.patch.object(app_module, "load_document", return_value=("", path, 10, 0)), \
             mock.patch.object(app_module, "parse_document", return_value=({"format": "structured", "blocks": blocks}, 0)):
            self.assertEqual(self.classify(path).result.code, "O")
            self.turn_on()
            result = self.classify(path).result
            self.assertEqual((result.code, result.processing.pages_processed), ("S", 25))
            self.assertEqual(result.document["deciding_chunk"]["page_to"], 25)
            # 요청이 쪽 수를 일부러 줄이면 그 값을 지키고, 못 본 쪽이 있다고 알림
            limited = self.classify(path, max_pages=10).result
            self.assertEqual((limited.code, limited.document["truncated_pages"]), ("O", True))
            self.assertEqual(limited.review_reason, "doc_chunks_truncated")

    def test_zip_child(self):
        self.turn_on(INCLUDE_EXCERPT=True)
        zip_path = os.path.join(self.work_dir, "a.zip")
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("long.txt", long_text(25, tail=SECRET_S))
        response = self.classify(zip_path)
        self.assertEqual(response.result.code, "S")
        child_document = response.result.children[0]["document"]
        self.assertGreater(child_document["chunk_count"], 1)
        self.assertNotIn("chunks", child_document)
        self.assertNotIn("document", response.model_dump(mode="json")["result"])   # 겉 파일은 문서가 아님
        self.assertIn(text_chunk_judge.COMPONENT_NAME, response.result.processing.policy_components)
        self.assertNotIn("시민공원", self.dump_db(self.db_path))

    def test_async_result_has_no_excerpt(self):   # 작업 DB(result_json)에도 글이 없어야 함
        self.turn_on(INCLUDE_EXCERPT=True)
        job = {"job_id": "j_1", "doc_id": "D-1", "source_type": "document", "options": ClassifyOptions().model_dump(),
               "path": self.write("a.txt", long_text(25, tail=SECRET_S)), "file_hash": ""}
        response = app_module._run_async_job(job)
        self.assertEqual(response.result.code, "S")
        self.assertNotIn("시민공원", json.dumps(response.model_dump(mode="json"), ensure_ascii=False))


class SchemaTest(unittest.TestCase):

    def test_document_field_only_when_set(self):
        values = {"label": "open", "code": "O", "confidence": 1.0, "probs": {}, "rationale": Rationale(primary_reason="")}
        self.assertNotIn("document", ClassifyResult(**values).model_dump())
        self.assertEqual(ClassifyResult(document={"chunk_count": 1}, **values).model_dump()["document"], {"chunk_count": 1})
        schema = app_module.app.openapi()["components"]["schemas"]
        self.assertIn("probs", schema["ClassifyResult"]["properties"])   # /docs 스키마가 뭉개지지 않음


if __name__ == "__main__":
    unittest.main()
