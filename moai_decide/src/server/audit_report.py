#----------------------------------------------------------------------
# MD-012 등록부 점검 리포트 — CSV · HTML 만들기
# - 설치 : 없음 (표준 csv · html · io)
# - 실행 : from src.server.audit_report import build_csv, build_html
# - 출처 : cli_decide/specs/MD-012-registry-audit/spec.md (US2 · FR-006 · FR-009 · SC-004)
#----------------------------------------------------------------------
# 리포트 규칙:
#   - CSV : 등록부 행 순서 그대로 한 줄씩 (행 수 = 등록부 행 수), utf-8-sig 로 내보냄 (엑셀에서 한글이 깨지지 않게)
#   - HTML : 유형별 건수 표(과소 공개구분 의심이 맨 위) → 등록부 공개구분 × 판정 등급 표 → 호수 분포 → 유형별 행 목록
#   - 두 리포트 모두 '호수 추정은 참고용, 등급은 바꾸지 않음' 안내를 넣는다 (FR-009)
#   - HTML 의 모든 값은 html.escape (등록부 제목 · 경로에 < > 가 있어도 깨지지 않게)
#----------------------------------------------------------------------
# 호출 예시
# from src.server.audit_report import build_csv, build_html
# csv_text = build_csv(audit=audit)     # audit = AuditStore.get_audit() 결과 (items 전부)
# html_text = build_html(audit=audit)
#----------------------------------------------------------------------

import csv
import html
import io

from src.server.registry_audit import (
    MISMATCH_TYPES, MISMATCH_LABELS, TYPE_MATCH,
    ITEM_COMPARE_MATCH, ITEM_COMPARE_MISMATCH, ITEM_COMPARE_UNRELIABLE, ITEM_COMPARE_NONE,
)
# [bong][2026-12-21] MD-024 보존기간 점검 열 · 집계 (보존기간을 점검한 행이 있을 때만 리포트에 넣음 → 없으면 예전 모양 그대로)
from src.server.retention_audit import (
    RETENTION_CHECKS, RETENTION_CHECK_LABELS, RETENTION_REPORT_NOTE, CHECK_MATCH, CHECK_NOT_CHECKED,
    has_retention_checks, retention_check_label, summarize_retention,
)

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# FR-009 안내 문구 (CSV 첫 줄 · HTML 머리)
REPORT_NOTE = ("이 리포트는 점검용입니다 — 분류 등급 · 검토 상태는 바꾸지 않았습니다. "
               "세부 호수 추정은 참고용입니다(정답 약 86%). 불일치는 담당자가 다시 볼 후보입니다.")

# CSV 머리글 (순서 = 칸 순서)
CSV_HEADER:list = [
    "행번호", "등록번호", "제목", "문서경로", "등록부_공개구분", "공개구분_정규", "등록부_호수", "기대등급",
    "판정등급", "판정확률", "추정호수", "추정호수확률", "호수비교", "불일치유형", "불일치유형코드",
    "재사용", "검토상태", "분류결과ID", "근거",
]

# [bong][2026-12-21] MD-024 보존기간 점검 열 (보존기간을 점검한 점검일 때만 CSV 끝에 붙임)
RETENTION_CSV_HEADER:list = ["등록부_보존기간", "규칙_보존기간(권고)", "보존기간점검", "보존기간점검코드", "보존기간_설명"]

# 호수 비교 코드 → 이름
ITEM_COMPARE_LABELS:dict = {
    ITEM_COMPARE_MATCH: "일치",
    ITEM_COMPARE_MISMATCH: "불일치",
    ITEM_COMPARE_UNRELIABLE: "참고 불가",
    ITEM_COMPARE_NONE: "비교 안 함",
}

# 공개구분 정규 값 → 이름
DISCLOSURE_LABELS:dict = {"public": "공개", "partial": "부분공개", "private": "비공개", "": "해석 불가"}


#------------------------------------------------------------------
# 확률 표시 : 0.912 → '0.912' (CSV 는 숫자 그대로, None 이면 빈칸)
#------------------------------------------------------------------
def _number_text(value) -> str:
    if value is None:
        return ""
    return f"{float(value):.3f}"


