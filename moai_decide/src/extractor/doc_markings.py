#----------------------------------------------------------------------
# 문서에 적힌 등급 표시 찾기 — '대외비' · '비공개(5호)' 같은 말을 머리말 · 꼬리말 · 첫 · 끝 블록에서 읽는다. (MD-041)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.extractor.doc_markings import extract_doc_markings, load_doc_marking_config, load_doc_marking_settings
# - 출처 : cli_decide/specs/MD-041-doc-marking-detect/spec.md
# - 주의 : 표시는 참고 신호다. 판정 등급 · 확률은 바꾸지 않고, 표시와 판정이 다르면 트리아지가 검토로 보낸다.
#----------------------------------------------------------------------
# 어떻게 찾나:
#   => 낱말 경계 · 긴 낱말 먼저 · 부정어('대외비 해제') 규칙은 CAD 표시(src/cad/cad_markings.py)의 함수를 그대로 쓴다.
#   => 사전은 CAD 와 따로 둔다 (도면용 ITAR · EAR 은 문서에서 오탐이 크고, 문서에는 '비공개(n호)' 가 따로 있음).
#   => 같은 낱말이라도 '대외비 관리 지침' 처럼 설명이나 제목으로 쓰였으면 세지 않는다 (is_marking_place).
#   => 기본 사전은 이 파일에 둔다. cso_policy.yaml 에 적으면 기능을 꺼 두어도 정책 지문이 바뀌어 재분류 대상이 된다.
#----------------------------------------------------------------------
# 호출 예시
# marking_settings = load_doc_marking_settings(settings)       # settings.yaml DOC_MARKING
# config = load_doc_marking_config(policy)                     # cso_policy.yaml DOC_MARKING_* (없으면 기본 사전)
# doc = {"format": "structured", "blocks": [{"type": "header", "text": "대외비"}, {"type": "paragraph", "text": "…"}]}
# info = extract_doc_markings(doc=doc, marking_settings=marking_settings, config=config)
# => {'marking_grade': 'C', 'review_grade': 'C', 'found': [{'word': '대외비', 'grade': 'C', 'where': 'header', …}], …}
#----------------------------------------------------------------------

import re
import xml.etree.ElementTree as ElementTree
import zipfile
from typing import Optional, Tuple

from src.cad.cad_markings import (GRADE_RANK, keyword_pattern, match_text, negation_pattern,
                                  normalize_negations, normalize_window, shorten_around)

# 전역 변수들 선언
#----------------------------------------------------------------------
# 기본 사전 : item_pattern=true 는 뒤의 '(5호)' 로 등급을 정하는 낱말
DEFAULT_KEYWORDS:list = [
    {"word": "군사기밀", "grade": "C"},
    {"word": "Ⅰ급 비밀", "grade": "C"}, {"word": "Ⅱ급 비밀", "grade": "C"}, {"word": "Ⅲ급 비밀", "grade": "C"},
    {"word": "Ⅰ급비밀", "grade": "C"}, {"word": "Ⅱ급비밀", "grade": "C"}, {"word": "Ⅲ급비밀", "grade": "C"},
    {"word": "1급 비밀", "grade": "C"}, {"word": "2급 비밀", "grade": "C"}, {"word": "3급 비밀", "grade": "C"},
    {"word": "1급비밀", "grade": "C"}, {"word": "2급비밀", "grade": "C"}, {"word": "3급비밀", "grade": "C"},
    {"word": "대외비", "grade": "C"},
    {"word": "비밀", "grade": "C"},
    {"word": "비공개", "grade": "S", "item_pattern": True},
    {"word": "부분공개", "grade": "S", "item_pattern": True},
    {"word": "취급주의", "grade": "S"},
    {"word": "내부용", "grade": "S"},
    {"word": "사내한", "grade": "S"},
    {"word": "FOUO", "grade": "S"},
    {"word": "FOR OFFICIAL USE ONLY", "grade": "S"},
    {"word": "공개", "grade": "O"},
]
DEFAULT_NEGATIONS:list = ["아님", "아니", {"word": "해제", "side": "both"}, {"word": "해지", "side": "both"},
                          "공개 가능", "제외", "NOT"]
