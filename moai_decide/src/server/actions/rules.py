#----------------------------------------------------------------------
# 등급별 보호 조치 규칙표 (MD-050) — 읽기 · 검사 · 지문 · 문서에 맞는 조치 찾기
# - 설치 : pip install PyYAML
# - 설정 : config/settings.yaml 의 GRADE_ACTIONS, 규칙표 config/grade_actions.yaml
# - 출처 : specs/MD-050-grade-protection-actions (FR-002 · FR-011 · FR-012)
#----------------------------------------------------------------------
# 틀렸을 때 :
#   => 모양이 틀린 규칙표   : 표 전체를 쓰지 않음 (table.error 에 까닭)
#   => 보낼 수 없는 규칙    : 그 규칙만 뺌 (table.rejected 에 까닭 — 허용 밖 주소 · command · 비밀값 없음 · 데모 꺼짐)
#----------------------------------------------------------------------
# 호출 예시
# table = load_table(path='config/grade_actions.yaml', settings=settings, base_dir='/…/moai_decide')
# actions, rule_ids = table.resolve(facts)
#----------------------------------------------------------------------

import hashlib
import json
import os
import re
import unicodedata

import yaml  # pip install PyYAML

from src.server.actions.local_encrypt import check_local_encrypt
from src.server.security import is_callback_url_allowed

# 전역 변수들 선언
#----------------------------------------------------------------------
TYPE_WEBHOOK, TYPE_LOCAL_ENCRYPT = "webhook", "local_encrypt"
DEFAULT_ACTION_SETTINGS:dict = {
    "ENABLED": False, "ACTIONS_FILE": "config/grade_actions.yaml", "ALLOW_HOSTS": [], "REQUIRE_DRY_RUN": True, "WORKERS": 2,
    "LIST_LIMIT": 200, "RETRIES": 4, "BACKOFF_SEC": 2, "TIMEOUT_SEC": 10, "LOCAL_ENCRYPT": {}}
DEFAULT_LOCAL_ENCRYPT:dict = {"ENABLED": False, "OUTPUT_DIR": "data/poc_encrypted", "KEY_ENV": "MOAI_POC_ENCRYPT_KEY", "MAX_FILE_MB": 200}
TABLE_KEYS = {"version", "conflict", "targets", "rules"}
RULE_KEYS = {"id", "when", "do", "on_review", "on_error", "priority"}
WHEN_LIST_KEYS = ("grade", "doc_type", "system_id", "repository")     # 여러 값 중 하나면 맞음
TARGET_KEYS = {"type", "url", "secret_env"}
NAME_PATTERN = re.compile(r"[A-Za-z0-9_\-.]{1,64}")                    # 대상 · 규칙 · 조치 이름
STRONG_WORDS = ("deny", "block", "true", "on")                         # 겹칠 때 더 강한 쪽으로 보는 값


class TableError(ValueError):
    """규칙표 모양이 틀림 (글은 그대로 화면 · 로그에 보임)"""


# 설정 GRADE_ACTIONS 를 기본값과 합침
def merge_action_settings(settings:dict) -> dict:
    merged = dict(DEFAULT_ACTION_SETTINGS)
    for key, value in (settings.get("GRADE_ACTIONS") or {}).items():
        if value is not None:
            merged[key] = value
    merged["LOCAL_ENCRYPT"] = {**DEFAULT_LOCAL_ENCRYPT, **(merged["LOCAL_ENCRYPT"] or {})}
    return merged


# 순서와 상관없이 같은 값이면 같은 글
def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def text_key(value) -> str:
    return unicodedata.normalize("NFC", str(value)).strip()


def _need(condition, message:str):
    if not condition:
        raise TableError(message)


#------------------------------------------------------------------
# 두 값 중 더 강한 쪽 (True · 'deny' · 'block'). 어느 쪽인지 모르면 앞의 것(우선순위 높은 규칙)
#------------------------------------------------------------------
def stronger(first, second):
    is_first_strong = str(first).lower() in STRONG_WORDS
    is_second_strong = str(second).lower() in STRONG_WORDS
    return second if is_second_strong and not is_first_strong else first