#------------------------------------------------------------------
# 점검 결과로 CSV 글을 만든다.
# -in : audit:dict = AuditStore.get_audit() 결과 (items 는 전부 들어 있어야 함)
# -out: csv_text:str = 머리글 1줄 + 항목 줄 (안내 문구는 응답 머리 · HTML 에 — CSV 행 수 = 등록부 행 수 + 머리글)
#------------------------------------------------------------------
def build_csv(audit:dict) -> str:
    assert audit is not None, f'audit is empty'

    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")

    # [bong][2026-12-21] MD-024 : 보존기간을 점검한 행이 있으면 보존기간 열을 끝에 붙임
    include_retention = has_retention_checks(items=audit.get("items") or [])
    header_row:list = list(CSV_HEADER)
    if include_retention:
        header_row.extend(RETENTION_CSV_HEADER)
    writer.writerow(header_row)

    for item in audit.get("items") or []:
        mismatch_type = item.get("mismatch_type", "")
        reused_text = "예" if item.get("reused") else "아니오"
        row_values:list = [
            item.get("row_no"),
            item.get("register_no") or "",
            item.get("title") or "",
            item.get("input_path") or "",
            item.get("disclosure_raw") or "",
            DISCLOSURE_LABELS.get(item.get("disclosure_norm") or "", ""),
            ",".join(item.get("register_items") or []),
            item.get("expected_grade") or "",
            item.get("judged_grade") or "",
            _number_text(item.get("judged_prob")),
            item.get("estimated_item") or "",
            _number_text(item.get("estimated_prob")),
            ITEM_COMPARE_LABELS.get(item.get("item_compare") or ITEM_COMPARE_NONE, ""),
            MISMATCH_LABELS.get(mismatch_type, mismatch_type),
            mismatch_type,
            reused_text,
            item.get("review_status") or "",
            item.get("request_id") or "",
            item.get("reason") or "",
        ]
        # [bong][2026-12-21] MD-024 보존기간 칸
        if include_retention:
            retention_check = item.get("retention_check") or ""
            row_values.extend([
                item.get("retention_register") or "",
                item.get("retention_expected") or "",
                retention_check_label(retention_check),
                retention_check,
                item.get("retention_note") or "",
            ])
        writer.writerow(row_values)

    return output.getvalue()


#------------------------------------------------------------------
# 항목 목록에서 유형별 건수를 다시 센다. (HTML 표는 저장된 counts 가 아니라 항목에서 직접 셈 — SC-004 합계 일치)
# -out: counts:dict = {유형: 수} (모든 유형 키 포함)
#------------------------------------------------------------------
def count_by_type(items:list) -> dict:
    counts:dict = {}
    for mismatch_type in MISMATCH_TYPES:
        counts[mismatch_type] = 0
    for item in items:
        mismatch_type = item.get("mismatch_type", "")
        counts[mismatch_type] = counts.get(mismatch_type, 0) + 1
    return counts


#------------------------------------------------------------------
# 등록부 공개구분 × 판정 등급 교차표
# -out: table:dict = {'public': {'C': 0, 'S': 2, 'O': 40, '-': 1}, …}
#------------------------------------------------------------------
def cross_table(items:list) -> dict:
    table:dict = {}
    for disclosure_key in ["public", "partial", "private", ""]:
        table[disclosure_key] = {"C": 0, "S": 0, "O": 0, "-": 0}
    for item in items:
        disclosure_key = item.get("disclosure_norm") or ""
        judged_grade = item.get("judged_grade") or "-"
        if disclosure_key not in table:
            disclosure_key = ""
        if judged_grade not in table[disclosure_key]:
            judged_grade = "-"
        table[disclosure_key][judged_grade] += 1
    return table


#------------------------------------------------------------------
# 호수 분포 : 등록부 호수 · 추정 호수(1위)별 건수
# -out: register_counts:dict = {'5': 3, …}, estimated_counts:dict = {'7': 4, …}
#------------------------------------------------------------------
def item_distribution(items:list):
    register_counts:dict = {}
    estimated_counts:dict = {}
    for item in items:
        for register_item in item.get("register_items") or []:
            register_counts[register_item] = register_counts.get(register_item, 0) + 1
        estimated_item = item.get("estimated_item") or ""
        if estimated_item:
            estimated_counts[estimated_item] = estimated_counts.get(estimated_item, 0) + 1
    return register_counts, estimated_counts


#------------------------------------------------------------------
# HTML 이스케이프 줄임 (None 은 빈칸)
#------------------------------------------------------------------
def _esc(value) -> str:
    if value is None:
        return ""
    return html.escape(str(value))


