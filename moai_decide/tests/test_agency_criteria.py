#----------------------------------------------------------------------
# MD-016 기관 비공개 세부기준 오버레이 단위 시험 — VLM · LLM 없이 가짜 응답으로
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_agency_criteria -v
# - 출처 : specs/MD-016-agency-criteria-overlay (tasks T004 · T006 · T008 · T009 · T014 · T016 · T019 · T022)
#----------------------------------------------------------------------
# 다루는 것 :
#   1) 파일 읽기 · 검사 (호 키 1~8, ID 중복 · 접두, 기본 등급 값, 깨진 파일은 그 기관만 거부, 보기 상한 초과 호만 건너뜀)
#   2) 정책 지문 (1바이트 변경 → 묶음 지문 변경, components_for, 등록 안 된 파일 경고에서 빠짐)
#   3) 세부항목 매칭 (matched · 문턱 미만 none · '해당 없음' none · 세부항목 없는 호 skipped · O 미호출 · VLM 오류 error)
#   4) 서버 흐름 (켬/끔 label · probs 동일 SC-002, 근거 필드 · 문장, 적용 구성 요소, 저장 컬럼 · 통계, 다시 읽기 409)
#   5) 트리아지 agency_criteria_mismatch, US2 본 판정 요약 주입 (끔이면 메시지 동일)
#----------------------------------------------------------------------

import copy
import math
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException                                        # noqa: E402

import src.server.app as app_module                                      # noqa: E402
import src.server.result_store as result_store_module                    # noqa: E402
from src.classifier import item_estimator                                # noqa: E402
from src.classifier import llm_classifier                                # noqa: E402
from src.classifier.item_estimator import (                              # noqa: E402
    ItemEstimator, apply_item_estimate, criteria_detail_sentence, criteria_rationale_fields)
from src.policy.agency_criteria import AgencyCriteria, CriteriaItem, load_agency_dir, load_agency_file   # noqa: E402
from src.policy.policy_loader import load_policy                         # noqa: E402
from src.policy.policy_version import PolicyRegistry                     # noqa: E402
from src.server.schemas import ClassifyRequest, Status                   # noqa: E402
from src.server.triage import (                                          # noqa: E402
    DEFAULT_TRIAGE_SETTINGS, REASON_AGENCY_CRITERIA_MISMATCH, REVIEW_REASONS_BY_RISK, decide_review_status)

POLICY_PATH = os.path.join(PROJECT_ROOT, "config", "cso_policy.yaml")
SEOUL_PATH = os.path.join(PROJECT_ROOT, "config", "agency_criteria", "seoul.yaml")
NO_SAMPLE_TRIAGE = dict(DEFAULT_TRIAGE_SETTINGS)
NO_SAMPLE_TRIAGE["SAMPLE_RATE"] = 0.0

# 시험용 작은 기관 파일 (5 · 6호만, 6-02 에 기본 등급 C)
SMALL_AGENCY_YAML = """
AGENCY: testcity
NAME: "시험시"
SOURCE: "시험시 비공개 세부기준"
SOURCE_VERSION: "2026-01-01"
ITEMS:
  "5":
    - ID: "5-01"
      NAME: "감사 계획"
      EXAMPLES: ["불시 감사계획"]
  "6":
    - ID: "6-01"
      NAME: "개인 연락처"
      DESCRIPTION: "개인 휴대전화 · 주소"
      EXAMPLES: ["휴대전화번호", "자택 주소", "전자우편", "네 번째 예시는 보기에서 빠짐"]
    - ID: "6-02"
      NAME: "징계 기록"
      DEFAULT_GRADE: "C"
"""


#------------------------------------------------------------------
# 가짜 VLM 응답 => 첫 토큰 후보표 {토큰: 확률}
#------------------------------------------------------------------
def fake_response(token_probs:dict) -> dict:
    top:list = []
    for token, prob in token_probs.items():
        top.append({"token": token, "logprob": math.log(prob)})
    # 후보표에 없는 보기는 '후보표의 가장 낮은 값' 으로 채워지므로 (score() 규칙) 아주 낮은 엉뚱한 토큰을 하나 넣어 둠
    top.append({"token": "Z", "logprob": math.log(0.0001)})
    return {"choices": [{"logprobs": {"content": [{"token": top[0]["token"], "top_logprobs": top}]}}]}


