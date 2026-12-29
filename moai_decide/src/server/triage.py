#----------------------------------------------------------------------
# 확률 기반 트리아지 · 검토 전이 규칙 (MD-003)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.server.triage import decide_review_status, validate_review_action
# - 출처 : cli_decide/specs/MD-003-triage-review/spec.md (US1 판정 규칙 · US2 검토 · US4 표본 점검)
#----------------------------------------------------------------------
# 왜 이렇게 판정하나:
#   => 오분류 위험은 방향이 다르다. 실제 S·O 를 C 로 (과잉 분류) 판정하면 불편할 뿐이지만,
#      실제 C 를 S·O 로 (과소 분류) 판정하면 유출로 이어진다.
#   => 그래서 '판정 등급보다 높은 등급일 확률(상향 위험)'이 문턱을 넘을 때 사람에게 보낸다.
#      확신 높은 C 는 틀려도 과잉 쪽이라 자동 확정한다 (검토 목록을 쓸데없이 채우지 않게).
#   => 이 모듈은 확률(probs)을 읽기만 하고 판정 등급은 바꾸지 않는다.
#----------------------------------------------------------------------
# 호출 예시
# from src.server.triage import decide_review_status
# review = decide_review_status(code="S", probs={"critical":0.15,"secure":0.80,"open":0.05},
#                               request_id="abc", triage_settings=settings["TRIAGE"])
# => {"review_status":"needs_review", "review_reason":"underclass_risk_c", "provisional_grade":"C"}
#----------------------------------------------------------------------

import hashlib
from typing import Optional, Tuple

# 전역 변수들 선언
#----------------------------------------------------------------------
# 검토 상태
REVIEW_AUTO_CONFIRMED = "auto_confirmed"     # 자동 확정 (사람이 안 봐도 됨)
REVIEW_NEEDS_REVIEW = "needs_review"         # 사람 검토 필요
REVIEW_REVIEWED = "reviewed"                 # 사람이 확인 · 변경함 (최종)
REVIEW_PENDING_APPROVAL = "pending_approval" # 하향 변경을 승인자가 승인하기를 기다림
REVIEW_STATUSES = [REVIEW_AUTO_CONFIRMED, REVIEW_NEEDS_REVIEW, REVIEW_REVIEWED, REVIEW_PENDING_APPROVAL]

