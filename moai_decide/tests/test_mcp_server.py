#----------------------------------------------------------------------
# moai_decide MCP 등급 가드 어댑터 시험 (MD-029) — 가짜 판정 서버로 돌아가는 시험
# - 설치 : pip install -r requirements.txt (mcp)
# - 실행 : cd moai_decide && .venv/bin/python -m unittest tests.test_mcp_server -v
# - 출처 : specs/MD-029-agent-grade-guard (US1 · US3 · US4 · US5 수락 시나리오)
#----------------------------------------------------------------------
# 확인하는 것 :
#   McpSettingsTest — 설정 · 환경변수 · 주소 제한 (공인 주소 · 0.0.0.0 거부, http 는 토큰 필수)
#   McpToolTest     — 도구 목록 · 결과 형식 · 오류 코드 · 재시도 · 대기열 · 실패 동작 · 로그에 원문 없음
#   McpTransportTest — 실제 stdio 프로세스 연결, http 토큰 검사
#----------------------------------------------------------------------

import asyncio
import contextlib
import io
import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from mcp import Client, StdioServerParameters

import src.server.mcp_server as mcp_module

SECRET_TEXT = "이 자료는 국방 작전계획 대외비 문서입니다. 외부 유출 금지."


#######################################################################################################
# 가짜 판정 서버 : 정해 둔 응답을 차례로 돌려주고 받은 요청을 남김
#######################################################################################################
class FakeMoaiServer:

    def __init__(self):
        self.requests:list = []       # [(경로, 본문 dict, X-API-Key), ...]
        self.replies:list = []        # 먼저 돌려줄 (상태 코드, 본문, 헤더) — 다 쓰면 정상 응답
        self.delay_sec:float = 0.0    # 응답 전 기다릴 시간
        self.active:int = 0           # 지금 처리 중인 요청 수
        self.max_active:int = 0       # 가장 많았을 때
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with fake.lock:
                    fake.requests.append((self.path, body, self.headers.get("X-API-Key")))
                    fake.active = fake.active + 1
                    fake.max_active = max(fake.max_active, fake.active)
                    reply = None
                    if len(fake.replies) > 0:
                        reply = fake.replies.pop(0)
                time.sleep(fake.delay_sec)
                if reply is None:
                    reply = (200, fake.default_reply(path=self.path, body=body), {})
                with fake.lock:
                    fake.active = fake.active - 1
                status_code, reply_body, headers = reply
                payload = json.dumps(reply_body).encode("utf-8")
                try:
                    self.send_response(status_code)
                    for name, value in headers.items():
                        self.send_header(name, value)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    pass   # 시간 제한 시험 : 어댑터가 먼저 끊음

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    # 정상 응답
    def default_reply(self, path:str, body:dict) -> dict:
        if path == "/grades/lookup":
            items:list = []
            for doc_id in body["doc_ids"]:
                found = doc_id != "DOC-9"
                items.append({"doc_id": doc_id, "status": "found" if found else "not_found", "grade": "O" if found else None,
                              "ai_allowed": found, "review_status": "auto_confirmed", "ai_reason": "x", "confidence": 0.9})
            return {"count": len(items), "max_ids": 500, "items": items}
        if path == "/classify":
            return {"request_id": "f1", "status": "success", "error": None,
                    "result": {"code": "S", "label": "secure", "confidence": 0.8, "probs": {"critical": 0.1, "secure": 0.8, "open": 0.1},
                               "rationale": {"primary_reason": "근거", "keywords": ["단가"]}}}
        return {"request_id": "r1", "status": "success", "error": None, "cached": False, "policy_version": "sha256:a",
                "result": {"code": "C", "label": "critical", "confidence": 0.95, "keywords": ["대외비"], "primary_reason": "근거",
                           "probs": {"critical": 0.95, "secure": 0.04, "open": 0.01}, "truncated": True, "judged_chars": 1500},
                "guard": {"mode": "observe", "would_block": True, "decision": "allow", "status": "ok"}}

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# 오류 응답 만들기
def error_reply(status_code:int, code:str, **headers):
    return status_code, {"status": "error", "result": None, "error": {"code": code, "message": f"{code} 설명"}}, headers


