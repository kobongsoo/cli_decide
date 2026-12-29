#----------------------------------------------------------------------
# moai_decide 정보시스템 단위 등급 집계 · 제출용 리포트 (N2SF 보안성검토용, MD-015 US2 · US3)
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
#   - [bong][2026-12-17] US3 : 근거 표본(등급 확률 순) · 하향 · 변경 이력(review_history + grade_history) · 정책 · 모델 버전,
#     리포트 취급 등급 표시, 단일 파일 HTML(인라인 CSS · html.escape) · CSV(UTF-8 BOM · 머리글 고정)
#----------------------------------------------------------------------
# 호출 예시
# from src.server.report_n2sf import merge_report_settings, build_system_summary, build_system_report
# report_settings = merge_report_settings(settings)
# summary = build_system_summary(store=get_result_store(), report_settings=report_settings)
# [bong][2026-12-17] US3 : report 에 표본 · 이력을 붙인 뒤 HTML/CSV 로
# attach_report_sections(store=store, report_settings=report_settings, report=report, scope={'system_id': 'HR-01'}, sample_limit=10)
# html_text = render_html(report)
# csv_text, handling_grade = render_csv(store.get_document_rows(system_id='HR-01'), mask_c=False)
# report = build_system_report(store=get_result_store(), report_settings=report_settings, system_id="HR-01")
#----------------------------------------------------------------------

import copy
import csv
import html
import io
import json
import re
from datetime import datetime, timezone
from typing import Callable, Optional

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
    "SAMPLE_PER_GRADE": 10,              # [bong][2026-12-17] US3 등급별 근거 표본 최대 수
    "MAX_HISTORY": 500,                  # [bong][2026-12-17] US3 하향 · 변경 이력 최대 줄 수
    "ORG_NAME": "",                      # [bong][2026-12-17] US3 리포트 머리의 기관 이름
    "MASK_C_SAMPLES": False,             # [bong][2026-12-17] US3 true 면 C 표본 · C 이력 · CSV C 줄의 경로 · 근거를 가림
    "TAG_MAX_ROWS": 100000,              # [bong][2026-12-17] US4 태그 일괄 지정 한 번에 바꿀 수 있는 최대 행
}

# [bong][2026-12-17] MD-015 US3 리포트 상수
SAMPLE_GRADES = ["C", "S"]               # 근거 표본을 싣는 등급 (spec : C/S 근거 표본)
SAMPLE_LIMIT_MAX = 100                   # 조회 인자 samples 최대 (리포트가 너무 커지지 않게)
MASKED_TEXT = "(가림)"                   # 가린 칸에 넣는 글
SYSTEM_ACTOR = "(시스템)"                # 등급 변경 이력(정책 · 모델 변경 등)의 행위자
GRADE_NAMES = {"C": "기밀", "S": "민감", "O": "공개"}
CAUSE_LABELS = {                         # 하향 · 변경 원인 표시 이름
    "review_downgrade": "검토 하향", "review_request_downgrade": "하향 승인 요청", "review_approve": "하향 승인",
    "review_reject": "하향 거절", "review": "사람 검토", "policy_change": "정책 변경", "model_change": "모델 변경",
    "reclassify": "재분류", "content_change": "본문 변경", "other": "기타",
}
REVIEW_STATUS_LABELS = {
    "auto_confirmed": "자동 확정", "needs_review": "검토 대기", "reviewed": "검토 완료",
    "pending_approval": "승인 대기", UNTRIAGED_LABEL: "트리아지 전",
}
PENDING_POLICY_LABELS = {PENDING_PROVISIONAL: "잠정 등급으로 포함 (provisional)", PENDING_EXCLUDE: "분포 · 후보에서 뺌 (exclude)"}
# CSV 머리글 (고정 — plan API 계약 순서 + 마지막에 status : 실패 문서를 grade 빈칸과 구분하려고 덧붙임)
CSV_HEADER = ["doc_key", "input_path", "repository", "grade", "review_status", "confidence", "primary_reason",
              "keywords", "estimated_item", "policy_version", "created_at", "status"]
ZONE_CSV_HEADER = ["zone_max_grade", "zone_violation"]   # [bong][2026-12-29] MD-043 망 등급 점검이 켜져 있을 때만 끝에 더하는 칸
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")   # 엑셀이 수식으로 읽는 첫 글자
# 단일 파일 HTML 인라인 CSS (외부 글꼴 · 그림 없음)
REPORT_CSS = (
    "body{font-family:-apple-system,'Malgun Gothic','Apple SD Gothic Neo',sans-serif;margin:24px;color:#222;font-size:14px}"
    "h1{font-size:22px;margin:12px 0}h2{font-size:18px;margin-top:28px;border-bottom:2px solid #444;padding-bottom:4px}"
    "h3{font-size:15px;margin:16px 0 6px}"
    "table{border-collapse:collapse;margin:8px 16px 8px 0;font-size:13px}"
    "th,td{border:1px solid #bbb;padding:4px 8px;text-align:left;vertical-align:top;word-break:break-all}"
    "th{background:#eee;white-space:nowrap}td.empty{color:#888}.two{display:flex;flex-wrap:wrap}"
    ".handling{padding:8px 12px;font-weight:bold;border:2px solid #444}"
    ".handling.grade-C{background:#fde2e2;border-color:#b00020}.handling.grade-S{background:#fff3cd;border-color:#b8860b}"
    ".handling.grade-O{background:#e8f5e9;border-color:#2e7d32}"
    ".candidate{font-size:16px}b.grade-C{color:#b00020}b.grade-S{color:#b8860b}b.grade-O{color:#2e7d32}"
    ".note{color:#555}.foot{margin-top:32px;color:#777;font-size:12px}"
    "@media print{.handling{-webkit-print-color-adjust:exact;print-color-adjust:exact}}"
)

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


