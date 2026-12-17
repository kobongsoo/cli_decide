#----------------------------------------------------------------------
# moai_decide 짧은 텍스트 실시간 판정 시험 (MD-014) — 모델 서버 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_text_api -v
# - 출처 : specs/MD-014-text-classify-api (US1~US4 수락 시나리오 · SC-006 · SC-007)
#----------------------------------------------------------------------
# 확인하는 것 :
#   TextInputTest     — validate_text_input(빈 글 · 공백 · NUL · 길이 초과 · 최소 길이), normalize_text, cache_key (T004 · T005)
#   KeywordSpanTest   — find_keyword_spans · judged_end_in_original (T017, SC-006)
#   CacheGateUnitTest — LRU · TTL · 원문 없음, 세마포어, 분위수 (T020 · T023)
#   ClassifierArgTest — classify 의 timeout · max_chars 전달, 시간 초과 5004, 키워드 사전 불변 (T009 · T010 · T018)
#   TextApiTest       — US1 응답 형식 · 오류 코드 매핑 · 잘림 / US2 span / US3 캐시 · BUSY / US4 트리아지 · 저장 (T011 · T020 · T021 · T028)
#----------------------------------------------------------------------
# 서버 함수를 직접 부른다 (httpx 가 없어 TestClient 대신 — test_triage · test_grades_api 와 같은 방식)
# 결과 DB 는 늘 임시 폴더에 만든다 (운영 DB data/moai_decide_results.db 는 열지 않음)
#----------------------------------------------------------------------

import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
import urllib.error

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import src.server.app as app_module
import src.server.result_store as result_store_module
import src.classifier.llm_classifier as llm_module
from src.server.schemas import TextClassifyRequest
from src.server.security import validate_text_input
from src.server.text_api import (normalize_text, cache_key, judged_end_in_original, TextResultCache, TextGate,
                                 TextApiMetrics, percentile, merge_text_api_settings, DEFAULT_TEXT_API_SETTINGS)
from src.classifier.llm_classifier import find_keyword_spans, is_timeout_error, KEYWORD_LIST, LlmClassifier, ERROR_TIMEOUT
from src.policy.policy_version import PolicyRegistry
# 다른 시험의 도우미만 가져옴 (클래스를 가져오면 그 시험이 여기서 한 번 더 돌기 때문에 TestCase 는 가져오지 않음)
from tests.test_triage import BASE_SETTINGS, make_probs, top_code

# 시험 상수
SECRET_TEXT = "이 자료는 국방 작전계획 대외비 문서입니다. 외부 유출 금지."
OPEN_TEXT = "다음 주 월요일 오전 10시 강당에서 전 직원 안전교육이 있습니다."


#------------------------------------------------------------------
# 시험용 가짜 LLM 분류기
# => 글 안의 'PROBS c s o' 를 확률로 씀 (없으면 O 0.97). 호출 횟수 · 받은 인자를 기록하고, 지연 · 오류를 넣을 수 있음
#------------------------------------------------------------------
class TextFakeClassifier:
    model = "fake-model"

    def __init__(self, delay_sec:float=0.0, error_code:int=0):
        self.delay_sec = delay_sec       # 판정마다 기다릴 시간 (동시 한도 시험용)
        self.error_code = error_code     # 0 이 아니면 이 에러코드를 돌려줌
        self.calls:list = []             # [(글 길이, timeout, max_chars), ...]
        self._lock = threading.Lock()

    def classify_with_rationale(self, text:str, timeout:float=300.0, max_chars:int=0):
        with self._lock:
            self.calls.append((len(text), timeout, max_chars))
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)
        if self.error_code != 0:
            return {}, self.error_code

        judged_text = text
        if max_chars > 0:
            judged_text = text[:max_chars]
        probs = make_probs(0.01, 0.02, 0.97)
        for line in judged_text.splitlines():
            if line.startswith("PROBS "):
                parts = line.split()
                probs = make_probs(float(parts[1]), float(parts[2]), float(parts[3]))
        code = top_code(probs)
        grade = {"C": "critical", "S": "secure", "O": "open"}[code]
        keywords:list = []
        for keyword in KEYWORD_LIST:
            if keyword in judged_text:
                keywords.append(keyword)
        result = {
            "grade": grade, "code": code, "confidence": probs[grade], "probs": probs,
            "rationale": {"primary_reason": f"{code} 등급 근거", "detail": "d", "policy_item": "O", "keywords": keywords[:10]},
        }
        return result, 0


