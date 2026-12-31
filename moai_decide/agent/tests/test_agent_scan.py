#----------------------------------------------------------------------
# MD-040 PC 에이전트 시험 — 진짜 서버(가짜 판정기)를 127.0.0.1 에 띄우고 돌림. 모델 서버는 필요 없음
# - 실행 : cd moai_decide && .venv/bin/python -m unittest agent.tests.test_agent_scan
#----------------------------------------------------------------------

import contextlib
import io
import os
import socket
import sys
import threading
import time
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import uvicorn                                                                    # noqa: E402
import yaml                                                                       # noqa: E402

import src.server.app as app_module                                               # noqa: E402
from agent.moai_agent import __main__ as agent_main                               # noqa: E402
from agent.moai_agent import client as client_module                              # noqa: E402
from agent.moai_agent import scanner as scanner_module                            # noqa: E402
from agent.moai_agent import snapshot                                             # noqa: E402
from agent.moai_agent.client import AgentClient, load_token                       # noqa: E402
from agent.moai_agent.config import ConfigError, is_upload_time, load_settings, remove_nested   # noqa: E402
from agent.moai_agent.scanner import AlreadyRunning, Scanner, scan_lock           # noqa: E402
from agent.moai_agent.ui import build_page, count_grades                          # noqa: E402
from tests import test_pc_agent_api                                               # noqa: E402
from tests.test_pc_agent_api import ADMIN, body_of                                # noqa: E402


