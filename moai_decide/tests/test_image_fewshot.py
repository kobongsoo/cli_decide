#----------------------------------------------------------------------
# MD-022 고객 이미지 유형 few-shot 예시 시험 (1단계 — 사진 판정 힌트)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_image_fewshot -v
# - GPU · 실모델 · VLM 서버 없이 돈다 :
#     임베딩 = 시험 전용 thumb8(8x8 흑백 썸네일 벡터, 결정적) 또는 손으로 만든 2차원 벡터
#     VLM    = 요청 본문을 기록하고 정해 둔 logprobs 를 돌려주는 가짜
#     실모델 경로는 '가중치 폴더 검사 → 자동 끔' 까지만 시험 (torch · 가중치 없이)
# - 시험 이미지 : tests/samples/image_examples (합성 — 양성 5 · 음성 3), tests/samples/image_fewshot_queries (비슷한 1 · 무관 2)
#   => 다시 만들기 : .venv/bin/python tests/make_fewshot_samples.py
#----------------------------------------------------------------------

import base64
import contextlib
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.classifier import image_fewshot as fewshot_module                                      # noqa: E402
from src.classifier.image_fewshot import (merge_fewshot_settings, load_examples, build_index,  # noqa: E402
                                          prepare_fewshot, hint_line, threshold_for, verify_model_dir,
                                          make_embedder, ThumbnailEmbedder, FewshotIndex, ExampleType,
                                          open_image_path, folder_fingerprint, rationale_fields,
                                          WARN_NO_META, WARN_BAD_META, WARN_NO_POSITIVE, WARN_UNSUPPORTED_FORMAT,
                                          WARN_UNREADABLE_FILE, WARN_TOO_FEW_POSITIVE, WARN_NO_NEGATIVE,
                                          WARN_CONFUSED, WARN_DUPLICATE, WARN_THRESHOLD_UNSET, SOURCE_FEWSHOT)
from src.classifier.vlm_classifier import VlmClassifier                                         # noqa: E402
from src.policy.policy_loader import load_policy                                                # noqa: E402
from src.policy.policy_version import PolicyRegistry                                            # noqa: E402
from src.server.triage import decide_review_status, REASON_FEWSHOT_RAISE                        # noqa: E402
from src.server.schemas import (ClassifyRequest, ClassifyResponse, ClassifyResult, Rationale,    # noqa: E402
                                Status)
import src.server.app as app_module                                                             # noqa: E402

sys.path.insert(0, os.path.join(ROOT_DIR, "tools"))
import fewshot_check                                                                            # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
SAMPLES_DIR = os.path.join(ROOT_DIR, "tests", "samples", "image_examples")
QUERIES_DIR = os.path.join(ROOT_DIR, "tests", "samples", "image_fewshot_queries")
TYPE_KEY = "시험유형"
SIMILAR_PATH = os.path.join(QUERIES_DIR, "similar.png")
UNRELATED_PATHS = [os.path.join(QUERIES_DIR, "unrelated_1.png"), os.path.join(QUERIES_DIR, "unrelated_2.png")]
POLICY_PATH = os.path.join(ROOT_DIR, "config", "cso_policy.yaml")
SAMPLE_COUNT = 8                       # 양성 5 + 음성 3
THUMB_SETTINGS = {"ENABLED": True, "MODEL": "thumb8", "SIM_THRESHOLD": 0.5, "NEG_MARGIN": 0.2,
                  "TOP_K": 3, "MIN_POSITIVE": 5}


#------------------------------------------------------------------
# 시험 예시 폴더를 임시 폴더로 복사 (사진 추가 · 삭제 시험이 저장소 파일을 건드리지 않게)
#------------------------------------------------------------------
def copy_samples(target_root:str) -> str:
    folder = os.path.join(target_root, "image_examples")
    shutil.copytree(SAMPLES_DIR, folder)
    return folder


#------------------------------------------------------------------
# 2차원 단위 벡터 (각도 → 질의 [1,0] 과의 코사인 = 원하는 값)
#------------------------------------------------------------------
def unit_vector_with_cosine(target_cosine:float) -> list:
    return [target_cosine, math.sqrt(max(0.0, 1.0 - target_cosine * target_cosine))]


#------------------------------------------------------------------
# 손으로 만든 벡터로 색인을 만든다 (임베더는 이름만 있는 가짜)
#------------------------------------------------------------------
class NamedFakeEmbedder:
    kind = "fake"
    name = "fake:vectors"
    display_name = "fake-vectors"
    device = "cpu"

    def embed_image(self, image):
        raise AssertionError("이 시험은 embed_image 를 부르지 않는다")


