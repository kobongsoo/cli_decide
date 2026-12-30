#----------------------------------------------------------------------
# MD-037 최소 웹 화면 시험 — 모델 서버 · 인터넷 없이 돈다
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_web_ui
# - httpx 가 없어 TestClient 를 못 쓰므로, 진짜 uvicorn 을 빈 포트에 띄우고 표준 http.client 로 부른다
#----------------------------------------------------------------------

import contextlib
import copy
import http.client
import http.server
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
from unittest import mock

import uvicorn

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.server.app as app_module                                      # noqa: E402
import src.server.result_store as store_module                           # noqa: E402
import src.server.url_fetch as url_fetch                                 # noqa: E402
import src.server.web_ui as web_ui                                       # noqa: E402
from src.server.file_kind import decide_kind, extension_groups           # noqa: E402
from src.server.schemas import ClassifyRequest                           # noqa: E402
from src.server.triage import REVIEW_REASONS_BY_RISK                     # noqa: E402
from tests.test_fingerprint import ProbFakeClassifier                    # noqa: E402

AUDIO = [".mp3", ".wav", ".m4a"]
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
UI = {"X-Moai-Ui": "1"}


def zip_bytes(member:str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zip_file:
        zip_file.writestr(member, "x")
    return buffer.getvalue()


#######################################################################################################
# 주소 검사 (FR-005c · 005d)
#######################################################################################################
class UrlTest(unittest.TestCase):

    def test_youtube_is_normalized(self):
        for url in ["https://youtu.be/abcdefghijk?si=비밀", "https://www.youtube.com/watch?v=abcdefghijk&list=PL1",
                    "https://m.youtube.com/shorts/abcdefghijk", "http://YouTube.com/watch?v=abcdefghijk"]:
            self.assertEqual("https://www.youtube.com/watch?v=abcdefghijk", url_fetch.normalize_youtube_url(url))

    def test_look_alike_is_not_youtube(self):
        for url in ["https://evil.example/?u=youtube.com", "https://youtube.com.evil.example/watch?v=abcdefghijk",
                    "https://notyoutube.com/watch?v=abcdefghijk"]:
            self.assertEqual("", url_fetch.normalize_youtube_url(url))

    def test_youtube_without_video_is_refused(self):
        for url in ["https://www.youtube.com/", "https://www.youtube.com/@channel", "https://youtu.be/short",
                    "https://www.youtube.com/watch?v=abcdefghijk%22;rm"]:
            with self.assertRaises(url_fetch.UrlFetchError):
                url_fetch.normalize_youtube_url(url)

    def test_bad_urls_are_refused(self):
        for url in ["", "a.go.kr/x.pdf", "file:///etc/passwd", "ftp://a.go.kr/x", "https://", "https://a:b@c.go.kr/x", "http://a:99999/x", "http://[::1"]:
            with self.assertRaises(url_fetch.UrlFetchError):
                url_fetch.split_url(url)

    def test_private_addresses(self):
        for ip in ["127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.0.10", "169.254.169.254", "0.0.0.0", "100.64.0.1", "224.0.0.1",
                   "::1", "fe80::1%en0", "fd00::1", "::ffff:10.0.0.1", "64:ff9b::a00:1", "2002:a00:1::"]:
            self.assertFalse(url_fetch.is_public_ip(ip), ip)
        for ip in ["8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8"]:
            self.assertTrue(url_fetch.is_public_ip(ip), ip)

    # 숫자 하나 · 8진수로 적은 사내 주소도 풀어 보고 막음. 이름 하나가 바깥 · 안쪽 주소를 함께 주면 막음
    def test_private_host_never_connects(self):
        with mock.patch.object(url_fetch.socket, "create_connection") as connect:
            for url in ["http://127.0.0.1:9100/x.pdf", "http://2130706433/x.pdf", "http://localhost/x.pdf", "http://[::1]/x.pdf"]:
                with self.assertRaisesRegex(url_fetch.UrlFetchError, "사내 주소"):
                    url_fetch.fetch_url(url=url, save_path="/dev/null", max_bytes=10, block_private=True)
            mixed = [(2, 1, 6, "", ("8.8.8.8", 80)), (2, 1, 6, "", ("10.0.0.1", 80))]
            with mock.patch.object(url_fetch.socket, "getaddrinfo", return_value=mixed):
                with self.assertRaisesRegex(url_fetch.UrlFetchError, "사내 주소"):
                    url_fetch.fetch_url(url="http://mixed.example/x", save_path="/dev/null", max_bytes=10, block_private=True)
            connect.assert_not_called()

    def test_file_name_from_header(self):
        self.assertEqual("공고.pdf", url_fetch.name_from_disposition("attachment; filename*=UTF-8''%EA%B3%B5%EA%B3%A0.pdf"))
        self.assertEqual("공고.pdf", url_fetch.name_from_disposition('attachment; filename="공고.pdf"'.encode().decode("latin-1")))
        self.assertEqual("", url_fetch.name_from_disposition(""))


#######################################################################################################
# 파일 종류 (FR-005a · 005b)
#######################################################################################################
class KindTest(unittest.TestCase):

    def kind(self, data:bytes, names:list, content_type:str = "", from_url:bool = True, documents_only:bool = False):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "raw")
            with open(path, "wb") as raw_file:
                raw_file.write(data)
            return decide_kind(path=path, names=names, content_type=content_type, from_url=from_url,
                               groups=extension_groups(AUDIO, documents_only=documents_only))

    def test_by_name(self):
        for name, kind in [("a.dwg", "cad"), ("b.MP3", "audio"), ("c.txt", "document"), ("d.zip", "document"), ("e.mov", "video"), ("f.png", "image")]:
            self.assertEqual((kind, name), self.kind(b"unknown content", [name]))

    def test_by_content_when_name_is_useless(self):
        self.assertEqual(("document", "download.pdf"), self.kind(b"%PDF-1.7", ["download"]))
        self.assertEqual(("image", "view.do.png"), self.kind(PNG, ["view.do"], "application/octet-stream"))
        self.assertEqual(("document", "x.docx"), self.kind(zip_bytes("word/document.xml"), ["x"]))
        self.assertEqual(("document", "x.hwpx"), self.kind(zip_bytes("Contents/header.xml"), ["x"]))
        self.assertEqual(("cad", "x.dwg"), self.kind(b"AC1032" + b"\x00" * 20, ["x"]))
        self.assertEqual(("audio", "x.mp3"), self.kind(b"ID3\x04" + b"\x00" * 20, ["x"]))
        self.assertEqual(("video", "x.mp4"), self.kind(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 20, ["x"]))
        self.assertEqual(("document", "x.txt"), self.kind("안녕".encode(), ["x"], "text/plain"))

    def test_content_wins_over_name(self):
        self.assertEqual(("document", "그림.png.pdf"), self.kind(b"%PDF-1.7", ["그림.png"]))
        self.assertEqual(("image", "보고서.pdf.png"), self.kind(PNG, ["보고서.pdf"], from_url=False))

    def test_same_container_keeps_name(self):
        self.assertEqual("audio", self.kind(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 20, ["녹음.m4a"])[0])
        self.assertEqual("cad", self.kind(zip_bytes("Document.xml"), ["부품.FCStd"])[0])

    def test_web_page_only_refused_from_url(self):
        pages = [b"<!DOCTYPE html><html>", b"\xef\xbb\xbf \n<!-- x --><html>", "<html>".encode("utf-16"), b"<?xml version='1.0'?><!DOCTYPE html>"]
        for page in pages:
            self.assertEqual("web_page", self.kind(page, ["공고.pdf"])[0], page)
        self.assertEqual("web_page", self.kind(b"  hello", ["view"], "text/html")[0])
        self.assertEqual(("document", "저장한 페이지.html"), self.kind(pages[0], ["저장한 페이지.html"], from_url=False))

    def test_unknown_is_not_judged(self):
        self.assertEqual(("", ""), self.kind(b"\x7fELF" + b"\x00" * 20, ["program"], "application/octet-stream"))
        self.assertEqual(("", ""), self.kind(b"MZ\x90", ["a.exe"]))

    # 문서만 받는 정책이면 이름만 문서인 그림 · zip 을 문서로 보내지 않음
    def test_documents_only_policy(self):
        self.assertEqual("", self.kind(PNG, ["보고서.pdf"], documents_only=True)[0])
        self.assertEqual("", self.kind(b"x", ["a.dwg"], documents_only=True)[0])
        self.assertEqual("document", self.kind(b"%PDF-1", ["보고서.pdf"], documents_only=True)[0])


