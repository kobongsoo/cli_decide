#----------------------------------------------------------------------
# 판정 근거 민감값 가림 (MD-038)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : 서버(app.py) · 콜백 · 웹 화면 · MCP 어댑터가 근거를 내보내기 직전에 부른다
# - 출처 : cli_decide/specs/MD-038-evidence-redact/spec.md
#----------------------------------------------------------------------
# 어떻게 가리나:
#   1) 원문 발췌('추출 텍스트:' · '대사:' · '도면 글:' 뒤)는 통째로 '[주민등록번호 1건 · 인명 1건 가림]' 으로 바꾼다
#      => 규칙이 놓친 이름이 있어도 발췌 자체가 나가지 않게
#   2) 그림 설명처럼 까닭을 알려 주는 글은 남기고 그 안의 값만 '[주민등록번호]' 로 바꾼다
#   3) 무엇을 몇 개 가렸는지는 rationale.redacted, 가렸는지 여부는 rationale.redaction 에 적는다
# 지키는 것:
#   => 등급 · 확률 · 조문 범위는 읽기만 한다. 결과 DB 에 저장된 근거는 바꾸지 않는다 (나갈 때만 가림)
#   => 가리다 실패하면 원문 대신 고정 문구를 내보낸다
#   => 원래 값 · 해시는 로그에 남기지 않는다 (유형별 개수만)
#   => 파일 이름 · 경로(input_path, 압축 안 파일 이름)는 어느 문서인지 알아야 하므로 가리지 않는다
#----------------------------------------------------------------------
# 호출 예시
# from src.server.evidence_redact import redact_response_dict
# safe = redact_response_dict(response=response_dict, channel="callback", settings=settings)
#----------------------------------------------------------------------

import copy
import hashlib
import hmac
import os
import re
import secrets
from typing import Dict, List, Optional, Tuple

from src.server.sensitive_types import ALL_TYPE_NAMES, SENSITIVE_TYPES, find_sensitive

#----------------------------------------------------------------------
# 전역 변수들 선언
#----------------------------------------------------------------------
MODE_REDACT = "redact"
MODE_RAW = "raw"
CHANNELS = ("response", "jobs", "callback", "results_api", "web_ui", "mcp", "addin")   # [bong][2026-12-30] MD-046 addin = Word 작업창
KEYWORD_MODES = ("none", "custom_only", "all")
GRADE_CODES = ("C", "S", "O")

# settings.yaml 에 EVIDENCE_REDACT 절이 없거나 키가 빠졌을 때
DEFAULT_REDACT_SETTINGS = {
    "ENABLED": False,
    "GRADES": ["C"],
    "TYPES": list(ALL_TYPE_NAMES),
    "KEYWORDS": "custom_only",
    "CHANNELS": {},                          # 빠진 채널은 redact
    "STORE": MODE_RAW,
    "HASH_SECRET": "env:MOAI_REDACT_SECRET",
}

HASH_CHARS = 12
MIN_CUT_CHARS = 100                          # 근거의 설명 · 발췌는 100자 또는 200자에서 잘린다
FAILED_TEXT = "근거 가림 실패 — 관리자에게 문의하세요."
CUSTOM_TERM = "custom_term"
CUSTOM_TERM_TEXT = "사용자 정의 낱말"
LEXICON_TEXT = "사전 낱말"
CUT_VALUE = "cut_value"
CUT_VALUE_TEXT = "잘린 값"
EXCERPT_TEXT = "원문 발췌"
# 글 끝에 남은 번호 · 이메일 조각 (숫자 4자 이상 이어지거나 '@' 가 든 것)
CUT_TAIL_PATTERN = re.compile(r"(?:\d[\d .‐‑–—-]{3,}|[\w.+-]+@\S*)$")

