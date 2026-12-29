#----------------------------------------------------------------------
# 저장소 망 등급 상한 위반(spill) 점검 · 경보 — '이 저장소에 둘 수 있는 등급'보다 높은 문서를 찾는다. (MD-043)
# - 설치 : 없음 (requests 는 콜백이 이미 씀)
# - 실행 : 서버(app.py)가 결과를 저장하기 직전 · 직후에 부른다
# - 출처 : cli_decide/specs/MD-043-zone-violation-alert/spec.md
# - 주의 : 판정 등급 · 최종 등급 · 확률은 바꾸지 않는다. 경보에는 문서 글 · 키워드를 넣지 않는다.
#----------------------------------------------------------------------
# 어떻게 하나:
#   => 허용 등급은 결과에 붙은 system_id(+ repository) 로 찾는다. REPO_SCAN.ROOTS 의 max_grade 도 같은 규칙이 된다.
#   => 점검 등급 = 검토 중이면 최종 · 잠정 등급 중 높은 쪽 (grades.effective_grade 와 같은 규칙, 과소 분류 방지)
#   => 위반 목록은 저장된 최신 결과와 '지금 설정'으로 그때그때 계산한다 → 허용 등급을 바꿔도 다시 판정하지 않음
#   => 같은 문서 · 본문 · 허용 등급 · 점검 등급이면 경보는 한 번만 (zone_alerts.alert_key 가 고유)
#----------------------------------------------------------------------
# 호출 예시
# rules = build_zone_rules(settings)                                      # {('PR-01', None): {'max_grade': 'O', …}}
# zone = check_row(row={'final_grade': 'C', …}, system_id='PR-01', repository=None, rules=rules)
# => {'max_grade': 'O', 'grade': 'C', 'violated': True, 'rule': 'PR-01'}
#----------------------------------------------------------------------

import hashlib
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from src.server.callback import send_callback
from src.server.grades import effective_grade
from src.server.triage import GRADE_RANK

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_ZONE_SETTINGS:dict = {
    "ENABLED": False,
    "LIMITS": [],               # [{'system_id': 'PR-01', 'repository': 'nas1'(선택), 'max_grade': 'O'}]
    "ALERT_URL": "",            # 비우면 경보 없이 표시 · 목록만
    "ALERT_MAX_PER_MIN": 60,    # 1분에 보낼 경보 수. 넘으면 보류(suppressed)로 기록
    "MASK_PATH": False,         # True 면 경보 · 목록에 파일 이름만
}
ALERT_PENDING = "pending"         # 보내는 중
ALERT_SENT = "sent"               # 받음 (2xx)
ALERT_FAILED = "failed"           # 재시도까지 실패 → 같은 문서가 다시 저장되면 한 번 더 시도
ALERT_SUPPRESSED = "suppressed"   # 분당 상한을 넘어 보내지 않음
STALE_PENDING_MINUTES = 10        # 보내는 중에 서버가 꺼진 것으로 볼 시간(분)
REPORT_SAMPLE_LIMIT = 20          # N2SF 리포트에 실을 위반 파일 수

_alert_lock = threading.Lock()   # 동시에 저장된 결과 둘이 분당 상한을 함께 넘지 않게


#######################################################################################################
# 규칙
#######################################################################################################

#------------------------------------------------------------------
# settings.yaml ZONE_CHECK 와 기본값을 합친다.
# -in : settings:dict = settings.yaml 전체
# -out: zone_settings:dict
#------------------------------------------------------------------
def merge_zone_settings(settings:dict) -> dict:
    merged = dict(DEFAULT_ZONE_SETTINGS)
    for key, value in (settings.get("ZONE_CHECK") or {}).items():
        if value is not None:
            merged[key] = value
    return merged


