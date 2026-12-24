#----------------------------------------------------------------------
# 규정 문서 → 후보 행 나누기 + 원문 위치 (MD-030 FR-001 · FR-002)
# - 문서 모양 세 가지 : table(세부기준 표) · article(제n조 규정) · lines(누리집 글을 옮긴 txt 등)
# - 표에서 실제로 만난 모양 (서울 · 인천 · 보령 · TBS · 서울시설공단 문서) :
#     1) 근거 칸이 비어 있음            → 위 행과 합쳐진 칸 (inherit)
#     2) 대상 칸만 비고 근거가 있음      → 앞 행 대상에 호가 하나 더 붙음
#     3) 근거 칸이 없고 표 위 제목에 호   → 제목의 호 (heading)
#     4) 머리행이 없거나 화면 줄마다 쪼개진 표 → 글머리표(•)로 다시 묶음
#     5) 표와 글 줄이 뒤섞여 나온 쪽     → loose (확신도 낮게, 열이 섞였으면 호를 비움)
#----------------------------------------------------------------------

import hashlib
import re
from dataclasses import dataclass, field
from typing import List, Optional

from src.policy.criteria_draft.assign import find_numbers, heading_numbers

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
MAX_QUOTE_CHARS:int = 80                                          # 원문 인용 최대 길이
BULLET = re.compile(r"[•⚪●▪◦❍]|(?<!○)○(?!○)")                     # 글머리표 ('○○과' 같은 가림 표시는 빼고)
ROLE_WORDS = {                                                    # 머리행 낱말 → 열의 역할 (띄어쓰기 없이 비교, 앞에서부터)
    "target": ["비공개대상정보", "대상정보", "비공개정보", "세부기준"],
    "ground": ["근거"],
    "reason": ["사유", "관련법령"],
    "dept": ["부서", "작성단위"],
    "task": ["소관사항", "업무"],
    "grade": ["등급"],
}
GROUND_START = re.compile(r"^\s*【?\s*제?\s*[1-8]\s*호")            # 머리행이 없을 때 근거 열을 알아보는 모양
NUMBER_POSITION = re.compile(r"제\s*[1-8]\s*호")
# [bong][2026-12-23] 날짜 '2020. 12. 22.' 의 '12.' 를 제12호로 읽지 않게 : 앞이 '숫자. ' 이거나 뒤가 또 '숫자.' 이면 호 번호가 아님
ITEM_START = r"\d{1,2}\.\s(?!\d{1,2}\.(?:\D|$))"
ARTICLE_SPLIT = re.compile(r"(?=제\s*\d+조(?:의\s*\d+)?\s*[(（])|(?=[①-⑳])|(?:(?<=\s)|^)(?<!\d\.\s)(?=" + ITEM_START + ")")
ARTICLE_HEAD = re.compile(r"^제\s*(\d+)조(의\s*\d+)?\s*[(（][^)）]*[)）]\s*")
LAW_LINE = re.compile(r"(?:법|법률|시행령|조례|규정|규칙)\s*제\s*\d+\s*조")
DEPARTMENT_LINE = re.compile(r"(?:과|관|실|국|단|부|부서|센터|사업소)\s*[,，]?$")
REASON_LINE = re.compile(r"(?:우려|우려가 ?있음|우려가 ?있는 정보|초래|저해|침해|방지|위함|곤란|곤란함|훼손할 수 있는 정보)\s*[.。]?$")   # 대상이 아니라 '사유' 를 적은 줄
# 법 제9조 제1항 6호 · 7호 단서(공개해야 하는 정보)의 문구. 비공개 대상으로 넣으면 뜻이 거꾸로 되므로 뺌
EXEMPTION_LINE = re.compile(r"열람할 수 있는 정보|공표를 목적으로|공개하는 것이 (?:공익|개인)|직무를 수행한 공무원|업무의 일부를 위탁|위법[ㆍ·․･]?\s*부당한 사업활동|보호하기 위(?:하여|해) 공개할 필요")
CIRCLED:str = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
CONFIDENCE = {"rule": 0.99, "inherit": 0.9, "inherit_page": 0.8, "heading": 0.9, "loose": 0.6, "loose_inherit": 0.5, "none": 0.0}