# 검토 사유 (US1 규칙 순서) — 목록 순서 = 위험한 것부터 (GET /results 정렬에 씀)
REASON_UNDERCLASS_C = "underclass_risk_c"       # S·O 판정인데 C 일 가능성이 문턱 이상
REASON_UNDERCLASS_S = "underclass_risk_s"       # O 판정인데 S 이상일 가능성이 문턱 이상
REASON_ALWAYS_REVIEW = "always_review_grade"    # 기관 규정으로 이 등급은 늘 검토
REASON_LOW_CONFIDENCE = "low_confidence"        # 최고 확률이 문턱 아래
REASON_LOW_MARGIN = "low_margin"                # 1 · 2위 확률 차가 작음
REASON_SAMPLE_AUDIT = "sample_audit"            # 자동 확정 대상 중 표본으로 뽑힘
REASON_OVERRIDE_KEPT = "manual_override_kept"   # 같은 문서를 사람이 이미 확정해 그 등급을 유지함 (US3)
# [bong][2026-12-16] MD-005 : AI 가 추정한 업무의 기본등급 때문에 최종 등급이 내용 판정보다 올라감 (과잉 분류 확인용)
REASON_INFERRED_RAISE = "inferred_business_raise"
# [bong][2026-12-18] MD-021 : 사용자 정의 탐지기 기본 등급 때문에 최종 등급이 내용 판정보다 올라감 (DETECTORS.APPLY_GRADE, 과잉 분류 확인용)
REASON_DETECTOR_RAISE = "detector_raise"
# [bong][2026-12-18] MD-022 : 이미지 유형 예시(few-shot) 기본 등급 때문에 최종 등급이 내용 판정보다 올라감 (FEWSHOT.RAISE_GRADE, 과잉 분류 확인용)
REASON_FEWSHOT_RAISE = "fewshot_raise"
# [bong][2026-12-22] MD-027 : 등록한 기밀 원본과 많이 겹쳐 최종 등급이 내용 판정보다 올라감 (모든 상향을 사람이 확인)
REASON_FINGERPRINT_RAISE = "fingerprint_raise"
# [bong][2026-12-16] MD-008 : DWG 저해상도 미리보기로 판정 — 표식을 놓치기 쉬움 (과소 분류 위험)
REASON_LOW_RES_PREVIEW = "low_resolution_preview"
# [bong][2026-12-16] MD-010 : CAD 표시(대외비 · ITAR 등)가 가리키는 등급이 최종 등급보다 높음 — 표시만으로 올리지 않은 결과 (과소 분류 위험)
REASON_MARKING_NOT_SUPPORTED = "marking_not_supported"
# [bong][2026-12-16] MD-011 : 컨테이너(압축 · 메일) 안 일부를 못 봄(깊이 · 개수 · 총량 · 압축비 상한, 경로 탈출) / 암호로 못 봄
#   => 못 본 내용을 O 로 자동 확정하지 않는다 (과소 분류 위험 원칙, spec FR-005b)
REASON_CONTAINER_PARTIAL = "container_partial"
REASON_CONTAINER_ENCRYPTED = "container_encrypted"
# [bong][2026-12-17] MD-016 : 매칭된 기관 세부항목의 기본 등급(DEFAULT_GRADE)이 판정 등급과 다름 (등급은 바꾸지 않음, 검토 신호만)
REASON_AGENCY_CRITERIA_MISMATCH = "agency_criteria_mismatch"
# [bong][2026-12-17] MD-017 : 음성 STT 상한으로 앞부분만 들음 — 뒤를 모르므로 과소 분류 위험보다 먼저 본다
REASON_AUDIO_TRUNCATED = "audio_truncated"
# [bong][2026-12-17] MD-017 : 말소리 없음 · 전사가 너무 짧음 — 판정할 대사가 없어 O 로 두되 사람이 확인 (STT 가 놓친 민감 녹음일 수 있음)
REASON_NO_SPEECH = "no_speech"
# [bong][2026-12-21] MD-023 : 문서유형 기본 등급 힌트 ≠ 최종 등급 (등급은 바꾸지 않음, DOC_TYPE.HINT_TO_REVIEW 일 때만 — 판정은 src/classifier/doc_type.py)
REASON_DOC_TYPE_HINT_CONFLICT = "doc_type_hint_conflict"
# [bong][2026-12-22] MD-026 : 긴 문서를 구간 · 쪽 상한까지만 봄 — 뒤쪽 글을 못 본 채 낮은 등급이 나온 결과
REASON_DOC_CHUNKS_TRUNCATED = "doc_chunks_truncated"
# [bong][2026-12-22] MD-013 : 군집 대표 확정 등급을 전파받음 (needs_review 이면 군집 표본 점검 대상 — 판정은 src/server/cluster.py)
REASON_CLUSTER_PROPAGATED = "cluster_propagated"
# [bong][2026-12-24] MD-034 : 이미 공표한 원문과 많이 겹치는 S — O 로 낮출 만한지 사람이 확인 (과잉 분류 쪽이라 위험 사유들보다 뒤)
REASON_PUBLIC_MATCH = "public_match"
# [bong][2026-12-28] MD-039 : 파일에 이미 붙은 라벨(MS 보안 라벨 · 이전 Moai 라벨)의 등급 ≠ 최종 등급 (등급은 바꾸지 않음 — 읽기는 src/label/reader.py)
REASON_LABEL_MISMATCH = "label_mismatch"
# [bong][2026-12-29] MD-041 : 문서 머리말 · 꼬리말 등의 등급 표시('대외비')가 최종 등급보다 높음(over) · 낮음(under). 등급은 바꾸지 않음
REASON_MARKING_MISMATCH_OVER = "marking_mismatch_over"
REASON_MARKING_MISMATCH_UNDER = "marking_mismatch_under"
# [bong][2026-12-29] MD-044 : 비밀번호 · 접근 키 같은 비밀값이 들어 있음
REASON_SECRET_DETECTED = "secret_detected"
# [bong][2026-12-29] MD-043 : 이 저장소에 둘 수 있는 등급보다 높음
REASON_ZONE_VIOLATION = "zone_violation"
REVIEW_REASONS_BY_RISK = [REASON_UNDERCLASS_C, REASON_UNDERCLASS_S, REASON_MARKING_NOT_SUPPORTED,   # [bong][2026-12-16] MD-010
                          REASON_SECRET_DETECTED,                                                    # [bong][2026-12-29] MD-044
                          REASON_ZONE_VIOLATION,                                                     # [bong][2026-12-29] MD-043
                          REASON_MARKING_MISMATCH_OVER, REASON_MARKING_MISMATCH_UNDER,               # [bong][2026-12-29] MD-041
                          REASON_LABEL_MISMATCH,                                                     # [bong][2026-12-28] MD-039
                          REASON_CONTAINER_ENCRYPTED, REASON_CONTAINER_PARTIAL,                      # [bong][2026-12-16] MD-011
                          REASON_AUDIO_TRUNCATED,                                                    # [bong][2026-12-17] MD-017
                          REASON_ALWAYS_REVIEW, REASON_LOW_RES_PREVIEW,
                          REASON_NO_SPEECH,                                                          # [bong][2026-12-17] MD-017
                          REASON_INFERRED_RAISE,
                          REASON_DETECTOR_RAISE,                                                     # [bong][2026-12-18] MD-021
                          REASON_FINGERPRINT_RAISE,                                                  # [bong][2026-12-22] MD-027
                          REASON_FEWSHOT_RAISE,                                                      # [bong][2026-12-18] MD-022
                          REASON_AGENCY_CRITERIA_MISMATCH,                                            # [bong][2026-12-17] MD-016
                          REASON_DOC_TYPE_HINT_CONFLICT,                                              # [bong][2026-12-21] MD-023
                          REASON_DOC_CHUNKS_TRUNCATED,                                                # [bong][2026-12-22] MD-026
                          REASON_PUBLIC_MATCH,                                                        # [bong][2026-12-24] MD-034
                          REASON_LOW_CONFIDENCE, REASON_LOW_MARGIN,
                          REASON_CLUSTER_PROPAGATED,                                                  # [bong][2026-12-22] MD-013
                          REASON_SAMPLE_AUDIT, REASON_OVERRIDE_KEPT]

# 등급 순서 : 클수록 높은 등급 (C > S > O, 기존 경계 규칙과 같음)
GRADE_RANK = {"O": 0, "S": 1, "C": 2}
CODE_TO_LABEL = {"C": "critical", "S": "secure", "O": "open"}
LABEL_TO_CODE = {"critical": "C", "secure": "S", "open": "O"}

# 표본 선택 : sha256 앞 8자리(16진수) = 32비트 정수 → 2^32 로 나누면 0~1 사이 값
SAMPLE_HASH_HEX_DIGITS = 8
SAMPLE_HASH_RANGE = 2 ** 32

