#----------------------------------------------------------------------
# MD-034 공표 원문 일괄 등록 — CSV 목록을 읽어 켜져 있는 서버에 한 줄씩 등록한다 (모두 '승인 대기' 로 들어감)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : cd moai_decide && .venv/bin/python tools/public_registry_import.py --csv 보도자료목록.csv --registered-by kim
#          옵션 --url http://localhost:9100 (default), --dry-run (서버에 보내지 않고 목록만 검사)
# - API 키 : 서버가 SECURITY.API_KEY 를 쓰면 환경변수 MOAI_API_KEY 에 둔다 (명령줄에 적으면 기록에 남으므로 옵션으로 받지 않음)
# - 출처 : cli_decide/specs/MD-034-public-registry (US3)
#----------------------------------------------------------------------
# CSV 칸 (첫 줄은 칸 이름, UTF-8 또는 엑셀의 CP949) :
#   path          (필수) 서버 컴퓨터에서의 파일 경로 — SECURITY.ALLOWED_LOCAL_DIRS 안
#   published_ref (필수) 공표처 — 주소나 문서 번호
#   published_on  (필수) 공표일 YYYY-MM-DD
#   name · reason (선택) 보일 이름 (비면 파일 이름) · 등록 사유 (비면 '공표 자료 일괄 등록')
#
# 승인은 여기서 하지 않는다 : 등록한 사람과 다른 사람이 목록을 보고 승인해야 한다 (FR-002).
# 실패한 줄이 있어도 나머지는 계속 등록한다. 하나라도 실패하면 종료 코드 1.
#----------------------------------------------------------------------

import argparse
import csv
import io
import json
import os
import sys
import urllib.error
import urllib.request

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_URL = "http://localhost:9100"
REQUIRED_COLUMNS = ["path", "published_ref", "published_on"]
DEFAULT_REASON = "공표 자료 일괄 등록"
API_KEY_ENV = "MOAI_API_KEY"
REQUEST_TIMEOUT_SEC = 300   # 큰 PDF 는 글 뽑기에 시간이 걸림


#------------------------------------------------------------------
# CSV 를 읽는다.
# -in : csv_path:str = '보도자료목록.csv'
# -out: rows:list = [{'line': 2, 'path': …, 'published_ref': …, …}] (line = 파일의 줄 번호)
# -out: error:str = '' 이면 성공
#------------------------------------------------------------------
def read_rows(csv_path:str):
    try:
        with open(csv_path, "rb") as csv_file:
            data = csv_file.read()
    except OSError as e:
        return [], f"CSV 를 열지 못함: {type(e).__name__}"
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp949", errors="replace")   # 한글 엑셀이 저장한 CSV

    reader = csv.DictReader(io.StringIO(text, newline=""))
    column_names = [str(name).strip() for name in (reader.fieldnames or [])]
    reader.fieldnames = column_names
    missing_columns = [name for name in REQUIRED_COLUMNS if name not in column_names]
    if missing_columns:
        return [], f"CSV 에 칸이 없음: {', '.join(missing_columns)}"

    rows:list = []
    for record in reader:
        row:dict = {"line": reader.line_num}
        for name in REQUIRED_COLUMNS + ["name", "reason"]:
            row[name] = (record.get(name) or "").strip()
        rows.append(row)
    return rows, ""


#------------------------------------------------------------------
# 서버에 한 건 등록한다.
# -in : url:str = 'http://localhost:9100', body:dict = POST /fingerprints 본문
# -out: item:dict = 등록된 지문 (실패면 {}) · error:str = '' 이면 성공
#------------------------------------------------------------------
def post_fingerprint(url:str, body:dict):
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get(API_KEY_ENV, "")
    if api_key:
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(url.rstrip("/") + "/fingerprints", data=json.dumps(body).encode("utf-8"),
                                     headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SEC) as response:
            return json.loads(response.read()), ""
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except (ValueError, AttributeError):
            detail = ""
        return {}, f"{e.code} {detail}"
    except (OSError, ValueError) as e:   # 서버가 꺼짐 · 시간 초과 · JSON 아님
        return {}, f"서버에 보내지 못함: {type(e).__name__}"


#------------------------------------------------------------------
# 목록 전체를 등록한다.
# -in : rows:list = read_rows 결과, registered_by:str = 'kim'
# -in : register_fn(body) = 한 건 등록 → (item, error) (시험에서 서버 없이 바꿔 끼움)
# -out: results:list = [{'line', 'path', 'ok', 'id', 'error'}]
#------------------------------------------------------------------
def import_rows(rows:list, registered_by:str, register_fn) -> list:
    results:list = []
    for row in rows:
        empty_columns = [name for name in REQUIRED_COLUMNS if not row[name]]
        item:dict = {}
        if empty_columns:
            error = f"빈 칸: {', '.join(empty_columns)}"
        else:
            body = {"kind": "public", "path": row["path"], "name": row["name"], "reason": row["reason"] or DEFAULT_REASON,
                    "published_ref": row["published_ref"], "published_on": row["published_on"], "registered_by": registered_by}
            item, error = register_fn(body)
        results.append({"line": row["line"], "path": row["path"], "ok": not error, "id": item.get("id"), "error": error})
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="MD-034 공표 원문 일괄 등록")
    parser.add_argument("--csv", required=True, help="path,published_ref,published_on[,name,reason]")
    parser.add_argument("--registered-by", required=True, help="등록하는 사람 (승인은 다른 사람이)")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--dry-run", action="store_true", help="서버에 보내지 않고 빈 칸만 검사")
    args = parser.parse_args()

    rows, error = read_rows(csv_path=args.csv)
    if error:
        print(f"[error]{error}")
        return 1

    def register(body:dict):
        if args.dry_run:
            return {}, ""
        return post_fingerprint(url=args.url, body=body)

    results = import_rows(rows=rows, registered_by=args.registered_by, register_fn=register)
    ok_count = 0
    for result in results:
        if result["ok"]:
            ok_count += 1
            print(f"{result['line']}줄 성공 {result['id'] or '(검사만)'} {result['path']}")
        else:
            print(f"{result['line']}줄 실패 {result['path']} => {result['error']}")
    failed_count = len(results) - ok_count
    ending = "검사만 함" if args.dry_run else "모두 승인 대기 — 다른 사람이 승인해야 쓰입니다"
    print(f"*{len(results)}줄 중 성공 {ok_count} · 실패 {failed_count} ({ending})")
    return 1 if failed_count or not results else 0


if __name__ == "__main__":
    sys.exit(main())
