#----------------------------------------------------------------------
# moai_decide 트리아지 · 검토 API 시험 (MD-003) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_triage -v
# - 출처 : specs/MD-003-triage-review (US1~US4 수락 시나리오 · SC-001b · SC-002)
#----------------------------------------------------------------------
# 확인하는 것 :
#   TriageRuleTest   — US1 표 5개 예시 · 수락 시나리오 1~6 · 규칙 순서 · 잠정 등급 · C 0.9 이상 자동 확정(SC-001b)
#   SampleTest       — 표본 선택 재현성 · 1,000건 중 약 5% · 등급별 비율 (US4)
#   TransitionTest   — 확정 · 상향 · 하향(사유 필수 SC-002) · 승인 대기 · 승인 · 반려 규칙
#   TriageApiTest    — 분류 응답 · 저장의 review 필드, 대기 목록 필터 · 정렬, review · approve · history,
#                      사람 확정 보호(US3), /triage/stats, 라벨의 최종 등급, 옛 DB 마이그레이션
#----------------------------------------------------------------------

import copy
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.schemas import ClassifyRequest, ReviewRequest, ApproveRequest
from src.server.triage import (decide_review_status, is_sampled, validate_review_action, validate_approve_action,
                               DEFAULT_TRIAGE_SETTINGS)

# 시험 상수 : 스펙 예시와 같은 문턱 (문턱 0.9, margin 0.2, C 위험 0.10, S 위험 0.20), 표본 끔
BASE_SETTINGS = dict(DEFAULT_TRIAGE_SETTINGS)
BASE_SETTINGS["SAMPLE_RATE"] = 0.0
LABEL_SECRET = "triage-label-secret"


#------------------------------------------------------------------
# 확률 dict 만들기 (C, S, O 순서)
#------------------------------------------------------------------
def make_probs(c_prob:float, s_prob:float, o_prob:float) -> dict:
    return {"critical": c_prob, "secure": s_prob, "open": o_prob}


#------------------------------------------------------------------
# 판정 등급 = 확률이 가장 큰 등급
#------------------------------------------------------------------
def top_code(probs:dict) -> str:
    code_of_label = {"critical": "C", "secure": "S", "open": "O"}
    best_label = max(probs, key=lambda label: probs[label])
    return code_of_label[best_label]


#------------------------------------------------------------------
# 시험용 가짜 LLM 분류기 : 글 안의 'PROBS c s o' 를 그대로 확률로 씀 (없으면 O 0.97)
#------------------------------------------------------------------
class ProbFakeClassifier:
    model = "fake-model"

    def classify_with_rationale(self, text:str):
        probs = make_probs(0.01, 0.02, 0.97)
        for line in text.splitlines():
            if line.startswith("PROBS "):
                parts = line.split()
                probs = make_probs(float(parts[1]), float(parts[2]), float(parts[3]))
        code = top_code(probs)
        grade = {"C": "critical", "S": "secure", "O": "open"}[code]
        result = {
            "grade": grade, "code": code, "confidence": probs[grade], "probs": probs,
            "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "O", "keywords": []},
        }
        return result, 0


