#----------------------------------------------------------------------
# 업무 기본등급 상속과 내용 기반 상향 (MD-005)
# - 설치 : pip install PyYAML
# - 실행 : from src.policy.business_grades import load_business_grades, resolve_business, decide_final_grade
# - 출처 : cli_decide/specs/MD-005-business-grade-inherit (FR-001 ~ FR-007, plan 결정 2 ~ 6)
#          국정원 N2SF 참조가이드 초안 — 업무(BRM 단위과제)부터 C/S/O 를 매기고 포함 정보에 따라 상향
#----------------------------------------------------------------------
# 규칙은 하나 :  최종 등급 = max(업무 기본등급, 내용 판정 등급)   (C > S > O)
#   => 업무 기본등급은 '바닥'이다. 내용이 더 높으면 올리고, 낮추지는 않는다.
#   => 내용 판정 결과(label · code · probs)는 그대로 두고 final_grade · grade_source 를 따로 준다.
#
# 업무를 누가 알려 주나 (우선순위, 앞의 것이 매핑에 있으면 뒤는 안 봄) :
#   1) business_code  — 시스템이 준 업무 코드 (BRM 단위과제 코드 등)            → BY_CODE
#   2) dc_id          — 문서중앙화 문서분류체계 분류 (하위는 조상의 값을 물려받음) → BY_DC_ID
#   3) folder_path    — 저장 폴더 (가장 긴 접두 규칙)                           → BY_FOLDER
#   4) AI 추정 업무    — 위 셋이 모두 없을 때만, MD-004 택소노미 판정 dc_id 로 BY_DC_ID 조회
#                       확률 ≥ INFER_MIN_PROB 일 때만 상속 (출처 business_inferred)
#   => 시스템이 준 값이 하나라도 있으면(매핑에 없더라도) AI 추정은 하지 않는다 (US3 시나리오 4).
#----------------------------------------------------------------------
# 호출 예시
# table, warnings, error = load_business_grades(path="config/business_grades.yaml", taxonomy=taxonomy)
# decision = resolve_business(table=table, business_code="A1234567")
# final_grade, grade_source = decide_final_grade(content_grade="O", decision=decision)   # ('S', 'business')
#----------------------------------------------------------------------

import os
from typing import Optional, Tuple

import yaml  # pip install PyYAML

# 전역 변수들 선언
#----------------------------------------------------------------------
GRADE_RANK = {"O": 0, "S": 1, "C": 2}       # 클수록 높은 등급 (기존 경계 규칙과 같음)
SOURCE_CONTENT = "content"                  # 내용 판정이 최종 (업무 없음 · 업무가 더 낮거나 같음)
SOURCE_BUSINESS = "business"                # 시스템이 준 업무 기본등급이 최종을 올림
SOURCE_INFERRED = "business_inferred"       # AI 추정 업무 기본등급이 최종을 올림
SOURCE_MANUAL = "manual"                    # 사람이 정한 등급 (MD-003 manual_override)

KIND_CODE = "code"
KIND_DC_ID = "dc_id"
KIND_FOLDER = "folder"
KIND_INFERRED = "inferred"

DEFAULT_INFER_MIN_PROB = 0.8


