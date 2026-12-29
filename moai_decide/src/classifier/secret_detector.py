#----------------------------------------------------------------------
# 인증정보 · 암호키 노출 탐지 — 문서 · 짧은 글에서 개인키 · 접근 키 · 토큰 · 비밀번호를 규칙으로 찾는다. (MD-044)
# - 설치 : 없음 (표준 라이브러리만, LLM 을 부르지 않음)
# - 실행 : from src.classifier.secret_detector import build_secret_rules, find_secrets, summarize, mask_values
# - 출처 : cli_decide/specs/MD-044-secret-detector/spec.md (유형 구분은 detect-secrets 를 참고, 코드는 새로 씀)
# - 주의 : 찾은 값은 메모리에서만 쓴다. 값 · 값의 일부 · 값의 해시를 응답 · DB · 로그에 남기지 말 것.
#----------------------------------------------------------------------
# 호출 예시
# rules = build_secret_rules(raw_rules=policy.secret_rules, detect_settings=merge_secret_settings(settings))
# findings, is_cut = find_secrets(text='DB 비밀번호: …', rules=rules, max_chars=200000)
# summary = summarize(findings, rules)       # [{'type': 'password_assignment', 'label_ko': '비밀번호 패턴', 'count': 1, 'grade': 'S', …}]
# safe = mask_values({'keywords': ['…']}, findings)   # 찾은 값이 있던 자리를 '****(비밀번호 패턴)' 으로
#----------------------------------------------------------------------

import base64
import binascii
import hashlib
import hmac
import json
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, List, Optional, Tuple

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_SECRET_SETTINGS:dict = {
    "ENABLED": False,
    "APPLY_GRADE": True,         # False 면 표시 · 검토 사유만 (최종 등급 그대로)
    "MAX_SCAN_CHARS": 200000,    # 문서 하나에서 훑을 최대 글자 수
    "MIN_ENTROPY": 2.5,          # 비밀번호 값의 최소 엔트로피 (bit/글자). 'aaaaaa' = 0, '123456' = 2.58
    "MIN_PASSWORD_CHARS": 6,
    "TEXT_API": True,            # /classify/text 에도 적용
}
NOTE_TRUNCATED = "truncated"     # 상한까지만 훑음
NOTE_ERROR = "error"             # 탐지하다 오류 (분류 결과는 그대로 저장)
SOURCE_SECRET = "secret"         # result.grade_source : 비밀값 때문에 최종 등급이 올라감
GRADE_RANK:dict = {"O": 1, "S": 2, "C": 3}
MIN_PIECE_CHARS = 4              # 값의 일부로 볼 최소 글자 수 (이보다 짧으면 우연히 같은 글자일 수 있음)
MAX_PEM_CHARS = 20000            # 개인키 블록 하나의 최대 길이

DEFAULT_PASSWORD_WORDS:list = ["password", "passwd", "pwd", "비밀번호", "암호", "패스워드"]

# 비밀번호 자리에 적혀 있어도 값이 아닌 것
MASKED_VALUE = re.compile(r"[*＊●■○•·…]|(?i:x{4,})")
PLACEHOLDER_VALUE = re.compile(
    r"(?i)^(?:change[-_ ]?me.*|your[-_ ]?.*|my[-_]?password|pass(?:word|wd)?\d{0,4}|example.*|sample.*|dummy.*|test[-_]?pass.*|"
    r"placeholder.*|insert[-_ ].*|enter[-_ ].*|todo.*|n/?a|none|null|undefined|string|required|optional)$")
VARIABLE_VALUE = re.compile(r"^(?:\$|%|\{|\[|#|@)|\$\{|\{\{|\(|\)|^(?:os\.|env\.|process\.|config\.|settings\.|self\.|request\.)")
ALGORITHM_VALUE = re.compile(r"(?i)^(?:aes|sha|aria|seed|lea|rsa|des|3des|tls|ssl|hmac|md5|hight|ecc|ecdsa|bcrypt|pbkdf2|scrypt|argon)[-_/\d]")
# [bong][2026-12-29] 실제 문서에서 나온 헛검출 : FTP 접속 화면을 붙여 넣은 매뉴얼의 'Password:' 다음 줄 '230-Last …' (응답 번호-낱말)
OTHER_KIND_VALUE = re.compile(
    r"^(?:[1-5][0-5]\d-[A-Z][a-z]+|\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{2,4}-\d{3,4}-\d{4}|\d{1,2}:\d{2}(?::\d{2})?|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|[a-zA-Z][\w+.-]*://.*|\d+[~-]\d+)$")