#######################################################################################################
# 설정 (T003 · T015)
#######################################################################################################
class McpSettingsTest(unittest.TestCase):

    # 환경변수 참조 · 기본 주소
    def test_env(self):
        merged = mcp_module.merge_mcp_settings({}, environ={})
        self.assertEqual((merged["MOAI_URL"], merged["MOAI_API_KEY"], merged["TRANSPORT"]), ("http://127.0.0.1:9100", "", "stdio"))
        self.assertEqual(merged["TOOLS"], ["classify_text", "get_grade"])
        merged = mcp_module.merge_mcp_settings({}, environ={"MOAI_URL": "http://10.0.0.5:9100/", "MOAI_API_KEY": "k"})
        self.assertEqual((merged["MOAI_URL"], merged["MOAI_API_KEY"]), ("http://10.0.0.5:9100", "k"))

    # 원문을 보낼 서버가 공인 주소면 거부
    def test_public_moai_url(self):
        for url in ["http://8.8.8.8:9100", "ftp://127.0.0.1", "127.0.0.1:9100"]:
            with self.assertRaises(ValueError, msg=url):
                mcp_module.merge_mcp_settings({}, environ={"MOAI_URL": url})

    # 모르는 도구 · 전송 방식 · 숫자
    def test_bad_values(self):
        for section in [{"TOOLS": ["delete_all"]}, {"TOOLS": []}, {"TRANSPORT": "sse"}, {"MAX_INFLIGHT": 0}, {"TIMEOUT_SEC": 0}]:
            with self.assertRaises(ValueError, msg=str(section)):
                mcp_module.merge_mcp_settings({"MCP": section}, environ={})

    # http : 토큰 필수, 0.0.0.0 · 공인 주소 거부, 루프백 · 사설망 허용
    def test_http(self):
        token_env = {"MOAI_MCP_TOKEN": "t" * 16}
        with self.assertRaisesRegex(ValueError, "AUTH_TOKEN"):
            mcp_module.merge_mcp_settings({"MCP": {"TRANSPORT": "http"}}, environ={})
        with self.assertRaisesRegex(ValueError, "AUTH_TOKEN"):
            mcp_module.merge_mcp_settings({"MCP": {"TRANSPORT": "http"}}, environ={"MOAI_MCP_TOKEN": "short"})
        for host in ["0.0.0.0", "::", "8.8.8.8", "example.com"]:
            with self.assertRaisesRegex(ValueError, "HTTP_HOST", msg=host):
                mcp_module.merge_mcp_settings({"MCP": {"TRANSPORT": "http", "HTTP_HOST": host}}, environ=token_env)
        for host in ["127.0.0.1", "10.0.0.7", "192.168.0.9"]:
            merged = mcp_module.merge_mcp_settings({"MCP": {"TRANSPORT": "http", "HTTP_HOST": host}}, environ=token_env)
            self.assertEqual(merged["HTTP_HOST"], host)


