#----------------------------------------------------------------------
# moai_decide 정보시스템 단위 등급 집계 · 제출용 리포트 · 태그 일괄 지정 시험 (MD-015 US1 ~ US4) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_n2sf_report -v
# - 출처 : specs/MD-015-n2sf-system-report (spec US1 · US2 · US3 수락 시나리오, SC-001 · SC-003 · SC-004)
# - [bong][2026-12-17] US3 시험 추가. 10만 건 성능 시험(T017)은 MOAI_SLOW_TESTS=1 일 때만 돈다 :
#     MOAI_SLOW_TESTS=1 .venv/bin/python -m unittest tests.test_n2sf_report.PerfTest -v
#----------------------------------------------------------------------
# 확인하는 것 :
#   TagSchemaTest     — 태그 형식 검사 (올바른 값 통과, 공백만 · 빈 값 · 100자 초과 · 제어문자 · 공백 포함은 거절 = HTTP 422)
#   MigrationTest     — 태그 컬럼 없는 옛 DB 를 열면 system_id · repository 컬럼 · 인덱스가 붙고 옛 행은 NULL (US1 수락 1)
#   TagSaveTest       — /classify 태그 저장 · 응답 · 결과 조회, 태그 없는 요청은 NULL, 실패 결과에도 태그, 일괄 분류 항목별 태그 (US1 수락 4)
#   AsyncReclassifyTagTest — /classify/async 작업 결과에 태그, /reclassify 뒤 새 결과에도 태그 유지 (US1 수락 2 · 4)
#   AggregateRuleTest — 집계 규칙 : 최신 결과만 · final_grade 우선 · 미확정 잠정 등급 · 실패 분리 · 미지정 묶음 · 빈 시스템 ·
#                       키 약함 · 텍스트 결과 제외 · 기간 · 저장소 거르기 · PENDING_POLICY=exclude (US2 수락 1~5)
#   Sc001Test         — 시스템 2개 · 문서 20건 시험 DB 의 분포 · 후보 · 미확정이 손 계산과 같음 (SC-001)
#   ReportApiTest     — GET /reports/n2sf : 요약 · 시스템 하나 · 400(모르는 형식 · system_id 없는 html) · 422 · 503 · 401(API 키)
#   [bong][2026-12-17] US3 :
#   EffectiveGradeSqlTest — SQL 현재 등급 식이 grades.effective_grade 와 모든 조합에서 같음
#   SampleTest        — 표본 : 그 등급 확률 높은 순 · 같으면 최근 순 · 상한, C 가리기, exclude 정책 (US3 수락 1)
#   LoweringTest      — 하향 이력 : 검토 하향 요청 · 승인(사유 · 승인자 · 시각) + 등급 변경 하향, 두 표 빠짐없이 · 다른 시스템 제외 · 기간 (수락 2 · 4, SC-004)
#   RenderTest        — HTML 4개 절 · 이스케이프 · 외부 자원 없음 · 취급 등급, CSV BOM · 머리글 · 실패 줄 · 수식 주입 막기 · 가리기 (수락 3)
#   ReportFileApiTest — format=html|csv 응답 (Content-Type · Content-Disposition · X-Report-Handling-Grade), samples 인자
#   PerfTest          — (느림) 10만 건 합성 DB 에서 JSON · HTML · CSV 만드는 시간 (T017)
#   [bong][2026-12-17] US4 :
#   TagAssignTest     — 미리보기 → 적용(등급 · 검토 · 이력 불변, options_json 에도 태그), 안전 장치(409 · 422 · 400 · 503 · 상한),
#                       doc_ids · overwrite · 저장소 생략 · 경로의 % _ 글자, 되돌리기(이후 바뀐 행 건너뜀 · 409 · 404)
#   TagAssignReclassifyTest — 일괄 지정한 결과를 재분류해도 새 결과에 태그
#----------------------------------------------------------------------
# 서버 함수를 직접 부른다 (httpx 가 없어 TestClient 대신 — test_triage · test_grades_api 와 같은 방식)
# 결과 DB 는 늘 임시 폴더에 만든다 (운영 DB data/moai_decide_results.db 는 열지 않음)
#----------------------------------------------------------------------

import copy
import csv
import io
import itertools
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from uuid import uuid4

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi
from pydantic import ValidationError  # pip install pydantic

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.result_store import ResultStore, CREATE_TABLE_SQL, EFFECTIVE_GRADE_SQL
from src.server.schemas import (ClassifyRequest, ClassifyOptions, BatchClassifyRequest, AsyncClassifyRequest,
                               ReclassifyRequest, ReviewRequest, ApproveRequest, TagAssignRequest)
from src.server.job_queue import JobStore, JobWorker
from src.policy.policy_version import PolicyRegistry
from src.server.report_n2sf import (aggregate_group_rows, build_system_summary, build_system_report,
                                    merge_report_settings, is_valid_tag_query, UNASSIGNED_LABEL,
                                    build_full_report, render_html, render_csv, make_scope, CSV_HEADER, MASKED_TEXT)
