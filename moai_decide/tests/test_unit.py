#----------------------------------------------------------------------
# moai_decide 단위 시험 — 모델 서버(8082 · 8085) 없이 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 unittest 만 사용, pytest 가 있으면 pytest 로도 실행됨)
# - 실행 : cd moai_decide && python3 -m unittest tests.test_unit -v
#          (또는 python3 -m pytest tests/test_unit.py)
# - 만든 이유 :
#     예전 시험은 서버를 띄우고 몇 건 보내 보는 E2E 스크립트뿐이라,
#     모델 서버가 꺼져 있으면 아무것도 확인할 수 없었고 고친 버그가 다시 생겨도 몰랐다.
#     이 파일은 모델 호출을 가짜로 바꿔서, 코딩분석보고서의 H1~H5 · M1~M9 · L1 · L3 수정이
#     계속 유지되는지 확인한다.
#----------------------------------------------------------------------

import copy
import functools
import http.server
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from fastapi import HTTPException  # pip install fastapi

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.server.schemas import ClassifyRequest, BatchClassifyRequest
from src.server.security import validate_source_path
from src.classifier.logits import score, label_variants, FirstToken
from src.classifier import llm_classifier as llm_module
from src.classifier.video_classifier import VideoClassifier
from src.classifier.vlm_prompt import has_positive_pii, adjust_label_for_pii
from src.extractor.text_extractor import extract_text
from src.loader import doc_loader
from src.loader.image_loader import create_test_image, load_image
from src.policy.policy_loader import build_policy_reason, build_grade_detail, load_policy
from src.classifier.llm_selfcheck import LlmSelfCheck, SELFCHECK_PROBES   # [bong][2026-12-09] LLM 점검


#------------------------------------------------------------------
# 시험용 가짜 LLM 분류기 (classify_with_rationale 만 흉내냄)
# => raise_on 에 넣은 글자가 문서에 있으면 예외를 던져 '분류 중 예외' 상황을 만든다.
#------------------------------------------------------------------
class FakeLlmClassifier:
    model = "fake-model"

    def __init__(self):
        self.last_text = ""     # 마지막으로 받은 글 (잘림 확인용)
        self.raise_on = ""      # 이 글자가 있으면 예외

    def classify_with_rationale(self, text:str):
        self.last_text = text
        if self.raise_on and self.raise_on in text:
            raise ValueError("가짜 예외")
        result = {
            "grade": "open", "code": "O", "confidence": 0.9,
            "probs": {"critical": 0.05, "secure": 0.05, "open": 0.9},
            "rationale": {"primary_reason": "r", "detail": "d", "policy_item": "O", "keywords": []},
        }
        return result, 0