#------------------------------------------------------------------
# 허용 등급 규칙을 만든다. (LIMITS + REPO_SCAN.ROOTS 의 max_grade)
# -in : settings:dict = settings.yaml 전체
# -out: rules:dict = {('HR-01','nas1'): {'max_grade': 'S', 'rule': 'HR-01/nas1'}, ('HR-01', None): {…}}
#       => 틀린 항목이면 ValueError (조용히 무시하면 점검되는 줄 알게 되므로)
#------------------------------------------------------------------
def build_zone_rules(settings:dict) -> dict:
    # 1) 두 곳에 적힌 항목 모으기
    entries:list = []
    limits = merge_zone_settings(settings)["LIMITS"]
    if not isinstance(limits, list):
        raise ValueError("ZONE_CHECK.LIMITS 는 목록이어야 합니다.")
    for limit in limits:
        entries.append(("ZONE_CHECK.LIMITS", limit))
    for root in (settings.get("REPO_SCAN") or {}).get("ROOTS") or []:
        if isinstance(root, dict) and "max_grade" in root:
            entries.append(("REPO_SCAN.ROOTS", root))

    # 2) 항목마다 검사하고 규칙으로
    rules:dict = {}
    for place, entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"{place} 항목은 {{system_id, max_grade}} 모양이어야 합니다: {entry}")
        system_id = str(entry.get("system_id") or "").strip()
        repository = str(entry.get("repository") or "").strip() or None
        max_grade = str(entry.get("max_grade") or "").strip().upper()
        if not system_id:
            raise ValueError(f"{place} 에 max_grade 를 적으려면 system_id 도 있어야 합니다: {entry.get('name') or entry}")
        if max_grade not in GRADE_RANK:
            raise ValueError(f"{place} 의 max_grade 는 C · S · O 중 하나여야 합니다: {system_id}={entry.get('max_grade')}")
        rule_name = system_id if repository is None else f"{system_id}/{repository}"
        previous = rules.get((system_id, repository))
        if previous is not None and previous["max_grade"] != max_grade:
            raise ValueError(f"같은 저장소에 허용 등급이 두 가지입니다: {rule_name} = {previous['max_grade']} · {max_grade}")
        rules[(system_id, repository)] = {"max_grade": max_grade, "rule": rule_name}
    return rules


#------------------------------------------------------------------
# 이 태그에 맞는 규칙 : 저장소까지 적은 규칙이 먼저, 없으면 시스템 규칙
# -out: rule:dict|None = {'max_grade': 'S', 'rule': 'HR-01/nas1'}
#------------------------------------------------------------------
def find_limit(rules:dict, system_id:Optional[str], repository:Optional[str]) -> Optional[dict]:
    if not system_id:
        return None
    if repository and (system_id, repository) in rules:
        return rules[(system_id, repository)]
    return rules.get((system_id, None))


#------------------------------------------------------------------
# 결과 하나를 점검한다.
# -in : row:dict = {'code','final_grade','provisional_grade','review_status'}
# -out: zone:dict|None = {'max_grade': 'O', 'grade': 'C', 'violated': True, 'rule': 'PR-01'} (규칙이 없으면 None)
#------------------------------------------------------------------
def check_row(row:dict, system_id:Optional[str], repository:Optional[str], rules:dict) -> Optional[dict]:
    limit = find_limit(rules=rules, system_id=system_id, repository=repository)
    grade = effective_grade(row)
    if limit is None or grade is None:
        return None
    is_violated = GRADE_RANK[grade] > GRADE_RANK[limit["max_grade"]]
    return {"max_grade": limit["max_grade"], "grade": grade, "violated": is_violated, "rule": limit["rule"]}


# 경로를 그대로 줄지, 파일 이름만 줄지 ('/nas/홍보팀/계약.hwp' → '계약.hwp')
def shown_path(path:Optional[str], mask_path:bool) -> Optional[str]:
    if not path or not mask_path:
        return path
    return re.split(r"[/\\]", path.rstrip("/\\"))[-1]


# 경로가 없으면 doc_id 가 'scan:/nas/…' 처럼 경로를 담을 수 있으므로 가릴 때는 함께 가린다
def shown_doc_id(doc_id:Optional[str], mask_path:bool) -> Optional[str]:
    if not doc_id or not mask_path or not re.search(r"[/\\]", doc_id):
        return doc_id
    return shown_path(doc_id, True)


#######################################################################################################
# 위반 목록 (저장된 최신 결과 + 지금 설정)
#######################################################################################################

