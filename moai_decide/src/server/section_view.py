#----------------------------------------------------------------------
# 구간(문단)별 등급 목록 · 부분공개 가림 사본(txt) (MD-042)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : 서버(src/server/app.py)가 GET /results/{id}/sections · POST /results/{id}/redacted-copy 에서 부른다
# - 출처 : cli_decide/specs/MD-042-section-redacted-copy/spec.md
# - 주의 : 구간 글을 응답 · DB · 로그에 남기지 않는다. 글은 원본을 다시 뽑아 위치로 자르고, 사본 파일에만 쓴다.
#----------------------------------------------------------------------
# 호출 예시
# view = build_sections(row=결과, view_settings=설정, raise_min_p=0.9998)      # 저장된 판정에서 바로 (모델을 부르지 않음)
# spans, notes = redaction_spans(row=결과, view=view, view_settings=설정)
# text = redact_text(text=전체 글, spans=spans, view_settings=설정)
#----------------------------------------------------------------------
# 구간과 '기준 판정' : 저장된 chunks[0] 은 구간이 아니라 앞 1,500자를 한 번에 본 판정이다 (document.baseline_judged).
#   => 목록에는 구간만 담고 기준 판정은 baseline 칸에 따로 둔다.
#   => 기준 판정이 민감한데 그만큼 민감한 구간을 앞부분에서 못 찾았으면, 어디인지 모르므로 사본에서는 그 앞부분을 통째로 가린다.
#----------------------------------------------------------------------

import os
from datetime import datetime
from typing import Optional, Tuple

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_SECTION_VIEW_SETTINGS:dict = {
    "ENABLED": False,
    "REDACT_GRADES": ["C", "S"],                 # 사본에서 가릴 등급
    "INCLUDE_WEAK": True,                        # 문턱에 못 미친 S · C 구간도 가림 (자리표시 뒤에 '(검토)')
    "NEIGHBOR_MIN_P": 0.001,                     # 가린 구간 바로 옆 구간의 1 − P(O) 가 이 값 이상이면 함께 가림 (0 = 늘, 1 보다 크면 끔)
    "PLACEHOLDER_ITEM": "[비공개 {item}호]",
    "PLACEHOLDER_GRADE": "[비공개 {code}등급]",
    "OUTPUT_DIR": "data/section_copy",
    "ALLOW_REJUDGE": True,                       # 끝까지 판정하지 않은 문서를 rejudge_all 로 다시 판정하게 할지
}
GRADE_RANK:dict = {"O": 1, "S": 2, "C": 3}
STATUS_JUDGED, STATUS_WEAK, STATUS_FORM, STATUS_NOT_JUDGED = "judged", "weak", "form_skipped", "not_judged"
ACTION_REDACTED_COPY = "redacted_copy"           # 검토 이력의 동작 이름
WEAK_MARK = "(검토)"
COPY_SUFFIX = "_부분공개사본"
MAX_SAME_NAMES = 1000                            # 같은 이름의 사본 번호 상한


#------------------------------------------------------------------
# 할 수 없는 요청 (app.py 가 HTTP 상태로 바꿈)
#------------------------------------------------------------------
class SectionError(Exception):
    def __init__(self, status:int, code:str, message:str):
        super().__init__(f"{code}: {message}")
        self.status = status


#------------------------------------------------------------------
# settings.yaml SECTION_VIEW 와 기본값을 합치고 검사한다. (켜져 있는데 틀리면 ValueError → 서버가 시작하지 않음)
#------------------------------------------------------------------
def merge_section_settings(settings:dict) -> dict:
    merged = dict(DEFAULT_SECTION_VIEW_SETTINGS)
    for key, value in (settings.get("SECTION_VIEW") or {}).items():
        if value is not None:
            merged[key] = value
    if not merged["ENABLED"]:
        return merged
    grades = merged["REDACT_GRADES"]
    if not isinstance(grades, list) or not grades or not set(grades) <= {"C", "S"}:
        raise ValueError(f"SECTION_VIEW.REDACT_GRADES 는 C · S 목록이어야 합니다: {grades}")
    if "C" not in grades:
        raise ValueError("SECTION_VIEW.REDACT_GRADES 에 C 가 없습니다. S 만 가리면 더 높은 등급이 그대로 나갑니다.")
    neighbor_min_p = merged["NEIGHBOR_MIN_P"]
    if isinstance(neighbor_min_p, bool) or not isinstance(neighbor_min_p, (int, float)) or neighbor_min_p < 0:
        raise ValueError(f"SECTION_VIEW.NEIGHBOR_MIN_P 는 0 이상의 수여야 합니다: {neighbor_min_p}")
    for key, name in (("PLACEHOLDER_ITEM", "{item}"), ("PLACEHOLDER_GRADE", "{code}")):
        if name not in str(merged[key]):
            raise ValueError(f"SECTION_VIEW.{key} 에 {name} 자리가 없습니다: {merged[key]}")
    return merged


