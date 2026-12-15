#----------------------------------------------------------------------
# CAD 미리보기 뷰어(tools/cad_viewer.py) 단위 시험
# - 실행 : cd moai_decide && /usr/bin/python3 -m unittest tests.test_cad_viewer -v
# - 워커 시험(미리보기)은 .venv_cad 가 없으면 건너뜀
# - 판정 버튼은 가짜 분류 서버(이 시험 안에서 띄움)로 확인 → 운영 9100 · 결과 DB 를 건드리지 않음
#----------------------------------------------------------------------

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT_DIR, "tools"))
import cad_viewer   # tools/cad_viewer.py

WORKER_PYTHON = os.path.join(PROJECT_DIR, ".venv_cad", "bin", "python")

# 손으로 쓴 작은 R12 DXF (선 1개 + 글 1개)
SMALL_DXF = """0
SECTION
2
ENTITIES
0
LINE
8
0
10
0.0
20
0.0
30
0.0
11
100.0
21
50.0
31
0.0
0
TEXT
8
0
10
10.0
20
10.0
30
0.0
40
5.0
1
VIEWER TEST DRAWING
0
ENDSEC
0
EOF
"""


#------------------------------------------------------------------
# 가짜 분류 서버 => 받은 요청을 기억하고 정해진 결과를 돌려줌
#------------------------------------------------------------------
class FakeClassifyHandler(BaseHTTPRequestHandler):
    received:list = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        FakeClassifyHandler.received.append((self.path, json.loads(self.rfile.read(length)), self.headers.get("X-API-Key", "")))
        body = json.dumps({
            "status": "success", "elapsed_ms": 1234,
            "result": {"label": "secure", "code": "S", "confidence": 0.9, "probs": {"critical": 0.05, "secure": 0.9, "open": 0.05},
                       "rationale": {"primary_reason": "가짜", "detail": "가짜 근거"}},
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


#------------------------------------------------------------------
# 시험용 HTTP 요청 도구
#------------------------------------------------------------------
def http_json(url:str, body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class CadViewerTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        # 1) 시험 폴더: root/2d/small.dxf, root/notes.md, root 옆에 비밀 파일
        cls.base_dir = tempfile.mkdtemp(prefix="cad_viewer_test_")
        cls.root = os.path.join(cls.base_dir, "root")
        os.makedirs(os.path.join(cls.root, "2d"))
        with open(os.path.join(cls.root, "2d", "small.dxf"), "w", encoding="ascii") as f:
            f.write(SMALL_DXF)
        with open(os.path.join(cls.root, "notes.md"), "w", encoding="utf-8") as f:
            f.write("CAD 아님")
        with open(os.path.join(cls.base_dir, "secret.dxf"), "w", encoding="ascii") as f:
            f.write(SMALL_DXF)

        # 2) 가짜 분류 서버
        cls.fake_server = ThreadingHTTPServer(("127.0.0.1", 0), FakeClassifyHandler)
        threading.Thread(target=cls.fake_server.serve_forever, daemon=True).start()

        # 3) 뷰어 (빈 포트)
        cad_viewer.g_config = cad_viewer.build_config([
            "--root", cls.root, "--port", "0", "--tmp-dir", os.path.join(cls.base_dir, "tmp"),
            "--classify-url", f"http://127.0.0.1:{cls.fake_server.server_address[1]}", "--api-key", "test-key",
        ])
        os.makedirs(cad_viewer.g_config["tmp_dir"], exist_ok=True)
        cls.viewer = ThreadingHTTPServer(("127.0.0.1", 0), cad_viewer.ViewerHandler)
        threading.Thread(target=cls.viewer.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.viewer.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.viewer.shutdown()
        cls.fake_server.shutdown()
        shutil.rmtree(cls.base_dir, ignore_errors=True)

    def test_resolve_blocks_outside_root(self):
        self.assertEqual(cad_viewer.resolve_under_root(self.root, "../secret.dxf"), "")
        self.assertEqual(cad_viewer.resolve_under_root(self.root, "/etc/passwd").startswith(os.path.abspath(self.root)), True)   # 앞 / 는 root 기준으로
        self.assertEqual(cad_viewer.resolve_under_root(self.root, ""), os.path.abspath(self.root))

    def test_resolve_keeps_link_path_but_blocks_link_escape(self):
        # root 안의 링크가 root 밖을 가리키면 막음, root 자신이 링크면 링크 경로 그대로
        link_root = os.path.join(self.base_dir, "link_root")
        if not os.path.exists(link_root):
            os.symlink(self.root, link_root)
        self.assertEqual(cad_viewer.resolve_under_root(link_root, "2d/small.dxf"), os.path.join(link_root, "2d", "small.dxf"))
        escape_link = os.path.join(self.root, "escape")
        if not os.path.exists(escape_link):
            os.symlink(self.base_dir, escape_link)
        self.assertEqual(cad_viewer.resolve_under_root(self.root, "escape/secret.dxf"), "")

    def test_page(self):
        with urllib.request.urlopen(self.url + "/", timeout=10) as response:
            html = response.read().decode("utf-8")
        self.assertIn("CAD 미리보기 뷰어", html)

    def test_list_shows_dirs_and_cad_only(self):
        status, data = http_json(self.url + "/api/list?dir=")
        self.assertEqual(status, 200)
        self.assertEqual(data["dirs"], ["2d"])
        self.assertEqual(data["files"], [])             # notes.md 는 CAD 가 아니라 빠짐
        self.assertIsNone(data["parent"])
        status, data = http_json(self.url + "/api/list?dir=2d")
        self.assertEqual([f["path"] for f in data["files"]], ["2d/small.dxf"])
        self.assertEqual(data["parent"], "")

    def test_list_and_preview_reject_outside(self):
        status, data = http_json(self.url + "/api/list?dir=..")
        self.assertEqual(status, 403)
        status, data = http_json(self.url + "/api/preview?path=../secret.dxf")
        self.assertEqual(status, 403)
        status, data = http_json(self.url + "/api/classify", {"path": "../secret.dxf"})
        self.assertEqual(status, 403)

    @unittest.skipUnless(os.path.exists(WORKER_PYTHON), ".venv_cad 없음")
    def test_preview_runs_worker_and_caches(self):
        status, data = http_json(self.url + "/api/preview?path=2d/small.dxf")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["format"], "dxf")
        self.assertIn("VIEWER TEST DRAWING", data["llm_text"])
        self.assertTrue(data["image_base64"])            # PNG 가 base64 로 옴
        self.assertFalse(data["from_cache"])
        status, data = http_json(self.url + "/api/preview?path=2d/small.dxf")
        self.assertTrue(data["from_cache"])              # 두 번째는 기억해 둔 결과
        self.assertEqual(os.listdir(cad_viewer.g_config["tmp_dir"]), [])   # 작업 폴더는 지워짐

    def test_classify_forwards_to_server(self):
        FakeClassifyHandler.received.clear()
        status, data = http_json(self.url + "/api/classify", {"path": "2d/small.dxf"})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["result"]["code"], "S")
        path, body, api_key = FakeClassifyHandler.received[0]
        self.assertEqual(path, "/classify")
        self.assertEqual(body["source_type"], "cad")
        self.assertEqual(body["path"], os.path.join(os.path.abspath(self.root), "2d", "small.dxf"))   # root 기준 경로로 보냄
        self.assertEqual(api_key, "test-key")


if __name__ == "__main__":
    unittest.main()