#------------------------------------------------------------------
# 저장된 결과에서 위반을 모은다.
# -in : store = ResultStore, settings:dict
# -option : system_id · repository:str = 이것만, scope:dict = get_zone_candidates 에 더 줄 범위(since · until …)
# -out: systems:list = [{'system_id','repository','max_grade','count','by_grade','failed_unchecked'}] (점검한 저장소 전부)
# -out: files:list = [{'request_id','doc_id','path','system_id','repository','max_grade','grade','review_status','judged_at','checked_by'}]
#       => 등급 높은 순, 같으면 최근 순
#------------------------------------------------------------------
def collect_violations(store, settings:dict, system_id:Optional[str] = None, repository:Optional[str] = None,
                       scope:Optional[dict] = None):
    rules = build_zone_rules(settings)
    mask_path = bool(merge_zone_settings(settings)["MASK_PATH"])
    systems:dict = {}
    files:list = []

    for row in store.get_zone_candidates(system_id=system_id, repository=repository, **(scope or {})):
        limit = find_limit(rules=rules, system_id=row["system_id"], repository=row["repository"])
        if limit is None:
            continue
        # 1) 저장소별 칸
        group = systems.setdefault((row["system_id"], row["repository"]), {
            "system_id": row["system_id"], "repository": row["repository"], "max_grade": limit["max_grade"],
            "count": 0, "by_grade": {}, "failed_unchecked": 0})
        # 2) 판정 실패는 점검하지 못한 것으로 따로 셈
        if row["status"] != "success":
            group["failed_unchecked"] += 1
            continue
        zone = check_row(row=row, system_id=row["system_id"], repository=row["repository"], rules=rules)
        if zone is None or not zone["violated"]:
            continue
        group["count"] += 1
        group["by_grade"][zone["grade"]] = group["by_grade"].get(zone["grade"], 0) + 1
        # 저장할 때 이미 같은 허용 등급으로 위반이라 했으면 save, 나중에 설정 · 태그가 바뀌어 알게 됐으면 report
        was_checked = row["zone_violated"] == 1 and row["zone_max_grade"] == zone["max_grade"]
        files.append({"request_id": row["request_id"], "doc_id": shown_doc_id(row["doc_id"], mask_path),
                      "path": shown_path(row["input_path"], mask_path),
                      "system_id": row["system_id"], "repository": row["repository"], "max_grade": zone["max_grade"],
                      "grade": zone["grade"], "review_status": row["review_status"], "judged_at": row["created_at"],
                      "checked_by": "save" if was_checked else "report"})

    files.sort(key=lambda file: (GRADE_RANK[file["grade"]], file["judged_at"] or ""), reverse=True)
    ordered = sorted(systems.values(), key=lambda group: (-group["count"], group["system_id"], group["repository"] or ""))
    return ordered, files


#------------------------------------------------------------------
# N2SF 리포트에 넣을 위반 절 (꺼져 있거나 이 시스템에 허용 등급이 없으면 None → 리포트가 예전과 같음)
# -out: section:dict|None = {'count': 3, 'by_grade': {'C': 3}, 'systems': […], 'files': […최대 20건]}
#------------------------------------------------------------------
def build_report_section(store, settings:dict, scope:dict, mask_c:bool) -> Optional[dict]:
    if not merge_zone_settings(settings)["ENABLED"] or not scope.get("system_id"):
        return None
    range_scope = {key: scope[key] for key in ("since", "until", "exclude_source_types") if key in scope}
    systems, files = collect_violations(store=store, settings=settings, system_id=scope["system_id"],
                                        repository=scope.get("repository"), scope=range_scope)
    if not systems:
        return None
    by_grade:dict = {}
    for file in files:
        by_grade[file["grade"]] = by_grade.get(file["grade"], 0) + 1
    samples:list = []
    for file in files[:REPORT_SAMPLE_LIMIT]:
        is_masked = mask_c and file["grade"] == "C"
        samples.append({**file, "masked": is_masked, **({"path": "(가림)", "doc_id": "(가림)"} if is_masked else {})})
    return {"count": len(files), "by_grade": by_grade, "systems": systems, "files": samples}


#######################################################################################################
# 경보
#######################################################################################################

def _now() -> datetime:
    return datetime.now(timezone.utc)


# 같은 위반인지 견주는 열쇠 (문서 · 본문 · 저장소 · 허용 등급 · 점검 등급)
def alert_key_of(doc_key:str, content_sha256:Optional[str], system_id:str, repository:Optional[str], zone:dict) -> str:
    parts = [doc_key, content_sha256 or "", system_id, repository or "", zone["max_grade"], zone["grade"]]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


#------------------------------------------------------------------
# 경보 본문. 문서 글 · 근거 · 키워드는 넣지 않는다. (FR-008)
#------------------------------------------------------------------
def build_alert_payload(request_id:str, doc_id:Optional[str], path:Optional[str], system_id:str, repository:Optional[str],
                        zone:dict, review_status:Optional[str], policy_version:Optional[str], mask_path:bool) -> dict:
    return {"type": "zone_violation", "system_id": system_id, "repository": repository, "max_grade": zone["max_grade"],
            "grade": zone["grade"], "doc_id": shown_doc_id(doc_id, mask_path), "path": shown_path(path, mask_path),
            "request_id": request_id, "policy_version": policy_version, "review_status": review_status,
            "sent_at": _now().isoformat()}


