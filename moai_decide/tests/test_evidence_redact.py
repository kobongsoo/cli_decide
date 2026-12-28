#----------------------------------------------------------------------
# MD-038 판정 근거 가림 시험 — 모델 서버 없이 돈다 (번호 · 이름은 모두 지어낸 값)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_evidence_redact
#----------------------------------------------------------------------

import asyncio
import copy
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.server.app as app_module                                        # noqa: E402
import src.server.callback as callback_module                              # noqa: E402
import src.server.evidence_redact as evidence_redact                       # noqa: E402
from src.classifier.llm_classifier import KEYWORD_LIST                     # noqa: E402
from src.server.evidence_redact import CHANNELS, merge_redact_settings, redact_result   # noqa: E402
from src.server.mcp_server import GuardTools, merge_mcp_settings           # noqa: E402
from src.server.schemas import ClassifyRequest, ClassifyResponse           # noqa: E402
from src.server.security import validate_redact_settings                   # noqa: E402
from tests import test_web_ui                                              # noqa: E402  (진짜 서버를 띄우는 틀)

RRN = "800101-1234567"
NAME = "홍길동"
PHONE = "010-1234-5678"
SECRETS = [RRN, NAME, PHONE, "1234567", "5678"]
EXCERPT = f"성명 | {NAME} | 주민등록번호 {RRN} | 연락처 {PHONE} 문장 속 사람 이몽룡 이야기"


def on(**changes) -> dict:
    return {"EVIDENCE_REDACT": {"ENABLED": True, "HASH_SECRET": "시험용", **changes}}


# 그림 한 장을 판정한 결과 모양
def image_result(code:str = "C") -> dict:
    return {"label": "critical", "code": code, "confidence": 0.91, "probs": {"critical": 0.91, "secure": 0.08, "open": 0.01},
            "rationale": {"primary_reason": f"이미지 분석: {NAME}의 징계 의결서를 찍은 사진",
                          "detail": f"국가안전 등 | C 등급 확률 0.91 | 추출 텍스트: {EXCERPT} | 개인정보 감지로 등급 상향: {NAME} 주민번호 있음 | "
                                    "탐지기 det_007(청룡사업 계획서) 탐지",
                          "policy_item": "1~4", "keywords": ["비밀", "청룡사업"], "estimated_item": "2"},
            "processing": {"policy_version": "sha256:0109876543210", "extracted_text_length": 120},
            "taxonomy_result": {"taxonomy": "custom", "dc_id": "det_007", "path": ["무기", "청룡사업 계획서"],
                                "path_text": "무기 > 청룡사업 계획서", "detector": {"id": "det_007", "name": "청룡사업 계획서"}}}


def as_text(value) -> str:
    return json.dumps(value, ensure_ascii=False)


