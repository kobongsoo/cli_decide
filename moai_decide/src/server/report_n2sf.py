#----------------------------------------------------------------------
# moai_decide 정보시스템 단위 등급 집계 (N2SF 보안성검토용, MD-015 US2)
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지)
# - 실행 : from src.server.report_n2sf import build_system_summary, build_system_report
# - 설정 : config/settings.yaml 의 REPORT_N2SF 절 (ENABLED · PENDING_POLICY · EXCLUDE_SOURCE_TYPES …)
# - 출처 : specs/MD-015-n2sf-system-report (spec.md US2 · plan.md data-model)
#          N2SF 가이드 초안 — 시스템 등급 = 그 시스템이 처리하는 정보 중 가장 높은 등급
#----------------------------------------------------------------------
# 하는 일 :
#   - 결과 저장소가 센 '칸 조합별 문서 수'(ResultStore.get_system_group_counts)를 받아
#     시스템마다 현재 등급 분포 · 시스템 등급 후보(최고 등급) · 미확정 · 실패 · 키 약함 · 검토 상태 · 정책 지문을 만든다.
#   - 현재 등급 규칙은 MD-007 등급 조회(grades.effective_grade)와 같다 → 등급 조회 API 와 리포트가 서로 다른 등급을 말하지 않음
#       final_grade(사람 확정 · 업무 상속) → 없으면 code(AI 판정)
#       검토 대기 · 승인 대기면 잠정 등급(provisional_grade)과 비교해 높은 쪽 (과소 분류 방지)
#   - 시스템 등급 후보는 '후보' — 확정은 보안 담당자가 한다 (FR-005). 응답에 안내 문구를 늘 붙인다.
#   - 1단계 범위 : JSON 집계만. 근거 표본 · 하향 이력 · HTML/CSV 는 US3 (아직 구현 안 함)
#----------------------------------------------------------------------
# 호출 예시
# from src.server.report_n2sf import merge_report_settings, build_system_summary, build_system_report
# report_settings = merge_report_settings(settings)
# summary = build_system_summary(store=get_result_store(), report_settings=report_settings)
# report = build_system_report(store=get_result_store(), report_settings=report_settings, system_id="HR-01")
#----------------------------------------------------------------------

import copy
import re
from datetime import datetime, timezone
from typing import Optional

from src.server.grades import effective_grade, PENDING_REVIEW_STATUSES, GRADE_RANK
from src.server.schemas import TAG_PATTERN, TAG_MAX_LENGTH

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
UNASSIGNED_LABEL = "(미지정)"            # 태그 없는 결과 묶음 이름 (태그 형식에 괄호가 없어 실제 태그와 겹치지 않음)
NO_POLICY_LABEL = "(없음)"               # 정책 지문 없는 옛 결과 (MD-006 get_statistics 와 같은 표기)
UNTRIAGED_LABEL = "untriaged"            # 트리아지 전 결과 (review_status NULL)
PENDING_PROVISIONAL = "provisional"      # 미확정 결과도 잠정 등급으로 분포 · 후보에 넣음 (기본, 과소 분류 방지)
PENDING_EXCLUDE = "exclude"              # 미확정 결과는 분포 · 후보에서 빼고 건수만
GRADE_ORDER = ["C", "S", "O"]            # 응답 등급 표기 순서 (높은 등급부터)
REVIEW_STATUS_KEYS = ["auto_confirmed", "needs_review", "reviewed", "pending_approval", UNTRIAGED_LABEL]
CANDIDATE_NOTE = "시스템 등급 후보입니다 — 확정은 보안 담당자가 합니다."

# 설정 기본값 (settings.yaml 에 REPORT_N2SF 절이 없거나 키가 빠져도 이 값으로 동작)
DEFAULT_REPORT_SETTINGS = {
    "ENABLED": True,
    "PENDING_POLICY": PENDING_PROVISIONAL,
    "EXCLUDE_SOURCE_TYPES": ["text"],    # MD-014 짧은 텍스트 결과는 시스템에 저장된 문서가 아니라 뺌
    "SAMPLE_PER_GRADE": 10,              # (US3)
    "MAX_HISTORY": 500,                  # (US3)
    "ORG_NAME": "",                      # (US3)
    "MASK_C_SAMPLES": False,             # (US3)
}

# 태그 형식 검사용 (조회 인자도 요청 옵션과 같은 형식만 받음)
_TAG_REGEX = re.compile(TAG_PATTERN)


