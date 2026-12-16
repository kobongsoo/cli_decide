#----------------------------------------------------------------------
# moai_decide 등급 라벨 묶음 (moai.label/v1) — 만들기 · 서명 · 검증
# - 설치 : 없음 (hmac · hashlib · json 표준 라이브러리)
# - 실행 : from src.label.bundle import build_label_bundle, verify_bundle
# - 출처 : specs/MD-002-label-writeback (FR-001 · FR-002, plan.md 결정 1 · 5)
# - 설정 : config/settings.yaml 의 LABEL.ACTIVE_KEY_ID · LABEL.KEYS
#----------------------------------------------------------------------
# 라벨 묶음이란 :
#   분류 결과 하나를 문서중앙화 · 반출 검사 등 다른 시스템이 그대로 저장 · 검증할 수 있게
#   정해진 필드(등급 · 근거 조항 · 확률 · 정책 버전 · 본문 해시 …)로 묶고 HMAC 으로 서명한 JSON.
#
# 서명 방법 (받는 쪽도 같은 방법으로 검증) :
#   1) 묶음에서 'signature' 키만 뺀다 (key_id 는 서명 대상에 포함)
#   2) 정렬 JSON(canonical) : json.dumps(묶음, sort_keys=True, ensure_ascii=False, separators=(",", ":")) → UTF-8 바이트
#   3) HMAC-SHA256(KEYS[key_id], 바이트) → 소문자 16진수 = signature
#   => 확률(probs)은 소수 4자리로 반올림해 넣는다 (언어마다 실수 표기가 달라지는 일을 줄이려고).
#----------------------------------------------------------------------
# 호출 예시
# bundle = build_label_bundle(result=store.get_result(request_id), key_id='k1', secret='비밀값')
# valid, reason = verify_bundle(bundle=bundle, keys={'k1': '비밀값'})
# => valid=True, reason='ok'
#----------------------------------------------------------------------

import copy
import hashlib
import hmac
import json
import os
import re
from typing import Optional, Tuple


# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
LABEL_SCHEMA = "moai.label/v1"          # 라벨 묶음 형식 이름 (형식이 바뀌면 v2 로 올림)
PROBS_DECIMALS = 4                      # 확률 반올림 자리수
FILE_HASH_CHUNK_SIZE = 1024 * 1024      # 파일 해시 계산 때 한 번에 읽는 크기 (1MB)
GRADE_CODES = ["C", "S", "O"]           # 등급 코드
GRADE_LABELS = ["critical", "secure", "open"]   # 등급 이름
GRADE_CODE_TO_LABEL = {"C": "critical", "S": "secure", "O": "open"}   # [bong][2026-12-16] MD-003 최종 등급 코드 → 이름

# 라벨 묶음 JSON Schema (문서중앙화 연동 문서에 그대로 공개, 시험에서 이 스키마로 검증 — SC-001)
# => 지원하는 키워드 : type · required · properties · additionalProperties · enum · pattern (validate_against_schema 참고)
LABEL_JSON_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "moai.label/v1",
    "type": "object",
    "required": ["schema", "request_id", "doc_id", "content_sha256", "grade", "label", "policy_item",
                 "estimated_item", "probs", "policy_version", "engine_version", "decided_at",
                 "review_status", "key_id", "signature"],
    "additionalProperties": False,
    "properties": {
        "schema": {"type": "string", "enum": [LABEL_SCHEMA]},
        "request_id": {"type": "string"},                                   # 결과 저장소 요청 ID
        "doc_id": {"type": ["string", "null"]},                             # 문서중앙화 문서 ID (동기 분류면 null)
        "content_sha256": {"type": ["string", "null"], "pattern": "^[0-9a-f]{64}$"},   # 본문 해시 (URL 입력이면 null)
        "grade": {"type": "string", "enum": GRADE_CODES},                   # C / S / O
        "label": {"type": "string", "enum": GRADE_LABELS},                  # critical / secure / open
        "policy_item": {"type": "string"},                                  # 조문 호수 범위 '1~4' · '5~8' · 'O'
        "estimated_item": {"type": ["string", "null"]},                     # 추정 세부 호수 (참고용, 없으면 null)
        "probs": {
            "type": "object",
            "required": ["critical", "secure", "open"],
            "additionalProperties": False,
            "properties": {
                "critical": {"type": "number"},
                "secure": {"type": "number"},
                "open": {"type": "number"},
            },
        },
        "policy_version": {"type": ["string", "null"]},                     # 'sha256:…' 분류 기준 파일 해시
        "engine_version": {"type": ["string", "null"]},                     # 판정 엔진 이름 · 모델
        "decided_at": {"type": "string"},                                   # 판정 시각 ISO 8601
        "review_status": {"type": ["string", "null"]},                      # 사람 검토 상태 ([bong][2026-12-16] MD-003 : auto_confirmed · needs_review · reviewed · pending_approval, 트리아지 전 결과는 null)
        "key_id": {"type": "string"},                                       # 서명 키 id
        "signature": {"type": "string", "pattern": "^[0-9a-f]{64}$"},       # HMAC-SHA256 16진수
    },
}

