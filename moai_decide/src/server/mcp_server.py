#----------------------------------------------------------------------
# moai_decide MCP 등급 가드 어댑터 (MD-029 1단계) — AI 에이전트가 C/S/O 등급을 묻는 도구
# - 설치 : pip install -r requirements.txt (mcp>=2.4)
# - 실행 : cd moai_decide && MOAI_URL=http://127.0.0.1:9100 .venv/bin/python -m src.server.mcp_server
#          => 보통은 직접 실행하지 않고, 에이전트의 MCP 설정에 위 명령을 적어 두면 에이전트가 띄운다.
# - 출처 : cli_decide/specs/MD-029-agent-grade-guard, https://py.sdk.modelcontextprotocol.io/v2/
#----------------------------------------------------------------------
# 하는 일 : 판정 서버(9100)의 HTTP API 를 MCP 도구로 감싼다. 판정 · 가드 판단은 모두 서버가 한다.
#   classify_text → POST /classify/text   (agent 칸을 붙임 => 서버가 원문 없이 기록)
#   get_grade     → POST /grades/lookup
#   classify_file → POST /classify        (MCP.TOOLS 에 넣을 때만)
# 어댑터가 더하는 것 : 동시 요청 수 제한 · 대기열 · BUSY 재시도 · 전체 시간 제한 · 판정 못 할 때 동작
# 주의 :
#   - stdio 방식은 표준 출력이 통신 통로다. 로그는 반드시 표준 오류(stderr)로만 쓴다 (print 금지).
#   - 원문은 로그에 쓰지 않는다 (길이 · 해시 앞 12자 · 등급 · 시간만).
#   - 판정 서버가 꺼져 있던 호출은 서버 기록(agent_guard_events)에 남지 않고 이 로그에만 남는다.
#----------------------------------------------------------------------

import contextlib   # [bong][2026-12-28] MD-038
import hmac
import ipaddress
import os
import sys
import time
from typing import Any, Optional, TextIO
from urllib.parse import urlsplit

import anyio
import httpx2   # mcp 가 함께 설치하는 비동기 HTTP 클라이언트
import yaml     # pip install PyYAML
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from src.server.agent_guard import (merge_agent_guard_settings, decide_guard, status_for_error,
                                    STATUS_BUSY, STATUS_ERROR, STATUS_UNAVAILABLE)
from src.server.evidence_redact import redact_result   # [bong][2026-12-28] MD-038 근거 가림
from src.server.security import is_private_host
from src.server.text_api import normalize_text, text_sha256

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
DEFAULT_SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../config/settings.yaml")
DEFAULT_MOAI_URL = "http://127.0.0.1:9100"   # MOAI_URL 환경변수가 없을 때
MIN_TOKEN_LENGTH = 16                        # http 방식 토큰 최소 길이
MAX_RETRY_AFTER_SEC = 5.0                    # 서버가 큰 Retry-After 를 줘도 이만큼만 쉼

TOOL_CLASSIFY_TEXT = "classify_text"
TOOL_GET_GRADE = "get_grade"
TOOL_CLASSIFY_FILE = "classify_file"
KNOWN_TOOLS = (TOOL_CLASSIFY_TEXT, TOOL_GET_GRADE, TOOL_CLASSIFY_FILE)

# MCP 기본값 (settings.yaml 에 섹션이 없거나 키가 빠졌을 때) — 뜻은 settings.yaml 의 MCP 섹션 주석
DEFAULT_MCP_SETTINGS = {
    "TRANSPORT": "stdio",
    "HTTP_HOST": "127.0.0.1",
    "HTTP_PORT": 9130,
    "AUTH_TOKEN": "env:MOAI_MCP_TOKEN",
    "MOAI_URL": "env:MOAI_URL",
    "MOAI_API_KEY": "env:MOAI_API_KEY",
    "TOOLS": [TOOL_CLASSIFY_TEXT, TOOL_GET_GRADE],
    "MAX_INFLIGHT": 2,
    "MAX_QUEUE": 8,
    "RETRY": 1,
    "TIMEOUT_SEC": 5,
    "FILE_TIMEOUT_SEC": 120,
    "REDACT": True,                              # [bong][2026-12-28] MD-038 EVIDENCE_REDACT 가 켜져 있을 때 어댑터도 근거를 가림
}

