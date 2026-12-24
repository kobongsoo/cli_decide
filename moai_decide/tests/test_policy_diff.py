#----------------------------------------------------------------------
# MD-033 지침 ↔ cso_policy.yaml 차이 비교 시험
# - 실행 : .venv/bin/python -m unittest tests.test_policy_diff
# - 글은 시험용으로 짧게 지은 것 (실제 정책 파일은 쓰임 확인에만 읽음)
#----------------------------------------------------------------------

import contextlib
import copy
import io
import os
import tempfile
import unittest
from unittest import mock

import yaml

from src.policy import policy_diff as diff
from src.policy.criteria_draft import writer
from src.policy.criteria_draft.llm import ModelError
from tools import policy_diff as tool

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUIDELINE = """제2장 비공개 <개정 2020. 1. 1.>
제9조(비공개 대상 정보) ① 정보는 공개 대상이 된다. 다만, 다음 각 호의 정보는 공개하지 아니할 수 있다. <개정 2020. 12. 22.>
1. 다른 법률에 따라 비밀로 규정된 정보
3. 공개될 경우 국민의 생명ㆍ신체 및 재산의 보호에 현저한 지장을 초래할 우려가 있는 정보
5. 감사ㆍ입찰계약에 관한 사항으로서 공개될 경우 업무에 현저한 지장을 주는 정보. 다만, 의사결정 과정이 끝나면 청구인에게 통지하여야 한다.
6. 성명 등 개인정보로서 사생활을 침해할 우려가 있는 정보. 다만, 다음 각 목에 열거한 사항은 제외한다.
가. 법령에서 정하는 바에 따라 열람할 수 있는 정보
나. 직무를 수행한 공무원의 성명ㆍ직위
② 기간이 지나 비공개 필요성이 없어진 정보는 공개 대상으로 한다.
제3장 절차
제10조(청구) 청구인은 청구서를 제출한다. 이의신청은 30일 이내에 한다.
부 칙 <법률 제1호, 2020. 1. 1.>
제1조(시행일) 이 법은 공포한 날부터 시행한다.
"""
POLICY_TEXT = """# - 개인정보 경계 (사용자 결정 2026-12-02):
#          대량 개인정보는 3호로 본다.
# - 다른 주석
LABELS:
  critical:
    CODE: C
    OPTION_TEXT: "Critical: 법령상 비밀, 생명·신체·재산 보호 정보"
    ITEMS:
      "1": "다른 법률에 따라 비밀로 규정된 정보"
      "3": "공개될 경우 국민의 생명·신체 및 재산의 보호에 현저한 지장을 초래할 우려가 있는 정보 (대량·고위험 개인정보 포함)"
  secure:
    CODE: S
    OPTION_TEXT: "Secure: 감사·입찰계약, 개인정보"
    ITEMS:
      "5": "감사·입찰계약 사항으로서 공개되면 업무에 지장을 주는 정보"
      "6": "성명 등 개인정보로서 사생활을 침해할 우려가 있는 정보 (단, 법령상 열람 가능, 직무 공무원의 성명·직위는 제외 → O)"
  open:
    CODE: O
    OPTION_TEXT: "Open: 공개해도 되는 정보"
    ITEMS:
      "O": "기간 경과로 비공개 필요성이 없어진 정보"
RULES: ["1~8호로 판단한다", "계좌번호가 많으면 C(3호)"]
IMAGE_RULES: ["의료영상은 S(6호)"]
"""
POLICY = yaml.safe_load(POLICY_TEXT)


def units_from(text:str) -> list:
    return diff.units_of(doc={"raw_text": text, "blocks": []})[0]


def compare(text:str=GUIDELINE, policy:dict=POLICY) -> list:
    rows = diff.compare_guideline(units=units_from(text), policy=policy, memos=diff.decision_memos(POLICY_TEXT))["rows"]
    diff.add_actions(rows=rows, policy=policy)
    return rows


def find(rows:list, label:str):
    return next(row for row in rows if row.guideline_label == label)


def read_text_document(path:str, settings:dict) -> dict:
    with open(path, encoding="utf-8") as text_file:
        return {"raw_text": text_file.read(), "blocks": []}


class FakeModel:
    def __init__(self, answer="1", fail_after=None):
        self.answer, self.fail_after, self.count, self.model = answer, fail_after, 0, "가짜"

    def choose_number(self, prompt:str, numbers:list):
        self.count += 1
        if self.fail_after is not None and self.count > self.fail_after:
            raise ModelError("모델 요청 실패 (시험)")
        return self.answer, 0.9