#######################################################################################################
# ActionTable 클래스 : 검사를 마친 규칙표
#######################################################################################################
class ActionTable:

    def __init__(self, targets:dict, rules:list, rejected:list, conflict:str, error:str = ""):
        self.targets = targets        # {이름: {type, url, secret_env}}
        self.rules = rules            # 우선순위 높은 순 [{id, when, do, on_review, priority}]
        self.rejected = rejected      # [{id, reason}]
        self.conflict = conflict      # strictest | first
        self.error = error            # '' 이 아니면 표 전체를 못 씀
        # 빠진 규칙이 달라져도 실제 조치가 달라지므로 '쓰는 규칙' 으로 지문을 만듦
        content = canonical({"targets": targets, "rules": rules, "conflict": conflict})
        self.version = "" if error else "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()

    #------------------------------------------------------------------
    # 문서 하나에 걸 조치를 찾는다.
    # -in : facts:dict = {grade, doc_types:list, system_id, repository, zone_violation, is_review_pending}
    # -out: actions:list = [{target, type, action, params, rule_id}], rule_ids:list = 맞은 규칙 전부
    #       => strictest : 맞은 규칙의 조치를 모두 건다. 같은 조치의 params 가 다르면 더 강한 값
    #       => first     : 우선순위가 가장 높은 규칙 하나만
    #------------------------------------------------------------------
    def resolve(self, facts:dict) -> tuple:
        matched = [rule for rule in self.rules if self.is_match(rule, facts)]
        rule_ids = [rule["id"] for rule in matched]
        if self.conflict == "first":
            matched = matched[:1]
        chosen:dict = {}
        for rule in matched:                                    # 우선순위 높은 규칙부터
            for step in rule["do"]:
                key = (step["target"], step["action"])
                if key not in chosen:
                    chosen[key] = {"target": step["target"], "type": self.targets[step["target"]]["type"], "action": step["action"],
                                   "params": dict(step["params"]), "rule_id": rule["id"]}
                    continue
                params = chosen[key]["params"]
                for name, value in step["params"].items():
                    params[name] = stronger(params[name], value) if name in params else value
        return list(chosen.values()), rule_ids

    @staticmethod
    def is_match(rule:dict, facts:dict) -> bool:
        if facts["is_review_pending"] and rule["on_review"] == "wait":
            return False                                        # 사람이 확정할 때까지 기다림
        when = rule["when"]
        given = {"grade": [facts["grade"]], "doc_type": facts["doc_types"], "system_id": [facts["system_id"]], "repository": [facts["repository"]]}
        for name in WHEN_LIST_KEYS:
            if name in when and not {text_key(value) for value in given[name] if value} & set(when[name]):
                return False
        return "zone_violation" not in when or when["zone_violation"] == facts["zone_violation"]

    # GET /actions/rules 응답 (비밀값은 환경 변수 이름만 들어 있음)
    def view(self) -> dict:
        return {"actions_version": self.version, "error": self.error, "conflict": self.conflict, "targets": self.targets,
                "rules": self.rules, "rejected": self.rejected}


#------------------------------------------------------------------
# 규칙표를 읽고 검사한다. (예외를 던지지 않음)
# -in : path:str = 규칙표 파일, settings:dict = settings.yaml 전체, base_dir:str = moai_decide 폴더
# -out: table:ActionTable (틀리면 table.error 에 까닭)
#------------------------------------------------------------------
def load_table(path:str, settings:dict, base_dir:str) -> ActionTable:
    try:
        with open(path, encoding="utf-8") as table_file:
            raw = yaml.safe_load(table_file)
        return build_table(raw=raw, settings=settings, base_dir=base_dir)
    except TableError as e:
        message = str(e)
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as e:
        message = f"규칙표를 읽지 못했습니다: {os.path.basename(path)} ({type(e).__name__})"
    return ActionTable(targets={}, rules=[], rejected=[], conflict="strictest", error=message)


