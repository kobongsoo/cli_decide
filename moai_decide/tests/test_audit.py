#----------------------------------------------------------------------
# MD-012 기록물 등록부 공개구분 점검 시험
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_audit -v
# - 출처 : cli_decide/specs/MD-012-registry-audit/spec.md · tasks.md (T003 · T005 · T008 · T010 · T012 · T015 · T018 · T020)
#----------------------------------------------------------------------
# 시험 묶음:
#   - ParseTest        : 열 별칭 · 인코딩 · 공개구분 정규화 · 호수 파싱 · 기대 등급 (T003)
#   - CompareTest      : compare_row 유형 · 우선순위 · 호수 참고 불가 (T008, spec US1 시나리오 1~4)
#   - RunAuditTest     : 행 실패 격리 · 중복 경로 한 번 판정 · 병렬 · 표본 20행(틀린 5행) (T010 · SC-001 모의)
#   - StoreReportTest  : audits · audit_items 저장 · 조회 · CSV/HTML 합계 (T005 · T015 · SC-004)
#   - ApiTest          : 서버 함수로 POST /audit/batch → 저장 · 리포트 · 재사용 · 등급 불변 (T012 · T018 · T020)
#   - SeoulRegistryTest: 서울 정보소통광장 등록부(저장소 밖, 없으면 건너뜀)를 읽기만
# - 판정은 가짜(글 안의 'PROBS c s o')로 해서 LLM · VLM 서버 없이 돈다.
#----------------------------------------------------------------------

import copy
import csv
import io
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.result_store import ResultStore
from src.server.audit_store import AuditStore
from src.server.audit_report import build_csv, build_html, REPORT_NOTE
from src.server.audit_api import AuditBatchRequest, AuditRowIn, source_type_of
from src.server.registry_audit import (
    DEFAULT_AUDIT_SETTINGS, load_audit_settings, decode_registry_bytes, find_columns, parse_items,
    normalize_disclosure, expected_grade, read_registry, rows_from_json, compare_row, run_audit,
    empty_judged, failed_judged, judged_from_result, pick_reusable, summarize_items, MISMATCH_TYPES,
    TYPE_MATCH, TYPE_UNDER_DISCLOSURE, TYPE_OVER_RESTRICTION, TYPE_ITEM_MISMATCH, TYPE_PARTIAL_NO_ITEM,
    TYPE_REGISTER_UNPARSED, TYPE_JUDGE_FAILED, ITEM_COMPARE_MATCH, ITEM_COMPARE_MISMATCH, ITEM_COMPARE_UNRELIABLE,
)
from src.policy.policy_version import PolicyRegistry
from tests.test_triage import ProbFakeClassifier, BASE_SETTINGS

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
SAMPLE_DIR = os.path.join(PROJECT_ROOT, "tests", "samples", "audit")
SAMPLE_CSV = os.path.join(SAMPLE_DIR, "registry_sample.csv")
SAMPLE_CSV_CP949 = os.path.join(SAMPLE_DIR, "registry_sample_cp949.csv")
SEOUL_REGISTRY_DIR = "/Volumes/데이터/dataset/등록부"   # 저장소 밖 실데이터 (공개 저장소에 올리지 않음)
TEST_POLICY_SHA = "a" * 64
OTHER_POLICY_SHA = "b" * 64

# 표본 20행의 '진짜 판정' (가짜 판정 함수가 돌려줄 값) : 파일 이름 → (등급, 확률, 추정 호수, 추정 확률)
SAMPLE_TRUTH:dict = {
    "a01.txt": ("O", 0.97, "", None), "a02.txt": ("O", 0.95, "", None), "a03.txt": ("O", 0.96, "", None),
    "a04.txt": ("S", 0.88, "7", 0.82), "a05.txt": ("S", 0.81, "7", 0.70), "a06.txt": ("C", 0.90, "3", 0.66),
    "a07.txt": ("S", 0.77, "6", 0.91), "a08.txt": ("O", 0.93, "", None), "a09.txt": ("S", 0.70, "5", 0.40),
    "a11.txt": ("S", 0.85, "5", 0.55), "a12.txt": ("O", 0.99, "", None), "a13.txt": ("C", 0.92, "1", 0.88),
    "a14.txt": ("O", 0.94, "", None), "a15.txt": ("S", 0.83, "8", 0.60),
    # 일부러 틀린 5행
    "a16.txt": ("C", 0.90, "2", 0.75), "a17.txt": ("S", 0.86, "7", 0.80), "a18.txt": ("O", 0.95, "", None),
    "a19.txt": ("S", 0.84, "7", 0.82), "a20.txt": ("C", 0.91, "2", 0.70),
}
SAMPLE_EXPECTED_COUNTS:dict = {
    TYPE_MATCH: 12, TYPE_UNDER_DISCLOSURE: 3, TYPE_OVER_RESTRICTION: 1, TYPE_ITEM_MISMATCH: 1,
    TYPE_PARTIAL_NO_ITEM: 1, TYPE_REGISTER_UNPARSED: 1, TYPE_JUDGE_FAILED: 1,
}
WRONG_ROW_NOS:list = [16, 17, 18, 19, 20]   # 일부러 틀린 행 번호


