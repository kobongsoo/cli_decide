#----------------------------------------------------------------------
# 컨테이너(압축 · 메일) 하위 결과 합치기 — 최고 등급 승계 · noisy-OR 확률 · 근거 문장 (MD-011)
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.server.container_merge import combine_noisy_or, pick_deciding_child
# - 출처 : cli_decide/specs/MD-011-container-recursive/spec.md FR-005 · FR-005a, plan.md 결정 5
#----------------------------------------------------------------------
# 왜 이렇게 합치나:
#   => 겉 등급은 하위 항목 중 가장 높은 등급 (C > S > O). 하나라도 C 면 묶음 전체가 C 다.
#   => 겉 확률은 noisy-OR : P(C) = 1 − Π(1 − P_i(C)), P(S 이상) = 1 − Π(1 − (P_i(S) + P_i(C)))
#      항목 10개가 각각 P(C)=0.08 이면 하나하나는 MD-003 문턱(0.1) 아래지만 '그중 하나라도 C' 일 확률은 약 0.57.
#      → MD-003 트리아지(과소 분류 위험)는 이 합친 확률로 계산한다. 새로 판정하지 않는다 (logits 확률 유지).
#   => 같은 내용(sha256)의 중복 항목은 한 번만 넣는다 (같은 파일을 여러 번 세면 위험이 부풀려짐).
#   => COMBINE_MIN_P 미만 확률은 합치기에서 뺀다 (항목이 수백 개면 아주 작은 확률도 쌓여 검토가 폭증 — plan 위험과 대책).
#----------------------------------------------------------------------
# 호출 예시
# combined = combine_noisy_or(probs_list=[{"critical":0.08,"secure":0.02,"open":0.90}] * 10, min_p=0.02)
# => {"C": 0.5656, "S": 0.6513}      (S = S 이상 확률)
# probs = combined_to_probs(combined) => {"critical":0.5656, "secure":0.0857, "open":0.3487}
#----------------------------------------------------------------------

from typing import Optional

from src.server.triage import GRADE_RANK, CODE_TO_LABEL, probs_by_code

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
PROB_DIGITS = 6   # 합친 확률 반올림 자릿수


#------------------------------------------------------------------
# 하위 항목 확률들을 noisy-OR 로 합친다. (FR-005a)
# -in : probs_list:list = [{"critical":…, "secure":…, "open":…}, …] (같은 내용 중복은 이미 뺀 목록)
# -option : min_p:float = 이 확률 미만 항목은 곱에서 뺌 (default=0.0)
# -out: combined:dict = {"C": P(하나라도 C), "S": P(하나라도 S 이상)} — 항목이 없으면 둘 다 0.0
#------------------------------------------------------------------
def combine_noisy_or(probs_list:list, min_p:float=0.0) -> dict:
    not_c_product:float = 1.0        # Π(1 − P_i(C))
    not_s_plus_product:float = 1.0   # Π(1 − P_i(S 이상))

    for probs in probs_list:
        by_code = probs_by_code(probs)
        c_prob = by_code["C"]
        s_plus_prob = by_code["S"] + by_code["C"]   # S 이상 = S + C

        if c_prob >= min_p:
            not_c_product *= (1.0 - c_prob)
        if s_plus_prob >= min_p:
            not_s_plus_product *= (1.0 - s_plus_prob)

    combined_c = 1.0 - not_c_product
    combined_s_plus = 1.0 - not_s_plus_product
    # min_p 로 뺀 항목 때문에 순서가 뒤집히는 것을 막음 (S 이상 확률은 C 확률보다 작을 수 없음)
    if combined_s_plus < combined_c:
        combined_s_plus = combined_c

    return {"C": round(combined_c, PROB_DIGITS), "S": round(combined_s_plus, PROB_DIGITS)}


#------------------------------------------------------------------
# noisy-OR 결과를 세 등급 확률(합 1)로 바꾼다. (ClassifyResult.probs · 트리아지 입력)
# -in : combined:dict = {"C":0.57, "S":0.65}
# -out: probs:dict = {"critical":0.57, "secure":0.08, "open":0.35}
#------------------------------------------------------------------
def combined_to_probs(combined:dict) -> dict:
    c_prob = float(combined.get("C", 0.0))
    s_plus_prob = float(combined.get("S", 0.0))
    secure_prob = max(s_plus_prob - c_prob, 0.0)
    open_prob = max(1.0 - s_plus_prob, 0.0)
    return {"critical": round(c_prob, PROB_DIGITS), "secure": round(secure_prob, PROB_DIGITS),
            "open": round(open_prob, PROB_DIGITS)}


