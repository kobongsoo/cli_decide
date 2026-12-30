#----------------------------------------------------------------------
# 정책 · 모델 변경 영향 시뮬레이션의 계산 부분 (MD-045) — 후보 읽기 · 층화 표본 · 재판정 불가 가리기 · 리포트
# - 설치 : 없음 (표준 라이브러리 + 같은 저장소의 policy_loader · policy_version)
# - 실행 : from src.server.reclassify_simulate import draw_stratified_sample, build_report
# - 설정 : config/settings.yaml 의 RECLASSIFY_SIMULATE
# - DB · FastAPI 를 모른다. 저장은 simulate_store.py, API 와 작업 실행은 simulate_api.py
# - 리포트에는 문서 글 · 키워드 · 발췌를 넣지 않는다 (근거는 EVIDENCE_FIELDS 네 칸만)
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시
# policy, sha256, message = load_candidate_policy("cso_policy_2027.yaml", "config/candidates", profile="")
# sample, strata = draw_stratified_sample(rows=rows, size=300, min_per_stratum=3, seed=1)
# report = build_report(simulation=simulation, items=items, list_limit=200)
# print(report_markdown(report))
#--------------------------------------------------------------------------------

import ipaddress
import os
import random
import re
import socket
import urllib.parse
from typing import Callable, Optional, Tuple

from src.policy.policy_loader import load_policy
from src.policy.policy_version import bundle_version, files_sha256
from src.server.reclassify import source_exists
from src.server.security import is_path_inside_dir

# 전역 변수들 선언
#----------------------------------------------------------------------
GRADES:tuple = ("C", "S", "O")                 # 높은 등급부터
GRADE_RANK:dict = {"C": 3, "S": 2, "O": 1}
NO_VALUE:str = "(없음)"
EVIDENCE_FIELDS:tuple = ("policy_item", "criteria_id", "grade_source", "review_reason")   # 정책 항목 값이라 문서 글이 아님
MANUAL_SKIP_FIELDS:tuple = ("grade_source", "review_reason")   # 사람 확정을 이어받으면 늘 바뀌는 칸이라 견주지 않음

STATUS_PENDING:str = "pending"
STATUS_JUDGED:str = "judged"
STATUS_UNJUDGEABLE:str = "unjudgeable"

REASON_MISSING:str = "missing_source"                   # 원본이 없거나 못 읽음
REASON_CHANGED:str = "content_changed"                  # 판정한 뒤 파일이 바뀜 (정책 탓인지 내용 탓인지 섞임)
REASON_ERROR:str = "error"                              # 판정 실패
REASON_UNSUPPORTED_SOURCE:str = "unsupported_source"    # 원문이 없는 짧은 글 · 주소(URL)
REASON_UNSUPPORTED_TYPE:str = "unsupported_type"        # 문서가 아닌 유형 (1단계 밖)

SAMPLE_WARNING:str = "표본에서 내려간 문서가 0건이어도 전체에 없다는 뜻은 아닙니다."
DEFAULT_SETTINGS:dict = {
    "ENABLED": False, "CANDIDATE_DIR": "config/candidates", "SAMPLE_SIZE": 300, "MAX_SAMPLE": 500, "MIN_PER_STRATUM": 3,
    "PRIORITY": 0, "DB_PATH": "data/simulations.db", "KEEP_DAYS": 30, "LIST_LIMIT": 200, "CANDIDATE_MODELS": {},
    "REQUIRE_FOR_RECLASSIFY": False, "APPROVAL_TTL_HOURS": 72,
}


#------------------------------------------------------------------
# 설정 합치기 (없는 키는 기본값)
#------------------------------------------------------------------
def merge_simulate_settings(settings:Optional[dict]) -> dict:
    merged = dict(DEFAULT_SETTINGS)
    merged.update((settings or {}).get("RECLASSIFY_SIMULATE") or {})
    merged["CANDIDATE_MODELS"] = merged["CANDIDATE_MODELS"] or {}
    return merged


