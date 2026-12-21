#----------------------------------------------------------------------
# MD-024 보존기간 · 처리 권고 시험
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_retention_rules -v
# - 출처 : cli_decide/specs/MD-024-retention-policy-output/spec-v2.md · tasks.md (T006 · T008 · T011 · T012 · T013 · T017)
#----------------------------------------------------------------------
# 시험 묶음:
#   - NormalizeLoadTest : 표기 정규화("10 년" · "10Y" → "10년"), 허용 목록 밖 줄 무시 · 경고, 깨진 파일 오류 (T006)
#   - ResolveTest       : code · dc_id 상속 · folder · 규칙 없음 · 업무 정보 없음(AI 추정만) 다섯 경우 + 우선순위 (T008)
#   - ServerTest        : 가짜 LLM 으로 /classify 10건 — retention 이 규칙과 100% 일치(SC-001),
#                         켬 · 끔에서 label · probs · grade_source 동일(SC-002), 컨테이너 하위 항목, 지연(SC-004) (T011 · T012)
#   - AuditTest         : 등록부 20행(일치 15 · 불일치 3 · 빈 값 2) 손 계산과 같음, 열 없음 not_checked,
#                         공개구분 유형(type) 불변(SC-003), 리포트 · 저장 (T013)
#   - PolicyTest        : 규칙 파일 수정 → reload → /policy/version 의 retention_rules 지문 변경, GET /policy/retention (T017)
# - 모델 서버(8082 · 8085)는 쓰지 않는다 (분류기는 가짜, 맥북 GPU 학습 중).
#----------------------------------------------------------------------

import copy
import csv
import io
import os
import shutil
import sys
import tempfile
import time
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.result_store import ResultStore
from src.policy.policy_version import PolicyRegistry
from src.policy.taxonomy_loader import load_taxonomy
from src.policy.retention_rules import (
    normalize_period, load_retention_rules, resolve_retention, NOTE_NO_BUSINESS, NOTE_NO_RULE, NOTE_NO_TABLE,
)
from src.server.registry_audit import (
    DEFAULT_AUDIT_SETTINGS, load_audit_settings, decode_registry_bytes, read_registry, rows_from_json,
    run_audit, empty_judged,
)
from src.server.retention_audit import (
    apply_retention_checks, summarize_retention, CHECK_MATCH, CHECK_MISMATCH, CHECK_NO_RULE,
    CHECK_REGISTER_EMPTY, CHECK_NOT_CHECKED,
)
from src.server.audit_store import AuditStore
from src.server.audit_report import build_csv, build_html, CSV_HEADER
from src.server.audit_api import AuditBatchRequest, AuditRowIn
from tests.test_triage import ProbFakeClassifier, BASE_SETTINGS

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
ITSEC_PATH = os.path.join(PROJECT_ROOT, "tests", "samples", "taxonomy", "doc_classification_export.itsec.json")
EXAMPLE_RULES_PATH = os.path.join(PROJECT_ROOT, "config", "retention_rules.yaml")
REGISTRY_SAMPLE = os.path.join(PROJECT_ROOT, "tests", "samples", "retention", "registry_retention.csv")

# 시험용 규칙 (spec US1 시나리오 값)
RULES_YAML = """
SOURCE:
  name: "시험 규칙"
  edition: "t1"
BY_CODE:
  "A1234567": {period: "10년", disposition: "이관", name: "인사평가 운영"}
  "B1": {period: "3 년", disposition: "폐기"}
  "BAD1": {period: "7년", disposition: "폐기"}
  "BAD2": {period: "5년", disposition: "삭제"}
  "BAD3": "10년"
BY_DC_ID:
  "DC_004": {period: "5년", disposition: "폐기", name: "사내행정"}
BY_FOLDER:
  - {prefix: "/홍보/보도자료/", period: "3년", disposition: "재검토"}
  - {prefix: "/홍보/", period: "10Y", disposition: "이관"}
  - {period: "1년", disposition: "폐기"}
"""

# 등록부 표본의 손 계산 값 (tests/samples/retention/registry_retention.csv + config/retention_rules.yaml)
SAMPLE_RETENTION_COUNTS:dict = {CHECK_MATCH: 15, CHECK_MISMATCH: 3, CHECK_REGISTER_EMPTY: 2, CHECK_NO_RULE: 0, CHECK_NOT_CHECKED: 0}
SAMPLE_MISMATCH_ROWS:list = [16, 17, 18]
SAMPLE_EMPTY_ROWS:list = [19, 20]


