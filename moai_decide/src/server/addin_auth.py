#----------------------------------------------------------------------
# Word 애드인을 접속 키 없이 쓰기 (MD-048) — 등록 코드 · PC 출입증 · 앞단 서버의 윈도우 로그인
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - 설정 : config/settings.yaml 의 ADDIN.AUTH (METHODS 가 비면 지금처럼 키 입력)
# - 관리 : tools/make_addin_package.py (등록 코드 · 승인 · 막기)
# - 출처 : cli_decide/specs/MD-048-addin-keyless-auth
#----------------------------------------------------------------------
# 흐름 :
#   1) 관리자가 등록 코드(기한 · 대수)를 만들어 배포 파일에 넣음
#   2) 작업창이 처음 열릴 때 POST /addin/enroll → PC(윈도우 사용자)마다 다른 출입증
#   3) 앱 전역 키 검사가 identify() 를 불러, DEVICE_PATHS 에서만 출입증을 받아 줌
# 지키는 것 :
#   => 등록 코드와 출입증은 지문(sha256)만 저장한다. 둘 다 256비트 무작위라 느린 해시를 쓰지 않는다
#   => 출입증은 '누구인지'가 아니라 '등록된 PC'의 표시다. 그 PC 사용자는 꺼내 볼 수 있으므로 열리는 경로를 좁혀 둔다
#----------------------------------------------------------------------

import contextlib
import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional
from uuid import uuid4

from fastapi import HTTPException, Request

from src.label.bundle import resolve_secret
from src.server.addin_store import to_db_time

# 전역 변수들 선언
#----------------------------------------------------------------------
METHOD_KEY:str = "key"                       # 지금까지의 접속 키
METHOD_DEVICE:str = "device"                 # PC 출입증
METHOD_WINDOWS:str = "windows"               # 앞단 서버가 확인한 윈도우 계정
DEVICE_HEADER:str = "X-Moai-Device"
PROXY_SECRET_HEADER:str = "X-Moai-Proxy-Secret"
STATUS_PENDING, STATUS_ACTIVE, STATUS_REVOKED = "pending", "active", "revoked"
SESSION_PATH:str = "/addin/session"
ENROLL_PATH:str = "/addin/enroll"
# 출입증 · 윈도우 로그인으로 열리는 요청은 이것뿐 (확정 기록 목록 · 결과 조회 등은 접속 키만)
DEVICE_PATHS:tuple = (
    ("GET", re.compile(r"/addin/session")), ("POST", re.compile(r"/addin/classify")), ("POST", re.compile(r"/addin/confirm")),
    ("POST", re.compile(r"/addin/confirm/cfm-[0-9a-f]{32}/written")), ("POST", re.compile(r"/addin/label/verify")))
# [bong][2026-12-31] MD-040 : 출입증을 쓰는 곳. 워드 애드인 출입증으로 PC 에이전트 주소를, 그 반대로도 열 수 없음
SCOPE_ADDIN, SCOPE_PC_AGENT = "addin", "pc_agent"
USED_COLUMNS:dict = {SCOPE_ADDIN: "used_count", SCOPE_PC_AGENT: "agent_used_count"}   # 대수는 쓰는 곳마다 셈 (한 PC 에 둘 다 깔아도 1대)
ADDED_COLUMNS:tuple = (("addin_devices", "scope", "TEXT NOT NULL DEFAULT 'addin'"), ("addin_enroll_codes", "agent_used_count", "INTEGER NOT NULL DEFAULT 0"))
LAST_SEEN_STEP_SEC:int = 3600                # 마지막 사용 시각은 한 시간에 한 번만 고쳐 씀 (요청마다 DB 쓰기를 하지 않게)
MAX_NAME_CHARS:int = 64
DEFAULT_AUTH_SETTINGS:dict = {
    "METHODS": [], "APPROVAL": "manual", "ALLOWED_NETWORKS": [], "TOKEN_DAYS": 365, "PROXY_USER_HEADER": "X-Moai-User", "PROXY_SECRET": ""}
SCHEMAS:tuple = ("""
CREATE TABLE IF NOT EXISTS addin_enroll_codes (
    enroll_id TEXT PRIMARY KEY, code_sha256 TEXT NOT NULL UNIQUE, label TEXT NOT NULL,
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL, max_devices INTEGER NOT NULL,
    used_count INTEGER NOT NULL DEFAULT 0, closed_at TEXT)
""", """
CREATE TABLE IF NOT EXISTS addin_devices (
    device_id TEXT PRIMARY KEY, token_sha256 TEXT NOT NULL UNIQUE, enroll_id TEXT NOT NULL, status TEXT NOT NULL,
    user_name TEXT, pc_name TEXT, client_ip TEXT, created_at TEXT NOT NULL, last_seen_at TEXT, expires_at TEXT NOT NULL)
""")
DEVICE_LIST_COLUMNS:str = "device_id, enroll_id, scope, status, user_name, pc_name, client_ip, created_at, last_seen_at, expires_at"   # 지문은 빼고 보임


