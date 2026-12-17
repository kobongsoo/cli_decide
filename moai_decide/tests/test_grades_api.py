#----------------------------------------------------------------------
# moai_decide 문서 ID 기준 등급 조회 시험 (MD-007) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_grades_api -v
# - 출처 : specs/MD-007-grades-lookup-api (US1~US3 수락 시나리오 · SC-001~004)
#----------------------------------------------------------------------
# 확인하는 것 :
#   GradesRuleTest   — ID 정리(공백 · 빈 값 · 중복 · 상한 · 길이), 유효 등급(사람 확정 · 잠정 등급), AI 허용 사유 5종
#   StoreLookupTest  — get_latest_by_doc_ids : 최신 1건 · 실패 행 · 없음 · 성공만 · 500건 넘는 묶음 나눠 조회
#   GradesApiTest    — US1(최신 · 사람 확정 · not_found · error · 순서 · 중복 · GET=POST), 400 · 401 · 503,
#                      US2 허용 매트릭스(SC-002 · SC-004), 검토 대기 허용 설정, 100건 p95(SC-001)
#   GradesCallbackTest — US3 : 비동기 분류 10건 콜백 본문과 조회 값 비교(SC-003), 사람 변경 뒤 조회가 기준
#----------------------------------------------------------------------
# 서버 함수를 직접 부른다 (httpx 가 없어 TestClient 대신 — test_triage · test_container 와 같은 방식)
# 결과 DB 는 늘 임시 폴더에 만든다 (운영 DB data/moai_decide_results.db 는 열지 않음)
#----------------------------------------------------------------------

import copy
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.schemas import (ClassifyRequest, ReviewRequest, ApproveRequest, AsyncClassifyRequest,
                               GradesLookupRequest)
from src.server.job_queue import JobStore, JobWorker
from src.server.callback import CallbackSender
from src.policy.policy_version import PolicyRegistry
from src.server.grades import (normalize_doc_ids, effective_grade, ai_gate, build_grade_entry, merge_grades_settings,
                               DEFAULT_GRADES_SETTINGS)
# 다른 시험의 도우미만 가져옴 (TestCase 클래스를 가져오면 그 시험이 여기서 한 번 더 돌기 때문에 클래스는 가져오지 않음)
from tests.test_triage import ProbFakeClassifier, BASE_SETTINGS
from tests.test_async_jobs import CallbackReceiver, wait_until

# 시험 상수
LABEL_SECRET = "grades-label-secret"     # 라벨 서명 비밀값 (콜백 policy_version 은 라벨에서 옴)
CALLBACK_SECRET = "grades-callback-secret"
GRADES_SETTINGS = dict(DEFAULT_GRADES_SETTINGS)

# 확률 묶음 (C, S, O) — 트리아지 결과가 정해지도록 고름 (문턱 0.9, margin 0.2, C 위험 0.10, S 위험 0.20)
PROBS_O_AUTO = (0.01, 0.02, 0.97)        # O 자동 확정
PROBS_O_PENDING = (0.05, 0.25, 0.70)     # O 판정 · 검토 대기(underclass_risk_s) → 잠정 S
PROBS_O_LOWCONF = (0.05, 0.10, 0.85)     # O 판정 · 검토 대기(low_confidence) → 잠정 O
PROBS_S_AUTO = (0.03, 0.95, 0.02)        # S 자동 확정
PROBS_C_AUTO = (0.95, 0.04, 0.01)        # C 자동 확정


#------------------------------------------------------------------
# 결과 행 dict 만들기 (규칙 시험용, DB 없이)
#------------------------------------------------------------------
def make_row(status:str="success", code:str="O", final_grade=None, provisional_grade=None,
             review_status=None, manual_override:int=0, grade_source=None) -> dict:
    return {"doc_id": "D", "request_id": "r-1", "status": status, "code": code, "final_grade": final_grade,
            "provisional_grade": provisional_grade, "manual_override": manual_override, "review_status": review_status,
            "grade_source": grade_source, "confidence": 0.9, "policy_version": "sha256:p", "created_at": "2026-12-17T00:00:00Z",
            "error_code": None}