#######################################################################################################
# 도구 동작
#######################################################################################################
class McpToolTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.fake = FakeMoaiServer()
        self.log = io.StringIO()   # 어댑터 로그 (stderr)
        self.settings = {"MCP": {}, "AGENT_GUARD": {}}

    def tearDown(self):
        self.fake.close()

    # 어댑터를 만들어 같은 프로세스에서 연결
    def _client(self) -> Client:
        environ = {"MOAI_URL": self.fake.url, "MOAI_API_KEY": "secret-key"}
        return Client(mcp_module.build_server(settings=self.settings, environ=environ, log_file=self.log))

    # classify_text 한 번 → 결과 dict
    async def _classify(self, **arguments) -> dict:
        async with self._client() as client:
            result = await client.call_tool("classify_text", {"text": SECRET_TEXT, **arguments})
        self.assertFalse(result.is_error, result.content)
        return result.structured_content

    # 오류여야 하는 호출 → 오류 글
    async def _error(self, tool:str, arguments:dict) -> str:
        async with self._client() as client:
            result = await client.call_tool(tool, arguments)
        self.assertTrue(result.is_error)
        return result.content[0].text

    # 도구 목록 : 기본 둘, 설명에 '앞부분만' · '참고' 안내
    async def test_tool_list(self):
        async with self._client() as client:
            tools = (await client.list_tools()).tools
        descriptions = {tool.name: tool.description for tool in tools}
        self.assertEqual(set(descriptions), {"classify_text", "get_grade"})
        self.assertIn("앞부분만", descriptions["classify_text"])
        self.assertIn("막지 않", descriptions["classify_text"])

    # US1-1 · US1-4 : 결과 형식, agent 칸 · API 키 전달
    async def test_classify_text(self):
        result = await self._classify(tool_name="web_fetch", agent="claude-code", direction="tool_input", client_ref="run_1")
        self.assertEqual((result["code"], result["truncated"], result["judged_chars"], result["cached"]), ("C", True, 1500, False))
        self.assertAlmostEqual(sum(result["probs"].values()), 1.0)
        self.assertEqual(result["guard"], {"mode": "observe", "would_block": True, "decision": "allow", "status": "ok"})
        path, body, api_key = self.fake.requests[0]
        self.assertEqual((path, api_key, body["client_ref"]), ("/classify/text", "secret-key", "run_1"))
        self.assertEqual(body["agent"], {"name": "claude-code", "tool_name": "web_fetch", "direction": "tool_input"})

    # 인자를 안 줘도 agent 칸은 보냄 (서버가 unknown 으로 기록)
    async def test_agent_always_sent(self):
        await self._classify()
        self.assertIn("agent", self.fake.requests[0][1])

    # US1-3 : 입력 오류 · 키 오류는 도구 오류 (서버 코드 그대로)
    async def test_tool_errors(self):
        for status_code, code in [(400, "TEXT_EMPTY"), (413, "TEXT_TOO_LONG"), (400, "AGENT_INVALID")]:
            self.fake.replies = [error_reply(status_code, code)]
            self.assertIn(code, await self._error("classify_text", {"text": "x"}))
        self.fake.replies = [(401, {"detail": "키 틀림"}, {})]
        self.assertIn("AUTH_FAILED", await self._error("classify_text", {"text": "x"}))
        self.assertNotIn("secret-key", self.log.getvalue())

    # US3-1 : BUSY → Retry-After 만큼 쉬고 한 번 재시도
    async def test_retry_success(self):
        self.fake.replies = [error_reply(503, "BUSY", **{"Retry-After": "1"})]
        start_time = time.time()
        result = await self._classify()
        self.assertGreaterEqual(time.time() - start_time, 1.0)
        self.assertEqual((result["code"], len(self.fake.requests)), ("C", 2))

    # US3-1 : 두 번 다 BUSY → status=busy · allow · 등급 없음, 더는 재시도 안 함
    async def test_retry_exhausted(self):
        self.fake.replies = [error_reply(503, "BUSY", **{"Retry-After": "0"})] * 3
        result = await self._classify()
        self.assertEqual((result["guard"]["status"], result["guard"]["decision"], result["code"]), ("busy", "allow", None))
        self.assertEqual(len(self.fake.requests), 2)

    # US3-2 : 서버 꺼짐 → unavailable, closed 면 deny_unverified. 모델 오류 503 은 재시도하지 않음
    async def test_unavailable(self):
        self.fake.replies = [error_reply(503, "MODEL_ERROR")]
        self.assertEqual((await self._classify())["guard"]["status"], "unavailable")
        self.assertEqual(len(self.fake.requests), 1)

        self.fake.close()
        guard = (await self._classify())["guard"]
        self.assertEqual((guard["status"], guard["decision"]), ("unavailable", "allow"))
        self.settings["AGENT_GUARD"]["FAIL_MODE"] = "closed"
        self.assertEqual((await self._classify())["guard"]["decision"], "deny_unverified")
        self.fake = FakeMoaiServer()   # tearDown 이 닫을 새 서버

    # 이상한 응답(JSON 아님 모양 · 판정 칸 없음)도 멈추지 않고 error
    async def test_broken_reply(self):
        self.fake.replies = [(200, ["x"], {}), (500, {"status": "error", "error": {"code": "INTERNAL_ERROR"}}, {})]
        self.assertEqual((await self._classify())["guard"]["status"], "error")
        self.assertEqual((await self._classify())["guard"]["status"], "error")

    # US3-3 : 동시 8건 → 서버로는 2건씩, 줄(2)이 넘치면 바로 busy
    async def test_inflight_and_queue(self):
        self.settings["MCP"] = {"MAX_INFLIGHT": 2, "MAX_QUEUE": 2}
        self.fake.delay_sec = 0.3
        async with self._client() as client:
            calls = [client.call_tool("classify_text", {"text": f"글 {index}"}) for index in range(8)]   # 8건 동시
            results = await asyncio.gather(*calls)
        statuses = [result.structured_content["guard"]["status"] for result in results]   # 상태만
        self.assertEqual((statuses.count("ok"), statuses.count("busy")), (4, 4))
        self.assertEqual((self.fake.max_active, len(self.fake.requests)), (2, 4))

    # 전체 시간 제한 : 서버가 답을 안 해도 TIMEOUT_SEC 안에 돌려줌
    async def test_timeout(self):
        self.settings["MCP"] = {"TIMEOUT_SEC": 0.3}
        self.fake.delay_sec = 1.0
        start_time = time.time()
        result = await self._classify()
        self.assertLess(time.time() - start_time, 0.9)
        self.assertEqual(result["guard"]["status"], "unavailable")

    # US4 : 문서 등급 조회, 없는 문서는 ai_allowed=false, 너무 많으면 오류
    async def test_get_grade(self):
        async with self._client() as client:
            result = await client.call_tool("get_grade", {"doc_ids": ["DOC-1", "DOC-9"]})
        items = result.structured_content["items"]
        self.assertEqual([(item["doc_id"], item["status"], item["ai_allowed"]) for item in items],
                         [("DOC-1", "found", True), ("DOC-9", "not_found", False)])
        self.assertEqual(set(items[0]), {"doc_id", "status", "grade", "ai_allowed", "review_status"})
        self.fake.replies = [(400, {"detail": "문서 ID 가 너무 많습니다 (501 > 500)"}, {})]
        self.assertIn("501 > 500", await self._error("get_grade", {"doc_ids": ["D"] * 501}))

    # 조회 서버가 꺼졌으면 '허용'으로 읽힐 값을 주지 않고 오류
    async def test_get_grade_unavailable(self):
        self.fake.replies = [(503, {"detail": "꺼짐"}, {})]
        self.assertIn("UNAVAILABLE", await self._error("get_grade", {"doc_ids": ["DOC-1"]}))

    # US5 : classify_file 은 TOOLS 에 넣을 때만, 유형은 확장자로, URL 거부, 서버 경로 오류 그대로
    async def test_classify_file(self):
        self.settings["MCP"] = {"TOOLS": ["classify_file"]}
        async with self._client() as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
            result = await client.call_tool("classify_file", {"path": "/data/a.png"})
        self.assertEqual((names, result.structured_content["code"]), (["classify_file"], "S"))
        self.assertEqual(self.fake.requests[0][1], {"source_type": "image", "path": "/data/a.png"})
        self.assertIn("PATH_INVALID", await self._error("classify_file", {"path": "http://10.0.0.1/a.pdf"}))
        self.fake.replies = [error_reply(200, "PATH_NOT_ALLOWED")]
        self.assertIn("PATH_NOT_ALLOWED", await self._error("classify_file", {"path": "/etc/passwd"}))

    # 로그에 원문 없음 (길이 · 해시 · 등급만), 표준 출력에는 아무것도 안 씀
    async def test_log(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            await self._classify(client_ref=SECRET_TEXT)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn(f"len={len(SECRET_TEXT)}", self.log.getvalue())
        self.assertNotIn("작전계획", self.log.getvalue())


#######################################################################################################
# 전송 방식 (stdio 프로세스 · http 토큰)
#######################################################################################################
class McpTransportTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.fake = FakeMoaiServer()

    def tearDown(self):
        self.fake.close()

    # 설명서의 설정 한 줄(python -m src.server.mcp_server)로 실제 프로세스를 띄워 부름
    async def test_stdio_process(self):
        parameters = StdioServerParameters(command=sys.executable, args=["-m", "src.server.mcp_server"], cwd=PROJECT_ROOT,
                                           env={"MOAI_URL": self.fake.url})
        async with Client(parameters) as client:
            names = [tool.name for tool in (await client.list_tools()).tools]
            result = await client.call_tool("classify_text", {"text": SECRET_TEXT})
        self.assertEqual(names, ["classify_text", "get_grade"])
        self.assertEqual(result.structured_content["code"], "C")

    # http : 토큰이 없거나 틀리면 401, 맞으면 안쪽 앱까지 감
    async def test_http_token(self):
        reached:list = []

        async def inner_app(scope, receive, send):
            reached.append(scope["type"])

        app = mcp_module.BearerTokenApp(app=inner_app, token="t" * 16)
        for headers, expected in [([], 401), ([(b"authorization", b"Bearer wrong")], 401), ([(b"authorization", b"Bearer " + b"t" * 16)], None)]:
            sent:list = []

            async def send(message):
                sent.append(message)

            await app({"type": "http", "headers": headers}, None, send)
            if expected is None:
                self.assertEqual((sent, reached), ([], ["http"]))
            else:
                self.assertEqual((sent[0]["status"], reached), (expected, []))


if __name__ == "__main__":
    unittest.main()