#######################################################################################################
# [bong][2026-12-17] MD-015 US3 — 근거 표본 · 하향 이력 · 취급 등급 · HTML/CSV 리포트
#######################################################################################################

#------------------------------------------------------------------
# 저장된 근거(rationale_json) 글자를 dict 로 (깨졌거나 없으면 빈 dict)
# -in : rationale_text = '{"primary_reason": "…", "keywords": […], "estimated_item": "7"}'
# -out: rationale:dict
#------------------------------------------------------------------
def _parse_rationale(rationale_text) -> dict:
    if not rationale_text:
        return {}
    try:
        rationale = json.loads(rationale_text)
    except Exception as e:
        print(f"[error]_parse_rationale=>{e}")
        return {}
    if not isinstance(rationale, dict):
        return {}
    return rationale


#------------------------------------------------------------------
# 문서 키 (doc_id, 없으면 입력 경로 — key_weak) — grade_history.doc_key 와 같은 규칙
# -in : row:dict = {doc_id, input_path}
# -out: doc_key:str, key_weak:bool
#------------------------------------------------------------------
def _doc_key_of(row:dict):
    doc_id = row.get("doc_id")
    if doc_id:
        return doc_id, False
    return row.get("input_path") or "", True


#------------------------------------------------------------------
# 표본 한 건을 리포트 모양으로 (C 가리기 설정이면 경로 · 근거 · 키워드를 가림)
# -in : sample_row:dict = ResultStore.get_grade_samples() 한 줄
# -in : mask:bool = True 면 가림 (MASK_C_SAMPLES 이고 C 표본일 때)
# -out: sample:dict = {doc_key, key_weak, request_id, input_path, repository, grade, judged_grade, probability, confidence,
#                      review_status, primary_reason, keywords, estimated_item, policy_version, created_at, masked}
#------------------------------------------------------------------
def _make_sample(sample_row:dict, mask:bool) -> dict:
    rationale = _parse_rationale(sample_row.get("rationale_json"))
    doc_key, key_weak = _doc_key_of(sample_row)

    # 1) 확률 : 그 등급의 확률 (없으면 판정 confidence), 소수 넷째 자리
    probability = sample_row.get("grade_prob")
    if probability is not None:
        probability = round(float(probability), 4)

    # 2) 키워드 : 목록이 아니면 빈 목록
    keywords = rationale.get("keywords") or []
    if not isinstance(keywords, list):
        keywords = []

    sample = {
        "doc_key": doc_key, "key_weak": key_weak, "request_id": sample_row.get("request_id"),
        "input_path": sample_row.get("input_path"), "repository": sample_row.get("repository"),
        "grade": sample_row.get("grade"), "judged_grade": sample_row.get("code"),   # 현재 등급 · AI 판정 등급 (사람이 바꿨으면 다름)
        "probability": probability, "confidence": sample_row.get("confidence"),
        "review_status": sample_row.get("review_status"), "primary_reason": rationale.get("primary_reason") or "",
        "keywords": keywords, "estimated_item": rationale.get("estimated_item") or "",
        "policy_version": sample_row.get("policy_version"), "created_at": sample_row.get("created_at"), "masked": False,
    }

    # 3) 가리기 : 경로 · 주 근거 · 키워드 (doc_id 는 문서중앙화의 불투명 ID 라 남김, 경로로 만든 키는 가림)
    if mask:
        sample["input_path"] = MASKED_TEXT
        sample["primary_reason"] = MASKED_TEXT
        sample["keywords"] = []
        if key_weak:
            sample["doc_key"] = MASKED_TEXT
        sample["masked"] = True
    return sample