#------------------------------------------------------------------
# 가짜 VLM : 세부항목 질문이면 criteria_probs, 호 질문이면 item_probs 로 답함 (부른 횟수 셈)
#------------------------------------------------------------------
class FakeVlm:
    def __init__(self, item_probs:dict, criteria_probs:dict, criteria_error:bool=False):
        self.item_probs = item_probs
        self.criteria_probs = criteria_probs
        self.criteria_error = criteria_error
        self.item_calls = 0
        self.criteria_calls = 0
        self.prompts:list = []

    def __call__(self, url, body, timeout):
        user_content = body["messages"][1]["content"]
        if isinstance(user_content, list):
            user_content = user_content[0]["text"]
        self.prompts.append(user_content)
        if "세부항목을 하나 고르라" in user_content:
            self.criteria_calls += 1
            if self.criteria_error:
                raise RuntimeError("가짜 VLM 시간 초과")
            return fake_response(self.criteria_probs)
        self.item_calls += 1
        return fake_response(self.item_probs)


def write_text(path:str, text:str):
    with open(path, "w", encoding="utf-8") as output_file:
        output_file.write(text)


#######################################################################################################
# 1) 파일 읽기 · 검사 (T004)
#######################################################################################################
class AgencyFileTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="md016_file_")

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _write(self, name:str, text:str) -> str:
        path = os.path.join(self.work_dir, name)
        write_text(path, text)
        return path

    def test_seoul_sample_loads(self):
        criteria, error = load_agency_file(SEOUL_PATH)
        self.assertEqual(error, "")
        self.assertEqual(criteria.key, "seoul")
        self.assertEqual(criteria.source_version, "2026-06-25")
        counts = criteria.item_counts()
        self.assertEqual(sorted(counts), ["1", "2", "3", "4", "5", "6", "7", "8"])
        for number, item_count in counts.items():
            self.assertLessEqual(item_count, 9, f"{number}호 보기 상한")
        self.assertEqual(criteria.over_limit_numbers, [])
        self.assertTrue(criteria.fingerprint.startswith("sha256:"))
        self.assertEqual(criteria.find("seoul:6-03").name, "징계 · 범죄 기록")
        self.assertEqual(criteria.find("6-03").item_number, "6")
        self.assertIsNone(criteria.find("seoul:9-01"))

    def test_choices_are_renumbered_from_one(self):
        path = self._write("testcity.yaml", SMALL_AGENCY_YAML)
        criteria, error = load_agency_file(path)
        self.assertEqual(error, "")
        choices = criteria.choices_for("6")
        self.assertEqual([number for number, _ in choices], ["1", "2"])
        self.assertEqual(choices[1][1].item_id, "6-02")
        self.assertEqual(criteria.choices_for("7"), [])
        # 보기 글 : 설명 + 예시 앞 3개만
        choice_text = choices[0][1].choice_text()
        self.assertIn("개인 휴대전화 · 주소", choice_text)
        self.assertIn("전자우편", choice_text)
        self.assertNotIn("네 번째", choice_text)
        self.assertEqual(criteria.find("6-02").default_grade, "C")

    def test_invalid_files_are_rejected(self):
        broken_cases = {
            "bad_number": SMALL_AGENCY_YAML.replace('"5":', '"9":'),                       # 호 키 1~8 아님
            "dup_id": SMALL_AGENCY_YAML.replace('ID: "6-02"', 'ID: "6-01"'),              # ID 중복
            "bad_prefix": SMALL_AGENCY_YAML.replace('ID: "5-01"', 'ID: "6-09"'),          # 호와 다른 접두
            "bad_grade": SMALL_AGENCY_YAML.replace('DEFAULT_GRADE: "C"', 'DEFAULT_GRADE: "X"'),
            "no_name": SMALL_AGENCY_YAML.replace('NAME: "감사 계획"', 'NAME: ""'),
            "yaml_error": "AGENCY: [깨짐",
        }
        for case_name, text in broken_cases.items():
            key = case_name
            path = self._write(f"{key}.yaml", text.replace("AGENCY: testcity", f"AGENCY: {key}"))
            criteria, error = load_agency_file(path)
            self.assertIsNone(criteria, case_name)
            self.assertNotEqual(error, "", case_name)
        # AGENCY 와 파일 이름이 다르면 거부
        path = self._write("other.yaml", SMALL_AGENCY_YAML)
        criteria, error = load_agency_file(path)
        self.assertIsNone(criteria)
        self.assertIn("파일 이름", error)
        # 파일 이름에 대문자 · 점 등 (기관 키 규칙 위반)
        path = self._write("Bad-Name.yaml", SMALL_AGENCY_YAML)
        self.assertIsNone(load_agency_file(path)[0])

    def test_dir_keeps_good_agencies_when_one_is_broken(self):
        self._write("testcity.yaml", SMALL_AGENCY_YAML)
        self._write("broken.yaml", "AGENCY: broken\nITEMS: {\"0\": []}\n")
        self._write("README.md", "설명서는 읽지 않음")
        self._write(".hidden.yaml", SMALL_AGENCY_YAML)
        os.makedirs(os.path.join(self.work_dir, "sub"))
        self._write(os.path.join("sub", "testcity.yaml"), SMALL_AGENCY_YAML)          # 하위 폴더 무시
        os.symlink(SEOUL_PATH, os.path.join(self.work_dir, "seoul.yaml"))            # 심볼릭 링크 무시
        agencies, errors = load_agency_dir(self.work_dir)
        self.assertEqual(sorted(agencies), ["testcity"])
        self.assertEqual(sorted(errors), ["broken.yaml"])

    def test_over_limit_item_is_skipped_but_file_loads(self):
        lines:list = ["AGENCY: big", "NAME: 큰시", "ITEMS:", '  "6":']
        for index in range(1, 11):   # 10개 > 상한 9
            lines.append(f'    - {{ID: "6-{index:02d}", NAME: "항목 {index}"}}')
        lines.append('  "5":')
        lines.append('    - {ID: "5-01", NAME: "감사"}')
        path = self._write("big.yaml", "\n".join(lines) + "\n")
        criteria, error = load_agency_file(path, max_choices=10)
        self.assertEqual(error, "")
        self.assertEqual(criteria.over_limit_numbers, ["6"])
        self.assertEqual(criteria.choices_for("6"), [])
        self.assertEqual(len(criteria.choices_for("5")), 1)
        self.assertTrue(criteria.warnings)

    def test_missing_dir(self):
        agencies, errors = load_agency_dir(os.path.join(self.work_dir, "없는폴더"))
        self.assertEqual(agencies, {})
        self.assertTrue(errors)


