#----------------------------------------------------------------------
# MD-046 Word 작성 시점 등급 권고 애드인 시험 — 모델 서버 · Word 없이 돈다
# - 실행 : cd moai_decide && python -m unittest tests.test_addin -v
# - 진짜 uvicorn 을 빈 포트에 띄우고 표준 http.client 로 부름 (httpx 없음)
#----------------------------------------------------------------------

import contextlib
import copy
import http.client
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock
from xml.etree import ElementTree

import uvicorn

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import src.server.app as app_module                                                       # noqa: E402
import src.server.result_store as store_module                                            # noqa: E402
from src.label.reader import merge_existing_label_settings, read_existing_labels           # noqa: E402
from src.label.writer import (MAX_PROPERTY_CHARS, join_long_properties, split_long_properties, write_copy_office)   # noqa: E402
from src.policy.policy_loader import load_policy                                        # noqa: E402
from src.policy.policy_version import PolicyRegistry                                      # noqa: E402
from src.server.addin_api import ADDIN_OPEN_PATHS, DEFAULT_SETTINGS                        # noqa: E402
from src.server.evidence_redact import merge_redact_settings, settings_fingerprint         # noqa: E402
from src.server.security import validate_addin_settings                                    # noqa: E402
from tests.test_text_api import TextFakeClassifier                                         # noqa: E402

ADDIN = {"X-Moai-Addin": "1"}
GUID = "11111111-2222-3333-4444-555555555555"
KEYS = {"k1": "시험용 서명 값"}
BODY_MARK = "합성본문표식"
PII_MARK = "900101-1234568"
DOC_NAME = "합성문서이름표식.docx"
JSC = "/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc"


# 근거에 본문 값을 그대로 넣는 가짜 판정기 (가림이 되는지 보려고)
class LeakyClassifier(TextFakeClassifier):
    def classify_with_rationale(self, text:str, timeout:float=300.0, max_chars:int=0):
        result, error = super().classify_with_rationale(text, timeout=timeout, max_chars=max_chars)
        if error == 0 and PII_MARK in text:
            result["rationale"].update(primary_reason=f"주민등록번호 {PII_MARK} 포함", keywords=[PII_MARK])
        return result, error


# [bong][2026-12-30] 확정 응답의 속성에서 서명된 묶음을 꺼냄
def signed_bundle(confirmed:dict) -> dict:
    return json.loads(join_long_properties(confirmed["properties"])["MoaiLabelJson"])


def make_docx(path:str):
    with zipfile.ZipFile(path, "w") as docx:
        docx.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                      '<Default Extension="xml" ContentType="application/xml"/></Types>')
        docx.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"></Relationships>')
        docx.writestr("word/document.xml", "<document/>")


