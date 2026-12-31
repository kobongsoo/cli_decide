#----------------------------------------------------------------------
# PC 에이전트 기록 (MD-040) — 올린 작업의 주인 · PC별 목록 (결과 DB 파일에 표 3개)
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - PC 등록 · 출입증은 MD-048 의 addin_auth.py 를 함께 씀 (scope='pc_agent')
#----------------------------------------------------------------------
# PC 목록을 바꾸는 법 : 목록은 여러 번에 나눠 온다. 새 스캔 번호로 쌓아 두었다가 마지막 묶음이 오면 한 번에 바꿔치기한다
#   => 도중에 끊겨도 리포트에는 지난 목록이 온전히 보임
#----------------------------------------------------------------------

import sqlite3
from typing import Optional

from src.server.actions.facts import open_db

# 전역 변수들 선언
#----------------------------------------------------------------------
SCHEMAS:tuple = ("""
CREATE TABLE IF NOT EXISTS agent_jobs (
    job_id TEXT NOT NULL, device_id TEXT NOT NULL, sha256 TEXT NOT NULL, created_at TEXT NOT NULL, is_locked INTEGER NOT NULL,
    PRIMARY KEY (job_id, device_id))
""", "CREATE INDEX IF NOT EXISTS idx_agent_jobs_sha256 ON agent_jobs(sha256)", """
CREATE TABLE IF NOT EXISTS agent_scans (
    device_id TEXT PRIMARY KEY, scan_id TEXT NOT NULL, digest TEXT NOT NULL, scanned_at TEXT NOT NULL, received_at TEXT NOT NULL)
""", """
CREATE TABLE IF NOT EXISTS agent_inventory (
    device_id TEXT NOT NULL, scan_id TEXT NOT NULL, doc_key TEXT NOT NULL, ext TEXT NOT NULL, sha256 TEXT NOT NULL, grade TEXT, item_no TEXT,
    status TEXT NOT NULL, file_name TEXT, classified_at TEXT, PRIMARY KEY (device_id, scan_id, doc_key))
""")
LIVE_JOB_SQL:str = "status IN ('queued', 'running')"