#######################################################################################################
# 서버 흐름 시험 (문서 분류 · 저장 · 배치 · 보안)
#######################################################################################################
class ServerFlowTest(unittest.TestCase):

    #------------------------------------------------------------------
    # 시험 전 준비 : 임시 폴더 · 임시 DB · 가짜 분류기 · 설정 사본
    #------------------------------------------------------------------
    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_unit_")
        self.real_work_dir = os.path.realpath(self.work_dir)   # macOS 는 /var → /private/var 링크

        # 시험 문서
        self.short_path = os.path.join(self.work_dir, "short.txt")
        self.long_path = os.path.join(self.work_dir, "long.txt")
        self.tiny_path = os.path.join(self.work_dir, "tiny.txt")
        with open(self.short_path, "w", encoding="utf-8") as f:
            f.write("본 공문은 2026년 예산 집행 계획을 알리는 문서입니다.")
        with open(self.long_path, "w", encoding="utf-8") as f:
            f.write("가" * 5000)
        with open(self.tiny_path, "w", encoding="utf-8") as f:
            f.write("짧음")

        # 임시 DB 로 바꿈 (운영 DB 를 건드리지 않도록)
        self.saved_store = result_store_module._g_result_store
        self.db_path = os.path.join(self.work_dir, "unit.db")
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=self.db_path)

        # 설정 사본 (허용 폴더에 임시 폴더 추가)
        self.saved_load_settings = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_load_settings())
        self.settings.setdefault("SECURITY", {})
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.real_work_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["SECURITY"]["BLOCK_PRIVATE_URLS"] = True
        self.settings["DOWNLOAD"] = {"TMP_DIR": os.path.join(self.work_dir, "dl")}
        app_module._load_settings = lambda: self.settings

        # 가짜 LLM 분류기
        self.saved_classifier = app_module._g_classifier
        self.fake = FakeLlmClassifier()
        app_module._g_classifier = self.fake

    #------------------------------------------------------------------
    # 시험 뒤 정리 : 바꾼 전역 값 되돌리기, 임시 폴더 삭제
    #------------------------------------------------------------------
    def tearDown(self):
        app_module._load_settings = self.saved_load_settings
        app_module._g_classifier = self.saved_classifier
        result_store_module._g_result_store = self.saved_store
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _request(self, path:str, source_type:str="document", **options) -> ClassifyRequest:
        return ClassifyRequest(path=path, source_type=source_type, options=options)

    #-------------------------------------------------------------------
    # M4 : 문서 글자 처리
    #-------------------------------------------------------------------
    def test_short_document_is_accepted(self):
        response = app_module.classify(self._request(self.short_path))
        self.assertEqual(response.status.value, "success")

    def test_long_text_is_truncated_and_noted(self):
        response = app_module.classify(self._request(self.long_path))
        self.assertEqual(len(self.fake.last_text), 1500)
        self.assertIn("앞 1500자만", response.result.rationale.detail)

    def test_too_short_text_is_error(self):
        response = app_module.classify(self._request(self.tiny_path))
        self.assertEqual(response.error.code, "EXTRACTION_ERROR")

    #-------------------------------------------------------------------
    # M8 : 경로 · URL 제한, API 키
    #-------------------------------------------------------------------
    def test_path_outside_allowed_dir_is_blocked(self):
        for path in ["/etc/passwd", os.path.join(self.work_dir, "..", "..", "etc", "passwd")]:
            response = app_module.classify(self._request(path))
            self.assertEqual(response.error.code, "PATH_NOT_ALLOWED", path)

    def test_private_urls_are_blocked(self):
        for url in ["http://127.0.0.1:9100/a.pdf", "http://192.168.0.1/a.pdf",
                    "http://169.254.169.254/latest", "http://localhost/a.txt"]:
            ok, _ = validate_source_path(path=url, settings=self.settings)
            self.assertFalse(ok, url)

    def test_api_key(self):
        class FakeUrl:
            def __init__(self, path): self.path = path
        class FakeRequest:
            def __init__(self, path, key):
                self.url = FakeUrl(path)
                self.headers = {"X-API-Key": key} if key else {}

        def status_of(path, key):
            try:
                app_module._verify_api_key(FakeRequest(path, key))
                return 200
            except HTTPException as e:
                return e.status_code

        self.settings["SECURITY"]["API_KEY"] = "secret123"
        self.assertEqual(status_of("/classify", ""), 401)
        self.assertEqual(status_of("/classify", "wrong"), 401)
        self.assertEqual(status_of("/classify", "secret123"), 200)
        self.assertEqual(status_of("/health", ""), 200)
        self.settings["SECURITY"]["API_KEY"] = ""
        self.assertEqual(status_of("/classify", ""), 200)

    #-------------------------------------------------------------------
    # M6 · M7 : 저장 · 예외 · 배치
    #-------------------------------------------------------------------
    def test_exception_becomes_error_response(self):
        self.fake.raise_on = "예산"
        response = app_module.classify(self._request(self.short_path))
        self.assertEqual(response.error.code, "INTERNAL_ERROR")

    def test_batch_saves_batch_id_and_failures(self):
        batch = BatchClassifyRequest(
            requests=[self._request(self.short_path), self._request("/etc/passwd"), self._request(self.tiny_path)],
            parallel=1,
        )
        response = app_module.classify_batch(batch)
        self.assertEqual((response.total, len(response.results)), (3, 3))
        self.assertEqual((response.success, response.failed), (1, 2))

        conn = sqlite3.connect(self.db_path)
        saved_count = conn.execute("SELECT COUNT(*) FROM classify_results WHERE batch_id=?", (response.batch_id,)).fetchone()[0]
        conn.close()
        self.assertEqual(saved_count, 3)

        statistics = result_store_module._g_result_store.get_statistics()
        self.assertEqual(statistics["failed"], 2)

    def test_parallel_batch_and_size_limit(self):
        batch = BatchClassifyRequest(requests=[self._request(self.short_path)] * 4, parallel=3)
        response = app_module.classify_batch(batch)
        self.assertEqual(response.success, 4)

        self.settings["LIMITS"]["MAX_BATCH_SIZE"] = 3
        with self.assertRaises(HTTPException) as caught:
            app_module.classify_batch(batch)
        self.assertEqual(caught.exception.status_code, 400)

    def test_results_total_is_whole_count(self):
        for _ in range(3):
            app_module.classify(self._request(self.short_path))
        page = app_module.get_results(limit=1, offset=0)
        self.assertEqual((page["total"], page["count"]), (3, 1))

    #-------------------------------------------------------------------
    # M1 : 동영상 max_frames 가 VIDEO 섹션까지 반영
    #-------------------------------------------------------------------
    def test_video_max_frames_option(self):
        captured = {}

        def fake_extract(source, settings, skip_stt=0):
            captured["settings"] = settings
            return {"status": "error", "error": "fake", "work_dir": ""}, 3001

        saved_extract = app_module.extract_video
        saved_video = app_module._g_video_classifier
        saved_vlm = app_module._g_vlm_classifier
        app_module.extract_video = fake_extract
        app_module._g_video_classifier = object()   # 추출 단계까지 가도록 자리만 채움
        app_module._g_vlm_classifier = object()   # [bong][2026-12-17] 기본 판정 방식(vlm_direct)은 VLM 분류기를 먼저 확인
        try:
            app_module.classify(self._request(os.path.join(self.work_dir, "x.mp4"), source_type="video", max_frames=3))
        finally:
            app_module.extract_video = saved_extract
            app_module._g_video_classifier = saved_video
            app_module._g_vlm_classifier = saved_vlm
        self.assertEqual(captured["settings"]["VIDEO"]["MAX_FRAMES"], 3)