#------------------------------------------------------------------
# 시험용 점검 설정 (settings.yaml 이 없어도 같은 값)
#------------------------------------------------------------------
def make_audit_settings() -> dict:
    return load_audit_settings(settings={"AUDIT": copy.deepcopy(DEFAULT_AUDIT_SETTINGS), "LIMITS": {"MAX_BATCH_SIZE": 100}})


#------------------------------------------------------------------
# 가짜 판정 결과 만들기
#------------------------------------------------------------------
def make_judged(grade:str, prob:float=0.9, estimated_item:str="", estimated_prob=None, request_id:str="req-1") -> dict:
    judged = empty_judged()
    judged["ok"] = True
    judged["request_id"] = request_id
    judged["grade"] = grade
    judged["ai_code"] = grade
    judged["prob"] = prob
    judged["estimated_item"] = estimated_item
    judged["estimated_prob"] = estimated_prob
    judged["reason"] = "시험 근거"
    judged["elapsed_ms"] = 100
    return judged


#------------------------------------------------------------------
# 등록부 행 하나 만들기 (rows_from_json 사용)
#------------------------------------------------------------------
def make_row(disclosure:str, items="", path:str="/x/a.txt") -> dict:
    rows = rows_from_json(json_rows=[{"path": path, "disclosure": disclosure, "items": items}],
                          audit_settings=make_audit_settings())
    return rows[0]


#######################################################################################################
# T003 등록부 읽기 · 정규화 · 호수 · 기대 등급
#######################################################################################################
class ParseTest(unittest.TestCase):

    def test_parse_items_forms(self):
        cases = [
            ("", [], True), ("7", ["7"], True), ("5,7호", ["5", "7"], True), ("제7호", ["7"], True),
            ("5·7", ["5", "7"], True), ("제5호, 제7호", ["5", "7"], True), ("제9조 제1항 제5호", ["5"], True),
            ("7, 5, 7", ["5", "7"], True), ("9", [], False), ("가", [], False), ("5,가", ["5"], False),
        ]
        for text, expected_items, expected_ok in cases:
            items, ok = parse_items(text=text)
            self.assertEqual(items, expected_items, text)
            self.assertEqual(ok, expected_ok, text)

    def test_normalize_disclosure(self):
        disclosure_map = DEFAULT_AUDIT_SETTINGS["DISCLOSURE_MAP"]
        self.assertEqual(normalize_disclosure("공개 ", disclosure_map), ("public", ""))
        self.assertEqual(normalize_disclosure("부분 공개", disclosure_map), ("partial", ""))
        self.assertEqual(normalize_disclosure("비공개(7)", disclosure_map), ("private", "(7)"))
        self.assertEqual(normalize_disclosure("비공개 5호", disclosure_map), ("private", "5호"))
        self.assertEqual(normalize_disclosure("Closed", disclosure_map), ("private", ""))
        self.assertEqual(normalize_disclosure("열람제한", disclosure_map)[0], "")
        self.assertEqual(normalize_disclosure("", disclosure_map), ("", ""))

    def test_find_columns_aliases(self):
        header = ["﻿문서 경로", "공개 구분", "호수", "문서번호", "Title", "기타"]
        column_index = find_columns(header=header, column_aliases=DEFAULT_AUDIT_SETTINGS["COLUMNS"])
        self.assertEqual(column_index, {"path": 0, "disclosure": 1, "items": 2, "register_no": 3, "title": 4})

    def test_decode_utf8_bom_and_cp949(self):
        encodings = DEFAULT_AUDIT_SETTINGS["ENCODINGS"]
        with open(SAMPLE_CSV, "rb") as utf8_file:
            utf8_text, utf8_encoding = decode_registry_bytes(raw=utf8_file.read(), encodings=encodings)
        with open(SAMPLE_CSV_CP949, "rb") as cp949_file:
            cp949_text, cp949_encoding = decode_registry_bytes(raw=cp949_file.read(), encodings=encodings)
        self.assertEqual(utf8_encoding, "utf-8-sig")
        self.assertEqual(cp949_encoding, "cp949")
        self.assertEqual(utf8_text.replace("\r\n", "\n"), cp949_text.replace("\r\n", "\n"))
        bom_text, _ = decode_registry_bytes(raw="﻿경로,공개구분\n".encode("utf-8"), encodings=encodings)
        self.assertTrue(bom_text.startswith("경로"))
        with self.assertRaises(ValueError):
            decode_registry_bytes(raw=b"\xff\xfe\xfa", encodings=["utf-8"])

    def test_read_registry_sample(self):
        with open(SAMPLE_CSV, "r", encoding="utf-8-sig") as sample_file:
            csv_text = sample_file.read()
        rows, error_message = read_registry(csv_text=csv_text + "\n,,,,,\n", audit_settings=make_audit_settings(),
                                            base_dir="/base")
        self.assertEqual(error_message, "")
        self.assertEqual(len(rows), 20)   # 끝의 빈 줄은 건너뜀
        self.assertEqual(rows[0]["path"], "/base/docs/a01.txt")      # 상대 경로 → 기준 폴더
        self.assertEqual(rows[9]["path"], "/etc/hosts")              # 절대 경로 그대로
        self.assertEqual(rows[4]["register_items"], ["5", "7"])
        self.assertEqual(rows[5]["disclosure_norm"], "private")
        self.assertEqual(rows[5]["register_items"], ["3"])
        self.assertEqual(rows[7]["disclosure_norm"], "partial")
        self.assertTrue(rows[8]["register_error"])                  # '비공개(가)'
        self.assertEqual(rows[3]["register_no"], "시험과-004")

    def test_read_registry_missing_column(self):
        rows, error_message = read_registry(csv_text="경로,제목\n/a.txt,x\n", audit_settings=make_audit_settings())
        self.assertEqual(rows, [])
        self.assertIn("disclosure", error_message)

    def test_public_with_items_is_unparsed(self):
        row = make_row(disclosure="공개", items="7")
        self.assertIn("공개인데", row["register_error"])

    def test_expected_grade(self):
        audit_settings = make_audit_settings()
        self.assertEqual(expected_grade("public", [], audit_settings)[0]["label"], "O")
        self.assertEqual(expected_grade("private", ["7"], audit_settings)[0]["label"], "S")
        self.assertEqual(expected_grade("private", ["3", "7"], audit_settings)[0]["label"], "C")   # 가장 높은 등급
        self.assertEqual(expected_grade("partial", ["2"], audit_settings)[0]["label"], "C")
        private_blank, _ = expected_grade("private", [], audit_settings)
        self.assertEqual((private_blank["label"], private_blank["min_rank"], private_blank["max_rank"]), ("S 이상", 1, 2))
        self.assertEqual(expected_grade("partial", [], audit_settings), (None, ""))   # 따로 셈

        # 다른 안 : 부분공개 빈칸을 S 이상으로
        audit_settings["PARTIAL_WITHOUT_ITEM"] = "S"
        self.assertEqual(expected_grade("partial", [], audit_settings)[0]["label"], "S 이상")
        # 설정 오류
        audit_settings["ITEM_TO_GRADE"] = {"1": "C"}
        expected, error = expected_grade("private", ["7"], audit_settings)
        self.assertIsNone(expected)
        self.assertIn("7호", error)

    def test_max_rows_defaults_to_batch_size(self):
        self.assertEqual(load_audit_settings({"AUDIT": {"MAX_ROWS": 0}, "LIMITS": {"MAX_BATCH_SIZE": 77}})["MAX_ROWS"], 77)
        self.assertEqual(load_audit_settings({"AUDIT": {"MAX_ROWS": 30}})["MAX_ROWS"], 30)
        self.assertEqual(load_audit_settings({})["MAX_ROWS"], 100)

    def test_source_type_of(self):
        self.assertEqual(source_type_of("/a/b.hwpx"), "document")
        self.assertEqual(source_type_of("/a/b.PNG"), "image")
        self.assertEqual(source_type_of("https://x.com/v.mp4?x=1"), "video")


