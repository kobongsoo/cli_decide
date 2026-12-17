#----------------------------------------------------------------------
# moai_decide 문서 ID 기준 등급 조회 — 유효 등급 · 외부 AI 전송 허용 판정 (MD-007)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.server.grades import normalize_doc_ids, build_grade_entry, merge_grades_settings
# - 출처 : specs/MD-007-grades-lookup-api (spec.md US1 · US2, plan.md Phase 1)
# - 설정 : config/settings.yaml 의 GRADES_API 절 (ENABLED · MAX_IDS · MAX_ID_LENGTH · AI_ALLOWED_GRADES · BLOCK_WHEN_REVIEW_PENDING)
#----------------------------------------------------------------------
# 규칙 요약 :
#   1) 문서마다 '가장 나중에 저장한 결과(MAX id)' 하나만 본다.
#   2) 유효 등급 = final_grade(사람 확정 · 업무 상속 반영) → 없으면 code(AI 판정)
#      => 검토 대기 · 승인 대기 중이면 provisional_grade(잠정 등급)와 비교해 더 높은 쪽 (과소 분류 방지)
#   3) 외부 AI 전송 허용 = 결과가 있고 · 성공이고 · 검토 대기가 아니고 · 등급이 AI_ALLOWED_GRADES 안 (모르면 막음)
#   4) 최신 결과가 실패면 status=error · ai_allowed=false.
#      => 직전 성공 등급은 last_success_grade 로 '참고만' 준다 (허용 판단에는 쓰지 않음 — 사용자 결정 2026-12-17)
#----------------------------------------------------------------------
# 호출 예시
# from src.server.grades import normalize_doc_ids, build_grade_entry, merge_grades_settings
# grades_settings = merge_grades_settings(settings)
# doc_ids, error_message = normalize_doc_ids(raw_ids=['D1', 'D1', ' D2 '], max_ids=500, max_id_length=256)
# => doc_ids = ['D1', 'D2'], error_message = ''
# entry = build_grade_entry(doc_id='D1', row=row, last_success_row=None, grades_settings=grades_settings)
# => {'doc_id': 'D1', 'status': 'found', 'grade': 'O', ..., 'ai_allowed': True, 'ai_reason': 'grade_o'}
#----------------------------------------------------------------------

import copy
from typing import Optional, Tuple

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
# 조회 항목 상태
STATUS_FOUND = "found"           # 최신 결과가 성공
STATUS_NOT_FOUND = "not_found"   # 이 doc_id 로 저장된 결과가 없음
STATUS_ERROR = "error"           # 최신 결과가 분류 실패

# 외부 AI 전송 허용 사유 코드
REASON_GRADE_ALLOWED = "grade_o"          # 허용 등급(기본 O) 이고 확정 → 허용
REASON_GRADE_NOT_ALLOWED = "grade_not_o"  # 허용 등급이 아님(S · C) → 거부
REASON_REVIEW_PENDING = "review_pending"  # 검토 대기 · 승인 대기 → 거부
REASON_NOT_CLASSIFIED = "not_classified"  # 결과 없음 → 거부 (모르면 막음)
REASON_CLASSIFY_FAILED = "classify_failed"  # 최신 결과가 실패 → 거부

# 검토가 끝나지 않은 상태 (MD-003 review_status 값)
PENDING_REVIEW_STATUSES = ["needs_review", "pending_approval"]

# 등급 높낮이 (C 가 가장 높음) — 잠정 등급과 비교할 때 씀
GRADE_RANK = {"O": 1, "S": 2, "C": 3}

# 등급 출처 : 업무 상속을 쓰지 않은 결과는 grade_source 컬럼이 비어 있음 → 내용 판정(content)으로 돌려줌
GRADE_SOURCE_CONTENT = "content"
GRADE_SOURCE_MANUAL = "manual"

# GRADES_API 기본값 (settings.yaml 에 절이 없거나 키가 빠졌을 때)
DEFAULT_GRADES_SETTINGS = {
    "ENABLED": True,                     # 조회 API 켬
    "MAX_IDS": 500,                      # 한 요청의 최대 문서 ID 수
    "MAX_ID_LENGTH": 256,                # 문서 ID 한 개의 최대 글자 수
    "AI_ALLOWED_GRADES": ["O"],          # 외부 AI 전송 허용 등급
    "BLOCK_WHEN_REVIEW_PENDING": True,   # 검토 대기면 허용 등급이어도 거부
}


