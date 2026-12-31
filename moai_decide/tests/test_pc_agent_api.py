#----------------------------------------------------------------------
# MD-040 직원 PC 에이전트용 서버 API 시험 — 모델 서버 없이 돈다
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_pc_agent_api
#----------------------------------------------------------------------

import contextlib
import hashlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import yaml                                                                            # noqa: E402
from fastapi.testclient import TestClient                                              # noqa: E402

import src.server.app as app_module                                                    # noqa: E402
import src.server.result_store as store_module                                         # noqa: E402
import tools.make_addin_package as package_tool                                        # noqa: E402
from src.server.addin_auth import AddinAuthStore                                       # noqa: E402
from src.server.job_queue import JobStore, JobWorker                                   # noqa: E402
from src.server.pc_agent_api import has_password, merge_pc_agent_settings                            # noqa: E402
from src.server.schemas import ClassifyRequest                                         # noqa: E402
from tests.test_doc_markings import FixedClassifier                                    # noqa: E402

API_KEY = "test-" + os.urandom(8).hex()
ADMIN = {"X-API-Key": API_KEY}


def body_of(number) -> bytes:
    return f"{number}번 문서입니다. 회의에서 정한 내용을 정리했습니다.\n".encode("utf-8") * 5


def sha256_of(body:bytes) -> str:
    return hashlib.sha256(body).hexdigest()


class AgentServerTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="md040_")
        self.addCleanup(folder.cleanup)
        self.work_dir = os.path.realpath(folder.name)
        self.tmp_dir = os.path.join(self.work_dir, "uploads")
        self.settings = {"PC_AGENT": {"ENABLED": True, "TMP_DIR": self.tmp_dir, "AUTH": {"APPROVAL": "auto", "ALLOWED_NETWORKS": ["127.0.0.0/8"]}},
                         "SECURITY": {"API_KEY": API_KEY, "ALLOWED_LOCAL_DIRS": [self.work_dir]}, "TRIAGE": {"SAMPLE_RATE": 0},
                         "ASYNC": {"ENABLED": True, "RETRY_DELAY_SEC": 0}, "WEB_UI": {"ENABLED": True}}
        self.classifier = FixedClassifier()
        self.store = store_module.ResultStore(os.path.join(self.work_dir, "results.db"))
        self.job_store = JobStore(db_path=self.store.db_path)
        for name, value in {"_load_settings": lambda: self.settings, "_g_classifier": self.classifier, "_g_llm_selfcheck": None, "_g_item_estimator": None,
                            "get_result_store": lambda: self.store, "_g_job_store": self.job_store, "_g_callback_sender": mock.Mock()}.items():
            patcher = mock.patch.object(app_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.worker = JobWorker(job_store=self.job_store, classify_func=app_module._run_async_job, settings_getter=lambda: self.settings,
                                on_finished=app_module._on_async_job_finished)
        self.service = app_module._g_pc_agent
        self.service.start()
        self.client = TestClient(app_module.app, client=("127.0.0.1", 50000))
        self.auth_store = AddinAuthStore(self.store.db_path)
        _enroll_id, self.code = self.auth_store.create_code("시험", 1, 10)

    def enroll(self, pc_name:str = "PC-A") -> dict:
        answer = self.client.post("/agent/enroll", json={"code": self.code, "user_name": "kim", "pc_name": pc_name})
        self.assertEqual(200, answer.status_code, answer.text)
        return {"X-Moai-Device": answer.json()["token"]}

    def upload(self, headers:dict, body:bytes, ext:str = ".txt", sha256:str = "", doc_key:str = "") -> object:
        return self.client.post("/agent/upload", content=body, headers={**headers, "X-Doc-Key": doc_key or os.urandom(16).hex(), "X-Doc-Ext": ext,
                                                                        "X-Content-SHA256": sha256 or sha256_of(body)})

    def work(self):
        while self.worker.process_one():
            pass

    def uploaded_files(self) -> list:
        return [name for _folder, _folders, names in os.walk(self.tmp_dir) for name in names]

    def judge_on_server(self, body:bytes, grade:str = "S"):
        path = os.path.join(self.work_dir, "server.txt")
        with open(path, "wb") as source_file:
            source_file.write(body)
        self.classifier.code = grade
        app_module._classify_and_save(ClassifyRequest(source_type="document", path=path), doc_id="DOC-1")

    # 해시 조회 -----------------------------------------------------------

    def test_hash_lookup(self):                                     # US1-2
        headers = self.enroll()
        self.judge_on_server(body_of(1), "S")
        known, unknown = self.client.post("/agent/grades/by-hash", json={"sha256": [sha256_of(body_of(1)), sha256_of(b"x")]}, headers=headers).json()
        self.assertEqual(("done", "S", True), (known["status"], known["grade"], known["is_current_policy"]))
        self.assertEqual({"sha256": sha256_of(b"x"), "status": "unknown"}, unknown)
        with mock.patch.object(app_module._g_policy_registry, "_version", "새 정책", create=True), \
                mock.patch.object(self.service, "policy_version_fn", lambda: "새 정책"):
            self.assertFalse(self.client.post("/agent/grades/by-hash", json={"sha256": [sha256_of(body_of(1))]}, headers=headers).json()[0]["is_current_policy"])

    def test_hash_lookup_limits(self):
        headers = self.enroll()
        self.settings["PC_AGENT"]["MAX_BATCH"] = 2
        for hashes in ([], ["0" * 64] * 3, ["짧음"], ["A" * 64]):
            self.assertEqual(422, self.client.post("/agent/grades/by-hash", json={"sha256": hashes}, headers=headers).status_code)

    # 업로드 --------------------------------------------------------------

    def test_upload_judge_and_delete(self):                         # US1-1, SC-005
        headers = self.enroll()
        self.classifier.code = "S"
        answer = self.upload(headers, body_of(1))
        self.assertEqual((202, "queued"), (answer.status_code, answer.json()["status"]))
        self.assertEqual(["document.txt"], self.uploaded_files())
        self.assertEqual("queued", self.client.get(f"/agent/jobs/{answer.json()['job_id']}", headers=headers).json()["status"])
        self.work()
        result = self.client.get(f"/agent/jobs/{answer.json()['job_id']}", headers=headers).json()
        self.assertEqual(("done", "S"), (result["status"], result["grade"]))
        self.assertEqual([], os.listdir(self.tmp_dir))

    def test_failed_judge_also_deletes(self):                       # SC-005
        headers = self.enroll()
        self.classifier.classify_with_rationale = mock.Mock(side_effect=RuntimeError("시험 오류"))
        with contextlib.redirect_stderr(io.StringIO()):
            job_id = self.upload(headers, body_of(1)).json()["job_id"]
            self.work()
        self.assertEqual("error", self.client.get(f"/agent/jobs/{job_id}", headers=headers).json()["status"])
        self.assertNotIn(self.work_dir, self.client.get(f"/agent/jobs/{job_id}", headers=headers).text)
        self.assertEqual([], os.listdir(self.tmp_dir))

    def test_password_files(self):
        headers = self.enroll()
        # 읽지 못한 파일에 암호 표시가 있을 때만 '암호' 라고 알림
        for body, is_locked in ((b"%PDF-1.7\ntrailer<</Encrypt 5 0 R>>", True), (b"%PDF-1.7\n broken", False)):
            job_id = self.upload(headers, body, ext=".pdf").json()["job_id"]
            self.work()
            answer = self.client.get(f"/agent/jobs/{job_id}", headers=headers).json()
            self.assertEqual(("error", is_locked), (answer["status"], "암호" in answer["message"]))

    def test_has_password(self):
        path = os.path.join(self.work_dir, "x")
        for manifest, expected in (("<m><encryption-data/></m>", True), ("<m/>", False)):
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("META-INF/manifest.xml", manifest)
            self.assertEqual(expected, has_password(path, ".hwpx"))
        for extension, streams, expected in ((".docx", {"EncryptedPackage": b""}, True), (".docx", {"WordDocument": b""}, False),
                                             (".hwp", {"FileHeader": bytes(36) + b"\x03\0\0\0"}, True), (".hwp", {"FileHeader": bytes(36) + b"\x01\0\0\0"}, False)):
            ole = mock.MagicMock()
            ole.__enter__.return_value = ole
            ole.exists.side_effect = streams.__contains__
            ole.openstream.side_effect = lambda name, streams=streams: io.BytesIO(streams[name])
            with mock.patch("olefile.isOleFile", return_value=True), mock.patch("olefile.OleFileIO", return_value=ole):
                self.assertEqual(expected, has_password(path, extension), (extension, streams))

    def test_left_over_files_are_removed_on_start(self):
        headers = self.enroll()
        self.upload(headers, body_of(1))                            # 판정을 기다리는 파일은 남아야 함
        os.makedirs(os.path.join(self.tmp_dir, f"pc_{os.getpid()}_{'0' * 32}"))
        os.makedirs(os.path.join(self.tmp_dir, "남의폴더"))
        self.service.start()
        self.assertEqual(["document.txt"], self.uploaded_files())
        self.assertEqual(2, len(os.listdir(self.tmp_dir)))
        self.work()
        self.assertEqual(["남의폴더"], os.listdir(self.tmp_dir))

    def test_same_content_is_one_job(self):                         # FR-004
        first, second = self.enroll("PC-A"), self.enroll("PC-B")
        job_a, job_b = self.upload(first, body_of(1)).json(), self.upload(second, body_of(1)).json()
        self.assertEqual(job_a["job_id"], job_b["job_id"])
        self.work()
        for headers in (first, second):
            self.assertEqual("done", self.client.get(f"/agent/jobs/{job_a['job_id']}", headers=headers).json()["status"])
        self.assertEqual("done", self.upload(self.enroll("PC-C"), body_of(1)).json()["status"])      # 이미 판정한 본문은 받지 않음
        self.assertEqual(1, self.store.count_results())

    def test_wrong_uploads_leave_nothing(self):
        headers = self.enroll()
        self.settings["PC_AGENT"]["MAX_FILE_MB"] = 1
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
        for status, answer in ((400, self.upload(headers, body_of(1), sha256="0" * 64)), (400, self.upload(headers, b"")),
                               (400, self.upload(headers, body_of(1), doc_key="../x")), (415, self.upload(headers, body_of(1), ext=".exe")),
                               (415, self.upload(headers, body_of(1), ext="../a.txt")), (413, self.upload(headers, b"a" * (1024 * 1024 + 1)))):
            self.assertEqual(status, answer.status_code, answer.text)
        self.upload(headers, png, ext=".txt")                       # 이름만 글인 그림
        self.work()
        self.assertEqual([], os.listdir(self.tmp_dir))

    def test_waiting_limits(self):
        headers = self.enroll()
        self.settings["PC_AGENT"]["MAX_WAITING_PER_PC"] = 2
        self.assertEqual([202, 202, 429], [self.upload(headers, body_of(number)).status_code for number in range(3)])
        self.assertEqual(202, self.upload(self.enroll("PC-B"), body_of(3)).status_code)
        self.settings["ASYNC"]["MAX_QUEUE"] = 3
        self.assertEqual(429, self.upload(self.enroll("PC-C"), body_of(4)).status_code)
        self.assertEqual(3, len(self.uploaded_files()))

    # 출입증 --------------------------------------------------------------

    def test_device_opens_only_agent_paths(self):                   # SC-004
        headers = self.enroll()
        opened = []
        for route in app_module.app.routes:
            for method in getattr(route, "methods", None) or []:
                path = route.path.replace("{job_id}", "j_" + "0" * 32)
                if method in ("HEAD", "OPTIONS") or path in ("/health", "/agent/enroll", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
                    continue
                if path.startswith("/ui") or path.startswith("/addin/word"):
                    continue                                        # 화면 틀(자료 없음)
                if self.client.request(method, path, headers=headers).status_code != 401:
                    opened.append(f"{method} {path}")
        self.assertEqual(["GET /agent/jobs/j_" + "0" * 32, "GET /agent/session", "POST /agent/grades/by-hash", "POST /agent/inventory", "POST /agent/upload"], sorted(opened))

    def test_api_key_alone_is_not_a_device(self):
        self.assertEqual(401, self.client.get("/agent/session", headers=ADMIN).status_code)
        self.assertEqual(401, self.client.get("/agent/session").status_code)

    def test_addin_and_agent_tokens_do_not_mix(self):
        addin = self.auth_store.enroll(self.code, "active", 1, "", "", "127.0.0.1")
        self.assertEqual(401, self.client.get("/agent/session", headers={"X-Moai-Device": addin["token"]}).status_code)
        self.assertIsNone(self.auth_store.find_device(self.enroll()["X-Moai-Device"], 1))
        code = self.auth_store.list_codes()[0]
        self.assertEqual((1, 1), (code["used_count"], code["agent_used_count"]))

    def test_other_pc_job_is_hidden(self):
        job_id = self.upload(self.enroll("PC-A"), body_of(1)).json()["job_id"]
        self.assertEqual(404, self.client.get(f"/agent/jobs/{job_id}", headers=self.enroll("PC-B")).status_code)

    def test_pending_and_revoked(self):                             # US2-3
        self.settings["PC_AGENT"]["AUTH"] = {"APPROVAL": "manual"}
        headers = self.enroll()
        self.assertEqual("pending", self.client.get("/agent/session", headers=headers).json()["status"])
        self.assertEqual("DEVICE_PENDING", self.upload(headers, body_of(1)).json()["detail"]["code"])
        device_id = self.auth_store.list_devices()[0]["device_id"]
        self.auth_store.approve(device_id)
        self.assertIn(".hwp", self.client.get("/agent/session", headers=headers).json()["limits"]["extensions"])
        self.auth_store.revoke(device_id, is_code_closed=False)
        self.assertEqual("DEVICE_REVOKED", self.upload(headers, body_of(1)).json()["detail"]["code"])

    def test_wrong_code_and_limit(self):
        self.assertEqual(403, self.client.post("/agent/enroll", json={"code": "틀림"}).status_code)
        _enroll_id, self.code = self.auth_store.create_code("한 대", 1, 1)
        self.enroll()
        self.assertEqual(403, self.client.post("/agent/enroll", json={"code": self.code}).status_code)

    def test_old_table_gets_new_columns(self):
        path = os.path.join(self.work_dir, "old.db")
        with contextlib.closing(sqlite3.connect(path)) as connection:
            connection.execute("CREATE TABLE addin_devices (device_id TEXT PRIMARY KEY, token_sha256 TEXT NOT NULL UNIQUE, enroll_id TEXT NOT NULL, status TEXT NOT NULL, "
                               "user_name TEXT, pc_name TEXT, client_ip TEXT, created_at TEXT NOT NULL, last_seen_at TEXT, expires_at TEXT NOT NULL)")
            connection.execute("INSERT INTO addin_devices VALUES ('dev-1', 'x', 'enr-1', 'active', NULL, NULL, NULL, '2026-12-30', NULL, '2099-01-01')")
            connection.commit()
        self.assertEqual("addin", AddinAuthStore(path).list_devices()[0]["scope"])

    # 켜고 끄기 -------------------------------------------------------------

    def test_disabled_is_404(self):                                 # FR-010
        self.settings["PC_AGENT"]["ENABLED"] = False
        for method, path in (("POST", "/agent/enroll"), ("GET", "/agent/session"), ("GET", "/agent/report"), ("GET", "/ui/agents")):
            self.assertEqual(404, self.client.request(method, path, json={"code": "x"} if method == "POST" else None, headers=ADMIN).status_code, path)

    def test_settings_are_checked(self):
        self.assertEqual("", merge_pc_agent_settings(self.settings)[1])
        for section, change in (("SECURITY", {"API_KEY": "", "ALLOWED_LOCAL_DIRS": [self.work_dir]}), ("ASYNC", {"ENABLED": False}),
                                ("SECURITY", {"API_KEY": "k", "ALLOWED_LOCAL_DIRS": ["/다른곳"]}), ("PC_AGENT", {"ENABLED": True, "AUTH": {"APPROVAL": "auto"}})):
            self.assertTrue(merge_pc_agent_settings({**self.settings, section: change})[1], section)
        self.assertIn("PC_AGENT.AUTH", merge_pc_agent_settings({**self.settings, "PC_AGENT": {"AUTH": {"APPROVAL": "x"}}})[1])

    # 목록 · 리포트 -----------------------------------------------------------

    def send_inventory(self, headers:dict, grades:str, **more):
        items = [{"doc_key": f"{index:032x}", "ext": ".hwp", "sha256": "0" * 64, "grade": grade if grade != "?" else None, "item_no": "5" if grade == "S" else None,
                  "status": "done" if grade != "?" else "pending", "file_name": f"예산안{index}.hwp", **more} for index, grade in enumerate(grades)]
        scan = {"scan_id": os.urandom(16).hex(), "scanned_at": "2026-12-31T10:00:00+09:00", "digest": sha256_of(grades.encode())}
        self.assertTrue(self.client.post("/agent/inventory", json=scan, headers=headers).json()["need_items"])
        half = len(items) // 2
        for part, is_last in ((items[:half], False), (items[half:], True)):
            self.assertEqual(200, self.client.post("/agent/inventory", json={**scan, "items": part, "is_last": is_last}, headers=headers).status_code)
        return scan

    def report(self, **query) -> dict:
        return self.client.get("/agent/report", params=query, headers=ADMIN).json()

    def test_report_counts(self):                                   # US5-1, US5-2
        first, second = self.enroll("PC-A"), self.enroll("PC-B")
        self.enroll("PC-C")
        self.send_inventory(first, "SSSOOOOOOOOOO?")
        self.send_inventory(second, "C")
        pcs = {pc["pc_name"]: pc for pc in self.report()["devices"]}
        self.assertEqual({"C": 0, "S": 3, "O": 10, "unknown": 1}, pcs["PC-A"]["counts"])
        self.assertEqual({"C": 1, "S": 0, "O": 0, "unknown": 0}, pcs["PC-B"]["counts"])
        self.assertEqual(("ok", "never"), (pcs["PC-A"]["state"], pcs["PC-C"]["state"]))
        self.assertEqual((3, "5", None), (len(pcs["PC-A"]["items"]), pcs["PC-A"]["items"][0]["item_no"], pcs["PC-A"]["items"][0]["file_name"]))
        with open(self.store.db_path, "rb") as db_file:
            self.assertNotIn("예산안".encode("utf-8"), db_file.read())
        self.assertEqual(["PC-B"], [pc["pc_name"] for pc in self.report(device=pcs["PC-B"]["check_number"])["devices"]])
        self.assertEqual([], next(pc for pc in self.report(grade="C")["devices"] if pc["pc_name"] == "PC-A")["items"])

    def test_new_scan_replaces_old_and_partial_is_ignored(self):
        headers = self.enroll()
        self.send_inventory(headers, "SSS")
        scan = {"scan_id": "f" * 32, "scanned_at": "2026-12-31T10:00:00Z", "digest": "1" * 64, "items": [], "is_last": False}
        item = {"doc_key": "e" * 32, "ext": ".hwp", "grade": "C", "status": "done"}
        self.client.post("/agent/inventory", json={**scan, "items": [item]}, headers=headers)
        self.assertEqual(3, self.report()["devices"][0]["counts"]["S"])      # 도중에 끊긴 목록은 보이지 않음
        self.assertEqual(0, self.report()["devices"][0]["counts"]["C"])
        scan = self.send_inventory(headers, "O")
        self.assertEqual({"C": 0, "S": 0, "O": 1, "unknown": 0}, self.report()["devices"][0]["counts"])
        self.assertFalse(self.client.post("/agent/inventory", json=scan, headers=headers).json()["need_items"])

    def test_file_names_only_when_allowed(self):                    # US5-3, FR-015
        headers = self.enroll()
        self.settings["PC_AGENT"]["REPORT_FILE_NAMES"] = True
        self.send_inventory(headers, "S", file_name="C:\\Users\\kim\\=예산안.hwp")
        self.assertEqual("=예산안.hwp", self.report()["devices"][0]["items"][0]["file_name"])
        text = self.client.get("/agent/report", params={"format": "csv"}, headers=ADMIN).content.decode("utf-8")
        self.assertTrue(text.startswith("\ufeffPC,"))
        self.assertIn("'=예산안.hwp", text)                         # 엑셀이 수식으로 읽지 않게
        self.assertNotIn("Users", text)

    def test_wrong_inventory(self):
        scan = {"scan_id": "f" * 32, "scanned_at": "2026-12-31T10:00:00Z", "digest": "1" * 64, "is_last": True}
        item = {"doc_key": "e" * 32, "ext": ".hwp", "grade": "C", "status": "done"}
        headers = self.enroll()
        for change in ({"classified_at": "어제"}, {"grade": "X"}, {"doc_key": "../a"}, {"ext": "hwp;"}):
            self.assertEqual(422, self.client.post("/agent/inventory", json={**scan, "items": [{**item, **change}]}, headers=headers).status_code, change)
        self.assertEqual(400, self.client.post("/agent/inventory", json={**scan, "items": [{**item, "status": "x"}]}, headers=headers).status_code)

    def test_stale_pc(self):                                        # US5-4
        self.send_inventory(self.enroll(), "S")
        with contextlib.closing(sqlite3.connect(self.store.db_path)) as connection:
            connection.execute("UPDATE agent_scans SET received_at = '2026-01-01T00:00:00+00:00'")
            connection.commit()
        self.assertEqual("stale", self.report()["devices"][0]["state"])
        self.assertIn("스캔 멈춤", self.client.get("/agent/report", params={"format": "csv"}, headers=ADMIN).text)

    def test_report_is_for_managers(self):                          # FR-014
        self.assertEqual(401, self.client.get("/agent/report", headers=self.enroll()).status_code)
        self.assertEqual(401, self.client.get("/agent/report").status_code)
        page = self.client.get("/ui/agents")
        self.assertEqual(200, page.status_code)
        self.assertIn("default-src 'none'", page.headers["Content-Security-Policy"])

    # 관리 도구 -------------------------------------------------------------

    def test_package_tool_works_without_addin(self):
        settings_path = os.path.join(self.work_dir, "settings.yaml")
        with open(settings_path, "w", encoding="utf-8") as settings_file:
            yaml.safe_dump({**self.settings, "ADDIN": {"PUBLIC_BASE_URL": "https://moai.example:9100"}}, settings_file)
        output = io.StringIO()
        common = ["--settings", settings_path, "--db", self.store.db_path]
        out_dir = os.path.join(self.work_dir, "배포")
        with contextlib.redirect_stdout(output):
            self.assertEqual(0, package_tool.main(common + ["make", "--label", "1차", "--max-devices", "5", "--out", out_dir]))
            self.enroll()
            self.assertEqual(0, package_tool.main(common + ["devices"]))
        self.assertEqual(["설치프로그램_명령.txt"], os.listdir(out_dir))
        with open(os.path.join(out_dir, "설치프로그램_명령.txt"), encoding="utf-8") as command_file:
            self.assertIn("ADDLOCAL=PcAgent", command_file.read())
        self.assertIn("PC 에이전트", output.getvalue())


if __name__ == "__main__":
    unittest.main()