#######################################################################################################
# T008 비교 규칙 (spec US1 시나리오 1~4 · Edge Cases)
#######################################################################################################
class CompareTest(unittest.TestCase):

    def setUp(self):
        self.audit_settings = make_audit_settings()

    def _compare(self, row:dict, judged:dict) -> dict:
        return compare_row(row=row, judged=judged, audit_settings=self.audit_settings)

    # 시나리오 1 : 비공개 7호 ↔ S · 7호 → 일치
    def test_scenario1_match_with_item(self):
        item = self._compare(make_row("비공개", "7"), make_judged("S", 0.88, "7", 0.82))
        self.assertEqual(item["mismatch_type"], TYPE_MATCH)
        self.assertEqual(item["item_compare"], ITEM_COMPARE_MATCH)
        self.assertEqual(item["expected_grade"], "S")
        self.assertIn("참고용", item["reason"])

    # 시나리오 2 : 공개 ↔ C 0.9 → 과소 공개구분 의심 + 근거 · 확률
    def test_scenario2_under_disclosure(self):
        item = self._compare(make_row("공개"), make_judged("C", 0.9))
        self.assertEqual(item["mismatch_type"], TYPE_UNDER_DISCLOSURE)
        self.assertIn("기대 O", item["reason"])
        self.assertIn("판정 C(90%)", item["reason"])
        self.assertIn("시험 근거", item["reason"])
        self.assertEqual(item["judged_prob"], 0.9)

    # 시나리오 3 : 비공개 5호 ↔ S · 7호 82% → 호수 불일치
    def test_scenario3_item_mismatch(self):
        item = self._compare(make_row("비공개", "5"), make_judged("S", 0.84, "7", 0.82))
        self.assertEqual(item["mismatch_type"], TYPE_ITEM_MISMATCH)
        self.assertEqual(item["item_compare"], ITEM_COMPARE_MISMATCH)
        self.assertIn("5호 ↔ 7호 82%", item["reason"])

    # 시나리오 4 : 판정 불가 (경로 거부)
    def test_scenario4_judge_failed(self):
        item = self._compare(make_row("공개"), failed_judged("PATH_NOT_ALLOWED: 허용되지 않은 폴더"))
        self.assertEqual(item["mismatch_type"], TYPE_JUDGE_FAILED)
        self.assertIn("PATH_NOT_ALLOWED", item["reason"])

    def test_over_restriction(self):
        item = self._compare(make_row("비공개", "5"), make_judged("O", 0.95))
        self.assertEqual(item["mismatch_type"], TYPE_OVER_RESTRICTION)

    def test_registry_s_judged_c_is_under_disclosure(self):
        item = self._compare(make_row("비공개", "7"), make_judged("C", 0.8, "2", 0.9))
        self.assertEqual(item["mismatch_type"], TYPE_UNDER_DISCLOSURE)

    def test_multi_items_any_match(self):
        item = self._compare(make_row("비공개", "5,7호"), make_judged("S", 0.8, "7", 0.6))
        self.assertEqual(item["mismatch_type"], TYPE_MATCH)
        self.assertEqual(item["item_compare"], ITEM_COMPARE_MATCH)

    def test_low_item_prob_is_unreliable(self):
        item = self._compare(make_row("비공개", "5"), make_judged("S", 0.8, "7", 0.2))
        self.assertEqual(item["mismatch_type"], TYPE_MATCH)          # 등급 비교만
        self.assertEqual(item["item_compare"], ITEM_COMPARE_UNRELIABLE)
        item = self._compare(make_row("비공개", "5"), make_judged("S", 0.8, "", None))
        self.assertEqual(item["item_compare"], ITEM_COMPARE_UNRELIABLE)

    def test_private_without_item(self):
        self.assertEqual(self._compare(make_row("비공개"), make_judged("S"))["mismatch_type"], TYPE_MATCH)
        self.assertEqual(self._compare(make_row("비공개"), make_judged("C"))["mismatch_type"], TYPE_MATCH)
        self.assertEqual(self._compare(make_row("비공개"), make_judged("O"))["mismatch_type"], TYPE_OVER_RESTRICTION)

    def test_partial_without_item(self):
        item = self._compare(make_row("부분공개"), make_judged("O", 0.93))
        self.assertEqual(item["mismatch_type"], TYPE_PARTIAL_NO_ITEM)
        self.assertIn("판정 O(93%)", item["reason"])
        self.assertEqual(item["expected_grade"], "")
        # 부분공개 + 호수면 호수로 등급
        item = self._compare(make_row("부분공개", "6"), make_judged("O"))
        self.assertEqual(item["mismatch_type"], TYPE_OVER_RESTRICTION)

    def test_unparsed_before_judge_failed(self):
        item = self._compare(make_row("비공개(가)"), failed_judged("X"))
        self.assertEqual(item["mismatch_type"], TYPE_REGISTER_UNPARSED)

    def test_low_grade_prob_note(self):
        self.audit_settings["MIN_GRADE_PROB"] = 0.6
        item = self._compare(make_row("공개"), make_judged("O", 0.5))
        self.assertEqual(item["mismatch_type"], TYPE_MATCH)
        self.assertIn("판정 확률 낮음", item["reason"])

    def test_judged_from_response_and_stored_row(self):
        response_dict = {
            "status": "success", "request_id": "r1", "elapsed_ms": 1500,
            "result": {"code": "S", "confidence": 0.8, "probs": {"critical": 0.1, "secure": 0.8, "open": 0.1},
                       "final_grade": "C", "review_status": "reviewed",
                       "rationale": {"primary_reason": "근거", "estimated_item": "7",
                                     "estimated_items": [{"item": "7", "prob": 0.7}, {"item": "5", "prob": 0.2}]}},
        }
        judged = judged_from_result(result_dict=response_dict)
        self.assertEqual((judged["grade"], judged["ai_code"], judged["prob"]), ("C", "S", 0.1))   # 최종 등급 우선
        self.assertEqual((judged["estimated_item"], judged["estimated_prob"]), ("7", 0.7))
        self.assertEqual(judged["elapsed_ms"], 1500)

        stored_row = {"status": "success", "request_id": "r2", "code": "O", "confidence": 0.9,
                      "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9}, "final_grade": None,
                      "rationale": {"primary_reason": "x"}}
        judged = judged_from_result(result_dict=stored_row, reused=True)
        self.assertEqual((judged["grade"], judged["prob"], judged["reused"], judged["elapsed_ms"]), ("O", 0.9, True, 0))

        error_dict = {"status": "error", "request_id": "r3", "error": {"code": "LOAD_ERROR", "message": "못 읽음"}}
        judged = judged_from_result(result_dict=error_dict)
        self.assertFalse(judged["ok"])
        self.assertIn("LOAD_ERROR", judged["error"])

    def test_pick_reusable(self):
        stored = [{"status": "success", "policy_version": "p2", "request_id": "new"},
                  {"status": "success", "policy_version": "p1", "request_id": "old"}]
        self.assertEqual(pick_reusable(stored, "p1")["request_id"], "old")
        self.assertIsNone(pick_reusable(stored, "p3"))
        self.assertIsNone(pick_reusable(stored, ""))