def manual_index(type_specs:dict, settings:dict) -> FewshotIndex:
    # type_specs = {유형 키: {"positive": [코사인…], "negative": [코사인…], "grade": "S"}}
    index = FewshotIndex(embedder=NamedFakeEmbedder(), settings=merge_fewshot_settings(settings), folder="/tmp/x", fingerprint="sha256:x")
    for type_key, spec in type_specs.items():
        example_type = ExampleType(key=type_key, folder=f"/tmp/x/{type_key}")
        example_type.default_grade = spec.get("grade", "")
        index.types[type_key] = example_type
        positive_vectors:list = []
        for value in spec.get("positive", []):
            positive_vectors.append(unit_vector_with_cosine(value))
        negative_vectors:list = []
        for value in spec.get("negative", []):
            negative_vectors.append(unit_vector_with_cosine(value))
        index.positive_vectors[type_key] = positive_vectors
        index.negative_vectors[type_key] = negative_vectors
    return index


#######################################################################################################
# T005 : 폴더 읽기 · 캐시 증분 · 폴더 지문
#######################################################################################################
class ExampleFolderTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="md022_")
        self.folder = copy_samples(self.temp_dir)
        self.cache_path = os.path.join(self.temp_dir, "cache.json")
        self.settings = merge_fewshot_settings(THUMB_SETTINGS)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_load_sample_folder(self):
        types, warnings = load_examples(folder=self.folder, min_positive=5)
        self.assertEqual(list(types), [TYPE_KEY])
        example_type = types[TYPE_KEY]
        self.assertEqual((example_type.name, example_type.default_grade), ("시험유형", "S"))
        self.assertEqual((len(example_type.positive_paths), len(example_type.negative_paths)), (5, 3))
        self.assertEqual(warnings, [])
        # README 같은 파일 · 숨김 폴더는 유형이 아님
        with open(os.path.join(self.folder, "README.md"), "w", encoding="utf-8") as readme_file:
            readme_file.write("설명")
        os.makedirs(os.path.join(self.folder, ".hidden", "positive"))
        types, _warnings = load_examples(folder=self.folder, min_positive=5)
        self.assertEqual(list(types), [TYPE_KEY])

    def test_too_few_positive_warning(self):
        _types, warnings = load_examples(folder=self.folder, min_positive=20)
        self.assertIn(WARN_TOO_FEW_POSITIVE, [warning["code"] for warning in warnings])

    def test_missing_meta_uses_folder_name(self):
        os.remove(os.path.join(self.folder, TYPE_KEY, "meta.yaml"))
        types, warnings = load_examples(folder=self.folder, min_positive=5)
        self.assertEqual(types[TYPE_KEY].name, TYPE_KEY)
        self.assertEqual(types[TYPE_KEY].default_grade, "")
        self.assertIn(WARN_NO_META, [warning["code"] for warning in warnings])

    def test_bad_grade_in_meta(self):
        with open(os.path.join(self.folder, TYPE_KEY, "meta.yaml"), "w", encoding="utf-8") as meta_file:
            meta_file.write("NAME: 시험유형\nDEFAULT_GRADE: X\nDESCRIPTION: \"줄1\n\n  줄2\"\n")
        types, warnings = load_examples(folder=self.folder, min_positive=5)
        self.assertEqual(types[TYPE_KEY].default_grade, "")
        self.assertIn(WARN_BAD_META, [warning["code"] for warning in warnings])

    def test_unsupported_and_unreadable_files_are_skipped(self):
        positive_dir = os.path.join(self.folder, TYPE_KEY, "positive")
        with open(os.path.join(positive_dir, "phone.heic"), "wb") as heic_file:
            heic_file.write(b"heic")
        with open(os.path.join(positive_dir, "broken.png"), "wb") as broken_file:
            broken_file.write(b"not an image")
        index = build_index(folder=self.folder, embedder=ThumbnailEmbedder(), settings=self.settings, cache_path=self.cache_path)
        warning_codes:list = []
        for warning in index.warnings:
            warning_codes.append(warning["code"])
        self.assertIn(WARN_UNSUPPORTED_FORMAT, warning_codes)
        self.assertIn(WARN_UNREADABLE_FILE, warning_codes)
        self.assertEqual(len(index.positive_vectors[TYPE_KEY]), 5)    # 깨진 파일 빼고 5장
        self.assertEqual(index.stats["skipped"], 1)

    def test_type_without_positive_is_not_used(self):
        empty_type_dir = os.path.join(self.folder, "빈유형", "negative")
        os.makedirs(empty_type_dir)
        shutil.copy(os.path.join(self.folder, TYPE_KEY, "negative", "neg_1.png"), empty_type_dir)
        types, warnings = load_examples(folder=self.folder, min_positive=5)
        self.assertNotIn("빈유형", types)
        self.assertIn(WARN_NO_POSITIVE, [warning["code"] for warning in warnings])

    def test_cache_incremental_and_model_key(self):
        # 1) 처음 : 전부 계산
        first_index = build_index(folder=self.folder, embedder=ThumbnailEmbedder(), settings=self.settings, cache_path=self.cache_path)
        self.assertEqual(first_index.stats, {"computed": SAMPLE_COUNT, "reused": 0, "skipped": 0})
        with open(self.cache_path, "r", encoding="utf-8") as cache_file:
            cache_text = cache_file.read()
        cache = json.loads(cache_text)
        self.assertEqual(cache["model"], "thumb8:thumb8")
        self.assertEqual(cache["folder_fingerprint"], first_index.fingerprint)
        self.assertEqual(len(cache["vectors"]), SAMPLE_COUNT)
        self.assertNotIn("pos_1", cache_text)          # 파일 이름 · 원본은 저장하지 않음 (벡터만)

        # 2) 그대로 다시 : 전부 재사용
        second_index = build_index(folder=self.folder, embedder=ThumbnailEmbedder(), settings=self.settings, cache_path=self.cache_path)
        self.assertEqual(second_index.stats, {"computed": 0, "reused": SAMPLE_COUNT, "skipped": 0})
        self.assertEqual(second_index.positive_vectors[TYPE_KEY][0][:5],
                         [round(value, 6) for value in first_index.positive_vectors[TYPE_KEY][0][:5]])

        # 3) 사진 한 장 추가 : 그 한 장만 계산, 폴더 지문 바뀜
        shutil.copy(SIMILAR_PATH, os.path.join(self.folder, TYPE_KEY, "positive", "pos_6.png"))
        third_index = build_index(folder=self.folder, embedder=ThumbnailEmbedder(), settings=self.settings, cache_path=self.cache_path)
        self.assertEqual(third_index.stats, {"computed": 1, "reused": SAMPLE_COUNT, "skipped": 0})
        self.assertNotEqual(third_index.fingerprint, first_index.fingerprint)

        # 4) 모델이 바뀌면 캐시 전부 버리고 다시 계산
        other_model_index = build_index(folder=self.folder, embedder=ThumbnailEmbedder(size=4), settings=self.settings,
                                        cache_path=self.cache_path)
        self.assertEqual(other_model_index.stats["computed"], SAMPLE_COUNT + 1)
        self.assertEqual(other_model_index.stats["reused"], 0)

    def test_folder_fingerprint_changes_on_meta_edit(self):
        before = folder_fingerprint(self.folder)
        with open(os.path.join(self.folder, TYPE_KEY, "meta.yaml"), "a", encoding="utf-8") as meta_file:
            meta_file.write("# 주석 한 줄\n")
        self.assertNotEqual(folder_fingerprint(self.folder), before)