#######################################################################################################
# 매핑표
#######################################################################################################
class BusinessGradeTable:

    #------------------------------------------------------------------
    # -in : by_code:dict = {"A1234567": {"grade": "S", "name": "인사평가 운영"}}
    # -in : by_dc_id:dict = {"DC_003": {"grade": "S", "name": "…"}}
    # -in : by_folder:list = [{"prefix": "/인사/", "grade": "S", "name": ""}] (긴 접두부터 정렬해 둠)
    # -option : taxonomy = dc_id 조상 상속에 쓰는 분류체계 (MD-004 Taxonomy, default=None → 정확히 같은 dc_id 만)
    # -option : path:str = 읽은 파일 경로
    #------------------------------------------------------------------
    def __init__(self, by_code:dict, by_dc_id:dict, by_folder:list, taxonomy=None, path:str=""):
        self.by_code = by_code
        self.by_dc_id = by_dc_id
        self.by_folder = sorted(by_folder, key=lambda rule: -len(rule["prefix"]))   # 가장 긴 접두가 먼저 걸리게
        self.taxonomy = taxonomy
        self.path = path

    def to_dict(self) -> dict:
        return {"path": self.path, "by_code": self.by_code, "by_dc_id": self.by_dc_id, "by_folder": self.by_folder,
                "taxonomy": self.taxonomy.name if self.taxonomy is not None else None}

    #------------------------------------------------------------------
    # dc_id 로 기본등급 찾기 : 자기 → 부모 → … 처음 만나는 매핑 (plan 결정 4)
    # -out: found:dict|None = {"grade", "name", "matched": 매핑에서 찾은 dc_id, "inherited": 조상에서 왔는지}
    #------------------------------------------------------------------
    def lookup_dc_id(self, dc_id:str) -> Optional[dict]:
        if not dc_id:
            return None

        # 분류체계를 모르면(또는 체계에 없는 dc_id 면) 정확히 같은 키만
        candidate_ids:list = [dc_id]
        if self.taxonomy is not None and dc_id in self.taxonomy.nodes:
            candidate_ids = list(reversed(self.taxonomy.path_ids(dc_id)))   # [자기, 부모, …, 최상위]

        for candidate_id in candidate_ids:
            if candidate_id in self.by_dc_id:
                rule = self.by_dc_id[candidate_id]
                return {"grade": rule["grade"], "name": rule.get("name", ""), "matched": candidate_id,
                        "inherited": candidate_id != dc_id}
        return None

    #------------------------------------------------------------------
    # 폴더 경로로 기본등급 찾기 : 가장 긴 접두 규칙 (US1 시나리오 4)
    #   => 윈도우 경로 '\' 는 '/' 로 바꿔 비교, 접두 끝의 '*' 는 무시 ('/인사/*' == '/인사/')
    #------------------------------------------------------------------
    def lookup_folder(self, folder_path:str) -> Optional[dict]:
        if not folder_path:
            return None
        normalized_path = normalize_folder(folder_path)
        for rule in self.by_folder:
            if normalized_path.startswith(rule["prefix"]):
                return {"grade": rule["grade"], "name": rule.get("name", ""), "matched": rule["prefix"]}
        return None


#------------------------------------------------------------------
# 폴더 경로 정리 : '\' → '/', 끝에 '/' 붙임 ('/인사' 와 '/인사/평가' 를 같은 규칙으로 잡기 위해)
#------------------------------------------------------------------
def normalize_folder(folder_path:str) -> str:
    normalized_path = str(folder_path).replace("\\", "/").strip()
    if normalized_path.endswith("*"):
        normalized_path = normalized_path[:-1]
    if not normalized_path.endswith("/"):
        normalized_path += "/"
    return normalized_path


#------------------------------------------------------------------
# 등급 값 하나를 검사한다 ('C' · 'S' · 'O' 만, 소문자 · critical/secure/open 도 받음)
# -out: grade:str = 'C' · 'S' · 'O' ('' 이면 잘못된 값)
#------------------------------------------------------------------
def normalize_grade(value) -> str:
    grade_text = str(value or "").strip()
    label_to_code = {"critical": "C", "secure": "S", "sensitive": "S", "open": "O"}
    if grade_text.lower() in label_to_code:
        return label_to_code[grade_text.lower()]
    if grade_text.upper() in GRADE_RANK:
        return grade_text.upper()
    return ""