#######################################################################################################
# T010 점검 실행 (가짜 판정) · 표본 20행
#######################################################################################################
class RunAuditTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_audit_run_"))
        self.audit_settings = make_audit_settings()
        self.judge_calls:list = []

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _make_file(self, name:str) -> str:
        path = os.path.join(self.work_dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as doc_file:
            doc_file.write("시험")
        return path

    def _path_check(self, path:str):
        if path.startswith(self.work_dir):
            return True, ""
        return False, "허용되지 않은 폴더"

    def _truth_judge(self, path:str) -> dict:
        self.judge_calls.append(path)
        grade, prob, estimated_item, estimated_prob = SAMPLE_TRUTH[os.path.basename(path)]
        return make_judged(grade, prob, estimated_item, estimated_prob, request_id=f"req-{os.path.basename(path)}")

    def _sample_rows(self, csv_path:str) -> list:
        with open(csv_path, "rb") as csv_file:
            csv_text, _ = decode_registry_bytes(raw=csv_file.read(), encodings=self.audit_settings["ENCODINGS"])
        rows, error_message = read_registry(csv_text=csv_text, audit_settings=self.audit_settings, base_dir=self.work_dir)
        self.assertEqual(error_message, "")
        for row in rows:
            if row["path"].startswith(self.work_dir):
                self._make_file(os.path.relpath(row["path"], self.work_dir))
        return rows

    # SC-001 모의 : 표본 20행 중 일부러 틀린 5행이 모두 불일치, 맞는 행 오탐 0 (UTF-8 · CP949 같은 결과)
    def test_sample_registry_20_rows(self):
        for csv_path in [SAMPLE_CSV, SAMPLE_CSV_CP949]:
            rows = self._sample_rows(csv_path=csv_path)
            items, summary = run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=self._truth_judge,
                                       path_check_fn=self._path_check, reuse_existing=False)
            for mismatch_type, expected_count in SAMPLE_EXPECTED_COUNTS.items():
                self.assertEqual(summary["counts"][mismatch_type], expected_count, f"{csv_path} {mismatch_type}")

            detected_wrong = 0
            for item in items:
                if item["row_no"] in WRONG_ROW_NOS and item["mismatch_type"] != TYPE_MATCH:
                    detected_wrong += 1
            self.assertEqual(detected_wrong, 5)
            self.assertEqual(items[9]["mismatch_type"], TYPE_JUDGE_FAILED)     # /etc/hosts
            self.assertEqual(summary["item_compare"]["mismatch"], 1)
            self.assertEqual(len(items), 20)

    # FR-007 : 한 행의 예외 · 파일 없음 · 경로 거부가 다른 행을 막지 않음
    def test_row_failure_isolated(self):
        good_path = self._make_file("good.txt")
        boom_path = self._make_file("boom.txt")

        def judge(path:str) -> dict:
            if path == boom_path:
                raise RuntimeError("모델 서버 끊김")
            return make_judged("O", request_id=path)

        rows = rows_from_json(json_rows=[
            {"path": boom_path, "disclosure": "공개"}, {"path": os.path.join(self.work_dir, "none.txt"), "disclosure": "공개"},
            {"path": "/etc/hosts", "disclosure": "공개"}, {"path": "", "disclosure": "공개"},
            {"path": good_path, "disclosure": "공개"},
        ], audit_settings=self.audit_settings)
        items, summary = run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=judge,
                                   path_check_fn=self._path_check, reuse_existing=False)
        self.assertEqual([item["mismatch_type"] for item in items],
                         [TYPE_JUDGE_FAILED, TYPE_JUDGE_FAILED, TYPE_JUDGE_FAILED, TYPE_JUDGE_FAILED, TYPE_MATCH])
        self.assertIn("모델 서버 끊김", items[0]["reason"])
        self.assertIn("FILE_NOT_FOUND", items[1]["reason"])
        self.assertIn("PATH_NOT_ALLOWED", items[2]["reason"])
        self.assertIn("PATH_EMPTY", items[3]["reason"])

    # 같은 파일이 두 번 나오면 판정은 한 번, 두 행 모두 비교
    def test_duplicate_path_judged_once(self):
        path = self._make_file("a16.txt")
        rows = rows_from_json(json_rows=[{"path": path, "disclosure": "공개"}, {"path": path, "disclosure": "비공개", "items": "2"}],
                              audit_settings=self.audit_settings)
        items, summary = run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=self._truth_judge,
                                   path_check_fn=self._path_check, reuse_existing=False)
        self.assertEqual(len(self.judge_calls), 1)
        self.assertEqual(summary["duplicates"], 1)
        self.assertEqual(summary["judged_new"], 1)
        self.assertEqual([item["mismatch_type"] for item in items], [TYPE_UNDER_DISCLOSURE, TYPE_MATCH])

    # 병렬이어도 결과 · 순서가 같음
    def test_parallel_same_result(self):
        rows = self._sample_rows(csv_path=SAMPLE_CSV)
        serial_items, _ = run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=self._truth_judge,
                                    path_check_fn=self._path_check, reuse_existing=False, parallel=1)
        parallel_items, _ = run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=self._truth_judge,
                                      path_check_fn=self._path_check, reuse_existing=False, parallel=4)
        self.assertEqual(serial_items, parallel_items)

    # 재사용 함수가 결과를 주면 판정 함수를 부르지 않음
    def test_reuse_skips_judge(self):
        path = self._make_file("a01.txt")
        rows = rows_from_json(json_rows=[{"path": path, "disclosure": "공개"}], audit_settings=self.audit_settings)

        def reuse(reuse_path:str):
            judged = make_judged("O", request_id="old")
            judged["reused"] = True
            return judged

        items, summary = run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=self._truth_judge,
                                   path_check_fn=self._path_check, reuse_fn=reuse, reuse_existing=True)
        self.assertEqual(self.judge_calls, [])
        self.assertTrue(items[0]["reused"])
        self.assertEqual(summary["reused"], 1)
        # reuse_existing=False 면 재사용 함수가 있어도 새 판정
        run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=self._truth_judge,
                  path_check_fn=self._path_check, reuse_fn=reuse, reuse_existing=False)
        self.assertEqual(len(self.judge_calls), 1)