class PcAgentStore:

    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        with open_db(db_path) as connection:
            for schema in SCHEMAS:
                connection.execute(schema)

    # 작업 ----------------------------------------------------------------

    # -option : is_locked = True 면 파일에 암호 표시가 있음
    def add_job(self, job_id:str, device_id:str, sha256:str, created_at:str, is_locked:bool = False):
        with open_db(self.db_path) as connection:
            connection.execute("INSERT OR IGNORE INTO agent_jobs VALUES (?, ?, ?, ?, ?)", [job_id, device_id, sha256, created_at, int(is_locked)])

    # 표시는 올린 PC 의 줄에만 있으므로 작업 전체에서 봄
    def is_locked_job(self, job_id:str) -> bool:
        with open_db(self.db_path) as connection:
            return bool(connection.execute("SELECT MAX(is_locked) FROM agent_jobs WHERE job_id = ?", [job_id]).fetchone()[0])

    # 이 PC 가 맡긴 작업인지. -out: sha256 | None = 남의 작업이거나 없음
    def job_sha256(self, job_id:str, device_id:str) -> Optional[str]:
        with open_db(self.db_path) as connection:
            row = connection.execute("SELECT sha256 FROM agent_jobs WHERE job_id = ? AND device_id = ?", [job_id, device_id]).fetchone()
        return None if row is None else row["sha256"]

    # 같은 본문을 이미 판정하고 있는 작업 (없으면 '')
    def live_job_of(self, sha256:str) -> str:
        with open_db(self.db_path) as connection:
            row = connection.execute(f"SELECT job_id FROM classify_jobs WHERE {LIVE_JOB_SQL} AND job_id IN (SELECT job_id FROM agent_jobs WHERE sha256 = ?) LIMIT 1",
                                     [sha256]).fetchone()
        return "" if row is None else row["job_id"]

    def count_live_jobs(self, device_id:str) -> int:
        with open_db(self.db_path) as connection:
            return connection.execute(f"SELECT COUNT(*) FROM classify_jobs WHERE {LIVE_JOB_SQL} AND job_id IN (SELECT job_id FROM agent_jobs WHERE device_id = ?)",
                                      [device_id]).fetchone()[0]

    # 아직 판정할 파일들의 경로 (이 파일들은 지우면 안 됨)
    def live_paths(self) -> set:
        with open_db(self.db_path) as connection:
            try:
                rows = connection.execute(f"SELECT path FROM classify_jobs WHERE {LIVE_JOB_SQL}").fetchall()
            except sqlite3.OperationalError:       # 비동기 분류를 한 번도 켜지 않아 표가 없음
                return set()
        return {row["path"] for row in rows}

    # PC별 목록 -------------------------------------------------------------

    def get_scan(self, device_id:str) -> Optional[dict]:
        with open_db(self.db_path) as connection:
            row = connection.execute("SELECT * FROM agent_scans WHERE device_id = ?", [device_id]).fetchone()
        return None if row is None else dict(row)

    # 목록이 지난번과 같을 때 : 시각만
    def touch_scan(self, device_id:str, scanned_at:str, received_at:str):
        with open_db(self.db_path) as connection:
            connection.execute("UPDATE agent_scans SET scanned_at = ?, received_at = ? WHERE device_id = ?", [scanned_at, received_at, device_id])

    #------------------------------------------------------------------
    # 목록 한 묶음을 쌓는다. is_last 면 지난 목록과 바꿔치기
    # -in : items:list = [{doc_key, ext, sha256, grade, item_no, status, file_name, classified_at}]
    #------------------------------------------------------------------
    def add_items(self, device_id:str, scan_id:str, items:list, is_last:bool, digest:str, scanned_at:str, received_at:str):
        rows = [[device_id, scan_id, item["doc_key"], item["ext"], item["sha256"], item["grade"], item["item_no"], item["status"], item["file_name"],
                 item["classified_at"]] for item in items]
        with open_db(self.db_path) as connection:
            connection.executemany("INSERT OR REPLACE INTO agent_inventory VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            if is_last:
                connection.execute("INSERT OR REPLACE INTO agent_scans VALUES (?, ?, ?, ?, ?)", [device_id, scan_id, digest, scanned_at, received_at])
                connection.execute("DELETE FROM agent_inventory WHERE device_id = ? AND scan_id != ?", [device_id, scan_id])

    # 리포트용 : PC별 등급 · 상태 건수 [{device_id, grade, status, count}]
    def counts(self) -> list:
        with open_db(self.db_path) as connection:
            rows = connection.execute("SELECT i.device_id, i.grade, i.status, COUNT(*) AS count FROM agent_inventory i JOIN agent_scans s "
                                      "ON s.device_id = i.device_id AND s.scan_id = i.scan_id GROUP BY i.device_id, i.grade, i.status").fetchall()
        return [dict(row) for row in rows]

    # 리포트용 : 그 등급들의 문서 (C 먼저)
    def list_items(self, device_id:str, grades:list, limit:int) -> list:
        marks = ", ".join("?" for _grade in grades)
        with open_db(self.db_path) as connection:
            rows = connection.execute("SELECT i.doc_key, i.ext, i.grade, i.item_no, i.status, i.file_name, i.classified_at FROM agent_inventory i JOIN agent_scans s "
                                      f"ON s.device_id = i.device_id AND s.scan_id = i.scan_id WHERE i.device_id = ? AND i.grade IN ({marks}) "
                                      "ORDER BY i.grade, i.classified_at DESC, i.doc_key LIMIT ?", [device_id, *grades, limit]).fetchall()
        return [dict(row) for row in rows]