#######################################################################################################
# 2) 정책 지문 (T006 · T022 일부)
#######################################################################################################
class AgencyFingerprintTest(unittest.TestCase):

    def test_one_byte_change_changes_bundle_version(self):
        work_dir = tempfile.mkdtemp(prefix="md016_fp_")
        try:
            path = os.path.join(work_dir, "testcity.yaml")
            write_text(path, SMALL_AGENCY_YAML)
            registry = PolicyRegistry()
            registry.register_settings(name="triage", values={"A": 1})
            before_version = registry.version
            registry.register_file(name="agency_criteria:testcity", path=path)
            with_agency_version = registry.version
            self.assertNotEqual(before_version, with_agency_version)
            # 1바이트(주석 한 글자) 바꾸면 묶음 지문이 바뀜
            write_text(path, SMALL_AGENCY_YAML + "#")
            registry.register_file(name="agency_criteria:testcity", path=path)
            self.assertNotEqual(with_agency_version, registry.version)
            components = registry.components_for(["agency_criteria:testcity"])
            self.assertEqual(list(components), ["agency_criteria:testcity"])
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def test_agency_files_are_not_reported_as_unregistered(self):
        # 등록 안 된 정책 파일 경고는 config/ 바로 아래만 보므로 agency_criteria/ 하위 파일은 경고에 안 나옴
        for missing_path in app_module._unregistered_policy_files():
            self.assertNotIn("agency_criteria", missing_path)