#######################################################################################################
# US1 판정 규칙
#######################################################################################################
class TriageRuleTest(unittest.TestCase):

    def _decide(self, probs:dict, settings:dict=None, request_id:str="req-rule") -> dict:
        if settings is None:
            settings = BASE_SETTINGS
        return decide_review_status(code=top_code(probs), probs=probs, request_id=request_id, triage_settings=settings)

    # 스펙 US1 예시 표 5줄
    def test_spec_example_table(self):
        cases = [
            ("회의록", make_probs(0.01, 0.02, 0.97), "auto_confirmed", None),
            ("작전계획", make_probs(0.95, 0.04, 0.01), "auto_confirmed", None),
            ("견적서", make_probs(0.15, 0.80, 0.05), "needs_review", "underclass_risk_c"),
            ("공지문", make_probs(0.05, 0.25, 0.70), "needs_review", "underclass_risk_s"),
            ("설계도", make_probs(0.55, 0.40, 0.05), "auto_confirmed", None),
        ]
        for name, probs, expected_status, expected_reason in cases:
            review = self._decide(probs)
            self.assertEqual(review["review_status"], expected_status, name)
            self.assertEqual(review["review_reason"], expected_reason, name)

    # 시나리오 1 : S 0.62, P(C) 0.05 → low_confidence
    def test_low_confidence(self):
        review = self._decide(make_probs(0.05, 0.62, 0.33))
        self.assertEqual(review["review_reason"], "low_confidence")
        self.assertEqual(review["provisional_grade"], "S")

    # 시나리오 2 : 확신은 문턱 위인데 1·2위 차가 작음 → low_margin (문턱을 0.5 로 낮춰야 성립)
    def test_low_margin(self):
        settings = dict(BASE_SETTINGS)
        settings["AUTO_CONFIRM_THRESHOLD"] = 0.5
        review = self._decide(make_probs(0.02, 0.55, 0.43), settings=settings)
        self.assertEqual(review["review_reason"], "low_margin")

    # 시나리오 3 · SC-001b : 기본 설정에서 C 0.9 이상은 늘 자동 확정 (표본 제외)
    def test_confident_c_never_reviewed(self):
        for c_prob in [0.9, 0.93, 0.95, 0.99]:
            for s_share in [0.0, 0.3, 0.7, 1.0]:
                rest = 1.0 - c_prob
                probs = make_probs(c_prob, rest * s_share, rest * (1 - s_share))
                self.assertEqual(self._decide(probs)["review_status"], "auto_confirmed", probs)

    # 시나리오 4 : S 0.80, P(C) 0.15 → 확신 문턱이 아래든 위든 underclass_risk_c
    def test_underclass_c_regardless_of_confidence(self):
        for auto_confirm in [0.5, 0.95]:
            settings = dict(BASE_SETTINGS)
            settings["AUTO_CONFIRM_THRESHOLD"] = auto_confirm
            review = self._decide(make_probs(0.15, 0.80, 0.05), settings=settings)
            self.assertEqual(review["review_reason"], "underclass_risk_c")
            self.assertEqual(review["provisional_grade"], "C")   # 잠정 등급은 높은 쪽

    # 시나리오 5 : O 0.70, P(S) 0.25 → underclass_risk_s, 잠정 S
    def test_underclass_s(self):
        review = self._decide(make_probs(0.05, 0.25, 0.70))
        self.assertEqual(review["review_reason"], "underclass_risk_s")
        self.assertEqual(review["provisional_grade"], "S")

    # O 판정인데 P(C) 가 문턱 이상이면 S 위험보다 C 위험이 먼저
    def test_o_with_c_risk_is_c_first(self):
        review = self._decide(make_probs(0.12, 0.10, 0.78))
        self.assertEqual(review["review_reason"], "underclass_risk_c")
        self.assertEqual(review["provisional_grade"], "C")

    # 시나리오 6 : 기관 규정으로 ALWAYS_REVIEW_GRADES [C] → C 0.95 도 검토
    def test_always_review_grade(self):
        settings = dict(BASE_SETTINGS)
        settings["ALWAYS_REVIEW_GRADES"] = ["C"]
        review = self._decide(make_probs(0.95, 0.04, 0.01), settings=settings)
        self.assertEqual(review["review_reason"], "always_review_grade")

    # 규칙 순서 : 항상 검토 등급이 상향 위험보다 먼저, 잠정 등급은 그래도 높은 쪽
    def test_rule_order_always_review_first(self):
        settings = dict(BASE_SETTINGS)
        settings["ALWAYS_REVIEW_GRADES"] = ["S"]
        review = self._decide(make_probs(0.15, 0.80, 0.05), settings=settings)
        self.assertEqual(review["review_reason"], "always_review_grade")
        self.assertEqual(review["provisional_grade"], "C")

    # 확신 검사 면제 등급을 비우면 C 끼리 애매함도 검토
    def test_skip_grades_empty_reviews_ambiguous_c(self):
        settings = dict(BASE_SETTINGS)
        settings["LOW_CONFIDENCE_SKIP_GRADES"] = []
        review = self._decide(make_probs(0.55, 0.40, 0.05), settings=settings)
        self.assertEqual(review["review_reason"], "low_confidence")

    # 자동 확정에는 잠정 등급이 없음
    def test_auto_has_no_provisional(self):
        review = self._decide(make_probs(0.01, 0.02, 0.97))
        self.assertIsNone(review["provisional_grade"])

    # 빠진 확률 · 숫자 아닌 값은 0 으로 보고 죽지 않음
    def test_missing_probs(self):
        review = decide_review_status(code="S", probs={"secure": "x"}, request_id="r", triage_settings=BASE_SETTINGS)
        self.assertEqual(review["review_status"], "needs_review")