#######################################################################################################
# 입력 검사 · 정규화 · 캐시 키 (T004 · T005)
#######################################################################################################
class TextInputTest(unittest.TestCase):

    def setUp(self):
        self.settings = {"TEXT_API": dict(DEFAULT_TEXT_API_SETTINGS), "LIMITS": {"MAX_DOC_CHARS": 1500}}
        self.settings["TEXT_API"]["MAX_INPUT_CHARS"] = 100

    # 빈 글 · 공백만 · 제어 문자만 → TEXT_EMPTY
    def test_empty(self):
        for text in ["", "   ", "\n\t \r\n", "\x07\x08 "]:
            self.assertEqual(validate_text_input(text=text, settings=self.settings)[1], "TEXT_EMPTY", repr(text))

    # NUL → TEXT_INVALID (다른 제어 문자는 통과)
    def test_nul(self):
        self.assertEqual(validate_text_input(text="국방\x00자료", settings=self.settings)[1], "TEXT_INVALID")
        self.assertEqual(validate_text_input(text="국방\x07자료", settings=self.settings), (True, "", ""))

    # 길이 초과 → TEXT_TOO_LONG, 메시지에 허용 길이
    def test_too_long(self):
        ok, code, message = validate_text_input(text="가" * 101, settings=self.settings)
        self.assertEqual((ok, code), (False, "TEXT_TOO_LONG"))
        self.assertIn("100", message)
        self.assertTrue(validate_text_input(text="가" * 100, settings=self.settings)[0])

    # 한 글자도 판정 (MIN_CHARS 1), 최소 길이를 올리면 거부
    def test_min_chars(self):
        self.assertTrue(validate_text_input(text="네", settings=self.settings)[0])
        self.settings["TEXT_API"]["MIN_CHARS"] = 3
        self.assertEqual(validate_text_input(text=" 네 ", settings=self.settings)[1], "TEXT_EMPTY")

    # NFC · 제어 문자 → 공백 · 앞뒤 공백 제거 (연속 공백은 그대로)
    def test_normalize(self):
        decomposed = unicodedata.normalize("NFD", "국방 자료")
        self.assertNotEqual(decomposed, "국방 자료")
        self.assertEqual(normalize_text(decomposed), "국방 자료")
        self.assertEqual(normalize_text("  국방\x07자료\n\n끝  "), "국방 자료\n\n끝")
        self.assertEqual(normalize_text("a  b"), "a  b")

    # 캐시 키 : 앞뒤 · 연속 공백 차이는 같은 키, 정책 · 모델 · LoRA · 판정 상한이 바뀌면 다른 키
    def test_cache_key(self):
        base = dict(policy_version="sha256:a", model="m", lora="l@1", judge_max_chars=1500)
        key = cache_key(normalized_text=normalize_text("  국방  작전계획\n대외비 "), **base)
        self.assertEqual(key, cache_key(normalized_text="국방 작전계획 대외비", **base))
        self.assertEqual(len(key), 64)
        for field, value in [("policy_version", "sha256:b"), ("model", "m2"), ("lora", "l@2"), ("judge_max_chars", 1000)]:
            changed = dict(base)
            changed[field] = value
            self.assertNotEqual(key, cache_key(normalized_text="국방 작전계획 대외비", **changed), field)

    # 판정 상한 기본값 = LIMITS.MAX_DOC_CHARS
    def test_merge_settings(self):
        self.assertEqual(merge_text_api_settings({"LIMITS": {"MAX_DOC_CHARS": 1500}})["JUDGE_MAX_CHARS"], 1500)
        self.assertEqual(merge_text_api_settings({"TEXT_API": {"JUDGE_MAX_CHARS": 300}})["JUDGE_MAX_CHARS"], 300)
        self.assertEqual(merge_text_api_settings(None)["MAX_CONCURRENCY"], 2)


