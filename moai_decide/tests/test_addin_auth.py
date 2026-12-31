#----------------------------------------------------------------------
# MD-048 Word 애드인을 접속 키 없이 쓰기 시험 — 모델 서버 · Word 없이 돈다
# - 실행 : cd moai_decide && python -m unittest tests.test_addin_auth -v
# - 서버를 띄우는 방법은 tests/test_addin.py 와 같음 (AddinServerTest 의 준비만 빌려 씀)
#----------------------------------------------------------------------

import contextlib
import io
import json
import logging
import os
import re
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import yaml                                                                                # noqa: E402
import src.server.app as app_module                                                       # noqa: E402
import tools.make_addin_package as package_tool                                           # noqa: E402
from src.server.addin_auth import DEFAULT_AUTH_SETTINGS, AddinAuthStore, EnrollCodeFilter, is_allowed_network   # noqa: E402
from src.server.addin_store import AddinConfirmStore                                      # noqa: E402
from src.server.security import validate_addin_auth_settings                              # noqa: E402
from tests import test_addin                                                               # noqa: E402

ADDIN = {"X-Moai-Addin": "1"}
API_KEY = "test-" + os.urandom(8).hex()          # 시험할 때마다 새로 만듦
PROXY_SECRET = os.urandom(20).hex()


class SettingsTest(unittest.TestCase):

    def test_validate(self):
        has_key = {"SECURITY": {"API_KEY": API_KEY}}
        self.assertEqual("", validate_addin_auth_settings(DEFAULT_AUTH_SETTINGS, {}))                       # 안 쓰면 검사하지 않음
        good = {**DEFAULT_AUTH_SETTINGS, "METHODS": ["device"]}
        self.assertEqual("", validate_addin_auth_settings(good, has_key))
        self.assertNotEqual("", validate_addin_auth_settings(good, {}))                                     # 접속 키 없음
        self.assertEqual("", validate_addin_auth_settings({**good, "APPROVAL": "auto", "ALLOWED_NETWORKS": ["10.0.0.0/8"]}, has_key))
        self.assertEqual("", validate_addin_auth_settings({**good, "METHODS": ["windows"], "PROXY_SECRET": PROXY_SECRET}, has_key))
        for change in ({"METHODS": ["other"]}, {"METHODS": "device"}, {"APPROVAL": "x"}, {"APPROVAL": "auto"}, {"ALLOWED_NETWORKS": ["10.0.0.0/99"]},
                       {"ALLOWED_NETWORKS": ["0.0.0.0/0"]}, {"ALLOWED_NETWORKS": "10.0.0.0/8"}, {"TOKEN_DAYS": 0}, {"TOKEN_DAYS": True},
                       {"METHODS": ["windows"]}, {"METHODS": ["windows"], "PROXY_SECRET": "short"}, {"METHODS": ["windows"], "PROXY_SECRET": "env:MOAI_NOT_SET_048"},
                       {"METHODS": ["windows"], "PROXY_SECRET": PROXY_SECRET, "PROXY_USER_HEADER": "a b"}):
            with self.subTest(change=change):
                self.assertNotEqual("", validate_addin_auth_settings({**good, **change}, has_key))

    def test_networks(self):
        for address, networks, expected in (("10.1.2.3", ["10.0.0.0/8"], True), ("::ffff:10.1.2.3", ["10.0.0.0/8"], True), ("11.1.2.3", ["10.0.0.0/8"], False),
                                            ("", ["10.0.0.0/8"], False), ("fd00::1", ["10.0.0.0/8", "fd00::/8"], True), ("1.2.3.4", [], True)):
            self.assertEqual(expected, is_allowed_network(address, networks), (address, networks))

    def test_access_log_filter(self):
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                   ("1.2.3.4:5", "GET", "/addin/word/taskpane.html?enroll=abc-_9&_host_Info=Word", "1.1", 200), None)
        EnrollCodeFilter().filter(record)
        self.assertNotIn("abc-_9", record.getMessage())
        self.assertIn("enroll=***&_host_Info=Word", record.getMessage())


class StoreTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="md048_")
        self.addCleanup(folder.cleanup)
        self.db_path = os.path.join(folder.name, "r.db")

    def test_parallel_enroll_keeps_limit(self):
        store = AddinAuthStore(self.db_path)
        _enroll_id, code = store.create_code("동시", 1, 10)
        results:list = []
        workers = [threading.Thread(target=lambda: results.append(store.enroll(code, "active", 1, "", "", "127.0.0.1"))) for _ in range(20)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual((20, 10), (len(results), sum(result is not None for result in results)))
        self.assertEqual(10, len(store.list_devices()))

    def test_old_confirm_table_gets_columns(self):   # MD-046 때 만든 DB
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("""CREATE TABLE addin_confirmations (confirm_id TEXT PRIMARY KEY, recommendation_id TEXT NOT NULL, host TEXT NOT NULL,
                recommended_grade TEXT NOT NULL, recommended_probs TEXT NOT NULL, confirmed_grade TEXT NOT NULL, change TEXT NOT NULL,
                reason TEXT, author TEXT, doc_name_hash TEXT, policy_version TEXT, signed INTEGER NOT NULL, written INTEGER, created_at TEXT NOT NULL)""")
            connection.execute("INSERT INTO addin_confirmations VALUES ('cfm-1','rec-1','word','S','{}','S','same',NULL,NULL,NULL,NULL,1,1,'2030-01-01')")
        store = AddinConfirmStore(self.db_path, 0)
        AddinConfirmStore(self.db_path, 0)                  # 두 번 열어도 됨
        items = store.list_rows(10, None, None, None, None)
        self.assertEqual(1, len(items))
        self.assertNotIn("auth_method", items[0])


class AuthServerTest(test_addin.AddinServerTest):

    def setUp(self):
        super().setUp()
        self.settings["SECURITY"]["API_KEY"] = API_KEY
        self.auth = {"METHODS": ["device"], "APPROVAL": "auto", "ALLOWED_NETWORKS": ["127.0.0.0/8"]}
        self.settings["ADDIN"]["AUTH"] = self.auth
        self.admin = {**ADDIN, "X-API-Key": API_KEY}
        self.store = self.addin.auth.get_store()
        self.enroll_id, self.code = self.store.create_code("시험", 7, 5)

    def enroll(self, code=None, **values) -> tuple:
        return self.request("POST", "/addin/enroll", {"code": code or self.code, **values})

    def device(self) -> tuple:                              # -out: (device_id, 머리글)
        status, body = self.enroll()
        self.assertEqual((200, "active"), (status, body["status"]))
        return body["device_id"], {**ADDIN, "X-Moai-Device": body["token"]}

    def judge(self, headers:dict) -> tuple:
        return self.request("POST", "/addin/classify", {"text": "PROBS 0.05 0.9 0.05\n글"}, headers)

    # US1 -----------------------------------------------------------------
    def test_whole_flow(self):
        self.assertEqual(401, self.request("GET", "/addin/session")[0])
        self.assertEqual(["device"], self.request("GET", "/addin/word/config")[1]["auth_methods"])
        device_id, headers = self.device()
        self.assertEqual(("device", "active"), tuple(self.request("GET", "/addin/session", headers=headers)[1][name] for name in ("method", "status")))
        status, body = self.judge(headers)
        self.assertEqual(200, status)
        status, confirmed = self.request("POST", "/addin/confirm", {"recommendation_id": body["recommendation_id"], "confirmed_grade": "S", "author": "김작성"}, headers)
        self.assertEqual((200, True), (status, confirmed["signed"]))
        path = f"/addin/confirm/{confirmed['confirm_id']}/written"
        _other_id, other = self.device()
        self.assertEqual(404, self.request("POST", path, {"written": False}, other)[0])          # 남의 확정은 못 고침
        self.assertEqual(200, self.request("POST", path, {"written": True}, headers)[0])
        self.assertEqual("valid", self.request("POST", "/addin/label/verify", {"properties": confirmed["properties"]}, headers)[1]["signature"])
        row = self.request("GET", "/addin/confirmations", headers=self.admin)[1]["items"][0]
        self.assertEqual(("device", device_id, None, "김작성", True), (row["auth_method"], row["device_id"], row["verified_user"], row["author"], row["written"]))
        names = {item["device_id"]: item["user_name"] for item in self.request("GET", "/addin/devices", headers=self.admin)[1]["items"]}
        self.assertEqual("김작성", names[device_id])

    def test_denied_codes_look_the_same(self):
        answers = [self.enroll(code="없는코드")]
        self.auth["ALLOWED_NETWORKS"] = ["10.0.0.0/8"]
        answers.append(self.enroll())
        self.auth["ALLOWED_NETWORKS"] = ["127.0.0.0/8"]
        _id, full = self.store.create_code("한 대", 7, 1)
        self.assertEqual(200, self.enroll(code=full)[0])
        answers.append(self.enroll(code=full))
        old_id, old = self.store.create_code("지남", 7, 5)
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE addin_enroll_codes SET expires_at = '2020-01-01' WHERE enroll_id = ?", [old_id])
        answers.append(self.enroll(code=old))
        _device_id, headers = self.device()
        self.store.close_code(self.enroll_id)
        answers.append(self.enroll())
        self.assertEqual([answers[0]] * 5, answers)
        self.assertEqual((403, "ENROLL_DENIED"), (answers[0][0], answers[0][1]["detail"]["code"]))
        self.assertEqual(200, self.judge(headers)[0])                                            # 이미 등록된 PC 는 그대로
        self.assertEqual(403, self.request("POST", "/addin/enroll", {"code": self.code}, {})[0])  # 애드인 표시 없음

    def test_manual_approval(self):
        self.auth["APPROVAL"] = "manual"
        body = self.enroll(pc_name="PC-01")[1]
        self.assertEqual("pending", body["status"])
        headers = {**ADDIN, "X-Moai-Device": body["token"]}
        session = self.request("GET", "/addin/session", headers=headers)
        self.assertEqual((200, "pending", body["check_number"]), (session[0], session[1]["status"], session[1]["check_number"]))
        status, answer = self.judge(headers)
        self.assertEqual((403, "DEVICE_PENDING"), (status, answer["detail"]["code"]))
        path = f"/addin/devices/{body['device_id']}/approve"
        self.assertEqual(401, self.request("POST", path, {}, headers)[0])                         # 스스로 승인 못 함
        self.assertEqual("PC-01", self.request("GET", "/addin/devices?status=pending", headers=self.admin)[1]["items"][0]["pc_name"])
        self.assertEqual(200, self.request("POST", path, {}, self.admin)[0])
        self.assertEqual(404, self.request("POST", path, {}, self.admin)[0])
        self.assertEqual(200, self.judge(headers)[0])

    def test_token_opens_only_listed_paths(self):   # SC-002 : 앱의 모든 경로를 훑음 (새 API 가 생겨도 걸리게)
        _device_id, headers = self.device()
        allowed = {("GET", "/addin/session"), ("POST", "/addin/classify"), ("POST", "/addin/confirm"),
                   ("POST", "/addin/confirm/{confirm_id}/written"), ("POST", "/addin/label/verify")}
        open_paths = {"/health", "/addin/enroll", *app_module.ADDIN_OPEN_PATHS, *app_module.WEB_UI_OPEN_PATHS}
        checked, opened = 0, set()
        schema_paths = [(route.path, method) for route in app_module.app.routes for method in (getattr(route, "methods", None) or [])
                        if hasattr(route, "dependant") and method != "HEAD"]
        for path, method in schema_paths:
            if path in open_paths:
                continue
            real_path = re.sub(r"\{confirm_id\}", "cfm-" + "0" * 32, path)
            real_path = re.sub(r"\{[^}]+\}", "x", real_path)
            status, _body = self.request(method, real_path, {} if method != "GET" else None, headers)
            checked += 1
            if status != 401:
                opened.add((method, path))
        self.assertGreater(checked, 60)
        self.assertEqual(allowed, opened)
        for path in ("/addin/classify/", "/addin//classify", "/addin/confirm/cfm-x/written", "/addin/classify%2f..%2fdevices"):
            self.assertIn(self.request("POST", path, {}, headers)[0], (307, 401, 404), path)   # 307 은 허용된 경로로 되돌리는 것뿐

    def test_off_is_unchanged(self):   # FR-011
        self.auth["METHODS"] = []
        self.assertNotIn("auth_methods", self.request("GET", "/addin/word/config")[1])
        self.assertEqual(401, self.enroll()[0])
        for method, path in (("POST", "/addin/enroll"), ("GET", "/addin/session"), ("GET", "/addin/devices")):
            self.assertEqual(404, self.request(method, path, {"code": "x"} if method == "POST" else None, self.admin)[0], path)
        body = self.judge(self.admin)[1]
        self.request("POST", "/addin/confirm", {"recommendation_id": body["recommendation_id"], "confirmed_grade": "S"}, self.admin)
        self.assertNotIn("auth_method", self.request("GET", "/addin/confirmations", headers=self.admin)[1]["items"][0])

    def test_wrong_settings_turn_addin_off(self):
        self.auth["APPROVAL"] = "x"
        self.assertEqual(404, self.request("GET", "/addin/word/config")[0])
        self.assertEqual(200, self.request("GET", "/health")[0])

    def test_open_manifest_has_no_code(self):   # FR-006
        self.assertNotIn(b"enroll", self.request("GET", "/addin/word/manifest.xml")[1])

    # US2 -----------------------------------------------------------------
    def test_revoke(self):
        first_id, first = self.device()
        _second_id, second = self.device()
        self.assertEqual(401, self.request("POST", f"/addin/devices/{first_id}/revoke", {}, second)[0])
        self.assertEqual(200, self.request("POST", f"/addin/devices/{first_id}/revoke", {"close_code": True}, self.admin)[0])
        self.assertEqual((403, "DEVICE_REVOKED"), (lambda answer: (answer[0], answer[1]["detail"]["code"]))(self.judge(first)))
        self.assertEqual(403, self.request("GET", "/addin/session", headers=first)[0])
        self.assertEqual(200, self.judge(second)[0])
        self.assertEqual(403, self.enroll()[0])                                                   # 코드도 끝남
        self.assertEqual(404, self.request("POST", f"/addin/devices/{first_id}/approve", {}, self.admin)[0])   # 막은 PC 를 승인으로 못 살림
        self.assertEqual(404, self.request("POST", "/addin/devices/dev-x/revoke", {}, self.admin)[0])
        listed = json.dumps(self.request("GET", "/addin/devices", headers=self.admin)[1])
        self.assertNotIn("sha256", listed)
        self.assertNotIn(first["X-Moai-Device"], listed)

    def test_expiry_slides(self):
        device_id, headers = self.device()
        self.judge(headers)
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE addin_devices SET expires_at = '2099-01-01', last_seen_at = '2020-01-01' WHERE device_id = ?", [device_id])
        self.judge(headers)
        device = self.store.list_devices()[0]
        self.assertTrue(device["last_seen_at"] > "2026" and device["expires_at"] < "2099")
        self.judge(headers)
        self.assertEqual(device["last_seen_at"], self.store.list_devices()[0]["last_seen_at"])    # 한 시간에 한 번만 씀
        with sqlite3.connect(self.db_path) as connection:
            connection.execute("UPDATE addin_devices SET expires_at = '2020-01-01'")
        self.assertEqual(401, self.judge(headers)[0])

    # US3 -----------------------------------------------------------------
    def test_windows_user(self):
        self.auth.update(METHODS=["windows", "device"], PROXY_SECRET=PROXY_SECRET)
        good = {**ADDIN, "X-Moai-Proxy-Secret": PROXY_SECRET, "X-Moai-User": "ORG%5Ckim".replace("%5C", "\\")}
        session = self.request("GET", "/addin/session", headers=good)[1]
        self.assertEqual(("windows", "ORG\\kim"), (session["method"], session["verified_user"]))
        for change in ({"X-Moai-Proxy-Secret": "x" * 40}, {"X-Moai-Proxy-Secret": ""}, {"X-Moai-User": ""}, {"X-Moai-User": "a\tb"}):
            self.assertEqual(401, self.request("GET", "/addin/session", headers={**good, **change})[0], change)
        self.assertEqual(401, self.request("GET", "/addin/session", headers={**ADDIN, "X-Moai-User": "ORG\\kim", "X-Forwarded-For": "127.0.0.1"})[0])
        self.assertEqual(401, self.request("GET", "/addin/devices", headers=good)[0])             # 윈도우 로그인도 관리 경로는 못 엶
        body = self.judge(good)[1]
        self.request("POST", "/addin/confirm", {"recommendation_id": body["recommendation_id"], "confirmed_grade": "S", "author": "남의 이름"}, good)
        row = self.request("GET", "/addin/confirmations", headers=self.admin)[1]["items"][0]
        self.assertEqual(("windows", "ORG\\kim", "남의 이름"), (row["auth_method"], row["verified_user"], row["author"]))

    def test_windows_user_twice_is_refused(self):   # 이용자가 끼워 넣은 머리글이 함께 오면
        import http.client
        self.auth.update(METHODS=["windows"], PROXY_SECRET=PROXY_SECRET)
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.putrequest("GET", "/addin/session")
        for name, value in (("X-Moai-Addin", "1"), ("X-Moai-Proxy-Secret", PROXY_SECRET), ("X-Moai-User", "boss"), ("X-Moai-User", "kim")):
            connection.putheader(name, value)
        connection.endheaders()
        self.assertEqual(401, connection.getresponse().status)

    # Polish --------------------------------------------------------------
    def test_no_leak_and_speed(self):   # SC-004 · SC-005
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            _device_id, headers = self.device()
            self.enroll(code="틀린-코드-표식")
            self.request("GET", f"/addin/word/taskpane.html?enroll={self.code}")
        with open(self.db_path, "rb") as database_file:
            everything = database_file.read() + output.getvalue().encode()
        for secret in (self.code, headers["X-Moai-Device"], "틀린-코드-표식"):
            self.assertNotIn(secret.encode(), everything)

        def times(given:dict) -> list:
            taken:list = []
            for _ in range(200):
                start_time = time.perf_counter()
                self.request("POST", "/addin/label/verify", {"properties": {}}, given)
                taken.append((time.perf_counter() - start_time) * 1000)
            return sorted(taken)
        times(self.admin)
        with_key, with_token = times(self.admin), times(headers)
        added = with_token[189] - with_key[189]
        print(f"*출입증 확인 : 중앙 {statistics.median(with_token) - statistics.median(with_key):+.2f}ms · p95 {added:+.2f}ms")
        self.assertLess(added, 10)

    # 관리 도구 -----------------------------------------------------------
    def test_tool(self):
        settings_path = os.path.join(self.work_dir, "s.yaml")
        with open(settings_path, "w", encoding="utf-8") as settings_file:
            yaml.safe_dump({"ADDIN": self.settings["ADDIN"], "SECURITY": {"API_KEY": API_KEY}}, settings_file, allow_unicode=True)

        def run(*arguments) -> tuple:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                return package_tool.main(["--settings", settings_path, "--db", self.db_path, *arguments]), output.getvalue()
        out_dir = os.path.join(self.work_dir, "배포")
        code, text = run("make", "--label", "본관 1차", "--max-devices", "2", "--out", out_dir)
        self.assertEqual(0, code, text)
        self.assertEqual(2, run("make", "--label", "또", "--max-devices", "2", "--out", out_dir)[0])   # 있는 폴더는 덮지 않음
        with open(os.path.join(out_dir, "manifest.xml"), encoding="utf-8") as manifest_file:
            codes = set(re.findall(r"taskpane\.html\?enroll=([\w-]+)", manifest_file.read()))
        self.assertEqual(1, len(codes))
        enroll_code = codes.pop()
        self.assertNotIn(enroll_code, text)
        self.assertTrue({"설치.bat", "제거.bat", "moai_addin_setup.ps1", "설치프로그램_명령.txt"} <= {__import__("unicodedata").normalize("NFC", name) for name in os.listdir(out_dir)})
        self.auth["APPROVAL"] = "manual"
        number = self.enroll(code=enroll_code)[1]["check_number"]
        self.assertIn(f"{number}  승인 대기", run("devices")[1])
        self.assertEqual(1, run("approve", "ZZZZZZ")[0])
        self.assertEqual(0, run("approve", number.lower())[0])
        self.assertIn("사용", run("devices", "--status", "active")[1])
        self.enroll(code=enroll_code)
        self.assertIn("1대를 승인", run("approve", "--all")[1])
        self.assertEqual(0, run("revoke", number, "--close-code")[0])
        self.assertIn("끝냄  2/2대", run("codes")[1])
        self.assertEqual(1, run("close", "enr-x")[0])


# MD-046 시험을 여기서 한 번 더 돌리지 않음 (준비 부분만 빌림)
for name in [name for name in dir(test_addin.AddinServerTest) if name.startswith("test_")]:
    if name not in AuthServerTest.__dict__:
        setattr(AuthServerTest, name, None)
del name


# 불러온 모듈의 시험 묶음이 이 파일에서 다시 잡히지 않게 (test_addin 은 모듈로만 가져옴)
if __name__ == "__main__":
    unittest.main()
