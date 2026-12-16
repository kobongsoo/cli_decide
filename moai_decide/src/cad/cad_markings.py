#----------------------------------------------------------------------
# CAD 표시(마킹) 신호 모으기 — 레이어 · 블록 · 블록 속성 · 도면 특성 · 외부 참조 · STEP 보안분류 · 도면 글을
#                               보안 · 수출통제 키워드 사전과 대조해 'markings' 로 묶는다. (MD-010)
# - 설치 : 없음 (표준 라이브러리만 — 워커 가상환경 3.12 와 서버 3.9 양쪽에서 불러짐)
# - 실행 : 워커(cad_worker.py)가 같은 폴더 단독 모듈로 부른다 (src.cad 패키지로 부르지 않음 — __init__ 이 yaml 을 부름)
# - 출처 : specs/MD-010-cad-markings/spec.md · plan.md (결정 1 · 4 · 5)
# - 주의 : 표시는 '참고' 신호다. 이 모듈은 등급을 정하지 않고, 표시가 가리키는 등급(marking_grade)만 계산한다.
#          (CAD_RULES "표시 문구만으로 등급을 정하지 않는다" 를 지킴 — 대신 서버 트리아지가 marking_not_supported 검토로 보냄)
#----------------------------------------------------------------------
# 키워드 일치 규칙 (plan 결정 1):
#   영문 : 앞뒤가 영문자 · 숫자가 아니어야 함 (밑줄 '_' 은 경계로 봄 → 레이어 'ITAR_CONTROLLED' 의 ITAR 를 잡음)
#          => 'SECRETARY' 안의 SECRET, 'UNCLASSIFIED' 안의 CLASSIFIED 는 잡지 않음. 대소문자 무시.
#   한국어 : 앞이 한글 · 영문 · 숫자가 아니어야 함 ('급' 뒤는 허용 : '2급비밀')
#            뒤는 한글이 아니거나, 붙는 조사 · 짧은 말(은 는 이 가 … 문 자 등 사 표 용)일 때만
#          => '영업비밀' 안의 비밀, '군사기밀' 안의 기밀, '기밀성' · '비밀번호' 를 잡지 않음. '대외비임' · '대외비문서' 는 잡음.
#   겹치면 긴 키워드가 이김 ('군사기밀' 이 잡히면 그 안의 '군사' 는 따로 세지 않음)
#
# 부정 표현 (plan 결정 5, FR-003a):
#   키워드 앞 창(before, 기본 6자) · 뒤 창(after, 기본 12자) 안에 부정어가 있으면 그 일치는 negated.
#   창은 같은 글 안에서, 쉼표 · 마침표 · 괄호 · '·' · '|' · 줄바꿈 같은 끊는 기호에서 멈춘다 (다른 구절의 부정어를 잡지 않게).
#   부정어마다 볼 방향(side)이 있다 : 영문 기본 before ('NOT CLASSIFIED'), 한국어 기본 after ('대외비 아님').
#     => 영문은 뒤 창이라도 키워드와 기호(: = -)·공백만 사이에 두면 부정 ('ITAR: NO')
#     => 영문 'NO' 는 번호 약어면 부정이 아님 ('DWG NO.' · 'PART NO ITAR-77')
#   정책에서 {word: 해제, side: both} 처럼 방향을 바꿀 수 있다.
#----------------------------------------------------------------------
# 호출 예시
# from cad_markings import extract_markings, normalize_marking_config, build_markings_lines
# config = normalize_marking_config(None)    # 정책이 없으면 기본 사전
# markings = extract_markings(meta={'layers': ['ITAR_CONTROLLED']}, texts=['본 도면은 대외비 아님'],
#                             titleblock_texts=[], config=config)
# => markings['layers_flagged'] == ['ITAR_CONTROLLED'], markings['negated'][0]['word'] == '대외비',
#    markings['marking_grade'] == 'C'
#----------------------------------------------------------------------

import re

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
GRADE_RANK:dict = {"O": 0, "S": 1, "C": 2}   # 표시 등급 순서 (클수록 높음)