#######################################################################################################
# 키워드 위치 (T017, SC-006)
#######################################################################################################
class KeywordSpanTest(unittest.TestCase):

    # 같은 키워드 두 번 → span 두 개, 잘라 보면 키워드와 같음
    def test_two_occurrences(self):
        text = "계좌 목록과 다른 계좌 정보"
        spans = find_keyword_spans(text=text)
        account_spans = [span for span in spans if span["keyword"] == "계좌"]   # 계좌 span 만
        self.assertEqual([(span["start"], span["end"]) for span in account_spans], [(0, 2), (10, 12)])
        for span in spans:
            self.assertEqual(text[span["start"]:span["end"]], span["keyword"])
            self.assertTrue(span["in_judged_part"])

    # 키워드 없음 → 빈 목록
    def test_no_keyword(self):
        self.assertEqual(find_keyword_spans(text=OPEN_TEXT.replace("안전교육", "교육")), [])

    # 이모지 · 결합 문자가 섞여도 text[start:end] == keyword (SC-006)
    def test_emoji(self):
        text = "😀👍🏽 주민등록번호와 계좌 정보가 포함된 영업비밀 🇰🇷 끝"
        spans = find_keyword_spans(text=text)
        found_keywords = set(span["keyword"] for span in spans)
        self.assertTrue({"주민등록번호", "계좌", "영업비밀", "비밀"}.issubset(found_keywords))
        for span in spans:
            self.assertEqual(text[span["start"]:span["end"]], span["keyword"])

    # 판정 범위 밖 키워드는 in_judged_part=false
    def test_judged_part(self):
        text = "대외비 " + "가" * 20 + " 계좌"
        spans = find_keyword_spans(text=text, judged_len=10)
        flags = {span["keyword"]: span["in_judged_part"] for span in spans}
        self.assertEqual(flags, {"대외비": True, "계좌": False})

    # 원문 기준 판정 범위 끝 : 앞 공백만큼 밀림, NFD 원문은 이분 탐색
    def test_judged_end(self):
        self.assertEqual(judged_end_in_original(original_text="  가나다라", judged_chars=2), 4)
        decomposed = unicodedata.normalize("NFD", "가나다라")   # 8 자모
        end = judged_end_in_original(original_text=decomposed, judged_chars=2)
        self.assertEqual(normalize_text(decomposed[:end]), "가나")
        self.assertEqual(end, 4)
        self.assertEqual(judged_end_in_original(original_text=decomposed, judged_chars=10), len(decomposed))   # 전체


