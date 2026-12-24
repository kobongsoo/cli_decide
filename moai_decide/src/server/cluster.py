#----------------------------------------------------------------------
# 유사 문서 군집 · 대표 확정 등급 전파 (MD-013)
# - 설치 : 없음 (표준 라이브러리 + FastAPI. numpy 를 쓰지 않는다)
# - 실행 : app.py 가 ClusterService 를 만들고 register_cluster_routes 로 API 를 붙임
# - 출처 : specs/MD-013-similar-doc-clusters (spec US1~US3 · FR-003~FR-009, plan 전파 규칙)
#          부호 비트로 각도 재기(SimHash) : Charikar 2002, 빠른 회전(SRHT) : Ailon & Chazelle 2006
#----------------------------------------------------------------------
# 흐름 :
#   분류 때  store_embedding : 판정에 쓴 글 → 벡터 1줄 (EMBED_ENABLED 일 때만, 글은 저장 안 함)
#   build    : 고른 결과의 벡터 → 대표 중심 군집 (대표와 유사도 ≥ 문턱인 문서만 한 군집)
#   confirm  : 구성원마다 max(확정 등급, 내용 판정) → 기존 검토 함수(app._commit_review)로 반영
#   revert   : 전파가 바꾼 것만 되돌림 (등급이 내려가면 기존 하향 승인 규칙)
#
# 지키는 것 :
#   - 등급은 기존 검증(validate_review_action) + 기존 반영(commit_fn)으로만 바꾼다. 이 파일은 결과 DB 에 쓰지 않는다.
#   - 전파로 등급이 내려가는 일은 늘 승인 대기 (TRIAGE.DOWNGRADE_NEEDS_APPROVAL 을 꺼도).
#   - 사람이 정한 결과(manual_override)는 건드리지 않는다.
#   - 전파한 결과는 '사람이 이 문서를 본 것'이 아니므로 manual_override=0 으로 둔다 (대표만 1).
#   - 개별로 봐야 할 이유가 있는 결과(잠정 등급이 더 높음 · 표시 불일치 등)는 등급만 올리고 검토 대기에 남긴다 (held).
#----------------------------------------------------------------------
# 호출 예시
# clusters = build_clusters(vectors=[array('f', …), …], threshold=0.85, min_size=5)
# => [{'center': 3, 'members': [(3, 1.0), (7, 0.97), …]}, …]   (번호는 vectors 의 자리)
#----------------------------------------------------------------------

import hashlib
import math
import operator
import os
import random
import re
import sqlite3
import threading
import time
from array import array
from typing import Callable, Optional, Tuple
from uuid import uuid4

from fastapi import Header, HTTPException  # pip install fastapi

from src.classifier.text_embedder import TextEmbedder, DEFAULT_TIMEOUT_SEC
from src.server.cluster_store import ClusterStore, read_current_rows, read_target_rows
from src.server.schemas import ClusterBuildRequest, ClusterConfirmRequest, ClusterRevertRequest
from src.server.triage import (GRADE_RANK, REASON_CLUSTER_PROPAGATED, REASON_LOW_CONFIDENCE, REASON_LOW_MARGIN,
                               REASON_UNDERCLASS_S, REVIEW_AUTO_CONFIRMED, REVIEW_NEEDS_REVIEW, REVIEW_PENDING_APPROVAL,
                               higher_grade, merge_triage_settings, validate_review_action)

# 전역 변수들 선언
#----------------------------------------------------------------------
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # moai_decide 폴더

# 설정이 빠졌을 때 쓰는 기본값 (settings.yaml CLUSTER 와 같게)
DEFAULT_CLUSTER_SETTINGS = {
    "EMBED_ENABLED": False,
    "EMBED_URL": "http://127.0.0.1:8090/v1",
    "EMBED_MODEL": "bge-m3",
    "EMBED_TIMEOUT_SEC": DEFAULT_TIMEOUT_SEC,
    "DB_PATH": "data/cluster.db",
    "SIM_THRESHOLD": 0.70,   # [bong][2026-12-22] 측정으로 0.85 → 0.70
    "MIN_SIZE": 5,
    "MIN_REPRESENTATIVES": 3,
    "SAMPLE_RATE": 0.05,
    "MAX_DOCS_PER_BUILD": 20000,
    "BLOCK_GRADES": ["C"],
}

SOURCE_CLUSTER = "cluster"            # 결과 grade_source : 군집 전파로 최종 등급이 올라감
CHILD_ID_MARK = "#"                   # 압축 · 메일 안 하위 문서의 요청 ID 는 '부모#번호' (1단계는 군집에 넣지 않음)
DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}(T.*)?$"
MAX_FILTER_LENGTH = 200               # batch_id · system_id 최대 글자 수

# 구성원 한 건에 하는 일
ACTION_RAISED = "raised"              # 최종 등급을 올림
ACTION_CONFIRMED = "confirmed"        # 등급은 같고, 확신이 낮아 검토 대기이던 것을 전파로 확인 처리
ACTION_UNCHANGED = "unchanged"        # 등급도 상태도 그대로 (결과 DB 를 건드리지 않음)
ACTION_PENDING = "pending_downgrade"  # 내려가는 제안 → 승인 대기
ACTION_MANUAL_KEPT = "manual_kept"    # 사람이 이미 정했고 제안과 같음
CONFLICT_MANUAL = "conflict_manual"                  # 사람이 이미 다른 등급으로 정함 → 그대로 둠
CONFLICT_PENDING = "conflict_pending"                # 다른 하향이 승인을 기다리는 중
CONFLICT_REPRESENTATIVE = "conflict_representative"  # 대표인데 내용 판정이 확정 등급보다 높음 → 개별 검토로
CONFLICT_CONTENT = "conflict_content_changed"        # 군집을 만든 뒤 본문이 바뀜 (또는 같은 글인지 확인 못 함)
CONFLICT_MISSING = "conflict_missing"                # 결과가 없음
CONFLICT_CHANGED = "conflict_changed"                # 반영하려는 순간 다른 검토가 먼저 들어옴
KEPT_ACTIONS = [ACTION_CONFIRMED, ACTION_UNCHANGED, ACTION_MANUAL_KEPT]

# 전파가 검토 대기를 풀어도 되는 사유 : '이 등급이 맞나'만 애매했던 것.
#   underclass_risk_s 는 잠정 등급이 S 라서, 제안이 S 이상일 때만 풀린다 (아래 잠정 등급 비교)
CLEARABLE_REASONS = [REASON_LOW_CONFIDENCE, REASON_LOW_MARGIN, REASON_UNDERCLASS_S]

# 군집 계산 상수
SIGNATURE_MIN_BITS = 1024     # 부호 비트 수 (많을수록 각도 추정이 정확. 표준편차 = sqrt(p(1-p)/비트 수))
SIGNATURE_SEED = 20261222     # 회전에 쓰는 난수 씨앗 (같은 입력이면 늘 같은 군집)
SIGNATURE_SIGMA = 4           # 후보 거르기 여유 (표준편차 몇 배) — 문턱에 딱 걸친 쌍을 놓칠 확률 약 3/100,000
SIGNATURE_EXTRA_BITS = 16     # 각도가 0 에 가까울 때 표준편차가 0 이 되는 것을 막는 여유
CHECK_CHUNK = 64              # 내적을 한 번에 재 보는 후보 수 (가까운 것부터)
SIMILARITY_EPSILON = 1e-6     # float32 반올림 여유 (같은 벡터가 0.9999999 로 나와도 1.0 문턱을 통과하게)