DEFAULT_WINDOW:dict = {"before": 6, "after": 12}

DOCX_MARGIN_PART = re.compile(r"word/(header|footer)\d*\.xml")
WORD_NAMESPACE = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_MARGIN_PARTS = 30            # 구역이 많은 문서에서 읽을 머리말 · 꼬리말 조각 수
MAX_MARGIN_BYTES = 1024 * 1024   # 조각 하나의 크기 상한

# settings.yaml DOC_MARKING 기본값
DEFAULT_SETTINGS:dict = {
    "ENABLED": False,
    "FIRST_BLOCKS": 5,           # 첫 본문 블록 수 (머리말 · 꼬리말 블록은 늘 봄)
    "LAST_BLOCKS": 3,            # 끝 본문 블록 수
    "HEAD_CHARS": 400,           # 블록이 없는 형식(hwp · txt)에서 볼 앞 글자 수
    "TAIL_CHARS": 300,           # 같은 형식에서 볼 뒤 글자 수
    "C_ITEMS": [1, 2, 3, 4],     # C 로 볼 호 ('비공개(2호)' → C). 나머지 5~8호는 S — cso_policy 의 critical(1~4호) 경계와 같음
}

SKIP_BODY_TYPES:set = {"header", "footer", "page_number", "toc"}   # 본문 블록을 셀 때 빼는 것
MAX_TITLE_CHARS:int = 40         # '2026 인사계획 대외비' 를 제목 줄로 볼 길이 (더 길면 문장)
MAX_SNIPPET_CHARS:int = 60       # 결과에 넣을 표시 주변 글 길이
MAX_FOUND:int = 20               # 결과에 넣을 표시 개수

# 호수 : '(5호)' · '(제5호)' · ' 5호', 그리고 공문 끝의 '(5,6)'
ITEM_IN_BRACKET = re.compile(r"\s*[(\[]\s*(제?\s*[1-8]\s*호?(?:\s*[,·、]\s*제?\s*[1-8]\s*호?)*)\s*[)\]]")
ITEM_PLAIN = re.compile(r"\s*제?\s*([1-8])\s*호")

# 표시 바로 뒤에 오면 설명 · 제목인 말 ('대외비 관리 지침' · '비공개 대상 정보' · '비밀은 …')
DESCRIBING_AFTER = re.compile(
    r"\s*(?:문서|자료|정보|관리|지침|규정|취급|보호|유지|여부|기준|업무|제도|분류|등급|구분|회의|채용|입찰|청구|대상|사유|내용|사항"
    r"|처리|결정|목록|기록|해당|요청|서약|번호|누설|엄수|정책|포털|행사|모집|토론|강연|자문|조항|범위|표시|표기|지정|세부|심의|절차|교육"
    r"|은|는|이|가|을|를|의|에|도|만|과|와|로|등)")
FIELD_NAME_BEFORE = re.compile(r"(?:공개\s*여부|보안|등급|구분)\s*[:：|\t ]*$")   # '공개구분: 비공개' · '보안등급 | 대외비'
DECLARED_BEFORE = re.compile(r"(?:본|이)\s*(?:문서|자료|보고서|파일)[은는]\s*$")
GAP_BEFORE = re.compile(r"(?:[/|\t]\s*|\s{2,})$")                                 # '… / 비공개(5)' 처럼 떨어져 있음
GAP_AFTER = re.compile(r"\s*[/|\t]|\s{2,}")
ORNAMENTS:str = " \t　[](){}【】<>〈〉《》「」『』※★☆*-=~_:：·|/■☑✓✔●"       # 표시를 꾸미는 글자
OPEN_BRACKETS:tuple = tuple("([【<〈《「")
CLOSE_BRACKETS:tuple = tuple(")]】>〉》」")