#######################################################################################################
# 다운로드 시험 (로컬 HTTP 서버 사용) — M9
#######################################################################################################
class DownloadTest(unittest.TestCase):

    def setUp(self):
        self.work_dir = tempfile.mkdtemp(prefix="moai_dl_")
        with open(os.path.join(self.work_dir, "big.bin"), "wb") as f:
            f.write(b"x" * (3 * 1024 * 1024))   # 3MB
        with open(os.path.join(self.work_dir, "a.txt"), "w", encoding="utf-8") as f:
            f.write("내려받기 시험")
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=self.work_dir)
        handler.log_message = lambda *args: None   # 접속 로그 숨김
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.tmp_dir = os.path.join(self.work_dir, "dl")
        os.makedirs(self.tmp_dir)

    def tearDown(self):
        self.server.shutdown()
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def test_size_limit_stops_and_cleans(self):
        _, _, error = doc_loader.download_url(f"{self.base}/big.bin", tmp_dir=self.tmp_dir, max_bytes=1024 * 1024)
        self.assertEqual(error, 1002)
        self.assertEqual(os.listdir(self.tmp_dir), [])

    def test_same_name_gets_different_file(self):
        path1, _, error1 = doc_loader.download_url(f"{self.base}/a.txt", tmp_dir=self.tmp_dir, max_bytes=10 ** 7)
        path2, _, error2 = doc_loader.download_url(f"{self.base}/a.txt", tmp_dir=self.tmp_dir, max_bytes=10 ** 7)
        self.assertEqual((error1, error2), (0, 0))
        self.assertNotEqual(path1, path2)

    def test_image_size_limit(self):
        _, _, error = load_image(f"{self.base}/big.bin", max_bytes=1024 * 1024)
        self.assertEqual(error, 2003)
        _, _, error = load_image(os.path.join(self.work_dir, "big.bin"), max_bytes=1024 * 1024)
        self.assertEqual(error, 1003)