#------------------------------------------------------------------
# settings.yaml 의 REPORT_N2SF 절을 기본값과 합친다.
# -in : settings:dict = 서버 전체 설정 (_load_settings() 결과)
# -out: report_settings:dict = DEFAULT_REPORT_SETTINGS 에 설정 값을 덮어쓴 사본
#------------------------------------------------------------------
def merge_report_settings(settings:dict) -> dict:
    assert settings is not None, f'settings is empty'
    report_settings = copy.deepcopy(DEFAULT_REPORT_SETTINGS)
    section = settings.get("REPORT_N2SF") or {}
    for key, value in section.items():
        report_settings[key] = value

    # 미확정 처리 방식이 두 값 밖이면 안전한 쪽(provisional)으로 — 오타로 미확정 결과가 빠지는 일을 막음
    if report_settings.get("PENDING_POLICY") not in [PENDING_PROVISIONAL, PENDING_EXCLUDE]:
        print(f"[error]merge_report_settings=>PENDING_POLICY 값이 잘못됨: {report_settings.get('PENDING_POLICY')} → provisional")
        report_settings["PENDING_POLICY"] = PENDING_PROVISIONAL
    return report_settings


#------------------------------------------------------------------
# 조회 인자의 태그가 올바른지 본다. (요청 options 와 같은 형식, '(미지정)' 은 시스템 이름으로만 허용)
# -in : value:str = 'HR-01'
# -option : allow_unassigned:bool = True 면 '(미지정)' 도 받음 (default=False)
# -out: is_valid:bool
#------------------------------------------------------------------
def is_valid_tag_query(value:str, allow_unassigned:bool = False) -> bool:
    assert value is not None, f'value is empty'
    if allow_unassigned and value == UNASSIGNED_LABEL:
        return True
    if len(value) > TAG_MAX_LENGTH:
        return False
    return _TAG_REGEX.match(value) is not None


#------------------------------------------------------------------
# 빈 등급 표 {C:0, S:0, O:0}
#------------------------------------------------------------------
def _empty_grade_counts() -> dict:
    grade_counts:dict = {}
    for grade in GRADE_ORDER:
        grade_counts[grade] = 0
    return grade_counts


#------------------------------------------------------------------
# 빈 집계 (문서 0건인 시스템도 404 가 아니라 이 모양으로 돌려줌 — spec Edge Case)
#------------------------------------------------------------------
def _empty_aggregate() -> dict:
    review_counts:dict = {}
    for review_key in REVIEW_STATUS_KEYS:
        review_counts[review_key] = 0
    return {
        "total": 0, "graded": 0, "by_grade": _empty_grade_counts(), "ratio": {}, "candidate_grade": None,
        "pending": 0, "pending_by_grade": _empty_grade_counts(), "failed": 0, "key_weak": 0,
        "by_review_status": review_counts, "repositories": {}, "policy_versions": {},
    }


#------------------------------------------------------------------
# 칸 조합 한 줄(묶음)을 집계에 더한다.
# => 실패 → failed 만, 성공 → 현재 등급 계산 → 미확정이면 pending (정책에 따라 분포에도), 아니면 분포
# -in : aggregate:dict = _empty_aggregate() 로 만든 집계 (제자리에서 바꿈)
# -in : group_row:dict = get_system_group_counts() 의 한 줄 {status, review_status, code, final_grade, …, doc_count}
# -in : pending_policy:str = 'provisional' | 'exclude'
#------------------------------------------------------------------
def _add_group_row(aggregate:dict, group_row:dict, pending_policy:str):
    doc_count = int(group_row.get("doc_count") or 0)
    if doc_count <= 0:
        return

    # 1) 모든 문서 : 전체 수 · 키 약함 · 저장소
    aggregate["total"] += doc_count
    if group_row.get("key_weak"):
        aggregate["key_weak"] += doc_count
    repository_name = group_row.get("repository")
    if not repository_name:
        repository_name = UNASSIGNED_LABEL
    aggregate["repositories"][repository_name] = aggregate["repositories"].get(repository_name, 0) + doc_count

    # 2) 분류 실패 → 등급 분포에서 빼고 실패 수만 (spec US2 수락 4)
    if group_row.get("status") != "success":
        aggregate["failed"] += doc_count
        return

    # 3) 성공 결과 : 정책 지문 · 검토 상태
    policy_version = group_row.get("policy_version")
    if not policy_version:
        policy_version = NO_POLICY_LABEL
    aggregate["policy_versions"][policy_version] = aggregate["policy_versions"].get(policy_version, 0) + doc_count

    review_status = group_row.get("review_status")
    if not review_status:
        review_status = UNTRIAGED_LABEL
    aggregate["by_review_status"][review_status] = aggregate["by_review_status"].get(review_status, 0) + doc_count

    # 4) 현재 등급 (MD-007 과 같은 규칙 — 미확정이면 잠정 등급과 비교해 높은 쪽)
    grade = effective_grade(group_row)
    if grade not in GRADE_RANK:
        # 등급 칸이 모두 비어 있는 성공 결과 (정상이면 없음) → 실패처럼 분포에서 뺌
        print(f"[error]_add_group_row=>등급 없는 성공 결과 {doc_count}건 (분포에서 뺌)")
        aggregate["failed"] += doc_count
        return

    # 5) 미확정(검토 대기 · 승인 대기) : 따로 세고, provisional 정책이면 분포에도 넣음 (spec US2 수락 3)
    is_pending = group_row.get("review_status") in PENDING_REVIEW_STATUSES
    if is_pending:
        aggregate["pending"] += doc_count
        aggregate["pending_by_grade"][grade] += doc_count
        if pending_policy == PENDING_EXCLUDE:
            return

    # 6) 등급 분포
    aggregate["by_grade"][grade] += doc_count
    aggregate["graded"] += doc_count


