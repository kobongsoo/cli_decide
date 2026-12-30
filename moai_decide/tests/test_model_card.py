#----------------------------------------------------------------------
# MD-025 시험 — AI 모델 카드 · 데이터 처리 고지 (GET /models/card, src/server/model_card.py)
# - 실행 : cd moai_decide && python3 -m unittest tests.test_model_card -v
# - 모델 서버 없이 돈다 (가짜 분류기 상태, 모델 서버 응답 확인 함수도 가짜로 바꿈 — 8082 · 8085 를 부르지 않음)
#----------------------------------------------------------------------
# 시험하는 것 :
#   T004  YAML 로드 — 필수 키 · kind 허용값 · 깨진 파일 · 없는 파일은 경고만
#   T006  build_card — 필수 절 7개, 모델 지문 · 정책 지문이 /policy/version 과 같음 (FR-001 · 002 · 008, SC-001 · 003)
#   T008  HTML 외부 자원 없음 · 모든 값 escape, Markdown, 모의 수치 표시 (FR-004 · 007)
#   T010  GET /models/card — format 검사 400 · 꺼짐 503 · model_card.yaml 은 등록 안 된 정책 파일 경고에서 빠짐
#   T011  주소 설정 3종(localhost · 사설 · 공인) → 구분 · 고지 문구 · 경고, 사용자 정보 · 쿼리 제거 (FR-003 · 006, SC-002)
#   T013  수치 3개(맞음 · 구절 없음 · 파일 없음) → 경고 2, 보고서가 YAML 보다 새것 · 더 새 판 경고 (FR-005)
#   T015  결과 저장소 models 기록 → 지문별 처음 · 마지막 날
#   실제 config/model_card.yaml 의 수치가 실제 doc/ 보고서에 모두 있는지
#----------------------------------------------------------------------

import copy
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.policy.policy_version import PolicyRegistry   # noqa: E402
from src.server.model_card import (load_card_source, build_card, render_html, render_md, scan_outbound,   # noqa: E402
                                   classify_host, split_host, check_evidence, make_data_handling, build_history,
                                   resolve_report_file, KIND_LABELS)

LORA_LABEL = "qwen35-4b-mc-lora@3f9a21c0b4de"

# 시험용 보고서 (구절 검사 대상)
REPORT_TEXT = """# 시험 평가 보고서

## 한 줄 결론

호수 정답이 있는 342건 중 **295건(86%)** 에서 1위 호수가 맞았습니다.
일부러 틀린 행은 **5/5 검출 · 오탐 0/15** 였다.
"""


def write_text(path:str, text:str) -> str:
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write(text)
    return path


#------------------------------------------------------------------
# 시험용 카드 원본 YAML (수치 3개 : 맞음 · 구절 없음 · 파일 없음)
#------------------------------------------------------------------
def card_yaml(report_name:str) -> str:
    return f"""
CARD_TITLE: "시험 모델 카드"
INTENDED_USE: "시험 용도"
LEGAL_REVIEWED: false
TRAINING_DATA:
  - {{model: "C/S/O LoRA", source: "합성 문서", customer_data: false}}
EVALUATIONS:
  - name: "세부 호수 정답률"
    model: "vlm"
    value: "295건(86%)"
    kind: "합성셋"
    report: "{report_name}"
    quote: "호수 정답이 있는 342건 중 295건(86%) 에서 1위 호수가 맞았습니다."
  - name: "틀린 구절"
    model: "llm"
    value: "99%"
    kind: "실측"
    report: "{report_name}"
    quote: "정답률 99% 를 달성했다"
  - name: "없는 보고서"
    model: "llm"
    value: "5/5"
    kind: "모의"
    report: "없는보고서_20261201.md"
    quote: "5/5 검출"
LIMITATIONS:
  - "시험 한계"
DATA_HANDLING:
  local_text: "분류할 문서 글 · 이미지를 이 서버 밖으로 보내지 않음"
  no_training_on_customer_data: true
"""