# 설정이 빠졌을 때 쓰는 기본값 (settings.yaml TRIAGE 와 같게)
DEFAULT_TRIAGE_SETTINGS = {
    "ENABLED": True,
    "AUTO_CONFIRM_THRESHOLD": 0.9,
    "MIN_MARGIN": 0.2,
    "C_RISK_THRESHOLD": 0.1,
    "S_RISK_THRESHOLD": 0.2,
    "LOW_CONFIDENCE_SKIP_GRADES": ["C"],
    "ALWAYS_REVIEW_GRADES": [],
    "SAMPLE_RATE": 0.05,
    "SAMPLE_RATES": {},
    "DOWNGRADE_NEEDS_APPROVAL": True,
    "REVIEW_INFERRED_RAISE": True,   # [bong][2026-12-16] MD-005 : AI 추정 업무로 올라간 결과를 검토 목록에
    "REVIEW_DETECTOR_RAISE": True,   # [bong][2026-12-18] MD-021 : 탐지기 기본 등급으로 올라간 결과를 검토 목록에 (detector_raise)
    "REVIEW_FEWSHOT_RAISE": True,    # [bong][2026-12-18] MD-022 : 이미지 유형 예시 기본 등급으로 올라간 결과를 검토 목록에 (fewshot_raise)
    "REVIEW_FINGERPRINT_RAISE": True,   # [bong][2026-12-22] MD-027 : 원본 지문 일치로 올라간 결과를 검토 목록에 (fingerprint_raise)
    "REVIEW_MARKING_NOT_SUPPORTED": True,   # [bong][2026-12-16] MD-010 : CAD 표시 등급 > 최종 등급이면 검토 목록에
    "REVIEW_NO_SPEECH": True,               # [bong][2026-12-17] MD-017 : 말소리 없음 음성(O)을 검토 목록에
    "REVIEW_AUDIO_TRUNCATED": True,         # [bong][2026-12-17] MD-017 : STT 상한으로 잘린 음성을 검토 목록에
}


#------------------------------------------------------------------
# 설정 dict 에 빠진 키를 기본값으로 채운 새 dict 를 돌려준다.
# -in : triage_settings:dict = settings.yaml 의 TRIAGE 섹션 (None 이어도 됨)
# -out: merged:dict = 모든 키가 있는 설정
#------------------------------------------------------------------
def merge_triage_settings(triage_settings:Optional[dict]) -> dict:
    merged:dict = dict(DEFAULT_TRIAGE_SETTINGS)
    if triage_settings:
        for key, value in triage_settings.items():
            if value is not None:
                merged[key] = value
    return merged


#------------------------------------------------------------------
# 등급 코드 두 개 중 더 높은 등급을 돌려준다. ('S','C' → 'C')
#------------------------------------------------------------------
def higher_grade(grade_a:str, grade_b:str) -> str:
    if GRADE_RANK.get(grade_b, -1) > GRADE_RANK.get(grade_a, -1):
        return grade_b
    return grade_a


#------------------------------------------------------------------
# 확률 dict 를 C/S/O 코드 기준 숫자로 정리한다. (빠진 등급은 0.0)
# -in : probs:dict = {"critical":0.15, "secure":0.80, "open":0.05}
# -out: by_code:dict = {"C":0.15, "S":0.80, "O":0.05}
#------------------------------------------------------------------
def probs_by_code(probs:dict) -> dict:
    by_code:dict = {}
    for code, label in CODE_TO_LABEL.items():
        raw_value = 0.0
        if probs:
            raw_value = probs.get(label, 0.0)
        try:
            by_code[code] = float(raw_value)
        except (TypeError, ValueError):
            by_code[code] = 0.0   # 숫자가 아니면 0 으로 봄
    return by_code


#------------------------------------------------------------------
# 표본 점검 대상인지 request_id 해시로 정한다. => 난수 상태가 없어 같은 request_id 면 늘 같은 답 (US4 재현성)
# -in : request_id:str = 'da0cd5a8-…'
# -in : rate:float = 0.05 (0 이면 절대 안 뽑음, 1 이면 전부 뽑음)
# -out: sampled:bool = True 면 표본
#------------------------------------------------------------------
def is_sampled(request_id:str, rate:float) -> bool:
    assert request_id, f'request_id is empty'

    if rate <= 0:
        return False

    digest_hex = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
    head_value = int(digest_hex[:SAMPLE_HASH_HEX_DIGITS], 16)   # 0 ~ 2^32-1
    position = head_value / SAMPLE_HASH_RANGE                     # 0 이상 1 미만
    return position < rate


#------------------------------------------------------------------
# 판정 등급의 표본 비율 : SAMPLE_RATES 에 그 등급 값이 있으면 그 값, 없으면 SAMPLE_RATE
# -in : code:str = 'S'
# -in : triage_settings:dict = 기본값이 채워진 TRIAGE 설정
# -out: rate:float = 0.05
#------------------------------------------------------------------
def sample_rate_for(code:str, triage_settings:dict) -> float:
    rate = float(triage_settings.get("SAMPLE_RATE", 0.0) or 0.0)
    per_grade_rates = triage_settings.get("SAMPLE_RATES") or {}
    if code in per_grade_rates:
        rate = float(per_grade_rates[code])
    return rate


#------------------------------------------------------------------
# 상향 위험 등급 : 판정보다 높은 등급일 가능성이 문턱 이상이면 그 등급, 아니면 None
#   => 규칙 3 (S·O 판정인데 P(C) ≥ C_RISK_THRESHOLD → C)
#   => 규칙 4 (O 판정인데 P(S)+P(C) ≥ S_RISK_THRESHOLD → S)
# -in : code:str = 판정 등급 'S'
# -in : by_code:dict = {"C":0.15,"S":0.80,"O":0.05}
# -in : triage_settings:dict = 기본값이 채워진 TRIAGE 설정
# -out: risk_grade:str|None = 'C' · 'S' · None
# -out: reason:str = underclass_risk_c · underclass_risk_s · ''
#------------------------------------------------------------------
def underclass_risk(code:str, by_code:dict, triage_settings:dict) -> Tuple[Optional[str], str]:
    c_risk_threshold = float(triage_settings["C_RISK_THRESHOLD"])
    s_risk_threshold = float(triage_settings["S_RISK_THRESHOLD"])

    # 규칙 3 : 판정이 C 보다 낮은데 C 일 가능성이 큼
    is_below_c = code in ["S", "O"]
    if is_below_c and by_code["C"] >= c_risk_threshold:
        return "C", REASON_UNDERCLASS_C

    # 규칙 4 : 판정이 O 인데 S 이상일 가능성이 큼
    s_or_higher_prob = by_code["S"] + by_code["C"]
    if code == "O" and s_or_higher_prob >= s_risk_threshold:
        return "S", REASON_UNDERCLASS_S

    return None, ""