#==============================================================
# 기본 사전 — 정책(cso_policy.yaml CAD_MARKING_KEYWORDS)이 없을 때만 씀 (FR-003)
#   => 초기 등급 : 군사기밀 · ITAR · EAR · ECCN · 대외비 · 기밀 → C, 영업비밀 · 사내한 · 반출금지 · 내부용 → S (spec Assumptions)
#   => military · defense · 군사 · 방산 은 '내용 단어'에 가까워 검토 연동을 끔(review=false) — 판정 글에 보여 주기만
#   => 예전 NATIVE_SECURITY_WORDS 의 '보안' · '사내' 는 '보안등' · '사내 식당' 처럼 흔한 말이라 사전에서 뺌 (사내한 · 대외비로 충분)
#==============================================================
DEFAULT_MARKING_KEYWORDS:list = [
    {"word": "군사기밀", "grade": "C", "review": True},
    {"word": "대외비", "grade": "C", "review": True},
    {"word": "기밀", "grade": "C", "review": True},
    {"word": "비밀", "grade": "C", "review": True},
    {"word": "ITAR", "grade": "C", "review": True},
    {"word": "EAR99", "grade": "C", "review": True},
    {"word": "EAR", "grade": "C", "review": True},
    {"word": "ECCN", "grade": "C", "review": True},
    {"word": "EXPORT CONTROLLED", "grade": "C", "review": True},
    {"word": "EXPORT CONTROL", "grade": "C", "review": True},
    {"word": "TOP SECRET", "grade": "C", "review": True},
    {"word": "SECRET", "grade": "C", "review": True},
    {"word": "CLASSIFIED", "grade": "C", "review": True},
    {"word": "영업비밀", "grade": "S", "review": True},
    {"word": "사내한", "grade": "S", "review": True},
    {"word": "반출금지", "grade": "S", "review": True},
    {"word": "내부용", "grade": "S", "review": True},
    {"word": "CONFIDENTIAL", "grade": "S", "review": True},
    {"word": "PROPRIETARY", "grade": "S", "review": True},
    {"word": "INTERNAL USE", "grade": "S", "review": True},
    {"word": "DO NOT DISTRIBUTE", "grade": "S", "review": True},
    {"word": "RESTRICTED", "grade": "S", "review": True},
    {"word": "MILITARY", "grade": "C", "review": False},
    {"word": "DEFENSE", "grade": "C", "review": False},
    {"word": "DEFENCE", "grade": "C", "review": False},
    {"word": "군사", "grade": "C", "review": False},
    {"word": "방산", "grade": "C", "review": False},
]
# 기본 부정어 (spec US2 초기값) — 문자열이면 방향은 글자 종류로 정함 (영문 before · 한국어 after)
DEFAULT_NEGATIONS:list = ["아님", "아니", {"word": "해제", "side": "both"}, {"word": "해지", "side": "both"},
                          "공개 가능", "공개가능", "제외", {"word": "비해당", "side": "both"},
                          "NOT", "DECLASSIFIED", "NON-", "NO"]
DEFAULT_NEGATION_WINDOW:dict = {"before": 6, "after": 12}   # 키워드 앞 6자 · 뒤 12자

# 한국어 키워드 뒤에 붙어도 되는 글자 (조사 · 짧은 말 머리) — 이 밖의 한글이 붙으면 다른 낱말로 봄 ('기밀성', '비밀번호')
KOREAN_SUFFIX_CHARS:str = "은는이가을를의에도만과와로임문자등사표용"
CLAUSE_STOP_PATTERN = re.compile(r"[,;.|()\[\]{}\n·/]")   # 부정어 창을 끊는 기호 (다른 구절로 넘어가지 않게)
ASCII_BETWEEN_PATTERN = re.compile(r"^\s*[:=]\s*$")        # 영문 부정어가 뒤 창에 있을 때 키워드와 사이 ('ITAR: NO' · 'ITAR = NO')
MAX_KOREAN_BETWEEN_CHARS:int = 4   # 한국어 부정어가 뒤 창에 있을 때 키워드와 사이에 올 수 있는 한글 수 ('대외비 문서 아님' 2자 · '대외비이므로 공개 아님' 5자 → 부정 아님)
PUBLIC_WORD:str = "공개"           # '공개 아님'(= 공개가 아님 → 비공개)은 키워드를 부정하지 않음
# 'NO' 앞에 오면 번호 약어로 보는 낱말 ('DWG NO ITAR-1' 은 부정이 아님)
NUMBER_ABBREV_PREFIXES:tuple = ("part", "dwg", "drawing", "drg", "sheet", "item", "doc", "document", "serial",
                                "file", "ref", "job", "project", "contract", "order", "po", "lot", "rev", "model", "spec")
MAX_VALUE_CHARS:int = 80          # 표시 신호 한 줄에 넣을 값(글)의 최대 길이
MAX_SCAN_TEXT_CHARS:int = 2000    # 글 하나에서 키워드를 찾을 최대 길이 (아주 긴 MTEXT 보호)


#######################################################################################################
# 사전 정리
#######################################################################################################

#------------------------------------------------------------------
# 글이 모두 아스키(영문 · 숫자 · 기호)인지 본다.
# -in : word:str = 'ITAR'
# -out: is_ascii:bool
#------------------------------------------------------------------
def is_ascii_word(word:str) -> bool:
    for char in word:
        if ord(char) > 127:
            return False
    return True