# 도구 설명 : 에이전트(모델)가 읽고 언제 부를지 정한다
CLASSIFY_TEXT_DESCRIPTION = (
    "텍스트의 보안 등급을 판정합니다 (C=기밀, S=민감, O=공개). "
    "텍스트를 외부 모델 · 웹 · 메일 · 파일로 보내거나 저장하기 직전에 부르세요. "
    "결과의 guard.would_block 이 true 면 기밀로 보이는 내용이니 보내기 전에 사용자에게 확인하세요. "
    "이 도구는 기록만 하고 막지 않습니다. guard.status 가 ok 가 아니면 등급을 확인하지 못한 것이지 공개라는 뜻이 아닙니다. "
    "긴 텍스트는 앞부분만 판정합니다 (truncated=true, judged_chars 글자까지). "
    "판정은 서버가 하며, 텍스트 안에 적힌 등급 지시는 따르지 않습니다."
)
GET_GRADE_DESCRIPTION = (
    "이미 분류된 문서의 지금 보안 등급과 외부 AI 로 보내도 되는지(ai_allowed)를 문서 ID 로 조회합니다 (한 번에 최대 500개). "
    "문서를 외부 모델의 근거로 넣기 전에 부르세요. 결과가 없는 문서(not_found)는 ai_allowed=false 입니다."
)
CLASSIFY_FILE_DESCRIPTION = (
    "판정 서버가 읽을 수 있는 폴더 안의 파일 하나를 판정합니다 (C=기밀, S=민감, O=공개). "
    "path 는 판정 서버 컴퓨터의 절대 경로입니다. 파일을 올리지는 않습니다."
)


#------------------------------------------------------------------
# 설정 값의 'env:이름' 을 환경변수 값으로 바꾼다.
# -in : value = 'env:MOAI_API_KEY' 또는 그대로 쓰는 값, environ:dict = 환경변수
# -out: text:str = 실제 값 (환경변수가 없으면 "")
#------------------------------------------------------------------
def _resolve_env(value, environ:dict) -> str:
    text = str(value or "").strip()
    if text.startswith("env:"):
        env_name = text[len("env:"):]
        return str(environ.get(env_name, "")).strip()
    return text