#######################################################################################################
# T008 : 판정 규칙 (top-k 평균 · 문턱 · 음성 차이 · 높은 쪽 하나) · 힌트 문장 · 기능 끔 · 모델 자동 끔
#######################################################################################################
class MatchRuleTest(unittest.TestCase):

    def test_top_k_mean_and_threshold(self):
        index = manual_index({"A": {"positive": [1.0, 0.8, 0.0, 0.0], "grade": "S"}}, {"TOP_K": 2, "SIM_THRESHOLD": 0.85})
        match = index.match([1.0, 0.0])
        self.assertAlmostEqual(match["sim"], 0.9, places=4)             # 상위 2개 (1.0, 0.8) 평균
        self.assertIsNone(match["neg_sim"])
        self.assertTrue(match["applied"])                                # 음성이 없으면 차이 기준은 통과로 봄
        index.sim_threshold = 0.95
        self.assertFalse(index.match([1.0, 0.0])["applied"])

    def test_negative_margin(self):
        index = manual_index({"A": {"positive": [0.9], "negative": [0.85, 0.1]}}, {"TOP_K": 3, "SIM_THRESHOLD": 0.5, "NEG_MARGIN": 0.1})
        match = index.match([1.0, 0.0])
        self.assertAlmostEqual(match["neg_sim"], 0.85, places=4)        # 음성은 최댓값
        self.assertFalse(match["applied"])                               # 0.9 − 0.85 = 0.05 < 0.1
        index.neg_margin = 0.03
        self.assertTrue(index.match([1.0, 0.0])["applied"])

    def test_two_types_pick_higher(self):
        index = manual_index({"A": {"positive": [0.9]}, "B": {"positive": [0.95]}}, {"TOP_K": 1, "SIM_THRESHOLD": 0.5})
        match = index.match([1.0, 0.0])
        self.assertEqual((match["key"], match["applied"]), ("B", True))
        # B 는 음성에 걸려 탈락 → 통과한 A 하나만 적용
        index.negative_vectors["B"] = [unit_vector_with_cosine(0.94)]
        index.neg_margin = 0.1
        match = index.match([1.0, 0.0])
        self.assertEqual((match["key"], match["applied"]), ("A", True))

    def test_none_pass_reports_best_as_not_applied(self):
        index = manual_index({"A": {"positive": [0.3]}, "B": {"positive": [0.4]}}, {"TOP_K": 1, "SIM_THRESHOLD": 0.5})
        match = index.match([1.0, 0.0])
        self.assertEqual((match["key"], match["applied"], match["raised"]), ("B", False, False))
        self.assertEqual(manual_index({}, {}).match([1.0, 0.0]), {})     # 유형이 없으면 빈 근거

    def test_threshold_per_model(self):
        self.assertEqual(threshold_for(0.6, "dinov2"), 0.6)
        self.assertEqual(threshold_for({"dinov2": 0.6, "siglip2": 0.7}, "siglip2"), 0.7)
        self.assertEqual(threshold_for({"dinov2": 0.6}, "siglip2"), 0.0)
        self.assertEqual(threshold_for(None, "dinov2"), 0.0)

    def test_hint_line(self):
        hint = hint_line({"type": "레이더장비", "default_grade": "S", "description": "장비\n외관   사진"})
        self.assertIn("'레이더장비'(기관 기본 등급 S)", hint)
        self.assertIn("사진으로 확인해 판단한다", hint)
        self.assertIn("유형 설명: 장비 외관 사진", hint)                 # 줄바꿈 · 연속 공백은 하나로
        self.assertNotIn("\n", hint)
        self.assertNotIn("기관 기본 등급", hint_line({"type": "무등급", "default_grade": ""}))

    def test_rationale_fields_drop_internal_keys(self):
        fields = rationale_fields({"type": "t", "key": "k", "description": "d", "sim": 0.9, "neg_sim": None,
                                   "applied": True, "raised": False, "model": "thumb8", "ms": 3})
        self.assertEqual(set(fields), {"type", "sim", "neg_sim", "applied", "raised", "model", "ms"})

    def test_sample_queries_with_thumb8(self):
        index = build_index(folder=SAMPLES_DIR, embedder=ThumbnailEmbedder(), settings=merge_fewshot_settings(THUMB_SETTINGS))
        similar = index.match_image(open_image_path(SIMILAR_PATH))
        self.assertTrue(similar["applied"])
        self.assertEqual((similar["type"], similar["default_grade"]), ("시험유형", "S"))
        self.assertGreater(similar["sim"], 0.9)
        self.assertIn("ms", similar)
        for unrelated_path in UNRELATED_PATHS:
            self.assertFalse(index.match_image(open_image_path(unrelated_path))["applied"], unrelated_path)

    def test_feature_off_loads_nothing(self):
        def must_not_be_called(_settings, _base_dir):
            raise AssertionError("기능 끔인데 임베더를 만들려 함")

        torch_loaded_before = "torch" in sys.modules
        index, status = prepare_fewshot(section={"ENABLED": False, "MODEL": "dinov2"}, base_dir=ROOT_DIR,
                                        embedder_factory=must_not_be_called)
        self.assertIsNone(index)
        self.assertEqual((status["enabled"], status["active"], status["error"]), (False, False, ""))
        self.assertEqual("torch" in sys.modules, torch_loaded_before)   # 끔 경로는 torch 를 import 하지 않음
        index, _status = prepare_fewshot(section=None, base_dir=ROOT_DIR, embedder_factory=must_not_be_called)
        self.assertIsNone(index)                                        # 설정이 없으면 기본 끔

    def test_module_imports_torch_lazily(self):
        with open(fewshot_module.__file__, "r", encoding="utf-8") as source_file:
            source_lines = source_file.read().splitlines()
        for line in source_lines:
            is_top_level_heavy_import = line.startswith("import torch") or line.startswith("from transformers")
            self.assertFalse(is_top_level_heavy_import, line)

    def test_threshold_unset_warning(self):
        section = dict(THUMB_SETTINGS)
        section["SIM_THRESHOLD"] = 0.0
        section["DIR"] = SAMPLES_DIR
        section["CACHE_PATH"] = ""
        index, status = prepare_fewshot(section=section, base_dir=ROOT_DIR)
        self.assertIsNotNone(index)
        self.assertIn(WARN_THRESHOLD_UNSET, [warning["code"] for warning in status["warnings"]])


