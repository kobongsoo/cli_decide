#----------------------------------------------------------------------
# MD-030 기관 규정 → 세부기준 초안 시험 (문서 파서 · 모델은 모두 가짜)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_criteria_draft
# - 표 모양은 실제 기관 문서 5종에서 본 것을 본떠 만든 합성 자료 (원문 아님)
#----------------------------------------------------------------------

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.policy.agency_criteria import load_agency_dir, load_agency_file                      # noqa: E402
from src.policy.criteria_draft import assign, group, llm, segment, writer                     # noqa: E402
from tools import criteria_draft, criteria_draft_eval                                         # noqa: E402

HEADER = ["소관부서", "소관사항", "비공개 대상 정보", "근거", "구체적 사유"]


#------------------------------------------------------------------
# 가짜 파서 결과 만들기
#------------------------------------------------------------------
def table(rows:list, page:int=1) -> dict:
    lines:list = []
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return {"type": "table", "rows": rows, "text": "\n".join(lines), "page": page}


def text_block(text:str, kind:str="paragraph", page:int=1) -> dict:
    return {"type": kind, "text": text, "page": page}


def document(blocks:list) -> dict:
    return {"format": "pdf", "title": "시험", "blocks": blocks, "raw_text": ""}


def sample_document() -> dict:
    return document([
        text_block("시험시 비공개 세부기준", kind="heading"),
        table([HEADER,
               ["감사과", "감사", "•불시 감사 계획", "제5호", "감사 목적 달성을 방해"],
               ["", "", "•감사 문답서 및 확인서", "", ""],
               ["인사과", "위원회", "•위원회 회의 녹음파일", "제5호", "자유로운 의견 개진 지장"],
               ["", "", "", "제6호", "개인 음성 포함"]]),
        table([HEADER,
               ["총무과", "인사", "•징계 의결서 중 인적사항", "제6호", "사생활 침해"],
               ["총무과", "인사", "•휴가 사유", "제6호", "사생활 침해"],
               ["", "", "•근거를 적지 않은 새 항목", "내부 검토", ""]], page=2),
    ])


#------------------------------------------------------------------
# 가짜 모델 : 묶음 이름은 정해진 답, 숫자 고르기는 함수로
#------------------------------------------------------------------
class FakeModel:
    def __init__(self, choose=None, names=None):
        self.choose = choose or (lambda prompt, numbers: (numbers[-1], 0.9))
        self.names = names if names is not None else [{"name": "첫째 묶음", "description": "설명"}, {"name": "둘째 묶음", "description": ""}]
        self.model = "fake-model"
        self.calls:list = []

    def choose_number(self, prompt:str, numbers:list):
        self.calls.append(("choose", prompt))
        return self.choose(prompt, numbers)

    def generate_json(self, prompt:str, max_tokens:int=1500):
        self.calls.append(("json", prompt))
        return self.names


#######################################################################################################
# 호 번호 규칙 (FR-003)
#######################################################################################################
class NumberRuleTest(unittest.TestCase):

    def test_formats(self):
        cases = {
            "제9조 제1항 제6호": [6], "법 제9조①6": [6], "6호": [6], "제5호 제6호": [5, 6], "5호, 6호": [5, 6],
            "5·6호": [5, 6], "제1호 ~ 제3호": [1, 2, 3], "【5호】 자유로운 의견개진": [5], "제 2호공개 시": [2],
            "제1호국가정보원법 제 3조제2항, 보안업무규정 제4조": [1], "제9조제1항제5호 및 제7호": [5, 7],
            "제6호 제5호 제6호": [5, 6],
        }
        for text, expected in cases.items():
            self.assertEqual(assign.find_numbers(text), expected, text)

    def test_other_law_is_not_our_number(self):   # 다른 법의 '제n조 제m호' 를 우리 호로 읽지 않음
        for text in ["공직자윤리법 제10조제2호", "통계법 제33조", "제21조 제2항 제3호", "별지 제1호서식", "제216호", "", "제9조제2항제3호",
                     "제12호", "제1호의2서식"]:
            self.assertEqual(assign.find_numbers(text), [], text)

    def test_heading_context(self):
        self.assertEqual(assign.heading_numbers("5. 감사 관련 정보 등 (법 제9조 제1항 제5호)"), [5])
        self.assertEqual(assign.heading_numbers("○ 3호 : 공개될 경우 국민의 생명"), [3])
        self.assertEqual(assign.heading_numbers("4. 제4호 : 진행 중인 재판"), [4])
        self.assertIsNone(assign.heading_numbers("- 예산집행 내용 등 필요한 정보(3호)"))
        self.assertEqual(assign.heading_numbers("제9조 제1항 제1호~제8호"), [])   # 여러 호를 한꺼번에 말하면 문맥을 지움