#######################################################################################################
# 3) 세부항목 매칭 (T008)
#######################################################################################################
class CriteriaMatchTest(unittest.TestCase):

    def setUp(self):
        self.policy, error = load_policy(POLICY_PATH)
        self.assertEqual(error, 0)
        self.work_dir = tempfile.mkdtemp(prefix="md016_match_")
        path = os.path.join(self.work_dir, "testcity.yaml")
        write_text(path, SMALL_AGENCY_YAML)
        self.criteria, _ = load_agency_file(path)
        self.estimator = ItemEstimator(policy=self.policy, vlm_base_url="http://fake:8085", vlm_model="fake-model")
        self.estimator.set_agency_criteria(self.criteria, settings={"MIN_PROB": 0.4})

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _estimate(self, fake_vlm:FakeVlm, grade:str="secure") -> dict:
        with mock.patch.object(item_estimator, "_post", side_effect=fake_vlm):
            return self.estimator.estimate(grade=grade, text="직원 휴대전화 명단", kind="문서")

    def test_matched_top_item(self):
        fake_vlm = FakeVlm(item_probs={"6": 0.9, "5": 0.05}, criteria_probs={"1": 0.7, " 1": 0.1, "2": 0.1, "0": 0.05})
        estimate = self._estimate(fake_vlm)
        self.assertEqual(estimate["top_item"], "6")
        match = estimate["criteria"]
        self.assertEqual(match["status"], "matched")
        self.assertEqual(match["criteria_id"], "testcity:6-01")
        self.assertEqual(match["name"], "개인 연락처")
        self.assertAlmostEqual(match["prob"], 0.8 / 0.9501, places=3)   # '1' · ' 1' 합침, 보기 3개 합으로 정규화
        self.assertEqual(fake_vlm.criteria_calls, 1)
        # 세부항목 질문 프롬프트 : '0: 해당 없음' + 6호 세부항목만
        criteria_prompt = fake_vlm.prompts[1]
        self.assertIn("0: 해당 없음", criteria_prompt)
        self.assertIn("2: 징계 기록", criteria_prompt)
        self.assertNotIn("감사 계획", criteria_prompt)
        self.assertTrue(criteria_prompt.endswith("Answer with one number (0/1/2):"))
        # 근거 필드 · 문장
        fields = criteria_rationale_fields(estimate)
        self.assertEqual(fields["agency"], "testcity")
        self.assertEqual(fields["criteria_id"], "testcity:6-01")
        self.assertEqual(fields["criteria_status"], "matched")
        primary_reason, detail, estimated_item, _ = apply_item_estimate("주 근거", "상세", estimate)
        self.assertEqual(estimated_item, "6")
        self.assertIn("시험시 세부기준 6-01 '개인 연락처'", detail)

    def test_below_threshold_is_none(self):
        fake_vlm = FakeVlm(item_probs={"6": 0.9}, criteria_probs={"1": 0.35, "2": 0.33, "0": 0.32})
        match = self._estimate(fake_vlm)["criteria"]
        self.assertEqual(match["status"], "none")
        self.assertEqual(match["criteria_id"], "")
        self.assertIn("기관 세부기준 매칭 없음", criteria_detail_sentence(match))
        self.assertIn("문턱 미만", criteria_detail_sentence(match))
        self.assertEqual(criteria_rationale_fields({"criteria": match})["criteria_id"], "")

    def test_none_choice_top_is_none(self):
        fake_vlm = FakeVlm(item_probs={"6": 0.9}, criteria_probs={"0": 0.8, "1": 0.1, "2": 0.1})
        match = self._estimate(fake_vlm)["criteria"]
        self.assertEqual(match["status"], "none")
        self.assertIn("해당 없음", criteria_detail_sentence(match))

    def test_item_without_criteria_is_skipped_without_vlm_call(self):
        fake_vlm = FakeVlm(item_probs={"7": 0.9, "6": 0.05}, criteria_probs={"1": 0.9})
        estimate = self._estimate(fake_vlm)
        self.assertEqual(estimate["top_item"], "7")
        self.assertEqual(estimate["criteria"]["status"], "skipped")
        self.assertEqual(fake_vlm.criteria_calls, 0)
        primary_reason, detail, _, _ = apply_item_estimate("주", "상세", estimate)
        self.assertIn("기관 세부기준 매칭 없음 (7호에 시험시 세부항목이 없음)", detail)

    def test_open_grade_makes_no_call(self):
        fake_vlm = FakeVlm(item_probs={"6": 0.9}, criteria_probs={"1": 0.9})
        estimate = self._estimate(fake_vlm, grade="open")
        self.assertEqual(estimate["status"], "skipped")
        self.assertNotIn("criteria", estimate)
        self.assertEqual(fake_vlm.item_calls + fake_vlm.criteria_calls, 0)
        self.assertEqual(criteria_rationale_fields(estimate), {})

    def test_vlm_error_only_fails_criteria(self):
        fake_vlm = FakeVlm(item_probs={"6": 0.9}, criteria_probs={}, criteria_error=True)
        estimate = self._estimate(fake_vlm)
        self.assertEqual(estimate["status"], "success")             # 호 추정은 정상
        self.assertEqual(estimate["criteria"]["status"], "error")
        primary_reason, detail, estimated_item, _ = apply_item_estimate("주", "상세", estimate)
        self.assertEqual(estimated_item, "6")
        self.assertIn("기관 세부기준 매칭 실패", detail)

    def test_without_agency_estimate_is_unchanged(self):
        self.estimator.set_agency_criteria(None)
        fake_vlm = FakeVlm(item_probs={"6": 0.9}, criteria_probs={"1": 0.9})
        estimate = self._estimate(fake_vlm)
        self.assertNotIn("criteria", estimate)
        self.assertEqual(fake_vlm.criteria_calls, 0)

    def test_inject_item_adds_hint_only_when_on(self):
        prompt_off, _ = self.estimator.build_prompt(grade="secure", text="x", kind="문서")
        self.assertNotIn("시험시 세부기준", prompt_off)
        self.estimator.set_agency_criteria(self.criteria, settings={"INJECT_ITEM": True})
        prompt_on, _ = self.estimator.build_prompt(grade="secure", text="x", kind="문서")
        self.assertIn("[시험시 세부기준: 개인 연락처 / 징계 기록]", prompt_on)

    def test_default_grade_is_reported(self):
        fake_vlm = FakeVlm(item_probs={"6": 0.9}, criteria_probs={"2": 0.9, "0": 0.05})
        fields = criteria_rationale_fields(self._estimate(fake_vlm))
        self.assertEqual(fields["criteria_id"], "testcity:6-02")
        self.assertEqual(fields["criteria_default_grade"], "C")