#######################################################################################################
# 가림 함수 (US1 · US3)
#######################################################################################################
class RedactResultTest(unittest.TestCase):

    def setUp(self):
        patcher = mock.patch("builtins.print")     # 로그에 값이 없는지 보려고 모음
        self.print_mock = patcher.start()
        self.addCleanup(patcher.stop)

    def redact(self, body:dict, channel:str = "response", **changes) -> dict:
        return redact_result(body=body, channel=channel, settings=on(**changes), lexicon=KEYWORD_LIST)

    def assert_clean(self, value, extra:list = None):
        for secret in SECRETS + (extra or []):
            self.assertNotIn(secret, as_text(value))

    def test_off_returns_same_object(self):
        body = image_result()
        for settings in [{}, {"EVIDENCE_REDACT": {"ENABLED": False}}, {"EVIDENCE_REDACT": None}]:
            self.assertIs(body, redact_result(body=body, channel="response", settings=settings))

    def test_critical_is_redacted_and_grade_is_kept(self):
        body = image_result()
        original = copy.deepcopy(body)
        safe = self.redact(body)
        self.assert_clean(safe, ["이몽룡", "청룡사업"])               # 규칙이 못 잡는 문장 속 이름도 발췌째로 사라짐
        self.assertEqual(original, body)                              # 입력(저장할 결과)은 그대로
        for key in ["label", "code", "confidence", "probs"]:
            self.assertEqual(body[key], safe[key])
        for key in ["policy_item", "estimated_item"]:
            self.assertEqual(body["rationale"][key], safe["rationale"][key])
        self.assertEqual(body["processing"], safe["processing"])     # 지문의 숫자를 번호로 잘못 보지 않음
        detail = safe["rationale"]["detail"]
        self.assertIn("추출 텍스트: [인명 1건 · 주민등록번호 1건 · 전화번호 1건 가림]", detail)
        self.assertIn("C 등급 확률 0.91", detail)                     # 까닭은 남음
        self.assertEqual("이미지 분석: [인명]의 징계 의결서를 찍은 사진", safe["rationale"]["primary_reason"])
        self.assertEqual({"applied": True, "reason": "grade"}, {key: safe["rationale"]["redaction"][key] for key in ("applied", "reason")})

    def test_open_grade_text_is_untouched(self):
        body = image_result(code="O")
        safe = self.redact(body)
        self.assertEqual("grade", safe["rationale"].pop("redaction")["reason"])
        self.assertEqual(body, safe)

    # 판정은 S 라도 최종 · 잠정 등급이 C 면 가림
    def test_final_or_provisional_critical(self):
        for key in ["final_grade", "provisional_grade"]:
            self.assert_clean(self.redact({**image_result(code="S"), key: "C"}))

    def test_items_and_hash(self):
        body = image_result()
        body["rationale"]["primary_reason"] = "x"
        body["rationale"]["detail"] = f"추출 텍스트: {RRN} {RRN} 800101 1234567 900101-2345678"
        items = [item for item in self.redact(body)["rationale"]["redacted"] if item["type"] == "rrn"]
        self.assertEqual([3, 1], [item["count"] for item in items])    # 같은 번호 셋(띄어쓰기만 다름)은 해시 하나
        self.assertEqual("그림 속 글", items[0]["where"])
        for item in items:
            self.assertRegex(item["hash"], r"^[0-9a-f]{12}$")
        other = [item for item in self.redact(body, HASH_SECRET="다른값")["rationale"]["redacted"] if item["type"] == "rrn"]
        self.assertNotEqual(items[0]["hash"], other[0]["hash"])        # 비밀값이 섞여 있어 사전 대조로 못 찾음

    def test_where_from_deciding_part(self):
        body = image_result()
        body["rationale"]["detail"] = f"대사: 제 번호는 {PHONE}"
        body["processing"] = {"audio": {"deciding_chunk": {"range": "03:12~03:40"}}}
        body["document"] = {"deciding_chunk": {"index": 2, "page_from": 3, "page_to": 3, "excerpt": f"성명 {NAME}"}}
        safe = self.redact(body)
        self.assert_clean(safe)
        places = {item["where"] for item in safe["rationale"]["redacted"]}
        self.assertLessEqual({"03:12~03:40 구간 대사", "3쪽"}, places)

    # 근거 글은 100 · 200자에서 잘려 번호가 토막 난다
    def test_cut_values(self):
        for tail in ["800101-12", "800101-", "010-1234-5", "110-123-45", "hong@mo"]:
            body = image_result()
            body["rationale"]["detail"] = "추출 텍스트: " + "가" * (199 - len(tail)) + " " + tail
            body["rationale"]["primary_reason"] = "이미지 분석: " + "가" * (99 - len(tail)) + " " + tail
            self.assertNotIn(tail, as_text(self.redact(body)), tail)

    def test_cut_rule_does_not_eat_probability(self):
        body = image_result()
        body["rationale"]["detail"] = "나" * 120 + " 등급 확률 0.9123"
        self.assertIn("0.9123", self.redact(body)["rationale"]["detail"])

    def test_container_children(self):
        child = {"name": "a.png", "path_in_container": "a.png", "code": "C", "primary_reason": f"이미지 분석: 성명 {NAME}",
                 "keywords": ["청룡사업"], "fingerprint": {"id": "fp_1", "name": "청룡사업 원본"}}
        body = {**image_result(), "children": [child]}
        safe = self.redact(body)
        self.assert_clean(safe, ["청룡사업"])
        self.assertEqual("a.png", safe["children"][0]["path_in_container"])
        self.assertEqual(["사용자 정의 낱말"], safe["children"][0]["keywords"])

    def test_cad_titleblock_and_markings(self):
        body = image_result()
        body["rationale"]["detail"] = "표시 신호: 레이어 청룡_비밀구역 (표시 등급 C) | 표제란 판독: 작성자 홍길동 | 도면 글: 청룡 좌표 37.1"
        body["processing"] = {"cad": {"markings": {"keywords_found": [{"word": "비밀", "where": "레이어", "value": "청룡_비밀구역"}],
                                                   "layers_flagged": ["청룡_비밀구역"], "marking_grade": "C"},
                                      "titleblock_reading": {"fields_text": "작성자 홍길동"}}}
        safe = self.redact(body)
        self.assert_clean(safe, ["청룡", "37.1"])
        self.assertIn("표시 등급 C", safe["rationale"]["detail"])

    def test_keyword_modes(self):
        body = image_result()
        self.assertEqual(["비밀", "사용자 정의 낱말"], self.redact(body)["rationale"]["keywords"])
        self.assertEqual(["사전 낱말", "사용자 정의 낱말"], self.redact(body, KEYWORDS="all")["rationale"]["keywords"])
        kept = self.redact(body, KEYWORDS="none")
        self.assertEqual(["비밀", "청룡사업"], kept["rationale"]["keywords"])
        self.assertIn("탐지기 det_007(청룡사업 계획서)", kept["rationale"]["detail"])
        sources = {item.get("source") for item in self.redact(body)["rationale"]["redacted"] if item["type"] == "custom_term"}
        self.assertIn("detector:det_007", sources)

    def test_twice_is_same(self):
        once = self.redact(image_result())
        twice = self.redact(once, channel="mcp")
        self.assertEqual(once["rationale"]["detail"], twice["rationale"]["detail"])
        self.assertEqual(once["rationale"]["redacted"], twice["rationale"]["redacted"])

    # 가리다 실패하면 원문이 나가지 않음 · 로그에도 없음
    def test_failure_gives_fixed_text(self):
        with mock.patch.object(evidence_redact, "find_sensitive", side_effect=ValueError(f"{RRN} 처리 실패")):
            safe = self.redact(image_result())
        self.assert_clean(safe, ["청룡사업"])
        self.assertEqual("근거 가림 실패 — 관리자에게 문의하세요.", safe["rationale"]["primary_reason"])
        self.assertEqual(["C", 0.91], [safe["code"], safe["confidence"]])
        self.assert_clean(str(self.print_mock.call_args_list))

    def test_log_has_counts_only(self):
        items = self.redact(image_result())["rationale"]["redacted"]
        log = str(self.print_mock.call_args_list)
        self.assertIn("rrn=1", log)
        self.assert_clean(log, ["청룡사업"] + [item["hash"] for item in items])


