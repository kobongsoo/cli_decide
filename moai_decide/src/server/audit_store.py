#----------------------------------------------------------------------
# MD-012 등록부 점검 결과 저장소 — audits · audit_items 테이블 (SQLite)
# - 설치 : 없음 (Python 내장 sqlite3)
# - 실행 : from src.server.audit_store import AuditStore
# - 출처 : cli_decide/specs/MD-012-registry-audit/plan.md (data-model)
#----------------------------------------------------------------------
# 왜 따로 두나:
#   - 점검 결과(등록부 값 · 불일치 유형)를 classify_results 에 넣으면 판정 결과와 섞여 FR-004(등급 불변) 위험 · 통계 오염
#   - 같은 DB 파일(ResultStore.db_path)에 테이블만 따로 만든다. classify_results 는 읽지도 쓰지도 않는다.
#   - 테이블이 없으면 처음 열 때 만든다 (CREATE TABLE IF NOT EXISTS — 기존 DB 자동 마이그레이션)
#----------------------------------------------------------------------
# 호출 예시
# from src.server.audit_store import AuditStore
# store = AuditStore(db_path='data/moai_decide_results.db')
# store.save_audit(audit={...}, items=[...])
# audit = store.get_audit(audit_id='audit-…', item_limit=1000)
#----------------------------------------------------------------------

import json
import os
import sqlite3
from datetime import datetime
from typing import Optional

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 점검 머리 : 점검 하나에 한 줄
CREATE_AUDITS_SQL = """
CREATE TABLE IF NOT EXISTS audits (
    audit_id TEXT PRIMARY KEY,
    registry_name TEXT,
    total INTEGER NOT NULL,
    policy_version TEXT,
    counts_json TEXT NOT NULL,
    summary_json TEXT,
    options_json TEXT,
    elapsed_ms INTEGER,
    created_at TEXT NOT NULL
)
"""

# 점검 항목 : 등록부 행마다 한 줄
CREATE_AUDIT_ITEMS_SQL = """
CREATE TABLE IF NOT EXISTS audit_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id TEXT NOT NULL,
    row_no INTEGER NOT NULL,
    input_path TEXT,
    register_no TEXT,
    title TEXT,
    disclosure_raw TEXT,
    disclosure_norm TEXT,
    register_items TEXT,
    expected_grade TEXT,
    request_id TEXT,
    judged_grade TEXT,
    judged_prob REAL,
    estimated_item TEXT,
    estimated_prob REAL,
    mismatch_type TEXT NOT NULL,
    item_compare TEXT,
    reused INTEGER NOT NULL DEFAULT 0,
    judge_elapsed_ms INTEGER,
    review_status TEXT,
    reason TEXT
)
"""

CREATE_AUDIT_ITEMS_INDEX_SQL = "CREATE INDEX IF NOT EXISTS idx_audit_items_audit_id ON audit_items(audit_id)"

# audit_items 에 저장하는 칸 (순서 = INSERT 순서)
ITEM_COLUMNS:list = [
    "row_no", "input_path", "register_no", "title", "disclosure_raw", "disclosure_norm", "register_items",
    "expected_grade", "request_id", "judged_grade", "judged_prob", "estimated_item", "estimated_prob",
    "mismatch_type", "item_compare", "reused", "judge_elapsed_ms", "review_status", "reason",
    # [bong][2026-12-21] MD-024 보존기간 점검 칸 (공개구분 유형 mismatch_type 과 따로)
    "retention_register", "retention_expected", "retention_check", "retention_note",
]

# [bong][2026-12-21] MD-024 : 예전 DB 의 audit_items 에 없으면 붙일 칸 (ALTER TABLE ADD COLUMN — 기존 행은 NULL)
RETENTION_ITEM_COLUMNS:list = [
    ("retention_register", "TEXT"),   # 등록부 보존기간 (원문)
    ("retention_expected", "TEXT"),   # 규칙 보존기간 (정규 값)
    ("retention_check", "TEXT"),      # match | mismatch | no_rule | register_empty | not_checked
    ("retention_note", "TEXT"),       # 설명
]