# 바이트(부호 비트가 맨 위) → 글자 '0' · '1' 바꿈표. 0x80 이상이면 음수
SIGN_TABLE = bytes([49 if byte_value >= 128 else 48 for byte_value in range(256)])


#------------------------------------------------------------------
# CLUSTER 설정에 빠진 키를 기본값으로 채운다.
# -in : settings:dict = settings.yaml 전체
#------------------------------------------------------------------
def merge_cluster_settings(settings:Optional[dict]) -> dict:
    merged:dict = dict(DEFAULT_CLUSTER_SETTINGS)
    section = (settings or {}).get("CLUSTER") or {}
    for key, value in section.items():
        if value is not None:
            merged[key] = value
    return merged


#######################################################################################################
# 1. 군집 계산 (순수 파이썬)
#   모든 쌍의 내적을 재면 1만 건 = 5천만 번 × 3.4µs ≈ 170초라 60초 목표(SC-004)를 못 맞춘다. 그래서 두 단계로 나눈다.
#     ① 벡터를 무작위로 돌린 뒤 차원마다 부호만 남겨 1,024비트 정수 하나로 만든다.
#        두 벡터의 각도가 θ 면 서로 다른 비트의 비율은 약 θ/π → XOR + bit_count 한 번(약 0.05µs)으로 각도를 어림한다.
#        (군집 결과가 모든 쌍을 잰 것과 같은지는 tests/test_cluster.py 가 작은 묶음으로 확인)
#     ② 어림으로 가까운 후보만 추려 '대표와의 유사도'를 정확한 내적으로 잰다. 군집에 들어가는지는 늘 ②로 정한다.
#######################################################################################################

#------------------------------------------------------------------
# 두 벡터의 내적 (크기가 1 이면 코사인 유사도)
#------------------------------------------------------------------
def dot_product(values_a, values_b) -> float:
    if hasattr(math, "sumprod"):                              # Python 3.12+
        return math.sumprod(values_a, values_b)
    return math.fsum(map(operator.mul, values_a, values_b))   # 옛 파이썬 (느리지만 같은 값)


#------------------------------------------------------------------
# 부호 비트 수 : 차원 이상인 2의 거듭제곱 (최소 1,024)
# -in : dim:int = 1024 → 1024, 1536 → 2048
#------------------------------------------------------------------
def signature_bits(dim:int) -> int:
    bits = SIGNATURE_MIN_BITS
    while bits < dim:
        bits = bits * 2
    return bits


#------------------------------------------------------------------
# 벡터 하나를 부호 비트 정수로 바꾼다.
#   ① 차원마다 무작위 ±1 을 곱하고 ② 월시-아다마르 변환(더하기 · 빼기만으로 하는 회전)을 한 뒤 ③ 부호만 남김
#   => 회전을 하는 이유 : 임베딩 차원마다 치우침이 있어 원래 부호를 그대로 쓰면 각도 어림이 틀어진다.
# -in : vector:array('f'), random_signs:list = [1.0, -1.0, …] (길이 = 비트 수)
# -out: signature:int = 비트 수만큼의 정수
#------------------------------------------------------------------
def make_signature(vector, random_signs:list) -> int:
    bits = len(random_signs)
    values:list = list(map(operator.mul, vector, random_signs))   # 짧은 쪽(벡터 길이)까지만 곱해짐
    values.extend([0.0] * (bits - len(values)))                    # 남는 자리는 0

    # 짝수 자리 · 홀수 자리의 합과 차를 이어 붙이는 일을 log2(비트 수)번 하면 전체 변환이 됨
    for _ in range(bits.bit_length() - 1):
        even_values = values[0::2]
        odd_values = values[1::2]
        values = list(map(operator.add, even_values, odd_values))
        values.extend(map(operator.sub, even_values, odd_values))

    # 부호 비트만 뽑기 : little-endian double 8바이트 중 마지막 바이트의 맨 위 비트가 부호
    packed = array("d", values)
    if array("H", [1]).tobytes() != b"\x01\x00":
        packed.byteswap()                                          # big-endian 컴퓨터
    sign_text = packed.tobytes()[7::8].translate(SIGN_TABLE)       # b'0110…'
    return int(sign_text, 2)


#------------------------------------------------------------------
# 유사도 문턱을 '서로 다른 비트 수' 한계로 바꾼다.
# -in : threshold:float = 0.85, bits:int = 1024
# -out: expected:int = 유사도가 딱 문턱일 때의 평균 비트 수 (이웃 수를 셀 때)
# -out: loose:int = 놓치지 않으려고 여유를 준 한계 (정확한 내적을 잴 후보를 고를 때)
#------------------------------------------------------------------
def hamming_limits(threshold:float, bits:int) -> Tuple[int, int]:
    different_ratio = math.acos(max(-1.0, min(1.0, threshold))) / math.pi
    expected = bits * different_ratio
    deviation = math.sqrt(bits * different_ratio * (1 - different_ratio))
    loose = expected + SIGNATURE_SIGMA * deviation + SIGNATURE_EXTRA_BITS
    return int(expected), int(loose)


#------------------------------------------------------------------
# 문서마다 이웃 수를 어림으로 센다. (모든 쌍, 쌍마다 XOR 한 번)
# -out: near_counts:list = 문턱 안쪽으로 보이는 이웃 수 (대표 고르는 순서)
# -out: loose_counts:list = 여유 한계 안 이웃 수 (이게 MIN_SIZE 에 못 미치면 대표가 될 수 없음)
#------------------------------------------------------------------
def count_neighbors(signatures:list, expected_limit:int, loose_limit:int):
    near_counts:list = [0] * len(signatures)
    loose_counts:list = [0] * len(signatures)
    for index, signature in enumerate(signatures):
        # 안쪽 루프가 5천만 번이라 컴프리헨션으로 씀 (일반 for 보다 약 2배 빠름)
        hits = [other_index for other_index, other_signature in enumerate(signatures[index + 1:], index + 1)
                if (signature ^ other_signature).bit_count() <= loose_limit]
        loose_counts[index] += len(hits)
        for other_index in hits:
            loose_counts[other_index] += 1
            if (signature ^ signatures[other_index]).bit_count() <= expected_limit:
                near_counts[index] += 1
                near_counts[other_index] += 1
    return near_counts, loose_counts


