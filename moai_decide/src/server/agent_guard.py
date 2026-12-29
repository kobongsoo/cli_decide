#----------------------------------------------------------------------
# moai_decide 에이전트 등급 가드 (MD-029 1단계) — 가드 판단 · 원문 없는 기록 · 조회
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : from src.server.agent_guard import merge_agent_guard_settings, decide_guard, AgentGuardStore
# - 출처 : cli_decide/specs/MD-029-agent-grade-guard (spec · plan)
#----------------------------------------------------------------------
# 하는 일 :
#   - AI 에이전트가 /classify/text 에 agent 칸을 붙여 부르면, 등급으로 '막을 것이었는지(would_block)' 를 정한다.
#   - 1단계 모드는 observe(기록만) 하나 => 결정(decision)은 늘 allow. mask · block 은 2단계라 시작할 때 거부한다.
#   - 호출마다 agent_guard_events 에 한 줄 남긴다. 원문은 남기지 않는다 (해시 앞 12자 · 길이만).
# 왜 따로 두나 :
#   - classify_results 에 넣으면 TEXT_API.SAVE_RESULTS=false(저장 안 함) 결정과 부딪히고 N2SF 집계에 섞인다.
#   - 이 파일은 MCP 어댑터(mcp_server.py)도 가져다 쓴다 => 무거운 모듈을 import 하지 않고, 판단 함수는 출력하지 않는다
#     (stdio MCP 는 표준 출력이 통신 통로라서 print 하면 깨짐).
#----------------------------------------------------------------------
# 호출 예시
# guard_settings = merge_agent_guard_settings(settings)
# guard = decide_guard(code='C', status='ok', guard_settings=guard_settings)
# => {'mode': 'observe', 'would_block': True, 'decision': 'allow', 'status': 'ok'}
#----------------------------------------------------------------------

import contextlib
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# AGENT_GUARD 기본값 (settings.yaml 에 섹션이 없거나 키가 빠졌을 때)
DEFAULT_AGENT_GUARD_SETTINGS = {
    "ENABLED": True,           # false 면 agent 칸을 무시 (기록 안 함, guard 칸 없음)
    "MODE": "observe",         # 1단계는 observe 만
    "BLOCK_GRADES": ["C"],     # would_block 기준 등급
    "FAIL_MODE": "open",       # 판정 못 할 때 open = allow / closed = deny_unverified
    "KEEP_DAYS": 90,           # 기록 보관 기간(일), 0 이면 지우지 않음
    "EVENTS_LIMIT": 1000,      # /agent-guard/events 한 번에 돌려줄 최대 건수
}

MODE_OBSERVE = "observe"
PHASE2_MODES = ("mask", "block")          # 2단계 모드 (지금 쓰면 시작 거부)
GRADE_CODES = ("C", "S", "O")

# 가드 상태
STATUS_OK = "ok"                          # 판정함
STATUS_BUSY = "busy"                      # 요청이 몰려 판정 못 함
STATUS_UNAVAILABLE = "unavailable"        # 모델 · 서버를 쓸 수 없음
STATUS_ERROR = "error"                    # 입력 오류 · 서버 내부 오류

DECISION_ALLOW = "allow"
DECISION_DENY_UNVERIFIED = "deny_unverified"   # 검사하지 못했으므로 통과시키지 않음 (FAIL_MODE closed)

UNAVAILABLE_ERROR_CODES = ("MODEL_ERROR", "MODEL_TIMEOUT", "TEXT_API_DISABLED")

CLEANUP_INTERVAL_SEC = 24 * 60 * 60       # 오래된 기록 정리 간격 (하루)
WRITE_TIMEOUT_SEC = 1.0                   # DB 가 잠겼을 때 기다리는 시간. 짧게 => 기록 때문에 판정 응답이 늦어지지 않게

CREATE_EVENTS_SQL = """
CREATE TABLE IF NOT EXISTS agent_guard_events (
    event_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    agent TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    direction TEXT NOT NULL,
    mode TEXT NOT NULL,
    code TEXT,
    confidence REAL,
    would_block INTEGER NOT NULL,
    decision TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT,
    text_sha12 TEXT,
    text_len INTEGER NOT NULL,
    cached INTEGER NOT NULL,
    policy_version TEXT,
    request_id TEXT,
    client_ref TEXT,
    elapsed_ms INTEGER,
    secrets TEXT
)
"""
CREATE_INDEX_SQLS = [
    "CREATE INDEX IF NOT EXISTS idx_agent_guard_created ON agent_guard_events(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_agent_guard_agent ON agent_guard_events(agent, tool_name)",
    "CREATE INDEX IF NOT EXISTS idx_agent_guard_code ON agent_guard_events(code)",
]

