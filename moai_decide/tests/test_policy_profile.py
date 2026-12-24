#----------------------------------------------------------------------
# MD-028 정책 프로파일(영업비밀 등급) 시험 — 모델 서버 없이 돈다 (첫 토큰 확률만 가짜)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_policy_profile
#----------------------------------------------------------------------

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import types
import unittest

import yaml   # pip install PyYAML
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.classifier.llm_classifier as llm_module                        # noqa: E402
import src.classifier.text_chunk_judge as chunk_module                    # noqa: E402
import src.server.app as app_module                                      # noqa: E402
import src.server.result_store as store_module                           # noqa: E402
from src.policy.policy_loader import load_policy, select_policy_path      # noqa: E402
from src.server.schemas import ClassifyRequest                           # noqa: E402
from tests.policy_profile_snapshot import (BASE_POLICY_PATH, ROOT_DIR, SNAPSHOT_PATH, TEXTS, build_snapshot,   # noqa: E402
                                           classify_both, fake_server, make_classifier)
from tools.policy_profile_eval import read_samples, summarize            # noqa: E402

PROFILE_PATH = os.path.join(ROOT_DIR, "config", "policies", "trade_secret.yaml")
SAMPLE_DIR = os.path.join(ROOT_DIR, "tests", "samples", "trade_secret")
PUBLIC_WORDS = ["제9조", "정보공개", "공공기관", "비공개 사유", "호 범위", "N2SF"]   # 영업비밀 응답에 나오면 안 되는 말


def quiet_load(path:str):
    with contextlib.redirect_stdout(io.StringIO()):
        return load_policy(path)


#######################################################################################################
# 기본(공공) 정책은 그대로 (SC-001)
#######################################################################################################
class BasePolicyUnchangedTest(unittest.TestCase):

    def test_prompt_and_responses_match_snapshot(self):
        with open(SNAPSHOT_PATH, encoding="utf-8") as json_file:
            expected = json.load(json_file)
        actual = json.loads(json.dumps(build_snapshot(), ensure_ascii=False))
        self.assertEqual(expected, actual)

    def test_default_setting_is_public(self):
        with open(os.path.join(ROOT_DIR, "config", "settings.yaml"), encoding="utf-8") as settings_file:
            settings = yaml.safe_load(settings_file)
        self.assertEqual((settings["POLICY"]["PATH"], ""), select_policy_path(settings["POLICY"]))


#######################################################################################################
# 정책 파일 읽기 · 고르기 (FR-001 · 002 · 007)
#######################################################################################################
class ProfileFileTest(unittest.TestCase):

    def test_unknown_name_is_error(self):
        with self.assertRaises(ValueError):
            select_policy_path({"PATH": "a.yaml", "PROFILE": "없는이름", "PROFILES": {"trade_secret": "b.yaml"}})

    def test_missing_or_wrong_fields_are_errors(self):
        with open(PROFILE_PATH, encoding="utf-8") as yaml_file:
            original = yaml.safe_load(yaml_file)

        def drop(*keys):
            broken = copy.deepcopy(original)
            target = broken
            for key in keys[:-1]:
                target = target[key]
            del target[keys[-1]]
            return broken

        cases = {"/".join(keys): drop(*keys) for keys in
                 [("NAME",), ("NOTICE",), ("FEATURES",), ("KEYWORDS",), ("DISPLAY", "S"), ("REASONS", "critical"),
                  ("LABELS", "open", "OPTION_TEXT")]}
        cases["빈 PROFILE"] = {**original, "PROFILE": ""}
        cases["모르는 입력"] = {**original, "FEATURES": ["document", "image"]}
        cases["코드 바뀜"] = copy.deepcopy(original)
        cases["코드 바뀜"]["LABELS"]["critical"]["CODE"] = "S"
        with tempfile.TemporaryDirectory() as work_dir:
            for name, broken in cases.items():
                path = os.path.join(work_dir, "broken.yaml")
                with open(path, "w", encoding="utf-8") as yaml_file:
                    yaml.safe_dump(broken, yaml_file, allow_unicode=True)
                with self.subTest(name):
                    self.assertEqual((None, 4004), quiet_load(path))

    def test_good_file(self):
        policy, error = quiet_load(PROFILE_PATH)
        self.assertEqual(0, error)
        self.assertEqual("대외비", policy.display_of("S")["label"])
        self.assertIn("법률 자문이 아니", policy.display_of("S")["notice"])
        self.assertEqual("", policy.reason_of("critical")[0])