#------------------------------------------------------------------
# 매핑 값 하나 {grade, name} 또는 'S' 를 읽는다.
# -out: rule:dict|None, error:str
#------------------------------------------------------------------
def _read_rule(key:str, value, section:str) -> Tuple[Optional[dict], str]:
    if isinstance(value, dict):
        grade = normalize_grade(value.get("grade"))
        name = str(value.get("name") or "")
    else:
        grade = normalize_grade(value)
        name = ""
    if not grade:
        return None, f"{section}.{key} 의 등급이 C/S/O 가 아닙니다: {value}"
    return {"grade": grade, "name": name}, ""


#------------------------------------------------------------------
# 매핑 YAML 을 읽는다. (FR-001)
# -in : path:str = 'config/business_grades.yaml'
# -option : taxonomy = dc_id 조상 상속 · 검사용 분류체계 (default=None)
# -out: table:BusinessGradeTable|None
# -out: warnings:list = 분류체계에 없거나 폐지된 dc_id 등 (plan 위험과 대책)
# -out: error:str = '' 이면 성공 (잘못된 등급이면 오류 → 서버 시작 때 알림)
#------------------------------------------------------------------
def load_business_grades(path:str, taxonomy=None) -> Tuple[Optional[BusinessGradeTable], list, str]:
    assert path, f'path is empty'
    warnings:list = []

    if not os.path.exists(path):
        return None, warnings, f"업무 기본등급 매핑 파일이 없습니다: {path}"
    try:
        with open(path, "r", encoding="utf-8") as mapping_file:
            data = yaml.safe_load(mapping_file) or {}
    except Exception as e:
        return None, warnings, f"업무 기본등급 매핑을 읽지 못했습니다: {e}"

    # 1) 업무 코드
    by_code:dict = {}
    for code, value in (data.get("BY_CODE") or {}).items():
        rule, error = _read_rule(key=str(code), value=value, section="BY_CODE")
        if error:
            return None, warnings, error
        by_code[str(code).strip()] = rule

    # 2) 문서분류체계 dc_id
    by_dc_id:dict = {}
    for dc_id, value in (data.get("BY_DC_ID") or {}).items():
        rule, error = _read_rule(key=str(dc_id), value=value, section="BY_DC_ID")
        if error:
            return None, warnings, error
        dc_id_text = str(dc_id).strip()
        by_dc_id[dc_id_text] = rule

        # 분류체계 판과 맞지 않으면 경고 (오류는 아님 — 개정 전 매핑일 수 있음)
        if taxonomy is not None:
            if dc_id_text not in taxonomy.nodes:
                warnings.append(f"BY_DC_ID.{dc_id_text} 가 분류체계 '{taxonomy.name}' 에 없습니다.")
            elif not taxonomy.nodes[dc_id_text].active:
                warnings.append(f"BY_DC_ID.{dc_id_text} 는 분류체계 '{taxonomy.name}' 에서 폐지(status 0)된 분류입니다.")
    if by_dc_id and taxonomy is None:
        warnings.append("BY_DC_ID 가 있지만 분류체계(BUSINESS_GRADE.TAXONOMY)가 없어 하위 분류 상속을 못 합니다 (같은 dc_id 만 찾음).")

    # 3) 폴더 접두
    by_folder:list = []
    for index, raw_rule in enumerate(data.get("BY_FOLDER") or []):
        prefix = str((raw_rule or {}).get("prefix") or "").strip()
        if not prefix:
            return None, warnings, f"BY_FOLDER[{index}] 에 prefix 가 없습니다."
        rule, error = _read_rule(key=f"[{index}]", value=raw_rule, section="BY_FOLDER")
        if error:
            return None, warnings, error
        rule["prefix"] = normalize_folder(prefix)
        by_folder.append(rule)

    table = BusinessGradeTable(by_code=by_code, by_dc_id=by_dc_id, by_folder=by_folder, taxonomy=taxonomy, path=path)
    return table, warnings, ""