#------------------------------------------------------------------
# settings.yaml 의 GRADES_API 절을 기본값과 합친다.
# -in : settings:dict = settings.yaml 전체 dict
# -out: grades_settings:dict = DEFAULT_GRADES_SETTINGS 에 설정값을 덮은 dict
#------------------------------------------------------------------
def merge_grades_settings(settings:dict) -> dict:
    grades_settings = copy.deepcopy(DEFAULT_GRADES_SETTINGS)
    if not settings:
        return grades_settings

    # GRADES_API 절이 없거나 null 이면 기본값 그대로
    user_settings = settings.get("GRADES_API") or {}
    for key, value in user_settings.items():
        grades_settings[key] = value
    return grades_settings


#------------------------------------------------------------------
# 요청으로 받은 문서 ID 목록을 정리하고 검사한다.
# => 앞뒤 공백 제거, 빈 값은 버림, 중복은 처음 나온 것 하나만 (요청 순서 유지)
# -in : raw_ids:list = ['D1', ' D2', '', 'D1']
# -in : max_ids:int = 한 요청의 최대 ID 수 (예: 500)
# -in : max_id_length:int = ID 한 개의 최대 글자 수 (예: 256)
# -out: doc_ids:list = 정리된 ID 목록 (오류면 [])
# -out: error_message:str = '' 이면 정상, 아니면 400 으로 돌려줄 한국어 메시지
#------------------------------------------------------------------
def normalize_doc_ids(raw_ids:list, max_ids:int, max_id_length:int) -> Tuple[list, str]:
    assert max_ids > 0, f'max_ids is wrong'
    assert max_id_length > 0, f'max_id_length is wrong'

    doc_ids:list = []
    seen_ids:set = set()

    # 1) 공백 제거 · 빈 값 버림 · 중복 제거
    for raw_id in raw_ids or []:
        doc_id = str(raw_id).strip()
        if doc_id == "":
            continue   # 빈 값은 무시 (쉼표가 연달아 온 경우 등)
        if doc_id in seen_ids:
            continue   # 중복은 한 번만 답함
        seen_ids.add(doc_id)
        doc_ids.append(doc_id)

    # 2) 하나도 없으면 오류
    if len(doc_ids) == 0:
        return [], "doc_ids 가 비어 있습니다. 문서 ID 를 하나 이상 넣으세요."

    # 3) 상한 초과면 요청 전체 거절 (일부만 답하면 소비 측이 빠진 ID 를 놓칠 수 있음)
    if len(doc_ids) > max_ids:
        return [], f"문서 ID 가 너무 많습니다: {len(doc_ids)}개 (한 요청 최대 {max_ids}개, GRADES_API.MAX_IDS)"

    # 4) 너무 긴 ID 거절 (남용 · 잘못된 값 방지)
    for doc_id in doc_ids:
        if len(doc_id) > max_id_length:
            return [], f"문서 ID 가 너무 깁니다: {len(doc_id)}자 (최대 {max_id_length}자, GRADES_API.MAX_ID_LENGTH)"

    return doc_ids, ""


#------------------------------------------------------------------
# 결과 행 하나의 '지금 유효 등급'을 구한다.
# => final_grade(사람 확정 · 업무 상속) → 없으면 code(AI 판정)
# => 검토 대기 · 승인 대기면 잠정 등급(provisional_grade)과 비교해 더 높은 쪽 (과소 분류 방지)
#    예) 판정 O · 잠정 S(C 위험) → S, 하향 승인 대기(final C, 요청 O) → final 인 C 그대로
# -in : row:dict = ResultStore.get_latest_by_doc_ids() 의 값 하나
# -out: grade:str = 'C' · 'S' · 'O' (알 수 없으면 None)
#------------------------------------------------------------------
def effective_grade(row:dict) -> Optional[str]:
    assert row is not None, f'row is empty'

    # 1) 기본 등급 : final_grade 가 올바른 등급이면 그것, 아니면 AI 판정 code
    grade = None
    final_grade = row.get("final_grade")
    if final_grade in GRADE_RANK:
        grade = final_grade
    elif row.get("code") in GRADE_RANK:
        grade = row.get("code")

    # 2) 검토가 끝나지 않았으면 잠정 등급과 비교
    is_pending = row.get("review_status") in PENDING_REVIEW_STATUSES
    provisional_grade = row.get("provisional_grade")
    has_provisional = provisional_grade in GRADE_RANK
    if is_pending and has_provisional:
        if grade is None:
            grade = provisional_grade
        elif GRADE_RANK[provisional_grade] > GRADE_RANK[grade]:
            grade = provisional_grade   # 잠정 등급이 더 높음 → 높은 쪽으로

    return grade