#######################################################################################################
# 규칙 시험 (grades.py)
#######################################################################################################
class GradesRuleTest(unittest.TestCase):

    # 공백 · 빈 값 · 중복 정리, 요청 순서 유지
    def test_normalize_ids(self):
        doc_ids, error_message = normalize_doc_ids(raw_ids=[" B", "A", "", "B", "  ", "C"], max_ids=10, max_id_length=5)
        self.assertEqual((doc_ids, error_message), (["B", "A", "C"], ""))

    # 0개 · 상한 초과(중복 제거 뒤 기준) · 긴 ID → 오류
    def test_normalize_errors(self):
        self.assertIn("비어", normalize_doc_ids(raw_ids=["", " "], max_ids=10, max_id_length=5)[1])
        self.assertIn("많습니다", normalize_doc_ids(raw_ids=["A", "B", "C"], max_ids=2, max_id_length=5)[1])
        self.assertEqual(normalize_doc_ids(raw_ids=["A", "A", "B"], max_ids=2, max_id_length=5)[1], "")   # 중복 빼면 2개
        self.assertIn("깁니다", normalize_doc_ids(raw_ids=["A" * 6], max_ids=2, max_id_length=5)[1])

    # 유효 등급 : final → code, 검토 대기면 잠정 등급과 높은 쪽
    def test_effective_grade(self):
        self.assertEqual(effective_grade(make_row(code="O")), "O")                                   # 트리아지 전
        self.assertEqual(effective_grade(make_row(code="O", final_grade="S")), "S")                  # 업무 상속 · 사람 확정
        self.assertEqual(effective_grade(make_row(code="O", final_grade="O", provisional_grade="S",
                                                  review_status="needs_review")), "S")               # 잠정이 높음
        self.assertEqual(effective_grade(make_row(code="C", final_grade="C", provisional_grade="O",
                                                  review_status="pending_approval")), "C")           # 하향 승인 대기는 그대로
        self.assertEqual(effective_grade(make_row(code="O", final_grade="O", provisional_grade="S",
                                                  review_status="reviewed")), "O")                   # 검토 끝나면 잠정 무시
        self.assertIsNone(effective_grade(make_row(code=None)))

    # 사유 코드 5종
    def test_ai_gate_reasons(self):
        self.assertEqual(ai_gate("found", "O", "auto_confirmed", GRADES_SETTINGS), (True, "grade_o"))
        self.assertEqual(ai_gate("found", "O", None, GRADES_SETTINGS), (True, "grade_o"))   # 트리아지 꺼짐
        self.assertEqual(ai_gate("found", "S", "auto_confirmed", GRADES_SETTINGS), (False, "grade_not_o"))
        self.assertEqual(ai_gate("found", "C", "reviewed", GRADES_SETTINGS), (False, "grade_not_o"))
        self.assertEqual(ai_gate("found", "O", "needs_review", GRADES_SETTINGS), (False, "review_pending"))
        self.assertEqual(ai_gate("found", "O", "pending_approval", GRADES_SETTINGS), (False, "review_pending"))
        self.assertEqual(ai_gate("found", None, "auto_confirmed", GRADES_SETTINGS), (False, "grade_not_o"))   # 등급 모름
        self.assertEqual(ai_gate("not_found", None, None, GRADES_SETTINGS), (False, "not_classified"))
        self.assertEqual(ai_gate("error", None, None, GRADES_SETTINGS), (False, "classify_failed"))

    # 실패 항목 : 등급 없음, 직전 성공 등급은 참고로만
    def test_error_entry_keeps_last_success_only_as_reference(self):
        failed_row = make_row(status="error", code=None)
        failed_row["error_code"] = "FILE_NOT_FOUND"
        last_success = make_row(code="O", final_grade="O", review_status="auto_confirmed")
        last_success["request_id"] = "r-0"
        entry = build_grade_entry(doc_id="D", row=failed_row, last_success_row=last_success, grades_settings=GRADES_SETTINGS)
        self.assertEqual((entry["status"], entry["grade"], entry["ai_allowed"], entry["ai_reason"]),
                         ("error", None, False, "classify_failed"))
        self.assertEqual((entry["error_code"], entry["last_success_grade"], entry["last_success_request_id"]),
                         ("FILE_NOT_FOUND", "O", "r-0"))

    # 설정 합치기 : 절이 없으면 기본값, 있으면 덮어씀
    def test_merge_settings(self):
        self.assertEqual(merge_grades_settings({})["AI_ALLOWED_GRADES"], ["O"])
        self.assertEqual(merge_grades_settings({"GRADES_API": None})["MAX_IDS"], 500)
        self.assertEqual(merge_grades_settings({"GRADES_API": {"MAX_IDS": 3}})["MAX_IDS"], 3)