COMMON_WORDS:set = {"비밀", "공개"}                     # 일상에서도 흔한 말 → 떨어져 있을 때만 표시로 봄
CHOICE_WORDS:set = {"공개", "비공개", "부분공개"}       # 한 줄에 둘 이상이면 고르는 서식
CHECK_MARKS:tuple = tuple("■☑✓✔●√")


#######################################################################################################
# 설정 · 사전
#######################################################################################################

#------------------------------------------------------------------
# settings.yaml DOC_MARKING 을 읽는다. 빠졌거나 틀린 값은 기본값으로 둔다.
# -in : settings:dict = settings.yaml 전체
# -out: marking_settings:dict
#------------------------------------------------------------------
def load_doc_marking_settings(settings:Optional[dict]) -> dict:
    raw = (settings or {}).get("DOC_MARKING") or {}
    merged:dict = dict(DEFAULT_SETTINGS)
    merged["ENABLED"] = bool(raw.get("ENABLED"))
    for key in ("FIRST_BLOCKS", "LAST_BLOCKS", "HEAD_CHARS", "TAIL_CHARS"):
        value = raw.get(key)
        if isinstance(value, int) and value >= 0:
            merged[key] = value
    if isinstance(raw.get("C_ITEMS"), list):
        merged["C_ITEMS"] = raw["C_ITEMS"]
    return merged


#------------------------------------------------------------------
# 표시 낱말 목록을 같은 모양으로 맞춘다. (CAD 사전과 다른 점 : 등급 O 와 item_pattern 을 받음)
# -in : raw_keywords:list = [{'word': '대외비', 'grade': 'C'}, '취급주의', …]
# -out: keywords:list = 긴 낱말부터. 모양이 틀린 항목은 경고하고 뺌
#------------------------------------------------------------------
def _normalize_keywords(raw_keywords:list) -> list:
    keywords:list = []
    seen_words:set = set()
    for raw_item in raw_keywords:
        item = {"word": raw_item} if isinstance(raw_item, str) else raw_item   # 옛 형식 : 낱말만 적은 목록
        if not isinstance(item, dict) or not str(item.get("word") or "").strip():
            print(f"[warn]doc_markings=>DOC_MARKING_KEYWORDS 항목을 읽지 못해 건너뜀: {raw_item}")
            continue
        word = " ".join(str(item["word"]).split())
        if word.lower() in seen_words:
            continue
        seen_words.add(word.lower())

        grade = str(item.get("grade", "C")).strip().upper()
        if grade not in GRADE_RANK:
            print(f"[warn]doc_markings=>등급은 C · S · O 여야 해서 C 로 봄: {word}={grade}")
            grade = "C"
        keywords.append({"word": word, "grade": grade, "review": item.get("review", True) is not False,
                         "item_pattern": bool(item.get("item_pattern")), "pattern": keyword_pattern(word=word)})
    return sorted(keywords, key=lambda keyword: len(keyword["word"]), reverse=True)


#------------------------------------------------------------------
# 정책에서 사전을 읽는다. 키가 없으면 기본 사전, 빈 목록이면 표시를 찾지 않는다. (FR-003)
# -in : policy:CsoPolicy|None
# -out: config:dict = {'keywords', 'negations', 'window'} (cad_markings.match_text 가 받는 모양)
#------------------------------------------------------------------
def load_doc_marking_config(policy=None) -> dict:
    raw_keywords = getattr(policy, "doc_marking_keywords", None)
    if raw_keywords is None:
        raw_keywords = DEFAULT_KEYWORDS
    raw_negations = getattr(policy, "doc_marking_negations", None)
    if raw_negations is None:
        raw_negations = DEFAULT_NEGATIONS

    negations = normalize_negations(raw_negations)
    for negation in negations:
        negation["pattern"] = negation_pattern(word=negation["word"])
    window = normalize_window(getattr(policy, "doc_marking_negation_window", None) or DEFAULT_WINDOW)
    return {"keywords": _normalize_keywords(raw_keywords), "negations": negations, "window": window}