# 원문 발췌를 알리는 말 → 위치 이름. 이 뒤의 글은 통째로 바꾼다
EXCERPT_LABELS = {
    "추출 텍스트: ": "그림 속 글",
    "개인정보 감지로 등급 상향: ": "그림 속 글",
    "대사: ": "대사",
    "도면 글: ": "도면 글",
}
# 발췌 뒤에 서버가 덧붙이는 근거의 첫머리. 여기서 발췌가 끝난 것으로 본다
#   => 목록에 없는 말이 뒤에 오면 그것까지 함께 가려진다 (정보가 줄 뿐 원문이 새지는 않음)
SYSTEM_STARTS = ("추출 텍스트: ", "개인정보 감지로 등급 상향: ", "대사: ", "도면 글: ", "탐지기 ", "원본 지문 ", "하위 항목 ",
                 "겹치지 않은 글 약 ", "예시 유형 ", "문서유형", "업무 ", "내용 판정", "표제란 ", "[원문 발췌", "[주민등록번호")

# 글이 아니라 식별 · 판정 값이라 훑지 않는 칸 (지문 · 시각에 든 숫자를 전화번호로 잘못 가리지 않게)
SKIP_KEYS = {
    "id", "code", "label", "status", "source_type", "input_path", "path", "path_in_container", "deciding_child", "sha256",
    "content_sha256", "policy_version", "policy_components", "policy_loaded_at", "engine_version", "models", "probs",
    "review_status", "review_reason", "provisional_grade", "final_grade", "pending_grade", "grade_source", "created_at",
    "timestamp", "reviewed_at", "reviewer", "approver", "range", "options", "options_json", "display", "redacted", "redaction",
    "set_at", "decided_at", "label_id", "published_on",
}
# 가리기에 실패했을 때도 남겨도 되는 칸 (글이 들어가지 않는 칸만)
SAFE_KEYS = {
    "id", "request_id", "batch_id", "job_id", "doc_id", "source_type", "input_path", "status", "elapsed_ms", "created_at", "timestamp",
    "label", "code", "confidence", "probs", "review_status", "review_reason", "provisional_grade", "final_grade",
    "manual_override", "grade_source", "policy_version", "engine_version", "content_sha256",
}

_g_random_secret = secrets.token_hex(16)     # HASH_SECRET 이 없을 때 쓰는 임의 값 (메모리에만, 다시 켜면 달라짐)


#------------------------------------------------------------------
# 설정을 검사하고 기본값을 채운다.
#   => 틀린 값은 가장 강하게 가리는 값으로 바꾸고, 무엇이 틀렸는지 돌려준다 (오타 때문에 원문이 새지 않게)
# -in : settings:dict = settings.yaml 전체
# -out: redact_settings:dict = 기본값 + 설정값, errors:list = ["CHANNELS 에 모르는 이름: 'webui'", …]
#------------------------------------------------------------------
def merge_redact_settings(settings:Optional[dict]) -> Tuple[dict, List[str]]:
    errors:List[str] = []
    redact_settings = copy.deepcopy(DEFAULT_REDACT_SETTINGS)
    section = (settings or {}).get("EVIDENCE_REDACT") or {}
    for key, value in section.items():
        if value is not None:
            redact_settings[key] = value

    # 1) 켜기 : 참 · 거짓이 아니면 켠 것으로
    if not isinstance(redact_settings["ENABLED"], bool):
        errors.append("ENABLED 는 true 또는 false 여야 합니다 → 켠 것으로 봄")
        redact_settings["ENABLED"] = True

    # 2) 등급 · 유형 : 모르는 값이 있거나 비었으면 모두
    for key, allowed in (("GRADES", GRADE_CODES), ("TYPES", ALL_TYPE_NAMES)):
        values = redact_settings[key]
        is_ok = isinstance(values, list) and len(values) > 0 and all(value in allowed for value in values)
        if not is_ok:
            errors.append(f"{key} 값이 틀립니다 → {list(allowed)} 모두 가림")
            redact_settings[key] = list(allowed)

    # 3) 낱말
    if redact_settings["KEYWORDS"] not in KEYWORD_MODES:
        errors.append(f"KEYWORDS 는 {' | '.join(KEYWORD_MODES)} 중 하나여야 합니다 → all")
        redact_settings["KEYWORDS"] = "all"

    # 4) 채널 : 빠졌거나 틀리면 redact
    given_channels = redact_settings["CHANNELS"]
    if not isinstance(given_channels, dict):
        errors.append("CHANNELS 는 '채널: redact|raw' 목록이어야 합니다 → 모두 redact")
        given_channels = {}
    channels:Dict[str, str] = {}
    for channel in CHANNELS:
        mode = given_channels.get(channel, MODE_REDACT)
        if mode not in (MODE_REDACT, MODE_RAW):
            errors.append(f"CHANNELS.{channel} 값이 틀립니다 (redact | raw) → redact")
            mode = MODE_REDACT
        channels[channel] = mode
    for channel in given_channels:
        if channel not in CHANNELS:
            errors.append(f"CHANNELS 에 모르는 이름: '{channel}' (쓸 수 있는 값: {' · '.join(CHANNELS)})")
    redact_settings["CHANNELS"] = channels

    # 5) 저장 전 가림은 2단계
    if redact_settings["STORE"] != MODE_RAW:
        errors.append("STORE 는 아직 raw 만 됩니다 → 결과 DB 에는 원문 근거가 그대로 저장됨")
        redact_settings["STORE"] = MODE_RAW
    return redact_settings, errors