#######################################################################################################
# 캐시 · 동시 한도 · 지표 단위 시험 (T020 · T023)
#######################################################################################################
class CacheGateUnitTest(unittest.TestCase):

    # 크기를 넘으면 가장 오래 안 쓴 항목부터 지움
    def test_lru(self):
        cache = TextResultCache(max_entries=2, ttl_sec=0)
        cache.put("a", {"v": 1})
        cache.put("b", {"v": 2})
        self.assertEqual(cache.get("a"), {"v": 1})   # a 를 최근 사용으로
        cache.put("c", {"v": 3})                      # b 가 밀려남
        self.assertIsNone(cache.get("b"))
        self.assertEqual((cache.get("a"), cache.get("c"), cache.size()), ({"v": 1}, {"v": 3}, 2))

    # 유효 시간이 지나면 없음
    def test_ttl(self):
        cache = TextResultCache(max_entries=10, ttl_sec=0.05)
        cache.put("a", {"v": 1})
        self.assertIsNotNone(cache.get("a"))
        time.sleep(0.08)
        self.assertIsNone(cache.get("a"))

    # 크기 0 이면 캐시 끔, 꺼낸 값을 고쳐도 캐시는 그대로
    def test_disabled_and_copy(self):
        off_cache = TextResultCache(max_entries=0, ttl_sec=10)
        off_cache.put("a", {"v": 1})
        self.assertIsNone(off_cache.get("a"))
        cache = TextResultCache(max_entries=1, ttl_sec=10)
        cache.put("a", {"v": 1})
        cache.get("a")["v"] = 99
        self.assertEqual(cache.get("a"), {"v": 1})

    # 세마포어 : 자리가 차면 대기 시간 뒤 False
    def test_gate(self):
        gate = TextGate(max_concurrency=1)
        self.assertTrue(gate.acquire(wait_ms=10))
        self.assertEqual(gate.in_flight(), 1)
        started = time.time()
        self.assertFalse(gate.acquire(wait_ms=50))
        self.assertGreaterEqual(time.time() - started, 0.04)
        gate.release()
        self.assertTrue(gate.acquire(wait_ms=10))
        gate.release()

    # 분위수 · 지표
    def test_metrics(self):
        self.assertIsNone(percentile([], 95))
        self.assertEqual(percentile(list(range(1, 101)), 95), 95.0)
        self.assertEqual(percentile([5], 50), 5.0)
        metrics = TextApiMetrics(window=10)
        metrics.record(elapsed_ms=100)
        metrics.record(elapsed_ms=2, cached=True)
        metrics.record(elapsed_ms=1, error_code="BUSY")
        metrics.record(elapsed_ms=1, error_code="TEXT_EMPTY")
        stats = metrics.snapshot()
        self.assertEqual((stats["requests"], stats["successes"], stats["cache_hits"], stats["busy_rejects"]), (4, 2, 1, 1))
        self.assertEqual(stats["cache_hit_rate"], 0.5)
        self.assertEqual(stats["errors_by_code"], {"BUSY": 1, "TEXT_EMPTY": 1})
        self.assertEqual((stats["miss_p95_ms"], stats["hit_p95_ms"]), (100.0, 2.0))


