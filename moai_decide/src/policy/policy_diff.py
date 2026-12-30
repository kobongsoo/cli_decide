#----------------------------------------------------------------------
# 정부 지침 문서 ↔ cso_policy.yaml 차이 찾기 (MD-033)
# - 실행 : tools/policy_diff.py 가 씀 (판정 서버는 이 파일을 읽지 않음)
# - 출처 : specs/MD-033-guideline-policy-diff
#----------------------------------------------------------------------
# 지키는 원칙
#   1) cso_policy.yaml 은 읽기만 한다. 고치는 함수가 이 파일에 없다.
#   2) 차이는 글자 비교로 찾고 모두 내보낸다. 모델은 '뜻이 같은지' 의견만 붙인다.
#   3) 모델이 '같은 뜻' 이라고 해도 숫자 · 부정 · 예외 · 조건 낱말이 다르면 위쪽(확인할 것)에 둔다.
#----------------------------------------------------------------------
# 쓰는 말
#   단위(Unit) : 비교하는 가장 작은 글. 제6호 본문, 제6호 단서, 제6호 가목이 각각 하나
#----------------------------------------------------------------------

import copy
import difflib
import re
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import List, Optional

from src.policy.criteria_draft.llm import ModelError
from src.policy.criteria_draft.segment import document_lines, read_articles

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
KIND_SAME:str = "same"                            # 글자가 같음 (띄어쓰기 · 가운뎃점 · 한자 병기는 무시)
KIND_SAME_MEANING:str = "same_meaning"            # 모델 의견 : 표현만 다름
KIND_CONDITION:str = "condition_differs"          # 모델 의견 : 조건 · 범위가 다름
KIND_DIFFERS:str = "differs"                      # 글자가 다름 (모델을 쓰지 않아 종류를 붙이지 않음)
KIND_MISSING_EXCEPTION:str = "missing_exception"  # 지침의 단서 · 예외가 정책에 없음
KIND_GUIDELINE_ONLY:str = "guideline_only"        # 지침에만 있음
KIND_POLICY_ONLY:str = "policy_only"              # 정책에만 있음
KIND_UNMAPPED:str = "unmapped"                    # 정책 문구와 잇지 못함
KIND_NAMES:dict = OrderedDict([
    (KIND_MISSING_EXCEPTION, "예외가 정책에 없음"), (KIND_GUIDELINE_ONLY, "지침에만 있음"), (KIND_CONDITION, "조건이 다름"),
    (KIND_DIFFERS, "글자가 다름"), (KIND_POLICY_ONLY, "정책에만 있음"), (KIND_UNMAPPED, "정책과 잇지 못함"),
    (KIND_SAME_MEANING, "표현만 다름(모델 의견)"), (KIND_SAME, "같음")])

TARGET_ARTICLE:str = "제9조"                       # 정보공개법 비공개 대상 정보
ITEM_LABEL = re.compile(r"^제9조 제1항 제(\d+)호$")
OPEN_LABEL:str = "제9조 제2항"                      # 기간 경과로 비공개 필요성이 없어진 정보 → 정책의 O
AMENDMENT_NOTE = re.compile(r"<\s*(?:개\s*정|신설|시행일|종전|제목개정)[^<>]*>|\[\s*(?:전문개정|본조신설|제목개정|종전|시행일)[^\[\]]*\]")
OPEN_NOTE = re.compile(r"<\s*(?:(?:개\s*정|신설|시행일|종전|제목개정)[^<>]*)?$|\[\s*(?:전문개정|본조신설|제목개정|종전|시행일)[^\[\]]*$")   # 줄이 바뀌어 닫히지 않은 개정 표시
CLOSE_NOTE = re.compile(r"^[^<>\[\]]{0,80}[>\]]")
CUT_DATE = re.compile(r"\d{4}\.(?:\s*\d{1,2}\.)?\s*$")                          # 줄 끝에서 잘린 날짜 '2020.' · '2020. 12.'
HEADING_LINE = re.compile(r"^\s*(?:제\s*\d+\s*(?:장|절)\s+\S.{0,40}|부\s*칙(?:\s*<.*)?)\s*$")   # '제2장 정보공개 …' · '부 칙 <법률 …>' 한 줄
REMOVED_TEXT = re.compile(r"^삭제\s*(?:<[^<>]*>)?\s*$")
DEFINITION_NOTE = re.compile(r"\(이하\s[^()]*한다\)")                          # '(이하 법인등이라 한다)' 는 낱말 세기에서만 뺌
EXCLUDE_TAIL = re.compile(r"(?:은|는)?\s*제외\s*(?:→\s*O)?\s*$")                # 정책 예외 목록 끝의 '… 은 제외 → O'
DATE_TEXT = re.compile(r"(?<!\d)(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.")               # '2020. 12. 22.' → '2020.12.22.' (날짜의 '12.' 를 호 번호로 나누지 않게)
HANJA_NOTE = re.compile(r"\([\u4e00-\u9fff]+\)")                              # 교정(矯正) 의 한자 병기
MOK_MARK = re.compile(r"(?:(?<=\s)|^)([가나다라마바사아자차카타파하])\.\s")
MOK_ORDER:str = "가나다라마바사아자차카타파하"
TOKEN = re.compile(r"[가-힣]+|[A-Za-z]+|\d+|[<>≤≥%]")
MIN_COVER:float = 0.30                    # 지침의 예외와 정책의 예외가 같은 것을 말한다고 보는 두 글자 겹침 비율
MIN_LINK:float = 0.35                     # 호가 없는 지침 조항을 정책 항목과 잇는 겹침 비율

# 뜻을 바꾸는 낱말 (한쪽에만 있으면 '표현만 다름' 으로 접지 않음)
FLAG_WORDS:dict = OrderedDict([
    ("부정", re.compile(r"아니|않|없|못하|금지|불가")),
    ("예외", re.compile(r"제외|다만|예외|불구하고")),
    ("한정", re.compile(r"한정|한하여|에만|이상|이하|미만|초과|모든|일부")),
    ("정도", re.compile(r"현저|중대|상당|명백|심각|부당|정당")),
])
GRADE_WORDS:dict = {                      # 호가 없는 지침(등급 틀)에서 등급을 알려 주는 말
    "critical": re.compile(r"\bC\s*등급|기밀\s*\(\s*C|Classified|Critical", re.IGNORECASE),
    "secure": re.compile(r"\bS\s*등급|민감\s*\(\s*S|Sensitive|Secure", re.IGNORECASE),
    "open": re.compile(r"\bO\s*등급|공개\s*\(\s*O|\bOpen\b", re.IGNORECASE),
}


