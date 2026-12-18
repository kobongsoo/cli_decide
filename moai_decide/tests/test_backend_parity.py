#----------------------------------------------------------------------
# moai_decide 백엔드 일치 시험 도구 시험 (MD-019 T013) — 가짜 서버 두 대로 tools/backend_parity.py 를 끝까지 돌려 봄
# - 설치 : 없음
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_backend_parity -v
# - 출처 : specs/MD-019-inference-backend-vllm (US2 수락 1 · 2, FR-006)
#----------------------------------------------------------------------
# 확인하는 것 :
#   CompareTest — 일치율 · 평균 절대 차이 · C 불일치 표시 · 트리아지 갈림 · 오류 제외 · 정확도 (순수 계산)
#   SamplesTest — .jsonl · 폴더(.txt) 읽기, 빈 글 건너뜀
#   RunTest     — 가짜 MLX · vLLM 서버로 main() 실행 → 보고서 .md · .json, 한쪽 서버 꺼짐 → 종료 코드 2 + 어느 쪽인지
#----------------------------------------------------------------------

import contextlib
import io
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
sys.path.insert(0, os.path.join(ROOT_DIR, "tools"))

import backend_parity                                    # noqa: E402
from fake_llm_server import FakeLlmServer, default_answer   # noqa: E402


#------------------------------------------------------------------
# 시험용 판정 행 하나 만들기
#------------------------------------------------------------------
def make_row(code:str, critical:float, secure:float, open_prob:float, error:int=0) -> dict:
    probs = {"critical": critical, "secure": secure, "open": open_prob}
    grade_by_code = {"C": "critical", "S": "secure", "O": "open"}
    return {"code": code, "probs": probs, "confidence": probs[grade_by_code[code]], "error": error}


#######################################################################################################
class CompareTest(unittest.TestCase):

    def test_summary(self):
        samples = [{"id": "d1", "label": "C"}, {"id": "d2", "label": "S"}, {"id": "d3", "label": "O"},
                   {"id": "d4", "label": ""}]
        rows_a = {"d1": make_row("C", 0.95, 0.04, 0.01), "d2": make_row("S", 0.10, 0.85, 0.05),
                  "d3": make_row("O", 0.00, 0.05, 0.95), "d4": make_row("O", 0.0, 0.0, 1.0)}
        rows_b = {"d1": make_row("S", 0.45, 0.50, 0.05), "d2": make_row("S", 0.05, 0.92, 0.03),
                  "d3": make_row("O", 0.00, 0.03, 0.97), "d4": {"error": 5001}}
        report = backend_parity.compare_results(samples=samples, rows_a=rows_a, rows_b=rows_b, auto_confirm=0.9)
        self.assertEqual(report["compared"], 3)
        self.assertEqual(report["agree"], 2)
        self.assertAlmostEqual(report["agree_rate"], 0.6667, places=4)
        self.assertEqual([item["id"] for item in report["mismatches"]], ["d1"])
        self.assertEqual([item["id"] for item in report["c_mismatch"]], ["d1"])     # A=C, B=S → C 불일치
        self.assertEqual(sorted(item["id"] for item in report["triage_flips"]), ["d1", "d2"])   # d2 : 0.85 → 0.92
        self.assertEqual(report["errors"], [{"id": "d4", "error_a": 0, "error_b": 5001}])
        self.assertAlmostEqual(report["mean_abs_diff"]["critical"], round((0.50 + 0.05 + 0.0) / 3, 4))
        self.assertAlmostEqual(report["max_abs_diff"], 0.50)
        self.assertEqual(report["accuracy_a"], 1.0)
        self.assertAlmostEqual(report["accuracy_b"], 0.6667, places=4)
        self.assertEqual(report["below_auto_a"], 1)   # d2 0.85

        markdown = backend_parity.render_markdown(report=report, meta={"a": "mlx", "b": "vllm", "samples": "x",
                                                                       "skipped": [], "date": "2026-12-18"})
        self.assertIn("1위 등급 일치율", markdown)
        self.assertIn("| d1 | C | C | S |", markdown)
        self.assertIn("⚠", markdown)

    def test_empty(self):
        report = backend_parity.compare_results(samples=[], rows_a={}, rows_b={})
        self.assertIsNone(report["agree_rate"])
        self.assertEqual(report["confidence_a"]["n"], 0)
#######################################################################################################


#######################################################################################################
class SamplesTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_parity_samples_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_jsonl_and_folder(self):
        jsonl_path = os.path.join(self.temp_dir, "set.jsonl")
        with open(jsonl_path, "w", encoding="utf-8") as jsonl_file:
            jsonl_file.write(json.dumps({"id": "a", "text": "글", "label": "O"}, ensure_ascii=False) + "\n")
            jsonl_file.write(json.dumps({"id": "b", "text": "  "}) + "\n")
            jsonl_file.write("\n")
        samples, skipped = backend_parity.load_samples(samples_path=jsonl_path)
        self.assertEqual(samples, [{"id": "a", "text": "글", "label": "O"}])
        self.assertEqual(skipped[0]["id"], "b")

        folder = os.path.join(self.temp_dir, "docs")
        os.makedirs(folder)
        with open(os.path.join(folder, "공지.txt"), "w", encoding="utf-8") as text_file:
            text_file.write("체육대회 안내")
        with open(os.path.join(folder, "빈.md"), "w", encoding="utf-8") as text_file:
            text_file.write("")
        samples, skipped = backend_parity.load_samples(samples_path=folder)
        self.assertEqual([sample["id"] for sample in samples], ["공지.txt"])
        self.assertEqual([item["id"] for item in skipped], ["빈.md"])