#######################################################################################################
# 판정 계산 시험 (H4 · H5 · M2 · M3 · M5 · L1 · L3)
#######################################################################################################
class JudgmentTest(unittest.TestCase):

    def test_policy_reason_ranges(self):   # H4
        self.assertEqual(build_policy_reason(grade="critical")[0], "1~4")
        self.assertEqual(build_policy_reason(grade="secure")[0], "5~8")
        self.assertEqual(build_policy_reason(grade="open")[0], "O")

    def test_pii_negation(self):   # H5
        keywords = ["주민등록번호", "계좌번호"]
        self.assertTrue(has_positive_pii("주민등록번호 있음, 계좌번호는 없음", keywords))
        self.assertFalse(has_positive_pii("개인정보 없음", keywords))
        self.assertEqual(adjust_label_for_pii("주민등록번호가 보임", "open", keywords), "secure")

    def test_score_sums_variants(self):   # M5
        variants = {}
        for letter in ["A", "B", "C"]:
            variants[letter] = label_variants(letter, cases=False)
        scores = score([("B", -0.105), (" B", -2.4), ("A", -3.0), ("C", -4.0)], variants)
        self.assertAlmostEqual(scores.probs["B"], 0.936, delta=0.01)
        scores = score([("X", -0.1), ("Y", -1.0)], variants)
        self.assertEqual(len(scores.missing), 3)

    def test_pick_strictest(self):   # M3
        classifier = VideoClassifier.__new__(VideoClassifier)
        source, judgment = classifier._pick_strictest({
            "visual": {"grade": "critical"}, "audio": {"grade": "open"}, "integrated": {"grade": "open"},
        })
        self.assertEqual((source, judgment["grade"]), ("visual", "critical"))
        source, _ = classifier._pick_strictest({
            "visual": {"grade": "failed"}, "audio": {"grade": "secure"}, "integrated": {"grade": "secure"},
        })
        self.assertEqual(source, "integrated")

    def test_video_text_limit_passed(self):   # M2
        classifier = VideoClassifier.__new__(VideoClassifier)
        seen = {}

        def fake_classify_text(text, max_chars=6000):
            seen["length"] = len(text[:max_chars])
            return {"best_grade": "open", "best_code": "O", "confidence": 0.8, "probs": {"open": 0.8}}

        classifier._classify_text = fake_classify_text
        classifier.classify_audio(transcript=[{"text": "가" * 5000, "start": 0, "end": 1}],
                                  speech_features={}, max_chars=6000)
        self.assertGreater(seen["length"], 1500)

    def test_extract_text_max_pages(self):   # M1
        blocks = []
        for page in range(5):
            blocks.append({"type": "paragraph", "text": f"{page}쪽 내용", "page": page})
        text, stats = extract_text({"format": "structured", "title": "t", "blocks": blocks}, max_chars=1500, max_pages=2)
        self.assertIn("1쪽", text)
        self.assertNotIn("2쪽", text)
        self.assertEqual(stats["pages"], 2)

    def test_bmp_size(self):   # L1
        work_dir = tempfile.mkdtemp(prefix="moai_bmp_")
        try:
            path = os.path.join(work_dir, "t.bmp")
            create_test_image(path, 100, 100, (255, 0, 0))
            self.assertEqual(os.path.getsize(path), 54 + 300 * 100)
            create_test_image(path, 101, 7, (0, 255, 0))
            self.assertEqual(os.path.getsize(path), 54 + 304 * 7)   # 한 줄 303 바이트 → 4 의 배수 304
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def test_shared_logits_function(self):   # L3 : 세 분류기가 같은 프롬프트 · 계산을 쓰는지
        policy_path = os.path.join(PROJECT_ROOT, "config", "cso_policy.yaml")
        policy, error = load_policy(policy_path)
        self.assertEqual(error, 0)

        captured = {}

        def fake_first_token(base_url, model, messages, logit_bias=None, timeout=300.0, top_logprobs=11):
            captured["messages"] = messages
            captured["top_logprobs"] = top_logprobs
            return FirstToken("B", [("B", -0.1), ("A", -3.0), ("C", -4.0)], 0.01, {})

        saved = llm_module.first_token
        llm_module.first_token = fake_first_token
        try:
            variants = {}
            for letter in ["A", "B", "C"]:
                variants[letter] = label_variants(letter, cases=False)
            result = llm_module.run_cso_logits(
                policy=policy, text="가" * 3000, base_url="http://x", model="m",
                variants=variants, top_logprobs=7, max_chars=100,
            )
        finally:
            llm_module.first_token = saved

        self.assertEqual((result["grade"], result["code"]), ("secure", "S"))
        self.assertEqual(captured["messages"][0]["content"], llm_module.SYSTEM_PROMPT)   # LoRA 학습 프롬프트
        self.assertEqual(captured["top_logprobs"], 7)
        self.assertIn("가" * 100 + "\n", captured["messages"][1]["content"])
        self.assertNotIn("가" * 101, captured["messages"][1]["content"])

    def test_server_down_is_request_error(self):   # L3 : 공통 함수로 바꾼 뒤에도 서버 꺼짐 = 5001
        policy, _ = load_policy(os.path.join(PROJECT_ROOT, "config", "cso_policy.yaml"))
        classifier = llm_module.LlmClassifier.__new__(llm_module.LlmClassifier)
        classifier.policy = policy
        classifier.base_url = "http://127.0.0.1:9"   # 아무도 듣지 않는 포트
        classifier.model = "m"
        classifier.variants = {"A": ["A"], "B": ["B"], "C": ["C"]}
        classifier.bias = {}
        classifier.top_logprobs = 11
        _, error = classifier.classify("시험 문장")
        self.assertEqual(error, 5001)

    def test_grade_detail(self):   # L3
        detail = build_grade_detail(grade="secure", probs={"critical": 0.005, "secure": 0.9, "open": 0.095})
        self.assertIn("감사·입찰계약", detail)
        self.assertIn("secure: 90.0%", detail)
        self.assertNotIn("critical", detail)   # 1% 미만은 표시 안 함


