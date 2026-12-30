#----------------------------------------------------------------------
# 기록관리기준표 → 보존기간 규칙 초안 (MD-032)
# - 실행 : tools/retention_draft.py 가 씀 (판정 서버는 이 파일을 읽지 않음)
# - 출처 : specs/MD-032-retention-draft (읽기 · 검토표 틀은 MD-030 의 criteria_draft/writer.py 를 다시 씀)
#----------------------------------------------------------------------
# 지키는 원칙
#   1) 모델을 쓰지 않는다. 보존기간은 표 칸에 적힌 값만 옮긴다.
#   2) 표에 없는 코드 · 폴더 · 처리는 비워 두고 검토표에서 사람이 채운다.
#   3) 읽기가 애매하면(기간이 둘, 값이 엇갈림) 고르지 않고 상태로 남긴다.
#----------------------------------------------------------------------

import csv
import difflib
import hashlib
import os
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

import yaml   # pip install PyYAML

from src.policy.criteria_draft.writer import ReviewError, escape_cell, unescape_cell
from src.policy.retention_rules import load_retention_rules, normalize_period
from src.policy.rule_lookup import normalize_folder

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
TOOL_VERSION:str = "retention_draft 1"
MAX_HEADER_ROWS:int = 10                 # 표 앞에서 머리행을 찾아볼 줄 수
MIN_CONTINUED_RATIO:float = 0.5          # 머리행 없는 표를 앞 표의 이어짐으로 볼 때, 보존기간 열이 읽혀야 하는 비율
LONG_PERIODS:tuple = ("30년", "준영구", "영구")   # archive30 원칙에서 '이관' 으로 보는 기간

STATUS_OK:str = "ok"
STATUS_NEED_KEY:str = "need_key"                  # 업무와 이을 코드 · 분류 · 폴더가 없음
STATUS_NEED_DISPOSITION:str = "need_disposition"  # 처리(이관 · 폐기 · 재검토)가 없음
STATUS_BAD_PERIOD:str = "bad_period"              # 보존기간을 읽지 못했거나 허용 값이 아님
STATUS_CONFLICT:str = "conflict"                  # 같은 업무인데 값이 다른 줄이 있음
STATUS_UNREAD:str = "unread"                      # 표로 읽히지 않은 글 줄 (기간이 보여서 남겨 둠)

# 머리행 낱말 → 열의 역할 (띄어쓰기 · 괄호 글을 뺀 뒤 '똑같을' 때만 — '보존기간책정사유' · '단위과제 설명' 을 잘못 잡지 않게)
ROLE_WORDS:dict = {
    "task": ["단위과제명", "단위과제", "단위업무명", "단위업무", "과제명"],
    "code": ["단위과제코드", "단위과제id", "단위과제번호", "단위업무코드", "과제코드", "업무코드"],
    "period": ["보존기간", "보존연한", "보존년한", "보존기한"],
    "disposition": ["처리", "처분", "처리방법", "처분방법", "처리구분", "처분구분", "처분유형"],
    "dept": ["처리과명", "처리과", "처리부서", "담당부서", "소관부서", "부서명", "부서"],
    "description": ["단위과제설명", "과제설명", "업무설명", "단위업무설명"],
    "reason": ["보존기간책정사유", "책정사유"],
}
ENDING_MARK = re.compile(r"\s*\(\s*(?:종료\s*예정|종료|폐지\s*예정|폐지)\s*\)\s*$")    # 개정판이 업무 이름 끝에 붙이는 표시
PARENTHESIS = re.compile(r"\([^()]*\)")
PERIOD_TOKEN = re.compile(r"(?:^|\s)(준\s?영구|영구|\d{1,3}\s?년)(?=\s|$)")            # 글 줄 안의 보존기간

REVIEW_COLUMNS:List[str] = ["action", "status", "business_code", "dc_id", "folder", "name", "period", "disposition", "note", "source_period",
                            "dept", "description", "reason", "cid", "page", "block", "row", "origin_sha12", "text_sha256", "draft_sha12"]
# 사람이 고치는 칸 : action(drop) · business_code · dc_id · folder · name · period · disposition


#------------------------------------------------------------------
# 기준표 행 하나
#------------------------------------------------------------------
@dataclass
class RetentionRow:
    name:str                             # 단위과제명 (원문 그대로, 줄바꿈만 정리)
    source_period:str                    # 보존기간 칸 원문
    period:str = ""                      # 정리한 값 ('10년'). 못 읽으면 빈 글
    code:str = ""
    disposition:str = ""
    dept:str = ""
    description:str = ""
    reason:str = ""
    note:str = ""
    page:Optional[int] = None
    block:int = 0
    row:int = 0
    is_unread:bool = False               # 표가 아니라 글 줄에서 나온 것
    status:List[str] = field(default_factory=list)
    cid:str = ""

    #------------------------------------------------------------------
    # 원문 행 지문 (승인본에 남아, 나중에 어느 줄에서 왔는지 확인할 수 있음)
    #------------------------------------------------------------------
    def text_sha256(self) -> str:
        joined = "|".join([self.dept, self.code, self.name, self.source_period])
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _tidy(text) -> str:
    return " ".join(str(text or "").split())


def _squeeze(text) -> str:
    return re.sub(r"\s+", "", str(text or ""))


#------------------------------------------------------------------
# 원문에서 온 값이 사람 손(또는 엑셀의 자동 바꿈)으로 달라졌는지 보는 짧은 지문
#   => 엑셀에서 csv 를 열었다 저장하면 코드 '00012345' 가 '12345' 로 바뀔 수 있음
#------------------------------------------------------------------
def origin_sha12(code:str, period:str) -> str:
    return hashlib.sha256(f"{code}|{period}".encode("utf-8")).hexdigest()[:12]