#------------------------------------------------------------------
# 분류 결과 하나의 검토 상태를 정한다. (US1 규칙을 위에서부터 차례로, 먼저 걸린 것)
#   1. (오류 결과는 부르는 쪽에서 거름)
#   2. 판정 등급이 ALWAYS_REVIEW_GRADES 안          → needs_review / always_review_grade
#   2a. [bong][2026-12-16] MD-010 CAD 표시 등급 > 최종 등급 → needs_review / marking_not_supported
#       (잠정 등급 = 표시 등급과 상향 위험 등급 중 높은 쪽)
#   2a'. [bong][2026-12-29] MD-041 문서 표시 등급 ≠ 최종 등급 → needs_review / marking_mismatch_over(표시가 높음) · under(표시가 낮음)
#   2b. [bong][2026-12-17] MD-017 음성이 STT 상한으로 잘림   → needs_review / audio_truncated (등급 · 잠정 등급은 그대로)
#   3. 판정 S·O 인데 P(C) ≥ C_RISK_THRESHOLD        → needs_review / underclass_risk_c
#   4. 판정 O 인데 P(S)+P(C) ≥ S_RISK_THRESHOLD     → needs_review / underclass_risk_s
#   4a0. [bong][2026-12-28] MD-039 파일에 이미 붙은 라벨 등급 ≠ 최종 등급 → needs_review / label_mismatch (등급 불변, 라벨이 높으면 잠정 등급만)
#   4a'. [bong][2026-12-17] MD-017 음성 말소리 없음      → needs_review / no_speech (저해상도 다음)
#   4c. [bong][2026-12-17] MD-016 기관 세부항목 기본 등급 ≠ 최종 등급 → needs_review / agency_criteria_mismatch (등급 불변)
#   4d. [bong][2026-12-22] MD-026 긴 문서를 구간 · 쪽 상한까지만 봄 (C 아님) → needs_review / doc_chunks_truncated
#   4e. [bong][2026-12-24] MD-034 공표 원문과 겹쳐 O 를 제안한 S → needs_review / public_match (등급 불변)
#   5. 판정이 LOW_CONFIDENCE_SKIP_GRADES 밖이고
#      최고 확률 < AUTO_CONFIRM_THRESHOLD            → needs_review / low_confidence
#      1·2위 차 < MIN_MARGIN                         → needs_review / low_margin
#   6. 그 밖 → auto_confirmed (표본으로 뽑히면 needs_review / sample_audit)
# -in : code:str = 판정 등급 'C' · 'S' · 'O'
# -in : probs:dict = {"critical":…, "secure":…, "open":…}
# -in : request_id:str = 표본 선택에 쓰는 요청 ID
# -in : triage_settings:dict = settings.yaml 의 TRIAGE (빠진 키는 기본값)
# -out: review:dict = {"review_status":…, "review_reason":…|None, "provisional_grade":…|None}
#       => provisional_grade(잠정 등급)는 needs_review 일 때만 : 판정 등급과 상향 위험 등급 중 높은 쪽 (FR-002a)
#------------------------------------------------------------------
def decide_review_status(code:str, probs:dict, request_id:str, triage_settings:Optional[dict]=None,
                         final_code:Optional[str]=None, inferred_raise:bool=False,
                         low_resolution:bool=False, marking_grade:Optional[str]=None,
                         criteria_grade:Optional[str]=None,
                         audio_truncated:bool=False, no_speech:bool=False, detector_raise:bool=False,
                         fewshot_raise:bool=False, doc_chunks_truncated:bool=False,
                         fingerprint_raise:bool=False, public_suggested:bool=False,
                         label_grade:Optional[str]=None, text_marking_grade:Optional[str]=None,
                         secret_grade:Optional[str]=None) -> dict:
    # [bong][2026-12-29] MD-044 : secret_grade 인자 — 찾은 비밀값의 가장 높은 등급 (없으면 None). 끄려면 TRIAGE.REVIEW_SECRET_DETECTED: false
    # [bong][2026-12-29] MD-041 : text_marking_grade 인자 — 문서에 적힌 등급 표시 중 가장 높은 등급 (꺼져 있거나 표시가 없으면 None = 견주지 않음)
    #   => 끄려면 TRIAGE.REVIEW_MARKING_MISMATCH: false (기본값 표에는 넣지 않음 — 넣으면 기능을 안 켜도 triage 지문이 바뀜)
    # [bong][2026-12-28] MD-039 : label_grade 인자 — 파일에 이미 붙은 라벨 중 가장 높은 등급 (기능이 꺼져 있거나 견줄 라벨이 없으면 None)
    #   => 끄려면 TRIAGE.REVIEW_LABEL_MISMATCH: false (기본값 표에는 넣지 않음 — 넣으면 기능을 안 켜도 triage 지문이 바뀜)
    # [bong][2026-12-24] MD-034 : public_suggested 인자 — 공표 원문과 겹쳐 O 를 제안했는지 (끄려면 TRIAGE.REVIEW_PUBLIC_MATCH: false)
    #   => 기본값 표에는 넣지 않음 (MD-026 과 같은 이유 : 넣으면 기능을 안 켜도 triage 지문이 바뀜)
    # [bong][2026-12-22] MD-026 : doc_chunks_truncated 인자 — 긴 문서를 상한까지만 보고 판정했는지 (구간 판정이 꺼져 있으면 늘 False)
    #   => 뒤쪽에 더 높은 등급이 있을 수 있으므로 검토로. 이미 C 면 더 높은 등급이 없어 보내지 않음
    #   => 끄려면 TRIAGE.REVIEW_DOC_CHUNKS_TRUNCATED: false (기본값 표에는 넣지 않음 — 넣으면 기능을 안 켜도 triage 지문이 바뀜)
    # [bong][2026-12-22] MD-027 : fingerprint_raise 인자 — 등록한 원본 지문과 일치해 최종 등급이 올라갔는지 (TRIAGE.REVIEW_FINGERPRINT_RAISE, 기본 켬)
    # [bong][2026-12-18] MD-022 : fewshot_raise 인자 — 이미지 유형 예시 기본 등급으로 최종 등급이 올라갔는지
    #   => 탐지기 상향(규칙 4b')과 같은 자리 · 같은 뜻 : 과잉 분류일 수 있으니 사람이 확인 (TRIAGE.REVIEW_FEWSHOT_RAISE, 기본 켬)
    # [bong][2026-12-18] MD-021 : detector_raise 인자 — 사용자 정의 탐지기 기본 등급으로 최종 등급이 올라갔는지
    #   => 업무 AI 추정 상향(규칙 4b)과 같은 자리 · 같은 뜻 : 과잉 분류일 수 있으니 사람이 확인 (TRIAGE.REVIEW_DETECTOR_RAISE, 기본 켬)
    # [bong][2026-12-17] MD-017 : audio_truncated · no_speech 인자 — 음성 결과의 잘림 · 말소리 없음 (음성이 아니면 늘 False)
    #   => 잘림은 들은 부분이 낮게 나와도 뒤를 모르므로 과소 분류 위험(규칙 3 · 4)보다 먼저 본다 (plan 트리아지 규칙 위치)
    #   => 말소리 없음은 확률이 O 1.0 이라 다른 규칙에 걸리지 않으므로 저해상도 다음에 본다
    # [bong][2026-12-17] MD-016 : criteria_grade 인자 — 매칭된 기관 세부항목의 기본 등급 (없으면 None)
    #   => 최종 등급과 다르면 규칙 4c 로 검토 (agency_criteria_mismatch). 등급 · 잠정 등급은 바꾸지 않는다 (사용자 결정 : 검토 신호만)
    #   => 과소 분류 위험(규칙 3 · 4) · 표시 등급(2a)보다 뒤 : 확률 · 표시 근거가 더 구체적이라 그쪽 사유를 먼저 보여 줌
    # [bong][2026-12-16] MD-010 : marking_grade 인자 — CAD 표시가 가리키는 등급 (review=true 키워드만, 없으면 None)
    #   => 표시는 있는데 '표시만으로 올리지 않음' 규칙 때문에 최종 등급이 더 낮으면 과소 분류 위험이 가장 큰 경우라 사람에게 (FR-004a)
    #   => 확률 상향 위험(규칙 3 · 4)보다 먼저 본다 : 표시라는 구체적 근거가 있어 사유가 더 분명하고,
    #      잠정 등급에 표시 등급을 반영해야 하므로 (예: 판정 O · P(S)↑ · 표시 C → 잠정 C)
    # [bong][2026-12-16] MD-008 : low_resolution 인자 — DWG 저해상도 미리보기로 판정했으면 검토 (규칙 4a, 과소 분류 위험)
    # [bong][2026-12-16] MD-005 : final_code(업무 기본등급 상속 뒤 최종 등급) · inferred_raise 인자 추가
    #   => 과소 분류 위험 · 항상 검토 등급 · 표본 비율은 '최종 등급' 기준 (plan 결정 2)
    #      예) 내용 O · 업무 S → 최종 S : P(S 이상)은 이미 충족했으므로 P(C) 만 본다. 업무로 C 가 되면 상향 위험 없음.
    #   => 확신 · 여유(규칙 5)는 내용 판정에 대한 것이라, 업무가 최종을 올렸으면 보지 않는다
    #      (내용이 O 인지 S 인지 애매해도 바닥이 S 라 최종은 같음)
    assert code in GRADE_RANK, f'code is wrong: {code}'
    assert request_id, f'request_id is empty'
    if final_code is None:
        final_code = code
    assert final_code in GRADE_RANK, f'final_code is wrong: {final_code}'
    raised_by_business = GRADE_RANK[final_code] > GRADE_RANK[code]

    settings = merge_triage_settings(triage_settings)
    by_code = probs_by_code(probs)

    # 상향 위험은 사유와 상관없이 잠정 등급 계산에 쓰므로 먼저 구함 (최종 등급보다 높을 확률)
    risk_grade, risk_reason = underclass_risk(code=final_code, by_code=by_code, triage_settings=settings)
    provisional_grade = final_code
    if risk_grade is not None:
        provisional_grade = higher_grade(final_code, risk_grade)

    # [bong][2026-12-28] MD-039 : 기존 라벨이 더 높으면 어떤 사유로 검토에 가든 잠정 등급은 그 등급까지 (FR-006)
    label_differs = label_grade in GRADE_RANK and label_grade != final_code and settings.get("REVIEW_LABEL_MISMATCH", True)
    if label_differs:
        provisional_grade = higher_grade(provisional_grade, label_grade)

    # [bong][2026-12-29] MD-044 : 비밀값이 있으면 어떤 사유로 검토에 가든 잠정 등급은 비밀값 등급 이상 (FR-004)
    has_secret = secret_grade in GRADE_RANK and settings.get("REVIEW_SECRET_DETECTED", True)
    if has_secret:
        provisional_grade = higher_grade(provisional_grade, secret_grade)

    # 규칙 2 : 항상 검토하는 등급 (기본 빈 목록)
    always_review_grades = settings.get("ALWAYS_REVIEW_GRADES") or []
    if final_code in always_review_grades:
        return _needs_review(reason=REASON_ALWAYS_REVIEW, provisional_grade=provisional_grade)

    # [bong][2026-12-16] MD-010 규칙 2a : 표시 등급 > 최종 등급 (TRIAGE.REVIEW_MARKING_NOT_SUPPORTED 가 켜져 있을 때)
    marking_is_higher = marking_grade in GRADE_RANK and GRADE_RANK[marking_grade] > GRADE_RANK[final_code]
    if marking_is_higher and settings.get("REVIEW_MARKING_NOT_SUPPORTED", True):
        return _needs_review(reason=REASON_MARKING_NOT_SUPPORTED, provisional_grade=higher_grade(provisional_grade, marking_grade))

    # [bong][2026-12-29] MD-041 규칙 2a' : 문서 표시 등급 ≠ 최종 등급 (등급은 그대로, 표시가 높으면 잠정 등급만 올림)
    text_marking_differs = text_marking_grade in GRADE_RANK and text_marking_grade != final_code
    if text_marking_differs and settings.get("REVIEW_MARKING_MISMATCH", True):
        if GRADE_RANK[text_marking_grade] > GRADE_RANK[final_code]:
            return _needs_review(reason=REASON_MARKING_MISMATCH_OVER, provisional_grade=higher_grade(provisional_grade, text_marking_grade))
        return _needs_review(reason=REASON_MARKING_MISMATCH_UNDER, provisional_grade=provisional_grade)

    # [bong][2026-12-29] MD-044 규칙 2a'' : 비밀값이 있음 (확률보다 분명한 근거라 과소 분류 위험보다 먼저)
    if has_secret:
        return _needs_review(reason=REASON_SECRET_DETECTED, provisional_grade=provisional_grade)

    # [bong][2026-12-17] MD-017 규칙 2b : 음성이 STT 상한으로 잘림 (TRIAGE.REVIEW_AUDIO_TRUNCATED)
    if audio_truncated and settings.get("REVIEW_AUDIO_TRUNCATED", True):
        return _needs_review(reason=REASON_AUDIO_TRUNCATED, provisional_grade=provisional_grade)

    # 규칙 3 · 4 : 과소 분류 위험
    if risk_grade is not None:
        return _needs_review(reason=risk_reason, provisional_grade=provisional_grade)

    # [bong][2026-12-28] MD-039 규칙 4a0 : 기존 라벨 등급 ≠ 최종 등급 → 확신이 높아도 사람이 확인 (과소 분류 위험 사유가 있으면 그쪽이 먼저, US2 시나리오 4)
    if label_differs:
        return _needs_review(reason=REASON_LABEL_MISMATCH, provisional_grade=provisional_grade)

    # [bong][2026-12-16] MD-008 규칙 4a : 저해상도 미리보기 판정 → 확률이 높아도 자동 확정하지 않음 (US4 수용 4)
    if low_resolution:
        return _needs_review(reason=REASON_LOW_RES_PREVIEW, provisional_grade=provisional_grade)

    # [bong][2026-12-17] MD-017 규칙 4a' : 말소리 없음 → O 를 자동 확정하지 않음 (TRIAGE.REVIEW_NO_SPEECH)
    if no_speech and settings.get("REVIEW_NO_SPEECH", True):
        return _needs_review(reason=REASON_NO_SPEECH, provisional_grade=provisional_grade)

    # [bong][2026-12-16] MD-005 규칙 4b : AI 추정 업무로 올라감 → 사람이 확인 (과잉 분류 방향, US3 시나리오 3)
    if inferred_raise and raised_by_business and settings.get("REVIEW_INFERRED_RAISE", True):
        return _needs_review(reason=REASON_INFERRED_RAISE, provisional_grade=provisional_grade)

    # [bong][2026-12-18] MD-021 규칙 4b' : 탐지기 기본 등급으로 올라감 → 사람이 확인 (과잉 분류 방향)
    if detector_raise and raised_by_business and settings.get("REVIEW_DETECTOR_RAISE", True):
        return _needs_review(reason=REASON_DETECTOR_RAISE, provisional_grade=provisional_grade)

    # [bong][2026-12-18] MD-022 규칙 4b'' : 이미지 유형 예시 기본 등급으로 올라감 → 사람이 확인 (과잉 분류 방향)
    if fewshot_raise and raised_by_business and settings.get("REVIEW_FEWSHOT_RAISE", True):
        return _needs_review(reason=REASON_FEWSHOT_RAISE, provisional_grade=provisional_grade)

    # [bong][2026-12-22] MD-027 규칙 4b''' : 원본 지문 일치로 올라감 → 사람이 확인 (양식만 같은 문서일 수 있음)
    if fingerprint_raise and raised_by_business and settings.get("REVIEW_FINGERPRINT_RAISE", True):
        return _needs_review(reason=REASON_FINGERPRINT_RAISE, provisional_grade=provisional_grade)

    # [bong][2026-12-17] MD-016 규칙 4c : 기관 세부항목 기본 등급 ≠ 최종 등급 → 검토 (등급 불변)
    criteria_differs = criteria_grade in GRADE_RANK and criteria_grade != final_code
    if criteria_differs and settings.get("REVIEW_AGENCY_CRITERIA_MISMATCH", True):
        return _needs_review(reason=REASON_AGENCY_CRITERIA_MISMATCH, provisional_grade=provisional_grade)

    # [bong][2026-12-22] MD-026 규칙 4d : 긴 문서를 상한까지만 봄 (C 가 아니면) → 확률이 높아도 자동 확정하지 않음
    if doc_chunks_truncated and final_code != "C" and settings.get("REVIEW_DOC_CHUNKS_TRUNCATED", True):
        return _needs_review(reason=REASON_DOC_CHUNKS_TRUNCATED, provisional_grade=provisional_grade)

    # [bong][2026-12-24] MD-034 규칙 4e : 공표 원문과 겹쳐 O 를 제안한 S → 확신이 높아도 사람이 확인
    if public_suggested and final_code == "S" and settings.get("REVIEW_PUBLIC_MATCH", True):
        return _needs_review(reason=REASON_PUBLIC_MATCH, provisional_grade=provisional_grade)

    # 규칙 5 : 확신 · 여유 (C 처럼 면제된 등급은 건너뜀 — 틀려도 과잉 분류 쪽)
    skip_grades = settings.get("LOW_CONFIDENCE_SKIP_GRADES") or []
    if code not in skip_grades and not raised_by_business:
        sorted_probs = sorted(by_code.values(), reverse=True)   # 큰 확률부터
        top_prob = sorted_probs[0]
        margin = sorted_probs[0] - sorted_probs[1]               # 1위 - 2위

        if top_prob < float(settings["AUTO_CONFIRM_THRESHOLD"]):
            return _needs_review(reason=REASON_LOW_CONFIDENCE, provisional_grade=provisional_grade)
        if margin < float(settings["MIN_MARGIN"]):
            return _needs_review(reason=REASON_LOW_MARGIN, provisional_grade=provisional_grade)

    # 규칙 6 : 자동 확정 — 다만 표본으로 뽑히면 검토 목록에 (US4)
    rate = sample_rate_for(code=final_code, triage_settings=settings)   # [bong][2026-12-16] MD-005 최종 등급 기준
    if is_sampled(request_id=request_id, rate=rate):
        return _needs_review(reason=REASON_SAMPLE_AUDIT, provisional_grade=provisional_grade)

    return {"review_status": REVIEW_AUTO_CONFIRMED, "review_reason": None, "provisional_grade": None}