#------------------------------------------------------------------
# 대표 중심 군집을 만든다.
#   1) 이웃이 많은 문서부터 대표 후보로 보고, 아직 군집에 없는 문서 중 대표와 유사도 ≥ 문턱인 것을 모은다.
#      MIN_SIZE 이상이면 군집 (연결 요소와 달리 사슬처럼 이어져 다른 양식이 섞이지 않음)
#   2) 모든 대표가 정해지면 문서마다 유사도가 가장 높은 대표 하나로 다시 붙인다.
#   3) 그래서 MIN_SIZE 아래로 줄어든 군집은 풀고, 그 문서는 다음으로 가까운 대표에 붙이거나 낱개로 둔다.
# -in : vectors:list = [array('f'), …] 크기 1, 차원이 모두 같아야 함
# -in : threshold:float = 0.85 (0 초과 1 이하)
# -in : min_size:int = 5 (대표 포함)
# -out: clusters:list = [{'center': 번호, 'members': [(번호, 유사도), …]}] 큰 것부터, 구성원은 가까운 순(대표가 맨 앞)
#------------------------------------------------------------------
def build_clusters(vectors:list, threshold:float, min_size:int) -> list:
    assert 0 < threshold <= 1, f'threshold is wrong'
    assert min_size >= 2, f'min_size is wrong'
    if len(vectors) < min_size:
        return []

    # 1) 부호 비트 만들기
    bits = signature_bits(dim=len(vectors[0]))
    random_generator = random.Random(SIGNATURE_SEED)
    random_signs:list = [random_generator.choice([1.0, -1.0]) for _ in range(bits)]   # 차원마다 ±1
    signatures:list = [make_signature(vector=vector, random_signs=random_signs) for vector in vectors]

    # 2) 이웃 수 → 대표 후보 순서 (이웃 많은 순, 같으면 먼저 저장된 순)
    expected_limit, loose_limit = hamming_limits(threshold=threshold, bits=bits)
    near_counts, loose_counts = count_neighbors(signatures=signatures, expected_limit=expected_limit,
                                                loose_limit=loose_limit)
    candidates:list = []
    for index in range(len(vectors)):
        if loose_counts[index] + 1 >= min_size:
            candidates.append(index)
    candidates.sort(key=lambda index: (-near_counts[index], -loose_counts[index], index))

    # 3) 대표 고르기
    free_indexes:list = list(range(len(vectors)))   # 아직 군집에 없는 문서
    is_taken:list = [False] * len(vectors)
    similarity_by_center:dict = {}                  # {대표 번호: {문서 번호: 유사도}} (문턱 이상만)
    for center in candidates:
        if is_taken[center]:
            continue
        similarities = _similar_to_center(center=center, indexes=free_indexes, vectors=vectors, signatures=signatures,
                                          expected_limit=expected_limit, loose_limit=loose_limit, threshold=threshold)
        if len(similarities) < min_size:
            continue
        similarity_by_center[center] = similarities
        for index in similarities:
            is_taken[index] = True
        free_indexes = [index for index in free_indexes if not is_taken[index]]   # 남은 문서만

    # 4) 문서마다 문턱을 넘는 대표를 모두 찾음 (나중에 정해진 대표가 더 가까울 수 있음)
    all_indexes:list = list(range(len(vectors)))
    choices_by_document:dict = {}                   # {문서 번호: [(유사도, 대표 번호), …]}
    for center in similarity_by_center:
        similarities = _similar_to_center(center=center, indexes=all_indexes, vectors=vectors, signatures=signatures,
                                          expected_limit=expected_limit, loose_limit=loose_limit, threshold=threshold)
        for index, similarity in similarities.items():
            choices_by_document.setdefault(index, []).append((similarity, center))

    # 5) 가장 가까운 대표에 붙이고, 작아진 군집은 하나씩 풀면서 다시 붙임
    alive_centers:set = set(similarity_by_center)
    while True:
        members_by_center:dict = {}
        for center in alive_centers:
            members_by_center[center] = [(center, 1.0)]
        for index, choices in choices_by_document.items():
            if index in alive_centers:
                continue   # 대표는 늘 자기 군집
            best_choice = None
            for similarity, center in choices:
                if center not in alive_centers:
                    continue
                is_better = best_choice is None or (similarity, -center) > (best_choice[0], -best_choice[1])
                if is_better:
                    best_choice = (similarity, center)
            if best_choice is not None:
                members_by_center[best_choice[1]].append((index, best_choice[0]))

        small_centers:list = []
        for center, members in members_by_center.items():
            if len(members) < min_size:
                small_centers.append((len(members), center))
        if not small_centers:
            break
        alive_centers.remove(min(small_centers)[1])   # 가장 작은 것부터 하나만 풂 (나머지는 다시 세어 봄)

    # 6) 정리
    clusters:list = []
    for center, members in members_by_center.items():
        members.sort(key=lambda member: (member[0] != center, -member[1], member[0]))
        clusters.append({"center": center, "members": members})
    clusters.sort(key=lambda cluster: (-len(cluster["members"]), cluster["center"]))
    return clusters


#------------------------------------------------------------------
# 대표와 유사도가 문턱 이상인 문서를 찾는다. (비트로 거르고 내적으로 확인)
#   => 어림이 가까운 것부터 CHECK_CHUNK 개씩 재고, 평균 한계를 지났는데 한 묶음이 모두 문턱 미달이면 멈춘다.
#      모든 문서가 문턱 바로 아래로 비슷한 묶음(양식이 거의 같은 대량 문서)에서 모든 쌍을 재게 되는 것을 막는다.
# -out: similarities:dict = {문서 번호: 유사도} (대표 자신 1.0 포함)
#------------------------------------------------------------------
def _similar_to_center(center:int, indexes:list, vectors:list, signatures:list, expected_limit:int, loose_limit:int,
                       threshold:float) -> dict:
    center_signature = signatures[center]
    center_values = vectors[center].tolist()   # 목록이 array 보다 내적이 빠름

    # 1) 후보 (다른 비트 수, 번호) — 가까워 보이는 순
    distances = [(center_signature ^ signatures[index]).bit_count() for index in indexes]
    near_pairs = [(distance, index) for distance, index in zip(distances, indexes) if distance <= loose_limit]
    near_pairs.sort()

    # 2) 정확한 내적으로 확인
    similarities:dict = {center: 1.0}
    for start in range(0, len(near_pairs), CHECK_CHUNK):
        chunk = near_pairs[start:start + CHECK_CHUNK]
        hit_count:int = 0
        for _, index in chunk:
            if index == center:
                continue
            similarity = dot_product(center_values, vectors[index])
            if similarity + SIMILARITY_EPSILON >= threshold:
                similarities[index] = min(1.0, similarity)
                hit_count += 1
        is_past_expected = chunk[0][0] > expected_limit   # 이 묶음부터는 어림으로도 문턱 밖
        if hit_count == 0 and is_past_expected:
            break
    return similarities


#######################################################################################################
# 2. 전파 계산 (DB 를 바꾸지 않음)
#######################################################################################################

#------------------------------------------------------------------
# 결과의 지금 최종 등급 (없으면 내용 판정)
#------------------------------------------------------------------
def current_grade(row:dict) -> str:
    if row.get("final_grade") in GRADE_RANK:
        return row["final_grade"]
    return row["code"]


#------------------------------------------------------------------
# 되돌리기 · 비교에 쓰는 결과의 상태
#------------------------------------------------------------------
def state_of(row:dict) -> dict:
    return {"review_status": row.get("review_status"), "final_grade": row.get("final_grade"),
            "pending_grade": row.get("pending_grade"), "manual_override": bool(row.get("manual_override")),
            "review_reason": row.get("review_reason"), "provisional_grade": row.get("provisional_grade"),
            "grade_source": row.get("grade_source"), "reviewer": row.get("reviewer"),
            "reviewed_at": row.get("reviewed_at")}