from src.server.grades import effective_grade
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
            created_at:str = "2026-12-10T10:00:00+00:00", input_path:str = "", policy_version:str = TEST_POLICY_SHA,
            probs=None, rationale=None) -> str:
        # [bong][2026-12-17] US3 : probs({critical, secure, open}) · rationale 인자 (표본 순서 · 근거 칸 시험용, 없으면 예전 값)
        self.count += 1
        request_id = f"req-{self.count}-{uuid4().hex[:6]}"
        if not input_path:
            input_path = f"/data/{doc_id or 'nokey'}-{self.count}.txt"

        # 성공 결과 · 실패 결과 모양
        label_of_code = {"C": "critical", "S": "secure", "O": "open"}
        result = None
        error = None
        if status == "success":
            if probs is None:
                probs = {"critical": 0.05, "secure": 0.05, "open": 0.9}
            if rationale is None:
                rationale = {"primary_reason": "r", "keywords": []}
            result = {"label": label_of_code[code], "code": code, "confidence": 0.9,
                      "probs": probs, "rationale": rationale, "processing": {}}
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

    # 400 (모르는 형식 · system_id 없는 html/csv) · 422 (태그 · 기간 · 표본 수 형식) · 503 (꺼짐)
    # [bong][2026-12-17] US3 : html · csv 가 생겨서 400 조건을 바꿈
    def test_rejections(self):
        self.assertEqual(self._status_code(app_module.get_n2sf_report, system_id="HR-01", format="pdf"), 400)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, format="html"), 400)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, format="csv"), 400)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, system_id="HR-01", samples=101), 422)
        self.assertEqual(self._status_code(app_module.get_n2sf_report, system_id="HR-01", samples=-1), 422)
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