#######################################################################################################
# 훑을 글 고르기 (FR-001 · FR-002)
#######################################################################################################

#------------------------------------------------------------------
# docx 의 머리말 · 꼬리말 글을 직접 읽는다.
#   => 문서 파서(sdp 0.7.0)는 hwpx 머리말은 주지만 docx 머리말 · 꼬리말은 주지 않아 '대외비' 를 놓침
#   => 외부 개체 선언이 있거나 너무 큰 조각은 건너뜀 (작은 파일이 메모리에서 불어나는 공격 방지)
# -in : path:str = '/data/보고.docx' (docx 가 아니면 빈 목록)
# -out: blocks:list = [{'type': 'header'|'footer', 'text': '대외비'}]
#------------------------------------------------------------------
def read_docx_margins(path:str) -> list:
    blocks:list = []
    if not str(path).lower().endswith((".docx", ".docm")) or not zipfile.is_zipfile(path):
        return blocks
    with zipfile.ZipFile(path) as package:
        part_names = [name for name in package.namelist() if DOCX_MARGIN_PART.fullmatch(name)]
        for part_name in sorted(part_names)[:MAX_MARGIN_PARTS]:
            with package.open(part_name) as part_file:
                xml_bytes = part_file.read(MAX_MARGIN_BYTES + 1)   # 적힌 크기를 믿지 않고 상한보다 1바이트 더 읽어 봄
            plain_bytes = xml_bytes.replace(b"\x00", b"").upper()  # UTF-16 으로 써도 찾도록
            if len(xml_bytes) > MAX_MARGIN_BYTES or b"<!DOCTYPE" in plain_bytes or b"<!ENTITY" in plain_bytes:
                continue
            try:
                root = ElementTree.fromstring(xml_bytes)
            except ElementTree.ParseError:
                continue
            block_type = DOCX_MARGIN_PART.fullmatch(part_name).group(1)
            for paragraph in root.iter(WORD_NAMESPACE + "p"):
                text = "".join(node.text or "" for node in paragraph.iter(WORD_NAMESPACE + "t")).strip()
                if text:
                    blocks.append({"type": block_type, "text": text})
    return blocks


#------------------------------------------------------------------
# -in : doc:dict = parse_document 결과 {'format','blocks','raw_text'}, 'margins' = read_docx_margins 결과(있으면)
# -out: pieces:list = [{'text', 'where': header|footer|first|last|head|tail, 'block_index'}]
#------------------------------------------------------------------
def select_marking_texts(doc:dict, marking_settings:dict) -> list:
    pieces:list = []
    for margin in doc.get("margins") or []:   # 파서가 주지 않은 docx 머리말 · 꼬리말 (블록 번호가 없음)
        pieces.append({"text": margin["text"], "where": margin["type"], "block_index": None})

    # 1) 블록이 있는 형식 : 머리말 · 꼬리말은 모두, 본문은 첫 · 끝 몇 개만
    body_blocks:list = []
    for index, block in enumerate(doc.get("blocks") or []):
        text = str(block.get("text") or "").strip()
        block_type = block.get("type")
        if not text:
            continue
        if block_type in ("header", "footer"):
            pieces.append({"text": text, "where": block_type, "block_index": index})
        elif block_type not in SKIP_BODY_TYPES:
            body_blocks.append((index, text))
    if doc.get("blocks"):
        first_count = marking_settings["FIRST_BLOCKS"]
        last_start = max(first_count, len(body_blocks) - marking_settings["LAST_BLOCKS"])   # 첫 블록과 겹치지 않게
        for index, text in body_blocks[:first_count]:
            pieces.append({"text": text, "where": "first", "block_index": index})
        for index, text in body_blocks[last_start:]:
            pieces.append({"text": text, "where": "last", "block_index": index})
        return pieces

    # 2) 블록이 없는 형식 : 앞 · 뒤 글자
    raw_text = str(doc.get("raw_text") or "").strip()
    head_chars = marking_settings["HEAD_CHARS"]
    tail_start = max(head_chars, len(raw_text) - marking_settings["TAIL_CHARS"])
    for where, text in (("head", raw_text[:head_chars]), ("tail", raw_text[tail_start:])):
        if text:
            pieces.append({"text": text, "where": where, "block_index": None})
    return pieces


