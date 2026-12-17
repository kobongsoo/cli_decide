#----------------------------------------------------------------------
# moai_decide 정보시스템 단위 등급 집계 시험 (MD-015 US1 · US2) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_n2sf_report -v
# - 출처 : specs/MD-015-n2sf-system-report (spec US1 · US2 수락 시나리오, SC-001 · SC-003)
#----------------------------------------------------------------------
# 확인하는 것 :
#   TagSchemaTest     — 태그 형식 검사 (올바른 값 통과, 공백만 · 빈 값 · 100자 초과 · 제어문자 · 공백 포함은 거절 = HTTP 422)
#   MigrationTest     — 태그 컬럼 없는 옛 DB 를 열면 system_id · repository 컬럼 · 인덱스가 붙고 옛 행은 NULL (US1 수락 1)
#   TagSaveTest       — /classify 태그 저장 · 응답 · 결과 조회, 태그 없는 요청은 NULL, 실패 결과에도 태그, 일괄 분류 항목별 태그 (US1 수락 4)
#   AsyncReclassifyTagTest — /classify/async 작업 결과에 태그, /reclassify 뒤 새 결과에도 태그 유지 (US1 수락 2 · 4)
#   AggregateRuleTest — 집계 규칙 : 최신 결과만 · final_grade 우선 · 미확정 잠정 등급 · 실패 분리 · 미지정 묶음 · 빈 시스템 ·
#                       키 약함 · 텍스트 결과 제외 · 기간 · 저장소 거르기 · PENDING_POLICY=exclude (US2 수락 1~5)
#   Sc001Test         — 시스템 2개 · 문서 20건 시험 DB 의 분포 · 후보 · 미확정이 손 계산과 같음 (SC-001)
#   ReportApiTest     — GET /reports/n2sf : 요약 · 시스템 하나 · 400(html) · 422 · 503 · 401(API 키)
#----------------------------------------------------------------------
# 서버 함수를 직접 부른다 (httpx 가 없어 TestClient 대신 — test_triage · test_grades_api 와 같은 방식)
# 결과 DB 는 늘 임시 폴더에 만든다 (운영 DB data/moai_decide_results.db 는 열지 않음)
#----------------------------------------------------------------------

import copy
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from uuid import uuid4

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi
from pydantic import ValidationError  # pip install pydantic

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.result_store import ResultStore, CREATE_TABLE_SQL
from src.server.schemas import (ClassifyRequest, ClassifyOptions, BatchClassifyRequest, AsyncClassifyRequest,
                               ReclassifyRequest, ReviewRequest)
from src.server.job_queue import JobStore, JobWorker
from src.policy.policy_version import PolicyRegistry
from src.server.report_n2sf import (aggregate_group_rows, build_system_summary, build_system_report,
                                    merge_report_settings, is_valid_tag_query, UNASSIGNED_LABEL)
# 다른 시험의 도우미만 가져옴 (TestCase 클래스를 가져오면 그 시험이 여기서 한 번 더 돌기 때문에 클래스는 가져오지 않음)
from tests.test_triage import ProbFakeClassifier, BASE_SETTINGS

# 확률 묶음 (C, S, O) — 트리아지 문턱 0.9 · margin 0.2 · C 위험 0.10 · S 위험 0.20 기준
PROBS_O_AUTO = (0.01, 0.02, 0.97)        # O 자동 확정
PROBS_O_PENDING = (0.05, 0.25, 0.70)     # O 판정 · 검토 대기(underclass_risk_s) → 잠정 S
PROBS_S_AUTO = (0.03, 0.95, 0.02)        # S 자동 확정
PROBS_C_AUTO = (0.95, 0.04, 0.01)        # C 자동 확정
TEST_POLICY_SHA = "sha256:" + "5" * 64   # 시험용 정책 묶음 지문