#------------------------------------------------------------------
# 분포를 다 센 뒤 비율 · 시스템 등급 후보를 채운다.
# -in : aggregate:dict = _add_group_row 를 끝낸 집계 (제자리에서 바꿈)
#------------------------------------------------------------------
def _finish_aggregate(aggregate:dict):
    # 1) 비율 (분포에 든 문서 기준, 소수 넷째 자리). 분포가 비면 빈 dict
    ratio:dict = {}
    if aggregate["graded"] > 0:
        for grade in GRADE_ORDER:
            ratio[grade] = round(aggregate["by_grade"][grade] / aggregate["graded"], 4)
    aggregate["ratio"] = ratio

    # 2) 시스템 등급 후보 = 분포 안에서 가장 높은 등급 (C 가 가장 높음, GRADE_ORDER 가 높은 순)
    candidate_grade = None
    for grade in GRADE_ORDER:
        if aggregate["by_grade"][grade] > 0:
            candidate_grade = grade
            break
    aggregate["candidate_grade"] = candidate_grade


#------------------------------------------------------------------
# 칸 조합 목록 → 집계 하나
# -in : group_rows:list = get_system_group_counts() 결과 (한 시스템 것)
# -in : pending_policy:str = 'provisional' | 'exclude'
# -out: aggregate:dict = {total, graded, by_grade, ratio, candidate_grade, pending, pending_by_grade, failed,
#                         key_weak, by_review_status, repositories, policy_versions}
#------------------------------------------------------------------
def aggregate_group_rows(group_rows:list, pending_policy:str) -> dict:
    assert group_rows is not None, f'group_rows is empty'
    assert pending_policy in [PENDING_PROVISIONAL, PENDING_EXCLUDE], f'pending_policy is wrong'
    aggregate = _empty_aggregate()
    for group_row in group_rows:
        _add_group_row(aggregate=aggregate, group_row=group_row, pending_policy=pending_policy)
    _finish_aggregate(aggregate=aggregate)
    return aggregate


#------------------------------------------------------------------
# 후보 등급 안내 문구 (미확정이 있으면 그 수와 처리 방식을 덧붙임 — FR-005)
# -in : pending_count:int = 3, pending_policy:str = 'provisional'
# -out: note:str = '시스템 등급 후보입니다 — … 미확정 3건은 잠정 등급으로 포함했습니다.'
#------------------------------------------------------------------
def _candidate_note(pending_count:int, pending_policy:str) -> str:
    if pending_count <= 0:
        return CANDIDATE_NOTE
    if pending_policy == PENDING_EXCLUDE:
        return f"{CANDIDATE_NOTE} 미확정 {pending_count}건은 후보 계산에서 뺐습니다 (검토가 끝나면 바뀔 수 있음)."
    return f"{CANDIDATE_NOTE} 미확정 {pending_count}건은 잠정 등급으로 포함했습니다 (검토가 끝나면 바뀔 수 있음)."


#------------------------------------------------------------------
# 지금 시각 (ISO 8601, UTC) — 응답의 generated_at
#------------------------------------------------------------------
def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