def fingerprint(value:str) -> str:
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()


# 사람이 서로 맞춰 볼 짧은 번호 ('dev-3f9a2c…' → '3F9A2C')
def check_number(device_id:str) -> str:
    return device_id[4:10].upper()


# 화면 · 앞단 서버에서 온 이름 다듬기. 쓸 수 없는 글이면 ''
def clean_name(name) -> str:
    text = unicodedata.normalize("NFC", str(name or "")).strip()
    return text[:MAX_NAME_CHARS] if text.isprintable() else ""


#######################################################################################################
# AddinAuthStore 클래스 : 등록 코드와 PC 목록 (결과 DB 파일에 표 2개)
#######################################################################################################
class AddinAuthStore:

    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        with self.connect() as connection:
            for schema in SCHEMAS:
                connection.execute(schema)
            # [bong][2026-12-31] MD-040 : 전에 만든 표에는 칸을 더함 (전에 등록한 PC 는 모두 애드인)
            for table, column, column_type in ADDED_COLUMNS:
                if column not in [row["name"] for row in connection.execute(f"PRAGMA table_info({table})")]:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")

    @contextlib.contextmanager
    def connect(self):
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:                       # 정상이면 저장, 예외면 되돌림
                yield connection
        finally:
            connection.close()

    #------------------------------------------------------------------
    # 등록 코드 만들기
    # -in : label = '본관 1차', days = 기한(일), max_devices = 최대 대수
    # -out: (enroll_id, code) = code 는 여기서만 볼 수 있음
    #------------------------------------------------------------------
    def create_code(self, label:str, days:int, max_devices:int) -> tuple:
        assert label, f'label is empty'
        assert days > 0 and max_devices > 0, f'days · max_devices is wrong'
        now = datetime.now(timezone.utc)
        enroll_id = "enr-" + uuid4().hex[:12]
        code = secrets.token_urlsafe(32)
        with self.connect() as connection:
            connection.execute("INSERT INTO addin_enroll_codes (enroll_id, code_sha256, label, created_at, expires_at, max_devices) VALUES (?, ?, ?, ?, ?, ?)",
                               [enroll_id, fingerprint(code), label, to_db_time(now), to_db_time(now + timedelta(days=days)), max_devices])
        return enroll_id, code

    def list_codes(self) -> list:
        with self.connect() as connection:
            rows = connection.execute("SELECT enroll_id, label, created_at, expires_at, max_devices, used_count, agent_used_count, closed_at "
                                      "FROM addin_enroll_codes ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    # 등록 코드 끝내기 (이미 등록된 PC 는 그대로)
    def close_code(self, enroll_id:str) -> bool:
        with self.connect() as connection:
            changed = connection.execute("UPDATE addin_enroll_codes SET closed_at = COALESCE(closed_at, ?) WHERE enroll_id = ?",
                                         [to_db_time(datetime.now(timezone.utc)), enroll_id])
            return changed.rowcount == 1

    #------------------------------------------------------------------
    # PC 등록
    # => 대수는 UPDATE 한 문장으로 지킴 (동시에 몰려도 넘지 않음)
    # -option: scope = 출입증을 쓸 곳 (default=애드인)  [bong][2026-12-31] MD-040
    # -out: {device_id, token, status} | None = 없는 코드 · 기한 끝 · 대수 넘음 · 끝낸 코드
    #------------------------------------------------------------------
    def enroll(self, code:str, status:str, token_days:int, user_name:str, pc_name:str, client_ip:str, scope:str = SCOPE_ADDIN) -> Optional[dict]:
        used_column = USED_COLUMNS[scope]
        now = datetime.now(timezone.utc)
        code_sha256 = fingerprint(code)
        device_id = "dev-" + uuid4().hex
        token = secrets.token_urlsafe(32)
        with self.connect() as connection:
            changed = connection.execute(f"UPDATE addin_enroll_codes SET {used_column} = {used_column} + 1 WHERE code_sha256 = ? AND closed_at IS NULL "
                                         f"AND expires_at > ? AND {used_column} < max_devices", [code_sha256, to_db_time(now)])
            if changed.rowcount != 1:
                return None
            enroll_id = connection.execute("SELECT enroll_id FROM addin_enroll_codes WHERE code_sha256 = ?", [code_sha256]).fetchone()["enroll_id"]
            connection.execute("INSERT INTO addin_devices (device_id, token_sha256, enroll_id, status, user_name, pc_name, client_ip, created_at, expires_at, scope) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                               [device_id, fingerprint(token), enroll_id, status, user_name or None, pc_name or None, client_ip,
                                to_db_time(now), to_db_time(now + timedelta(days=token_days)), scope])
        return {"device_id": device_id, "token": token, "status": status}

    #------------------------------------------------------------------
    # 출입증 → PC. 쓰는 동안에는 기한이 계속 늘어남
    # -out: {device_id, status, …} | None = 없거나 기한이 지남
    #------------------------------------------------------------------
    def find_device(self, token:str, token_days:int, scope:str = SCOPE_ADDIN) -> Optional[dict]:
        now = datetime.now(timezone.utc)
        with self.connect() as connection:
            row = connection.execute(f"SELECT {DEVICE_LIST_COLUMNS} FROM addin_devices WHERE token_sha256 = ? AND expires_at > ? AND scope = ?",
                                     [fingerprint(token), to_db_time(now), scope]).fetchone()
            if row is None:
                return None
            is_old = row["last_seen_at"] is None or row["last_seen_at"] < to_db_time(now - timedelta(seconds=LAST_SEEN_STEP_SEC))
            if row["status"] == STATUS_ACTIVE and is_old:
                connection.execute("UPDATE addin_devices SET last_seen_at = ?, expires_at = ? WHERE device_id = ?",
                                   [to_db_time(now), to_db_time(now + timedelta(days=token_days)), row["device_id"]])
        return dict(row)

    def list_devices(self, status:Optional[str] = None) -> list:
        where, values = ("WHERE status = ?", [status]) if status else ("", [])
        with self.connect() as connection:
            rows = connection.execute(f"SELECT {DEVICE_LIST_COLUMNS} FROM addin_devices {where} ORDER BY created_at DESC, rowid DESC", values).fetchall()
        return [{**dict(row), "check_number": check_number(row["device_id"])} for row in rows]

    # 승인 : 기다리는 PC 만 (막은 PC 를 실수로 되살리지 않게)
    def approve(self, device_id:str) -> bool:
        with self.connect() as connection:
            changed = connection.execute("UPDATE addin_devices SET status = ? WHERE device_id = ? AND status = ?", [STATUS_ACTIVE, device_id, STATUS_PENDING])
            return changed.rowcount == 1

    # 막기  -option: is_code_closed = True 면 그 PC 가 쓴 등록 코드도 끝냄 (스스로 다시 등록하지 못하게)
    def revoke(self, device_id:str, is_code_closed:bool) -> bool:
        with self.connect() as connection:
            row = connection.execute("SELECT enroll_id FROM addin_devices WHERE device_id = ?", [device_id]).fetchone()
            if row is None:
                return False
            connection.execute("UPDATE addin_devices SET status = ? WHERE device_id = ?", [STATUS_REVOKED, device_id])
        if is_code_closed:
            self.close_code(row["enroll_id"])
        return True

    # 처음 확정할 때 적은 이름을 목록에도 (비어 있을 때만)
    def set_user_name(self, device_id:str, user_name:str):
        with self.connect() as connection:
            connection.execute("UPDATE addin_devices SET user_name = ? WHERE device_id = ? AND user_name IS NULL", [user_name, device_id])


