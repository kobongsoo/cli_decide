#----------------------------------------------------------------------
# MD-005 업무 기본등급 상속 · 내용 기반 상향 시험
# - 실행 : cd moai_decide && python3 -m unittest tests.test_business_grades -v
# - 모델 서버 없이 돈다 (내용 판정 결과 · 택소노미 결과를 직접 만들어 넣음)
#----------------------------------------------------------------------

import os
import shutil
import sys
import tempfile
import time
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.policy.business_grades import (load_business_grades, resolve_business, decide_final_grade,   # noqa: E402
                                        business_reason_text, normalize_folder)
from src.policy.taxonomy_loader import load_taxonomy                                                 # noqa: E402
from src.server.triage import decide_review_status                                                   # noqa: E402

ITSEC_PATH = os.path.join(ROOT_DIR, "tests", "samples", "taxonomy", "doc_classification_export.itsec.json")
MAPPING_YAML = """
BY_CODE:
  "A1": {grade: S, name: "인사평가 운영"}
  "B1": {grade: O, name: "보도자료"}
  "C1": {grade: C, name: "작전계획"}
BY_DC_ID:
  "DC_004": {grade: S, name: "사내행정"}
  "DC_003_001": C
BY_FOLDER:
  - {prefix: "/인사/", grade: S}
  - {prefix: "/인사/공지/*", grade: O}
"""
NO_TRIAGE_SAMPLING = {"SAMPLE_RATE": 0.0}   # 표본 점검이 끼어들지 않게


def write_mapping(folder:str, text:str=MAPPING_YAML) -> str:
    path = os.path.join(folder, "business_grades.yaml")
    with open(path, "w", encoding="utf-8") as mapping_file:
        mapping_file.write(text)
    return path


def probs(c:float, s:float, o:float) -> dict:
    return {"critical": c, "secure": s, "open": o}