#------------------------------------------------------------------
# needs_review 결과 dict 를 만든다. (decide_review_status 안에서만 씀)
#------------------------------------------------------------------
def _needs_review(reason:str, provisional_grade:str) -> dict:
    return {"review_status": REVIEW_NEEDS_REVIEW, "review_reason": reason, "provisional_grade": provisional_grade}


#------------------------------------------------------------------
# 담당자 검토 요청을 검사하고 바뀔 상태를 계산한다. (POST /results/{id}/review, US2)
#   => DB 를 바꾸지 않고 '무엇으로 바뀌는지'만 돌려준다. 저장은 부르는 쪽(app.py)이 한다.
# -in : current_status:str|None = 지금 review_status (트리아지 전 결과면 None)
# -in : current_grade:str = 지금 최종 등급 (final_grade, 없으면 판정 등급)
# -in : action:str = 'confirm'(지금 등급 확정) | 'change'(등급 변경)
# -option : new_grade:str = change 일 때 바꿀 등급 'C'·'S'·'O'
# -option : reason:str = 사유 (하향이면 필수)
# -option : downgrade_needs_approval:bool = True 면 하향은 승인 대기 (default=True)
# -out: plan:dict = {"history_action", "new_status", "final_grade", "pending_grade", "manual_override"}
# -out: error:str = '' 이면 성공, 아니면 'BAD_REQUEST: …' · 'CONFLICT: …' (HTTP 400 · 409 로 바꿔 씀)
#------------------------------------------------------------------
def validate_review_action(current_status:Optional[str], current_grade:str, action:str,
                           new_grade:Optional[str]=None, reason:str="",
                           downgrade_needs_approval:bool=True) -> Tuple[dict, str]:
    plan:dict = {}

    # 1) 승인 대기 중에는 먼저 승인 · 반려해야 함 (두 사람이 동시에 다른 결정을 하지 않게)
    if current_status == REVIEW_PENDING_APPROVAL:
        return plan, "CONFLICT: 하향 변경이 승인을 기다리는 중입니다. 먼저 /approve 로 승인 또는 반려하세요."

    # 2) 지금 등급 그대로 확정
    if action == "confirm":
        if new_grade and new_grade != current_grade:
            return plan, "BAD_REQUEST: confirm 은 지금 등급을 확정합니다. 등급을 바꾸려면 action 'change' 를 쓰세요."
        plan = {"history_action": "confirm", "new_status": REVIEW_REVIEWED, "final_grade": current_grade,
                "pending_grade": None, "manual_override": True}
        return plan, ""

    # 3) 등급 변경
    if action != "change":
        return plan, f"BAD_REQUEST: action 은 confirm 또는 change 여야 합니다: {action}"
    if new_grade not in GRADE_RANK:
        return plan, f"BAD_REQUEST: change 에는 new_grade(C·S·O)가 필요합니다: {new_grade}"
    if new_grade == current_grade:
        return plan, f"BAD_REQUEST: 지금 등급({current_grade})과 같습니다. 그대로 두려면 action 'confirm' 을 쓰세요."

    is_upgrade = GRADE_RANK[new_grade] > GRADE_RANK[current_grade]

    # 3-1) 상향 : 안전한 쪽이라 바로 반영
    if is_upgrade:
        plan = {"history_action": "upgrade", "new_status": REVIEW_REVIEWED, "final_grade": new_grade,
                "pending_grade": None, "manual_override": True}
        return plan, ""

    # 3-2) 하향 : 사유 필수 (FR-004, SC-002)
    has_reason = bool(reason and reason.strip())
    if not has_reason:
        return plan, f"BAD_REQUEST: 하향 변경({current_grade}→{new_grade})에는 사유(reason)가 필요합니다."

    # 3-3) 하향 + 승인 필요 : 등급은 그대로 두고 승인 대기
    if downgrade_needs_approval:
        plan = {"history_action": "request_downgrade", "new_status": REVIEW_PENDING_APPROVAL,
                "final_grade": current_grade, "pending_grade": new_grade, "manual_override": False}
        return plan, ""

    # 3-4) 하향 + 승인 안 함 : 바로 반영
    plan = {"history_action": "downgrade", "new_status": REVIEW_REVIEWED, "final_grade": new_grade,
            "pending_grade": None, "manual_override": True}
    return plan, ""


