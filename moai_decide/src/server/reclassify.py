#----------------------------------------------------------------------
# 재분류 배치 — 조건으로 대상 결과를 골라 비동기 작업 큐(MD-001)에 낮은 우선순위로 넣는다 (MD-006 2단계)
# - 설치 : 없음 (표준 라이브러리 + 같은 저장소의 result_store · job_queue)
# - 실행 : from src.server.reclassify import select_targets, enqueue_targets
# - 출처 : cli_decide/specs/MD-006-policy-version-reclassify (US2 · FR-003, Edge Cases)
# - 설정 : config/settings.yaml 의 RECLASSIFY (MAX_BATCH · PRIORITY · INCLUDE_ERRORS)
#----------------------------------------------------------------------
# 대상 고르기 :
#   1) 문서마다 가장 최근 결과 하나 (doc_id, 없으면 input_path = '키 약함')
#   2) 조건은 모두 AND, 목록 조건 안은 OR
#        policy_version_not : 묶음 지문이 이 값과 다른 결과 (지문 없는 옛 결과도 대상 — '지문 없음' 으로 따로 셈)
#        component_changed  : 그 구성 요소를 '적용한' 결과 중 지문이 지금과 다른 것 (적용 안 한 결과는 대상 아님)
#        model_changed      : 그 모델(llm · lora · vlm)을 기록한 결과 중 지금과 다른 것
#        since · until      : 결과 시각 범위, grades : 지금 최종 등급, doc_ids : 문서 ID(또는 키 약한 경로) 목록
#   3) 원본 파일이 사라진 대상은 작업을 만들지 않고 'missing' 으로 남김 (배치는 계속)
#   4) 사람이 정한 등급(manual_override)은 재분류해도 최종 등급이 유지됨 (분류 경로의 MD-003 처리 그대로)
#----------------------------------------------------------------------
# 호출 예시
# selection = select_targets(rows=store.list_latest_results(), criteria={"component_changed": ["business_grades"]},
#                            current_version=registry.version, current_components=registry.fingerprints(),
#                            current_models={"llm": "Qwen3.5-4B-MLX-4bit", "lora": "qwen35-4b-mc-lora@3f9a21c0b4de"})
# selection["targets"]    # 고른 결과들
# selection["summary"]    # {"total": 12, "no_fingerprint": 3, "key_weak": 1, "by_grade": {...}}
#----------------------------------------------------------------------

import os
import uuid
from typing import Optional

# 전역 변수들 선언
#----------------------------------------------------------------------
CRITERIA_KEYS = ["policy_version_not", "component_changed", "model_changed", "since", "until", "grades", "doc_ids"]
MODEL_KEYS = ["llm", "lora", "vlm", "llm_backend"]   # [bong][2026-12-18] MD-019 : 다른 백엔드로 판정한 결과도 골라 재분류
ITEM_QUEUED = "queued"      # 작업을 만듦
ITEM_MISSING = "missing"    # 원본이 없어 작업을 못 만듦
ITEM_FAILED = "failed"      # 작업 등록 자체가 실패 (대기열 가득 등)
SIMULATE_MARK_KEY = "_simulate"       # [bong][2026-12-30] MD-045 : 작업 options 안의 시뮬레이션 표시
RECLASSIFY_MARK_KEY = "_reclassify"   # 작업 options 안에 넣는 재분류 표시 (분류 옵션으로는 넘기지 않음)


#------------------------------------------------------------------
# 조건 검사 : 알 수 없는 키 · 빈 조건 · 잘못된 모델 이름을 막는다.
# -in : criteria:dict = {"policy_version_not": "sha256:…", "grades": ["S"]}
# -out: message:str = '' 이면 정상, 아니면 오류 설명 (HTTP 400 으로 돌려줌)
#------------------------------------------------------------------
def validate_criteria(criteria:dict) -> str:
    if not isinstance(criteria, dict):
        return "조건은 JSON 객체여야 합니다."
    unknown_keys:list = []
    for key in criteria:
        if key not in CRITERIA_KEYS:
            unknown_keys.append(key)
    if unknown_keys:
        return f"알 수 없는 조건: {unknown_keys} (쓸 수 있는 조건: {CRITERIA_KEYS})"

    # 하나라도 값이 있어야 함 — 실수로 전체를 다시 분류하지 않게
    has_any_condition = False
    for key in CRITERIA_KEYS:
        if criteria.get(key):
            has_any_condition = True
    if not has_any_condition:
        return "조건이 하나도 없습니다. 전체를 다시 분류하려면 since 등으로 범위를 명시하세요."

    for list_key in ["component_changed", "model_changed", "grades", "doc_ids"]:
        if criteria.get(list_key) is not None and not isinstance(criteria[list_key], list):
            return f"{list_key} 는 목록이어야 합니다."
    for model_name in criteria.get("model_changed") or []:
        if model_name not in MODEL_KEYS:
            return f"model_changed 는 {MODEL_KEYS} 중에서 고르세요: {model_name}"
    for grade in criteria.get("grades") or []:
        if grade not in ["C", "S", "O"]:
            return f"grades 는 C · S · O 중에서 고르세요: {grade}"
    return ""