class LiveServerTest(unittest.TestCase):

    def setUp(self):
        # 서버 준비는 tests/test_pc_agent_api.py 의 것을 빌려 씀
        self.base = test_pc_agent_api.AgentServerTest("test_hash_lookup")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=self.port, log_level="error", lifespan="off"))
        self.requests:list = []                                    # 서버에 온 요청 (방식, 주소)
        thread = threading.Thread(target=self.server.run, daemon=True)
        thread.start()
        while not self.server.started:
            time.sleep(0.01)
        self.addCleanup(thread.join, 5)
        self.addCleanup(setattr, self.server, "should_exit", True)
        self.folder = os.path.join(self.base.work_dir, "바탕화면")
        self.data_dir = os.path.join(self.base.work_dir, "agent")
        os.makedirs(self.folder)
        os.makedirs(self.data_dir)
        self.settings = self.make_settings()

    def make_settings(self, **more) -> dict:
        path = os.path.join(self.base.work_dir, "agent_settings.yaml")
        given = {"server": f"http://127.0.0.1:{self.port}", "enroll_code": self.base.code, "folders": [self.folder], "upload_window": "", "wait_result_sec": 0, **more}
        with open(path, "w", encoding="utf-8") as config_file:
            yaml.safe_dump(given, config_file, allow_unicode=True)
        self.config_path = path
        return load_settings(path)

    def put(self, name:str, body:bytes) -> str:
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as source_file:
            source_file.write(body)
        return path

    # 한 번 스캔. 진짜 요청을 적어 둠
    def scan(self, **options) -> dict:
        store = snapshot.LocalStore(self.data_dir)
        client = AgentClient(server=self.settings["server"], data_dir=self.data_dir)
        send = client.request

        def record(method, path, body=None, headers={}):
            self.requests.append((method, path, dict(headers), body if isinstance(body, bytes) else b""))
            return send(method, path, body, headers)

        client.request = record
        try:
            result = Scanner(settings=self.settings, store=store, client=client, **options).run()
            self.rows = {os.path.relpath(path, self.folder): row for path, row in store.load().items()}
            return result
        finally:
            store.close()

    def paths_asked(self) -> list:
        return [path for _method, path, _headers, _body in self.requests]

    # US1 ---------------------------------------------------------------

    def test_only_unknown_files_are_uploaded(self):                 # US1-1 ~ 3, 5건 중 2건은 이미 판정
        for number in range(2):
            self.base.judge_on_server(body_of(number), "O")
        self.base.classifier.code = "S"
        for number in range(5):
            self.put(f"문서{number}.txt", body_of(number))
        first = self.scan()
        self.assertEqual((5, 5, 3, ""), (first["files"], first["hashed"], first["uploaded"], first["message"]))
        self.base.work()
        second = self.scan()
        self.assertEqual((0, 0), (second["hashed"], second["uploaded"]))
        self.assertEqual({"C": 0, "S": 3, "O": 2, "unknown": 0}, count_grades(list(self.rows.values())))
        self.requests.clear()
        third = self.scan()
        self.assertEqual((0, 0, 0), (third["hashed"], third["asked"], third["uploaded"]))
        self.assertEqual(["/agent/session", "/agent/inventory"], self.paths_asked())     # 살아 있다는 것만 알림

    def test_changed_file_only(self):                               # US1-4
        self.put("a.txt", body_of(1))
        self.put("b.txt", body_of(2))
        self.scan()
        self.base.work()
        self.scan()
        self.put("a.txt", body_of(33))
        result = self.scan()
        self.assertEqual((1, 1, 1), (result["hashed"], result["asked"], result["uploaded"]))
        self.assertEqual(("uploaded", "done"), (self.rows["a.txt"]["status"], self.rows["b.txt"]["status"]))

    def test_waits_for_result(self):
        self.settings = self.make_settings(wait_result_sec=30)
        self.put("a.txt", body_of(1))
        self.scan(sleep_fn=lambda _seconds: self.base.work())
        self.assertEqual("done", self.rows["a.txt"]["status"])

    def test_server_down_then_retry(self):                          # US1-5
        self.put("a.txt", body_of(1))
        real = self.settings["server"]
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            self.settings["server"] = f"http://127.0.0.1:{closed.getsockname()[1]}"
        self.assertIn("다음 스캔에 다시", self.scan()["message"])
        self.assertEqual("pending", self.rows["a.txt"]["status"])
        self.settings["server"] = real
        result = self.scan()
        self.assertEqual((0, 1), (result["hashed"], result["uploaded"]))

    def test_same_content_uploaded_once(self):
        self.put("a.txt", body_of(1))
        self.put("보관/a 사본.txt", body_of(1))
        self.assertEqual(1, self.scan()["uploaded"])
        self.base.work()
        self.scan()
        self.assertEqual(["done", "done"], [row["status"] for row in self.rows.values()])

    def test_skipped_files(self):
        for name in ("~$열린문서.docx", "임시.tmp", "AppData/x.txt", "그림.png"):
            self.put(name, body_of(1))
        self.put("빈.txt", b"")
        os.symlink("/etc", os.path.join(self.folder, "링크"))
        locked = self.put("잠김.txt", body_of(2))
        cloud = self.put("구름.txt", body_of(3))
        real_walk = snapshot.walk_folder

        def walk(root, extensions, exclude):                        # 맥에는 자리 표시 파일이 없어 그 표시만 흉내
            for item in real_walk(root, extensions, exclude):
                yield {**item, "is_cloud": item["path"] == cloud}

        with mock.patch.object(scanner_module, "walk_folder", walk):
            os.chmod(locked, 0)
            self.assertEqual(0, self.scan()["uploaded"])
            self.assertEqual({"잠김.txt", "구름.txt"}, set(self.rows))
            self.assertEqual(("skipped", "skipped"), (self.rows["잠김.txt"]["status"], self.rows["구름.txt"]["status"]))
            os.chmod(locked, 0o600)
            self.assertEqual(1, self.scan()["uploaded"])

    def test_deleted_and_unreadable_folders(self):
        kept = self.put("잠긴폴더/a.txt", body_of(1))
        gone = self.put("b.txt", body_of(2))
        self.scan()
        os.remove(gone)
        os.chmod(os.path.dirname(kept), 0)
        self.addCleanup(os.chmod, os.path.dirname(kept), 0o700)
        self.scan()
        self.assertEqual(["잠긴폴더/a.txt"], list(self.rows))

    def test_failed_judge_is_shown_and_retried(self):
        self.put("a.txt", body_of(1))
        self.scan()
        judge = self.base.classifier.classify_with_rationale
        self.base.classifier.classify_with_rationale = mock.Mock(side_effect=RuntimeError("시험"))
        with contextlib.redirect_stderr(io.StringIO()):
            self.base.work()
        self.scan()
        self.assertEqual(("error", 1), (self.rows["a.txt"]["status"], self.rows["a.txt"]["attempts"]))
        self.assertEqual(0, self.scan()["uploaded"])                # 바로 다시 올리지 않음
        self.base.classifier.classify_with_rationale = judge
        self.settings["recheck_hours"] = 0
        self.assertEqual(1, self.scan()["uploaded"])
        self.base.work()
        self.scan()
        self.assertEqual("done", self.rows["a.txt"]["status"])

    def test_reviewed_grade_reaches_pc(self):                       # 서버에서 사람이 고친 등급
        self.base.judge_on_server(body_of(1), "O")
        self.put("a.txt", body_of(1))
        self.scan()
        self.assertEqual("O", self.rows["a.txt"]["grade"])
        self.base.judge_on_server(body_of(1), "S")
        self.scan()
        self.assertEqual("O", self.rows["a.txt"]["grade"])          # 하루 안에는 다시 묻지 않음
        self.settings["recheck_hours"] = 0
        self.scan()
        self.assertEqual("S", self.rows["a.txt"]["grade"])

    # SC-003 ---------------------------------------------------------------

    def test_no_name_or_path_is_sent(self):
        self.put("비밀이름_예산안.txt", body_of(1))
        self.scan()
        self.base.work()
        self.scan()
        sent = repr([(path, headers, body.decode("utf-8")) for _method, path, headers, body in self.requests])
        with open(self.base.store.db_path, "rb") as db_file:
            stored = db_file.read()
        for word in ("비밀이름", "바탕화면"):
            self.assertNotIn(word, sent)
            self.assertNotIn(word.encode("unicode_escape").decode(), sent.replace("\\\\", "\\"))
            self.assertNotIn(word.encode("utf-8"), stored)

    def test_name_is_sent_only_when_server_wants(self):
        self.put("폴더/예산안.txt", body_of(1))
        self.scan()
        self.base.settings["PC_AGENT"]["REPORT_FILE_NAMES"] = True
        self.scan()
        item = "".join(body.decode("utf-8") for _method, path, _headers, body in self.requests if path == "/agent/inventory")
        self.assertIn('"file_name": "\\uc608\\uc0b0\\uc548.txt"', item)
        self.assertNotIn("\\ud3f4\\ub354", item)

    # US2 ------------------------------------------------------------------

    def test_revoked_pc_stops(self):                                # US2-3
        self.put("a.txt", body_of(1))
        self.scan()
        self.base.auth_store.revoke(self.base.auth_store.list_devices()[0]["device_id"], is_code_closed=False)
        self.put("b.txt", body_of(2))
        result = self.scan()
        self.assertEqual(0, result["uploaded"])
        self.assertIn("관리자에게 문의", result["message"])

    def test_waits_for_approval(self):
        self.base.settings["PC_AGENT"]["AUTH"] = {"APPROVAL": "manual"}
        self.put("a.txt", body_of(1))
        self.assertIn("승인을 기다리고", self.scan()["message"])
        self.base.auth_store.approve(self.base.auth_store.list_devices()[0]["device_id"])
        self.assertEqual(1, self.scan()["uploaded"])
        self.assertEqual(1, len(self.base.auth_store.list_devices()))

    def test_lost_token_enrolls_again(self):
        self.scan()
        client_module.save_token(self.data_dir, "없는출입증".encode("unicode_escape").decode())
        self.assertEqual("", self.scan()["message"])
        self.assertEqual(2, len(self.base.auth_store.list_devices()))
        self.assertEqual(0o600, os.stat(os.path.join(self.data_dir, client_module.TOKEN_FILE)).st_mode & 0o777)

    def test_wrong_code(self):
        self.settings["enroll_code"] = "틀린코드"
        self.assertIn("등록하지 못했습니다", self.scan()["message"])
        self.assertEqual("", load_token(self.data_dir))

    # US3 ------------------------------------------------------------------

    def test_upload_window(self):                                   # US3-1
        self.settings["upload_window"] = "18:00-08:00"
        self.put("a.txt", body_of(1))
        result = self.scan(now_fn=lambda: datetime(2026, 12, 31, 14, 0))
        self.assertEqual((1, 0, "pending"), (result["asked"], result["uploaded"], self.rows["a.txt"]["status"]))
        self.assertEqual(1, self.scan(now_fn=lambda: datetime(2026, 12, 31, 19, 0))["uploaded"])

    def test_size_and_count_limits(self):                           # US3-2
        self.settings.update(max_file_mb=1, max_uploads_per_run=2)
        self.put("큰.txt", b"a" * (1024 * 1024 + 1))
        for number in range(3):
            self.put(f"{number}.txt", body_of(number))
        self.assertEqual(2, self.scan()["uploaded"])
        self.assertEqual(("skipped", "너무 큼"), (self.rows["큰.txt"]["status"], self.rows["큰.txt"]["note"]))
        result = self.scan()
        self.assertEqual((0, 1), (result["hashed"], result["uploaded"]))

    def test_server_limits_win(self):
        self.base.settings["PC_AGENT"].update(MAX_FILE_MB=1, EXTENSIONS=[".pdf", ".txt"])
        self.put("큰.txt", b"a" * (1024 * 1024 + 1))
        self.put("문서.hwp", body_of(1))
        self.assertEqual(0, self.scan()["uploaded"])
        self.assertEqual(["너무 큼", "서버가 받지 않는 형식"], sorted(row["note"] for row in self.rows.values()))

    def test_busy_server(self):
        self.base.settings["PC_AGENT"]["MAX_WAITING_PER_PC"] = 1
        self.put("a.txt", body_of(1))
        self.put("b.txt", body_of(2) * 100000)                       # 큰 본문을 다 받기 전에 거절해도 답을 읽는지
        self.put("c.txt", body_of(3) * 100000)
        result = self.scan()
        self.assertIn("바빠", result["message"])
        self.assertEqual(1, result["uploaded"])

    # US5 ------------------------------------------------------------------

    def test_report_equals_pc_screen(self):                         # SC-006
        for index, grade in enumerate("CSSOO"):
            self.base.judge_on_server(body_of(index), grade)
            self.put(f"{index}.txt", body_of(index))
        self.put("new.txt", body_of(99))
        self.scan()
        report = self.base.client.get("/agent/report", headers=ADMIN).json()["devices"][0]
        self.assertEqual(count_grades(list(self.rows.values())), report["counts"])
        self.assertEqual({"C": 1, "S": 2, "O": 2, "unknown": 1}, report["counts"])

    # 실행 프로그램 -----------------------------------------------------------

    def test_command_line(self):
        self.put("<b>a.txt", body_of(1))
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(agent_main.webbrowser, "open") as opened:
            for command in ("scan", "status", "ui"):
                self.assertEqual(0, agent_main.main([command, "--config", self.config_path, "--data-dir", self.data_dir]))
        self.assertIn("업로드 1", output.getvalue())
        self.assertIn("등급 없음 1", output.getvalue())
        with open(opened.call_args.args[0].removeprefix("file://"), encoding="utf-8") as page_file:
            page = page_file.read()
        self.assertIn("&lt;b&gt;a.txt", page)
        with open(os.path.join(self.data_dir, "agent.log"), encoding="utf-8") as log_file:
            self.assertNotIn("a.txt", log_file.read())

    def test_one_scan_at_a_time(self):
        with scan_lock(self.data_dir):
            with self.assertRaises(AlreadyRunning):
                with scan_lock(self.data_dir):
                    pass
        with scan_lock(self.data_dir):
            pass