#######################################################################################################
# 영업비밀 정책으로 판정 (US1, SC-002)
#######################################################################################################
class TradeSecretJudgeTest(unittest.TestCase):

    def setUp(self):
        self.policy, _error = quiet_load(PROFILE_PATH)

    def test_document_and_text(self):
        labels = {"critical": ("C", "극비"), "secure": ("S", "대외비"), "open": ("O", "일반")}
        with fake_server(self.policy) as (work_dir, settings):
            settings["POLICY"]["PROFILE"] = "trade_secret"
            for grade, text in TEXTS.items():
                responses = classify_both(work_dir, text)
                for kind, response in responses.items():
                    with self.subTest(f"{grade}/{kind}"):
                        result = response["result"]
                        self.assertEqual(labels[grade], (result["code"], result["display"]["label"]))
                        self.assertEqual("trade_secret", result["display"]["profile"])
                        dumped = json.dumps(response, ensure_ascii=False)
                        for word in PUBLIC_WORDS:
                            self.assertNotIn(word, dumped)
            stored = store_module._g_result_store.list_results(limit=10)
        self.assertIn("영업비밀 등급", json.dumps(stored, ensure_ascii=False))   # 저장된 결과에도 정책 이름

    def test_prompt_uses_profile_text_only(self):
        prompt = llm_module.build_cso_messages(policy=self.policy, text="글")[1]["content"]
        self.assertIn("영업비밀 관리 기준", prompt)
        for word in PUBLIC_WORDS:
            self.assertNotIn(word, prompt)

    def test_keywords_and_spans_come_from_profile(self):
        with fake_server(self.policy) as (work_dir, settings):
            settings["POLICY"]["PROFILE"] = "trade_secret"
            response = classify_both(work_dir, TEXTS["secure"])["text"]
        found = [span["keyword"] for span in response["result"]["spans"]]
        self.assertIn("원가", found)
        self.assertNotIn("입찰", found)   # 공공용 목록에만 있는 낱말

    def test_long_document_chunks_use_profile_text(self):
        with fake_server(self.policy) as (_work_dir, _settings):
            chunk_settings = {**chunk_module.load_doc_chunk_settings(settings={}), "ENABLED": True}
            long_text = "B 거래처 견적과 원가 이야기입니다. " * 200
            judged, error = chunk_module.judge_document(
                extraction_stats={"full_text": long_text, "spans": []}, llm_classifier=make_classifier(self.policy),
                chunk_settings=chunk_settings, max_doc_chars=1500, max_pages=0)
        self.assertEqual(0, error)
        self.assertIn("대외비 등급", judged["rationale"]["primary_reason"])
        self.assertNotIn("제9조", json.dumps(judged["rationale"], ensure_ascii=False))