#------------------------------------------------------------------
# 점검 결과로 HTML 리포트를 만든다.
# -in : audit:dict = AuditStore.get_audit() 결과 (items 전부)
# -out: html_text:str = 한 장짜리 HTML (외부 CSS · JS 없음)
#------------------------------------------------------------------
def build_html(audit:dict) -> str:
    assert audit is not None, f'audit is empty'

    items:list = audit.get("items") or []
    counts = count_by_type(items=items)
    summary:dict = audit.get("summary") or {}
    parts:list = []

    # 1) 머리 · 안내
    parts.append("<!DOCTYPE html><html lang=\"ko\"><head><meta charset=\"utf-8\">")
    parts.append(f"<title>등록부 공개구분 점검 리포트 — {_esc(audit.get('registry_name'))}</title>")
    parts.append("<style>body{font-family:sans-serif;margin:24px;color:#222}"
                 "table{border-collapse:collapse;margin:8px 0 20px}th,td{border:1px solid #bbb;padding:4px 8px;"
                 "font-size:13px;vertical-align:top}th{background:#f0f0f0}.risk{background:#fde8e8}"
                 ".note{background:#fff8dc;padding:8px;border:1px solid #e0d080}td.num{text-align:right}</style>")
    parts.append("</head><body>")
    parts.append("<h1>등록부 공개구분 점검 리포트</h1>")
    parts.append(f"<p class=\"note\">{_esc(REPORT_NOTE)}</p>")

    # 2) 점검 정보
    parts.append("<table>")
    info_rows:list = [
        ("점검 ID", audit.get("audit_id")),
        ("등록부", audit.get("registry_name")),
        ("점검 시각", audit.get("created_at")),
        ("정책 지문", audit.get("policy_version")),
        ("행 수", audit.get("total")),
        ("재사용 / 새 판정", f"{summary.get('reused', 0)} / {summary.get('judged_new', 0)}"),
        ("걸린 시간(ms)", audit.get("elapsed_ms")),
    ]
    for info_name, info_value in info_rows:
        parts.append(f"<tr><th>{_esc(info_name)}</th><td>{_esc(info_value)}</td></tr>")
    parts.append("</table>")

    # 3) 유형별 건수 (위험한 것부터 — 과소 공개구분 의심이 맨 위)
    parts.append("<h2>불일치 유형별 건수</h2><table id=\"type-counts\"><tr><th>유형</th><th>코드</th><th>건수</th></tr>")
    total_count = 0
    for mismatch_type in MISMATCH_TYPES:
        row_class = " class=\"risk\"" if mismatch_type != TYPE_MATCH and counts[mismatch_type] > 0 else ""
        parts.append(f"<tr{row_class}><td>{_esc(MISMATCH_LABELS[mismatch_type])}</td><td>{_esc(mismatch_type)}</td>"
                     f"<td class=\"num\" data-type=\"{_esc(mismatch_type)}\">{counts[mismatch_type]}</td></tr>")
        total_count += counts[mismatch_type]
    parts.append(f"<tr><th colspan=\"2\">합계</th><td class=\"num\" id=\"type-total\">{total_count}</td></tr></table>")

    # 4) 등록부 공개구분 × 판정 등급
    table = cross_table(items=items)
    parts.append("<h2>등록부 공개구분 × 판정 등급</h2><table><tr><th>등록부</th><th>C</th><th>S</th><th>O</th><th>판정 없음</th></tr>")
    for disclosure_key, grade_counts in table.items():
        row_sum = grade_counts["C"] + grade_counts["S"] + grade_counts["O"] + grade_counts["-"]
        if row_sum == 0:
            continue
        parts.append(f"<tr><td>{_esc(DISCLOSURE_LABELS[disclosure_key])}</td><td class=\"num\">{grade_counts['C']}</td>"
                     f"<td class=\"num\">{grade_counts['S']}</td><td class=\"num\">{grade_counts['O']}</td>"
                     f"<td class=\"num\">{grade_counts['-']}</td></tr>")
    parts.append("</table>")

    # 5) 호수 분포 · 호수 일치율 (SC-005, 참고용)
    register_counts, estimated_counts = item_distribution(items=items)
    item_compare = summary.get("item_compare") or {}
    item_match_rate = summary.get("item_match_rate")
    if item_match_rate is None:
        rate_text = "비교 가능한 행 없음"
    else:
        rate_text = f"{item_match_rate * 100:.1f}%"
    parts.append("<h2>호수 분포 (참고용)</h2><table><tr><th>호</th><th>등록부 호수</th><th>추정 1위</th></tr>")
    for item_number in ["1", "2", "3", "4", "5", "6", "7", "8"]:
        register_count = register_counts.get(item_number, 0)
        estimated_count = estimated_counts.get(item_number, 0)
        if register_count == 0 and estimated_count == 0:
            continue
        parts.append(f"<tr><td>{item_number}호</td><td class=\"num\">{register_count}</td>"
                     f"<td class=\"num\">{estimated_count}</td></tr>")
    parts.append("</table>")
    parts.append(f"<p>호수 일치율(등급 일치 · 추정 성공 행): {_esc(rate_text)} — 일치 {item_compare.get('match', 0)}, "
                 f"불일치 {item_compare.get('mismatch', 0)}, 참고 불가 {item_compare.get('unreliable', 0)}</p>")

    # [bong][2026-12-21] MD-024 보존기간 점검 표 (점검한 행이 있을 때만, 항목에서 직접 셈)
    if has_retention_checks(items=items):
        parts.append(_retention_html(items=items))

    # 6) 유형별 행 목록 (일치는 맨 끝)
    for mismatch_type in MISMATCH_TYPES:
        type_items:list = []
        for item in items:
            if item.get("mismatch_type") == mismatch_type:
                type_items.append(item)
        if not type_items:
            continue
        parts.append(f"<h2>{_esc(MISMATCH_LABELS[mismatch_type])} ({len(type_items)}건)</h2>")
        parts.append("<table><tr><th>행</th><th>등록번호</th><th>제목</th><th>등록부</th><th>기대</th><th>판정</th>"
                     "<th>확률</th><th>추정 호수</th><th>재사용</th><th>근거</th></tr>")
        for item in type_items:
            register_text = _esc(item.get("disclosure_raw"))
            if item.get("register_items"):
                register_text = f"{register_text} ({_esc(','.join(item['register_items']))}호)"
            estimate_text = ""
            if item.get("estimated_item"):
                estimate_text = f"{item['estimated_item']}호 {_number_text(item.get('estimated_prob'))}"
            reused_text = "예" if item.get("reused") else ""
            parts.append(
                f"<tr><td class=\"num\">{_esc(item.get('row_no'))}</td><td>{_esc(item.get('register_no'))}</td>"
                f"<td>{_esc(item.get('title'))}</td><td>{register_text}</td><td>{_esc(item.get('expected_grade'))}</td>"
                f"<td>{_esc(item.get('judged_grade'))}</td><td class=\"num\">{_esc(_number_text(item.get('judged_prob')))}</td>"
                f"<td>{_esc(estimate_text)}</td><td>{reused_text}</td><td>{_esc(item.get('reason'))}</td></tr>"
            )
        parts.append("</table>")

    parts.append("</body></html>")
    return "\n".join(parts)