#######################################################################################################
# 분류기 인자 · 시간 초과 · 키워드 사전 (T009 · T010 · T018)
#######################################################################################################
class ClassifierArgTest(unittest.TestCase):

    def setUp(self):
        # __init__ 은 LLM 서버에 붙으므로 건너뛰고 필요한 속성만 채움
        self.classifier = object.__new__(LlmClassifier)
        self.classifier.policy = None
        self.classifier.base_url = "http://localhost:1"
        self.classifier.model = "m"
        self.classifier.variants = {}
        self.classifier.bias = None
        self.classifier.top_logprobs = 11
        self.saved_run = llm_module.run_cso_logits
        self.run_kwargs:list = []

    def tearDown(self):
        llm_module.run_cso_logits = self.saved_run

    def _patch_run(self, error:Exception=None):
        def fake_run(**kwargs):
            self.run_kwargs.append(kwargs)
            if error is not None:
                raise error
            return {"grade": "open", "code": "O", "letter": "C", "confidence": 0.9,
                    "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9}}
        llm_module.run_cso_logits = fake_run

    # 기본값이면 예전 동작(timeout 300, max_chars 0), 인자를 주면 그대로 전달
    def test_defaults_and_pass_through(self):
        self._patch_run()
        self.assertEqual(self.classifier.classify("글")[1], 0)
        self.assertEqual((self.run_kwargs[0]["timeout"], self.run_kwargs[0]["max_chars"]), (300.0, 0))
        result, error = self.classifier.classify_with_rationale("대외비 " + "가" * 10 + " 계좌", timeout=3, max_chars=5)
        self.assertEqual(error, 0)
        self.assertEqual((self.run_kwargs[1]["timeout"], self.run_kwargs[1]["max_chars"]), (3, 5))
        self.assertEqual(result["rationale"]["keywords"], ["대외비"])   # 판정한 앞 5자에서만

    # 시간 초과 → 5004, 그 외 요청 실패 → 5001
    def test_timeout_codes(self):
        for cause in [TimeoutError("timed out"), urllib.error.URLError(TimeoutError("timed out"))]:
            wrapped = RuntimeError("LLM 서버 요청 실패")
            wrapped.__cause__ = cause
            self.assertTrue(is_timeout_error(wrapped))
            self._patch_run(error=wrapped)
            self.assertEqual(self.classifier.classify("글", timeout=1)[1], ERROR_TIMEOUT)
        self._patch_run(error=RuntimeError("서버 오류 500"))
        self.assertEqual(self.classifier.classify("글")[1], 5001)

    # 키워드 사전 분리 뒤에도 예전과 같은 결과 (순서 · 최대 10개)
    def test_keyword_list_unchanged(self):
        self.assertEqual(KEYWORD_LIST[:3], ["비공개", "비밀", "대외비"])
        self.assertEqual(len(KEYWORD_LIST), 19)
        self.assertEqual(self.classifier._extract_keywords("영업비밀과 계좌"), ["비밀", "계좌", "영업비밀"])


#######################################################################################################
# API 시험 공통 준비 : 임시 DB · 가짜 분류기 · 설정 사본 (트리아지 켬, 표본 끔)
#######################################################################################################
class TextApiTestBase(unittest.TestCase):

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_text_"))

        # 임시 결과 DB
        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "text.db")
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=self.db_path)

        # 설정 사본
        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = dict(BASE_SETTINGS)
        self.settings["TEXT_API"] = dict(DEFAULT_TEXT_API_SETTINGS)
        self.settings["LIMITS"]["MAX_DOC_CHARS"] = 1500
        app_module._load_settings = lambda: self.settings

        # 가짜 분류기 · LLM 점검 통과
        self.saved_classifier = app_module._g_classifier
        self.fake = TextFakeClassifier()
        app_module._g_classifier = self.fake
        self.saved_check = app_module._check_llm_ready
        app_module._check_llm_ready = lambda: (True, "")

        # 정책 묶음 지문
        self.saved_registry = app_module._g_policy_registry
        self.registry = PolicyRegistry()
        self.registry._register(name="cso_policy", kind="file", source="test", sha256="sha256:" + "7" * 64)
        app_module._g_policy_registry = self.registry

        # 텍스트 판정 상태 비움 (새 설정으로 다시 만들게)
        app_module._reset_text_api_state()

    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        app_module._check_llm_ready = self.saved_check
        app_module._g_policy_registry = self.saved_registry
        result_store_module._g_result_store = self.saved_store
        app_module._reset_text_api_state()
        shutil.rmtree(self.work_dir, ignore_errors=True)

    #------------------------------------------------------------------
    # 텍스트 판정 호출 → (HTTP 상태 코드, 본문 dict, 헤더)
    #------------------------------------------------------------------
    def _post(self, text:str, **options):
        request = TextClassifyRequest(text=text, **options)
        response = app_module.classify_text(request)
        body = json.loads(response.body)
        return response.status_code, body, response.headers