#######################################################################################################
# [bong][2026-12-17] US3 : SQL 현재 등급 식 = grades.effective_grade (표본을 SQL 로 거르려고 옮긴 식이 같은지)
#######################################################################################################
class EffectiveGradeSqlTest(unittest.TestCase):

    def test_all_combinations(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE t (final_grade TEXT, code TEXT, review_status TEXT, provisional_grade TEXT)")
        grade_values = [None, "C", "S", "O", "X"]                     # 'X' = 등급 아닌 값
        status_values = [None, "auto_confirmed", "needs_review", "pending_approval", "reviewed"]
        combinations = list(itertools.product(grade_values, grade_values, status_values, grade_values))
        conn.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", combinations)
        rows = conn.execute(f"SELECT final_grade, code, review_status, provisional_grade, ({EFFECTIVE_GRADE_SQL}) FROM t").fetchall()
        self.assertEqual(len(rows), 5 * 5 * 5 * 5)
        for final_grade, code, review_status, provisional_grade, sql_grade in rows:
            expected = effective_grade({"final_grade": final_grade, "code": code, "review_status": review_status,
                                        "provisional_grade": provisional_grade})
            self.assertEqual(sql_grade, expected, (final_grade, code, review_status, provisional_grade))
        conn.close()


#######################################################################################################
# US3 : 근거 표본
#######################################################################################################
class SampleTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_n2sf_sample_")
        self.store = ResultStore(db_path=os.path.join(self.work_dir, "sample.db"))
        self.filler = StoreFiller(self.store)

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _report(self, settings_section:dict = None, **kwargs) -> dict:
        section = {"PENDING_POLICY": "provisional", "SAMPLE_PER_GRADE": 10}
        if settings_section:
            section.update(settings_section)
        report_settings = merge_report_settings({"REPORT_N2SF": section})
        return build_full_report(store=self.store, report_settings=report_settings, **kwargs)

    # 수락 1 : C 30건 → 표본 10건, C 확률 높은 순, 같으면 최근 순
    def test_order_and_limit(self):
        request_ids:dict = {}
        for index in range(30):
            c_prob = round(0.50 + (index % 15) * 0.03, 2)   # 0.50 ~ 0.92, 같은 확률이 두 건씩
            request_ids[index] = self.filler.put(
                f"C-{index}", code="C", system_id="HR-01",
                probs={"critical": c_prob, "secure": round(1 - c_prob, 2), "open": 0.0},
                rationale={"primary_reason": f"주민번호 {index}", "keywords": ["주민번호"], "estimated_item": "7"})
        self.filler.put("S-1", code="S", system_id="HR-01", probs={"critical": 0.3, "secure": 0.6, "open": 0.1})
        report = self._report(system_id="HR-01")

        c_samples = report["samples"]["C"]
        self.assertEqual(len(c_samples), 10)
        probabilities = [sample["probability"] for sample in c_samples]
        self.assertEqual(probabilities, sorted(probabilities, reverse=True))
        self.assertEqual(probabilities[0], 0.92)
        # 0.92 는 index 14 · 29 두 건 → 최근(29)이 먼저
        self.assertEqual([c_samples[0]["doc_key"], c_samples[1]["doc_key"]], ["C-29", "C-14"])
        self.assertEqual((c_samples[0]["primary_reason"], c_samples[0]["keywords"], c_samples[0]["estimated_item"]),
                         ("주민번호 29", ["주민번호"], "7"))
        self.assertEqual([sample["doc_key"] for sample in report["samples"]["S"]], ["S-1"])
        self.assertEqual(report["handling_grade"], "C")   # C 경로가 그대로 실림

        # samples 인자로 바꾸기 · 0 이면 빈 표본
        self.assertEqual(len(self._report(system_id="HR-01", sample_limit=3)["samples"]["C"]), 3)
        empty_report = self._report(system_id="HR-01", sample_limit=0)
        self.assertEqual((empty_report["samples"], empty_report["handling_grade"]), ({"C": [], "S": []}, "O"))

    # 사람 상향 · 검토 대기(잠정 등급)도 현재 등급으로 표본에 듦, 다른 시스템 · 실패 · 옛 결과는 안 듦
    def test_effective_grade_and_scope(self):
        self.filler.put("U-1", code="O", final_grade="C", system_id="HR-01")                       # 사람 상향 O→C
        self.filler.put("P-1", code="O", review_status="needs_review", provisional_grade="S", system_id="HR-01")
        self.filler.put("X-1", code="C", system_id="FIN-02")                                       # 다른 시스템
        self.filler.put("E-1", status="error", system_id="HR-01")                                  # 실패
        self.filler.put("L-1", code="C", system_id="HR-01")
        self.filler.put("L-1", code="O", system_id="HR-01")                                        # 최신은 O
        report = self._report(system_id="HR-01")
        self.assertEqual([sample["doc_key"] for sample in report["samples"]["C"]], ["U-1"])
        self.assertEqual(report["samples"]["C"][0]["judged_grade"], "O")   # AI 판정은 O, 사람이 C 로 올림
        self.assertEqual([sample["doc_key"] for sample in report["samples"]["S"]], ["P-1"])
        # exclude 정책이면 미확정은 표본에서도 빠짐
        excluded = self._report(settings_section={"PENDING_POLICY": "exclude"}, system_id="HR-01")
        self.assertEqual(excluded["samples"]["S"], [])

    # MASK_C_SAMPLES : C 표본 경로 · 근거 · 키워드 가림 (doc_id 는 남김, 경로 키는 가림), 취급 등급은 S
    def test_mask_c(self):
        self.filler.put("C-1", code="C", system_id="HR-01", input_path="/hr/급여.xlsx",
                        rationale={"primary_reason": "급여", "keywords": ["급여"]})
        self.filler.put(None, code="C", system_id="HR-01", input_path="/hr/nokey.txt")
        self.filler.put("S-1", code="S", system_id="HR-01", input_path="/hr/s.txt")
        report = self._report(settings_section={"MASK_C_SAMPLES": True}, system_id="HR-01")
        doc_keys = sorted(sample["doc_key"] for sample in report["samples"]["C"])
        self.assertEqual(doc_keys, [MASKED_TEXT, "C-1"])
        for sample in report["samples"]["C"]:
            self.assertEqual((sample["input_path"], sample["primary_reason"], sample["keywords"], sample["masked"]),
                             (MASKED_TEXT, MASKED_TEXT, [], True))
        self.assertEqual(report["samples"]["S"][0]["input_path"], "/hr/s.txt")
        self.assertEqual(report["handling_grade"], "S")
        self.assertIn("가렸습니다", report["handling_note"])


#######################################################################################################
# US3 : 하향 · 변경 이력 (실제 검토 · 승인 경로 + 등급 변경 이력)
#######################################################################################################
class LoweringTest(ServerTestBase):

    def _history_rows(self, table:str) -> list:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()]
        conn.close()
        return rows

    # 수락 2 : S → O 하향 요청 · 승인 → 이전 · 이후 등급, 사유, 승인자, 시각 / SC-004 : 두 표의 하향 줄 빠짐없이
    def test_downgrade_request_and_approve(self):
        s_response = self._classify(PROBS_S_AUTO, doc_id="H-1", system_id="HR-01", repository="nas1")
        self._classify(PROBS_S_AUTO, doc_id="F-1", system_id="FIN-02")     # 다른 시스템 (이력이 섞이면 안 됨)
        # 담당자 kim 이 S → O 하향 요청 → 승인자 lee 가 승인
        app_module.review_result(s_response.request_id, ReviewRequest(action="change", new_grade="O", reason="공개 보도자료"),
                                 x_reviewer="kim")
        app_module.approve_result(s_response.request_id, ApproveRequest(approve=True, reason="확인함"), x_reviewer="lee")
        # 다른 문서 H-2 를 다른 본문으로 다시 분류해 C → S 로 내림 (grade_history 하향, 원인 content_change)
        self._classify(PROBS_C_AUTO, doc_id="H-2", system_id="HR-01")
        self._classify(PROBS_S_AUTO, doc_id="H-2", system_id="HR-01")
        # FIN-02 쪽도 하향 요청 (HR-01 리포트에 나오면 안 됨)
        f_latest = result_store_module._g_result_store.get_latest_by_doc_ids(doc_ids=["F-1"])["F-1"]
        app_module.review_result(f_latest["request_id"], ReviewRequest(action="change", new_grade="O", reason="다른 시스템"),
                                 x_reviewer="kim")

        report = app_module.get_n2sf_report(system_id="HR-01")
        lowering = report.lowering
        causes = [entry["cause"] for entry in lowering]
        self.assertEqual(sorted(causes), sorted(["review_request_downgrade", "review_approve", "content_change"]))
        approve_entry = [entry for entry in lowering if entry["cause"] == "review_approve"][0]
        self.assertEqual((approve_entry["doc_key"], approve_entry["from_grade"], approve_entry["to_grade"],
                          approve_entry["reason"], approve_entry["actor"]), ("H-1", "S", "O", "확인함", "lee"))
        self.assertTrue(approve_entry["created_at"])
        self.assertEqual(approve_entry["sources"], ["review_history", "grade_history"])   # 같은 사건은 한 줄로 합침
        request_entry = [entry for entry in lowering if entry["cause"] == "review_request_downgrade"][0]
        self.assertEqual((request_entry["from_grade"], request_entry["to_grade"], request_entry["reason"], request_entry["actor"]),
                         ("S", "O", "공개 보도자료", "kim"))
        other_entry = [entry for entry in lowering if entry["cause"] == "content_change"][0]   # 다른 파일로 다시 분류 → 본문 변경
        self.assertEqual((other_entry["doc_key"], other_entry["from_grade"], other_entry["to_grade"], other_entry["actor"]),
                         ("H-2", "C", "S", "(시스템)"))
        self.assertNotIn("다른 시스템", [entry["reason"] for entry in lowering])
        self.assertFalse(report.lowering_truncated)

        # SC-004 : HR-01 문서의 하향 줄이 두 표에서 하나도 빠지지 않음 (손으로 고른 줄 = 리포트 sources 로 덮인 줄)
        hr_request_ids = set()
        for row in self._history_rows("classify_results"):
            if row["system_id"] == "HR-01":
                hr_request_ids.add(row["request_id"])
        expected_review = [row["id"] for row in self._history_rows("review_history")
                           if row["request_id"] in hr_request_ids
                           and row["action"] in ["downgrade", "request_downgrade", "approve", "reject"]]
        rank = {"C": 3, "S": 2, "O": 1}
        expected_grade = [row["id"] for row in self._history_rows("grade_history")
                          if row["doc_key"] in ["H-1", "H-2"] and rank.get(row["to_grade"], 9) < rank.get(row["from_grade"] or "", 0)]
        covered_review = sum(1 for entry in lowering if "review_history" in entry["sources"])
        covered_grade = sum(1 for entry in lowering if "grade_history" in entry["sources"])
        self.assertEqual((covered_review, covered_grade), (len(expected_review), len(expected_grade)))
        self.assertEqual((len(expected_review), len(expected_grade)), (2, 2))

        # 수락 4 : 기간 — 이력 시각이 기간 밖이면 빠짐
        future_report = app_module.get_n2sf_report(system_id="HR-01", since="2999-01-01")
        self.assertEqual(future_report.lowering, [])

    # 상한 : MAX_HISTORY 를 넘으면 최근 것만 · lowering_truncated
    def test_history_limit(self):
        self.settings["REPORT_N2SF"]["MAX_HISTORY"] = 2
        for index in range(3):
            self._classify(PROBS_C_AUTO, doc_id=f"H-{index}", system_id="HR-01")
            self._classify(PROBS_O_AUTO, doc_id=f"H-{index}", system_id="HR-01")
        report = app_module.get_n2sf_report(system_id="HR-01")
        self.assertEqual([entry["doc_key"] for entry in report.lowering], ["H-2", "H-1"])
        self.assertTrue(report.lowering_truncated)


