#----------------------------------------------------------------------
# 업무 노드 보존기간 · 처리(이관 · 폐기 · 재검토) 권고 (MD-024)
# - 설치 : pip install PyYAML
# - 실행 : from src.policy.retention_rules import load_retention_rules, resolve_retention, normalize_period
# - 출처 : cli_decide/specs/MD-024-retention-policy-output/spec-v2.md (FR-001 ~ FR-009) · plan.md
#          기록관리기준표(단위과제별 보존기간 · 처리) — 공공기록물 관리에 관한 법률 시행령 제26조 보존기간 구분
#----------------------------------------------------------------------
# 규칙은 하나 :  보존기간은 '업무'가 정한다. 등급(C/S/O)과는 상관없다.
#   => 업무 정보(business_code · dc_id · folder_path)를 업무 기본등급(MD-005)과 '같은 키 · 같은 상속 규칙'으로 찾는다.
#      (code > dc_id 조상 > folder 가장 긴 접두 — 찾기 본체는 src/policy/rule_lookup.py 공용 함수)
#   => AI 가 추정한 업무로는 보존기간을 내지 않는다 (FR-004, 택소노미 PoC 업무 정확도 0.689~0.761 로 목표 0.95 미달).
#      그래서 이 파일의 함수는 택소노미 결과를 아예 받지 않는다 (설정으로도 켤 수 없음).
#   => 처리(disposition)는 '권고'일 뿐이다. 이 모듈은 파일을 지우거나 옮기는 코드가 전혀 없다 (FR-009).
#----------------------------------------------------------------------
# 호출 예시
# table, warnings, error = load_retention_rules(path="config/retention_rules.yaml", taxonomy=None)
# retention, note, looked_up = resolve_retention(table=table, business_code="A1234567")
# => retention = {"period": "10년", "disposition": "이관", "source": "code", "matched": "A1234567",
#                 "name": "인사평가 운영", "inherited": False}
# normalize_period("10 년") == normalize_period("10Y") == "10년"
#----------------------------------------------------------------------

import os
import re
from typing import Optional, Tuple

import yaml  # pip install PyYAML

from src.policy.rule_lookup import normalize_folder, sort_folder_rules, lookup_rule

# 전역 변수들 선언
#----------------------------------------------------------------------
# 보존기간 허용 값 (공공기록물법 시행령 제26조 : 1 · 3 · 5 · 10 · 30년 · 준영구 · 영구) — settings RETENTION.ALLOWED_PERIODS 로 바꿀 수 있음
DEFAULT_ALLOWED_PERIODS:list = ["1년", "3년", "5년", "10년", "30년", "준영구", "영구"]
# 처리 권고 값 (spec Assumptions : 이관 · 폐기 · 재검토 세 가지로 시작) — settings RETENTION.DISPOSITIONS
DEFAULT_DISPOSITIONS:list = ["이관", "폐기", "재검토"]

PERIOD_SEMI_PERMANENT = "준영구"
PERIOD_PERMANENT = "영구"

# 보존기간을 정하지 않은 이유 (응답 retention_note — spec US1 시나리오 3 · 4 의 문구)
NOTE_NO_BUSINESS = "업무 정보가 없어 보존기간을 정하지 않음"
NOTE_NO_RULE = "보존 규칙 없음"
NOTE_NO_TABLE = "보존 규칙 파일을 읽지 못해 보존기간을 정하지 않음"

# 표기 → 정규 값 (공백 · 대소문자를 없앤 뒤 비교)
#   => '준영구' 를 '영구' 보다 먼저 봐야 함 ('준영구' 안에 '영구' 가 들어 있으므로 — 아래는 정확히 같은지 비교라 순서 무관)
WORD_TO_PERIOD:dict = {
    "준영구": PERIOD_SEMI_PERMANENT,
    "semipermanent": PERIOD_SEMI_PERMANENT,
    "semi-permanent": PERIOD_SEMI_PERMANENT,
    "영구": PERIOD_PERMANENT,
    "permanent": PERIOD_PERMANENT,
}

# '10년' · '10 년' · '10Y' · '10y' · '10yr' · '10years' · '10' (숫자만) 을 받는 정규식
#   => 그룹 1 = 숫자, 뒤의 단위는 없어도 됨
PERIOD_NUMBER_PATTERN = re.compile(r"^(\d{1,3})(년|y|yr|yrs|year|years)?$")