class UnitTest(unittest.TestCase):

    def test_parts_and_labels(self):
        labels = [unit.label for unit in units_from(GUIDELINE)]
        for label in ("제9조 제1항 제5호 단서", "제9조 제1항 제6호 가목", "제9조 제1항 제6호 나목", "제9조 제2항", "제1조"):
            self.assertIn(label, labels)
        self.assertEqual(len(labels), len(set(labels)))

    def test_next_chapter_heading_is_not_glued(self):
        text = next(unit.text for unit in units_from(GUIDELINE) if unit.label == "제9조 제2항")
        self.assertTrue(text.endswith("공개 대상으로 한다."))

    # 본문 안의 '제3장' 은 지우지 않음
    def test_chapter_word_inside_sentence_stays(self):
        units = units_from("제1조(목적) 이 법 제3장 및 제4장에 따른 정보를 정한다.")
        self.assertIn("제3장 및 제4장에 따른", units[0].text)

    # 날짜의 '12.' 를 호로 나누지 않고, 아주 짧은 호도 버리지 않음
    def test_dates_and_short_items(self):
        units = units_from("제5조(기간) ① 2020. 1. 1. 이후 문서를 말한다\n1. 2020. 12. 22. 전에 만든 정보\n2. 여비\n")
        self.assertEqual([(unit.label, unit.text) for unit in units],
                         [("제5조 제1항", "2020.1.1. 이후 문서를 말한다"), ("제5조 제1항 제1호", "2020.12.22. 전에 만든 정보"), ("제5조 제1항 제2호", "여비")])

    # PDF 처럼 줄이 잘린 문서 : 제목만 있는 줄 · 잘린 개정 표시 · 잘린 날짜
    def test_wrapped_lines(self):
        lines = ["제2조(정의) ① 정보를 말한다. <개정 2020.", "12. 22.>", "1. 문서 정보", "제3조(원칙)", "정보는 공개한다. 2021.", "3. 5. 이후 문서만"]
        units, _ = diff.units_of(doc={"blocks": [{"type": "paragraph", "text": line} for line in lines]})
        self.assertEqual([(unit.label, unit.text) for unit in units],
                         [("제2조 제1항", "정보를 말한다."), ("제2조 제1항 제1호", "문서 정보"), ("제3조", "정보는 공개한다. 2021. 3.5.이후 문서만")])

    # 조문이 없으면 글 줄 · 표 행을 모두 단위로
    def test_document_without_articles(self):
        doc = {"blocks": [{"type": "text", "text": "기밀(C)은 국가안보 정보이다", "page": 3},
                          {"type": "table", "rows": [["구분", "내용"], ["민감(S)", "개인정보"]], "text": "", "page": 4}]}
        units, stats = diff.units_of(doc=doc)
        self.assertEqual(stats["format"], "lines")
        self.assertEqual([unit.text for unit in units], ["기밀(C)은 국가안보 정보이다", "구분 / 내용", "민감(S) / 개인정보"])
        self.assertEqual([unit.page for unit in units], [3, 4, 4])


class CompareTest(unittest.TestCase):

    def test_same_ignores_dot_shape(self):
        rows = compare()
        self.assertEqual(find(rows, "제9조 제1항 제1호").kind, diff.KIND_SAME)
        self.assertEqual(find(rows, "제9조 제1항 제3호").kind, diff.KIND_SAME)

    def test_missing_exception(self):
        row = find(compare(), "제9조 제1항 제5호 단서")
        self.assertEqual(row.kind, diff.KIND_MISSING_EXCEPTION)
        self.assertTrue(row.needs_review())

    def test_short_policy_exception_is_paired(self):
        row = find(compare(), "제9조 제1항 제6호 가목")
        self.assertEqual((row.kind, row.policy_text), (diff.KIND_DIFFERS, "법령상 열람 가능"))

    def test_policy_only_shows_user_decision(self):
        row = next(row for row in compare() if row.kind == diff.KIND_POLICY_ONLY)
        self.assertEqual((row.number, row.policy_text), ("3", "대량·고위험 개인정보 포함"))
        self.assertIn("대량 개인정보는 3호로 본다", row.notes[0])
        self.assertNotIn("다른 주석", row.notes[0])

    def test_new_and_removed_items(self):
        added = compare(GUIDELINE.replace("② 기간이", "9. 새로 생긴 비공개 정보를 말한다\n② 기간이"))
        self.assertEqual(find(added, "제9조 제1항 제9호").kind, diff.KIND_GUIDELINE_ONLY)
        removed = compare(GUIDELINE.replace("1. 다른 법률에 따라 비밀로 규정된 정보\n", "1. 삭제 <2027. 1. 1.>\n"))
        self.assertTrue(any(row.number == "1" and row.kind == diff.KIND_POLICY_ONLY for row in removed))

    # 1.5 와 15, 기호만 다른 것도 놓치지 않음
    def test_number_and_symbol(self):
        self.assertFalse(diff.is_same("1.5배 넘는 정보", "15배 넘는 정보"))
        self.assertIn("숫자", diff.compare_texts("30일 이내", "20일 이내")[2])
        self.assertEqual(diff.compare_texts("3 < 5", "3 > 5")[0], ["<"])

    # 다른 규정의 제9조 제1항을 번호만 보고 잇지 않음
    def test_other_regulation_article_nine(self):
        text = "제8조(목적) 여비를 정한다\n제9조(출장비) ① 다음과 같다\n1. 숙박비는 실비로 준다\n3. 식비는 하루 세 번 준다\n5. 교통비는 영수증으로 준다\n"
        result = diff.compare_guideline(units=units_from(text), policy=POLICY, memos=[])
        self.assertEqual(result["mode"], "grade")
        guideline_rows = [row for row in result["rows"] if row.guideline_label]
        self.assertEqual({row.kind for row in guideline_rows}, {diff.KIND_UNMAPPED})
        self.assertEqual(len(guideline_rows), len(units_from(text)))          # 하나도 빠지지 않음


    # 조문과 표가 섞인 다른 틀의 지침 : 표 행 · 조문 앞의 글도 모두 나옴
    def test_tables_are_included_in_other_frames(self):
        doc = {"blocks": [{"type": "text", "text": "보안 지침 머리글"}, {"type": "text", "text": "제1조(목적) 등급을 정한다"},
                          {"type": "table", "rows": [["민감(S)", "접속기록"]], "text": ""}]}
        units, stats = diff.units_of(doc=doc)
        result = diff.compare_document(units=units, stats=stats, policy=POLICY, memos=[])
        texts = [row.guideline_text for row in result["rows"] if row.guideline_label]
        self.assertEqual(texts, ["등급을 정한다", "보안 지침 머리글", "민감(S) / 접속기록"])
        self.assertEqual(stats["tables"], 0)