#------------------------------------------------------------------
# 등급별 근거 표본 (C · S, 등급마다 최대 sample_limit 건, 확률 높은 순)
# -in : store = ResultStore, scope:dict = _system_scope_where 인자 (system_id, unassigned_only, …)
# -in : sample_limit:int = 10, pending_policy:str, mask_c:bool
# -out: samples:dict = {"C": [sample…], "S": [sample…]}
#------------------------------------------------------------------
def build_samples(store, scope:dict, sample_limit:int, pending_policy:str, mask_c:bool) -> dict:
    assert store is not None, f'store is None'
    assert sample_limit >= 0, f'sample_limit is wrong'
    samples:dict = {}
    include_pending = pending_policy != PENDING_EXCLUDE   # exclude 정책이면 분포와 같이 표본에서도 미확정을 뺌
    for grade in SAMPLE_GRADES:
        sample_rows = store.get_grade_samples(grade=grade, limit=sample_limit, include_pending=include_pending, **scope)
        mask = mask_c and grade == "C"
        grade_samples:list = []
        for sample_row in sample_rows:
            grade_samples.append(_make_sample(sample_row=sample_row, mask=mask))
        samples[grade] = grade_samples
    return samples


#------------------------------------------------------------------
# 하향 · 변경 이력 두 곳(review_history · grade_history)을 한 목록으로 합친다. (최근 순, 최대 limit 줄)
# => 사람 검토로 최종 등급이 바뀌면 두 곳에 같은 시각으로 한 줄씩 남음 (update_review)
#    → 같은 결과(request_id) · 같은 시각의 grade_history(cause=review) 줄은 검토 줄에 합치고 sources 에 둘 다 적음
#    (두 표의 하향 줄이 모두 리포트에 나타남 — SC-004, 같은 사건을 두 번 세지는 않음)
# -in : history:dict = ResultStore.get_lowering_history() 결과
# -in : limit:int = 500, mask_c:bool = True 면 C 가 걸린 줄의 경로를 가림
# -out: lowering:list = [{doc_key, key_weak, input_path, from_grade, to_grade, cause, cause_label, reason, actor,
#                         created_at, request_id, changed_components, changed_models, sources}]
# -out: truncated:bool = 줄이 limit 보다 많아 잘랐는지
#------------------------------------------------------------------
def merge_lowering(history:dict, limit:int, mask_c:bool):
    assert history is not None, f'history is empty'
    lowering:list = []
    truncated = len(history.get("review", [])) > limit or len(history.get("grade", [])) > limit

    # 1) 사람 검토 줄 (원인 = review_<행위>)
    review_entry_by_event:dict = {}   # (request_id, created_at) → 줄 — grade_history 의 cause=review 줄을 합치려고
    for review_row in history.get("review", []):
        doc_key = review_row.get("doc_key") or ""
        cause = "review_" + str(review_row.get("action"))
        entry = {
            "doc_key": doc_key, "key_weak": doc_key == review_row.get("input_path"),
            "input_path": review_row.get("input_path"), "from_grade": review_row.get("from_grade"),
            "to_grade": review_row.get("to_grade"), "cause": cause, "cause_label": CAUSE_LABELS.get(cause, cause),
            "reason": review_row.get("reason") or "", "actor": review_row.get("actor") or "",
            "created_at": review_row.get("created_at"), "request_id": review_row.get("request_id"),
            "changed_components": [], "changed_models": [], "sources": ["review_history"], "masked": False,
        }
        lowering.append(entry)
        review_entry_by_event[(review_row.get("request_id"), review_row.get("created_at"))] = entry

    # 2) 등급 변경 줄 (사람 검토와 같은 사건이면 합침)
    for grade_row in history.get("grade", []):
        event_key = (grade_row.get("request_id"), grade_row.get("created_at"))
        is_same_review_event = grade_row.get("cause") == "review" and event_key in review_entry_by_event
        if is_same_review_event:
            review_entry_by_event[event_key]["sources"].append("grade_history")
            continue
        cause = grade_row.get("cause") or "other"
        entry = {
            "doc_key": grade_row.get("doc_key") or "", "key_weak": bool(grade_row.get("key_weak")),
            "input_path": None, "from_grade": grade_row.get("from_grade"), "to_grade": grade_row.get("to_grade"),
            "cause": cause, "cause_label": CAUSE_LABELS.get(cause, cause), "reason": "", "actor": SYSTEM_ACTOR,
            "created_at": grade_row.get("created_at"), "request_id": grade_row.get("request_id"),
            "changed_components": _json_list(grade_row.get("changed_components_json")),
            "changed_models": _json_list(grade_row.get("changed_models_json")), "sources": ["grade_history"],
            "masked": False,
        }
        if entry["key_weak"]:
            entry["input_path"] = entry["doc_key"]   # 키 약함이면 문서 키가 곧 입력 경로
        lowering.append(entry)

    # 3) 최근 순 → 상한
    lowering = sorted(lowering, key=lambda entry: entry.get("created_at") or "", reverse=True)
    if len(lowering) > limit:
        lowering = lowering[:limit]
        truncated = True

    # 4) C 가리기 : 이전 · 이후 등급 중 C 가 있으면 경로(와 경로로 만든 키)를 가림 (사유 · 행위자는 감사 근거라 남김)
    if mask_c:
        for entry in lowering:
            touches_c = entry.get("from_grade") == "C" or entry.get("to_grade") == "C"
            if not touches_c:
                continue
            if entry.get("input_path"):
                entry["input_path"] = MASKED_TEXT
            if entry.get("key_weak"):
                entry["doc_key"] = MASKED_TEXT
            entry["masked"] = True   # 취급 등급 계산에서 '드러나지 않은 줄' 로 봄
    return lowering, truncated