#######################################################################################################
# 저장소에 결과를 직접 넣는 도우미 (모델 · 트리아지 없이 집계 규칙만 볼 때)
#######################################################################################################
class StoreFiller:

    def __init__(self, store:ResultStore):
        self.store = store
        self.count = 0

    #------------------------------------------------------------------
    # 결과 한 건 저장
    # -in : doc_id = 'D-1' (None 이면 키 약함 — 입력 경로로 묶음)
    # -option : code = 'C' · 'S' · 'O' / status = 'success' · 'error'
    # -option : system_id · repository = 태그 (None 이면 미지정)
    # -option : review_status · provisional_grade · final_grade = 검토 칸
    # -option : source_type = 'document' · 'text' / created_at = '2026-12-01T10:00:00+00:00'
    # -out: request_id:str
    #------------------------------------------------------------------
    def put(self, doc_id, code:str = "O", status:str = "success", system_id=None, repository=None,
            review_status=None, provisional_grade=None, final_grade=None, source_type:str = "document",
            created_at:str = "2026-12-10T10:00:00+00:00", input_path:str = "", policy_version:str = TEST_POLICY_SHA) -> str:
        self.count += 1
        request_id = f"req-{self.count}-{uuid4().hex[:6]}"
        if not input_path:
            input_path = f"/data/{doc_id or 'nokey'}-{self.count}.txt"

        # 성공 결과 · 실패 결과 모양
        label_of_code = {"C": "critical", "S": "secure", "O": "open"}
        result = None
        error = None
        if status == "success":
            result = {"label": label_of_code[code], "code": code, "confidence": 0.9,
                      "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9},
                      "rationale": {"primary_reason": "r", "keywords": []}, "processing": {}}
        else:
            error = {"code": "PARSE_ERROR", "message": "시험 실패"}
        response_dict = {"request_id": request_id, "source_type": source_type, "input_path": input_path,
                         "status": status, "result": result, "error": error, "elapsed_ms": 1, "timestamp": created_at}

        # 검토 칸 (final_grade 가 없으면 판정 등급)
        review = None
        if status == "success":
            review = {"review_status": review_status, "provisional_grade": provisional_grade,
                      "final_grade": final_grade or code}

        options = {"system_id": system_id, "repository": repository}
        saved_id = self.store.save_result(response_dict, doc_id=doc_id, review=review, options=options,
                                          policy_version=policy_version)
        assert saved_id > 0, f'save failed'
        return request_id


#######################################################################################################
# 태그 형식
#######################################################################################################
class TagSchemaTest(unittest.TestCase):

    # 올바른 태그 (영문 · 숫자 · 한글 · . _ : / -)
    def test_valid_tags(self):
        for value in ["HR-01", "nas1", "인사시스템", "vol/hr_2026.a:1", "A" * 100]:
            options = ClassifyOptions(system_id=value, repository=value)
            self.assertEqual((options.system_id, options.repository), (value, value))
        # 태그 없이도 됨 (기본 None — 기존 요청 그대로)
        self.assertEqual((ClassifyOptions().system_id, ClassifyOptions().repository), (None, None))

    # 공백만 · 빈 값 · 100자 초과(200자 초과 포함) · 제어문자 · 가운데 공백 → 거절 (FastAPI 가 422 로 돌려줌, US1 수락 3)
    def test_invalid_tags(self):
        for bad_value in ["   ", "", "A" * 101, "A" * 201, "HR\x01", "HR\n01", "HR 01", "<script>", "a;b"]:
            with self.assertRaises(ValidationError, msg=repr(bad_value)):
                ClassifyOptions(system_id=bad_value)
            with self.assertRaises(ValidationError, msg=repr(bad_value)):
                ClassifyOptions(repository=bad_value)
            self.assertFalse(is_valid_tag_query(value=bad_value), repr(bad_value))

    # 조회 인자 : '(미지정)' 은 시스템 이름으로만 허용
    def test_query_unassigned(self):
        self.assertTrue(is_valid_tag_query(value=UNASSIGNED_LABEL, allow_unassigned=True))
        self.assertFalse(is_valid_tag_query(value=UNASSIGNED_LABEL))


