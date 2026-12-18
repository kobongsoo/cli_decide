#----------------------------------------------------------------------
# MD-021 사용자 정의 문서유형 탐지기 셀프서비스 시험 (1단계 — API)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_detectors -v
# - VLM 서버(8085) 없이 돈다 : 가짜 post 함수가 프롬프트의 문서 글 · 보기를 읽어 정해 둔 확률을 돌려준다.
# - 서버 함수를 직접 부른다 (httpx 가 없어 TestClient 대신 — test_triage · test_grades_api 와 같은 방식)
# - 시험 문서 : tests/samples/detectors/*.txt (원문 없는 가짜 문서 — 양성 1 · 음성 2 · 글 부족 1)
#----------------------------------------------------------------------

import math
import os
import re
import shutil
import sys
import tempfile
import unittest

import yaml

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from fastapi import HTTPException                                                              # noqa: E402

import src.server.app as app_module                                                            # noqa: E402
import src.server.result_store as store_module                                                 # noqa: E402
from src.server.result_store import ResultStore                                                # noqa: E402
from src.server.schemas import (ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale,   # noqa: E402
                                Status, DetectorCreate, DetectorTestRequest)
from src.server.detectors import (WARNING_LOW_POSITIVE, WARNING_NEGATIVE_HIT, WARNING_CONFUSED,  # noqa: E402
                                  WARNING_OVER_LIMIT, SOURCE_DETECTOR, file_fingerprint)
from src.server.triage import decide_review_status, REASON_DETECTOR_RAISE                      # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
SAMPLES_DIR = os.path.join(ROOT_DIR, "tests", "samples", "detectors")
POSITIVE_PATH = os.path.join(SAMPLES_DIR, "시험평가보고서_예시.txt")
MEMO_PATH = os.path.join(SAMPLES_DIR, "회의메모_음성.txt")
BUDGET_PATH = os.path.join(SAMPLES_DIR, "예산집행표_음성.txt")
SHORT_PATH = os.path.join(SAMPLES_DIR, "짧은글.txt")
OPTION_PATTERN = re.compile(r"^([A-J])\. (.+?)(?: — .*)?$")   # 보기 줄 'A. 제목 — 설명'
DETECTOR_NAME = "무기체계 시험평가 보고서"
NONE_TITLE = "해당 없음"


#------------------------------------------------------------------
# 프롬프트에서 문서 글 부분만 ('문서:' ~ '보기:' 사이) — 보기 제목에 같은 낱말이 있어도 헷갈리지 않게
#------------------------------------------------------------------
def material_of(prompt:str) -> str:
    start = prompt.find("문서:")
    end = prompt.find("보기:")
    return prompt[start:end]


#------------------------------------------------------------------
# 가짜 VLM : 보기 줄을 읽어 rule(titles, material) → {제목: 확률} 로 첫 토큰 logprobs 를 만든다.
#------------------------------------------------------------------
class FakeVlm:

    def __init__(self, rule):
        self.rule = rule          # 함수 : (titles:list, material:str) → {title: prob}
        self.calls:int = 0        # 부른 수

    def __call__(self, url, body, timeout):
        self.calls += 1
        prompt = body["messages"][1]["content"]
        letter_to_title:dict = {}
        in_options = False
        for line in prompt.splitlines():
            if line.startswith("보기:"):
                in_options = True
                continue
            if in_options:
                match = OPTION_PATTERN.match(line)
                if match:
                    letter_to_title[match.group(1)] = match.group(2)
        probs = self.rule(list(letter_to_title.values()), material_of(prompt))
        top_logprobs:list = []
        for letter, title in letter_to_title.items():
            prob = probs.get(title, 0.0)
            if prob > 0:
                top_logprobs.append({"token": letter, "logprob": math.log(prob)})
        top_logprobs.append({"token": "\n", "logprob": math.log(0.0001)})
        return {"choices": [{"logprobs": {"content": [{"top_logprobs": top_logprobs}]}}]}