#######################################################################################################
# 매핑 로드 · 찾기 · 최종 등급 (T002 · T003)
#######################################################################################################
class RuleTableTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.taxonomy, _ = load_taxonomy(path=ITSEC_PATH, name="itsec")
        self.table, self.warnings, error = load_business_grades(path=write_mapping(self.temp_dir), taxonomy=self.taxonomy)
        self.assertEqual(error, "")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_twelve_combinations(self):
        # SC-001 : 기본등급 3 × 내용 3 + 매핑 없음 3
        codes_by_grade = {"C": "C1", "S": "A1", "O": "B1"}
        expected = {  # (업무, 내용) → (최종, 출처)
            ("C", "C"): ("C", "content"), ("C", "S"): ("C", "business"), ("C", "O"): ("C", "business"),
            ("S", "C"): ("C", "content"), ("S", "S"): ("S", "content"), ("S", "O"): ("S", "business"),
            ("O", "C"): ("C", "content"), ("O", "S"): ("S", "content"), ("O", "O"): ("O", "content"),
        }
        for (business_grade, content_grade), want in expected.items():
            decision = resolve_business(table=self.table, business_code=codes_by_grade[business_grade])
            self.assertEqual(decision["business_default"], business_grade)
            self.assertEqual(decide_final_grade(content_grade=content_grade, decision=decision), want,
                             (business_grade, content_grade))
        for content_grade in ["C", "S", "O"]:
            decision = resolve_business(table=self.table, business_code="없는코드")
            self.assertIsNone(decision["business_default"])
            self.assertEqual(decide_final_grade(content_grade=content_grade, decision=decision), (content_grade, "content"))
            self.assertIn("업무 매핑 없음", decision["note"])

    def test_reason_texts(self):
        # US1 시나리오 1 · 2 · 3
        decision = resolve_business(table=self.table, business_code="A1")
        final, _ = decide_final_grade("O", decision)
        self.assertEqual(business_reason_text("O", final, decision), "업무 기본등급 S(업무 코드 A1 인사평가 운영) 적용 — 내용 판정 O")
        final, _ = decide_final_grade("C", decision)
        self.assertEqual(business_reason_text("C", final, decision, content_reason="2호 개인정보"),
                         "내용 기반 상향 S→C (2호 개인정보) — 업무 기본등급 S(업무 코드 A1 인사평가 운영)")
        decision = resolve_business(table=self.table, business_code="Z9")
        self.assertEqual(business_reason_text("S", "S", decision), "업무 매핑 없음 (코드 Z9) — 내용 판정 그대로")

    def test_longest_prefix(self):
        # US1 시나리오 4 : 긴 접두가 이김, 윈도우 경로 · 끝 '/' 없어도 같음
        self.assertEqual(resolve_business(table=self.table, folder_path="/인사/평가/2026")["business_default"], "S")
        decision = resolve_business(table=self.table, folder_path="/인사/공지/2026/a.hwp")
        self.assertEqual(decision["business_default"], "O")
        self.assertEqual(decision["business_key"]["matched"], "/인사/공지/")
        self.assertEqual(resolve_business(table=self.table, folder_path="\\인사\\평가")["business_default"], "S")
        self.assertEqual(resolve_business(table=self.table, folder_path="/인사")["business_default"], "S")
        self.assertIsNone(resolve_business(table=self.table, folder_path="/인사팀/평가")["business_default"])   # 이름 일부만 같은 폴더는 아님
        self.assertEqual(normalize_folder("/인사/*"), "/인사/")

    def test_key_priority(self):
        # code > dc_id > folder, 앞의 것이 매핑에 없으면 다음 것
        decision = resolve_business(table=self.table, business_code="B1", dc_id="DC_004", folder_path="/인사/")
        self.assertEqual((decision["business_default"], decision["business_key"]["kind"]), ("O", "code"))
        decision = resolve_business(table=self.table, business_code="없음", dc_id="DC_004", folder_path="/인사/공지/")
        self.assertEqual((decision["business_default"], decision["business_key"]["kind"]), ("S", "dc_id"))
        decision = resolve_business(table=self.table, business_code="없음", dc_id="DC_001", folder_path="/인사/공지/")
        self.assertEqual((decision["business_default"], decision["business_key"]["kind"]), ("O", "folder"))

    def test_dc_id_ancestor_inheritance(self):
        # US1 시나리오 5 : 하위 분류는 가장 가까운 조상 값
        decision = resolve_business(table=self.table, dc_id="DC_004_005")
        self.assertEqual(decision["business_default"], "S")
        self.assertEqual(decision["business_key"]["matched"], "DC_004")
        self.assertTrue(decision["business_key"]["inherited"])
        self.assertIn("상위 분류 DC_004에서 상속", decision["note"])
        # 자기 값이 있으면 자기 값 (DC_003_001=C, 부모 DC_003 은 매핑 없음)
        decision = resolve_business(table=self.table, dc_id="DC_003_001")
        self.assertEqual((decision["business_default"], decision["business_key"]["inherited"]), ("C", False))
        # 분류체계 없이 읽으면 같은 dc_id 만
        table_without_tree, warnings, _ = load_business_grades(path=write_mapping(self.temp_dir))
        self.assertIsNone(resolve_business(table=table_without_tree, dc_id="DC_004_005")["business_default"])
        self.assertTrue(any("상속을 못 합니다" in warning for warning in warnings))

    def test_invalid_grade_rejected(self):
        table, _, error = load_business_grades(path=write_mapping(self.temp_dir, 'BY_CODE:\n  "X": {grade: 비밀}\n'))
        self.assertIsNone(table)
        self.assertIn("C/S/O 가 아닙니다", error)
        table, _, error = load_business_grades(path=write_mapping(self.temp_dir, "BY_FOLDER:\n  - {grade: S}\n"))
        self.assertIn("prefix 가 없습니다", error)
        self.assertIn("파일이 없습니다", load_business_grades(path=os.path.join(self.temp_dir, "없음.yaml"))[2])
        # critical · open 같은 라벨 이름도 받음
        table, _, error = load_business_grades(path=write_mapping(self.temp_dir, 'BY_CODE:\n  "X": critical\n'))
        self.assertEqual(table.by_code["X"]["grade"], "C")

    def test_unknown_and_inactive_dc_id_warn(self):
        text = 'BY_DC_ID:\n  "DC_999": S\n  "DC_002_005": O\n'
        table, warnings, error = load_business_grades(path=write_mapping(self.temp_dir, text), taxonomy=self.taxonomy)
        self.assertEqual(error, "")
        self.assertTrue(any("DC_999" in warning and "없습니다" in warning for warning in warnings))
        self.assertTrue(any("DC_002_005" in warning and "폐지" in warning for warning in warnings))

    def test_fast_enough(self):
        # SC-002 : 매핑 적용 < 5ms
        start_time = time.perf_counter()
        for _ in range(1000):
            decision = resolve_business(table=self.table, business_code="없음", dc_id="DC_004_005", folder_path="/인사/평가")
            decide_final_grade("O", decision)
        per_call_ms = (time.perf_counter() - start_time) * 1000 / 1000
        self.assertLess(per_call_ms, 5.0)