#######################################################################################################
# 1) 구간 목록 (US1)
#######################################################################################################

# 구간 하나의 응답 모양
def _section(index:Optional[int], chunk:dict, status:str) -> dict:
    return {"index": index, "start": chunk.get("start"), "end": chunk.get("end"), "page_from": chunk.get("page_from"),
            "page_to": chunk.get("page_to"), "code": chunk.get("code"), "probs": chunk.get("probs"), "status": status,
            "raised": False, "item": None}


#------------------------------------------------------------------
# 이웃한 같은 등급 구간을 묶는다. (서식 제외 구간은 묶음을 끊지 않음)
#------------------------------------------------------------------
def merge_ranges(sections:list) -> list:
    ranges:list = []
    for section in sections:
        if section["status"] == STATUS_FORM:
            continue
        key = section["code"] if section["status"] != STATUS_NOT_JUDGED else None
        if ranges and ranges[-1]["code"] == key:
            last = ranges[-1]
            last["end"] = section["end"]
            last["page_to"] = section["page_to"] if section["page_to"] is not None else last["page_to"]
            last["section_count"] += 1
        else:
            ranges.append({"code": key, "start": section["start"], "end": section["end"], "page_from": section["page_from"],
                           "page_to": section["page_to"], "section_count": 1, "chunk_indexes": []})
        if section["index"] is not None:
            ranges[-1]["chunk_indexes"].append(section["index"])
    return ranges


#------------------------------------------------------------------
# 저장된 결과에서 구간 목록을 만든다. (판정을 다시 하지 않음)
# -in : row:dict = get_result 결과
# -in : raise_min_p:float = 지금 설정의 문턱 (결과에 그때 문턱이 남아 있으면 그것을 씀)
# -out: view:dict = {coverage, coverage_reason, sections, ranges, summary, baseline, …}
#       => 구간 판정 결과가 없으면 SectionError 409
#------------------------------------------------------------------
def build_sections(row:dict, raise_min_p:float) -> dict:
    document = (row.get("processing") or {}).get("document") or {}
    chunks = document.get("chunks") or []
    if row.get("container"):
        raise SectionError(409, "NO_SECTIONS", "압축 · 메일은 구간 목록이 없습니다. 안에 든 문서를 따로 분류하세요.")
    has_baseline = bool(document.get("baseline_judged"))
    if len(chunks) < (2 if has_baseline else 1):
        raise SectionError(409, "NO_SECTIONS", "구간 판정 결과가 없습니다 (짧은 문서이거나 구간 판정을 켜지 않고 분류했습니다).")

    # 1) 판정한 구간
    threshold = float(document.get("raise_min_p", raise_min_p))
    sections:list = []
    for chunk in chunks[1:] if has_baseline else chunks:
        is_strong = threshold <= 0 or round(1.0 - float(chunk["probs"]["open"]), 6) >= threshold
        is_weak = chunk["code"] != "O" and not is_strong
        section = _section(chunk["index"], chunk, STATUS_WEAK if is_weak else STATUS_JUDGED)
        section["raised"] = chunk["code"] != "O" and is_strong
        sections.append(section)

    # 2) 판정하지 않은 구간 : 자리를 남긴 결과면 자리까지, 예전 결과면 개수만큼
    skipped = document.get("skipped_chunks")
    if skipped is None:
        not_judged_count = max(int(document.get("chunk_total") or 0) - len(chunks), 0)
        skipped = [{"status": STATUS_FORM}] * int(document.get("form_chunk_count") or 0) + [{"status": STATUS_NOT_JUDGED}] * not_judged_count
    for chunk in skipped:
        sections.append(_section(None, chunk, chunk["status"]))
    sections.sort(key=lambda section: (section["start"] is None, section["start"] or 0))

    # 3) 끝까지 봤는지 · 요약
    reason = None
    if document.get("stopped_early"):
        reason = "stopped_early"
    elif document.get("truncated"):
        reason = "truncated"
    summary:dict = {"C": 0, "S": 0, "O": 0, STATUS_WEAK: 0, STATUS_FORM: 0, STATUS_NOT_JUDGED: 0}
    for section in sections:
        summary[section["code"] if section["status"] == STATUS_JUDGED else section["status"]] += 1

    baseline = None
    if has_baseline:
        first = chunks[0]
        best_rank = max([GRADE_RANK[section["code"]] for section in sections
                         if section["code"] and section["start"] < first["end"]], default=0)
        baseline = {"code": first["code"], "start": first["start"], "end": first["end"], "probs": first["probs"],
                    "is_located": first["code"] == "O" or best_rank >= GRADE_RANK[first["code"]]}
    return {"coverage": "partial" if reason else "full", "coverage_reason": reason, "document_code": row.get("code"),
            "final_grade": row.get("final_grade") or row.get("code"), "is_manual_grade": bool(row.get("manual_override")),
            "chunk_chars": document.get("chunk_chars"), "sections": sections, "ranges": merge_ranges(sections),
            "summary": summary, "baseline": baseline}


