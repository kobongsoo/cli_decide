#----------------------------------------------------------------------
# 서버와 말하기 · 출입증 보관 (MD-040)
# - 표준 라이브러리 http.client 만 씀 : 다른 주소로 넘기는 응답(redirect)을 따라가지 않아 출입증이 딴 곳으로 새지 않음
# - 서버 인증서는 윈도우 인증서 저장소로 확인 (기관이 만든 인증서도 PC 에 깔려 있으면 됨)
#----------------------------------------------------------------------
# 서버로 보내는 것 : 해시 · 무작위 번호 · 확장자 · 등급 · 상태 · 본문(처음 보는 것만)
#   => 경로는 어떤 때에도 보내지 않음. 이름은 서버가 REPORT_FILE_NAMES 를 켰을 때 목록 요약에만
#----------------------------------------------------------------------

import getpass
import http.client
import json
import os
import socket
import ssl
import sys
from urllib.parse import urlsplit

# 전역 변수들 선언
#----------------------------------------------------------------------
TIMEOUT_SEC:int = 60
TOKEN_FILE:str = "token.bin"
INVENTORY_STEP:int = 1000                        # 목록 한 묶음 (서버의 한도와 같음)


# 서버에 닿지 못함 (다음 스캔에 다시)
class ServerDown(Exception):
    pass


# 서버가 거절함. code = 'DEVICE_REVOKED' 처럼 서버가 준 이름 (없으면 '')
class ServerRefused(Exception):

    def __init__(self, status:int, code:str, message:str):
        super().__init__(message)
        self.status = status
        self.code = code


#######################################################################################################
# 출입증 보관 : 윈도우는 DPAPI(이 사용자로 로그인해야만 풀림), 그 밖(개발용)은 나만 읽는 파일
#######################################################################################################
def protect(data:bytes, is_unprotect:bool = False) -> bytes:
    if sys.platform != "win32":
        return data
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    source = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    result = Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt32.CryptUnprotectData if is_unprotect else crypt32.CryptProtectData
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):      # 1 = 창을 띄우지 않음
        raise OSError(ctypes.get_last_error(), "출입증을 보호하지 못했습니다.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(ctypes.cast(result.data, ctypes.c_void_p))


def save_token(data_dir:str, token:str):
    path = os.path.join(data_dir, TOKEN_FILE)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600), "wb") as token_file:
        token_file.write(protect(token.encode("ascii")))


# 없거나 풀 수 없으면 '' (다시 등록함)
def load_token(data_dir:str) -> str:
    try:
        with open(os.path.join(data_dir, TOKEN_FILE), "rb") as token_file:
            return protect(token_file.read(), is_unprotect=True).decode("ascii")
    except (OSError, UnicodeDecodeError):
        return ""


def delete_token(data_dir:str):
    try:
        os.remove(os.path.join(data_dir, TOKEN_FILE))
    except FileNotFoundError:
        pass


#######################################################################################################
# AgentClient
#######################################################################################################
class AgentClient:

    def __init__(self, server:str, data_dir:str):
        self.address = urlsplit(server)
        self.data_dir = data_dir
        self.token = load_token(data_dir)
        self.connection = None

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def open(self) -> http.client.HTTPConnection:
        if self.connection is None:
            if self.address.scheme == "https":
                self.connection = http.client.HTTPSConnection(self.address.hostname, self.address.port, timeout=TIMEOUT_SEC, context=ssl.create_default_context())
            else:
                self.connection = http.client.HTTPConnection(self.address.hostname, self.address.port, timeout=TIMEOUT_SEC)
        return self.connection

    #------------------------------------------------------------------
    # 요청 하나. body 는 bytes 나 열린 파일
    #------------------------------------------------------------------
    def request(self, method:str, path:str, body=None, headers:dict = {}):
        try:
            connection = self.open()
            try:
                connection.request(method, path, body=body, headers={**headers, **({"X-Moai-Device": self.token} if self.token else {})})
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass                                       # 큰 파일을 다 받기 전에 서버가 거절함 → 아래에서 그 답을 읽음
            response = connection.getresponse()
            status, data, must_close = response.status, response.read(), response.will_close
        except (OSError, http.client.HTTPException) as e:
            self.close()
            raise ServerDown(f"서버에 연결하지 못했습니다 ({type(e).__name__})")
        if must_close:
            self.close()
        try:
            answer = json.loads(data)
        except ValueError:
            answer = {}
        if 200 <= status < 300:
            return answer
        detail = answer.get("detail") if isinstance(answer, dict) else ""
        if status >= 500:
            raise ServerDown(f"서버가 잠시 답하지 못합니다 ({status})")
        if isinstance(detail, dict):
            raise ServerRefused(status, str(detail.get("code") or ""), str(detail.get("message") or ""))
        raise ServerRefused(status, "", detail if isinstance(detail, str) else f"서버가 거절했습니다 ({status})")

    def post_json(self, path:str, value:dict):
        return self.request("POST", path, body=json.dumps(value).encode("utf-8"), headers={"Content-Type": "application/json"})

    # 등록하고 출입증을 받음
    def enroll(self, code:str):
        self.token = ""
        answer = self.post_json("/agent/enroll", {"code": code, "user_name": getpass.getuser(), "pc_name": socket.gethostname()})
        save_token(self.data_dir, answer["token"])
        self.token = answer["token"]

    def session(self) -> dict:
        return self.request("GET", "/agent/session")

    def grades(self, hashes:list) -> list:
        return self.post_json("/agent/grades/by-hash", {"sha256": hashes})

    def job(self, job_id:str) -> dict:
        return self.request("GET", f"/agent/jobs/{job_id}")

    # 본문만 보냄 (이름 · 경로 없음)
    def upload(self, path:str, size:int, sha256:str, doc_key:str) -> dict:
        try:
            source_file = open(path, "rb")
        except OSError:
            raise ServerRefused(400, "LOCAL_READ", "파일을 읽을 수 없습니다.")
        with source_file:
            return self.request("POST", "/agent/upload", body=source_file,
                                headers={"Content-Length": str(size), "Content-Type": "application/octet-stream", "X-Doc-Key": doc_key,
                                         "X-Doc-Ext": os.path.splitext(path)[1].lower(), "X-Content-SHA256": sha256})

    # 목록 요약. 지난번과 같으면 지문만 감
    def send_inventory(self, scan:dict, items:list) -> int:
        if not self.post_json("/agent/inventory", scan)["need_items"]:
            return 0
        for start in range(0, max(len(items), 1), INVENTORY_STEP):
            part = items[start:start + INVENTORY_STEP]
            self.post_json("/agent/inventory", {**scan, "items": part, "is_last": start + INVENTORY_STEP >= len(items)})
        return len(items)
