#----------------------------------------------------------------------
# 등급별 보호 조치 기록 (MD-050) — 조치 기록 · 사전 시험 · 다시 적용 계획 (결과 DB 파일에 표 5개)
# - 설치 : 없음 (표준 라이브러리 sqlite3)
#----------------------------------------------------------------------
# 같은 조치를 두 번 보내지 않는 법 :
#   => 문서 · 대상 · 조치마다 '지금 걸려 있는 것'(sent, ended_at 없음)이 같은 내용이면 다시 보내지 않는다
#   => 조치 키 = 문서 + 대상 + 조치 + params + 규칙표 지문 + 차수. 차수는 풀렸거나 바뀐 횟수로,
#      풀었다가 다시 걸 때 받는 쪽이 '이미 처리한 키' 로 여겨 무시하지 않게 한다
#----------------------------------------------------------------------

import hashlib
import json
import threading
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from src.server.actions.facts import open_db
from src.server.actions.rules import TYPE_LOCAL_ENCRYPT, canonical

# 전역 변수들 선언
#----------------------------------------------------------------------
STATUS_PENDING, STATUS_SENT, STATUS_FAILED, STATUS_SKIPPED = "pending", "sent", "failed", "skipped"
LOG_STATUSES:tuple = (STATUS_PENDING, STATUS_SENT, STATUS_FAILED, STATUS_SKIPPED)
SCHEMAS:tuple = ("""
CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, action_key TEXT NOT NULL UNIQUE, doc_key TEXT NOT NULL, doc_id TEXT, request_id TEXT NOT NULL,
    rule_id TEXT NOT NULL, target TEXT NOT NULL, action TEXT NOT NULL, params_json TEXT NOT NULL, content_sha256 TEXT NOT NULL DEFAULT '',
    grade TEXT, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '', actions_version TEXT NOT NULL,
    created_at TEXT NOT NULL, sent_at TEXT, ended_at TEXT, ended_reason TEXT)
""", "CREATE INDEX IF NOT EXISTS idx_action_log_doc ON action_log(doc_key, target, action)", """
CREATE TABLE IF NOT EXISTS action_dry_runs (
    dry_run_id TEXT PRIMARY KEY, actions_version TEXT NOT NULL, scope_json TEXT NOT NULL, counts_json TEXT NOT NULL, created_at TEXT NOT NULL)
""", """
CREATE TABLE IF NOT EXISTS action_plans (
    plan_id TEXT PRIMARY KEY, dry_run_id TEXT NOT NULL, actions_version TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
    started_at TEXT, finished_at TEXT)
""", """
CREATE TABLE IF NOT EXISTS action_plan_items (
    plan_id TEXT NOT NULL, seq INTEGER NOT NULL, doc_key TEXT NOT NULL, doc_id TEXT, request_id TEXT NOT NULL, kind TEXT NOT NULL,
    target TEXT NOT NULL, action TEXT NOT NULL, params_json TEXT NOT NULL, grade TEXT, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (plan_id, seq))
""", """
CREATE TABLE IF NOT EXISTS action_activations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, actions_version TEXT NOT NULL, dry_run_id TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL)
""")
PLAN_READY, PLAN_RUNNING, PLAN_DONE, PLAN_INTERRUPTED = "ready", "running", "done", "interrupted"


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# 조치 내용이 같은지 견주는 글. 데모 사본은 본문이 바뀌면 새로 만들어야 하므로 본문 해시까지
def content_of(action:dict, facts:dict) -> str:
    return facts["content_sha256"] if action["type"] == TYPE_LOCAL_ENCRYPT else ""