#######################################################################################################
# AI 추정 업무 상속 (T009 · T010, US3)
#######################################################################################################
class InferredTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        taxonomy, _ = load_taxonomy(path=ITSEC_PATH, name="itsec")
        self.table, _, _ = load_business_grades(path=write_mapping(self.temp_dir), taxonomy=taxonomy)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def guess(self, dc_id, prob, unassigned=False, status="success"):
        return {"status": status, "dc_id": dc_id, "prob": prob, "unassigned": unassigned}

    def test_high_prob_inherits(self):
        # US3 시나리오 1
        decision = resolve_business(table=self.table, taxonomy_result=self.guess("DC_004_002", 0.88), infer=True)
        final, source = decide_final_grade("O", decision)
        self.assertEqual((final, source), ("S", "business_inferred"))
        self.assertEqual(decision["business_key"]["kind"], "inferred")
        self.assertEqual(decision["business_key"]["prob"], 0.88)
        self.assertEqual(business_reason_text("O", final, decision),
                         "AI 추정 업무 DC_004_002(0.88) → 기본등급 S 적용 — 내용 판정 O")

    def test_low_prob_keeps_candidate(self):
        # US3 시나리오 2
        decision = resolve_business(table=self.table, taxonomy_result=self.guess("DC_004_002", 0.62), infer=True)
        self.assertEqual(decide_final_grade("O", decision), ("O", "content"))
        self.assertEqual(decision["business_inferred_candidate"],
                         {"dc_id": "DC_004_002", "prob": 0.62, "grade": "S", "matched": "DC_004"})
        self.assertEqual(decision["note"], "업무 추정 확률 0.62 < 0.80 — 상속 안 함")

    def test_unassigned_error_or_off(self):
        # US3 시나리오 5
        for taxonomy_result in [self.guess(None, 0.0, unassigned=True), self.guess("DC_004", 0.9, status="error"), None]:
            decision = resolve_business(table=self.table, taxonomy_result=taxonomy_result, infer=True)
            self.assertIsNone(decision["business_default"])
            self.assertEqual(decision["note"], "업무 정보 없음")
        decision = resolve_business(table=self.table, taxonomy_result=self.guess("DC_004", 0.99), infer=False)
        self.assertIsNone(decision["business_default"])

    def test_system_info_wins(self):
        # US3 시나리오 4 : 시스템이 준 값이 매핑에 없더라도 AI 추정은 안 함
        decision = resolve_business(table=self.table, business_code="없는코드",
                                    taxonomy_result=self.guess("DC_004", 0.99), infer=True)
        self.assertIsNone(decision["business_default"])
        self.assertIn("업무 매핑 없음", decision["note"])

    def test_inferred_not_in_mapping(self):
        decision = resolve_business(table=self.table, taxonomy_result=self.guess("DC_001_001", 0.95), infer=True)
        self.assertIsNone(decision["business_default"])
        self.assertIn("매핑에 없음", decision["note"])