#######################################################################################################
# US3 : HTML · CSV 만들기
#######################################################################################################
class RenderTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_n2sf_render_")
        self.store = ResultStore(db_path=os.path.join(self.work_dir, "render.db"))
        self.filler = StoreFiller(self.store)
        self.nasty_path = '/hr/<script>alert("x")</script>&급여 \'목록\'.xlsx'
        self.filler.put("C-1", code="C", system_id="HR-01", repository="nas1", input_path=self.nasty_path,
                        probs={"critical": 0.97, "secure": 0.02, "open": 0.01},
                        rationale={"primary_reason": "<b>주민번호</b> 포함", "keywords": ["주민번호", "=SUM(A1)"], "estimated_item": "7"})
        self.filler.put("S-1", code="S", system_id="HR-01", input_path="=cmd|' /C calc'!A0",
                        rationale={"primary_reason": "+내부 보고", "keywords": ["@내부"]})
        self.filler.put(None, code="O", system_id="HR-01", input_path="/hr/공지.txt")
        self.filler.put("E-1", status="error", system_id="HR-01")

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _settings(self, **section) -> dict:
        base = {"PENDING_POLICY": "provisional", "ORG_NAME": "시험<기관>"}
        base.update(section)
        return merge_report_settings({"REPORT_N2SF": base})

    # 수락 3 · 독립 시험 : 4개 절 · 이스케이프 · 외부 자원 없음 · 취급 등급 · 기간
    def test_html(self):
        report = build_full_report(store=self.store, report_settings=self._settings(), system_id="HR-01",
                                   since="2026-12-01", until="2026-12-31")
        html_text = render_html(report)
        for section_title in ["① 요약", "② 근거 표본", "③ 하향 · 변경 이력", "④ 정책 · 모델 버전"]:
            self.assertIn(section_title, html_text)
        self.assertIn("시스템 등급 후보(사람 확정 필요)", html_text)
        self.assertIn("이 리포트의 취급 등급: C", html_text)
        self.assertIn("2026-12-01 ~ 2026-12-31", html_text)
        self.assertIn("시험&lt;기관&gt;", html_text)
        # 이스케이프 : 원래 글자는 없고 이스케이프된 글자가 있음
        self.assertNotIn("<script>", html_text)
        self.assertNotIn("<b>주민번호</b>", html_text)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp;급여 &#x27;목록&#x27;.xlsx", html_text)
        # 외부 자원 · 스크립트 없음
        for forbidden in ["http://", "https://", "<link", "<script", " src=", "@import"]:
            self.assertNotIn(forbidden, html_text.lower())

    # 독립 시험 : CSV UTF-8 BOM · 머리글 고정 · 문서마다 한 줄 · 실패 줄 · 수식 주입 막기
    def test_csv(self):
        scope = make_scope(report_settings=self._settings(), system_id="HR-01")
        csv_text, handling_grade = render_csv(self.store.get_document_rows(**scope), mask_c=False)
        self.assertTrue(csv_text.startswith("﻿"))
        rows = list(csv.reader(io.StringIO(csv_text[1:])))
        self.assertEqual(rows[0], CSV_HEADER)
        self.assertEqual(len(rows) - 1, 4)
        by_key = {row[0]: dict(zip(CSV_HEADER, row)) for row in rows[1:]}
        self.assertEqual((by_key["C-1"]["grade"], by_key["C-1"]["input_path"], by_key["C-1"]["keywords"]),
                         ("C", self.nasty_path, "주민번호; =SUM(A1)"))
        self.assertEqual((by_key["E-1"]["grade"], by_key["E-1"]["status"]), ("", "error"))
        self.assertEqual(by_key["/hr/공지.txt"]["grade"], "O")                  # 키 약함 → 경로가 키
        self.assertEqual(by_key["S-1"]["input_path"], "'=cmd|' /C calc'!A0")    # 수식으로 읽히지 않게
        self.assertEqual((by_key["S-1"]["primary_reason"], by_key["S-1"]["keywords"]), ("'+내부 보고", "'@내부"))
        self.assertEqual(handling_grade, "C")

    # CSV 가리기 : C 줄 경로 · 근거 · 키워드, 취급 등급 S
    def test_csv_mask(self):
        scope = make_scope(report_settings=self._settings(), system_id="HR-01")
        csv_text, handling_grade = render_csv(self.store.get_document_rows(**scope), mask_c=True)
        rows = list(csv.reader(io.StringIO(csv_text[1:])))
        c_row = dict(zip(CSV_HEADER, [row for row in rows if row[0] == "C-1"][0]))
        self.assertEqual((c_row["input_path"], c_row["primary_reason"], c_row["keywords"], c_row["grade"]),
                         (MASKED_TEXT, MASKED_TEXT, "", "C"))
        self.assertEqual(handling_grade, "S")
        self.assertNotIn("급여", csv_text)