class ActionTest(unittest.TestCase):

    def test_option_text_warning(self):
        text = GUIDELINE.replace("감사ㆍ입찰계약에", "감사에")                  # OPTION_TEXT 에 있는 낱말이 빠짐
        actions = find(compare(text), "제9조 제1항 제5호").actions
        self.assertIn("재학습 또는 A/B 측정 전에는 바꾸지 말 것", actions[0])
        self.assertIn("입찰계약", actions[0])

    def test_items_only(self):
        actions = find(compare(), "제9조 제1항 제5호").actions
        self.assertEqual(actions, [diff.ACTION_ITEMS])

    def test_rule_places_skip_range(self):
        row = next(row for row in compare() if row.kind == diff.KIND_POLICY_ONLY)
        self.assertEqual(row.actions[-1], diff.ACTION_RULE + "RULES 2번째")

    # 안내에 적은 쓰임이 실제 코드와 맞는지 (프롬프트를 바꾸면 이 시험이 알려 줌)
    def test_usage_matches_code(self):
        def read(name:str) -> str:
            with open(os.path.join(PROJECT_ROOT, "src", "classifier", name), encoding="utf-8") as code_file:
                return code_file.read()
        document_code = read("llm_classifier.py")
        self.assertIn("get_option_text", document_code)
        self.assertNotIn('get("items"', document_code)
        for name in ("vlm_classifier.py", "item_estimator.py"):
            self.assertIn('get("items"', read(name))
        for tool_name in ("video_method_eval.py", "agency_criteria_eval.py"):
            self.assertTrue(os.path.exists(os.path.join(PROJECT_ROOT, "tools", tool_name)))


class ModelTest(unittest.TestCase):

    # 모델이 모두 '같은 뜻' 이라 해도 뜻을 바꾸는 낱말이 다르면 위에 남음
    def test_model_cannot_hide_flagged_row(self):
        rows = compare()
        before = len(rows)
        diff.label_with_model(rows=rows, model=FakeModel(answer="1"))
        row = find(rows, "제9조 제1항 제5호")                                  # '현저한' 이 정책에 없음
        self.assertEqual((row.kind, row.flags), (diff.KIND_SAME_MEANING, ["정도"]))
        self.assertTrue(row.needs_review())
        self.assertFalse(find(rows, "제9조 제1항 제6호 가목").needs_review())
        self.assertEqual(len(rows), before)

    def test_every_row_is_rendered(self):
        rows = compare()
        diff.label_with_model(rows=rows, model=FakeModel(answer="1"))
        text = diff.render_policy_diff(result={"rows": rows, "others": [], "mode": "item"}, head=[], stats={"tables": 2, "headings": []})
        for row in rows:
            self.assertIn(row.guideline_label or row.policy_text, text)
        self.assertIn("표 2개는 조문이 아니라 비교하지 않았다", text)

    def test_cell_escape(self):
        self.assertEqual(diff._cell("가|나 <b>"), "가\\|나 &lt;b&gt;")