#------------------------------------------------------------------
# 보존기간 칸 읽기
#   => '10년' · '10 년' → 그대로, '10년(비치)' → 10년 + 덧붙인 글 알림
#   => '5년 10년' · '10년 이상' 처럼 하나로 정해지지 않으면 비움
# -in : text:str = '10년(비치)', allowed_periods:list = ['1년', …, '영구']
# -out: period:str = '10년' ('' 이면 못 읽음), note:str = 이유 · 알림
#------------------------------------------------------------------
def read_period(text:str, allowed_periods:list):
    tidy_text = _tidy(text)
    if not tidy_text:
        return "", "보존기간 칸이 비어 있음"
    note = ""
    period = normalize_period(tidy_text)
    if not period:
        without_parenthesis = PARENTHESIS.sub("", tidy_text)
        period = normalize_period(without_parenthesis)
        if not period:
            return "", f"보존기간을 읽지 못함: {tidy_text}"
        note = f"보존기간 칸에 덧붙인 글 있음: {tidy_text}"
    if period not in allowed_periods:
        return "", f"허용 값이 아닌 보존기간: {tidy_text}"
    return period, note


#------------------------------------------------------------------
# 머리행이면 열의 역할을, 아니면 None  (업무 이름 열과 보존기간 열이 모두 있어야 함)
# -out: roles:dict = {'dept': 1, 'task': 7, 'period': 10}
#------------------------------------------------------------------
def header_roles(row:list) -> Optional[dict]:
    roles:dict = {}
    for index, cell in enumerate(row):
        word = PARENTHESIS.sub("", _squeeze(cell)).lower()
        for role, words in ROLE_WORDS.items():
            if role not in roles and word in words:
                roles[role] = index
    if "task" not in roles or "period" not in roles:
        return None
    return roles


#------------------------------------------------------------------
# 표에서 머리행 찾기. 머리행이 두 줄이면(위 칸이 합쳐진 표) 두 줄의 역할을 합쳐서 본다.
# -out: roles:dict|None, first_row:int = 내용이 시작하는 줄 번호
#------------------------------------------------------------------
def find_header(rows:list):
    header_limit = min(len(rows), MAX_HEADER_ROWS)
    for index in range(header_limit):
        roles = header_roles(rows[index])
        if roles is not None:
            return roles, index + 1
    for index in range(header_limit - 1):
        upper, lower = rows[index], rows[index + 1]
        merged:list = []
        for column in range(max(len(upper), len(lower))):
            lower_cell = lower[column] if column < len(lower) else ""
            upper_cell = upper[column] if column < len(upper) else ""
            merged.append(lower_cell if _squeeze(lower_cell) else upper_cell)
        roles = header_roles(merged)
        if roles is not None:
            return roles, index + 2
    return None, 0


def _cell(row:list, roles:dict, role:str) -> str:
    index = roles.get(role)
    if index is None or index >= len(row):
        return ""
    return _tidy(row[index])


#------------------------------------------------------------------
# 머리행이 없는 표가 앞 표의 이어짐인지 (열 수가 같고, 보존기간 열이 절반 넘게 읽힘)
#------------------------------------------------------------------
def _is_continued(rows:list, roles:dict, column_count:int, allowed_periods:list) -> bool:
    if max(len(row) for row in rows) != column_count:
        return False
    readable_count = 0
    for row in rows:
        period, _ = read_period(text=_cell(row, roles, "period"), allowed_periods=allowed_periods)
        if period:
            readable_count += 1
    return readable_count >= len(rows) * MIN_CONTINUED_RATIO