#######################################################################################################
# 찾기
#######################################################################################################

#------------------------------------------------------------------
# 낱말 뒤의 호수를 읽는다. '비공개(5,6)' → [5, 6]
# -out: item_nos:list, item_end:int = 호수까지 포함한 끝 위치 (호수가 없으면 낱말 끝)
#------------------------------------------------------------------
def _read_items(text:str, end:int) -> Tuple[list, int]:
    match = ITEM_IN_BRACKET.match(text, end) or ITEM_PLAIN.match(text, end)
    if match is None:
        return [], end
    return [int(digit) for digit in re.findall(r"[1-8]", match.group(1))], match.end()


# 낱말이 든 줄에서 낱말 앞 · 뒤 글
def _around_in_line(text:str, start:int, end:int) -> Tuple[str, str]:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end < 0:
        line_end = len(text)
    return text[line_start:start], text[end:line_end]


#------------------------------------------------------------------
# 낱말이 '표시 자리'에 있는지 본다. (설명 문장 · 문서 제목 속 낱말을 거름)
# -in : before · after:str = 같은 줄의 앞 · 뒤 글, word:str = '대외비', is_header:bool = 머리말 · 꼬리말인지
# -out: is_marking:bool
#------------------------------------------------------------------
def is_marking_place(before:str, after:str, word:str, is_header:bool) -> bool:
    has_text_before = before.strip(ORNAMENTS) != ""
    has_text_after = after.strip(ORNAMENTS) != ""

    # 1) 혼자 있는 줄, 괄호로 싼 말
    if not has_text_before and not has_text_after:
        return True
    if before.rstrip().endswith(OPEN_BRACKETS) and after.lstrip().startswith(CLOSE_BRACKETS):
        return True

    # '본 문서는 대외비임' : 문서 자신을 가리키는 말
    if DECLARED_BEFORE.search(before) and re.fullmatch(r"\s*임[.\s]*", after):
        return True

    # 2) 설명 · 제목으로 쓰인 말
    if DESCRIBING_AFTER.match(after):
        return False

    # 3) 칸 이름 뒤, 또는 양쪽이 떨어져 있는 말
    if FIELD_NAME_BEFORE.search(before):
        return True
    is_apart_before = not has_text_before or GAP_BEFORE.search(before) is not None
    is_apart_after = not has_text_after or GAP_AFTER.match(after) is not None
    if is_apart_before and is_apart_after:
        return True
    if word in COMMON_WORDS:
        return False

    # 4) 머리말 · 꼬리말, 짧은 제목 줄의 맨 앞 · 맨 뒤
    if is_header:
        return True
    is_at_edge = not has_text_before or not has_text_after
    return is_at_edge and len(before.strip()) + len(word) + len(after.strip()) <= MAX_TITLE_CHARS


#------------------------------------------------------------------
# '□ 공개  ■ 비공개' 처럼 고르는 서식인지, 그렇다면 이 낱말이 골라졌는지 본다.
# -in : text:str, positive:dict = match_text 가 찾은 것, positives:list = 같은 글에서 찾은 전부
# -out: choice:str = '' (서식이 아님) | 'checked' | 'unchecked'
#------------------------------------------------------------------
def _choice_state(text:str, positive:dict, positives:list) -> str:
    if positive["word"] not in CHOICE_WORDS:
        return ""
    before, after = _around_in_line(text=text, start=positive["start"], end=positive["end"])
    line_start = positive["start"] - len(before)
    line_end = positive["end"] + len(after)
    choices = {other["word"] for other in positives
               if other["word"] in CHOICE_WORDS and line_start <= other["start"] < line_end}
    if len(choices) < 2:
        return ""

    is_checked_before = before.rstrip(" [(").endswith(CHECK_MARKS)
    is_checked_inside = re.match(r"\s*[(\[]\s*[■☑✓✔●√OVv]\s*[)\]]", after) is not None   # '비공개( ✓ )'
    return "checked" if is_checked_before or is_checked_inside else "unchecked"