#######################################################################################################
# AddinAuth 클래스 : 요청이 누구 것인지 정함
#######################################################################################################
class AddinAuth:

    # -in : settings_fn = 애드인 설정(AUTH 포함, 틀린 값이면 ENABLED=False), db_path_fn = 결과 DB 경로
    # -option : scope · device_paths · session_path = PC 에이전트(MD-040)가 같은 방식을 제 주소에 쓸 때  [bong][2026-12-31]
    def __init__(self, settings_fn:Callable, db_path_fn:Callable, scope:str = SCOPE_ADDIN, device_paths:tuple = DEVICE_PATHS, session_path:str = SESSION_PATH):
        self.settings_fn = settings_fn
        self.db_path_fn = db_path_fn
        self.scope = scope
        self.device_paths = device_paths
        self.session_path = session_path
        self.store:Optional[AddinAuthStore] = None

    # 켜진 방법들 (애드인이 꺼져 있으면 빈 목록)
    def methods(self) -> list:
        settings = self.settings_fn()
        return list(settings["AUTH"]["METHODS"]) if settings["ENABLED"] else []

    def get_store(self) -> AddinAuthStore:
        db_path = self.db_path_fn()
        if self.store is None or self.store.db_path != db_path:
            self.store = AddinAuthStore(db_path=db_path)
        return self.store

    #------------------------------------------------------------------
    # 앞단 서버가 알려 준 윈도우 계정
    # => 비밀값이 맞을 때만 믿는다. 주소(request.client)는 X-Forwarded-For 로 바뀔 수 있어 기준으로 쓰지 않음
    # -out: 계정 글 | '' = 이 방법으로 온 요청이 아님
    #------------------------------------------------------------------
    def windows_user(self, request:Request, auth:dict) -> str:
        expected_secret = resolve_secret(auth["PROXY_SECRET"])
        given_secrets = request.headers.getlist(PROXY_SECRET_HEADER)
        users = request.headers.getlist(auth["PROXY_USER_HEADER"])
        if not expected_secret or len(given_secrets) != 1 or len(users) != 1:   # 머리글이 둘이면 이용자가 끼워 넣은 것일 수 있음
            return ""
        if not hmac.compare_digest(given_secrets[0].encode("utf-8"), expected_secret.encode("utf-8")):
            return ""
        return clean_name(users[0])

    #------------------------------------------------------------------
    # 앱 전역 키 검사에서 부름
    # -out: {method, status, device_id, verified_user} | None = 이 방법으로 들어올 수 없는 요청 → 접속 키를 검사
    #------------------------------------------------------------------
    def identify(self, request:Request) -> Optional[dict]:
        is_device_path = any(method == request.method and path.fullmatch(request.url.path) for method, path in self.device_paths)
        if not is_device_path:
            return None
        methods = self.methods()
        auth = self.settings_fn()["AUTH"]
        if METHOD_WINDOWS in methods:
            user = self.windows_user(request=request, auth=auth)
            if user:
                return {"method": METHOD_WINDOWS, "status": STATUS_ACTIVE, "device_id": None, "verified_user": user}
        token = request.headers.get(DEVICE_HEADER, "")
        if METHOD_DEVICE not in methods or not token:
            return None
        device = self.get_store().find_device(token=token, token_days=auth["TOKEN_DAYS"], scope=self.scope)
        if device is None:
            return None
        is_waiting_answer = device["status"] == STATUS_PENDING and request.url.path == self.session_path   # 기다리는 중임을 알려 주는 것만
        if device["status"] != STATUS_ACTIVE and not is_waiting_answer:
            if device["status"] == STATUS_PENDING:
                raise auth_error("DEVICE_PENDING", "관리자의 승인을 기다리고 있습니다.")
            raise auth_error("DEVICE_REVOKED", "이 PC는 사용이 중지됐습니다. 관리자에게 문의하세요.")
        return {"method": METHOD_DEVICE, "status": device["status"], "device_id": device["device_id"], "verified_user": None}

    #------------------------------------------------------------------
    # POST /addin/enroll 의 본체 (접속 키 없이 열리므로 여기서 모두 검사)
    # => 왜 안 되는지는 서버 로그에만. 화면에는 같은 글을 보여 코드가 있는지 떠볼 수 없게 함
    #------------------------------------------------------------------
    def enroll(self, code:str, user_name:str, pc_name:str, client_ip:str) -> dict:
        auth = self.settings_fn()["AUTH"]
        denied = auth_error("ENROLL_DENIED", "이 PC를 등록할 수 없습니다. 관리자에게 문의하세요.")
        if not is_allowed_network(client_ip=client_ip, networks=auth["ALLOWED_NETWORKS"]):
            print(f"[warn]{self.scope}: 허용하지 않은 네트워크에서 등록을 요청해 거부했습니다")
            raise denied
        status = STATUS_ACTIVE if auth["APPROVAL"] == "auto" else STATUS_PENDING
        device = self.get_store().enroll(code=code, status=status, token_days=auth["TOKEN_DAYS"], user_name=clean_name(user_name),
                                         pc_name=clean_name(pc_name), client_ip=client_ip, scope=self.scope)
        if device is None:
            print(f"[warn]{self.scope}: 등록 코드가 없거나, 기한 · 대수를 넘었거나, 끝낸 코드라 거부했습니다")
            raise denied
        print(f"*[{self.scope}] 새 PC 등록 {check_number(device['device_id'])} status={status}")
        return {**device, "check_number": check_number(device["device_id"])}


def auth_error(code:str, message:str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": code, "message": message})


# 허용 네트워크 안인지 (목록이 비면 모두 허용. IPv6 로 감싼 IPv4 는 풀어서 봄)
def is_allowed_network(client_ip:str, networks:list) -> bool:
    if not networks:
        return True
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return any(address in ipaddress.ip_network(network) for network in networks)


#######################################################################################################
# 접속 로그 가림 : 작업창 주소의 enroll=<등록 코드> 가 uvicorn 접속 로그에 남지 않게
#######################################################################################################
class EnrollCodeFilter(logging.Filter):

    PATTERN = re.compile(r"(enroll=)[^&\s\"]+")

    def filter(self, record:logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.PATTERN.sub(r"\1***", value) if isinstance(value, str) else value for value in record.args)
        return True


def hide_enroll_codes_in_access_log():
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, EnrollCodeFilter) for item in access_logger.filters):
        access_logger.addFilter(EnrollCodeFilter())