class EditionTest(unittest.TestCase):

    def changes(self, new_text:str) -> list:
        return diff.compare_editions(old_units=units_from(GUIDELINE), new_units=units_from(new_text), policy=POLICY)

    def test_same_editions(self):
        self.assertEqual(self.changes(GUIDELINE), [])

    def test_one_change_only(self):
        changes = self.changes(GUIDELINE.replace("현저한 지장을 초래할", "지장을 초래할"))
        self.assertEqual([(change["kind"], change["label"]) for change in changes], [("변경", "제9조 제1항 제3호")])
        self.assertEqual(changes[0]["links"], ["LABELS.critical.ITEMS.3", "LABELS.critical.OPTION_TEXT"])
        self.assertIn("정도", changes[0]["flags"])

    def test_unlinked_change(self):
        changes = self.changes(GUIDELINE.replace("30일", "20일"))
        self.assertEqual([(change["label"], change["links"], change["flags"]) for change in changes], [("제10조", [], ["숫자"])])

    # 호가 끼어들어 번호가 밀려도 내용이 바뀐 것과 섞이지 않고, 정책은 옛 번호로 이음
    def test_shifted_numbers(self):
        new_text = GUIDELINE.replace("3. 공개될", "3. 새로 끼어든 우주 분야 정보\n4. 공개될")
        kinds = {(change["kind"], change["old_label"], change["label"]): change["links"] for change in self.changes(new_text)}
        self.assertEqual(kinds[("번호 바뀜", "제9조 제1항 제3호", "제9조 제1항 제4호")][0], "LABELS.critical.ITEMS.3")
        self.assertIn(("추가", "", "제9조 제1항 제3호"), kinds)
        self.assertEqual(len(kinds), 2)


class ToolTest(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = os.path.realpath(self.folder.name)
        self.policy_path = os.path.join(self.root, "policy.yaml")
        self.source_path = os.path.join(self.root, "지침.txt")
        with open(self.policy_path, "w", encoding="utf-8") as policy_file:
            policy_file.write(POLICY_TEXT)
        with open(self.source_path, "w", encoding="utf-8") as source_file:
            source_file.write(GUIDELINE)
        self.work_dir = os.path.join(self.root, "out")
        self.section = {"LLM_BASE_URL": "http://127.0.0.1:9", "LLM_MODEL": "가짜", "TIMEOUT_SEC": 1, "WORK_DIR": self.work_dir}

    def run_tool(self, arguments:list, model=None):
        output = io.StringIO()
        patches = [mock.patch.object(tool, "load_settings", return_value={"POLICY": {"PATH": self.policy_path}}),
                   mock.patch.object(tool, "merged_settings", return_value=copy.deepcopy(self.section)),
                   mock.patch.object(tool, "validate_source_path", return_value=(True, "")),
                   mock.patch.object(tool, "read_document", side_effect=read_text_document),
                   mock.patch.object(tool, "LocalModel", return_value=model or FakeModel())]
        with contextlib.ExitStack() as stack, contextlib.redirect_stdout(output):
            for patch in patches:
                stack.enter_context(patch)
            exit_code = tool.main(arguments)
        return exit_code, output.getvalue()

    def test_policy_file_is_untouched_and_no_overwrite(self):
        before = writer.file_sha256(self.policy_path)
        for _ in range(2):
            self.assertEqual(self.run_tool(["--source", self.source_path, "--no-model"])[0], 0)
        self.assertEqual(writer.file_sha256(self.policy_path), before)
        names = sorted(os.listdir(self.work_dir))
        self.assertEqual(len(names), 2)
        with open(os.path.join(self.work_dir, names[0]), encoding="utf-8") as result_file:
            text = result_file.read()
        self.assertIn(before, text)
        self.assertIn(writer.file_sha256(self.source_path), text)

    def test_model_failure_still_writes_table(self):
        exit_code, output = self.run_tool(["--source", self.source_path], model=FakeModel(fail_after=1))
        self.assertEqual(exit_code, 0)
        self.assertIn("도중에 멈춤", output)
        self.assertEqual(len(os.listdir(self.work_dir)), 1)

    def test_rejects(self):
        self.assertEqual(self.run_tool(["--source", os.path.join(self.root, "없음.txt")])[0], 2)
        self.assertEqual(self.run_tool(["--old", self.source_path])[0], 2)

    def test_editions(self):
        new_path = os.path.join(self.root, "새판.txt")
        with open(new_path, "w", encoding="utf-8") as new_file:
            new_file.write(GUIDELINE.replace("현저한 지장을 초래할", "지장을 초래할"))
        exit_code, output = self.run_tool(["--old", self.source_path, "--new", new_path])
        self.assertEqual(exit_code, 0)
        self.assertIn("바뀐 곳 1 (정책 문구에 닿는 것 1)", output)


if __name__ == "__main__":
    unittest.main()