#------------------------------------------------------------------
# 결과 하나가 조건에 맞는지
# -out: (matched:bool, no_fingerprint:bool) — no_fingerprint = 묶음 지문이 없어 policy_version_not 에 걸림
#------------------------------------------------------------------
def _match_row(row:dict, criteria:dict, current_components:dict, current_models:dict):
    no_fingerprint = False

    # 1) 묶음 지문이 다름 (지문 없음 = 다름)
    version_not = criteria.get("policy_version_not")
    if version_not:
        row_version = row.get("policy_version")
        if row_version == version_not:
            return False, False
        # 지문 없음 = MD-006 이전 결과 (묶음 지문이 없거나, MD-002 시절 cso_policy 해시만 있고 구성 요소 지문이 없음)
        if not row_version or row.get("policy_components") is None:
            no_fingerprint = True

    # 2) 구성 요소 지문이 다름 — 그 구성 요소를 적용한 결과만 (목록 안은 OR)
    component_names = criteria.get("component_changed") or []
    if component_names:
        row_components = row.get("policy_components") or {}
        any_component_changed = False
        for component_name in component_names:
            applied = component_name in row_components
            if applied and row_components[component_name] != current_components.get(component_name):
                any_component_changed = True
        if not any_component_changed:
            return False, False

    # 3) 모델이 다름 — 그 모델을 기록한 결과만 (목록 안은 OR)
    model_names = criteria.get("model_changed") or []
    if model_names:
        row_models = row.get("models") or {}
        any_model_changed = False
        for model_name in model_names:
            recorded = bool(row_models.get(model_name))
            if recorded and row_models[model_name] != current_models.get(model_name):
                any_model_changed = True
        if not any_model_changed:
            return False, False

    # 4) 기간 (결과 시각 문자열 비교, until 이 날짜만이면 그날 끝까지)
    created_at = str(row.get("created_at") or "")
    since = criteria.get("since")
    if since and created_at < since:
        return False, False
    until = criteria.get("until")
    if until:
        if len(until) == 10:
            until = until + "T99"
        if created_at > until:
            return False, False

    # 5) 지금 최종 등급
    grades = criteria.get("grades") or []
    if grades and row.get("grade") not in grades:
        return False, False

    # 6) 문서 ID 목록 (키 약한 결과는 경로로 맞춤)
    doc_ids = criteria.get("doc_ids") or []
    if doc_ids and row.get("doc_key") not in doc_ids:
        return False, False

    return True, no_fingerprint


#------------------------------------------------------------------
# 대상 고르기 (DB 를 건드리지 않는 순수 함수 — 시험 · preview 공통)
# -in : rows:list = ResultStore.list_latest_results() 결과
# -in : criteria:dict = 재분류 조건
# -in : current_components:dict = 지금 구성 요소 지문 {이름: 'sha256:…'}
# -in : current_models:dict = 지금 모델 {llm, lora, vlm}
# -out: selection:dict = {"targets": [row…], "summary": {total, no_fingerprint, key_weak, manual_override, by_grade, by_source_type}}
#------------------------------------------------------------------
def select_targets(rows:list, criteria:dict, current_components:dict, current_models:dict) -> dict:
    targets:list = []
    summary = {"total": 0, "no_fingerprint": 0, "key_weak": 0, "manual_override": 0, "by_grade": {}, "by_source_type": {}}
    for row in rows:
        matched, no_fingerprint = _match_row(row=row, criteria=criteria, current_components=current_components or {},
                                             current_models=current_models or {})
        if not matched:
            continue
        targets.append(row)
        summary["total"] += 1
        if no_fingerprint:
            summary["no_fingerprint"] += 1
        if row.get("key_weak"):
            summary["key_weak"] += 1
        if row.get("manual_override"):
            summary["manual_override"] += 1   # 재분류해도 최종 등급은 사람이 정한 값 그대로
        grade_key = row.get("grade") or "(없음)"
        summary["by_grade"][grade_key] = summary["by_grade"].get(grade_key, 0) + 1
        source_key = row.get("source_type") or "(없음)"
        summary["by_source_type"][source_key] = summary["by_source_type"].get(source_key, 0) + 1
    return {"targets": targets, "summary": summary}


