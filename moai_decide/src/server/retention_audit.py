#----------------------------------------------------------------------
# MD-024 등록부 보존기간 점검 — 등록부 보존기간 열 ↔ 보존 규칙(retention_rules.yaml) 비교
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.server.retention_audit import apply_retention_checks, summarize_retention
# - 출처 : cli_decide/specs/MD-024-retention-policy-output/spec-v2.md (US2 · FR-006 · FR-007 · SC-003)
#----------------------------------------------------------------------
# 왜 따로 두나:
#   - MD-012 등록부 점검(registry_audit.py)은 행마다 공개구분 불일치 유형 하나(mismatch_type)를 매긴다.
#     보존기간은 이 유형을 바꾸지 않고 '별도 칸'(retention_check)으로 더한다 (FR-006 — 기존 type 판정 불변).
#   - 그래서 공개구분 비교(compare_row)가 끝난 항목에 보존기간 칸만 덧붙이는 함수를 이 파일에 둔다.
#   - 행의 업무 키는 등록부의 업무 코드 · 분류(dc_id) · 폴더 열에서 읽는다 (AI 추정 업무로는 점검하지 않음, FR-004 와 같음).
#----------------------------------------------------------------------
# 점검 결과 값 (retention_check) :
#   match          : 등록부 보존기간 == 규칙 보존기간 (표기 정규화 뒤)
#   mismatch       : 다름 (등록부 값을 읽을 수 없는 표기도 여기 — retention_note 에 이유)
#   no_rule        : 행의 업무 키로 규칙을 못 찾음 (업무 키가 없는 행도 여기)
#   register_empty : 규칙은 있는데 등록부 보존기간 칸이 비어 있음
#   not_checked    : 등록부에 보존기간 열이 없음 · 보존기간 기능이 꺼짐 (오류 아님)
#----------------------------------------------------------------------
# 호출 예시
# items, summary = run_audit(rows=rows, ...)                       # MD-012 공개구분 점검 (그대로)
# apply_retention_checks(items=items, rows=rows, table=retention_table)   # 보존기간 칸 덧붙임
# summary["retention_summary"] = summarize_retention(items=items)
#----------------------------------------------------------------------

from typing import Optional

from src.policy.retention_rules import normalize_period

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
CHECK_MATCH = "match"
CHECK_MISMATCH = "mismatch"
CHECK_NO_RULE = "no_rule"
CHECK_REGISTER_EMPTY = "register_empty"
CHECK_NOT_CHECKED = "not_checked"

# 표시 순서 (불일치부터)
RETENTION_CHECKS:list = [CHECK_MISMATCH, CHECK_REGISTER_EMPTY, CHECK_NO_RULE, CHECK_MATCH, CHECK_NOT_CHECKED]

# 코드 → 사람이 읽는 이름 (리포트)
RETENTION_CHECK_LABELS:dict = {
    CHECK_MATCH: "일치",
    CHECK_MISMATCH: "불일치",
    CHECK_NO_RULE: "규칙 없음",
    CHECK_REGISTER_EMPTY: "등록부 빈 값",
    CHECK_NOT_CHECKED: "점검 안 함",
}

# 보존기간 점검에 쓰는 등록부 열 별칭 (settings AUDIT.COLUMNS 에 없으면 이 기본값을 씀)
#   retention     : 등록부에 적힌 보존기간 — 이 열이 있어야 보존기간 점검을 함
#   business_code : 업무(단위과제) 코드 → BY_CODE
#   dc_id         : 문서분류체계 분류 → BY_DC_ID
#   folder        : 저장 폴더 → BY_FOLDER
RETENTION_COLUMN_DEFAULTS:dict = {
    "retention": ["보존기간", "보존연한", "retention"],
    "business_code": ["단위과제코드", "업무코드", "business_code"],
    "dc_id": ["분류코드", "문서분류", "dc_id"],
    "folder": ["폴더", "폴더경로", "저장폴더", "folder_path", "folder"],
}

# 리포트 안내 (처리는 권고, 아무것도 지우지 않음 — FR-009)
RETENTION_REPORT_NOTE = "보존기간 · 처리는 기록관리기준표 규칙에 따른 '권고'입니다 — 시스템은 파일을 지우거나 옮기지 않습니다."