class SafeNameTest(unittest.TestCase):

    def test_names(self):
        self.assertEqual("보고서.pdf", web_ui.safe_file_name("../../보고서.pdf"))
        self.assertEqual("보고서.pdf", web_ui.safe_file_name("C:\\문서\\보고서.pdf"))
        self.assertEqual("ab.pdf", web_ui.safe_file_name("a\n\u202eb.pdf"))
        self.assertEqual("파일", web_ui.safe_file_name(".."))
        long_name = web_ui.safe_file_name("가" * 300 + ".hwpx")
        self.assertTrue(long_name.endswith(".hwpx") and len(long_name.encode()) <= 200)


#######################################################################################################
# 화면 파일 (SC-004 · FR-008)
#######################################################################################################
class StaticFileTest(unittest.TestCase):

    def read(self, name:str) -> str:
        with open(os.path.join(web_ui.WEB_DIR, name), encoding="utf-8") as static_file:
            return static_file.read()

    def test_nothing_from_outside(self):
        for name in ["index.html", "app.js", "criteria.js", "style.css"]:
            links = re.findall(r"(?:https?:)?//[a-z0-9.-]+\.[a-z]{2,}", re.sub(r"^\s*(//|<!--).*$", "", self.read(name), flags=re.M))
            self.assertEqual([], links, name)

    def test_no_html_from_strings(self):
        for name in ["app.js", "criteria.js"]:           # [bong][2026-12-29] MD-047 [기준] 탭도
            self.assertNotRegex(self.read(name), r"innerHTML|insertAdjacentHTML|document\.write|\beval\(")

    def test_every_review_reason_has_korean_text(self):
        script = self.read("app.js")
        for reason in REVIEW_REASONS_BY_RISK:
            self.assertRegex(script, rf"\n  {reason}: \"[^\"]*[가-힣]", reason)