#------------------------------------------------------------------
# 확률표 만들기 : 정한 제목에 정한 확률, 남은 확률은 나머지 보기에 고르게
#------------------------------------------------------------------
def spread(titles:list, fixed:dict) -> dict:
    result:dict = {}
    rest_titles:list = []
    for title in titles:
        if title in fixed:
            result[title] = fixed[title]
        else:
            rest_titles.append(title)
    remaining = max(0.0, 1.0 - sum(result.values()))
    for title in rest_titles:
        result[title] = remaining / len(rest_titles)
    return result


#------------------------------------------------------------------
# 기본 규칙 : 글에 '시험평가' 가 있으면 시험평가 탐지기 0.9, 아니면 '해당 없음' 0.9 (잘 만든 탐지기)
#------------------------------------------------------------------
def good_rule(titles:list, material:str) -> dict:
    if "시험평가" in material and DETECTOR_NAME in titles:
        return spread(titles, {DETECTOR_NAME: 0.9})
    return spread(titles, {NONE_TITLE: 0.9})


#######################################################################################################
# 공통 준비 : 임시 DB · 임시 custom 파일 · 설정 · 가짜 VLM
#######################################################################################################
class DetectorTestBase(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.custom_path = os.path.join(self.temp_dir, "taxonomies", "custom.yaml")
        self.settings = {
            "TAXONOMY": {"ENABLED": True, "SETS": {}, "MODE": "always", "PERMUTATIONS_BY_LEVEL": [2, 1],
                         "MIN_PROB": 0.35, "MAX_CHOICES": 10},
            "DETECTORS": {"ENABLED": True, "FILE": self.custom_path, "TAXONOMY_NAME": "custom",
                          "NEGATIVE_MAX_PROB": 0.5, "CONFUSED_MARGIN": 0.2, "APPLY_GRADE": False},
            "SECURITY": {"ALLOWED_LOCAL_DIRS": [SAMPLES_DIR, self.temp_dir]},
            "LIMITS": {"MIN_DOC_CHARS": 20, "MAX_DOC_CHARS": 1500},
            "MODELS": {"VLM_BASE_URL": "http://fake:1", "VLM_MODEL": "fake"},
        }
        # 설정 · DB · VLM 바꿔 끼우기
        self.saved_loader = app_module._load_settings
        app_module._load_settings = lambda: self.settings
        self.saved_store = store_module._g_result_store
        store_module._g_result_store = ResultStore(db_path=os.path.join(self.temp_dir, "results.db"))
        self.store = store_module._g_result_store
        self.saved_post = app_module._g_detector_post_func
        self.rule = good_rule
        self.fake = FakeVlm(lambda titles, material: self.rule(titles, material))
        app_module._g_detector_post_func = self.fake
        self.saved_reload = app_module._reload_after_detector_change
        app_module._load_taxonomies(settings=self.settings)

    def tearDown(self):
        app_module._load_settings = self.saved_loader
        store_module._g_result_store = self.saved_store
        app_module._g_detector_post_func = self.saved_post
        app_module._reload_after_detector_change = self.saved_reload
        # 등록부에서 이 시험의 taxonomy:custom 지문이 다른 시험에 남지 않게
        app_module._load_taxonomies(settings={"TAXONOMY": {"ENABLED": False}})
        app_module._g_taxonomy_classifiers = {}
        app_module._g_taxonomy_errors = {}
        app_module._g_taxonomy_warnings = {}
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    #------------------------------------------------------------------
    # 도우미 : 등록 · 시험 · 승인
    #------------------------------------------------------------------
    def register(self, name:str=DETECTOR_NAME, sample_path:str=POSITIVE_PATH, description:str="",
                 keywords=None, default_grade="S"):
        body = DetectorCreate(name=name, sample_path=sample_path, description=description,
                              keywords=keywords or ["시험평가", "운용시험"], default_grade=default_grade)
        return app_module.create_detector(body)

    def run_test(self, detector_id:str, negatives=None):
        body = DetectorTestRequest(negative_paths=negatives if negatives is not None else [MEMO_PATH, BUDGET_PATH])
        return app_module.detector_test(detector_id, body)

    def assert_http(self, status_code:int, func, *args, **kwargs) -> str:
        with self.assertRaises(HTTPException) as raised:
            func(*args, **kwargs)
        self.assertEqual(raised.exception.status_code, status_code, raised.exception.detail)
        return str(raised.exception.detail)

    def history_actions(self, detector_id:str) -> list:
        return [row["action"] for row in self.store.list_detector_history(detector_id=detector_id)]

    def write_custom(self, node_count:int):
        # 사람이 손으로 쓴 custom 파일 (API 이력 없음)
        nodes = [{"ID": f"hand_{index:02d}", "TITLE": f"수기 유형 {index}"} for index in range(1, node_count + 1)]
        os.makedirs(os.path.dirname(self.custom_path), exist_ok=True)
        with open(self.custom_path, "w", encoding="utf-8") as custom_file:
            yaml.safe_dump({"NAME": "custom", "NODES": nodes}, custom_file, allow_unicode=True)


#######################################################################################################
# T005 : detectors · detector_history 표
#######################################################################################################
class DetectorTableTest(DetectorTestBase):

    def test_create_get_list_update(self):
        self.assertEqual(self.store.next_detector_id(), "det_001")
        detector = {"id": "det_001", "name": "가", "description": "설명", "keywords": ["k1"], "sample_path": "/a.txt",
                    "sample_sha256": "sha256:x", "default_grade": "S", "status": "draft", "created_at": "2026-12-18T10:00:00+09:00"}
        self.assertTrue(self.store.create_detector(detector))
        self.assertFalse(self.store.create_detector(dict(detector, id="det_002")))   # 같은 이름 → 실패
        self.assertEqual(self.store.next_detector_id(), "det_002")

        saved = self.store.get_detector("det_001")
        self.assertEqual(saved["keywords"], ["k1"])
        self.assertIsNone(saved["last_test"])
        self.assertEqual(self.store.get_detector_by_name("가")["id"], "det_001")
        self.assertIsNone(self.store.get_detector("det_999"))

        self.assertTrue(self.store.update_detector("det_001", {"status": "active", "last_test": {"warnings": []},
                                                               "unknown_column": "무시"}))
        self.assertEqual(self.store.get_detector("det_001")["last_test"], {"warnings": []})
        self.assertEqual(len(self.store.list_detectors(status="active")), 1)
        self.assertEqual(len(self.store.list_detectors(status="draft")), 0)

    def test_history_and_last_file_sha(self):
        self.assertIsNone(self.store.last_detector_file_sha())   # API 가 파일을 쓴 적 없음
        self.store.add_detector_history(detector_id="det_001", action="create")
        self.store.add_detector_history(detector_id="det_001", action="approve", file_sha_before="", file_sha_after="sha256:a")
        self.store.add_detector_history(detector_id="det_001", action="test")
        self.assertEqual(self.store.last_detector_file_sha(), "sha256:a")
        self.store.add_detector_history(detector_id="det_001", action="disable", file_sha_before="sha256:a", file_sha_after="")
        self.assertEqual(self.store.last_detector_file_sha(), "")   # 마지막 쓰기가 파일을 지웠음
        self.assertEqual(self.history_actions("det_001"), ["create", "approve", "test", "disable"])


#######################################################################################################
# T008 US1 : 등록
#######################################################################################################
class RegisterTest(DetectorTestBase):

    def test_register_auto_description(self):
        item = self.register(description="")
        self.assertEqual(item.id, "det_001")
        self.assertEqual(item.status, "draft")
        self.assertEqual(item.description_source, "auto")
        self.assertIn(DETECTOR_NAME, item.description_final)
        self.assertIn("(키워드: 시험평가, 운용시험)", item.description_final)
        self.assertTrue(item.sample_sha256.startswith("sha256:"))
        self.assertEqual(self.history_actions("det_001"), ["create"])
        # 등록만으로는 운영 분류체계가 생기지 않음 (draft)
        self.assertNotIn("custom", app_module._g_taxonomy_classifiers)
        self.assertFalse(os.path.exists(self.custom_path))

    def test_register_custom_description_and_keywords(self):
        item = self.register(description="무기체계 개발 · 운용 시험평가 결과 보고서", keywords=["시험평가", "시험평가", " 운용시험 "])
        self.assertEqual(item.description_source, "custom")
        self.assertEqual(item.keywords, ["시험평가", "운용시험"])   # 중복 · 공백 정리
        self.assertEqual(item.description_final, "무기체계 개발 · 운용 시험평가 결과 보고서 (키워드: 시험평가, 운용시험)")

    def test_duplicate_name_409(self):
        self.register()
        self.assert_http(409, self.register)

    def test_path_outside_allowed_400(self):
        detail = self.assert_http(400, self.register, sample_path="/etc/hosts")
        self.assertIn("PATH_NOT_ALLOWED", detail)

    def test_too_little_text_400(self):
        # 기존 문서 추출기가 먼저 '최소 20자' 로 거부하거나, 탐지기 검사가 LIMITS.MIN_DOC_CHARS 로 거부
        detail = self.assert_http(400, self.register, sample_path=SHORT_PATH)
        self.assertIn("20", detail)
        self.assertIsNone(self.store.get_detector_by_name(DETECTOR_NAME))   # 저장 안 됨

    def test_bad_grade_400_and_disabled_503(self):
        self.assert_http(400, self.register, default_grade="X")
        self.settings["DETECTORS"]["ENABLED"] = False
        self.assert_http(503, self.register)
        self.assert_http(503, app_module.list_detectors)

    def test_list_and_get(self):
        self.register()
        listing = app_module.list_detectors()
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["max_detectors"], 9)
        detail = app_module.get_detector("det_001")
        self.assertEqual(detail.history[0]["action"], "create")
        self.assert_http(404, app_module.get_detector, "det_404")
        self.assert_http(400, app_module.list_detectors, status="weird")