@dataclass
class Unit:
    label:str                             # '제9조 제1항 제6호 가목'
    text:str
    page:Optional[int] = None
    block:int = 0
    is_exception:bool = False             # 단서 · 단서 아래의 목


@dataclass
class DiffRow:
    number:str                            # '6' · 'O' · '' (못 이음)
    kind:str
    guideline_label:str = ""
    guideline_text:str = ""
    policy_path:str = ""                  # 'LABELS.secure.ITEMS.6'
    policy_text:str = ""
    guideline_parts:List[str] = field(default_factory=list)   # 지침에만 있는 글자
    policy_parts:List[str] = field(default_factory=list)      # 정책에만 있는 글자
    flags:List[str] = field(default_factory=list)             # 뜻을 바꿀 수 있는 다름
    model_note:str = ""
    actions:List[str] = field(default_factory=list)
    notes:List[str] = field(default_factory=list)
    page:Optional[int] = None
    block:Optional[int] = None

    #------------------------------------------------------------------
    # 사람이 꼭 볼 줄인지 (False 면 아래쪽에 접어 둠 — 지우지는 않음)
    #------------------------------------------------------------------
    def needs_review(self) -> bool:
        if self.kind == KIND_SAME:
            return False
        return self.kind != KIND_SAME_MEANING or bool(self.flags)


#------------------------------------------------------------------
# 비교 전에 다듬기 : 가운뎃점 모양 · 한자 병기 · 따옴표 · 띄어쓰기
#------------------------------------------------------------------
def tidy(text:str) -> str:
    text = re.sub(r"(\d)\.(\d)", r"\1점\2", str(text or ""))      # 1.5 와 15 가 같아 보이지 않게
    text = HANJA_NOTE.sub("", text)
    text = re.sub(r"[ㆍ․⋅・･]", "·", text)
    text = re.sub(r"[“”„\"「」『』]", "", text)
    return " ".join(text.split())


def tokens_of(text:str) -> list:
    return TOKEN.findall(tidy(text))


def _bigrams(text:str) -> set:
    letters = "".join(tokens_of(text))
    return {letters[index:index + 2] for index in range(len(letters) - 1)}


#------------------------------------------------------------------
# 두 글이 얼마나 겹치는지 (짧은 쪽 기준 0~1)
#------------------------------------------------------------------
def overlap(left:str, right:str) -> float:
    left_set, right_set = _bigrams(left), _bigrams(right)
    if not left_set or not right_set:
        return 0.0
    return len(left_set & right_set) / min(len(left_set), len(right_set))


#######################################################################################################
# 1. 지침 문서 → 비교 단위
#######################################################################################################

#------------------------------------------------------------------
# 개정 표시(<개정 2020. 12. 22.> 등)와 장 · 부칙 제목 줄을 비운 문서
#   => 줄 · 블록 번호는 그대로라 원문 위치가 유지됨. 비운 제목은 돌려주어 결과에 밝힘
# -out: (clean:dict, headings:list)
#------------------------------------------------------------------
def _without_notes(doc:dict):
    clean = copy.deepcopy(doc)
    headings:list = []
    state:dict = {"open_note": False, "cut_date": False}        # 앞줄에서 이어지는 개정 표시 · 날짜

    def clean_text(text:str) -> str:
        lines:list = []
        for line in text.split("\n"):
            # PDF 처럼 줄이 바뀐 '<개정 2020.' / '12. 22.>' 와 날짜를 이어서 처리 (다음 줄의 '12.' 를 제12호로 읽지 않게)
            if state["open_note"] and line.strip():
                line = CLOSE_NOTE.sub("", line, count=1)
                state["open_note"] = False
            if state["cut_date"]:
                line = re.sub(r"^\s*(\d{1,2}\.)\s*(\d{1,2}\.)?\s*", lambda match: match.group(1) + (match.group(2) or ""), line)
            state["cut_date"] = CUT_DATE.search(line) is not None
            line = AMENDMENT_NOTE.sub("", line) if not re.match(r"^\s*부\s*칙", line) else line
            if OPEN_NOTE.search(line):
                line = OPEN_NOTE.sub("", line)
                state["open_note"], state["cut_date"] = True, False
            if HEADING_LINE.match(line):
                headings.append(line.strip())
                line = ""
            lines.append(DATE_TEXT.sub(r"\1.\2.\3.", line))
        return "\n".join(lines)

    if clean.get("raw_text"):
        clean["raw_text"] = clean_text(clean["raw_text"])
    if clean.get("blocks"):
        headings.clear()                                 # 블록이 있으면 블록 글만 씀 (raw_text 와 겹쳐 세지 않게)
        state.update({"open_note": False, "cut_date": False})
        for block in clean["blocks"]:
            if block.get("text") and block.get("type") != "table":
                block["text"] = clean_text(block["text"])
    return clean, headings


#------------------------------------------------------------------
# '… 정보. 다만, 다음 각 목은 제외한다. 가. … 나. …' → [본문, (단서), (가목), (나목)]
# -out: parts:list = [(꼬리표, 글, 예외인지), …]
#------------------------------------------------------------------
def split_parts(text:str) -> list:
    # 1) 목 나누기 (가 → 나 → 다 차례가 맞을 때만. 문장 끝 '…다.' 를 목으로 잘못 보지 않게)
    marks:list = []
    for match in MOK_MARK.finditer(text):
        if len(marks) < len(MOK_ORDER) and match.group(1) == MOK_ORDER[len(marks)]:
            marks.append(match)
    head = text[:marks[0].start()].strip() if marks else text.strip()

    # 2) 본문과 단서('다만, …')
    parts:list = []
    proviso = re.search(r"(?:^|(?<=[.\s]))(?:다만|단)\s*,", head)
    has_proviso = proviso is not None and proviso.start() > 0
    main_text = head[:proviso.start()].strip() if has_proviso else head
    parts.append(("", main_text, False))
    if has_proviso:
        parts.append((" 단서", head[proviso.start():].strip(), True))

    # 3) 목
    for index, match in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        parts.append((f" {match.group(1)}목", text[match.end():end].strip(), has_proviso))
    return [part for part in parts if part[1]]