class PartsTest(unittest.TestCase):

    def test_upload_time(self):
        for window, hour, expected in (("18:00-08:00", 19, True), ("18:00-08:00", 7, True), ("18:00-08:00", 8, False), ("18:00-08:00", 14, False),
                                       ("09:00-12:00", 9, True), ("09:00-12:00", 12, False), ("", 14, True)):
            self.assertEqual(expected, is_upload_time(window, datetime(2026, 12, 31, hour)), (window, hour))

    def test_bad_settings(self):
        with mock.patch("builtins.open", mock.mock_open(read_data="")):
            for given in ({"server": "http://10.0.0.1:9100"}, {"server": "https://a/b"}, {"server": "https://a", "upload_window": "밤"}, {"server": "https://a", "모름": 1},
                          {"server": "https://a", "folders": "x"}, {"server": "https://a", "max_file_mb": -1}, {}):
                with mock.patch.object(yaml, "safe_load", return_value=given), self.assertRaises(ConfigError, msg=given):
                    load_settings("x")

    def test_nested_folders(self):
        self.assertEqual(["/a", "/ab"], remove_nested(["/a/b", "/a", "/ab", "/a"]))

    def test_purge_refuses_links(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            real, link = os.path.join(os.path.realpath(folder), "real"), os.path.join(os.path.realpath(folder), "link")
            os.makedirs(real)
            os.symlink(real, link)
            for name in ("agent.db", "남의것.txt"):
                open(os.path.join(real, name), "w").close()
            agent_main.remove_data(link)
            self.assertEqual(2, len(os.listdir(real)))
            agent_main.remove_data(real)
            self.assertEqual(["남의것.txt"], os.listdir(real))

    def test_page_explains_state(self):
        row = {**snapshot.new_row("/x/a.hwp"), "status": "done", "grade": "S", "item_no": "5", "is_review_pending": 1, "is_current_policy": 0,
               "classified_at": "2026-12-31T10:02:00+00:00"}
        page = build_page([row], "이 PC 는 사용이 막혔습니다.", "")
        for text in ("비공개 5호 · 담당자 확인 전 · 옛 기준으로 판정", "사용이 막혔습니다", "S 민감"):
            self.assertIn(text, page)


if __name__ == "__main__":
    unittest.main()