#######################################################################################################
# T005 · T015 저장소 · 리포트 (SC-004)
#######################################################################################################
class StoreReportTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_audit_store_"))
        self.db_path = os.path.join(self.work_dir, "audit.db")

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _sample_items(self) -> list:
        audit_settings = make_audit_settings()
        rows = rows_from_json(json_rows=[
            {"path": "/x/1.txt", "disclosure": "공개", "title": "<script>alert(1)</script>"},
            {"path": "/x/2.txt", "disclosure": "비공개", "items": ["5", "7"]},
            {"path": "/x/3.txt", "disclosure": "부분공개"},
            {"path": "/x/4.txt", "disclosure": "비공개", "items": "5"},
        ], audit_settings=audit_settings)
        judged_list = [make_judged("C", 0.9), make_judged("S", 0.8, "7", 0.6), make_judged("O"), make_judged("S", 0.8, "7", 0.9)]
        items:list = []
        for row, judged in zip(rows, judged_list):
            items.append(compare_row(row=row, judged=judged, audit_settings=audit_settings))
        return items

    def _save(self, items:list) -> dict:
        summary = summarize_items(items=items)
        audit = {"audit_id": "audit-test", "registry_name": "표본", "total": len(items), "policy_version": TEST_POLICY_SHA,
                 "counts": summary["counts"], "summary": summary, "options": {"reuse_existing": True}, "elapsed_ms": 12}
        store = AuditStore(db_path=self.db_path)
        self.assertTrue(store.save_audit(audit=audit, items=items))
        return store.get_audit(audit_id="audit-test")

    def test_save_and_get(self):
        items = self._sample_items()
        audit = self._save(items=items)
        self.assertEqual(audit["total"], 4)
        self.assertEqual(audit["counts"][TYPE_UNDER_DISCLOSURE], 1)
        self.assertEqual(audit["items"][1]["register_items"], ["5", "7"])
        self.assertIsInstance(audit["items"][0]["reused"], bool)
        self.assertEqual([item["mismatch_type"] for item in audit["items"]], [item["mismatch_type"] for item in items])
        self.assertIsNone(AuditStore(db_path=self.db_path).get_audit(audit_id="audit-none"))
        self.assertEqual(AuditStore(db_path=self.db_path).get_audit(audit_id="audit-test", item_limit=2)["items"].__len__(), 2)

    # 기존 결과 DB(classify_results 만 있음)에 열어도 점검 테이블이 생기고 기존 행은 그대로
    def test_existing_db_migration(self):
        ResultStore(db_path=self.db_path)
        conn = sqlite3.connect(self.db_path)
        before_count = conn.execute("SELECT COUNT(*) FROM classify_results").fetchone()[0]
        conn.close()
        AuditStore(db_path=self.db_path)
        conn = sqlite3.connect(self.db_path)
        table_names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]   # 테이블 이름만 뽑음
        after_count = conn.execute("SELECT COUNT(*) FROM classify_results").fetchone()[0]
        conn.close()
        self.assertIn("audits", table_names)
        self.assertIn("audit_items", table_names)
        self.assertEqual(before_count, after_count)

    # SC-004 : CSV 행 수 = 등록부 행 수, HTML 유형별 합계 = CSV 유형별 합계, 참고용 안내 (FR-009)
    def test_report_totals_match(self):
        audit = self._save(items=self._sample_items())
        csv_text = build_csv(audit=audit)
        csv_rows = list(csv.DictReader(io.StringIO(csv_text)))
        self.assertEqual(len(csv_rows), audit["total"])

        csv_counts:dict = {}
        for csv_row in csv_rows:
            csv_counts[csv_row["불일치유형코드"]] = csv_counts.get(csv_row["불일치유형코드"], 0) + 1

        html_text = build_html(audit=audit)
        for mismatch_type in MISMATCH_TYPES:
            marker = f"data-type=\"{mismatch_type}\">{csv_counts.get(mismatch_type, 0)}</td>"
            self.assertIn(marker, html_text, mismatch_type)
        self.assertIn(f"id=\"type-total\">{len(csv_rows)}</td>", html_text)
        self.assertIn("참고용", html_text)
        self.assertIn(REPORT_NOTE, html_text)
        # 과소 공개구분 의심이 일치보다 먼저
        self.assertLess(html_text.index("<h2>과소 공개구분 의심"), html_text.index("<h2>일치"))
        # 제목은 이스케이프
        self.assertNotIn("<script>alert", html_text)
        self.assertIn("&lt;script&gt;", html_text)