# save_event 가 받는 칸 (순서 = INSERT 순서, event_id · created_at 은 저장소가 만듦)
EVENT_COLUMNS:list = [
    "agent", "tool_name", "direction", "mode", "code", "confidence", "would_block", "decision", "status", "error_code",
    "text_sha12", "text_len", "cached", "policy_version", "request_id", "client_ref", "elapsed_ms",
    "secrets",   # [bong][2026-12-29] MD-044 찾은 비밀값 유형 · 건수 JSON (값 없음)
]


#------------------------------------------------------------------
# AGENT_GUARD 설정에 기본값을 채우고 검사한다.
# -in : settings:dict = settings.yaml 전체 (AGENT_GUARD 가 없어도 됨)
# -out: guard_settings:dict = 기본값 + 설정값
#       => 값이 잘못되면 ValueError (서버 · MCP 어댑터가 시작하지 않게)
#------------------------------------------------------------------
def merge_agent_guard_settings(settings:Optional[dict]) -> dict:
    # 1) 기본값 복사 후 설정값으로 덮어쓰기
    guard_settings = dict(DEFAULT_AGENT_GUARD_SETTINGS)
    guard_settings["BLOCK_GRADES"] = list(DEFAULT_AGENT_GUARD_SETTINGS["BLOCK_GRADES"])
    section = {}
    if settings:
        section = settings.get("AGENT_GUARD") or {}
    for key, value in section.items():
        guard_settings[key] = value

    # 2) 모드 : 막지 못하는데 막는 줄 알면 위험하므로 조용히 observe 로 바꾸지 않고 거부
    mode = guard_settings["MODE"]
    if mode in PHASE2_MODES:
        raise ValueError(f"AGENT_GUARD.MODE '{mode}' 는 2단계 기능입니다. 지금은 'observe' 만 쓸 수 있습니다.")
    if mode != MODE_OBSERVE:
        raise ValueError(f"AGENT_GUARD.MODE 값이 틀립니다: '{mode}' (쓸 수 있는 값: observe)")

    # 3) 실패 동작
    if guard_settings["FAIL_MODE"] not in ("open", "closed"):
        raise ValueError(f"AGENT_GUARD.FAIL_MODE 값이 틀립니다: '{guard_settings['FAIL_MODE']}' (open | closed)")

    # 4) 기준 등급
    block_grades = guard_settings["BLOCK_GRADES"]
    if not isinstance(block_grades, list):
        raise ValueError("AGENT_GUARD.BLOCK_GRADES 는 목록이어야 합니다. 예: [\"C\"]")
    for grade_code in block_grades:
        if grade_code not in GRADE_CODES:
            raise ValueError(f"AGENT_GUARD.BLOCK_GRADES 에 모르는 등급이 있습니다: '{grade_code}' (C · S · O)")

    # 5) 숫자
    if int(guard_settings["KEEP_DAYS"]) < 0:
        raise ValueError("AGENT_GUARD.KEEP_DAYS 는 0 이상이어야 합니다 (0 = 지우지 않음).")
    if int(guard_settings["EVENTS_LIMIT"]) < 1:
        raise ValueError("AGENT_GUARD.EVENTS_LIMIT 는 1 이상이어야 합니다.")
    return guard_settings


#------------------------------------------------------------------
# 텍스트 판정 오류 코드를 가드 상태로 바꾼다.
# -in : error_code:str = 'BUSY' ("" 이면 오류 없음)
# -out: status:str = 'ok' | 'busy' | 'unavailable' | 'error'
#------------------------------------------------------------------
def status_for_error(error_code:str) -> str:
    if not error_code:
        return STATUS_OK
    if error_code == "BUSY":
        return STATUS_BUSY
    if error_code in UNAVAILABLE_ERROR_CODES:
        return STATUS_UNAVAILABLE
    return STATUS_ERROR


#------------------------------------------------------------------
# 등급과 상태로 가드 판단을 만든다.
# -in : code:str = 'C' | 'S' | 'O' (판정 못 했으면 None)
# -in : status:str = 'ok' | 'busy' | 'unavailable' | 'error'
# -in : guard_settings:dict = merge_agent_guard_settings() 결과
# -out: guard:dict = {mode, would_block, decision, status}
#       => 판정 못 했으면 would_block 은 False (막혔을지 알 수 없음 — status 를 함께 볼 것)
#------------------------------------------------------------------
def decide_guard(code:Optional[str], status:str, guard_settings:dict) -> dict:
    would_block:bool = False
    decision:str = DECISION_ALLOW

    if status == STATUS_OK:
        would_block = code in guard_settings["BLOCK_GRADES"]   # observe 라서 표시만 하고 decision 은 allow 그대로
    elif guard_settings["FAIL_MODE"] == "closed":
        decision = DECISION_DENY_UNVERIFIED

    return {"mode": guard_settings["MODE"], "would_block": would_block, "decision": decision, "status": status}