#######################################################################################################
# US4 표본 점검
#######################################################################################################
class SampleTest(unittest.TestCase):

    # 같은 request_id 면 늘 같은 답 (시나리오 2)
    def test_reproducible(self):
        for index in range(200):
            request_id = f"req-{index}"
            self.assertEqual(is_sampled(request_id, 0.05), is_sampled(request_id, 0.05))

    # 1,000건 중 약 5% (시나리오 1, 이항분포 표준편차 약 7 → 넉넉히 30~70)
    def test_rate_about_five_percent(self):
        settings = dict(BASE_SETTINGS)
        settings["SAMPLE_RATE"] = 0.05
        sampled_count = 0
        for index in range(1000):
            review = decide_review_status(code="O", probs=make_probs(0.01, 0.02, 0.97),
                                          request_id=f"0a1b-{index}-req", triage_settings=settings)
            if review["review_reason"] == "sample_audit":
                sampled_count += 1
        self.assertTrue(30 <= sampled_count <= 70, sampled_count)

    # 등급별 비율 : O 0 이면 안 뽑고, C 1 이면 전부
    def test_per_grade_rates(self):
        settings = dict(BASE_SETTINGS)
        settings["SAMPLE_RATE"] = 0.5
        settings["SAMPLE_RATES"] = {"O": 0.0, "C": 1.0}
        for index in range(100):
            review_o = decide_review_status(code="O", probs=make_probs(0.01, 0.02, 0.97),
                                            request_id=f"r{index}", triage_settings=settings)
            review_c = decide_review_status(code="C", probs=make_probs(0.97, 0.02, 0.01),
                                            request_id=f"r{index}", triage_settings=settings)
            self.assertEqual(review_o["review_status"], "auto_confirmed")
            self.assertEqual(review_c["review_reason"], "sample_audit")

    # 표본은 '자동 확정 대상'에서만 : 이미 검토 대상이면 원래 사유 그대로
    def test_sample_only_from_auto(self):
        settings = dict(BASE_SETTINGS)
        settings["SAMPLE_RATE"] = 1.0
        review = decide_review_status(code="S", probs=make_probs(0.15, 0.80, 0.05), request_id="r",
                                      triage_settings=settings)
        self.assertEqual(review["review_reason"], "underclass_risk_c")