#######################################################################################################
# 후보 나누기 (FR-001 · FR-002)
#######################################################################################################
class SegmentTest(unittest.TestCase):

    def rows(self, doc:dict) -> list:
        return segment.split_candidates(doc=doc)["candidates"]

    def test_table_rows(self):
        found = self.rows(sample_document())
        self.assertEqual([c.target_text for c in found],
                         ["불시 감사 계획", "감사 문답서 및 확인서", "위원회 회의 녹음파일", "징계 의결서 중 인적사항", "휴가 사유", "근거를 적지 않은 새 항목"])
        self.assertEqual([c.numbers for c in found], [[5], [5], [5, 6], [6], [6], []])
        self.assertEqual([c.method for c in found], ["rule", "inherit", "rule", "rule", "rule", "none"])
        self.assertEqual((found[3].page, found[3].block, found[3].row), (2, 2, 1))
        self.assertEqual(len(found[0].text_sha256), 64)
        self.assertEqual(len({c.cid for c in found}), 6)

    def test_quote_is_short_and_verbatim(self):
        long_text = "가나다라 " * 60
        doc = document([table([HEADER, ["과", "일", "•" + long_text, "제5호", "사유"]])])
        candidate = self.rows(doc)[0]
        self.assertLessEqual(len(candidate.quote), 80)
        self.assertTrue(segment.is_quote_in_source(doc=doc, block=candidate.block, row=candidate.row, quote=candidate.quote))
        self.assertFalse(segment.is_quote_in_source(doc=doc, block=candidate.block, row=candidate.row, quote="원문에 없는 글"))
        self.assertFalse(segment.is_quote_in_source(doc=doc, block=99, row=0, quote=candidate.quote))

    def test_several_bullets_in_cell(self):
        doc = document([text_block("(법 제9조 제1항 제2호)", kind="heading"),
                        table([["부서명", "업무", "범위에 관한 세부기준"], ["공통", "을지연습", "⚪기본계획 등 관련 정보 ⚪충무계획 시설 정보"]])])
        found = self.rows(doc)
        self.assertEqual([c.target_text for c in found], ["기본계획 등 관련 정보", "충무계획 시설 정보"])
        self.assertEqual([c.method for c in found], ["heading", "heading"])
        self.assertEqual(found[0].numbers, [2])

    def test_merged_target_repeated(self):   # 파서가 합친 칸을 되풀이해 적은 경우 → 한 후보에 호 둘
        doc = document([table([HEADER, ["과", "일", "•회의 녹음", "제5호", ""], ["과", "일", "•회의 녹음", "제6호", ""]])])
        self.assertEqual([c.numbers for c in self.rows(doc)], [[5, 6]])

    def test_header_not_candidate_and_unrelated_table_skipped(self):
        doc = document([table([["연번", "공표목록", "시기"], ["1", "도로 포장 현황", "매년"]]), table([HEADER, HEADER, ["과", "일", "•계획", "제5호", ""]])])
        result = segment.split_candidates(doc=doc)
        self.assertEqual([c.target_text for c in result["candidates"]], ["계획"])
        self.assertEqual(result["stats"]["skipped_tables"], 1)

    def test_line_broken_table_without_header(self):   # 화면 줄마다 한 행으로 쪼개진 표
        doc = document([table([["민방위 및", "•민방위 지휘통제 계통 및", "제2호공개 시 적의"], ["자원", "조직구성", "공격에 대한"],
                               ["수사", "•피의자 성명 등", "제3호공개 시 피의자"], ["", "개인식별정보", "제6호대상자 보호"]])])
        found = self.rows(doc)
        self.assertEqual([c.target_text for c in found], ["민방위 지휘통제 계통 및 조직구성", "피의자 성명 등 개인식별정보"])
        self.assertEqual([c.numbers for c in found], [[2], [3, 6]])

    def test_loose_page(self):   # 표로 읽히지 않고 글 줄로만 나온 쪽
        doc = document([table([HEADER, ["과", "일", "•계획", "제5호", ""]]),
                        text_block("소관부서 소관사항 비공개 대상 정보 근거 구체적 사유", page=2), text_block("법무과 행정심판", page=2),
                        text_block("•위원이 발언한 내용", page=2), text_block("제1호 행정심판법 제41조", page=2),
                        text_block("•섞인 항목", page=2), text_block("제6호 사유", page=2), text_block("제4호 사유", page=2),
                        text_block("○ 안내 글", page=3)])
        found = self.rows(doc)[1:]
        self.assertEqual([(c.target_text, c.numbers, c.method) for c in found],
                         [("위원이 발언한 내용", [1], "loose"), ("섞인 항목", [], "none")])
        self.assertLess(found[0].confidence, 0.8)

    def test_legacy_lines(self):   # 누리집 글을 옮긴 txt
        raw = "\n".join(["세부기준", "감사 관련 정보 (정보공개법 제9조제1항제5호) 표", "부서명", "비공개 대상 정보", "근거 법령", "감사담당관",
                         "불시 감사계획과 감사 문답서 자료", "공직자윤리법 제10조", "세무관리과,"])
        result = segment.split_candidates(doc={"format": "legacy", "raw_text": raw, "blocks": []})
        self.assertEqual(result["format"], "lines")
        self.assertEqual([(c.target_text, c.numbers, c.page) for c in result["candidates"]], [("불시 감사계획과 감사 문답서 자료", [5], None)])

    def test_articles(self):
        doc = document([text_block("제1조(목적) 이 규정은 정보공개에 필요한 사항을 정한다."),
                        text_block("제12조(비공개) ① 다음 정보는 공개하지 아니한다."), text_block("1. 입찰 예정가격에 관한 정보"),
                        text_block("2. 직원의 주민등록번호 등 개인정보"), text_block("② 제9조제1항제7호에 따른 거래처 단가 정보는 비공개한다.")])
        result = segment.split_candidates(doc=doc)
        self.assertEqual(result["format"], "article")
        by_article = {c.article: c for c in result["candidates"]}
        self.assertEqual(by_article["제12조 제2항"].numbers, [7])
        self.assertEqual(by_article["제12조 제1항 제2호"].target_text, "직원의 주민등록번호 등 개인정보")
        self.assertIn("제1조", by_article)

    #------------------------------------------------------------------
    # [bong][2026-12-23] 제목만 있는 조 · 아주 짧은 호 다음 글이 앞 조항에 붙지 않음, 인용도 그 글이 있는 자리를 가리킴
    #------------------------------------------------------------------
    def test_heading_only_article_keeps_its_own_text(self):
        doc = document([text_block("제3조(비공개 대상) ① 다음과 같다."), text_block("1. 직원 평가 결과 자료"), text_block("2. 여비"),
                        text_block("지급 내역에 관한 자료"), text_block("제4조(수수료)"), text_block("수수료는 별표와 같이 정한다."), text_block("제5조(삭제)")])
        candidates = segment.split_candidates(doc=doc)["candidates"]
        texts = {candidate.article: candidate.target_text for candidate in candidates}
        self.assertEqual(texts["제3조 제1항 제1호"], "직원 평가 결과 자료")
        self.assertEqual(texts["제3조 제1항 제2호"], "여비 지급 내역에 관한 자료")
        self.assertEqual(texts["제4조"], "수수료는 별표와 같이 정한다.")
        self.assertNotIn("제5조", texts)                       # 글이 없는 조는 후보가 아님
        for candidate in candidates:
            self.assertTrue(segment.is_quote_in_source(doc=doc, block=candidate.block, row=candidate.row, quote=candidate.quote), candidate.article)

    # [bong][2026-12-23] 날짜의 '12.' · 줄이 바뀐 '12. 22.>' 를 호로 읽지 않음. '3. 5.5톤' 은 제3호가 맞음
    def test_dates_are_not_items(self):
        doc = document([text_block("제3조(대상) ① 다음과 같다. <개정 2020. 12. 22.>"), text_block("1. 2021. 3. 5. 이후 만든 자료 <신설 2022."),
                        text_block("12. 22.> 를 포함한다"), text_block("3. 5.5톤 차량 운행 자료"), text_block("제4조(시행) 이 규정은 바로 시행한다.")])
        candidates = segment.split_candidates(doc=doc)["candidates"]
        self.assertEqual([candidate.article for candidate in candidates], ["제3조 제1항", "제3조 제1항 제1호", "제3조 제1항 제3호", "제4조"])
        self.assertIn("2021. 3. 5. 이후 만든 자료", candidates[1].target_text)

    def test_grade_column_only(self):   # FR-005 원문에 등급 칸이 있을 때만
        doc = document([table([["비공개 대상 정보", "근거", "등급"], ["•설계도", "제7호", "C"], ["•단가표", "제7호", "협의"]])])
        self.assertEqual([c.grade for c in self.rows(doc)], ["C", ""])
        self.assertEqual({c.grade for c in self.rows(sample_document())}, {""})


    #------------------------------------------------------------------
    # 글로 풀린 문서 : 사유 줄과 '공개해야 하는' 예외 줄은 비공개 대상으로 넣지 않음 (강동구 문서에서 실제로 섞였음)
    #------------------------------------------------------------------
    def test_reason_and_exemption_lines_are_dropped(self):
        text = "\n".join(["6. 개인정보 (정보공개법 제9조제1항제6호)", "개인별 급여지급 내역과 수당 내역", "공개될 경우 사생활의 비밀을 침해할 우려",
                          "법령이 정하는 바에 따라 열람할 수 있는 정보", "직무를 수행한 공무원의 성명과 직위"])
        candidates = segment.split_candidates(doc={"format": "legacy", "blocks": [], "raw_text": text})["candidates"]
        self.assertEqual([(candidate.target_text, candidate.numbers) for candidate in candidates], [("개인별 급여지급 내역과 수당 내역", [6])])