#######################################################################################################
# AuditStore 클래스 — 점검 결과 저장 · 조회
#######################################################################################################
class AuditStore:

    #------------------------------------------------------------------
    # 초기화 : DB 파일 경로를 받아 테이블을 만든다.
    # -in : db_path:str = 'data/moai_decide_results.db' (ResultStore 와 같은 파일)
    #------------------------------------------------------------------
    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'

        self.db_path = db_path   # SQLite 파일 경로

        # DB 폴더가 없으면 만듦
        db_dir = os.path.dirname(self.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)

        self._init_tables()

    #------------------------------------------------------------------
    # 테이블 · 인덱스 생성 (없을 때만)
    #------------------------------------------------------------------
    def _init_tables(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.execute(CREATE_AUDITS_SQL)
        conn.execute(CREATE_AUDIT_ITEMS_SQL)
        conn.execute(CREATE_AUDIT_ITEMS_INDEX_SQL)

        # [bong][2026-12-21] MD-024 : 보존기간 칸이 없는 예전 테이블이면 칸만 붙임 (칸 이름 · 형식은 위 상수 — 사용자 입력 아님)
        existing_columns:list = []
        for column_info in conn.execute("PRAGMA table_info(audit_items)").fetchall():
            existing_columns.append(column_info[1])   # (cid, name, type, …) 중 이름
        for column_name, column_type in RETENTION_ITEM_COLUMNS:
            if column_name not in existing_columns:
                conn.execute(f"ALTER TABLE audit_items ADD COLUMN {column_name} {column_type}")
                print(f"*AuditStore=>칸 추가: audit_items.{column_name}")

        conn.commit()
        conn.close()

    #------------------------------------------------------------------
    # 점검 하나를 저장한다. (머리 + 항목 전부, 한 트랜잭션)
    # -in : audit:dict = {audit_id, registry_name, total, policy_version, counts, summary, options, elapsed_ms}
    # -in : items:list = registry_audit.compare_row() 결과 목록
    # -out: ok:bool = 저장했는지
    #------------------------------------------------------------------
    def save_audit(self, audit:dict, items:list) -> bool:
        assert audit and audit.get("audit_id"), f'audit_id is empty'
        assert items is not None, f'items is empty'

        created_at = audit.get("created_at") or datetime.now().astimezone().isoformat()
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)

            # 1) 점검 머리 (값은 모두 ? 바인딩)
            conn.execute(
                "INSERT INTO audits (audit_id, registry_name, total, policy_version, counts_json, summary_json, "
                "options_json, elapsed_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (audit["audit_id"], audit.get("registry_name", ""), int(audit.get("total", len(items))),
                 audit.get("policy_version"),
                 json.dumps(audit.get("counts") or {}, ensure_ascii=False),
                 json.dumps(audit.get("summary") or {}, ensure_ascii=False),
                 json.dumps(audit.get("options") or {}, ensure_ascii=False),
                 int(audit.get("elapsed_ms") or 0), created_at),
            )

            # 2) 점검 항목
            placeholders = ", ".join(["?"] * (len(ITEM_COLUMNS) + 1))   # audit_id + 항목 칸 수
            insert_sql = f"INSERT INTO audit_items (audit_id, {', '.join(ITEM_COLUMNS)}) VALUES ({placeholders})"   # 칸 이름은 위 상수 (사용자 입력 아님)
            for item in items:
                values:list = [audit["audit_id"]]
                for column_name in ITEM_COLUMNS:
                    value = item.get(column_name)
                    if column_name == "register_items":
                        value = ",".join(value or [])   # ['5','7'] → '5,7'
                    elif column_name == "reused":
                        value = 1 if value else 0
                    values.append(value)
                conn.execute(insert_sql, tuple(values))

            conn.commit()
            conn.close()
            return True

        except Exception as e:
            print(f"[error]AuditStore.save_audit=>{e}")
            return False

    #------------------------------------------------------------------
    # 점검 하나를 조회한다.
    # -in : audit_id:str = 'audit-…'
    # -option : item_limit:int = 돌려줄 최대 항목 수 (default=1000, 0 이하면 항목 없이 머리만)
    # -out: audit:Optional[dict] = {audit_id, registry_name, total, policy_version, counts, summary, options,
    #        elapsed_ms, created_at, items[...]} — 없으면 None
    #------------------------------------------------------------------
    def get_audit(self, audit_id:str, item_limit:int=1000) -> Optional[dict]:
        assert audit_id, f'audit_id is empty'

        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            conn.row_factory = sqlite3.Row

            # 1) 머리
            audit_row = conn.execute("SELECT * FROM audits WHERE audit_id = ?", (audit_id,)).fetchone()
            if audit_row is None:
                conn.close()
                return None
            audit = dict(audit_row)
            audit["counts"] = json.loads(audit.pop("counts_json") or "{}")
            audit["summary"] = json.loads(audit.pop("summary_json") or "{}")
            audit["options"] = json.loads(audit.pop("options_json") or "{}")

            # 2) 항목 (행 순서)
            items:list = []
            if item_limit > 0:
                item_rows = conn.execute(
                    "SELECT * FROM audit_items WHERE audit_id = ? ORDER BY row_no, id LIMIT ?",
                    (audit_id, item_limit),
                ).fetchall()
                for item_row in item_rows:
                    items.append(_decode_item(row=dict(item_row)))
            conn.close()

            audit["items"] = items
            return audit

        except Exception as e:
            print(f"[error]AuditStore.get_audit=>{e}")
            return None


#------------------------------------------------------------------
# DB 행을 응답 모양 항목으로 (register_items 글 → 목록, reused 0/1 → bool, 내부 id 제거)
#------------------------------------------------------------------
def _decode_item(row:dict) -> dict:
    row.pop("id", None)
    row.pop("audit_id", None)
    register_items_text = row.get("register_items") or ""
    if register_items_text:
        row["register_items"] = register_items_text.split(",")
    else:
        row["register_items"] = []
    row["reused"] = bool(row.get("reused"))
    return row
