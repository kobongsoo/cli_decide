#----------------------------------------------------------------------
# moai_decide 결과 저장소 — SQLite 기반 분류 결과 저장
# - 설치 : 없음 (Python 내장 sqlite3 모듈 사용)
# - 실행 : from src.server.result_store import ResultStore
# - 출처 : cli_decide/doc/design.md Phase 4 (일괄 처리 & 결과 관리)
#----------------------------------------------------------------------
# 기능 개요:
#   - POST /classify 결과를 SQLite에 저장
#   - 요청 ID로 결과 조회
#   - 전체 결과 목록 조회 (페이지네이션)
#   - 통계 조회 (등급별 건수, 평균 처리 시간)
#----------------------------------------------------------------------
# 사용 예시:
#   from src.server.result_store import ResultStore
#   store = ResultStore("data/results.db")
#   store.save_result(response_dict)  # ClassifyResponse를 dict로 저장
#   result = store.get_result(request_id)  # 요청 ID로 조회
#----------------------------------------------------------------------

import os
import sqlite3
import json
from datetime import datetime
from typing import Optional

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 기본 DB 파일 경로
DEFAULT_DB_PATH = "data/moai_decide_results.db"

# 테이블 스키마
CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS classify_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT UNIQUE NOT NULL,
    batch_id TEXT,
    source_type TEXT NOT NULL,
    input_path TEXT NOT NULL,
    status TEXT NOT NULL,
    label TEXT,
    code TEXT,
    confidence REAL,
    probs_json TEXT,
    rationale_json TEXT,
    processing_json TEXT,
    error_code TEXT,
    error_message TEXT,
    elapsed_ms INTEGER,
    created_at TEXT NOT NULL
)
"""

CREATE_INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_request_id ON classify_results(request_id);
CREATE INDEX IF NOT EXISTS idx_batch_id ON classify_results(batch_id);
CREATE INDEX IF NOT EXISTS idx_created_at ON classify_results(created_at);
CREATE INDEX IF NOT EXISTS idx_status ON classify_results(status);
CREATE INDEX IF NOT EXISTS idx_label ON classify_results(label);
"""