#------------------------------------------------------------------
# 승인 · 반려 요청을 검사하고 바뀔 상태를 계산한다. (POST /results/{id}/approve)
# -in : current_status:str|None = 지금 review_status (pending_approval 이어야 함)
# -in : current_grade:str = 지금 최종 등급 (하향 전 등급)
# -in : pending_grade:str|None = 승인을 기다리는 하향 등급
# -in : approve:bool = True 승인, False 반려
# -in : approver:str = 승인자
# -in : requester:str = 하향을 요청한 사람 (같은 사람이 승인할 수 없음)
# -out: plan:dict = {"history_action", "new_status", "final_grade", "pending_grade", "manual_override"}
# -out: error:str = '' 이면 성공, 아니면 'BAD_REQUEST: …' · 'CONFLICT: …'
#------------------------------------------------------------------
def validate_approve_action(current_status:Optional[str], current_grade:str, pending_grade:Optional[str],
                            approve:bool, approver:str, requester:str) -> Tuple[dict, str]:
    plan:dict = {}

    if current_status != REVIEW_PENDING_APPROVAL or not pending_grade:
        return plan, f"CONFLICT: 승인을 기다리는 하향 변경이 없습니다 (review_status={current_status})."

    # 요청한 사람이 스스로 승인하면 승인 단계의 의미가 없음 (직무 분리)
    if approver.strip() == (requester or "").strip():
        return plan, "BAD_REQUEST: 하향을 요청한 사람은 승인할 수 없습니다. 다른 승인자가 필요합니다."

    if approve:
        plan = {"history_action": "approve", "new_status": REVIEW_REVIEWED, "final_grade": pending_grade,
                "pending_grade": None, "manual_override": True}
    else:
        # 반려 = 승인자가 지금 등급을 사람 확정으로 남김
        plan = {"history_action": "reject", "new_status": REVIEW_REVIEWED, "final_grade": current_grade,
                "pending_grade": None, "manual_override": True}
    return plan, ""


