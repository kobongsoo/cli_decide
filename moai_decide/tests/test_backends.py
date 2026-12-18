#----------------------------------------------------------------------
# moai_decide 추론 백엔드 시험 (MD-019) — 모델 서버 없이 가짜 OpenAI 호환 서버로 돌아가는 시험
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_backends -v
# - 출처 : specs/MD-019-inference-backend-vllm (T003 · T008~T011, US1 수락 시나리오 1~3)
#----------------------------------------------------------------------
# 확인하는 것 :
#   ProfileTest        — load_profile 기본 mlx · vllm · 모르는 이름 · settings 덮어쓰기 · top_logprobs 상한 자르기 (T003)
#   RequestBodyTest    — first_token 본문 : 프로파일 없음 = mlx 프로파일 (바이트까지 같음), vllm 상한 · 템플릿 인자 (T005)
#   SelfCheckTest      — vLLM 가짜 서버에 LoRA 가 붙었을 때 통과 · 원본만일 때 실패 · 5005 = 실패, 메시지에 백엔드 (T011, US1 수락 2)
#   ModelsRecordTest   — models_from_calls 의 llm_backend · PEFT 폴더 지문 · 재분류 키 (T009)
#   AppBackendTest     — /classify 문서 판정이 vllm 가짜 서버로 끝까지 · processing.models.llm_backend · 음성 · 동영상 · 이미지 거부 (T008 · T010)
#----------------------------------------------------------------------

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

# 프로젝트 루트(moai_decide)와 시험 폴더(가짜 서버 모듈)를 import 경로에 넣음
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, TESTS_DIR)

from fake_llm_server import FakeLlmServer, base_model_answer               # noqa: E402
from src.classifier.backends import BackendProfile, load_profile            # noqa: E402
from src.classifier.logits import first_token                               # noqa: E402
from src.classifier.llm_classifier import LlmClassifier                     # noqa: E402
from src.classifier.llm_selfcheck import LlmSelfCheck                       # noqa: E402
from src.policy.policy_loader import load_policy                            # noqa: E402
from src.policy.policy_version import lora_label, models_from_calls         # noqa: E402
from src.server.reclassify import MODEL_KEYS                                # noqa: E402

POLICY_PATH = os.path.join(ROOT_DIR, "config", "cso_policy.yaml")
MESSAGES = [{"role": "system", "content": "s"}, {"role": "user", "content": "Input:\n공개 안내문"}]


#------------------------------------------------------------------
# vllm 프로파일 settings (덮어쓸 값만 넣음)
#------------------------------------------------------------------
def vllm_settings(**overrides) -> dict:
    backend_values = dict(overrides)
    return {"MODELS": {"LLM_BACKEND": "vllm"}, "BACKENDS": {"vllm": backend_values}}