#------------------------------------------------------------------
# 해시에 섞을 비밀값 (env:이름 이면 환경변수). 없으면 이 프로세스의 임의 값
# -out: secret:str, is_random:bool
#------------------------------------------------------------------
def hash_secret(redact_settings:dict) -> Tuple[str, bool]:
    text = str(redact_settings.get("HASH_SECRET") or "").strip()
    if text.startswith("env:"):
        text = os.environ.get(text[len("env:"):], "").strip()
    if text:
        return text, False
    return _g_random_secret, True


#------------------------------------------------------------------
# 지금 설정의 짧은 지문 (비밀값은 넣지 않음)
#------------------------------------------------------------------
def settings_fingerprint(redact_settings:dict) -> str:
    # [bong][2026-12-30] MD-046 : addin 이 기본값(redact)이면 뺌 → 애드인을 안 쓰는 서버의 지문이 전과 같음
    channels = {name: mode for name, mode in redact_settings["CHANNELS"].items() if name != "addin" or mode != MODE_REDACT}
    parts = [str(redact_settings[key]) for key in ("GRADES", "TYPES", "KEYWORDS")] + [str(channels)]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:8]


#######################################################################################################
# 결과 하나를 가리는 동안의 기록 (무엇을 어디서 몇 번 가렸는지)
#######################################################################################################
class RedactionPass:

    #------------------------------------------------------------------
    # -in : redact_settings:dict = merge_redact_settings 결과
    # -in : terms:dict = {'청룡사업 계획서': 'detector:det_007'} 가릴 고객 낱말 → 출처
    # -in : place_names:dict = {'대사': '03:12~03:40 구간 대사'} 발췌 위치 이름을 더 자세히
    # -option : known_names:set = 이 결과의 다른 칸에서 이름으로 확인된 말 (직함 없이 나와도 가림)
    #------------------------------------------------------------------
    def __init__(self, redact_settings:dict, terms:Dict[str, str], place_names:Dict[str, str], known_names:Optional[set] = None):
        self.types = redact_settings["TYPES"]
        self.secret = hash_secret(redact_settings)[0].encode("utf-8")
        self.terms = terms
        self.place_names = place_names
        self.name_pattern = re.compile("|".join(re.escape(name) for name in known_names)) if known_names else None
        self.items:Dict[tuple, dict] = {}    # (유형, 해시, 위치) → 가린 항목
        # 긴 낱말부터 : '청룡사업 계획서' 를 '청룡사업' 이 먼저 먹지 않게
        ordered_terms = sorted(terms, key=len, reverse=True)
        self.term_pattern = re.compile("|".join(re.escape(term) for term in ordered_terms)) if ordered_terms else None

    # 가린 값 하나를 적는다 (값 자체는 해시로만)
    def add(self, type_name:str, value:str, where:str, source:str = ""):
        normalized = re.sub(r"[\W_]", "", value).lower()       # 띄어쓰기 · 붙임표가 달라도 같은 값이면 같은 해시
        digest = hmac.new(self.secret, f"{type_name}:{normalized}".encode("utf-8"), hashlib.sha256).hexdigest()[:HASH_CHARS]
        key = (type_name, digest, where)
        if key not in self.items:
            item = {"type": type_name, "count": 0, "where": where, "hash": digest}
            if source:
                item["source"] = source
            self.items[key] = item
        self.items[key]["count"] += 1

    #------------------------------------------------------------------
    # 글 하나에서 가릴 자리를 찾는다.
    # -in : text:str, where:str = 위치 이름, cut_ends:list = 글이 잘렸을 수 있는 자리들 (글자 위치)
    # -out: spans:list = [(start, end, '주민등록번호'), …] 앞에서부터
    #------------------------------------------------------------------
    def find_spans(self, text:str, where:str, cut_ends:list) -> list:
        spans:list = []

        # 1) 고객 낱말 먼저 (낱말 안의 글자를 이름으로 잡지 않게)
        if self.term_pattern is not None:
            for found in self.term_pattern.finditer(text):
                spans.append((found.start(), found.end(), CUSTOM_TERM_TEXT))
                self.add(type_name=CUSTOM_TERM, value=found.group(), where=where, source=self.terms[found.group()])

        # 2) 민감값
        for match in find_sensitive(text=text, types=self.types):
            is_overlapped = any(match.start < end and start < match.end for start, end, _label in spans)
            if not is_overlapped:
                spans.append((match.start, match.end, SENSITIVE_TYPES[match.type].label_ko))
                self.add(type_name=match.type, value=match.value, where=where)

        # 다른 칸에서 이름으로 확인된 말 : '성명 홍길동' 이 발췌에 있었으면 설명의 '홍길동의 …' 도
        if self.name_pattern is not None:
            for found in self.name_pattern.finditer(text):
                if not any(found.start() < end and start < found.end() for start, end, _label in spans):
                    spans.append((found.start(), found.end(), SENSITIVE_TYPES["person"].label_ko))
                    self.add(type_name="person", value=found.group(), where=where)

        # 3) 잘린 끝에 남은 번호 · 이메일 조각 ('…010-1234-5', '…hong@a')
        for cut_end in cut_ends:
            tail = CUT_TAIL_PATTERN.search(text, 0, cut_end)
            if tail is not None and not any(tail.start() < end and start < tail.end() for start, end, _label in spans):
                spans.append((tail.start(), tail.end(), CUT_VALUE_TEXT))
                self.add(type_name=CUT_VALUE, value=tail.group(), where=where)

        spans.sort()
        return spans

    #------------------------------------------------------------------
    # 값만 바꾼다 : '홍길동의 징계 의결서' → '[인명]의 징계 의결서'
    #------------------------------------------------------------------
    def replace_values(self, text:str, where:str) -> str:
        # 그림 설명은 앞 100자만 근거에 실리므로, 설명이 100자 이상이면 그 끝이 잘렸다고 본다
        cut_ends:list = []
        for found in re.finditer(r"(?:이미지|그림) 분석: (?P<description>.*?)(?= \| |$)", text, flags=re.DOTALL):
            if len(found.group("description")) >= MIN_CUT_CHARS:
                cut_ends.append(found.start("description") + MIN_CUT_CHARS)
        pieces:list = []
        last_end = 0
        for start, end, label in self.find_spans(text=text, where=where, cut_ends=cut_ends):
            pieces.append(text[last_end:start])
            pieces.append(f"[{label}]")
            last_end = end
        pieces.append(text[last_end:])
        return "".join(pieces)

    #------------------------------------------------------------------
    # 발췌를 통째로 요약으로 바꾼다 : '성명 홍길동 …' → '[인명 1건 가림]'
    #------------------------------------------------------------------
    def replace_excerpt(self, text:str, where:str) -> str:
        if re.fullmatch(r"\[[^\[\]]*가림\]", text.strip()):     # 이미 가린 글 (두 번 가려도 같게)
            return text
        counts:Dict[str, int] = {}
        cut_ends = [len(text)] if len(text) >= MIN_CUT_CHARS else []
        for _start, _end, label in self.find_spans(text=text, where=where, cut_ends=cut_ends):
            counts[label] = counts.get(label, 0) + 1
        if not counts:
            return f"[{EXCERPT_TEXT} 가림]"
        count_text = " · ".join(f"{label} {count}건" for label, count in counts.items())
        return f"[{count_text} 가림]"

    #------------------------------------------------------------------
    # 근거 글 하나 : 발췌는 통째로, 나머지는 값만
    #------------------------------------------------------------------
    def redact_text(self, text:str, where:str) -> str:
        label_pattern = "|".join(re.escape(label) for label in EXCERPT_LABELS)
        end_pattern = r" \| (?=" + "|".join(re.escape(start) for start in SYSTEM_STARTS) + ")"
        pieces:list = []
        position = 0
        while True:
            # 다음 발췌를 찾는다. 글 처음 또는 ' | ' 바로 뒤에 온 말만 발췌 표시로 봄
            found = re.compile(rf"(?:(?<=^)|(?<=\| ))(?:{label_pattern})").search(text, position)
            if found is None:
                rest = text[position:]
                pieces.append(self.replace_values(text=rest, where=where))
                break
            pieces.append(self.replace_values(text=text[position:found.start()], where=where))
            place = EXCERPT_LABELS[found.group()]
            finish = re.compile(end_pattern).search(text, found.end())
            excerpt_end = finish.start() if finish is not None else len(text)
            pieces.append(found.group())
            pieces.append(self.replace_excerpt(text=text[found.end():excerpt_end], where=self.place_names.get(place, place)))
            position = excerpt_end
        return "".join(pieces)

    #------------------------------------------------------------------
    # dict · list 를 끝까지 훑으며 글을 모두 가린다. (새 객체를 만들고 입력은 그대로 둠)
    # -in : value = 결과의 한 칸, where:str = 위치 이름, key:str = 칸 이름
    #------------------------------------------------------------------
    def walk(self, value, where:str, key:str = ""):
        is_name_path = key == "path" and isinstance(value, list)     # 분류체계 경로 ['무기', '청룡사업'] 는 글이라 훑음
        if (key in SKIP_KEYS and not is_name_path) or key.endswith(("_id", "_sha256", "_version", "_at")):
            return value
        #-------------------------------------------------------------------
        if isinstance(value, str):
            if key == "excerpt":                                 # MD-026 결정 구간 발췌
                return self.replace_excerpt(text=value, where=self.place_names.get("문서", where))
            return self.redact_text(text=value, where=where)
        #-------------------------------------------------------------------
        if isinstance(value, dict):
            place = {"titleblock_reading": "표제란", "markings": "도면 표시",
                     "text_markings": "문서 표시"}.get(key, where)   # [bong][2026-12-29] MD-041
            return {child_key: self.walk(value=child, where=place, key=str(child_key)) for child_key, child in value.items()}
        #-------------------------------------------------------------------
        if isinstance(value, list):
            is_children = key == "children"                      # 압축 · 메일 안의 항목
            walked:list = []
            for idx, child in enumerate(value):
                place = f"안에 든 항목 {idx + 1}번째" if is_children else where
                walked.append(self.walk(value=child, where=place))
            return walked
        return value