#######################################################################################################
# 2) 원본 확인 · 가림 (US2)
#######################################################################################################

#------------------------------------------------------------------
# 다시 뽑은 글이 판정 때와 같은지 본다. (다르면 같은 위치가 다른 글이라 덜 가릴 수 있음)
#------------------------------------------------------------------
def check_text(text:str, row:dict, view:dict):
    document = row["processing"]["document"]
    expected_chars = (row.get("processing") or {}).get("extracted_text_length")
    last_end = max((section["end"] for section in view["sections"] if section["end"] is not None), default=0)
    is_same = last_end <= len(text) and (document.get("truncated_pages") or expected_chars == len(text))
    if not is_same:
        raise SectionError(409, "SOURCE_CHANGED", "글을 다시 뽑은 결과가 판정 때와 다릅니다 (문서 읽기 프로그램이 바뀌었을 수 있음). 다시 분류하세요.")


# 이 구간을 사본에서 가려야 하는지
def is_redacted(section:dict, view_settings:dict) -> bool:
    if section["status"] == STATUS_WEAK and not view_settings["INCLUDE_WEAK"]:
        return False
    return section["status"] in (STATUS_JUDGED, STATUS_WEAK) and section["code"] in view_settings["REDACT_GRADES"]


#------------------------------------------------------------------
# 가린 구간 바로 앞뒤에서 함께 가릴 구간을 고른다. (서식 제외 구간은 건너뛰고 이웃을 봄)
#   => 민감한 문단이 여러 구간으로 나뉘면 끝 문장 하나만 공개로 나오는 일이 있어, 그 문장이 사본에 남는 것을 막는다
# -out: neighbors:list = [(구간, 이웃한 가린 구간의 등급)]
#------------------------------------------------------------------
def pick_neighbors(sections:list, view_settings:dict) -> list:
    judged = [section for section in sections if section["status"] in (STATUS_JUDGED, STATUS_WEAK)]
    neighbors:list = []
    for index, section in enumerate(judged):
        if is_redacted(section, view_settings) or 1.0 - float(section["probs"]["open"]) < view_settings["NEIGHBOR_MIN_P"]:
            continue
        around = judged[max(index - 1, 0):index] + judged[index + 1:index + 2]
        codes = [other["code"] for other in around if is_redacted(other, view_settings)]
        if codes:
            neighbors.append((section, max(codes, key=GRADE_RANK.get)))
    return neighbors