#------------------------------------------------------------------
# 문서(파서 결과) → 기준표 행 목록
# -in : doc:dict = parse_document() 결과, allowed_periods · dispositions:list
# -out: rows:list[RetentionRow], stats:dict = {tables, skipped_tables, skipped_rows, inherited, unread, columns}
#------------------------------------------------------------------
def read_rows(doc:dict, allowed_periods:list, dispositions:list):
    result:list = []
    unread_rows:list = []
    stats = {"tables": 0, "skipped_tables": 0, "skipped_rows": 0, "inherited": 0, "unread": 0, "columns": []}
    roles, column_count = None, 0
    for block_index, block in enumerate(doc.get("blocks") or []):
        # 1) 표가 아닌 글 : 보존기간처럼 보이는 줄만 남겨 둠 (표가 글로 풀려 나온 쪽)
        if block.get("type") != "table":
            for line_index, line in enumerate(str(block.get("text") or "").split("\n")):
                if PERIOD_TOKEN.search(line):
                    unread_rows.append(RetentionRow(name=_tidy(line), source_period="", note="표로 읽히지 않은 줄 — 원문을 보고 채우거나 비워 두세요",
                                                    page=block.get("page"), block=block_index, row=line_index, is_unread=True))
            continue

        # 2) 머리행 찾기 (없으면 앞 표의 이어짐인지)
        table_rows = block.get("rows") or []
        if not table_rows:
            stats["skipped_tables"] += 1
            continue
        found_roles, first_row = find_header(rows=table_rows)
        if found_roles is not None:
            roles, column_count = found_roles, max(len(row) for row in table_rows)
        elif roles is None or not _is_continued(rows=table_rows, roles=roles, column_count=column_count, allowed_periods=allowed_periods):
            stats["skipped_tables"] += 1
            continue
        stats["tables"] += 1
        stats["columns"] = sorted(roles)

        # 3) 내용 줄 읽기
        last_row = None
        for row_index in range(first_row, len(table_rows)):
            cells = table_rows[row_index]
            if header_roles(cells) is not None:
                continue                                          # 쪽마다 되풀이된 머리행
            name = _cell(cells, roles, "task")
            source_period = _cell(cells, roles, "period")
            if not name and not source_period:
                stats["skipped_rows"] += 1                        # 상위 업무(대기능 · 중기능) 제목 줄이나 빈 줄
                continue
            period, note = read_period(text=source_period, allowed_periods=allowed_periods)
            notes = [note] if note else []
            code = _cell(cells, roles, "code")
            if not name and last_row is not None:
                name = last_row.name                              # 세로로 합쳐진 칸 : 이름만 이어받고, 기간은 이어받지 않음
                code = code or last_row.code
                stats["inherited"] += 1
                notes.append("업무 이름이 비어 있어 위 줄 이름을 이어받음")
            source_disposition = _cell(cells, roles, "disposition")
            disposition = source_disposition if source_disposition in dispositions else ""
            if source_disposition and not disposition:
                notes.append(f"허용 값이 아닌 처리: {source_disposition}")
            last_row = RetentionRow(name=name, source_period=source_period, period=period, code=code, disposition=disposition,
                                    dept=_cell(cells, roles, "dept"), description=_cell(cells, roles, "description"),
                                    reason=_cell(cells, roles, "reason"), note=" · ".join(notes), page=block.get("page"),
                                    block=block_index, row=row_index)
            result.append(last_row)

    # 4) 기준표가 있는 문서일 때만 글 줄을 검토표에 남김
    if result:
        stats["unread"] = len(unread_rows)
        result.extend(unread_rows)
    for index, row in enumerate(result, start=1):
        row.cid = f"r{index:05d}"
    return result, stats


#------------------------------------------------------------------
# 처리(이관 · 폐기)를 원칙으로 채움. 원문에 처리가 있는 줄은 그대로 둔다.
#   => archive30 : 30년 · 준영구 · 영구 = 이관, 그 밖 = 폐기
#------------------------------------------------------------------
def apply_disposition_rule(rows:list, rule:str) -> int:
    if not rule:
        return 0
    if rule != "archive30":
        raise ReviewError(f"처리 원칙 '{rule}' 을 모릅니다 (archive30)")
    filled_count = 0
    for row in rows:
        if row.disposition or not row.period:
            continue
        row.disposition = "이관" if row.period in LONG_PERIODS else "폐기"
        row.note = " · ".join(part for part in (row.note, "처리는 원칙(archive30)으로 채움") if part)
        filled_count += 1
    return filled_count


#------------------------------------------------------------------
# 행마다 상태를 붙인다. 같은 업무(코드가 있으면 코드, 없으면 이름)의 기간 · 처리가 다르면 모두 conflict
#------------------------------------------------------------------
def mark_status(rows:list):
    groups:dict = defaultdict(list)
    for row in rows:
        if not row.is_unread:
            groups[("code", row.code) if row.code else ("name", _squeeze(row.name))].append(row)
    conflict_ids:set = set()
    for members in groups.values():
        values = {(row.period or row.source_period, row.disposition) for row in members}
        if len(values) > 1:
            conflict_ids.update(id(row) for row in members)
    for row in rows:
        row.status = []
        if row.is_unread:
            row.status = [STATUS_UNREAD]
            continue
        if id(row) in conflict_ids:
            row.status.append(STATUS_CONFLICT)
        if not row.period:
            row.status.append(STATUS_BAD_PERIOD)
        if not row.code:
            row.status.append(STATUS_NEED_KEY)
        if row.period and not row.disposition:
            row.status.append(STATUS_NEED_DISPOSITION)
        if not row.status:
            row.status = [STATUS_OK]


#------------------------------------------------------------------
# 바로 쓸 수 있는 행(ok) → BY_CODE
#------------------------------------------------------------------
def draft_rules(rows:list) -> dict:
    by_code:dict = {}
    for row in rows:
        if row.status == [STATUS_OK]:
            by_code.setdefault(row.code, {"period": row.period, "disposition": row.disposition, "name": row.name,
                                          "source_span": {"page": row.page, "block": row.block, "row": row.row, "text_sha256": row.text_sha256()}})
    return {"BY_CODE": by_code, "BY_DC_ID": {}, "BY_FOLDER": []}


#------------------------------------------------------------------
# 규칙 YAML 글 만들기
# -in : head_lines:list = 머리 주석, source:dict = {name, edition, …} (GET /policy/retention 의 header 로 보임)
#------------------------------------------------------------------
def render_yaml(head_lines:list, source:dict, rules:dict) -> str:
    lines = ["#" + "-" * 70]
    for line in head_lines:
        lines.append("# " + _tidy(line))                          # 파일 이름의 줄바꿈으로 주석을 벗어나지 않게
    lines.append("#" + "-" * 70)
    body = {"SOURCE": source}
    body.update(rules)
    return "\n".join(lines) + "\n" + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, default_flow_style=None, width=10000)