#######################################################################################################
# LLM 분류 서버 점검 시험 — 어댑터가 안 붙은 서버를 잡아내는지
# [bong][2026-12-09] 새로 추가
#######################################################################################################
class ProbeClassifier:
    """점검 문장마다 정해 둔 (등급, 확률) 을 돌려주는 가짜 분류기."""

    def __init__(self, answers:dict, error:int=0):
        self.answers = answers   # 기대 등급 → (판정 등급, 기대 등급 확률)
        self.error = error
        self.calls = 0

    def classify(self, text:str):
        self.calls += 1
        if self.error:
            return {}, self.error
        for probe in SELFCHECK_PROBES:
            if probe["text"] == text:
                grade, prob = self.answers[probe["expect"]]
                return {"grade": grade, "probs": {probe["expect"]: prob}}, 0
        return {}, 5002


class LlmSelfCheckTest(unittest.TestCase):

    def _settings(self, block:bool=True, recheck:float=60):
        return {"LLM_SELFCHECK": {"ENABLED": True, "MIN_CONFIDENCE": 0.98, "BLOCK_ON_FAIL": block, "RECHECK_SEC": recheck}}

    def test_lora_like_passes(self):
        checker = LlmSelfCheck(settings=self._settings())
        good = ProbeClassifier({"critical": ("critical", 0.9999), "secure": ("secure", 0.9998), "open": ("open", 0.9998)})
        status, _ = checker.run(classifier=good)
        self.assertEqual(status, "ok")
        self.assertEqual(checker.ensure_checked(classifier=good)[0], True)

    def test_base_model_like_fails_and_blocks(self):
        # 2026-12-09 에 잰 원본 4B 결과 : C 0.951, O 문장은 secure 로 오답
        checker = LlmSelfCheck(settings=self._settings())
        base = ProbeClassifier({"critical": ("critical", 0.951), "secure": ("secure", 0.997), "open": ("secure", 0.020)})
        allowed, message = checker.ensure_checked(classifier=base)
        self.assertEqual(checker.status, "failed")
        self.assertFalse(allowed)
        self.assertIn("mlx_vlm", message)

    def test_fail_without_block_allows(self):
        checker = LlmSelfCheck(settings=self._settings(block=False))
        base = ProbeClassifier({"critical": ("critical", 0.951), "secure": ("secure", 0.997), "open": ("secure", 0.020)})
        self.assertTrue(checker.ensure_checked(classifier=base)[0])

    def test_server_down_is_unchecked_then_rechecked(self):
        checker = LlmSelfCheck(settings=self._settings(recheck=0))
        down = ProbeClassifier({}, error=5001)
        allowed, _ = checker.ensure_checked(classifier=down)
        self.assertEqual(checker.status, "unchecked")
        self.assertTrue(allowed)   # 꺼져 있으면 막지 않음 (실제 분류 요청이 5001 로 실패함)
        good = ProbeClassifier({"critical": ("critical", 1.0), "secure": ("secure", 1.0), "open": ("open", 1.0)})
        checker.ensure_checked(classifier=good)   # RECHECK_SEC=0 → 바로 다시 점검
        self.assertEqual(checker.status, "ok")

    def test_recheck_waits_for_interval(self):
        checker = LlmSelfCheck(settings=self._settings(recheck=3600))
        base = ProbeClassifier({"critical": ("critical", 0.951), "secure": ("secure", 0.997), "open": ("secure", 0.020)})
        checker.ensure_checked(classifier=base)
        calls_after_first = base.calls
        checker.ensure_checked(classifier=base)   # 1시간 안이면 다시 점검하지 않음
        self.assertEqual(base.calls, calls_after_first)

    def test_document_blocked_when_check_failed(self):
        work_dir = tempfile.mkdtemp(prefix="moai_check_")
        doc_path = os.path.join(work_dir, "a.txt")
        with open(doc_path, "w", encoding="utf-8") as f:
            f.write("본 공문은 2026년 예산 집행 계획을 알리는 문서입니다.")

        saved = (app_module._load_settings, app_module._g_classifier, app_module._g_llm_selfcheck, result_store_module._g_result_store)
        settings = copy.deepcopy(saved[0]())
        settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [os.path.realpath(work_dir)]
        app_module._load_settings = lambda: settings
        app_module._g_classifier = FakeLlmClassifier()
        result_store_module._g_result_store = result_store_module.ResultStore(db_path=os.path.join(work_dir, "c.db"))
        checker = LlmSelfCheck(settings=self._settings())
        checker.run(classifier=ProbeClassifier({"critical": ("secure", 0.1), "secure": ("secure", 1.0), "open": ("secure", 0.0)}))
        app_module._g_llm_selfcheck = checker
        try:
            response = app_module.classify(ClassifyRequest(path=doc_path, source_type="document"))
        finally:
            (app_module._load_settings, app_module._g_classifier, app_module._g_llm_selfcheck, result_store_module._g_result_store) = saved
            shutil.rmtree(work_dir, ignore_errors=True)
        self.assertEqual(response.error.code, "MODEL_ERROR")
        self.assertIn("점검 실패", response.error.message)


if __name__ == "__main__":
    unittest.main()