#######################################################################################################
# 서버 함수로 점검 (임시 DB · 설정 사본 · 가짜 LLM) — T012 · T013 · T017 · T018 · T020
#######################################################################################################
class ApiTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_audit_api_"))

        # 임시 결과 DB
        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "audit_api.db")
        result_store_module._g_result_store = ResultStore(db_path=self.db_path)

        # 설정 사본
        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(BASE_SETTINGS)
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["AUDIT"] = copy.deepcopy(DEFAULT_AUDIT_SETTINGS)
        app_module._load_settings = lambda: self.settings

        # 가짜 LLM 분류기
        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = ProbFakeClassifier()

        # 정책 묶음 지문
        self.saved_registry = app_module._g_policy_registry
        self._set_policy(sha=TEST_POLICY_SHA)

        # 라우트 함수 찾기 (httpx 가 없어 TestClient 대신 직접 부름)
        self.endpoints:dict = {}
        for route in app_module.app.routes:
            if getattr(route, "path", "").startswith("/audit"):
                self.endpoints[route.path] = route.endpoint
        self.file_index = 0

    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_policy_registry = self.saved_registry
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _set_policy(self, sha:str):
        test_registry = PolicyRegistry()
        test_registry._register(name="cso_policy", kind="file", source="test", sha256=sha)
        app_module._g_policy_registry = test_registry

    def _make_doc(self, probs:tuple) -> str:
        self.file_index += 1
        path = os.path.join(self.work_dir, "docs", f"doc{self.file_index}.txt")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(f"시험 문서 본문입니다. 충분히 긴 글을 넣습니다 {self.file_index}\nPROBS {probs[0]} {probs[1]} {probs[2]}\n")
        return path

    def _post(self, **body) -> dict:
        return self.endpoints["/audit/batch"](AuditBatchRequest(**body))

    def _snapshot(self) -> list:
        conn = sqlite3.connect(self.db_path)
        rows = conn.execute("SELECT request_id, label, code, final_grade, review_status, manual_override "
                            "FROM classify_results ORDER BY id").fetchall()
        conn.close()
        return rows

    # US1 : rows 로 점검 → 유형 · 저장 · 조회, 새 판정 결과는 batch_id='audit-…'
    def test_batch_rows_and_get(self):
        o_path = self._make_doc((0.01, 0.02, 0.97))
        c_path = self._make_doc((0.9, 0.05, 0.05))
        s_path = self._make_doc((0.05, 0.9, 0.05))
        response = self._post(rows=[
            AuditRowIn(path=o_path, disclosure="공개"), AuditRowIn(path=c_path, disclosure="공개", title="보안"),
            AuditRowIn(path=s_path, disclosure="비공개"), AuditRowIn(path="/etc/hosts", disclosure="공개"),
            AuditRowIn(path=o_path, disclosure="비공개", items="7"),
        ], registry_name="api", reuse_existing=False)
        types = [item["mismatch_type"] for item in response["items"]]
        self.assertEqual(types, [TYPE_MATCH, TYPE_UNDER_DISCLOSURE, TYPE_MATCH, TYPE_JUDGE_FAILED, TYPE_OVER_RESTRICTION])
        self.assertEqual(response["items"][1]["mismatch_label"], "과소 공개구분 의심")
        self.assertTrue(response["saved"])
        self.assertTrue(response["audit_id"].startswith("audit-"))
        self.assertEqual(response["summary"]["judged_new"], 3)   # o_path 중복은 한 번만

        conn = sqlite3.connect(self.db_path)
        batch_ids = [row[0] for row in conn.execute("SELECT DISTINCT batch_id FROM classify_results")]   # batch_id 만
        conn.close()
        self.assertEqual(batch_ids, [response["audit_id"]])

        fetched = self.endpoints["/audit/{audit_id}"](audit_id=response["audit_id"], limit=None)
        self.assertEqual([item["mismatch_type"] for item in fetched["items"]], types)
        with self.assertRaises(HTTPException) as caught:
            self.endpoints["/audit/{audit_id}"](audit_id="audit-none", limit=None)
        self.assertEqual(caught.exception.status_code, 404)

    # registry_path (CSV, CP949) + 상대 경로 = CSV 폴더 기준, 리포트 CSV · HTML
    def test_registry_path_and_reports(self):
        o_path = self._make_doc((0.01, 0.02, 0.97))
        c_path = self._make_doc((0.9, 0.05, 0.05))
        csv_path = os.path.join(self.work_dir, "등록부.csv")
        csv_text = ("문서경로,공개구분,비공개호수,등록번호,제목\n"
                    f"docs/{os.path.basename(o_path)},공개,,A-1,하나\n"
                    f"docs/{os.path.basename(c_path)},공개,,A-2,둘\n"
                    "docs/없음.txt,비공개,5,A-3,셋\n")
        with open(csv_path, "wb") as csv_file:
            csv_file.write(csv_text.encode("cp949"))
        response = self._post(registry_path=csv_path, reuse_existing=False)
        self.assertEqual(response["registry_name"], "등록부.csv")
        self.assertEqual(response["counts"][TYPE_UNDER_DISCLOSURE], 1)
        self.assertEqual(response["counts"][TYPE_JUDGE_FAILED], 1)

        csv_response = self.endpoints["/audit/{audit_id}/report"](audit_id=response["audit_id"], format="csv")
        self.assertTrue(csv_response.body.startswith("﻿".encode("utf-8")))   # 엑셀용 BOM
        report_rows = list(csv.DictReader(io.StringIO(csv_response.body.decode("utf-8-sig"))))
        self.assertEqual(len(report_rows), 3)
        html_response = self.endpoints["/audit/{audit_id}/report"](audit_id=response["audit_id"], format="html")
        self.assertIn("과소 공개구분 의심", html_response.body.decode("utf-8"))
        with self.assertRaises(HTTPException) as caught:
            self.endpoints["/audit/{audit_id}/report"](audit_id=response["audit_id"], format="pdf")
        self.assertEqual(caught.exception.status_code, 400)

    # 400 · 503 경로
    def test_errors(self):
        doc_path = self._make_doc((0.01, 0.02, 0.97))
        cases = [
            dict(),                                                                    # 입력 없음
            dict(csv_text="경로,공개구분\n", rows=[AuditRowIn(path=doc_path, disclosure="공개")]),   # 둘
            dict(csv_text="경로,제목\na,b\n"),                                          # 필수 열 없음
            dict(registry_path="/etc/hosts.csv"),                                      # 허용 폴더 밖
            dict(csv_text="경로,공개구분\n"),                                            # 데이터 행 없음
        ]
        for body in cases:
            with self.assertRaises(HTTPException) as caught:
                self._post(**body)
            self.assertEqual(caught.exception.status_code, 400, body)

        # 행 수 상한 (MAX_ROWS) — 넘으면 나눠 올리라는 안내
        self.settings["AUDIT"]["MAX_ROWS"] = 2
        rows = [AuditRowIn(path=doc_path, disclosure="공개")] * 3
        with self.assertRaises(HTTPException) as caught:
            self._post(rows=rows)
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("나눠", caught.exception.detail)

        # 꺼짐 → 503
        self.settings["AUDIT"]["ENABLED"] = False
        with self.assertRaises(HTTPException) as caught:
            self._post(rows=[AuditRowIn(path=doc_path, disclosure="공개")])
        self.assertEqual(caught.exception.status_code, 503)

    # SC-002 : 점검 전후 기존 결과의 등급 · 검토 상태 · 사람 확정 변화 0 (새 행만 늘어남)
    def test_existing_results_unchanged(self):
        paths:list = []
        for probs in [(0.01, 0.02, 0.97), (0.9, 0.05, 0.05), (0.45, 0.45, 0.10)]:
            path = self._make_doc(probs)
            paths.append(path)
            app_module._classify_and_save(request=app_module.ClassifyRequest(source_type="document", path=path))
        before = self._snapshot()

        rows:list = []
        for path in paths:
            rows.append(AuditRowIn(path=path, disclosure="공개"))
        self._post(rows=rows, reuse_existing=False)
        after = self._snapshot()

        self.assertEqual(after[:len(before)], before)
        self.assertEqual(len(after), len(before) + len(paths))

    # US3 : 두 번째 점검은 전부 재사용 · 같은 결과, 정책 지문이 바뀌면 새 판정 (T018)
    def test_reuse_and_policy_change(self):
        rows:list = []
        for probs in [(0.01, 0.02, 0.97), (0.9, 0.05, 0.05), (0.05, 0.9, 0.05)]:
            rows.append(AuditRowIn(path=self._make_doc(probs), disclosure="공개"))
        first = self._post(rows=rows, reuse_existing=True)
        self.assertEqual(first["reused"], 0)
        second = self._post(rows=rows)   # 기본값 AUDIT.REUSE_EXISTING=true
        self.assertEqual(second["reused"], len(rows))
        self.assertEqual(second["summary"]["judged_new"], 0)
        self.assertEqual([item["mismatch_type"] for item in second["items"]], [item["mismatch_type"] for item in first["items"]])
        self.assertEqual([item["request_id"] for item in second["items"]], [item["request_id"] for item in first["items"]])

        self._set_policy(sha=OTHER_POLICY_SHA)
        third = self._post(rows=rows)
        self.assertEqual(third["reused"], 0)
        self.assertEqual(third["summary"]["judged_new"], len(rows))

    # SC-003 (T020) : 재사용 100행 점검이 5초 이내
    def test_reuse_100_rows_under_5_seconds(self):
        rows:list = []
        for index in range(100):
            rows.append(AuditRowIn(path=self._make_doc((0.01, 0.02, 0.97)), disclosure="공개"))
        self._post(rows=rows, include_items=False)
        start_time = time.time()
        second = self._post(rows=rows, include_items=False)
        elapsed_sec = time.time() - start_time
        print(f"*재사용 100행 점검 {elapsed_sec:.2f}초")
        self.assertEqual(second["reused"], 100)
        self.assertEqual(second["items"], [])
        self.assertLess(elapsed_sec, 5.0)