#######################################################################################################
# MD-003 트리아지 연동 (T006a · T006b · T011)
#######################################################################################################
class TriageLinkTest(unittest.TestCase):

    def test_risk_uses_final_grade(self):
        # 내용 O, P(S)+P(C)=0.30 ≥ 0.2 → 업무 없으면 underclass_risk_s
        content_probs = probs(c=0.05, s=0.25, o=0.70)
        review = decide_review_status("O", content_probs, "r1", NO_TRIAGE_SAMPLING)
        self.assertEqual(review["review_reason"], "underclass_risk_s")
        # 업무 S 로 최종 S → P(S 이상)은 이미 충족, P(C)=0.05 < 0.1 → 위험 아님 (확신 검사도 안 함)
        review = decide_review_status("O", content_probs, "r1", NO_TRIAGE_SAMPLING, final_code="S")
        self.assertEqual(review["review_status"], "auto_confirmed")
        # P(C)=0.15 면 최종 S 여도 underclass_risk_c, 잠정 C
        review = decide_review_status("O", probs(c=0.15, s=0.15, o=0.70), "r1", NO_TRIAGE_SAMPLING, final_code="S")
        self.assertEqual((review["review_reason"], review["provisional_grade"]), ("underclass_risk_c", "C"))
        # 업무로 C 가 되면 상향 위험 검사 대상 아님
        review = decide_review_status("O", probs(c=0.4, s=0.3, o=0.3), "r1", NO_TRIAGE_SAMPLING, final_code="C")
        self.assertEqual(review["review_status"], "auto_confirmed")

    def test_inferred_raise_reason(self):
        # US3 시나리오 3
        review = decide_review_status("O", probs(0.01, 0.04, 0.95), "r1", NO_TRIAGE_SAMPLING,
                                      final_code="S", inferred_raise=True)
        self.assertEqual((review["review_status"], review["review_reason"], review["provisional_grade"]),
                         ("needs_review", "inferred_business_raise", "S"))
        # 설정으로 끄면 자동 확정
        settings = dict(NO_TRIAGE_SAMPLING, REVIEW_INFERRED_RAISE=False)
        review = decide_review_status("O", probs(0.01, 0.04, 0.95), "r1", settings, final_code="S", inferred_raise=True)
        self.assertEqual(review["review_status"], "auto_confirmed")
        # 올라가지 않았으면 (내용도 S) 사유 없음
        review = decide_review_status("S", probs(0.01, 0.95, 0.04), "r1", NO_TRIAGE_SAMPLING, final_code="S", inferred_raise=True)
        self.assertEqual(review["review_status"], "auto_confirmed")

    def test_no_final_code_is_unchanged(self):
        # 업무 상속이 없으면 MD-003 동작 그대로
        review = decide_review_status("O", probs(0.02, 0.1, 0.88), "r1", NO_TRIAGE_SAMPLING)
        self.assertEqual(review["review_reason"], "low_confidence")