#------------------------------------------------------------------
# 후보 행 하나
#------------------------------------------------------------------
@dataclass
class Candidate:
    page:Optional[int]                 # 쪽 (파서가 안 주면 None)
    block:int                          # 파서 블록 번호 (글만 있는 문서는 줄 번호)
    quote:str                          # 원문 그대로 앞 80자
    target_text:str                    # 비공개 대상 정보 전체 글
    row:Optional[int] = None           # 표의 행 번호 (표가 아니면 None)
    article:str = ""                   # '제12조 제2항'
    dept:str = ""
    task:str = ""
    reason_text:str = ""
    grade:str = ""                     # 원문 등급 칸 값 (C · S · O 일 때만)
    numbers:List[int] = field(default_factory=list)
    method:str = "none"                # rule · inherit · heading · loose · llm · none
    confidence:float = 0.0
    status:str = ""                    # assigned · multi · unassigned
    cid:str = ""
    text_sha256:str = ""

    def refresh_status(self):
        if not self.numbers:
            self.status = "unassigned"
        elif len(self.numbers) > 1:
            self.status = "multi"
        else:
            self.status = "assigned"

    #------------------------------------------------------------------
    # YAML SOURCE_SPAN 한 칸
    #------------------------------------------------------------------
    def span(self) -> dict:
        span = {"page": self.page, "block": self.block, "row": self.row, "text_sha256": self.text_sha256, "quote": self.quote}
        if self.article:
            span["article"] = self.article
        return span


def squeeze(text:str) -> str:
    return re.sub(r"\s+", "", text or "")


def _tidy(text:str) -> str:
    return " ".join((text or "").split())


#------------------------------------------------------------------
# 머리행이면 열의 역할을, 아니면 None
# -in : row:list = ['소관부서', '소관사항', '비공개 대상 정보', '근거', '구체적 사유']
# -out: roles:dict = {'dept': 0, 'task': 1, 'target': 2, 'ground': 3, 'reason': 4} 또는 None
#       roles['broken'] = True 면 '근거 구체적 사유' 가 한 칸에 합쳐진 표 (화면 줄마다 쪼개진 모양)
#------------------------------------------------------------------
def header_roles(row:list) -> Optional[dict]:
    roles:dict = {}
    for index, cell in enumerate(row):
        squeezed = squeeze(cell)
        if not squeezed or len(squeezed) > 25:
            continue
        for role, words in ROLE_WORDS.items():
            if role not in roles and any(word in squeezed for word in words):
                roles[role] = index
                if role == "ground" and "사유" in squeezed:
                    roles["broken"] = True
                break
    if "target" not in roles or len(roles) < 2:
        return None
    return roles


#------------------------------------------------------------------
# 머리행이 없는 표에서 근거 열을 찾는다. (칸이 '제n호' 로 시작하는 열, 바로 왼쪽을 대상 열로 봄)
#------------------------------------------------------------------
def infer_roles(rows:list) -> Optional[dict]:
    column_count = max(len(row) for row in rows)
    for column in range(1, column_count):
        for row in rows:
            if column < len(row) and GROUND_START.match(row[column]):
                roles = {"target": column - 1, "ground": column, "broken": True}
                if column + 1 < column_count:
                    roles["reason"] = column + 1
                if column >= 2:
                    roles["task"] = column - 2
                return roles
    return None