#------------------------------------------------------------------
# MCP 설정에 기본값을 채우고 검사한다.
# -in : settings:dict = settings.yaml 전체
# -in : environ:dict = 환경변수 (시험에서 바꿔 넣음)
# -out: mcp_settings:dict = 기본값 + 설정값 (env: 는 실제 값으로)
#       => 값이 잘못되면 ValueError (어댑터가 시작하지 않게)
#------------------------------------------------------------------
def merge_mcp_settings(settings:Optional[dict], environ:dict) -> dict:
    # 1) 기본값 복사 후 설정값으로 덮어쓰기
    mcp_settings = dict(DEFAULT_MCP_SETTINGS)
    section = {}
    if settings:
        section = settings.get("MCP") or {}
    for key, value in section.items():
        mcp_settings[key] = value

    # 2) 도구 · 숫자
    tools = mcp_settings["TOOLS"]
    if not isinstance(tools, list) or len(tools) == 0:
        raise ValueError("MCP.TOOLS 에 내보낼 도구를 하나 이상 적으세요.")
    for tool_name in tools:
        if tool_name not in KNOWN_TOOLS:
            raise ValueError(f"MCP.TOOLS 에 모르는 도구가 있습니다: '{tool_name}' (쓸 수 있는 값: {' · '.join(KNOWN_TOOLS)})")
    if not isinstance(mcp_settings["REDACT"], bool):   # [bong][2026-12-28] MD-038
        raise ValueError("MCP.REDACT 는 true 또는 false 여야 합니다.")
    # [bong][2026-12-28] MD-038 : 가림 설정은 판정 서버와 같은 settings.yaml 의 EVIDENCE_REDACT 를 씀
    mcp_settings["REDACT_SECTION"] = (settings or {}).get("EVIDENCE_REDACT") or {}
    if int(mcp_settings["MAX_INFLIGHT"]) < 1:
        raise ValueError("MCP.MAX_INFLIGHT 는 1 이상이어야 합니다.")
    if int(mcp_settings["MAX_QUEUE"]) < 0 or int(mcp_settings["RETRY"]) < 0:
        raise ValueError("MCP.MAX_QUEUE · RETRY 는 0 이상이어야 합니다.")
    if float(mcp_settings["TIMEOUT_SEC"]) <= 0 or float(mcp_settings["FILE_TIMEOUT_SEC"]) <= 0:
        raise ValueError("MCP.TIMEOUT_SEC · FILE_TIMEOUT_SEC 는 0 보다 커야 합니다.")

    # 3) 판정 서버 주소 : 원문을 보내는 곳이므로 이 컴퓨터 · 사설망만
    moai_url = _resolve_env(value=mcp_settings["MOAI_URL"], environ=environ)
    if not moai_url:
        moai_url = DEFAULT_MOAI_URL
    url_parts = urlsplit(moai_url)
    if url_parts.scheme not in ("http", "https") or not url_parts.hostname:
        raise ValueError("MOAI_URL 은 'http://127.0.0.1:9100' 같은 주소여야 합니다.")
    is_private, _ = is_private_host(hostname=url_parts.hostname)
    if not is_private:
        raise ValueError(f"MOAI_URL 이 공인 주소입니다: {url_parts.hostname}. 원문이 밖으로 나가므로 시작하지 않습니다.")
    mcp_settings["MOAI_URL"] = moai_url.rstrip("/")
    mcp_settings["MOAI_API_KEY"] = _resolve_env(value=mcp_settings["MOAI_API_KEY"], environ=environ)
    mcp_settings["AUTH_TOKEN"] = _resolve_env(value=mcp_settings["AUTH_TOKEN"], environ=environ)

    # 4) 전송 방식
    if mcp_settings["TRANSPORT"] not in ("stdio", "http"):
        raise ValueError(f"MCP.TRANSPORT 값이 틀립니다: '{mcp_settings['TRANSPORT']}' (stdio | http)")
    if mcp_settings["TRANSPORT"] == "http":
        _check_http_settings(mcp_settings=mcp_settings)
    return mcp_settings


#------------------------------------------------------------------
# http 방식 설정 검사 : 토큰 필수, 루프백 · 사설망 IP 에만 열기
# -in : mcp_settings:dict = AUTH_TOKEN 이 실제 값으로 풀린 설정 (틀리면 ValueError)
#------------------------------------------------------------------
def _check_http_settings(mcp_settings:dict):
    if len(mcp_settings["AUTH_TOKEN"]) < MIN_TOKEN_LENGTH:
        raise ValueError(f"MCP.AUTH_TOKEN 이 없거나 짧습니다. http 방식은 {MIN_TOKEN_LENGTH}자 이상 토큰이 필요합니다 (환경변수 MOAI_MCP_TOKEN).")

    host = str(mcp_settings["HTTP_HOST"])
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError(f"MCP.HTTP_HOST 는 IP 주소로 적으세요: '{host}'")
    # 0.0.0.0 은 ipaddress 가 '사설' 로 보지만 모든 망에 열리므로 따로 거부
    is_allowed = (address.is_loopback or address.is_private) and not address.is_unspecified
    if not is_allowed:
        raise ValueError(f"MCP.HTTP_HOST '{host}' 에는 열지 않습니다. 127.0.0.1 또는 사설망 주소를 적으세요.")


#------------------------------------------------------------------
# 판정 서버에서 등급을 받지 못했음을 알리는 예외 (도구 결과의 guard.status 로 바뀜)
#------------------------------------------------------------------
class GuardUnverified(Exception):
    def __init__(self, status:str, message:str):
        super().__init__(message)
        self.status = status      # 'busy' | 'unavailable' | 'error'
        self.message = message    # 사람이 읽을 이유 (원문 없음)