#------------------------------------------------------------------
# 겉 등급을 정할 '결정 항목' 을 고른다. => 등급이 가장 높은 항목, 같으면 그 등급 확률이 큰 항목, 그래도 같으면 앞 항목
#   => 중복(dedup_of 가 있는) 항목은 원본과 결과가 같으므로 원본만 후보로 본다.
# -in : children:list = 하위 결과 목록 (status='success' 인 것만 후보)
# -out: deciding_child:dict 또는 None (성공한 항목이 없으면)
#------------------------------------------------------------------
def pick_deciding_child(children:list) -> Optional[dict]:
    deciding_child = None
    best_key = None
    for child in children:
        is_candidate = child.get("status") == "success" and not child.get("dedup_of")
        if not is_candidate:
            continue
        code = child.get("code", "O")
        label = CODE_TO_LABEL.get(code, "open")
        grade_prob = float((child.get("probs") or {}).get(label, 0.0))
        child_key = (GRADE_RANK.get(code, 0), grade_prob)
        if best_key is None or child_key > best_key:   # 튜플 비교 : 등급 먼저, 같으면 확률
            best_key = child_key
            deciding_child = child
    return deciding_child


#------------------------------------------------------------------
# 승계 근거 한 줄을 만든다. (수용 시나리오 1 : "하위 항목 photo.jpg(C, 2호)로 승계")
# -in : deciding_child:dict = 결정 항목
# -in : container_label:str = '압축파일' | '메일'
# -out: primary_reason:str
#------------------------------------------------------------------
def build_inherit_reason(deciding_child:dict, container_label:str) -> str:
    code = deciding_child.get("code", "O")
    item_text = deciding_child.get("estimated_item") or ""
    if item_text:
        grade_text = f"{code}, {item_text}호"
    elif code == "O":
        grade_text = "O"
    else:
        grade_text = f"{code}, {deciding_child.get('policy_item', '')}호"
    child_reason = deciding_child.get("primary_reason") or ""
    reason = f"하위 항목 {deciding_child.get('path_in_container', '')}({grade_text})로 승계 — {container_label} 최고 등급"
    if child_reason:
        reason += f" | {child_reason}"
    return reason


#------------------------------------------------------------------
# 근거 상세(detail)를 만든다. (항목 수 · 합친 확률 · 항목별 등급 · 건너뛴 이유 · 경고 · 검토 항목)
# -in : container_info:dict = result.container (아래 키를 씀)
# -in : children:list = 하위 결과 목록
# -in : combined:dict = {"C":…, "S":…}
# -out: detail:str
#------------------------------------------------------------------
def build_container_detail(container_info:dict, children:list, combined:dict) -> str:
    parts:list = []

    # 1) 항목 수 요약
    parts.append(f"{container_info.get('container_type', '')} 항목 {container_info.get('items_listed', 0)}건 — "
                 f"분류 {container_info.get('classified_count', 0)} · 중복 재사용 {container_info.get('dedup_count', 0)} · "
                 f"건너뜀 {container_info.get('skipped_count', 0)} · 암호 {container_info.get('encrypted_count', 0)} · "
                 f"오류 {container_info.get('error_count', 0)}")

    # 2) 합친 확률
    parts.append(f"겉 확률(noisy-OR) P(C)={combined.get('C', 0.0):.3f} · P(S 이상)={combined.get('S', 0.0):.3f}")

    # 3) 항목별 등급 (앞 20개까지만 — 근거가 너무 길어지지 않게)
    graded_texts:list = []
    for child in children:
        if child.get("status") == "success":
            graded_texts.append(f"{child.get('path_in_container', '')}({child.get('code', '')})")
    if graded_texts:
        shown_texts = graded_texts[:20]
        more_text = ""
        if len(graded_texts) > 20:
            more_text = f" 외 {len(graded_texts) - 20}건"
        parts.append("항목별: " + ", ".join(shown_texts) + more_text)

    # 4) 못 본 내용 · 경고 · 확장자 불일치 · 검토 항목
    skipped_counts = container_info.get("skipped_reasons") or {}
    if skipped_counts:
        skipped_texts:list = []
        for reason, count in skipped_counts.items():
            skipped_texts.append(f"{reason} {count}")
        parts.append("건너뛴 이유: " + ", ".join(skipped_texts))
    if container_info.get("partial"):
        parts.append("일부 항목을 상한(깊이 · 개수 · 총량 · 압축비) 또는 안전 검사로 보지 못함 → 자동 확정하지 않음")
    for warning in (container_info.get("warnings") or [])[:5]:
        parts.append(f"경고: {warning}")
    for note in container_info.get("notes") or []:
        parts.append(note)
    review_children = container_info.get("review_children") or []
    if review_children:
        review_texts:list = []
        for review_child in review_children:
            review_texts.append(f"{review_child.get('path_in_container', '')}({review_child.get('review_reason', '')})")
        parts.append("검토 필요 하위 항목: " + ", ".join(review_texts))

    return " | ".join(parts)