#######################################################################################################
# 저장소 조회 시험 (result_store.get_latest_by_doc_ids)
#######################################################################################################
class StoreLookupTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_grades_store_")
        self.store = result_store_module.ResultStore(db_path=os.path.join(self.work_dir, "grades.db"))
        self.index = 0

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    #------------------------------------------------------------------
    # 결과 한 건 저장 (성공이면 code, 실패면 error)
    #------------------------------------------------------------------
    def _save(self, doc_id, code:str="O", success:bool=True) -> str:
        self.index += 1
        request_id = f"req-{self.index}"
        response_dict = {"request_id": request_id, "source_type": "document", "input_path": f"/x/{self.index}.txt",
                         "status": "success", "elapsed_ms": 1,
                         "result": {"label": "open", "code": code, "confidence": 0.9,
                                    "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9},
                                    "rationale": {}, "processing": {}}}
        if not success:
            response_dict["status"] = "error"
            response_dict["result"] = None
            response_dict["error"] = {"code": "FILE_NOT_FOUND", "message": "없음"}
        self.store.save_result(response_dict, doc_id=doc_id, policy_version="sha256:p1")
        return request_id

    def test_latest_failed_missing_success_only(self):
        self._save("D1", code="S")
        latest_d1 = self._save("D1", code="O")             # D1 : 두 번째가 최신
        success_d2 = self._save("D2", code="C")
        failed_d2 = self._save("D2", success=False)         # D2 : 최신이 실패
        self._save(None, code="C")                          # doc_id 없는 결과는 조회 대상 아님

        rows = self.store.get_latest_by_doc_ids(["D1", "D2", "NOPE"])
        self.assertEqual(set(rows.keys()), {"D1", "D2"})
        self.assertEqual((rows["D1"]["request_id"], rows["D1"]["code"]), (latest_d1, "O"))
        self.assertEqual((rows["D2"]["request_id"], rows["D2"]["status"]), (failed_d2, "error"))
        self.assertEqual(rows["D1"]["policy_version"], "sha256:p1")

        success_rows = self.store.get_latest_by_doc_ids(["D2"], success_only=True)
        self.assertEqual(success_rows["D2"]["request_id"], success_d2)
        self.assertEqual(self.store.get_latest_by_doc_ids([]), {})

    # 500건 넘는 묶음도 나눠서 모두 조회 (자리표시자 개수 한도 대비)
    def test_chunked_lookup(self):
        for doc_index in range(3):
            self._save(f"D{doc_index}")
        many_ids = [f"X{index}" for index in range(1200)] + ["D0", "D1", "D2"]
        rows = self.store.get_latest_by_doc_ids(many_ids)
        self.assertEqual(set(rows.keys()), {"D0", "D1", "D2"})