#######################################################################################################
# 옛 DB 자동 마이그레이션 (US1 수락 1)
#######################################################################################################
class MigrationTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_n2sf_mig_")

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_old_db_gets_columns(self):
        # 1) 처음 판 표(태그 컬럼 없음)에 옛 행 하나
        db_path = os.path.join(self.work_dir, "old.db")
        conn = sqlite3.connect(db_path)
        conn.execute(CREATE_TABLE_SQL)
        conn.execute("INSERT INTO classify_results (request_id, source_type, input_path, status, code, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", ("old-1", "document", "/old.txt", "success", "S", "2026-12-01T00:00:00"))
        conn.commit()
        conn.close()

        # 2) 저장소로 열면 컬럼 · 인덱스가 붙음
        store = ResultStore(db_path=db_path)
        conn = sqlite3.connect(db_path)
        column_names:list = []
        for column_row in conn.execute("PRAGMA table_info(classify_results)").fetchall():
            column_names.append(column_row[1])
        index_names:list = []
        for index_row in conn.execute("PRAGMA index_list(classify_results)").fetchall():
            index_names.append(index_row[1])
        conn.close()
        self.assertIn("system_id", column_names)
        self.assertIn("repository", column_names)
        self.assertIn("idx_system_id", index_names)

        # 3) 옛 행은 NULL, 집계에서는 '(미지정)'
        old_row = store.get_result("old-1")
        self.assertEqual((old_row["system_id"], old_row["repository"]), (None, None))
        summary = build_system_summary(store=store, report_settings=merge_report_settings({}))
        self.assertEqual([(item["system_id"], item["total"], item["by_grade"]["S"]) for item in summary["systems"]],
                         [(UNASSIGNED_LABEL, 1, 1)])

        # 4) 두 번 열어도 오류 없음 (이미 있는 컬럼은 건너뜀)
        ResultStore(db_path=db_path)


#######################################################################################################
# 서버 함수로 분류하는 시험의 공통 준비 (임시 DB · 설정 사본 · 가짜 LLM)
#######################################################################################################
class ServerTestBase(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_n2sf_"))

        # 임시 결과 DB
        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "n2sf.db")
        result_store_module._g_result_store = ResultStore(db_path=self.db_path)

        # 설정 사본
        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(BASE_SETTINGS)
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["REPORT_N2SF"] = {"ENABLED": True, "PENDING_POLICY": "provisional", "EXCLUDE_SOURCE_TYPES": ["text"]}
        app_module._load_settings = lambda: self.settings

        # 가짜 LLM 분류기 (글 안의 'PROBS c s o' 를 확률로 씀)
        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = ProbFakeClassifier()
        self.file_index = 0

        # 정책 묶음 지문 (서버 시작을 돌리지 않으므로 시험용 등록부)
        self.saved_registry = app_module._g_policy_registry
        test_registry = PolicyRegistry()
        test_registry._register(name="cso_policy", kind="file", source="test", sha256=TEST_POLICY_SHA)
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
    # 동기 분류 (/classify 와 같은 저장 경로), 태그는 options 로
    #------------------------------------------------------------------
    def _classify(self, probs:tuple, doc_id=None, path:str = "", **options):
        if not path:
            path = self._make_doc(probs)
        request = ClassifyRequest(source_type="document", path=path, options=options)
        return app_module._classify_and_save(request=request, doc_id=doc_id)

    def _stored(self, request_id:str) -> dict:
        return result_store_module._g_result_store.get_result(request_id)

    def _status_code(self, func, *args, **kwargs) -> int:
        with self.assertRaises(HTTPException) as context:
            func(*args, **kwargs)
        return context.exception.status_code