#------------------------------------------------------------------
# 결과에서 고객이 정한 낱말(탐지기 이름 · 기밀 원본 이름 · 도면 표시 글)을 모은다.
# -in : body:dict = 결과 (rationale 이 든 dict), keywords_mode:str = none | custom_only | all
# -in : lexicon:list = 등급 판단 사전 낱말 (이 밖의 keywords 는 고객 낱말로 봄)
# -out: terms:dict = {낱말: 출처}
#------------------------------------------------------------------
def collect_custom_terms(body:dict, keywords_mode:str, lexicon:Optional[list]) -> Dict[str, str]:
    terms:Dict[str, str] = {}
    if keywords_mode == "none":
        return terms

    def add_term(text, source:str):
        if isinstance(text, str) and len(text.strip()) >= 2 and CUSTOM_TERM_TEXT not in text:    # 이미 가린 이름은 뺌
            terms.setdefault(text.strip(), source)

    # 결과와 그 안의 항목(압축 · 메일)을 모두 본다
    processing = body.get("processing") or {}
    children = [child for child in body.get("children") or processing.get("children") or [] if isinstance(child, dict)]
    for part in [body] + children:
        # 1) 기밀 원본 지문 이름 (MD-027)
        fingerprint = part.get("fingerprint") or {}
        if fingerprint:
            add_term(fingerprint.get("name"), f"fingerprint:{fingerprint.get('id')}")

        # 2) 탐지기 이름 (MD-021) : 고객 분류체계(custom)로 판정했으면 다른 후보 이름도
        taxonomy_result = part.get("taxonomy_result") or {}
        detector = taxonomy_result.get("detector") or {}
        if detector:
            add_term(detector.get("name"), f"detector:{detector.get('id')}")
        if detector or taxonomy_result.get("taxonomy") == "custom":
            for name in _names_in(taxonomy_result):
                add_term(name, "taxonomy:custom")

        # 3) 도면 표시 (MD-010) : 도면에서 그대로 옮긴 글 · 레이어 · 외부 참조 이름
        cad_info = (part.get("processing") or {}).get("cad") or {}
        markings = cad_info.get("markings") or {}
        for list_key in ("keywords_found", "negated", "attr_tags_flagged"):
            for entry in markings.get(list_key) or []:
                if isinstance(entry, dict):
                    add_term(entry.get("value"), "cad_marking")
                    add_term(entry.get("text"), "cad_marking")
        for list_key in ("layers_flagged", "xrefs", "step_security"):
            for entry in markings.get(list_key) or []:
                for name in ([entry] if isinstance(entry, str) else _names_in(entry)):
                    add_term(name, "cad_marking")

        # 4) 이미지 예시 유형 이름 (MD-022)
        rationale = part.get("rationale") or {}
        add_term((rationale.get("fewshot") or {}).get("type"), "fewshot")

        # 5) 사전에 없는 근거 낱말
        if lexicon is not None:
            for keyword in rationale.get("keywords") or part.get("keywords") or []:
                if keyword not in lexicon and keyword not in (CUSTOM_TERM_TEXT, LEXICON_TEXT):
                    add_term(keyword, "keyword")

    # '비밀' 처럼 사전 낱말과 똑같은 것은 고객 낱말이 아님
    for keyword in lexicon or []:
        terms.pop(keyword, None)
    return terms