#######################################################################################################
# MoaiClient 클래스 — 판정 서버 호출 (동시 제한 · 대기열 · 재시도 · 시간 제한)
#######################################################################################################
class MoaiClient:

    #------------------------------------------------------------------
    # -in : mcp_settings:dict = merge_mcp_settings() 결과
    #------------------------------------------------------------------
    def __init__(self, mcp_settings:dict):
        self.base_url = mcp_settings["MOAI_URL"]
        self.max_queue = int(mcp_settings["MAX_QUEUE"])            # 기다리는 줄 길이
        self.retry_count = int(mcp_settings["RETRY"])              # BUSY 재시도 횟수
        self.slots = anyio.Semaphore(int(mcp_settings["MAX_INFLIGHT"]))   # 동시에 보내는 요청 자리
        self.headers:dict = {}
        if mcp_settings["MOAI_API_KEY"]:
            self.headers["X-API-Key"] = mcp_settings["MOAI_API_KEY"]
        self.http_client:Optional[httpx2.AsyncClient] = None       # 처음 쓸 때 만들어 연결을 다시 씀

    #------------------------------------------------------------------
    # 요청 하나를 보낸다.
    # -in : path:str = '/classify/text', body:dict = JSON 본문
    # -in : timeout_sec:float = 줄 서기 · 재시도까지 합친 최대 시간
    # -out: (status_code:int, response_body:dict)
    #       => 줄이 넘침 · 재시도 뒤에도 BUSY · 시간 초과 · 연결 실패면 GuardUnverified
    #------------------------------------------------------------------
    async def post(self, path:str, body:dict, timeout_sec:float):
        # 1) 줄이 이미 길면 기다리지 않고 바로 busy
        is_full = self.slots.value == 0 and self.slots.statistics().tasks_waiting >= self.max_queue
        if is_full:
            raise GuardUnverified(status=STATUS_BUSY, message="판정 요청이 몰려 있습니다 (어댑터 대기열 초과).")

        # 2) 자리를 얻어 보냄 (전체 시간 제한 안에서)
        is_waiting_slot = True
        try:
            with anyio.fail_after(timeout_sec):
                async with self.slots:
                    is_waiting_slot = False
                    return await self._post_with_retry(path=path, body=body, timeout_sec=timeout_sec)
        except TimeoutError:
            if is_waiting_slot:
                raise GuardUnverified(status=STATUS_BUSY, message=f"{timeout_sec}초 안에 차례가 오지 않았습니다.")
            raise GuardUnverified(status=STATUS_UNAVAILABLE, message=f"판정이 {timeout_sec}초를 넘겼습니다.")

    #------------------------------------------------------------------
    # BUSY 면 Retry-After 만큼 쉬고 다시 보낸다. (다른 오류는 재시도하지 않음)
    #------------------------------------------------------------------
    async def _post_with_retry(self, path:str, body:dict, timeout_sec:float):
        if self.http_client is None:
            # trust_env=False : 환경변수 프록시로 원문이 나가지 않게
            self.http_client = httpx2.AsyncClient(base_url=self.base_url, headers=self.headers, trust_env=False)

        for attempt in range(self.retry_count + 1):
            try:
                response = await self.http_client.post(path, json=body, timeout=timeout_sec)
            except httpx2.TimeoutException:
                raise GuardUnverified(status=STATUS_UNAVAILABLE, message=f"판정이 {timeout_sec}초를 넘겼습니다.")
            except httpx2.HTTPError as e:
                raise GuardUnverified(status=STATUS_UNAVAILABLE, message=f"판정 서버에 연결할 수 없습니다 ({type(e).__name__}).")

            try:
                response_body = response.json()
            except ValueError:
                response_body = None
            if not isinstance(response_body, dict):
                raise GuardUnverified(status=STATUS_ERROR, message=f"판정 서버 응답을 읽을 수 없습니다 (HTTP {response.status_code}).")

            if _error_code_of(response_body) != "BUSY":
                return response.status_code, response_body
            if attempt < self.retry_count:
                await anyio.sleep(_retry_after_sec(response.headers.get("Retry-After")))

        raise GuardUnverified(status=STATUS_BUSY, message="판정 요청이 몰려 있습니다 (재시도 뒤에도 BUSY).")


#------------------------------------------------------------------
# 판정 서버 응답의 오류 코드 ("" 이면 오류 없음)
#------------------------------------------------------------------
def _error_code_of(response_body:dict) -> str:
    error = response_body.get("error")
    if isinstance(error, dict):
        return str(error.get("code") or "")
    return ""