#######################################################################################################
# 표 · 글을 차례로 읽으며 후보를 모으는 클래스
#   => 앞 행 · 앞 제목 · 앞 쪽의 값을 이어받아야 해서 상태를 들고 있다.
#######################################################################################################
class _TableReader:

    def __init__(self):
        self.candidates:list = []
        self.heading:list = []               # 표 위 제목이 알려 준 호
        self.last_row:list = []              # 바로 앞 행에서 나온 후보들
        self.last_ground:list = []           # 마지막으로 근거 칸에 적힌 호
        self.last_ground_block:int = -1
        self.skipped_tables:int = 0

    def _cell(self, row:list, roles:dict, role:str) -> str:
        index = roles.get(role)
        if index is None or index >= len(row):
            return ""
        return row[index].strip()

    #------------------------------------------------------------------
    # 호 정하기 : 근거 칸 → 빈 칸이면 위 행 → 표 위 제목 → 없음
    #------------------------------------------------------------------
    def _decide(self, ground:str, has_ground_column:bool, block_index:int):
        numbers = find_numbers(ground)
        if numbers:
            return numbers, "rule", CONFIDENCE["rule"]
        is_blank = squeeze(ground) in ("", "-")
        if has_ground_column and is_blank and self.last_ground:
            is_same_table = self.last_ground_block == block_index
            return list(self.last_ground), "inherit", CONFIDENCE["inherit"] if is_same_table else CONFIDENCE["inherit_page"]
        if self.heading:
            return list(self.heading), "heading", CONFIDENCE["heading"]
        return [], "none", CONFIDENCE["none"]

    def _add_numbers(self, candidates:list, numbers:list):
        for candidate in candidates:
            candidate.numbers = sorted(set(candidate.numbers) | set(numbers))
            if candidate.method == "none":
                candidate.method, candidate.confidence = "rule", CONFIDENCE["rule"]

    #------------------------------------------------------------------
    # 표 하나 읽기
    #------------------------------------------------------------------
    def read_table(self, block:dict, block_index:int):
        rows = block.get("rows") or []
        if not rows:
            self.skipped_tables += 1
            return
        roles = header_roles(rows[0])
        first_row = 1
        if roles is None:
            roles = infer_roles(rows)
            first_row = 0
        if roles is None:
            self.skipped_tables += 1
            return

        # 대상 열이 글머리표를 쓰는 표인지 (쓰면 글머리표가 새 항목의 시작)
        targets = [self._cell(row, roles, "target") for row in rows[first_row:]]
        uses_bullets = sum(1 for target in targets if BULLET.match(target)) * 2 >= max(1, sum(1 for target in targets if target))
        for row_index in range(first_row, len(rows)):
            row = rows[row_index]
            if header_roles(row) is not None and squeeze(self._cell(row, roles, "target")) in map(squeeze, rows[0]):
                continue                                   # 쪽이 넘어가며 되풀이된 머리행
            if roles.get("broken"):
                self._read_broken_row(row=row, roles=roles, block=block, block_index=block_index, row_index=row_index)
            else:
                self._read_row(row=row, roles=roles, block=block, block_index=block_index, row_index=row_index,
                               is_first=row_index == first_row, uses_bullets=uses_bullets)

    #------------------------------------------------------------------
    # 새 후보 만들기
    #------------------------------------------------------------------
    def _new(self, text:str, row:list, roles:dict, block:dict, block_index:int, row_index:int, decision:tuple) -> Candidate:
        numbers, method, confidence = decision
        grade = squeeze(self._cell(row, roles, "grade")).upper()
        candidate = Candidate(page=block.get("page"), block=block_index, row=row_index, quote=text.strip()[:MAX_QUOTE_CHARS].strip(),
                              target_text=_tidy(text), dept=_tidy(self._cell(row, roles, "dept")), task=_tidy(self._cell(row, roles, "task")),
                              reason_text=_tidy(self._cell(row, roles, "reason")), grade=grade if grade in ("C", "S", "O") else "",
                              numbers=list(numbers), method=method, confidence=confidence)
        self.candidates.append(candidate)
        return candidate

    #------------------------------------------------------------------
    # 보통 행 읽기
    #------------------------------------------------------------------
    def _read_row(self, row:list, roles:dict, block:dict, block_index:int, row_index:int, is_first:bool, uses_bullets:bool):
        target = self._cell(row, roles, "target")
        ground = self._cell(row, roles, "ground")
        ground_numbers = find_numbers(ground)

        # 1) 대상 칸이 비었으면 앞 행 대상에 호를 더함
        if not target:
            if ground_numbers and self.last_row:
                self._add_numbers(candidates=self.last_row, numbers=ground_numbers)
                self.last_ground, self.last_ground_block = ground_numbers, block_index
            return

        # 2) 쪽이 넘어가며 잘린 글 (첫 행 · 글머리표 없음 · 근거 없음) → 앞 후보에 이어 붙임
        is_continued = is_first and uses_bullets and not BULLET.match(target) and not squeeze(ground) and self.last_row
        if is_continued and not BULLET.search(target):
            self.last_row[-1].target_text = _tidy(self.last_row[-1].target_text + " " + target)
            return

        # 3) 합친 칸을 파서가 되풀이해 적은 경우 → 호만 더함
        first_text = _tidy(BULLET.split(target)[-1])
        is_repeated = (ground_numbers and len(self.last_row) == 1 and self.last_row[0].block == block_index
                       and self.last_row[0].target_text == first_text)
        if is_repeated:
            self._add_numbers(candidates=self.last_row, numbers=ground_numbers)
            return

        # 4) 칸 안의 글머리표마다 후보 하나
        decision = self._decide(ground=ground, has_ground_column="ground" in roles, block_index=block_index)
        made:list = []
        for part in BULLET.split(target):
            if len(squeeze(part)) >= 2:
                made.append(self._new(text=part, row=row, roles=roles, block=block, block_index=block_index, row_index=row_index, decision=decision))
        if made:
            self.last_row = made
        if ground_numbers:
            self.last_ground, self.last_ground_block = ground_numbers, block_index

    #------------------------------------------------------------------
    # 쪼개진 표의 행 읽기 : 글머리표가 있거나, 글머리표를 안 쓰는 표에서 근거가 새로 나오면 새 항목
    #------------------------------------------------------------------
    def _read_broken_row(self, row:list, roles:dict, block:dict, block_index:int, row_index:int):
        target = self._cell(row, roles, "target")
        ground = self._cell(row, roles, "ground")
        ground_numbers = find_numbers(ground) if GROUND_START.match(ground) else []
        rows = block["rows"]
        has_bullet = BULLET.search(target) is not None
        table_has_bullet = any(BULLET.search(self._cell(other, roles, "target")) for other in rows)
        starts_new = has_bullet or (not table_has_bullet and bool(ground_numbers) and bool(target))
        if starts_new:
            pieces = BULLET.split(target)
            if has_bullet and squeeze(pieces[0]):           # '국내의전에 관한 •대통령…' 앞은 소관사항이 섞인 글
                pieces = pieces[1:]
            decision = (ground_numbers, "rule", CONFIDENCE["inherit_page"]) if ground_numbers else ([], "none", CONFIDENCE["none"])
            made:list = []
            for piece in pieces:
                if len(squeeze(piece)) >= 2:
                    made.append(self._new(text=piece, row=row, roles=roles, block=block, block_index=block_index, row_index=row_index, decision=decision))
            self.last_row = made or self.last_row
        elif self.last_row and self.last_row[-1].block == block_index:
            last = self.last_row[-1]
            last.target_text = _tidy(last.target_text + " " + target)
            last.reason_text = _tidy(last.reason_text + " " + ground)
            if ground_numbers:
                self._add_numbers(candidates=self.last_row, numbers=ground_numbers)
                last.confidence = CONFIDENCE["inherit_page"]
        if ground_numbers:
            self.last_ground, self.last_ground_block = ground_numbers, block_index

    #------------------------------------------------------------------
    # 깨진 표의 행 → 조각 목록 (대상 칸 · 근거와 사유 칸)
    # -out: pieces:list = [(블록 번호, 행 번호, 쪽, 종류 'target'|'ground', 글), …]
    #------------------------------------------------------------------
    def broken_pieces(self, block:dict, block_index:int) -> list:
        rows = block["rows"]
        roles = header_roles(rows[0])
        first_row = 1
        if roles is None:
            roles, first_row = infer_roles(rows), 0
        pieces:list = []
        for row_index in range(first_row, len(rows)):
            target = self._cell(rows[row_index], roles, "target")
            ground = f"{self._cell(rows[row_index], roles, 'ground')} {self._cell(rows[row_index], roles, 'reason')}".strip()
            bullet = BULLET.search(target)
            if bullet:
                target = target[bullet.start():]           # 앞에 섞여 든 소관사항 글은 뺌
            pieces.append((block_index, row_index, block.get("page"), "target", target))
            pieces.append((block_index, row_index, block.get("page"), "ground", ground))
        return pieces

    #------------------------------------------------------------------
    # 표가 깨져 글 줄로 나온 쪽 읽기 (서울시 41쪽 중 7쪽)
    #   1) 글머리표마다 항목을 끊고, '제n호' 가 나온 뒤의 글은 사유로 봄
    #   2) 근거가 하나면 그 호, 근거가 없으면 합쳐진 칸으로 보고 앞 항목의 호를 이어받음
    #   3) 한 항목에 근거가 둘 이상 몰려 있으면 열이 따로 읽힌 것 → 그 항목과 바로 앞의 근거 없는 항목들은 호를 비움 (모델이 고름)
    # -in : pieces:list = [(블록 번호, 행 번호, 쪽, 종류, 글), …]  (종류: target | ground | line)
    #------------------------------------------------------------------
    def read_loose_page(self, pieces:list):
        # 1) 항목으로 끊기
        entries:list = []
        for block_index, row_index, page, kind, text in pieces:
            parts = [text] if kind == "ground" else re.split(r"[•⚪●▪]", text)
            for part_index, part in enumerate(parts):
                if part_index > 0:
                    entries.append({"block": block_index, "row": row_index, "page": page, "quote": "", "target": "", "reason": "", "grounds": [], "open": False})
                if entries and squeeze(part):
                    self._add_loose_text(entry=entries[-1], text=part.strip(), kind=kind)
        entries = [entry for entry in entries if len(squeeze(entry["target"])) >= 2]

        # 2) 호 정하기
        blank_run:list = []                                # 바로 앞에 이어진 '근거 없는' 항목들
        for entry in entries:
            if len(entry["grounds"]) > 1:
                entry["decision"] = ([], "none", 0.0)
                for blank_entry in blank_run:
                    blank_entry["decision"] = ([], "none", 0.0)
                blank_run = []
            elif entry["grounds"]:
                self.last_ground = entry["grounds"][0]
                entry["decision"] = (self.last_ground, "loose", CONFIDENCE["loose"])
                blank_run = []
            else:
                entry["decision"] = (self.last_ground, "loose", CONFIDENCE["loose_inherit"]) if self.last_ground else ([], "none", 0.0)
                blank_run.append(entry)

        # 3) 후보로 옮기기
        for entry in entries:
            numbers, method, confidence = entry["decision"]
            self.candidates.append(Candidate(page=entry["page"], block=entry["block"], row=entry["row"], quote=entry["quote"],
                                             target_text=_tidy(entry["target"]), reason_text=_tidy(entry["reason"]),
                                             numbers=list(numbers), method=method, confidence=confidence))
        self.last_row = []

    #------------------------------------------------------------------
    # 글 한 조각을 항목의 대상 · 근거 · 사유 가운데 알맞은 곳에 넣음
    #------------------------------------------------------------------
    def _add_loose_text(self, entry:dict, text:str, kind:str):
        position = NUMBER_POSITION.search(text)
        is_ground = position is not None and bool(find_numbers(text)) and (position.start() == 0 or not entry["reason"])
        if kind == "target" or (kind == "line" and not is_ground):
            if entry["reason"] and kind == "line":
                entry["reason"] += " " + text              # 근거가 나온 뒤의 줄은 사유
                return
            if not entry["quote"]:
                entry["quote"] = text[:MAX_QUOTE_CHARS].strip()
            entry["target"] += " " + text
            return
        if not is_ground:
            entry["reason"] += " " + text
            return
        before = text[:position.start()].strip()
        if before and kind == "line":                      # '비축물자 보관장소 제2호 공개 시 …'
            if not entry["quote"]:
                entry["quote"] = before[:MAX_QUOTE_CHARS].strip()
            entry["target"] += " " + before
        numbers = find_numbers(text)
        if entry["grounds"] and entry["open"]:             # '제5호' 줄 바로 다음의 '제6호' 줄은 같은 칸
            entry["grounds"][-1] = sorted(set(entry["grounds"][-1]) | set(numbers))
        else:
            entry["grounds"].append(numbers)
        entry["open"] = len(squeeze(text[position.start():])) <= 3 * max(1, len(numbers))
        entry["reason"] += " " + text[position.start():]