#------------------------------------------------------------------
# 키워드 사전을 같은 모양({word, grade, review})으로 맞춘다.
# => 옛 형식(문자열 목록 ['대외비', 'ITAR'])도 받고, 그때 grade 는 C, review 는 true (T002)
# -in : raw_keywords = [{'word':'대외비','grade':'C'}, 'ITAR', ...] (None 이면 기본 사전)
# -out: keywords:list = [{'word':'대외비','grade':'C','review':True}, ...] (빈 word · 잘못된 등급은 뺌, 같은 낱말은 처음 것만)
#------------------------------------------------------------------
def normalize_keywords(raw_keywords) -> list:
    if raw_keywords is None:
        raw_keywords = DEFAULT_MARKING_KEYWORDS

    keywords:list = []
    seen_words:set = set()
    for raw_item in raw_keywords:
        # 1) 문자열이면 옛 형식
        if isinstance(raw_item, str):
            raw_item = {"word": raw_item}
        if not isinstance(raw_item, dict):
            continue

        # 2) 낱말 (앞뒤 공백 제거, 비면 뺌)
        word = " ".join(str(raw_item.get("word", "")).split())
        if not word:
            continue
        word_key = word.lower()
        if word_key in seen_words:
            continue   # 같은 낱말이 두 번 있으면 처음 것만

        # 3) 등급 (C | S, 그 밖이면 C 로 — 표시 사전은 '높이는' 쪽이라 모르면 높게)
        grade = str(raw_item.get("grade", "C")).strip().upper()
        if grade not in ("C", "S"):
            grade = "C"

        # 4) 검토 연동 (기본 true)
        review = raw_item.get("review", True)
        if isinstance(review, str):
            review = review.strip().lower() not in ("false", "no", "0", "off")
        review = bool(review)

        keywords.append({"word": word, "grade": grade, "review": review})
        seen_words.add(word_key)
    return keywords


#------------------------------------------------------------------
# 부정어 목록을 같은 모양({word, side})으로 맞춘다.
# -in : raw_negations = ['아님', {'word':'해제','side':'both'}, 'NOT'] (None 이면 기본)
# -out: negations:list = [{'word':'아님','side':'after'}, ...]
#        => side 기본값 : 영문 'before', 한국어 'after' (맨 위 주석 참고)
#------------------------------------------------------------------
def normalize_negations(raw_negations) -> list:
    if raw_negations is None:
        raw_negations = DEFAULT_NEGATIONS

    negations:list = []
    for raw_item in raw_negations:
        # YAML 1.1 은 따옴표 없는 NO · OFF 를 false 로 읽는다 → 낱말로 되돌림 (정책에 NO 를 그냥 적은 경우)
        if raw_item is False:
            raw_item = "NO"
        if isinstance(raw_item, bool):
            continue
        if isinstance(raw_item, str):
            raw_item = {"word": raw_item}
        if not isinstance(raw_item, dict):
            continue
        word = " ".join(str(raw_item.get("word", "")).split())
        if not word:
            continue

        # 볼 방향 : 정해 주지 않으면 글자 종류로
        default_side = "after"
        if is_ascii_word(word):
            default_side = "before"
        side = str(raw_item.get("side", default_side)).strip().lower()
        if side not in ("before", "after", "both"):
            side = default_side

        negations.append({"word": word, "side": side})
    return negations


#------------------------------------------------------------------
# 부정어 창 크기를 맞춘다.
# -in : raw_window = {'before': 6, 'after': 12} (None 이면 기본)
# -out: window:dict = {'before': 6, 'after': 12} (음수 · 잘못된 값은 기본값)
#------------------------------------------------------------------
def normalize_window(raw_window) -> dict:
    window = dict(DEFAULT_NEGATION_WINDOW)
    if not isinstance(raw_window, dict):
        return window
    for side_name in ("before", "after"):
        try:
            value = int(raw_window.get(side_name, window[side_name]))
        except (TypeError, ValueError):
            continue
        if value >= 0:
            window[side_name] = value
    return window


#------------------------------------------------------------------
# 서버가 넘긴 설정(JSON)을 대조에 쓸 모양으로 바꾼다. (키워드 · 부정어는 정규식까지 미리 만듦)
# -in : raw_config = {'keywords': [...], 'negations': [...], 'window': {...}} (None · 빠진 키는 기본)
# -out: config:dict = {'keywords': [{word, grade, review, pattern}], 'negations': [{word, side, pattern}], 'window': {...}}
#------------------------------------------------------------------
def normalize_marking_config(raw_config) -> dict:
    if not isinstance(raw_config, dict):
        raw_config = {}

    # 1) 키워드 : 긴 것부터 (겹치면 긴 키워드가 이기게)
    keywords = normalize_keywords(raw_config.get("keywords"))
    keywords = sorted(keywords, key=lambda keyword: len(keyword["word"]), reverse=True)
    for keyword in keywords:
        keyword["pattern"] = keyword_pattern(word=keyword["word"])

    # 2) 부정어
    negations = normalize_negations(raw_config.get("negations"))
    for negation in negations:
        negation["pattern"] = negation_pattern(word=negation["word"])

    # 3) 창
    window = normalize_window(raw_config.get("window"))
    return {"keywords": keywords, "negations": negations, "window": window}


#######################################################################################################
# 정규식 만들기
#######################################################################################################