PEM_PATTERN = re.compile(
    r"(?P<value>-----BEGIN [A-Z0-9 ]{0,20}PRIVATE KEY(?: BLOCK)?-----"
    r"(?:\s{0,5}Proc-Type:[^\n]{0,100}\n\s{0,5}DEK-Info:[^\n]{0,200}\n)?"      # 암호를 건 개인키의 머리 두 줄 (빼기 글자가 들어 있음)
    rf"[^-]{{20,{MAX_PEM_CHARS}}}(?:-----END [A-Z0-9 ]{{0,20}}PRIVATE KEY(?: BLOCK)?-----)?)")
GCP_ACCOUNT_PATTERN = re.compile(
    r"\"private_key\"\s{0,5}:\s{0,5}\"(?P<value>-----BEGIN [A-Z ]{0,20}PRIVATE KEY-----"
    rf"[^-]{{20,{MAX_PEM_CHARS}}}(?:-----END [A-Z ]{{0,20}}PRIVATE KEY-----)?)")
AWS_ID_PATTERN = re.compile(r"(?<![A-Za-z0-9])(?P<value>(?:AKIA|ASIA)[A-Z0-9]{16})(?![A-Za-z0-9])")
AWS_SECRET_PATTERN = re.compile(
    r"(?i:aws_?secret_?(?:access_?)?key)[\"']?\s{0,3}[:=]\s{0,3}[\"']?(?P<value>[A-Za-z0-9/+]{40})(?![A-Za-z0-9/+])")
GCP_KEY_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])(?P<value>AIza[0-9A-Za-z_-]{35})(?![0-9A-Za-z_-])")
JWT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(?P<value>eyJ[A-Za-z0-9_-]{8,4000}\.[A-Za-z0-9_-]{8,8000}\.[A-Za-z0-9_-]{8,2000})(?![A-Za-z0-9_-])")


#------------------------------------------------------------------
# 규칙 하나 · 찾은 것 하나
#------------------------------------------------------------------
@dataclass(frozen=True)
class SecretRule:
    name:str                                  # 'jwt'
    label_ko:str                              # 'JWT 토큰'
    patterns:tuple                            # 정규식 ('value' 이름 그룹이 값)
    validator:Optional[Callable[[str], bool]] = None   # 값 → 진짜로 볼지
    grade:str = "S"
    allow_patterns:tuple = ()                 # 예외로 둘 값 형식


@dataclass
class SecretFinding:
    type:str
    start:int
    end:int
    label_ko:str
    value:str = field(repr=False)             # 메모리에서만 (출력해도 보이지 않게 repr 에서 뺌)


#######################################################################################################
# 값 검사
#######################################################################################################

# 글자마다의 정보량 (bit/글자). 같은 글자만 되풀이하면 0
def entropy_of(value:str) -> float:
    counts:dict = {}
    for letter in value:
        counts[letter] = counts.get(letter, 0) + 1
    return -sum(count / len(value) * math.log2(count / len(value)) for count in counts.values())


# 개인키 머리줄 뒤에 실제 키 글자(base64)가 이어지는지 ('…' 만 적힌 설명서 예시를 거름)
def _has_key_body(value:str) -> bool:
    body = value.split("PRIVATE KEY", 1)[1]
    longest = max((len(piece) for piece in re.findall(r"[A-Za-z0-9+/=]+", body)), default=0)
    letters = re.sub(r"[^A-Za-z0-9+/]", "", body)
    return longest >= 20 and entropy_of(letters) >= 3.0


# 공식 문서의 예시 키는 끝이 EXAMPLE 로 끝난다
def _is_not_example_key(value:str) -> bool:
    return "EXAMPLE" not in value.upper() and entropy_of(value) >= 2.5


#------------------------------------------------------------------
# JWT 인지 : 머리 조각을 풀었을 때 'alg' 가 든 JSON 이어야 함
#   => 널리 알려진 공식 예시(이름이 John Doe 인 토큰)는 뺌
#------------------------------------------------------------------
def _is_jwt(value:str) -> bool:
    pieces = value.split(".")
    decoded:list = []
    for piece in pieces[:2]:
        try:
            decoded.append(base64.urlsafe_b64decode(piece + "=" * (-len(piece) % 4)))
        except (binascii.Error, ValueError):
            return False
    try:
        header = json.loads(decoded[0])
    except ValueError:   # UnicodeDecodeError · JSONDecodeError 모두 ValueError
        return False
    return isinstance(header, dict) and "alg" in header and b"John Doe" not in decoded[1]


