#----------------------------------------------------------------------
# 기준 관리 화면의 저장소 (MD-047) — 초안 · 줄 · 판 · 지침 결정 · 이력을 SQLite 한 파일에 둔다
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - 두는 곳 : <CRITERIA_ADMIN.DIR>/admin.db (문서에서 뽑은 글이 들어가므로 저장소에 넣지 않음)
# - 규칙은 여기에 없다 (누가 무엇을 할 수 있는지는 criteria_admin.py). 여기서는 읽고 쓰기만 한다
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시
# store = CriteriaAdminStore(db_path="data/criteria_admin/admin.db")
# store.add_draft({"id": "…", "kind": "agency", …})
# store.update_draft("…", state="editing")
#--------------------------------------------------------------------------------

import contextlib
import json
import os
import sqlite3
from datetime import datetime

# 전역 변수들 선언
#----------------------------------------------------------------------
DRAFT_COLUMNS:tuple = ("id", "kind", "agency_key", "name", "edition", "file_name", "source_sha256", "state", "created_by", "submitted_by", "revision",
                       "content_sha256", "message", "draft_yaml", "info_json", "created_at", "updated_at")
SCHEMA:str = """
CREATE TABLE IF NOT EXISTS drafts (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL DEFAULT '', agency_key TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
    edition TEXT NOT NULL DEFAULT '', file_name TEXT NOT NULL, source_sha256 TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
    created_by TEXT NOT NULL, submitted_by TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1,
    content_sha256 TEXT NOT NULL DEFAULT '', message TEXT NOT NULL DEFAULT '', draft_yaml TEXT NOT NULL DEFAULT '',
    info_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS draft_rows (
    draft_id TEXT NOT NULL, row_no INTEGER NOT NULL, values_json TEXT NOT NULL, origins_json TEXT NOT NULL DEFAULT '{}',
    confirmed_by TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (draft_id, row_no));
CREATE TABLE IF NOT EXISTS draft_editors (draft_id TEXT NOT NULL, manager TEXT NOT NULL, PRIMARY KEY (draft_id, manager));
CREATE TABLE IF NOT EXISTS versions (
    kind TEXT NOT NULL, key TEXT NOT NULL, version INTEGER NOT NULL, sha256 TEXT NOT NULL, draft_id TEXT NOT NULL, name TEXT NOT NULL,
    edition TEXT NOT NULL, summary TEXT NOT NULL, created_by TEXT NOT NULL, approved_by TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (kind, key, version));
CREATE TABLE IF NOT EXISTS guideline_decisions (
    draft_id TEXT NOT NULL, row_no INTEGER NOT NULL, decision TEXT NOT NULL, memo TEXT NOT NULL, manager TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY (draft_id, row_no));
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, manager TEXT NOT NULL, action TEXT NOT NULL, kind TEXT NOT NULL,
    target TEXT NOT NULL, reason TEXT NOT NULL, detail_json TEXT NOT NULL);
"""


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class RevisionConflict(Exception):
    """그사이 다른 사람이 고침"""