#------------------------------------------------------------------
# 조회 기간 글을 시각으로 바꾼다.
# -in : text:str = '2026-12-23' 또는 '2026-12-23T09:00:00+09:00' ("" 이면 None)
# -in : is_until:bool = True 면 끝 시각 => 날짜만 있으면 그날 끝(다음 날 0시)까지 포함
# -out: moment:Optional[datetime] = 시간대가 붙은 시각 (시간대가 없으면 이 컴퓨터 시간대로 봄)
#       => 읽을 수 없으면 ValueError
#------------------------------------------------------------------
def parse_period_time(text:Optional[str], is_until:bool) -> Optional[datetime]:
    if not text:
        return None
    moment = datetime.fromisoformat(text)
    is_date_only = len(text) == 10   # 'YYYY-MM-DD'
    if is_date_only and is_until:
        moment = moment + timedelta(days=1)
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment


#------------------------------------------------------------------
# DB 에 넣는 시각 글 (UTC, 자릿수 고정 => 글자 비교가 시간 비교와 같아짐)
#------------------------------------------------------------------
def _to_db_time(moment:datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


#######################################################################################################
# AgentGuardStore 클래스 — 가드 기록 쓰기 · 조회 · 집계 · 정리
#######################################################################################################
class AgentGuardStore:

    #------------------------------------------------------------------
    # 초기화 : 표를 만들고 보관 기간이 지난 기록을 지운다.
    # -in : db_path:str = 'data/moai_decide_results.db' (ResultStore 와 같은 파일, 표만 따로)
    # -in : keep_days:int = 90 (0 이면 지우지 않음)
    #------------------------------------------------------------------
    def __init__(self, db_path:str, keep_days:int):
        assert db_path, f'db_path is empty'

        self.db_path = db_path                # SQLite 파일 경로
        self.keep_days = int(keep_days)       # 보관 기간(일)
        self.last_cleanup_time:float = 0.0    # 마지막으로 정리한 시각

        with self._connect() as conn:
            conn.execute(CREATE_EVENTS_SQL)
            for index_sql in CREATE_INDEX_SQLS:
                conn.execute(index_sql)
            # [bong][2026-12-29] MD-044 : 예전 DB 에 secrets 칸이 없으면 붙임
            column_names = [row[1] for row in conn.execute("PRAGMA table_info(agent_guard_events)")]
            if "secrets" not in column_names:
                conn.execute("ALTER TABLE agent_guard_events ADD COLUMN secrets TEXT")
        self.delete_old_events()

    #------------------------------------------------------------------
    # DB 연결 (끝나면 저장하고 닫음, 오류면 되돌리고 닫음)
    #------------------------------------------------------------------
    @contextlib.contextmanager
    def _connect(self, timeout:float=10.0):
        conn = sqlite3.connect(self.db_path, timeout=timeout)
        conn.row_factory = sqlite3.Row
        try:
            with conn:          # 정상이면 commit, 예외면 rollback
                yield conn
        finally:
            conn.close()

    #------------------------------------------------------------------
    # 기록 한 줄을 남긴다. 실패해도 예외를 내지 않는다 (판정 응답이 먼저).
    # -in : event:dict = EVENT_COLUMNS 의 칸들 (원문을 넣지 말 것)
    # -option : created_at:datetime = 기록 시각 (default=지금, 시험용)
    # -out: ok:bool = 남겼는지
    #------------------------------------------------------------------
    def save_event(self, event:dict, created_at:Optional[datetime]=None) -> bool:
        if created_at is None:
            created_at = datetime.now(timezone.utc)

        # 1) 넣을 값 (순서 = event_id, created_at, EVENT_COLUMNS)
        values:list = [str(uuid4()), _to_db_time(created_at)]
        for column_name in EVENT_COLUMNS:
            value = event.get(column_name)
            if column_name in ("would_block", "cached"):
                value = int(bool(value))   # SQLite 에는 0 / 1 로
            values.append(value)

        # 2) 쓰기 (칸 이름은 위 상수 — 사용자 입력 아님, 값은 ? 바인딩)
        placeholders = ", ".join(["?"] * len(values))
        insert_sql = f"INSERT INTO agent_guard_events (event_id, created_at, {', '.join(EVENT_COLUMNS)}) VALUES ({placeholders})"
        try:
            with self._connect(timeout=WRITE_TIMEOUT_SEC) as conn:
                conn.execute(insert_sql, values)
        except Exception as e:
            print(f"[error]AgentGuardStore.save_event=>{type(e).__name__}: 가드 기록 실패")   # 종류만 남김
            return False

        # 3) 하루 한 번 오래된 기록 정리
        if time.time() - self.last_cleanup_time > CLEANUP_INTERVAL_SEC:
            self.delete_old_events()
        return True

    #------------------------------------------------------------------
    # 보관 기간이 지난 기록을 지운다.
    # -out: deleted_count:int = 지운 줄 수
    #------------------------------------------------------------------
    def delete_old_events(self) -> int:
        self.last_cleanup_time = time.time()
        if self.keep_days <= 0:
            return 0
        oldest_time = datetime.now(timezone.utc) - timedelta(days=self.keep_days)
        try:
            with self._connect(timeout=WRITE_TIMEOUT_SEC) as conn:
                cursor = conn.execute("DELETE FROM agent_guard_events WHERE created_at < ?", (_to_db_time(oldest_time),))
                return cursor.rowcount
        except Exception as e:
            print(f"[error]AgentGuardStore.delete_old_events=>{type(e).__name__}")
            return 0

    #------------------------------------------------------------------
    # 거르기 조건을 SQL 로 만든다.
    # -in : since · until:datetime, equals:dict = {'agent': 'deepagent', 'code': None} (None 이면 거르지 않음)
    # -out: (where_sql:str, values:list)
    #------------------------------------------------------------------
    def _build_where(self, since:Optional[datetime], until:Optional[datetime], equals:dict):
        conditions:list = []
        values:list = []
        if since is not None:
            conditions.append("created_at >= ?")
            values.append(_to_db_time(since))
        if until is not None:
            conditions.append("created_at < ?")
            values.append(_to_db_time(until))
        for column_name, value in equals.items():   # 칸 이름은 아래 메서드의 고정 이름
            if value is not None:
                conditions.append(f"{column_name} = ?")
                values.append(value)

        where_sql = ""
        if len(conditions) > 0:
            where_sql = " WHERE " + " AND ".join(conditions)
        return where_sql, values

    #------------------------------------------------------------------
    # 기록을 최근 순으로 조회한다.
    # -in : limit:int = 최대 건수
    # -option : since · until · agent · tool_name · code · would_block = 거르기 (default=거르지 않음)
    # -out: events:list = [{event_id, created_at, agent, ...}]
    #------------------------------------------------------------------
    def list_events(self, limit:int, since:Optional[datetime]=None, until:Optional[datetime]=None,
                    agent:Optional[str]=None, tool_name:Optional[str]=None, code:Optional[str]=None,
                    would_block:Optional[bool]=None) -> list:
        would_block_value = None
        if would_block is not None:
            would_block_value = int(would_block)
        equals = {"agent": agent, "tool_name": tool_name, "code": code, "would_block": would_block_value}
        where_sql, values = self._build_where(since=since, until=until, equals=equals)

        with self._connect() as conn:
            rows = conn.execute(f"SELECT * FROM agent_guard_events{where_sql} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                                values + [int(limit)]).fetchall()
        events:list = []
        for row in rows:
            event = dict(row)
            event["would_block"] = bool(event["would_block"])
            event["cached"] = bool(event["cached"])
            events.append(event)
        return events

    #------------------------------------------------------------------
    # 기록을 집계한다.
    # -option : since · until:datetime = 기간 (default=전체)
    # -out: stats:dict = {total, by_agent_tool:{에이전트:{도구:건수}}, by_code:{C,S,O}, would_block, busy, errors_by_code}
    #------------------------------------------------------------------
    def get_stats(self, since:Optional[datetime]=None, until:Optional[datetime]=None) -> dict:
        where_sql, values = self._build_where(since=since, until=until, equals={})
        stats:dict = {"total": 0, "by_agent_tool": {}, "by_code": {"C": 0, "S": 0, "O": 0}, "would_block": 0, "busy": 0,
                      "errors_by_code": {}}

        group_sql = ("SELECT agent, tool_name, code, status, error_code, would_block, COUNT(*) AS event_count "
                     f"FROM agent_guard_events{where_sql} GROUP BY agent, tool_name, code, status, error_code, would_block")
        with self._connect() as conn:
            rows = conn.execute(group_sql, values).fetchall()

        # 묶음마다 해당하는 칸에 더함
        for row in rows:
            event_count = row["event_count"]
            stats["total"] = stats["total"] + event_count

            tool_counts = stats["by_agent_tool"].setdefault(row["agent"], {})
            tool_counts[row["tool_name"]] = tool_counts.get(row["tool_name"], 0) + event_count

            if row["code"] in stats["by_code"]:
                stats["by_code"][row["code"]] = stats["by_code"][row["code"]] + event_count
            if row["would_block"]:
                stats["would_block"] = stats["would_block"] + event_count
            if row["status"] == STATUS_BUSY:
                stats["busy"] = stats["busy"] + event_count
            if row["error_code"]:
                error_counts = stats["errors_by_code"]
                error_counts[row["error_code"]] = error_counts.get(row["error_code"], 0) + event_count
        return stats