#------------------------------------------------------------------
# JSON 목록 글자 → list (없거나 깨지면 빈 목록)
#------------------------------------------------------------------
def _json_list(text) -> list:
    if not text:
        return []
    try:
        value = json.loads(text)
    except Exception as e:
        print(f"[error]_json_list=>{e}")
        return []
    if isinstance(value, list):
        return value
    return []


#------------------------------------------------------------------
# 모델 조합별 문서 수 → {"llm=…, lora=…": n} (모델 기록 없는 옛 결과는 '(없음)')
# -in : model_rows:list = ResultStore.get_model_counts() 결과
# -out: models:dict
#------------------------------------------------------------------
def build_model_counts(model_rows:list) -> dict:
    models:dict = {}
    for model_row in model_rows:
        model_name = NO_POLICY_LABEL
        models_text = model_row.get("models_json")
        if models_text:
            try:
                model_map = json.loads(models_text)
            except Exception as e:
                print(f"[error]build_model_counts=>{e}")
                model_map = {}
            parts:list = []
            for model_key in sorted(model_map.keys()):
                if model_map[model_key]:
                    parts.append(f"{model_key}={model_map[model_key]}")
            if parts:
                model_name = ", ".join(parts)
        models[model_name] = models.get(model_name, 0) + int(model_row.get("doc_count") or 0)
    return models


#------------------------------------------------------------------
# 이 리포트의 취급 등급 (리포트 머리에 표시 — plan 위험과 대책)
# => 리포트에 경로 · 근거가 그대로 실린 문서 중 가장 높은 등급. 아무것도 없으면 O.
#    C 가리기(MASK_C_SAMPLES)를 켜면 C 표본 · C 가 걸린 이력의 경로가 빠지므로 C 가 아니게 될 수 있다.
#    자동 계산은 '최소한' 이다 — 최종 취급 등급은 보안 담당자가 정한다 (안내 문구에 적음).
# -in : samples:dict = build_samples() 결과, lowering:list = merge_lowering() 결과
# -out: handling_grade:str = 'C' | 'S' | 'O'
#------------------------------------------------------------------
def handling_grade_of(samples:dict, lowering:list) -> str:
    exposed_rank = GRADE_RANK["O"]
    # 1) 표본 : 가리지 않은 표본의 등급
    for grade, grade_samples in samples.items():
        for sample in grade_samples:
            if sample.get("masked"):
                continue
            exposed_rank = max(exposed_rank, GRADE_RANK.get(grade, 1))
    # 2) 이력 : 가리지 않은 줄의 이전 · 이후 등급 중 높은 쪽
    for entry in lowering:
        if entry.get("masked"):
            continue
        for grade in [entry.get("from_grade"), entry.get("to_grade")]:
            exposed_rank = max(exposed_rank, GRADE_RANK.get(grade or "", 1))
    for grade, rank in GRADE_RANK.items():
        if rank == exposed_rank:
            return grade
    return "O"


#------------------------------------------------------------------
# 취급 등급 안내 문구
# -in : handling_grade:str = 'C', mask_c:bool
# -out: note:str
#------------------------------------------------------------------
def handling_note_of(handling_grade:str, mask_c:bool) -> str:
    note = f"이 리포트의 취급 등급: {handling_grade} ({GRADE_NAMES.get(handling_grade, handling_grade)})"
    if handling_grade == "C":
        note = note + " — C 등급 문서의 경로 · 근거가 들어 있습니다."
    elif mask_c:
        note = note + " — C 등급 문서의 경로 · 근거는 가렸습니다."
    return note + " 자동 표시이며, 최종 취급 등급은 보안 담당자가 정합니다."


#------------------------------------------------------------------
# 시스템 하나의 리포트 절(표본 · 이력 · 모델 · 취급 등급)을 report 에 붙인다. (JSON · HTML 공통)
# -in : store, report_settings:dict, report:dict = build_system_report() 결과 (제자리에서 바꿈)
# -in : scope:dict = _system_scope_where 인자, sample_limit:int = 10
#------------------------------------------------------------------
def attach_report_sections(store, report_settings:dict, report:dict, scope:dict, sample_limit:int):
    pending_policy = report_settings["PENDING_POLICY"]
    mask_c = bool(report_settings.get("MASK_C_SAMPLES"))
    history_limit = int(report_settings.get("MAX_HISTORY") or 500)

    # 1) ② 근거 표본
    samples = build_samples(store=store, scope=scope, sample_limit=sample_limit, pending_policy=pending_policy, mask_c=mask_c)

    # 2) ③ 하향 · 변경 이력 (기간은 이력 시각에 적용)
    history_scope = dict(scope)
    history = store.get_lowering_history(limit=history_limit, **history_scope)
    lowering, truncated = merge_lowering(history=history, limit=history_limit, mask_c=mask_c)

    # 3) ④ 모델 (정책 지문은 build_system_report 가 이미 넣음)
    model_rows = store.get_model_counts(**scope)
    report["policy"]["models"] = build_model_counts(model_rows=model_rows)

    # 4) 머리 : 기관 · 취급 등급
    handling_grade = handling_grade_of(samples=samples, lowering=lowering)
    report["org_name"] = report_settings.get("ORG_NAME") or ""
    report["handling_grade"] = handling_grade
    report["handling_note"] = handling_note_of(handling_grade=handling_grade, mask_c=mask_c)
    report["mask_c_samples"] = mask_c
    report["sample_limit"] = sample_limit
    report["samples"] = samples
    report["lowering"] = lowering
    report["lowering_truncated"] = truncated