# dict · list 안의 'name' · 'path_text' 조각을 모두 모은다
def _names_in(value) -> list:
    names:list = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("name", "path_text") and isinstance(child, str):
                names.extend(part.strip() for part in child.split(">"))
            elif key == "path" and isinstance(child, list):
                names.extend(part for part in child if isinstance(part, str))
            else:
                names.extend(_names_in(child))
    elif isinstance(value, list):
        for child in value:
            names.extend(_names_in(child))
    return names


#------------------------------------------------------------------
# 발췌가 문서의 어디인지 : 음성 · 동영상은 결정 구간 시각, 긴 문서는 쪽
# -out: place_names:dict = {'대사': '03:12~03:40 구간 대사', '문서': '3쪽'}
#------------------------------------------------------------------
def excerpt_places(body:dict) -> Dict[str, str]:
    place_names:Dict[str, str] = {}
    processing = body.get("processing") or {}
    for media in (processing.get("audio"), processing.get("video")):
        time_range = ((media or {}).get("deciding_chunk") or {}).get("range")
        if time_range:
            place_names["대사"] = f"{time_range} 구간 대사"

    deciding = ((body.get("document") or processing.get("document") or {}).get("deciding_chunk")) or {}
    page_from = deciding.get("page_from")
    page_to = deciding.get("page_to")
    if page_from and page_to and page_to != page_from:
        place_names["문서"] = f"{page_from}~{page_to}쪽"
    elif page_from:
        place_names["문서"] = f"{page_from}쪽"
    elif deciding:
        place_names["문서"] = f"{deciding.get('index')}번째 구간"
    return place_names