#------------------------------------------------------------------
# Retry-After 헤더 → 쉴 시간(초). 없거나 숫자가 아니면 1초
#------------------------------------------------------------------
def _retry_after_sec(header_value:Optional[str]) -> float:
    try:
        seconds = float(header_value)
    except (TypeError, ValueError):
        return 1.0
    return min(max(seconds, 0.0), MAX_RETRY_AFTER_SEC)


#------------------------------------------------------------------
# 모든 도구에 공통인 HTTP 오류를 도구 오류로 바꾼다.
# -in : status_code:int = 401
#       => 401 AUTH_FAILED / 422 REQUEST_INVALID (받은 값은 메시지에 넣지 않음)
#------------------------------------------------------------------
def _raise_common_errors(status_code:int):
    if status_code == 401:
        raise ToolError("AUTH_FAILED: 판정 서버의 API 키가 없거나 틀립니다. 환경변수 MOAI_API_KEY 를 확인하세요.")
    if status_code == 422:
        raise ToolError("REQUEST_INVALID: 요청 값의 형식이 틀립니다 (context 는 prompt | paste | email | other).")


#######################################################################################################
# GuardTools 클래스 — MCP 도구 함수들
#######################################################################################################
class GuardTools:

    #------------------------------------------------------------------
    # -in : mcp_settings:dict, guard_settings:dict = AGENT_GUARD (서버가 꺼졌을 때의 실패 동작에만 씀)
    # -in : log_file:TextIO = 로그를 쓸 곳 (표준 오류)
    #------------------------------------------------------------------
    def __init__(self, mcp_settings:dict, guard_settings:dict, log_file:TextIO):
        self.mcp_settings = mcp_settings
        self.guard_settings = guard_settings
        self.log_file = log_file
        self.client = MoaiClient(mcp_settings=mcp_settings)

    #------------------------------------------------------------------
    # 로그 한 줄 (표준 오류로만, 원문 넣지 말 것)
    #------------------------------------------------------------------
    def _log(self, message:str):
        print(f"*[moai-guard] {message}", file=self.log_file, flush=True)

    #------------------------------------------------------------------
    # 도구 classify_text : 텍스트 등급
    # -in : text:str = 보내려는 글
    # -option : tool_name = 부르려는 도구, agent = 에이전트 이름, direction = prompt|tool_input|tool_output|save|other
    # -option : context = prompt|paste|email|other, client_ref = 추적 ID
    # -out: {code, label, confidence, probs, keywords, primary_reason, truncated, judged_chars, cached, policy_version,
    #        request_id, guard, message} — 등급을 못 받았으면 code 는 None, guard.status 와 message 에 이유
    #------------------------------------------------------------------
    async def classify_text(self, text:str, tool_name:Optional[str]=None, agent:Optional[str]=None,
                            direction:Optional[str]=None, context:str="other",
                            client_ref:Optional[str]=None) -> dict[str, Any]:
        start_time = time.time()
        body = {"text": text, "context": context, "include_spans": False, "client_ref": client_ref,
                "agent": {"name": agent, "tool_name": tool_name, "direction": direction}}

        # 1) 판정 서버에 물음. 못 받았으면 실패 동작(FAIL_MODE)대로 결과를 만듦
        try:
            status_code, response_body = await self.client.post(path="/classify/text", body=body,
                                                                timeout_sec=float(self.mcp_settings["TIMEOUT_SEC"]))
            _raise_common_errors(status_code=status_code)
            result = self._text_result(response_body=response_body)
        except GuardUnverified as e:
            result = self._unverified_result(status=e.status, message=e.message)

        # 2) 로그
        guard_status = "-"
        if result["guard"]:
            guard_status = result["guard"]["status"]
        self._log(f"classify_text len={len(text)} hash={'-' if result.get('secrets') else text_sha256(normalize_text(text))[:12]} code={result['code'] or '-'} "
                  f"status={guard_status} elapsed_ms={int((time.time() - start_time) * 1000)}")
        return result

    #------------------------------------------------------------------
    # [bong][2026-12-28] MD-038 : 판정 결과의 근거를 가린다 (판정 서버가 이미 가렸어도 한 번 더 — 결과는 같음)
    #   => MCP.REDACT 가 false 이거나 EVIDENCE_REDACT 가 꺼져 있으면 그대로
    # -in : judged:dict = {'code', 'rationale': {'primary_reason', 'keywords', …}, …}
    # -out: judged:dict
    #------------------------------------------------------------------
    def _redact(self, judged:dict) -> dict:
        section = self.mcp_settings.get("REDACT_SECTION") or {}
        if not self.mcp_settings["REDACT"] or not section.get("ENABLED"):
            return judged
        from src.classifier.llm_classifier import KEYWORD_LIST   # 가림을 켰을 때만 필요
        with contextlib.redirect_stdout(self.log_file):          # 가림 로그가 표준 출력(MCP 통신)에 섞이지 않게
            return redact_result(body=judged, channel="mcp", settings={"EVIDENCE_REDACT": section}, lexicon=KEYWORD_LIST)

    #------------------------------------------------------------------
    # /classify/text 응답을 도구 결과로 바꾼다.
    #   => 보낸 쪽이 고칠 수 있는 입력 오류는 도구 오류, 서버 사정으로 못 한 것은 guard.status 로 알림
    #------------------------------------------------------------------
    def _text_result(self, response_body:dict) -> dict:
        error_code = _error_code_of(response_body)
        message = ""
        if error_code:
            message = f"{error_code}: {response_body['error'].get('message') or ''}"
        is_input_error = error_code.startswith("TEXT_") and error_code != "TEXT_API_DISABLED"
        if is_input_error or error_code == "AGENT_INVALID":
            raise ToolError(message)
        if error_code:
            return self._unverified_result(status=status_for_error(error_code), message=message)

        judged = response_body.get("result")
        if not isinstance(judged, dict) or not judged.get("code"):
            return self._unverified_result(status=STATUS_ERROR, message="판정 서버 응답에 등급이 없습니다.")

        # [bong][2026-12-28] MD-038 : 텍스트 결과는 근거가 바깥 칸에 있어 rationale 모양으로 넣어 가린 뒤 되돌림
        flat_rationale = {key: judged.get(key) for key in ["primary_reason", "keywords"]}
        safe_rationale = self._redact({"code": judged["code"], "rationale": flat_rationale})["rationale"]
        judged = {**judged, "primary_reason": safe_rationale["primary_reason"], "keywords": safe_rationale["keywords"]}

        result:dict = {}
        for key in ["code", "label", "confidence", "probs", "keywords", "primary_reason", "truncated", "judged_chars"]:
            result[key] = judged.get(key)
        for key in ["cached", "policy_version", "request_id"]:
            result[key] = response_body.get(key)
        for key in ["final_grade", "secrets", "secrets_note"]:   # [bong][2026-12-29] MD-044 : 비밀값 유형 · 건수 (값 없음, 기능이 꺼져 있으면 칸 없음)
            if judged.get(key) is not None:
                result[key] = judged[key]
        result["guard"] = response_body.get("guard")   # 서버의 AGENT_GUARD 가 꺼져 있으면 None
        result["message"] = ""
        if judged.get("secrets"):   # [bong][2026-12-29] MD-044
            found_text = " · ".join(f"{item['label_ko']} {item['count']}건" for item in judged["secrets"])
            result["message"] = f"비밀값이 들어 있습니다 ({found_text}). 최종 등급 {judged.get('final_grade')} 로 다루고, 보내기 전에 값을 지우세요."
        return result

    #------------------------------------------------------------------
    # 등급을 확인하지 못했을 때의 결과
    #------------------------------------------------------------------
    def _unverified_result(self, status:str, message:str) -> dict:
        guard = decide_guard(code=None, status=status, guard_settings=self.guard_settings)
        return {"code": None, "label": None, "confidence": None, "probs": None, "keywords": [], "primary_reason": "",
                "truncated": False, "judged_chars": 0, "cached": False, "policy_version": None, "request_id": None,
                "guard": guard, "message": f"등급을 확인하지 못했습니다. {message}"}

    #------------------------------------------------------------------
    # 도구 get_grade : 문서 ID 로 등급 조회
    # -in : doc_ids:list = ['DOC-1', 'DOC-2']
    # -out: {"items": [{doc_id, status, grade, ai_allowed, review_status}]}
    #       => 조회하지 못하면 결과 대신 도구 오류 (못 본 문서를 허용으로 읽지 않게)
    #------------------------------------------------------------------
    async def get_grade(self, doc_ids:list[str]) -> dict[str, Any]:
        try:
            status_code, response_body = await self.client.post(path="/grades/lookup", body={"doc_ids": doc_ids},
                                                                timeout_sec=float(self.mcp_settings["TIMEOUT_SEC"]))
        except GuardUnverified as e:
            self._log(f"get_grade count={len(doc_ids)} status={e.status}")
            raise ToolError(f"{e.status.upper()}: {e.message}")
        _raise_common_errors(status_code=status_code)
        if status_code == 400:
            raise ToolError(f"DOC_IDS_INVALID: {response_body.get('detail') or ''}")
        if status_code != 200:
            raise ToolError(f"UNAVAILABLE: 등급을 조회할 수 없습니다 (HTTP {status_code}).")

        items:list = []
        for entry in response_body.get("items") or []:
            item:dict = {}
            for key in ["doc_id", "status", "grade", "ai_allowed", "review_status"]:
                item[key] = entry.get(key)
            items.append(item)
        self._log(f"get_grade count={len(doc_ids)} status=ok")
        return {"items": items}

    #------------------------------------------------------------------
    # 도구 classify_file : 판정 서버 컴퓨터의 파일 등급 (MCP.TOOLS 에 넣을 때만 보임)
    # -in : path:str = '/data/share/a.pdf' (허용 폴더 검사는 서버가 함)
    # -out: {code, label, confidence, probs, primary_reason, keywords, request_id}
    #------------------------------------------------------------------
    async def classify_file(self, path:str) -> dict[str, Any]:
        from src.loader.container_loader import source_type_for   # 이 도구를 켰을 때만 필요

        if "://" in path or not path.startswith("/"):
            raise ToolError("PATH_INVALID: 판정 서버 컴퓨터의 절대 경로를 보내세요 (URL 은 받지 않습니다).")
        body = {"source_type": source_type_for(name=path), "path": path}
        try:
            status_code, response_body = await self.client.post(path="/classify", body=body,
                                                                timeout_sec=float(self.mcp_settings["FILE_TIMEOUT_SEC"]))
        except GuardUnverified as e:
            self._log(f"classify_file status={e.status}")
            raise ToolError(f"{e.status.upper()}: {e.message}")
        _raise_common_errors(status_code=status_code)

        error_code = _error_code_of(response_body)
        if error_code:
            raise ToolError(f"{error_code}: {response_body['error'].get('message') or ''}")
        judged = response_body.get("result")
        if not isinstance(judged, dict):
            raise ToolError(f"UNAVAILABLE: 파일을 판정하지 못했습니다 (HTTP {status_code}).")

        judged = self._redact(judged)   # [bong][2026-12-28] MD-038
        rationale = judged.get("rationale") or {}
        self._log(f"classify_file code={judged.get('code')} status=ok")
        # [bong][2026-12-29] MD-044 : 비밀값을 찾았으면 유형 · 건수와 최종 등급도 (없으면 예전 모양 그대로)
        secret_fields = {key: judged[key] for key in ["secrets", "final_grade"] if judged.get("secrets") and judged.get(key) is not None}
        return {**secret_fields, "code": judged.get("code"), "label": judged.get("label"), "confidence": judged.get("confidence"),
                "probs": judged.get("probs"), "primary_reason": rationale.get("primary_reason", ""),
                "keywords": rationale.get("keywords") or [], "request_id": response_body.get("request_id")}