#######################################################################################################
# 설정 (US2 시나리오 4)
#######################################################################################################
class RedactSettingsTest(unittest.TestCase):

    def test_defaults(self):
        redact_settings, errors = merge_redact_settings({})
        self.assertEqual([], errors)
        self.assertFalse(redact_settings["ENABLED"])
        self.assertEqual({channel: "redact" for channel in CHANNELS}, redact_settings["CHANNELS"])

    def test_wrong_values_become_strongest(self):
        redact_settings, errors = merge_redact_settings(on(GRADES=["c"], TYPES="rrn", KEYWORDS="some", STORE="redact",
                                                           CHANNELS={"webui": "raw", "jobs": "rwa", "callback": "raw"}))
        self.assertEqual(6, len(errors), errors)
        self.assertEqual(["C", "S", "O"], redact_settings["GRADES"])
        self.assertEqual(7, len(redact_settings["TYPES"]))
        self.assertEqual("all", redact_settings["KEYWORDS"])
        self.assertEqual(["redact", "redact", "raw"], [redact_settings["CHANNELS"][name] for name in ("web_ui", "jobs", "callback")])

    def test_validate_for_startup(self):
        self.assertEqual((True, "", ""), validate_redact_settings(on()))
        is_ok, code, message = validate_redact_settings(on(CHANNELS={"webui": "raw"}))
        self.assertEqual((False, "REDACT_SETTINGS_INVALID"), (is_ok, code))
        self.assertIn("webui", message)


