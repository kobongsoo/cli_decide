#----------------------------------------------------------------------
# moai_decide 라벨 토큰 번호 대조 시험 (MD-019 T006 · FR-003) — 가짜 vLLM /tokenize 로 돌아가는 시험
# - 설치 : 없음
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_label_tokens -v
# - 출처 : specs/MD-019-inference-backend-vllm (spec 엣지 케이스 '토큰 번호가 다름', plan Phase 0 결정 4)
#----------------------------------------------------------------------
# 확인하는 것 :
#   check_label_tokens : 통과 · 불일치 · /tokenize 없음(404) · 서버 꺼짐 · 여러 토큰 모양 건너뜀
#   LlmClassifier      : 불일치면 classify 가 5005 로 막음, 서버가 나중에 뜨면 첫 판정 때 다시 대조,
#                        로컬 vocab 이 없으면 서버 번호로 logit_bias, vllm 인데 LLM_MODEL 비면 시작 실패
#----------------------------------------------------------------------

import json
import os
import shutil
import socket
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT_DIR)
sys.path.insert(0, TESTS_DIR)

from fake_llm_server import FakeLlmServer                                   # noqa: E402
from src.classifier.backends import check_label_tokens, load_profile       # noqa: E402
from src.classifier.llm_classifier import ERROR_BACKEND_CHECK, LlmClassifier   # noqa: E402
from src.classifier.logits import Vocab                                     # noqa: E402
from src.policy.policy_loader import load_policy                            # noqa: E402

POLICY_PATH = os.path.join(ROOT_DIR, "config", "cso_policy.yaml")
VARIANTS = {"A": ["A", " A"], "B": ["B", " B"], "C": ["C", " C"]}
# 가짜 서버 기본 번호표와 같은 로컬 vocab.json (Qwen byte-level BPE 처럼 앞 공백은 'Ġ')
MATCHING_VOCAB = {"A": 32, "ĠA": 362, "B": 33, "ĠB": 425, "C": 34, "ĠC": 356}


#------------------------------------------------------------------
# 아무도 듣지 않는 포트 주소 (서버 꺼짐 흉내)
#------------------------------------------------------------------
def closed_port_url() -> str:
    probe_socket = socket.socket()
    probe_socket.bind(("127.0.0.1", 0))
    port = probe_socket.getsockname()[1]
    probe_socket.close()
    return f"http://127.0.0.1:{port}"


#######################################################################################################
class CheckLabelTokensTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_vocab_")
        self.servers:list = []

    def tearDown(self):
        for server in self.servers:
            server.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def start_server(self, **options) -> FakeLlmServer:
        server = FakeLlmServer(**options).start()
        self.servers.append(server)
        return server

    def vocab(self, table:dict) -> Vocab:
        path = os.path.join(self.temp_dir, "vocab.json")
        with open(path, "w", encoding="utf-8") as vocab_file:
            json.dump(table, vocab_file)
        return Vocab(path)

    def test_match(self):
        server = self.start_server()
        report = check_label_tokens(server.base_url, "mc", VARIANTS, self.vocab(MATCHING_VOCAB).id_of)
        self.assertEqual(report["status"], "ok", report["message"])
        self.assertEqual(report["server_ids"][" A"], 362)
        # 특수 토큰을 붙이지 않고 요청했는지
        self.assertFalse(server.bodies("/tokenize")[0]["add_special_tokens"])

    def test_mismatch(self):
        server = self.start_server(token_table={"A": 32, " A": 999, "B": 33, " B": 425, "C": 34, " C": 356})
        report = check_label_tokens(server.base_url, "mc", VARIANTS, self.vocab(MATCHING_VOCAB).id_of)
        self.assertEqual(report["status"], "mismatch")
        self.assertEqual(report["mismatches"], [{"form": " A", "local": 362, "server": 999}])

    def test_no_tokenize_endpoint(self):   # mlx_vlm 등 /tokenize 없는 서버 → 'unsupported' (막지 않음)
        server = self.start_server(tokenize_enabled=False)
        report = check_label_tokens(server.base_url, "mc", VARIANTS, self.vocab(MATCHING_VOCAB).id_of)
        self.assertEqual(report["status"], "unsupported")

    def test_server_down(self):
        report = check_label_tokens(closed_port_url(), "mc", VARIANTS, self.vocab(MATCHING_VOCAB).id_of)
        self.assertEqual(report["status"], "unchecked")

    def test_multi_token_forms_skipped(self):   # 서버에서 두 토큰으로 쪼개지는 모양은 대조 · bias 대상 아님
        server = self.start_server(token_table={"A": 32, "B": 33, "C": 34})   # " A" 등은 표에 없어 여러 토큰
        report = check_label_tokens(server.base_url, "mc", VARIANTS, self.vocab(MATCHING_VOCAB).id_of)
        self.assertEqual(report["status"], "ok")
        self.assertEqual(sorted(report["server_ids"].keys()), ["A", "B", "C"])

    def test_no_single_token_label(self):   # 라벨이 한 토큰이 아니면 첫 토큰 판정 불가 → 막음
        server = self.start_server(token_table={})
        report = check_label_tokens(server.base_url, "mc", VARIANTS, self.vocab({}).id_of)
        self.assertEqual(report["status"], "mismatch")