#------------------------------------------------------------------
# 키워드 하나의 정규식을 만든다. (맨 위 '키워드 일치 규칙')
# -in : word:str = 'EXPORT CONTROL' 또는 '대외비'
# -out: pattern = 컴파일된 정규식 (대소문자 무시)
#------------------------------------------------------------------
def keyword_pattern(word:str):
    # 낱말 사이 공백은 공백 · 밑줄 · 하이픈 여러 개를 허용 ('EXPORT_CONTROL', 'EXPORT-CONTROL')
    parts = word.split(" ")
    escaped_parts:list = []
    for part in parts:
        escaped_parts.append(re.escape(part))
    body = r"[\s_\-]+".join(escaped_parts)

    #-------------------------------------------------------------------
    if is_ascii_word(word):
        # 영문 : 앞뒤가 영문자 · 숫자가 아님 (밑줄은 경계)
        pattern_text = r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])"
    #-------------------------------------------------------------------
    else:
        # 한국어 : 앞은 한글 · 영문 · 숫자가 아님 ('급' 뒤는 허용), 뒤는 한글이 아니거나 붙는 조사
        left = r"(?:(?<![가-힣A-Za-z0-9])|(?<=급))"
        right = r"(?=[^가-힣]|$|[" + KOREAN_SUFFIX_CHARS + r"])"
        pattern_text = left + body + right
    return re.compile(pattern_text, re.IGNORECASE)


#------------------------------------------------------------------
# 부정어 하나의 정규식을 만든다.
# -in : word:str = 'NOT' 또는 '아님' 또는 'NON-'
# -out: pattern = 컴파일된 정규식 (대소문자 무시)
#------------------------------------------------------------------
def negation_pattern(word:str):
    body = re.escape(word).replace(r"\ ", r"\s*")   # '공개 가능' 은 '공개가능' 도 잡게
    if is_ascii_word(word):
        # 영문 : 앞은 영문자가 아님, 뒤는 (하이픈으로 끝나는 'NON-' 이 아니면) 영문자가 아님
        right = r"(?![A-Za-z])"
        if word.endswith("-"):
            right = ""
        return re.compile(r"(?<![A-Za-z])" + body + right, re.IGNORECASE)
    return re.compile(body)


#######################################################################################################
# 대조
#######################################################################################################

#------------------------------------------------------------------
# 'NO' 가 번호 약어인지 본다. ('DWG NO.' · 'PART NO ITAR-77' → 부정이 아님)
# -in : window_text:str = 창 글, match = 창 안 'NO' 일치
# -out: is_number:bool
#------------------------------------------------------------------
def is_number_abbreviation(window_text:str, match) -> bool:
    if match.group(0).lower() != "no":
        return False
    # 1) 뒤에 '.' ':' '#' 이 붙으면 번호
    after_text = window_text[match.end():match.end() + 1]
    if after_text in (".", ":", "#"):
        return True
    # 2) 앞 낱말이 번호 약어 앞말이면 번호 (창 밖 앞 글까지 봐야 해서 호출한 쪽이 앞 글을 넉넉히 줌)
    before_words = re.findall(r"[A-Za-z]+", window_text[:match.start()])
    if before_words and before_words[-1].lower() in NUMBER_ABBREV_PREFIXES:
        return True
    return False


