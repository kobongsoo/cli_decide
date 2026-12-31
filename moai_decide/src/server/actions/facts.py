#----------------------------------------------------------------------
# 저장된 판정 결과 → 규칙에 대어 볼 값 (MD-050)
# => 실시간 조치 · 사전 시험 · 다시 적용이 모두 이 함수로 읽어, 사전 시험에서 본 것과 실제가 어긋나지 않게 한다
# => 문서마다 '가장 최근에 성공한 결과' 를 본다. 최근 판정이 실패했다고 걸린 보호를 풀 까닭은 없으므로
#----------------------------------------------------------------------
# 호출 예시
# rows = latest_facts(db_path)                          # 문서 전부
# facts = facts_of_request(db_path, request_id='…')      # 결과 하나 (더 새 결과가 있으면 None)
#----------------------------------------------------------------------

import contextlib
import hashlib
import sqlite3
from typing import Optional

from src.server.grades import PENDING_REVIEW_STATUSES, effective_grade

# 전역 변수들 선언
#----------------------------------------------------------------------
# 문서중앙화 문서가 아닌 doc_id (공유폴더 스캔은 경로가, PC 에이전트는 PC 번호가 들어 있음) → 웹훅으로 보내지 않음
NON_DMS_PREFIXES:tuple = ("scan:", "pc:")
DOC_KEY_SQL:str = "COALESCE(doc_id, 'path:' || input_path)"
FACT_COLUMNS:str = ("id, request_id, doc_id, input_path, code, final_grade, provisional_grade, review_status, system_id, repository, "
                    "zone_violated, content_sha256, policy_version, "
                    "json_extract(processing_json, '$.doc_type.id') AS doc_type_id, json_extract(processing_json, '$.doc_type.name') AS doc_type_name, "
                    "json_extract(processing_json, '$.doc_type.group') AS doc_type_group, "
                    "json_extract(rationale_json, '$.estimated_item') AS estimated_item, json_extract(rationale_json, '$.policy_item') AS policy_item")


@contextlib.contextmanager
def open_db(db_path:str):
    connection = sqlite3.connect(db_path, timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        with connection:                       # 정상이면 저장, 예외면 되돌림
            yield connection
    finally:
        connection.close()


# 결과 한 줄 → 규칙에 대어 볼 값
def facts_of_row(row) -> dict:
    row = dict(row)
    doc_id = row["doc_id"]
    is_dms = bool(doc_id) and not doc_id.startswith(NON_DMS_PREFIXES)
    # 기록 열쇠 : 경로가 조치 기록 · 응답에 남지 않게 문서 ID 가 없으면 지문으로
    doc_key = doc_id if is_dms else "file-" + hashlib.sha256((doc_id or row["input_path"] or "").encode("utf-8")).hexdigest()[:24]
    return {"request_id": row["request_id"], "doc_id": doc_id if is_dms else None, "doc_key": doc_key, "path": row["input_path"] or "",
            "grade": effective_grade(row), "item_no": row["estimated_item"] or row["policy_item"] or None,
            "is_review_pending": row["review_status"] in PENDING_REVIEW_STATUSES,
            "doc_types": [row["doc_type_id"], row["doc_type_name"], row["doc_type_group"]],
            "system_id": row["system_id"], "repository": row["repository"], "zone_violation": row["zone_violated"] == 1,
            "content_sha256": row["content_sha256"] or "", "policy_version": row["policy_version"]}


#------------------------------------------------------------------
# 문서마다 최근 성공 결과
# -option : scope:dict = {system_id, repository} (빈 값은 모두)
#------------------------------------------------------------------
def latest_facts(db_path:str, scope:Optional[dict] = None) -> list:
    where, values = "", []
    for name in ("system_id", "repository"):
        if (scope or {}).get(name):
            where += f" AND {name} = ?"        # 칸 이름은 위 목록의 상수, 값은 ? 로
            values.append(scope[name])
    with open_db(db_path) as connection:
        rows = connection.execute(f"SELECT {FACT_COLUMNS} FROM classify_results WHERE id IN (SELECT MAX(id) FROM classify_results "
                                  f"WHERE status = 'success' GROUP BY {DOC_KEY_SQL}){where} ORDER BY id", values).fetchall()
    return [facts_of_row(row) for row in rows]


#------------------------------------------------------------------
# 결과 하나. 같은 문서에 더 새로 성공한 결과가 있으면 None (옛 등급으로 조치하지 않게)
#------------------------------------------------------------------
def facts_of_request(db_path:str, request_id:str) -> Optional[dict]:
    with open_db(db_path) as connection:
        row = connection.execute(f"SELECT {FACT_COLUMNS} FROM classify_results WHERE request_id = ? AND status = 'success'", [request_id]).fetchone()
        if row is None:
            return None
        if row["doc_id"]:
            newest = connection.execute("SELECT MAX(id) FROM classify_results WHERE doc_id = ? AND status = 'success'", [row["doc_id"]])
        else:
            newest = connection.execute("SELECT MAX(id) FROM classify_results WHERE input_path = ? AND doc_id IS NULL AND status = 'success'", [row["input_path"]])
        return facts_of_row(row) if newest.fetchone()[0] == row["id"] else None