#######################################################################################################
# US1 : 태그 저장 · 응답 · 조회
#######################################################################################################
class TagSaveTest(ServerTestBase):

    # US1 독립 시험 : 태그를 주면 응답 · 결과 조회에 나옴
    def test_tag_saved_and_returned(self):
        response = self._classify(PROBS_S_AUTO, doc_id="D-1", system_id="HR-01", repository="nas1")
        self.assertEqual((response.status.value, response.system_id, response.repository), ("success", "HR-01", "nas1"))

        stored = app_module.get_result_by_id(response.request_id)
        self.assertEqual((stored["system_id"], stored["repository"]), ("HR-01", "nas1"))
        self.assertEqual((stored["options"]["system_id"], stored["options"]["repository"]), ("HR-01", "nas1"))

        # 목록 조회에도 나옴
        listed = result_store_module._g_result_store.list_results(limit=10)
        self.assertEqual((listed[0]["system_id"], listed[0]["repository"]), ("HR-01", "nas1"))

    # 태그 없이 보낸 기존 요청 : 등급 · 검토 결과는 그대로, 태그 칸만 null (SC-003)
    def test_untagged_request_unchanged(self):
        response = self._classify(PROBS_O_PENDING, doc_id="D-2")
        self.assertEqual((response.system_id, response.repository), (None, None))
        self.assertEqual((response.result.code, response.result.review_status, response.result.provisional_grade),
                         ("O", "needs_review", "S"))
        stored = self._stored(response.request_id)
        self.assertEqual((stored["system_id"], stored["repository"]), (None, None))

    # 실패한 분류도 태그와 함께 저장 (집계에서 '실패 n건'으로 셈)
    def test_failed_result_keeps_tag(self):
        missing_path = os.path.join(self.work_dir, "없음.txt")
        response = self._classify(PROBS_O_AUTO, doc_id="D-3", path=missing_path, system_id="HR-01")
        self.assertEqual((response.status.value, response.system_id), ("error", "HR-01"))
        self.assertEqual(self._stored(response.request_id)["system_id"], "HR-01")

    # 일괄 분류 : 항목마다 자기 태그로 저장 (US1 수락 4)
    def test_batch_items_keep_own_tags(self):
        requests = [
            ClassifyRequest(source_type="document", path=self._make_doc(PROBS_C_AUTO), options={"system_id": "HR-01", "repository": "nas1"}),
            ClassifyRequest(source_type="document", path=self._make_doc(PROBS_O_AUTO), options={"system_id": "FIN-02"}),
            ClassifyRequest(source_type="document", path=self._make_doc(PROBS_O_AUTO)),
        ]
        batch_response = app_module.classify_batch(BatchClassifyRequest(requests=requests))
        tags:list = []
        for item in batch_response.results:
            stored = self._stored(item.response.request_id)
            tags.append((stored["system_id"], stored["repository"], item.response.system_id))
        self.assertEqual(tags, [("HR-01", "nas1", "HR-01"), ("FIN-02", None, "FIN-02"), (None, None, None)])


#######################################################################################################
# US1 : 비동기 작업 · 재분류에서 태그 유지 (US1 수락 2 · 4)
#######################################################################################################
class AsyncReclassifyTagTest(ServerTestBase):

    def setUp(self):
        super().setUp()
        self.settings["ASYNC"] = {"ENABLED": True, "MAX_QUEUE": 100, "MAX_ATTEMPTS": 1}
        self.settings["RECLASSIFY"] = {"MAX_BATCH": 10, "PRIORITY": 1}
        self.saved_jobs = (app_module._g_job_store, app_module._g_job_worker)
        app_module._g_job_store = JobStore(db_path=self.db_path)
        app_module._g_job_worker = None   # 시험에서는 작업을 직접 처리
        self.worker = JobWorker(job_store=app_module._g_job_store, classify_func=app_module._run_async_job,
                                settings_getter=lambda: self.settings)

    def tearDown(self):
        app_module._g_job_store, app_module._g_job_worker = self.saved_jobs
        super().tearDown()

    def _run_jobs(self) -> int:
        count = 0
        while self.worker.process_one():
            count += 1
        return count

    # /classify/async : 항목별 options 태그로 저장
    def test_async_job_saves_tag(self):
        accepted = app_module.classify_async(AsyncClassifyRequest(
            doc_id="A-1", source_type="document", path=self._make_doc(PROBS_S_AUTO),
            options={"system_id": "HR-01", "repository": "nas2"}))
        self.assertEqual(self._run_jobs(), 1)
        job = app_module._g_job_store.get_job(accepted.job_id)
        stored = self._stored(job["request_id"])
        self.assertEqual((stored["doc_id"], stored["system_id"], stored["repository"]), ("A-1", "HR-01", "nas2"))

    # /reclassify : 새 결과에도 원래 태그 (재분류는 저장된 options 를 그대로 다시 보냄)
    def test_reclassify_keeps_tag(self):
        first = self._classify(PROBS_S_AUTO, doc_id="R-1", system_id="HR-01", repository="nas1")
        self._classify(PROBS_O_AUTO, doc_id="R-2")   # 태그 없는 문서도 함께 재분류

        created = app_module.create_reclassify(ReclassifyRequest(doc_ids=["R-1", "R-2"]))
        self.assertEqual((created["total"], created["queued"]), (2, 2))
        self.assertEqual(self._run_jobs(), 2)

        latest_rows = result_store_module._g_result_store.get_latest_by_doc_ids(doc_ids=["R-1", "R-2"])
        self.assertNotEqual(latest_rows["R-1"]["request_id"], first.request_id)   # 새 결과
        new_r1 = self._stored(latest_rows["R-1"]["request_id"])
        new_r2 = self._stored(latest_rows["R-2"]["request_id"])
        self.assertEqual((new_r1["system_id"], new_r1["repository"]), ("HR-01", "nas1"))
        self.assertEqual((new_r2["system_id"], new_r2["repository"]), (None, None))
        # 재분류 표시는 태그 옵션에 섞여 들어가지 않음
        self.assertNotIn("_reclassify", new_r1["options"] or {})