#------------------------------------------------------------------
# 키워드 일치 하나에 부정어가 붙었는지 본다. (FR-003a)
# -in : text:str = 글 전체, start · end:int = 키워드 위치
# -in : negations:list · window:dict = normalize_marking_config 결과
# -out: negation_word:str = 찾은 부정어 (없으면 "")
# -out: snippet:str = 키워드와 부정어를 함께 담은 글 조각 (없으면 "")
#------------------------------------------------------------------
def find_negation(text:str, start:int, end:int, negations:list, window:dict):
    # 1) 앞 창 : 키워드 앞 before 자, 끊는 기호가 있으면 그 뒤부터
    before_start = max(0, start - window["before"])
    before_text = text[before_start:start]
    stop_positions = [stop.end() for stop in CLAUSE_STOP_PATTERN.finditer(before_text)]
    if stop_positions:
        before_start += stop_positions[-1]
        before_text = text[before_start:start]
    # 번호 약어 확인용 앞 글 (창보다 넉넉히 — 'DRAWING NO ' 의 DRAWING 까지)
    context_start = max(0, before_start - 12)
    context_text = text[context_start:start]

    # 2) 뒤 창 : 키워드 뒤 after 자, 끊는 기호에서 멈춤
    after_text = text[end:end + window["after"]]
    stop_match = CLAUSE_STOP_PATTERN.search(after_text)
    if stop_match:
        after_text = after_text[:stop_match.start()]

    # 3) 부정어마다 방향에 맞는 창에서 찾기
    for negation in negations:
        side = negation["side"]
        pattern = negation["pattern"]
        is_ascii = is_ascii_word(negation["word"])

        #-------------------------------------------------------------------
        # 앞 창 (before · both, 영문은 늘 앞 창도 봄)
        if side in ("before", "both"):
            for match in pattern.finditer(before_text):
                # 번호 약어 'NO' 는 넉넉한 앞 글로 다시 판단
                offset_in_context = before_start - context_start
                context_match = pattern.search(context_text, offset_in_context + match.start())
                if context_match is not None and is_number_abbreviation(window_text=context_text, match=context_match):
                    continue
                snippet = text[before_start + match.start():end]
                return negation["word"], snippet

        #-------------------------------------------------------------------
        # 뒤 창 (after · both). 영문 before 부정어도 키워드와 기호 · 공백만 사이에 두면 부정 ('ITAR: NO')
        check_after = side in ("after", "both")
        if is_ascii and side == "before":
            check_after = True
        if not check_after:
            continue
        for match in pattern.finditer(after_text):
            between_text = after_text[:match.start()]
            if is_ascii and side == "before":
                # 영문 : 'ITAR: NO' 처럼 ':' '=' 로 이어지거나, 공백만 두고 글 끝에 올 때만 ('CONFIDENTIAL - NOT FOR RELEASE' 는 긍정)
                is_key_value = ASCII_BETWEEN_PATTERN.match(between_text) is not None
                is_at_end = between_text.strip() == "" and after_text[match.end():].strip() == ""
                if not (is_key_value or is_at_end):
                    continue
            if not is_ascii:
                # 한국어 : 사이 한글이 많으면 다른 말을 부정하는 것 ('대외비이므로 공개 아님')
                between_korean = re.findall(r"[가-힣]", between_text)
                if len(between_korean) > MAX_KOREAN_BETWEEN_CHARS:
                    continue
                # '… 공개 아님' 은 '공개' 를 부정 (= 비공개) → 키워드 부정이 아님
                if negation["word"] != PUBLIC_WORD and between_text.strip().endswith(PUBLIC_WORD):
                    continue
            # 뒤 'NO' 도 번호 약어면 아님 ('ITAR NO. 3')
            if is_number_abbreviation(window_text=after_text, match=match):
                continue
            snippet = text[start:end + match.end()]
            return negation["word"], snippet

    return "", ""


#------------------------------------------------------------------
# 글 하나에서 키워드 일치를 찾는다. (긍정 · 부정으로 나눔)
# -in : text:str = '본 도면은 대외비 아님'
# -in : config:dict = normalize_marking_config 결과
# -out: positives:list = [{'word','grade','review','start','end'}]
# -out: negatives:list = [{'word','grade','negation','snippet'}]
#------------------------------------------------------------------
def match_text(text:str, config:dict):
    positives:list = []
    negatives:list = []
    if not text:
        return positives, negatives
    scan_text = text[:MAX_SCAN_TEXT_CHARS]

    # 이미 잡힌 자리 (긴 키워드부터 찾으므로, 그 안의 짧은 키워드는 건너뜀)
    taken_spans:list = []

    for keyword in config["keywords"]:
        for match in keyword["pattern"].finditer(scan_text):
            start = match.start()
            end = match.end()

            # 1) 더 긴 키워드 자리와 겹치면 건너뜀 ('군사기밀' 안의 '군사' · 'TOP SECRET' 안의 'SECRET')
            is_overlapped = False
            for taken_start, taken_end in taken_spans:
                if start < taken_end and end > taken_start:
                    is_overlapped = True
                    break
            if is_overlapped:
                continue
            taken_spans.append((start, end))

            # 2) 부정어 확인
            negation_word, snippet = find_negation(text=scan_text, start=start, end=end,
                                                   negations=config["negations"], window=config["window"])
            if negation_word:
                negatives.append({"word": keyword["word"], "grade": keyword["grade"],
                                  "negation": negation_word, "snippet": " ".join(snippet.split())})
            else:
                positives.append({"word": keyword["word"], "grade": keyword["grade"], "review": keyword["review"],
                                  "start": start, "end": end})
    return positives, negatives