#######################################################################################################
# US3 : GET /reports/n2sf?format=html|csv 응답
#######################################################################################################
class ReportFileApiTest(ServerTestBase):

    def test_html_csv_response(self):
        self._classify(PROBS_C_AUTO, doc_id="H-1", system_id="HR-01", repository="nas1")
        self._classify(PROBS_S_AUTO, doc_id="H-2", system_id="HR-01")

        html_response = app_module.get_n2sf_report(system_id="HR-01", format="html")
        self.assertEqual(html_response.media_type, "text/html; charset=utf-8")
        disposition = html_response.headers["content-disposition"]
        self.assertIn('attachment; filename="n2sf_HR-01_', disposition)
        self.assertTrue(disposition.endswith(".html"))
        self.assertEqual(html_response.headers["x-report-handling-grade"], "C")
        self.assertIn("④ 정책 · 모델 버전", html_response.body.decode("utf-8"))

        csv_response = app_module.get_n2sf_report(system_id="HR-01", format="csv")
        self.assertEqual(csv_response.media_type, "text/csv; charset=utf-8")
        self.assertTrue(csv_response.body.startswith("﻿".encode("utf-8")))
        self.assertEqual(len(csv_response.body.decode("utf-8").strip().splitlines()), 3)   # 머리글 + 2

        # 한글 · '/' 가 든 시스템 이름 : ASCII 대체 이름 + filename* (UTF-8)
        self._classify(PROBS_O_AUTO, doc_id="K-1", system_id="인사/급여")
        korean_response = app_module.get_n2sf_report(system_id="인사/급여", format="csv")
        korean_disposition = korean_response.headers["content-disposition"]
        self.assertIn('filename="n2sf_______', korean_disposition)
        self.assertIn("filename*=UTF-8''n2sf_%EC%9D%B8%EC%82%AC_%EA%B8%89%EC%97%AC_", korean_disposition)
        self.assertEqual(korean_response.headers["x-report-handling-grade"], "O")

        # JSON 에도 표본 · 취급 등급 · samples 인자
        json_report = app_module.get_n2sf_report(system_id="HR-01", samples=1)
        self.assertEqual((len(json_report.samples["C"]), json_report.handling_grade, json_report.sample_limit), (1, "C", 1))
        self.assertIn("models", json_report.policy)