#######################################################################################################
# 서버 연결 (T004 ~ T007)
#######################################################################################################
class ServerTest(unittest.TestCase):

    def setUp(self):
        import src.server.app as app_module
        import src.server.result_store as store_module
        from src.server.result_store import ResultStore
        self.app = app_module
        self.store_module = store_module
        self.temp_dir = tempfile.mkdtemp()
        self.mapping_path = write_mapping(self.temp_dir)
        self.settings = {
            "BUSINESS_GRADE": {"ENABLED": True, "PATH": self.mapping_path, "TAXONOMY": "itsec", "INFER": True, "INFER_MIN_PROB": 0.8},
            "TAXONOMY": {"ENABLED": True, "SETS": {"itsec": ITSEC_PATH}},
            "TRIAGE": {"ENABLED": True, "SAMPLE_RATE": 0.0},
            "MODELS": {"VLM_BASE_URL": "http://fake:1", "VLM_MODEL": "fake"},
        }
        self.saved_loader = app_module._load_settings
        app_module._load_settings = lambda: self.settings
        app_module._load_taxonomies(settings=self.settings)
        app_module._load_business_grades(settings=self.settings)
        self.saved_store = store_module._g_result_store
        store_module._g_result_store = ResultStore(db_path=os.path.join(self.temp_dir, "results.db"))

    def tearDown(self):
        self.app._load_settings = self.saved_loader
        self.app._g_taxonomy_classifiers = {}
        self.app._g_business_table = None
        self.app._g_business_error = ""
        self.store_module._g_result_store = self.saved_store
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def response(self, code="O", label="open", content_probs=None, taxonomy_result=None):
        from src.server.schemas import ClassifyResponse, ClassifyResult, Rationale, Status
        return ClassifyResponse(
            request_id="r", source_type="document", input_path="/a.hwp", status=Status.SUCCESS,
            result=ClassifyResult(label=label, code=code, confidence=0.95,
                                  probs=content_probs or probs(0.01, 0.04, 0.95),
                                  rationale=Rationale(primary_reason="공개 가능한 안내문", detail="상세", policy_item="O"),
                                  taxonomy_result=taxonomy_result),
            error=None, elapsed_ms=1)

    def request(self, **options):
        from src.server.schemas import ClassifyRequest
        return ClassifyRequest(source_type="document", path="/Volumes/데이터/a.hwp", options=options)

    def test_apply_with_code(self):
        response = self.response()
        self.app._apply_business_grade(request=self.request(business_code="A1"), response=response)
        result = response.result
        self.assertEqual((result.code, result.final_grade, result.grade_source, result.business_default), ("O", "S", "business", "S"))
        self.assertEqual(result.business_key["kind"], "code")
        self.assertEqual(result.probs["open"], 0.95)                                 # 내용 판정 확률은 그대로
        self.assertTrue(result.rationale.primary_reason.startswith("업무 기본등급 S(업무 코드 A1"))
        self.assertIn("내용 판정 근거: 공개 가능한 안내문", result.rationale.detail)

    def test_apply_without_info_adds_detail_only(self):
        response = self.response()
        self.app._apply_business_grade(request=self.request(), response=response)
        self.assertEqual((response.result.final_grade, response.result.grade_source), ("O", "content"))
        self.assertEqual(response.result.rationale.primary_reason, "공개 가능한 안내문")
        self.assertIn("업무 정보 없음 — 내용 판정 그대로", response.result.rationale.detail)

    def test_taxonomy_name_for_inference(self):
        self.assertEqual(self.app._taxonomy_name_for(self.request()), "itsec")                 # 업무 정보 없음 → 추정용
        self.assertEqual(self.app._taxonomy_name_for(self.request(folder_path="/인사/")), "")  # 시스템 정보 있음 → 안 함
        self.assertEqual(self.app._taxonomy_name_for(self.request(taxonomy="itsec", business_code="A1")), "itsec")
        self.settings["BUSINESS_GRADE"]["INFER"] = False
        self.assertEqual(self.app._taxonomy_name_for(self.request()), "")

    def test_inferred_flow_goes_to_review(self):
        # 업무 정보 없음 + 택소노미 추정 DC_004_002(0.88) → 최종 S, business_inferred → 트리아지 inferred_business_raise
        response = self.response(taxonomy_result={"status": "success", "dc_id": "DC_004_002", "prob": 0.88, "unassigned": False})
        request = self.request()
        self.app._apply_business_grade(request=request, response=response)
        self.assertEqual((response.result.final_grade, response.result.grade_source), ("S", "business_inferred"))
        review, _ = self.app._triage_for_save(response=response, request_id="req-1", doc_id=None, content_sha256=None)
        self.assertEqual((review["review_status"], review["review_reason"], review["final_grade"]),
                         ("needs_review", "inferred_business_raise", "S"))

    def test_save_roundtrip_and_statistics(self):
        response = self.response()
        self.app._apply_business_grade(request=self.request(dc_id="DC_004_005"), response=response)
        response_dict = response.model_dump(mode="json")
        response_dict["request_id"] = "bg-1"
        store = self.store_module._g_result_store
        store.save_result(response_dict)   # 트리아지 없이 저장해도 final_grade 남음
        saved = store.get_result("bg-1")
        self.assertEqual((saved["final_grade"], saved["grade_source"], saved["business_default"]), ("S", "business", "S"))
        self.assertEqual(saved["business_key"]["matched"], "DC_004")
        self.assertIsNone(saved["business_inferred_candidate"])
        statistics = store.get_statistics()
        self.assertEqual(statistics["by_grade_source"], {"business": 1})
        self.assertEqual(statistics["inferred_business_raise"], 0)

    def test_mapping_api_and_reload(self):
        from fastapi import HTTPException
        current = self.app.get_business_grades()
        self.assertTrue(current["enabled"])
        self.assertEqual(current["mapping"]["by_code"]["A1"]["grade"], "S")
        # 파일을 고치고 다시 읽기
        write_mapping(self.temp_dir, 'BY_CODE:\n  "A1": C\n')
        reloaded = self.app.reload_business_grades()
        self.assertEqual(reloaded["mapping"]["by_code"]["A1"]["grade"], "C")
        # 잘못된 파일이면 409, 이전 매핑 유지
        write_mapping(self.temp_dir, 'BY_CODE:\n  "A1": 비밀\n')
        with self.assertRaises(HTTPException) as failed:
            self.app.reload_business_grades()
        self.assertEqual(failed.exception.status_code, 409)
        self.assertEqual(self.app.get_business_grades()["mapping"]["by_code"]["A1"]["grade"], "C")

    def test_disabled_does_nothing(self):
        self.settings["BUSINESS_GRADE"]["ENABLED"] = False
        response = self.response()
        self.app._apply_business_grade(request=self.request(business_code="A1"), response=response)
        self.assertIsNone(response.result.grade_source)
        self.assertIsNone(response.result.final_grade)


if __name__ == "__main__":
    unittest.main()