#######################################################################################################
# US2 전이 규칙
#######################################################################################################
class TransitionTest(unittest.TestCase):

    def test_confirm(self):
        plan, error = validate_review_action(current_status="needs_review", current_grade="S", action="confirm")
        self.assertEqual(error, "")
        self.assertEqual((plan["new_status"], plan["final_grade"], plan["manual_override"]), ("reviewed", "S", True))

    def test_upgrade_immediate(self):
        plan, error = validate_review_action(current_status="needs_review", current_grade="S", action="change", new_grade="C")
        self.assertEqual(error, "")
        self.assertEqual((plan["history_action"], plan["new_status"], plan["final_grade"]), ("upgrade", "reviewed", "C"))

    # SC-002 : 하향 사유 누락은 모든 조합에서 거부
    def test_downgrade_without_reason_always_rejected(self):
        downgrade_pairs = [("C", "S"), ("C", "O"), ("S", "O")]
        blank_reasons = ["", "   ", "\n\t"]
        for current_grade, new_grade in downgrade_pairs:
            for blank_reason in blank_reasons:
                for needs_approval in [True, False]:
                    plan, error = validate_review_action(
                        current_status="needs_review", current_grade=current_grade, action="change",
                        new_grade=new_grade, reason=blank_reason, downgrade_needs_approval=needs_approval)
                    self.assertTrue(error.startswith("BAD_REQUEST"), (current_grade, new_grade, blank_reason))
                    self.assertEqual(plan, {})

    def test_downgrade_pending_then_approve_reject(self):
        plan, error = validate_review_action(current_status="needs_review", current_grade="S", action="change",
                                             new_grade="O", reason="공표된 보도자료")
        self.assertEqual((plan["new_status"], plan["final_grade"], plan["pending_grade"]), ("pending_approval", "S", "O"))

        approved, error = validate_approve_action(current_status="pending_approval", current_grade="S",
                                                  pending_grade="O", approve=True, approver="lee", requester="kim")
        self.assertEqual((approved["new_status"], approved["final_grade"]), ("reviewed", "O"))
        rejected, error = validate_approve_action(current_status="pending_approval", current_grade="S",
                                                  pending_grade="O", approve=False, approver="lee", requester="kim")
        self.assertEqual((rejected["history_action"], rejected["final_grade"]), ("reject", "S"))

    def test_self_approve_rejected(self):
        plan, error = validate_approve_action(current_status="pending_approval", current_grade="S",
                                              pending_grade="O", approve=True, approver="kim", requester="kim")
        self.assertTrue(error.startswith("BAD_REQUEST"))

    def test_downgrade_without_approval_setting(self):
        plan, error = validate_review_action(current_status="needs_review", current_grade="C", action="change",
                                             new_grade="S", reason="공개 예정", downgrade_needs_approval=False)
        self.assertEqual((plan["new_status"], plan["final_grade"]), ("reviewed", "S"))

    def test_bad_inputs(self):
        cases = [
            dict(action="change", new_grade=None),      # 등급 없음
            dict(action="change", new_grade="X"),       # 모르는 등급
            dict(action="change", new_grade="S"),       # 같은 등급
            dict(action="delete"),                      # 모르는 행위
            dict(action="confirm", new_grade="C"),      # confirm 에 다른 등급
        ]
        for case in cases:
            plan, error = validate_review_action(current_status="needs_review", current_grade="S", **case)
            self.assertTrue(error.startswith("BAD_REQUEST"), case)

    def test_pending_blocks_review_and_approve_needs_pending(self):
        plan, error = validate_review_action(current_status="pending_approval", current_grade="S", action="confirm")
        self.assertTrue(error.startswith("CONFLICT"))
        plan, error = validate_approve_action(current_status="needs_review", current_grade="S", pending_grade=None,
                                              approve=True, approver="lee", requester="kim")
        self.assertTrue(error.startswith("CONFLICT"))