#######################################################################################################
# 모델로 호 정하기 · 주소 검사 (FR-003 · FR-011)
#######################################################################################################
class AssignTest(unittest.TestCase):

    def test_model_only_for_rows_without_number(self):
        candidates = segment.split_candidates(doc=sample_document())["candidates"]
        model = FakeModel(choose=lambda prompt, numbers: ("5", 0.8))
        assign.assign_with_model(candidates=candidates, model=model, item_texts={"5": "감사"}, min_prob=0.5)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual((candidates[-1].numbers, candidates[-1].method, candidates[-1].confidence), ([5], "llm", 0.8))

    def test_low_probability_or_none_stays_unassigned(self):
        for answer in [("5", 0.3), ("0", 0.99)]:
            candidates = segment.split_candidates(doc=sample_document())["candidates"]
            assign.assign_with_model(candidates=candidates, model=FakeModel(choose=lambda p, n: answer), item_texts={}, min_prob=0.5)
            self.assertEqual((candidates[-1].numbers, candidates[-1].status), ([], "unassigned"))

    def test_public_model_address_refused(self):
        for url in ["http://8.8.8.8:8000", "https://api.example.com", "file:///etc/passwd", ""]:
            with self.assertRaises(ValueError, msg=url):
                llm.LocalModel(base_url=url)

    #------------------------------------------------------------------
    # 서버가 확률을 빈 목록으로 주면 오류 (모든 보기가 같은 확률로 보여 조용히 0번을 고르던 실제 사고)
    #------------------------------------------------------------------
    def test_empty_probabilities_are_an_error(self):
        model = llm.LocalModel(base_url="http://127.0.0.1:9", model="m")
        reply = {"choices": [{"logprobs": {"content": [{"top_logprobs": []}]}}]}
        with mock.patch.object(model, "_post", return_value=reply):
            with self.assertRaises(llm.ModelError):
                model.choose_number(prompt="글", numbers=["0", "1"])

    def test_cache_and_model_error(self):
        with tempfile.TemporaryDirectory() as folder:
            cache_path = os.path.join(folder, "work.jsonl")
            model = llm.LocalModel(base_url="http://127.0.0.1:9", model="m", cache_path=cache_path)
            reply = {"choices": [{"logprobs": {"content": [{"top_logprobs": [{"token": "5", "logprob": -0.1}, {"token": "6", "logprob": -3.0}]}]}}]}
            with mock.patch.object(model, "_post", return_value=reply) as post:
                first = model.choose_number(prompt="비밀 원문 글", numbers=["5", "6"])
                self.assertEqual(model.choose_number(prompt="비밀 원문 글", numbers=["5", "6"]), first)
                self.assertEqual(post.call_count, 1)
            self.assertEqual(first[0], "5")
            self.assertNotIn("비밀 원문", open(cache_path, encoding="utf-8").read())     # 중간 파일에 원문 없음
            again = llm.LocalModel(base_url="http://127.0.0.1:9", model="m", cache_path=cache_path)
            self.assertEqual(again.choose_number(prompt="비밀 원문 글", numbers=["5", "6"])[0], "5")   # 이어서 하기
            with self.assertRaises(llm.ModelError):
                again.choose_number(prompt="새 글", numbers=["5", "6"])                    # 꺼진 서버

    def test_json_parsing(self):
        self.assertEqual(llm.parse_json_list('설명 ```json\n[{"name":"가"}]\n``` 끝'), [{"name": "가"}])
        self.assertIsNone(llm.parse_json_list("목록 없음"))
        self.assertIsNone(llm.parse_json_list('[{"name": '))