#------------------------------------------------------------------
# 보존기간 점검용 열 별칭을 AUDIT.COLUMNS 와 합친다. (설정에 있는 별칭이 우선, 없는 논리 열만 기본값)
# -in : column_aliases:dict = AUDIT.COLUMNS (path · disclosure · …)
# -out: merged:dict = 원래 별칭 + retention · business_code · dc_id · folder
#------------------------------------------------------------------
def retention_column_aliases(column_aliases:dict) -> dict:
    merged:dict = dict(column_aliases or {})
    for logical_name, aliases in RETENTION_COLUMN_DEFAULTS.items():
        if logical_name not in merged:
            merged[logical_name] = list(aliases)
    return merged


#------------------------------------------------------------------
# 등록부 행 dict 에 넣을 보존기간 점검 칸 (read_registry · rows_from_json 이 부름)
# -in : has_column:bool = 등록부에 보존기간 열이 있는지 (JSON 행이면 retention 키가 있는지)
# -in : retention_raw · business_code · dc_id · folder_path:str = 행의 값
# -out: fields:dict = {retention_column, retention_raw, business_code, dc_id, folder_path}
#------------------------------------------------------------------
def retention_row_fields(has_column:bool, retention_raw:str="", business_code:str="", dc_id:str="",
                         folder_path:str="") -> dict:
    return {
        "retention_column": bool(has_column),               # 보존기간 열이 있는지 (없으면 점검 안 함)
        "retention_raw": str(retention_raw or "").strip(),  # 등록부에 적힌 보존기간 그대로
        "business_code": str(business_code or "").strip(),  # 업무(단위과제) 코드
        "dc_id": str(dc_id or "").strip(),                  # 문서분류 dc_id
        "folder_path": str(folder_path or "").strip(),      # 저장 폴더
    }


#------------------------------------------------------------------
# 등록부 한 행의 보존기간을 점검한다.
#   => 순서 : 열 없음 · 기능 꺼짐(not_checked) → 규칙 못 찾음(no_rule) → 등록부 빈 값(register_empty) → 비교
# -in : row:dict = read_registry() 행 (retention_row_fields 칸 포함)
# -in : table:RetentionRuleTable|None = 보존 규칙표 (None = 기능 꺼짐 · 로드 실패)
# -out: fields:dict = {retention_register, retention_expected, retention_check, retention_note}
#------------------------------------------------------------------
def check_retention_row(row:dict, table) -> dict:
    assert row is not None, f'row is empty'

    retention_raw = str(row.get("retention_raw") or "").strip()
    fields:dict = {
        "retention_register": retention_raw,   # 등록부 보존기간 (원문)
        "retention_expected": "",              # 규칙 보존기간 (정규 값)
        "retention_check": CHECK_NOT_CHECKED,  # 점검 결과
        "retention_note": "",                  # 설명 (어느 규칙 · 왜)
    }

    #------------------------------------------------------------
    # 1) 점검하지 않는 경우 : 보존기간 열이 없거나 기능이 꺼짐
    #------------------------------------------------------------
    if not row.get("retention_column"):
        fields["retention_note"] = "등록부에 보존기간 열이 없음"
        return fields
    if table is None:
        fields["retention_note"] = "보존기간 기능이 꺼져 있음 (RETENTION.ENABLED=false 또는 규칙 파일 오류)"
        return fields

    #------------------------------------------------------------
    # 2) 규칙 찾기 (업무 기본등급과 같은 키 · 같은 상속 규칙)
    #------------------------------------------------------------
    business_code = row.get("business_code") or ""
    dc_id = row.get("dc_id") or ""
    folder_path = row.get("folder_path") or ""
    has_business_key = business_code != "" or dc_id != "" or folder_path != ""
    if not has_business_key:
        fields["retention_check"] = CHECK_NO_RULE
        fields["retention_note"] = "행에 업무 코드 · 분류 · 폴더가 없어 규칙을 찾지 않음"
        return fields

    found = table.lookup(business_code=business_code, dc_id=dc_id, folder_path=folder_path)
    if found is None:
        fields["retention_check"] = CHECK_NO_RULE
        fields["retention_note"] = "보존 규칙 없음"
        return fields

    rule = found["rule"]
    expected_period = rule["period"]
    fields["retention_expected"] = expected_period
    rule_text = _rule_text(found=found)

    #------------------------------------------------------------
    # 3) 등록부 칸이 빈 행
    #------------------------------------------------------------
    if retention_raw == "":
        fields["retention_check"] = CHECK_REGISTER_EMPTY
        fields["retention_note"] = f"등록부 보존기간 빈 값 — 규칙 {expected_period}({rule_text})"
        return fields

    #------------------------------------------------------------
    # 4) 표기 정규화 뒤 비교 ("10 년" == "10년" == "10Y")
    #------------------------------------------------------------
    register_period = normalize_period(retention_raw)
    if register_period == "":
        fields["retention_check"] = CHECK_MISMATCH
        fields["retention_note"] = f"등록부 보존기간 '{retention_raw}' 를 읽을 수 없음 — 규칙 {expected_period}({rule_text})"
        return fields

    if register_period == expected_period:
        fields["retention_check"] = CHECK_MATCH
        fields["retention_note"] = f"규칙 {expected_period}({rule_text})"
    else:
        fields["retention_check"] = CHECK_MISMATCH
        fields["retention_note"] = f"등록부 {register_period} ↔ 규칙 {expected_period}({rule_text})"
    return fields