#------------------------------------------------------------------
# 시스템 이름 → 파일 이름에 쓸 수 있는 글자 (Content-Disposition 용)
# => 태그 형식(영문 · 숫자 · 한글 · . _ : / -) 중 '/' · ':' 는 파일 이름에 못 쓰므로 '_' 로, '(미지정)' 은 'unassigned'
# -in : system_id:str = 'HR/01'
# -out: safe_name:str = 'HR_01'
#------------------------------------------------------------------
def safe_file_part(system_id:str) -> str:
    if system_id == UNASSIGNED_LABEL:
        return "unassigned"
    safe_name = ""
    for character in system_id:
        if character in "/:\\\"'":
            safe_name = safe_name + "_"
        else:
            safe_name = safe_name + character
    return safe_name


#------------------------------------------------------------------
# 리포트 파일 이름 n2sf_{system_id}_{YYYYMMDD}.{html|csv} (plan API 계약)
# -in : system_id:str = 'HR-01', extension:str = 'html'
# -out: file_name:str = 'n2sf_HR-01_20261217.html'
#------------------------------------------------------------------
def report_file_name(system_id:str, extension:str) -> str:
    today_text = datetime.now().strftime("%Y%m%d")
    return f"n2sf_{safe_file_part(system_id)}_{today_text}.{extension}"


#------------------------------------------------------------------
# HTML 한 칸 (값을 늘 이스케이프 — 파일 경로 · 사유 · 키워드에 <, &, " 가 있어도 글자 그대로 보이게, spec US3 수락 3)
#------------------------------------------------------------------
def _cell(value) -> str:
    if value is None:
        return "<td>-</td>"
    if isinstance(value, list):
        text = ", ".join(str(item) for item in value)   # 목록은 쉼표로 이어 한 칸에
    else:
        text = str(value)
    return f"<td>{html.escape(text, quote=True)}</td>"


#------------------------------------------------------------------
# HTML 표 하나 (머리글 + 줄들)
# -in : headers:list = ['등급', '문서 수'], rows:list = [[…], …]
# -option : empty_text:str = 줄이 없을 때 보일 글 (default='없음')
#------------------------------------------------------------------
def _table(headers:list, rows:list, empty_text:str = "없음") -> str:
    parts:list = ["<table><thead><tr>"]
    for header in headers:
        parts.append(f"<th>{html.escape(header)}</th>")
    parts.append("</tr></thead><tbody>")
    if not rows:
        parts.append(f'<tr><td colspan="{len(headers)}" class="empty">{html.escape(empty_text)}</td></tr>')
    for row in rows:
        parts.append("<tr>")
        for value in row:
            parts.append(_cell(value))
        parts.append("</tr>")
    parts.append("</tbody></table>")
    return "".join(parts)