#######################################################################################################
# T008 US1 : 사전 시험 (가짜 VLM 으로 경고 경우마다)
#######################################################################################################
class DetectorRunTest(DetectorTestBase):

    def test_good_detector_no_warning(self):
        self.register()
        report = self.run_test("det_001")
        self.assertEqual(report.warnings, [])
        self.assertEqual(report.positive["rank"], 1)
        self.assertGreaterEqual(report.positive["prob"], 0.85)
        self.assertEqual(len(report.negatives), 2)
        self.assertFalse(report.negatives[0]["hit"])
        self.assertEqual(report.choices, ["det_001"])
        self.assertEqual(report.vlm_calls, 6)            # 문서 3건 × 최상위 순서 2번 (PERMUTATIONS_BY_LEVEL [2, 1])
        self.assertIsNotNone(report.tested_at)
        # 결과 저장 · 이력, 운영 분류체계는 그대로 (draft 는 판정에 안 쓰임)
        self.assertEqual(self.store.get_detector("det_001")["last_test"]["warnings"], [])
        self.assertEqual(self.history_actions("det_001"), ["create", "test"])
        self.assertNotIn("custom", app_module._g_taxonomy_classifiers)

    def test_low_positive(self):
        self.register()
        self.rule = lambda titles, material: spread(titles, {DETECTOR_NAME: 0.2, NONE_TITLE: 0.8})
        report = self.run_test("det_001", negatives=[])
        self.assertIn(WARNING_LOW_POSITIVE, report.warnings)
        self.assertEqual(report.positive["rank"], 2)
        self.assertTrue(any("설명 · 키워드를 보강" in message for message in report.messages))

    def test_negative_hit(self):
        self.register()
        self.rule = lambda titles, material: spread(titles, {DETECTOR_NAME: 0.9})   # 무엇이든 이 탐지기로
        report = self.run_test("det_001")
        self.assertEqual(report.warnings, [WARNING_NEGATIVE_HIT])
        self.assertTrue(report.negatives[0]["hit"])
        self.assertEqual(report.negatives[0]["rank"], 1)

    def test_negative_path_not_allowed_reported(self):
        self.register()
        report = self.run_test("det_001", negatives=["/etc/hosts"])
        self.assertIn("PATH_NOT_ALLOWED", report.negatives[0]["error"])
        self.assertFalse(report.negatives[0]["hit"])

    def test_confused_with_active_detector(self):
        # 1) 다른 탐지기 '시험계획서' 를 먼저 승인 (운영 custom 분류체계에 들어감)
        self.register(name="시험계획서", description="시험 계획", keywords=["시험계획"], default_grade="O")
        self.run_test("det_001")
        app_module.approve_detector("det_001", force=True)
        operational = app_module._g_taxonomy_classifiers["custom"]
        operational_node_ids = list(operational.taxonomy.nodes.keys())

        # 2) 새 탐지기 : 예시 문서에서 두 탐지기 확률 차 0.1 < 0.2
        self.register()
        self.rule = lambda titles, material: spread(titles, {DETECTOR_NAME: 0.5, "시험계획서": 0.4, NONE_TITLE: 0.1})
        report = self.run_test("det_002", negatives=[])
        self.assertEqual(report.warnings, [WARNING_CONFUSED])
        self.assertEqual(report.choices, ["det_001", "det_002"])
        self.assertEqual(report.confused_with[0]["id"], "det_001")
        self.assertEqual(report.confused_with[0]["title"], "시험계획서")
        self.assertTrue(report.confused_with[0]["within_margin"])
        # 운영 분류체계 객체 · 노드는 그대로 (임시 분류체계로만 시험)
        self.assertIs(app_module._g_taxonomy_classifiers["custom"], operational)
        self.assertEqual(list(operational.taxonomy.nodes.keys()), operational_node_ids)
        self.assertNotIn("det_002", operational.taxonomy.nodes)

    def test_over_limit(self):
        # 사람이 쓴 custom 파일에 노드 9개 → 초안을 더하면 보기 11개('해당 없음' 포함) > MAX_CHOICES 10
        self.write_custom(node_count=9)
        self.assertEqual(app_module._reload_taxonomies(settings=self.settings), "")
        self.register()
        report = self.run_test("det_001")
        self.assertEqual(report.warnings, [WARNING_OVER_LIMIT])
        self.assertEqual(report.vlm_calls, 0)            # 판정 불가라 VLM 을 부르지 않음
        self.assertEqual(self.fake.calls, 0)

    def test_sample_judge_failure_502(self):
        self.register()

        def broken(titles, material):
            raise RuntimeError("가짜 VLM 오류")
        self.rule = broken
        self.assert_http(502, self.run_test, "det_001")