#------------------------------------------------------------------
# 서버가 쓰는 로더로 검사. 규칙이 한 줄이라도 버려지면 통과시키지 않는다.
# -out: error:str = '' 이면 통과
#------------------------------------------------------------------
def check_with_loader(yaml_text:str, allowed_periods:list, dispositions:list) -> str:
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "check.yaml")
        with open(path, "w", encoding="utf-8") as check_file:
            check_file.write(yaml_text)
        table, warnings, error = load_retention_rules(path=path, allowed_periods=allowed_periods, dispositions=dispositions)
    if error:
        return error
    expected = yaml.safe_load(yaml_text)
    expected_counts = {"code": len(expected["BY_CODE"]), "dc_id": len(expected["BY_DC_ID"]), "folder": len(expected["BY_FOLDER"])}
    if table.rule_counts() != expected_counts:
        return f"로더가 버린 규칙이 있습니다: {warnings[:3]}"
    return ""


#------------------------------------------------------------------
# 검토표 쓰기 / 읽기
#------------------------------------------------------------------
def write_review(path:str, rows:list, draft_sha256:str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "x", encoding="utf-8-sig", newline="") as review_file:      # utf-8-sig : 엑셀에서 한글이 깨지지 않게
        write_review_rows(review_file=review_file, rows=review_rows(rows=rows, draft_sha256=draft_sha256))


#------------------------------------------------------------------
# 검토표 줄 목록  [bong][2026-12-29] MD-047 : 웹 화면도 같은 줄을 쓰도록 write_review 에서 나눔
# -out: rows:list = [{REVIEW_COLUMNS 의 값}, …]
#------------------------------------------------------------------
def review_rows(rows:list, draft_sha256:str) -> list:
    result:list = []
    for row in rows:
        result.append({"action": "", "status": " ".join(row.status), "business_code": row.code, "dc_id": "", "folder": "", "name": row.name,
                       "period": row.period, "disposition": row.disposition, "note": row.note, "source_period": row.source_period,
                       "dept": row.dept, "description": row.description, "reason": row.reason, "cid": row.cid, "page": row.page,
                       "block": row.block, "row": row.row, "origin_sha12": origin_sha12(code=row.code, period=row.period),
                       "text_sha256": row.text_sha256(), "draft_sha12": draft_sha256[:12]})
    return result


# 검토표 줄들을 열린 파일에 쓴다 (엑셀 수식으로 읽힐 글은 앞에 ' 를 붙임)
def write_review_rows(review_file, rows:list):
    table_writer = csv.DictWriter(review_file, fieldnames=REVIEW_COLUMNS, extrasaction="ignore")
    table_writer.writeheader()
    for row in rows:
        table_writer.writerow({key: escape_cell(value) for key, value in row.items()})


def read_review(path:str) -> list:
    try:
        with open(path, encoding="utf-8-sig", newline="") as review_file:
            rows = list(csv.DictReader(review_file))
    except UnicodeDecodeError:
        raise ReviewError("검토표 글자가 UTF-8 이 아닙니다. 엑셀에서 'CSV UTF-8(쉼표로 분리)' 로 다시 저장하세요")
    if not rows or any(column not in rows[0] for column in REVIEW_COLUMNS):
        raise ReviewError("보존기간 검토표 형식이 아닙니다 (빠진 칸이 있음)")
    return [{key: unescape_cell(value) for key, value in row.items() if key} for row in rows]


#------------------------------------------------------------------
# 문제 줄 목록을 짧은 오류로
#------------------------------------------------------------------
def _raise_if_any(problems:list):
    if problems:
        more = f" (그 밖에 {len(problems) - 5}건)" if len(problems) > 5 else ""
        raise ReviewError("검토표를 고쳐 주세요 — " + " / ".join(problems[:5]) + more)


#------------------------------------------------------------------
# 검토표 → 승인본 규칙
#   => 키(코드 · dc_id · 폴더)가 하나라도 있는 줄만 규칙이 됨. 키가 없는 줄은 세기만 함
#   => 키가 있는데 기간 · 처리가 틀렸거나, 같은 키에 값이 다르면 멈춤 (조용히 빼지 않음)
# -out: rules:dict, counts:dict = {rules, dropped, no_key, changed}, changed_lines:list = 원문 값과 달라진 줄 번호
#------------------------------------------------------------------
def approved_rules(rows:list, draft_sha256:str, allowed_periods:list, dispositions:list):
    counts = {"rules": 0, "dropped": 0, "no_key": 0, "changed": 0}
    changed_lines:list = []
    problems:list = []
    found:dict = {}                                               # (종류, 키) → (규칙, 줄 번호)
    for line_number, row in enumerate(rows, start=2):
        # 1) 이 초안의 검토표인지, action 이 맞는지
        if row["draft_sha12"] != draft_sha256[:12]:
            raise ReviewError(f"검토표 {line_number}번째 줄이 이 초안의 것이 아닙니다 (draft_sha12 가 다름)")
        action = row["action"].strip().lower()
        if action not in ("", "drop"):
            raise ReviewError(f"검토표 {line_number}번째 줄의 action '{row['action']}' 을 모릅니다 (비우거나 drop)")
        if action == "drop":
            counts["dropped"] += 1
            continue

        # 2) 업무와 이을 키
        code, dc_id, folder = row["business_code"].strip(), row["dc_id"].strip(), row["folder"].strip()
        keys:list = []
        if code:
            keys.append(("code", code))
        if dc_id:
            keys.append(("dc_id", dc_id))
        if folder:
            folder = normalize_folder(folder)
            if not folder.strip("/"):
                problems.append(f"{line_number}줄 folder 가 전체('/')를 가리킴")
                continue
            keys.append(("folder", folder))
        if not keys:
            counts["no_key"] += 1
            continue

        # 3) 값 검사
        period = normalize_period(row["period"])
        disposition = row["disposition"].strip()
        if period not in allowed_periods:
            problems.append(f"{line_number}줄 보존기간 '{row['period']}' 이 허용 값이 아님")
            continue
        if disposition not in dispositions:
            problems.append(f"{line_number}줄 처리 '{disposition}' 가 {' · '.join(dispositions)} 가 아님")
            continue
        if origin_sha12(code=code, period=period) != row["origin_sha12"]:
            counts["changed"] += 1
            changed_lines.append(line_number)
        rule = {"period": period, "disposition": disposition, "name": row["name"].strip(),
                "source_span": {"page": _to_int(row["page"]), "block": _to_int(row["block"]), "row": _to_int(row["row"]), "text_sha256": row["text_sha256"]}}

        # 4) 같은 키가 또 나오면 값이 같을 때만 허용
        for key in keys:
            if key in found:
                other_rule, other_line = found[key]
                if (other_rule["period"], other_rule["disposition"]) != (period, disposition):
                    problems.append(f"{other_line}줄과 {line_number}줄이 같은 {key[0]} '{key[1]}' 인데 값이 다름")
                continue
            found[key] = (rule, line_number)
    _raise_if_any(problems)
    if not found:
        raise ReviewError("규칙으로 만들 줄이 없습니다. business_code · dc_id · folder 가운데 하나를 채워 주세요")

    # 5) 종류별로 나누기
    rules = {"BY_CODE": {}, "BY_DC_ID": {}, "BY_FOLDER": []}
    for (kind, key), (rule, _) in found.items():
        if kind == "code":
            rules["BY_CODE"][key] = dict(rule)
        elif kind == "dc_id":
            rules["BY_DC_ID"][key] = dict(rule)
        else:
            rules["BY_FOLDER"].append({"prefix": key, **rule})
    counts["rules"] = len(found)
    return rules, counts, changed_lines