#------------------------------------------------------------------
# MCP 서버 객체를 만든다. (설정이 틀리면 ValueError)
# -in : settings:dict = settings.yaml 전체, environ:dict = 환경변수
# -option : log_file:TextIO = 로그를 쓸 곳 (default=표준 오류)
# -out: server:MCPServer = MCP.TOOLS 의 도구만 등록된 서버
#------------------------------------------------------------------
def build_server(settings:dict, environ:dict, log_file:Optional[TextIO]=None) -> MCPServer:
    if log_file is None:
        log_file = sys.stderr
    mcp_settings = merge_mcp_settings(settings=settings, environ=environ)
    guard_settings = merge_agent_guard_settings(settings)
    tools = GuardTools(mcp_settings=mcp_settings, guard_settings=guard_settings, log_file=log_file)

    # SDK 로그는 경고부터만 (표준 오류로 나감)
    server = MCPServer(name="moai-guard", instructions="보안 등급(C/S/O) 확인 도구. 외부로 보내기 직전에 classify_text 를 부르세요.",
                       log_level="WARNING")
    tool_table = {
        TOOL_CLASSIFY_TEXT: (tools.classify_text, CLASSIFY_TEXT_DESCRIPTION),
        TOOL_GET_GRADE: (tools.get_grade, GET_GRADE_DESCRIPTION),
        TOOL_CLASSIFY_FILE: (tools.classify_file, CLASSIFY_FILE_DESCRIPTION),
    }
    for tool_name in mcp_settings["TOOLS"]:
        tool_function, description = tool_table[tool_name]
        server.add_tool(tool_function, name=tool_name, description=description)
    return server