#------------------------------------------------------------------
# 원본이 아직 있는지 (URL 은 접수 단계에서 확인하지 않고 작업에서 실패하면 error 로 남김)
#------------------------------------------------------------------
def source_exists(path:str) -> bool:
    if not path:
        return False
    is_url = path.startswith("http://") or path.startswith("https://")
    if is_url:
        return True
    return os.path.isfile(path)


#------------------------------------------------------------------
# 고른 대상을 작업 큐에 넣는다.
# -in : targets:list = select_targets 의 targets
# -in : job_store = JobStore, hash_func = compute_source_hash (path → (file_hash, message))
# -in : priority:int = 작업 우선순위 (실시간 기본 5 보다 낮게), max_queue:int = 대기열 상한
# -option : batch_id:str = 배치 ID (default='' → 'rc_' + 32자리 16진수)
# -out: (batch_id:str, items:list) — items = [{source_request_id, doc_key, key_weak, job_id, status, message}]
#------------------------------------------------------------------
def enqueue_targets(targets:list, job_store, hash_func, priority:int, max_queue:int, batch_id:str = ""):
    assert job_store is not None, f'job_store is None'
    if not batch_id:
        batch_id = "rc_" + uuid.uuid4().hex
    items:list = []

    for target in targets:
        item = {"source_request_id": target["request_id"], "doc_key": target["doc_key"],
                "key_weak": bool(target.get("key_weak")), "job_id": None, "status": ITEM_QUEUED, "message": ""}

        # 1) 원본 확인 — 없으면 실패로 남기고 다음 대상으로 (Edge Case)
        source_path = target.get("input_path") or ""
        if not source_exists(source_path):
            item["status"] = ITEM_MISSING
            item["message"] = f"원본 파일이 없습니다: {source_path}"
            items.append(item)
            continue

        # 2) 파일 해시 (작업 멱등 키) — 못 구하면 실패로 남김
        file_hash, hash_message = hash_func(source_path)
        if not file_hash:
            item["status"] = ITEM_MISSING
            item["message"] = f"원본을 읽지 못했습니다: {hash_message}"
            items.append(item)
            continue

        # 3) 작업 옵션 = 원래 요청 옵션 + 재분류 표시 (옛 결과는 옵션 기록이 없어 기본 옵션)
        options = dict(target.get("options") or {})
        options[RECLASSIFY_MARK_KEY] = {"batch_id": batch_id, "source_request_id": target["request_id"],
                                        "key_weak": bool(target.get("key_weak"))}
        job_doc_id = target.get("doc_id") or target["doc_key"]   # 키 약한 결과는 경로를 작업 doc_id 로 (결과에는 doc_id 를 남기지 않음)

        # 4) 등록 — policy_hash 에 배치 ID 를 넣어, 예전에 끝난 같은 문서 작업과 멱등으로 묶이지 않게
        job, _deduplicated, error = job_store.enqueue(
            doc_id=job_doc_id, source_type=target.get("source_type") or "document", path=source_path,
            file_hash=file_hash, options=options, callback_url=None, priority=priority, max_queue=max_queue,
            policy_hash=f"reclassify:{batch_id}",
        )
        if error != 0:
            item["status"] = ITEM_FAILED
            item["message"] = f"작업 등록 실패 (code={error}, 1001=대기열 가득)"
            items.append(item)
            continue
        item["job_id"] = job["job_id"]
        items.append(item)

    return batch_id, items


#------------------------------------------------------------------
# 작업 options 에서 재분류 표시를 떼어 낸다. (분류 옵션 · 재분류 정보로 나눔)
# -out: (options:dict, mark:Optional[dict])
#------------------------------------------------------------------
def split_reclassify_mark(options:Optional[dict]):
    plain_options = dict(options or {})
    mark = plain_options.pop(RECLASSIFY_MARK_KEY, None)
    return plain_options, mark


#------------------------------------------------------------------
# [bong][2026-12-30] MD-045 : 작업 options 에서 시뮬레이션 표시를 떼어 낸다. (split_reclassify_mark 와 같은 틀)
# -out: (options:dict, mark:Optional[dict]) = mark 는 {simulation_id, source_request_id, key_weak}
#------------------------------------------------------------------
def split_simulate_mark(options:Optional[dict]):
    plain_options = dict(options or {})
    mark = plain_options.pop(SIMULATE_MARK_KEY, None)
    return plain_options, mark