#######################################################################################################
# 4) 트리아지 agency_criteria_mismatch (T014)
#######################################################################################################
class CriteriaTriageTest(unittest.TestCase):

    def test_mismatch_needs_review_without_grade_change(self):
        probs = {"critical": 0.01, "secure": 0.97, "open": 0.02}
        review = decide_review_status(code="S", probs=probs, request_id="r1", triage_settings=NO_SAMPLE_TRIAGE,
                                      criteria_grade="C")
        self.assertEqual(review["review_status"], "needs_review")
        self.assertEqual(review["review_reason"], REASON_AGENCY_CRITERIA_MISMATCH)
        self.assertEqual(review["provisional_grade"], "S")            # 등급 · 잠정 등급은 그대로 (검토 신호만)
        self.assertIn(REASON_AGENCY_CRITERIA_MISMATCH, REVIEW_REASONS_BY_RISK)

    def test_same_grade_or_none_is_auto(self):
        probs = {"critical": 0.01, "secure": 0.97, "open": 0.02}
        for criteria_grade in ["S", None, ""]:
            review = decide_review_status(code="S", probs=probs, request_id="r1", triage_settings=NO_SAMPLE_TRIAGE,
                                          criteria_grade=criteria_grade)
            self.assertEqual(review["review_status"], "auto_confirmed", criteria_grade)

    def test_can_be_turned_off(self):
        settings = dict(NO_SAMPLE_TRIAGE)
        settings["REVIEW_AGENCY_CRITERIA_MISMATCH"] = False
        probs = {"critical": 0.01, "secure": 0.97, "open": 0.02}
        review = decide_review_status(code="S", probs=probs, request_id="r1", triage_settings=settings, criteria_grade="C")
        self.assertEqual(review["review_status"], "auto_confirmed")


