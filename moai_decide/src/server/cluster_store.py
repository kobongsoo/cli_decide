#----------------------------------------------------------------------
# 유사 문서 군집 저장소 (MD-013) — data/cluster.db : 임베딩 벡터 · 군집 빌드 · 구성원 · 확정 · 전파 기록
# - 설치 : 없음 (표준 라이브러리 sqlite3)
# - 실행 : from src.server.cluster_store import ClusterStore
# - 출처 : specs/MD-013-similar-doc-clusters/plan.md (data-model)
#----------------------------------------------------------------------
# 결과 DB(classify_results)와 파일을 나눈 이유 :
#   => 결과 DB 모양 · 크기에 영향이 없고, 기능을 끄고 지울 때 이 파일만 지우면 된다.
#   => 글은 저장하지 않는다. 벡터 · 요청 ID · 등급 · 검토자 이름만 있다.
# 등급 변경은 이 파일에서 하지 않는다 (결과 DB 는 아래 read_* 함수로 '읽기만' 함. 쓰기는 app._commit_review)
#----------------------------------------------------------------------
# 호출 예시
# store = ClusterStore(db_path='data/cluster.db')
# store.save_embedding(request_id='…', model='bge-m3', vector=array('f', [...]))
# vectors, skipped = store.load_vectors(request_ids=['…'], model='bge-m3')
#----------------------------------------------------------------------

import json
import os
import sqlite3
import sys
from array import array
from contextlib import closing
from datetime import datetime
from typing import Optional

# 전역 변수들 선언
#----------------------------------------------------------------------
SQL_CHUNK = 500              # IN (?, ?, …) 한 번에 넣을 값 수 (SQLite 변수 상한 안)
DB_TIMEOUT_SEC = 10          # 다른 스레드가 쓰는 중이면 기다리는 시간

