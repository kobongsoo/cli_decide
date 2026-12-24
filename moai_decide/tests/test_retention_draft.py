#----------------------------------------------------------------------
# MD-032 기록관리기준표 → 보존기간 규칙 초안 시험 (문서 파서는 가짜, 표 내용은 합성)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_retention_draft
#----------------------------------------------------------------------

import csv
import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.policy import retention_draft as draft                                                # noqa: E402
from src.policy.criteria_draft.writer import ReviewError                                       # noqa: E402
from src.policy.retention_rules import DEFAULT_ALLOWED_PERIODS, DEFAULT_DISPOSITIONS, load_retention_rules, resolve_retention   # noqa: E402
from tools import retention_draft as tool                                                      # noqa: E402

HEADER = ["처리과명", "단위과제코드", "단위과제", "단위과제 설명", "보존기간", "보존기간책정사유", "처리"]


def table(rows:list, page:int=1) -> dict:
    return {"type": "table", "rows": rows, "text": "", "page": page}


def document(*blocks) -> dict:
    return {"format": "xlsx", "blocks": list(blocks)}


def read(*blocks):
    rows, stats = draft.read_rows(doc=document(*blocks), allowed_periods=DEFAULT_ALLOWED_PERIODS, dispositions=DEFAULT_DISPOSITIONS)
    draft.mark_status(rows=rows)
    return rows, stats


#######################################################################################################
# 표 읽기
#######################################################################################################
class ReadRowsTest(unittest.TestCase):

    def test_code_and_disposition_make_ok_rows(self):
        rows, stats = read(table([HEADER, ["총무과", "0012", "사무분장", "설명", "5 년", "사유", "폐기"]]))
        self.assertEqual((rows[0].code, rows[0].name, rows[0].period, rows[0].disposition), ("0012", "사무분장", "5년", "폐기"))
        self.assertEqual(rows[0].status, ["ok"])
        self.assertEqual(stats["tables"], 1)

    def test_without_code_and_disposition_nothing_is_invented(self):
        rows, _ = read(table([["단위과제", "보존기간"], ["사무분장", "5년"]]))
        self.assertEqual(rows[0].status, ["need_key", "need_disposition"])
        self.assertEqual((rows[0].code, rows[0].disposition), ("", ""))
        self.assertEqual(draft.draft_rules(rows=rows), {"BY_CODE": {}, "BY_DC_ID": {}, "BY_FOLDER": []})

    def test_period_forms(self):
        cases = {"10년": "10년", "10 년": "10년", "준 영구": "준영구", "영구": "영구", "10년(비치)": "10년",
                 "2년": "", "": "", "5년 10년": "", "10년 이상": "", "별도 규정": ""}
        for text, expected in cases.items():
            period, note = draft.read_period(text=text, allowed_periods=DEFAULT_ALLOWED_PERIODS)
            self.assertEqual(period, expected, text)
            if not expected or "(" in text:
                self.assertTrue(note, text)                       # 못 읽었거나 덧붙인 글이 있으면 반드시 알림

    def test_two_line_header(self):
        rows, _ = read(table([["조직분류", "기능분류", "", "기록관리 항목"], ["처리과명", "소기능", "단위과제", "보존기간"], ["총무과", "서무", "문서수발", "3년"]]))
        self.assertEqual([(row.name, row.period, row.dept) for row in rows], [("문서수발", "3년", "총무과")])

    def test_header_split_over_two_lines(self):
        rows, _ = read(table([["단위과제", "기록관리", ""], ["", "보존기간", "비치기간"], ["문서수발", "3년", "10년"]]))
        self.assertEqual([(row.name, row.period) for row in rows], [("문서수발", "3년")])

    def test_reason_and_keeping_columns_are_not_period(self):
        self.assertIsNone(draft.header_roles(["단위과제", "보존기간책정사유", "비치기간"]))
        self.assertIsNone(draft.header_roles(["단위과제 설명", "보존기간"]))

    def test_repeated_header_continued_table_and_other_table(self):
        rows, stats = read(table([["단위과제", "보존기간"], ["가", "1년"], ["단위과제", "보존기간"], ["나", "3년"]]),
                           table([["다", "5년"], ["라", "10년"]], page=2),
                           table([["이름", "전화"], ["홍길동", "내선"]], page=3))
        self.assertEqual([row.name for row in rows], ["가", "나", "다", "라"])
        self.assertEqual((stats["tables"], stats["skipped_tables"]), (2, 1))
        self.assertEqual(rows[2].page, 2)

    def test_upper_rows_are_skipped_and_merged_name_is_inherited(self):
        rows, stats = read(table([["중기능", "단위과제", "보존기간"], ["서무", "", ""], ["", "가", "5년"], ["", "", "10년"], ["", "나", ""]]))
        self.assertEqual(stats["skipped_rows"], 1)
        self.assertEqual(stats["inherited"], 1)
        self.assertEqual([(row.name, row.status[0]) for row in rows], [("가", "conflict"), ("가", "conflict"), ("나", "bad_period")])
        self.assertEqual(rows[2].period, "")                      # 빈 기간은 위 줄에서 이어받지 않음

    def test_conflict_is_not_chosen(self):
        rows, _ = read(table([HEADER, ["가과", "A1", "법무", "", "5년", "", "폐기"], ["나과", "A1", "법무", "", "30년", "", "이관"],
                              ["다과", "A2", "총무", "", "5년", "", "폐기"], ["라과", "A2", "총무", "", "5년", "", "폐기"]]))
        self.assertEqual([row.status[0] for row in rows], ["conflict", "conflict", "ok", "ok"])
        self.assertEqual(list(draft.draft_rules(rows=rows)["BY_CODE"]), ["A2"])

    def test_text_lines_with_period_are_left_for_people(self):
        rows, stats = read(table([["단위과제", "보존기간"], ["가", "1년"]]), {"type": "paragraph", "text": "나 업무 10년\n보통 문장", "page": 2})
        self.assertEqual(stats["unread"], 1)
        self.assertEqual((rows[1].status, rows[1].period), (["unread"], ""))

    def test_disposition_rule_fills_only_blank(self):
        rows, _ = read(table([HEADER, ["", "A", "가", "", "5년", "", "재검토"], ["", "B", "나", "", "30년", "", ""],
                              ["", "C", "다", "", "10년", "", "보류"], ["", "D", "라", "", "2년", "", ""]]))
        self.assertIn("보류", rows[2].note)
        self.assertEqual(draft.apply_disposition_rule(rows=rows, rule="archive30"), 2)
        self.assertEqual([row.disposition for row in rows], ["재검토", "이관", "폐기", ""])
        self.assertIn("원칙", rows[1].note)
        self.assertNotIn("원칙", rows[0].note)