#######################################################################################################
# API 시험 공통 준비 : 임시 폴더 · 임시 DB · 가짜 분류기 · 설정 사본(트리아지 · 라벨 · 등급 조회 켬)
#######################################################################################################
class GradesTestBase(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_grades_"))

        # 임시 결과 DB
        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "grades.db")
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=self.db_path)

        # 설정 사본
        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(BASE_SETTINGS)
        self.settings["LABEL"] = {"ENABLED": True, "ACTIVE_KEY_ID": "k1", "KEYS": {"k1": LABEL_SECRET},
                                  "OUTPUT_DIR": os.path.join(self.work_dir, "out"),
                                  "APPLY_FORMATS": [".docx"], "TAG_MODE": "sidecar",
                                  "ADS_STREAM_NAME": "moai.label", "SIDECAR_SUFFIX": ".moai-label.json"}
        self.settings["GRADES_API"] = dict(DEFAULT_GRADES_SETTINGS)
        app_module._load_settings = lambda: self.settings

        # 가짜 LLM 분류기 (글 안의 'PROBS c s o' 를 확률로 씀)
        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = ProbFakeClassifier()
        self.file_index = 0

        # 정책 묶음 지문 : 서버 시작(startup_event)을 돌리지 않으므로 시험용 등록부를 넣음 (결과 · 라벨의 policy_version)
        self.saved_registry = app_module._g_policy_registry
        test_registry = PolicyRegistry()
        test_registry._register(name="cso_policy", kind="file", source="test", sha256="sha256:" + "7" * 64)
        app_module._g_policy_registry = test_registry

    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_policy_registry = self.saved_registry
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    #------------------------------------------------------------------
    # 확률을 정한 시험 문서 파일 만들기
    #------------------------------------------------------------------
    def _make_doc(self, probs:tuple) -> str:
        self.file_index += 1
        path = os.path.join(self.work_dir, f"doc{self.file_index}.txt")
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(f"시험 문서 본문입니다. 충분히 긴 글을 넣습니다 {self.file_index}\nPROBS {probs[0]} {probs[1]} {probs[2]}\n")
        return path

    #------------------------------------------------------------------
    # doc_id 를 붙여 동기 분류 (비동기 작업과 같은 저장 경로 _classify_and_save)
    #------------------------------------------------------------------
    def _classify(self, doc_id:str, probs:tuple):
        request = ClassifyRequest(source_type="document", path=self._make_doc(probs))
        return app_module._classify_and_save(request=request, doc_id=doc_id)

    def _grades(self, *doc_ids) -> dict:
        response = app_module.get_grades(doc_ids=",".join(doc_ids))
        entries:dict = {}
        for item in response.items:
            entries[item.doc_id] = item
        return entries

    def _status_code(self, func, *args, **kwargs) -> int:
        with self.assertRaises(HTTPException) as context:
            func(*args, **kwargs)
        return context.exception.status_code


