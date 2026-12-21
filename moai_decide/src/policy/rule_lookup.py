#----------------------------------------------------------------------
# 업무 키(업무 코드 · dc_id · 폴더)로 규칙을 찾는 공용 함수 (MD-005 업무 기본등급 · MD-024 보존기간이 함께 씀)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.policy.rule_lookup import lookup_rule, lookup_dc_id_rule, lookup_folder_rule, normalize_folder
# - 출처 : cli_decide/specs/MD-024-retention-policy-output/plan.md (Technical Context — 찾기 부분을 공용 함수로 떼어 냄)
#----------------------------------------------------------------------
# 왜 따로 떼어 냈나:
#   - 업무 기본등급(business_grades.yaml)과 보존기간(retention_rules.yaml)은 '같은 키 · 같은 상속 규칙'을 따라야 한다.
#     => 코드를 복사하면 나중에 한쪽만 고쳐 상속 규칙이 갈라질 수 있어서 한 곳에 둔다 (plan Complexity Tracking).
#   - 찾기 규칙 (앞의 것이 규칙에 있으면 뒤는 안 봄) :
#       1) business_code — 정확히 같은 코드             → BY_CODE
#       2) dc_id         — 자기 → 부모 → … 처음 만나는 규칙 (분류체계를 알 때만 조상 상속) → BY_DC_ID
#       3) folder_path   — 가장 긴 접두 규칙             → BY_FOLDER
#   - 규칙 값(rule dict)의 모양은 부르는 쪽 마음대로 (등급이면 {grade, name}, 보존기간이면 {period, disposition, name}).
#     이 파일은 '어느 규칙이 걸렸는지'만 알려 준다.
#----------------------------------------------------------------------
# 호출 예시
# from src.policy.rule_lookup import lookup_rule
# found = lookup_rule(by_code={"A1": {...}}, by_dc_id={"DC_004": {...}}, by_folder=[{"prefix": "/인사/", ...}],
#                     taxonomy=None, business_code="", dc_id="DC_004", folder_path="")
# => {"kind": "dc_id", "value": "DC_004", "matched": "DC_004", "inherited": False, "rule": {...}}
#----------------------------------------------------------------------

from typing import Optional

# 전역 변수들 선언
#----------------------------------------------------------------------
KIND_CODE = "code"        # 업무 코드로 찾음
KIND_DC_ID = "dc_id"      # 문서분류 dc_id 로 찾음 (조상 상속 포함)
KIND_FOLDER = "folder"    # 폴더 접두로 찾음


#------------------------------------------------------------------
# 폴더 경로 정리 : '\' → '/', 끝에 '/' 붙임 ('/인사' 와 '/인사/평가' 를 같은 규칙으로 잡기 위해)
#   => 접두 끝의 '*' 는 무시 ('/인사/*' == '/인사/')
# -in : folder_path:str = '\\인사\\평가'
# -out: normalized_path:str = '/인사/평가/'
#------------------------------------------------------------------
def normalize_folder(folder_path:str) -> str:
    normalized_path = str(folder_path).replace("\\", "/").strip()
    if normalized_path.endswith("*"):
        normalized_path = normalized_path[:-1]
    if not normalized_path.endswith("/"):
        normalized_path += "/"
    return normalized_path


#------------------------------------------------------------------
# 폴더 규칙 목록을 가장 긴 접두가 먼저 오도록 정렬한다.
# -in : by_folder:list = [{"prefix": "/인사/", ...}, {"prefix": "/인사/공지/", ...}]
# -out: sorted_rules:list = [{"prefix": "/인사/공지/", ...}, {"prefix": "/인사/", ...}]
#------------------------------------------------------------------
def sort_folder_rules(by_folder:list) -> list:
    sorted_rules = sorted(by_folder, key=lambda rule: -len(rule["prefix"]))   # 접두가 길수록 앞에
    return sorted_rules