#------------------------------------------------------------------
# 가릴 자리를 모은다.
# -option : secrets:list = [SecretFinding] 비밀값 (공개 구간에 있어도 가림, MD-044)
# -out: spans:list = [{start, end, code, items, is_weak, label}], redacted_count:int = 가린 구간 수, warnings:list
#       => 겹치거나 빈칸만 사이에 둔 같은 등급은 하나로. 겹쳤는데 등급이 다르면 높은 등급
#------------------------------------------------------------------
def redaction_spans(text:str, view:dict, view_settings:dict, secrets:Optional[list] = None) -> Tuple[list, int, list]:
    warnings:list = []
    raw_spans:list = []
    chosen = [section for section in view["sections"] if is_redacted(section, view_settings)]
    for section in chosen:
        raw_spans.append({"start": section["start"], "end": section["end"], "code": section["code"], "label": "",
                          "items": {section["item"]["top"]} if section["item"] else set(), "is_weak": section["status"] == STATUS_WEAK})
    neighbors = pick_neighbors(view["sections"], view_settings)
    for section, code in neighbors:
        raw_spans.append({"start": section["start"], "end": section["end"], "code": code, "label": "", "items": set(), "is_weak": True})
    if neighbors:
        warnings.append(f"가린 구간 바로 옆에 민감한 신호가 조금 있는 구간 {len(neighbors)}개도 함께 가렸습니다.")
    weak_count = len([section for section in chosen if section["status"] == STATUS_WEAK])
    if weak_count:
        warnings.append(f"확률이 문턱에 못 미친 구간 {weak_count}개도 가렸습니다 ('{WEAK_MARK}' 표시).")

    # 1) 앞부분을 한 번에 본 판정만 민감하면 어디인지 몰라 통째로
    baseline = view["baseline"]
    if baseline and baseline["code"] in view_settings["REDACT_GRADES"]:
        has_equal = any(section["start"] < baseline["end"] and GRADE_RANK[section["code"]] >= GRADE_RANK[baseline["code"]] for section in chosen)
        if not has_equal:
            raw_spans.append({"start": baseline["start"], "end": baseline["end"], "code": baseline["code"], "label": "",
                              "items": set(), "is_weak": True})
            warnings.append(f"앞 {baseline['end']}자는 전체로는 {baseline['code']} 인데 어느 구간인지 찾지 못해 통째로 가렸습니다.")

    # 2) 겹친 것 합치기
    raw_spans.sort(key=lambda span: (span["start"], span["end"]))
    spans:list = []
    for span in raw_spans:
        last = spans[-1] if spans else None
        is_overlapped = last is not None and span["start"] < last["end"]
        is_neighbor = last is not None and span["code"] == last["code"] and not text[last["end"]:span["start"]].strip()
        if not (is_overlapped or is_neighbor):
            spans.append(dict(span))
            continue
        if GRADE_RANK[span["code"]] > GRADE_RANK[last["code"]]:
            last.update(code=span["code"], items=span["items"], is_weak=span["is_weak"])
        elif span["code"] == last["code"]:
            last.update(items=last["items"] | span["items"], is_weak=last["is_weak"] and span["is_weak"])
        last["end"] = max(last["end"], span["end"])

    # 3) 가린 자리 밖에 남은 비밀값
    leftover_count = 0
    for finding in secrets or []:
        is_covered = any(span["start"] <= finding.start and finding.end <= span["end"] for span in spans)
        if not is_covered:
            leftover_count += 1
            spans.append({"start": finding.start, "end": finding.end, "code": "", "label": f"****({finding.label_ko})", "items": set(), "is_weak": False})
    if leftover_count:
        warnings.append(f"공개 구간에 있던 비밀값 {leftover_count}건도 가렸습니다.")
    return sorted(spans, key=lambda span: span["start"]), len(chosen), warnings


# 자리표시 : '[비공개 2호]' · '[비공개 5·6호]' · '[비공개 S등급](검토)'
def placeholder_text(span:dict, view_settings:dict) -> str:
    if span["label"]:
        return span["label"]
    if span["items"]:
        text = str(view_settings["PLACEHOLDER_ITEM"]).replace("{item}", "·".join(sorted(span["items"], key=int)))
    else:
        text = str(view_settings["PLACEHOLDER_GRADE"]).replace("{code}", span["code"])
    return text + (WEAK_MARK if span["is_weak"] else "")


#------------------------------------------------------------------
# 글에서 가릴 자리를 자리표시로 바꾼다. (비밀값 자리가 가린 구간 경계에 걸쳐도 남는 글자가 없게 앞에서부터 붙임)
#------------------------------------------------------------------
def redact_text(text:str, spans:list, view_settings:dict) -> str:
    parts:list = []
    position = 0
    for span in spans:
        parts.append(text[position:max(span["start"], position)])
        parts.append(placeholder_text(span, view_settings))
        position = max(position, span["end"])
    parts.append(text[position:])
    return "".join(parts)


#------------------------------------------------------------------
# 사본을 새 파일로 쓴다. 같은 이름이 있으면 _2, _3 … (덮어쓰지 않음)
# -out: output_path:str
#------------------------------------------------------------------
def write_copy_file(output_dir:str, source_path:str, body:str, policy_version:Optional[str]) -> str:
    os.makedirs(output_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(source_path))[0]
    while len((stem + COPY_SUFFIX + "_1000.txt").encode("utf-8")) > 250:       # 파일 이름 한도(255바이트)를 넘지 않게
        stem = stem[:-1]
    made_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    header = f"[자동 생성 초안 — 담당자 확인 필요] 판정 정책 {policy_version or '모름'} · 만든 시각 {made_at}\n\n"
    for number in range(1, MAX_SAME_NAMES + 1):
        name = f"{stem}{COPY_SUFFIX}{'' if number == 1 else f'_{number}'}.txt"
        output_path = os.path.join(output_dir, name)
        try:
            with open(output_path, "x", encoding="utf-8") as copy_file:         # x : 이미 있으면 (링크여도) 오류
                copy_file.write(header + body)
            return output_path
        except FileExistsError:
            continue
    raise SectionError(409, "TOO_MANY_COPIES", f"같은 이름의 사본이 {MAX_SAME_NAMES}개를 넘었습니다. 출력 폴더를 정리하세요.")