def build_table(raw, settings:dict, base_dir:str) -> ActionTable:
    # 1) 표 전체 모양
    raw = {} if raw is None else raw
    _need(isinstance(raw, dict), "규칙표는 targets · rules 가 든 모양이어야 합니다.")
    _need(not set(raw) - TABLE_KEYS, f"규칙표에 모르는 항목이 있습니다: {sorted(map(str, set(raw) - TABLE_KEYS))}")
    _need(raw.get("version", 1) == 1, "규칙표 version 은 1 이어야 합니다.")
    conflict = raw.get("conflict", "strictest")
    _need(conflict in ("strictest", "first"), "conflict 는 strictest 또는 first 여야 합니다.")
    raw_targets = raw.get("targets") or {}
    raw_rules = raw.get("rules") or []
    _need(isinstance(raw_targets, dict) and isinstance(raw_rules, list), "targets 는 이름별 모음, rules 는 목록이어야 합니다.")

    # 2) 대상마다 쓸 수 있는지
    targets, blocked = {}, {}
    for name, target in raw_targets.items():
        _need(NAME_PATTERN.fullmatch(str(name)), f"대상 이름은 영문 · 숫자 · _ - . 만 됩니다: {name}")
        _need(isinstance(target, dict) and not set(target) - TARGET_KEYS and target.get("type"), f"대상 '{name}' 은 {{type, url, secret_env}} 모양이어야 합니다.")
        targets[str(name)] = {key: str(value) for key, value in target.items()}
        reason = blocked_reason(target=targets[str(name)], settings=settings, base_dir=base_dir)
        if reason:
            blocked[str(name)] = reason

    # 3) 규칙마다 모양을 보고, 못 쓰는 대상이 하나라도 있으면 그 규칙을 뺌
    rules, rejected, seen_ids = [], [], set()
    for index, raw_rule in enumerate(raw_rules):
        rule = parse_rule(raw_rule=raw_rule, index=index, targets=targets)
        _need(rule["id"] not in seen_ids, f"규칙 id 가 겹칩니다: {rule['id']}")
        seen_ids.add(rule["id"])
        reasons = sorted({f"{step['target']}: {blocked[step['target']]}" for step in rule["do"] if step["target"] in blocked})
        if reasons:
            rejected.append({"id": rule["id"], "reason": " / ".join(reasons)})
        else:
            rules.append(rule)
    rules.sort(key=lambda rule: -rule["priority"])              # 같은 값이면 적은 순서 그대로 (파이썬 정렬은 순서를 지킴)
    return ActionTable(targets=targets, rules=rules, rejected=rejected, conflict=conflict)


#------------------------------------------------------------------
# 대상을 쓸 수 없는 까닭 ('' 이면 쓸 수 있음)
#------------------------------------------------------------------
def blocked_reason(target:dict, settings:dict, base_dir:str) -> str:
    action_settings = merge_action_settings(settings)
    #-------------------------------------------------------------------
    if target["type"] == TYPE_WEBHOOK:
        is_ok, message = is_action_url_allowed(url=target.get("url", ""), settings=settings)
        if not is_ok:
            return message
        if not os.environ.get(target.get("secret_env", ""), ""):
            return "서명 비밀값이 없습니다. secret_env 에 적은 이름의 환경 변수를 서버에 넣으세요."
        return ""
    #-------------------------------------------------------------------
    if target["type"] == TYPE_LOCAL_ENCRYPT:
        return check_local_encrypt(demo_settings=action_settings["LOCAL_ENCRYPT"], settings=settings, base_dir=base_dir)
    #-------------------------------------------------------------------
    if target["type"] == "command":
        return "command 조치는 받지 않습니다 (서버에서 명령이 실행될 수 있음)."
    return f"모르는 조치 종류입니다: {target['type']}"


# 콜백과 같은 주소 검사 (허용 목록만 GRADE_ACTIONS.ALLOW_HOSTS)
def is_action_url_allowed(url:str, settings:dict) -> tuple:
    allow_hosts = merge_action_settings(settings)["ALLOW_HOSTS"]
    is_ok, message = is_callback_url_allowed(callback_url=url, settings={"ASYNC": {"CALLBACK_ALLOW_HOSTS": allow_hosts}})
    return is_ok, message.replace("ASYNC.CALLBACK_ALLOW_HOSTS", "GRADE_ACTIONS.ALLOW_HOSTS").replace("callback_url", "url").replace("콜백", "조치")