#------------------------------------------------------------------
# 요청의 업무 정보로 기본등급을 찾는다. (FR-002 · FR-002a, 우선순위 code > dc_id > folder > AI 추정)
# -in : table:BusinessGradeTable|None
# -option : business_code · dc_id · folder_path:str = 요청 옵션 (시스템이 준 업무 정보)
# -option : taxonomy_result:dict = MD-004 판정 결과 (AI 추정에 씀, default=None)
# -option : infer:bool = AI 추정 허용 (BUSINESS_GRADE.INFER, default=False)
# -option : infer_min_prob:float = 추정 상속 최소 확률 (default=0.8)
# -out: decision:dict =
#     {"business_default": 'S'|None, "business_key": {kind, value, matched, name, inherited?, prob?}|None,
#      "business_inferred_candidate": {dc_id, prob, grade}|None, "note": 근거 문구, "has_system_info": bool}
#------------------------------------------------------------------
def resolve_business(table:Optional[BusinessGradeTable], business_code:str="", dc_id:str="", folder_path:str="",
                     taxonomy_result:Optional[dict]=None, infer:bool=False,
                     infer_min_prob:float=DEFAULT_INFER_MIN_PROB) -> dict:
    decision = {"business_default": None, "business_key": None, "business_inferred_candidate": None,
                "note": "", "has_system_info": False}

    business_code = str(business_code or "").strip()
    dc_id = str(dc_id or "").strip()
    folder_path = str(folder_path or "").strip()
    has_system_info = bool(business_code or dc_id or folder_path)
    decision["has_system_info"] = has_system_info

    if table is None:
        decision["note"] = "업무 매핑 없음 (매핑표가 없음)"
        return decision

    #==============================================================
    # 1) ~ 3) 시스템이 준 업무 정보 (앞의 것이 매핑에 있으면 뒤는 안 봄)
    #==============================================================
    if business_code and business_code in table.by_code:
        rule = table.by_code[business_code]
        decision["business_default"] = rule["grade"]
        decision["business_key"] = {"kind": KIND_CODE, "value": business_code, "matched": business_code, "name": rule["name"]}
        decision["note"] = f"업무 기본등급 {rule['grade']}(업무 코드 {business_code}{_name_suffix(rule['name'])})"
        return decision

    if dc_id:
        found = table.lookup_dc_id(dc_id)
        if found is not None:
            decision["business_default"] = found["grade"]
            decision["business_key"] = {"kind": KIND_DC_ID, "value": dc_id, "matched": found["matched"],
                                        "name": found["name"], "inherited": found["inherited"]}
            inherited_text = ""
            if found["inherited"]:
                inherited_text = f", 상위 분류 {found['matched']}에서 상속"
            decision["note"] = f"업무 기본등급 {found['grade']}(문서분류 {dc_id}{inherited_text})"
            return decision

    if folder_path:
        found = table.lookup_folder(folder_path)
        if found is not None:
            decision["business_default"] = found["grade"]
            decision["business_key"] = {"kind": KIND_FOLDER, "value": folder_path, "matched": found["matched"],
                                        "name": found["name"]}
            decision["note"] = f"업무 기본등급 {found['grade']}(폴더 {found['matched']}*)"
            return decision

    if has_system_info:
        # 시스템이 업무를 알려 줬지만 매핑에 없음 → AI 추정은 하지 않음 (US1 이 늘 우선)
        given:list = []
        if business_code:
            given.append(f"코드 {business_code}")
        if dc_id:
            given.append(f"문서분류 {dc_id}")
        if folder_path:
            given.append(f"폴더 {folder_path}")
        decision["note"] = "업무 매핑 없음 (" + ", ".join(given) + ")"
        return decision

    #==============================================================
    # 4) AI 추정 업무 (US3) — 업무 정보가 하나도 없을 때만
    #==============================================================
    if not infer:
        decision["note"] = "업무 정보 없음"
        return decision

    has_inference = (taxonomy_result is not None and taxonomy_result.get("status") == "success"
                     and not taxonomy_result.get("unassigned") and taxonomy_result.get("dc_id"))
    if not has_inference:
        decision["note"] = "업무 정보 없음"
        return decision

    inferred_id = str(taxonomy_result["dc_id"])
    inferred_prob = taxonomy_result.get("prob")
    if inferred_prob is None:
        inferred_prob = 1.0   # 규칙 엔진 후보(source=rule)는 확률이 없음 → 시스템 값처럼 믿음
    inferred_prob = float(inferred_prob)

    found = table.lookup_dc_id(inferred_id)
    if found is None:
        decision["note"] = f"업무 정보 없음 (AI 추정 업무 {inferred_id}({inferred_prob:.2f})는 매핑에 없음)"
        return decision

    if inferred_prob < infer_min_prob:
        decision["business_inferred_candidate"] = {"dc_id": inferred_id, "prob": round(inferred_prob, 4),
                                                   "grade": found["grade"], "matched": found["matched"]}
        decision["note"] = f"업무 추정 확률 {inferred_prob:.2f} < {infer_min_prob:.2f} — 상속 안 함"
        return decision

    decision["business_default"] = found["grade"]
    decision["business_key"] = {"kind": KIND_INFERRED, "value": inferred_id, "matched": found["matched"],
                                 "name": found["name"], "inherited": found["inherited"], "prob": round(inferred_prob, 4)}
    decision["note"] = f"AI 추정 업무 {inferred_id}({inferred_prob:.2f}) → 기본등급 {found['grade']}"
    return decision