#######################################################################################################
# T012 US2 : 승인 · 끄기 · 다시 읽기
#######################################################################################################
class ApproveDisableTest(DetectorTestBase):

    def test_approve_writes_file_reloads_and_changes_version(self):
        self.register()
        self.run_test("det_001")
        version_before = app_module._g_policy_registry.version

        result = app_module.approve_detector("det_001")
        self.assertEqual(result.status, "active")
        self.assertEqual(result.previous_policy_version, version_before or None)
        self.assertNotEqual(result.policy_version, version_before)
        self.assertEqual(result.active_count, 1)

        # 파일 내용 (단층 YAML + 확장 칸)
        with open(self.custom_path, "r", encoding="utf-8") as custom_file:
            data = yaml.safe_load(custom_file)
        self.assertEqual(data["NAME"], "custom")
        self.assertEqual(data["NODES"][0]["ID"], "det_001")
        self.assertEqual(data["NODES"][0]["DEFAULT_GRADE"], "S")
        self.assertEqual(data["NODES"][0]["KEYWORDS"], ["시험평가", "운용시험"])
        self.assertEqual(result.file_sha256, file_fingerprint(self.custom_path))

        # GET /taxonomies/custom 에 노드, 정책 구성 요소 taxonomy:custom
        detail = app_module.get_taxonomy("custom")
        self.assertEqual(detail["top_choices"], ["det_001"])
        self.assertEqual(detail["nodes"][0]["default_grade"], "S")
        self.assertIn("taxonomy:custom", app_module._g_policy_registry.fingerprints())
        self.assertEqual(self.history_actions("det_001"), ["create", "test", "approve"])
        self.assertEqual(self.store.get_detector("det_001")["status"], "active")
        self.assert_http(409, app_module.approve_detector, "det_001")   # 이미 승인

    def test_warning_needs_force_and_untested_409(self):
        self.register()
        detail = self.assert_http(409, app_module.approve_detector, "det_001")   # 시험 안 함
        self.assertIn("사전 시험", detail)
        self.rule = lambda titles, material: spread(titles, {DETECTOR_NAME: 0.2, NONE_TITLE: 0.8})
        self.run_test("det_001", negatives=[])
        detail = self.assert_http(409, app_module.approve_detector, "det_001")   # 경고 있음
        self.assertIn(WARNING_LOW_POSITIVE, detail)
        result = app_module.approve_detector("det_001", force=True)
        self.assertEqual(result.warnings, [WARNING_LOW_POSITIVE])
        last_history = self.store.list_detector_history(detector_id="det_001")[-1]
        self.assertEqual((last_history["action"], last_history["note"]), ("approve", "force"))

    def test_tenth_approve_over_limit_409(self):
        for index in range(1, 10):
            self.register(name=f"유형 {index}")
            app_module.approve_detector(f"det_{index:03d}", force=True)
        self.assertEqual(len(app_module._g_taxonomy_classifiers["custom"].taxonomy.nodes), 9)
        self.register(name="유형 10")
        detail = self.assert_http(409, app_module.approve_detector, "det_010", force=True)
        self.assertIn("MAX_CHOICES", detail)
        self.assertEqual(self.store.get_detector("det_010")["status"], "draft")

    def test_hand_edited_file_409(self):
        self.register()
        self.run_test("det_001")
        app_module.approve_detector("det_001")
        with open(self.custom_path, "a", encoding="utf-8") as custom_file:
            custom_file.write("# 손으로 고침\n")
        edited_sha = file_fingerprint(self.custom_path)
        self.register(name="다른 유형")
        detail = self.assert_http(409, app_module.approve_detector, "det_002", force=True)
        self.assertIn("손으로", detail)
        self.assertEqual(file_fingerprint(self.custom_path), edited_sha)   # 덮어쓰지 않음
        self.assert_http(409, app_module.disable_detector, "det_001")       # 끄기도 막힘

    def test_reload_failure_keeps_previous(self):
        self.register()
        self.run_test("det_001")
        version_before = app_module._g_policy_registry.version

        def failing_reload():
            return "가짜 다시 읽기 실패"
        app_module._reload_after_detector_change = failing_reload
        detail = self.assert_http(409, app_module.approve_detector, "det_001")
        self.assertIn("이전 분류체계 유지", detail)
        self.assertFalse(os.path.exists(self.custom_path))                 # 쓰기 전(파일 없음)으로 되돌림
        self.assertEqual(self.store.get_detector("det_001")["status"], "draft")
        self.assertEqual(app_module._g_policy_registry.version, version_before)
        self.assertEqual(self.history_actions("det_001")[-1], "approve_failed")

    def test_disable_active_and_draft(self):
        self.register()
        self.run_test("det_001")
        active_version = app_module.approve_detector("det_001").policy_version
        self.register(name="두번째 유형", description="두번째")
        self.run_test("det_002")   # 가짜 규칙상 예시 문서가 det_001 로 가서 경고가 남 → force
        two_version = app_module.approve_detector("det_002", force=True).policy_version
        self.assertNotEqual(two_version, active_version)

        # 1) 하나 끄기 → 파일에서 빠지고 다시 읽음, 버전 바뀜
        result = app_module.disable_detector("det_001")
        self.assertEqual(result.status, "disabled")
        self.assertNotEqual(result.policy_version, two_version)
        self.assertEqual(app_module.get_taxonomy("custom")["top_choices"], ["det_002"])
        self.assertEqual(self.history_actions("det_001"), ["create", "test", "approve", "disable"])
        self.assert_http(409, app_module.disable_detector, "det_001")       # 이미 꺼짐

        # 2) 마지막 하나 끄기 → 파일 삭제 → custom 분류체계 · 지문이 빠짐
        app_module.disable_detector("det_002")
        self.assertFalse(os.path.exists(self.custom_path))
        self.assertNotIn("custom", app_module._g_taxonomy_classifiers)
        self.assertNotIn("taxonomy:custom", app_module._g_policy_registry.fingerprints())
        self.assertEqual(self.store.last_detector_file_sha(), "")

        # 3) 끈 탐지기를 다시 승인할 수 있음 (파일이 없어도 지문 대조 통과)
        app_module.approve_detector("det_001")
        self.assertEqual(app_module.get_taxonomy("custom")["top_choices"], ["det_001"])

        # 4) 초안 끄기는 파일과 상관없음
        self.register(name="초안 유형")
        draft_result = app_module.disable_detector("det_003")
        self.assertEqual(draft_result.status, "disabled")
        self.assertEqual(self.history_actions("det_003"), ["create", "disable"])

    def test_policy_reload_reads_taxonomies(self):
        # 손으로 쓴 custom 파일 → POST /policy/reload 로 읽힘 (예전에는 택소노미를 다시 읽지 않았다)
        self.write_custom(node_count=2)
        reloaded = app_module.reload_business_grades()
        self.assertIn("custom", reloaded["taxonomies"])
        loaded_classifier = app_module._g_taxonomy_classifiers["custom"]
        fingerprint = app_module._g_policy_registry.fingerprints()["taxonomy:custom"]

        # 파일을 망가뜨리면 409 + 이전 분류체계 · 지문 유지
        with open(self.custom_path, "w", encoding="utf-8") as custom_file:
            custom_file.write("NODES:\n  - {ID: hand_01, TITLE: 가, DEFAULT_GRADE: Z}\n")
        detail = self.assert_http(409, app_module.reload_business_grades)
        self.assertIn("이전 분류체계 유지", detail)
        self.assertIs(app_module._g_taxonomy_classifiers["custom"], loaded_classifier)
        self.assertEqual(app_module._g_policy_registry.fingerprints()["taxonomy:custom"], fingerprint)