#######################################################################################################
# ResultStore 클래스 — SQLite 기반 결과 저장소
#######################################################################################################
class ResultStore:
    """SQLite 기반 분류 결과 저장소"""

    #######################################################################################################
    # __init__ — 초기화
    #######################################################################################################
    def __init__(self, db_path:str = DEFAULT_DB_PATH):
        """
        결과 저장소를 초기화한다.

        -in : db_path:str = DB 파일 경로 (기본값: "data/moai_decide_results.db")
        """
        self.db_path = db_path
        self._ensure_db_directory()
        self._init_db()

    #######################################################################################################
    # _ensure_db_directory — DB 디렉터리 생성
    #######################################################################################################
    def _ensure_db_directory(self):
        """DB 파일의 디렉터리가 없으면 생성한다."""
        db_dir = os.path.dirname(self.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)
            print(f"*ResultStore=>DB 디렉터리 생성: {db_dir}")

    #######################################################################################################
    # _init_db — DB 초기화 (테이블 생성)
    #######################################################################################################
    def _init_db(self):
        """SQLite DB를 초기화한다. 테이블이 없으면 생성."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # 테이블 생성
        cursor.execute(CREATE_TABLE_SQL)

        # 인덱스 생성 (개별 실행 — sqlite3는 한 번에 하나의 statement만 허용)
        # CREATE_INDEX_SQL은 여러 CREATE INDEX 문을 포함하므로 각 문을 분리해서 실행
        index_statements = [stmt.strip() for stmt in CREATE_INDEX_SQL.split(";") if stmt.strip()]
        for index_stmt in index_statements:
            cursor.execute(index_stmt)

        conn.commit()
        conn.close()

        print(f"*ResultStore=>DB 초기화 완료: {self.db_path}")

    #######################################################################################################
    # save_result — 분류 결과 저장
    #######################################################################################################
    def save_result(self, response_dict:dict, batch_id:Optional[str] = None) -> int:
        """
        분류 결과를 DB에 저장한다.

        -in : response_dict:dict = ClassifyResponse를 dict로 변환한 것
             {
                 "request_id": "uuid",
                 "source_type": "document",
                 "input_path": "/path/to/file.pdf",
                 "status": "success",
                 "result": {
                     "label": "secure",
                     "code": "S",
                     "confidence": 0.87,
                     "probs": {"critical": 0.04, "secure": 0.87, "open": 0.09},
                     "rationale": {...},
                     "processing": {...}
                 },
                 "error": null,
                 "elapsed_ms": 1523,
                 "timestamp": "2026-12-08T10:30:00Z"
             }
        -option : batch_id:Optional[str] = 배치 식별자 (기본값: None)
        -out: int = 저장된 레코드의 id (실패 시 -1)
        """
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            # request_id 추출
            request_id = response_dict.get("request_id", "")
            if not request_id:
                print(f"[error]ResultStore.save_result=>request_id 없음")
                return -1

            # source_type, input_path, status 추출
            source_type = response_dict.get("source_type", "")
            input_path = response_dict.get("input_path", "")
            status = response_dict.get("status", "")

            # result 추출 (성공한 경우)
            result = response_dict.get("result")
            label = None
            code = None
            confidence = None
            probs_json = None
            rationale_json = None
            processing_json = None

            if result:
                label = result.get("label")
                code = result.get("code")
                confidence = result.get("confidence")
                probs_json = json.dumps(result.get("probs", {}), ensure_ascii=False)
                rationale_json = json.dumps(result.get("rationale", {}), ensure_ascii=False)
                processing_json = json.dumps(result.get("processing", {}), ensure_ascii=False)

            # error 추출 (실패한 경우)
            error = response_dict.get("error")
            error_code = None
            error_message = None

            if error:
                error_code = error.get("code")
                error_message = error.get("message")

            # elapsed_ms, timestamp 추출
            elapsed_ms = response_dict.get("elapsed_ms", 0)
            created_at = response_dict.get("timestamp", datetime.now().isoformat())

            # INSERT 쿼리 실행
            insert_sql = """
            INSERT INTO classify_results (
                request_id, batch_id, source_type, input_path, status,
                label, code, confidence, probs_json, rationale_json, processing_json,
                error_code, error_message, elapsed_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """

            cursor.execute(insert_sql, (
                request_id, batch_id, source_type, input_path, status,
                label, code, confidence, probs_json, rationale_json, processing_json,
                error_code, error_message, elapsed_ms, created_at
            ))

            conn.commit()
            last_id = cursor.lastrowid
            conn.close()

            print(f"*ResultStore=>결과 저장 완료: request_id={request_id}, id={last_id}")
            return last_id

        except Exception as e:
            print(f"[error]ResultStore.save_result=>{e}")
            return -1

    #######################################################################################################
    # get_result — 요청 ID로 결과 조회
    #######################################################################################################
    def get_result(self, request_id:str) -> Optional[dict]:
        """
        요청 ID로 분류 결과를 조회한다.

        -in : request_id:str = 조회할 요청의 ID (UUID)
        -out: Optional[dict] = 결과 dict. 없으면 None.
             {
                 "id": 1,
                 "request_id": "uuid",
                 "batch_id": "uuid",
                 "source_type": "document",
                 "input_path": "/path/to/file.pdf",
                 "status": "success",
                 "label": "secure",
                 "code": "S",
                 "confidence": 0.87,
                 "probs": {"critical": 0.04, "secure": 0.87, "open": 0.09},
                 "rationale": {...},
                 "processing": {...},
                 "error_code": null,
                 "error_message": null,
                 "elapsed_ms": 1523,
                 "created_at": "2026-12-08T10:30:00Z"
             }
        """
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row  # dict 형태로 결과 받기
            cursor = conn.cursor()

            select_sql = "SELECT * FROM classify_results WHERE request_id = ?"
            cursor.execute(select_sql, (request_id,))

            row = cursor.fetchone()
            conn.close()

            if not row:
                return None

            # Row를 dict로 변환
            result_dict = dict(row)

            # JSON 문자열을 dict로 변환
            if result_dict.get("probs_json"):
                result_dict["probs"] = json.loads(result_dict.pop("probs_json"))
            if result_dict.get("rationale_json"):
                result_dict["rationale"] = json.loads(result_dict.pop("rationale_json"))
            if result_dict.get("processing_json"):
                result_dict["processing"] = json.loads(result_dict.pop("processing_json"))

            # probs_json, rationale_json, processing_json 키 제거
            result_dict.pop("probs_json", None)
            result_dict.pop("rationale_json", None)
            result_dict.pop("processing_json", None)

            return result_dict

        except Exception as e:
            print(f"[error]ResultStore.get_result=>{e}")
            return None

    #######################################################################################################
    # list_results — 전체 결과 목록 조회 (페이지네이션)
    #######################################################################################################
    def list_results(self, limit:int = 100, offset:int = 0) -> list[dict]:
        """
        전체 결과 목록을 조회한다. (페이지네이션)

        -option : limit:int = 조회할 최대 개수 (기본값: 100)
        -option : offset:int = 건너뛸 레코드 수 (기본값: 0)
        -out: list[dict] = 결과 목록. 각 항목은 get_result()와 동일한 형식.
        """
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            select_sql = "SELECT * FROM classify_results ORDER BY created_at DESC LIMIT ? OFFSET ?"
            cursor.execute(select_sql, (limit, offset))

            rows = cursor.fetchall()
            conn.close()

            results = []
            for row in rows:
                result_dict = dict(row)

                # JSON 문자열을 dict로 변환
                if result_dict.get("probs_json"):
                    result_dict["probs"] = json.loads(result_dict.pop("probs_json"))
                if result_dict.get("rationale_json"):
                    result_dict["rationale"] = json.loads(result_dict.pop("rationale_json"))
                if result_dict.get("processing_json"):
                    result_dict["processing"] = json.loads(result_dict.pop("processing_json"))

                # probs_json, rationale_json, processing_json 키 제거
                result_dict.pop("probs_json", None)
                result_dict.pop("rationale_json", None)
                result_dict.pop("processing_json", None)

                results.append(result_dict)

            return results

        except Exception as e:
            print(f"[error]ResultStore.list_results=>{e}")
            return []

    #######################################################################################################
    # count_results — 저장된 전체 결과 수
    # [bong][2026-12-09] 새로 추가 => GET /results 의 total 을 전체 건수로 돌려주기 위해
    # -out: count:int = 전체 결과 수 (실패하면 0)
    #######################################################################################################
    def count_results(self) -> int:
        count:int = 0
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM classify_results")   # 전체 행 수
            count = cursor.fetchone()[0]
            conn.close()
        except Exception as e:
            print(f"[error]ResultStore.count_results=>{e}")
        return count

    #######################################################################################################
    # get_statistics — 통계 조회
    #######################################################################################################
    def get_statistics(self) -> dict:
        """
        분류 결과를 통계를 조회한다.

        -out: dict = 통계 정보
             {
                 "total": 100,
                 "success": 95,
                 "failed": 5,
                 "by_label": {
                     "critical": 20,
                     "secure": 30,
                     "open": 45
                 },
                 "by_source_type": {
                     "document": 50,
                     "image": 30,
                     "video": 20
                 },
                 "avg_elapsed_ms": 1523.5
             }
        """
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            # 전체 건수
            cursor.execute("SELECT COUNT(*) FROM classify_results")
            total = cursor.fetchone()[0]

            # 성공/실패 건수
            cursor.execute("SELECT status, COUNT(*) FROM classify_results GROUP BY status")
            status_counts = dict(cursor.fetchall())
            success = status_counts.get("success", 0)
            failed = status_counts.get("error", 0)

            # 등급별 건수
            cursor.execute("SELECT label, COUNT(*) FROM classify_results WHERE status = 'success' GROUP BY label")
            label_counts = dict(cursor.fetchall())

            # 입력 유형별 건수
            cursor.execute("SELECT source_type, COUNT(*) FROM classify_results GROUP BY source_type")
            source_type_counts = dict(cursor.fetchall())

            # 평균 처리 시간
            cursor.execute("SELECT AVG(elapsed_ms) FROM classify_results")
            avg_elapsed = cursor.fetchone()[0] or 0.0

            conn.close()

            statistics = {
                "total": total,
                "success": success,
                "failed": failed,
                "by_label": label_counts,
                "by_source_type": source_type_counts,
                "avg_elapsed_ms": round(avg_elapsed, 2)
            }

            return statistics

        except Exception as e:
            print(f"[error]ResultStore.get_statistics=>{e}")
            return {}


#######################################################################################################
# 전역 ResultStore 인스턴스 (app.py에서 사용)
#######################################################################################################
# [bong][2026-12-08] Phase 4: 전역 ResultStore 인스턴스 선언
_g_result_store:Optional[ResultStore] = None


#------------------------------------------------------------------
# get_result_store — 전역 ResultStore 인스턴스 반환
# -out: ResultStore = 전역 ResultStore 인스턴스. 없으면 생성해서 반환.
#------------------------------------------------------------------
def get_result_store() -> ResultStore:
    """전역 ResultStore 인스턴스를 반환한다. 없으면 생성해서 반환."""
    global _g_result_store

    if _g_result_store is None:
        _g_result_store = ResultStore()
        print(f"*ResultStore=>전역 인스턴스 생성: {_g_result_store.db_path}")

    return _g_result_store