#######################################################################################################
# 명령줄 : 초안 → 검토표 → 승인
#######################################################################################################
class ToolTest(unittest.TestCase):

    def setUp(self):
        self.folder = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.source = os.path.join(self.folder, "기준표.xlsx")
        with open(self.source, "w", encoding="utf-8") as source_file:
            source_file.write("가짜 문서")
        self.settings = {"SECURITY": {"ALLOWED_LOCAL_DIRS": [self.folder]},
                         "RETENTION_DRAFT": {"OUT_DIR": os.path.join(self.folder, "out"), "WORK_DIR": os.path.join(self.folder, "work")}}

    def run_tool(self, *arguments, doc=None):
        output = io.StringIO()
        with mock.patch.object(tool, "load_settings", return_value=self.settings), \
             mock.patch.object(tool, "read_document", return_value=doc or {}), redirect_stdout(output):
            exit_code = tool.main(list(arguments))
        return exit_code, output.getvalue()

    def make(self, rows:list, *extra):
        return self.run_tool("--agency", "kma", "--source", self.source, *extra, doc=document(table(rows)))

    def review_path(self, name:str="kma") -> str:
        return os.path.join(self.folder, "work", f"{name}_retention_review.csv")

    def edit(self, changes:dict, name:str="kma"):
        with open(self.review_path(name), encoding="utf-8-sig", newline="") as review_file:
            rows = list(csv.DictReader(review_file))
        for index, values in changes.items():
            rows[index].update(values)
        with open(self.review_path(name), "w", encoding="utf-8-sig", newline="") as review_file:
            table_writer = csv.DictWriter(review_file, fieldnames=draft.REVIEW_COLUMNS)
            table_writer.writeheader()
            table_writer.writerows(rows)

    def load_approved(self, name:str="kma"):
        return load_retention_rules(path=os.path.join(self.folder, "out", f"{name}.yaml"))

    CODED = [HEADER, ["총무과", "0012", "=사무분장", "", "5년", "", "폐기"], ["총무과", "0013", "인사발령", "", "영구", "", "이관"]]
    PLAIN = [["단위과제", "보존기간"], ["사무분장", "5년"], ["인사발령", "영구"], ["특이", "2년"]]

    def test_coded_table_goes_straight_to_rules(self):
        self.assertEqual(self.make(self.CODED)[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "out", "kma.yaml")))        # 승인 전에는 승인본이 없음
        self.assertEqual(self.run_tool("--approve", "kma")[0], 0)
        rules, warnings, error = self.load_approved()
        self.assertEqual((error, warnings, rules.rule_counts()["code"]), ("", [], 2))
        self.assertEqual(rules.by_code["0012"], {"period": "5년", "disposition": "폐기", "name": "=사무분장"})
        self.assertEqual(resolve_retention(table=rules, business_code="0013")[0]["period"], "영구")

    def test_plain_table_needs_people_then_folder_rule(self):
        self.make(self.PLAIN, "--disposition-rule", "archive30")
        exit_code, output = self.run_tool("--approve", "kma")
        self.assertEqual(exit_code, 2)
        self.assertIn("규칙으로 만들 줄이 없습니다", output)
        self.edit({0: {"folder": "/총무/사무분장"}})
        exit_code, output = self.run_tool("--approve", "kma")
        self.assertEqual(exit_code, 0, output)
        self.assertIn("키가 없어 뺀 줄 2", output)
        self.assertNotIn("[주의]", output)
        rules, _, _ = self.load_approved()
        self.assertEqual(rules.by_folder[0]["prefix"], "/총무/사무분장/")
        with open(os.path.join(self.folder, "out", "kma.yaml"), encoding="utf-8") as approved_file:
            text = approved_file.read()
        self.assertIn("archive30", text)
        self.assertIn("text_sha256", text)

    def test_approve_stops_on_wrong_values(self):
        for values, message in (({"folder": "/가"}, "처리"), ({"folder": "/", "disposition": "폐기"}, "전체"),
                                ({"folder": "/가", "disposition": "폐기", "period": "2년"}, "보존기간"), ({"action": "지움"}, "action"),
                                ({"draft_sha12": "0" * 12}, "이 초안의 것이 아닙니다")):
            with self.subTest(values=values):
                shutil.rmtree(os.path.join(self.folder, "work"), ignore_errors=True)
                shutil.rmtree(os.path.join(self.folder, "out"), ignore_errors=True)
                self.make(self.PLAIN)
                self.edit({0: values})
                exit_code, output = self.run_tool("--approve", "kma")
                self.assertEqual(exit_code, 2)
                self.assertIn(message, output)
                self.assertFalse(os.path.exists(os.path.join(self.folder, "out", "kma.yaml")))

    def test_same_key_with_different_values_stops(self):
        self.make(self.PLAIN, "--disposition-rule", "archive30")
        self.edit({0: {"folder": "/가"}, 1: {"folder": "/가/"}})
        exit_code, output = self.run_tool("--approve", "kma")
        self.assertEqual(exit_code, 2)
        self.assertIn("값이 다름", output)
        self.edit({1: {"action": "drop"}})
        self.assertEqual(self.run_tool("--approve", "kma")[0], 0)

    def test_code_mangled_by_excel_is_reported(self):
        self.make(self.CODED)
        self.edit({0: {"business_code": "12"}})
        exit_code, output = self.run_tool("--approve", "kma")
        self.assertEqual(exit_code, 0)
        self.assertIn("원문과 달라진 줄 1: 2", output)

    def test_never_overwrites(self):
        self.make(self.CODED)
        self.make(self.CODED)
        self.assertTrue(os.path.exists(self.review_path("kma-2")))
        self.assertEqual(self.run_tool("--approve", "kma")[0], 0)
        exit_code, output = self.run_tool("--approve", "kma-2")
        self.assertEqual(exit_code, 2)
        self.assertIn("이미 있습니다", output)
        self.assertEqual(self.run_tool("--approve", "kma-2", "--as", "kma_2025")[0], 0)

    def test_input_is_refused(self):
        self.assertEqual(self.run_tool("--agency", "../x", "--source", self.source)[0], 2)
        self.assertEqual(self.run_tool("--agency", "kma", "--source", "/없음.xlsx")[0], 2)
        self.assertEqual(self.run_tool("--approve", "../../x")[0], 2)
        self.assertEqual(self.run_tool("--diff", "kma")[0], 2)
        self.assertEqual(self.make([["이름", "전화"], ["가", "나"]])[0], 2)
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as outside_file:
            self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [os.path.join(self.folder, "out"), os.path.join(self.folder, "work")]
            self.assertEqual(self.run_tool("--agency", "kma", "--source", outside_file.name)[0], 2)

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.make(self.CODED, "--dry-run")[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.folder, "out")))

    def test_diff_command(self):
        self.make(self.PLAIN)
        self.make([["단위과제", "보존기간"], ["사무분장", "3년"], ["인사발령", "영구"], ["새 업무", "1년"]])
        exit_code, output = self.run_tool("--diff", "kma", "--with", "kma-2")
        self.assertEqual(exit_code, 0)
        self.assertIn("짧아짐 1", output)
        self.assertIn("[짧아짐] 사무분장 : 5년 → 3년", output)
        self.assertTrue(os.path.exists(os.path.join(self.folder, "work", "kma-2_retention_diff.csv")))

    def test_diff_with_approved_yaml(self):
        self.make(self.CODED)
        self.run_tool("--approve", "kma")
        self.make([HEADER, ["총무과", "0012", "사무분장(이름 바뀜)", "", "3년", "", "폐기"], ["총무과", "0013", "인사발령", "", "영구", "", "이관"]])
        _, output = self.run_tool("--diff", os.path.join(self.folder, "out", "kma.yaml"), "--with", "kma-2")
        self.assertIn("짧아짐 1 · 이름 바뀜? 0 · 확인 0 · 길어짐 0 · 삭제 0 · 추가 0", output)