class PropertyTest(unittest.TestCase):

    def test_split_and_join(self):
        for value in ("", "가" * 249, "가" * 250, "가" * 251, "가" * 900, "😀" * 300):
            split = split_long_properties({"MoaiLabelJson": value, "MoaiGrade": "S"})
            self.assertTrue(all(len(piece.encode("utf-16-le")) // 2 <= MAX_PROPERTY_CHARS for piece in split.values()))
            self.assertEqual(join_long_properties(split).get("MoaiLabelJson", ""), value)
        self.assertEqual(join_long_properties({"다른_2": "a", "다른": "b", "MoaiX_2": "c"}), {"다른_2": "a", "다른": "b", "MoaiX_2": "c"})

    def test_settings(self):
        good = {**DEFAULT_SETTINGS, "PUBLIC_BASE_URL": "https://decide.local:9100", "ADDIN_ID": GUID}
        self.assertEqual(validate_addin_settings(good, {}), "")
        self.assertEqual(validate_addin_settings({**good, "PUBLIC_BASE_URL": "http://localhost:9100"}, {}), "")
        for change in ({"PUBLIC_BASE_URL": "http://decide.local"}, {"PUBLIC_BASE_URL": ""}, {"PUBLIC_BASE_URL": "https://a/b"}, {"PUBLIC_BASE_URL": "https://["},
                       {"OFFICE_JS_URL": "http://cdn/office.js"}, {"OFFICE_JS_URL": "https://a;script-src *"}, {"ADDIN_ID": ""}, {"ADDIN_ID": "x"},
                       {"MAX_SEND_CHARS": 20001}, {"MAX_SEND_CHARS": 0}, {"RECOMMENDATION_TTL_SEC": "길게"}):
            with self.subTest(change=change):
                self.assertNotEqual(validate_addin_settings({**good, **change}, {"TEXT_API": {"MAX_INPUT_CHARS": 20000}}), "")

    def test_redact_fingerprint_unchanged(self):   # 애드인을 안 쓰는 서버의 가림 지문이 전과 같음 (채널 이름만 늘었다고 바뀌지 않게)
        plain = settings_fingerprint(merge_redact_settings({"EVIDENCE_REDACT": {"CHANNELS": {}}})[0])
        raw = settings_fingerprint(merge_redact_settings({"EVIDENCE_REDACT": {"CHANNELS": {"addin": "raw"}}})[0])
        old_channels = {name: "redact" for name in ("response", "jobs", "callback", "results_api", "web_ui", "mcp")}
        import hashlib
        defaults = merge_redact_settings({})[0]
        old_text = "|".join([str(defaults["GRADES"]), str(defaults["TYPES"]), str(defaults["KEYWORDS"]), str(old_channels)])
        self.assertEqual(plain, hashlib.sha256(old_text.encode()).hexdigest()[:8])
        self.assertNotEqual(plain, raw)

    def test_javascript_functions(self):
        for name in ("test_grade_view.mjs", "test_office_bridge.mjs", "test_word_properties.mjs"):          # 둘째는 [bong][2026-12-30] MD-049 연결 파일
            script = os.path.join("tests", "addin", name)                       # jsc 는 한글이 든 절대 경로를 열지 못함
            command = ["node", script] if shutil.which("node") else [JSC, "-m", script]
            if command[0] == JSC and not os.path.exists(JSC):
                self.skipTest("node 도 jsc 도 없음")
            done = subprocess.run(command, capture_output=True, text=True, cwd=ROOT_DIR, timeout=60)
            self.assertIn("ALL_OK", done.stdout, done.stdout + done.stderr)


class AddinServerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=0, lifespan="off", log_level="critical"))
        threading.Thread(target=cls.server.run, daemon=True).start()
        while not cls.server.started:
            time.sleep(0.02)
        cls.port = cls.server.servers[0].sockets[0].getsockname()[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md046_"))
        self.addCleanup(shutil.rmtree, self.work_dir, True)
        self.db_path = os.path.join(self.work_dir, "r.db")
        self.settings = copy.deepcopy(app_module._load_settings())
        self.settings["SECURITY"]["API_KEY"] = ""
        self.settings["ADDIN"].update(ENABLED=True, PUBLIC_BASE_URL="https://decide.local:9100", ADDIN_ID=GUID)
        self.settings["LABEL"].update(KEYS=dict(KEYS), ACTIVE_KEY_ID="k1")
        self.settings["TEXT_API"].update(QUEUE_WAIT_MS=50)
        self.fake = LeakyClassifier()
        self.addin = app_module._g_addin
        for target, name, value in ((app_module, "_load_settings", lambda: self.settings), (app_module, "_g_classifier", self.fake),
                                    (app_module, "_check_llm_ready", lambda: (True, "")),
                                    (store_module, "_g_result_store", store_module.ResultStore(db_path=self.db_path))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        app_module._reset_text_api_state()
        self.addCleanup(app_module._reset_text_api_state)
        self.addin.recommendations.clear()

    def request(self, method:str, path:str, body=None, headers=ADDIN):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            data = None if body is None else json.dumps(body)
            connection.request(method, path, body=data, headers={**headers, **({"Content-Type": "application/json"} if data else {})})
            response = connection.getresponse()
            self.headers = response.headers
            raw = response.read()
            is_json = response.headers.get("Content-Type", "").startswith("application/json")
            return response.status, json.loads(raw) if is_json else raw
        finally:
            connection.close()

    def classify(self, text:str, **values):
        return self.request("POST", "/addin/classify", {"text": text, "sent_chars": len(text), "body_chars": len(text), "doc_name": DOC_NAME, **values})

    def confirm(self, recommendation_id:str, grade:str, **values):
        return self.request("POST", "/addin/confirm", {"recommendation_id": recommendation_id, "confirmed_grade": grade, **values})

    def recommend(self, probs:str = "0.05 0.9 0.05") -> str:
        status, body = self.classify(f"PROBS {probs}\n{BODY_MARK}")
        self.assertEqual(200, status, body)
        return body["recommendation_id"]

    # 화면 틀 · 문 -------------------------------------------------------
    def test_disabled_or_wrong_settings(self):
        for change in ({"ENABLED": False}, {"PUBLIC_BASE_URL": "http://decide.local"}):
            saved = dict(self.settings["ADDIN"])
            self.settings["ADDIN"].update(change)
            for path in ADDIN_OPEN_PATHS + ["/addin/confirmations"]:
                self.assertEqual(404, self.request("GET", path)[0], path)
            self.assertEqual(404, self.classify("글")[0])
            self.assertEqual(200, self.request("POST", "/classify/text", {"text": "글"}, {})[0])
            self.settings["ADDIN"] = saved
        output = io.StringIO()
        self.settings["ADDIN"]["PUBLIC_BASE_URL"] = "http://decide.local"
        with contextlib.redirect_stdout(output):
            self.addin.start()
        self.assertIn("https://", output.getvalue())

    def test_pages(self):
        status, page = self.request("GET", "/addin/word/taskpane.html", headers={})
        self.assertEqual(200, status)
        self.assertIn(b'src="https://appsforoffice.microsoft.com/lib/1/hosted/office.js"', page)
        self.assertNotIn(b"{{OFFICE", page.split(b"-->")[1])
        policy = self.headers["Content-Security-Policy"]
        self.assertIn("script-src 'self' https://appsforoffice.microsoft.com;", policy)
        self.assertNotIn("frame-ancestors", policy)
        for path in ("/addin/word/native.html", "/addin/word/office_bridge.js"):   # [bong][2026-12-30] MD-049 : 켜야 열림
            self.assertEqual(404, self.request("GET", path, headers={})[0], path)
        self.settings["ADDIN"]["NATIVE_ENABLED"] = True
        native = self.request("GET", "/addin/word/native.html", headers={})[1]
        self.assertIn(b'<script src="office_bridge.js">', native)
        self.assertNotIn(b"http", native)                                          # 바깥 주소 없음
        self.assertNotIn("http", self.headers["Content-Security-Policy"])
        self.assertEqual(page.replace(b"https://appsforoffice.microsoft.com/lib/1/hosted/office.js", b"office_bridge.js"), native)   # 화면은 한 벌
        for path in ADDIN_OPEN_PATHS:
            self.assertEqual(200, self.request("GET", path, headers={})[0], path)
        _status, manifest = self.request("GET", "/addin/word/manifest.xml", headers={})
        root = ElementTree.fromstring(manifest)
        self.assertEqual(GUID, root.find("{http://schemas.microsoft.com/office/appforoffice/1.1}Id").text)
        self.assertNotIn(b"{{BASE", manifest)
        self.assertIn(b"https://decide.local:9100/addin/word/taskpane.html", manifest)

    def test_access(self):
        self.assertEqual(403, self.request("POST", "/addin/classify", {"text": "글"}, {})[0])                          # 애드인 표시 없음
        self.assertEqual(403, self.request("POST", "/addin/classify", {"text": "글"}, {**ADDIN, "Host": "decide.local"})[0])   # 키 없는 서버에 다른 이름으로
        self.settings["SECURITY"]["API_KEY"] = "시험키".encode().hex()
        self.assertEqual(401, self.classify("글")[0])
        self.assertEqual(200, self.request("GET", "/addin/word/config", headers={"Host": "decide.local"})[0])
        self.assertEqual(200, self.request("POST", "/addin/classify", {"text": "글"}, {**ADDIN, "X-API-Key": "시험키".encode().hex(), "Host": "decide.local"})[0])

    # 권고 ----------------------------------------------------------------
    def test_same_as_text_api(self):   # SC-001
        for index in range(50):
            critical = index / 100
            text = f"PROBS {critical} {0.5 - critical / 2} {0.5 - critical / 2}\n합성 글 {index} 계좌 대외비"
            _status, plain = self.request("POST", "/classify/text", {"text": text}, {})
            app_module._reset_text_api_state()                    # 캐시가 아니라 다시 판정한 것과 견줌
            status, body = self.classify(text)
            self.assertEqual(200, status)
            for name in ("code", "probs", "confidence", "primary_reason", "keywords", "truncated", "judged_chars"):
                self.assertEqual(plain["result"][name], body[name], name)
            self.assertNotIn("spans", body)
            self.assertTrue(body["recommendation_id"].startswith("rec-"))

    def test_cut_flags(self):
        _status, body = self.classify("가" * 2000, body_chars=30000)
        self.assertEqual((True, True, 1500), (body["truncated"], body["sent_truncated"], body["judged_chars"]))

    def test_errors_pass_through(self):
        status, body = self.classify("  \n ")
        self.assertEqual((400, "TEXT_EMPTY"), (status, body["detail"]["code"]))
        self.assertEqual(413, self.classify("가" * 20001)[0])
        self.fake.error_code = app_module.ERROR_TIMEOUT
        status, body = self.classify("시간 초과")
        self.assertEqual((504, "MODEL_TIMEOUT"), (status, body["detail"]["code"]))
        self.fake.error_code = 0
        self.fake.delay_sec = 0.6
        answers = []
        workers = [threading.Thread(target=lambda i=i: answers.append(self.classify_once(f"동시 {i}"))) for i in range(5)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        busy = [answer for answer in answers if answer[0] == 503]
        self.assertTrue(busy)
        self.assertEqual(("BUSY", "1"), (busy[0][1]["detail"]["code"], busy[0][2]))

    def classify_once(self, text:str):   # 여러 스레드용 (self.headers 를 같이 쓰지 않음)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        connection.request("POST", "/addin/classify", json.dumps({"text": text}), {**ADDIN, "Content-Type": "application/json"})
        response = connection.getresponse()
        answer = (response.status, json.loads(response.read()), response.headers.get("Retry-After"))
        connection.close()
        return answer

    def test_redaction(self):
        text = f"PROBS 0.9 0.05 0.05\n주민번호 {PII_MARK}"
        self.settings["EVIDENCE_REDACT"]["ENABLED"] = True
        status, body = self.classify(text)
        self.assertEqual((200, "C", True), (status, body["code"], body["redaction"]["applied"]))
        self.assertNotIn(PII_MARK, json.dumps(body, ensure_ascii=False))
        self.settings["EVIDENCE_REDACT"]["CHANNELS"]["addin"] = "raw"
        _status, body = self.classify(text)
        self.assertIn(PII_MARK, body["primary_reason"])

    # 확정 ----------------------------------------------------------------
    def test_confirm(self):   # US2
        recommendation_id = self.recommend()
        status, body = self.confirm(recommendation_id, "S", author="작성자")
        self.assertEqual((200, "same", True), (status, body["change"], body["signed"]))
        self.assertEqual(("S", "secure"), (body["properties"]["MoaiGrade"], body["properties"]["MoaiLabel"]))
        self.assertTrue(all(len(value) <= 255 for value in body["properties"].values()))
        self.assertEqual("up", self.confirm(recommendation_id, "C")[1]["change"])
        status, refused = self.confirm(recommendation_id, "O", reason="  ")
        self.assertEqual((422, "REASON_REQUIRED"), (status, refused["detail"]["code"]))
        status, lowered = self.confirm(recommendation_id, "O", reason="공개 예정 보도자료")
        self.assertEqual((200, "down", "O"), (status, lowered["change"], signed_bundle(lowered)["policy_item"]))
        for grade, values in (("X", {}), ("S", {"reason": "가" * 201}), ("S", {"author": "가" * 65}), ("S", {"author": "가\n나"})):
            self.assertEqual(422, self.confirm(recommendation_id, grade, **values)[0], (grade, values))

        self.assertEqual(200, self.request("POST", f"/addin/confirm/{body['confirm_id']}/written", {"written": True})[0])
        self.assertEqual(200, self.request("POST", f"/addin/confirm/{lowered['confirm_id']}/written", {"written": False})[0])
        self.assertEqual(404, self.request("POST", "/addin/confirm/cfm-x/written", {"written": True})[0])
        _status, listed = self.request("GET", "/addin/confirmations")
        self.assertEqual([("O", "down", False), ("C", "up", None), ("S", "same", True)],
                         [(item["confirmed_grade"], item["change"], item["written"]) for item in listed["items"]])
        self.assertEqual({"critical", "secure", "open"}, set(listed["items"][0]["recommended_probs"]))

    def test_expired(self):
        recommendation_id = self.recommend()
        self.addin.recommendations[recommendation_id]["created_at"] -= 1801
        status, body = self.confirm(recommendation_id, "S")
        self.assertEqual((410, "RECOMMENDATION_EXPIRED"), (status, body["detail"]["code"]))
        self.assertEqual(410, self.confirm("rec-지어냄", "S")[0])
        self.settings["ADDIN"]["MAX_RECOMMENDATIONS"] = 3
        ids = [self.recommend() for _ in range(5)]
        self.assertEqual(ids[2:], list(self.addin.recommendations))

    def test_without_key(self):
        self.settings["LABEL"]["KEYS"] = {}
        self.assertFalse(self.request("GET", "/addin/word/config")[1]["can_confirm"])
        recommendation_id = self.recommend()
        self.assertEqual((503, "LABEL_KEY_MISSING"), (lambda answer: (answer[0], answer[1]["detail"]["code"]))(self.confirm(recommendation_id, "S")))
        self.settings["ADDIN"]["REQUIRE_SIGNATURE"] = False
        _status, body = self.confirm(recommendation_id, "S")
        self.assertEqual((False, {"MoaiGrade", "MoaiLabel"}), (body["signed"], set(body["properties"])))
        _status, label = self.request("POST", "/addin/label/verify", {"properties": body["properties"]})
        self.assertEqual(("S", "none"), (label["grade"], label["signature"]))

    def test_secret_raises_recommendation(self):   # 비밀값(MD-044)으로 올라간 등급이 권고 → 그보다 낮추면 하향
        secret_value = "Qm7!" + os.urandom(5).hex()
        saved_rules = app_module._g_secret_rules
        self.addCleanup(setattr, app_module, "_g_secret_rules", saved_rules)
        registry_patch = mock.patch.object(app_module, "_g_policy_registry", PolicyRegistry())
        registry_patch.start()
        self.addCleanup(registry_patch.stop)
        app_module._load_secret_rules(self.settings, load_policy(os.path.join(ROOT_DIR, "config", "cso_policy.yaml"))[0].secret_rules)
        status, body = self.classify(f"PROBS 0.01 0.04 0.95\n관리자 비밀번호: {secret_value}")
        self.assertNotIn(secret_value, json.dumps(body))
        self.assertEqual((200, "O", "S"), (status, body["code"], body["final_grade"]))
        self.assertEqual(1, body["secrets"][0]["count"])
        self.assertEqual(422, self.confirm(body["recommendation_id"], "O")[0])
        self.assertEqual("5~8", signed_bundle(self.confirm(body["recommendation_id"], "S")[1])["policy_item"])

    def test_round_trip_thirty_files(self):   # SC-002 : Word 가 쓴 것처럼 넣은 문서를 MD-039 가 읽음
        label_settings, _warnings = merge_existing_label_settings({"EXISTING_LABEL": {"ENABLED": True}})
        recommendation_id = self.recommend()
        for index in range(30):
            grade = "CSO"[index % 3]
            _status, body = self.confirm(recommendation_id, grade, reason="시험")
            source, target = os.path.join(self.work_dir, "빈.docx"), os.path.join(self.work_dir, f"확정{index}.docx")
            make_docx(source)
            self.assertTrue(write_copy_office(source_path=source, output_path=target, properties={**body["properties"], "MoaiBodyChars": "10"})[0])
            labels, note = read_existing_labels(path=target, label_settings=label_settings, label_keys=KEYS)
            self.assertEqual((None, grade, "valid"), (note, labels[0]["grade"], labels[0]["signature"]))

    def test_verify(self):   # US3
        _status, body = self.confirm(self.recommend(), "S")
        properties = body["properties"]
        self.assertIn("MoaiLabelJson_2", properties)

        def signature(changed:dict) -> str:
            return self.request("POST", "/addin/label/verify", {"properties": changed})[1]["signature"]
        self.assertEqual("valid", signature(properties))
        self.assertEqual("invalid", signature({**properties, "MoaiGrade": "O"}))
        # [bong][2026-12-30] 묶음에만 두는 값 : 보내지 않음. 전처럼 따로 쓴 문서도 읽고, 있는데 다르면 위조로 봄
        self.assertEqual({"MoaiGrade", "MoaiLabel", "MoaiLabelSig", "MoaiLabelJson"}, {name.partition("_")[0] for name in properties})
        decided_at = signed_bundle(body)["decided_at"]
        self.assertEqual("valid", signature({**properties, "MoaiDecidedAt": decided_at}))
        self.assertEqual("invalid", signature({**properties, "MoaiDecidedAt": "Wed Dec 30 2026 11:20:07 GMT+0900"}))
        self.assertEqual("invalid", signature({name: value for name, value in properties.items() if name != "MoaiLabel"}))
        self.assertEqual("invalid", signature({name: value for name, value in properties.items() if name != "MoaiLabelJson_2"}))
        self.assertEqual("invalid", signature({name: value[:200] for name, value in properties.items()}))
        self.assertEqual("invalid", signature({**properties, "MoaiLabelJson": "[" * 100000}))
        self.settings["LABEL"]["KEYS"] = {"k2": "다른 값"}
        self.assertEqual("unknown_key", signature(properties))

    def test_stats(self):
        recommendation_id = self.recommend()
        for grade in "S" * 7 + "C" + "OO":
            self.assertEqual(200, self.confirm(recommendation_id, grade, reason="까닭", author="갑" if grade == "O" else "을")[0])
        today = time.strftime("%Y-%m-%d")
        _status, stats = self.request("GET", f"/addin/confirmations/stats?since={today}&until={today}")
        self.assertEqual((10, {"same": 7, "up": 1, "down": 2}, {"S>S": 7, "S>C": 1, "S>O": 2}), (stats["total"], stats["by_change"], stats["matrix"]))
        self.assertEqual(0, self.request("GET", "/addin/confirmations/stats?until=2020-01-01")[1]["total"])
        self.assertEqual(2, self.request("GET", "/addin/confirmations?change=down&author=%EA%B0%91")[1]["count"])
        self.assertEqual(3, self.request("GET", "/addin/confirmations?limit=3")[1]["count"])
        self.assertEqual(400, self.request("GET", "/addin/confirmations?change=x")[0])
        self.assertEqual(400, self.request("GET", "/addin/confirmations?since=x")[0])

    def test_old_rows_are_purged(self):
        self.confirm(self.recommend(), "S")
        store = self.addin.get_store()
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE addin_confirmations SET created_at = '2020-01-01T00:00:00.000000+00:00'")
        store.purge()
        self.assertEqual(0, store.stats(None, None)["total"])

    def test_nothing_leaks(self):   # SC-003 : 본문 · 개인정보 · 문서 이름이 로그 · DB · 응답에 없음
        self.settings["EVIDENCE_REDACT"]["ENABLED"] = True
        output = io.StringIO()
        text = f"PROBS 0.9 0.05 0.05\n{BODY_MARK} {PII_MARK}"
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            _status, body = self.classify(text)
            confirmed = self.confirm(body["recommendation_id"], "C")[1]
            listed = self.request("GET", "/addin/confirmations")[1]
        with open(self.db_path, "rb") as database_file:
            database = database_file.read()
        everything = output.getvalue() + json.dumps([body, confirmed, listed], ensure_ascii=False) + str(self.addin.recommendations)
        for word in (BODY_MARK, PII_MARK, DOC_NAME[:-5]):
            self.assertNotIn(word, everything)
            self.assertNotIn(word.encode(), database)
        self.assertEqual(12, len(listed["items"][0]["doc_name_hash"]))


if __name__ == "__main__":
    unittest.main()