#------------------------------------------------------------------
# 주소가 이 컴퓨터 · 사설망인지. (security.is_private_host 는 '하나라도 내부면 막음' 용도라, 여기서는 '모두 내부' 여야 통과)
# -in : url:str = 'http://127.0.0.1:8083'
# -out: bool = 이름을 못 풀거나 공인 주소가 하나라도 섞이면 False
#------------------------------------------------------------------
def is_inside_url(url:str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        addresses = socket.getaddrinfo(parts.hostname, None)
        for address in addresses:
            ip = ipaddress.ip_address(address[4][0].split("%")[0])
            if ip.is_unspecified or not (ip.is_private or ip.is_loopback):
                return False
        return len(addresses) > 0
    except (OSError, ValueError):
        return False


#------------------------------------------------------------------
# 시작 때 설정 검사
# -out: message:str = '' 이면 정상, 아니면 까닭 (기능만 끔)
#------------------------------------------------------------------
def check_simulate_settings(simulate_settings:dict) -> str:
    for name in ("SAMPLE_SIZE", "MAX_SAMPLE", "MIN_PER_STRATUM", "LIST_LIMIT"):
        value = simulate_settings[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            return f"{name} 은 1 이상의 정수여야 합니다: {value}"
    if simulate_settings["SAMPLE_SIZE"] > simulate_settings["MAX_SAMPLE"]:
        return "SAMPLE_SIZE 가 MAX_SAMPLE 보다 큽니다."
    for name, entry in simulate_settings["CANDIDATE_MODELS"].items():
        url = str((entry or {}).get("LLM_BASE_URL") or "")
        if not is_inside_url(url):
            return f"CANDIDATE_MODELS.{name} 의 LLM_BASE_URL 은 이 컴퓨터나 사설망 주소여야 합니다."
    return ""


#------------------------------------------------------------------
# 후보 정책 파일 읽기
# -in : file_name:str = 'cso_policy_2027.yaml' (폴더 이름은 받지 않음)
# -in : candidate_dir:str = '/…/config/candidates', profile:str = '' (POLICY.PROFILE)
# -out: (policy, sha256:str, message:str) = message 가 '' 이면 성공
#------------------------------------------------------------------
def load_candidate_policy(file_name:str, candidate_dir:str, profile:str) -> Tuple[object, str, str]:
    is_plain_name = os.path.basename(file_name) == file_name and "\\" not in file_name and "\0" not in file_name
    is_yaml = file_name.lower().endswith((".yaml", ".yml"))
    if not is_plain_name or file_name.startswith(".") or not is_yaml:
        return None, "", "candidate_policy 는 후보 폴더 안의 yaml 파일 이름이어야 합니다."
    path = os.path.join(candidate_dir, file_name)
    if not os.path.isfile(path):
        return None, "", f"후보 폴더에 '{file_name}' 파일이 없습니다."
    if not is_path_inside_dir(path=path, base_dir=candidate_dir):   # 폴더 밖을 가리키는 링크
        return None, "", "후보 폴더 밖의 파일은 쓸 수 없습니다."

    # 읽는 사이에 파일이 바뀌면 지문과 내용이 어긋나므로 앞뒤 지문이 같은지 봄
    sha256 = files_sha256([path])
    try:
        policy, error = load_policy(path)
    except Exception as e:
        print(f"[error]load_candidate_policy=>{type(e).__name__}")
        policy, error = None, 4003
    if error != 0:
        return None, "", f"후보 정책 파일을 읽지 못했습니다 (code={error}). 필수 칸과 YAML 형식을 확인하세요."
    if files_sha256([path]) != sha256:
        return None, "", "후보 정책 파일이 읽는 중에 바뀌었습니다. 다시 시도하세요."
    if (policy.profile or "") != (profile or ""):
        return None, "", f"후보 정책의 PROFILE('{policy.profile or ''}') 이 지금 서버('{profile or ''}') 와 다릅니다."
    return policy, sha256, ""


#------------------------------------------------------------------
# 후보를 반영했을 때의 정책 묶음 지문 (지금 지문에서 cso_policy 만 바꿈)
#------------------------------------------------------------------
def candidate_bundle_version(current_fingerprints:dict, policy_sha256:str) -> str:
    components = dict(current_fingerprints)
    if policy_sha256:
        components["cso_policy"] = policy_sha256
    return bundle_version(components)


#------------------------------------------------------------------
# 층 = (지금 등급, 업무 코드, 확장자)
#------------------------------------------------------------------
def stratum_of(row:dict) -> tuple:
    business_code = str((row.get("options") or {}).get("business_code") or "") or NO_VALUE
    extension = os.path.splitext(row.get("input_path") or "")[1].lower().lstrip(".") or NO_VALUE
    return row.get("grade") or NO_VALUE, business_code, extension


#------------------------------------------------------------------
# 층마다 몇 건 뽑을지 : 최소 건수를 먼저 주고 나머지를 모집단 비율에 가깝게 나눔
# -in : populations:dict = {층: 모집단 수}, size:int = 300, min_per_stratum:int = 3
# -out: counts:dict = {층: 표본 수}, 합 = min(size, 모집단)
#------------------------------------------------------------------
def allocate_sample(populations:dict, size:int, min_per_stratum:int) -> dict:
    total = sum(populations.values())
    if total <= size:
        return dict(populations)
    keys = sorted(populations)
    counts = {key: min(populations[key], min_per_stratum) for key in keys}

    # 1) 층이 너무 많아 최소 건수만으로 넘치면 하나씩 줄임 (많이 받은 층부터, 같으면 낮은 등급 · 작은 층부터)
    while sum(counts.values()) > size:
        target = max(keys, key=lambda key: (counts[key], -GRADE_RANK.get(key[0], 0), -populations[key], key))
        counts[target] -= 1

    # 2) 남은 자리는 비율보다 가장 모자란 층에 하나씩
    while sum(counts.values()) < size:
        open_keys = [key for key in keys if counts[key] < populations[key]]   # 아직 뽑을 문서가 남은 층
        target = max(open_keys, key=lambda key: (size * populations[key] / total - counts[key], key))
        counts[target] += 1
    return counts


#------------------------------------------------------------------
# 층화 표본 뽑기 (같은 rows · seed 면 같은 표본)
# -in : rows:list = ResultStore.list_latest_results() 의 행들
# -out: sample:list = 뽑은 행 (row 에 'stratum' 이름을 붙인 사본)
# -out: strata:list = [{name, grade, business_code, ext, population, sample}]
#------------------------------------------------------------------
def draw_stratified_sample(rows:list, size:int, min_per_stratum:int, seed:int) -> Tuple[list, list]:
    groups:dict = {}
    for row in sorted(rows, key=lambda item: item["request_id"]):   # DB 가 돌려준 순서와 상관없이 같게
        groups.setdefault(stratum_of(row), []).append(row)
    populations = {key: len(group) for key, group in groups.items()}
    counts = allocate_sample(populations=populations, size=size, min_per_stratum=min_per_stratum)

    generator = random.Random(seed)
    sample:list = []
    strata:list = []
    for key in sorted(groups):
        name = " · ".join(key)
        for row in generator.sample(groups[key], counts[key]):
            sample.append({**row, "stratum": name})
        strata.append({"name": name, "grade": key[0], "business_code": key[1], "ext": key[2],
                       "population": populations[key], "sample": counts[key]})
    return sample, strata


#------------------------------------------------------------------
# 1단계에서 다시 판정할 수 없는 종류인지 (표본을 뽑기 전에 모집단에서 뺌)
# -out: reason:str = '' 이면 판정 가능
#------------------------------------------------------------------
def unsupported_reason(row:dict) -> str:
    path = str(row.get("input_path") or "")
    is_url = path.lower().startswith(("http://", "https://"))
    if row.get("source_type") == "text" or is_url:
        return REASON_UNSUPPORTED_SOURCE
    if row.get("source_type") != "document":
        return REASON_UNSUPPORTED_TYPE
    return ""


#------------------------------------------------------------------
# 판정하기 전에 원본을 확인
# -in : hash_func:Callable = compute_source_hash (path → ('sha256:…', message))
# -out: (reason:str, file_hash:str) = reason 이 '' 이면 판정 가능
#------------------------------------------------------------------
def precheck_item(row:dict, hash_func:Callable) -> Tuple[str, str]:
    path = row.get("input_path") or ""
    if not source_exists(path):
        return REASON_MISSING, ""
    file_hash, _message = hash_func(path)
    if not file_hash:
        return REASON_MISSING, ""
    saved_hash = row.get("content_sha256")   # 옛 결과는 없을 수 있음 → 바뀌었는지 알 수 없어 그대로 판정하고 안내에 적음
    if saved_hash and file_hash != f"sha256:{saved_hash}":
        return REASON_CHANGED, file_hash
    return "", file_hash


#------------------------------------------------------------------
# 결과 dict 에서 근거 네 칸만 (DB 행과 응답의 result 모두 같은 이름)
#------------------------------------------------------------------
def evidence_of(result:Optional[dict]) -> dict:
    result = result or {}
    rationale = result.get("rationale") or {}
    return {"policy_item": rationale.get("policy_item") or None, "criteria_id": rationale.get("criteria_id") or None,
            "grade_source": result.get("grade_source") or None, "review_reason": result.get("review_reason") or None}


#------------------------------------------------------------------
# 최종 등급 (사람 확정 · 상향 반영, 없으면 내용 판정)
#------------------------------------------------------------------
def final_grade_of(result:dict) -> str:
    return result.get("final_grade") or result.get("code")


# 등급이 같은 문서에서 근거 네 칸 중 바뀐 칸 이름
def changed_evidence(item:dict) -> list:
    before = item.get("from_evidence") or {}
    after = item.get("to_evidence") or {}
    names:list = []
    for name in EVIDENCE_FIELDS:
        if item.get("manual_kept") and name in MANUAL_SKIP_FIELDS:
            continue
        if before.get(name) != after.get(name):
            names.append(name)
    return names


def _empty_matrix() -> dict:
    return {before: {after: 0 for after in GRADES} for before in GRADES}


#------------------------------------------------------------------
# 층 가중 추정 : 층마다 (모집단 ÷ 판정한 수) 를 곱해 더함
# -out: (matrix:dict, unestimated:int) = 판정한 문서가 하나도 없는 층은 어림할 수 없어 모집단 수만 셈
#------------------------------------------------------------------
def _estimate_matrix(strata:list, judged:list) -> Tuple[dict, int]:
    by_stratum:dict = {}
    for item in judged:
        by_stratum.setdefault(item["stratum"], []).append(item)
    sums = _empty_matrix()
    unestimated:int = 0
    for stratum in strata:
        members = by_stratum.get(stratum["name"], [])
        if not members:
            unestimated += stratum["population"]
            continue
        weight = stratum["population"] / len(members)
        for item in members:
            sums[item["from_grade"]][item["to_grade"]] += weight
    rounded = {before: {after: round(value) for after, value in row.items()} for before, row in sums.items()}
    return rounded, unestimated


# 하향 목록 한 줄 (글 없음)
def _lowered_row(item:dict) -> dict:
    return {"doc_key": item["doc_key"], "key_weak": item["key_weak"], "source_request_id": item["source_request_id"],
            "from_grade": item["from_grade"], "to_grade": item["to_grade"], "from_probs": item["from_probs"],
            "to_probs": item["to_probs"], "review_reason": (item.get("to_evidence") or {}).get("review_reason")}


def _evidence_row(item:dict, names:list) -> dict:
    before = item.get("from_evidence") or {}
    after = item.get("to_evidence") or {}
    return {"doc_key": item["doc_key"], "key_weak": item["key_weak"], "source_request_id": item["source_request_id"],
            "grade": item["to_grade"], "changed": names, "from": {name: before.get(name) for name in names},
            "to": {name: after.get(name) for name in names}}


#------------------------------------------------------------------
# 리포트 만들기 (저장하지 않고 항목에서 그때그때 계산)
# -in : simulation:dict = SimulationStore.get() , items:list = SimulationStore.list_items()
# -in : list_limit:int = 하향 · 근거 목록 최대 줄 수 (건수는 모두 셈)
# -out: report:dict = {matrix, matrix_estimated, raised, lowered, lowered_items, unjudgeable, …}
#------------------------------------------------------------------
def build_report(simulation:dict, items:list, list_limit:int) -> dict:
    judged = [item for item in items if item["status"] == STATUS_JUDGED]
    matrix = _empty_matrix()
    unjudgeable:dict = {REASON_MISSING: 0, REASON_CHANGED: 0, REASON_ERROR: 0}
    lowered_items:list = []
    evidence_items:list = []
    raised:int = 0; unchanged:int = 0; manual_kept:int = 0

    # 1) 재판정 불가 · 진행
    pending:int = 0
    for item in items:
        if item["status"] == STATUS_UNJUDGEABLE:
            unjudgeable[item["unjudgeable_reason"]] += 1
        elif item["status"] == STATUS_PENDING:
            pending += 1

    # 2) 판정한 문서 : 등급 이동 · 근거 차이
    for item in judged:
        before, after = item["from_grade"], item["to_grade"]
        matrix[before][after] += 1
        if item["manual_kept"] and item["from_code"] != item["to_code"]:
            manual_kept += 1                         # 사람 등급이라 그대로지만 내용 판정은 달라진 문서
        if GRADE_RANK[after] > GRADE_RANK[before]:
            raised += 1
            continue
        if GRADE_RANK[after] < GRADE_RANK[before]:
            lowered_items.append(_lowered_row(item))
            continue
        unchanged += 1
        changed_names = changed_evidence(item)
        if changed_names:
            evidence_items.append(_evidence_row(item, changed_names))

    # 3) 하향은 많이 내려간 것부터 (C→O 먼저)
    lowered_items.sort(key=lambda row: (GRADE_RANK[row["to_grade"]] - GRADE_RANK[row["from_grade"]], -GRADE_RANK[row["from_grade"]], row["doc_key"]))
    estimated, unestimated = _estimate_matrix(strata=simulation["strata"], judged=judged)

    # 4) 안내
    notes = list(simulation["notes"])
    if simulation["sample"] < simulation["population"]:
        notes.append(SAMPLE_WARNING)
    if unestimated and pending == 0:        # 도는 중에는 아직 판정 전인 층이 있는 것이 당연함
        notes.append(f"판정한 문서가 없는 층의 {unestimated}건은 전체 추정에 넣지 못했습니다.")
    if len(lowered_items) > list_limit or len(evidence_items) > list_limit:
        notes.append(f"목록은 앞 {list_limit}건까지만 보입니다. 건수는 모두 셌습니다.")

    return {
        "simulation_id": simulation["simulation_id"], "status": simulation["status"], "dry_run": True,
        "baseline": simulation["baseline"], "candidate": simulation["candidate"],
        "current_policy_version": simulation["current_policy_version"], "criteria": simulation["criteria"], "seed": simulation["seed"],
        "created_by": simulation["created_by"], "created_at": simulation["created_at"], "finished_at": simulation["finished_at"],
        "population": simulation["population"], "sample": simulation["sample"], "strata": simulation["strata"],
        "progress": {"total": len(items), "judged": len(judged), "pending": pending, "unjudgeable": sum(unjudgeable.values())},
        "matrix": matrix, "matrix_estimated": estimated, "raised": raised, "lowered": len(lowered_items), "unchanged": unchanged,
        "manual_kept": manual_kept, "evidence_changed": len(evidence_items), "stored_version_differs": simulation["stored_version_differs"],
        "lowered_items": lowered_items[:list_limit], "evidence_changed_items": evidence_items[:list_limit],
        "unjudgeable": unjudgeable, "excluded": simulation["excluded"], "notes": notes,
    }


# md 표 칸에 넣을 글 (줄바꿈 · 세로줄이 표를 깨지 않게, 링크 · 태그로 읽히지 않게)
def _cell(value) -> str:
    text = re.sub(r"\s+", " ", str(value if value not in (None, "") else "-"))
    return re.sub(r"([\\|<>\[\]`*])", r"\\\1", text)


def _matrix_lines(matrix:dict) -> list:
    lines = ["| 지금 \\ 새 기준 | C | S | O |", "|---|---:|---:|---:|"]
    for before in GRADES:
        lines.append(f"| {before} | {matrix[before]['C']} | {matrix[before]['S']} | {matrix[before]['O']} |")
    return lines


#------------------------------------------------------------------
# 결재 문서에 붙일 md 리포트 (build_report 결과만 씀 → JSON 과 숫자가 같음)
#------------------------------------------------------------------
def report_markdown(report:dict) -> str:
    candidate = report["candidate"]
    progress = report["progress"]
    unjudgeable = report["unjudgeable"]
    baseline_text = {"stored": "저장된 판정", "rerun": "지금 기준으로 다시 판정한 결과"}[report["baseline"]]
    lines:list = [
        "# 정책 · 모델 변경 영향 시뮬레이션", "",
        f"**내려가는 문서 {report['lowered']}건 · 올라가는 문서 {report['raised']}건 · 그대로 {report['unchanged']}건** (판정한 표본 {progress['judged']}건)", "",
        "실제 등급은 바뀌지 않았습니다. 미리보기입니다.", "",
        "| 항목 | 값 |", "|---|---|",
        f"| 시뮬레이션 | {report['simulation_id']} ({report['status']}) |",
        f"| 후보 정책 | {_cell(candidate.get('policy_file'))} |",
        f"| 후보 모델 | {_cell(candidate.get('model'))} |",
        f"| 견준 대상 | {baseline_text} |",
        f"| 전체 문서 · 표본 | {report['population']}건 · {report['sample']}건 (seed {report['seed']}) |",
        f"| 다시 판정 못 함 | 원본 없음 {unjudgeable[REASON_MISSING]} · 내용 바뀜 {unjudgeable[REASON_CHANGED]} · 판정 실패 {unjudgeable[REASON_ERROR]} |",
        f"| 대상에서 뺌 | 짧은 글 · 주소 {report['excluded'].get(REASON_UNSUPPORTED_SOURCE, 0)} · 문서 외 유형 {report['excluded'].get(REASON_UNSUPPORTED_TYPE, 0)} |",
        f"| 사람 확정 등급 유지 (내용 판정은 달라짐) | {report['manual_kept']}건 |",
        f"| 만든 사람 · 때 | {_cell(report['created_by'])} · {report['created_at']} |", "",
        "## 표본의 등급 이동", "", *_matrix_lines(report["matrix"]), "",
        "## 전체로 치면 (층별 비율로 어림한 수)", "", *_matrix_lines(report["matrix_estimated"]), "",
        f"## 내려가는 문서 ({report['lowered']}건)", ""]
    if report["lowered_items"]:
        lines += ["| 문서 | 지금 | 새 기준 | 새 확률 (C · S · O) | 검토 사유 |", "|---|---|---|---|---|"]
        for row in report["lowered_items"]:
            probs = row["to_probs"] or {}
            probs_text = " · ".join(f"{float(probs.get(name) or 0):.2f}" for name in ("critical", "secure", "open"))
            lines.append(f"| {_cell(row['doc_key'])} | {row['from_grade']} | {row['to_grade']} | {probs_text} | {_cell(row['review_reason'])} |")
    else:
        lines.append("없음")
    lines += ["", f"## 등급은 같고 근거가 바뀐 문서 ({report['evidence_changed']}건)", ""]
    if report["evidence_changed_items"]:
        lines += ["| 문서 | 등급 | 바뀐 칸 | 지금 | 새 기준 |", "|---|---|---|---|---|"]
        for row in report["evidence_changed_items"]:
            for name in row["changed"]:
                lines.append(f"| {_cell(row['doc_key'])} | {row['grade']} | {name} | {_cell(row['from'][name])} | {_cell(row['to'][name])} |")
    else:
        lines.append("없음")
    if report["notes"]:
        lines += ["", "## 안내", ""] + [f"- {note}" for note in report["notes"]]
    return "\n".join(lines) + "\n"
