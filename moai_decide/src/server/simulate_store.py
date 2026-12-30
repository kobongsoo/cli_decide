#----------------------------------------------------------------------
# 등급 이동 시뮬레이션 저장소 (MD-045) — 결과 DB 와 다른 SQLite 파일 하나
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - 두는 곳 : RECLASSIFY_SIMULATE.DB_PATH (기본 data/simulations.db)
# - 결과 DB 를 건드리지 않으려고 파일을 나눴다. 문서 글 · 키워드 · 발췌를 넣는 칸은 없다
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시
# store = SimulationStore(db_path="data/simulations.db")
# if store.create(simulation, items): ...      # 돌고 있는 것이 있으면 False
# store.update_item("sim_…", "원래 request_id", status="judged", to_grade="O", …)
#--------------------------------------------------------------------------------

import contextlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

# 전역 변수들 선언
#----------------------------------------------------------------------
ACTIVE_STATUSES:tuple = ("queued", "running")
SIMULATION_JSON:tuple = ("candidate", "criteria", "strata", "excluded", "notes")            # *_json 열로 넣는 칸
ITEM_JSON:tuple = ("from_probs", "from_evidence", "to_probs", "to_evidence")
SIMULATION_COLUMNS:tuple = ("simulation_id", "status", "candidate_json", "current_policy_version", "criteria_json", "seed", "baseline",
                            "population", "sample", "stored_version_differs", "strata_json", "excluded_json", "notes_json",
                            "created_by", "created_at", "finished_at")
ITEM_COLUMNS:tuple = ("simulation_id", "source_request_id", "doc_key", "key_weak", "stratum", "status", "unjudgeable_reason",
                      "from_grade", "from_code", "from_probs_json", "from_evidence_json",
                      "to_grade", "to_code", "to_probs_json", "to_evidence_json", "manual_kept")
SCHEMA:str = """
CREATE TABLE IF NOT EXISTS simulations (
    simulation_id TEXT PRIMARY KEY, status TEXT NOT NULL, candidate_json TEXT NOT NULL, current_policy_version TEXT,
    criteria_json TEXT NOT NULL, seed INTEGER NOT NULL, baseline TEXT NOT NULL, population INTEGER NOT NULL, sample INTEGER NOT NULL,
    stored_version_differs INTEGER NOT NULL, strata_json TEXT NOT NULL, excluded_json TEXT NOT NULL, notes_json TEXT NOT NULL,
    created_by TEXT NOT NULL, created_at TEXT NOT NULL, finished_at TEXT);
CREATE TABLE IF NOT EXISTS simulation_items (
    simulation_id TEXT NOT NULL, source_request_id TEXT NOT NULL, doc_key TEXT, key_weak INTEGER NOT NULL, stratum TEXT NOT NULL,
    status TEXT NOT NULL, unjudgeable_reason TEXT, from_grade TEXT NOT NULL, from_code TEXT, from_probs_json TEXT, from_evidence_json TEXT,
    to_grade TEXT, to_code TEXT, to_probs_json TEXT, to_evidence_json TEXT, manual_kept INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (simulation_id, source_request_id));
"""


# 지금 시각 (UTC ISO, 글자끼리 견줘도 시간 순서와 같음)
def utc_now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# {'candidate': {...}} → {'candidate_json': '…'}
def _encode(values:dict, json_names:tuple) -> dict:
    encoded:dict = {}
    for name, value in values.items():
        if name in json_names:
            encoded[name + "_json"] = json.dumps(value, ensure_ascii=False)
        else:
            encoded[name] = value
    return encoded


def _decode(row, json_names:tuple) -> dict:
    values = dict(row)
    for name in json_names:
        text = values.pop(name + "_json")
        values[name] = json.loads(text) if text else None
    return values