#######################################################################################################
# T006 : 실모델 경로 — 가중치 폴더 검사(SHA256) · 없거나 다르면 자동 끔 (torch · 실가중치 없이)
#######################################################################################################
class ModelDirTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="md022_model_")
        self.model_dir = os.path.join(self.temp_dir, "dinov2-base")
        os.makedirs(self.model_dir)
        for file_name, content in [("config.json", b"{}"), ("preprocessor_config.json", b"{}"), ("model.safetensors", b"fake")]:
            with open(os.path.join(self.model_dir, file_name), "wb") as model_file:
                model_file.write(content)
        self.write_sums(model_hash=hashlib.sha256(b"fake").hexdigest())

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def write_sums(self, model_hash:str):
        config_hash = hashlib.sha256(b"{}").hexdigest()
        with open(os.path.join(self.model_dir, "SHA256SUMS"), "w", encoding="utf-8") as sums_file:
            sums_file.write(f"{model_hash}  model.safetensors\n{config_hash}  config.json\n")

    def test_verify_ok(self):
        ok, message = verify_model_dir(self.model_dir)
        self.assertTrue(ok, message)
        self.assertEqual(message, hashlib.sha256(b"fake").hexdigest())

    def test_verify_failures(self):
        ok, message = verify_model_dir(os.path.join(self.temp_dir, "없음"))
        self.assertFalse(ok)
        self.assertIn("모델 폴더가 없음", message)

        self.write_sums(model_hash="0" * 64)
        ok, message = verify_model_dir(self.model_dir)
        self.assertFalse(ok)
        self.assertIn("sha256 불일치", message)

        os.remove(os.path.join(self.model_dir, "SHA256SUMS"))
        ok, message = verify_model_dir(self.model_dir)
        self.assertFalse(ok)
        self.assertIn("SHA256SUMS 없음", message)

    def test_pickle_weights_refused(self):
        with open(os.path.join(self.model_dir, "pytorch_model.bin"), "wb") as bin_file:
            bin_file.write(b"pickle")
        ok, message = verify_model_dir(self.model_dir)
        self.assertFalse(ok)
        self.assertIn("safetensors 만", message)

    def test_missing_weights_auto_disable(self):
        section = {"ENABLED": True, "MODEL": "dinov2", "MODEL_PATH": os.path.join(self.temp_dir, "없음"), "DIR": SAMPLES_DIR}
        index, status = prepare_fewshot(section=section, base_dir=ROOT_DIR)
        self.assertIsNone(index)
        self.assertTrue(status["enabled"])
        self.assertFalse(status["active"])
        self.assertIn("모델 폴더가 없음", status["error"])

    def test_verified_dir_then_load_needs_packages(self):
        # 가중치 검사는 통과 → 적재 단계 : 기본 .venv 에는 torch 가 없어 설치 안내 오류 (있으면 가짜 가중치라 적재 실패)
        settings = merge_fewshot_settings({"MODEL": "dinov2", "MODEL_PATH": self.model_dir})
        embedder, error = make_embedder(settings=settings, base_dir=ROOT_DIR)
        self.assertIsNone(embedder)
        self.assertTrue("설치되지 않음" in error or "적재 실패" in error, error)

    def test_unknown_model(self):
        embedder, error = make_embedder(settings=merge_fewshot_settings({"MODEL": "clip"}), base_dir=ROOT_DIR)
        self.assertIsNone(embedder)
        self.assertIn("모르는 FEWSHOT.MODEL", error)