def _to_int(text:str):
    return int(text) if str(text).strip().isdigit() else None


#######################################################################################################
# 지난 판과 새 판 비교 (FR-007)
#######################################################################################################

#------------------------------------------------------------------
# 비교에 쓸 줄 목록  → [{code, name, name_key, dept, period, is_ending}, …]
# -in : path = 검토표(csv) 또는 승인본 규칙(yaml)
#------------------------------------------------------------------
def load_for_compare(path:str) -> list:
    entries:list = []

    def add(code:str, name:str, dept:str, period:str):
        entries.append(_compare_entry(code=code, name=name, dept=dept, period=period))

    if path.endswith((".yaml", ".yml")):
        with open(path, encoding="utf-8") as rule_file:
            data = yaml.safe_load(rule_file) or {}
        seen:set = set()
        groups = [("code", key, rule) for key, rule in (data.get("BY_CODE") or {}).items()]
        groups += [("dc_id", key, rule) for key, rule in (data.get("BY_DC_ID") or {}).items()]
        groups += [("folder", rule.get("prefix"), rule) for rule in (data.get("BY_FOLDER") or [])]
        for kind, key, rule in groups:
            origin = (rule.get("source_span") or {}).get("text_sha256") or (kind, key)
            if origin in seen:
                continue                                          # 한 줄이 코드 · 폴더 두 곳에 들어간 것
            seen.add(origin)
            add(code=str(key) if kind == "code" else "", name=str(rule.get("name") or ""), dept="", period=rule.get("period"))
        return entries
    return entries_of_rows(read_review(path))


# 검토표 줄 → 비교에 쓸 줄  [bong][2026-12-29] MD-047 : 웹 화면은 파일 없이 줄 목록을 바로 줌
def entries_of_rows(rows:list) -> list:
    entries:list = []
    for row in rows:
        if row["action"].strip().lower() == "drop" or row["status"] == STATUS_UNREAD:
            continue
        entries.append(_compare_entry(code=row["business_code"].strip(), name=row["name"], dept=row["dept"], period=row["period"]))
    return entries


def _compare_entry(code:str, name:str, dept:str, period:str) -> dict:
    return {"code": code, "name": name, "name_key": _name_key(name), "dept": _squeeze(dept),
            "period": normalize_period(period), "is_ending": ENDING_MARK.search(name) is not None}


#------------------------------------------------------------------
# 이름 비교용 열쇠 : '(종료예정)' 표시와 띄어쓰기 · 기호를 뺌 ('교육.보급' == '교육·보급')
#------------------------------------------------------------------
def _name_key(name:str) -> str:
    plain_name = ENDING_MARK.sub("", name)
    return re.sub(r"[\W_]+", "", plain_name) or _squeeze(plain_name)


def _years(period:str) -> int:
    if period == "영구":
        return 1000
    if period == "준영구":
        return 900                                                # 순서를 견주기 위한 값일 뿐 햇수가 아님
    return int(period[:-1])


#------------------------------------------------------------------
# 두 판 비교
#   => 짝짓기 : 두 판에 모두 코드가 있으면 코드, 아니면 업무 이름('(종료예정)' 표시는 떼고)
#   => 같은 이름이 여럿이면 부서까지 같은 것끼리 먼저 짝지음. 그래도 남으면 고르지 않고 '확인' 으로 낸다
#   => 삭제 · 추가 가운데 이름이 비슷한 짝은 '이름 바뀜?' 줄을 하나 더 냄. 단정하지 않으므로 삭제 · 추가 줄도 그대로 둠
#      (2026-12-23 기상청 2022 → 2025 에서 '청원경찰 관리 30년' → '청원경찰 관리 일반 5년' 이 삭제 · 추가로만 보였음)
# -out: changes:list = [{kind, name, old_name, old_period, new_period, dept}, …]  짧아짐이 맨 위
#------------------------------------------------------------------
KIND_ORDER:list = ["짧아짐", "이름 바뀜?", "확인", "길어짐", "삭제", "추가", "종료 표시"]
SIMILAR_NAME_RATIO:float = 0.8           # 삭제된 이름과 추가된 이름이 이만큼 비슷하면 '이름 바뀜?' 으로 함께 보여 줌