#------------------------------------------------------------------
# 표가 깨진 쪽 번호 모으기 : 머리행이 글 줄로 나왔거나, 깨진 표와 글머리표 줄이 함께 있는 쪽
#------------------------------------------------------------------
def _is_header_line(text:str) -> bool:
    squeezed = squeeze(text)
    return "비공개대상정보" in squeezed and "근거" in squeezed and "소관" in squeezed and len(squeezed) < 50


def _is_broken_table(block:dict) -> bool:
    rows = block.get("rows") or []
    if block.get("type") != "table" or not rows:
        return False
    roles = header_roles(rows[0]) or infer_roles(rows)
    return roles is not None and bool(roles.get("broken"))


def _broken_pages(blocks:list) -> set:
    header_pages, broken_table_pages, bullet_pages = set(), set(), set()
    for block in blocks:
        page = block.get("page")
        if page is None:
            continue
        if block.get("type") == "table":
            if _is_broken_table(block):
                broken_table_pages.add(page)
        elif _is_header_line(block.get("text") or ""):
            header_pages.add(page)
        elif re.match(r"^[•⚪●▪]", block.get("text") or ""):
            bullet_pages.add(page)
    return header_pages | (broken_table_pages & bullet_pages)


#------------------------------------------------------------------
# 세부기준 표가 있는 문서 읽기
#------------------------------------------------------------------
def _read_tables(blocks:list) -> _TableReader:
    reader = _TableReader()
    broken_pages = _broken_pages(blocks=blocks)
    pieces:list = []                                       # 깨진 쪽에서 모으는 중인 조각
    piece_page = None
    for block_index, block in enumerate(blocks):
        kind = block.get("type")
        page = block.get("page")
        text = block.get("text") or ""

        # 1) 깨진 쪽이 끝났거나 멀쩡한 표가 나오면 모은 조각을 먼저 처리
        is_normal_table = kind == "table" and not _is_broken_table(block)
        if pieces and (page != piece_page or is_normal_table):
            reader.read_loose_page(pieces=pieces)
            pieces = []

        # 2) 깨진 쪽의 글 줄 · 깨진 표는 조각으로
        if kind in ("page_number", "header", "footer", "toc"):
            continue
        if page in broken_pages and not is_normal_table:
            piece_page = page
            is_skipped = text.startswith("○") or _is_header_line(text) or "정보공개심의회" in squeeze(text)   # 쪽 아래 안내 · 머리행 · 덧붙임
            if kind == "table":
                pieces.extend(reader.broken_pieces(block=block, block_index=block_index))
            elif not is_skipped:
                pieces.append((block_index, None, page, "line", text))
            continue

        # 3) 보통 쪽 : 표는 행마다, 글은 '몇 호' 제목인지만 봄
        if kind == "table":
            reader.read_table(block=block, block_index=block_index)
            continue
        context = heading_numbers(text) if len(text) <= 200 else None
        if context is not None:
            reader.heading = context
    if pieces:
        reader.read_loose_page(pieces=pieces)
    return reader


