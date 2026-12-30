#----------------------------------------------------------------------
# 초안 YAML · 검토표 쓰기, 서버 로더로 검사, 승인 반영 (MD-030 FR-004 ~ FR-009)
# - 초안 : {기관}.draft.yaml → 서버는 이 이름을 읽지 않음. 승인하면 {기관}.yaml 이 새로 생김
# - 검토표(csv) : kind=item(세부항목) 줄과 kind=row(원문 행) 줄. 사람이 고칠 수 있는 칸은 EDITABLE 참고
#----------------------------------------------------------------------

import csv
import hashlib
import os
import tempfile
from datetime import datetime
from typing import List

import yaml   # pip install PyYAML

from src.policy.agency_criteria import load_agency_file
from src.policy.criteria_draft.group import DraftItem, clean_example

TOOL_VERSION:str = "criteria_draft 1"
REVIEW_COLUMNS:List[str] = ["action", "kind", "item_id", "name", "description", "grade", "example", "target_text", "status", "method", "confidence",
                            "group_prob", "numbers", "cid", "page", "block", "row", "article", "dept", "task", "text_sha256", "quote", "draft_sha12"]
# 사람이 고치는 칸 : action(drop) · item 줄의 name · description · grade · row 줄의 item_id · example
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")   # 엑셀이 수식으로 읽는 첫 글자


class ReviewError(Exception):
    """검토표 · 초안에 문제가 있어 진행할 수 없음 (종료 코드 2)"""


#------------------------------------------------------------------
# 엑셀 수식으로 실행되지 않게 앞에 ' 를 붙임 / 읽을 때 뗌
#------------------------------------------------------------------
def escape_cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def unescape_cell(text:str) -> str:
    text = text or ""
    return text[1:] if text.startswith("'") and text[1:].startswith(FORMULA_START) else text


#------------------------------------------------------------------
# 세부항목 목록 → 오버레이 YAML 사전의 ITEMS
#------------------------------------------------------------------
def items_section_of(items:list) -> dict:
    section:dict = {}
    for item in items:
        entry = {"ID": item.item_id, "NAME": item.name}
        if item.description:
            entry["DESCRIPTION"] = item.description
        entry["EXAMPLES"] = list(item.examples)
        if item.grade:
            entry["DEFAULT_GRADE"] = item.grade
        entry["CONFIDENCE"] = item.confidence
        entry["SOURCE_SPAN"] = [candidate.span() for candidate, _ in item.members]
        section.setdefault(str(item.number), []).append(entry)
    return section


#------------------------------------------------------------------
# YAML 글 만들기
# -in : head_lines:list = 머리 주석 줄들, info:dict = {agency, name, source, source_version}, items_section:dict
#------------------------------------------------------------------
def render_yaml(head_lines:list, info:dict, items_section:dict) -> str:
    comment_lines = ["#" + "-" * 70]
    for line in head_lines:
        comment_lines.append("# " + " ".join(str(line).split()))   # 파일 이름의 줄바꿈으로 주석을 벗어나지 않게
    comment_lines.append("#" + "-" * 70)
    body = {"AGENCY": info["agency"], "NAME": info["name"], "SOURCE": info["source"], "SOURCE_VERSION": info["source_version"], "ITEMS": items_section}
    return "\n".join(comment_lines) + "\n" + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, default_flow_style=None, width=10000)


#------------------------------------------------------------------
# 서버가 쓰는 로더로 검사한다. (파일 이름 = 기관 키 규칙 때문에 임시 폴더에 {기관}.yaml 로 두고 읽음)
# -out: error:str = '' 이면 통과
#------------------------------------------------------------------
def check_with_loader(yaml_text:str, agency:str, max_choices:int) -> str:
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, f"{agency}.yaml")
        with open(path, "w", encoding="utf-8") as check_file:
            check_file.write(yaml_text)
        criteria, error = load_agency_file(path=path, max_choices=max_choices)
    if error:
        return error
    if criteria.over_limit_numbers:
        return f"세부항목이 {max_choices - 1}개를 넘는 호가 있습니다: {', '.join(criteria.over_limit_numbers)}호"
    return ""


def read_draft(path:str) -> dict:
    with open(path, encoding="utf-8") as draft_file:
        return yaml.safe_load(draft_file)


def file_sha256(path:str) -> str:
    with open(path, "rb") as target_file:
        return hashlib.sha256(target_file.read()).hexdigest()