#------------------------------------------------------------------
# 근거 낱말 목록을 설정대로 바꾼다.
# -in : keywords:list = ['비밀', '청룡사업'], terms = 고객 낱말, keywords_mode, lexicon
# -out: ['비밀', '사용자 정의 낱말']  (all 이면 ['사전 낱말', '사용자 정의 낱말'])
#------------------------------------------------------------------
def _redact_keywords(keywords:list, terms:Dict[str, str], keywords_mode:str, pass_:RedactionPass, where:str) -> list:
    replaced:list = []
    for keyword in keywords:
        text = str(keyword)
        if text in (CUSTOM_TERM_TEXT, LEXICON_TEXT):
            shown = text
        elif text in terms:
            pass_.add(type_name=CUSTOM_TERM, value=text, where=where, source=terms[text])
            shown = CUSTOM_TERM_TEXT
        elif keywords_mode == "all":
            shown = LEXICON_TEXT
        else:
            shown = pass_.replace_values(text=text, where=where)
        if shown not in replaced:
            replaced.append(shown)
    return replaced


#------------------------------------------------------------------
# 결과 하나(rationale 이 든 dict)의 근거를 가린다.
#   => /classify 응답의 result, GET /results 의 한 줄, 콜백의 result 가 모두 같은 칸 이름을 쓴다
# -in : body:dict = {'code': 'C', 'rationale': {...}, 'processing': {...}, …}
# -in : channel:str = 'response' | 'jobs' | 'callback' | 'results_api' | 'web_ui' | 'mcp'
# -in : settings:dict = settings.yaml 전체
# -option : lexicon:list = 등급 판단 사전 낱말 (default=None → 사전과 견주지 않음)
# -out: 가린 사본. 기능이 꺼져 있으면 입력 그대로 (같은 객체)
#------------------------------------------------------------------
def redact_result(body:Optional[dict], channel:str, settings:dict, lexicon:Optional[list] = None) -> Optional[dict]:
    if not ((settings or {}).get("EVIDENCE_REDACT") or {}).get("ENABLED"):
        return body                                              # 꺼짐 : 아무것도 만들지 않음
    if not isinstance(body, dict) or not body.get("code"):
        return body                                              # 실패한 결과 : 근거가 없음

    try:
        redact_settings, _errors = merge_redact_settings(settings)
        policy = settings_fingerprint(redact_settings)

        # 1) 가릴 결과인지 : 판정 · 최종 · 잠정 등급 중 하나라도 대상이면 가림
        grades = {body.get("code"), body.get("final_grade"), body.get("provisional_grade")}
        reason = ""
        if redact_settings["CHANNELS"].get(channel, MODE_REDACT) == MODE_RAW:
            reason = "channel"
        elif not grades & set(redact_settings["GRADES"]):
            reason = "grade"
        if reason:
            rationale = dict(body.get("rationale") or {})
            if not (rationale.get("redaction") or {}).get("applied"):    # 앞에서 이미 가렸으면 그 표시를 둠
                rationale["redaction"] = {"applied": False, "reason": reason, "policy": policy}
            return {**body, "rationale": rationale}

        # 2) 결과의 모든 글을 훑어 가림
        terms = collect_custom_terms(body=body, keywords_mode=redact_settings["KEYWORDS"], lexicon=lexicon)
        known_names:set = set()
        if "person" in redact_settings["TYPES"]:
            known_names = {match.value for text in all_texts(body) for match in find_sensitive(text=text, types=["person"])
                           if len(match.value) >= 3}
        pass_ = RedactionPass(redact_settings=redact_settings, terms=terms, place_names=excerpt_places(body), known_names=known_names)
        redacted_body:dict = {}
        for key, value in body.items():
            redacted_body[key] = pass_.walk(value=_without_keywords(value, key), where="근거 글", key=key)

        # 3) 낱말 목록 (결과와 안에 든 항목)
        rationale = dict(redacted_body.get("rationale") or {})
        original_rationale = body.get("rationale") or {}
        rationale["keywords"] = _redact_keywords(keywords=original_rationale.get("keywords") or [], terms=terms,
                                                 keywords_mode=redact_settings["KEYWORDS"], pass_=pass_, where="근거 낱말")
        original_children = body.get("children") or []
        for idx, child in enumerate(redacted_body.get("children") or []):
            if isinstance(child, dict) and isinstance(original_children[idx].get("keywords"), list):
                child["keywords"] = _redact_keywords(keywords=original_children[idx]["keywords"], terms=terms,
                                                     keywords_mode=redact_settings["KEYWORDS"], pass_=pass_,
                                                     where=f"안에 든 항목 {idx + 1}번째")

        # 4) 무엇을 가렸는지
        rationale["redacted"] = list(original_rationale.get("redacted") or []) + list(pass_.items.values())
        rationale["redaction"] = {"applied": True, "reason": "grade", "policy": policy}
        redacted_body["rationale"] = rationale
        _log_counts(channel=channel, request_id=str(body.get("request_id") or "-"), items=pass_.items.values())
        return redacted_body

    except Exception as e:
        # 가리지 못하면 원문을 내보내지 않는다 (예외 글에도 원문이 섞일 수 있어 종류만 남김)
        print(f"[error]redact_result=>{type(e).__name__} (channel={channel})")
        return failed_result(body)