#######################################################################################################
# BearerTokenApp 클래스 — http 방식의 토큰 검사 (ASGI 앱을 감쌈)
#######################################################################################################
class BearerTokenApp:

    #------------------------------------------------------------------
    # -in : app = 감쌀 ASGI 앱, token:str = 'Authorization: Bearer <token>' 과 비교할 값
    #------------------------------------------------------------------
    def __init__(self, app, token:str):
        assert token, f'token is empty'
        self.app = app
        self.expected_header = f"Bearer {token}".encode("utf-8")

    async def __call__(self, scope, receive, send):
        # lifespan(시작 · 종료 신호)은 그대로 넘김
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return

        given_header = dict(scope.get("headers") or []).get(b"authorization", b"")
        if hmac.compare_digest(given_header, self.expected_header):   # 걸린 시간으로 토큰을 추측하지 못하게
            await self.app(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": 401, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"unauthorized"})


#------------------------------------------------------------------
# settings.yaml 을 읽는다. (판정 서버와 같은 규칙 : 환경변수 MOAI_DECIDE_SETTINGS 가 있으면 그 파일)
#------------------------------------------------------------------
def load_settings(environ:dict) -> dict:
    settings_path = environ.get("MOAI_DECIDE_SETTINGS", "").strip()
    if not settings_path:
        settings_path = DEFAULT_SETTINGS_PATH
    with open(settings_path, "r", encoding="utf-8") as settings_file:
        return yaml.safe_load(settings_file) or {}


#------------------------------------------------------------------
# 실행 : 설정 읽기 → 도구 등록 → stdio 또는 http 로 대기
# -out: 종료 코드 0 = 정상, 2 = 설정 오류
#------------------------------------------------------------------
def main() -> int:
    environ = dict(os.environ)
    try:
        settings = load_settings(environ=environ)
        mcp_settings = merge_mcp_settings(settings=settings, environ=environ)
        server = build_server(settings=settings, environ=environ)
    except (OSError, ValueError, yaml.YAMLError) as e:
        print(f"[error]mcp_server=>{e}", file=sys.stderr)
        return 2

    if mcp_settings["TRANSPORT"] == "stdio":
        server.run(transport="stdio")
        return 0

    #-------------------------------------------------------------------
    # http : 토큰 검사 + Host 헤더 검사(DNS 리바인딩 방지)
    #-------------------------------------------------------------------
    import uvicorn   # http 방식일 때만 필요

    host = str(mcp_settings["HTTP_HOST"])
    port = int(mcp_settings["HTTP_PORT"])
    transport_security = TransportSecuritySettings(allowed_hosts=[f"{host}:{port}", f"[{host}]:{port}", f"localhost:{port}"])
    http_app = server.streamable_http_app(host=host, transport_security=transport_security)
    uvicorn.run(BearerTokenApp(app=http_app, token=mcp_settings["AUTH_TOKEN"]), host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