#------------------------------------------------------------------
# 이 경보를 보낼 차례인지 정하고 기록한다. (한 번에 하나씩 — 상한 · 중복을 정확히 지키려고)
# -out: status:str|None = 'pending'(보내야 함) | 'suppressed'(상한 넘음) | None(이미 보냄)
#------------------------------------------------------------------
def reserve_alert(db_path:str, alert_key:str, payload:dict, max_per_min:int) -> Optional[str]:
    now = _now()
    with _alert_lock:
        conn = sqlite3.connect(db_path, timeout=30)
        try:
            # 1) 같은 위반을 이미 다뤘는지 (실패했거나 보내다 꺼진 것만 다시 시도)
            previous = conn.execute("SELECT status, created_at FROM zone_alerts WHERE alert_key = ?", (alert_key,)).fetchone()
            if previous is not None:
                stale_before = (now - timedelta(minutes=STALE_PENDING_MINUTES)).isoformat()
                is_retry = previous[0] == ALERT_FAILED or (previous[0] == ALERT_PENDING and previous[1] < stale_before)
                if not is_retry:
                    return None

            # 2) 지난 1분 동안 보낸 수
            minute_ago = (now - timedelta(seconds=60)).isoformat()
            recent_count = conn.execute("SELECT COUNT(*) FROM zone_alerts WHERE created_at >= ? AND status <> ?",
                                        (minute_ago, ALERT_SUPPRESSED)).fetchone()[0]
            status = ALERT_PENDING if recent_count < max_per_min else ALERT_SUPPRESSED

            # 3) 기록
            conn.execute("INSERT INTO zone_alerts (alert_key, request_id, doc_id, system_id, repository, max_grade, grade, status, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(alert_key) DO UPDATE SET "
                         "request_id = excluded.request_id, status = excluded.status, created_at = excluded.created_at, error = NULL",
                         (alert_key, payload["request_id"], payload["doc_id"], payload["system_id"], payload["repository"],
                          payload["max_grade"], payload["grade"], status, now.isoformat()))
            conn.commit()
            return status
        finally:
            conn.close()


#------------------------------------------------------------------
# 경보 하나를 보내고 결과를 기록한다. (스레드에서 돎, 실패해도 분류 · 저장에는 영향 없음)
#------------------------------------------------------------------
def _send_and_record(db_path:str, alert_key:str, payload:dict, url:str, async_settings:dict, sleep_func:Callable):
    try:
        # 콜백 함수는 X-Moai-Job-Id 머리에 payload['job_id'] 를 넣으므로 요청 번호를 함께 준다
        is_ok, tries, error = send_callback(
            callback_url=url, payload={**payload, "job_id": payload["request_id"]}, secret=str(async_settings["CALLBACK_SECRET"]),
            max_tries=max(1, int(async_settings.get("CALLBACK_RETRIES", 3))),
            backoff_sec=float(async_settings.get("CALLBACK_BACKOFF_SEC", 2)),
            timeout_sec=float(async_settings.get("CALLBACK_TIMEOUT_SEC", 10)), sleep_func=sleep_func)
        conn = sqlite3.connect(db_path, timeout=30)
        try:
            conn.execute("UPDATE zone_alerts SET status = ?, attempts = attempts + ?, error = ?, sent_at = ? WHERE alert_key = ?",
                         (ALERT_SENT if is_ok else ALERT_FAILED, tries, error[:300] or None,
                          _now().isoformat() if is_ok else None, alert_key))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        print(f"[error]zone_check._send_and_record=>{type(e).__name__}: {e}")


#------------------------------------------------------------------
# 위반 경보를 보낸다. (저장이 끝난 뒤 부름)
# -in : store = ResultStore, settings:dict, payload:dict = build_alert_payload 결과, alert_key:str
# -option : sleep_func = 재시도 대기 함수 (시험용)
# -out: thread:Thread|None = 보내는 중인 스레드 (보내지 않으면 None)
#------------------------------------------------------------------
def dispatch_alert(store, settings:dict, payload:dict, alert_key:str, sleep_func:Callable = time.sleep) -> Optional[threading.Thread]:
    from src.server.security import check_zone_alert_target   # security 가 이 파일을 부르므로 여기서 가져옴 (서로 부르기 방지)

    zone_settings = merge_zone_settings(settings)
    is_ok, _message = check_zone_alert_target(settings)
    if not zone_settings["ALERT_URL"] or not is_ok:
        return None
    status = reserve_alert(db_path=store.db_path, alert_key=alert_key, payload=payload,
                           max_per_min=int(zone_settings["ALERT_MAX_PER_MIN"]))
    if status != ALERT_PENDING:
        return None
    thread = threading.Thread(target=_send_and_record, daemon=True, name="zone-alert", kwargs={
        "db_path": store.db_path, "alert_key": alert_key, "payload": payload, "url": zone_settings["ALERT_URL"],
        "async_settings": settings.get("ASYNC") or {}, "sleep_func": sleep_func})
    thread.start()
    return thread