#######################################################################################################
# [bong][2026-12-17] US4 : 기존 결과에 태그 일괄 지정 · 되돌리기 (POST /reports/tags)
#######################################################################################################
class TagAssignTest(ServerTestBase):

    def setUp(self):
        super().setUp()
        self.store = result_store_module._g_result_store
        self.filler = StoreFiller(self.store)

    # 결과 행을 그대로 읽기 (등급 · 검토 칸이 안 바뀌었는지 비교용)
    def _rows(self) -> list:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute("SELECT * FROM classify_results ORDER BY id").fetchall()]
        conn.close()
        return rows

    def _count(self, table:str) -> int:
        conn = sqlite3.connect(self.db_path)
        count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        conn.close()
        return count

    def _assign(self, **body):
        return app_module.assign_report_tags(TagAssignRequest(**body), x_reviewer=body.pop("_actor", "kim"))

    # 미리보기 → 적용 : 경로 접두로 옛 결과 행까지, 등급 · 검토 · 이력은 그대로 (독립 시험, T018)
    def test_prefix_preview_then_apply(self):
        self._classify(PROBS_S_AUTO, doc_id="H-1")   # 실제 분류 경로로 저장한 결과 (임시 폴더 — 접두와 안 맞음)
        # 접두 /mnt/nas1/hr/ 아래 결과는 직접 넣음 (H-2 옛 결과 · 최신 2행 + 키 약함 1행, 다른 경로 1행, 짧은 텍스트 1행)
        self.filler.put("H-2", code="C", input_path="/mnt/nas1/hr/급여.xlsx")
        self.filler.put("H-2", code="S", input_path="/mnt/nas1/hr/급여.xlsx", review_status="needs_review", provisional_grade="C")
        self.filler.put(None, code="O", input_path="/mnt/nas1/hr/공지.txt")
        self.filler.put("F-1", code="S", input_path="/mnt/nas1/fin/예산.xlsx")
        self.filler.put(None, code="S", input_path="/mnt/nas1/hr/text-1", source_type="text")
        before_rows = self._rows()
        before_history = (self._count("grade_history"), self._count("review_history"))

        # 1) 미리보기 (기본 dry_run) : 아무것도 안 바뀜
        preview = self._assign(path_prefix="/mnt/nas1/hr/", system_id="HR-01", repository="nas1")
        self.assertEqual((preview.dry_run, preview.matched, preview.to_update, preview.documents, preview.updated, preview.batch_id),
                         (True, 3, 3, 2, 0, None))
        self.assertIn("expected_updates=3", preview.note)
        self.assertEqual(self._rows(), before_rows)

        # 2) 적용 : 건수 확인 + 실행자
        applied = self._assign(path_prefix="/mnt/nas1/hr/", system_id="HR-01", repository="nas1", dry_run=False,
                               expected_updates=3)
        self.assertEqual((applied.updated, applied.to_update), (3, 3))
        self.assertTrue(applied.batch_id.startswith("tag-"))
        after_rows = self._rows()
        changed_columns = {"system_id", "repository", "options_json"}
        for before_row, after_row in zip(before_rows, after_rows):
            for column in before_row:
                if column in changed_columns:
                    continue
                self.assertEqual(before_row[column], after_row[column], column)   # 등급 · 검토 · 경로 등 다른 칸은 그대로
        tagged_paths = sorted(row["input_path"] for row in after_rows if row["system_id"] == "HR-01")
        self.assertEqual(tagged_paths, ["/mnt/nas1/hr/공지.txt", "/mnt/nas1/hr/급여.xlsx", "/mnt/nas1/hr/급여.xlsx"])
        self.assertEqual(before_history, (self._count("grade_history"), self._count("review_history")))   # 이력 안 늘어남
        # options_json 에도 태그 (재분류가 이 옵션을 다시 보냄)
        h2_options = [json.loads(row["options_json"]) for row in after_rows if row["doc_id"] == "H-2"]
        self.assertEqual([(options["system_id"], options["repository"]) for options in h2_options], [("HR-01", "nas1")] * 2)

        # 3) 리포트에 반영 : H-2 최신(검토 대기 · 잠정 C) → 후보 C
        report = app_module.get_n2sf_report(system_id="HR-01")
        self.assertEqual((report.summary.total, report.summary.candidate_grade, report.summary.pending), (2, "C", 1))

        # 4) 같은 요청을 또 보내면 바꿀 것 없음
        again = self._assign(path_prefix="/mnt/nas1/hr/", system_id="HR-01", repository="nas1")
        self.assertEqual((again.to_update, again.unchanged), (0, 3))

        # 5) 기록
        batches = app_module.list_report_tags().batches
        self.assertEqual((batches[0]["batch_id"], batches[0]["updated"], batches[0]["actor"], batches[0]["criteria"]["path_prefix"]),
                         (applied.batch_id, 3, "kim", "/mnt/nas1/hr/"))

    # 안전 장치 : 건수 불일치 409 · 건수 없음 422 · 실행자 없음 400 · 조건 오류 422 · 상한 422
    def test_safety_checks(self):
        self.filler.put("D-1", code="S", input_path="/nas/a.txt")
        self.filler.put("D-2", code="O", input_path="/nas/b.txt")
        status = self._status_code
        self.assertEqual(status(self._assign, path_prefix="/nas/", system_id="HR-01", dry_run=False, expected_updates=1), 409)
        self.assertEqual(status(self._assign, path_prefix="/nas/", system_id="HR-01", dry_run=False), 422)
        self.assertEqual(status(self._assign, path_prefix="/nas/", system_id="HR-01", dry_run=False, expected_updates=2,
                                _actor=""), 400)
        self.assertEqual(status(self._assign, path_prefix="/nas/", doc_ids=["D-1"], system_id="HR-01"), 422)
        self.assertEqual(status(self._assign, system_id="HR-01"), 422)
        self.assertEqual(status(self._assign, path_prefix="/nas/\x01", system_id="HR-01"), 422)
        self.assertEqual(status(self._assign, doc_ids=["  "], system_id="HR-01"), 422)
        with self.assertRaises(ValidationError):
            TagAssignRequest(path_prefix="/nas/", system_id="HR 01")   # 태그 형식은 분류 옵션과 같음
        self.settings["REPORT_N2SF"]["TAG_MAX_ROWS"] = 1
        self.assertEqual(status(self._assign, path_prefix="/nas/", system_id="HR-01", dry_run=False, expected_updates=2), 422)
        self.assertEqual([row["system_id"] for row in self._rows()], [None, None])   # 거절된 요청은 아무것도 안 바꿈
        self.settings["REPORT_N2SF"]["ENABLED"] = False
        self.assertEqual(status(self._assign, path_prefix="/nas/", system_id="HR-01"), 503)

    # doc_ids · overwrite · 저장소 생략 · 경로의 % _ 글자
    def test_doc_ids_overwrite_and_literal_prefix(self):
        self.filler.put("D-1", code="S", system_id="OLD-1", repository="nas9", input_path="/x/50%_off/a.txt")
        self.filler.put("D-2", code="O", input_path="/x/50%_off/b.txt")
        self.filler.put("D-3", code="O", input_path="/x/50a_off/c.txt")   # LIKE 였다면 '%' · '_' 때문에 잘못 맞음

        literal = self._assign(path_prefix="/x/50%_off/", system_id="HR-01")
        self.assertEqual((literal.matched, literal.to_update, literal.skipped_tagged), (2, 1, 1))   # D-1 은 다른 태그라 건너뜀

        by_ids = self._assign(doc_ids=["D-1", "D-3", "NOPE"], system_id="HR-01", overwrite=True, dry_run=False, expected_updates=2)
        self.assertEqual(by_ids.updated, 2)
        rows = {row["doc_id"]: row for row in self._rows()}
        # 저장소를 안 줬으므로 D-1 의 저장소 nas9 는 그대로
        self.assertEqual((rows["D-1"]["system_id"], rows["D-1"]["repository"]), ("HR-01", "nas9"))
        self.assertEqual((rows["D-3"]["system_id"], rows["D-2"]["system_id"]), ("HR-01", None))

    # 되돌리기 : 이전 태그 · 이전 options_json 그대로, 그 뒤 또 바뀐 행은 건너뜀, 두 번째는 409, 없는 배치 404
    def test_undo(self):
        self.filler.put("U-1", code="S", input_path="/u/a.txt")
        self.filler.put("U-2", code="O", system_id="OLD-1", input_path="/u/b.txt")
        self.filler.put("U-3", code="O", input_path="/u/c.txt")
        before_rows = self._rows()
        applied = self._assign(path_prefix="/u/", system_id="HR-01", repository="nas1", overwrite=True, dry_run=False,
                               expected_updates=3)
        # U-3 은 그 뒤 다른 시스템으로 또 지정됨 → 되돌리지 않아야 함
        self._assign(doc_ids=["U-3"], system_id="FIN-02", overwrite=True, dry_run=False, expected_updates=1)

        undone = app_module.undo_report_tags(applied.batch_id, x_reviewer="lee")
        self.assertEqual((undone.restored, undone.skipped_changed), (2, 1))
        after_rows = {row["doc_id"]: row for row in self._rows()}
        before_by_doc = {row["doc_id"]: row for row in before_rows}
        for doc_id in ["U-1", "U-2"]:
            for column in ["system_id", "repository", "options_json"]:
                self.assertEqual(after_rows[doc_id][column], before_by_doc[doc_id][column], (doc_id, column))
        self.assertEqual(after_rows["U-3"]["system_id"], "FIN-02")

        self.assertEqual(self._status_code(app_module.undo_report_tags, applied.batch_id, x_reviewer="lee"), 409)
        self.assertEqual(self._status_code(app_module.undo_report_tags, "tag-nope", x_reviewer="lee"), 404)
        self.assertEqual(self._status_code(app_module.undo_report_tags, applied.batch_id, x_reviewer=None), 400)
        batch = [item for item in app_module.list_report_tags().batches if item["batch_id"] == applied.batch_id][0]
        self.assertEqual((batch["undone_by"], batch["undone_count"]), ("lee", 2))