#######################################################################################################
# US1 · US2 API 시험
#######################################################################################################
class GradesApiTest(GradesTestBase):

    # US1 독립 시험 : 3건 분류(1건 사람 확정) + 없는 ID → 등급 · 사람 확정 · not_found
    def test_us1_lookup_with_manual_and_missing(self):
        self._classify("T-1", PROBS_O_AUTO)
        self._classify("T-2", PROBS_C_AUTO)
        s_response = self._classify("T-3", PROBS_S_AUTO)
        # 담당자가 T-3 을 C 로 상향 (상향은 바로 반영)
        app_module.review_result(s_response.request_id, ReviewRequest(action="change", new_grade="C", reason="개인정보 포함"),
                                 x_reviewer="kim")

        entries = self._grades("T-1", "T-2", "T-3", "NOPE")
        self.assertEqual((entries["T-1"].status, entries["T-1"].grade, entries["T-1"].manual_override), ("found", "O", False))
        self.assertEqual(entries["T-1"].grade_source, "content")
        self.assertEqual((entries["T-2"].grade, entries["T-2"].review_status), ("C", "auto_confirmed"))
        self.assertEqual((entries["T-3"].grade, entries["T-3"].manual_override, entries["T-3"].grade_source),
                         ("C", True, "manual"))
        self.assertEqual((entries["NOPE"].status, entries["NOPE"].grade, entries["NOPE"].request_id), ("not_found", None, None))
        # 정책 버전 · 판정 시각 · 요청 ID 가 저장 값 그대로
        saved = app_module.get_result_by_id(entries["T-1"].request_id)
        self.assertEqual(entries["T-1"].policy_version, app_module._g_policy_registry.version)
        self.assertEqual((entries["T-1"].policy_version, entries["T-1"].classified_at),
                         (saved["policy_version"], saved["created_at"]))

    # 같은 문서를 여러 번 분류하면 최신 하나, 최신이 실패면 error (직전 성공은 참고로만)
    def test_us1_latest_and_failed(self):
        self._classify("D-1", PROBS_C_AUTO)
        latest = self._classify("D-1", PROBS_O_AUTO)
        self._classify("D-2", PROBS_O_AUTO)
        failed = app_module._classify_and_save(
            request=ClassifyRequest(source_type="document", path=os.path.join(self.work_dir, "없음.txt")), doc_id="D-2")
        self.assertEqual(failed.status.value, "error")

        entries = self._grades("D-1", "D-2")
        self.assertEqual((entries["D-1"].request_id, entries["D-1"].grade, entries["D-1"].ai_allowed),
                         (latest.request_id, "O", True))
        failed_entry = entries["D-2"]
        self.assertEqual((failed_entry.status, failed_entry.grade, failed_entry.ai_allowed, failed_entry.ai_reason),
                         ("error", None, False, "classify_failed"))
        self.assertEqual(failed_entry.last_success_grade, "O")
        self.assertIsNotNone(failed_entry.error_code)

    # 요청 순서 유지 · 중복 · 빈 값, GET 과 POST 결과가 같음
    def test_order_dedupe_and_post_equals_get(self):
        self._classify("A", PROBS_O_AUTO)
        self._classify("B", PROBS_S_AUTO)
        get_response = app_module.get_grades(doc_ids="B, A,,B,ZZ")
        self.assertEqual([item.doc_id for item in get_response.items], ["B", "A", "ZZ"])
        self.assertEqual((get_response.count, get_response.max_ids), (3, 500))

        post_response = app_module.lookup_grades(GradesLookupRequest(doc_ids=["B", "A", "", "B", "ZZ"]))
        self.assertEqual(post_response.model_dump(), get_response.model_dump())

    # 400 · 503 · 401
    def test_rejections(self):
        self.assertEqual(self._status_code(app_module.get_grades, doc_ids=""), 400)
        self.assertEqual(self._status_code(app_module.get_grades, doc_ids=" , ,"), 400)
        self.assertEqual(self._status_code(app_module.get_grades, doc_ids="X" * 257), 400)
        self.settings["GRADES_API"]["MAX_IDS"] = 3
        self.assertEqual(self._status_code(app_module.lookup_grades, GradesLookupRequest(doc_ids=["1", "2", "3", "4"])), 400)
        app_module.lookup_grades(GradesLookupRequest(doc_ids=["1", "2", "3"]))   # 상한과 같으면 통과
        self.settings["GRADES_API"]["ENABLED"] = False
        self.assertEqual(self._status_code(app_module.get_grades, doc_ids="1"), 503)

        # API 키 : 다른 엔드포인트와 같은 전역 검사
        class FakeUrl:
            def __init__(self, path): self.path = path
        class FakeRequest:
            def __init__(self, path, key):
                self.url = FakeUrl(path)
                self.headers = {"X-API-Key": key} if key else {}
        self.settings["SECURITY"]["API_KEY"] = "grades-key"
        for path in ["/grades", "/grades/lookup"]:
            with self.assertRaises(HTTPException) as caught:
                app_module._verify_api_key(FakeRequest(path, ""))
            self.assertEqual(caught.exception.status_code, 401, path)
            app_module._verify_api_key(FakeRequest(path, "grades-key"))   # 맞는 키는 통과

    # US2 독립 시험 : O 자동 · O 검토 대기 · S · C · 없음 → 허용 · 거부 4 (SC-002 · SC-004)
    def test_us2_ai_gate_matrix(self):
        self._classify("O-AUTO", PROBS_O_AUTO)
        self._classify("O-PENDING", PROBS_O_PENDING)
        self._classify("S-DOC", PROBS_S_AUTO)
        self._classify("C-DOC", PROBS_C_AUTO)
        entries = self._grades("O-AUTO", "O-PENDING", "S-DOC", "C-DOC", "NONE")

        expected = {
            "O-AUTO": ("O", True, "grade_o"),
            "O-PENDING": ("S", False, "review_pending"),   # 잠정 S 가 유효 등급
            "S-DOC": ("S", False, "grade_not_o"),
            "C-DOC": ("C", False, "grade_not_o"),
            "NONE": (None, False, "not_classified"),
        }
        for doc_id, expected_values in expected.items():
            entry = entries[doc_id]
            self.assertEqual((entry.grade, entry.ai_allowed, entry.ai_reason), expected_values, doc_id)

        # SC-004 : C · S 가 허용으로 나오는 경우 0건
        for entry in entries.values():
            if entry.grade in ["C", "S"]:
                self.assertFalse(entry.ai_allowed, entry.doc_id)

    # 사람이 S → O 로 낮추면 승인 대기 동안은 S 로 거부, 승인 뒤 O 로 허용
    def test_downgrade_pending_then_approved(self):
        response = self._classify("DOWN", PROBS_S_AUTO)
        app_module.review_result(response.request_id, ReviewRequest(action="change", new_grade="O", reason="공개 자료 확인"),
                                 x_reviewer="kim")
        pending_entry = self._grades("DOWN")["DOWN"]
        self.assertEqual((pending_entry.grade, pending_entry.review_status, pending_entry.ai_reason),
                         ("S", "pending_approval", "review_pending"))

        app_module.approve_result(response.request_id, ApproveRequest(approve=True), x_reviewer="lee")
        approved_entry = self._grades("DOWN")["DOWN"]
        self.assertEqual((approved_entry.grade, approved_entry.manual_override, approved_entry.ai_allowed),
                         ("O", True, True))

    # BLOCK_WHEN_REVIEW_PENDING=false : 잠정도 O 인 검토 대기 문서는 허용, 잠정 S 는 여전히 거부
    def test_pending_allowed_when_block_off(self):
        self._classify("LOWCONF", PROBS_O_LOWCONF)
        self._classify("RISK-S", PROBS_O_PENDING)
        self.settings["GRADES_API"]["BLOCK_WHEN_REVIEW_PENDING"] = False
        entries = self._grades("LOWCONF", "RISK-S")
        self.assertEqual((entries["LOWCONF"].review_status, entries["LOWCONF"].ai_allowed), ("needs_review", True))
        self.assertEqual((entries["RISK-S"].grade, entries["RISK-S"].ai_reason), ("S", "grade_not_o"))

    # 트리아지가 꺼진 결과(review_status 없음)도 O 면 허용
    def test_triage_off_result(self):
        self.settings["TRIAGE"]["ENABLED"] = False
        self._classify("NOTRIAGE", PROBS_O_AUTO)
        entry = self._grades("NOTRIAGE")["NOTRIAGE"]
        self.assertEqual((entry.review_status, entry.grade, entry.ai_allowed), (None, "O", True))

    # SC-001 : 결과 2,000건 DB 에서 100건 조회 p95 ≤ 200ms (서버 함수 기준)
    def test_sc001_100_ids_p95(self):
        store = result_store_module._g_result_store
        for row_index in range(2000):
            response_dict = {"request_id": f"perf-{row_index}", "source_type": "document",
                             "input_path": f"/x/{row_index}.txt", "status": "success", "elapsed_ms": 1,
                             "result": {"label": "open", "code": "O", "confidence": 0.9, "probs": {}, "rationale": {},
                                        "processing": {}}}
            store.save_result(response_dict, doc_id=f"P-{row_index % 1000}")   # 문서 1,000개 × 2번 분류
        doc_ids = [f"P-{index}" for index in range(0, 1000, 10)]                # 100건
        elapsed_list:list = []
        for _ in range(30):
            start_time = time.time()
            response = app_module.lookup_grades(GradesLookupRequest(doc_ids=doc_ids))
            elapsed_list.append((time.time() - start_time) * 1000)
        self.assertEqual(response.count, 100)
        elapsed_list.sort()
        p95_ms = elapsed_list[int(len(elapsed_list) * 0.95) - 1]
        print(f"\n*SC-001 100건 조회 p95: {p95_ms:.1f}ms")
        self.assertLess(p95_ms, 200)