#------------------------------------------------------------------
# [bong][2026-12-16] MD-011 : 컨테이너(압축 · 메일) 결과의 검토 상태를 하위 항목 · partial · 암호까지 보고 정한다. (FR-005b)
#   후보 사유를 모두 모은 뒤 REVIEW_REASONS_BY_RISK 순서로 가장 위험한 것 하나를 review_reason 으로 쓴다.
#     ① 컨테이너 자신(합친 noisy-OR 확률)의 트리아지가 needs_review 면 그 사유
#     ② 하위 항목 중 needs_review 가 있으면 그 사유 (표본 점검 sample_audit 은 올리지 않음 — 우연히 뽑힌 것이라)
#     ③ 암호 항목이 있으면 container_encrypted   ④ partial 이면 container_partial
#   잠정 등급(provisional_grade)은 후보들의 잠정 등급과 최종 등급 중 가장 높은 등급.
#   => 하위 사유와 항목 이름은 review_reason 에 섞지 않고 review_children 으로 따로 돌려준다
#      (review_reason 은 GET /results?review_reason= 필터 · 위험 순서 정렬 키라 값이 정해진 이름이어야 함).
# -in : review:dict = decide_review_status 결과 (컨테이너 자신)
# -in : final_code:str = 컨테이너 최종 등급 'C'·'S'·'O'
# -in : child_reviews:list = [{"path_in_container":'a.jpg', "review_reason":'underclass_risk_c', "provisional_grade":'C'}, …]
#                            (needs_review 인 하위 항목만)
# -option : partial:bool = 못 본 항목이 있는지 (default=False)
# -option : encrypted:bool = 암호 항목이 있는지 (default=False)
# -out: merged:dict = {"review_status", "review_reason", "provisional_grade", "review_children":[…]}
#------------------------------------------------------------------
def merge_container_review(review:dict, final_code:str, child_reviews:list,
                           partial:bool=False, encrypted:bool=False) -> dict:
    assert isinstance(review, dict), f'review must be dict'
    assert final_code in GRADE_RANK, f'final_code is wrong: {final_code}'

    # 1) 후보 사유 모으기 [(사유, 잠정 등급)]
    candidates:list = []
    own_needs_review = review.get("review_status") == REVIEW_NEEDS_REVIEW
    if own_needs_review:
        candidates.append((review.get("review_reason"), review.get("provisional_grade") or final_code))

    review_children:list = []
    for child_review in child_reviews or []:
        child_reason = child_review.get("review_reason")
        if not child_reason or child_reason == REASON_SAMPLE_AUDIT:
            continue
        candidates.append((child_reason, child_review.get("provisional_grade") or final_code))
        review_children.append({"path_in_container": child_review.get("path_in_container", ""),
                                "review_reason": child_reason,
                                "provisional_grade": child_review.get("provisional_grade")})

    if encrypted:
        candidates.append((REASON_CONTAINER_ENCRYPTED, final_code))
    if partial:
        candidates.append((REASON_CONTAINER_PARTIAL, final_code))

    # 2) 후보가 없으면 컨테이너 자신의 결과 그대로
    if not candidates:
        merged = dict(review)
        merged["review_children"] = []
        return merged

    # 3) 가장 위험한 사유 고르기 (목록에 없는 사유는 맨 뒤)
    def reason_rank(candidate:tuple) -> int:
        reason = candidate[0]
        if reason in REVIEW_REASONS_BY_RISK:
            return REVIEW_REASONS_BY_RISK.index(reason)
        return len(REVIEW_REASONS_BY_RISK)

    sorted_candidates = sorted(candidates, key=reason_rank)
    chosen_reason = sorted_candidates[0][0]

    # 4) 잠정 등급 = 후보 잠정 등급과 최종 등급 중 가장 높은 것
    provisional_grade = final_code
    for candidate in candidates:
        if candidate[1] in GRADE_RANK:
            provisional_grade = higher_grade(provisional_grade, candidate[1])

    return {"review_status": REVIEW_NEEDS_REVIEW, "review_reason": chosen_reason,
            "provisional_grade": provisional_grade, "review_children": review_children}