#------------------------------------------------------------------
# 시스템별 요약 목록을 만든다. (GET /reports/n2sf — system_id 없음)
# => 문서 단위 최신 결과를 system_id 로 나눠 시스템마다 집계, 태그 없는 결과는 '(미지정)' 묶음 (spec US2 수락 5)
# -in : store = ResultStore
# -in : report_settings:dict = merge_report_settings() 결과
# -option : since · until:str = 기간 (default='' 전체)
# -out: summary:dict = N2sfSummaryResponse 모양
#       {generated_at, period, pending_policy, candidate_note, total, unassigned, systems:[{system_id, total, by_grade,
#        candidate_grade, pending, failed}]}
#------------------------------------------------------------------
def build_system_summary(store, report_settings:dict, since:str = "", until:str = "") -> dict:
    assert store is not None, f'store is None'
    assert report_settings is not None, f'report_settings is empty'
    pending_policy = report_settings["PENDING_POLICY"]

    # 1) 모든 시스템의 칸 조합별 수 (한 번의 SQL)
    group_rows = store.get_system_group_counts(since=since, until=until,
                                               exclude_source_types=report_settings.get("EXCLUDE_SOURCE_TYPES") or [])

    # 2) system_id 로 나누기 (NULL → '(미지정)')
    rows_by_system:dict = {}
    for group_row in group_rows:
        system_name = group_row.get("system_id")
        if not system_name:
            system_name = UNASSIGNED_LABEL
        if system_name not in rows_by_system:
            rows_by_system[system_name] = []
        rows_by_system[system_name].append(group_row)

    # 3) 이름순, '(미지정)' 은 맨 끝
    system_names = sorted(rows_by_system.keys())
    if UNASSIGNED_LABEL in system_names:
        system_names.remove(UNASSIGNED_LABEL)
        system_names.append(UNASSIGNED_LABEL)

    # 4) 시스템마다 집계 → 요약 한 줄
    systems:list = []
    total_count = 0
    unassigned_count = 0
    pending_count = 0
    for system_name in system_names:
        aggregate = aggregate_group_rows(group_rows=rows_by_system[system_name], pending_policy=pending_policy)
        systems.append({
            "system_id": system_name, "total": aggregate["total"], "by_grade": aggregate["by_grade"],
            "candidate_grade": aggregate["candidate_grade"], "pending": aggregate["pending"], "failed": aggregate["failed"],
        })
        total_count += aggregate["total"]
        pending_count += aggregate["pending"]
        if system_name == UNASSIGNED_LABEL:
            unassigned_count = aggregate["total"]

    return {
        "generated_at": _now_iso(),
        "period": {"since": since or None, "until": until or None},
        "pending_policy": pending_policy,
        "candidate_note": _candidate_note(pending_count=pending_count, pending_policy=pending_policy),
        "total": total_count,
        "unassigned": unassigned_count,
        "systems": systems,
    }


#------------------------------------------------------------------
# 시스템 하나의 등급 집계를 만든다. (GET /reports/n2sf?system_id=…)
# => 문서가 없는 시스템도 404 가 아니라 total 0 · candidate_grade null (spec Edge Case)
# -in : store = ResultStore
# -in : report_settings:dict = merge_report_settings() 결과
# -in : system_id:str = 'HR-01' ('(미지정)' 이면 태그 없는 결과)
# -option : repository:str = 'nas1' 이면 그 저장소만 (default=None)
# -option : since · until:str = 기간 (default='' 전체)
# -out: report:dict = N2sfReportResponse 모양
#       {system_id, repository, generated_at, period, pending_policy, candidate_note, summary{…}, policy{versions}}
#------------------------------------------------------------------
def build_system_report(store, report_settings:dict, system_id:str, repository:Optional[str] = None,
                        since:str = "", until:str = "") -> dict:
    assert store is not None, f'store is None'
    assert report_settings is not None, f'report_settings is empty'
    assert system_id, f'system_id is empty'
    pending_policy = report_settings["PENDING_POLICY"]

    # 1) 그 시스템(또는 미지정)의 칸 조합별 수
    is_unassigned = system_id == UNASSIGNED_LABEL
    query_system_id = None
    if not is_unassigned:
        query_system_id = system_id
    group_rows = store.get_system_group_counts(system_id=query_system_id, unassigned_only=is_unassigned,
                                               repository=repository, since=since, until=until,
                                               exclude_source_types=report_settings.get("EXCLUDE_SOURCE_TYPES") or [])

    # 2) 집계
    aggregate = aggregate_group_rows(group_rows=group_rows, pending_policy=pending_policy)
    policy_versions = aggregate.pop("policy_versions")   # 요약(summary)이 아니라 policy 절로 옮김

    return {
        "system_id": system_id,
        "repository": repository,
        "generated_at": _now_iso(),
        "period": {"since": since or None, "until": until or None},
        "pending_policy": pending_policy,
        "candidate_note": _candidate_note(pending_count=aggregate["pending"], pending_policy=pending_policy),
        "summary": aggregate,
        "policy": {"versions": policy_versions},
    }