#------------------------------------------------------------------
# 새 파일로만 쓴다. (이미 있으면 FileExistsError → 덮어쓰지 않음)
#------------------------------------------------------------------
def write_new(path:str, text:str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "x", encoding="utf-8") as new_file:
        new_file.write(text)


#------------------------------------------------------------------
# 비어 있는 초안 이름 고르기 : busan → busan-2 → busan-3 …
#------------------------------------------------------------------
def free_draft_name(agency:str, out_dir:str, work_dir:str) -> str:
    name = agency
    index = 1
    while os.path.exists(os.path.join(out_dir, f"{name}.draft.yaml")) or os.path.exists(os.path.join(work_dir, f"{name}_review.csv")):
        index += 1
        name = f"{agency}-{index}"
    return name


#------------------------------------------------------------------
# 검토표 쓰기 (모든 원문 행이 남음. 두 호에 걸친 행은 호마다 한 줄)
#------------------------------------------------------------------
def write_review(path:str, items:list, candidates:list, draft_sha256:str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "x", encoding="utf-8-sig", newline="") as review_file:      # utf-8-sig : 엑셀에서 한글이 깨지지 않게
        write_review_rows(review_file=review_file, rows=review_rows(items=items, candidates=candidates, draft_sha256=draft_sha256))


#------------------------------------------------------------------
# 검토표 줄 목록 만들기  [bong][2026-12-29] MD-047 : 웹 화면도 같은 줄을 쓰도록 write_review 에서 나눔
# -out: rows:list = [{REVIEW_COLUMNS 의 일부}, …] (세부항목 줄 다음에 그 항목의 원문 행들, 맨 뒤에 미배정 행)
#------------------------------------------------------------------
def review_rows(items:list, candidates:list, draft_sha256:str) -> list:
    rows:list = []
    draft_sha12 = draft_sha256[:12]
    for item in items:
        rows.append({"kind": "item", "item_id": item.item_id, "name": item.name, "description": item.description, "grade": item.grade,
                     "confidence": item.confidence, "numbers": item.number})
        used_examples = set(item.examples)
        for candidate, probability in item.members:
            example = clean_example(candidate.target_text)
            rows.append(_review_row(candidate=candidate, item_id=item.item_id, probability=probability,
                                    example=example if example in used_examples else ""))
            used_examples.discard(example)
    for candidate in candidates:
        if not candidate.numbers:
            rows.append(_review_row(candidate=candidate, item_id="", probability="", example=clean_example(candidate.target_text)))
    for row in rows:
        row["draft_sha12"] = draft_sha12
    return rows


# 검토표 줄들을 열린 파일에 쓴다 (엑셀 수식으로 읽힐 글은 앞에 ' 를 붙임)
def write_review_rows(review_file, rows:list):
    table_writer = csv.DictWriter(review_file, fieldnames=REVIEW_COLUMNS, restval="", extrasaction="ignore")
    table_writer.writeheader()
    for row in rows:
        table_writer.writerow({key: escape_cell(value) for key, value in row.items()})


def _review_row(candidate, item_id:str, probability, example:str) -> dict:
    return {"kind": "row", "item_id": item_id, "example": example, "target_text": candidate.target_text, "status": candidate.status,
            "method": candidate.method, "confidence": candidate.confidence, "group_prob": probability, "numbers": " ".join(map(str, candidate.numbers)),
            "cid": candidate.cid, "page": candidate.page, "block": candidate.block, "row": candidate.row, "article": candidate.article,
            "dept": candidate.dept, "task": candidate.task, "text_sha256": candidate.text_sha256, "quote": candidate.quote}


def read_review(path:str) -> list:
    # [bong][2026-12-29] MD-047 : 엑셀에서 그냥 'CSV' 로 저장하면 글자가 달라져 읽을 수 없음 → 무엇을 하면 되는지 알림
    try:
        return _read_review(path)
    except UnicodeDecodeError:
        raise ReviewError("검토표 글자가 UTF-8 이 아닙니다. 엑셀에서 'CSV UTF-8(쉼표로 분리)' 로 다시 저장하세요")


def _read_review(path:str) -> list:
    with open(path, encoding="utf-8-sig", newline="") as review_file:
        rows = list(csv.DictReader(review_file))
    if not rows or any(column not in rows[0] for column in ("action", "kind", "item_id", "draft_sha12")):
        raise ReviewError("검토표 형식이 아닙니다 (action · kind · item_id · draft_sha12 칸이 필요)")
    return [{key: unescape_cell(value) for key, value in row.items() if key} for row in rows]