#------------------------------------------------------------------
# [bong][2026-12-29] MD-043 : 망 등급 위반이면 검토로 보낸다. (등급 · 잠정 등급은 그대로)
#   => 더 위험한 사유로 이미 검토 중이면 그 사유를 남기고, 사람이 확정한 결과는 바꾸지 않는다
# -in : review:dict = decide_review_status 뒤 검토 값, zone:dict|None = zone_check.check_row 결과
# -out: review:dict (새 dict)
#------------------------------------------------------------------
def apply_zone_review(review:dict, zone:Optional[dict], triage_settings:dict) -> dict:
    is_violated = zone is not None and zone["violated"]
    if not is_violated or review.get("manual_override") or not triage_settings.get("REVIEW_ZONE_VIOLATION", True):
        return review
    reason = review.get("review_reason")
    is_waiting = review.get("review_status") == REVIEW_NEEDS_REVIEW
    if is_waiting and reason in REVIEW_REASONS_BY_RISK:
        if REVIEW_REASONS_BY_RISK.index(reason) < REVIEW_REASONS_BY_RISK.index(REASON_ZONE_VIOLATION):
            return review
    return {**review, "review_status": REVIEW_NEEDS_REVIEW, "review_reason": REASON_ZONE_VIOLATION,
            "provisional_grade": review.get("provisional_grade") or review.get("final_grade")}