#######################################################################################################
# US4 : 태그를 일괄로 붙인 결과를 재분류해도 새 결과에 태그 (options_json 도 고쳤으므로)
#######################################################################################################
class TagAssignReclassifyTest(ServerTestBase):

    def setUp(self):
        super().setUp()
        self.settings["ASYNC"] = {"ENABLED": True, "MAX_QUEUE": 100, "MAX_ATTEMPTS": 1}
        self.settings["RECLASSIFY"] = {"MAX_BATCH": 10, "PRIORITY": 1}
        self.saved_jobs = (app_module._g_job_store, app_module._g_job_worker)
        app_module._g_job_store = JobStore(db_path=self.db_path)
        app_module._g_job_worker = None
        self.worker = JobWorker(job_store=app_module._g_job_store, classify_func=app_module._run_async_job,
                                settings_getter=lambda: self.settings)

    def tearDown(self):
        app_module._g_job_store, app_module._g_job_worker = self.saved_jobs
        super().tearDown()

    def test_reclassify_after_assign(self):
        self._classify(PROBS_S_AUTO, doc_id="R-1")   # 태그 없이 분류된 옛 결과
        applied = app_module.assign_report_tags(TagAssignRequest(doc_ids=["R-1"], system_id="HR-01", repository="nas1",
                                                                 dry_run=False, expected_updates=1), x_reviewer="kim")
        self.assertEqual(applied.updated, 1)
        created = app_module.create_reclassify(ReclassifyRequest(doc_ids=["R-1"]))
        self.assertEqual(created["queued"], 1)
        while self.worker.process_one():
            pass
        latest = result_store_module._g_result_store.get_latest_by_doc_ids(doc_ids=["R-1"])["R-1"]
        stored = self._stored(latest["request_id"])
        self.assertEqual((stored["system_id"], stored["repository"]), ("HR-01", "nas1"))