#------------------------------------------------------------------
# 문서에서 등급 표시를 찾는다.
# -in : doc:dict = parse_document 결과 (블록이 없으면 raw_text 를 씀)
# -in : marking_settings:dict, config:dict = 위 두 읽기 함수의 결과
# -out: info:dict|None = {marking_grade, review_grade, found[], negated[], scanned{}} (아무것도 없으면 None)
#------------------------------------------------------------------
def extract_doc_markings(doc:dict, marking_settings:dict, config:dict) -> Optional[dict]:
    assert isinstance(doc, dict), f'doc must be dict'
    if not config["keywords"]:
        return None                                              # 빈 사전 = 끔

    pieces = select_marking_texts(doc=doc, marking_settings=marking_settings)
    item_words = {keyword["word"] for keyword in config["keywords"] if keyword["item_pattern"]}
    found:list = []
    negated:list = []
    seen:set = set()                                             # 쪽마다 반복되는 머리말은 한 번만

    for piece in pieces:
        text = piece["text"]
        positives, negatives = match_text(text=text, config=config)

        # 1) 표시
        for positive in positives:
            grade = positive["grade"]
            item_no = None
            mark_end = positive["end"]
            if positive["word"] in item_words:
                item_nos, mark_end = _read_items(text=text, end=positive["end"])
                if item_nos:
                    c_items = [number for number in item_nos if number in marking_settings["C_ITEMS"]]
                    grade = "C" if c_items else "S"
                    item_no = c_items[0] if c_items else item_nos[0]   # 여러 호면 등급을 정한 호

            before, after = _around_in_line(text=text, start=positive["start"], end=mark_end)
            is_header = piece["where"] in ("header", "footer")
            choice = _choice_state(text=text, positive=positive, positives=positives)
            if choice == "unchecked":
                continue
            if not choice and not is_marking_place(before=before, after=after, word=positive["word"], is_header=is_header):
                continue
            if (positive["word"], item_no) in seen:
                continue
            seen.add((positive["word"], item_no))
            snippet = shorten_around(text=text, start=positive["start"], end=positive["end"], max_chars=MAX_SNIPPET_CHARS)
            found.append({"word": positive["word"], "grade": grade, "item_no": item_no, "where": piece["where"],
                          "block_index": piece["block_index"], "review": positive["review"], "snippet": " ".join(snippet.split())})

        # 2) 부정된 표시 ('대외비 해제')
        for negative in negatives:
            if (negative["word"], negative["negation"]) in seen:
                continue
            seen.add((negative["word"], negative["negation"]))
            negated.append({"word": negative["word"], "negation": negative["negation"], "where": piece["where"],
                            "snippet": negative["snippet"][:MAX_SNIPPET_CHARS]})

    if not found and not negated:
        return None
    has_blocks = any(piece["block_index"] is not None for piece in pieces)
    return {"marking_grade": _highest([mark["grade"] for mark in found]),
            "review_grade": _highest([mark["grade"] for mark in found if mark["review"]]),
            "found": found[:MAX_FOUND], "negated": negated[:MAX_FOUND],
            "scanned": {"blocks": len(pieces) if has_blocks else 0, "chars": sum(len(piece["text"]) for piece in pieces),
                        "mode": "blocks" if has_blocks else "head_tail"}}


# 등급 목록에서 가장 높은 등급 (빈 목록이면 None)
def _highest(grades:list) -> Optional[str]:
    if not grades:
        return None
    return max(grades, key=lambda grade: GRADE_RANK[grade])