#######################################################################################################
# 공공 전용 기능 · 못 받는 입력 막기 (US2, FR-008)
#######################################################################################################
class PublicOnlyBlockedTest(unittest.TestCase):

    def setUp(self):
        self.policy, _error = quiet_load(PROFILE_PATH)

    def _codes(self, profile:str) -> dict:
        names = {"image": "a.png", "video": "a.mp4", "audio": "a.mp3", "cad": "a.dxf"}
        codes:dict = {}
        with fake_server(self.policy) as (work_dir, settings):
            settings["POLICY"]["PROFILE"] = profile
            for source_type, name in names.items():
                path = os.path.join(work_dir, name)
                with open(path, "wb") as empty_file:
                    empty_file.write(b"x")
                for sent_as in {source_type, "document"} if source_type in ("audio", "cad") else {source_type}:
                    response = app_module.classify(ClassifyRequest(source_type=sent_as, path=path))
                    codes[f"{source_type}/{sent_as}"] = response.error.code if response.error else ""
            # 압축 (안의 그림 · 도면을 놓칠 수 있어 받지 않음)
            import zipfile
            zip_path = os.path.join(work_dir, "a.zip")
            with zipfile.ZipFile(zip_path, "w") as zip_file:
                zip_file.writestr("a.txt", TEXTS["open"])
            response = app_module.classify(ClassifyRequest(source_type="document", path=zip_path))
            codes["container"] = response.error.code if response.error else ""
        return codes

    def test_other_inputs_are_refused(self):
        self.assertEqual({"PROFILE_UNSUPPORTED"}, set(self._codes("trade_secret").values()))

    def test_public_policy_does_not_refuse(self):
        self.assertNotIn("PROFILE_UNSUPPORTED", self._codes("").values())

    def test_public_only_paths(self):
        paths = ["/reports/n2sf", "/audit/batch", "/audit/x/report", "/detectors", "/taxonomies", "/policy/agency-criteria",
                 "/policy/retention", "/policy/business-grades", "/models/card"]
        all_routes = [route.path for route in app_module.app.routes]
        for prefix in app_module.PUBLIC_ONLY_PATHS:   # 막는 주소가 실제로 있는 주소인지
            self.assertTrue([path for path in all_routes if path == prefix or path.startswith(prefix + "/")], prefix)
        with fake_server(self.policy) as (_work_dir, settings):
            for profile, is_blocked in [("trade_secret", True), ("", False)]:
                settings["POLICY"]["PROFILE"] = profile
                for path in paths:
                    request = types.SimpleNamespace(url=types.SimpleNamespace(path=path))
                    with self.subTest(f"{profile}:{path}"):
                        if is_blocked:
                            with self.assertRaises(HTTPException) as raised:
                                app_module._block_public_only_paths(request)
                            self.assertEqual(409, raised.exception.status_code)
                        else:
                            app_module._block_public_only_paths(request)
                for path in ["/classify", "/classify/text", "/health", "/policy/version", "/review", "/grades/lookup"]:
                    app_module._block_public_only_paths(types.SimpleNamespace(url=types.SimpleNamespace(path=path)))