#######################################################################################################
# 서버에서 나가는 길 (US1 · US2) — 웹 화면 시험의 서버 틀을 그대로 씀
#######################################################################################################
class ChannelTest(test_web_ui.WebUiServerTest):

    def setUp(self):
        super().setUp()
        self.settings["EVIDENCE_REDACT"] = on()["EVIDENCE_REDACT"]
        classifier = app_module._g_classifier

        # 근거에 원문이 실리는 결과를 흉내 냄 (가짜 분류기의 근거만 바꿈)
        def classify_with_rationale(text:str):
            result, error = type(classifier).classify_with_rationale(classifier, text)
            result["rationale"].update(primary_reason=f"이미지 분석: {NAME}의 사진", detail=f"추출 텍스트: 성명 {EXCERPT}")
            return result, error
        classifier.classify_with_rationale = classify_with_rationale
        self.path = os.path.join(self.work_dir, "인사기록.txt")
        with open(self.path, "w", encoding="utf-8") as text_file:
            text_file.write("PROBS 0.95 0.04 0.01\n충분히 긴 시험 문서 본문입니다. 충분히 긴 시험 문서 본문입니다.\n")

    def set_channels(self, **channels):
        self.settings["EVIDENCE_REDACT"]["CHANNELS"] = channels

    def is_clean(self, value) -> bool:
        return not any(secret in as_text(value) for secret in SECRETS)

    def classify(self):
        body = json.dumps({"source_type": "document", "path": self.path})
        return self.request("POST", "/classify", body, {"Content-Type": "application/json"})[1]

    def test_response_and_batch(self):
        answer = self.classify()
        self.assertEqual("C", answer["result"]["code"])
        self.assertTrue(self.is_clean(answer))
        body = json.dumps({"requests": [{"source_type": "document", "path": self.path}] * 2, "parallel": 2})
        batch = self.request("POST", "/classify/batch", body, {"Content-Type": "application/json"})[1]
        self.assertEqual(2, batch["success"])
        self.assertTrue(self.is_clean(batch))
        self.assertNotIn(NAME, self.log.getvalue())

    def test_off_has_no_new_keys(self):
        self.settings["EVIDENCE_REDACT"]["ENABLED"] = False
        rationale = self.classify()["result"]["rationale"]
        self.assertIn(RRN, rationale["detail"])
        self.assertFalse({"redacted", "redaction"} & set(rationale))

    # 같은 결과를 화면은 가리고 결과 조회는 원문으로
    def test_web_ui_redact_results_raw(self):
        self.set_channels(web_ui="redact", results_api="raw")
        with open(self.path, "rb") as text_file:
            job = self.finish(self.upload("인사기록.txt", text_file.read()))
        self.assertTrue(self.is_clean(job))
        request_id = job["row"]["request_id"]
        for path in [f"/results/{request_id}", "/results"]:
            self.assertFalse(self.is_clean(self.request("GET", path)[1]), path)
            self.assertTrue(self.is_clean(self.request("GET", path, headers=test_web_ui.UI)[1]), path)     # 검토 탭

    def test_results_redact_even_for_ui_raw(self):
        self.set_channels(web_ui="raw")
        request_id = self.classify()["request_id"]
        self.assertTrue(self.is_clean(self.request("GET", f"/results/{request_id}", headers=test_web_ui.UI)[1]))

    def test_jobs(self):
        self.set_channels(response="raw")
        result = self.classify()
        self.assertFalse(self.is_clean(result))
        job = {"job_id": "j_1", "doc_id": "d", "source_type": "document", "path": self.path, "status": "done", "created_at": "2026-12-28",
               "result": result}
        self.assertTrue(self.is_clean(app_module._job_to_response(job).model_dump(mode="json")))

    def test_callback(self):
        self.set_channels(response="raw")
        job = {"job_id": "j_1", "doc_id": "d", "status": "done", "result": self.classify(), "callback_url": "http://127.0.0.1:1/cb"}
        self.settings["ASYNC"] = {"CALLBACK_SECRET": "시험용"}
        for mode, is_clean in [("redact", True), ("raw", False)]:
            self.set_channels(callback=mode)
            sender = callback_module.CallbackSender(job_store=mock.Mock(get_job=lambda job_id: job), settings_getter=lambda: self.settings,
                                                    lexicon_getter=app_module._keyword_lexicon)
            with mock.patch.object(callback_module, "is_callback_url_allowed", return_value=(True, "")), \
                 mock.patch.object(callback_module, "send_callback", return_value=(True, 1, "")) as send:
                sender._send_and_record("j_1")
            self.assertEqual(is_clean, self.is_clean(send.call_args.kwargs["payload"]))
        self.assertFalse(self.is_clean(job))                            # 저장된 작업은 그대로

    # 서버가 원문을 줘도 MCP 어댑터가 가림
    def test_mcp_adapter(self):
        self.set_channels(response="raw")
        answer = self.classify()
        for redact, is_clean in [(True, True), (False, False)]:
            mcp_settings = merge_mcp_settings({"EVIDENCE_REDACT": self.settings["EVIDENCE_REDACT"], "MCP": {"REDACT": redact}}, environ={})
            tools = GuardTools(mcp_settings=mcp_settings, guard_settings={}, log_file=io.StringIO())
            tools.client.post = mock.AsyncMock(return_value=(200, answer))
            result = asyncio.run(tools.classify_file(path=self.path))
            self.assertEqual("C", result["code"])
            self.assertEqual(is_clean, self.is_clean(result))


# 물려받은 웹 화면 시험은 test_web_ui 에서 이미 돌므로 여기서는 이 파일의 시험만 남김
for _name in [name for name in dir(test_web_ui.WebUiServerTest) if name.startswith("test_") and name not in ChannelTest.__dict__]:
    setattr(ChannelTest, _name, None)


if __name__ == "__main__":
    unittest.main()