#------------------------------------------------------------------
# 제출용 HTML 리포트 (단일 파일 — 인라인 CSS, 외부 자원 · 스크립트 없음)
# => 머리(기관 · 시스템 · 기간 · 만든 시각 · 취급 등급) + ① 요약 ② 근거 표본 ③ 하향 · 변경 이력 ④ 정책 · 모델 버전
# -in : report:dict = build_system_report() + attach_report_sections() 결과
# -out: html_text:str
#------------------------------------------------------------------
def render_html(report:dict) -> str:
    assert report is not None, f'report is empty'
    summary = report["summary"]
    period = report.get("period") or {}
    period_text = f"{period.get('since') or '처음'} ~ {period.get('until') or '지금'}"
    escape = html.escape

    parts:list = []
    # 1) 문서 머리 · 인라인 CSS
    parts.append("<!DOCTYPE html>\n<html lang=\"ko\"><head><meta charset=\"utf-8\">")
    parts.append(f"<title>{escape('N2SF 시스템 등급 리포트 — ' + report['system_id'])}</title>")
    parts.append("<style>" + REPORT_CSS + "</style></head><body>")

    # 2) 머리 : 취급 등급 띠 · 제목 · 기본 정보
    handling_grade = report.get("handling_grade") or "O"
    parts.append(f'<div class="handling grade-{escape(handling_grade)}">{escape(report.get("handling_note") or "")}</div>')
    parts.append(f"<h1>정보시스템 등급 리포트 — {escape(report['system_id'])}</h1>")
    info_rows = [
        ["기관", report.get("org_name") or "-"],
        ["정보시스템", report["system_id"]],
        ["저장소", report.get("repository") or "전체"],
        ["기간 (결과를 만든 시각 · 이력 시각)", period_text],
        ["만든 시각", report.get("generated_at")],
        ["미확정 처리", PENDING_POLICY_LABELS.get(report.get("pending_policy"), report.get("pending_policy"))],
    ]
    parts.append(_table(headers=["항목", "값"], rows=info_rows))

    # 3) ① 요약
    candidate_grade = summary.get("candidate_grade") or "-"
    parts.append("<h2>① 요약</h2>")
    parts.append(f'<p class="candidate">시스템 등급 후보(사람 확정 필요): <b class="grade-{escape(candidate_grade)}">'
                 f"{escape(candidate_grade)}</b></p>")
    parts.append(f'<p class="note">{escape(report.get("candidate_note") or "")}</p>')
    grade_rows:list = []
    for grade in GRADE_ORDER:
        ratio_value = summary.get("ratio", {}).get(grade)
        ratio_text = "-"
        if ratio_value is not None:
            ratio_text = f"{ratio_value * 100:.1f}%"
        grade_rows.append([grade, summary["by_grade"].get(grade, 0), ratio_text, summary["pending_by_grade"].get(grade, 0)])
    parts.append(_table(headers=["등급", "문서 수", "비율", "그중 미확정"], rows=grade_rows))
    count_rows = [
        ["전체 문서", summary["total"]], ["등급 분포에 든 문서", summary["graded"]], ["미확정 (검토 · 승인 대기)", summary["pending"]],
        ["분류 실패", summary["failed"]], ["키 약함 (doc_id 없이 경로로 묶음)", summary["key_weak"]],
    ]
    parts.append(_table(headers=["구분", "건수"], rows=count_rows))
    review_rows:list = []
    for review_key, review_count in summary.get("by_review_status", {}).items():
        review_rows.append([REVIEW_STATUS_LABELS.get(review_key, review_key), review_count])
    repository_rows:list = []
    for repository_name, repository_count in summary.get("repositories", {}).items():
        repository_rows.append([repository_name, repository_count])
    parts.append('<div class="two">')
    parts.append(_table(headers=["검토 상태", "문서 수"], rows=review_rows))
    parts.append(_table(headers=["저장소", "문서 수"], rows=repository_rows))
    parts.append("</div>")

    # 4) ② 근거 표본
    parts.append(f"<h2>② 근거 표본 (등급별 최대 {escape(str(report.get('sample_limit', 0)))}건, 그 등급 확률 높은 순)</h2>")
    parts.append('<p class="note">확률은 AI 가 그 등급에 준 확률입니다. 사람이 등급을 바꾼 문서는 AI 판정과 현재 등급이 달라 확률이 낮을 수 있습니다.</p>')
    if report.get("mask_c_samples"):
        parts.append('<p class="note">C 표본의 경로 · 주 근거 · 키워드는 가렸습니다 (REPORT_N2SF.MASK_C_SAMPLES).</p>')
    for grade in SAMPLE_GRADES:
        sample_rows:list = []
        for sample in report.get("samples", {}).get(grade, []):
            sample_rows.append([sample["doc_key"], sample["input_path"], sample["repository"], sample["judged_grade"],
                                sample["probability"],
                                REVIEW_STATUS_LABELS.get(sample.get("review_status") or UNTRIAGED_LABEL, sample.get("review_status")),
                                sample["primary_reason"], sample["keywords"], sample["estimated_item"] or "-", sample["created_at"]])
        parts.append(f"<h3>{escape(grade)} ({escape(GRADE_NAMES.get(grade, grade))})</h3>")
        parts.append(_table(headers=["문서 키", "경로", "저장소", "AI 판정", "이 등급 확률", "검토 상태", "주 근거", "키워드",
                                     "세부 호수 추정", "분류 시각"],
                            rows=sample_rows))

    # 5) ③ 하향 · 변경 이력
    parts.append("<h2>③ 하향 · 변경 이력 (사람 검토 하향 · 승인 · 거절, 등급이 내려간 변경)</h2>")
    if report.get("lowering_truncated"):
        parts.append(f'<p class="note">이력이 많아 최근 {len(report.get("lowering", []))}줄만 실었습니다 (REPORT_N2SF.MAX_HISTORY).</p>')
    lowering_rows:list = []
    for entry in report.get("lowering", []):
        detail_parts:list = []
        if entry.get("changed_components"):
            detail_parts.append("구성 요소: " + ", ".join(str(item) for item in entry["changed_components"]))
        if entry.get("changed_models"):
            detail_parts.append("모델: " + ", ".join(str(item) for item in entry["changed_models"]))
        lowering_rows.append([entry["created_at"], entry["doc_key"], entry.get("input_path"),
                              f"{entry.get('from_grade') or '-'} → {entry.get('to_grade') or '-'}", entry["cause_label"],
                              entry["reason"] or "-", entry["actor"] or "-", " · ".join(detail_parts) or "-"])
    parts.append(_table(headers=["시각", "문서 키", "경로", "이전 → 이후", "원인", "사유", "행위자", "바뀐 것"], rows=lowering_rows))

    # 6) ④ 정책 · 모델 버전
    parts.append("<h2>④ 정책 · 모델 버전</h2>")
    policy_rows:list = []
    for policy_version, policy_count in report.get("policy", {}).get("versions", {}).items():
        policy_rows.append([policy_version, policy_count])
    model_rows:list = []
    for model_name, model_count in report.get("policy", {}).get("models", {}).items():
        model_rows.append([model_name, model_count])
    parts.append(_table(headers=["정책 묶음 지문", "문서 수"], rows=policy_rows))
    parts.append(_table(headers=["모델", "문서 수"], rows=model_rows))

    # [bong][2026-12-29] MD-043 7) ⑤ 망 등급 상한 위반 (점검이 켜져 있고 허용 등급이 있을 때만)
    zone_section = report.get("zone_violations")
    if zone_section:
        grade_text = " · ".join(f"{grade} {count}건" for grade, count in sorted(zone_section["by_grade"].items())) or "없음"
        parts.append("<h2>⑤ 망 등급 상한 위반 (이 저장소에 둘 수 있는 등급보다 높은 문서)</h2>")
        parts.append(f'<p class="note">위반 {zone_section["count"]}건 ({escape(grade_text)}). 검토 중인 문서는 잠정 등급까지 봅니다.</p>')
        system_rows = [[group["repository"] or "-", group["max_grade"], group["count"], group["failed_unchecked"]] for group in zone_section["systems"]]
        parts.append(_table(headers=["저장소", "허용 최고 등급", "위반", "판정 실패(점검 못 함)"], rows=system_rows))
        file_rows = [[file["doc_id"] or "-", file["path"], file["repository"] or "-", f'{file["grade"]} (허용 {file["max_grade"]})',
                      REVIEW_STATUS_LABELS.get(file["review_status"] or UNTRIAGED_LABEL, file["review_status"]), file["judged_at"]]
                     for file in zone_section["files"]]
        parts.append(_table(headers=["문서 ID", "경로", "저장소", "등급", "검토 상태", "분류 시각"], rows=file_rows))

    parts.append(f'<p class="foot">moai_decide 자동 생성 · {escape(CANDIDATE_NOTE)}</p>')
    parts.append("</body></html>\n")
    return "".join(parts)