#######################################################################################################
# T017 : 10만 건 성능 (느림 — MOAI_SLOW_TESTS=1 일 때만)
#######################################################################################################
@unittest.skipUnless(os.environ.get("MOAI_SLOW_TESTS") == "1", "MOAI_SLOW_TESTS=1 일 때만 (10만 건 합성 DB)")
class PerfTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_n2sf_perf_")
        self.db_path = os.path.join(self.work_dir, "perf.db")
        self.store = ResultStore(db_path=self.db_path)
        build_synthetic_db(db_path=self.db_path, row_count=100000, system_count=10)

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_report_times(self):
        report_settings = merge_report_settings({"REPORT_N2SF": {"PENDING_POLICY": "provisional"}})
        json_times:list = []
        html_times:list = []
        for _ in range(10):
            start_time = time.time()
            report = build_full_report(store=self.store, report_settings=report_settings, system_id="SYS-00")
            json_times.append(time.time() - start_time)
            start_time = time.time()
            render_html(build_full_report(store=self.store, report_settings=report_settings, system_id="SYS-00"))
            html_times.append(time.time() - start_time)
        json_p95 = sorted(json_times)[-1]   # 10회 중 가장 느린 값 (= p95 이상, 보수적)
        html_p95 = sorted(html_times)[-1]
        print(f"*PerfTest json 최대 {json_p95:.3f}초 · html 최대 {html_p95:.3f}초 (문서 {report['summary']['total']})")
        self.assertLessEqual(json_p95, 2.0)
        self.assertLessEqual(html_p95, 5.0)


#------------------------------------------------------------------
# 10만 건 합성 결과 DB 만들기 (T017 성능 시험 · 평가 스크립트 공용)
# => 시스템 system_count 개에 고르게, 문서마다 결과 1건 (+ 10% 는 재분류로 2건), C 20% · S 30% · O 50%,
#    검토 대기 5%, 실패 2%, 하향 이력(review_history 요청 · 승인 + grade_history) 문서 1% 씩
# -in : db_path:str = ResultStore 로 이미 만든 DB, row_count:int = 100000, system_count:int = 10
# -option : single_system:str = 'ALL-01' 이면 모든 문서를 한 시스템에 (최악 경우, default='')
#------------------------------------------------------------------
def build_synthetic_db(db_path:str, row_count:int, system_count:int, single_system:str = ""):
    assert row_count > 0, f'row_count is wrong'
    conn = sqlite3.connect(db_path)
    result_rows:list = []
    review_rows:list = []
    grade_rows:list = []
    grades = ["C", "S", "O"]
    labels = {"C": "critical", "S": "secure", "O": "open"}
    doc_index = 0
    row_index = 0
    while row_index < row_count:
        doc_index += 1
        doc_id = f"DOC-{doc_index}"
        system_id = single_system
        if not system_id:
            system_id = f"SYS-{doc_index % system_count:02d}"
        versions = 1
        if doc_index % 10 == 0:
            versions = 2   # 재분류된 문서
        for version in range(versions):
            row_index += 1
            bucket = (doc_index * 7 + version) % 10
            grade = "O"
            if bucket < 2:
                grade = "C"
            elif bucket < 5:
                grade = "S"
            status = "success"
            if doc_index % 50 == 0 and version == versions - 1:
                status = "error"
            review_status = "auto_confirmed"
            provisional_grade = None
            if doc_index % 20 == 0:
                review_status = "needs_review"
                provisional_grade = "S"
            prob = 0.5 + (doc_index % 50) / 100.0
            probs = {labels[name]: round((1 - prob) / 2, 4) for name in grades}
            probs[labels[grade]] = prob
            created_at = f"2026-12-{1 + doc_index % 28:02d}T10:{doc_index % 60:02d}:00+00:00"
            request_id = f"perf-{row_index}"
            result_rows.append((
                request_id, "document", f"/nas/{system_id}/{doc_id}_{version}.pdf", status, labels[grade],
                grade if status == "success" else None, prob if status == "success" else None,
                json.dumps(probs), json.dumps({"primary_reason": f"근거 {doc_index}", "keywords": ["키워드", f"k{doc_index}"],
                                               "estimated_item": "7"}, ensure_ascii=False),
                created_at, doc_id, review_status if status == "success" else None, provisional_grade,
                grade if status == "success" else None, system_id, "nas1", TEST_POLICY_SHA,
                json.dumps({"llm": "qwen4", "lora": "cso-4b"}),
            ))
            if row_index >= row_count:
                break
        if doc_index % 100 == 0:
            review_rows.append((f"perf-{row_index}", "request_downgrade", "S", "O", "auto_confirmed", "pending_approval",
                                "하향 요청", "kim", created_at))
            review_rows.append((f"perf-{row_index}", "approve", "S", "O", "pending_approval", "reviewed", "승인", "lee", created_at))
            grade_rows.append((doc_id, 0, "C", "S", "policy_change", "[]", "[]", f"perf-{row_index}", None, None, created_at))
    conn.executemany(
        "INSERT INTO classify_results (request_id, source_type, input_path, status, label, code, confidence, probs_json, "
        "rationale_json, created_at, doc_id, review_status, provisional_grade, final_grade, system_id, repository, "
        "policy_version, models_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", result_rows)
    conn.executemany(
        "INSERT INTO review_history (request_id, action, from_grade, to_grade, from_status, to_status, reason, actor, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", review_rows)
    conn.executemany(
        "INSERT INTO grade_history (doc_key, key_weak, from_grade, to_grade, cause, changed_components_json, changed_models_json, "
        "request_id, previous_request_id, batch_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", grade_rows)
    conn.commit()
    conn.close()


if __name__ == "__main__":
    unittest.main()