#------------------------------------------------------------------
# 어느 규칙에서 왔는지 짧은 글 ('업무 코드 A1' · '분류 DC_004 상속' · '폴더 /홍보/')
#------------------------------------------------------------------
def _rule_text(found:dict) -> str:
    kind = found.get("kind")
    matched = found.get("matched")
    if kind == "code":
        return f"업무 코드 {matched}"
    if kind == "dc_id":
        if found.get("inherited"):
            return f"분류 {matched} 상속"
        return f"분류 {matched}"
    return f"폴더 {matched}"


#------------------------------------------------------------------
# 점검 항목들에 보존기간 칸을 덧붙인다. (공개구분 유형 mismatch_type 은 건드리지 않음 — FR-006)
# -in : items:list = run_audit() 결과 (rows 와 같은 순서 · 같은 개수)
# -in : rows:list = read_registry() · rows_from_json() 행
# -in : table:RetentionRuleTable|None
# -out: items:list = 같은 목록 (항목 dict 를 직접 고침)
#------------------------------------------------------------------
def apply_retention_checks(items:list, rows:list, table) -> list:
    assert items is not None, f'items is empty'
    assert rows is not None, f'rows is empty'
    assert len(items) == len(rows), f'items and rows length differ'

    for index, item in enumerate(items):
        row = rows[index]
        fields = check_retention_row(row=row, table=table)
        item.update(fields)
    return items


#------------------------------------------------------------------
# 보존기간 점검 요약 (요약 · 리포트에 '보존기간 불일치 수')
# -in : items:list = apply_retention_checks() 뒤의 항목
# -out: summary:dict = {checked: 한 행이라도 점검했는지, counts: {match, mismatch, no_rule, register_empty, not_checked}}
#------------------------------------------------------------------
def summarize_retention(items:list) -> dict:
    counts:dict = {}
    for check_value in RETENTION_CHECKS:
        counts[check_value] = 0   # 0 건인 값도 키를 둠

    for item in items:
        check_value = item.get("retention_check") or CHECK_NOT_CHECKED
        counts[check_value] = counts.get(check_value, 0) + 1

    checked = counts[CHECK_NOT_CHECKED] < len(items)   # not_checked 가 아닌 행이 하나라도 있으면 점검한 것
    return {"checked": checked, "counts": counts}


#------------------------------------------------------------------
# 항목 목록에 보존기간 점검을 한 행이 있는지 (리포트에 보존기간 열 · 표를 넣을지)
#   => 저장된 옛 점검(보존기간 칸 없음)이나 열이 없는 등록부면 False → 리포트 모양이 예전과 같음
# -in : items:list
# -out: has_checks:bool
#------------------------------------------------------------------
def has_retention_checks(items:list) -> bool:
    for item in items:
        check_value = item.get("retention_check")
        if check_value and check_value != CHECK_NOT_CHECKED:
            return True
    return False


#------------------------------------------------------------------
# 리포트용 이름 (없는 값이면 코드 그대로)
#------------------------------------------------------------------
def retention_check_label(check_value:Optional[str]) -> str:
    if not check_value:
        return ""
    return RETENTION_CHECK_LABELS.get(check_value, check_value)