#------------------------------------------------------------------
# 보존기간 표기를 정규 값으로 바꾼다. (FR-007)
#   => "10 년" · "10년" · "10Y" · "10y" · "10 years" · "10" → "10년",  "준 영구" → "준영구",  "영구" → "영구"
#   => 앞의 0 은 뗀다 ("03년" → "3년")
# -in : text = '10 년' (None · 숫자도 받음)
# -out: period:str = '10년' (읽을 수 없으면 '')
#------------------------------------------------------------------
def normalize_period(text) -> str:
    if text is None:
        return ""

    # 1) 공백을 모두 지우고 소문자로 ("10 Y" → "10y", "준 영구" → "준영구")
    compact_text = re.sub(r"\s+", "", str(text)).lower()
    if compact_text == "":
        return ""

    # 2) 낱말 표기 (준영구 · 영구)
    if compact_text in WORD_TO_PERIOD:
        return WORD_TO_PERIOD[compact_text]

    # 3) 숫자 + 단위
    matched = PERIOD_NUMBER_PATTERN.match(compact_text)
    if matched is None:
        return ""
    year_count = int(matched.group(1))   # int 로 바꾸면 앞의 0 이 떨어짐
    if year_count <= 0:
        return ""
    return f"{year_count}년"


#######################################################################################################
# 보존 규칙표
#######################################################################################################
class RetentionRuleTable:

    #------------------------------------------------------------------
    # -in : by_code:dict = {"A1234567": {"period": "10년", "disposition": "이관", "name": "인사평가 운영"}}
    # -in : by_dc_id:dict = {"DC_004": {"period": "5년", "disposition": "폐기", "name": "사내행정"}}
    # -in : by_folder:list = [{"prefix": "/홍보/보도자료/", "period": "3년", "disposition": "재검토", "name": ""}]
    # -option : taxonomy = dc_id 조상 상속에 쓰는 분류체계 (MD-004 Taxonomy, default=None → 정확히 같은 dc_id 만)
    # -option : path:str = 읽은 파일 경로
    # -option : header:dict = 파일 머리 정보 (SOURCE · EDITION 등, 그대로 보여 주기만)
    #------------------------------------------------------------------
    def __init__(self, by_code:dict, by_dc_id:dict, by_folder:list, taxonomy=None, path:str="", header:Optional[dict]=None):
        self.by_code = by_code                        # 업무 코드 → 규칙
        self.by_dc_id = by_dc_id                      # dc_id → 규칙
        self.by_folder = sort_folder_rules(by_folder) # 가장 긴 접두가 먼저 걸리게 정렬
        self.taxonomy = taxonomy                      # dc_id 조상 상속용 분류체계 (없으면 None)
        self.path = path                              # 읽은 파일 경로
        self.header = header or {}                    # 출처 · 판 (기록관리기준표 이름 등)

    #------------------------------------------------------------------
    # 규칙 수 (GET /policy/retention 의 rule_counts)
    # -out: counts:dict = {"code": 1, "dc_id": 1, "folder": 1}
    #------------------------------------------------------------------
    def rule_counts(self) -> dict:
        return {"code": len(self.by_code), "dc_id": len(self.by_dc_id), "folder": len(self.by_folder)}

    #------------------------------------------------------------------
    # 화면 · API 로 보여 줄 dict
    #------------------------------------------------------------------
    def to_dict(self) -> dict:
        taxonomy_name = None
        if self.taxonomy is not None:
            taxonomy_name = self.taxonomy.name
        return {"path": self.path, "header": self.header, "by_code": self.by_code, "by_dc_id": self.by_dc_id,
                "by_folder": self.by_folder, "taxonomy": taxonomy_name}

    #------------------------------------------------------------------
    # 업무 키로 규칙 하나를 찾는다. (code > dc_id 조상 > folder 가장 긴 접두)
    # -option : business_code · dc_id · folder_path:str
    # -out: found:dict|None = rule_lookup.lookup_rule 결과 {kind, value, matched, inherited, rule}
    #------------------------------------------------------------------
    def lookup(self, business_code:str="", dc_id:str="", folder_path:str="") -> Optional[dict]:
        found = lookup_rule(by_code=self.by_code, by_dc_id=self.by_dc_id, by_folder=self.by_folder,
                            taxonomy=self.taxonomy, business_code=business_code, dc_id=dc_id, folder_path=folder_path)
        return found