# JSON Schema 의 type 이름 → 파이썬 형식
JSON_TYPE_CHECKS = {
    "string": str,
    "object": dict,
    "array": list,
    "boolean": bool,
    "null": type(None),
}


#------------------------------------------------------------------
# 설정의 비밀값을 실제 값으로 바꾼다. 'env:이름' 이면 환경변수에서 읽는다.
# => settings.yaml 은 git 에 올라가므로 운영 키는 환경변수로 두는 것을 권장
# -in : value:str = 'env:MOAI_LABEL_KEY_K1' 또는 '그대로-쓰는-비밀값'
# -out: secret:str = 비밀값 (환경변수가 없으면 "")
#------------------------------------------------------------------
def resolve_secret(value) -> str:
    if value is None:
        return ""
    text = str(value)
    if text.startswith("env:"):
        env_name = text[len("env:"):]
        return os.environ.get(env_name, "")
    return text


#------------------------------------------------------------------
# 설정의 LABEL.KEYS 를 {키id: 비밀값} 으로 풀어 돌려준다 (env: 처리, 빈 값은 뺌).
# -in : label_settings:dict = settings['LABEL']
# -out: keys:dict = {'k1': '비밀값', ...}
#------------------------------------------------------------------
def load_label_keys(label_settings:dict) -> dict:
    keys:dict = {}
    raw_keys = label_settings.get("KEYS", {}) or {}
    for key_id, raw_value in raw_keys.items():
        secret = resolve_secret(raw_value)
        if secret:
            keys[str(key_id)] = secret
    return keys


#------------------------------------------------------------------
# 파일 본문 sha256 (16진수 64자, 소문자)을 계산한다.
# => NTFS ADS 는 다른 스트림이라 여기 들어가지 않는다 (기본 스트림 = 우리가 보는 파일 내용만)
# -in : path:str = '/Volumes/데이터/a.hwp'
# -out: sha256_hex:str = 'a3f5…' (실패하면 "")
#------------------------------------------------------------------
def file_sha256(path:str) -> str:
    assert path, f'path is empty'
    try:
        sha256 = hashlib.sha256()
        with open(path, "rb") as file_handle:
            while True:
                chunk = file_handle.read(FILE_HASH_CHUNK_SIZE)
                if not chunk:
                    break
                sha256.update(chunk)
        return sha256.hexdigest()
    except Exception as e:
        print(f"[error]file_sha256=>{path}: {e}")
        return ""