#------------------------------------------------------------------
# 가짜 서버 상태 (GET /models · _current_models · 정책 등록부 흉내)
#------------------------------------------------------------------
def fake_state(registry:PolicyRegistry, current_models:dict) -> dict:
    return {
        "models": [
            {"role": "llm", "name": "Qwen3.5-4B + C/S/O LoRA", "base_url": "http://user:pw@localhost:8082/v1?token=abc",
             "loaded": True, "check": "ok", "check_message": "", "backend": "mlx"},
            {"role": "vlm", "name": "Qwen4.0", "base_url": "http://localhost:8085", "loaded": False, "check": "",
             "check_message": "", "backend": ""},
            {"role": "stt", "name": "whisper-large-v3-turbo", "base_url": "", "loaded": False, "check": "",
             "check_message": "", "backend": ""},
        ],
        "current_models": current_models,
        "policy": registry.snapshot(),
        "engine_version": "moai_decide 0.2.0",
        "adapter_path": "/models/qwen35-4b-mc-lora",
    }


#######################################################################################################
# T004 · T005 YAML 로드
#######################################################################################################
class LoadSourceTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_card_load_")

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_missing_file_warns_only(self):
        source, warnings = load_card_source(path=os.path.join(self.temp_dir, "없음.yaml"))
        self.assertEqual(source, {})
        self.assertEqual(len(warnings), 1)
        self.assertIn("없음", warnings[0])

    def test_broken_yaml_warns_only(self):
        path = write_text(os.path.join(self.temp_dir, "model_card.yaml"), "EVALUATIONS: [\n  - {name: 깨짐\n")
        source, warnings = load_card_source(path=path)
        self.assertEqual(source, {})
        self.assertIn("읽지 못함", warnings[0])

    def test_required_keys_and_kind(self):
        path = write_text(os.path.join(self.temp_dir, "model_card.yaml"), """
EVALUATIONS:
  - {name: "종류 틀림", value: "1", kind: "추정", report: "a.md", quote: "1"}
  - {name: "구절 없음", value: "2", kind: "실측", report: "a.md"}
TRAINING_DATA: []
LIMITATIONS: []
DATA_HANDLING: {}
""")
        source, warnings = load_card_source(path=path)
        joined = "\n".join(warnings)
        self.assertIn("'추정' 는 허용값이 아님", joined)
        self.assertIn("필수 키 없음: quote", joined)
        self.assertFalse(source["EVALUATIONS"][0]["_format_ok"])
        self.assertFalse(source["EVALUATIONS"][1]["_format_ok"])

    def test_missing_sections_get_defaults(self):
        path = write_text(os.path.join(self.temp_dir, "model_card.yaml"), "CARD_TITLE: 제목만\n")
        source, warnings = load_card_source(path=path)
        self.assertEqual(source["EVALUATIONS"], [])
        self.assertEqual(source["DATA_HANDLING"], {})
        self.assertEqual(len(warnings), 4)   # EVALUATIONS · TRAINING_DATA · LIMITATIONS · DATA_HANDLING