#######################################################################################################
# T017 US3 : 판정 결과에 탐지 표시 · 등급 반영
#######################################################################################################
class DetectorGradeTest(DetectorTestBase):

    def setUp(self):
        super().setUp()
        self.register()
        self.run_test("det_001")
        app_module.approve_detector("det_001")
        # 운영 판정기에도 가짜 VLM (승인 뒤 다시 읽어 만든 분류기는 실제 VLM 을 부르므로)
        app_module._g_taxonomy_classifiers["custom"].post_func = self.fake

    def make_response(self, code:str, taxonomy_result:dict) -> ClassifyResponse:
        labels = {"C": "critical", "S": "secure", "O": "open"}
        probs = {"critical": 0.02, "secure": 0.03, "open": 0.95}
        if code == "C":
            probs = {"critical": 0.95, "secure": 0.03, "open": 0.02}
        return ClassifyResponse(request_id="r1", source_type="document", input_path=POSITIVE_PATH, status=Status.SUCCESS,
                                result=ClassifyResult(label=labels[code], code=code, confidence=0.95, probs=probs,
                                                      rationale=Rationale(primary_reason="내용", detail="상세", policy_item=code),
                                                      taxonomy_result=taxonomy_result),
                                error=None, elapsed_ms=1)

    def judged(self) -> dict:
        request = ClassifyRequest(source_type="document", path=POSITIVE_PATH, options={"taxonomy": "custom"})
        with open(POSITIVE_PATH, "r", encoding="utf-8") as sample_file:
            text = sample_file.read()
        return app_module._run_taxonomy(request=request, text=text)

    def test_classify_uses_custom_taxonomy(self):
        taxonomy_result = self.judged()
        self.assertEqual(taxonomy_result["status"], "success")
        self.assertEqual(taxonomy_result["dc_id"], "det_001")
        self.assertEqual(taxonomy_result["taxonomy"], "custom")

    def test_display_only_by_default(self):
        response = self.make_response(code="O", taxonomy_result=self.judged())
        raised = app_module._apply_detector_grade(response=response)
        self.assertFalse(raised)
        self.assertIsNone(response.result.final_grade)
        detector_info = response.result.taxonomy_result["detector"]
        self.assertEqual((detector_info["id"], detector_info["default_grade"]), ("det_001", "S"))
        self.assertFalse(detector_info["applied"])
        self.assertIn("탐지기 det_001", response.result.rationale.detail)
        self.assertIn("표시만", response.result.rationale.detail)

    def test_apply_grade_raises_only(self):
        self.settings["DETECTORS"]["APPLY_GRADE"] = True
        response = self.make_response(code="O", taxonomy_result=self.judged())
        self.assertTrue(app_module._apply_detector_grade(response=response))
        self.assertEqual(response.result.final_grade, "S")
        self.assertEqual(response.result.grade_source, SOURCE_DETECTOR)
        self.assertTrue(response.result.taxonomy_result["detector"]["raised"])
        # 내용이 C 면 내리지 않음
        high_response = self.make_response(code="C", taxonomy_result=self.judged())
        self.assertFalse(app_module._apply_detector_grade(response=high_response))
        self.assertIsNone(high_response.result.final_grade)
        self.assertIsNone(high_response.result.grade_source)

    def test_other_taxonomy_or_unassigned_ignored(self):
        self.settings["DETECTORS"]["APPLY_GRADE"] = True
        unassigned = {"status": "success", "taxonomy": "custom", "dc_id": None, "unassigned": True}
        self.assertFalse(app_module._apply_detector_grade(response=self.make_response(code="O", taxonomy_result=unassigned)))
        other = {"status": "success", "taxonomy": "itsec", "dc_id": "det_001", "unassigned": False}
        response = self.make_response(code="O", taxonomy_result=other)
        self.assertFalse(app_module._apply_detector_grade(response=response))
        self.assertNotIn("detector", response.result.taxonomy_result)

    def test_triage_detector_raise(self):
        probs = {"critical": 0.01, "secure": 0.02, "open": 0.97}
        review = decide_review_status(code="O", probs=probs, request_id="r-1", final_code="S", detector_raise=True,
                                      triage_settings={"ENABLED": True, "SAMPLE_RATE": 0})
        self.assertEqual(review["review_reason"], REASON_DETECTOR_RAISE)
        # 끄면 검토로 안 보냄
        review = decide_review_status(code="O", probs=probs, request_id="r-1", final_code="S", detector_raise=True,
                                      triage_settings={"ENABLED": True, "SAMPLE_RATE": 0, "REVIEW_DETECTOR_RAISE": False})
        self.assertNotEqual(review["review_reason"], REASON_DETECTOR_RAISE)


if __name__ == "__main__":
    unittest.main()