#------------------------------------------------------------------
# 비밀번호로 볼 값인지. (설명 글 · 가린 값 · 변수 이름 · 날짜 · 알고리즘 이름을 거름)
#   => 숫자나 기호가 없고 대소문자도 섞이지 않은 낱말('required' 등)은 설명일 때가 많아 값으로 보지 않는다
#------------------------------------------------------------------
def _is_password_value(value:str, min_chars:int, min_entropy:float) -> bool:
    if len(value) < min_chars or entropy_of(value) < min_entropy:
        return False
    for not_value in (MASKED_VALUE, PLACEHOLDER_VALUE, VARIABLE_VALUE, ALGORITHM_VALUE, OTHER_KIND_VALUE):
        if not_value.search(value):
            return False
    if value.isalpha():
        has_mixed_case = re.search(r"[a-z][A-Z]|[A-Z]{2,}[a-z]", value) is not None
        return has_mixed_case
    return re.search(r"[A-Za-z0-9]", value) is not None


#######################################################################################################
# 설정 · 규칙
#######################################################################################################

#------------------------------------------------------------------
# settings.yaml SECRET_DETECT 와 기본값을 합치고 검사한다. (틀리면 ValueError)
#------------------------------------------------------------------
def merge_secret_settings(settings:dict) -> dict:
    merged = dict(DEFAULT_SECRET_SETTINGS)
    for key, value in (settings.get("SECRET_DETECT") or {}).items():
        if value is not None:
            merged[key] = value
    if not merged["ENABLED"]:
        return merged
    for key in ("MAX_SCAN_CHARS", "MIN_PASSWORD_CHARS", "MIN_ENTROPY"):
        value = merged[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise ValueError(f"SECRET_DETECT.{key} 는 0 보다 큰 수여야 합니다: {value}")
    return merged


#------------------------------------------------------------------
# 탐지 규칙을 만든다. (코드 기본값 위에 cso_policy.yaml 의 SECRET_RULES 를 덮어씀)
# -in : raw_rules:dict|None = {'private_key_pem': {'grade': 'C'}, 'jwt': {'enabled': False}, 'ALLOW_PATTERNS': ['^demo-']}
# -in : detect_settings:dict = merge_secret_settings 결과
# -out: rules:dict = {유형 이름: SecretRule} (끈 유형은 없음)
#       => 모르는 유형 · 틀린 등급 · 깨진 정규식이면 ValueError
#------------------------------------------------------------------
def build_secret_rules(raw_rules:Optional[dict], detect_settings:dict) -> dict:
    raw_rules = {} if raw_rules is None else raw_rules
    if not isinstance(raw_rules, dict):
        raise ValueError("SECRET_RULES 는 유형 이름마다 값을 적는 모양이어야 합니다.")

    # 1) 예외로 둘 값 형식
    allow_patterns:list = []
    for pattern in raw_rules.get("ALLOW_PATTERNS") or []:
        try:
            allow_patterns.append(re.compile(str(pattern)))
        except re.error as e:
            raise ValueError(f"SECRET_RULES.ALLOW_PATTERNS 의 정규식이 깨졌습니다: {pattern} ({e})")

    # 2) 비밀번호 앞에 오는 낱말
    password_options = raw_rules.get("password_assignment") or {}
    words = DEFAULT_PASSWORD_WORDS
    if isinstance(password_options, dict) and password_options.get("keywords") is not None:
        words = password_options["keywords"]
        if not isinstance(words, list) or not words or not all(isinstance(word, str) and word.strip() for word in words):
            raise ValueError("SECRET_RULES.password_assignment.keywords 는 비어 있지 않은 낱말 목록이어야 합니다.")
    word_part = "|".join(re.escape(word.strip()) for word in sorted(words, key=len, reverse=True))
    password_pattern = re.compile(rf"(?i:{word_part})[\"']?\s{{0,3}}[:=：]\s{{0,3}}[\"']?(?P<value>[^\s\"'<>,;`|가-힣ㄱ-ㆎ]{{1,128}})")
    min_chars = int(detect_settings["MIN_PASSWORD_CHARS"])
    min_entropy = float(detect_settings["MIN_ENTROPY"])

    # 3) 기본 규칙 여섯 가지 (앞에 있는 것이 먼저 — 서비스 계정 키 속 개인키를 두 번 세지 않게)
    defaults = [
        SecretRule("gcp_service_account", "GCP 서비스 계정 키", (GCP_ACCOUNT_PATTERN,), _has_key_body),
        SecretRule("private_key_pem", "개인키(PEM)", (PEM_PATTERN,), _has_key_body),
        SecretRule("aws_access_key", "AWS 접근키", (AWS_ID_PATTERN, AWS_SECRET_PATTERN), _is_not_example_key),
        SecretRule("gcp_api_key", "GCP API 키", (GCP_KEY_PATTERN,), _is_not_example_key),
        SecretRule("jwt", "JWT 토큰", (JWT_PATTERN,), _is_jwt),
        SecretRule("password_assignment", "비밀번호 패턴", (password_pattern,),
                   lambda value: _is_password_value(value, min_chars=min_chars, min_entropy=min_entropy)),
    ]
    known_names = {rule.name for rule in defaults}
    unknown_names = set(raw_rules) - known_names - {"ALLOW_PATTERNS"}
    if unknown_names:
        raise ValueError(f"SECRET_RULES 에 모르는 유형이 있습니다: {', '.join(sorted(map(str, unknown_names)))}")

    # 4) 정책 값 덮어쓰기
    rules:dict = {}
    for rule in defaults:
        options = raw_rules.get(rule.name)
        options = {} if options is None else options
        if not isinstance(options, dict):
            raise ValueError(f"SECRET_RULES.{rule.name} 은 {{grade, enabled}} 모양이어야 합니다.")
        grade = str(options.get("grade", rule.grade)).upper()
        is_enabled = options.get("enabled", True)
        if grade not in GRADE_RANK:
            raise ValueError(f"SECRET_RULES.{rule.name}.grade 는 C · S · O 중 하나여야 합니다: {options.get('grade')}")
        if not isinstance(is_enabled, bool):
            raise ValueError(f"SECRET_RULES.{rule.name}.enabled 는 true · false 여야 합니다: {is_enabled}")
        if is_enabled:
            rules[rule.name] = SecretRule(rule.name, rule.label_ko, rule.patterns, rule.validator, grade, tuple(allow_patterns))
    return rules


# 정책 지문에 넣을 값 (규칙이 바뀌면 지문이 바뀌게)
def fingerprint_values(rules:dict, detect_settings:dict) -> dict:
    return {"rules": {name: {"grade": rule.grade, "patterns": [pattern.pattern for pattern in rule.patterns],
                             "allow": [pattern.pattern for pattern in rule.allow_patterns]} for name, rule in rules.items()},
            "settings": {key: value for key, value in detect_settings.items() if key != "ENABLED"}}


#######################################################################################################
# 찾기 · 요약 · 가리기
#######################################################################################################

#------------------------------------------------------------------
# 글에서 비밀값을 찾는다.
# -in : text:str, rules:dict = build_secret_rules 결과, max_chars:int = 200000
# -out: findings:list = [SecretFinding] (위치 순), is_cut:bool = 상한 때문에 뒤를 못 봤는지
#------------------------------------------------------------------
def find_secrets(text:str, rules:dict, max_chars:int) -> Tuple[List[SecretFinding], bool]:
    scanned_text = text[:max_chars]
    findings:list = []
    for rule in rules.values():
        for pattern in rule.patterns:
            for match in pattern.finditer(scanned_text):
                start, end = match.span("value")
                value = match.group("value")
                if rule.name == "password_assignment":
                    value = value.rstrip(".,)]}")            # 문장 끝 부호는 값이 아님
                    end = start + len(value)
                if not value or any(start < other.end and other.start < end for other in findings):
                    continue                                  # 이미 다른 유형으로 찾은 자리
                if rule.validator is not None and not rule.validator(value):
                    continue
                if any(allowed.search(value) for allowed in rule.allow_patterns):
                    continue
                findings.append(SecretFinding(type=rule.name, start=start, end=end, label_ko=rule.label_ko, value=value))
    findings.sort(key=lambda finding: finding.start)
    return findings, len(text) > max_chars


#------------------------------------------------------------------
# 유형별로 모은다. (값 없음)
# -option : spans:list = [{'start','end','page'}] 블록 위치 (있으면 쪽 번호를 1부터 센 값으로)
# -out: summary:list = [{'type','label_ko','count','grade','first_offset','page'}]
#       => 같은 값이 여러 번 나오면 1건. 견주는 해시는 이 함수 안에서만 쓰는 임의 키로 만들고 버린다
#------------------------------------------------------------------
def summarize(findings:list, rules:dict, spans:Optional[list] = None) -> list:
    one_time_key = os.urandom(32)
    groups:dict = {}
    for finding in findings:
        group = groups.setdefault(finding.type, {"marks": set(), "first": finding.start, "label_ko": finding.label_ko})
        group["marks"].add(hmac.new(one_time_key, finding.value.encode("utf-8"), hashlib.sha256).digest())

    summary:list = []
    for name, group in groups.items():
        page = None
        for span in spans or []:
            is_inside = span["start"] <= group["first"] < span["end"]
            if is_inside and isinstance(span.get("page"), int) and span["page"] >= 0:
                page = span["page"] + 1
        summary.append({"type": name, "label_ko": group["label_ko"], "count": len(group["marks"]),
                        "grade": rules[name].grade, "first_offset": group["first"], "page": page})
    return summary


# 여러 하위 문서의 요약을 합친다. (압축 · 메일의 겉 결과용, 위치는 문서마다 달라 비움)
def merge_summaries(summaries:list) -> list:
    merged:dict = {}
    for summary in summaries:
        for item in summary or []:
            group = merged.setdefault(item["type"], {**item, "count": 0, "first_offset": None, "page": None})
            group["count"] += item["count"]
    return list(merged.values())


# 요약에서 가장 높은 등급 (없으면 None)
def highest_grade(summary:Optional[list]) -> Optional[str]:
    grades = [item["grade"] for item in summary or []]
    return max(grades, key=GRADE_RANK.get) if grades else None


# '비밀번호 패턴 1건 · JWT 토큰 2건'
def describe(summary:list) -> str:
    return " · ".join(f"{item['label_ko']} {item['count']}건" for item in summary)


#------------------------------------------------------------------
# 값을 가릴 조각으로 나눈다. 줄이 바뀐 개인키 · 점으로 나뉜 토큰이 일부만 나와도 가리려고
# -out: pieces:list = [(조각, '****(유형)')] 긴 것 먼저
#------------------------------------------------------------------
def _pieces_of(findings:list) -> list:
    pieces:dict = {}
    for finding in findings:
        mark = f"****({finding.label_ko})"
        parts = {finding.value}
        if finding.type != "password_assignment":
            parts.update(part for part in re.split(r"\s+|\\n|\.", finding.value) if len(part) >= 8 and "PRIVATE" not in part)
        for part in parts:
            pieces[part] = mark
    return sorted(pieces.items(), key=lambda item: len(item[0]), reverse=True)


#------------------------------------------------------------------
# 글 하나에서 값을 가린다. 발췌가 값 가운데에서 잘렸으면 남은 앞 · 뒤 조각도 가린다
#------------------------------------------------------------------
def _mask_text(text:str, pieces:list) -> str:
    for piece, mark in pieces:
        text = text.replace(piece, mark)
        bare = text.strip(" …\"'")
        if len(bare) >= MIN_PIECE_CHARS and bare in piece:      # 값의 일부만 적힌 키워드
            return mark
        # 끝이 값의 앞부분에서 잘린 경우 · 처음이 값의 뒷부분인 경우 ('… 비밀번호: abC1' · '9xYz! 로 접속 …')
        head = text.rstrip(" …")
        tail = text.lstrip(" …")
        for size in range(min(len(piece) - 1, len(head)), MIN_PIECE_CHARS - 1, -1):
            if head.endswith(piece[:size]):
                text = head[:-size] + mark
                break
        for size in range(min(len(piece) - 1, len(tail)), MIN_PIECE_CHARS - 1, -1):
            if tail.startswith(piece[-size:]):
                text = mark + tail[size:]
                break
    return text


#------------------------------------------------------------------
# dict · list · 글 속의 비밀값을 모두 가린 새 값을 만든다. (사전의 이름표는 건드리지 않음)
# -in : obj:Any = {'keywords': ['…'], 'detail': '…'}, findings:list = find_secrets 결과
#------------------------------------------------------------------
def mask_values(obj:Any, findings:list) -> Any:
    if not findings:
        return obj
    return _mask_any(obj, _pieces_of(findings))


def _mask_any(obj:Any, pieces:list) -> Any:
    if isinstance(obj, str):
        return _mask_text(obj, pieces)
    if isinstance(obj, dict):
        return {key: _mask_any(value, pieces) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_mask_any(value, pieces) for value in obj]
    return obj