#------------------------------------------------------------------
# 규칙 한 줄 {period, disposition, name} 을 검사한다.
#   => 보존기간을 정규화한 뒤 허용 목록에 있어야 하고, 처리는 허용 목록 중 하나여야 한다.
# -in : key:str = 'A1234567' · section:str = 'BY_CODE'
# -in : value = {period: "10 년", disposition: "이관", name: "…"}
# -in : allowed_periods:list · dispositions:list
# -out: rule:dict|None = {"period": "10년", "disposition": "이관", "name": "…"}
# -out: warning:str = 무시한 이유 ('' 이면 정상)
#------------------------------------------------------------------
def _read_rule(key:str, value, section:str, allowed_periods:list, dispositions:list) -> Tuple[Optional[dict], str]:
    # 1) 모양 검사 : dict 이어야 함
    if not isinstance(value, dict):
        return None, f"{section}.{key} 는 {{period, disposition}} 모양이어야 합니다 — 이 줄은 무시: {value}"

    # 2) 보존기간 : 표기 정규화 → 허용 목록
    raw_period = value.get("period")
    period = normalize_period(raw_period)
    if period == "" or period not in allowed_periods:
        return None, f"{section}.{key} 의 보존기간 '{raw_period}' 가 허용 목록({', '.join(allowed_periods)}) 밖 — 이 줄은 무시"

    # 3) 처리 권고 : 앞뒤 공백만 지우고 허용 목록과 비교
    disposition = str(value.get("disposition") or "").strip()
    if disposition not in dispositions:
        return None, f"{section}.{key} 의 처리 '{disposition}' 가 허용 목록({', '.join(dispositions)}) 밖 — 이 줄은 무시"

    # 4) 이름 (없어도 됨)
    name = str(value.get("name") or "")
    return {"period": period, "disposition": disposition, "name": name}, ""


#------------------------------------------------------------------
# 보존 규칙 YAML 을 읽는다. (FR-001)
#   => 줄 하나가 틀리면(허용 목록 밖 보존기간 · 처리) 그 줄만 무시하고 경고를 남긴다 (서버는 뜸, spec Edge Cases).
#   => 파일이 없거나 YAML 이 깨졌으면 오류 → 부르는 쪽이 보존기간 기능만 끈다 (분류는 그대로).
# -in : path:str = 'config/retention_rules.yaml'
# -option : taxonomy = dc_id 조상 상속 · 검사용 분류체계 (default=None)
# -option : allowed_periods:list = 허용 보존기간 (default=DEFAULT_ALLOWED_PERIODS, 표기는 정규화해서 비교)
# -option : dispositions:list = 허용 처리 (default=DEFAULT_DISPOSITIONS)
# -out: table:RetentionRuleTable|None
# -out: warnings:list = 무시한 줄 · 분류체계에 없거나 폐지된 dc_id
# -out: error:str = '' 이면 성공
#------------------------------------------------------------------
def load_retention_rules(path:str, taxonomy=None, allowed_periods:Optional[list]=None,
                         dispositions:Optional[list]=None) -> Tuple[Optional[RetentionRuleTable], list, str]:
    assert path, f'path is empty'
    warnings:list = []

    # 0) 허용 목록 (설정 값도 표기를 정규화해 둠 — '10 년' 처럼 적어도 같게)
    normalized_allowed:list = []
    for allowed_value in (allowed_periods or DEFAULT_ALLOWED_PERIODS):
        normalized_value = normalize_period(allowed_value)
        if normalized_value and normalized_value not in normalized_allowed:
            normalized_allowed.append(normalized_value)
    allowed_dispositions:list = []
    for disposition_value in (dispositions or DEFAULT_DISPOSITIONS):
        allowed_dispositions.append(str(disposition_value).strip())

    # 1) 파일 읽기
    if not os.path.exists(path):
        return None, warnings, f"보존 규칙 파일이 없습니다: {path}"
    try:
        with open(path, "r", encoding="utf-8") as rule_file:
            data = yaml.safe_load(rule_file) or {}
    except Exception as e:
        return None, warnings, f"보존 규칙 파일을 읽지 못했습니다: {e}"
    if not isinstance(data, dict):
        return None, warnings, f"보존 규칙 파일 모양이 잘못됐습니다 (BY_CODE · BY_DC_ID · BY_FOLDER 가 있는 dict 이어야 함): {path}"

    # 2) 업무 코드
    by_code:dict = {}
    for code, value in (data.get("BY_CODE") or {}).items():
        rule, warning = _read_rule(key=str(code), value=value, section="BY_CODE",
                                   allowed_periods=normalized_allowed, dispositions=allowed_dispositions)
        if warning:
            warnings.append(warning)
            continue
        by_code[str(code).strip()] = rule

    # 3) 문서분류체계 dc_id
    by_dc_id:dict = {}
    for dc_id, value in (data.get("BY_DC_ID") or {}).items():
        dc_id_text = str(dc_id).strip()
        rule, warning = _read_rule(key=dc_id_text, value=value, section="BY_DC_ID",
                                   allowed_periods=normalized_allowed, dispositions=allowed_dispositions)
        if warning:
            warnings.append(warning)
            continue
        by_dc_id[dc_id_text] = rule

        # 분류체계 판과 맞지 않으면 경고 (업무 기본등급과 같은 규칙 — 오류는 아님)
        if taxonomy is not None:
            if dc_id_text not in taxonomy.nodes:
                warnings.append(f"BY_DC_ID.{dc_id_text} 가 분류체계 '{taxonomy.name}' 에 없습니다.")
            elif not taxonomy.nodes[dc_id_text].active:
                warnings.append(f"BY_DC_ID.{dc_id_text} 는 분류체계 '{taxonomy.name}' 에서 폐지(status 0)된 분류입니다.")
    if by_dc_id and taxonomy is None:
        warnings.append("BY_DC_ID 가 있지만 분류체계(RETENTION.TAXONOMY · BUSINESS_GRADE.TAXONOMY)가 없어 하위 분류 상속을 못 합니다 (같은 dc_id 만 찾음).")

    # 4) 폴더 접두
    by_folder:list = []
    for index, raw_rule in enumerate(data.get("BY_FOLDER") or []):
        prefix = ""
        if isinstance(raw_rule, dict):
            prefix = str(raw_rule.get("prefix") or "").strip()
        if not prefix:
            warnings.append(f"BY_FOLDER[{index}] 에 prefix 가 없습니다 — 이 줄은 무시")
            continue
        rule, warning = _read_rule(key=f"[{index}]", value=raw_rule, section="BY_FOLDER",
                                   allowed_periods=normalized_allowed, dispositions=allowed_dispositions)
        if warning:
            warnings.append(warning)
            continue
        rule["prefix"] = normalize_folder(prefix)
        by_folder.append(rule)

    # 5) 파일 머리 정보 (출처 · 판 — 보여 주기만)
    header:dict = {}
    raw_header = data.get("SOURCE")
    if isinstance(raw_header, dict):
        for header_key, header_value in raw_header.items():
            header[str(header_key)] = str(header_value)

    table = RetentionRuleTable(by_code=by_code, by_dc_id=by_dc_id, by_folder=by_folder, taxonomy=taxonomy,
                               path=path, header=header)
    return table, warnings, ""