#------------------------------------------------------------------
# 문서 → 단위 목록
#   => 같은 꼬리표가 또 나오면(부칙의 제1조 등) ' (2번째)' 를 붙여 섞이지 않게 함
#   => 조문이 없는 문서는 글 줄 · 표 행을 하나씩 단위로 (어느 줄도 빠뜨리지 않으려고)
# -out: units:list[Unit]
# -out: stats:dict = {format:'article'|'lines', tables:비교하지 않은 표 수, headings:[건너뛴 제목 줄], rest:[조문 앞의 글 · 표 행 단위]}
#       => rest 는 1~8호 틀이 아닌 지침에서만 함께 비교함 (compare_document)
#------------------------------------------------------------------
def units_of(doc:dict):
    clean, headings = _without_notes(doc)
    tables = [(index, block) for index, block in enumerate(clean.get("blocks") or []) if block.get("type") == "table"]
    articles = read_articles(doc=clean)
    units:list = []
    seen:Counter = Counter()
    for candidate in articles:
        is_empty = not candidate.target_text              # 제목만 있고 글이 없는 조
        if is_empty or REMOVED_TEXT.match(candidate.target_text):    # '1. 삭제 <2020. 12. 22.>' 는 없는 호로 봄
            continue
        seen[candidate.article] += 1
        label = candidate.article if seen[candidate.article] == 1 else f"{candidate.article} ({seen[candidate.article]}번째)"
        for suffix, part_text, is_exception in split_parts(candidate.target_text):
            units.append(Unit(label=label + suffix, text=part_text, page=candidate.page, block=candidate.block, is_exception=is_exception))

    # 조문에 들지 않은 글(조문이 없으면 모든 글) · 표 행
    rest:list = []
    first_block = articles[0].block if articles else None
    for block_index, page, line in document_lines(doc=clean):
        if first_block is not None and block_index >= first_block:
            break
        if tokens_of(line):
            rest.append(Unit(label=f"글 {len(rest) + 1}", text=line, page=page, block=block_index))
    for block_index, block in tables:
        for row_index, row in enumerate(block.get("rows") or []):
            row_text = " / ".join(str(cell).strip() for cell in row if str(cell or "").strip())
            if row_text:
                rest.append(Unit(label=f"표 {block_index} {row_index + 1}행", text=row_text, page=block.get("page"), block=block_index))
    if units:
        return units, {"format": "article", "tables": len(tables), "headings": headings, "rest": rest}
    return rest, {"format": "lines", "tables": 0, "headings": headings, "rest": []}


#######################################################################################################
# 2. 정책 문구
#######################################################################################################

#------------------------------------------------------------------
# 정책 항목 글 → 본문 · 예외 조각 · 덧붙인 괄호
#   '… 정보 (단, 법령상 열람 가능, 공표 목적은 제외 → O)' → 본문 '… 정보', 예외 ['법령상 열람 가능', '공표 목적은 제외 → O']
#------------------------------------------------------------------
def split_policy_text(text:str) -> dict:
    exceptions:list = []
    additions:list = []
    exception_text:str = ""
    main_text = text
    for match in re.finditer(r"\(([^()]*)\)", text):
        inner = match.group(1).strip()
        if re.match(r"^(?:단|다만)\s*,", inner):
            pieces = re.sub(r"^(?:단|다만)\s*,\s*", "", inner).split(",")
            exceptions.extend(EXCLUDE_TAIL.sub("", piece).strip() for piece in pieces if piece.strip())
            main_text = main_text.replace(match.group(0), " ")
            exception_text = inner
        elif match.end() == len(text.rstrip()):
            additions.append(inner)                      # 끝에 덧붙인 괄호 '(대량·고위험 개인정보 포함)'
            main_text = main_text.replace(match.group(0), " ")
    return {"main": " ".join(main_text.split()), "exceptions": exceptions, "exception_text": exception_text, "additions": additions}


#------------------------------------------------------------------
# 정책 → 호마다 {grade, path, text, …}
#------------------------------------------------------------------
def policy_items(policy:dict) -> dict:
    items:dict = OrderedDict()
    for grade, label in policy["LABELS"].items():
        for number, text in (label.get("ITEMS") or {}).items():
            items[str(number)] = {"grade": grade, "path": f"LABELS.{grade}.ITEMS.{number}", "text": str(text), **split_policy_text(str(text))}
    return items


#------------------------------------------------------------------
# 정책 파일 주석에서 '사용자 결정' 메모 찾기 (들여 쓴 다음 줄까지)
# -out: memos:list = ['개인정보 경계 (사용자 결정 2026-12-02): 일반 개인정보(6호) → S. …']
#------------------------------------------------------------------
def decision_memos(yaml_text:str) -> list:
    memos:list = []
    is_open = False
    for line in yaml_text.split("\n"):
        if not line.startswith("#"):
            is_open = False
            continue
        body = line.lstrip("#")
        if "사용자 결정" in body:
            memos.append(body.strip(" -"))
            is_open = True
        elif is_open and body.startswith("     "):       # 이어지는 줄은 깊게 들여 씀
            memos[-1] += " " + body.strip()
        else:
            is_open = False
    return memos


#######################################################################################################
# 3. 글자 비교
#######################################################################################################