#------------------------------------------------------------------
# 문서를 (블록 번호, 쪽, 글) 줄 목록으로 (글만 있는 문서는 줄 번호가 블록 번호)
#------------------------------------------------------------------
def _document_lines(doc:dict) -> list:
    lines:list = []
    if doc.get("blocks"):
        for block_index, block in enumerate(doc["blocks"]):
            if block.get("type") in ("page_number", "header", "footer", "toc", "table"):
                continue
            for line in (block.get("text") or "").split("\n"):
                if line.strip():
                    lines.append((block_index, block.get("page"), line.strip()))
        return lines
    for line_index, line in enumerate((doc.get("raw_text") or "").split("\n")):
        if line.strip():
            lines.append((line_index, None, line.strip()))
    return lines


#------------------------------------------------------------------
# 조문형 규정 읽기 : 조 · 항 · 호마다 후보 하나
# -option : min_chars:int = 이보다 짧은 조항은 버림 (default=5) [bong][2026-12-23] MD-033 은 빠뜨리지 않으려고 0
# [bong][2026-12-23] 짧은 조항은 이어지는 줄을 다 붙인 뒤에 버림
#   => 예전에는 '제4조(수수료)' 처럼 제목만 있는 줄을 바로 버려서, 다음 줄의 글이 앞 조항(제3조 …)에 붙었음
#------------------------------------------------------------------
def _read_articles(lines:list, min_chars:int=5) -> list:
    candidates:list = []
    article, paragraph = "", ""
    for block_index, page, line in lines:
        for piece in ARTICLE_SPLIT.split(line):
            text = piece.strip()
            if not text:
                continue
            head = ARTICLE_HEAD.match(text)
            label = None
            if head:
                article = f"제{head.group(1)}조{squeeze(head.group(2) or '')}"
                paragraph = ""
                label = article
                text = text[head.end():].strip()
            elif article and text[0] in CIRCLED:
                paragraph = f" 제{CIRCLED.index(text[0]) + 1}항"
                label = article + paragraph
                text = text[1:].strip()
            elif article and re.match(ITEM_START, text):
                item_number, text = text.split(".", 1)
                label = f"{article}{paragraph} 제{item_number}호"
                text = text.strip()
            if label is None:                              # 이어지는 줄
                if candidates and article:
                    last = candidates[-1]
                    if not last.quote:                     # 제목만 있던 조항 : 처음 나온 글 줄을 인용 · 원문 위치로
                        last.page, last.block, last.quote = page, block_index, text[:MAX_QUOTE_CHARS].strip()
                    last.target_text = _tidy(last.target_text + " " + text)
                continue
            candidates.append(Candidate(page=page, block=block_index, quote=text[:MAX_QUOTE_CHARS].strip(), target_text=_tidy(text), article=label))
    candidates = [candidate for candidate in candidates if len(squeeze(candidate.target_text)) >= min_chars]
    for candidate in candidates:
        candidate.numbers = find_numbers(candidate.target_text, strict=True)   # '제9조 제1항 제n호' 라고 적은 것만
        if candidate.numbers:
            candidate.method, candidate.confidence = "rule", CONFIDENCE["rule"]
    return candidates