#######################################################################################################
# SimulationStore 클래스
#######################################################################################################
class SimulationStore:

    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        with self.connect() as connection:
            connection.executescript(SCHEMA)
        os.chmod(db_path, 0o600)   # 문서 이름 · 경로가 들어 있어 이 계정만 읽게

    # 연결 하나 = 거래 하나 (쓰기 잠금을 먼저 잡아, 확인과 저장 사이에 다른 요청이 끼어들지 못하게)
    @contextlib.contextmanager
    def connect(self):
        connection = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            if connection.in_transaction:   # executescript 는 스스로 저장함
                connection.execute("COMMIT")
        finally:
            connection.close()

    def _insert(self, connection, table:str, columns:tuple, values:dict):
        names = [name for name in columns if name in values]   # 열 이름은 위 목록에서만 (값은 ? 로 넣음)
        assert len(names) == len(values), f'unknown column: {values.keys()}'
        connection.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})", [values[name] for name in names])

    #------------------------------------------------------------------
    # 시뮬레이션과 항목을 한 번에 넣음
    # -out: bool = False 면 이미 돌고 있는 시뮬레이션이 있음 (한 번에 하나)
    #------------------------------------------------------------------
    def create(self, simulation:dict, items:list) -> bool:
        with self.connect() as connection:
            if self._active_id(connection):
                return False
            self._insert(connection, "simulations", SIMULATION_COLUMNS, _encode(simulation, SIMULATION_JSON))
            for item in items:
                values = {"simulation_id": simulation["simulation_id"], **item}
                self._insert(connection, "simulation_items", ITEM_COLUMNS, _encode(values, ITEM_JSON))
        return True

    def _active_id(self, connection) -> str:
        row = connection.execute("SELECT simulation_id FROM simulations WHERE status IN (?, ?) LIMIT 1", ACTIVE_STATUSES).fetchone()
        return row["simulation_id"] if row else ""

    def active_id(self) -> str:
        with self.connect() as connection:
            return self._active_id(connection)

    def get(self, simulation_id:str) -> Optional[dict]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM simulations WHERE simulation_id = ?", [simulation_id]).fetchone()
        return _decode(row, SIMULATION_JSON) if row else None

    def list_recent(self, limit:int) -> list:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM simulations ORDER BY created_at DESC, rowid DESC LIMIT ?", [limit]).fetchall()
        return [_decode(row, SIMULATION_JSON) for row in rows]

    def list_items(self, simulation_id:str) -> list:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM simulation_items WHERE simulation_id = ? ORDER BY rowid", [simulation_id]).fetchall()
        return [_decode(row, ITEM_JSON) for row in rows]

    #------------------------------------------------------------------
    # 항목 고치기. 돌고 있는 시뮬레이션일 때만 (취소한 뒤 끝난 판정이 집계를 바꾸지 않게)
    # => 남은 항목이 없으면 같은 거래에서 시뮬레이션을 done 으로
    #------------------------------------------------------------------
    def update_item(self, simulation_id:str, source_request_id:str, **values):
        encoded = _encode(values, ITEM_JSON)
        names = [name for name in ITEM_COLUMNS if name in encoded]
        assert len(names) == len(encoded), f'unknown item column: {encoded.keys()}'
        assignments = ", ".join(f"{name} = ?" for name in names)
        with self.connect() as connection:
            if self._active_id(connection) != simulation_id:
                return
            connection.execute(f"UPDATE simulation_items SET {assignments} WHERE simulation_id = ? AND source_request_id = ?",
                               [encoded[name] for name in names] + [simulation_id, source_request_id])
            self._finish_if_complete(connection, simulation_id)

    def _finish_if_complete(self, connection, simulation_id:str):
        pending = connection.execute("SELECT COUNT(*) FROM simulation_items WHERE simulation_id = ? AND status = 'pending'", [simulation_id]).fetchone()[0]
        if pending == 0:
            self._close(connection, simulation_id, "done")

    def finish_if_complete(self, simulation_id:str):
        with self.connect() as connection:
            self._finish_if_complete(connection, simulation_id)

    def _close(self, connection, simulation_id:str, status:str) -> bool:
        changed = connection.execute("UPDATE simulations SET status = ?, finished_at = ? WHERE simulation_id = ? AND status IN (?, ?)",
                                     [status, utc_now_text(), simulation_id, *ACTIVE_STATUSES])
        return changed.rowcount == 1

    # 끝냄 (cancelled · stale)  -out: 바꿨는지 (이미 끝났으면 False)
    def close(self, simulation_id:str, status:str) -> bool:
        with self.connect() as connection:
            return self._close(connection, simulation_id, status)

    def mark_running(self, simulation_id:str):
        with self.connect() as connection:
            connection.execute("UPDATE simulations SET status = 'running' WHERE simulation_id = ? AND status = 'queued'", [simulation_id])

    # 보관 기간이 지난 것 지우기 (돌고 있는 것은 두고, 0 이면 지우지 않음)
    def purge(self, keep_days:int) -> int:
        if keep_days <= 0:
            return 0
        limit_text = (datetime.now(timezone.utc) - timedelta(days=keep_days)).isoformat(timespec="seconds")
        with self.connect() as connection:
            old_sql = "SELECT simulation_id FROM simulations WHERE finished_at IS NOT NULL AND finished_at < ?"
            connection.execute(f"DELETE FROM simulation_items WHERE simulation_id IN ({old_sql})", [limit_text])
            return connection.execute("DELETE FROM simulations WHERE finished_at IS NOT NULL AND finished_at < ?", [limit_text]).rowcount