#------------------------------------------------------------------
# 구성원 한 건에 무엇을 할지 정한다.
#   제안 = max(확정 등급, 내용 판정)
#   사람이 정함 → 그대로 / 제안 > 지금 → 올림 / 제안 < 지금 → 승인 대기 / 같음 → 그대로(애매해서 대기이던 것만 확인 처리)
# -in : row:dict = 지금 결과 (cluster_store.read_current_rows)
# -in : grade:str = 확정 등급 'S'
# -in : is_representative:bool = 담당자가 직접 본 대표인지
# -in : blocked_grades:list = 전파를 막는 등급 ['C'] (이 등급인 결과의 검토 대기는 풀지 않음)
# -in : reason:str = 이력에 남길 사유
# -out: decision:dict = {action, proposed, held, plan(None 이면 반영할 것 없음), set_reviewer}
#------------------------------------------------------------------
def decide_member(row:dict, grade:str, is_representative:bool, blocked_grades:list, reason:str) -> dict:
    content_grade = row["code"]
    final_grade = current_grade(row)
    status = row.get("review_status")
    proposed = higher_grade(grade, content_grade)
    decision:dict = {"action": ACTION_UNCHANGED, "proposed": proposed, "held": False, "plan": None, "set_reviewer": True}

    # 1) 사람이 이미 정한 문서는 건드리지 않음
    if row.get("manual_override"):
        decision["action"] = ACTION_MANUAL_KEPT
        if proposed != final_grade:
            decision["action"] = CONFLICT_MANUAL
        return decision

    # 2) 다른 하향이 승인을 기다리는 중
    if status == REVIEW_PENDING_APPROVAL:
        decision["action"] = CONFLICT_PENDING
        return decision

    # 3) 대표인데 내용 판정이 확정 등급보다 높음 → 모델과 담당자 생각이 다르므로 개별 검토로 정해야 함
    if is_representative and proposed != grade:
        decision["action"] = CONFLICT_REPRESENTATIVE
        return decision

    # 4) 개별 검토를 남겨 둘지 (대표는 담당자가 직접 봤으므로 해당 없음)
    is_waiting = status == REVIEW_NEEDS_REVIEW
    provisional_grade = row.get("provisional_grade")
    provisional_is_higher = GRADE_RANK.get(provisional_grade, -1) > GRADE_RANK[proposed]   # 예: S 제안인데 C 일 위험
    reason_is_clearable = row.get("review_reason") in CLEARABLE_REASONS
    must_stay = provisional_is_higher or not reason_is_clearable or proposed in blocked_grades
    held = is_waiting and must_stay and not is_representative
    decision["held"] = held

    #-------------------------------------------------------------------
    # 5) 같은 등급
    #-------------------------------------------------------------------
    if proposed == final_grade:
        if held or (not is_waiting and not is_representative):
            return decision   # 결과 DB 를 건드리지 않음
        plan, error_text = validate_review_action(current_status=status, current_grade=final_grade, action="confirm")
        assert not error_text, error_text
        decision["action"] = ACTION_CONFIRMED

    #-------------------------------------------------------------------
    # 6) 내려가는 제안 : 설정과 상관없이 늘 승인 대기 (개별 검토에 남길 것이면 제안하지 않음)
    #-------------------------------------------------------------------
    elif GRADE_RANK[proposed] < GRADE_RANK[final_grade]:
        if held:
            return decision
        plan, error_text = validate_review_action(current_status=status, current_grade=final_grade, action="change",
                                                  new_grade=proposed, reason=reason, downgrade_needs_approval=True)
        assert not error_text, error_text
        decision["action"] = ACTION_PENDING

    #-------------------------------------------------------------------
    # 7) 올림
    #-------------------------------------------------------------------
    else:
        plan, error_text = validate_review_action(current_status=status, current_grade=final_grade, action="change",
                                                  new_grade=proposed, reason=reason)
        assert not error_text, error_text
        decision["action"] = ACTION_RAISED
        if held:
            plan["new_status"] = REVIEW_NEEDS_REVIEW   # 등급은 올리되 검토 대기 · 원래 사유 · 잠정 등급은 그대로
            decision["set_reviewer"] = False
        if not is_representative:
            plan["grade_source"] = SOURCE_CLUSTER

    # 8) 전파한 결과는 사람이 직접 본 것이 아님 → manual_override 0 (뒤의 개별 검토 · 다시 전파를 막지 않음)
    if not is_representative:
        plan["manual_override"] = False
        if not held:
            plan["review_reason"] = REASON_CLUSTER_PROPAGATED
    plan["guard_not_manual"] = True   # 반영하는 순간에도 사람이 정한 것이 아니고 등급이 그대로일 때만
    decision["plan"] = plan
    return decision


#------------------------------------------------------------------
# 표본 점검 대상을 고른다. (요청 ID 해시 순서라 같은 군집이면 늘 같은 표본 → dry_run 과 실제가 같음)
# -in : request_ids:list = 표본이 될 수 있는 구성원, rate:float = 0.05
# -out: sampled:set = 올림(구성원 수 × 비율)건, 비율이 0 보다 크면 최소 1건
#------------------------------------------------------------------
def choose_samples(request_ids:list, rate:float) -> set:
    if rate <= 0 or not request_ids:
        return set()
    sample_count = min(len(request_ids), math.ceil(len(request_ids) * rate))
    ordered_ids = sorted(request_ids, key=lambda request_id: hashlib.sha256(request_id.encode("utf-8")).hexdigest())
    return set(ordered_ids[:sample_count])


#------------------------------------------------------------------
# 표본으로 뽑힌 구성원의 계획을 '검토 대기'로 바꾼다. (등급은 그대로 두고 사람이 한 번 봄, FR-007)
#------------------------------------------------------------------
def mark_as_sample(decision:dict, row:dict):
    if decision["plan"] is None:
        decision["plan"] = {"history_action": "cluster_sample", "final_grade": current_grade(row), "pending_grade": None,
                            "guard_not_manual": True}
    plan = decision["plan"]
    plan["new_status"] = REVIEW_NEEDS_REVIEW
    plan["manual_override"] = False
    plan["review_reason"] = REASON_CLUSTER_PROPAGATED
    plan["provisional_grade"] = plan["final_grade"]
    decision["set_reviewer"] = False   # 아직 이 문서를 본 사람이 없음


#------------------------------------------------------------------
# 반영 뒤 상태 (되돌릴 때 '그 뒤 다른 사람이 손댔는지' 비교)
#------------------------------------------------------------------
def planned_state(plan:dict) -> dict:
    return {"review_status": plan["new_status"], "final_grade": plan["final_grade"],
            "pending_grade": plan.get("pending_grade"), "manual_override": bool(plan.get("manual_override"))}