#------------------------------------------------------------------
# 두 글에서 다른 부분
# -out: left_parts · right_parts:list = 한쪽에만 있는 글자 묶음, flags:list = 뜻을 바꿀 수 있는 다름
#------------------------------------------------------------------
def compare_texts(left:str, right:str):
    left_tokens, right_tokens = tokens_of(left), tokens_of(right)
    left_parts, right_parts = [], []
    flags:list = []
    matcher = difflib.SequenceMatcher(a=left_tokens, b=right_tokens, autojunk=False)
    for tag, left_start, left_end, right_start, right_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        left_piece, right_piece = left_tokens[left_start:left_end], right_tokens[right_start:right_end]
        if left_piece:
            left_parts.append(" ".join(left_piece))
        if right_piece:
            right_parts.append(" ".join(right_piece))
        joiners = {"및", "또는"}
        if (joiners & set(left_piece)) and (joiners & set(right_piece)) and (joiners & set(left_piece)) != (joiners & set(right_piece)):
            flags.append("및/또는")

    # 숫자 · 뜻을 바꾸는 낱말은 글 전체에서 셈
    if Counter(re.findall(r"\d+", tidy(left))) != Counter(re.findall(r"\d+", tidy(right))):
        flags.append("숫자")
    left, right = DEFINITION_NOTE.sub(" ", left), DEFINITION_NOTE.sub(" ", right)
    for name, pattern in FLAG_WORDS.items():
        if Counter(pattern.findall(tidy(left))) != Counter(pattern.findall(tidy(right))):
            flags.append(name)
    return left_parts, right_parts, sorted(set(flags), key=flags.index)


def is_same(left:str, right:str) -> bool:
    left_text = re.sub(r"[\s·,.]", "", tidy(left))
    return left_text == re.sub(r"[\s·,.]", "", tidy(right))


#------------------------------------------------------------------
# 짝 하나 비교 → 줄
#------------------------------------------------------------------
def _pair_row(number:str, unit:Unit, item:dict, policy_text:str) -> DiffRow:
    row = DiffRow(number=number, kind=KIND_SAME, guideline_label=unit.label, guideline_text=unit.text, policy_path=item["path"],
                  policy_text=policy_text, page=unit.page, block=unit.block)
    if not is_same(unit.text, policy_text):
        row.kind = KIND_DIFFERS
        row.guideline_parts, row.policy_parts, row.flags = compare_texts(unit.text, policy_text)
        if not row.guideline_parts and not row.policy_parts:
            row.flags.append("기호")                     # 낱말은 같고 기호만 다름
    return row


#######################################################################################################
# 4. 지침 ↔ 정책
#######################################################################################################

#------------------------------------------------------------------
# 한 호의 단위들과 정책 항목 비교
#------------------------------------------------------------------
def _compare_item(number:str, units:list, item:dict) -> list:
    rows:list = []
    exception_pieces = list(item["exceptions"])
    used_pieces:set = set()
    exceptions = [unit for unit in units if unit.is_exception]
    has_mok = any(unit.label.endswith("목") for unit in exceptions)
    for unit in units:
        # 1) 본문
        if not unit.is_exception:
            rows.append(_pair_row(number=number, unit=unit, item=item, policy_text=item["main"]))
            continue

        # 2) 단서 머리 ('다만, 다음 각 목에 열거한 사항은 제외한다') : 정책 예외 전체와 비교
        if has_mok and unit.label.endswith("단서") and exception_pieces:
            row = _pair_row(number=number, unit=unit, item=item, policy_text=item["exception_text"])
            row.flags = [] if ("제외" in unit.text) == ("제외" in row.policy_text) and not FLAG_WORDS["부정"].search(unit.text) else ["예외"]
            row.notes.append("예외 목록을 여는 문장 — 낱낱의 예외는 아래 목마다 비교")
            rows.append(row)
            continue

        # 3) 예외 하나 : 정책 예외 조각 가운데 가장 많이 겹치는 것과 비교 (정책 한 조각이 지침 여러 목을 묶어 적기도 함)
        scores = [(overlap(unit.text, piece), piece) for piece in exception_pieces]
        best_score, best_piece = max(scores) if scores else (0.0, "")
        if best_score >= MIN_COVER:
            used_pieces.add(best_piece)
            rows.append(_pair_row(number=number, unit=unit, item=item, policy_text=best_piece))
        else:
            rows.append(DiffRow(number=number, kind=KIND_MISSING_EXCEPTION, guideline_label=unit.label, guideline_text=unit.text,
                                policy_path=item["path"], guideline_parts=[tidy(unit.text)], flags=["예외"], page=unit.page, block=unit.block))

    # 4) 정책에만 있는 예외 · 덧붙인 글
    only_policy = [piece for piece in exception_pieces if piece not in used_pieces] + item["additions"]
    for piece in only_policy:
        rows.append(DiffRow(number=number, kind=KIND_POLICY_ONLY, policy_path=item["path"], policy_text=piece, policy_parts=[tidy(piece)]))
    return rows


#------------------------------------------------------------------
# 제9조 제1항 각 호가 정말 비공개 대상 정보인지 (다른 규정의 제9조를 번호만 보고 잇지 않게)
#   => 번호가 같은 정책 항목과 글이 겹치는 호가 절반 이상이어야 함
#------------------------------------------------------------------
def _is_disclosure_law(by_label:dict, items:dict) -> bool:
    checks:list = []
    for label, members in by_label.items():
        found = ITEM_LABEL.match(label)
        if found and found.group(1) in items:
            checks.append(overlap(members[0].text, items[found.group(1)]["main"]) >= MIN_LINK)
    return bool(checks) and sum(checks) * 2 >= len(checks)