#######################################################################################################
# US2 : 집계 규칙 (저장소에 직접 넣은 결과)
#######################################################################################################
class AggregateRuleTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_n2sf_rule_")
        self.store = ResultStore(db_path=os.path.join(self.work_dir, "rule.db"))
        self.filler = StoreFiller(self.store)
        self.report_settings = merge_report_settings({"REPORT_N2SF": {"PENDING_POLICY": "provisional"}})

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _report(self, system_id:str, **kwargs) -> dict:
        return build_system_report(store=self.store, report_settings=self.report_settings, system_id=system_id, **kwargs)

    # US2 수락 1 : 같은 문서 O → C 면 최신(C)만 셈
    def test_latest_result_only(self):
        self.filler.put("D-1", code="O", system_id="HR-01")
        self.filler.put("D-1", code="C", system_id="HR-01")
        summary = self._report("HR-01")["summary"]
        self.assertEqual((summary["total"], summary["by_grade"], summary["candidate_grade"]),
                         (1, {"C": 1, "S": 0, "O": 0}, "C"))

    # 사용자 결정 1 : 같은 문서가 다른 시스템 태그로 다시 분류되면 최신 결과의 태그 하나만
    def test_latest_tag_wins(self):
        self.filler.put("D-1", code="C", system_id="HR-01")
        self.filler.put("D-1", code="S", system_id="FIN-02")
        self.assertEqual(self._report("HR-01")["summary"]["total"], 0)
        self.assertEqual(self._report("FIN-02")["summary"]["by_grade"]["S"], 1)

    # US2 수락 2 : 사람이 최종 등급을 바꿨으면 final_grade (판정 O → 사람 C)
    def test_final_grade_first(self):
        self.filler.put("D-1", code="O", final_grade="C", review_status="reviewed", system_id="HR-01")
        summary = self._report("HR-01")["summary"]
        self.assertEqual((summary["by_grade"]["C"], summary["candidate_grade"], summary["by_review_status"]["reviewed"]),
                         (1, "C", 1))

    # US2 수락 3 : 검토 대기면 잠정 등급으로 후보 계산 + 미확정 n건 (provisional 정책)
    def test_pending_uses_provisional(self):
        self.filler.put("D-1", code="O", system_id="HR-01")
        self.filler.put("D-2", code="O", review_status="needs_review", provisional_grade="S", system_id="HR-01")
        # 하향 승인 대기 : final C 그대로 (요청 등급은 pending_grade — 승인 전에는 반영 안 함)
        self.filler.put("D-3", code="C", review_status="pending_approval", provisional_grade=None, system_id="HR-01")
        report = self._report("HR-01")
        summary = report["summary"]
        self.assertEqual((summary["by_grade"], summary["candidate_grade"], summary["pending"], summary["pending_by_grade"]),
                         ({"C": 1, "S": 1, "O": 1}, "C", 2, {"C": 1, "S": 1, "O": 0}))
        self.assertIn("미확정 2건", report["candidate_note"])
        self.assertIn("확정은 보안 담당자", report["candidate_note"])

    # PENDING_POLICY=exclude : 미확정은 분포 · 후보에서 빼고 건수만
    def test_pending_exclude_policy(self):
        self.report_settings = merge_report_settings({"REPORT_N2SF": {"PENDING_POLICY": "exclude"}})
        self.filler.put("D-1", code="O", system_id="HR-01")
        self.filler.put("D-2", code="O", review_status="needs_review", provisional_grade="C", system_id="HR-01")
        report = self._report("HR-01")
        summary = report["summary"]
        self.assertEqual((summary["total"], summary["graded"], summary["by_grade"], summary["candidate_grade"], summary["pending"]),
                         (2, 1, {"C": 0, "S": 0, "O": 1}, "O", 1))
        self.assertIn("뺐습니다", report["candidate_note"])
        # 잘못된 값은 안전한 provisional 로
        self.assertEqual(merge_report_settings({"REPORT_N2SF": {"PENDING_POLICY": "xx"}})["PENDING_POLICY"], "provisional")

    # US2 수락 4 : 최신이 실패면 분포에서 빼고 실패 n건 (직전 성공 등급도 세지 않음 — 문서 단위 최신 결과 기준)
    def test_failed_separated(self):
        self.filler.put("D-1", code="S", system_id="HR-01")
        self.filler.put("D-2", code="C", system_id="HR-01")
        self.filler.put("D-2", status="error", system_id="HR-01")
        summary = self._report("HR-01")["summary"]
        self.assertEqual((summary["total"], summary["graded"], summary["failed"], summary["by_grade"], summary["candidate_grade"]),
                         (2, 1, 1, {"C": 0, "S": 1, "O": 0}, "S"))
        self.assertEqual(summary["ratio"], {"C": 0.0, "S": 1.0, "O": 0.0})

    # US2 수락 5 : 태그 없는 결과는 '(미지정)' 묶음, 맨 끝 · 미지정 수
    def test_unassigned_group(self):
        self.filler.put("D-1", code="S", system_id="HR-01")
        self.filler.put("D-2", code="C")
        self.filler.put("D-3", code="O", system_id="AAA")
        summary = build_system_summary(store=self.store, report_settings=self.report_settings)
        self.assertEqual([item["system_id"] for item in summary["systems"]], ["AAA", "HR-01", UNASSIGNED_LABEL])
        self.assertEqual((summary["total"], summary["unassigned"]), (3, 1))
        # '(미지정)' 을 시스템 이름으로 부르면 태그 없는 결과만
        self.assertEqual(self._report(UNASSIGNED_LABEL)["summary"]["candidate_grade"], "C")

    # Edge : 결과 0건인 시스템 → 404 가 아니라 빈 집계
    def test_empty_system(self):
        report = self._report("NOPE-9")
        summary = report["summary"]
        self.assertEqual((summary["total"], summary["candidate_grade"], summary["ratio"], report["policy"]["versions"]),
                         (0, None, {}, {}))
        self.assertEqual(report["candidate_note"], "시스템 등급 후보입니다 — 확정은 보안 담당자가 합니다.")

    # 키 약함(doc_id 없음)은 경로로 묶음, 같은 경로 두 번이면 한 문서
    def test_key_weak(self):
        self.filler.put(None, code="O", system_id="HR-01", input_path="/nas/a.txt")
        self.filler.put(None, code="S", system_id="HR-01", input_path="/nas/a.txt")
        self.filler.put("D-1", code="O", system_id="HR-01")
        summary = self._report("HR-01")["summary"]
        self.assertEqual((summary["total"], summary["key_weak"], summary["by_grade"]), (2, 1, {"C": 0, "S": 1, "O": 1}))

    # MD-014 짧은 텍스트 결과(source_type='text')는 빼고, 설정에서 빼지 않으면 셈
    def test_text_results_excluded(self):
        self.filler.put("D-1", code="O", system_id="HR-01")
        self.filler.put(None, code="C", source_type="text", input_path="text:sha256:abc")
        summary = build_system_summary(store=self.store, report_settings=self.report_settings)
        self.assertEqual((summary["total"], summary["unassigned"]), (1, 0))
        include_settings = merge_report_settings({"REPORT_N2SF": {"EXCLUDE_SOURCE_TYPES": []}})
        summary = build_system_summary(store=self.store, report_settings=include_settings)
        self.assertEqual((summary["total"], summary["unassigned"]), (2, 1))

    # 기간 : 그 기간에 만든 결과 중 최신 (until 이 날짜만이면 그날 끝까지)
    def test_period_filter(self):
        self.filler.put("D-1", code="O", system_id="HR-01", created_at="2026-12-01T09:00:00+00:00")
        self.filler.put("D-1", code="C", system_id="HR-01", created_at="2026-12-15T09:00:00+00:00")
        self.filler.put("D-2", code="S", system_id="HR-01", created_at="2026-12-05T23:59:00+00:00")
        until_5 = self._report("HR-01", until="2026-12-05")
        self.assertEqual((until_5["summary"]["by_grade"], until_5["period"]), ({"C": 0, "S": 1, "O": 1}, {"since": None, "until": "2026-12-05"}))
        since_10 = self._report("HR-01", since="2026-12-10")["summary"]
        self.assertEqual((since_10["total"], since_10["candidate_grade"]), (1, "C"))

    # 저장소로 좁히기 · 저장소별 수 · 정책 지문별 수
    def test_repository_and_policy(self):
        self.filler.put("D-1", code="C", system_id="HR-01", repository="nas1")
        self.filler.put("D-2", code="O", system_id="HR-01", repository="nas2", policy_version="sha256:old")
        self.filler.put("D-3", code="O", system_id="HR-01")
        report = self._report("HR-01")
        self.assertEqual(report["summary"]["repositories"], {"nas1": 1, "nas2": 1, UNASSIGNED_LABEL: 1})
        self.assertEqual(report["policy"]["versions"], {TEST_POLICY_SHA: 2, "sha256:old": 1})
        nas2 = self._report("HR-01", repository="nas2")
        self.assertEqual((nas2["repository"], nas2["summary"]["total"], nas2["summary"]["candidate_grade"]), ("nas2", 1, "O"))

    # 묶음 수 목록만으로 집계 (DB 없이 규칙 확인)
    def test_aggregate_rows_directly(self):
        group_rows = [
            {"status": "success", "code": "S", "final_grade": "S", "review_status": "auto_confirmed", "doc_count": 3,
             "key_weak": 0, "repository": "r", "policy_version": "p"},
            {"status": "success", "code": "O", "final_grade": "O", "review_status": None, "doc_count": 6,
             "key_weak": 1, "repository": None, "policy_version": None},
        ]
        aggregate = aggregate_group_rows(group_rows=group_rows, pending_policy="provisional")
        self.assertEqual((aggregate["total"], aggregate["candidate_grade"], aggregate["key_weak"]), (9, "S", 6))
        self.assertEqual(aggregate["by_review_status"]["untriaged"], 6)
        self.assertEqual(aggregate["policy_versions"], {"p": 3, "(없음)": 6})