#------------------------------------------------------------------
# 긴 글을 키워드 둘레만 남기고 줄인다. (표시 신호 한 줄이 너무 길지 않게)
# -in : text:str, start · end:int = 키워드 위치
# -option : max_chars:int = 최대 길이 (default=MAX_VALUE_CHARS)
# -out: short_text:str = '…앞 글 대외비 뒤 글…'
#------------------------------------------------------------------
def shorten_around(text:str, start:int, end:int, max_chars:int=MAX_VALUE_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    margin = max(0, (max_chars - (end - start)) // 2)
    cut_start = max(0, start - margin)
    cut_end = min(len(text), cut_start + max_chars)
    short_text = text[cut_start:cut_end]
    if cut_start > 0:
        short_text = "…" + short_text
    if cut_end < len(text):
        short_text = short_text + "…"
    return short_text


#######################################################################################################
# markings 만들기
#######################################################################################################

#------------------------------------------------------------------
# 대조할 곳(출처) 목록을 만든다. => (where, value, scan_text) 모음
# -in : meta:dict = 워커 meta (layers · blocks · attributes · custom_properties · xrefs · security_classification · properties …)
# -in : texts:list = 뽑은 글, titleblock_texts:list = 표제란 영역 글
# -out: sources:list = [('레이어', 'ITAR_CONTROLLED', 'ITAR_CONTROLLED'), ('블록 속성', 'SECURITY=대외비', 'SECURITY 대외비'), ...]
#------------------------------------------------------------------
def collect_sources(meta:dict, texts:list, titleblock_texts:list) -> list:
    sources:list = []
    attribute_texts:set = set()   # 블록 속성으로 이미 본 'TAG: 값' 글 (도면 글에서 다시 세지 않게)

    # 1) 레이어 · 블록 이름 (기본 레이어 '0' · 'Defpoints' 는 워커가 이미 뺌)
    for layer_name in meta.get("layers", []) or []:
        sources.append(("레이어", str(layer_name), str(layer_name)))
    for block_name in meta.get("blocks", []) or []:
        sources.append(("블록 이름", str(block_name), str(block_name)))

    # 2) 블록 속성 (태그와 값 둘 다 대조 — 태그 'ITAR_CLASS' 나 값 '대외비')
    for attribute in meta.get("attributes", []) or []:
        tag = str(attribute.get("tag", ""))
        value = str(attribute.get("value", ""))
        sources.append(("블록 속성", f"{tag}={value}", f"{tag} : {value}"))
        attribute_texts.add(f"{tag}: {value}")

    # 3) 도면 특성 (custom_properties) · 상용 원본 속성 (properties)
    for property_name, property_value in (meta.get("custom_properties", {}) or {}).items():
        sources.append(("도면 특성", f"{property_name}={property_value}", f"{property_name} : {property_value}"))
    for property_name, property_value in (meta.get("properties", {}) or {}).items():
        sources.append(("상용 원본 속성", f"{property_name}={property_value}", f"{property_name} : {property_value}"))

    # 4) 외부 참조 경로 (경로 글자만 대조 — 그 파일은 읽지 않음, spec Edge Case)
    for xref in meta.get("xrefs", []) or []:
        xref_text = f"{xref.get('name', '')} {xref.get('path', '')}"
        sources.append(("외부 참조", str(xref.get("path", "") or xref.get("name", "")), xref_text))

    # 5) STEP 보안분류 (워커가 같은 값을 '보안 분류: 값' 글로도 넣으므로 그 글은 도면 글에서 다시 세지 않음)
    for security_value in meta.get("security_classification", []) or []:
        sources.append(("STEP 보안분류", str(security_value), str(security_value)))
        attribute_texts.add(f"보안 분류: {security_value}")

    # 6) 작성 정보 (설명 · 파일 이름 · 프로젝트 · 주석)
    for field_name, field_label in (("description", "설명"), ("file_name", "파일 이름"), ("project_name", "프로젝트"),
                                    ("comment", "주석"), ("doc_label", "문서 이름")):
        field_value = meta.get(field_name, "")
        if field_value:
            sources.append((f"작성 정보 {field_label}", str(field_value), str(field_value)))

    # 7) 글 : 표제란 영역 글은 '표제란', 나머지는 '도면 글' (블록 속성으로 이미 본 글은 뺌)
    titleblock_set = set(titleblock_texts or [])
    for text in titleblock_texts or []:
        if text in attribute_texts:
            continue   # 표제란 블록 속성 'TAG: 값' 은 '블록 속성' 으로 이미 봄 (같은 표시를 두 줄로 내지 않게)
        sources.append(("표제란", text, text))
    for text in texts or []:
        if text in titleblock_set or text in attribute_texts:
            continue
        sources.append(("도면 글", text, text))
    return sources


#------------------------------------------------------------------
# 흩어진 신호를 사전과 대조해 markings 를 만든다. (FR-002 · FR-003a · FR-003b)
# -in : meta:dict = 워커 meta, texts:list = 뽑은 글
# -in : titleblock_texts:list = 표제란 영역 글 (없으면 [])
# -in : config:dict = normalize_marking_config 결과
# -out: markings:dict = {
#         'layers_flagged': ['ITAR_CONTROLLED'],
#         'xrefs': [{'name','path'}],                         # 외부 참조 전부 (사전과 상관없이)
#         'attr_tags_flagged': [{'tag','value'}],
#         'keywords_found': [{'word','grade','where','value','review'}],
#         'negated': [{'word','negation','where','value','text'}],
#         'step_security': [...],
#         'marking_grade': 'C' | 'S' | None,                 # 긍정 일치 중 최고 등급
#         'review_grade': 'C' | 'S' | None,                  # 그중 review=true 키워드만의 최고 등급 (트리아지용)
#       }
#------------------------------------------------------------------
def extract_markings(meta:dict, texts:list, titleblock_texts:list, config:dict) -> dict:
    assert isinstance(config, dict), f'config must be dict'
    if meta is None:
        meta = {}

    markings:dict = {
        "layers_flagged": [],
        "xrefs": list(meta.get("xrefs", []) or []),
        "attr_tags_flagged": [],
        "keywords_found": [],
        "negated": [],
        "step_security": list(meta.get("security_classification", []) or []),
        "marking_grade": None,
        "review_grade": None,
    }
    seen_found:set = set()     # (where, value, word) 중복 방지
    seen_negated:set = set()

    # 1) 출처마다 대조
    sources = collect_sources(meta=meta, texts=texts, titleblock_texts=titleblock_texts)
    for where, value, scan_text in sources:
        positives, negatives = match_text(text=scan_text, config=config)

        # 1-1) 긍정 일치
        for positive in positives:
            found_key = (where, value, positive["word"])
            if found_key in seen_found:
                continue
            seen_found.add(found_key)
            shown_value = value
            if where in ("표제란", "도면 글"):
                shown_value = shorten_around(text=value, start=positive["start"], end=positive["end"])
            markings["keywords_found"].append({
                "word": positive["word"], "grade": positive["grade"], "where": where,
                "value": shown_value, "review": positive["review"],
            })

            # 등급 계산 (FR-003b) — review=true 만 따로 (FR-004a)
            markings["marking_grade"] = higher_marking_grade(markings["marking_grade"], positive["grade"])
            if positive["review"]:
                markings["review_grade"] = higher_marking_grade(markings["review_grade"], positive["grade"])

            # 출처별 목록
            if where == "레이어" and value not in markings["layers_flagged"]:
                markings["layers_flagged"].append(value)
            if where == "블록 속성":
                tag, _, attribute_value = value.partition("=")
                flagged = {"tag": tag, "value": attribute_value}
                if flagged not in markings["attr_tags_flagged"]:
                    markings["attr_tags_flagged"].append(flagged)

        # 1-2) 부정 일치 (등급 · 검토에 세지 않음)
        for negative in negatives:
            negated_key = (where, value, negative["word"], negative["snippet"])
            if negated_key in seen_negated:
                continue
            seen_negated.add(negated_key)
            markings["negated"].append({
                "word": negative["word"], "negation": negative["negation"], "where": where,
                "value": value[:MAX_VALUE_CHARS], "text": negative["snippet"],
            })
    return markings


#------------------------------------------------------------------
# 두 표시 등급 중 높은 쪽을 고른다. (None 은 '없음')
# -in : grade_a = 'S' 또는 None, grade_b = 'C'
# -out: grade = 'C'
#------------------------------------------------------------------
def higher_marking_grade(grade_a, grade_b):
    if grade_a is None:
        return grade_b
    if grade_b is None:
        return grade_a
    if GRADE_RANK.get(grade_b, 0) > GRADE_RANK.get(grade_a, 0):
        return grade_b
    return grade_a


#------------------------------------------------------------------
# markings 에 판정 글에 보일 것(긍정 · 부정)이 있는지 본다.
# -in : markings:dict (None 이어도 됨)
# -out: has_signal:bool
#------------------------------------------------------------------
def has_marking_signal(markings) -> bool:
    if not markings:
        return False
    return bool(markings.get("keywords_found")) or bool(markings.get("negated"))


#------------------------------------------------------------------
# [표시 신호] 절의 줄들을 만든다. => 등급 높은 표시부터, 부정 표시는 맨 뒤 (spec Edge Case · US2 수용 5)
# => 같은 출처 · 값에 키워드가 여럿이면 한 줄로 (등급은 가장 높은 것)
# -in : markings:dict
# -out: lines:list = ['- 레이어: ITAR_CONTROLLED (C)', '- (부정) 대외비 아님 — 도면 글', ...]
#------------------------------------------------------------------
def build_markings_lines(markings:dict) -> list:
    # 1) 긍정 : (출처, 값) 별로 최고 등급
    grouped:dict = {}
    order:list = []
    for found in markings.get("keywords_found", []):
        group_key = (found["where"], found["value"])
        if group_key not in grouped:
            grouped[group_key] = found["grade"]
            order.append(group_key)
        else:
            grouped[group_key] = higher_marking_grade(grouped[group_key], found["grade"])

    # 2) 등급 높은 것부터 (같은 등급은 찾은 순서)
    positive_entries:list = []
    for index, group_key in enumerate(order):
        grade = grouped[group_key]
        positive_entries.append((-GRADE_RANK.get(grade, 0), index, group_key, grade))
    positive_entries.sort()

    lines:list = []
    for _, _, group_key, grade in positive_entries:
        where, value = group_key
        lines.append(f"- {where}: {value} ({grade})")

    # 3) 부정 표시 (같은 조각은 한 번만)
    shown_negated:set = set()
    for negated in markings.get("negated", []):
        negated_key = (negated["text"], negated["where"])
        if negated_key in shown_negated:
            continue
        shown_negated.add(negated_key)
        lines.append(f"- (부정) {negated['text']} — {negated['where']}")
    return lines


#------------------------------------------------------------------
# 근거(rationale)에 넣을 표시 신호 요약 글들을 만든다. (FR-005, US1 수용 1 · 2, US2 수용 4)
# -in : markings:dict
# -in : judged_code:str = 내용 판정 등급 'C' | 'S' | 'O'
# -option : max_items:int = 요약에 보일 최대 표시 수 (default=5)
# -out: parts:list = ['표시 신호: 레이어 ITAR_CONTROLLED · 블록 속성 SECURITY=대외비 (표시 등급 C)',
#                     '표시 신호 있으나 내용 근거 부족 (표시 C > 판정 O)', '표시 신호 충돌: 긍정 1 · 부정 1']
#------------------------------------------------------------------
def build_markings_rationale(markings:dict, judged_code:str, max_items:int=5) -> list:
    parts:list = []
    if not has_marking_signal(markings):
        return parts

    found_list = markings.get("keywords_found", [])
    negated_list = markings.get("negated", [])
    marking_grade = markings.get("marking_grade")

    # 1) 긍정 표시 요약 (등급 높은 것부터, (출처, 값) 한 번씩)
    if found_list:
        labels:list = []
        for line in build_markings_lines(markings={"keywords_found": found_list}):
            label = line[2:]                    # '- ' 떼기
            label = label.rsplit(" (", 1)[0]    # ' (C)' 떼기
            labels.append(label.replace(": ", " ", 1))
        shown_labels = labels[:max_items]
        summary = " · ".join(shown_labels)
        hidden_count = len(labels) - len(shown_labels)
        if hidden_count > 0:
            summary += f" 외 {hidden_count}건"
        parts.append(f"표시 신호: {summary} (표시 등급 {marking_grade})")

        # 2) 표시가 판정보다 높으면 '내용 근거 부족' (표시만으로 올리지 않았음을 밝힘)
        if marking_grade and GRADE_RANK.get(marking_grade, 0) > GRADE_RANK.get(judged_code, 0):
            parts.append(f"표시 신호 있으나 내용 근거 부족 (표시 {marking_grade} > 판정 {judged_code})")

    # 3) 부정 표시
    if found_list and negated_list:
        parts.append(f"표시 신호 충돌: 긍정 {len(found_list)} · 부정 {len(negated_list)}")
    elif negated_list:
        negated_texts:list = []
        for negated in negated_list[:max_items]:
            negated_texts.append(negated["text"])
        parts.append(f"부정 표시만 있음 (상향 근거 아님): {' · '.join(negated_texts)}")
    return parts


#######################################################################################################
# 판정 글 절 맞추기 (FR-004)
#######################################################################################################

#------------------------------------------------------------------
# 머리말 + 줄 목록을 글자 수 · 줄 수 상한 안에 맞춘다. => 넘치면 앞에서부터 들어가는 만큼만, 끝에 '- …외 N건'
# -in : heading:str = '[표시 신호] (참고용 — 표시만으로 등급을 정하지 않음)'
# -in : lines:list = ['- 레이어: ITAR_CONTROLLED (C)', ...]
# -in : max_chars:int = 절 전체(머리말 · 줄바꿈 포함) 최대 글자 수 (0 이하면 상한 없음)
# -option : max_lines:int = 줄 최대 개수 (머리말 · '…외' 줄 빼고, default=0 → 상한 없음)
# -out: section_lines:list = 머리말 포함 들어간 줄들 (lines 가 비면 [])
# -out: used_lines:list = 들어간 원래 줄들 (머리말 · '…외' 줄 빼고)
#------------------------------------------------------------------
def fit_section(heading:str, lines:list, max_chars:int, max_lines:int=0):
    section_lines:list = []
    used_lines:list = []
    if not lines:
        return section_lines, used_lines

    no_char_limit = max_chars <= 0
    if not no_char_limit and len(heading) > max_chars:
        return section_lines, used_lines   # 머리말도 안 들어가면 절을 통째로 뺌

    section_lines.append(heading)
    used_chars = len(heading)
    for index, line in enumerate(lines):
        # 1) 줄 수 상한
        if max_lines > 0 and len(used_lines) >= max_lines:
            break
        # 2) 글자 수 상한 : 이 줄 + 줄바꿈 1자, 그리고 뒤에 남는 줄이 있으면 '…외 N건' 줄 자리도 남겨 둠
        line_cost = len(line) + 1
        remaining_after = len(lines) - index - 1
        reserve = 0
        if remaining_after > 0:
            reserve = len(f"\n- …외 {remaining_after}건")
        if not no_char_limit and used_chars + line_cost + reserve > max_chars:
            break
        section_lines.append(line)
        used_lines.append(line)
        used_chars += line_cost

    # 3) 못 넣은 줄 수 → '- …외 N건' (자리가 있을 때만)
    hidden_count = len(lines) - len(used_lines)
    if hidden_count > 0:
        more_line = f"- …외 {hidden_count}건"
        if no_char_limit or used_chars + len(more_line) + 1 <= max_chars:
            section_lines.append(more_line)
    return section_lines, used_lines