# dict · list 안의 글을 모두 꺼낸다 (식별 · 판정 값은 뺌)
def all_texts(value, key:str = "") -> list:
    if key in SKIP_KEYS:
        return []
    if isinstance(value, str):
        return [value]
    texts:list = []
    if isinstance(value, dict):
        for child_key, child in value.items():
            texts.extend(all_texts(child, key=str(child_key)))
    elif isinstance(value, list):
        for child in value:
            texts.extend(all_texts(child))
    return texts


# 낱말 목록은 따로 바꾸므로 훑을 때는 비워 둔다
def _without_keywords(value, key:str):
    if key == "rationale" and isinstance(value, dict):
        return {**value, "keywords": []}
    return value


#------------------------------------------------------------------
# 가림에 실패했을 때 내보낼 결과 : 등급 · 확률 같은 값만 남기고 글은 모두 뺀다.
#------------------------------------------------------------------
def failed_result(body:dict) -> dict:
    safe = {key: value for key, value in body.items() if key in SAFE_KEYS}
    policy_item = str((body.get("rationale") or {}).get("policy_item") or "")
    safe["rationale"] = {"primary_reason": FAILED_TEXT, "detail": "", "keywords": [],
                         "policy_item": policy_item if re.fullmatch(r"[0-9~,\-호 O]{0,12}", policy_item) else "",
                         "redacted": [], "redaction": {"applied": True, "reason": "error", "policy": ""}}
    return safe


# 로그 : 유형별 개수만 (값 · 해시 · 위치 글은 남기지 않음)
def _log_counts(channel:str, request_id:str, items):
    counts:Dict[str, int] = {}
    for item in items:
        counts[item["type"]] = counts.get(item["type"], 0) + item["count"]
    if counts:
        count_text = " ".join(f"{name}={count}" for name, count in counts.items())
        print(f"*[redact] channel={channel} request_id={request_id} {count_text}")


#------------------------------------------------------------------
# /classify 응답 모양({'request_id', 'status', 'result': {...}})의 근거를 가린다.
# -out: 가린 사본. 꺼져 있거나 result 가 없으면 입력 그대로
#------------------------------------------------------------------
def redact_response_dict(response:Optional[dict], channel:str, settings:dict, lexicon:Optional[list] = None) -> Optional[dict]:
    if not isinstance(response, dict) or not isinstance(response.get("result"), dict):
        return response
    result = response["result"]
    redacted = redact_result(body=result, channel=channel, settings=settings, lexicon=lexicon)
    if redacted is result:
        return response
    return {**response, "result": redacted}