#######################################################################################################
# 3. 서비스 (저장소 · 설정 · 기존 검토 함수를 잇는 곳)
#######################################################################################################
class ClusterService:

    #------------------------------------------------------------------
    # -in : settings_fn = 지금 설정 dict 를 주는 함수
    # -in : result_store_fn = ResultStore 를 주는 함수
    # -in : commit_fn = app._commit_review(result, plan, actor, reason, set_reviewer) — 등급 변경의 유일한 통로
    #------------------------------------------------------------------
    def __init__(self, settings_fn:Callable, result_store_fn:Callable, commit_fn:Callable):
        self.settings_fn = settings_fn
        self.result_store_fn = result_store_fn
        self.commit_fn = commit_fn
        self._stores:dict = {}                    # {DB 경로: ClusterStore}
        self._embedder:Optional[TextEmbedder] = None
        self._embedder_key:tuple = ()             # 설정이 바뀌면 클라이언트를 다시 만듦
        self._setup_lock = threading.Lock()
        self._build_lock = threading.Lock()       # 군집 계산은 CPU 를 오래 쓰므로 한 번에 하나
        self._change_lock = threading.Lock()      # 확정 · 되돌리기는 한 번에 하나

    def _settings(self) -> dict:
        return merge_cluster_settings(self.settings_fn())

    #------------------------------------------------------------------
    # cluster.db 경로 (상대 경로는 moai_decide 기준)
    #------------------------------------------------------------------
    def db_path(self) -> str:
        db_path = str(self._settings()["DB_PATH"])
        if not os.path.isabs(db_path):
            db_path = os.path.join(PROJECT_ROOT, db_path)
        return db_path

    def store(self) -> ClusterStore:
        db_path = self.db_path()
        with self._setup_lock:
            if db_path not in self._stores:
                self._stores[db_path] = ClusterStore(db_path=db_path)
            return self._stores[db_path]

    def embedder(self) -> TextEmbedder:
        cluster_settings = self._settings()
        embedder_key = (str(cluster_settings["EMBED_URL"]), str(cluster_settings["EMBED_MODEL"]),
                        float(cluster_settings["EMBED_TIMEOUT_SEC"]))
        with self._setup_lock:
            if self._embedder is None or self._embedder_key != embedder_key:
                self._embedder = TextEmbedder(base_url=embedder_key[0], model=embedder_key[1], timeout_sec=embedder_key[2])
                self._embedder_key = embedder_key
            return self._embedder

    #------------------------------------------------------------------
    # 분류한 글의 임베딩을 저장한다. (_classify_document 가 판정 뒤 부름, FR-002)
    #   => 꺼져 있으면 바로 돌아감 (SC-005). 무슨 일이 있어도 예외를 밖으로 내지 않음 (분류는 성공해야 함)
    # -in : request_id:str, text:str = 판정에 쓴 글 (저장하지 않음)
    # -out: saved:bool
    #------------------------------------------------------------------
    def store_embedding(self, request_id:str, text:str) -> bool:
        try:
            section = (self.settings_fn() or {}).get("CLUSTER") or {}
            if not section.get("EMBED_ENABLED"):
                return False
            if CHILD_ID_MARK in request_id:
                return False   # 압축 · 메일 안 문서 (결과 DB 에 따로 저장되지 않음)

            embedder = self.embedder()
            vector = embedder.embed(text=text)
            if vector is None:
                return False
            self.store().save_embedding(request_id=request_id, model=embedder.model, vector=vector)
            return True
        except Exception as e:
            print(f"[error]ClusterService.store_embedding=>{type(e).__name__}")   # 글이 섞일 수 있어 종류만
            return False

    #------------------------------------------------------------------
    # 결과 하나의 전파 정보 (GET /results/{id} 의 cluster 칸). cluster.db 가 없으면 만들지 않고 None
    #------------------------------------------------------------------
    def propagation_of(self, request_id:str) -> Optional[dict]:
        try:
            if not os.path.exists(self.db_path()):
                return None
            return self.store().find_propagation(request_id=request_id)
        except sqlite3.Error as e:
            print(f"[error]ClusterService.propagation_of=>{e}")
            return None

    #==============================================================
    # US1 군집 만들기 · 보기
    #==============================================================

    #------------------------------------------------------------------
    # POST /clusters/build
    # -out: {build_id, threshold, clusters:[…], document_count, embedded, unembedded, singles, elapsed_ms}
    # -에러: 400 조건 없음 · 형식 오류 · 상한 초과, 409 다른 군집 만들기가 도는 중
    #------------------------------------------------------------------
    def build(self, request:ClusterBuildRequest) -> dict:
        cluster_settings = self._settings()

        # 1) 조건 검사
        criteria:dict = {}
        for name in ["batch_id", "system_id", "since", "until"]:
            value = str(getattr(request, name) or "").strip()
            if len(value) > MAX_FILTER_LENGTH:
                raise HTTPException(status_code=400, detail=f"{name} 가 너무 깁니다 (최대 {MAX_FILTER_LENGTH}자).")
            if value:
                criteria[name] = value
        if not criteria:
            raise HTTPException(status_code=400, detail="batch_id · system_id · since · until 중 하나는 있어야 합니다.")
        for name in ["since", "until"]:
            if name in criteria and re.match(DATE_PATTERN, criteria[name]) is None:
                raise HTTPException(status_code=400, detail=f"{name} 는 'YYYY-MM-DD' 또는 ISO 시각이어야 합니다.")
        threshold = float(cluster_settings["SIM_THRESHOLD"])
        if request.threshold is not None:
            threshold = float(request.threshold)
        if not 0 < threshold <= 1:
            raise HTTPException(status_code=400, detail="threshold 는 0 보다 크고 1 이하여야 합니다.")

        # 2) 한 번에 하나만
        if not self._build_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="다른 군집 만들기가 진행 중입니다. 끝난 뒤 다시 시도하세요.")
        try:
            return self._build_locked(criteria=criteria, threshold=threshold, cluster_settings=cluster_settings)
        finally:
            self._build_lock.release()

    def _build_locked(self, criteria:dict, threshold:float, cluster_settings:dict) -> dict:
        start_time = time.time()
        store = self.store()

        # 1) 대상 결과 (잘라 내지 않고 거절 — 일부만 군집이 되면 빠진 문서를 모름)
        rows = read_target_rows(result_db_path=self.result_store_fn().db_path, **criteria)
        max_docs = int(cluster_settings["MAX_DOCS_PER_BUILD"])
        if len(rows) > max_docs:
            raise HTTPException(status_code=400, detail=f"대상이 {len(rows)}건으로 상한 {max_docs}건"
                                                        "(CLUSTER.MAX_DOCS_PER_BUILD)을 넘습니다. 조건을 좁히세요.")

        # 2) 벡터
        vector_by_id = store.load_vectors(request_ids=[row["request_id"] for row in rows],
                                          model=str(cluster_settings["EMBED_MODEL"]))
        embedded_rows:list = []
        vectors:list = []
        for row in rows:
            if row["request_id"] in vector_by_id:
                embedded_rows.append(row)
                vectors.append(vector_by_id[row["request_id"]])

        # 3) 군집
        raw_clusters = build_clusters(vectors=vectors, threshold=threshold,
                                      min_size=max(2, int(cluster_settings["MIN_SIZE"])))

        # 4) 저장할 모양
        build_id = "cb_" + uuid4().hex[:12]
        clusters:list = []
        clustered_count:int = 0
        for number, raw_cluster in enumerate(raw_clusters, 1):
            members:list = []
            grades:dict = {}
            for index, similarity in raw_cluster["members"]:
                row = embedded_rows[index]
                members.append((row["request_id"], round(similarity, 6)))
                grade = current_grade(row)
                grades[grade] = grades.get(grade, 0) + 1
            clustered_count += len(members)
            clusters.append({"cluster_id": f"{build_id}_{number:04d}", "members": members, "grades": grades,
                             "center_request_id": embedded_rows[raw_cluster["center"]]["request_id"]})

        build = {"build_id": build_id, "criteria": criteria, "threshold": threshold,
                 "model": str(cluster_settings["EMBED_MODEL"]), "document_count": len(rows),
                 "singles": len(vectors) - clustered_count, "unembedded": len(rows) - len(vectors),
                 "elapsed_ms": int((time.time() - start_time) * 1000)}
        store.save_build(build=build, clusters=clusters)
        print(f"*군집 만들기: {build_id} 문서 {len(rows)} · 군집 {len(clusters)} · 낱개 {build['singles']} · "
              f"임베딩 없음 {build['unembedded']} · {build['elapsed_ms']}ms")
        return self.list_clusters(build_id=build_id)

    #------------------------------------------------------------------
    # GET /clusters — 빌드 하나의 군집 목록 (build_id 가 없으면 가장 최근 빌드). 등급 · 대기 수는 지금 값
    #------------------------------------------------------------------
    def list_clusters(self, build_id:str="") -> dict:
        store = self.store()
        build = store.get_build(build_id=build_id)
        if build is None:
            raise HTTPException(status_code=404, detail="군집 빌드가 없습니다. 먼저 POST /clusters/build 를 부르세요.")

        clusters:list = []
        for cluster in store.list_clusters(build_id=build["build_id"]):
            detail = self._cluster_detail(cluster=cluster)
            detail.pop("members")
            detail.pop("confirms")
            clusters.append(detail)
        return {"build_id": build["build_id"], "criteria": build["criteria"], "threshold": build["threshold"],
                "document_count": build["document_count"], "unembedded": build["unembedded"], "singles": build["singles"],
                "elapsed_ms": build["elapsed_ms"], "created_at": build["created_at"], "clusters": clusters}

    #------------------------------------------------------------------
    # GET /clusters/{id} — 구성원까지
    #------------------------------------------------------------------
    def get_cluster(self, cluster_id:str) -> dict:
        return self._cluster_detail(cluster=self._require_cluster(cluster_id))

    def _require_cluster(self, cluster_id:str) -> dict:
        cluster = self.store().get_cluster(cluster_id=cluster_id)
        if cluster is None:
            raise HTTPException(status_code=404, detail=f"군집을 찾을 수 없습니다: {cluster_id}")
        return cluster

    def _cluster_detail(self, cluster:dict) -> dict:
        store = self.store()
        member_links = store.list_members(cluster_id=cluster["cluster_id"])
        current_rows = read_current_rows(result_db_path=self.result_store_fn().db_path,
                                         request_ids=[link["request_id"] for link in member_links])

        # 1) 구성원 · 등급 분포 · 대기 수
        members:list = []
        grades:dict = {}
        needs_review:int = 0
        for link in member_links:
            current = current_rows[link["request_id"]]
            row = current["row"]
            member = {"request_id": link["request_id"], "similarity": link["similarity"], "missing": row is None}
            if row is not None:
                grade = current_grade(row)
                grades[grade] = grades.get(grade, 0) + 1
                if row.get("review_status") == REVIEW_NEEDS_REVIEW:
                    needs_review += 1
                member.update({"current_request_id": row["request_id"], "content_changed": current["stale"],
                               "input_path": row["input_path"], "doc_id": row.get("doc_id"), "code": row["code"],
                               "final_grade": grade, "review_status": row.get("review_status"),
                               "review_reason": row.get("review_reason"),
                               "manual_override": bool(row.get("manual_override"))})
            members.append(member)

        # 2) 대표 후보 : 중심에 가까운 순 (중심 문서가 맨 앞)
        members.sort(key=lambda member: (member["request_id"] != cluster["center_request_id"], -member["similarity"]))
        representative_count = max(1, int(self._settings()["MIN_REPRESENTATIVES"]))

        # 3) 확정 상태
        confirms = store.list_confirms(cluster_id=cluster["cluster_id"])
        confirmed_grade = None
        for confirm in confirms:
            if confirm["reverted_at"] is None:
                confirmed_grade = confirm["grade"]
        return {"id": cluster["cluster_id"], "build_id": cluster["build_id"], "size": cluster["size"],
                "center_request_id": cluster["center_request_id"], "representatives": members[:representative_count],
                "grades": grades, "needs_review": needs_review, "confirmed_grade": confirmed_grade,
                "members": members, "confirms": confirms}

    #==============================================================
    # US2 대표 확정 → 전파
    #==============================================================

    #------------------------------------------------------------------
    # POST /clusters/{id}/confirm
    # -in : actor:str = 검토자 이름 (이미 확인된 값)
    # -out: {dry_run, grade, raised, kept, pending_downgrade, conflicts:[…], held:[…], sampled:[…], (dry_run 이면) items}
    # -에러: 400 등급 · 대표 오류 · 막힌 등급, 404 군집 없음, 409 이미 확정됨
    #------------------------------------------------------------------
    def confirm(self, cluster_id:str, request:ClusterConfirmRequest, actor:str) -> dict:
        cluster = self._require_cluster(cluster_id)
        with self._change_lock:
            return self._confirm_locked(cluster=cluster, request=request, actor=actor)

    def _confirm_locked(self, cluster:dict, request:ClusterConfirmRequest, actor:str) -> dict:
        store = self.store()
        cluster_id = cluster["cluster_id"]
        cluster_settings = self._settings()
        links = store.list_members(cluster_id=cluster_id)

        # 1) 검사
        grade = request.grade.strip().upper()
        blocked_grades = self._blocked_grades(cluster_settings)
        representative_ids = self._check_confirm(request=request, grade=grade, blocked_grades=blocked_grades,
                                                 member_ids=[link["request_id"] for link in links],
                                                 min_count=int(cluster_settings["MIN_REPRESENTATIVES"]))
        if store.get_active_confirm(cluster_id=cluster_id) is not None:
            raise HTTPException(status_code=409, detail="이미 확정한 군집입니다. 다시 하려면 먼저 /revert 로 되돌리세요.")

        # 2) 구성원마다 '지금 등급'으로 계산
        items = self._plan_items(cluster=cluster, links=links, grade=grade, representative_ids=representative_ids,
                                 blocked_grades=blocked_grades, sample_rate=float(cluster_settings["SAMPLE_RATE"]))
        if request.dry_run:
            return self._confirm_response(cluster_id=cluster_id, grade=grade, items=items, dry_run=True)

        # 3) 할 일을 먼저 적고 → 한 건씩 기존 검토 함수로 반영 (한 건이 막혀도 나머지는 계속)
        confirm_id = "cc_" + uuid4().hex[:12]
        planned_items = [item for item in items if item["plan"] is not None]   # 결과 DB 를 바꾸는 것만
        saved = store.begin_confirm(confirm={"confirm_id": confirm_id, "cluster_id": cluster_id, "grade": grade,
                                             "reviewer": actor, "representative_ids": representative_ids},
                                    items=planned_items)
        if not saved:
            raise HTTPException(status_code=409, detail="다른 확정이 먼저 반영됐습니다.")

        applied_ids:list = []
        for item in planned_items:
            try:
                self.commit_fn(result=item["row"], plan=item["plan"], actor=actor, reason=item["reason"],
                               set_reviewer=item["set_reviewer"])
                applied_ids.append(item["member_request_id"])
            except HTTPException as e:
                print(f"[warn]ClusterService.confirm=>{item['request_id']} 반영 못 함: {e.detail}")
                item["action"] = CONFLICT_CHANGED
                item["held"] = False
                item["sampled"] = False

        # 4) 건수 정리
        response = self._confirm_response(cluster_id=cluster_id, grade=grade, items=items, dry_run=False)
        store.finish_confirm(confirm_id=confirm_id, applied_member_ids=applied_ids,
                             counts={"raised": response["raised"], "kept": response["kept"],
                                     "pending_downgrade": response["pending_downgrade"],
                                     "conflicts": len(response["conflicts"]), "held": len(response["held"]),
                                     "sampled": len(response["sampled"])})
        response["confirm_id"] = confirm_id
        print(f"*군집 확정: {cluster_id} {grade} 상향 {response['raised']} · 유지 {response['kept']} · "
              f"승인 대기 {response['pending_downgrade']} · 충돌 {len(response['conflicts'])}")
        return response

    #------------------------------------------------------------------
    # 전파를 막는 등급 = CLUSTER.BLOCK_GRADES ∪ TRIAGE.ALWAYS_REVIEW_GRADES (Clarifications 3)
    #------------------------------------------------------------------
    def _blocked_grades(self, cluster_settings:dict) -> list:
        triage_settings = merge_triage_settings((self.settings_fn() or {}).get("TRIAGE"))
        blocked_grades:list = list(cluster_settings["BLOCK_GRADES"] or [])
        blocked_grades.extend(triage_settings.get("ALWAYS_REVIEW_GRADES") or [])
        return blocked_grades

    #------------------------------------------------------------------
    # 확정 요청 검사 → 중복을 뺀 대표 목록
    #------------------------------------------------------------------
    def _check_confirm(self, request:ClusterConfirmRequest, grade:str, blocked_grades:list, member_ids:list,
                       min_count:int) -> list:
        if grade not in GRADE_RANK:
            raise HTTPException(status_code=400, detail=f"grade 는 C · S · O 중 하나여야 합니다: {grade}")
        if grade in blocked_grades:
            raise HTTPException(status_code=400, detail=f"{grade} 등급은 전파하지 않습니다 (CLUSTER.BLOCK_GRADES · "
                                                        "TRIAGE.ALWAYS_REVIEW_GRADES). 문서마다 개별 검토하세요.")
        representative_ids:list = list(dict.fromkeys(request.representative_ids))   # 순서를 지키며 중복 제거
        known_ids:set = set(member_ids)
        for representative_id in representative_ids:
            if representative_id not in known_ids:
                raise HTTPException(status_code=400, detail=f"이 군집의 구성원이 아닙니다: {representative_id}")
        if len(representative_ids) < min_count:
            raise HTTPException(status_code=400, detail=f"대표를 {min_count}건 이상 확인해야 합니다 "
                                                        f"(받은 대표 {len(representative_ids)}건, CLUSTER.MIN_REPRESENTATIVES).")
        return representative_ids

    #------------------------------------------------------------------
    # 구성원마다 할 일을 정하고 표본을 고른다. (DB 를 바꾸지 않음)
    # -out: items:list = [{member_request_id, request_id, similarity, is_representative, row, action, proposed, held,
    #                      sampled, plan, set_reviewer, reason, before, after, from_grade}]
    #------------------------------------------------------------------
    def _plan_items(self, cluster:dict, links:list, grade:str, representative_ids:list, blocked_grades:list,
                    sample_rate:float) -> list:
        current_rows = read_current_rows(result_db_path=self.result_store_fn().db_path,
                                         request_ids=[link["request_id"] for link in links])
        items:list = []
        sample_pool:list = []

        # 1) 할 일
        for link in links:
            member_id = link["request_id"]
            current = current_rows[member_id]
            row = current["row"]
            is_representative = member_id in representative_ids
            item = {"member_request_id": member_id, "request_id": member_id, "similarity": link["similarity"],
                    "is_representative": is_representative, "sampled": False, "held": False, "plan": None, "row": row,
                    "from_grade": None, "proposed": None}
            items.append(item)
            if row is None:
                item["action"] = CONFLICT_MISSING
                continue
            item["request_id"] = row["request_id"]
            item["from_grade"] = current_grade(row)
            if current["stale"]:
                item["action"] = CONFLICT_CONTENT
                continue

            item["reason"] = (f"군집 전파 (build={cluster['build_id']}, cluster={cluster['cluster_id']}, "
                              f"유사도 {link['similarity']:.3f}, 확정 {grade})")
            if is_representative:
                item["reason"] = f"군집 대표 확인 (build={cluster['build_id']}, cluster={cluster['cluster_id']}, 확정 {grade})"
            decision = decide_member(row=row, grade=grade, is_representative=is_representative,
                                     blocked_grades=blocked_grades, reason=item["reason"])
            item.update(decision)

            # 표본 후보 : 전파한 등급을 그대로 갖게 된 결과 (대표 · 사람 확정 · 이미 개별 검토로 남은 것 제외)
            is_propagated = decision["action"] in [ACTION_RAISED, ACTION_CONFIRMED, ACTION_UNCHANGED]
            if is_propagated and not is_representative and not decision["held"] and decision["proposed"] == grade:
                sample_pool.append(member_id)

        # 2) 표본
        sampled_ids = choose_samples(request_ids=sample_pool, rate=sample_rate)
        for item in items:
            if item["member_request_id"] in sampled_ids:
                item["sampled"] = True
                mark_as_sample(decision=item, row=item["row"])

        # 3) 되돌리기용 전 · 후 상태
        for item in items:
            if item["plan"] is not None:
                item["before"] = state_of(item["row"])
                item["after"] = planned_state(item["plan"])
        return items

    #------------------------------------------------------------------
    # 확정 응답 : 건수 합 (raised + kept + pending_downgrade + conflicts) = 군집 크기
    #------------------------------------------------------------------
    def _confirm_response(self, cluster_id:str, grade:str, items:list, dry_run:bool) -> dict:
        response:dict = {"cluster_id": cluster_id, "confirm_id": None, "dry_run": dry_run, "grade": grade,
                         "raised": 0, "kept": 0, "pending_downgrade": 0, "conflicts": [], "held": [], "sampled": []}
        for item in items:
            if item["action"] == ACTION_RAISED:
                response["raised"] += 1
            elif item["action"] in KEPT_ACTIONS:
                response["kept"] += 1
            elif item["action"] == ACTION_PENDING:
                response["pending_downgrade"] += 1
            else:
                response["conflicts"].append({"request_id": item["request_id"], "type": item["action"],
                                              "final_grade": item["from_grade"], "proposed": item["proposed"]})
            if item["held"]:
                response["held"].append(item["request_id"])
            if item["sampled"]:
                response["sampled"].append(item["request_id"])

        # 미리보기에는 문서마다 무엇이 바뀌는지도
        if dry_run:
            response["items"] = []
            for item in items:
                response["items"].append({"request_id": item["request_id"], "action": item["action"],
                                          "from_grade": item["from_grade"], "proposed": item["proposed"],
                                          "similarity": item["similarity"], "held": item["held"],
                                          "sampled": item["sampled"], "is_representative": item["is_representative"]})
        return response

    #==============================================================
    # US3 되돌리기
    #==============================================================

    #------------------------------------------------------------------
    # POST /clusters/{id}/revert — 전파가 바꾼 것만 이전 상태로
    #   대표(담당자가 직접 확인) · 개별 검토에 남은 것(held) · 그 뒤 사람이 손댄 것 · 재분류된 것은 건드리지 않는다.
    #   등급이 내려가면 기존 하향 규칙(TRIAGE.DOWNGRADE_NEEDS_APPROVAL)을 따른다 → 기본은 승인 대기.
    # -out: {reverted, pending_downgrade, skipped:[{request_id, reason}]}
    #------------------------------------------------------------------
    def revert(self, cluster_id:str, request:ClusterRevertRequest, actor:str) -> dict:
        self._require_cluster(cluster_id)
        if not request.reason.strip():
            raise HTTPException(status_code=400, detail="되돌리는 사유(reason)가 필요합니다.")
        with self._change_lock:
            return self._revert_locked(cluster_id=cluster_id, reason=request.reason.strip(), actor=actor)

    def _revert_locked(self, cluster_id:str, reason:str, actor:str) -> dict:
        store = self.store()
        confirm = store.get_active_confirm(cluster_id=cluster_id)
        if confirm is None:
            raise HTTPException(status_code=409, detail="되돌릴 확정이 없습니다.")
        triage_settings = merge_triage_settings((self.settings_fn() or {}).get("TRIAGE"))
        needs_approval = bool(triage_settings.get("DOWNGRADE_NEEDS_APPROVAL"))

        propagations = store.list_propagations(confirm_id=confirm["confirm_id"])
        current_rows = read_current_rows(result_db_path=self.result_store_fn().db_path,
                                         request_ids=[item["request_id"] for item in propagations])
        response:dict = {"cluster_id": cluster_id, "confirm_id": confirm["confirm_id"], "reverted": 0,
                         "pending_downgrade": 0, "skipped": []}
        has_failure = False
        for item in propagations:
            row = current_rows[item["request_id"]]["row"]
            skip_reason = self._revert_skip_reason(item=item, row=row)
            if skip_reason:
                response["skipped"].append({"request_id": item["request_id"], "reason": skip_reason})
                continue

            plan = self._revert_plan(item=item, row=row, reason=reason, needs_approval=needs_approval)
            is_pending = plan["new_status"] == REVIEW_PENDING_APPROVAL
            try:
                self.commit_fn(result=row, plan=plan, actor=actor, set_reviewer=is_pending,
                               reason=f"군집 전파 되돌리기 (cluster={cluster_id}): {reason}")
            except HTTPException as e:
                has_failure = e.status_code != 409 or has_failure   # 409 = 그 사이 사람이 정함 → 되돌릴 대상이 아님
                response["skipped"].append({"request_id": item["request_id"], "reason": "changed"})
                continue
            if is_pending:
                response["pending_downgrade"] += 1
            else:
                response["reverted"] += 1

        # 저장 실패가 있었으면 확정을 살려 두어 다시 되돌릴 수 있게 함 (이미 되돌린 것은 상태가 달라 건너뜀)
        response["completed"] = not has_failure
        if not has_failure:
            store.mark_reverted(confirm_id=confirm["confirm_id"], actor=actor, reason=reason)
        return response

    #------------------------------------------------------------------
    # 되돌리지 않을 이유 ('' 이면 되돌림)
    #------------------------------------------------------------------
    def _revert_skip_reason(self, item:dict, row:Optional[dict]) -> str:
        if item["is_representative"]:
            return "representative"      # 담당자가 직접 확인한 결정
        if row is None:
            return "missing"
        if row["request_id"] != item["request_id"]:
            return "reclassified"        # 새 결과에는 전파가 없음
        is_held = item["after"]["review_status"] == REVIEW_NEEDS_REVIEW and not item["sampled"]
        if is_held:
            return "waiting_review"      # 원래 사유로 개별 검토를 기다리는 중 → 검토자가 정함
        state = state_of(row)
        for name, value in item["after"].items():
            if state[name] != value:
                return "changed"         # 전파 뒤 사람이 검토 · 승인함 (또는 반영되지 않았음)
        return ""

    #------------------------------------------------------------------
    # 되돌리는 계획
    #------------------------------------------------------------------
    def _revert_plan(self, item:dict, row:dict, reason:str, needs_approval:bool) -> dict:
        before = item["before"]
        before_grade = before["final_grade"] or row["code"]                    # 트리아지 전 결과는 final_grade 가 비어 있음
        before_status = before["review_status"] or REVIEW_AUTO_CONFIRMED       # 상태도 비어 있으면 자동 확정으로

        # 1) 등급을 올렸던 것 → 하향이므로 기존 규칙
        if before_grade != current_grade(row):
            plan, error_text = validate_review_action(
                current_status=row.get("review_status"), current_grade=current_grade(row), action="change",
                new_grade=before_grade, reason=reason, downgrade_needs_approval=needs_approval)
            assert not error_text, error_text
            plan["guard_not_manual"] = True
            if plan["new_status"] == REVIEW_PENDING_APPROVAL:
                return plan   # 승인되면 그때 내려감

        # 2) 상태만 바꿨던 것 · 승인 대기 요청을 거두는 것 (등급 그대로)
        else:
            plan = {"history_action": "cluster_revert", "final_grade": before_grade, "pending_grade": None,
                    "guard_not_manual": True}

        # 3) 이전 상태 그대로
        plan["new_status"] = before_status
        plan["manual_override"] = False
        for name in ["review_reason", "provisional_grade", "grade_source", "reviewer", "reviewed_at"]:
            plan[name] = before[name]
        return plan