#------------------------------------------------------------------
# 표가 글로 풀린 문서 읽기 : 호를 알리는 제목 아래의 줄 중 부서 이름 · 법령 이름 · 사유 · 공개 예외가 아닌 것
#------------------------------------------------------------------
def _read_lines(lines:list) -> list:
    candidates:list = []
    context:list = []
    for block_index, page, line in lines:
        found = heading_numbers(line)
        if found is not None:
            context = found
            continue
        squeezed = squeeze(line)
        is_department = len(squeezed) < 25 and DEPARTMENT_LINE.search(line) is not None
        is_law = LAW_LINE.search(line) is not None and len(squeezed) < 60
        is_reason = REASON_LINE.search(line) is not None
        is_exemption = EXEMPTION_LINE.search(line) is not None
        if not context or len(squeezed) < 10 or is_department or is_law or is_reason or is_exemption:
            continue
        text = BULLET.sub(" ", line).strip()
        candidates.append(Candidate(page=page, block=block_index, quote=text[:MAX_QUOTE_CHARS].strip(), target_text=_tidy(text),
                                    numbers=list(context), method="heading", confidence=CONFIDENCE["inherit_page"]))
    return candidates


#------------------------------------------------------------------
# 문서 → 후보 목록
# -in : doc:dict = parse_document() 결과
# -out: result:dict = {candidates:[Candidate], format:'table'|'article'|'lines', stats:{blocks, tables, skipped_tables, ocr_blocks}}
#------------------------------------------------------------------
def split_candidates(doc:dict) -> dict:
    assert isinstance(doc, dict), 'doc is wrong'
    blocks = doc.get("blocks") or []
    reader = _read_tables(blocks=blocks)
    candidates = reader.candidates
    document_format = "table"
    if not candidates:
        lines = _document_lines(doc=doc)
        article_count = sum(1 for _, _, line in lines if ARTICLE_HEAD.match(line))
        if article_count >= 2:
            document_format = "article"
            candidates = _read_articles(lines=lines)
        else:
            document_format = "lines"
            candidates = _read_lines(lines=lines)

    for index, candidate in enumerate(candidates):
        candidate.cid = f"r{index + 1:04d}"
        candidate.text_sha256 = hashlib.sha256(candidate.target_text.encode("utf-8")).hexdigest()
        candidate.refresh_status()
    stats = {
        "blocks": len(blocks) or len(_document_lines(doc=doc)),
        "tables": sum(1 for block in blocks if block.get("type") == "table"),
        "skipped_tables": reader.skipped_tables,
        "ocr_blocks": sum(1 for block in blocks if block.get("source") in ("ocr", "ocr_fix")),
    }
    return {"candidates": candidates, "format": document_format, "stats": stats}