#------------------------------------------------------------------
# 외부 AI 전송 허용 여부를 판정한다. (모르면 막음)
# -in : status:str = 'found' · 'not_found' · 'error'
# -in : grade:str = 유효 등급 (없으면 None)
# -in : review_status:str = 'auto_confirmed' 등 (트리아지 전 결과는 None)
# -in : grades_settings:dict = merge_grades_settings() 결과
# -out: ai_allowed:bool = True 면 외부 AI 로 보내도 됨
# -out: ai_reason:str = 'grade_o' · 'grade_not_o' · 'review_pending' · 'not_classified' · 'classify_failed'
#------------------------------------------------------------------
def ai_gate(status:str, grade:Optional[str], review_status:Optional[str], grades_settings:dict) -> Tuple[bool, str]:
    assert status in [STATUS_FOUND, STATUS_NOT_FOUND, STATUS_ERROR], f'status is wrong'

    #-------------------------------------------------------------------
    # 결과 없음 → 거부
    if status == STATUS_NOT_FOUND:
        return False, REASON_NOT_CLASSIFIED
    #-------------------------------------------------------------------
    # 최신 결과가 실패 → 거부 (직전 성공 등급이 있어도 허용하지 않음)
    if status == STATUS_ERROR:
        return False, REASON_CLASSIFY_FAILED
    #-------------------------------------------------------------------
    # 검토 대기 · 승인 대기 → 거부 (설정으로 끌 수 있음)
    block_pending = bool(grades_settings.get("BLOCK_WHEN_REVIEW_PENDING", True))
    is_pending = review_status in PENDING_REVIEW_STATUSES
    if block_pending and is_pending:
        return False, REASON_REVIEW_PENDING
    #-------------------------------------------------------------------
    # 허용 등급인지 (등급을 모르면 거부)
    allowed_grades = grades_settings.get("AI_ALLOWED_GRADES") or []
    if grade is not None and grade in allowed_grades:
        return True, REASON_GRADE_ALLOWED
    return False, REASON_GRADE_NOT_ALLOWED


#------------------------------------------------------------------
# 문서 ID 하나의 조회 항목(GradeEntry)을 만든다.
# -in : doc_id:str = 'DOC-123'
# -in : row:dict = 이 문서의 최신 결과 행 (없으면 None)
# -in : last_success_row:dict = 최신이 실패일 때 그 전 마지막 성공 행 (없으면 None)
# -in : grades_settings:dict = merge_grades_settings() 결과
# -out: entry:dict = {doc_id, status, grade, grade_source, manual_override, review_status, confidence,
#                     policy_version, classified_at, request_id, error_code, last_success_grade,
#                     last_success_request_id, ai_allowed, ai_reason}
#------------------------------------------------------------------
def build_grade_entry(doc_id:str, row:Optional[dict], last_success_row:Optional[dict], grades_settings:dict) -> dict:
    assert doc_id, f'doc_id is empty'

    # 1) 빈 항목 (결과 없음 기준)
    entry:dict = {
        "doc_id": doc_id,
        "status": STATUS_NOT_FOUND,
        "grade": None,
        "grade_source": None,
        "manual_override": False,
        "review_status": None,
        "confidence": None,
        "policy_version": None,
        "classified_at": None,
        "request_id": None,
        "error_code": None,
        "last_success_grade": None,
        "last_success_request_id": None,
        "ai_allowed": False,
        "ai_reason": REASON_NOT_CLASSIFIED,
    }

    #==============================================================
    # 2) 결과가 있으면 최신 행의 값을 채움
    #==============================================================
    if row is not None:
        entry["request_id"] = row.get("request_id")
        entry["classified_at"] = row.get("created_at")
        entry["policy_version"] = row.get("policy_version")
        entry["review_status"] = row.get("review_status")
        entry["manual_override"] = bool(row.get("manual_override"))

        #-------------------------------------------------------------------
        if row.get("status") == "success":   # 최신 결과가 성공
            entry["status"] = STATUS_FOUND
            entry["grade"] = effective_grade(row)
            entry["confidence"] = row.get("confidence")
            # 등급 출처 : 사람 확정이면 manual, 비어 있으면 내용 판정(content), 아니면 저장값(business 등)
            if entry["manual_override"]:
                entry["grade_source"] = GRADE_SOURCE_MANUAL
            elif row.get("grade_source"):
                entry["grade_source"] = row.get("grade_source")
            else:
                entry["grade_source"] = GRADE_SOURCE_CONTENT
        #-------------------------------------------------------------------
        else:   # 최신 결과가 실패 → 등급 없음, 오류 코드와 직전 성공 등급(참고용)만
            entry["status"] = STATUS_ERROR
            entry["error_code"] = row.get("error_code")
            if last_success_row is not None:
                entry["last_success_grade"] = effective_grade(last_success_row)
                entry["last_success_request_id"] = last_success_row.get("request_id")
    #==============================================================

    # 3) 외부 AI 전송 허용 판정
    ai_allowed, ai_reason = ai_gate(status=entry["status"], grade=entry["grade"],
                                    review_status=entry["review_status"], grades_settings=grades_settings)
    entry["ai_allowed"] = ai_allowed
    entry["ai_reason"] = ai_reason
    return entry