#------------------------------------------------------------------
# dc_id 로 규칙 찾기 : 자기 → 부모 → … 처음 만나는 규칙 (MD-005 plan 결정 4)
# -in : by_dc_id:dict = {"DC_004": {...}}
# -in : taxonomy = MD-004 Taxonomy (None 이거나 체계에 없는 dc_id 면 정확히 같은 키만)
# -in : dc_id:str = 'DC_004_002'
# -out: found:dict|None = {"rule": 규칙 값, "matched": 규칙에서 찾은 dc_id, "inherited": 조상에서 왔는지}
#------------------------------------------------------------------
def lookup_dc_id_rule(by_dc_id:dict, taxonomy, dc_id:str) -> Optional[dict]:
    if not dc_id:
        return None

    # 1) 찾아볼 dc_id 후보 : 분류체계를 모르면(또는 체계에 없는 dc_id 면) 자기 하나만
    candidate_ids:list = [dc_id]
    knows_tree = taxonomy is not None and dc_id in taxonomy.nodes
    if knows_tree:
        candidate_ids = list(reversed(taxonomy.path_ids(dc_id)))   # [자기, 부모, …, 최상위]

    # 2) 가까운 것부터 차례로 찾아봄
    for candidate_id in candidate_ids:
        if candidate_id in by_dc_id:
            is_inherited = candidate_id != dc_id   # 자기 말고 조상에서 찾았으면 상속
            return {"rule": by_dc_id[candidate_id], "matched": candidate_id, "inherited": is_inherited}
    return None


#------------------------------------------------------------------
# 폴더 경로로 규칙 찾기 : 가장 긴 접두 규칙 (MD-005 US1 시나리오 4)
# -in : sorted_folder_rules:list = sort_folder_rules() 로 정렬한 [{"prefix": "/인사/", ...}] (prefix 는 normalize_folder 값)
# -in : folder_path:str = '/인사/평가/2026'
# -out: found:dict|None = {"rule": 규칙 값, "matched": 걸린 접두}
#------------------------------------------------------------------
def lookup_folder_rule(sorted_folder_rules:list, folder_path:str) -> Optional[dict]:
    if not folder_path:
        return None
    normalized_path = normalize_folder(folder_path)
    for rule in sorted_folder_rules:
        if normalized_path.startswith(rule["prefix"]):
            return {"rule": rule, "matched": rule["prefix"]}
    return None


#------------------------------------------------------------------
# 업무 키 셋으로 규칙 하나를 찾는다. (우선순위 code > dc_id > folder)
#   => 앞의 키가 주어졌어도 규칙에 없으면 다음 키를 본다 (MD-005 resolve_business 와 같은 동작).
# -in : by_code:dict · by_dc_id:dict · by_folder:list(sort_folder_rules 로 정렬된 것)
# -in : taxonomy = dc_id 조상 상속용 분류체계 (None 이면 같은 dc_id 만)
# -option : business_code · dc_id · folder_path:str = 요청이 준 업무 정보 (default='')
# -out: found:dict|None = {"kind": code|dc_id|folder, "value": 요청 값, "matched": 규칙 키, "inherited": bool, "rule": 규칙 값}
#------------------------------------------------------------------
def lookup_rule(by_code:dict, by_dc_id:dict, by_folder:list, taxonomy=None,
                business_code:str="", dc_id:str="", folder_path:str="") -> Optional[dict]:
    business_code = str(business_code or "").strip()
    dc_id = str(dc_id or "").strip()
    folder_path = str(folder_path or "").strip()

    # 1) 업무 코드 (정확히 같은 키만)
    if business_code and business_code in by_code:
        return {"kind": KIND_CODE, "value": business_code, "matched": business_code, "inherited": False,
                "rule": by_code[business_code]}

    # 2) 문서분류 dc_id (조상 상속)
    if dc_id:
        found_dc = lookup_dc_id_rule(by_dc_id=by_dc_id, taxonomy=taxonomy, dc_id=dc_id)
        if found_dc is not None:
            return {"kind": KIND_DC_ID, "value": dc_id, "matched": found_dc["matched"],
                    "inherited": found_dc["inherited"], "rule": found_dc["rule"]}

    # 3) 폴더 (가장 긴 접두)
    if folder_path:
        found_folder = lookup_folder_rule(sorted_folder_rules=by_folder, folder_path=folder_path)
        if found_folder is not None:
            return {"kind": KIND_FOLDER, "value": folder_path, "matched": found_folder["matched"],
                    "inherited": False, "rule": found_folder["rule"]}

    # 4) 어느 키로도 못 찾음
    return None