#######################################################################################################
# US1 ~ US4 API 시험
#######################################################################################################
class TextApiTest(TextApiTestBase):

    # US1-1 : 정상 판정 응답 형식 (code · probs 합 1 · confidence · primary_reason), 세부 호수 · 택소노미 없음
    def test_us1_success_format(self):
        status_code, body, _ = self._post(SECRET_TEXT + "\nPROBS 0.95 0.04 0.01", context="prompt")
        self.assertEqual(status_code, 200)
        self.assertEqual((body["status"], body["cached"]), ("success", False))
        result = body["result"]
        self.assertEqual((result["code"], result["label"]), ("C", "critical"))
        self.assertAlmostEqual(sum(result["probs"].values()), 1.0, delta=0.01)
        self.assertEqual(set(result["probs"].keys()), {"critical", "secure", "open"})
        self.assertEqual(result["confidence"], 0.95)
        self.assertTrue(result["primary_reason"])
        self.assertIn("대외비", result["keywords"])
        self.assertEqual(body["policy_version"], self.registry.version)
        self.assertFalse(result["truncated"])
        self.assertNotIn("estimated_item", result)   # 세부 호수 추정 없음 (FR-011)
        self.assertEqual(self.fake.calls[0][1:], (3.0, 1500))   # 이 경로 전용 제한 시간 · 판정 상한 전달

    # US1-2 · 3 · NUL : 입력 오류는 모델을 부르지 않음, HTTP 코드 매핑
    def test_us1_input_errors(self):
        self.settings["TEXT_API"]["MAX_INPUT_CHARS"] = 50
        cases = [("   \n ", 400, "TEXT_EMPTY"), ("가" * 51, 413, "TEXT_TOO_LONG"), ("국방\x00자료", 400, "TEXT_INVALID")]
        for text, expected_status, expected_code in cases:
            status_code, body, _ = self._post(text)
            self.assertEqual((status_code, body["status"], body["error"]["code"]), (expected_status, "error", expected_code))
        too_long_body = self._post("가" * 51)[1]
        self.assertIn("max_input_chars=50", too_long_body["error"]["detail"])
        self.assertEqual(self.fake.calls, [])

    # US1-4 : 판정 상한보다 긴 텍스트 → 앞부분만, truncated · judged_chars · 근거 문구
    def test_us1_truncated(self):
        self.settings["TEXT_API"]["JUDGE_MAX_CHARS"] = 30
        app_module._reset_text_api_state()
        text = "대외비 " + "가" * 40 + " 계좌"
        status_code, body, _ = self._post(text)
        result = body["result"]
        self.assertEqual((status_code, result["truncated"], result["judged_chars"], result["text_length"]), (200, True, 30, len(text)))
        self.assertIn("앞 30자만 보고 판정함", result["detail"])
        self.assertEqual(self.fake.calls[0][2], 30)
        # US2-3 : 잘린 뒤쪽 키워드도 원문 기준 위치로, in_judged_part=false
        flags = {span["keyword"]: span["in_judged_part"] for span in result["spans"]}
        self.assertEqual(flags, {"대외비": True, "계좌": False})
        self.assertEqual(result["keywords"], ["대외비"])

    # US1-5 · 분류기 없음 · LLM 오류 · 시간 초과 → 503 / 504
    def test_us1_model_errors(self):
        app_module._check_llm_ready = lambda: (False, "어댑터 확인 실패")
        status_code, body, _ = self._post("점검 실패 시험")
        self.assertEqual((status_code, body["error"]["code"], body["error"]["detail"]), (503, "MODEL_ERROR", "어댑터 확인 실패"))
        app_module._check_llm_ready = lambda: (True, "")

        app_module._g_classifier = None
        self.assertEqual(self._post("분류기 없음 시험")[0], 503)

        app_module._g_classifier = TextFakeClassifier(error_code=ERROR_TIMEOUT)
        status_code, body, _ = self._post("시간 초과 시험")
        self.assertEqual((status_code, body["error"]["code"]), (504, "MODEL_TIMEOUT"))

        app_module._g_classifier = TextFakeClassifier(error_code=5001)
        status_code, body, _ = self._post("서버 오류 시험")
        self.assertEqual((status_code, body["error"]["code"]), (503, "MODEL_ERROR"))

    # TEXT_API.ENABLED=false → 404 (판정 · 지표 모두)
    def test_disabled(self):
        self.settings["TEXT_API"]["ENABLED"] = False
        status_code, body, _ = self._post("꺼짐 시험")
        self.assertEqual((status_code, body["error"]["code"]), (404, "TEXT_API_DISABLED"))
        with self.assertRaises(app_module.HTTPException) as context:
            app_module.classify_text_stats()
        self.assertEqual(context.exception.status_code, 404)

    # US2 : 같은 키워드 두 번 · 키워드 없음 · include_spans=false · INCLUDE_SPANS=false
    def test_us2_spans(self):
        text = "  주민등록번호와 계좌 정보가 포함된 영업비밀, 다른 계좌도 있음"
        result = self._post(text)[1]["result"]
        account_spans = [span for span in result["spans"] if span["keyword"] == "계좌"]
        self.assertEqual(len(account_spans), 2)
        for span in result["spans"]:
            self.assertEqual(text[span["start"]:span["end"]], span["keyword"])   # 원문(앞 공백 포함) 기준 (SC-006)
        self.assertEqual(result["keywords"].count("계좌"), 1)                     # 키워드 목록은 중복 없음

        empty_result = self._post("오늘 점심 메뉴는 비빔밥입니다")[1]["result"]
        self.assertEqual((empty_result["spans"], empty_result["code"]), ([], "O"))

        self.assertEqual(self._post(text, include_spans=False)[1]["result"]["spans"], [])
        self.settings["TEXT_API"]["INCLUDE_SPANS"] = False
        self.assertEqual(self._post(text)[1]["result"]["spans"], [])

    # US3-1 : 두 번째 요청은 캐시 (분류기 1회), 앞뒤 공백 · 줄바꿈만 다른 것도 적중, span 은 이번 원문 기준
    def test_us3_cache_hit(self):
        first = self._post("국방 작전계획 대외비 PROBS")[1]
        second_text = "\n  국방 작전계획   대외비 PROBS \n"
        second = self._post(second_text)[1]
        self.assertEqual((first["cached"], second["cached"]), (False, True))
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(second["model_ms"], 0)
        self.assertEqual(first["result"]["code"], second["result"]["code"])
        for span in second["result"]["spans"]:
            self.assertEqual(second_text[span["start"]:span["end"]], span["keyword"])
        stats = app_module.classify_text_stats()
        self.assertEqual((stats.requests, stats.cache_hits, stats.cache_entries), (2, 1, 1))

    # US3-2 : 정책 묶음 지문 · 모델이 바뀌면 미적중, /policy/reload 는 캐시를 비움
    def test_us3_cache_invalidation(self):
        self._post("정책 변경 시험 글")
        self.registry._register(name="business_grades", kind="file", source="test", sha256="sha256:" + "8" * 64)
        self.assertFalse(self._post("정책 변경 시험 글")[1]["cached"])
        self.assertTrue(self._post("정책 변경 시험 글")[1]["cached"])
        self.fake.model = "other-model"
        self.assertFalse(self._post("정책 변경 시험 글")[1]["cached"])
        self.assertTrue(self._post("정책 변경 시험 글")[1]["cached"])
        app_module._g_text_cache.clear()   # reload_business_grades 가 하는 일과 같음
        self.assertFalse(self._post("정책 변경 시험 글")[1]["cached"])

    # US3-4 · SC-007 : 캐시 내부 · 서버 로그에 원문이 없음
    def test_us3_no_raw_text_in_cache_and_log(self):
        unique_text = "고유문장XYZ 국방 작전계획 대외비 보안점검 Q7"
        log_buffer = io.StringIO()
        with contextlib.redirect_stdout(log_buffer):
            self._post(unique_text, client_ref="dlp-1")
            self._post(unique_text)
        cache_dump = json.dumps(app_module._g_text_cache.snapshot(), ensure_ascii=False)
        self.assertNotIn("고유문장XYZ", cache_dump)
        self.assertNotIn("고유문장XYZ", log_buffer.getvalue())
        self.assertIn("client_ref=dlp-1", log_buffer.getvalue())
        self.assertNotIn("spans", cache_dump)

    # US3-3 : 동시 한도 1, 지연 0.3초 분류기에 동시 3건 → 1건 이상 BUSY 503 + Retry-After
    def test_us3_busy(self):
        self.settings["TEXT_API"]["MAX_CONCURRENCY"] = 1
        self.settings["TEXT_API"]["QUEUE_WAIT_MS"] = 50
        app_module._reset_text_api_state()
        app_module._g_classifier = TextFakeClassifier(delay_sec=0.3)
        outcomes:list = []
        outcomes_lock = threading.Lock()

        def send(index:int):
            status_code, body, headers = self._post(f"동시 요청 {index} 고유 글")
            with outcomes_lock:
                outcomes.append((status_code, body, headers))

        threads = [threading.Thread(target=send, args=(index,)) for index in range(3)]   # 요청 3개 스레드
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        busy = [outcome for outcome in outcomes if outcome[0] == 503]
        self.assertGreaterEqual(len(busy), 1)
        self.assertEqual(busy[0][1]["error"]["code"], "BUSY")
        self.assertEqual(busy[0][2].get("retry-after"), "1")
        self.assertGreaterEqual(len([outcome for outcome in outcomes if outcome[0] == 200]), 1)
        self.assertEqual(app_module.classify_text_stats().busy_rejects, len(busy))

    # US4-1 : P(C)=0.12 인 O → needs_review / underclass_risk_c, 트리아지 끄면 null
    def test_us4_triage_hint(self):
        result = self._post("견적 메일 본문\nPROBS 0.12 0.03 0.85")[1]["result"]
        self.assertEqual((result["code"], result["review_status"], result["review_reason"]), ("O", "needs_review", "underclass_risk_c"))
        auto_result = self._post("회의록 공지\nPROBS 0.01 0.02 0.97")[1]["result"]
        self.assertEqual(auto_result["review_status"], "auto_confirmed")
        self.settings["TRIAGE"]["ENABLED"] = False
        off_result = self._post("트리아지 끔 공지\nPROBS 0.12 0.03 0.85")[1]["result"]
        self.assertIsNone(off_result["review_status"])
        # 검토 목록에는 아무것도 없음 (저장 자체를 안 함)
        self.assertEqual(app_module.get_results(review_status="needs_review")["total"], 0)

    # US4-2 · 3 : 저장 끔(기본) → DB 0행 / 켬 → source_type=text · input_path=text:sha256:… · 원문 없음
    def test_us4_save(self):
        self._post("저장 끔 시험 국방 대외비")
        self.assertEqual(app_module.get_statistics()["total"], 0)

        self.settings["TEXT_API"]["SAVE_RESULTS"] = True
        unique_text = "저장시험고유ABC 국방 대외비 계좌"
        body = self._post(unique_text + "\nPROBS 0.9 0.05 0.05")[1]
        saved = app_module.get_result_by_id(body["request_id"])
        self.assertEqual((saved["source_type"], saved["code"]), ("text", "C"))
        self.assertRegex(saved["input_path"], r"^text:sha256:[0-9a-f]{64}$")
        self.assertIsNone(saved.get("review_status"))   # 검토 목록에 올리지 않음
        statistics = app_module.get_statistics()
        self.assertEqual((statistics["total"], statistics["by_source_type"].get("text")), (1, 1))
        with open(self.db_path, "rb") as db_file:
            db_bytes = db_file.read()
        self.assertNotIn("저장시험고유ABC".encode("utf-8"), db_bytes)
        # 재분류 대상에서 빠짐 (원문이 없어 다시 분류할 수 없음)
        criteria, selection = app_module._select_reclassify_targets({"policy_version_not": "sha256:none"})
        self.assertEqual(selection["summary"]["total"], 0)


if __name__ == "__main__":
    unittest.main()