def compare_editions(old_entries:list, new_entries:list) -> list:
    # 1) 짝지을 열쇠 정하기
    shared_codes = {entry["code"] for entry in old_entries if entry["code"]} & {entry["code"] for entry in new_entries if entry["code"]}

    def group(entries:list) -> dict:
        grouped:dict = defaultdict(list)
        for entry in entries:
            grouped[("code", entry["code"]) if entry["code"] in shared_codes else ("name", entry["name_key"])].append(entry)
        return grouped

    old_groups, new_groups = group(old_entries), group(new_entries)
    changes:list = []

    def report(kind:str, old:Optional[dict], new:Optional[dict]):
        shown = new or old
        changes.append({"kind": kind, "name": shown["name"], "old_name": old["name"] if old else "", "old_period": old["period"] if old else "", "new_period": new["period"] if new else "",
                        "dept": shown["dept"]})

    def compare_pair(old:dict, new:dict):
        if not old["period"] or not new["period"]:
            report("확인", old, new)                              # 한쪽 기간을 못 읽음
        elif old["period"] != new["period"]:
            report("짧아짐" if _years(new["period"]) < _years(old["period"]) else "길어짐", old, new)
        if new["is_ending"] and not old["is_ending"]:
            report("종료 표시", old, new)

    # 2) 묶음마다 비교
    for key in list(old_groups) + [key for key in new_groups if key not in old_groups]:
        old_members, new_members = list(old_groups.get(key, [])), list(new_groups.get(key, []))
        if len(old_members) == 1 and len(new_members) == 1:
            compare_pair(old_members[0], new_members[0])
            continue
        # 2-1) 부서까지 같은 것끼리 짝짓기
        for old in list(old_members):
            same_dept = [new for new in new_members if new["dept"] == old["dept"]]
            if len(same_dept) == 1 and sum(1 for other in old_members if other["dept"] == old["dept"]) == 1:
                compare_pair(old, same_dept[0])
                old_members.remove(old)
                new_members.remove(same_dept[0])
        # 2-2) 기간이 모두 한 값이면 어느 줄과 짝지어도 같으므로 차례로 짝짓고, 남는 줄만 추가 · 삭제로 (종료 표시가 붙은 줄이 먼저 짝)
        if len({entry["period"] for entry in old_members + new_members}) == 1:
            new_members.sort(key=lambda entry: not entry["is_ending"])
            while old_members and new_members:
                compare_pair(old_members.pop(0), new_members.pop(0))
        # 2-3) 남은 것 : 한쪽이 비었으면 추가 · 삭제, 아니면 사람이 확인
        if not old_members or not new_members:
            for old in old_members:
                report("삭제", old, None)
            for new in new_members:
                report("추가", None, new)
        else:
            joined_old = dict(old_members[0], period=" / ".join(sorted(old["period"] for old in old_members)))
            joined_new = dict(new_members[0], period=" / ".join(sorted(new["period"] for new in new_members)))
            report("확인", joined_old, joined_new)

    # 3) 이름만 바뀐 것으로 보이는 짝
    added_by_key = {_name_key(change["name"]): change for change in changes if change["kind"] == "추가"}
    for removed in [change for change in changes if change["kind"] == "삭제"]:
        similar_keys = difflib.get_close_matches(_name_key(removed["name"]), list(added_by_key), n=1, cutoff=SIMILAR_NAME_RATIO)
        if similar_keys:
            added = added_by_key[similar_keys[0]]
            changes.append({"kind": "이름 바뀜?", "name": added["name"], "old_name": removed["name"], "old_period": removed["old_period"],
                            "new_period": added["new_period"], "dept": added["dept"]})
    changes.sort(key=lambda change: KIND_ORDER.index(change["kind"]))
    return changes


#------------------------------------------------------------------
# 비교 결과를 csv 로 (다시 만들 수 있는 파일이라 덮어씀)
#------------------------------------------------------------------
def write_changes(path:str, changes:list):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as change_file:
        table_writer = csv.DictWriter(change_file, fieldnames=["kind", "old_name", "name", "old_period", "new_period", "dept"])
        table_writer.writeheader()
        for change in changes:
            table_writer.writerow({key: escape_cell(value) for key, value in change.items()})


#------------------------------------------------------------------
# 머리 주석
#------------------------------------------------------------------
def draft_head(info:dict, row_count:int, rule_count:int, disposition_rule:str) -> list:
    rule_text = "30년 이상 = 이관, 그 밖 = 폐기 (archive30 — 원문 값이 아님)" if disposition_rule else "원문에 있는 것만"
    return ["MD-032 자동 초안 — 승인 전 (서버가 읽지 않음)",
            f"- 원문 : {info['source_file']} (sha256 {info['source_sha256']})",
            f"- 판 : {info['edition'] or '(적지 않음)'} · 만든 도구 : {TOOL_VERSION} · 모델 : 쓰지 않음",
            f"- 만든 때 : {datetime.now():%Y-%m-%d %H:%M} · 단위과제 {row_count}줄 가운데 바로 쓸 수 있는 규칙 {rule_count}개",
            f"- 처리 : {rule_text}",
            "- 나머지 줄은 검토표에 있음. 고친 뒤 --approve 로 승인"]