#######################################################################################################
# T010 : VLM 요청 본문 — 힌트는 IMAGE_RULES 끝에 한 줄, 판정 방식(첫 토큰 logprobs)은 그대로
#######################################################################################################
class VlmPromptTest(unittest.TestCase):

    def setUp(self):
        policy, error = load_policy(POLICY_PATH)
        self.assertEqual(error, 0)
        self.policy = policy
        self.bodies:list = []
        self.classifier = VlmClassifier(policy=policy, vlm_model="fake-vlm")
        self.classifier.analyze_image = self.fake_analyze
        self.classifier._post_json = self.fake_post

    def fake_analyze(self, image_b64, mime_type):
        return {"description": "시험 사진", "text": "없음", "pii": "없음"}

    def fake_post(self, url, body, timeout):
        self.bodies.append(json.loads(json.dumps(body)))   # 깊은 복사
        top_logprobs = [{"token": "C", "logprob": -0.05}, {"token": "B", "logprob": -3.0}, {"token": "A", "logprob": -6.0}]
        return {"choices": [{"logprobs": {"content": [{"token": "C", "logprob": -0.05, "top_logprobs": top_logprobs}]}}]}

    def prompt_text(self, body:dict) -> str:
        return body["messages"][1]["content"][0]["text"]

    def test_hint_appended_after_image_rules(self):
        hint = hint_line({"type": "시험유형", "default_grade": "S"})
        with contextlib.redirect_stdout(io.StringIO()):
            plain_result = self.classifier.classify_image("aGVsbG8=", "image/png")
            hinted_result = self.classifier.classify_image("aGVsbG8=", "image/png", extra_image_rules=[hint])
        plain_body, hinted_body = self.bodies

        # 1) 판정 요청 형식은 같다 (max_tokens 1 · logprobs · 온도 0) — 다른 것은 규칙 줄 하나
        for key in ["max_tokens", "temperature", "logprobs", "top_logprobs", "chat_template_kwargs", "model"]:
            self.assertEqual(plain_body[key], hinted_body[key], key)
        plain_text = self.prompt_text(plain_body)
        hinted_text = self.prompt_text(hinted_body)
        self.assertNotIn(hint, plain_text)
        self.assertEqual(hinted_text.replace(f"- {hint}\n", ""), plain_text)

        # 2) 힌트는 마지막 IMAGE_RULES 줄 바로 뒤
        last_image_rule = self.policy.image_rules[-1]
        self.assertIn(f"- {last_image_rule}\n- {hint}\n\n", hinted_text)

        # 3) 결과 구조 · 확률 계산은 같음 (가짜 VLM 이 같은 logprobs 를 줌)
        self.assertEqual(plain_result["classification"]["probs"], hinted_result["classification"]["probs"])
        self.assertEqual(plain_result["classification"]["method"], "vlm_direct_with_rules")

    def test_policy_image_rules_not_mutated(self):
        before = list(self.policy.image_rules)
        with contextlib.redirect_stdout(io.StringIO()):
            self.classifier.classify_image("aGVsbG8=", "image/png", extra_image_rules=["힌트"])
        self.assertEqual(self.policy.image_rules, before)