#######################################################################################################
# 서버 시작 (설정 파일을 바꿔 실제 startup_event 를 돌림, FR-007 · 009)
#######################################################################################################
class StartupTest(unittest.TestCase):

    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="md028_start_")
        self.addCleanup(self.work.cleanup)
        names = ["SETTINGS_PATH", "_g_settings", "_g_policy", "_g_classifier", "_g_vlm_classifier", "_g_video_classifier",
                 "_g_llm_selfcheck", "_g_item_estimator", "_g_policy_registry"]
        saved = {name: getattr(app_module, name) for name in names}
        saved_store, saved_db = store_module._g_result_store, store_module.DEFAULT_DB_PATH

        def restore():
            for name, value in saved.items():
                setattr(app_module, name, value)
            store_module._g_result_store, store_module.DEFAULT_DB_PATH = saved_store, saved_db
        self.addCleanup(restore)
        store_module.DEFAULT_DB_PATH = os.path.join(self.work.name, "moai_decide_results.db")
        with open(os.path.join(ROOT_DIR, "config", "settings.yaml"), encoding="utf-8") as settings_file:
            self.base_settings = yaml.safe_load(settings_file)

    # 설정을 바꿔 시작 준비 (모델 서버 주소는 없는 곳 → 분류기는 준비 실패로 넘어가고 정책 · 기능 스위치만 봄)
    def _start(self, profile:str, profiles:dict=None) -> str:
        settings = copy.deepcopy(self.base_settings)
        settings["POLICY"]["PATH"] = BASE_POLICY_PATH
        settings["POLICY"]["PROFILE"] = profile
        settings["POLICY"]["PROFILES"] = profiles or {"trade_secret": PROFILE_PATH}
        settings["MODELS"]["LLM_BASE_URL"] = settings["MODELS"]["VLM_BASE_URL"] = "http://127.0.0.1:9"
        path = os.path.join(self.work.name, "settings.yaml")
        with open(path, "w", encoding="utf-8") as settings_file:
            yaml.safe_dump(settings, settings_file, allow_unicode=True)
        app_module.SETTINGS_PATH = path
        app_module._g_settings = {}
        app_module._g_policy_registry = app_module.PolicyRegistry()
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            app_module.startup_event()
        return log.getvalue()

    def test_profile_starts_with_public_features_off(self):
        self._start("trade_secret")
        self.assertEqual("trade_secret", app_module._g_policy.profile)
        self.assertIsNone(app_module._g_item_estimator)   # 호수 추정 안 함
        for section in app_module.PUBLIC_ONLY_SECTIONS:
            self.assertFalse(app_module._load_settings()[section]["ENABLED"], section)
        self.assertTrue(store_module._g_result_store.db_path.endswith("_trade_secret.db"))   # 결과 DB 따로

    def test_policy_version_changes_only_with_profile(self):
        self._start("")
        first = app_module._g_policy_registry.version
        self._start("")
        self.assertEqual(first, app_module._g_policy_registry.version)
        self._start("trade_secret")
        self.assertNotEqual(first, app_module._g_policy_registry.version)

    def test_wrong_name_or_broken_file_stops_startup(self):
        with self.assertRaises(ValueError):
            self._start("없는이름")
        with self.assertRaises(ValueError):   # 파일이 없음
            self._start("trade_secret", profiles={"trade_secret": os.path.join(self.work.name, "none.yaml")})
        with self.assertRaises(ValueError):   # 공공 기준 파일을 프로파일로 잘못 적음
            self._start("trade_secret", profiles={"trade_secret": BASE_POLICY_PATH})

    def test_selfcheck_uses_public_policy(self):
        self._start("trade_secret")
        app_module._g_classifier = make_classifier(app_module._g_policy)
        with contextlib.redirect_stdout(io.StringIO()):
            checker = app_module._selfcheck_classifier()
        self.assertEqual("", checker.policy.profile)
        self.assertEqual("trade_secret", app_module._g_classifier.policy.profile)   # 판정기는 그대로


#######################################################################################################
# 측정 도구 · 샘플 (US3, SC-003 · 004)
#######################################################################################################
class EvalToolTest(unittest.TestCase):

    def test_summary_counts(self):
        rows = [("C", "C"), ("C", "O"), ("S", "S"), ("S", "O"), ("O", "C"), ("O", "O"), ("O", "O"), ("O", ""), ("S", "S"), ("C", "C")]
        results = [{"label": label, "code": code, "hard": index < 2, "elapsed_ms": (index + 1) * 10.0}
                   for index, (label, code) in enumerate(rows)]
        summary = summarize(results)
        self.assertEqual((6, 0.6, 1, 1, 1), (summary["correct"], summary["accuracy"], summary["critical_as_open"],
                                          summary["open_as_critical"], summary["secure_as_open"]))
        self.assertEqual({"correct": 2, "total": 4}, summary["by_grade"]["O"])
        self.assertEqual({"correct": 1, "total": 2}, summary["hard"])
        self.assertEqual((55.0, 90.0), (summary["ms_median"], summary["ms_p90"]))
        self.assertFalse(summary["passed"])
        good = [{"label": code, "code": code, "hard": False, "elapsed_ms": 1.0} for code in "CSO"]
        self.assertTrue(summarize(good)["passed"])

    def test_samples_do_not_overlap(self):
        tune = read_samples(os.path.join(SAMPLE_DIR, "tune.jsonl"))
        held_out = read_samples(os.path.join(SAMPLE_DIR, "eval.jsonl"))
        self.assertEqual((15, 90), (len(tune), len(held_out)))
        texts = [row["text"] for row in tune + held_out]
        self.assertEqual(len(texts), len(set(texts)))
        for code in "CSO":
            self.assertEqual(30, sum(row["label"] == code for row in held_out))


if __name__ == "__main__":
    unittest.main()