#------------------------------------------------------------------
# 지침 단위들 ↔ 정책
# -out: result:dict = {rows, others:[정책과 관계없는 조항 꼬리표], mode:'item'|'grade'}
#------------------------------------------------------------------
def compare_guideline(units:List[Unit], policy:dict, memos:list) -> dict:
    items = policy_items(policy)
    by_label:dict = OrderedDict()
    for unit in units:
        base_label = re.sub(r" (?:단서|[가-하]목)$", "", unit.label)
        by_label.setdefault(base_label, []).append(unit)
    rows:list = []
    others:list = []
    has_items = _is_disclosure_law(by_label=by_label, items=items)

    # 1) 정보공개법처럼 제9조 제1항 각 호가 있는 문서
    if has_items:
        matched:set = set()
        for label, members in by_label.items():
            found = ITEM_LABEL.match(label)
            if found and found.group(1) in items:
                matched.add(found.group(1))
                item_rows = _compare_item(number=found.group(1), units=members, item=items[found.group(1)])
                if overlap(members[0].text, items[found.group(1)]["main"]) < MIN_LINK:
                    item_rows[0].flags.append("짝 의심")
                    item_rows[0].notes.append("번호는 같지만 글이 많이 다름 — 호 번호가 밀렸는지 먼저 확인")
                rows.extend(item_rows)
            elif found:
                rows.extend(DiffRow(number=found.group(1), kind=KIND_GUIDELINE_ONLY, guideline_label=unit.label, guideline_text=unit.text,
                                    guideline_parts=[tidy(unit.text)], page=unit.page, block=unit.block) for unit in members)
            elif label == OPEN_LABEL and "O" in items:
                matched.add("O")
                rows.append(_pair_row(number="O", unit=members[0], item=items["O"], policy_text=items["O"]["main"]))
            elif label.split(" ")[0] == TARGET_ARTICLE or label.startswith(TARGET_ARTICLE + "의"):
                rows.extend(DiffRow(number="", kind=KIND_UNMAPPED, guideline_label=unit.label, guideline_text=unit.text,
                                    page=unit.page, block=unit.block) for unit in members)
            else:
                others.append(label)
        for number, item in items.items():
            if number not in matched:
                rows.append(DiffRow(number=number, kind=KIND_POLICY_ONLY, policy_path=item["path"], policy_text=item["text"], policy_parts=[tidy(item["text"])],
                                    notes=["지침에서 이 호를 찾지 못함 — 삭제됐거나 문서가 잘 읽히지 않은 것"]))

    # 2) 다른 틀(등급)로 적힌 지침 : 조항마다 가장 비슷한 정책 항목을 찾고, 못 찾으면 모두 unmapped
    else:
        for unit in units:
            grades = [grade for grade, pattern in GRADE_WORDS.items() if pattern.search(unit.text)]
            pool = {number: item for number, item in items.items() if number != "O" and (len(grades) != 1 or item["grade"] == grades[0])}
            scores = [(overlap(unit.text, item["main"]), number) for number, item in pool.items()]
            best_score, best_number = max(scores) if scores else (0.0, "")
            if best_score >= MIN_LINK:
                row = _pair_row(number=best_number, unit=unit, item=items[best_number], policy_text=items[best_number]["main"])
                row.notes.append(f"글이 비슷해 이은 것 (겹침 {best_score:.2f}) — 짝이 맞는지 먼저 확인")
            else:
                row = DiffRow(number="", kind=KIND_UNMAPPED, guideline_label=unit.label, guideline_text=unit.text, page=unit.page, block=unit.block)
                if grades:
                    row.notes.append("글에 나온 등급: " + ", ".join(policy["LABELS"][grade]["CODE"] for grade in grades if grade in policy["LABELS"]))
            rows.append(row)

        linked = {row.number for row in rows}
        for number, item in items.items():
            if number not in linked:
                rows.append(DiffRow(number=number, kind=KIND_POLICY_ONLY, policy_path=item["path"], policy_text=item["text"], policy_parts=[tidy(item["text"])],
                                    notes=["지침에서 이 항목과 비슷한 글을 찾지 못함"]))

    # 3) 사용자 결정 메모 (정책에만 있는 글은 잘못이 아니라 우리가 정한 것일 수 있음)
    for row in rows:
        if row.kind == KIND_POLICY_ONLY:
            related = [memo for memo in memos if f"{row.number}호" in memo]
            row.notes.extend(f"정책 파일 메모: {memo}" for memo in related)
    return {"rows": rows, "others": others, "mode": "item" if has_items else "grade"}


#------------------------------------------------------------------
# 문서 하나 비교 : 1~8호 틀이 아니면 조문 앞의 글 · 표 행까지 모두 넣어 다시 비교 (빠뜨리는 줄이 없게)
# -out: result:dict = compare_guideline() 결과, stats 의 tables 는 비교했으면 0 으로 바뀜
#------------------------------------------------------------------
def compare_document(units:List[Unit], stats:dict, policy:dict, memos:list) -> dict:
    result = compare_guideline(units=units, policy=policy, memos=memos)
    if result["mode"] == "grade" and stats["rest"]:
        result = compare_guideline(units=units + stats["rest"], policy=policy, memos=memos)
        stats["tables"] = 0
    return result


#######################################################################################################
# 5. 바꾸면 해야 할 일 (FR-005)
#   => 2026-12-23 코드에서 확인한 쓰임. 프롬프트를 바꾸면 여기도 고칠 것 (tests/test_policy_diff.py 가 쓰임을 확인)
#######################################################################################################
ACTION_NONE:str = "할 일 없음"
ACTION_OPTION:str = "OPTION_TEXT(문서 등급 판정 보기): 학습 문구와 같아야 함 — 재학습 또는 A/B 측정 전에는 바꾸지 말 것"
ACTION_ITEMS:str = "ITEMS(이미지 · 동영상 · CAD 판정, 세부 호수 추정 프롬프트): 바꾸면 아래 '다시 잴 것' 을 실행"
ACTION_RULE:str = "이 호를 말하는 규칙도 함께 볼 것: "
ACTION_NEW:str = "정책에 없는 호 — 등급부터 정해야 함. 넣으면 호 추정 보기 · 등급 대응 설정 · 재학습까지 이어짐"
ACTION_UNLINKED:str = "정책 문구와 이어지지 않음 — 새로 넣을 내용인지 사람이 판단"
USAGE_LINES:list = [
    "**OPTION_TEXT · QUESTION** → 문서 · 텍스트 등급 판정(8082, `src/classifier/llm_classifier.py`)의 보기. 판정 모델이 이 문구로 학습돼 있음. "
    "바꾸려면 학습 사본(`Decide/finetune/cso/cso_policy.yaml`)과 설명글(`policy_loader.GRADE_DESCRIPTIONS`)도 함께 바꾸고 재학습 또는 A/B 측정",
    "**ITEMS** → 이미지 · 동영상 · CAD 직접 판정(`src/classifier/vlm_classifier.py`)과 세부 호수 추정(`src/classifier/item_estimator.py`). "
    "문서 등급 판정(8082)에는 들어가지 않음. 다시 잴 것: 동영상 `tools/video_method_eval.py` · 세부항목 `tools/agency_criteria_eval.py` · 이미지와 CAD 표본",
    "**RULES** → 이미지 · 동영상 · CAD 판정과 호 추정. **IMAGE_RULES** → 이미지 · 동영상 판정. **CAD_RULES** → CAD 판정",
    "어느 문구든 바꾸면 `cso_policy` 지문이 바뀌어 재분류 대상(MD-006)이 생기고, 서버를 다시 시작하거나 정책을 다시 읽어야 함",
]