def _name_suffix(name:str) -> str:
    if name:
        return f" {name}"
    return ""


#------------------------------------------------------------------
# 최종 등급을 정한다. (FR-003) max(업무 기본등급, 내용 등급)
# -in : content_grade:str = 내용 판정 'C' · 'S' · 'O'
# -in : decision:dict = resolve_business() 결과
# -out: final_grade:str, grade_source:str ('content' | 'business' | 'business_inferred')
#   => 업무 기본등급과 내용 등급이 같으면 'content' (내용만으로도 그 등급)
#------------------------------------------------------------------
def decide_final_grade(content_grade:str, decision:dict) -> Tuple[str, str]:
    assert content_grade in GRADE_RANK, f'content_grade is wrong: {content_grade}'

    business_default = decision.get("business_default")
    if not business_default:
        return content_grade, SOURCE_CONTENT
    if GRADE_RANK[business_default] <= GRADE_RANK[content_grade]:
        return content_grade, SOURCE_CONTENT

    business_key = decision.get("business_key") or {}
    if business_key.get("kind") == KIND_INFERRED:
        return business_default, SOURCE_INFERRED
    return business_default, SOURCE_BUSINESS


#------------------------------------------------------------------
# 근거 문구 (FR-004) : 기본등급 출처와 상향 사유
# -in : content_grade:str · final_grade:str · decision:dict
# -option : content_reason:str = 내용 판정 주 근거 (상향 사유로 붙임, 예 '2호 …')
# -out: text:str
#   예) '업무 기본등급 S(업무 코드 A1234567 인사평가 운영) 적용 — 내용 판정 O'
#       '내용 기반 상향 S→C (2호 …) — 업무 기본등급 S(업무 코드 …)'
#       '업무 매핑 없음 (코드 Z999) — 내용 판정 그대로'
#------------------------------------------------------------------
def business_reason_text(content_grade:str, final_grade:str, decision:dict, content_reason:str="") -> str:
    business_default = decision.get("business_default")
    note = decision.get("note", "")

    if not business_default:
        return f"{note} — 내용 판정 그대로"

    if GRADE_RANK[content_grade] > GRADE_RANK[business_default]:
        reason_text = ""
        if content_reason:
            reason_text = f" ({content_reason})"
        return f"내용 기반 상향 {business_default}→{content_grade}{reason_text} — {note}"

    if final_grade == content_grade:
        return f"{note} — 내용 판정 {content_grade} 와 같음"
    return f"{note} 적용 — 내용 판정 {content_grade}"