#######################################################################################################
# US3 : 비동기 분류 콜백 본문과 조회 값 비교
#######################################################################################################
class GradesCallbackTest(GradesTestBase):

    def setUp(self):
        super().setUp()
        self.receiver = CallbackReceiver()
        self.settings["ASYNC"] = {
            "ENABLED": True, "WORKERS": 1, "MAX_QUEUE": 1000, "MAX_ATTEMPTS": 1, "RETRY_DELAY_SEC": 0,
            "RETRY_ERROR_CODES": [], "CALLBACK_SECRET": CALLBACK_SECRET,
            "CALLBACK_RETRIES": 1, "CALLBACK_BACKOFF_SEC": 0.01, "CALLBACK_TIMEOUT_SEC": 3,
            "CALLBACK_ALLOW_HOSTS": ["127.0.0.1"], "URL_HEAD_TIMEOUT_SEC": 1,
        }
        # 작업 저장소 · 콜백 전송기(라벨 포함, 서버 시작 때와 같은 연결) · 워커 (스레드 없이 process_one 으로 돌림)
        self.saved_async = (app_module._g_job_store, app_module._g_job_worker, app_module._g_callback_sender)
        self.job_store = JobStore(db_path=self.db_path)
        self.sender = CallbackSender(job_store=self.job_store, settings_getter=app_module._current_settings,
                                     sleep_func=lambda seconds: None, label_builder=app_module._label_for_callback)
        self.worker = JobWorker(job_store=self.job_store, classify_func=app_module._run_async_job,
                                settings_getter=app_module._current_settings, on_finished=self.sender.dispatch)
        app_module._g_job_store = self.job_store
        app_module._g_callback_sender = self.sender
        app_module._g_job_worker = self.worker

    def tearDown(self):
        self.receiver.close()
        app_module._g_job_store, app_module._g_job_worker, app_module._g_callback_sender = self.saved_async
        super().tearDown()

    # SC-003 : 10건 콜백 본문 등급 · 정책 버전 · 요청 ID = 조회 결과, 그 뒤 사람 변경은 조회에만 반영
    def test_sc003_callback_matches_lookup(self):
        probs_cycle = [PROBS_O_AUTO, PROBS_S_AUTO, PROBS_C_AUTO, PROBS_O_PENDING, PROBS_O_AUTO,
                       PROBS_S_AUTO, PROBS_C_AUTO, PROBS_O_LOWCONF, PROBS_O_AUTO, PROBS_S_AUTO]
        doc_ids:list = []
        for doc_index, probs in enumerate(probs_cycle):
            doc_id = f"CB-{doc_index}"
            doc_ids.append(doc_id)
            app_module.classify_async(AsyncClassifyRequest(doc_id=doc_id, source_type="document",
                                                           path=self._make_doc(probs), callback_url=self.receiver.url))
        for _ in doc_ids:
            self.assertTrue(self.worker.process_one())
        self.assertTrue(wait_until(lambda: len(self.receiver.received) == 10, timeout_sec=10), "콜백 10건이 오지 않음")

        entries = self._grades(*doc_ids)
        matched_count = 0
        for received in self.receiver.received:
            payload = json.loads(received["body"].decode("utf-8"))
            result = payload["result"]["result"]
            entry = entries[payload["doc_id"]]
            # 콜백 쪽 등급 = result.final_grade (없으면 result.code), 검토 대기면 result.provisional_grade 와 높은 쪽
            callback_grade = effective_grade({"final_grade": result.get("final_grade"), "code": result.get("code"),
                                              "provisional_grade": result.get("provisional_grade"),
                                              "review_status": result.get("review_status")})
            self.assertIsNotNone(payload["policy_version"])   # 라벨을 켜서 콜백 policy_version 이 채워짐
            same_values = (entry.grade == callback_grade
                           and entry.policy_version == payload["policy_version"]
                           and entry.request_id == payload["result"]["request_id"]
                           and entry.review_status == result.get("review_status"))
            self.assertTrue(same_values, payload["doc_id"])
            matched_count += 1
        self.assertEqual(matched_count, 10)
        print(f"\n*SC-003 콜백 대 조회 일치: {matched_count}/10")

        # 시나리오 2 : 그 뒤 담당자가 CB-0(O)을 S 로 올리면 콜백은 다시 안 나가고 조회만 바뀜
        app_module.review_result(entries["CB-0"].request_id, ReviewRequest(action="change", new_grade="S", reason="내부 자료"),
                                 x_reviewer="kim")
        changed_entry = self._grades("CB-0")["CB-0"]
        self.assertEqual((changed_entry.grade, changed_entry.manual_override, changed_entry.ai_allowed), ("S", True, False))
        self.assertEqual(len(self.receiver.received), 10)


if __name__ == "__main__":
    unittest.main()
