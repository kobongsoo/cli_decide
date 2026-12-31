#----------------------------------------------------------------------
# 사전 시험 (MD-050 US2) · 다시 적용 계획 (US3) — 저장된 결과에 규칙을 대어 보기만 함 (보내지 않음)
#----------------------------------------------------------------------

from typing import Callable

from src.server.actions.local_encrypt import DEMO_NOTE
from src.server.actions.rules import TYPE_LOCAL_ENCRYPT, TYPE_WEBHOOK, ActionTable, canonical
from src.server.actions.store import STATUS_PENDING, STATUS_SKIPPED, content_of

# 다시 적용 항목의 종류
KIND_ADD, KIND_CHANGE, KIND_MANUAL = "add", "change", "manual"      # 새로 걸기 · 내용이 바뀜 · 사람이 풀지 정함


#------------------------------------------------------------------
# 이 문서에 실제로 걸 수 있는 조치만 (웹훅은 문서중앙화 문서만, 데모 사본은 서버가 읽을 수 있는 로컬 파일만)
# -in : encrypt_block_fn = 문서 → 사본을 만들 수 없는 까닭 ('' 이면 만들 수 있음)
#------------------------------------------------------------------
def applicable(actions:list, facts:dict, encrypt_block_fn:Callable) -> list:
    usable:list = []
    for action in actions:
        is_blocked = not facts["doc_id"] if action["type"] == TYPE_WEBHOOK else bool(encrypt_block_fn(facts))
        if not is_blocked:
            usable.append(action)
    return usable


#------------------------------------------------------------------
# 사전 시험
# -in : rows:list = latest_facts() 결과, table:ActionTable
# -out: {counts, conflicts, uncovered, items} — 목록은 list_limit 건까지, 건수는 전부
#------------------------------------------------------------------
def run_dry_run(rows:list, table:ActionTable, list_limit:int, encrypt_block_fn:Callable) -> dict:
    by_action, by_grade = {}, {}
    counts = {"documents": len(rows), "with_action": 0, "waiting_review": 0, "conflicts": 0, "uncovered_cs": 0, "not_applicable": 0}
    items, conflicts, uncovered = [], [], []
    for facts in rows:
        by_grade[facts["grade"] or "?"] = by_grade.get(facts["grade"] or "?", 0) + 1
        actions, rule_ids = table.resolve(facts)
        usable = applicable(actions, facts, encrypt_block_fn)
        shown = {"doc_id": facts["doc_id"], "request_id": facts["request_id"], "grade": facts["grade"]}
        # 1) 걸릴 조치
        if usable:
            counts["with_action"] += 1
            items.append({**shown, "rule_ids": rule_ids, "actions": [{key: action[key] for key in ("target", "action", "params", "rule_id")} for action in usable]})
        for action in usable:
            name = f"{facts['grade']} · {action['target']} · {action['action']}"
            by_action[name] = by_action.get(name, 0) + 1
        # 2) 규칙이 겹친 문서
        if len(rule_ids) > 1:
            counts["conflicts"] += 1
            conflicts.append({**shown, "rule_ids": rule_ids, "applied": [f"{action['target']} · {action['action']}" for action in usable]})
        # 3) 조치가 없는 까닭
        if actions and not usable:
            counts["not_applicable"] += 1
        if not actions and facts["is_review_pending"] and table.resolve({**facts, "is_review_pending": False})[0]:
            counts["waiting_review"] += 1
        elif not rule_ids and facts["grade"] in ("C", "S"):
            counts["uncovered_cs"] += 1
            uncovered.append(shown)
    counts["by_grade"] = by_grade
    counts["by_action"] = dict(sorted(by_action.items()))
    return {"counts": counts, "conflicts": conflicts[:list_limit], "uncovered": uncovered[:list_limit], "items": items[:list_limit],
            "is_truncated": max(len(conflicts), len(uncovered), len(items)) > list_limit}