#######################################################################################################
# 판 비교
#######################################################################################################
def entry(name:str, period:str, dept:str="", code:str="") -> dict:
    return {"code": code, "name": name, "name_key": draft._name_key(name), "dept": dept, "period": period,
            "is_ending": draft.ENDING_MARK.search(name) is not None}


class CompareTest(unittest.TestCase):

    def kinds(self, old:list, new:list) -> list:
        return [(change["kind"], change["name"], change["old_period"], change["new_period"])
                for change in draft.compare_editions(old_entries=old, new_entries=new)]

    def test_only_three_changes_and_shorter_first(self):
        old = [entry("가나다", "3년"), entry("라마바", "영구"), entry("사아자", "5년"), entry("차카타", "10년")]
        new = [entry("가나다", "5년"), entry("라마바", "준영구"), entry("차카타", "10년")]
        self.assertEqual(self.kinds(old, new), [("짧아짐", "라마바", "영구", "준영구"), ("길어짐", "가나다", "3년", "5년"), ("삭제", "사아자", "5년", "")])

    def test_ending_mark_and_symbols_do_not_split_names(self):
        self.assertEqual(self.kinds([entry("교육.보급", "3년")], [entry("교육·보급 (종료예정)", "3년")]), [("종료 표시", "교육·보급 (종료예정)", "3년", "3년")])

    def test_similar_name_is_shown_with_both_periods(self):
        kinds = self.kinds([entry("청원경찰 관리", "30년")], [entry("청원경찰 관리 일반", "5년")])
        self.assertEqual(kinds[0], ("이름 바뀜?", "청원경찰 관리 일반", "30년", "5년"))
        self.assertEqual([kind[0] for kind in kinds[1:]], ["삭제", "추가"])

    def test_same_name_in_departments(self):
        old = [entry("법무", "30년", "가과"), entry("법무", "5년", "나과")]
        self.assertEqual(self.kinds(old, [entry("법무", "5년", "나과"), entry("법무", "10년", "가과")]), [("짧아짐", "법무", "30년", "10년")])
        self.assertEqual(self.kinds(old, [entry("법무", "5년", "다과"), entry("법무", "30년", "라과")]), [("확인", "법무", "30년 / 5년", "30년 / 5년")])
        self.assertEqual(self.kinds([entry("서무", "3년", "가")], [entry("서무", "3년", "나"), entry("서무", "3년", "다")]), [("추가", "서무", "", "3년")])

    def test_unreadable_period_is_not_hidden(self):
        self.assertEqual(self.kinds([entry("가", "5년")], [entry("가", "")])[0][0], "확인")

    def test_review_of_other_tool_is_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", encoding="utf-8") as other_file:
            other_file.write("action,kind\n,item\n")
            other_file.flush()
            self.assertRaises(ReviewError, draft.read_review, other_file.name)


if __name__ == "__main__":
    unittest.main()