#######################################################################################################
# T012 · T013 · T016 : 서버 연결 — 근거 · 상향 · 트리아지 · 정책 지문 · 다시 읽기
#   => 서버 함수를 직접 부른다 (httpx 가 없어 TestClient 대신 — test_detectors 와 같은 방식)
#######################################################################################################
class FakeServerVlm:
    # app._classify_image 가 부르는 VlmClassifier 대신 — 받은 인자를 기록하고 O 판정을 돌려줌

    def __init__(self):
        self.calls:list = []

    def classify_image(self, image_b64, mime_type, **kwargs):
        self.calls.append({"args": (image_b64, mime_type), "kwargs": dict(kwargs)})
        return {"status": "success", "image_analysis": {"description": "시험 사진", "text": "없음", "pii": "없음"},
                "classification": {"grade": "open", "label": "open", "code": "O", "confidence": 0.9,
                                   "probs": {"critical": 0.02, "secure": 0.08, "open": 0.9}, "method": "vlm_direct_with_rules"}}


class ServerFewshotTest(unittest.TestCase):

    def setUp(self):
        # 전역 상태 저장 (다른 시험에 영향 없게)
        self.saved = {}
        for name in ["_g_settings", "_g_fewshot_index", "_g_fewshot_status", "_g_vlm_classifier", "_g_item_estimator",
                     "_g_policy_registry"]:
            self.saved[name] = getattr(app_module, name)
        self.temp_dir = tempfile.mkdtemp(prefix="md022_server_")
        self.folder = copy_samples(self.temp_dir)
        section = dict(THUMB_SETTINGS)
        section["DIR"] = self.folder
        section["CACHE_PATH"] = os.path.join(self.temp_dir, "cache.json")
        self.settings = {"FEWSHOT": section, "LIMITS": {"MAX_DOWNLOAD_MB": 50}, "SECURITY": {"INCLUDE_EXCERPT": True},
                         "TRIAGE": {"ENABLED": True, "SAMPLE_RATE": 0.0}}
        app_module._g_settings = self.settings
        app_module._g_policy_registry = PolicyRegistry()
        app_module._g_item_estimator = None
        self.fake_vlm = FakeServerVlm()
        app_module._g_vlm_classifier = self.fake_vlm
        with contextlib.redirect_stdout(io.StringIO()):
            app_module._load_fewshot(settings=self.settings)

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(app_module, name, value)
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def classify(self, path:str) -> ClassifyResponse:
        request = ClassifyRequest(source_type="image", path=path)
        with contextlib.redirect_stdout(io.StringIO()):
            return app_module._classify_image(request=request, request_id="req-md022", start_time=0.0)

    def test_similar_photo_gets_hint(self):
        response = self.classify(SIMILAR_PATH)
        self.assertEqual(response.status, Status.SUCCESS)
        fewshot = response.result.rationale.fewshot
        self.assertEqual((fewshot["type"], fewshot["default_grade"], fewshot["applied"], fewshot["raised"]),
                         ("시험유형", "S", True, False))
        self.assertGreater(fewshot["sim"], 0.9)
        self.assertEqual(fewshot["model"], "thumb8")
        extra_rules = self.fake_vlm.calls[0]["kwargs"]["extra_image_rules"]
        self.assertEqual(len(extra_rules), 1)
        self.assertIn("'시험유형'(기관 기본 등급 S)", extra_rules[0])
        self.assertIn("예시 유형 '시험유형'(기본 S) 유사", response.result.rationale.detail)
        self.assertEqual(response.result.code, "O")                   # 등급은 VLM 판정 그대로 (힌트만)

    def test_unrelated_photo_same_as_off(self):
        response = self.classify(UNRELATED_PATHS[0])
        fewshot = response.result.rationale.fewshot
        self.assertFalse(fewshot["applied"])
        self.assertEqual(self.fake_vlm.calls[0]["kwargs"], {})       # 기능 끔과 똑같은 호출 (힌트 인자 없음)
        self.assertNotIn("예시 유형", response.result.rationale.detail)

    def test_feature_off_is_unchanged(self):
        self.settings["FEWSHOT"]["ENABLED"] = False
        with contextlib.redirect_stdout(io.StringIO()):
            app_module._load_fewshot(settings=self.settings)
        self.assertIsNone(app_module._g_fewshot_index)
        self.assertNotIn("image_examples", app_module._g_policy_registry.fingerprints())
        response = self.classify(SIMILAR_PATH)
        self.assertEqual(response.result.rationale.fewshot, {})
        self.assertEqual(self.fake_vlm.calls[0]["kwargs"], {})
        self.assertFalse(app_module._apply_fewshot_grade(response=response))

    def test_missing_model_auto_disables(self):
        self.settings["FEWSHOT"]["MODEL"] = "dinov2"
        self.settings["FEWSHOT"]["MODEL_PATH"] = os.path.join(self.temp_dir, "없는모델")
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            error = app_module._load_fewshot(settings=self.settings)
        self.assertIn("모델 폴더가 없음", error)
        self.assertIn("기능 자동 끔", log.getvalue())
        self.assertIsNone(app_module._g_fewshot_index)
        response = self.classify(SIMILAR_PATH)                          # 판정은 계속
        self.assertEqual(response.status, Status.SUCCESS)
        self.assertEqual(response.result.rationale.fewshot, {})

    def test_raise_grade_off_by_default(self):
        response = self.classify(SIMILAR_PATH)
        self.assertFalse(app_module._apply_fewshot_grade(response=response))
        self.assertIsNone(response.result.final_grade)

    def test_raise_grade_and_triage(self):
        self.settings["FEWSHOT"]["RAISE_GRADE"] = True
        with contextlib.redirect_stdout(io.StringIO()):
            app_module._load_fewshot(settings=self.settings)
        response = self.classify(SIMILAR_PATH)
        self.assertTrue(app_module._apply_fewshot_grade(response=response))
        result = response.result
        self.assertEqual((result.code, result.final_grade, result.grade_source), ("O", "S", SOURCE_FEWSHOT))
        self.assertTrue(result.rationale.fewshot["raised"])
        self.assertIn("예시 유형 기본 등급 S 로 상향 (O→S)", result.rationale.detail)

        # 트리아지 : 최종 등급이 예시 유형으로 올라갔으면 사람이 확인 (fewshot_raise)
        review = decide_review_status(code=result.code, probs=result.probs, request_id="req-md022",
                                      triage_settings={"SAMPLE_RATE": 0.0}, final_code=result.final_grade,
                                      fewshot_raise=result.grade_source == SOURCE_FEWSHOT)
        self.assertEqual((review["review_status"], review["review_reason"]), ("needs_review", REASON_FEWSHOT_RAISE))
        review_off = decide_review_status(code=result.code, probs=result.probs, request_id="req-md022",
                                          triage_settings={"SAMPLE_RATE": 0.0, "REVIEW_FEWSHOT_RAISE": False},
                                          final_code=result.final_grade, fewshot_raise=True)
        self.assertNotEqual(review_off["review_reason"], REASON_FEWSHOT_RAISE)

    def test_raise_is_upward_only(self):
        self.settings["FEWSHOT"]["RAISE_GRADE"] = True
        with contextlib.redirect_stdout(io.StringIO()):
            app_module._load_fewshot(settings=self.settings)
        response = self.classify(SIMILAR_PATH)
        response.result.code = "C"                                      # 내용 판정이 이미 C → 유형 기본 S 로 내리지 않음
        response.result.label = "critical"
        self.assertFalse(app_module._apply_fewshot_grade(response=response))
        self.assertIsNone(response.result.final_grade)
        not_applied = self.classify(UNRELATED_PATHS[1])                 # 힌트를 안 넣은 사진은 올리지 않음
        self.assertFalse(app_module._apply_fewshot_grade(response=not_applied))

    def test_policy_component_and_used_names(self):
        fingerprints = app_module._g_policy_registry.fingerprints()
        self.assertIn("image_examples", fingerprints)
        response = self.classify(UNRELATED_PATHS[0])                    # 적용 안 해도 비교는 했으므로 구성 요소 기록
        used_names = app_module._used_component_names(response=response, review=None, business_used=False)
        self.assertIn("image_examples", used_names)

    def test_reload_after_adding_photo(self):
        # T016 : 사진 1장 추가 → 다시 읽기 → 정책 버전 · 구성 요소 지문 변경 (모델은 다시 만들지 않음)
        registry = app_module._g_policy_registry
        version_before = registry.version
        fingerprint_before = registry.fingerprints()["image_examples"]
        embedder_before = app_module._g_fewshot_index.embedder
        shutil.copy(SIMILAR_PATH, os.path.join(self.folder, TYPE_KEY, "positive", "pos_6.png"))
        with contextlib.redirect_stdout(io.StringIO()):
            error = app_module._reload_fewshot(settings=self.settings)
        self.assertEqual(error, "")
        self.assertNotEqual(registry.version, version_before)
        self.assertNotEqual(registry.fingerprints()["image_examples"], fingerprint_before)
        self.assertIs(app_module._g_fewshot_index.embedder, embedder_before)
        self.assertEqual(app_module._g_fewshot_index.stats, {"computed": 1, "reused": SAMPLE_COUNT, "skipped": 0})
        brief = app_module._fewshot_status_brief()
        self.assertEqual((brief["active"], brief["types"], brief["error"]), (True, 1, ""))

    def test_reload_failure_keeps_previous(self):
        registry = app_module._g_policy_registry
        previous_index = app_module._g_fewshot_index
        fingerprint_before = registry.fingerprints()["image_examples"]
        shutil.rmtree(self.folder)
        with contextlib.redirect_stdout(io.StringIO()):
            error = app_module._reload_fewshot(settings=self.settings)
        self.assertIn("예시 폴더가 없음", error)
        self.assertIs(app_module._g_fewshot_index, previous_index)
        self.assertEqual(registry.fingerprints()["image_examples"], fingerprint_before)
        self.assertIn("예시 폴더가 없음", app_module._fewshot_status_brief()["error"])

    def test_match_failure_does_not_block(self):
        result = app_module._match_fewshot(image_b64=base64.b64encode(b"not an image").decode("ascii"))
        self.assertFalse(result["applied"])
        self.assertIn("예시 유형 비교 실패", result["error"])