#------------------------------------------------------------------
# 사전 시험 결과를 사람이 읽는 글로
#------------------------------------------------------------------
def report_markdown(report:dict, table:ActionTable) -> str:
    counts = report["counts"]
    lines = ["# 등급별 보호 조치 사전 시험", "", f"- 규칙표 지문: `{table.version[:19]}…` · 겹침 처리: {table.conflict}",
             f"- 문서 {counts['documents']}건 중 조치가 걸릴 문서 **{counts['with_action']}건** (아직 아무것도 보내지 않았습니다)",
             f"- 사람 확인을 기다리는 문서 {counts['waiting_review']}건 · 규칙이 겹친 문서 {counts['conflicts']}건 · 규칙이 없는 C/S 문서 {counts['uncovered_cs']}건 "
             f"· 조치할 수 없는 문서(문서 ID 나 로컬 파일이 없음) {counts['not_applicable']}건", "", "| 등급 · 대상 · 조치 | 건수 |", "|---|---:|"]
    lines += [f"| {name} | {count} |" for name, count in counts["by_action"].items()] or ["| 없음 | 0 |"]
    if table.rejected:
        lines += ["", "## 쓰지 않는 규칙", ""] + [f"- `{item['id']}`: {item['reason']}" for item in table.rejected]
    if any(target["type"] == TYPE_LOCAL_ENCRYPT for target in table.targets.values()):
        lines += ["", f"> local_encrypt 는 {DEMO_NOTE}. 원본은 그대로 남습니다."]
    for title, name in (("규칙이 겹친 문서", "conflicts"), ("규칙이 없는 C/S 문서", "uncovered")):
        if report[name]:
            lines += ["", f"## {title}", ""] + [f"- {item['doc_id'] or item['request_id']} ({item['grade']})" + (f" — {', '.join(item['rule_ids'])}" if "rule_ids" in item else "")
                                               for item in report[name]]
    if report["is_truncated"]:
        lines += ["", "(목록이 길어 앞부분만 적었습니다. 건수는 전부 센 값입니다.)"]
    return "\n".join(lines) + "\n"


#------------------------------------------------------------------
# 다시 적용 계획 : 지금 규칙대로면 걸려야 할 것 ↔ 지금 걸려 있는 것
# -in : applied:dict = ActionStore.applied()
# -out: items:list = [{kind, doc_key, doc_id, request_id, target, action, params, grade, status}]
#       => manual 은 자동으로 보내지 않는다. 등급이 내려갔거나 규칙이 빠진 문서로, 풀지 말지 사람이 정한다
#------------------------------------------------------------------
def build_plan_items(rows:list, table:ActionTable, applied:dict, encrypt_block_fn:Callable) -> list:
    items:list = []
    applied_of_doc:dict = {}                                    # {문서: {(대상, 조치): 기록}}
    for (doc_key, target, action_name), record in applied.items():
        applied_of_doc.setdefault(doc_key, {})[(target, action_name)] = record
    for facts in rows:
        # 확정을 기다리는 동안은 이미 걸린 조치를 '풀 것' 으로 보지 않음
        actions = applicable(table.resolve(facts)[0], facts, encrypt_block_fn)
        wanted_keys = {(action["target"], action["action"]) for action in actions}
        base = {"doc_key": facts["doc_key"], "doc_id": facts["doc_id"], "request_id": facts["request_id"], "grade": facts["grade"]}
        for action in actions:
            current = applied_of_doc.get(facts["doc_key"], {}).get((action["target"], action["action"]))
            is_same = current is not None and current["params_json"] == canonical(action["params"]) and current["content_sha256"] == content_of(action, facts)
            if not is_same:
                items.append({**base, "kind": KIND_ADD if current is None else KIND_CHANGE, "target": action["target"], "action": action["action"],
                              "params": action["params"], "status": STATUS_PENDING})
        if not facts["is_review_pending"]:
            for target, action_name in applied_of_doc.get(facts["doc_key"], {}):
                if (target, action_name) not in wanted_keys:
                    items.append({**base, "kind": KIND_MANUAL, "target": target, "action": action_name, "params": {}, "status": STATUS_SKIPPED})
    return items