CREATE_SQL = [
    """
    CREATE TABLE IF NOT EXISTS doc_embeddings (
        request_id TEXT PRIMARY KEY, model TEXT NOT NULL, dim INTEGER NOT NULL,
        vector BLOB NOT NULL, created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cluster_builds (
        build_id TEXT PRIMARY KEY, criteria_json TEXT NOT NULL, threshold REAL NOT NULL, model TEXT,
        cluster_count INTEGER NOT NULL, document_count INTEGER NOT NULL, singles INTEGER NOT NULL,
        unembedded INTEGER NOT NULL, elapsed_ms INTEGER NOT NULL, created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS clusters (
        cluster_id TEXT PRIMARY KEY, build_id TEXT NOT NULL, center_request_id TEXT NOT NULL,
        size INTEGER NOT NULL, grades_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cluster_members (
        cluster_id TEXT NOT NULL, request_id TEXT NOT NULL, similarity REAL NOT NULL,
        PRIMARY KEY (cluster_id, request_id)
    )
    """,
    # held : 전파했지만(또는 그대로 두고) 개별 검토에 남긴 수
    """
    CREATE TABLE IF NOT EXISTS cluster_confirms (
        confirm_id TEXT PRIMARY KEY, cluster_id TEXT NOT NULL, grade TEXT NOT NULL, reviewer TEXT NOT NULL,
        representative_ids TEXT NOT NULL, raised INTEGER NOT NULL DEFAULT 0, kept INTEGER NOT NULL DEFAULT 0,
        pending_downgrade INTEGER NOT NULL DEFAULT 0, conflicts INTEGER NOT NULL DEFAULT 0,
        held INTEGER NOT NULL DEFAULT 0, sampled INTEGER NOT NULL DEFAULT 0,
        reverted_at TEXT, reverted_by TEXT, revert_reason TEXT, created_at TEXT NOT NULL
    )
    """,
    # 전파로 결과 하나에 한 일. before · after 는 되돌릴 때 '그 뒤 사람이 손댔는지' 비교하는 데도 쓴다
    #   member_request_id : 군집을 만들 때의 요청 ID, request_id : 실제로 반영한 요청 ID (재분류됐으면 다름)
    """
    CREATE TABLE IF NOT EXISTS cluster_propagations (
        confirm_id TEXT NOT NULL, cluster_id TEXT NOT NULL, member_request_id TEXT NOT NULL,
        request_id TEXT NOT NULL, action TEXT NOT NULL, similarity REAL NOT NULL,
        is_representative INTEGER NOT NULL, sampled INTEGER NOT NULL, applied INTEGER NOT NULL DEFAULT 0,
        before_json TEXT NOT NULL, after_json TEXT NOT NULL, created_at TEXT NOT NULL,
        PRIMARY KEY (confirm_id, member_request_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_clusters_build ON clusters(build_id)",
    "CREATE INDEX IF NOT EXISTS idx_propagations_request ON cluster_propagations(request_id)",
    # 한 군집에 '되돌리지 않은 확정'은 하나만 (동시에 두 번 눌러도 DB 가 막음)
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_confirm_active ON cluster_confirms(cluster_id) WHERE reverted_at IS NULL",
]

# 결과 DB 에서 읽는 칸 (군집 계산 · 전파 판단에 필요한 것만)
RESULT_COLUMNS = ("id, request_id, doc_id, input_path, code, final_grade, provisional_grade, review_status, "
                  "review_reason, manual_override, pending_grade, reviewer, reviewed_at, grade_source, "
                  "content_sha256, status")


#------------------------------------------------------------------
# 지금 시각 글자 (결과 DB 와 같은 형식)
#------------------------------------------------------------------
def now_text() -> str:
    return datetime.now().astimezone().isoformat()


#------------------------------------------------------------------
# 목록을 SQL_CHUNK 개씩 자른다.
#------------------------------------------------------------------
def split_chunks(values:list) -> list:
    chunks:list = []
    for start in range(0, len(values), SQL_CHUNK):
        chunks.append(values[start:start + SQL_CHUNK])
    return chunks


#######################################################################################################
# 결과 DB 읽기 (쓰지 않음)
#######################################################################################################

#------------------------------------------------------------------
# 군집을 만들 결과를 고른다. 성공한 문서 결과만, 같은 문서는 가장 나중 결과 하나만.
#   => 같은 문서 = doc_id (없으면 입력 경로). 재분류로 여러 번 저장된 문서가 군집 크기를 부풀리지 않게.
# -in : result_db_path:str = 'data/moai_decide_results.db'
# -option : batch_id · system_id:str, since · until:str = 'YYYY-MM-DD' 또는 ISO 시각 (until 이 날짜만이면 그날 끝까지)
# -out: rows:list = [{request_id, code, final_grade, …}] (저장 순서)
#------------------------------------------------------------------
def read_target_rows(result_db_path:str, batch_id:str="", system_id:str="", since:str="", until:str="") -> list:
    # 1) 조건 (값은 모두 ? 로 묶음)
    where_parts:list = ["status = 'success'", "source_type = 'document'", "code IN ('C','S','O')"]
    where_values:list = []
    if batch_id:
        where_parts.append("batch_id = ?")
        where_values.append(batch_id)
    if system_id:
        where_parts.append("system_id = ?")
        where_values.append(system_id)
    if since:
        where_parts.append("created_at >= ?")
        where_values.append(since)
    if until:
        until_value = until
        if len(until_value) == 10:
            until_value = until_value + "T99"   # 날짜만 주면 그날 모든 시각 포함 (result_store 와 같은 방식)
        where_parts.append("created_at <= ?")
        where_values.append(until_value)

    # 2) 읽기
    query = f"SELECT {RESULT_COLUMNS} FROM classify_results WHERE {' AND '.join(where_parts)} ORDER BY id"
    with closing(sqlite3.connect(result_db_path, timeout=DB_TIMEOUT_SEC)) as conn:
        conn.row_factory = sqlite3.Row
        db_rows = conn.execute(query, where_values).fetchall()

    # 3) 같은 문서는 나중 것만 (뒤에 온 것이 앞을 덮음)
    latest_by_document:dict = {}
    for db_row in db_rows:
        row = dict(db_row)
        latest_by_document[document_key(row)] = row
    return sorted(latest_by_document.values(), key=lambda row: row["id"])


#------------------------------------------------------------------
# 같은 문서인지 가르는 열쇠 (doc_id 우선, 없으면 경로)
#------------------------------------------------------------------
def document_key(row:dict) -> tuple:
    if row.get("doc_id"):
        return ("doc_id", row["doc_id"])
    return ("path", row["input_path"])


#------------------------------------------------------------------
# 요청 ID 들의 결과를 한꺼번에 읽는다.
# -out: rows:dict = {request_id: {…}} (없는 것은 빠짐)
#------------------------------------------------------------------
def read_result_rows(result_db_path:str, request_ids:list) -> dict:
    rows:dict = {}
    with closing(sqlite3.connect(result_db_path, timeout=DB_TIMEOUT_SEC)) as conn:
        conn.row_factory = sqlite3.Row
        for chunk in split_chunks(list(request_ids)):
            placeholders = ",".join(["?"] * len(chunk))   # '?,?,?' (자리표시자만)
            for db_row in conn.execute(
                    f"SELECT {RESULT_COLUMNS} FROM classify_results WHERE request_id IN ({placeholders})", chunk):
                rows[db_row["request_id"]] = dict(db_row)
    return rows


#------------------------------------------------------------------
# 군집 구성원마다 '그 문서의 지금 결과'를 찾는다. (군집을 만든 뒤 재분류됐으면 새 요청 ID 의 결과)
#   => 새 결과의 본문 해시가 군집 때와 같을 때만 같은 글로 본다. 다르거나 해시가 없으면(URL 입력) stale.
# -in : request_ids:list = 군집을 만들 때의 요청 ID
# -out: current:dict = {요청 ID: {'row': 지금 결과 dict | None, 'stale': bool}}
#------------------------------------------------------------------
def read_current_rows(result_db_path:str, request_ids:list) -> dict:
    current:dict = {}
    member_rows = read_result_rows(result_db_path=result_db_path, request_ids=request_ids)

    with closing(sqlite3.connect(result_db_path, timeout=DB_TIMEOUT_SEC)) as conn:
        conn.row_factory = sqlite3.Row
        for request_id in request_ids:
            member_row = member_rows.get(request_id)
            if member_row is None:
                current[request_id] = {"row": None, "stale": False}   # 결과가 지워짐
                continue

            # 같은 문서의 가장 나중 성공 결과
            if member_row.get("doc_id"):
                key_sql = "doc_id = ?"
                key_value = member_row["doc_id"]
            else:
                key_sql = "doc_id IS NULL AND input_path = ?"
                key_value = member_row["input_path"]
            db_row = conn.execute(
                f"SELECT {RESULT_COLUMNS} FROM classify_results WHERE {key_sql} AND status = 'success' "
                "AND source_type = 'document' ORDER BY id DESC LIMIT 1", (key_value,)).fetchone()
            latest_row = member_row
            if db_row is not None:
                latest_row = dict(db_row)

            is_same_result = latest_row["request_id"] == request_id
            has_same_content = bool(latest_row.get("content_sha256")) \
                and latest_row.get("content_sha256") == member_row.get("content_sha256")
            current[request_id] = {"row": latest_row, "stale": not is_same_result and not has_same_content}
    return current


#######################################################################################################
# 군집 저장소
#######################################################################################################
class ClusterStore:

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
    # 벡터 한 줄 저장 (같은 요청 ID 면 바꿈). 글은 인자로도 받지 않는다.
    # -in : vector:array('f') = 크기 1 로 맞춘 벡터
    #------------------------------------------------------------------
    def save_embedding(self, request_id:str, model:str, vector:array):
        self.save_embeddings(items=[(request_id, vector)], model=model)

    #------------------------------------------------------------------
    # 벡터 여러 줄 저장 (측정 도구 · 시험이 한 번에 넣을 때)
    # -in : items:list = [(request_id, array('f')), …]
    #------------------------------------------------------------------
    def save_embeddings(self, items:list, model:str):
        assert model, f'model is empty'
        created_at = now_text()
        db_rows:list = []
        for request_id, vector in items:
            stored_vector = array("f", vector)
            if sys.byteorder != "little":
                stored_vector.byteswap()   # 파일에는 늘 little-endian 으로
            db_rows.append((request_id, model, len(vector), stored_vector.tobytes(), created_at))
        with closing(self._connect()) as conn, conn:
            conn.executemany("INSERT OR REPLACE INTO doc_embeddings (request_id, model, dim, vector, created_at) "
                             "VALUES (?, ?, ?, ?, ?)", db_rows)

    #------------------------------------------------------------------
    # 요청 ID 들의 벡터를 읽는다. 지금 모델로 만든 것만, 차원이 섞였으면 가장 많은 차원만.
    #   => 다른 모델 · 차원의 벡터끼리는 유사도에 뜻이 없다.
    # -out: vectors:dict = {request_id: array('f')} (없는 것은 빠짐 → 부르는 쪽이 unembedded 로 셈)
    #------------------------------------------------------------------
    def load_vectors(self, request_ids:list, model:str) -> dict:
        # 1) 읽기
        vectors:dict = {}
        with closing(self._connect()) as conn:
            for chunk in split_chunks(list(request_ids)):
                placeholders = ",".join(["?"] * len(chunk))
                for db_row in conn.execute(
                        f"SELECT request_id, vector FROM doc_embeddings WHERE model = ? AND request_id IN ({placeholders})",
                        [model] + chunk):
                    vector = array("f")
                    vector.frombytes(db_row["vector"])
                    if sys.byteorder != "little":
                        vector.byteswap()
                    vectors[db_row["request_id"]] = vector

        # 2) 가장 많은 차원만 남김
        count_by_dim:dict = {}
        for vector in vectors.values():
            count_by_dim[len(vector)] = count_by_dim.get(len(vector), 0) + 1
        if len(count_by_dim) <= 1:
            return vectors
        main_dim = max(count_by_dim, key=lambda dim: count_by_dim[dim])
        same_dim_vectors:dict = {}
        for request_id, vector in vectors.items():
            if len(vector) == main_dim:
                same_dim_vectors[request_id] = vector
        return same_dim_vectors

    def count_embeddings(self) -> int:
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COUNT(*) FROM doc_embeddings").fetchone()[0]

    #------------------------------------------------------------------
    # 빌드 하나(빌드 · 군집 · 구성원)를 한 트랜잭션으로 저장한다.
    # -in : build:dict = {build_id, criteria, threshold, model, document_count, singles, unembedded, elapsed_ms}
    # -in : clusters:list = [{cluster_id, center_request_id, grades:{…}, members:[(request_id, similarity), …]}]
    #------------------------------------------------------------------
    def save_build(self, build:dict, clusters:list):
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO cluster_builds (build_id, criteria_json, threshold, model, cluster_count, document_count, "
                "singles, unembedded, elapsed_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (build["build_id"], json.dumps(build["criteria"], ensure_ascii=False), build["threshold"],
                 build["model"], len(clusters), build["document_count"], build["singles"], build["unembedded"],
                 build["elapsed_ms"], now_text()))
            for cluster in clusters:
                conn.execute("INSERT INTO clusters (cluster_id, build_id, center_request_id, size, grades_json) "
                             "VALUES (?, ?, ?, ?, ?)",
                             (cluster["cluster_id"], build["build_id"], cluster["center_request_id"],
                              len(cluster["members"]), json.dumps(cluster["grades"])))
                member_rows:list = []
                for request_id, similarity in cluster["members"]:
                    member_rows.append((cluster["cluster_id"], request_id, similarity))
                conn.executemany("INSERT INTO cluster_members (cluster_id, request_id, similarity) VALUES (?, ?, ?)",
                                 member_rows)

    #------------------------------------------------------------------
    # 빌드 하나 (build_id 가 비면 가장 최근 것). 없으면 None
    #------------------------------------------------------------------
    def get_build(self, build_id:str="") -> Optional[dict]:
        with closing(self._connect()) as conn:
            if build_id:
                db_row = conn.execute("SELECT * FROM cluster_builds WHERE build_id = ?", (build_id,)).fetchone()
            else:
                db_row = conn.execute("SELECT * FROM cluster_builds ORDER BY rowid DESC LIMIT 1").fetchone()
        if db_row is None:
            return None
        build = dict(db_row)
        build["criteria"] = json.loads(build.pop("criteria_json"))
        return build

    #------------------------------------------------------------------
    # 빌드의 군집 목록 (큰 것부터)
    #------------------------------------------------------------------
    def list_clusters(self, build_id:str) -> list:
        with closing(self._connect()) as conn:
            db_rows = conn.execute("SELECT * FROM clusters WHERE build_id = ? ORDER BY size DESC, rowid",
                                   (build_id,)).fetchall()
        return [dict(db_row) for db_row in db_rows]   # sqlite3.Row → dict

    def get_cluster(self, cluster_id:str) -> Optional[dict]:
        with closing(self._connect()) as conn:
            db_row = conn.execute("SELECT * FROM clusters WHERE cluster_id = ?", (cluster_id,)).fetchone()
        if db_row is None:
            return None
        return dict(db_row)

    #------------------------------------------------------------------
    # 군집 구성원 (대표와 가까운 순) [{request_id, similarity}]
    #------------------------------------------------------------------
    def list_members(self, cluster_id:str) -> list:
        with closing(self._connect()) as conn:
            db_rows = conn.execute("SELECT request_id, similarity FROM cluster_members WHERE cluster_id = ? "
                                   "ORDER BY similarity DESC, rowid", (cluster_id,)).fetchall()
        return [dict(db_row) for db_row in db_rows]   # sqlite3.Row → dict

    #------------------------------------------------------------------
    # 군집의 확정 기록 (오래된 것부터, 되돌린 것 포함)
    #------------------------------------------------------------------
    def list_confirms(self, cluster_id:str) -> list:
        with closing(self._connect()) as conn:
            db_rows = conn.execute("SELECT * FROM cluster_confirms WHERE cluster_id = ? ORDER BY rowid",
                                   (cluster_id,)).fetchall()
        confirms:list = []
        for db_row in db_rows:
            confirm = dict(db_row)
            confirm["representative_ids"] = json.loads(confirm["representative_ids"])
            confirms.append(confirm)
        return confirms

    #------------------------------------------------------------------
    # 되돌리지 않은 확정 (없으면 None)
    #------------------------------------------------------------------
    def get_active_confirm(self, cluster_id:str) -> Optional[dict]:
        for confirm in self.list_confirms(cluster_id):
            if confirm["reverted_at"] is None:
                return confirm
        return None

    #------------------------------------------------------------------
    # 확정과 '할 일'을 먼저 적는다. (결과 DB 반영 전)
    #   => 반영 도중 서버가 꺼져도 무엇을 바꾸려 했는지 남아 있어 revert 로 되돌릴 수 있다.
    # -in : confirm:dict = {confirm_id, cluster_id, grade, reviewer, representative_ids}
    # -in : items:list = [{member_request_id, request_id, action, similarity, is_representative, sampled, before, after}]
    # -out: saved:bool = False 면 다른 확정이 먼저 들어옴
    #------------------------------------------------------------------
    def begin_confirm(self, confirm:dict, items:list) -> bool:
        created_at = now_text()
        try:
            with closing(self._connect()) as conn, conn:
                conn.execute("INSERT INTO cluster_confirms (confirm_id, cluster_id, grade, reviewer, representative_ids, "
                             "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                             (confirm["confirm_id"], confirm["cluster_id"], confirm["grade"], confirm["reviewer"],
                              json.dumps(confirm["representative_ids"]), created_at))
                for item in items:
                    conn.execute(
                        "INSERT INTO cluster_propagations (confirm_id, cluster_id, member_request_id, request_id, action, "
                        "similarity, is_representative, sampled, before_json, after_json, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (confirm["confirm_id"], confirm["cluster_id"], item["member_request_id"], item["request_id"],
                         item["action"], item["similarity"], int(item["is_representative"]), int(item["sampled"]),
                         json.dumps(item["before"], ensure_ascii=False), json.dumps(item["after"], ensure_ascii=False),
                         created_at))
            return True
        except sqlite3.IntegrityError:
            return False   # idx_confirm_active : 이미 확정된 군집

    #------------------------------------------------------------------
    # 반영이 끝난 뒤 : 반영된 줄 표시 + 건수
    # -in : counts:dict = {raised, kept, pending_downgrade, conflicts, held, sampled}
    #------------------------------------------------------------------
    def finish_confirm(self, confirm_id:str, applied_member_ids:list, counts:dict):
        with closing(self._connect()) as conn, conn:
            for member_request_id in applied_member_ids:
                conn.execute("UPDATE cluster_propagations SET applied = 1 WHERE confirm_id = ? AND member_request_id = ?",
                             (confirm_id, member_request_id))
            conn.execute("UPDATE cluster_confirms SET raised = ?, kept = ?, pending_downgrade = ?, conflicts = ?, "
                         "held = ?, sampled = ? WHERE confirm_id = ?",
                         (counts["raised"], counts["kept"], counts["pending_downgrade"], counts["conflicts"],
                          counts["held"], counts["sampled"], confirm_id))

    #------------------------------------------------------------------
    # 확정 하나가 한 일 목록 (before · after 는 dict 로)
    #------------------------------------------------------------------
    def list_propagations(self, confirm_id:str) -> list:
        with closing(self._connect()) as conn:
            db_rows = conn.execute("SELECT * FROM cluster_propagations WHERE confirm_id = ? ORDER BY rowid",
                                   (confirm_id,)).fetchall()
        items:list = []
        for db_row in db_rows:
            item = dict(db_row)
            item["before"] = json.loads(item.pop("before_json"))
            item["after"] = json.loads(item.pop("after_json"))
            items.append(item)
        return items

    def mark_reverted(self, confirm_id:str, actor:str, reason:str):
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE cluster_confirms SET reverted_at = ?, reverted_by = ?, revert_reason = ? "
                         "WHERE confirm_id = ?", (now_text(), actor, reason, confirm_id))

    #------------------------------------------------------------------
    # 결과 하나에 살아 있는(되돌리지 않은) 전파 정보 (GET /results/{id} 의 cluster 칸, FR-006)
    # -out: info:dict|None = {build_id, id, similarity, action, sampled, confirmed_by, confirmed_at}
    #------------------------------------------------------------------
    def find_propagation(self, request_id:str) -> Optional[dict]:
        with closing(self._connect()) as conn:
            db_row = conn.execute(
                "SELECT k.build_id, p.cluster_id, p.similarity, p.action, p.sampled, c.reviewer, c.created_at "
                "FROM cluster_propagations p JOIN cluster_confirms c ON c.confirm_id = p.confirm_id "
                "JOIN clusters k ON k.cluster_id = p.cluster_id "
                "WHERE p.request_id = ? AND p.applied = 1 AND c.reverted_at IS NULL ORDER BY p.rowid DESC LIMIT 1",
                (request_id,)).fetchone()
        if db_row is None:
            return None
        return {"build_id": db_row["build_id"], "id": db_row["cluster_id"], "similarity": db_row["similarity"],
                "action": db_row["action"], "sampled": bool(db_row["sampled"]),
                "confirmed_by": db_row["reviewer"], "confirmed_at": db_row["created_at"]}