#######################################################################################################
# 서울 정보소통광장 등록부 (저장소 밖 실데이터 — 없으면 건너뜀, 판정은 하지 않고 읽기만)
#######################################################################################################
@unittest.skipUnless(os.path.isfile(os.path.join(SEOUL_REGISTRY_DIR, "등록부.csv")), "서울 등록부 실데이터 없음")
class SeoulRegistryTest(unittest.TestCase):

    def test_read_seoul_registry(self):
        audit_settings = make_audit_settings()
        with open(os.path.join(SEOUL_REGISTRY_DIR, "등록부.csv"), "rb") as csv_file:
            csv_text, encoding = decode_registry_bytes(raw=csv_file.read(), encodings=audit_settings["ENCODINGS"])
        rows, error_message = read_registry(csv_text=csv_text, audit_settings=audit_settings, base_dir=SEOUL_REGISTRY_DIR)
        self.assertEqual(error_message, "")
        self.assertEqual(len(rows), 99)
        public_count = 0
        partial_count = 0
        for row in rows:
            self.assertTrue(os.path.isfile(row["path"]), row["path"])
            self.assertEqual(row["register_error"], "")
            if row["disclosure_norm"] == "public":
                public_count += 1
            if row["disclosure_norm"] == "partial":
                partial_count += 1
        self.assertEqual((public_count, partial_count), (49, 50))


if __name__ == "__main__":
    unittest.main()