#######################################################################################################


#######################################################################################################
class ClassifierLabelTokenTest(unittest.TestCase):

    def setUp(self):
        self.policy, error = load_policy(POLICY_PATH)
        assert error == 0
        self.temp_dir = tempfile.mkdtemp(prefix="moai_vocab_")
        self.servers:list = []

    def tearDown(self):
        for server in self.servers:
            server.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def profile_with_vocab(self, table:dict):
        path = os.path.join(self.temp_dir, "vocab.json")
        with open(path, "w", encoding="utf-8") as vocab_file:
            json.dump(table, vocab_file)
        return load_profile({"MODELS": {"LLM_BACKEND": "vllm"}, "BACKENDS": {"vllm": {"VOCAB_PATH": path}}})

    def start_server(self, **options) -> FakeLlmServer:
        server = FakeLlmServer(models=["/models/Qwen3.5-4B", "mc"], **options).start()
        self.servers.append(server)
        return server

    def test_mismatch_blocks_classify(self):   # T006 : 다른 번호 → MODEL_ERROR 로 막을 5005
        server = self.start_server(token_table={"A": 32, " A": 362, "B": 77, " B": 425, "C": 34, " C": 356})
        classifier = LlmClassifier(policy=self.policy, base_url=server.base_url, model="mc", top_logprobs=20,
                                   profile=self.profile_with_vocab(MATCHING_VOCAB))
        self.assertEqual(classifier.backend_status, "blocked")
        result, error = classifier.classify("사내 체육대회 안내")
        self.assertEqual(error, ERROR_BACKEND_CHECK)
        self.assertEqual(result, {})
        self.assertEqual(server.bodies("/v1/chat/completions"), [])   # 판정 요청은 아예 안 감

    def test_match_uses_local_bias(self):
        server = self.start_server()
        classifier = LlmClassifier(policy=self.policy, base_url=server.base_url, model="mc", top_logprobs=20,
                                   profile=self.profile_with_vocab(MATCHING_VOCAB))
        self.assertEqual(classifier.backend_status, "ok")
        result, error = classifier.classify("사내 체육대회 안내")
        self.assertEqual(error, 0)
        self.assertEqual(result["code"], "O")
        self.assertEqual(sorted(server.bodies("/v1/chat/completions")[-1]["logit_bias"].keys()),
                         sorted(["32", "362", "33", "425", "34", "356"]))

    def test_no_local_vocab_uses_server_ids(self):   # vllm 기본 : LLM_MODEL='mc' 라 HF 캐시 vocab 없음 → 서버 번호로 bias
        server = self.start_server()
        classifier = LlmClassifier(policy=self.policy, base_url=server.base_url, model="mc", top_logprobs=20,
                                   profile=load_profile({"MODELS": {"LLM_BACKEND": "vllm"}}))
        self.assertEqual(classifier.backend_status, "ok")
        self.assertEqual(sorted(classifier.bias.keys()), [32, 33, 34, 356, 362, 425])

    def test_server_up_later_rechecks(self):   # 시작 때 서버 꺼짐 → 'unchecked' → 첫 판정 때 다시 대조
        server = self.start_server()
        real_url = server.base_url
        classifier = LlmClassifier(policy=self.policy, base_url=closed_port_url(), model="mc", top_logprobs=20,
                                   profile=load_profile({"MODELS": {"LLM_BACKEND": "vllm"}}))
        self.assertEqual(classifier.backend_status, "unchecked")
        classifier.base_url = real_url   # 서버가 그 주소에 떴다고 침
        result, error = classifier.classify("○○사단 작전 계획")
        self.assertEqual(error, 0)
        self.assertEqual(result["code"], "C")
        self.assertEqual(classifier.backend_status, "ok")

    def test_server_down_is_request_error(self):   # 계속 꺼져 있으면 예전처럼 5001 (막지 않고 요청 실패)
        classifier = LlmClassifier(policy=self.policy, base_url=closed_port_url(), model="mc", top_logprobs=20,
                                   profile=load_profile({"MODELS": {"LLM_BACKEND": "vllm"}}))
        _, error = classifier.classify("글")
        self.assertEqual(error, 5001)

    def test_vllm_requires_model_name(self):   # 엣지 : vllm 인데 LLM_MODEL 비면 원본으로 조용히 판정하지 않게 시작 실패
        with self.assertRaises(ValueError):
            LlmClassifier(policy=self.policy, base_url="http://127.0.0.1:1", model=None,
                          profile=load_profile({"MODELS": {"LLM_BACKEND": "vllm"}}))

    def test_mlx_profile_does_not_touch_tokenize(self):   # mlx 는 /tokenize 를 부르지 않음 (예전 동작)
        server = self.start_server()
        classifier = LlmClassifier(policy=self.policy, base_url=server.base_url, model="mc", top_logprobs=11,
                                   profile=load_profile({}))
        classifier.classify("글")
        self.assertEqual(server.bodies("/tokenize"), [])
        self.assertEqual(classifier.backend_status, "ok")
#######################################################################################################


if __name__ == "__main__":
    unittest.main()