#------------------------------------------------------------------
# 인용이 정말 원문 그 자리에 있는지 확인 (띄어쓰기 무시, SC-002)
# -in : doc:dict, block:int = 블록(또는 줄) 번호, row:int 또는 None, quote:str
#------------------------------------------------------------------
def is_quote_in_source(doc:dict, block:int, row:Optional[int], quote:str) -> bool:
    if not squeeze(quote) or not isinstance(block, int) or block < 0:
        return False
    blocks = doc.get("blocks") or []
    if blocks:
        if block >= len(blocks):
            return False
        source = blocks[block].get("text") or ""
        if row is not None:
            rows = blocks[block].get("rows") or []
            if row >= len(rows):
                return False
            source = " ".join(rows[row])
    else:
        lines = (doc.get("raw_text") or "").split("\n")
        if block >= len(lines):
            return False
        source = lines[block]
    return squeeze(quote) in squeeze(source)


#------------------------------------------------------------------
# [bong][2026-12-23] MD-033 조문만 읽기 (표가 섞인 지침에서도 조 · 항 · 호를 그대로 얻으려고)
# -in : doc:dict = parse_document() 결과
# -out: candidates:list[Candidate] (조문이 없으면 빈 목록)
#------------------------------------------------------------------
def read_articles(doc:dict) -> list:
    return _read_articles(lines=_document_lines(doc=doc), min_chars=0)


#------------------------------------------------------------------
# [bong][2026-12-23] MD-033 표를 뺀 글 줄만 (블록 번호, 쪽, 글)
#------------------------------------------------------------------
def document_lines(doc:dict) -> list:
    return _document_lines(doc=doc)
