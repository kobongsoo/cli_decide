#----------------------------------------------------------------------
# 새 문서 범주 발견의 실행 · 제안 기록 (MD-035)
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - 실행 : category_discovery.DiscoveryService 가 만들어 씀. 파일은 MD-013 과 같은 data/cluster.db
# - 출처 : specs/MD-035-category-discovery/plan.md (data-model)
#----------------------------------------------------------------------
# 지키는 것 : 문서 글은 저장하지 않는다. 요청 ID · 초안 글(이름 · 설명 · 키워드) · 등급 분포 · 누가 언제 했는지만 남긴다.
#----------------------------------------------------------------------
# 호출 예시
# store = DiscoveryStore(db_path='data/cluster.db')
# store.save_run(run={'run_id': 'dsc_…', …}, proposals=[{'proposal_id': 'dsc_…_01', …}])
# run = store.get_run('dsc_…')           # => {…} 또는 None
#----------------------------------------------------------------------

import json
import os
import sqlite3
from contextlib import closing
from typing import Optional

from src.server.cluster_store import DB_TIMEOUT_SEC, now_text

CREATE_SQL = [
    """
    CREATE TABLE IF NOT EXISTS discovery_runs (
        run_id TEXT PRIMARY KEY, criteria_json TEXT NOT NULL, taxonomy TEXT NOT NULL, target_count INTEGER NOT NULL,
        missing_embedding INTEGER NOT NULL, leftover_count INTEGER NOT NULL, hidden_clusters INTEGER NOT NULL,
        threshold REAL NOT NULL, low_prob REAL NOT NULL, model TEXT, warnings_json TEXT NOT NULL, message TEXT NOT NULL,
        actor TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT NOT NULL, elapsed_ms INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS discovery_proposals (
        proposal_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, size INTEGER NOT NULL, member_ids_json TEXT NOT NULL,
        representative_ids_json TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL, keywords_json TEXT NOT NULL,
        exclude_json TEXT NOT NULL, grade_counts_json TEXT NOT NULL, suggested_grade TEXT NOT NULL, warnings_json TEXT NOT NULL,
        detector_id TEXT, registered_by TEXT, registered_at TEXT, feedback TEXT, feedback_by TEXT, feedback_at TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_discovery_proposals_run ON discovery_proposals(run_id)",
]

# JSON 글자로 넣는 칸 (표의 칸 이름 → 밖에서 쓰는 이름)
RUN_JSON_COLUMNS = {"criteria_json": "criteria", "warnings_json": "warnings"}
PROPOSAL_JSON_COLUMNS = {"member_ids_json": "member_ids", "representative_ids_json": "representative_ids", "keywords_json": "keywords",
                         "exclude_json": "exclude", "grade_counts_json": "grade_counts", "warnings_json": "warnings"}
RUN_COLUMNS = ["run_id", "criteria_json", "taxonomy", "target_count", "missing_embedding", "leftover_count", "hidden_clusters",
               "threshold", "low_prob", "model", "warnings_json", "message", "actor", "started_at", "finished_at", "elapsed_ms"]
PROPOSAL_COLUMNS = ["proposal_id", "run_id", "size", "member_ids_json", "representative_ids_json", "name", "description",
                    "keywords_json", "exclude_json", "grade_counts_json", "suggested_grade", "warnings_json"]


#------------------------------------------------------------------
# dict → 표에 넣을 값 목록 (칸 순서대로, 목록 · dict 는 JSON 글자로)
#------------------------------------------------------------------
def _to_db_values(item:dict, columns:list, json_columns:dict) -> list:
    values:list = []
    for column in columns:
        if column in json_columns:
            values.append(json.dumps(item[json_columns[column]], ensure_ascii=False))
        else:
            values.append(item[column])
    return values


#------------------------------------------------------------------
# 표의 한 줄 → dict (JSON 칸은 풀어서)
#------------------------------------------------------------------
def _from_db_row(db_row, json_columns:dict) -> dict:
    item:dict = {}
    for column in db_row.keys():
        if column in json_columns:
            item[json_columns[column]] = json.loads(db_row[column])
        else:
            item[column] = db_row[column]
    return item


#######################################################################################################
class DiscoveryStore:

    #------------------------------------------------------------------
    # -in : db_path:str = 'data/cluster.db' (폴더 · 파일이 없으면 만듦)
    #------------------------------------------------------------------
    def __init__(self, db_path:str):
        assert db_path, f'db_path is empty'
        self.db_path:str = db_path
        db_dir = os.path.dirname(db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        with closing(self._connect()) as conn, conn:   # 'with conn' = 끝나면 commit, 예외면 rollback
            for create_sql in CREATE_SQL:
                conn.execute(create_sql)

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=DB_TIMEOUT_SEC)
        conn.row_factory = sqlite3.Row
        return conn

    #------------------------------------------------------------------
    # 실행 하나와 그 제안들을 한 번에 저장한다. (중간에 실패하면 아무것도 남지 않음)
    #------------------------------------------------------------------
    def save_run(self, run:dict, proposals:list):
        run_values = _to_db_values(item=run, columns=RUN_COLUMNS, json_columns=RUN_JSON_COLUMNS)
        run_marks = ",".join(["?"] * len(RUN_COLUMNS))
        proposal_marks = ",".join(["?"] * len(PROPOSAL_COLUMNS))
        with closing(self._connect()) as conn, conn:
            conn.execute(f"INSERT INTO discovery_runs ({','.join(RUN_COLUMNS)}) VALUES ({run_marks})", run_values)
            for proposal in proposals:
                values = _to_db_values(item=proposal, columns=PROPOSAL_COLUMNS, json_columns=PROPOSAL_JSON_COLUMNS)
                conn.execute(f"INSERT INTO discovery_proposals ({','.join(PROPOSAL_COLUMNS)}) VALUES ({proposal_marks})", values)

    def get_run(self, run_id:str) -> Optional[dict]:
        with closing(self._connect()) as conn:
            db_row = conn.execute("SELECT * FROM discovery_runs WHERE run_id = ?", (run_id,)).fetchone()
        if db_row is None:
            return None
        return _from_db_row(db_row=db_row, json_columns=RUN_JSON_COLUMNS)

    #------------------------------------------------------------------
    # 실행 하나의 제안들 (큰 묶음부터 = 만든 순서)
    #------------------------------------------------------------------
    def list_proposals(self, run_id:str) -> list:
        with closing(self._connect()) as conn:
            db_rows = conn.execute("SELECT * FROM discovery_proposals WHERE run_id = ? ORDER BY proposal_id", (run_id,)).fetchall()
        return [_from_db_row(db_row=db_row, json_columns=PROPOSAL_JSON_COLUMNS) for db_row in db_rows]

    def get_proposal(self, proposal_id:str) -> Optional[dict]:
        with closing(self._connect()) as conn:
            db_row = conn.execute("SELECT * FROM discovery_proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
        if db_row is None:
            return None
        return _from_db_row(db_row=db_row, json_columns=PROPOSAL_JSON_COLUMNS)

    #------------------------------------------------------------------
    # 제안을 탐지기 초안으로 등록했다고 적는다.
    #------------------------------------------------------------------
    def mark_registered(self, proposal_id:str, detector_id:str, actor:str):
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE discovery_proposals SET detector_id = ?, registered_by = ?, registered_at = ? WHERE proposal_id = ?",
                         (detector_id, actor, now_text(), proposal_id))

    #------------------------------------------------------------------
    # 담당자 표시(쓸모 있음 · 이름 틀림 · 섞임)를 적는다. 다시 누르면 마지막 것으로 바뀐다.
    #------------------------------------------------------------------
    def save_feedback(self, proposal_id:str, verdict:str, actor:str):
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE discovery_proposals SET feedback = ?, feedback_by = ?, feedback_at = ? WHERE proposal_id = ?",
                         (verdict, actor, now_text(), proposal_id))