#######################################################################################################
# 묶기 (FR-004)
#######################################################################################################
class GroupTest(unittest.TestCase):

    def many(self, count:int) -> list:
        rows = [HEADER]
        for index in range(count):
            rows.append(["과", f"업무{index}", f"•{chr(0xAC00 + index * 37)}{chr(0xB098 + index * 41)} 관련 정보 {index}", "제5호", ""])
        return segment.split_candidates(doc=document([table(rows)]))["candidates"]

    def test_limit_without_model(self):
        candidates = self.many(count=30)
        items = group.build_items(candidates=candidates, max_items=9, max_examples=5, model=None)
        self.assertLessEqual(len(items), 9)
        self.assertEqual(sum(len(item.members) for item in items), 30)       # 잃어버린 행 없음
        self.assertTrue(all(len(item.examples) <= 5 for item in items))
        self.assertEqual(items[0].item_id, "5-01")

    def test_with_model(self):
        candidates = self.many(count=12)
        model = FakeModel(choose=lambda prompt, numbers: ("2", 0.7), names=[{"name": "안 쓰는 묶음"}, {"name": "쓰는 묶음", "description": "설명"}])
        items = group.build_items(candidates=candidates, max_items=9, max_examples=5, model=model)
        self.assertEqual([item.name for item in items], ["쓰는 묶음"])       # 원문 행이 없는 묶음은 버림
        self.assertEqual(len(items[0].members), 12)

    def test_bad_model_answer_falls_back(self):
        items = group.build_items(candidates=self.many(count=12), max_items=9, max_examples=5, model=FakeModel(names=[]))
        self.assertTrue(items)
        self.assertLessEqual(len(items), 9)

    def test_multi_number_in_both(self):
        candidates = segment.split_candidates(doc=sample_document())["candidates"]
        items = group.build_items(candidates=candidates, max_items=9, max_examples=5, model=None)
        numbers = [item.number for item in items for member, _ in item.members if member.target_text == "위원회 회의 녹음파일"]
        self.assertEqual(numbers, [5, 6])

    def test_example_text_cleaned(self):
        self.assertEqual(group.clean_example("(확정 전) 업무계획 [’19년 제18차 정보공개심의회] ※ 확정 뒤 공개"), "(확정 전) 업무계획")


    #------------------------------------------------------------------
    # 모델이 지은 이름에 섞인 한자(중국어)는 떼어 냄
    #------------------------------------------------------------------
    def test_hanja_is_removed_from_names(self):
        model = FakeModel(names=[{"name": "의료·건강 관련个人隐私", "description": "个人 정보"}], choose=lambda p, n: ("1", 0.9))
        items = group.build_items(candidates=self.many(count=3), max_items=9, max_examples=5, model=model)
        self.assertEqual((items[0].name, items[0].description), ("의료·건강 관련", "정보"))


