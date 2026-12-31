#----------------------------------------------------------------------
# Word 애드인 확정 기록 (MD-046) — 누가 언제 어떤 권고를 받고 무엇으로 확정했는지. 본문 · 문서 이름은 없음
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - 두는 곳 : 결과 DB 파일에 표 addin_confirmations 하나만 더함 (classify_results 는 건드리지 않음)
# - 출처 : cli_decide/specs/MD-046-office-grade-addin (plan 'data-model')
#----------------------------------------------------------------------
# 호출 예시
# store = AddinConfirmStore(db_path="data/moai_decide_results.db", keep_days=365)
# store.add({"confirm_id": "cfm-…", "recommended_grade": "S", "confirmed_grade": "O", "change": "down", …})
#----------------------------------------------------------------------

import contextlib
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

# 전역 변수들 선언
#----------------------------------------------------------------------
CHANGES:tuple = ("same", "up", "down")
CLEANUP_INTERVAL_SEC:int = 24 * 60 * 60     # 오래된 기록 정리 간격 (하루)
COLUMNS:tuple = ("confirm_id", "recommendation_id", "host", "recommended_grade", "recommended_probs", "confirmed_grade", "change",
                 "reason", "author", "doc_name_hash", "policy_version", "signed", "written", "created_at",
                 "auth_method", "verified_user", "device_id")
AUTH_COLUMNS:tuple = ("auth_method", "verified_user", "device_id")   # [bong][2026-12-30] MD-048 : 어떻게 들어왔는지 (키 입력만 쓰는 서버는 비어 있음)
SCHEMA:str = """
CREATE TABLE IF NOT EXISTS addin_confirmations (
    confirm_id TEXT PRIMARY KEY, recommendation_id TEXT NOT NULL, host TEXT NOT NULL,
    recommended_grade TEXT NOT NULL, recommended_probs TEXT NOT NULL, confirmed_grade TEXT NOT NULL, change TEXT NOT NULL,
    reason TEXT, author TEXT, doc_name_hash TEXT, policy_version TEXT,
    signed INTEGER NOT NULL, written INTEGER, created_at TEXT NOT NULL)
"""
INDEX:str = "CREATE INDEX IF NOT EXISTS idx_addin_confirmations_created ON addin_confirmations(created_at)"