#------------------------------------------------------------------
# 요청의 업무 정보로 보존기간 · 처리 권고를 찾는다. (FR-002 · FR-003 · FR-004)
#   => AI 추정 업무는 받지 않는다 — 시스템이 준 업무 정보(코드 · dc_id · 폴더)만 본다.
# -in : table:RetentionRuleTable|None
# -option : business_code · dc_id · folder_path:str = 요청 옵션
# -out: retention:dict|None = {period, disposition, source: code|dc_id|folder, matched, name, inherited}
# -out: note:str = 정하지 않은 이유 (retention 이 있으면 '')
# -out: looked_up:bool = 규칙표를 실제로 찾아봤는지 (정책 지문 구성 요소 retention_rules 를 결과에 남길지)
#------------------------------------------------------------------
def resolve_retention(table:Optional[RetentionRuleTable], business_code:str="", dc_id:str="",
                      folder_path:str="") -> Tuple[Optional[dict], str, bool]:
    # 1) 업무 정보가 하나라도 있는지
    business_code = str(business_code or "").strip()
    dc_id = str(dc_id or "").strip()
    folder_path = str(folder_path or "").strip()
    has_business_info = business_code != "" or dc_id != "" or folder_path != ""

    if not has_business_info:
        return None, NOTE_NO_BUSINESS, False

    # 2) 규칙표가 없으면 (로드 실패)
    if table is None:
        return None, NOTE_NO_TABLE, False

    # 3) 같은 키 · 같은 상속 규칙으로 찾기
    found = table.lookup(business_code=business_code, dc_id=dc_id, folder_path=folder_path)
    if found is None:
        return None, NOTE_NO_RULE, True

    rule = found["rule"]
    retention:dict = {
        "period": rule["period"],              # 보존기간 (정규 값 '10년' · '준영구' · '영구')
        "disposition": rule["disposition"],    # 처리 권고 (이관 · 폐기 · 재검토) — 권고일 뿐, 시스템은 아무것도 지우지 않음
        "source": found["kind"],               # 어느 키에서 찾았는지 code | dc_id | folder
        "matched": found["matched"],           # 규칙 키 (dc_id 상속이면 조상 dc_id, 폴더면 걸린 접두)
        "name": rule.get("name", ""),          # 규칙 이름 (단위과제 이름 등)
        "inherited": bool(found["inherited"]), # dc_id 조상에서 물려받았는지
    }
    return retention, "", True