#######################################################################################################
# 서버 (진짜 HTTP)
#######################################################################################################
class SiteHandler(http.server.BaseHTTPRequestHandler):
    pages:dict = {}   # 경로 → (상태, 헤더, 본문)

    def do_GET(self):
        status, headers, body = self.pages[urllib.parse.urlsplit(self.path).path]
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        if "Content-Length" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class WebUiServerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=0, lifespan="off", log_level="critical"))
        threading.Thread(target=cls.server.run, daemon=True).start()
        while not cls.server.started:
            time.sleep(0.02)
        cls.port = cls.server.servers[0].sockets[0].getsockname()[1]
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SiteHandler)
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()
        cls.site_url = f"http://127.0.0.1:{cls.site.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.site.shutdown()
        cls.site.server_close()

    def setUp(self):
        self.work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md037_"))
        self.tmp_dir = os.path.join(self.work_dir, "ui")
        settings = copy.deepcopy(app_module._load_settings())
        settings["SECURITY"] = {"ALLOWED_LOCAL_DIRS": [self.work_dir], "API_KEY": "", "BLOCK_PRIVATE_URLS": False}
        settings["TRIAGE"].update(SAMPLE_RATE=0.0, ALWAYS_REVIEW_GRADES=[])
        for section in ["ITEM_ESTIMATE", "BUSINESS_GRADE", "DOC_TYPE", "ASYNC"]:
            settings[section] = {"ENABLED": False}
        settings["WEB_UI"] = {"ENABLED": True, "TMP_DIR": self.tmp_dir}
        self.settings = settings
        store = store_module.ResultStore(db_path=os.path.join(self.work_dir, "results.db"))
        self.log = io.StringIO()
        self.service = app_module._g_web_ui
        self.service.jobs.clear()
        for patcher in [mock.patch.object(app_module, "_load_settings", lambda: self.settings),
                        mock.patch.object(store_module, "_g_result_store", store),
                        mock.patch.object(app_module, "_g_classifier", ProbFakeClassifier()),
                        mock.patch.object(app_module, "_g_item_estimator", None),
                        mock.patch.object(app_module, "_g_llm_selfcheck", None)]:
            patcher.start()
            self.addCleanup(patcher.stop)
        quiet = contextlib.redirect_stdout(self.log)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.addCleanup(shutil.rmtree, self.work_dir, True)

    # 도우미 --------------------------------------------------------
    def request(self, method:str, path:str, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            data = response.read()
            self.headers = response.headers
            is_json = response.headers.get("Content-Type", "").startswith("application/json")
            return response.status, json.loads(data) if is_json else data.decode("utf-8")
        finally:
            connection.close()

    def upload(self, name:str, data:bytes, headers=None):
        return self.request("POST", "/ui/classify", data, {**UI, "X-File-Name": urllib.parse.quote(name), **(headers or {})})

    def send_url(self, url:str):
        return self.request("POST", "/ui/classify", json.dumps({"url": url}), {**UI, "Content-Type": "application/json"})

    def finish(self, answer) -> dict:
        status, job = answer
        self.assertEqual(202, status, job)
        for _attempt in range(200):
            _status, job = self.request("GET", "/ui/classify/" + job["id"])
            if job["state"] in ("done", "error"):
                return job
            time.sleep(0.02)
        self.fail("판정이 끝나지 않음")

    def assert_no_leftover(self):
        self.assertEqual([], os.listdir(self.tmp_dir) if os.path.isdir(self.tmp_dir) else [])

    # 켜기 · 끄기 · 누가 열 수 있나 (FR-007 · 009) -----------------------
    def test_off_means_404(self):
        self.assertFalse(web_ui.WEB_UI_DEFAULTS["ENABLED"])
        self.settings["WEB_UI"]["ENABLED"] = False
        for method, path in [("GET", "/ui"), ("GET", "/ui/app.js"), ("GET", "/ui/config"), ("POST", "/ui/classify"), ("GET", "/ui/classify/x")]:
            self.assertEqual(404, self.request(method, path, headers=UI)[0], path)
        self.assertEqual(200, self.request("GET", "/results")[0])

    def test_page_opens_with_policy_header(self):
        status, page = self.request("GET", "/ui")
        self.assertEqual(200, status)
        self.assertIn("파일을 여기에 놓으세요", page)
        self.assertIn("default-src 'none'", self.headers["Content-Security-Policy"])

    def test_without_key_only_same_computer(self):
        for host in ["evil.example", "192.168.0.7:9100"]:       # 이름만 이 컴퓨터로 돌려놓은 바깥 사이트
            self.assertEqual(403, self.request("GET", "/ui/config", headers={"Host": host})[0])
        request = mock.Mock()
        request.client.host = "192.168.0.7"
        request.url.hostname = "127.0.0.1"
        with self.assertRaises(web_ui.HTTPException) as caught:
            web_ui.check_access(request=request, service=self.service)
        self.assertEqual(403, caught.exception.status_code)

    def test_with_key(self):
        self.settings["SECURITY"]["API_KEY"] = "시험용".encode().hex()
        key = {"X-API-Key": self.settings["SECURITY"]["API_KEY"], "Host": "moai.example"}
        self.assertEqual(200, self.request("GET", "/ui")[0])
        self.assertTrue(self.request("GET", "/ui/config")[1]["needs_key"])
        self.assertEqual(401, self.upload("a.txt", b"x")[0])
        self.assertEqual(401, self.request("GET", "/results")[0])
        status, job = self.upload("a.txt", "안내문입니다. 누구나 볼 수 있습니다.".encode(), key)
        self.assertEqual(202, status)
        self.assertEqual(401, self.request("GET", "/ui/classify/" + job["id"])[0])
        while self.request("GET", "/ui/classify/" + job["id"], headers=key)[1]["state"] != "done":
            time.sleep(0.02)

    def test_other_site_cannot_send(self):
        self.assertEqual(403, self.request("POST", "/ui/classify", b"x", {"X-File-Name": "a.txt"})[0])
        self.assertNotIn("Access-Control-Allow-Origin", self.headers)

    # 파일 판정 (FR-003 ~ 005) ------------------------------------------
    def test_upload_gives_same_answer_as_classify(self):
        text = "PROBS 0.05 0.90 0.05\n주민등록번호가 적힌 명단입니다. 외부에 주지 마세요."
        job = self.finish(self.upload("../명단 <b>.txt", text.encode()))
        self.assertEqual("done", job["state"], job["message"])
        self.assertEqual("명단 <b>.txt", os.path.basename(job["row"]["input_path"]))
        path = os.path.join(self.work_dir, "같은 글.txt")
        with open(path, "w", encoding="utf-8") as text_file:
            text_file.write(text)
        direct = app_module.classify(ClassifyRequest(source_type="document", path=path))
        self.assertEqual((direct.result.code, direct.result.probs), (job["row"]["code"], job["row"]["probs"]))
        self.assert_no_leftover()

    def test_bad_uploads_leave_nothing(self):
        self.settings["WEB_UI"]["MAX_FILE_MB"] = 1
        big = b"a" * (1024 * 1024 + 1)
        self.assertEqual(413, self.upload("a.txt", big)[0])
        self.assertEqual(413, self.upload("a.txt", iter([big]))[0])   # 크기를 숨기고 보냄
        self.assertEqual(400, self.upload("a.txt", b"")[0])
        self.assertEqual(415, self.upload("a.exe", b"MZ")[0])
        self.assertEqual(415, self.upload("a", b"x")[0])
        self.assert_no_leftover()
        self.assertEqual({}, self.service.jobs)

    def test_failure_has_no_grade_and_no_server_path(self):
        with mock.patch.object(self.service, "classify_fn", side_effect=RuntimeError("터짐")):
            job = self.finish(self.upload("a.txt", b"x"))
        self.assertEqual(("error", None), (job["state"], job["row"]))
        self.assertNotIn(self.work_dir, job["message"])
        self.assert_no_leftover()

    def test_queue_limit(self):
        self.settings["WEB_UI"]["MAX_WAITING"] = 0
        self.assertEqual(429, self.upload("a.txt", b"x")[0])
        self.assert_no_leftover()

    # 음성 · 동영상은 하나씩, 그동안 문서는 막히지 않음
    def test_media_waits_in_line(self):
        gate = threading.Event()
        original = self.service.classify_fn

        def slow_classify(request):
            if request.source_type.value == "audio":
                gate.wait(10)
                raise RuntimeError("시험")
            return original(request)

        with mock.patch.object(self.service, "classify_fn", slow_classify):
            first = self.upload("1.mp3", b"ID3\x04" + b"\x00" * 20)[1]
            second = self.upload("2.mp3", b"ID3\x04" + b"\x00" * 20)[1]
            document = self.finish(self.upload("a.txt", "누구나 볼 수 있는 안내문입니다. 많이 와 주세요.".encode()))
            state = self.request("GET", "/ui/classify/" + second["id"])[1]
            gate.set()
            self.finish((202, first))
            self.finish((202, second))
        self.assertEqual("done", document["state"])
        self.assertEqual(("waiting", True), (state["state"], state["is_queued"]))

    def test_start_removes_only_dead_leftovers(self):
        for name in [f"ui_{os.getpid()}_{'a' * 32}", f"ui_{os.getppid()}_{'b' * 32}", "내 폴더"]:
            os.makedirs(os.path.join(self.tmp_dir, name))
        self.service.start()
        self.assertEqual({f"ui_{os.getppid()}_{'b' * 32}", "내 폴더"}, set(os.listdir(self.tmp_dir)))

    # 주소 판정 (FR-005a ~ 005f) ---------------------------------------
    def test_url_file_is_judged_and_query_is_hidden(self):
        SiteHandler.pages = {"/go": (302, {"Location": "/down?token=SECRET2"}, b""),
                             "/down": (200, {"Content-Type": "application/octet-stream",
                                             "Content-Disposition": "attachment; filename*=UTF-8''%EA%B3%B5%EA%B3%A0.txt"},
                                       "행사 안내문입니다. 누구나 참여할 수 있습니다.".encode())}
        job = self.finish(self.send_url(self.site_url + "/go?token=SECRET1"))
        self.assertEqual("done", job["state"], job["message"])
        self.assertEqual("127.0.0.1 / 공고.txt", job["name"])
        self.assertTrue(job["row"]["input_path"].endswith("/@127.0.0.1/공고.txt"))
        self.assertNotIn("SECRET", json.dumps(job) + self.log.getvalue())
        self.assert_no_leftover()

    def test_url_failures_have_no_grade(self):
        SiteHandler.pages = {"/page": (200, {"Content-Type": "text/html"}, b"<html>login</html>"), "/none": (404, {}, b"x"),
                             "/loop": (302, {"Location": "/loop"}, b""), "/odd": (200, {}, b"\x7fELF"),
                             "/cut.txt": (200, {"Content-Length": "100"}, b"short"), "/big.txt": (200, {}, b"a" * 1048577)}
        self.settings["WEB_UI"].update(MAX_FILE_MB=1, MAX_MEDIA_MB=2)
        for path, words in [("/page", "바로 가는 주소가 아닙니다"), ("/none", "받지 못했습니다"), ("/loop", "받지 못했습니다"),
                            ("/odd", "어떤 파일인지"), ("/cut.txt", "받지 못했습니다"), ("/big.txt", "너무 큽니다")]:
            job = self.finish(self.send_url(self.site_url + path))
            self.assertEqual(("error", None), (job["state"], job["row"]), path)
            self.assertIn(words, job["message"], path)
        self.assert_no_leftover()

    # 바깥 주소가 사내 주소로 넘겨 보내면 거기에는 접속하지 않음 (첫 접속만 시험용 사이트로 돌림)
    def test_redirect_to_private_is_blocked(self):
        self.settings["SECURITY"]["BLOCK_PRIVATE_URLS"] = True
        SiteHandler.pages = {"/go": (302, {"Location": f"http://127.0.0.1:{self.port}/results"}, b"")}
        real_connect = url_fetch.socket.create_connection
        real_lookup = url_fetch.socket.getaddrinfo
        connected:list = []

        def fake_connect(address, *rest, **more):
            if address[1] == 80:                       # url_fetch 가 여는 접속만 (시험이 서버를 부르는 접속은 그대로)
                connected.append(address[0])
                address = ("127.0.0.1", self.site.server_port)
            return real_connect(address, *rest, **more)

        def fake_lookup(host, *rest, **more):
            if host == "public.example":
                return [(2, 1, 6, "", ("8.8.8.8", 80))]
            return real_lookup(host, *rest, **more)

        with mock.patch.object(url_fetch.socket, "create_connection", fake_connect), \
                mock.patch.object(url_fetch.socket, "getaddrinfo", fake_lookup):
            job = self.finish(self.send_url("http://public.example/go"))
        self.assertIn("사내 주소", job["message"])
        self.assertEqual(["8.8.8.8"], connected)

    def test_url_input_can_be_turned_off(self):
        self.settings["WEB_UI"]["URL_INPUT"] = False
        self.assertFalse(self.request("GET", "/ui/config")[1]["url_input"])
        self.assertEqual(403, self.send_url("https://a.go.kr/x.pdf")[0])

    def test_bad_url_body(self):
        json_headers = {**UI, "Content-Type": "application/json"}
        for body in ["{", "[]", "{}", '{"url": 3}', '{"url": " "}', '{"url": "a.go.kr"}']:
            self.assertEqual(400, self.request("POST", "/ui/classify", body, json_headers)[0], body)

    # 유튜브는 받지 않고 표준 주소를 동영상 판정에 그대로 넘김
    def test_youtube_goes_to_video(self):
        seen:list = []

        def fake_classify(request):
            seen.append((request.source_type.value, request.path))
            raise RuntimeError("시험")

        with mock.patch.object(self.service, "classify_fn", fake_classify):
            self.finish(self.send_url("https://youtu.be/abcdefghijk?si=x"))
        self.assertEqual([("video", "https://www.youtube.com/watch?v=abcdefghijk")], seen)


if __name__ == "__main__":
    unittest.main()