OPTION_ALIASES:dict = {"국가안보": "국가안전보장", "영업비밀": "영업상 비밀"}      # OPTION_TEXT 의 줄임말 : 원문 낱말
COMMON_OPTION_WORDS:tuple = ("정보", "과정", "관한", "우려", "공개", "해당", "사유")


#------------------------------------------------------------------
# OPTION_TEXT 에 있는 낱말 가운데 지침과 정책 어느 한쪽에만 있는 것 (양쪽에 다 있으면 문구가 바뀐 것이 아님)
#------------------------------------------------------------------
def related_option_words(row:DiffRow, option_text:str) -> list:
    guideline_text, policy_text = tidy(row.guideline_text), tidy(row.policy_text)
    found:list = []
    for option_word in tokens_of(option_text):
        if len(option_word) < 2 or option_word in COMMON_OPTION_WORDS or option_word in found:
            continue
        names = [option_word, OPTION_ALIASES.get(option_word, option_word)]
        in_guideline = any(name in guideline_text for name in names)
        in_policy = any(name in policy_text for name in names)
        if in_guideline != in_policy:
            found.append(option_word)
    return found


def add_actions(rows:list, policy:dict):
    items = policy_items(policy)
    for row in rows:
        if row.kind == KIND_SAME:
            row.actions = [ACTION_NONE]
            continue
        if row.number not in items:
            row.actions = [ACTION_NEW] if row.kind == KIND_GUIDELINE_ONLY else [ACTION_UNLINKED]
            continue
        label = policy["LABELS"][items[row.number]["grade"]]
        row.actions = [ACTION_ITEMS]
        words = related_option_words(row=row, option_text=str(label.get("OPTION_TEXT") or ""))
        if words:
            row.actions.insert(0, f"{ACTION_OPTION} (관련 낱말: {', '.join(words)})")
        rule_places:list = []
        if row.number != "O":
            for key in ("RULES", "IMAGE_RULES", "CAD_RULES"):
                hits = [str(index + 1) for index, rule in enumerate(policy.get(key) or [])
                        if re.search(rf"(?<![\d~]){row.number}호", str(rule))]          # '1~8호' 같은 범위는 뺌
                if hits:
                    rule_places.append(f"{key} {', '.join(hits)}번째")
        if rule_places:
            row.actions.append(ACTION_RULE + " · ".join(rule_places))


#######################################################################################################
# 6. 모델 의견 (종류만)
#######################################################################################################
MODEL_QUESTION:str = ("아래 두 글은 같은 비공개 기준을 적은 것이다. 하나는 정부 지침 원문이고 하나는 우리 정책의 요약이다. "
                      "적용 대상 · 범위 · 조건 · 예외 · 정도가 달라져 어떤 문서의 공개 여부가 바뀔 수 있으면 2, 표현만 줄이거나 바꿔 뜻이 같으면 1 을 고르라.")


def label_with_model(rows:list, model) -> int:
    asked_count = 0
    for row in rows:
        if row.kind != KIND_DIFFERS:
            continue
        prompt = (f"{MODEL_QUESTION}\n\n[지침] {tidy(row.guideline_text)[:1500]}\n[정책] {tidy(row.policy_text)[:1500]}\n\n"
                  "1: 표현만 다름\n2: 조건이나 범위가 다름\n\nAnswer with one number:")
        number, probability = model.choose_number(prompt=prompt, numbers=["1", "2"])
        row.kind = KIND_SAME_MEANING if number == "1" else KIND_CONDITION
        row.model_note = f"{KIND_NAMES[row.kind].replace('(모델 의견)', '')} {probability:.2f}"
        asked_count += 1
    return asked_count


#######################################################################################################
# 7. 지침 지난 판 ↔ 새 판 (US3)
#######################################################################################################

#------------------------------------------------------------------
# 바뀐 조항만
#   => 글이 똑같은데 번호만 밀린 것은 '번호 바뀜' 으로 따로 냄 (중간에 호가 끼어들면 뒤가 모두 바뀐 것처럼 보이지 않게)
# -out: changes:list = [{kind:'변경'|'추가'|'삭제'|'번호 바뀜', label, old_label, old_text, new_text, old_parts, new_parts, flags, links}, …]
#------------------------------------------------------------------
def compare_editions(old_units:List[Unit], new_units:List[Unit], policy:dict) -> list:
    old_by_label = OrderedDict((unit.label, unit) for unit in old_units)
    new_by_label = OrderedDict((unit.label, unit) for unit in new_units)

    # 1) 글이 똑같은 것은 뺌 (띄어쓰기 · 가운뎃점만 다른 것 포함)
    old_left = [unit for unit in old_units if unit.label not in new_by_label or not is_same(unit.text, new_by_label[unit.label].text)]
    new_left = [unit for unit in new_units if unit.label not in old_by_label or not is_same(unit.text, old_by_label[unit.label].text)]

    # 2) 번호만 바뀐 것
    changes:list = []
    for old in list(old_left):
        moved = next((new for new in new_left if is_same(old.text, new.text)), None)
        if moved is not None:
            changes.append(_change(kind="번호 바뀜", old=old, new=moved))
            old_left.remove(old)
            new_left.remove(moved)

    # 3) 같은 번호끼리 변경, 나머지는 삭제 · 추가. 번호가 바뀐 자리에 들어온 전혀 다른 글도 '변경' 으로 두면 둘 다 보임
    new_left_by_label = {unit.label: unit for unit in new_left}
    for old in old_left:
        new = new_left_by_label.pop(old.label, None)
        changes.append(_change(kind="변경" if new else "삭제", old=old, new=new))
    changes.extend(_change(kind="추가", old=None, new=unit) for unit in new_left_by_label.values())

    # 4) 정책과 잇기
    items = policy_items(policy)
    for change in changes:
        change["links"] = _policy_links(label=change["old_label"], items=items) or _policy_links(label=change["label"], items=items)
    order = {unit.label: index for index, unit in enumerate(new_units)}
    changes.sort(key=lambda change: (not change["links"], change["kind"] == "번호 바뀜", order.get(change["label"], len(order))))
    return changes