#######################################################################################################
# T014 : 점검 도구 (가짜 임베더 thumb8 · 실모델은 가중치 없음 → 적재 실패 보고)
#######################################################################################################
class CheckToolTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="md022_check_")
        self.folder = copy_samples(self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_report_for_samples(self):
        reports = fewshot_check.run_check(folder=self.folder, settings_section={"MODEL": "thumb8", "MIN_POSITIVE": 20})
        self.assertEqual(len(reports), 1)
        report = reports[0]
        self.assertEqual(report["error"], "")
        info = report["types"][TYPE_KEY]
        self.assertEqual((info["positive"], info["negative"]), (5, 3))
        self.assertGreater(info["separation"], 0.5)                     # 합성 양성 · 음성은 확실히 갈림
        self.assertIn(WARN_TOO_FEW_POSITIVE, [warning["code"] for warning in report["warnings"]])
        suggestion = report["suggestion"]
        self.assertLess(info["negative_max"], suggestion["SIM_THRESHOLD"])
        self.assertLess(suggestion["SIM_THRESHOLD"], info["loo_min"])
        self.assertGreater(suggestion["NEG_MARGIN"], 0.0)
        self.assertIsNotNone(report["ms_per_image"])

    def test_confused_and_duplicate_types(self):
        twin_dir = os.path.join(self.folder, "쌍둥이유형")
        shutil.copytree(os.path.join(self.folder, TYPE_KEY, "positive"), os.path.join(twin_dir, "positive"))
        reports = fewshot_check.run_check(folder=self.folder, settings_section={"MODEL": "thumb8", "MIN_POSITIVE": 5})
        warning_codes:list = []
        for warning in reports[0]["warnings"]:
            warning_codes.append(warning["code"])
        self.assertIn(WARN_CONFUSED, warning_codes)
        self.assertIn(WARN_DUPLICATE, warning_codes)
        self.assertIn(WARN_NO_NEGATIVE, warning_codes)                  # 쌍둥이유형은 음성이 없음

    def test_compare_cli_reports_missing_model(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = fewshot_check.main(["--dir", self.folder, "--compare", "thumb8,dinov2", "--json"])
        self.assertEqual(exit_code, 1)                                  # dinov2 가중치 반입 전 → 적재 실패
        reports = json.loads(output.getvalue())
        self.assertEqual([report["model"] for report in reports], ["thumb8", "dinov2"])
        self.assertEqual(reports[0]["error"], "")
        self.assertIn("모델 폴더가 없음", reports[1]["error"])

    def test_cli_text_report_and_missing_dir(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = fewshot_check.main(["--dir", self.folder, "--model", "thumb8", "--min-positive", "5"])
            missing_code = fewshot_check.main(["--dir", os.path.join(self.temp_dir, "없음"), "--model", "thumb8"])
        self.assertEqual((exit_code, missing_code), (0, 2))
        self.assertIn("제안 (참고", output.getvalue())


if __name__ == "__main__":
    unittest.main()