#------------------------------------------------------------------
# CSV 칸 값 정리 — 엑셀이 수식으로 읽지 않게 (=, +, -, @, 탭, CR 로 시작하면 앞에 ' 를 붙임, CSV 수식 주입 방지)
#------------------------------------------------------------------
def _csv_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        text = "; ".join(str(item) for item in value)
    else:
        text = str(value)
    if text and text[0] in CSV_FORMULA_PREFIXES:
        text = "'" + text
    return text


#------------------------------------------------------------------
# 문서 행 CSV (UTF-8 BOM, 머리글 고정 CSV_HEADER, 엑셀 줄바꿈 CRLF)
# => 문서 단위 최신 결과마다 한 줄. 실패 결과는 grade 를 비우고 status=error
#    C 가리기면 C 줄의 경로 · 주 근거 · 키워드(와 경로로 만든 키)를 가림
# -in : document_rows:list = ResultStore.get_document_rows() 결과
# -in : mask_c:bool = MASK_C_SAMPLES
# -out: csv_text:str = '﻿doc_key,input_path,…\r\n…'
# -out: handling_grade:str = CSV 에 그대로 실린 문서 중 가장 높은 등급 (응답 머리 X-Report-Handling-Grade 용)
#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : zone_rules(허용 등급 규칙) · system_id 가 있으면 끝에 '허용 등급' · '망 등급 위반' 칸을 더함
def render_csv(document_rows:list, mask_c:bool, zone_rules:Optional[dict] = None, system_id:str = ""):
    assert document_rows is not None, f'document_rows is empty'
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(CSV_HEADER + (ZONE_CSV_HEADER if zone_rules else []))
    exposed_rank = GRADE_RANK["O"]

    for document_row in document_rows:
        # 1) 등급 (성공만) · 근거
        doc_key, key_weak = _doc_key_of(document_row)
        status = document_row.get("status")
        grade = ""
        if status == "success":
            grade = effective_grade(document_row) or ""
        rationale = _parse_rationale(document_row.get("rationale_json"))
        input_path = document_row.get("input_path")
        primary_reason = rationale.get("primary_reason") or ""
        keywords = rationale.get("keywords") or []
        if not isinstance(keywords, list):
            keywords = []

        # 2) 가리기 / 취급 등급
        if mask_c and grade == "C":
            input_path = MASKED_TEXT
            primary_reason = MASKED_TEXT
            keywords = []
            if key_weak:
                doc_key = MASKED_TEXT
        elif grade in GRADE_RANK:
            exposed_rank = max(exposed_rank, GRADE_RANK[grade])

        # 3) 한 줄 (CSV_HEADER 순서)
        confidence = document_row.get("confidence")
        writer.writerow([
            _csv_value(doc_key), _csv_value(input_path), _csv_value(document_row.get("repository")), grade,
            _csv_value(document_row.get("review_status")), "" if confidence is None else confidence,
            _csv_value(primary_reason), _csv_value(keywords), _csv_value(rationale.get("estimated_item") or ""),
            _csv_value(document_row.get("policy_version")), _csv_value(document_row.get("created_at")), _csv_value(status),
        ] + _zone_cells(document_row=document_row, zone_rules=zone_rules, system_id=system_id))

    handling_grade = "O"
    for grade_name, rank in GRADE_RANK.items():
        if rank == exposed_rank:
            handling_grade = grade_name
    return "﻿" + output.getvalue(), handling_grade