def _change(kind:str, old:Optional[Unit], new:Optional[Unit]) -> dict:
    old_text, new_text = old.text if old else "", new.text if new else ""
    old_parts, new_parts, flags = compare_texts(old_text, new_text)
    return {"kind": kind, "label": new.label if new else old.label, "old_label": old.label if old else "", "old_text": old_text, "new_text": new_text,
            "old_parts": old_parts, "new_parts": new_parts, "flags": flags}


def _policy_links(label:str, items:dict) -> list:
    base_label = re.sub(r" (?:단서|[가-하]목)$", "", label)
    found = ITEM_LABEL.match(base_label)
    if found:
        number = found.group(1)
        if number not in items:
            return [f"정책에 없는 호(제{number}호)"]
        return [items[number]["path"], f"LABELS.{items[number]['grade']}.OPTION_TEXT"]
    if base_label == OPEN_LABEL and "O" in items:
        return [items["O"]["path"], f"LABELS.{items['O']['grade']}.OPTION_TEXT"]
    if base_label == f"{TARGET_ARTICLE} 제1항":
        return ["LABELS 전체 (각 호를 여는 문장)"]
    return []


#######################################################################################################
# 8. 결과 글 (마크다운)
#######################################################################################################

def _cell(text:str) -> str:
    text = " ".join(str(text or "").split())
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|").replace("`", "'")


def _parts(name:str, parts:list) -> str:
    return f"<br>{name}: " + " / ".join(f"**{_cell(part)}**" for part in parts) if parts else ""


def _diff_cell(row:DiffRow) -> str:
    text = f"{KIND_NAMES[row.kind]} (`{row.kind}`)"
    if row.flags:
        text += "<br>⚠ " + " · ".join(row.flags)
    if row.kind not in (KIND_MISSING_EXCEPTION, KIND_GUIDELINE_ONLY, KIND_POLICY_ONLY):
        text += _parts("지침에만", row.guideline_parts) + _parts("정책에만", row.policy_parts)
    if row.model_note:
        text += f"<br>모델 의견: {row.model_note}"
    return text + "".join(f"<br>※ {_cell(note)}" for note in row.notes)


def _table(rows:list) -> list:
    lines = ["| 호 | 지침 원문 | 지금 정책 | 차이 | 바꾸면 |", "|---|---|---|---|---|"]
    for row in rows:
        place = f"{row.guideline_label}" + (f" ({row.page}쪽)" if row.page else "")
        guideline = f"**{place}**<br>{_cell(row.guideline_text)}" if row.guideline_label else "(없음)"
        policy = f"`{row.policy_path}`<br>{_cell(row.policy_text)}" if row.policy_text else "(없음)"
        lines.append(f"| {row.number or '-'} | {guideline} | {policy} | {_diff_cell(row)} | {'<br>'.join(_cell(action) for action in row.actions)} |")
    return lines


def _fold(title:str, body:list) -> list:
    return ["", f"<details><summary>{title}</summary>", "", *body, "", "</details>"] if body else []


#------------------------------------------------------------------
# 비교표 글
# -in : result = compare_guideline() 결과, head:list = 머리 줄(파일 이름 · 지문 등), stats = units_of() 의 stats
#------------------------------------------------------------------
def render_policy_diff(result:dict, head:list, stats:dict) -> str:
    rows = result["rows"]
    top = [row for row in rows if row.needs_review() and row.kind != KIND_UNMAPPED]
    unmapped = [row for row in rows if row.kind == KIND_UNMAPPED]
    folded = [row for row in rows if not row.needs_review()]
    counts = Counter(row.kind for row in rows)
    lines = ["# 지침 ↔ cso_policy.yaml 차이 비교표", "", *[f"- {line}" for line in head],
             "- 줄 수: " + " · ".join(f"{name} {counts[kind]}" for kind, name in KIND_NAMES.items() if counts[kind]), "",
             "> 이 표는 차이를 보여 줄 뿐 정책을 고치지 않는다. 정책이 원문을 줄여 쓴 곳이 많아 '다름' 이 곧 잘못은 아니다. 바꿀지는 정책 담당자가 정한다.", ""]
    if result["mode"] == "grade":
        lines += ["> 이 문서는 정보공개법 제9조 1~8호 틀이 아니다. 글이 비슷한 항목끼리만 이었고 나머지는 '정책과 잇지 못한 조항' 에 모두 있다.", ""]
    lines += ["## 확인할 것", "", *(_table(top) if top else ["없음"]), "", "## 문구가 쓰이는 곳과 다시 잴 것", "", *[f"- {line}" for line in USAGE_LINES]]
    lines += ["", f"## 정책과 잇지 못한 조항 ({len(unmapped)})", "", *(_table(unmapped) if unmapped else ["없음"])]
    lines += _fold(f"같거나 표현만 다른 것 ({len(folded)}줄) — 모델 의견이므로 한 번은 볼 것", _table(folded) if folded else [])
    lines += _fold(f"비공개 기준이 아니어서 비교하지 않은 조항 ({len(result['others'])})", [", ".join(result["others"])] if result["others"] else [])
    if stats["tables"]:
        lines += ["", f"> [주의] 문서 안의 표 {stats['tables']}개는 조문이 아니라 비교하지 않았다. 원문에서 직접 확인할 것"]
    return "\n".join(lines) + "\n"


#------------------------------------------------------------------
# 두 판 비교 글
#------------------------------------------------------------------
def render_edition_diff(changes:list, head:list, stats:dict) -> str:
    linked = [change for change in changes if change["links"]]
    others = [change for change in changes if not change["links"]]
    counts = Counter(change["kind"] for change in changes)

    def table(part:list) -> list:
        lines = ["| 조항 | 지난 판 | 새 판 | 차이 | 닿는 정책 문구 |", "|---|---|---|---|---|"]
        for change in part:
            is_renamed = change["old_label"] and change["old_label"] != change["label"]
            place = f"{change['old_label']} → {change['label']}" if is_renamed else change["label"]
            detail = change["kind"] + ("<br>⚠ " + " · ".join(change["flags"]) if change["flags"] else "")
            if change["kind"] == "변경":
                detail += _parts("지난 판에만", change["old_parts"]) + _parts("새 판에만", change["new_parts"])
            links = "<br>".join(f"`{link}`" for link in change["links"]) or "-"
            lines.append(f"| {place} | {_cell(change['old_text']) or '(없음)'} | {_cell(change['new_text']) or '(없음)'} | {detail} | {links} |")
        return lines

    lines = ["# 지침 지난 판 ↔ 새 판 비교", "", *[f"- {line}" for line in head],
             "- 바뀐 곳: " + (" · ".join(f"{kind} {counts[kind]}" for kind in ("변경", "추가", "삭제", "번호 바뀜") if counts[kind]) or "없음"), "",
             "## 정책 문구에 닿는 변경", "", *(table(linked) if linked else ["없음"]), "",
             "## 문구가 쓰이는 곳과 다시 잴 것", "", *[f"- {line}" for line in USAGE_LINES]]
    lines += _fold(f"정책 문구에 닿지 않는 변경 ({len(others)})", table(others) if others else [])
    if stats["tables"]:
        lines += ["", f"> [주의] 문서 안의 표 {stats['tables']}개는 비교하지 않았다. 원문에서 직접 확인할 것"]
    return "\n".join(lines) + "\n"


#######################################################################################################
# [bong][2026-12-29] MD-047 비교 알맹이 · 변경 요청서 (명령줄 tools/policy_diff.py 와 웹 화면이 함께 씀)
#######################################################################################################

#------------------------------------------------------------------
# 지침 ↔ 정책 비교 한 번 (글자 비교 → 모델 의견 → 바꾸면 해야 할 일)
#   => 모델이 도중에 멈춰도 글자 비교 결과는 그대로 냄
# -in : units · stats = units_of() 결과, policy:dict = cso_policy.yaml, policy_text:str = 그 파일 글 (주석 속 결정 메모를 읽음)
# -in : model = LocalModel 또는 None (None 이면 모델을 쓰지 않음)
# -out: result:dict = {mode, rows, others}, model_line:str = 모델을 어떻게 썼는지, model_error:str ('' 이면 정상)
#------------------------------------------------------------------
def run_compare(units:List[Unit], stats:dict, policy:dict, policy_text:str, model):
    result = compare_document(units=units, stats=stats, policy=policy, memos=decision_memos(policy_text))
    model_line, model_error = "쓰지 않음 (차이 종류를 '글자가 다름' 으로만 적음)", ""
    if model is not None:
        try:
            asked_count = label_with_model(rows=result["rows"], model=model)
            model_line = f"{model.model.rstrip('/').split('/')[-1]} — {asked_count}줄에 뜻이 같은지 의견을 붙임 (확정 아님)"
        except ModelError as e:
            model_error = str(e)
            model_line = f"도중에 멈춤 ({e}) — 남은 줄은 '글자가 다름' 으로만 적음"
    add_actions(rows=result["rows"], policy=policy)
    return result, model_line, model_error


DECISION_NAMES:dict = {"keep": "그대로 둠", "change": "바꾸자고 요청", "na": "해당 없음"}


#------------------------------------------------------------------
# 변경 요청서 글 : 바꾸자고 한 줄마다 지금 글 · 지침 글 · 다시 할 일, 나머지 결정은 표로
# -in : rows:list = [DiffRow 를 dict 로 바꾼 것 + decision · memo · manager · at, …], head:list = 머리 줄들
#------------------------------------------------------------------
def render_change_request(rows:list, head:list) -> str:
    changes = [row for row in rows if row.get("decision") == "change"]
    others = [row for row in rows if row.get("decision") in ("keep", "na")]
    undecided = [row for row in rows if row["needs_review"] and not row.get("decision")]
    lines = ["# 판정 기준 변경 요청서", "", *[f"- {_cell(line)}" for line in head], "",
             "> 이 문서는 요청일 뿐이며 판정 기준을 바꾸지 않았다. 바꾸려면 아래 '다시 할 일' 을 먼저 한다.", "", f"## 바꾸자고 한 것 ({len(changes)})", ""]
    for index, row in enumerate(changes, start=1):
        lines += [f"### {index}. {_cell(row['guideline_label'] or row['policy_path'] or '이름 없는 조항')}", "",
                  f"- 지금 기준 (`{row['policy_path'] or '없음'}`): {_cell(row['policy_text']) or '(없음)'}",
                  f"- 지침: {_cell(row['guideline_text']) or '(없음)'}",
                  f"- 다시 할 일: {' / '.join(row['actions'])}",
                  f"- 결정: {row['manager']} · {row['at']}" + (f" · {_cell(row['memo'])}" if row["memo"] else ""), ""]
    if not changes:
        lines += ["없음", ""]
    lines += [f"## 그대로 두거나 해당 없는 것 ({len(others)})", ""]
    if others:
        lines += ["| 조항 | 결정 | 정한 사람 | 메모 |", "|---|---|---|---|"]
        for row in others:
            lines.append(f"| {_cell(row['guideline_label'] or row['policy_path'])} | {DECISION_NAMES[row['decision']]} | {_cell(row['manager'])} | {_cell(row['memo']) or '-'} |")
    lines += ["", f"## 아직 정하지 않은 것 ({len(undecided)})", ""]
    lines += [f"- {_cell(row['guideline_label'] or row['policy_path'])}" for row in undecided] or ["없음"]
    lines += ["", "## 문구가 쓰이는 곳과 다시 잴 것", "", *[f"- {line}" for line in USAGE_LINES]]
    return "\n".join(lines) + "\n"