#######################################################################################################
# ActionStore 클래스
#######################################################################################################
class ActionStore:

    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path = db_path
        self.lock = threading.Lock()           # 확인하고 쓰는 일을 한 번에 하나씩
        with open_db(db_path) as connection:
            for schema in SCHEMAS:
                connection.execute(schema)

    # 지난번에 보내다 꺼진 것을 실패로 (다시 적용 계획에 나오게)
    def recover(self):
        with open_db(self.db_path) as connection:
            connection.execute("UPDATE action_log SET status = ?, last_error = '보내는 중에 서버가 꺼졌습니다' WHERE status = ?", [STATUS_FAILED, STATUS_PENDING])
            connection.execute("UPDATE action_plans SET status = ?, finished_at = ? WHERE status = ?", [PLAN_INTERRUPTED, now_text(), PLAN_RUNNING])

    #------------------------------------------------------------------
    # 이 조치를 보낼 차례인지 정하고 '보내는 중' 으로 적는다.
    # -out: action_key:str|None = None 이면 이미 걸려 있음 (보내지 않음)
    #------------------------------------------------------------------
    def reserve(self, facts:dict, action:dict, actions_version:str) -> Optional[str]:
        params_json = canonical(action["params"])
        content_sha256 = content_of(action, facts)
        triple = [facts["doc_key"], action["target"], action["action"]]
        with self.lock, open_db(self.db_path) as connection:
            # 1) 같은 내용이 이미 걸려 있거나 보내는 중이면 그만
            same = connection.execute("SELECT 1 FROM action_log WHERE doc_key = ? AND target = ? AND action = ? AND params_json = ? AND content_sha256 = ? "
                                      "AND status IN (?, ?) AND ended_at IS NULL", triple + [params_json, content_sha256, STATUS_SENT, STATUS_PENDING]).fetchone()
            if same is not None:
                return None
            # 2) 조치 키
            generation = connection.execute("SELECT COUNT(*) FROM action_log WHERE doc_key = ? AND target = ? AND action = ? AND ended_at IS NOT NULL", triple).fetchone()[0]
            key_text = "\x1f".join(triple + [params_json, content_sha256, actions_version, str(generation)])
            action_key = "act-" + hashlib.sha256(key_text.encode("utf-8")).hexdigest()
            # 3) 전에 실패 · 건너뜀으로 끝난 같은 키면 다시 시도
            connection.execute(
                "INSERT INTO action_log (action_key, doc_key, doc_id, request_id, rule_id, target, action, params_json, content_sha256, grade, status, "
                "actions_version, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(action_key) DO UPDATE SET status = excluded.status, request_id = excluded.request_id, grade = excluded.grade, rule_id = excluded.rule_id",
                [action_key, triple[0], facts["doc_id"], facts["request_id"], action["rule_id"], triple[1], triple[2], params_json, content_sha256,
                 facts["grade"], STATUS_PENDING, actions_version, now_text()])
        return action_key

    #------------------------------------------------------------------
    # 보낸 결과를 적는다. 성공이면 같은 문서 · 대상 · 조치의 옛 것은 '바뀜' 으로 끝냄
    #------------------------------------------------------------------
    def finish(self, action_key:str, status:str, attempts:int, error:str):
        now = now_text()
        with self.lock, open_db(self.db_path) as connection:
            connection.execute("UPDATE action_log SET status = ?, attempts = attempts + ?, last_error = ?, sent_at = ? WHERE action_key = ?",
                               [status, attempts, error[:300], now if status == STATUS_SENT else None, action_key])
            if status == STATUS_SENT:
                row = connection.execute("SELECT doc_key, target, action FROM action_log WHERE action_key = ?", [action_key]).fetchone()
                connection.execute("UPDATE action_log SET ended_at = ?, ended_reason = 'replaced' WHERE doc_key = ? AND target = ? AND action = ? "
                                   "AND status = ? AND ended_at IS NULL AND action_key <> ?", [now, *row, STATUS_SENT, action_key])

    # 지금 걸려 있는 조치 {(문서, 대상, 조치): 기록}
    def applied(self) -> dict:
        with open_db(self.db_path) as connection:
            rows = connection.execute("SELECT * FROM action_log WHERE status = ? AND ended_at IS NULL", [STATUS_SENT]).fetchall()
        return {(row["doc_key"], row["target"], row["action"]): dict(row) for row in rows}

    # 사람이 보호를 푼 뒤 알려 줌. -out: 끝낸 조치 수
    def release(self, doc_key:str, actor:str) -> int:
        with self.lock, open_db(self.db_path) as connection:
            changed = connection.execute("UPDATE action_log SET ended_at = ?, ended_reason = ? WHERE doc_key = ? AND status = ? AND ended_at IS NULL",
                                         [now_text(), f"released by {actor}", doc_key, STATUS_SENT])
            return changed.rowcount

    def list_log(self, doc_id:str, status:str, limit:int) -> list:
        with open_db(self.db_path) as connection:
            rows = connection.execute("SELECT * FROM action_log WHERE (? = '' OR doc_id = ? OR doc_key = ?) AND (? = '' OR status = ?) ORDER BY id DESC LIMIT ?",
                                      [doc_id, doc_id, doc_id, status, status, limit]).fetchall()
        items:list = []
        for row in rows:
            item = dict(row)
            item.pop("id")
            item["params"] = json.loads(item.pop("params_json"))
            items.append(item)
        return items

    # 사전 시험 · 전송 시작 ----------------------------------------------
    def add_dry_run(self, actions_version:str, scope:dict, counts:dict) -> str:
        dry_run_id = "dry-" + uuid4().hex
        with open_db(self.db_path) as connection:
            connection.execute("INSERT INTO action_dry_runs VALUES (?, ?, ?, ?, ?)", [dry_run_id, actions_version, canonical(scope), canonical(counts), now_text()])
        return dry_run_id

    def get_dry_run(self, dry_run_id:str) -> Optional[dict]:
        with open_db(self.db_path) as connection:
            row = connection.execute("SELECT * FROM action_dry_runs WHERE dry_run_id = ?", [dry_run_id]).fetchone()
        return None if row is None else {**dict(row), "scope": json.loads(row["scope_json"])}

    def activate(self, actions_version:str, dry_run_id:str, actor:str):
        with open_db(self.db_path) as connection:
            connection.execute("INSERT INTO action_activations (actions_version, dry_run_id, actor, created_at) VALUES (?, ?, ?, ?)",
                               [actions_version, dry_run_id, actor, now_text()])

    # 마지막으로 전송을 시작한 규칙표 (없으면 '')
    def active_version(self) -> str:
        with open_db(self.db_path) as connection:
            row = connection.execute("SELECT actions_version FROM action_activations ORDER BY id DESC LIMIT 1").fetchone()
        return "" if row is None else row["actions_version"]

    # 다시 적용 계획 -----------------------------------------------------
    def add_plan(self, dry_run_id:str, actions_version:str, items:list) -> str:
        plan_id = "plan-" + uuid4().hex
        with open_db(self.db_path) as connection:
            connection.execute("INSERT INTO action_plans (plan_id, dry_run_id, actions_version, status, created_at) VALUES (?, ?, ?, ?, ?)",
                               [plan_id, dry_run_id, actions_version, PLAN_READY, now_text()])
            connection.executemany("INSERT INTO action_plan_items (plan_id, seq, doc_key, doc_id, request_id, kind, target, action, params_json, grade, status) "
                                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   [[plan_id, seq, item["doc_key"], item["doc_id"], item["request_id"], item["kind"], item["target"], item["action"],
                                     canonical(item["params"]), item["grade"], item["status"]] for seq, item in enumerate(items)])
        return plan_id

    def get_plan(self, plan_id:str) -> Optional[dict]:
        with open_db(self.db_path) as connection:
            plan = connection.execute("SELECT * FROM action_plans WHERE plan_id = ?", [plan_id]).fetchone()
            if plan is None:
                return None
            rows = connection.execute("SELECT * FROM action_plan_items WHERE plan_id = ? ORDER BY seq", [plan_id]).fetchall()
        return {**dict(plan), "items": [{**dict(row), "params": json.loads(row["params_json"])} for row in rows]}

    # 계획 시작. 두 번 누르거나 이미 끝난 계획이면 False
    def start_plan(self, plan_id:str) -> bool:
        with open_db(self.db_path) as connection:
            changed = connection.execute("UPDATE action_plans SET status = ?, started_at = ? WHERE plan_id = ? AND status = ?",
                                         [PLAN_RUNNING, now_text(), plan_id, PLAN_READY])
            return changed.rowcount == 1

    # 항목 하나를 끝냄. 남은 항목이 없으면 계획도 끝냄
    def finish_plan_item(self, plan_id:str, seq:int, status:str, error:str):
        with self.lock, open_db(self.db_path) as connection:
            connection.execute("UPDATE action_plan_items SET status = ?, error = ? WHERE plan_id = ? AND seq = ?", [status, error[:300], plan_id, seq])
            connection.execute("UPDATE action_plans SET status = ?, finished_at = ? WHERE plan_id = ? AND status = ? AND NOT EXISTS "
                               "(SELECT 1 FROM action_plan_items WHERE plan_id = ? AND status = ?)",
                               [PLAN_DONE, now_text(), plan_id, PLAN_RUNNING, plan_id, STATUS_PENDING])