# DB 에 넣는 시각 글 (UTC, 자릿수 고정 → 글자끼리 견줘도 시간 순서)
def to_db_time(moment:datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


#######################################################################################################
# AddinConfirmStore 클래스
#######################################################################################################
class AddinConfirmStore:

    def __init__(self, db_path:str, keep_days:int):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        self.keep_days = keep_days                 # 0 이면 지우지 않음
        with self.connect() as connection:
            connection.execute(SCHEMA)
            connection.execute(INDEX)
            # [bong][2026-12-30] MD-048 : 전에 만든 DB 에는 칸을 더함
            existing = [row["name"] for row in connection.execute("PRAGMA table_info(addin_confirmations)")]
            for name in AUTH_COLUMNS:
                if name not in existing:
                    connection.execute(f"ALTER TABLE addin_confirmations ADD COLUMN {name} TEXT")
        self.purge()

    @contextlib.contextmanager
    def connect(self):
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:                       # 정상이면 저장, 예외면 되돌림
                yield connection
        finally:
            connection.close()

    # 보관 기간이 지난 기록 지우기
    def purge(self):
        self.last_purge_time = time.time()
        if self.keep_days <= 0:
            return
        limit_time = to_db_time(datetime.now(timezone.utc) - timedelta(days=self.keep_days))
        with self.connect() as connection:
            connection.execute("DELETE FROM addin_confirmations WHERE created_at < ?", [limit_time])

    #------------------------------------------------------------------
    # 확정 한 줄 (실패하면 예외 → 확정 자체가 실패. 기록 없는 라벨이 생기지 않게)
    # -in : row:dict = COLUMNS 의 칸 (written · created_at 은 여기서 채움)
    #------------------------------------------------------------------
    def add(self, row:dict):
        values = {**dict.fromkeys(AUTH_COLUMNS), **row, "written": None, "created_at": to_db_time(datetime.now(timezone.utc)),
                  "recommended_probs": json.dumps(row["recommended_probs"]), "signed": int(row["signed"])}
        with self.connect() as connection:
            connection.execute(f"INSERT INTO addin_confirmations ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
                               [values[name] for name in COLUMNS])
        if time.time() - self.last_purge_time > CLEANUP_INTERVAL_SEC:
            self.purge()

    # 문서 속성에 썼는지  -out: 그 확정이 있는지
    # -option: owner = {칸: 값} 이면 그 PC · 계정이 한 확정만 (MD-048)
    def set_written(self, confirm_id:str, is_written:bool, owner:Optional[dict] = None) -> bool:
        parts:list = ["confirm_id = ?"]
        values:list = [int(is_written), confirm_id]
        for name in AUTH_COLUMNS:
            if owner is not None:
                parts.append(f"{name} IS ?")
                values.append(owner[name])
        with self.connect() as connection:
            changed = connection.execute(f"UPDATE addin_confirmations SET written = ? WHERE {' AND '.join(parts)}", values)
            return changed.rowcount == 1

    # 기간 · 거르기 조건 → (WHERE 글, 값들). 칸 이름은 여기 적힌 것만
    def _where(self, since:Optional[datetime], until:Optional[datetime], change:Optional[str] = None, author:Optional[str] = None):
        parts:list = ["1 = 1"]
        values:list = []
        if since is not None:
            parts.append("created_at >= ?")
            values.append(to_db_time(since))
        if until is not None:
            parts.append("created_at < ?")
            values.append(to_db_time(until))
        if change:
            parts.append("change = ?")
            values.append(change)
        if author:
            parts.append("author = ?")
            values.append(author)
        return " AND ".join(parts), values

    # 최근 순 목록
    def list_rows(self, limit:int, since:Optional[datetime], until:Optional[datetime], change:Optional[str], author:Optional[str]) -> list:
        where, values = self._where(since, until, change, author)
        with self.connect() as connection:
            rows = connection.execute(f"SELECT * FROM addin_confirmations WHERE {where} ORDER BY created_at DESC, rowid DESC LIMIT ?", values + [limit]).fetchall()
        items:list = []
        for row in rows:
            item = dict(row)
            item["recommended_probs"] = json.loads(item["recommended_probs"])
            item["signed"] = bool(item["signed"])
            item["written"] = None if item["written"] is None else bool(item["written"])
            if item["auth_method"] is None:            # [bong][2026-12-30] MD-048 : 키 입력만 쓰면 응답 모양이 전과 같음
                for name in AUTH_COLUMNS:
                    del item[name]
            items.append(item)
        return items

    #------------------------------------------------------------------
    # 집계  -out: {total, by_change, matrix{'S>O': 2}, signed, written_failed}
    #------------------------------------------------------------------
    def stats(self, since:Optional[datetime], until:Optional[datetime]) -> dict:
        where, values = self._where(since, until)
        with self.connect() as connection:
            rows = connection.execute(f"SELECT recommended_grade, confirmed_grade, change, COUNT(*) AS count, SUM(signed) AS signed, SUM(written = 0) AS failed "
                                      f"FROM addin_confirmations WHERE {where} GROUP BY 1, 2, 3 ORDER BY 1, 2", values).fetchall()
        result = {"total": 0, "by_change": {name: 0 for name in CHANGES}, "matrix": {}, "signed": 0, "written_failed": 0}
        for row in rows:
            result["total"] += row["count"]
            result["by_change"][row["change"]] += row["count"]
            result["matrix"][f"{row['recommended_grade']}>{row['confirmed_grade']}"] = row["count"]
            result["signed"] += row["signed"]
            result["written_failed"] += row["failed"] or 0
        return result