def approved_head(draft_name:str, draft_sha256:str, source_line:str, disposition_line:str, counts:dict) -> list:
    return ["보존기간 규칙 (MD-032 초안을 담당자가 검토 · 승인)",
            f"- 승인 일시 : {datetime.now():%Y-%m-%d %H:%M} · 초안 : {draft_name} (초안 sha256 {draft_sha256})",
            f"- 원문 : {source_line}",
            f"- 처리 : {disposition_line}",
            f"- 규칙 {counts['rules']}개 · 키가 없어 뺀 줄 {counts['no_key']} · 지운 줄 {counts['dropped']} · 원문 값을 고친 줄 {counts['changed']}",
            "- 처리(이관 · 폐기)는 권고일 뿐이며 시스템은 파일을 지우거나 옮기지 않음"]


#######################################################################################################
# [bong][2026-12-29] MD-047 초안 · 승인 알맹이 (명령줄 tools/retention_draft.py 와 웹 화면이 함께 씀, 파일은 쓰지 않음)
#######################################################################################################

#------------------------------------------------------------------
# 기준표 문서 → 초안
# -in : doc:dict = 파서 결과, info:dict = {name, edition, source_file, source_sha256}
# -in : periods · dispositions:list = 허용 값
# -option : disposition_rule = 'archive30' (빈 처리를 원칙으로 채움, default='' 안 채움)
# -out: result:dict = {rows, stats, table_rows, filled, rules, yaml_text, error}
#------------------------------------------------------------------
def build_draft(doc:dict, info:dict, periods:list, dispositions:list, disposition_rule:str="") -> dict:
    # 1) 표 읽기 → 처리 원칙 → 상태
    rows, stats = read_rows(doc=doc, allowed_periods=periods, dispositions=dispositions)
    if not rows:
        raise ReviewError("기준표를 찾지 못했습니다 ('단위과제' 와 '보존기간' 열이 있는 표가 없음)")
    filled_count = apply_disposition_rule(rows=rows, rule=disposition_rule)
    mark_status(rows=rows)
    table_rows = [row for row in rows if not row.is_unread]

    # 2) 규칙 YAML → 로더 검사
    rules = draft_rules(rows=rows)
    source = {"name": info["name"], "edition": info["edition"], "file": info["source_file"], "source_sha256": info["source_sha256"],
              "disposition_rule": disposition_rule or "none"}
    head_lines = draft_head(info=info, row_count=len(table_rows), rule_count=len(rules["BY_CODE"]), disposition_rule=disposition_rule)
    yaml_text = render_yaml(head_lines=head_lines, source=source, rules=rules)
    error = check_with_loader(yaml_text=yaml_text, allowed_periods=periods, dispositions=dispositions)
    return {"rows": rows, "stats": stats, "table_rows": table_rows, "filled": filled_count, "rules": rules, "yaml_text": yaml_text, "error": error}


#------------------------------------------------------------------
# 검토표 → 승인본 글
# -in : rows:list = 검토표 줄들, draft_yaml:str = 초안 글, draft_sha256:str = 초안 지문, draft_name:str = 'kma.draft.yaml'
# -option : has_rule_values = 처리 원칙으로 채운 값이 있는지 (default=None → 초안에 적힌 대로)
# -out: result:dict = {yaml_text, rules, counts, changed_lines, error}
#------------------------------------------------------------------
def build_approved(rows:list, draft_yaml:str, draft_sha256:str, draft_name:str, periods:list, dispositions:list, has_rule_values=None) -> dict:
    rules, counts, changed_lines = approved_rules(rows=rows, draft_sha256=draft_sha256, allowed_periods=periods, dispositions=dispositions)
    source = yaml.safe_load(draft_yaml)["SOURCE"]
    if has_rule_values is not None:
        source["disposition_rule"] = "archive30" if has_rule_values else "none"
    source["draft_sha256"] = draft_sha256
    disposition_line = "30년 이상 = 이관, 그 밖 = 폐기 원칙(archive30)으로 채운 값이 있음" if source["disposition_rule"] == "archive30" else "원문 또는 담당자가 적은 값"
    head_lines = approved_head(draft_name=draft_name, draft_sha256=draft_sha256, source_line=f"{source['file']} (sha256 {source['source_sha256']})",
                               disposition_line=disposition_line, counts=counts)
    yaml_text = render_yaml(head_lines=head_lines, source=source, rules=rules)
    return {"yaml_text": yaml_text, "rules": rules, "counts": counts, "changed_lines": changed_lines,
            "error": check_with_loader(yaml_text=yaml_text, allowed_periods=periods, dispositions=dispositions)}


#######################################################################################################
# [bong][2026-12-29] MD-047 빈칸 한꺼번에 채우기 (웹 화면) — 이미 값이 있는 칸은 바꾸지 않는다
#   => rows 는 검토표 줄(dict). 채운 칸은 changes 로 돌려주고, 저장은 부르는 쪽이 한다
#   => 뺀 줄 · 표로 읽히지 않은 글 줄은 건드리지 않는다
#######################################################################################################
KEY_COLUMNS:tuple = ("business_code", "dc_id", "folder")
CODE_NAME_WORDS:tuple = ("업무명", "업무이름", "업무", "이름")            # 업무 코드 표의 머리행 낱말 (기준표 낱말에 더해서 봄)
CODE_CODE_WORDS:tuple = ("코드", "업무코드번호")


def _is_fillable(row:dict) -> bool:
    return row["action"].strip().lower() != "drop" and STATUS_UNREAD not in row["status"].split()