#------------------------------------------------------------------
# 글 파일 쓰기
#------------------------------------------------------------------
def write_text(path:str, text:str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write(text)
    return path


#------------------------------------------------------------------
# 시험용 점검 설정 (settings.yaml 이 없어도 같은 값)
#------------------------------------------------------------------
def make_audit_settings() -> dict:
    return load_audit_settings(settings={"AUDIT": copy.deepcopy(DEFAULT_AUDIT_SETTINGS), "LIMITS": {"MAX_BATCH_SIZE": 100}})


#######################################################################################################
# T006 표기 정규화 · 규칙 로드
#######################################################################################################
class NormalizeLoadTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_retention_load_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_normalize_period(self):   # FR-007
        for text in ["10년", "10 년", "10Y", "10y", " 10 years ", "10", "010년", 10]:
            self.assertEqual(normalize_period(text), "10년", text)
        self.assertEqual(normalize_period("준 영구"), "준영구")
        self.assertEqual(normalize_period("영구"), "영구")
        self.assertEqual(normalize_period("Permanent"), "영구")
        for text in ["", None, "십년", "0년", "10개월", "영구보존"]:
            self.assertEqual(normalize_period(text), "", text)

    def test_bad_lines_ignored_with_warning(self):   # spec Edge Cases : 허용 목록 밖은 그 줄만 무시
        path = write_text(os.path.join(self.temp_dir, "rules.yaml"), RULES_YAML)
        table, warnings, error = load_retention_rules(path=path)
        self.assertEqual(error, "")
        self.assertEqual(sorted(table.by_code), ["A1234567", "B1"])         # BAD1 · BAD2 · BAD3 무시
        self.assertEqual(table.by_code["B1"]["period"], "3년")              # "3 년" → "3년"
        self.assertEqual(table.rule_counts(), {"code": 2, "dc_id": 1, "folder": 2})
        self.assertEqual(table.by_folder[1]["period"], "10년")              # "10Y" → "10년"
        joined = " | ".join(warnings)
        self.assertIn("BY_CODE.BAD1 의 보존기간 '7년'", joined)
        self.assertIn("BY_CODE.BAD2 의 처리 '삭제'", joined)
        self.assertIn("BY_CODE.BAD3", joined)
        self.assertIn("BY_FOLDER[2] 에 prefix 가 없습니다", joined)
        self.assertIn("분류체계", joined)                                     # dc_id 가 있는데 분류체계 없음
        self.assertEqual(table.header, {"name": "시험 규칙", "edition": "t1"})

    def test_broken_or_missing_file_is_error(self):   # 깨진 파일은 오류 → 부르는 쪽이 기능만 끔
        broken_path = write_text(os.path.join(self.temp_dir, "broken.yaml"), "BY_CODE: [\n  - :")
        table, _, error = load_retention_rules(path=broken_path)
        self.assertIsNone(table)
        self.assertIn("읽지 못했습니다", error)
        list_path = write_text(os.path.join(self.temp_dir, "list.yaml"), "- a\n- b\n")
        table, _, error = load_retention_rules(path=list_path)
        self.assertIsNone(table)
        self.assertIn("모양", error)
        table, _, error = load_retention_rules(path=os.path.join(self.temp_dir, "none.yaml"))
        self.assertIsNone(table)
        self.assertIn("없습니다", error)

    def test_custom_allowed_periods(self):   # settings ALLOWED_PERIODS 도 표기 정규화해서 비교
        path = write_text(os.path.join(self.temp_dir, "rules.yaml"), RULES_YAML)
        table, _, _ = load_retention_rules(path=path, allowed_periods=["10 년", "7Y"], dispositions=["이관", "폐기"])
        self.assertEqual(sorted(table.by_code), ["A1234567", "BAD1"])   # 3년 · 5년은 허용 밖, 7년은 허용

    def test_example_rules_file_loads(self):   # T002 예시 파일 — 무시한 줄 없음
        table, warnings, error = load_retention_rules(path=EXAMPLE_RULES_PATH)
        self.assertEqual(error, "")
        for warning in warnings:
            self.assertNotIn("무시", warning)
        self.assertEqual(table.rule_counts(), {"code": 4, "dc_id": 1, "folder": 3})
        self.assertIn("합성", table.header.get("name", ""))   # 실제 기관 기준표가 아님을 머리에 표시


#######################################################################################################
# T008 찾기 다섯 경우 (FR-002 ~ FR-004)
#######################################################################################################
class ResolveTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_retention_resolve_")
        self.taxonomy, _ = load_taxonomy(path=ITSEC_PATH, name="itsec")
        path = write_text(os.path.join(self.temp_dir, "rules.yaml"), RULES_YAML)
        self.table, _, error = load_retention_rules(path=path, taxonomy=self.taxonomy)
        self.assertEqual(error, "")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_code(self):   # US1 시나리오 1
        retention, note, looked_up = resolve_retention(table=self.table, business_code="A1234567")
        self.assertEqual(retention, {"period": "10년", "disposition": "이관", "source": "code", "matched": "A1234567",
                                     "name": "인사평가 운영", "inherited": False})
        self.assertEqual((note, looked_up), ("", True))

    def test_dc_id_inherits_from_ancestor(self):   # US1 시나리오 2
        retention, _, _ = resolve_retention(table=self.table, dc_id="DC_004_002")
        self.assertEqual((retention["period"], retention["disposition"], retention["source"]), ("5년", "폐기", "dc_id"))
        self.assertEqual((retention["matched"], retention["inherited"]), ("DC_004", True))

    def test_folder_longest_prefix(self):
        retention, _, _ = resolve_retention(table=self.table, folder_path="\\홍보\\보도자료\\2026")
        self.assertEqual((retention["period"], retention["matched"], retention["source"]), ("3년", "/홍보/보도자료/", "folder"))
        retention, _, _ = resolve_retention(table=self.table, folder_path="/홍보/행사/")
        self.assertEqual((retention["period"], retention["matched"]), ("10년", "/홍보/"))

    def test_no_rule(self):   # US1 시나리오 4
        retention, note, looked_up = resolve_retention(table=self.table, business_code="Z999")
        self.assertIsNone(retention)
        self.assertEqual((note, looked_up), (NOTE_NO_RULE, True))

    def test_no_business_info_ai_only(self):   # US1 시나리오 3 · FR-004 : 업무 정보 없음 → null + 안내
        retention, note, looked_up = resolve_retention(table=self.table)
        self.assertIsNone(retention)
        self.assertEqual(note, NOTE_NO_BUSINESS)
        self.assertEqual(note, "업무 정보가 없어 보존기간을 정하지 않음")
        self.assertFalse(looked_up)

    def test_priority_and_fallthrough(self):   # 업무 기본등급과 같은 우선순위 (code > dc_id > folder)
        retention, _, _ = resolve_retention(table=self.table, business_code="A1234567", dc_id="DC_004", folder_path="/홍보/")
        self.assertEqual(retention["source"], "code")
        retention, _, _ = resolve_retention(table=self.table, business_code="Z999", dc_id="DC_004", folder_path="/홍보/")
        self.assertEqual(retention["source"], "dc_id")   # 코드가 규칙에 없으면 다음 키
        retention, _, _ = resolve_retention(table=self.table, dc_id="DC_999", folder_path="/홍보/")
        self.assertEqual(retention["source"], "folder")

    def test_table_missing(self):
        retention, note, looked_up = resolve_retention(table=None, business_code="A1234567")
        self.assertIsNone(retention)
        self.assertEqual((note, looked_up), (NOTE_NO_TABLE, False))


#######################################################################################################
# 서버 시험 공통 : 설정 사본 · 임시 DB · 가짜 LLM · 새 정책 지문 등록부
#######################################################################################################
class ServerBase(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_retention_server_"))
        self.rules_path = write_text(os.path.join(self.work_dir, "retention_rules.yaml"), RULES_YAML)
        self.business_path = write_text(os.path.join(self.work_dir, "business_grades.yaml"),
                                        'BY_CODE:\n  "A1234567": S\nBY_DC_ID:\n  "DC_004": S\nBY_FOLDER:\n  - {prefix: "/홍보/", grade: O}\n')

        # 설정 사본
        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(BASE_SETTINGS)
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["AUDIT"] = copy.deepcopy(DEFAULT_AUDIT_SETTINGS)
        self.settings["TAXONOMY"] = {"ENABLED": True, "SETS": {"itsec": ITSEC_PATH}}
        self.settings["BUSINESS_GRADE"] = {"ENABLED": True, "PATH": self.business_path, "TAXONOMY": "itsec", "INFER": False}
        self.settings["RETENTION"] = {"ENABLED": True, "FILE": self.rules_path, "TAXONOMY": ""}   # 비면 BUSINESS_GRADE.TAXONOMY
        app_module._load_settings = lambda: self.settings

        # 임시 결과 DB · 가짜 분류기 · 새 지문 등록부
        self.saved_store = result_store_module._g_result_store
        result_store_module._g_result_store = ResultStore(db_path=os.path.join(self.work_dir, "results.db"))
        self.saved_classifier = app_module._g_classifier
        app_module._g_classifier = ProbFakeClassifier()
        self.saved_registry = app_module._g_policy_registry
        app_module._g_policy_registry = PolicyRegistry()
        app_module._g_policy_registry._register(name="cso_policy", kind="file", source="test", sha256="a" * 64)

        # 분류체계 · 업무 매핑 · 보존 규칙 적재
        app_module._load_taxonomies(settings=self.settings)
        app_module._load_business_grades(settings=self.settings)
        self.assertEqual(app_module._g_retention.load(), "")

        # 라우트 함수 (httpx 가 없어 TestClient 대신 직접 부름)
        self.endpoints:dict = {}
        for route in app_module.app.routes:
            self.endpoints[getattr(route, "path", "")] = route.endpoint
        self.file_index = 0

    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._g_policy_registry = self.saved_registry
        app_module._g_taxonomy_classifiers = {}
        app_module._g_business_table = None
        app_module._g_business_error = ""
        app_module._g_retention.load()   # 원래 설정(기본 꺼짐)으로 되돌림
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def make_doc(self, probs:tuple, name:str="") -> str:
        self.file_index += 1
        if not name:
            name = f"doc{self.file_index}.txt"
        return write_text(os.path.join(self.work_dir, "docs", name),
                          f"시험 문서 본문입니다. 충분히 긴 글을 넣습니다 {self.file_index}\nPROBS {probs[0]} {probs[1]} {probs[2]}\n")

    def classify(self, path:str, **options):
        from src.server.schemas import ClassifyRequest
        return app_module.classify(ClassifyRequest(source_type="document", path=path, options=options))


#######################################################################################################
# T010 · T011 · T012 응답에 보존기간 (SC-001 · SC-002 · SC-004)
#######################################################################################################
class ServerTest(ServerBase):

    # 업무 정보가 주어진 문서 10건 : (확률, 옵션, 기대 retention 핵심값 또는 None)
    CASES:list = [
        ((0.01, 0.02, 0.97), {"business_code": "A1234567"}, ("10년", "이관", "code", "A1234567", False)),
        ((0.90, 0.05, 0.05), {"business_code": "A1234567"}, ("10년", "이관", "code", "A1234567", False)),   # 등급 C 여도 그대로
        ((0.05, 0.90, 0.05), {"business_code": "B1"}, ("3년", "폐기", "code", "B1", False)),
        ((0.01, 0.02, 0.97), {"dc_id": "DC_004"}, ("5년", "폐기", "dc_id", "DC_004", False)),
        ((0.01, 0.02, 0.97), {"dc_id": "DC_004_002"}, ("5년", "폐기", "dc_id", "DC_004", True)),
        ((0.05, 0.90, 0.05), {"dc_id": "DC_004_005"}, ("5년", "폐기", "dc_id", "DC_004", True)),
        ((0.01, 0.02, 0.97), {"folder_path": "/홍보/보도자료/2026/"}, ("3년", "재검토", "folder", "/홍보/보도자료/", False)),
        ((0.01, 0.02, 0.97), {"folder_path": "/홍보/행사"}, ("10년", "이관", "folder", "/홍보/", False)),
        ((0.01, 0.02, 0.97), {"business_code": "Z999", "dc_id": "DC_004_001"}, ("5년", "폐기", "dc_id", "DC_004", True)),
        ((0.01, 0.02, 0.97), {"business_code": "Z999"}, None),   # 규칙 없음
    ]

    def _run_cases(self) -> list:
        responses:list = []
        for probs, options, _ in self.CASES:
            responses.append(self.classify(self.make_doc(probs), **options))
        return responses

    def test_retention_matches_rules(self):   # SC-001 : 10건 100% 일치
        responses = self._run_cases()
        for response, (_, options, expected) in zip(responses, self.CASES):
            self.assertEqual(response.status.value, "success")
            result = response.result
            if expected is None:
                self.assertIsNone(result.retention, options)
                self.assertEqual(result.retention_note, NOTE_NO_RULE)
                continue
            retention = result.retention
            actual = (retention["period"], retention["disposition"], retention["source"], retention["matched"], retention["inherited"])
            self.assertEqual(actual, expected, options)
            self.assertIsNone(result.retention_note)
            # 정책 구성 요소에 retention_rules (dc_id 상속이면 분류체계도)
            self.assertIn("retention_rules", result.processing.policy_components)
            if retention["source"] == "dc_id":
                self.assertIn("taxonomy:itsec", result.processing.policy_components)

    def test_on_off_same_grade(self):   # SC-002 · FR-005 : 켬 · 끔에서 label · probs · grade_source 동일
        on_responses = self._run_cases()
        self.settings["RETENTION"]["ENABLED"] = False
        app_module._g_retention.load()
        self.file_index = 0
        off_responses = self._run_cases()
        for on_response, off_response in zip(on_responses, off_responses):
            on_result = on_response.result
            off_result = off_response.result
            self.assertEqual(on_result.label, off_result.label)
            self.assertEqual(on_result.code, off_result.code)
            self.assertEqual(on_result.probs, off_result.probs)
            self.assertEqual(on_result.grade_source, off_result.grade_source)
            self.assertEqual(on_result.final_grade, off_result.final_grade)
            self.assertIsNone(off_result.retention)
            self.assertIsNone(off_result.retention_note)
            self.assertNotIn("retention_rules", off_result.processing.policy_components)
        self.assertNotIn("retention_rules", app_module._g_policy_registry.fingerprints())

    def test_no_business_info_and_ai_inferred(self):   # US1 시나리오 3 · FR-004
        response = self.classify(self.make_doc((0.01, 0.02, 0.97)))
        self.assertIsNone(response.result.retention)
        self.assertEqual(response.result.retention_note, NOTE_NO_BUSINESS)
        self.assertNotIn("retention_rules", response.result.processing.policy_components)

        # AI 추정 업무(택소노미 결과 DC_004_002)만 있어도 내지 않음 (업무 기본등급이 추정을 켜도)
        from src.server.schemas import ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale, Status
        self.settings["BUSINESS_GRADE"]["INFER"] = True
        result = ClassifyResult(label="open", code="O", confidence=0.9, probs={"critical": 0, "secure": 0.1, "open": 0.9},
                                rationale=Rationale(primary_reason="r"),
                                taxonomy_result={"status": "success", "dc_id": "DC_004_002", "prob": 0.99, "unassigned": False})
        response = ClassifyResponse(request_id="r", source_type="document", input_path="/a", status=Status.SUCCESS,
                                    result=result, error=None, elapsed_ms=1)
        request = ClassifyRequest(source_type="document", path="/a")
        app_module._apply_business_grade(request=request, response=response)
        self.assertEqual(response.result.grade_source, "business_inferred")   # 등급은 추정 업무로 올라가도
        app_module._g_retention.apply(request=request, response=response)
        self.assertIsNone(response.result.retention)                          # 보존기간은 안 냄
        self.assertEqual(response.result.retention_note, NOTE_NO_BUSINESS)

    def test_container_children_inherit(self):   # spec Edge Cases : 하위 항목은 부모 요청의 업무 정보를 물려받음
        from src.server.schemas import ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale, Status
        children = [{"name": "a.txt", "status": "success", "code": "O"}, {"name": "b.bin", "status": "skipped"}]
        result = ClassifyResult(label="open", code="O", confidence=0.9, probs={"critical": 0, "secure": 0.1, "open": 0.9},
                                rationale=Rationale(primary_reason="r"), children=children)
        response = ClassifyResponse(request_id="r", source_type="document", input_path="/a.zip", status=Status.SUCCESS,
                                    result=result, error=None, elapsed_ms=1)
        request = ClassifyRequest(source_type="document", path="/a.zip", options={"business_code": "A1234567"})
        self.assertTrue(app_module._g_retention.apply(request=request, response=response))
        self.assertEqual(response.result.retention["period"], "10년")
        self.assertEqual(response.result.children[0]["retention"]["period"], "10년")
        self.assertNotIn("retention", response.result.children[1])   # 건너뛴 항목은 그대로

    def test_failed_result_untouched(self):
        response = self.classify(os.path.join(self.work_dir, "docs", "없음.txt"), business_code="A1234567")
        self.assertNotEqual(response.status.value, "success")
        self.assertIsNone(response.result)

    def test_latency(self):   # T012 · SC-004 : 추가 지연 p95 10ms 미만 (표 찾기만)
        from src.server.schemas import ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale, Status
        request = ClassifyRequest(source_type="document", path="/a", options={"dc_id": "DC_004_002"})
        elapsed_list:list = []
        for _ in range(500):
            result = ClassifyResult(label="open", code="O", confidence=0.9, probs={"critical": 0, "secure": 0.1, "open": 0.9},
                                    rationale=Rationale(primary_reason="r"))
            response = ClassifyResponse(request_id="r", source_type="document", input_path="/a", status=Status.SUCCESS,
                                        result=result, error=None, elapsed_ms=1)
            start_time = time.perf_counter()
            app_module._g_retention.apply(request=request, response=response)
            elapsed_list.append((time.perf_counter() - start_time) * 1000)
        elapsed_list.sort()
        p95_ms = elapsed_list[int(len(elapsed_list) * 0.95)]
        median_ms = elapsed_list[len(elapsed_list) // 2]
        print(f"*[retention] apply 500회 중앙 {median_ms:.3f}ms · p95 {p95_ms:.3f}ms · 합계 {sum(elapsed_list):.1f}ms")
        self.assertLess(p95_ms, 10.0)


#######################################################################################################
# T013 등록부 보존기간 점검 (FR-006 · FR-007 · SC-003)
#######################################################################################################
class AuditTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_retention_audit_"))
        self.audit_settings = make_audit_settings()
        self.table, _, error = load_retention_rules(path=EXAMPLE_RULES_PATH)
        self.assertEqual(error, "")

    def tearDown(self):
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _rows(self, csv_text:str=None) -> list:
        if csv_text is None:
            with open(REGISTRY_SAMPLE, "rb") as csv_file:
                csv_text, _ = decode_registry_bytes(raw=csv_file.read(), encodings=self.audit_settings["ENCODINGS"])
        rows, error_message = read_registry(csv_text=csv_text, audit_settings=self.audit_settings, base_dir=self.work_dir)
        self.assertEqual(error_message, "")
        for row in rows:
            write_text(row["path"], "시험")
        return rows

    def _judge(self, path:str) -> dict:
        judged = empty_judged()
        judged.update({"ok": True, "request_id": f"req-{os.path.basename(path)}", "grade": "O", "ai_code": "O",
                       "prob": 0.95, "reason": "시험", "elapsed_ms": 1})
        return judged

    def _audit(self, rows:list, table) -> tuple:
        items, summary = run_audit(rows=rows, audit_settings=self.audit_settings, judge_fn=self._judge,
                                   path_check_fn=lambda path: (True, ""))
        apply_retention_checks(items=items, rows=rows, table=table)
        return items, summary

    def test_sample_20_rows_hand_count(self):   # SC-003 : 손 계산과 같음
        items, _ = self._audit(rows=self._rows(), table=self.table)
        retention_summary = summarize_retention(items=items)
        self.assertEqual(retention_summary["counts"], SAMPLE_RETENTION_COUNTS)
        self.assertTrue(retention_summary["checked"])
        mismatch_rows = [item["row_no"] for item in items if item["retention_check"] == CHECK_MISMATCH]   # 행 번호만
        empty_rows = [item["row_no"] for item in items if item["retention_check"] == CHECK_REGISTER_EMPTY]
        self.assertEqual(mismatch_rows, SAMPLE_MISMATCH_ROWS)
        self.assertEqual(empty_rows, SAMPLE_EMPTY_ROWS)
        # US2 시나리오 1 : 등록부 3년 ↔ 규칙 10년
        row16 = items[15]
        self.assertEqual((row16["retention_check"], row16["retention_expected"], row16["retention_register"]),
                         ("mismatch", "10년", "3년"))
        # US2 시나리오 3 : "10 년" · "10Y" · "준 영구" · "05년" 은 정규화 뒤 일치
        for row_no in [2, 3, 7, 10]:
            self.assertEqual(items[row_no - 1]["retention_check"], CHECK_MATCH, row_no)

    def test_type_unchanged(self):   # FR-006 : 공개구분 유형(type)은 보존기간 켬 · 끔 · 열 없음과 같음
        rows = self._rows()
        on_items, on_summary = self._audit(rows=rows, table=self.table)
        off_items, off_summary = self._audit(rows=rows, table=None)
        self.assertEqual([item["mismatch_type"] for item in on_items], [item["mismatch_type"] for item in off_items])
        self.assertEqual(on_summary["counts"], off_summary["counts"])
        self.assertEqual(summarize_retention(items=off_items)["counts"][CHECK_NOT_CHECKED], 20)   # 기능 꺼짐 → 모두 not_checked
        self.assertFalse(summarize_retention(items=off_items)["checked"])

    def test_no_retention_column(self):   # US2 시나리오 2 : 열이 없으면 모두 not_checked, 오류 아님
        csv_text = "문서경로,공개구분,단위과제코드\ndocs/x1.txt,공개,A1234567\ndocs/x2.txt,비공개(7),B7654321\n"
        items, _ = self._audit(rows=self._rows(csv_text=csv_text), table=self.table)
        self.assertEqual([item["retention_check"] for item in items], [CHECK_NOT_CHECKED, CHECK_NOT_CHECKED])

    def test_no_rule_and_unreadable(self):
        csv_text = ("문서경로,공개구분,업무코드,보존연한\n"
                    "docs/y1.txt,공개,Z0000000,10년\n"     # 규칙 없음
                    "docs/y2.txt,공개,,10년\n"             # 업무 키 없음 → 규칙 없음
                    "docs/y3.txt,공개,A1234567,십년\n")    # 읽을 수 없는 표기 → 불일치
        items, _ = self._audit(rows=self._rows(csv_text=csv_text), table=self.table)
        self.assertEqual([item["retention_check"] for item in items], [CHECK_NO_RULE, CHECK_NO_RULE, CHECK_MISMATCH])
        self.assertIn("읽을 수 없음", items[2]["retention_note"])

    def test_json_rows(self):
        rows = rows_from_json(json_rows=[
            {"path": "/x/a.txt", "disclosure": "공개", "retention": "10Y", "business_code": "A1234567"},
            {"path": "/x/b.txt", "disclosure": "공개", "business_code": "A1234567"},   # retention 키 없음 → not_checked
        ], audit_settings=self.audit_settings)
        self.assertEqual([row["retention_column"] for row in rows], [True, False])

    def test_store_and_report(self):   # 저장 · CSV · HTML 에 보존기간 칸 · 집계, 옛 모양 유지
        items, summary = self._audit(rows=self._rows(), table=self.table)
        summary["retention_summary"] = summarize_retention(items=items)
        audit = {"audit_id": "audit-ret", "registry_name": "보존", "total": len(items), "policy_version": "p",
                 "counts": summary["counts"], "summary": summary, "options": {}, "elapsed_ms": 1}
        store = AuditStore(db_path=os.path.join(self.work_dir, "audit.db"))
        self.assertTrue(store.save_audit(audit=audit, items=items))
        saved = store.get_audit(audit_id="audit-ret")
        self.assertEqual([item["retention_check"] for item in saved["items"]], [item["retention_check"] for item in items])
        self.assertEqual(saved["summary"]["retention_summary"]["counts"][CHECK_MISMATCH], 3)

        csv_rows = list(csv.DictReader(io.StringIO(build_csv(audit=saved))))
        self.assertEqual(len(csv_rows), 20)
        csv_mismatch = [row for row in csv_rows if row["보존기간점검코드"] == CHECK_MISMATCH]   # 불일치 행만
        self.assertEqual(len(csv_mismatch), 3)
        html_text = build_html(audit=saved)
        self.assertIn('data-retention="mismatch">3</td>', html_text)
        self.assertIn('data-retention="register_empty">2</td>', html_text)
        self.assertIn("권고", html_text)

        # 보존기간을 점검하지 않은 점검은 CSV 머리글이 예전과 같음
        for item in saved["items"]:
            item["retention_check"] = CHECK_NOT_CHECKED
        old_header = build_csv(audit=saved).splitlines()[0].split(",")
        self.assertEqual(old_header, CSV_HEADER)
        self.assertNotIn("보존기간 점검", build_html(audit=saved))

    def test_old_db_gets_columns(self):   # 예전 audit_items 테이블(보존기간 칸 없음)에 칸이 붙음
        import sqlite3
        from src.server.audit_store import CREATE_AUDITS_SQL, CREATE_AUDIT_ITEMS_SQL
        db_path = os.path.join(self.work_dir, "old.db")
        conn = sqlite3.connect(db_path)
        conn.execute(CREATE_AUDITS_SQL)
        conn.execute(CREATE_AUDIT_ITEMS_SQL)
        conn.commit()
        conn.close()
        AuditStore(db_path=db_path)
        conn = sqlite3.connect(db_path)
        column_names = [row[1] for row in conn.execute("PRAGMA table_info(audit_items)")]   # 칸 이름만
        conn.close()
        for column_name in ["retention_register", "retention_expected", "retention_check", "retention_note"]:
            self.assertIn(column_name, column_names)


#######################################################################################################
# T013 (API) · T017 서버 경로 : POST /audit/batch 보존기간 요약, 조회 · 다시 읽기 · 지문
#######################################################################################################
class PolicyTest(ServerBase):

    def test_audit_batch_retention_summary(self):   # POST /audit/batch → retention_summary (SC-003)
        csv_dir = os.path.join(self.work_dir, "registry")
        csv_path = os.path.join(csv_dir, "registry_retention.csv")
        os.makedirs(csv_dir, exist_ok=True)
        shutil.copy(REGISTRY_SAMPLE, csv_path)
        for index in range(1, 21):
            write_text(os.path.join(csv_dir, "docs", f"r{index:02d}.txt"), f"시험 문서 {index}\nPROBS 0.01 0.02 0.97\n")
        self.settings["RETENTION"]["FILE"] = EXAMPLE_RULES_PATH   # quickstart 4 와 같은 예시 규칙
        app_module._g_retention.load()

        response = self.endpoints["/audit/batch"](AuditBatchRequest(registry_path=csv_path, reuse_existing=False))
        self.assertEqual(response["retention_summary"]["counts"], SAMPLE_RETENTION_COUNTS)
        self.assertEqual(response["summary"]["retention_summary"]["counts"][CHECK_MISMATCH], 3)
        self.assertEqual(response["items"][15]["retention_check"], CHECK_MISMATCH)

        # 기능을 끄면 type 집계는 같고 보존기간은 not_checked
        self.settings["RETENTION"]["ENABLED"] = False
        app_module._g_retention.load()
        off_response = self.endpoints["/audit/batch"](AuditBatchRequest(registry_path=csv_path, reuse_existing=False))
        self.assertEqual(off_response["counts"], response["counts"])
        self.assertEqual(off_response["retention_summary"]["counts"][CHECK_NOT_CHECKED], 20)

    def test_audit_rows_with_retention(self):
        doc_path = self.make_doc((0.01, 0.02, 0.97))
        response = self.endpoints["/audit/batch"](AuditBatchRequest(rows=[
            AuditRowIn(path=doc_path, disclosure="공개", retention="3년", business_code="A1234567"),
        ], reuse_existing=False))
        self.assertEqual(response["items"][0]["retention_check"], CHECK_MISMATCH)
        self.assertEqual(response["items"][0]["retention_expected"], "10년")

    def test_get_retention_and_reload_changes_fingerprint(self):   # T017 · FR-008
        status = self.endpoints["/policy/retention"]()
        self.assertTrue(status["enabled"])
        self.assertEqual(status["rule_counts"], {"code": 2, "dc_id": 1, "folder": 2})
        self.assertTrue(any("BAD1" in warning for warning in status["warnings"]))
        self.assertIsNone(status["error"])
        self.assertEqual(status["header"]["edition"], "t1")

        before = app_module.get_policy_version()
        before_sha = [component["sha256"] for component in before["components"] if component["name"] == "retention_rules"]
        self.assertEqual(len(before_sha), 1)
        before_result = self.classify(self.make_doc((0.01, 0.02, 0.97)), business_code="B1")
        self.assertEqual(before_result.result.retention["period"], "3년")

        # 규칙 파일 수정 → reload → 지문 · 결과 바뀜
        write_text(self.rules_path, RULES_YAML.replace('"B1": {period: "3 년"', '"B1": {period: "5년"'))
        reloaded = app_module.reload_business_grades()
        after = app_module.get_policy_version()
        after_sha = [component["sha256"] for component in after["components"] if component["name"] == "retention_rules"]
        self.assertNotEqual(before_sha, after_sha)
        self.assertNotEqual(before["policy_version"], after["policy_version"])
        self.assertEqual(reloaded["retention_rules_fingerprint"], after_sha[0])
        after_result = self.classify(self.make_doc((0.01, 0.02, 0.97)), business_code="B1")
        self.assertEqual(after_result.result.retention["period"], "5년")
        self.assertNotEqual(before_result.result.processing.policy_components["retention_rules"],
                            after_result.result.processing.policy_components["retention_rules"])

        # 깨진 파일로 reload → 409, 이전 규칙 · 지문 유지
        write_text(self.rules_path, "BY_CODE: [\n  - :")
        with self.assertRaises(HTTPException) as caught:
            app_module.reload_business_grades()
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("보존 규칙", caught.exception.detail)
        kept = self.classify(self.make_doc((0.01, 0.02, 0.97)), business_code="B1")
        self.assertEqual(kept.result.retention["period"], "5년")
        kept_sha = [component["sha256"] for component in app_module.get_policy_version()["components"]
                    if component["name"] == "retention_rules"]
        self.assertEqual(kept_sha, after_sha)

    def test_broken_file_at_start_only_disables_feature(self):   # 서버는 뜨고 보존기간만 꺼짐
        write_text(self.rules_path, "BY_CODE: [\n  - :")
        error = app_module._g_retention.load()
        self.assertIn("읽지 못했습니다", error)
        response = self.classify(self.make_doc((0.01, 0.02, 0.97)), business_code="A1234567")
        self.assertEqual(response.status.value, "success")
        self.assertIsNone(response.result.retention)
        self.assertEqual(response.result.retention_note, NOTE_NO_TABLE)
        self.assertIsNotNone(self.endpoints["/policy/retention"]()["error"])
        self.assertNotIn("retention_rules", app_module._g_policy_registry.fingerprints())

    def test_retention_file_not_reported_unregistered(self):   # 켜져 있으면 등록 안 된 정책 파일 경고에서 빠짐
        self.settings["RETENTION"]["FILE"] = EXAMPLE_RULES_PATH
        app_module._g_retention.load()
        for missing_path in app_module._unregistered_policy_files():
            self.assertNotIn("retention_rules.yaml", missing_path)


if __name__ == "__main__":
    unittest.main()