#######################################################################################################
# 명령 전체 · 승인 (FR-006 ~ FR-009)
#######################################################################################################
class CommandTest(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = os.path.realpath(self.temp.name)
        self.out_dir = os.path.join(self.root, "agency")
        self.source = os.path.join(self.root, "규정.pdf")
        with open(self.source, "wb") as source_file:
            source_file.write(b"fake pdf")
        self.settings = {"SECURITY": {"ALLOWED_LOCAL_DIRS": [self.root]}, "AGENCY_CRITERIA": {"MAX_CHOICES": 10},
                         "CRITERIA_DRAFT": {"ASSIGN_MODE": "rule_only", "OUT_DIR": self.out_dir, "WORK_DIR": os.path.join(self.root, "work")}}

    def run_tool(self, *arguments, doc=None):
        output = io.StringIO()
        with mock.patch.object(criteria_draft, "load_settings", return_value=self.settings), \
                mock.patch.object(criteria_draft, "read_document", return_value=doc or sample_document()), redirect_stdout(output):
            code = criteria_draft.main(list(arguments))
        return code, output.getvalue()

    def make(self, agency:str="busan", doc=None):
        return self.run_tool("--agency", agency, "--name", "부산광역시", "--source", self.source, "--source-version", "2026-03-01", doc=doc)

    def review_rows(self, name:str="busan") -> list:
        with open(os.path.join(self.root, "work", f"{name}_review.csv"), encoding="utf-8-sig", newline="") as review_file:
            return list(csv.DictReader(review_file))

    def write_review(self, rows:list, name:str="busan"):
        with open(os.path.join(self.root, "work", f"{name}_review.csv"), "w", encoding="utf-8-sig", newline="") as review_file:
            table_writer = csv.DictWriter(review_file, fieldnames=list(rows[0]))
            table_writer.writeheader()
            table_writer.writerows(rows)

    def test_draft_made_and_not_loaded(self):
        code, output = self.make()
        self.assertEqual(code, 0, output)
        path = os.path.join(self.out_dir, "busan.draft.yaml")
        text = open(path, encoding="utf-8").read()
        self.assertIn("승인 전", text)
        self.assertIn("sha256", text)
        self.assertNotIn("DEFAULT_GRADE", text)
        self.assertEqual(load_agency_dir(folder=self.out_dir), ({}, {}))       # 서버는 읽지 않음, 오류도 아님 (FR-008)
        data = writer.read_draft(path)
        for entries in data["ITEMS"].values():
            for entry in entries:
                self.assertTrue(entry["SOURCE_SPAN"])
        rows = self.review_rows()
        self.assertEqual(sum(1 for row in rows if row["kind"] == "row" and row["status"] == "unassigned"), 1)
        self.assertEqual(sum(1 for row in rows if row["status"] == "multi"), 2)  # 두 호에 한 줄씩

    def test_same_name_not_overwritten(self):
        self.make()
        approved = os.path.join(self.out_dir, "busan.yaml")
        with open(approved, "w", encoding="utf-8") as approved_file:
            approved_file.write("손으로 만든 승인본")
        self.make()
        self.assertTrue(os.path.exists(os.path.join(self.out_dir, "busan-2.draft.yaml")))
        self.assertTrue(os.path.exists(os.path.join(self.root, "work", "busan-2_review.csv")))
        self.assertEqual(open(approved, encoding="utf-8").read(), "손으로 만든 승인본")

    def test_refused_inputs(self):
        self.assertEqual(self.make(agency="Busan!")[0], 2)
        self.assertEqual(self.run_tool("--agency", "busan", "--name", "x", "--source", "/etc/hosts")[0], 2)
        self.assertEqual(self.run_tool("--agency", "busan", "--name", "x", "--source", os.path.join(self.root, "없음.pdf"))[0], 2)
        code, output = self.make(doc=document([text_block("표지")]))
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.out_dir) and os.listdir(self.out_dir))

    def test_dry_run_writes_nothing(self):
        code, _ = self.run_tool("--agency", "busan", "--name", "부산", "--source", self.source, "--dry-run")
        self.assertEqual(code, 0)
        self.assertFalse(os.path.exists(os.path.join(self.out_dir, "busan.draft.yaml")))

    def test_model_down(self):
        self.settings["CRITERIA_DRAFT"].update({"ASSIGN_MODE": "rule_then_llm", "LLM_BASE_URL": "http://127.0.0.1:9", "LLM_MODEL": "m"})
        self.assertEqual(self.make()[0], 3)
        self.settings["CRITERIA_DRAFT"]["LLM_BASE_URL"] = "http://8.8.8.8"
        self.assertEqual(self.make()[0], 2)

    def test_approve_applies_review(self):
        self.make()
        rows = self.review_rows()
        dropped_item = next(row for row in rows if row["kind"] == "item" and row["item_id"].startswith("5-"))
        edited_item = next(row for row in rows if row["kind"] == "item" and row["item_id"].startswith("6-"))
        dropped_item["action"] = "drop"
        edited_item["name"] = "사람이 고친 이름"
        edited_item["grade"] = "S"
        moved = next(row for row in rows if row["kind"] == "row" and row["status"] == "unassigned")
        moved["item_id"] = edited_item["item_id"]                              # 미배정 행을 사람이 배정
        self.write_review(rows)
        code, output = self.run_tool("--approve", "busan")
        self.assertEqual(code, 0, output)
        path = os.path.join(self.out_dir, "busan.yaml")
        criteria, error = load_agency_file(path=path)
        self.assertEqual(error, "")
        ids = [item.item_id for items in criteria.items.values() for item in items]
        self.assertNotIn(dropped_item["item_id"], ids)
        chosen = next(item for item in criteria.items["6"] if item.item_id == edited_item["item_id"])
        self.assertEqual((chosen.name, chosen.default_grade), ("사람이 고친 이름", "S"))
        text = open(path, encoding="utf-8").read()
        self.assertIn("승인 일시", text)
        self.assertIn("초안 sha256", text)
        self.assertNotIn("승인 전", text)
        self.assertIn("근거를 적지 않은 새 항목", text)
        self.assertEqual(list(load_agency_dir(folder=self.out_dir)[0]), ["busan"])

    def test_approve_drops_row(self):
        self.make()
        rows = self.review_rows()
        for row in rows:
            if row["kind"] == "row" and row["target_text"] == "휴가 사유":
                row["action"] = "drop"
        self.write_review(rows)
        self.assertEqual(self.run_tool("--approve", "busan")[0], 0)
        self.assertNotIn("휴가 사유", open(os.path.join(self.out_dir, "busan.yaml"), encoding="utf-8").read())

    def test_approve_refusals(self):
        self.assertEqual(self.run_tool("--approve", "busan")[0], 2)            # 초안 없음
        self.make()
        rows = self.review_rows()
        rows[-1]["action"] = "지움"
        self.write_review(rows)
        self.assertEqual(self.run_tool("--approve", "busan")[0], 2)            # 모르는 action
        rows[-1]["action"] = ""
        self.write_review(rows)
        self.assertEqual(self.run_tool("--approve", "busan")[0], 0)
        before = open(os.path.join(self.out_dir, "busan.yaml"), encoding="utf-8").read()
        code, output = self.run_tool("--approve", "busan")                     # 승인본이 이미 있음
        self.assertEqual(code, 2)
        self.assertIn("busan_v2", output)
        self.assertEqual(open(os.path.join(self.out_dir, "busan.yaml"), encoding="utf-8").read(), before)
        self.assertEqual(self.run_tool("--approve", "busan", "--as", "busan_v2")[0], 0)
        self.assertEqual(sorted(load_agency_dir(folder=self.out_dir)[0]), ["busan", "busan_v2"])

    def test_approve_other_review_file_refused(self):   # 다른 초안의 검토표를 잘못 준 경우
        self.make()
        rows = self.review_rows()
        for row in rows:
            row["draft_sha12"] = "0" * 12
        self.write_review(rows)
        self.assertEqual(self.run_tool("--approve", "busan")[0], 2)

    def test_review_formula_is_neutralised(self):   # 엑셀이 원문을 수식으로 실행하지 않게
        doc = document([table([HEADER, ["과", "일", "=HYPERLINK(1) 단가 정보", "제7호", ""]])])
        self.make(doc=doc)
        row = next(row for row in self.review_rows() if row["kind"] == "row")
        self.assertTrue(row["target_text"].startswith("'="))
        self.assertEqual(self.run_tool("--approve", "busan")[0], 0)
        criteria, _ = load_agency_file(path=os.path.join(self.out_dir, "busan.yaml"))
        self.assertTrue(criteria.items["7"][0].examples[0].startswith("=HYPERLINK"))

    #------------------------------------------------------------------
    # 채점 (FR-010)
    #------------------------------------------------------------------
    def test_scoring(self):
        self.make()
        gold = [{"page": 1, "target": "불시 감사 계획", "numbers": [5]}, {"page": 1, "target": "감사 문답서 및 확인서", "numbers": [5]},
                {"page": 1, "target": "위원회 회의 녹음파일", "numbers": [5]},           # 호가 하나 더 붙음 → 틀림
                {"page": 1, "target": "빠뜨린 행", "numbers": [3]}]
        reference = {"5": [{"ID": "5-01", "NAME": "감사", "EXAMPLES": ["불시 감사계획", "없는 예시 가나다"]}]}
        summary = criteria_draft_eval.score(draft=writer.read_draft(os.path.join(self.out_dir, "busan.draft.yaml")),
                                            review_rows=self.review_rows(), gold_rows=gold, reference_items=reference, doc=sample_document())
        self.assertEqual(summary["assign_acc"], 0.5)
        self.assertEqual(summary["missing_rows"], 1)
        self.assertEqual(summary["extra_rows"], 0)
        self.assertEqual(summary["example_recall"], 0.5)
        self.assertEqual((summary["unsupported_items"], summary["span_valid_rate"]), (0, 1.0))

    def test_scoring_finds_unsupported(self):
        self.make()
        draft = writer.read_draft(os.path.join(self.out_dir, "busan.draft.yaml"))
        entries = draft["ITEMS"]["5"]
        entries[0]["SOURCE_SPAN"][0]["quote"] = "지어낸 인용"
        entries.append({"ID": "5-99", "NAME": "근거 없음", "SOURCE_SPAN": []})
        summary = criteria_draft_eval.score(draft=draft, review_rows=self.review_rows(), gold_rows=[], reference_items={}, doc=sample_document())
        self.assertEqual(summary["unsupported_items"], 2)
        self.assertLess(summary["span_valid_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