#------------------------------------------------------------------
# 제출용 리포트 전체 (집계 + 표본 + 이력 + 정책 · 모델 + 취급 등급) — GET /reports/n2sf?system_id=… 의 JSON · HTML 공통
# -in : store, report_settings:dict, system_id:str = 'HR-01' ('(미지정)' 이면 태그 없는 결과)
# -option : repository · since · until = build_system_report 와 같음
# -option : sample_limit:int = 등급별 표본 수 (default=None → REPORT_N2SF.SAMPLE_PER_GRADE)
# -out: report:dict = N2sfReportResponse 모양
#------------------------------------------------------------------
def build_full_report(store, report_settings:dict, system_id:str, repository:Optional[str] = None,
                      since:str = "", until:str = "", sample_limit:Optional[int] = None,
                      zone_builder:Optional[Callable] = None) -> dict:
    # [bong][2026-12-29] MD-043 : zone_builder(scope, mask_c) → 망 등급 위반 절 또는 None
    assert system_id, f'system_id is empty'

    # 1) 집계 (US2)
    report = build_system_report(store=store, report_settings=report_settings, system_id=system_id,
                                 repository=repository, since=since, until=until)

    # 2) 표본 수 : 인자 → 설정 → 기본 10
    if sample_limit is None:
        sample_limit = int(report_settings.get("SAMPLE_PER_GRADE") or 0)
    assert 0 <= sample_limit <= SAMPLE_LIMIT_MAX, f'sample_limit is wrong'

    # 3) 같은 범위로 표본 · 이력 · 모델
    scope = make_scope(report_settings=report_settings, system_id=system_id, repository=repository, since=since, until=until)
    attach_report_sections(store=store, report_settings=report_settings, report=report, scope=scope, sample_limit=sample_limit)

    # [bong][2026-12-29] MD-043 4) 망 등급 위반 절 (위반 파일 경로가 실리므로 리포트 취급 등급도 그만큼 올림)
    if zone_builder is not None:
        mask_c = bool(report_settings.get("MASK_C_SAMPLES"))
        zone_section = zone_builder(scope, mask_c)
        if zone_section is not None:
            report["zone_violations"] = zone_section
            for file in zone_section["files"]:
                if not file["masked"] and GRADE_RANK[file["grade"]] > GRADE_RANK[report["handling_grade"]]:
                    report["handling_grade"] = file["grade"]
            report["handling_note"] = handling_note_of(handling_grade=report["handling_grade"], mask_c=mask_c)
    return report


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : CSV 의 '허용 등급' · '망 등급 위반' 칸 (점검하지 않으면 빈 목록 → 예전 CSV 와 같음)
#------------------------------------------------------------------
def _zone_cells(document_row:dict, zone_rules:Optional[dict], system_id:str) -> list:
    if not zone_rules:
        return []
    from src.server.zone_check import check_row   # 점검을 켰을 때만 필요
    zone = None
    if document_row.get("status") == "success":
        zone = check_row(row=document_row, system_id=system_id, repository=document_row.get("repository"), rules=zone_rules)
    if zone is None:
        return ["", ""]
    return [zone["max_grade"], "위반" if zone["violated"] else ""]


#------------------------------------------------------------------
# 저장소 조회 범위 인자 (ResultStore._system_scope_where 와 같은 이름)
# -in : report_settings:dict, system_id:str ('(미지정)' 이면 태그 없는 결과), repository · since · until
# -out: scope:dict = {system_id, unassigned_only, repository, since, until, exclude_source_types}
#------------------------------------------------------------------
def make_scope(report_settings:dict, system_id:str, repository:Optional[str] = None, since:str = "", until:str = "") -> dict:
    is_unassigned = system_id == UNASSIGNED_LABEL
    query_system_id = None
    if not is_unassigned:
        query_system_id = system_id
    return {
        "system_id": query_system_id, "unassigned_only": is_unassigned, "repository": repository,
        "since": since, "until": until, "exclude_source_types": report_settings.get("EXCLUDE_SOURCE_TYPES") or [],
    }