#######################################################################################################
# API 시험 (서버 함수를 직접 부름 — httpx 가 없어 TestClient 대신)
#######################################################################################################
class TriageApiTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_triage_"))

        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "triage.db")
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=self.db_path)

        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(BASE_SETTINGS)
        self.settings["LABEL"] = {"ENABLED": True, "ACTIVE_KEY_ID": "k1", "KEYS": {"k1": LABEL_SECRET},
                                  "OUTPUT_DIR": os.path.join(self.work_dir, "out"),
                                  "APPLY_FORMATS": [".docx"], "TAG_MODE": "sidecar",
                                  "ADS_STREAM_NAME": "moai.label", "SIDECAR_SUFFIX": ".moai-label.json"}
        app_module._load_settings = lambda: self.settings

        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = ProbFakeClassifier()
        self.file_index = 0

    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    #------------------------------------------------------------------
    # 확률을 정해 문서 하나를 분류 (같은 name 이면 같은 파일 = 같은 본문)
    #------------------------------------------------------------------
    def _classify(self, c_prob:float, s_prob:float, o_prob:float, name:str="", doc_id=None):
        if not name:
            self.file_index += 1
            name = f"doc{self.file_index}.txt"
        path = os.path.join(self.work_dir, name)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as text_file:
                text_file.write(f"시험 문서 본문입니다. 충분히 긴 글을 넣습니다 {name}\nPROBS {c_prob} {s_prob} {o_prob}\n")
        request = ClassifyRequest(source_type="document", path=path)
        if doc_id:
            return app_module._classify_and_save(request=request, doc_id=doc_id)
        return app_module.classify(request)

    def _review(self, request_id:str, header:str=None, **body):
        return app_module.review_result(request_id, ReviewRequest(**body), x_reviewer=header)

    def _approve(self, request_id:str, header:str=None, **body):
        return app_module.approve_result(request_id, ApproveRequest(**body), x_reviewer=header)

    def _status_code(self, func, *args, **kwargs) -> int:
        with self.assertRaises(HTTPException) as context:
            func(*args, **kwargs)
        return context.exception.status_code

    # 분류 응답과 DB 에 review 필드가 붙음
    def test_classify_response_and_db(self):
        response = self._classify(0.15, 0.80, 0.05)
        self.assertEqual(response.result.review_status, "needs_review")
        self.assertEqual(response.result.review_reason, "underclass_risk_c")
        self.assertEqual(response.result.provisional_grade, "C")
        self.assertEqual(response.result.final_grade, "S")
        self.assertEqual(response.result.code, "S")        # 판정 등급은 그대로

        saved = app_module.get_result_by_id(response.request_id)
        self.assertEqual((saved["review_status"], saved["final_grade"], saved["manual_override"]), ("needs_review", "S", 0))

        auto_response = self._classify(0.01, 0.02, 0.97)
        self.assertEqual(auto_response.result.review_status, "auto_confirmed")

    # 꺼져 있으면 review 필드 없음, 오류 결과는 트리아지 안 함
    def test_disabled_and_error(self):
        self.settings["TRIAGE"]["ENABLED"] = False
        response = self._classify(0.15, 0.80, 0.05)
        self.assertIsNone(response.result.review_status)

        self.settings["TRIAGE"]["ENABLED"] = True
        error_response = app_module.classify(ClassifyRequest(source_type="document", path=os.path.join(self.work_dir, "없음.txt")))
        self.assertEqual(error_response.status.value, "error")
        saved = app_module.get_result_by_id(error_response.request_id)
        self.assertIsNone(saved["review_status"])
        self.assertEqual(self._status_code(self._review, error_response.request_id, header="kim", action="confirm"), 409)

    # 대기 목록 : 위험한 사유부터, 같은 사유는 오래된 것부터, total 은 조건 건수
    def test_pending_list_order_and_filter(self):
        low_conf = self._classify(0.05, 0.62, 0.33).request_id
        risk_s = self._classify(0.05, 0.25, 0.70).request_id
        risk_c_first = self._classify(0.15, 0.80, 0.05).request_id
        self._classify(0.01, 0.02, 0.97)                       # 자동 확정
        risk_c_second = self._classify(0.12, 0.83, 0.05).request_id

        listing = app_module.get_results(limit=100, offset=0, review_status="needs_review", review_reason="")
        ordered_ids = [row["request_id"] for row in listing["results"]]
        self.assertEqual(ordered_ids, [risk_c_first, risk_c_second, risk_s, low_conf])
        self.assertEqual(listing["total"], 4)

        only_c = app_module.get_results(limit=100, offset=0, review_status="", review_reason="underclass_risk_c")
        self.assertEqual(only_c["total"], 2)

        all_rows = app_module.get_results(limit=100, offset=0, review_status="", review_reason="")
        self.assertEqual(all_rows["total"], 5)

        self.assertEqual(self._status_code(app_module.get_results, limit=10, offset=0, review_status="waiting", review_reason=""), 400)
        self.assertEqual(self._status_code(app_module.get_results, limit=10, offset=0, review_status="", review_reason="x"), 400)

    # US2 시나리오 1 : 상향 즉시, 이력 1건, 라벨도 최종 등급
    def test_upgrade_review_and_label(self):
        request_id = self._classify(0.15, 0.80, 0.05).request_id
        answer = self._review(request_id, action="change", new_grade="c", reason="작전 관련", reviewer="kim")
        self.assertEqual((answer.review_status, answer.final_grade, answer.judged_grade), ("reviewed", "C", "S"))
        self.assertTrue(answer.manual_override)
        self.assertEqual(len(answer.history), 1)
        self.assertEqual((answer.history[0]["action"], answer.history[0]["from_grade"], answer.history[0]["to_grade"]),
                         ("upgrade", "S", "C"))

        label = app_module.get_label(request_id)
        import json as json_module
        label_dict = json_module.loads(label.body)
        self.assertEqual((label_dict["grade"], label_dict["label"], label_dict["review_status"]), ("C", "critical", "reviewed"))

        # 이미 검토한 것도 다시 확정 · 변경 가능 (이력이 쌓임)
        again = self._review(request_id, header="park", action="confirm")
        self.assertEqual((again.final_grade, again.reviewer, len(again.history)), ("C", "park", 2))

    # US2 시나리오 2 · 3 : 하향 사유 필수 → 승인 대기 → 본인 승인 불가 → 다른 사람 승인
    def test_downgrade_flow(self):
        request_id = self._classify(0.05, 0.62, 0.33).request_id
        self.assertEqual(self._status_code(self._review, request_id, header="kim", action="change", new_grade="O"), 400)

        pending = self._review(request_id, header="kim", action="change", new_grade="O", reason="공표된 보도자료")
        self.assertEqual((pending.review_status, pending.final_grade, pending.pending_grade), ("pending_approval", "S", "O"))
        self.assertFalse(pending.manual_override)

        # 승인 대기 중 다른 검토는 409, 요청자 본인 승인은 400
        self.assertEqual(self._status_code(self._review, request_id, header="park", action="confirm"), 409)
        self.assertEqual(self._status_code(self._approve, request_id, header="kim", approve=True), 400)

        approved = self._approve(request_id, approve=True, approver="lee", reason="확인함")
        self.assertEqual((approved.review_status, approved.final_grade, approved.reviewer), ("reviewed", "O", "lee"))
        self.assertIsNone(approved.pending_grade)
        actions = [row["action"] for row in approved.history]
        self.assertEqual(actions, ["request_downgrade", "approve"])

        # 승인 대기가 아니면 409
        self.assertEqual(self._status_code(self._approve, request_id, header="lee", approve=True), 409)

    def test_reject_keeps_grade(self):
        request_id = self._classify(0.05, 0.62, 0.33).request_id
        self._review(request_id, header="kim", action="change", new_grade="O", reason="공개 문서")
        rejected = self._approve(request_id, header="lee", approve=False, reason="개인정보 있음")
        self.assertEqual((rejected.review_status, rejected.final_grade), ("reviewed", "S"))

    def test_downgrade_without_approval(self):
        self.settings["TRIAGE"]["DOWNGRADE_NEEDS_APPROVAL"] = False
        request_id = self._classify(0.15, 0.80, 0.05).request_id
        answer = self._review(request_id, header="kim", action="change", new_grade="O", reason="공개 문서")
        self.assertEqual((answer.review_status, answer.final_grade), ("reviewed", "O"))

    # 검토자 : 본문 → 헤더 순, 둘 다 없으면 400 / 없는 결과 404
    def test_reviewer_and_not_found(self):
        request_id = self._classify(0.05, 0.62, 0.33).request_id
        self.assertEqual(self._status_code(self._review, request_id, header=None, action="confirm"), 400)
        answer = self._review(request_id, header="header-kim", action="confirm")
        self.assertEqual(answer.reviewer, "header-kim")
        self.assertEqual(self._status_code(self._review, "없는-id", header="kim", action="confirm"), 404)
        history = app_module.get_review_history(request_id)
        self.assertEqual(history["count"], 1)

    # US3 : 같은 본문(같은 파일)을 다시 분류해도 사람 확정 등급 유지
    def test_manual_override_kept_by_content(self):
        first_id = self._classify(0.15, 0.80, 0.05, name="같은문서.txt").request_id
        self._review(first_id, header="kim", action="change", new_grade="C", reason="")

        again = self._classify(0.15, 0.80, 0.05, name="같은문서.txt")
        self.assertEqual(again.result.code, "S")                    # 새 자동 판정은 참고로 남음
        self.assertEqual(again.result.final_grade, "C")             # 사람 확정 유지
        self.assertEqual(again.result.review_status, "reviewed")
        self.assertEqual(again.result.review_reason, "manual_override_kept")
        self.assertTrue(again.result.manual_override)
        history = app_module.get_review_history(again.request_id)["history"]
        self.assertEqual(history[0]["action"], "override_kept")
        self.assertIn(first_id, history[0]["reason"])

        # 해시 조회 라벨도 사람 확정 등급
        label_list = app_module.get_label_by_hash(app_module.get_result_by_id(again.request_id)["content_sha256"])
        import json as json_module
        self.assertEqual(json_module.loads(label_list.body)["labels"][0]["grade"], "C")

    # US3 : doc_id 로도 (본문이 바뀐 새 판이어도 같은 문서 ID 면 유지)
    def test_manual_override_kept_by_doc_id(self):
        first = self._classify(0.01, 0.02, 0.97, name="v1.txt", doc_id="DOC-9")
        self._review(first.request_id, header="kim", action="change", new_grade="S", reason="")
        second = self._classify(0.01, 0.02, 0.97, name="v2.txt", doc_id="DOC-9")
        self.assertEqual((second.result.final_grade, second.result.review_reason), ("S", "manual_override_kept"))
        other = self._classify(0.01, 0.02, 0.97, name="v3.txt", doc_id="DOC-10")
        self.assertEqual(other.result.final_grade, "O")

    # 승인 대기 중인 문서를 다시 분류하면 사람 확정이 아직 없으므로 새 트리아지
    def test_pending_is_not_override(self):
        first_id = self._classify(0.05, 0.62, 0.33, name="대기.txt").request_id
        self._review(first_id, header="kim", action="change", new_grade="O", reason="공개")
        again = self._classify(0.05, 0.62, 0.33, name="대기.txt")
        self.assertEqual(again.result.review_status, "needs_review")

    # US4 시나리오 3 : 통계 — 사유별 대기, 표본 검토 결과의 등급별 오분류율 · C 놓침
    def test_triage_stats(self):
        self.settings["TRIAGE"]["SAMPLE_RATE"] = 1.0          # 자동 확정 대상 전부 표본
        sample_o = self._classify(0.01, 0.02, 0.97).request_id
        sample_s = self._classify(0.0, 0.97, 0.03).request_id
        sample_o2 = self._classify(0.01, 0.03, 0.96).request_id
        self._classify(0.15, 0.80, 0.05)                      # underclass_risk_c 대기

        self._review(sample_o, header="kim", action="change", new_grade="C", reason="")  # O 판정이 실제 C → 놓침
        self._review(sample_s, header="kim", action="confirm")
        self._review(sample_o2, header="kim", action="confirm")

        stats = app_module.get_triage_stats()
        self.assertEqual(stats["pending_by_reason"], {"underclass_risk_c": 1})
        self.assertEqual(stats["sample_audit"]["total"], 3)
        self.assertEqual(stats["sample_audit"]["reviewed"], 3)
        self.assertEqual(stats["sample_audit"]["by_grade"]["O"], {"reviewed": 2, "changed": 1, "error_rate": 0.5})
        self.assertEqual(stats["sample_audit"]["by_grade"]["S"]["error_rate"], 0.0)
        self.assertEqual((stats["sample_audit"]["c_missed"], stats["sample_audit"]["c_truth"]), (1, 1))
        self.assertEqual(stats["review_rate_excluding_sample"], 0.25)   # 4건 중 표본 아닌 검토 1건
        self.assertEqual(stats["settings"]["SAMPLE_RATE"], 1.0)

    # 옛 DB(검토 컬럼 · 이력 테이블 없음)에 붙이면 자동으로 추가
    def test_migration_from_old_db(self):
        old_db = os.path.join(self.work_dir, "old.db")
        conn = sqlite3.connect(old_db)
        conn.execute(result_store_module.CREATE_TABLE_SQL)
        conn.execute("INSERT INTO classify_results (request_id, source_type, input_path, status, code, created_at) "
                     "VALUES ('old-1', 'document', '/x', 'success', 'S', '2026-12-01T00:00:00')")
        conn.commit()
        conn.close()

        store = result_store_module.ResultStore(db_path=old_db)
        old_row = store.get_result("old-1")
        self.assertIsNone(old_row["review_status"])
        self.assertEqual(old_row["manual_override"], 0)
        self.assertEqual(store.list_review_history("old-1"), [])

        # 트리아지 전 결과도 검토할 수 있음 (review_status NULL → reviewed)
        result_store_module._g_result_store = store
        answer = self._review("old-1", header="kim", action="change", new_grade="C", reason="")
        self.assertEqual((answer.review_status, answer.final_grade), ("reviewed", "C"))


if __name__ == "__main__":
    unittest.main()