#######################################################################################################


#######################################################################################################
class RunTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_parity_run_")
        self.samples_path = os.path.join(self.temp_dir, "set.jsonl")
        items = [
            {"id": "C1", "label": "C", "text": "○○사단 작전 계획 — 대공 미사일 진지 좌표"},
            {"id": "S1", "label": "S", "text": "입찰 평가위원회 내부 자료 (낙찰자 결정 전)"},
            {"id": "O1", "label": "O", "text": "사내 체육대회 일정 안내"},
        ]
        with open(self.samples_path, "w", encoding="utf-8") as samples_file:
            for item in items:
                samples_file.write(json.dumps(item, ensure_ascii=False) + "\n")
        self.servers:list = []

    def tearDown(self):
        for server in self.servers:
            server.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def start(self, **options) -> FakeLlmServer:
        server = FakeLlmServer(**options).start()
        self.servers.append(server)
        return server

    def run_main(self, argv:list):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = backend_parity.main(argv)
        return exit_code, output.getvalue()

    def test_two_servers(self):   # US2 수락 1 : 요약표 · 불일치 목록이 보고서로
        # B(vLLM 흉내)는 작전 문서를 S 로 잘못 봄 → C 불일치 1건
        def vllm_answer(input_text:str) -> dict:
            if "작전" in input_text:
                return {"A": 0.40, "B": 0.55, "C": 0.05}
            return default_answer(input_text)

        server_a = self.start(models=["fake-mlx"], tokenize_enabled=False, max_logprobs=11)
        server_b = self.start(models=["/models/Qwen3.5-4B", "mc"], answer_fn=vllm_answer)
        out_path = os.path.join(self.temp_dir, "report", "백엔드일치.md")
        exit_code, output = self.run_main(["--a", server_a.base_url, "--backend-a", "mlx", "--model-a", "fake-mlx",
                                           "--b", server_b.base_url, "--backend-b", "vllm", "--model-b", "mc",
                                           "--samples", self.samples_path, "--out", out_path])
        self.assertEqual(exit_code, 0, output)
        with open(out_path, encoding="utf-8") as report_file:
            markdown = report_file.read()
        self.assertIn("| C1 | C | C | S |", markdown)
        with open(os.path.splitext(out_path)[0] + ".json", encoding="utf-8") as json_file:
            saved = json.load(json_file)
        self.assertEqual(saved["report"]["agree"], 2)
        self.assertEqual(len(saved["report"]["c_mismatch"]), 1)
        # 백엔드별 본문 : A 는 상한 11, B 는 20 · LoRA 이름
        self.assertEqual(server_a.bodies("/v1/chat/completions")[0]["top_logprobs"], 11)
        self.assertEqual(server_b.bodies("/v1/chat/completions")[0]["top_logprobs"], 11)   # settings TOP_LOGPROBS=11 (상한 안)
        self.assertEqual(server_b.bodies("/v1/chat/completions")[0]["model"], "mc")

    def test_server_down(self):   # US2 수락 2 : 어느 서버가 안 되는지 알리고 멈춤
        server_a = self.start(models=["fake-mlx"])
        probe_socket = socket.socket()
        probe_socket.bind(("127.0.0.1", 0))
        closed_url = f"http://127.0.0.1:{probe_socket.getsockname()[1]}"
        probe_socket.close()
        exit_code, output = self.run_main(["--a", server_a.base_url, "--model-a", "fake-mlx", "--b", closed_url,
                                           "--model-b", "mc", "--samples", self.samples_path])
        self.assertEqual(exit_code, backend_parity.EXIT_SERVER_DOWN)
        self.assertIn(f"B 서버({closed_url}) 접속 실패", output)
        self.assertNotIn("A 서버", output)
        self.assertEqual(server_a.bodies("/v1/chat/completions"), [])   # 판정 요청은 보내지 않음

    def test_backend_check_blocks(self):   # B 에 LoRA 이름이 없음 → 종료 코드 3
        server_a = self.start(models=["fake-mlx"])
        server_b = self.start(models=["/models/Qwen3.5-4B"])
        exit_code, output = self.run_main(["--a", server_a.base_url, "--model-a", "fake-mlx", "--b", server_b.base_url,
                                           "--model-b", "mc", "--samples", self.samples_path])
        self.assertEqual(exit_code, backend_parity.EXIT_BACKEND_CHECK)
        self.assertIn("B 백엔드 시작 점검 실패", output)
#######################################################################################################


if __name__ == "__main__":
    unittest.main()