#######################################################################################################
# T006 · T008 · T013 카드 만들기 · 출력 · 근거 검사
#######################################################################################################
class BuildCardTest(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp(prefix="moai_card_build_")
        self.root_dir = os.path.join(self.temp_dir, "moai_decide")
        self.doc_dir = os.path.join(self.temp_dir, "doc")
        os.makedirs(os.path.join(self.root_dir, "config"))
        os.makedirs(self.doc_dir)
        self.report_name = "시험_평가보고서_20261215.md"
        self.report_path = write_text(os.path.join(self.doc_dir, self.report_name), REPORT_TEXT)
        self.source_path = write_text(os.path.join(self.root_dir, "config", "model_card.yaml"), card_yaml(self.report_name))
        # 보고서보다 YAML 을 나중 시각으로 (낡은 수치 경고가 섞이지 않게)
        old_time = time.time() - 3600
        os.utime(self.report_path, (old_time, old_time))

        self.registry = PolicyRegistry()
        cso_path = write_text(os.path.join(self.temp_dir, "cso_policy.yaml"), "GRADES: [C, S, O]\n")
        self.registry.register_file(name="cso_policy", path=cso_path)
        self.current_models = {"llm": "Qwen3.5-4B-MLX-4bit", "lora": LORA_LABEL, "vlm": "qwen4-35b-a3b-reap25-ssd"}
        self.settings = {"MODELS": {"LLM_BASE_URL": "http://localhost:8082", "VLM_BASE_URL": "http://127.0.0.1:8085"},
                         "SERVER": {"HOST": "0.0.0.0", "PORT": 9100},
                         "MODEL_CARD": {"DOC_DIR": "../doc", "SERVER_NAME": "test-server"}}

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def make_card(self, state:dict = None) -> dict:
        if state is None:
            state = fake_state(registry=self.registry, current_models=self.current_models)
        source, source_warnings = load_card_source(path=self.source_path)
        return build_card(state=state, source=source, source_warnings=source_warnings, settings=self.settings,
                          root_dir=self.root_dir, source_path=self.source_path)

    #------------------------------------------------------------------
    # T006 : 필수 절 7개 + 생성 정보 (FR-001 · 008)
    #------------------------------------------------------------------
    def test_required_sections(self):
        card = self.make_card()
        for key in ["models", "policy_version", "engine_version", "evaluations", "training_data", "data_handling",
                    "generated_at"]:
            self.assertIn(key, card)
        self.assertEqual(card["card_format"], 1)
        self.assertEqual(card["server_name"], "test-server")
        self.assertEqual(card["engine_version"], "moai_decide 0.2.0")
        self.assertLess(card["elapsed_ms"], 1000)   # SC-003

    #------------------------------------------------------------------
    # T006 : 지문은 상태 값 그대로 (FR-002, SC-001), LoRA 줄 · 서버 꺼짐 · 평가 수치 없음
    #------------------------------------------------------------------
    def test_fingerprints_and_rows(self):
        card = self.make_card()
        self.assertEqual(card["models_fingerprint"], self.current_models)
        self.assertEqual(card["policy_version"], self.registry.version)
        rows = {row["role"]: row for row in card["models"]}   # 역할 → 줄
        self.assertEqual(rows["lora"]["fingerprint"], LORA_LABEL)
        self.assertEqual(rows["llm"]["fingerprint"], "Qwen3.5-4B-MLX-4bit")
        self.assertIn("서버 응답 없음", rows["vlm"]["status"])        # 꺼진 서버
        self.assertEqual(rows["stt"]["evaluation_note"], "평가 수치 없음")   # 지어내지 않음
        self.assertEqual(rows["llm"]["base_url"], "http://localhost:8082")   # 사용자 정보 · 경로 · 쿼리 제거 (FR-006)

    def test_lora_unreadable_marked(self):   # Edge : 어댑터 파일 없음 → '확인 불가'
        models_without_lora = {"llm": "Qwen3.5-4B-MLX-4bit", "vlm": "qwen4-35b-a3b-reap25-ssd"}
        card = self.make_card(state=fake_state(registry=self.registry, current_models=models_without_lora))
        rows = {row["role"]: row for row in card["models"]}
        self.assertEqual(rows["lora"]["fingerprint"], "확인 불가")
        self.assertTrue(any("LoRA 어댑터 지문 확인 불가" in warning for warning in card["warnings"]))

    #------------------------------------------------------------------
    # T013 : 수치 3개 (맞음 · 구절 없음 · 파일 없음) → 경고 2 (FR-005)
    #------------------------------------------------------------------
    def test_evidence_three_items(self):
        card = self.make_card()
        evaluations = card["evaluations"]
        self.assertTrue(evaluations[0]["verified"])
        self.assertFalse(evaluations[1]["verified"])
        self.assertFalse(evaluations[2]["verified"])
        evaluation_warnings = [warning for warning in card["warnings"] if warning.startswith("평가 수치")]
        self.assertEqual(len(evaluation_warnings), 2)
        self.assertIn("원문 구절이 보고서에 없음", evaluation_warnings[0])
        self.assertIn("보고서 파일 없음", evaluation_warnings[1])

    def test_report_newer_than_yaml_warns(self):
        new_time = time.time() + 60
        os.utime(self.report_path, (new_time, new_time))
        card = self.make_card()
        self.assertIn("보고서가 YAML 보다 나중에 바뀜", " ".join(card["evaluations"][0]["warnings"]))

    def test_value_not_in_quote_warns(self):
        evaluations = [{"name": "값 틀림", "value": "87%", "kind": "실측", "report": self.report_name,
                        "quote": "호수 정답이 있는 342건 중 295건(86%) 에서"}]
        checked, warnings = check_evidence(evaluations=evaluations, doc_dir=self.doc_dir)
        self.assertFalse(checked[0]["verified"])
        self.assertIn("값 '87%' 이 원문 구절 안에 없음", warnings[0])

    def test_report_versions(self):   # Edge : 같은 보고서 여러 판 → 이름 없이 적으면 가장 늦은 판, 옛 판을 적으면 경고
        write_text(os.path.join(self.doc_dir, "시험_평가보고서_20261220.md"), REPORT_TEXT)
        latest_path, problem, _newer = resolve_report_file(doc_dir=self.doc_dir, report_name="시험_평가보고서")
        self.assertEqual(problem, "")
        self.assertTrue(latest_path.endswith("_20261220.md"))
        _path, _problem, newer_name = resolve_report_file(doc_dir=self.doc_dir, report_name=self.report_name)
        self.assertEqual(newer_name, "시험_평가보고서_20261220.md")

    def test_report_path_rejected(self):   # 파일 이름만 받음 (보고서 폴더 밖을 읽지 않음)
        for bad_name in ["../settings.yaml", "/etc/passwd", "sub/a.md", ".."]:
            report_path, problem, _newer = resolve_report_file(doc_dir=self.doc_dir, report_name=bad_name)
            self.assertEqual(report_path, "")
            self.assertTrue(problem)

    #------------------------------------------------------------------
    # T008 : 모의 수치 표시 · HTML 외부 자원 없음 · escape · Markdown (FR-004 · 007)
    #------------------------------------------------------------------
    def test_mock_kind_label(self):
        card = self.make_card()
        self.assertEqual(card["evaluations"][2]["kind_label"], "모의 값(실측 아님)")
        self.assertEqual(KIND_LABELS["모의"], "모의 값(실측 아님)")
        self.assertIn("모의 값(실측 아님)", render_html(card=card))
        self.assertIn("모의 값(실측 아님)", render_md(card=card))

    def test_html_self_contained_and_escaped(self):
        write_text(self.source_path, card_yaml(self.report_name).replace('CARD_TITLE: "시험 모델 카드"',
                                                                         'CARD_TITLE: "<script>alert(1)</script>"'))
        card = self.make_card()
        html_text = render_html(card=card)
        self.assertTrue(html_text.startswith("<!DOCTYPE html>"))
        self.assertNotIn("<script", html_text)
        self.assertIn("&lt;script&gt;", html_text)
        lowered = html_text.lower()
        for external_marker in ["<link", "src=", "href=", "@import", "url("]:
            self.assertNotIn(external_marker, lowered)
        self.assertIn("법무 검토 전", html_text)   # Clarifications 질문 2

    def test_markdown(self):
        card = self.make_card()
        md_text = render_md(card=card)
        self.assertTrue(md_text.startswith("# 시험 모델 카드"))
        self.assertIn("## 6. 데이터 처리 (법무 검토 전)", md_text)
        self.assertIn(LORA_LABEL, md_text)


#######################################################################################################
# T011 · T012 나가는 주소 점검
#######################################################################################################
class OutboundTest(unittest.TestCase):

    def handling(self, settings:dict):
        outbound = scan_outbound(settings=settings)
        data_handling, warnings = make_data_handling(outbound=outbound, data_handling_source={
            "no_training_on_customer_data": True}, legal_mark="법무 검토 전")
        return outbound, data_handling, warnings

    def test_all_localhost(self):   # US2 수용 1
        settings = {"MODELS": {"LLM_BASE_URL": "http://localhost:8082", "VLM_BASE_URL": "http://127.0.0.1:8085"},
                    "SERVER": {"HOST": "0.0.0.0"}, "ASYNC": {"CALLBACK_ALLOW_HOSTS": []}}
        outbound, data_handling, warnings = self.handling(settings)
        self.assertEqual(len(outbound), 2)   # SERVER.HOST 는 받는 주소라 뺌
        self.assertTrue(data_handling["statement_auto"])
        self.assertEqual(data_handling["statement"],
                         "분류할 문서 글 · 이미지를 이 서버 밖으로 보내지 않음(설정 점검: 주소 2개 모두 이 컴퓨터)")
        self.assertEqual(warnings, [])

    def test_private_vlm(self):   # US2 수용 2
        settings = {"MODELS": {"LLM_BASE_URL": "http://localhost:8082", "VLM_BASE_URL": "http://10.0.0.5:8085"}}
        outbound, data_handling, warnings = self.handling(settings)
        scopes = {entry["key"]: entry["scope"] for entry in outbound}
        self.assertEqual(scopes["MODELS.VLM_BASE_URL"], "private")
        self.assertTrue(data_handling["statement_auto"])
        self.assertIn("기관 내부망 서버로만 보냄(10.0.0.5)", data_handling["statement"])
        self.assertEqual(warnings, [])

    def test_public_callback(self):   # US2 수용 3
        settings = {"MODELS": {"LLM_BASE_URL": "http://localhost:8082"},
                    "ASYNC": {"CALLBACK_ALLOW_HOSTS": ["dms.example.com", "10.0.0.7"]}}
        outbound, data_handling, warnings = self.handling(settings)
        self.assertFalse(data_handling["statement_auto"])
        self.assertNotIn("보내지 않음", data_handling["statement"])
        self.assertEqual(len(warnings), 1)
        self.assertIn("외부 주소 있음: ASYNC.CALLBACK_ALLOW_HOSTS[0]=dms.example.com", warnings[0])

    def test_secret_parts_removed(self):   # FR-006
        host, safe_url = split_host(raw_value="https://admin:secret@hooks.example.com:8443/path/token123?key=abc#frag")
        self.assertEqual(host, "hooks.example.com")
        self.assertEqual(safe_url, "https://hooks.example.com:8443")
        outbound = scan_outbound(settings={"X": {"WEBHOOK_URL": "https://admin:secret@hooks.example.com/t?key=abc"}})
        dumped = json.dumps(outbound)
        for secret_part in ["admin", "secret", "key=abc", "/t"]:
            self.assertNotIn(secret_part, dumped)

    # [bong][2026-12-23] MD-029 : 'env:이름' 주소는 환경변수의 실제 값으로 점검, 없으면 건너뜀
    def test_env_address(self):
        settings = {"MCP": {"MOAI_URL": "env:MOAI_TEST_CARD_URL"}}
        os.environ.pop("MOAI_TEST_CARD_URL", None)
        self.assertEqual(scan_outbound(settings=settings), [])
        os.environ["MOAI_TEST_CARD_URL"] = "http://8.8.8.8:9100"
        try:
            self.assertEqual(scan_outbound(settings=settings)[0]["scope"], "public")
        finally:
            os.environ.pop("MOAI_TEST_CARD_URL", None)

    def test_scan_rules(self):   # 키 이름 고정 없이 *_URL · '://' 값 · *_HOSTS 목록, 숫자 · 불 값은 무시
        settings = {"A": {"STT_URL": "stt.local:9000", "NOTE": "see http://8.8.8.8/x 참고", "BLOCK_PRIVATE_URLS": True,
                          "URL_HEAD_TIMEOUT_SEC": 3, "NESTED": [{"EMBED_URL": "http://[::1]:7000"}]},
                    "MODEL_CARD": {"PRIVATE_HOST_SUFFIXES": ["http://ignored.example.com"]}}
        outbound = scan_outbound(settings=settings)
        found = {entry["key"]: entry["scope"] for entry in outbound}
        self.assertEqual(found, {"A.STT_URL": "private", "A.NOTE": "public", "A.NESTED[0].EMBED_URL": "loopback"})

    def test_classify_host(self):
        expected = {"localhost": "loopback", "api.localhost": "loopback", "127.0.0.2": "loopback", "::1": "loopback",
                    "0.0.0.0": "loopback", "10.1.2.3": "private", "172.16.0.1": "private", "192.168.1.9": "private",
                    "fd00::1": "private", "gpu-srv": "private", "dms.local": "private", "8.8.8.8": "public",
                    "api.openai.com": "public", "172.32.0.1": "public"}
        for host, scope in expected.items():
            with self.subTest(host=host):
                self.assertEqual(classify_host(host=host), scope)
        self.assertEqual(classify_host(host="dms.corp.example.kr", extra_private_suffixes=["corp.example.kr"]), "private")


#######################################################################################################
# T015 갱신 이력
#######################################################################################################
class HistoryTest(unittest.TestCase):

    def setUp(self):
        import src.server.result_store as store_module
        self.temp_dir = tempfile.mkdtemp(prefix="moai_card_history_")
        self.store = store_module.ResultStore(db_path=os.path.join(self.temp_dir, "results.db"))

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def insert(self, request_id:str, created_at:str, models, status:str = "success"):
        conn = sqlite3.connect(self.store.db_path)
        models_text = json.dumps(models, sort_keys=True) if models is not None else None
        conn.execute("INSERT INTO classify_results (request_id, source_type, input_path, status, created_at, models_json) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (request_id, "document", "/a.txt", status, created_at, models_text))
        conn.commit()
        conn.close()

    def test_first_and_last_seen(self):
        old_models = {"llm": "Qwen3.5-4B-MLX-4bit", "lora": "qwen35-4b-mc-lora@aaaaaaaaaaaa"}
        new_models = {"llm": "Qwen3.5-4B-MLX-4bit", "lora": LORA_LABEL}
        self.insert("r1", "2026-12-10T09:00:00", old_models)
        self.insert("r2", "2026-12-12T09:00:00", old_models)
        self.insert("r3", "2026-12-15T09:00:00", new_models)
        self.insert("r4", "2026-12-16T09:00:00", {"vlm": "qwen4-35b-a3b-reap25-ssd"})
        self.insert("r5", "2026-12-17T09:00:00", new_models, status="error")   # 실패 결과는 셈에서 뺌
        self.insert("r6", "2026-12-18T09:00:00", None)                         # 옛 결과 (기록 없음)

        rows = self.store.get_model_history()
        history = build_history(model_rows=rows, current_models=new_models)
        by_value = {(entry["role"], entry["value"]): entry for entry in history}
        llm_entry = by_value[("llm", "Qwen3.5-4B-MLX-4bit")]
        self.assertEqual(llm_entry["first_seen"], "2026-12-10T09:00:00")
        self.assertEqual(llm_entry["last_seen"], "2026-12-15T09:00:00")
        self.assertEqual(llm_entry["result_count"], 3)
        old_lora = by_value[("lora", "qwen35-4b-mc-lora@aaaaaaaaaaaa")]
        self.assertEqual((old_lora["first_seen"], old_lora["last_seen"], old_lora["current"]),
                         ("2026-12-10T09:00:00", "2026-12-12T09:00:00", False))
        new_lora = by_value[("lora", LORA_LABEL)]
        self.assertEqual((new_lora["first_seen"], new_lora["current"]), ("2026-12-15T09:00:00", True))
        self.assertEqual(history[0]["first_seen"], "2026-12-10T09:00:00")   # 처음 나온 순


#######################################################################################################
# T010 서버 흐름 (라우트 함수를 직접 부름 — httpx 가 없어 TestClient 대신)
#######################################################################################################
class FakeLlmClassifier:
    model = "Qwen3.5-4B-MLX-4bit"


class ServerRouteTest(unittest.TestCase):

    def setUp(self):
        import src.server.app as app_module
        import src.server.result_store as store_module
        self.app = app_module
        self.store_module = store_module
        self.temp_dir = os.path.realpath(tempfile.mkdtemp(prefix="moai_card_route_"))

        # 카드 원본 · 보고서 (임시 폴더)
        doc_dir = os.path.join(self.temp_dir, "doc")
        os.makedirs(doc_dir)
        report_name = "시험_평가보고서_20261215.md"
        report_path = write_text(os.path.join(doc_dir, report_name), REPORT_TEXT)
        old_time = time.time() - 3600
        os.utime(report_path, (old_time, old_time))
        self.card_path = write_text(os.path.join(self.temp_dir, "model_card.yaml"), card_yaml(report_name))

        # 설정 사본
        self.saved_loader = app_module._load_settings
        self.settings = copy.deepcopy(self.saved_loader())
        self.settings["MODEL_CARD"] = {"ENABLED": True, "FILE": self.card_path, "DOC_DIR": doc_dir,
                                       "FORMATS": ["json", "html", "md"], "SERVER_NAME": "route-test"}
        self.settings["MODELS"]["LLM_ADAPTER_PATH"] = ""
        app_module._load_settings = lambda: self.settings

        # 가짜 분류기 · 등록부 · 임시 DB · 모델 서버 응답 확인 가짜 (8082 · 8085 를 부르지 않음)
        self.saved_registry = app_module._g_policy_registry
        self.saved_lora = app_module._g_lora_label
        self.saved_classifier = app_module._g_classifier
        self.saved_vlm = app_module._g_vlm_classifier
        self.saved_store = store_module._g_result_store
        self.saved_server_up = app_module._is_model_server_up
        app_module._g_policy_registry = PolicyRegistry()
        cso_path = write_text(os.path.join(self.temp_dir, "cso_policy.yaml"), "GRADES: [C, S, O]\n")
        app_module._g_policy_registry.register_file(name="cso_policy", path=cso_path)
        app_module._g_lora_label = LORA_LABEL
        app_module._g_classifier = FakeLlmClassifier()
        app_module._g_vlm_classifier = None
        app_module._is_model_server_up = lambda base_url, timeout=2.0: base_url.endswith(":8082")
        store_module._g_result_store = store_module.ResultStore(db_path=os.path.join(self.temp_dir, "results.db"))

        # 라우트 함수 찾기
        self.endpoint = None
        for route in app_module.app.routes:
            if getattr(route, "path", "") == "/models/card":
                self.endpoint = route.endpoint

    def tearDown(self):
        self.app._load_settings = self.saved_loader
        self.app._g_policy_registry = self.saved_registry
        self.app._g_lora_label = self.saved_lora
        self.app._g_classifier = self.saved_classifier
        self.app._g_vlm_classifier = self.saved_vlm
        self.app._is_model_server_up = self.saved_server_up
        self.store_module._g_result_store = self.saved_store
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_json_matches_policy_version(self):   # SC-001
        self.assertIsNotNone(self.endpoint)
        start_time = time.time()
        card = self.endpoint(format="json")
        elapsed = time.time() - start_time
        version_info = self.app.get_policy_version()
        self.assertEqual(card.models_fingerprint, version_info["models"])
        self.assertEqual(card.policy_version, version_info["policy_version"])
        self.assertEqual(card.engine_version, version_info["engine_version"])
        self.assertEqual(card.server_name, "route-test")
        rows = {row["role"]: row for row in card.models}
        self.assertTrue(rows["llm"]["loaded"])
        self.assertEqual(rows["lora"]["fingerprint"], LORA_LABEL)
        self.assertIn("서버 응답 없음", rows["vlm"]["status"])
        self.assertLess(elapsed, 1.0)   # SC-003 (모델 호출 없음)

    def test_html_and_md(self):
        html_response = self.endpoint(format="html")
        self.assertEqual(html_response.media_type, "text/html; charset=utf-8")
        self.assertIn("inline; filename=\"model_card_", html_response.headers["content-disposition"])
        self.assertIn("모의 값(실측 아님)", html_response.body.decode("utf-8"))
        md_response = self.endpoint(format="md")
        self.assertTrue(md_response.body.decode("utf-8").startswith("# 시험 모델 카드"))

    def test_bad_format_and_disabled(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as bad_format:
            self.endpoint(format="pdf")
        self.assertEqual(bad_format.exception.status_code, 400)
        self.settings["MODEL_CARD"]["ENABLED"] = False
        with self.assertRaises(HTTPException) as disabled:
            self.endpoint(format="json")
        self.assertEqual(disabled.exception.status_code, 503)

    def test_model_card_yaml_not_policy_file(self):   # 판정 기준이 아니므로 '등록 안 된 정책 파일' 경고에서 빠짐
        config_dir = os.path.join(ROOT_DIR, "config")
        unregistered_names = [os.path.basename(path) for path in self.app._unregistered_policy_files()]
        self.assertTrue(os.path.isfile(os.path.join(config_dir, "model_card.yaml")))
        self.assertNotIn("model_card.yaml", unregistered_names)


#######################################################################################################
# 실제 config/model_card.yaml 의 수치가 실제 doc/ 보고서에 모두 있는지 (보고서가 없는 배포 폴더면 건너뜀)
#######################################################################################################
class RealCardSourceTest(unittest.TestCase):

    def test_report_in_spec_folder(self):   # 스펙 폴더로 옮긴 보고서도 찾고, 이름이 스펙 모양이 아닌 폴더는 보지 않음
        with tempfile.TemporaryDirectory() as base:
            for folder, name in (("doc", "가_평가보고서_20260101.md"), ("specs/MD-001-a", "나_평가보고서_20260101.md"),
                                 ("specs/MD-002-b", "나_평가보고서_20260201.md"), ("specs/wiki", "다_평가보고서_20260101.md")):
                os.makedirs(os.path.join(base, folder), exist_ok=True)
                open(os.path.join(base, folder, name), "w").close()
            doc_dir = os.path.join(base, "doc")
            path, problem, newer_name = resolve_report_file(doc_dir, "나_평가보고서_20260101.md")
            self.assertEqual((os.path.join(base, "specs/MD-001-a", "나_평가보고서_20260101.md"), "", "나_평가보고서_20260201.md"), (path, problem, newer_name))
            self.assertTrue(resolve_report_file(doc_dir, "나_평가보고서")[0].endswith("20260201.md"))
            self.assertTrue(resolve_report_file(doc_dir, "다_평가보고서_20260101.md")[1])
            self.assertTrue(resolve_report_file(doc_dir, "가_평가보고서_20260101.md")[0])

    def test_real_card_evidence(self):
        source_path = os.path.join(ROOT_DIR, "config", "model_card.yaml")
        doc_dir = os.path.normpath(os.path.join(ROOT_DIR, "..", "doc"))
        if not os.path.isdir(doc_dir):
            self.skipTest("doc 폴더 없음")
        source, source_warnings = load_card_source(path=source_path)
        self.assertEqual(source_warnings, [])
        checked, warnings = check_evidence(evaluations=source["EVALUATIONS"], doc_dir=doc_dir)   # 수정 시각 비교는 빼고
        self.assertEqual(warnings, [])
        self.assertGreater(len(checked), 0)
        self.assertFalse(source.get("LEGAL_REVIEWED"))   # 법무 검토 전까지 false (Clarifications 질문 2)


if __name__ == "__main__":
    unittest.main()