def parse_rule(raw_rule, index:int, targets:dict) -> dict:
    _need(isinstance(raw_rule, dict), f"{index + 1}번째 규칙은 {{id, when, do}} 모양이어야 합니다.")
    rule_id = str(raw_rule.get("id") or "")
    _need(NAME_PATTERN.fullmatch(rule_id), f"{index + 1}번째 규칙의 id 는 영문 · 숫자 · _ - . 만 됩니다.")
    _need(not set(raw_rule) - RULE_KEYS, f"규칙 '{rule_id}' 에 모르는 항목이 있습니다: {sorted(map(str, set(raw_rule) - RULE_KEYS))}")

    # 1) 조건 (비워 두면 모든 문서에 걸리므로 하나는 꼭 있어야 함)
    raw_when = raw_rule.get("when")
    _need(isinstance(raw_when, dict) and raw_when, f"규칙 '{rule_id}' 에 when 조건이 하나는 있어야 합니다.")
    _need(not set(raw_when) - {*WHEN_LIST_KEYS, "zone_violation"}, f"규칙 '{rule_id}' 의 when 에 모르는 조건이 있습니다: {sorted(map(str, raw_when))}")
    when:dict = {}
    for name in WHEN_LIST_KEYS:
        if name in raw_when:
            values = raw_when[name] if isinstance(raw_when[name], list) else [raw_when[name]]
            _need(values and all(isinstance(value, (str, int)) and text_key(value) for value in values), f"규칙 '{rule_id}' 의 {name} 값이 비었거나 틀립니다.")
            when[name] = sorted({text_key(value).upper() if name == "grade" else text_key(value) for value in values})
    _need(set(when.get("grade", [])) <= {"C", "S", "O"}, f"규칙 '{rule_id}' 의 grade 는 C · S · O 만 됩니다.")
    if "zone_violation" in raw_when:
        _need(isinstance(raw_when["zone_violation"], bool), f"규칙 '{rule_id}' 의 zone_violation 은 true 또는 false 여야 합니다.")
        when["zone_violation"] = raw_when["zone_violation"]

    # 2) 조치
    raw_steps = raw_rule.get("do")
    _need(isinstance(raw_steps, list) and raw_steps, f"규칙 '{rule_id}' 에 do 조치가 하나는 있어야 합니다.")
    steps:list = []
    for step in raw_steps:
        _need(isinstance(step, dict) and not set(step) - {"target", "action", "params"}, f"규칙 '{rule_id}' 의 do 는 {{target, action, params}} 모양이어야 합니다.")
        _need(str(step.get("target")) in targets, f"규칙 '{rule_id}' 의 대상이 targets 에 없습니다: {step.get('target')}")
        _need(NAME_PATTERN.fullmatch(str(step.get("action") or "")), f"규칙 '{rule_id}' 의 action 이름이 틀립니다.")
        params = step.get("params") or {}
        _need(isinstance(params, dict) and all(isinstance(value, (str, int, float, bool)) for value in params.values()), f"규칙 '{rule_id}' 의 params 는 '이름: 값' 이어야 합니다.")
        steps.append({"target": str(step["target"]), "action": str(step["action"]), "params": {str(name): value for name, value in params.items()}})

    # 3) 나머지
    on_review = raw_rule.get("on_review", "wait")
    _need(on_review in ("wait", "send"), f"규칙 '{rule_id}' 의 on_review 는 wait 또는 send 여야 합니다.")
    _need(raw_rule.get("on_error", "none") == "none", f"규칙 '{rule_id}' 의 on_error 는 none 만 됩니다 (판정 실패에는 조치하지 않음).")
    priority = raw_rule.get("priority", 0)
    _need(isinstance(priority, int) and not isinstance(priority, bool), f"규칙 '{rule_id}' 의 priority 는 정수여야 합니다.")
    return {"id": rule_id, "when": when, "do": steps, "on_review": on_review, "priority": priority}