#------------------------------------------------------------------
# [bong][2026-12-21] MD-024 보존기간 점검 HTML 조각 : 점검 결과별 건수 + 일치 아닌 행 목록 ('권고' 안내)
# -in : items:list = 점검 항목 (retention_* 칸 포함)
# -out: html_part:str
#------------------------------------------------------------------
def _retention_html(items:list) -> str:
    parts:list = []
    retention_summary = summarize_retention(items=items)
    retention_counts = retention_summary["counts"]

    # 1) 결과별 건수 (불일치가 맨 위)
    parts.append("<h2>보존기간 점검 (권고)</h2>")
    parts.append(f"<p class=\"note\">{_esc(RETENTION_REPORT_NOTE)}</p>")
    parts.append("<table id=\"retention-counts\"><tr><th>점검 결과</th><th>코드</th><th>건수</th></tr>")
    for check_value in RETENTION_CHECKS:
        is_problem = check_value not in (CHECK_MATCH, CHECK_NOT_CHECKED) and retention_counts[check_value] > 0
        row_class = " class=\"risk\"" if is_problem else ""
        parts.append(f"<tr{row_class}><td>{_esc(RETENTION_CHECK_LABELS[check_value])}</td><td>{_esc(check_value)}</td>"
                     f"<td class=\"num\" data-retention=\"{_esc(check_value)}\">{retention_counts[check_value]}</td></tr>")
    parts.append("</table>")

    # 2) 일치 · 점검 안 함이 아닌 행 목록
    problem_items:list = []
    for item in items:
        check_value = item.get("retention_check") or CHECK_NOT_CHECKED
        if check_value not in (CHECK_MATCH, CHECK_NOT_CHECKED):
            problem_items.append(item)
    if problem_items:
        parts.append("<table><tr><th>행</th><th>등록번호</th><th>제목</th><th>등록부 보존기간</th>"
                     "<th>규칙 보존기간(권고)</th><th>점검</th><th>설명</th></tr>")
        for item in problem_items:
            parts.append(
                f"<tr><td class=\"num\">{_esc(item.get('row_no'))}</td><td>{_esc(item.get('register_no'))}</td>"
                f"<td>{_esc(item.get('title'))}</td><td>{_esc(item.get('retention_register'))}</td>"
                f"<td>{_esc(item.get('retention_expected'))}</td>"
                f"<td>{_esc(retention_check_label(item.get('retention_check')))}</td>"
                f"<td>{_esc(item.get('retention_note'))}</td></tr>"
            )
        parts.append("</table>")
    return "\n".join(parts)