#######################################################################################################
class ProfileTest(unittest.TestCase):

    def test_default_is_mlx(self):   # US1 수락 3, FR-001
        for settings in [None, {}, {"MODELS": {}}, {"MODELS": {"LLM_BACKEND": ""}}, {"MODELS": {"LLM_BACKEND": "  MLX "}}]:
            profile = load_profile(settings)
            self.assertEqual(profile.name, "mlx")
            self.assertEqual(profile.top_logprobs_max, 11)
            self.assertEqual(profile.template_kwargs, {"enable_thinking": False})
            self.assertFalse(profile.check_tokenize)
            self.assertTrue(profile.supports_stt)

    def test_vllm_defaults(self):
        profile = load_profile({"MODELS": {"LLM_BACKEND": "vllm"}})
        self.assertEqual(profile.name, "vllm")
        self.assertEqual(profile.top_logprobs_max, 20)
        self.assertTrue(profile.check_tokenize)
        self.assertTrue(profile.model_is_lora_name)
        self.assertFalse(profile.supports_stt)

    def test_unknown_backend_raises(self):
        with self.assertRaises(ValueError):
            load_profile({"MODELS": {"LLM_BACKEND": "llamacpp"}})

    def test_settings_override(self):
        profile = load_profile(vllm_settings(TOP_LOGPROBS_MAX=5, check_tokenize=False, TEMPLATE_KWARGS={}))
        self.assertEqual(profile.top_logprobs_max, 5)
        self.assertFalse(profile.check_tokenize)   # 소문자 키도 받음
        self.assertEqual(profile.template_kwargs, {})

    def test_real_settings_file_is_mlx(self):   # 저장소 settings.yaml 기본값이 mlx 인지 (SC-004)
        import yaml
        with open(os.path.join(ROOT_DIR, "config", "settings.yaml"), encoding="utf-8") as settings_file:
            settings = yaml.safe_load(settings_file)
        self.assertEqual(load_profile(settings).name, "mlx")
        self.assertEqual(load_profile(settings).top_logprobs_max, 11)

    def test_clamp_and_apply(self):
        profile = load_profile({})
        self.assertEqual(profile.clamp_top_logprobs(5), 5)
        self.assertEqual(profile.clamp_top_logprobs(20), 11)
        body = {"model": "m", "top_logprobs": 20, "chat_template_kwargs": {"enable_thinking": True}}
        adjusted = profile.apply(body)
        self.assertEqual(adjusted["top_logprobs"], 11)
        self.assertEqual(adjusted["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(body["top_logprobs"], 20)   # 원본은 그대로
        no_template = BackendProfile(name="x", values={"TEMPLATE_KWARGS": {}})
        self.assertNotIn("chat_template_kwargs", no_template.apply(body))
#######################################################################################################


#######################################################################################################
class RequestBodyTest(unittest.TestCase):

    def setUp(self):
        self.server = FakeLlmServer(max_logprobs=20).start()

    def tearDown(self):
        self.server.stop()

    def test_mlx_profile_body_is_byte_identical(self):   # T003 : 미설정 = mlx 본문이 지금과 바이트까지 같음
        bias = {32: 10.0, 362: 10.0}
        first_token(self.server.base_url, "m", MESSAGES, logit_bias=bias, top_logprobs=11)
        first_token(self.server.base_url, "m", MESSAGES, logit_bias=bias, top_logprobs=11, profile=load_profile({}))
        raw_bodies = self.server.raw_bodies("/v1/chat/completions")
        self.assertEqual(len(raw_bodies), 2)
        self.assertEqual(raw_bodies[0], raw_bodies[1])
        # 예전 본문 모양을 못 박아 둠 (키 순서 포함)
        expected = {"model": "m", "messages": MESSAGES, "max_tokens": 1, "temperature": 0,
                    "chat_template_kwargs": {"enable_thinking": False}, "logprobs": True, "top_logprobs": 11,
                    "stream": False, "logit_bias": {"32": 10.0, "362": 10.0}}
        self.assertEqual(raw_bodies[0], json.dumps(expected).encode("utf-8"))

    def test_vllm_clamps_top_logprobs(self):   # 엣지 : max_logprobs 보다 큰 요청 → 잘라서 보냄 (안 자르면 400)
        result = first_token(self.server.base_url, "mc", MESSAGES, top_logprobs=30,
                             profile=load_profile({"MODELS": {"LLM_BACKEND": "vllm"}}))
        body = self.server.bodies("/v1/chat/completions")[-1]
        self.assertEqual(body["top_logprobs"], 20)
        self.assertEqual(len(result.top), 20)
        with self.assertRaises(RuntimeError):   # 프로파일 없이 30 → 가짜 서버가 400
            first_token(self.server.base_url, "mc", MESSAGES, top_logprobs=30)

    def test_template_kwargs_needed(self):   # 엣지 : 템플릿 인자가 빠지면 첫 토큰이 <think>
        no_template = BackendProfile(name="vllm", values={"TOP_LOGPROBS_MAX": 20, "TEMPLATE_KWARGS": {}})
        result = first_token(self.server.base_url, "mc", MESSAGES, top_logprobs=5, profile=no_template)
        self.assertEqual(result.token, "<think>")
        result = first_token(self.server.base_url, "mc", MESSAGES, top_logprobs=5,
                             profile=load_profile({"MODELS": {"LLM_BACKEND": "vllm"}}))
        self.assertEqual(result.token, "C")
#######################################################################################################


#######################################################################################################
class SelfCheckTest(unittest.TestCase):

    def setUp(self):
        self.policy, error = load_policy(POLICY_PATH)
        assert error == 0
        self.servers:list = []

    def tearDown(self):
        for server in self.servers:
            server.stop()

    def make_classifier(self, answer_fn=None, models=None):
        server = FakeLlmServer(models=models or ["/models/Qwen3.5-4B", "mc"], answer_fn=answer_fn).start()
        self.servers.append(server)
        classifier = LlmClassifier(policy=self.policy, base_url=server.base_url, model="mc", top_logprobs=20,
                                   profile=load_profile({"MODELS": {"LLM_BACKEND": "vllm"}}))
        return classifier

    def test_passes_with_lora(self):   # SC-003 흉내 : 세 문장 모두 정답 · 0.98 이상
        classifier = self.make_classifier()
        status, message = LlmSelfCheck(settings={}).run(classifier=classifier)
        self.assertEqual(status, "ok", message)
        self.assertIn("[vllm]", message)

    def test_fails_without_lora_and_blocks(self):   # US1 수락 2 : LoRA 없이 띄움 → 점검 실패 → BLOCK_ON_FAIL 로 막음
        classifier = self.make_classifier(answer_fn=base_model_answer)
        checker = LlmSelfCheck(settings={"LLM_SELFCHECK": {"BLOCK_ON_FAIL": True}})
        status, message = checker.run(classifier=classifier)
        self.assertEqual(status, "failed")
        self.assertIn("[vllm]", message)
        self.assertIn("--lora-modules", message)
        allowed, _ = checker.ensure_checked(classifier=classifier)
        self.assertFalse(allowed)

    def test_lora_name_missing_is_failure(self):   # 엣지 : LLM_MODEL 이 /v1/models 목록에 없음 → 5005 → 점검 실패
        classifier = self.make_classifier(models=["/models/Qwen3.5-4B"])
        self.assertEqual(classifier.backend_status, "blocked")
        status, message = LlmSelfCheck(settings={}).run(classifier=classifier)
        self.assertEqual(status, "failed")
        self.assertIn("목록", message)

    def test_mlx_message_unchanged(self):   # mlx 실패 문구는 예전 그대로 (mlx_vlm.server 안내)
        class FakeMlx:
            def classify(self, text):
                return {"grade": "secure", "probs": {"critical": 0.3, "secure": 0.6, "open": 0.1}}, 0
        status, message = LlmSelfCheck(settings={}).run(classifier=FakeMlx())
        self.assertEqual(status, "failed")
        self.assertTrue(message.startswith("점검 실패 ("))
        self.assertIn("mlx_vlm.server --adapter-path", message)
#######################################################################################################


#######################################################################################################
class ModelsRecordTest(unittest.TestCase):

    def test_models_from_calls_backend(self):   # FR-004
        calls = [("http://gpu:8000/v1/chat/completions", "mc"), ("http://vlm:8085/v1/chat/completions", "q4")]
        models = models_from_calls(calls=calls, llm_base_url="http://gpu:8000", vlm_base_url="http://vlm:8085",
                                   lora="mc-peft@aaaaaaaaaaaa", llm_backend="vllm")
        self.assertEqual(models, {"llm": "mc", "lora": "mc-peft@aaaaaaaaaaaa", "llm_backend": "vllm", "vlm": "q4"})
        # 기본(빈 값)이면 예전과 같음
        models = models_from_calls(calls=calls, llm_base_url="http://gpu:8000", vlm_base_url="http://vlm:8085")
        self.assertNotIn("llm_backend", models)
        # LLM 을 안 불렀으면 백엔드도 안 남김
        models = models_from_calls(calls=calls[1:], llm_base_url="http://gpu:8000", vlm_base_url="http://vlm:8085",
                                   llm_backend="vllm")
        self.assertEqual(models, {"vlm": "q4"})

    def test_peft_folder_fingerprint(self):   # T009 : PEFT 폴더 지문 (adapter_model.safetensors)
        temp_dir = tempfile.mkdtemp(prefix="moai_peft_")
        try:
            peft_dir = os.path.join(temp_dir, "qwen35-4b-mc-lora-peft")
            os.makedirs(peft_dir)
            self.assertEqual(lora_label(peft_dir), "")   # 파일 없으면 ''
            with open(os.path.join(peft_dir, "adapter_model.safetensors"), "wb") as weights_file:
                weights_file.write(b"peft-weights-1")
            first_label = lora_label(peft_dir)
            self.assertTrue(first_label.startswith("qwen35-4b-mc-lora-peft@"))
            with open(os.path.join(peft_dir, "adapter_model.safetensors"), "wb") as weights_file:
                weights_file.write(b"peft-weights-2")
            self.assertNotEqual(first_label, lora_label(peft_dir))
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_reclassify_key(self):
        self.assertIn("llm_backend", MODEL_KEYS)
#######################################################################################################


#######################################################################################################
class AppBackendTest(unittest.TestCase):

    def setUp(self):
        import src.server.app as app_module
        import src.server.result_store as store_module
        self.app = app_module
        self.store_module = store_module
        self.temp_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_backend_flow_"))
        self.server = FakeLlmServer(models=["/models/Qwen3.5-4B", "mc"]).start()

        # 설정 사본 : vllm 백엔드 · VLM 없음 (1단계 리눅스 납품 모양)
        self.saved_loader = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_loader())
        self.settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = [self.temp_dir]
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["TRIAGE"] = {"ENABLED": True, "SAMPLE_RATE": 0.0}
        self.settings["ITEM_ESTIMATE"] = {"ENABLED": False}
        self.settings["TAXONOMY"] = {"ENABLED": False}
        self.settings["BUSINESS_GRADE"] = {"ENABLED": False}
        self.settings["MODELS"]["LLM_BACKEND"] = "vllm"
        self.settings["MODELS"]["LLM_BASE_URL"] = self.server.base_url
        self.settings["MODELS"]["LLM_MODEL"] = "mc"
        self.settings["MODELS"]["VLM_BASE_URL"] = ""
        app_module._load_settings = lambda: self.settings

        # 전역 저장 → 시험용으로 바꿈
        self.saved_globals = {}
        for name in ["_g_classifier", "_g_llm_selfcheck", "_g_llm_backend", "_g_llm_profile", "_g_lora_label",
                     "_g_policy", "_g_taxonomy_classifiers", "_g_business_table"]:
            self.saved_globals[name] = getattr(app_module, name)
        self.saved_store = store_module._g_result_store

        policy, error = load_policy(POLICY_PATH)
        assert error == 0
        profile = load_profile(self.settings)
        app_module._g_policy = policy
        app_module._g_llm_profile = profile
        app_module._g_llm_backend = profile.name
        app_module._g_lora_label = "qwen35-4b-mc-lora-peft@bbbbbbbbbbbb"
        app_module._g_taxonomy_classifiers = {}
        app_module._g_business_table = None
        app_module._g_classifier = LlmClassifier(policy=policy, base_url=self.server.base_url, model="mc",
                                                 top_logprobs=20, profile=profile)
        app_module._g_llm_selfcheck = LlmSelfCheck(settings=self.settings)
        store_module._g_result_store = store_module.ResultStore(db_path=os.path.join(self.temp_dir, "results.db"))

    def tearDown(self):
        self.app._load_settings = self.saved_loader
        for name, value in self.saved_globals.items():
            setattr(self.app, name, value)
        self.store_module._g_result_store = self.saved_store
        self.server.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def write_file(self, name:str, content:bytes) -> str:
        path = os.path.join(self.temp_dir, name)
        with open(path, "wb") as output_file:
            output_file.write(content)
        return path

    def classify(self, source_type:str, path:str):
        from src.server.schemas import ClassifyRequest
        return self.app.classify(ClassifyRequest(source_type=source_type, path=path))

    def test_document_on_vllm(self):   # US1 수락 1 : 응답 형식 같음 + processing.models.llm_backend = vllm
        doc_path = self.write_file("작전계획.txt", "○○사단 작전 계획 — 대공 미사일 포대 진지 좌표와 예비 진지 이동 경로".encode("utf-8"))
        response = self.classify(source_type="document", path=doc_path)
        self.assertEqual(response.status.value, "success", response.error)
        self.assertEqual(response.result.code, "C")
        self.assertEqual(sorted(response.result.probs.keys()), ["critical", "open", "secure"])   # MLX 때와 같은 확률 필드
        self.assertGreater(response.result.probs["critical"], 0.9)
        models = response.result.processing.models
        self.assertEqual(models["llm_backend"], "vllm")
        self.assertEqual(models["llm"], "mc")
        self.assertEqual(models["lora"], "qwen35-4b-mc-lora-peft@bbbbbbbbbbbb")
        # 서버로 간 판정 요청 본문 : LoRA 이름 · 상한 20 · thinking 끔 · 서버 번호 기준 logit_bias
        chat_body = self.server.bodies("/v1/chat/completions")[-1]
        self.assertEqual(chat_body["model"], "mc")
        self.assertEqual(chat_body["top_logprobs"], 20)
        self.assertEqual(chat_body["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(sorted(chat_body["logit_bias"].keys()), sorted(["32", "362", "33", "425", "34", "356"]))
        # 지금 모델 · /models 에도 백엔드
        self.assertEqual(self.app._current_models()["llm_backend"], "vllm")

    def test_label_token_mismatch_blocks(self):   # FR-003 : 서버 토크나이저 번호가 다르면 MODEL_ERROR
        vocab_path = self.write_file("vocab.json", json.dumps({"A": 99, "ĠA": 362, "B": 33, "ĠB": 425, "C": 34, "ĠC": 356}).encode("utf-8"))
        profile = load_profile({"MODELS": {"LLM_BACKEND": "vllm"}, "BACKENDS": {"vllm": {"VOCAB_PATH": vocab_path}}})
        self.app._g_classifier = LlmClassifier(policy=self.app._g_policy, base_url=self.server.base_url, model="mc",
                                               top_logprobs=20, profile=profile)
        doc_path = self.write_file("안내문.txt", "사내 체육대회 일정을 안내합니다. 모두 참석 바랍니다.".encode("utf-8"))
        response = self.classify(source_type="document", path=doc_path)
        self.assertEqual(response.status.value, "error")
        self.assertEqual(response.error.code, "MODEL_ERROR")
        self.assertIn("라벨 토큰", response.error.detail)

    def test_unsupported_paths(self):   # FR-007 · T010 : 음성 · 동영상 · 이미지(VLM 없음) → BACKEND_UNSUPPORTED
        image_path = self.write_file("사진.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        response = self.classify(source_type="image", path=image_path)
        self.assertEqual(response.error.code, "BACKEND_UNSUPPORTED")
        self.assertIn("VLM", response.error.message)

        video_path = self.write_file("영상.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)
        response = self.classify(source_type="video", path=video_path)
        self.assertEqual(response.error.code, "BACKEND_UNSUPPORTED")
        self.assertIn("mlx_whisper", response.error.message)

        audio_path = self.write_file("녹음.wav", b"RIFF" + b"\x24\x00\x00\x00" + b"WAVEfmt " + b"\x00" * 64)
        response = self.classify(source_type="audio", path=audio_path)
        self.assertEqual(response.error.code, "BACKEND_UNSUPPORTED")

    def test_mlx_skips_unsupported_check(self):   # mlx 는 예전 동작 (검사 안 함)
        self.app._g_llm_backend = "mlx"
        self.app._g_llm_profile = load_profile({})
        self.assertEqual(self.app._backend_unsupported_message(needs_stt=True, needs_vlm=True), "")
        self.assertNotIn("llm_backend", self.app._current_models())
        self.assertEqual(self.app._recorded_llm_backend(), "")
#######################################################################################################


if __name__ == "__main__":
    unittest.main()