#######################################################################################################
# 5) US2 본 판정 요약 주입 (T016)
#######################################################################################################
class CsoInjectTest(unittest.TestCase):

    def setUp(self):
        self.policy, _ = load_policy(POLICY_PATH)
        self.seoul, _ = load_agency_file(SEOUL_PATH)

    def tearDown(self):
        llm_classifier.set_cso_agency_summary(None)

    def test_off_keeps_messages_identical(self):
        before = llm_classifier.build_cso_messages(policy=self.policy, text="본문")
        llm_classifier.set_cso_agency_summary(None)
        after = llm_classifier.build_cso_messages(policy=self.policy, text="본문")
        self.assertEqual(before, after)
        self.assertNotIn("세부기준", after[1]["content"])

    def test_on_appends_summary_to_c_and_s_options(self):
        summary_by_grade:dict = {}
        for grade_name in ["critical", "secure"]:
            summary, warning = self.seoul.cso_summary(grade=grade_name, max_chars=2000)
            self.assertEqual(warning, "")
            summary_by_grade[grade_name] = summary
        llm_classifier.set_cso_agency_summary(summary_by_grade)
        content = llm_classifier.build_cso_messages(policy=self.policy, text="본문")[1]["content"]
        option_lines = [line for line in content.splitlines() if line[:3] in ("A. ", "B. ", "C. ")]
        self.assertIn("[서울특별시 세부기준] 1호:", option_lines[0])
        self.assertIn("[서울특별시 세부기준] 5호:", option_lines[1])
        self.assertNotIn("세부기준", option_lines[2])                     # 공개(O) 보기는 그대로
        self.assertTrue(content.endswith("Answer with one letter (A/B/C):"))

    def test_summary_shrinks_then_cuts(self):
        full, warning = self.seoul.cso_summary(grade="secure", max_chars=5000)
        self.assertIn("(예:", full)
        names_only, warning = self.seoul.cso_summary(grade="secure", max_chars=len(full) - 1)
        self.assertEqual(warning, "")
        self.assertNotIn("(예:", names_only)
        cut, warning = self.seoul.cso_summary(grade="secure", max_chars=100)
        self.assertEqual(len(cut), 100)
        self.assertIn("앞 100자만", warning)
        self.assertEqual(self.seoul.cso_summary(grade="open", max_chars=100), ("", ""))


#######################################################################################################
# 6) 서버 흐름 (T009 · T012 · T013 · T019 · T021) — 서버 함수를 직접 부름 (test_container 와 같은 방식)
#######################################################################################################
class FakeClassifier:
    model = "fake-model"

    def classify_with_rationale(self, text:str):
        probs = {"critical": 0.02, "secure": 0.93, "open": 0.05}
        return {"grade": "secure", "code": "S", "confidence": 0.93, "probs": probs,
                "rationale": {"primary_reason": "Secure 등급 — 5~8호 범위 (세부 호수는 판정하지 않음)",
                              "detail": "가짜 판정", "policy_item": "5~8", "keywords": []}}, 0


class AgencyServerFlowTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md016_api_"))
        self.agency_dir = os.path.join(self.work_dir, "agency_criteria")
        os.makedirs(self.agency_dir)
        shutil.copyfile(SEOUL_PATH, os.path.join(self.agency_dir, "seoul.yaml"))
        self.doc_path = os.path.join(self.work_dir, "인사평가.txt")
        write_text(self.doc_path, "2026년 하반기 직원 징계 심의 결과 — 홍길동 견책, 사유: 복무 위반. 본문을 충분히 길게 적습니다.")

        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "r.db")
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=self.db_path)

        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(NO_SAMPLE_TRIAGE)
        self.settings["BUSINESS_GRADE"] = {"ENABLED": False}
        self.settings["ASYNC"] = dict(self.settings.get("ASYNC") or {}, ENABLED=False)
        self.settings["AGENCY_CRITERIA"] = {"ENABLED": True, "DIR": self.agency_dir, "DEFAULT": "seoul",
                                            "MIN_PROB": 0.4, "MAX_CHOICES": 10, "INJECT_ITEM": False, "INJECT_CSO": False}
        app_module._load_settings = lambda: self.settings

        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = FakeClassifier()
        self.saved_selfcheck = app_module._g_llm_selfcheck
        app_module._g_llm_selfcheck = None
        self.saved_item_estimator = app_module._g_item_estimator
        policy, _ = load_policy(POLICY_PATH)
        app_module._g_item_estimator = ItemEstimator(policy=policy, vlm_base_url="http://fake:8085", vlm_model="fake-model")
        # 6호 1위 → 세부항목 3번(6-03 징계 · 범죄 기록) 1위
        self.fake_vlm = FakeVlm(item_probs={"6": 0.85, "5": 0.1}, criteria_probs={"3": 0.75, "2": 0.1, "0": 0.05})
        self.post_patch = mock.patch.object(item_estimator, "_post", side_effect=self.fake_vlm)
        self.post_patch.start()

    def tearDown(self):
        self.post_patch.stop()
        # 전역 정책 지문 · 추정기 · 요약을 원래대로 (꺼짐 설정으로 한 번 읽어 agency_criteria:* 를 지움)
        app_module._load_agency_criteria(settings={"AGENCY_CRITERIA": {"ENABLED": False}})
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_llm_selfcheck = self.saved_selfcheck
        app_module._g_item_estimator = self.saved_item_estimator
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _classify(self):
        return app_module.classify(ClassifyRequest(source_type="document", path=self.doc_path))

    def test_on_off_same_grade_and_rationale_fields(self):
        # 1) 끔
        self.settings["AGENCY_CRITERIA"]["ENABLED"] = False
        self.assertEqual(app_module._load_agency_criteria(settings=self.settings), "")
        response_off = self._classify()
        # 2) 켬
        self.settings["AGENCY_CRITERIA"]["ENABLED"] = True
        self.assertEqual(app_module._load_agency_criteria(settings=self.settings), "")
        response_on = self._classify()

        # SC-002 : label · code · probs · confidence 동일
        self.assertEqual(response_on.status, Status.SUCCESS)
        self.assertEqual(response_off.result.label, response_on.result.label)
        self.assertEqual(response_off.result.code, response_on.result.code)
        self.assertEqual(response_off.result.probs, response_on.result.probs)
        self.assertEqual(response_off.result.confidence, response_on.result.confidence)
        # 끔 : 근거 필드 빈 값
        self.assertEqual(response_off.result.rationale.criteria_id, "")
        self.assertEqual(response_off.result.rationale.criteria_status, "")
        self.assertNotIn("agency_criteria:seoul", response_off.result.processing.policy_components or {})
        # 켬 : 근거 필드 · 문장 · 적용 구성 요소
        rationale = response_on.result.rationale
        self.assertEqual(rationale.estimated_item, "6")
        self.assertEqual(rationale.agency, "seoul")
        self.assertEqual(rationale.criteria_id, "seoul:6-03")
        self.assertEqual(rationale.criteria_name, "징계 · 범죄 기록")
        self.assertEqual(rationale.criteria_status, "matched")
        self.assertIn("서울특별시 세부기준 6-03 '징계 · 범죄 기록'", rationale.detail)
        self.assertIn("agency_criteria:seoul", response_on.result.processing.policy_components)

        # 저장 컬럼 · 통계 (T013)
        connection = sqlite3.connect(self.db_path)
        try:
            rows = connection.execute("SELECT agency, criteria_id FROM classify_results ORDER BY id").fetchall()
        finally:
            connection.close()
        self.assertEqual(rows, [(None, None), ("seoul", "seoul:6-03")])
        statistics = result_store_module._g_result_store.get_statistics()
        self.assertEqual(statistics["by_criteria_id"], {"seoul:6-03": 1})

    def test_policy_version_has_component_and_agency_endpoint(self):
        app_module._load_agency_criteria(settings=self.settings)
        names = [component["name"] for component in app_module.get_policy_version()["components"]]
        self.assertIn("agency_criteria:seoul", names)
        info = app_module.get_agency_criteria(items=True)
        self.assertTrue(info["enabled"])
        self.assertEqual(info["in_use"], "seoul")
        self.assertEqual(info["agencies"][0]["item_counts"]["6"], 9)
        self.assertEqual(info["agencies"][0]["items"]["6"][2]["id"], "6-03")
        self.assertEqual(info["errors"], {})

    def test_reload_changes_fingerprint_and_bad_file_keeps_previous(self):
        app_module._load_agency_criteria(settings=self.settings)
        first_version = app_module.get_policy_version()["policy_version"]

        # 1) 1바이트 고친 뒤 다시 읽기 → 지문 바뀜 (SC-005)
        seoul_copy = os.path.join(self.agency_dir, "seoul.yaml")
        with open(seoul_copy, "a", encoding="utf-8") as append_file:
            append_file.write("#")
        reloaded = app_module.reload_business_grades()
        second_version = reloaded["policy_version"]
        self.assertNotEqual(first_version, second_version)

        # 2) 깨진 파일로 바꾸면 409 + 이전 기준 · 지문 유지 (FR-009)
        write_text(seoul_copy, "AGENCY: seoul\nITEMS: {\"6\": [{ID: \"6-01\"}]}\n")   # NAME 없음
        with self.assertRaises(HTTPException) as raised:
            app_module.reload_business_grades()
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("이전 기준 유지", raised.exception.detail)
        self.assertEqual(app_module.get_policy_version()["policy_version"], second_version)
        self.assertEqual(app_module._g_agency_criteria.key, "seoul")
        self.assertEqual(app_module._g_item_estimator.agency_criteria.item_counts()["6"], 9)
        # 이전 기준으로 분류는 계속 됨
        response = self._classify()
        self.assertEqual(response.result.rationale.criteria_id, "seoul:6-03")

    def test_missing_default_agency_disables_matching(self):
        self.settings["AGENCY_CRITERIA"]["DEFAULT"] = "../etc/passwd"
        error = app_module._load_agency_criteria(settings=self.settings)
        self.assertIn("DEFAULT 기관", error)
        self.assertIsNone(app_module._g_agency_criteria)
        response = self._classify()
        self.assertEqual(response.result.rationale.criteria_status, "")
        self.assertEqual(self.fake_vlm.criteria_calls, 0)

    def test_disabled_leaves_policy_version_unchanged(self):
        self.settings["AGENCY_CRITERIA"]["ENABLED"] = False
        app_module._load_agency_criteria(settings=self.settings)
        version_off = app_module.get_policy_version()["policy_version"]
        self.settings["AGENCY_CRITERIA"]["ENABLED"] = True
        app_module._load_agency_criteria(settings=self.settings)
        self.assertNotEqual(version_off, app_module.get_policy_version()["policy_version"])
        self.settings["AGENCY_CRITERIA"]["ENABLED"] = False
        app_module._load_agency_criteria(settings=self.settings)
        self.assertEqual(version_off, app_module.get_policy_version()["policy_version"])

    def test_mismatch_review_reason_saved(self):
        # 6-03 에 기본 등급 C 를 넣으면 S 판정 결과가 검토로 감 (등급은 S 그대로)
        seoul_copy = os.path.join(self.agency_dir, "seoul.yaml")
        with open(seoul_copy, encoding="utf-8") as source_file:
            text = source_file.read()
        text = text.replace('      NAME: "징계 · 범죄 기록"\n', '      NAME: "징계 · 범죄 기록"\n      DEFAULT_GRADE: "C"\n')
        write_text(seoul_copy, text)
        app_module._load_agency_criteria(settings=self.settings)
        self.settings["TRIAGE"]["ENABLED"] = True
        response = self._classify()
        self.assertEqual(response.result.code, "S")
        connection = sqlite3.connect(self.db_path)
        try:
            row = connection.execute("SELECT review_status, review_reason, code FROM classify_results").fetchone()
        finally:
            connection.close()
        self.assertEqual(row, ("needs_review", "agency_criteria_mismatch", "S"))


#######################################################################################################
# [bong][2026-12-23] MD-030 : 승인 전 초안(*.draft.yaml)은 읽지 않음
#######################################################################################################
class DraftFileSkipTest(unittest.TestCase):

    def test_draft_is_skipped_without_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "testcity.yaml"), "w", encoding="utf-8") as approved_file:
                approved_file.write(SMALL_AGENCY_YAML)
            before = load_agency_dir(folder=folder)
            for name in ("busan.draft.yaml", "testcity.draft.yaml", "busan-2.draft.yml"):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as draft_file:
                    draft_file.write("깨진: [초안")
            agencies, errors = load_agency_dir(folder=folder)
        self.assertEqual(list(agencies), ["testcity"])
        self.assertEqual(errors, {})
        self.assertEqual(agencies["testcity"].fingerprint, before[0]["testcity"].fingerprint)


if __name__ == "__main__":
    unittest.main()