#------------------------------------------------------------------
# 검토표에서 승인본 세부항목을 다시 만든다.
# -in : rows:list = read_review() 결과, draft_sha256:str = 초안 지문 (다른 초안의 검토표를 막음)
# -out: section:dict = 오버레이 ITEMS, counts:dict = {items, rows, dropped}
#------------------------------------------------------------------
def approved_section(rows:list, draft_sha256:str):
    # 1) 검사
    for line_number, row in enumerate(rows, start=2):
        if row["draft_sha12"] != draft_sha256[:12]:
            raise ReviewError(f"검토표 {line_number}번째 줄이 이 초안의 것이 아닙니다 (draft_sha12 가 다름)")
        if row["action"].strip().lower() not in ("", "drop"):
            raise ReviewError(f"검토표 {line_number}번째 줄의 action '{row['action']}' 을 모릅니다 (비우거나 drop)")
        if row["kind"] not in ("item", "row"):
            raise ReviewError(f"검토표 {line_number}번째 줄의 kind '{row['kind']}' 를 모릅니다")

    # 2) 세부항목 줄
    entries:dict = {}
    dropped_items:set = set()
    for row in rows:
        if row["kind"] != "item":
            continue
        if row["action"].strip().lower() == "drop":
            dropped_items.add(row["item_id"])
            continue
        entry = {"ID": row["item_id"], "NAME": row["name"].strip()}
        if row["description"].strip():
            entry["DESCRIPTION"] = row["description"].strip()
        entry["EXAMPLES"] = []
        if row["grade"].strip():
            entry["DEFAULT_GRADE"] = row["grade"].strip().upper()
        entry["SOURCE_SPAN"] = []
        entries[row["item_id"]] = entry

    # 3) 원문 행 줄 (drop · 미배정 · 지운 항목의 행은 뺌)
    counts = {"items": 0, "rows": 0, "dropped": 0}
    for row in rows:
        if row["kind"] != "row":
            continue
        item_id = row["item_id"].strip()
        if row["action"].strip().lower() == "drop" or item_id in dropped_items:
            counts["dropped"] += 1
            continue
        if not item_id:
            continue
        if item_id not in entries:
            raise ReviewError(f"행 {row['cid']} 의 item_id '{item_id}' 인 세부항목이 없습니다")
        span = {"page": _to_int(row["page"]), "block": _to_int(row["block"]), "row": _to_int(row["row"]),
                "text_sha256": row["text_sha256"], "quote": row["quote"]}
        if row["article"]:
            span["article"] = row["article"]
        entries[item_id]["SOURCE_SPAN"].append(span)
        example = row["example"].strip()
        if example and example not in entries[item_id]["EXAMPLES"]:
            entries[item_id]["EXAMPLES"].append(example)
        counts["rows"] += 1

    # 4) 원문 행이 하나도 남지 않은 항목은 뺌
    section:dict = {}
    for item_id, entry in entries.items():
        if entry["SOURCE_SPAN"]:
            section.setdefault(item_id.split("-")[0], []).append(entry)
            counts["items"] += 1
    if not section:
        raise ReviewError("남은 세부항목이 없습니다")
    return section, counts


def _to_int(text:str):
    return int(text) if str(text).strip().isdigit() else None


#------------------------------------------------------------------
# 머리 주석
#------------------------------------------------------------------
def draft_head(info:dict, items:List[DraftItem], model_name:str) -> list:
    return ["MD-030 자동 초안 — 승인 전 (서버가 읽지 않음)",
            f"- 원문 : {info['source_file']} (sha256 {info['source_sha256']})",
            f"- 판 : {info['source_version'] or '(적지 않음)'} · 만든 도구 : {TOOL_VERSION} · 모델 : {model_name or '(쓰지 않음)'}",
            f"- 만든 때 : {datetime.now():%Y-%m-%d %H:%M} · 세부항목 {len(items)}개",
            "- 이름 · 설명은 자동으로 지은 글이라 틀릴 수 있음. 검토표를 고친 뒤 --approve 로 승인"]


def approved_head(info:dict, draft_name:str, draft_sha256:str, counts:dict) -> list:
    return ["기관 비공개 세부기준 (MD-030 초안을 담당자가 검토 · 승인)",
            f"- 승인 일시 : {datetime.now():%Y-%m-%d %H:%M} · 초안 : {draft_name} (초안 sha256 {draft_sha256})",
            f"- 원문 : {info['source_line']}",
            f"- 세부항목 {counts['items']}개 · 원문 행 {counts['rows']}개 · 뺀 행 {counts['dropped']}개"]