#######################################################################################################
# CriteriaAdminStore 클래스
#######################################################################################################
class CriteriaAdminStore:

    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), mode=0o700, exist_ok=True)
        with self.connect() as connection:
            connection.executescript(SCHEMA)
        os.chmod(db_path, 0o600)                       # 문서 글이 들어 있어 이 계정만 읽게

    #------------------------------------------------------------------
    # 연결 하나 = 거래 하나. with 를 나갈 때 저장하고, 오류면 되돌림
    #------------------------------------------------------------------
    @contextlib.contextmanager
    def connect(self):
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    # 초안 ------------------------------------------------------------
    def add_draft(self, draft:dict):
        now = now_text()
        values = {**draft, "created_at": now, "updated_at": now}
        columns = [column for column in DRAFT_COLUMNS if column in values]      # 열 이름은 위 목록에서만 (값은 ? 로 넣음)
        with self.connect() as connection:
            connection.execute(f"INSERT INTO drafts ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                               [values[column] for column in columns])

    def update_draft(self, draft_id:str, **values):
        with self.connect() as connection:
            self._update_draft(connection, draft_id, values)

    def _update_draft(self, connection, draft_id:str, values:dict):
        columns = [column for column in DRAFT_COLUMNS if column in values]
        assert len(columns) == len(values), f'unknown draft column: {values.keys()}'
        assignments = ", ".join(f"{column} = ?" for column in columns + ["updated_at"])
        connection.execute(f"UPDATE drafts SET {assignments}, revision = revision + 1 WHERE id = ?",
                           [values[column] for column in columns] + [now_text(), draft_id])

    # 상태가 old_states 가운데 하나일 때만 바꿈 (두 요청이 겹쳐도 한 번만 바뀌게)  -out: 바꿨는지
    def move_state(self, draft_id:str, old_states:tuple, new_state:str, **values) -> bool:
        with self.connect() as connection:
            marks = ", ".join("?" * len(old_states))
            changed = connection.execute(f"UPDATE drafts SET state = ? WHERE id = ? AND state IN ({marks})", [new_state, draft_id, *old_states])
            if changed.rowcount == 0:
                return False
            self._update_draft(connection, draft_id, values)
            return True

    def get_draft(self, draft_id:str):
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM drafts WHERE id = ?", [draft_id]).fetchone()
        if row is None:
            return None
        draft = dict(row)
        draft["info"] = json.loads(draft.pop("info_json"))
        return draft

    def list_drafts(self, states:tuple=(), kind:str="") -> list:
        sql, arguments = "SELECT id FROM drafts WHERE 1 = 1", []
        if states:
            sql += f" AND state IN ({', '.join('?' * len(states))})"
            arguments += list(states)
        if kind:
            sql += " AND kind = ?"
            arguments.append(kind)
        with self.connect() as connection:
            ids = [row["id"] for row in connection.execute(sql + " ORDER BY updated_at DESC, rowid DESC", arguments)]
        return [self.get_draft(draft_id) for draft_id in ids]

    # 줄 --------------------------------------------------------------
    # 초안 줄을 통째로 새로 넣음 (초안을 막 만들었을 때)
    def set_rows(self, draft_id:str, rows:list):
        with self.connect() as connection:
            connection.execute("DELETE FROM draft_rows WHERE draft_id = ?", [draft_id])
            for row_no, row in enumerate(rows, start=1):
                self._insert_row(connection, draft_id, row_no, row)

    def _insert_row(self, connection, draft_id:str, row_no:int, row:dict):
        connection.execute("INSERT INTO draft_rows (draft_id, row_no, values_json, origins_json, confirmed_by) VALUES (?, ?, ?, ?, ?)",
                           [draft_id, row_no, json.dumps(row["values"], ensure_ascii=False), json.dumps(row.get("origins") or {}, ensure_ascii=False),
                            row.get("confirmed_by") or ""])

    # -out: rows:list = [{no, values, origins, confirmed_by, revision}, …]
    def get_rows(self, draft_id:str) -> list:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM draft_rows WHERE draft_id = ? ORDER BY row_no", [draft_id]).fetchall()
        return [{"no": row["row_no"], "values": json.loads(row["values_json"]), "origins": json.loads(row["origins_json"]),
                 "confirmed_by": row["confirmed_by"], "revision": row["revision"]} for row in rows]

    #------------------------------------------------------------------
    # 고친 줄들을 한 번에 저장한다. 하나라도 그사이 바뀌었으면 아무것도 저장하지 않음
    #   => 초안은 '확인 중' 으로 돌아간다 (승인을 기다리던 것이면 승인 요청이 풀림)
    # -in : changed:list = [{no, values, origins, confirmed_by, revision(읽었을 때의 번호)}, …], added:list = 새 줄 (번호는 뒤에 이어 붙임)
    # -out: numbers:list = 새 줄 번호들. 겹치면 RevisionConflict
    #------------------------------------------------------------------
    def save_rows(self, draft_id:str, manager:str, changed:list, added:list=()) -> list:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            moved = connection.execute("UPDATE drafts SET state = 'editing', submitted_by = '', content_sha256 = '', message = '', revision = revision + 1, "
                                       "updated_at = ? WHERE id = ? AND state IN ('editing', 'submitted')", [now_text(), draft_id])
            if moved.rowcount == 0:
                raise RevisionConflict("이 초안은 지금 고칠 수 없습니다. 화면을 새로 열어 주세요.")
            for row in changed:
                result = connection.execute("UPDATE draft_rows SET values_json = ?, origins_json = ?, confirmed_by = ?, revision = revision + 1 "
                                            "WHERE draft_id = ? AND row_no = ? AND revision = ?",
                                            [json.dumps(row["values"], ensure_ascii=False), json.dumps(row["origins"], ensure_ascii=False),
                                             row["confirmed_by"], draft_id, row["no"], row["revision"]])
                if result.rowcount == 0:
                    raise RevisionConflict("그사이 다른 사람이 이 줄을 고쳤습니다. 바뀐 내용을 확인한 뒤 다시 고쳐 주세요.")
            next_no = connection.execute("SELECT COALESCE(MAX(row_no), 0) + 1 FROM draft_rows WHERE draft_id = ?", [draft_id]).fetchone()[0]
            numbers = list(range(next_no, next_no + len(added)))
            for row_no, row in zip(numbers, added):
                self._insert_row(connection, draft_id, row_no, row)
            connection.execute("INSERT OR IGNORE INTO draft_editors (draft_id, manager) VALUES (?, ?)", [draft_id, manager])
        return numbers

    def add_editor(self, draft_id:str, manager:str):
        with self.connect() as connection:
            connection.execute("INSERT OR IGNORE INTO draft_editors (draft_id, manager) VALUES (?, ?)", [draft_id, manager])

    def editors(self, draft_id:str) -> list:
        with self.connect() as connection:
            return [row["manager"] for row in connection.execute("SELECT manager FROM draft_editors WHERE draft_id = ? ORDER BY manager", [draft_id])]

    # 판 --------------------------------------------------------------
    def add_version(self, version:dict):
        columns = ("kind", "key", "version", "sha256", "draft_id", "name", "edition", "summary", "created_by", "approved_by")
        with self.connect() as connection:
            connection.execute(f"INSERT INTO versions ({', '.join(columns)}, created_at) VALUES ({', '.join('?' * len(columns))}, ?)",
                               [version[column] for column in columns] + [now_text()])

    def remove_version(self, kind:str, key:str, version:int):     # 적용에 실패한 판만 (criteria_admin.approve)
        with self.connect() as connection:
            connection.execute("DELETE FROM versions WHERE kind = ? AND key = ? AND version = ?", [kind, key, version])

    def get_version(self, kind:str, key:str, version:int):
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM versions WHERE kind = ? AND key = ? AND version = ?", [kind, key, version]).fetchone()
        return dict(row) if row else None

    def list_versions(self, kind:str) -> list:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM versions WHERE kind = ? ORDER BY created_at DESC, version DESC", [kind])]

    # 지침 결정 --------------------------------------------------------
    def set_decision(self, draft_id:str, row_no:int, decision:str, memo:str, manager:str) -> str:
        at = now_text()
        with self.connect() as connection:
            connection.execute("INSERT OR REPLACE INTO guideline_decisions (draft_id, row_no, decision, memo, manager, at) VALUES (?, ?, ?, ?, ?, ?)",
                               [draft_id, row_no, decision, memo, manager, at])
        return at

    def decisions(self, draft_id:str) -> dict:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM guideline_decisions WHERE draft_id = ?", [draft_id]).fetchall()
        return {row["row_no"]: {"decision": row["decision"], "memo": row["memo"], "manager": row["manager"], "at": row["at"]} for row in rows}

    # 이력 (더하기만 함) -------------------------------------------------
    def add_audit(self, manager:str, action:str, kind:str="", target:str="", reason:str="", detail:dict=None):
        with self.connect() as connection:
            connection.execute("INSERT INTO audit (at, manager, action, kind, target, reason, detail_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               [now_text(), manager, action, kind, target, reason, json.dumps(detail or {}, ensure_ascii=False)])

    def list_audit(self, kind:str="", limit:int=100) -> list:
        sql, arguments = "SELECT * FROM audit", []
        if kind:
            sql += " WHERE kind = ?"
            arguments.append(kind)
        with self.connect() as connection:
            rows = connection.execute(sql + " ORDER BY id DESC LIMIT ?", arguments + [limit]).fetchall()
        result:list = []
        for row in rows:
            entry = dict(row)
            entry["detail"] = json.loads(entry.pop("detail_json"))
            result.append(entry)
        return result
