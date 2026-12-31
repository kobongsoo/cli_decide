#----------------------------------------------------------------------
# 내 PC 문서 목록 화면 (MD-040)
# - 이 PC 의 자료 폴더에 목록.html 한 장을 만들어 브라우저로 엶
#   => 포트를 열지 않으므로 다른 프로그램 · 웹사이트가 목록을 읽어 갈 길이 없음
#----------------------------------------------------------------------

import os
from collections import Counter
from datetime import datetime
from html import escape

from .snapshot import STATUS_DONE, STATUS_PENDING, STATUS_UPLOADED, LocalStore

# 전역 변수들 선언
#----------------------------------------------------------------------
PAGE_FILE:str = "목록.html"
MAX_ROWS:int = 5000
GRADE_NAMES:dict = {"C": "C 기밀", "S": "S 민감", "O": "O 공개"}
ORDER:dict = {"C": 0, "S": 1, "": 2, "O": 3}
STYLE:str = """
body{margin:0;font:16px/1.5 "Malgun Gothic","Apple SD Gothic Neo",sans-serif;color:#1c2430;background:#f4f6f8}
main{max-width:1000px;margin:auto;padding:24px 20px}
h1{font-size:22px;margin:0}
.mute{color:#5b6675;font-size:14px}
.notice{background:#fff;border-left:4px solid #8a5200;padding:12px 16px}
.grade{display:inline-block;min-width:78px;text-align:center;color:#fff;font-weight:700;border-radius:6px;padding:2px 8px;white-space:nowrap}
.C{background:#a3221b}.S{background:#8a5200}.O{background:#1d6b3c}.none{background:#5b6675}
.counts{display:flex;gap:16px;flex-wrap:wrap;margin:16px 0}
table{width:100%;border-collapse:collapse;background:#fff}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid #d5dbe3;vertical-align:top}
td.file{overflow-wrap:anywhere}
"""


# 관리자 리포트와 같은 규칙 : 판정이 끝난 것만 등급으로 셈
def grade_of(row:dict) -> str:
    return row["grade"] if row["status"] == STATUS_DONE and row["grade"] else ""


def count_grades(rows:list) -> dict:
    counter = Counter(grade_of(row) or "unknown" for row in rows)
    return {name: counter[name] for name in ("C", "S", "O", "unknown")}


def show_time(text) -> str:
    return datetime.fromisoformat(text).astimezone().strftime("%Y-%m-%d %H:%M") if text else ""


# 등급 옆에 붙는 말
def explain(row:dict) -> str:
    if row["status"] == STATUS_PENDING:
        return "판정 전 — 정한 시간에 서버로 보냄"
    if row["status"] == STATUS_UPLOADED:
        return "판정하는 중"
    if row["status"] != STATUS_DONE:
        return row["note"]
    parts:list = [f"비공개 {row['item_no']}호"] if row["item_no"] else []
    if row["is_review_pending"]:
        parts.append("담당자 확인 전")
    if not row["is_current_policy"]:
        parts.append("옛 기준으로 판정")
    return " · ".join(parts)


def build_page(rows:list, message:str, scanned_at:str) -> str:
    counts = count_grades(rows)
    ordered = sorted(rows, key=lambda row: (ORDER[grade_of(row)], row["path"]))
    lines:list = []
    for row in ordered[:MAX_ROWS]:
        grade = grade_of(row)
        lines.append(f'<tr><td><span class="grade {grade or "none"}">{GRADE_NAMES.get(grade, "등급 없음")}</span></td>'
                     f'<td class="file"><strong>{escape(os.path.basename(row["path"]))}</strong><br><span class="mute">{escape(os.path.dirname(row["path"]))}</span></td>'
                     f'<td>{escape(explain(row))}</td><td>{escape(show_time(row["classified_at"]))}</td></tr>')
    chips = "".join(f'<span><span class="grade {grade}">{name}</span> {counts[grade]}건</span>' for grade, name in GRADE_NAMES.items())
    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<title>내 PC 문서 등급</title><style>{STYLE}</style></head><body><main><h1>내 PC 문서 등급</h1>"
            f'<p class="mute">마지막 스캔 {escape(show_time(scanned_at)) or "없음"} · 이 목록의 파일 위치는 서버로 보내지 않습니다</p>'
            + (f'<p class="notice" role="status">{escape(message)}</p>' if message else "")
            + f'<div class="counts">{chips}<span><span class="grade none">등급 없음</span> {counts["unknown"]}건</span></div>'
            + (f'<p class="mute">문서가 많아 앞의 {MAX_ROWS:,}건만 보입니다.</p>' if len(ordered) > MAX_ROWS else "")
            + ("<table><thead><tr><th>등급</th><th>파일</th><th>설명</th><th>판정 시각</th></tr></thead><tbody>" + "".join(lines) + "</tbody></table>"
               if lines else "<p>아직 찾은 문서가 없습니다.</p>")
            + "</main></body></html>")


# -out: path:str = 만든 화면 파일
def write_page(store:LocalStore, data_dir:str) -> str:
    page = build_page(rows=list(store.load().values()), message=store.get_state("message"), scanned_at=store.get_state("scanned_at"))
    path = os.path.join(data_dir, PAGE_FILE)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as page_file:
        page_file.write(page)
    return path