#------------------------------------------------------------------
# 서명할 바이트(정렬 JSON)를 만든다. signature 키는 뺀다.
# -in : bundle:dict = 라벨 묶음
# -out: canonical:bytes = b'{"content_sha256":"…","decided_at":"…",…}'
#------------------------------------------------------------------
def canonical_bytes(bundle:dict) -> bytes:
    unsigned_bundle = dict(bundle)
    unsigned_bundle.pop("signature", None)
    canonical_text = json.dumps(unsigned_bundle, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return canonical_text.encode("utf-8")


#------------------------------------------------------------------
# 라벨 묶음에 서명한다. (key_id 를 넣고 signature 를 계산해 넣은 새 dict 를 돌려줌)
# -in : bundle:dict = 서명 전 라벨 묶음
# -in : key_id:str = 'k1'
# -in : secret:str = 그 키의 비밀값
# -out: signed_bundle:dict = key_id · signature 가 채워진 묶음
#------------------------------------------------------------------
def sign_bundle(bundle:dict, key_id:str, secret:str) -> dict:
    assert key_id, f'key_id is empty'
    assert secret, f'secret is empty'

    signed_bundle = dict(bundle)
    signed_bundle["key_id"] = key_id
    signed_bundle["signature"] = ""   # 자리만 잡음 (canonical_bytes 에서 빠짐)
    signature = hmac.new(secret.encode("utf-8"), canonical_bytes(signed_bundle), hashlib.sha256).hexdigest()
    signed_bundle["signature"] = signature
    return signed_bundle


#------------------------------------------------------------------
# 값 하나를 JSON Schema 조각으로 검사한다. (validate_against_schema 의 재귀 본체)
# -in : value = 검사할 값
# -in : schema:dict = {'type': 'string', 'enum': [...], ...}
# -in : where:str = 오류 위치 표시 ('probs.secure' 처럼)
# -out: errors:list = 오류 문장 목록 (통과면 [])
#------------------------------------------------------------------
def _check_value(value, schema:dict, where:str) -> list:
    errors:list = []

    # 1) type (여러 개면 하나만 맞아도 통과)
    allowed_types = schema.get("type")
    if allowed_types is not None:
        if isinstance(allowed_types, str):
            allowed_types = [allowed_types]
        type_matched = False
        for type_name in allowed_types:
            if type_name == "number":
                # bool 은 int 의 하위 형식이라 따로 막음
                is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
                if is_number:
                    type_matched = True
            elif isinstance(value, JSON_TYPE_CHECKS[type_name]):
                type_matched = True
        if not type_matched:
            errors.append(f"{where}: 형식이 {allowed_types} 가 아님 ({type(value).__name__})")
            return errors   # 형식이 틀리면 나머지 검사는 의미 없음

    # 2) enum
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {value!r} 는 {schema['enum']} 중 하나가 아님")

    # 3) pattern (문자열만)
    if "pattern" in schema and isinstance(value, str):
        if re.match(schema["pattern"], value) is None:
            errors.append(f"{where}: 형식 패턴 {schema['pattern']} 에 맞지 않음")

    # 4) object : required · additionalProperties · properties
    if isinstance(value, dict):
        for required_key in schema.get("required", []):
            if required_key not in value:
                errors.append(f"{where}.{required_key}: 필수 필드 없음")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    errors.append(f"{where}.{key}: 정의되지 않은 필드")
        for key, child_schema in properties.items():
            if key in value:
                errors.extend(_check_value(value[key], child_schema, f"{where}.{key}"))

    return errors


#------------------------------------------------------------------
# 라벨 묶음이 LABEL_JSON_SCHEMA 에 맞는지 검사한다. (SC-001)
# -in : bundle = 검사할 값 (보통 dict)
# -option : schema:dict = 검사 기준 (default=LABEL_JSON_SCHEMA)
# -out: ok:bool = True 면 통과
# -out: errors:list = 오류 문장 목록
#------------------------------------------------------------------
def validate_against_schema(bundle, schema:Optional[dict]=None) -> Tuple[bool, list]:
    if schema is None:
        schema = LABEL_JSON_SCHEMA
    errors = _check_value(bundle, schema, "label")
    return len(errors) == 0, errors


#------------------------------------------------------------------
# 결과 저장소의 분류 결과 하나로 라벨 묶음을 만들고 서명한다. (FR-001)
# -in : result:dict = ResultStore.get_result() 결과 (status='success' 여야 함)
# -in : key_id:str = 'k1'
# -in : secret:str = 서명 비밀값
# -out: bundle:dict = 서명된 moai.label/v1 묶음
#------------------------------------------------------------------
def build_label_bundle(result:dict, key_id:str, secret:str) -> dict:
    assert result, f'result is empty'
    assert result.get("status") == "success", f'result status is not success'

    rationale = result.get("rationale") or {}
    raw_probs = result.get("probs") or {}

    # 1) 확률 : 세 등급 모두 넣고 소수 4자리로 반올림 (빠진 등급은 0.0)
    probs:dict = {}
    for grade_label in GRADE_LABELS:
        probs[grade_label] = round(float(raw_probs.get(grade_label, 0.0)), PROBS_DECIMALS)

    # 2) 추정 세부 호수 : 빈 값이면 null
    estimated_item = rationale.get("estimated_item") or None

    # [bong][2026-12-16] MD-003 : 등급은 사람이 정한 최종 등급 우선 (자동 판정만 있으면 판정 등급 그대로)
    grade = effective_grade(result)
    label_name = GRADE_CODE_TO_LABEL.get(grade, result.get("label"))

    # 3) 묶음 (필드 순서는 보기 좋게, 서명은 정렬 JSON 이라 순서와 상관없음)
    bundle = {
        "schema": LABEL_SCHEMA,
        "request_id": result.get("request_id"),
        "doc_id": result.get("doc_id"),
        "content_sha256": result.get("content_sha256"),
        "grade": grade,                 # [bong][2026-12-16] MD-003 최종 등급 우선
        "label": label_name,
        "policy_item": rationale.get("policy_item", ""),
        "estimated_item": estimated_item,
        "probs": probs,
        "policy_version": result.get("policy_version"),
        "engine_version": result.get("engine_version"),
        "decided_at": result.get("created_at"),
        "review_status": result.get("review_status"),   # [bong][2026-12-16] MD-003 검토 상태 (트리아지 전 결과는 null)
    }

    # 4) 서명
    return sign_bundle(bundle=bundle, key_id=key_id, secret=secret)


#------------------------------------------------------------------
# 결과의 '지금 등급' : 사람이 정한 최종 등급(final_grade)이 있으면 그것, 없으면 AI 판정 등급(code)
# [bong][2026-12-16] 새로 추가 (MD-003) => 라벨 · 해시 조회 · stale 비교가 모두 같은 등급을 쓰게 한 곳에 모음
# -in : result:dict = ResultStore.get_result() 결과
# -out: grade:str = 'C' · 'S' · 'O' (없으면 None)
#------------------------------------------------------------------
def effective_grade(result:dict) -> Optional[str]:
    final_grade = result.get("final_grade")
    if final_grade in GRADE_CODE_TO_LABEL:
        return final_grade
    return result.get("code")


#------------------------------------------------------------------
# 라벨 묶음의 형식 · 서명을 검사한다. (본문 해시 · DB 비교는 부르는 쪽에서)
# -in : bundle = 받은 묶음 (dict 가 아니어도 됨 → bad_schema)
# -in : keys:dict = {'k1': '비밀값', ...} (예전 키도 넣어 두면 예전 라벨도 검증됨)
# -out: valid:bool = True 면 형식 · 서명 모두 통과
# -out: reason:str = 'ok' | 'bad_schema: …' | 'unknown_key' | 'signature_mismatch'
#------------------------------------------------------------------
def verify_bundle(bundle, keys:dict) -> Tuple[bool, str]:
    # 1) 형식
    schema_ok, schema_errors = validate_against_schema(bundle)
    if not schema_ok:
        return False, "bad_schema: " + "; ".join(schema_errors[:3])

    # 2) 키 찾기
    key_id = bundle["key_id"]
    secret = keys.get(key_id, "")
    if not secret:
        return False, "unknown_key"

    # 3) 서명 다시 계산해 비교 (compare_digest : 타이밍 공격 방지)
    expected_bundle = sign_bundle(bundle=copy.deepcopy(bundle), key_id=key_id, secret=secret)
    if not hmac.compare_digest(expected_bundle["signature"], str(bundle["signature"])):
        return False, "signature_mismatch"

    return True, "ok"