#######################################################################################################
# SC-001 : 시스템 2개 · 문서 20건 — 손 계산과 100% 일치
#######################################################################################################
class Sc001Test(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_n2sf_sc001_")
        self.store = ResultStore(db_path=os.path.join(self.work_dir, "sc001.db"))
        filler = StoreFiller(self.store)
        # HR-01 : 문서 14건 (spec 예시 C 1 · S 3 · O 6 + 미확정 2 · 실패 1 · 재분류 1)
        filler.put("HR-C1", code="C", system_id="HR-01")
        for index in range(3):
            filler.put(f"HR-S{index}", code="S", system_id="HR-01")
        for index in range(6):
            filler.put(f"HR-O{index}", code="O", system_id="HR-01")
        filler.put("HR-P1", code="O", review_status="needs_review", provisional_grade="S", system_id="HR-01")   # 잠정 S
        filler.put("HR-P2", code="O", review_status="needs_review", provisional_grade="O", system_id="HR-01")   # 잠정 O
        filler.put("HR-F1", status="error", system_id="HR-01")                                                 # 실패
        filler.put("HR-R1", code="C", system_id="HR-01")
        filler.put("HR-R1", code="O", final_grade="O", review_status="reviewed", system_id="HR-01")             # 사람 하향 → O
        # FIN-02 : 문서 4건 모두 O (1건은 키 약함)
        for index in range(3):
            filler.put(f"FIN-O{index}", code="O", system_id="FIN-02")
        filler.put(None, code="O", system_id="FIN-02", input_path="/fin/x.txt")
        # 미지정 2건
        filler.put("U-1", code="S")
        filler.put("U-2", code="O")
        self.report_settings = merge_report_settings({})

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_hand_counts(self):
        # 손 계산 : HR-01 = C1 · S(3+잠정1)=4 · O(6+잠정1+사람1)=8 → 분포 13, 실패 1, 미확정 2, 전체 14
        hr = build_system_report(store=self.store, report_settings=self.report_settings, system_id="HR-01")["summary"]
        self.assertEqual((hr["total"], hr["graded"], hr["failed"], hr["pending"]), (14, 13, 1, 2))
        self.assertEqual((hr["by_grade"], hr["candidate_grade"]), ({"C": 1, "S": 4, "O": 8}, "C"))
        self.assertEqual(hr["ratio"], {"C": round(1 / 13, 4), "S": round(4 / 13, 4), "O": round(8 / 13, 4)})
        fin = build_system_report(store=self.store, report_settings=self.report_settings, system_id="FIN-02")["summary"]
        self.assertEqual((fin["total"], fin["by_grade"], fin["candidate_grade"], fin["key_weak"]),
                         (4, {"C": 0, "S": 0, "O": 4}, "O", 1))

        # 요약 목록 : 20건 = 14 + 4 + 미지정 2
        summary = build_system_summary(store=self.store, report_settings=self.report_settings)
        lines:list = []
        for item in summary["systems"]:
            lines.append((item["system_id"], item["total"], item["candidate_grade"], item["pending"], item["failed"]))
        self.assertEqual(lines, [("FIN-02", 4, "O", 0, 0), ("HR-01", 14, "C", 2, 1), (UNASSIGNED_LABEL, 2, "S", 0, 0)])
        self.assertEqual((summary["total"], summary["unassigned"]), (20, 2))


#######################################################################################################
# US2 : GET /reports/n2sf (서버 함수)
#######################################################################################################
class ReportApiTest(ServerTestBase):

    # US2 독립 시험 + 실제 분류 경로 : 트리아지 검토 대기 · 사람 상향이 집계에 반영
    def test_report_via_classify(self):
        self._classify(PROBS_C_AUTO, doc_id="H-1", system_id="HR-01", repository="nas1")
        self._classify(PROBS_O_PENDING, doc_id="H-2", system_id="HR-01")          # 검토 대기, 잠정 S
        s_response = self._classify(PROBS_S_AUTO, doc_id="F-1", system_id="FIN-02")
        self._classify(PROBS_O_AUTO, doc_id="F-2", system_id="FIN-02")
        # 담당자가 F-1 을 C 로 상향 (바로 반영)
        app_module.review_result(s_response.request_id, ReviewRequest(action="change", new_grade="C", reason="개인정보 포함"),
                                 x_reviewer="kim")

        hr = app_module.get_n2sf_report(system_id="HR-01")
        self.assertEqual((hr.system_id, hr.summary.total, hr.summary.by_grade, hr.summary.candidate_grade, hr.summary.pending),
                         ("HR-01", 2, {"C": 1, "S": 1, "O": 0}, "C", 1))
        self.assertEqual(hr.policy["versions"], {app_module._g_policy_registry.version: 2})   # 정책 묶음 지문 (구성 요소 지문의 묶음)
        fin = app_module.get_n2sf_report(system_id="FIN-02")
        self.assertEqual((fin.summary.by_grade, fin.summary.candidate_grade, fin.summary.by_review_status["reviewed"]),
                         ({"C": 1, "S": 0, "O": 1}, "C", 1))

        summary = app_module.get_n2sf_report()
        self.assertEqual([(item.system_id, item.candidate_grade) for item in summary.systems], [("FIN-02", "C"), ("HR-01", "C")])
        self.assertEqual(summary.pending_policy, "provisional")

    # 400 (html · csv 는 US3) · 422 (태그 · 기간 형식) · 503 (꺼짐)
    def test_rejections(self):
        self.assertEqual(self._status_code(app_module.get_n2sf_report, system_id="HR-01", format="html"), 400)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, system_id="HR-01", format="csv"), 400)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, system_id="HR 01"), 422)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, system_id="HR-01", repository="a\x01"), 422)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, since="어제"), 422)
        app_module.get_n2sf_report(system_id=UNASSIGNED_LABEL, since="2026-12-01", until="2026-12-17T23:00:00")   # 통과
        self.settings["REPORT_N2SF"]["ENABLED"] = False
        self.assertEqual(self._status_code(app_module.get_n2sf_report), 503)

    # 401 : 다른 엔드포인트와 같은 전역 API 키 검사 (FR-010)
    def test_api_key(self):
        class FakeUrl:
            def __init__(self, path): self.path = path
        class FakeRequest:
            def __init__(self, path, key):
                self.url = FakeUrl(path)
                self.headers = {"X-API-Key": key} if key else {}
        self.settings["SECURITY"]["API_KEY"] = "n2sf-key"
        with self.assertRaises(HTTPException) as caught:
            app_module._verify_api_key(FakeRequest("/reports/n2sf", ""))
        self.assertEqual(caught.exception.status_code, 401)
        app_module._verify_api_key(FakeRequest("/reports/n2sf", "n2sf-key"))   # 맞는 키는 통과


if __name__ == "__main__":
    unittest.main()