#------------------------------------------------------------------
# 처리 원칙으로 채우기 (30년 · 준영구 · 영구 = 이관, 그 밖 = 폐기). 보존기간을 못 읽은 줄은 그대로
# -out: changes:dict = {줄 자리: {'disposition': '폐기'}}
#------------------------------------------------------------------
def fill_by_rule(rows:list) -> dict:
    changes:dict = {}
    for index, row in enumerate(rows):
        period = normalize_period(row["period"])
        if _is_fillable(row) and period and not row["disposition"].strip():
            changes[index] = {"disposition": "이관" if period in LONG_PERIODS else "폐기"}
    return changes


#------------------------------------------------------------------
# 업무 이름 · 코드가 있는 표에서 짝 뽑기
# -in : tables:list = [[['업무명','코드'], ['예산','A01'], …], …]
# -out: pairs:list = [('예산', 'A01'), …]. 머리행을 못 찾으면 ReviewError
#------------------------------------------------------------------
def read_code_pairs(tables:list) -> list:
    name_words = ROLE_WORDS["task"] + list(CODE_NAME_WORDS)
    code_words = ROLE_WORDS["code"] + list(CODE_CODE_WORDS)
    pairs:list = []
    has_header = False
    for table_rows in tables:
        name_index, code_index = None, None
        for row in table_rows:
            words = [PARENTHESIS.sub("", _squeeze(cell)).lower() for cell in row]
            found_name = next((index for index, word in enumerate(words) if word in name_words), None)
            found_code = next((index for index, word in enumerate(words) if word in code_words), None)
            if found_name is not None and found_code is not None:
                name_index, code_index, has_header = found_name, found_code, True
                continue
            if name_index is None or max(name_index, code_index) >= len(row):
                continue
            name, code = _tidy(row[name_index]), _tidy(row[code_index])
            if name and code:
                pairs.append((name, code))
    if not has_header:
        raise ReviewError("업무 코드 표에서 '업무명' 과 '업무코드' 열을 찾지 못했습니다. 첫 줄에 두 이름을 적어 주세요")
    return pairs


#------------------------------------------------------------------
# 업무 코드 표로 채우기 : 이름이 똑같고, 양쪽에 하나뿐인 줄만
# -out: changes:dict, counts:dict = {filled, ambiguous(여럿과 맞음), missing(코드 표에 없음)}
#------------------------------------------------------------------
def fill_by_codes(rows:list, pairs:list):
    codes_by_name:dict = defaultdict(set)
    for name, code in pairs:
        codes_by_name[_tidy(name)].add(code)
    rows_by_name:dict = defaultdict(list)
    for index, row in enumerate(rows):
        if _is_fillable(row):
            rows_by_name[_tidy(row["name"])].append(index)

    changes:dict = {}
    counts = {"filled": 0, "ambiguous": 0, "missing": 0}
    for name, indexes in rows_by_name.items():
        blank_indexes = [index for index in indexes if not rows[index]["business_code"].strip()]
        codes = codes_by_name.get(name, set())
        if not codes:
            counts["missing"] += len(blank_indexes)
        elif len(codes) > 1 or len(indexes) > 1:
            counts["ambiguous"] += len(blank_indexes)
        elif blank_indexes:
            changes[blank_indexes[0]] = {"business_code": next(iter(codes))}
            counts["filled"] += 1
    return changes, counts


#------------------------------------------------------------------
# 지난 판에서 이어받기 : 업무 이름과 보존기간이 모두 같은 줄만
#   => 같은 이름 · 기간이 여럿이면 부서까지 같고 하나뿐일 때만. 그래도 여럿이면 이어받지 않음
# -in : rows:list = 새 판 줄, old_rows:list = 지난 판 줄
# -out: changes:dict, counts:dict = {filled, ambiguous, different(이름이나 기간이 다름)}
#------------------------------------------------------------------
def fill_by_carry(rows:list, old_rows:list):
    def group(source_rows:list) -> dict:
        grouped:dict = defaultdict(list)
        for index, row in enumerate(source_rows):
            period = normalize_period(row["period"])
            if _is_fillable(row) and period:
                grouped[(_tidy(row["name"]), period)].append(index)
        return grouped

    old_groups, new_groups = group(old_rows), group(rows)
    changes:dict = {}
    counts = {"filled": 0, "ambiguous": 0, "different": 0}
    for key, new_indexes in new_groups.items():
        old_indexes = old_groups.get(key, [])
        if not old_indexes:
            counts["different"] += len(new_indexes)
            continue
        for new_index in new_indexes:
            matched = old_indexes
            if len(old_indexes) > 1 or len(new_indexes) > 1:
                dept = _squeeze(rows[new_index]["dept"])
                same_dept_new = [index for index in new_indexes if _squeeze(rows[index]["dept"]) == dept]
                matched = [index for index in old_indexes if _squeeze(old_rows[index]["dept"]) == dept]
                if len(matched) != 1 or len(same_dept_new) != 1:
                    counts["ambiguous"] += 1
                    continue
            old_row, new_row = old_rows[matched[0]], rows[new_index]
            values:dict = {}
            has_own_key = any(new_row[column].strip() for column in KEY_COLUMNS)
            for column in KEY_COLUMNS + ("disposition",):
                if column in KEY_COLUMNS and has_own_key:
                    continue                                      # 이미 업무를 이은 줄에 다른 키를 섞지 않음
                if old_row[column].strip() and not new_row[column].strip():
                    values[column] = old_row[column].strip()
            if values:
                changes[new_index] = values
                counts["filled"] += 1
    return changes, counts