#######################################################################################################
# 4. API
#######################################################################################################

#------------------------------------------------------------------
# /clusters* 경로를 붙인다.
# -in : fastapi_app = FastAPI 앱, service:ClusterService
# -in : actor_fn = app._resolve_actor(body_value, header_value, field_name) — 이름이 없으면 400
#------------------------------------------------------------------
def register_cluster_routes(fastapi_app, service:ClusterService, actor_fn:Callable):

    # 군집 만들기 (US1)
    @fastapi_app.post("/clusters/build")
    def build_clusters_api(request:ClusterBuildRequest):
        return service.build(request=request)

    # 군집 목록 (build_id 가 없으면 가장 최근)
    @fastapi_app.get("/clusters")
    def list_clusters_api(build_id:str = ""):
        return service.list_clusters(build_id=build_id)

    # 군집 하나 : 구성원 · 대표 후보 · 확정 기록
    @fastapi_app.get("/clusters/{cluster_id}")
    def get_cluster_api(cluster_id:str):
        return service.get_cluster(cluster_id=cluster_id)

    # 대표 확정 → 전파 (US2)
    @fastapi_app.post("/clusters/{cluster_id}/confirm")
    def confirm_cluster_api(cluster_id:str, request:ClusterConfirmRequest,
                            x_reviewer:Optional[str] = Header(default=None)):
        actor = actor_fn(body_value=request.reviewer, header_value=x_reviewer, field_name="reviewer")
        return service.confirm(cluster_id=cluster_id, request=request, actor=actor)

    # 전파 되돌리기 (US3)
    @fastapi_app.post("/clusters/{cluster_id}/revert")
    def revert_cluster_api(cluster_id:str, request:ClusterRevertRequest,
                           x_reviewer:Optional[str] = Header(default=None)):
        actor = actor_fn(body_value=request.reviewer, header_value=x_reviewer, field_name="reviewer")
        return service.revert(cluster_id=cluster_id, request=request, actor=actor)
