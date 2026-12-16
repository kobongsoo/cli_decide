#----------------------------------------------------------------------
# CAD 파일 C/S/O 판정 — 글은 LLM(8082), 그림은 VLM(8085) 으로 판정하고 더 엄한 등급을 고른다.
# - 설치 : 없음 (서버 파이썬 3.9 에서 실행, 추출은 cad_extractor 가 워커로 처리)
# - 실행 : from src.cad.cad_classifier import classify_cad
# - 출처 : src/server/app.py 의 _classify_document · _classify_image 흐름을 CAD 용으로 묶음
#----------------------------------------------------------------------
# 판정 방식 (settings.yaml CAD.VLM_MODE):
#   combined (기본, [bong][2026-12-15]) : 미리보기 그림 + 뽑은 글 + CAD_RULES 를 VLM 에 한 번에 넣어 판정
#                  => 사람이 도면을 볼 때처럼 형상과 표제란을 함께 본다. 그림 설명 생성(analyze_image)은 건너뜀 (빠름)
#                  => 그림이 없거나 VLM 이 없거나 실패하면 LLM 으로 글만 판정
#   auto          : 뽑은 글이 MIN_TEXT_CHARS 이상이면 LLM 만, 모자라면 미리보기 그림을 VLM 으로 (2026-12-15 첫 구현)
#                  => 3D STL 처럼 글이 거의 없는 파일은 그림으로 판정, 도면은 글로 판정 (VLM 은 느려서 필요할 때만)
#   always        : 글이 있으면 LLM, 그림이 있으면 VLM, 둘 다 하고 더 엄한 등급
#   never         : LLM 만 (글이 적어도 요약 글로 판정)
#
# 등급의 엄한 순서 : critical(C) > secure(S) > open(O)
#   => 두 판정이 다르면 더 엄한 쪽을 고른다 (보안 분류라 놓치는 쪽보다 과하게 잡는 쪽이 안전)
#----------------------------------------------------------------------
#
# 호출 예시
# from src.cad.cad_classifier import classify_cad
# outcome, error_code, error_message = classify_cad(
#     path='/Volumes/데이터/dataset/캐드/3d_stl/motor.stl', settings=settings,
#     llm_classifier=_g_classifier, vlm_classifier=_g_vlm_classifier, llm_ready_check=_check_llm_ready,
# )
# print(outcome['label'], outcome['confidence'], outcome['used'])
#----------------------------------------------------------------------

import base64
import inspect   # [bong][2026-12-16] MD-009 분류기가 새 인자를 받는지 확인
import os

from src.cad.cad_extractor import (
    extract_cad,
    remove_cad_work_dir,
    build_cad_config,
    ERROR_NOT_CAD,
    READABLE_FORMATS_TEXT,   # [bong][2026-12-15]
    ERROR_DOWNLOAD,
    ERROR_WORKER_TIMEOUT,
    ERROR_WORKER_MISSING,
    ERROR_WORKER_FAILED,   # [bong][2026-12-16] MD-008 워커가 보낸 오류 코드 존중
)
from src.policy.policy_loader import build_grade_detail, build_policy_reason
from src.classifier.vlm_prompt import build_titleblock_image_note   # [bong][2026-12-16] MD-009 두 번째 그림 안내
from src.cad.cad_markings import build_markings_rationale             # [bong][2026-12-16] MD-010 표시 신호 근거 문구

# 전역 상수 선언
# ──────────────────────────────────────────────────────────────────────
# 등급의 엄한 정도 (클수록 엄함)
GRADE_SEVERITY:dict = {
    "open": 0,
    "secure": 1,
    "critical": 2,
}

# 등급 → 코드
GRADE_TO_CODE:dict = {
    "critical": "C",
    "secure": "S",
    "open": "O",
}

EXCERPT_CHARS:int = 200   # 근거에 담을 도면 글 발췌 길이
MAX_MARKING_ITEMS:int = 20   # [bong][2026-12-16] MD-010 processing.cad.markings 에 담을 목록별 최대 개수 (응답 · DB 크기 보호)
COMBINED_MODE:str = "combined"   # [bong][2026-12-15] 그림 + 글 VLM 통합 판정 방식 이름


#------------------------------------------------------------------
# 추출 오류 코드를 응답 오류 코드 · 메시지로 바꾼다.
# -in : extract_error:int = extract_cad() 의 오류 코드 (예: 4003)
# -in : cad_result:dict = extract_cad() 결과 ('error' 사용)
# -out: error_code:str = 'EXTRACTION_ERROR' 등
# -out: error_message:str = 사람이 읽는 메시지
#------------------------------------------------------------------
def map_extract_error(extract_error:int, cad_result:dict):
    reason = cad_result.get("error", "")

    # [bong][2026-12-16] MD-008 : 워커가 오류 코드를 정해 보냈으면 그대로 (DWG 백엔드 none · 미리보기 없음 → UNSUPPORTED_FORMAT)
    worker_error_code = cad_result.get("error_code") or ""
    if extract_error == ERROR_WORKER_FAILED and worker_error_code:
        return worker_error_code, reason

    #-------------------------------------------------------------------
    if extract_error == ERROR_NOT_CAD:
        # [bong][2026-12-15] 읽는 형식을 함께 알림
        return "UNSUPPORTED_FORMAT", f"CAD 형식이 아닙니다: {reason} (읽는 형식: {READABLE_FORMATS_TEXT})"
    #-------------------------------------------------------------------
    elif extract_error == ERROR_DOWNLOAD:
        return "DL_ERROR", reason
    #-------------------------------------------------------------------
    elif extract_error == ERROR_WORKER_TIMEOUT:
        return "EXTRACTION_ERROR", reason
    #-------------------------------------------------------------------
    elif extract_error == ERROR_WORKER_MISSING:
        return "MODEL_ERROR", f"CAD 처리 도구가 준비되지 않았습니다: {reason}"
    #-------------------------------------------------------------------
    else:
        return "EXTRACTION_ERROR", f"CAD 파일 처리 실패: {reason}"


#------------------------------------------------------------------
# 이번 파일을 LLM · VLM 중 무엇으로 판정할지 정한다.
# -in : vlm_mode:str = 'auto' | 'always' | 'never'
# -in : has_text:bool = 글이 MIN_TEXT_CHARS 이상인지
# -in : has_image:bool = 미리보기 그림이 있는지
# -in : llm_available:bool = LLM 분류기를 쓸 수 있는지 (초기화 + 점검 통과)
# -in : vlm_available:bool = VLM 분류기를 쓸 수 있는지
# -out: use_llm:bool, use_vlm:bool
#------------------------------------------------------------------
def decide_judges(vlm_mode:str, has_text:bool, has_image:bool, llm_available:bool, vlm_available:bool):
    use_llm = False
    use_vlm = False

    # 1) 설정대로 고르기
    #-------------------------------------------------------------------
    if vlm_mode == COMBINED_MODE:
        # [bong][2026-12-15] 그림이 있으면 VLM 통합 판정만, 없으면 LLM
        use_vlm = has_image
        use_llm = not has_image
    #-------------------------------------------------------------------
    elif vlm_mode == "never":
        use_llm = True
    #-------------------------------------------------------------------
    elif vlm_mode == "always":
        use_llm = has_text
        use_vlm = has_image
    #-------------------------------------------------------------------
    else:   # auto
        use_llm = has_text
        use_vlm = (not has_text) and has_image

    # 2) 고른 쪽을 못 쓰면 다른 쪽으로 대신
    if use_vlm and not vlm_available:
        use_vlm = False
        use_llm = True        # VLM 이 없으면 (글이 적어도) 요약 글로 LLM 판정
    if use_llm and not llm_available:
        use_llm = False
        if has_image and vlm_available:
            use_vlm = True    # LLM 이 없으면 그림으로

    # 3) 아무것도 못 고르면 LLM (요약 글이라도 있음)
    if not use_llm and not use_vlm and llm_available:
        use_llm = True

    return use_llm, use_vlm


#------------------------------------------------------------------
# LLM 으로 요약 글을 판정한다.
# -in : llm_classifier = LLMClassifier (classify_with_rationale 사용)
# -in : llm_text:str = 워커가 만든 요약 글
# -out: judgement:dict = {'source', 'grade', 'code', 'confidence', 'probs', 'primary_reason', 'detail', 'keywords'}
#                        (실패하면 {})
# -out: error_message:str = 실패 이유
#------------------------------------------------------------------
def judge_with_llm(llm_classifier, llm_text:str):
    classify_result, classify_error = llm_classifier.classify_with_rationale(llm_text)
    if classify_error != 0:
        return {}, f"LLM 분류 실패 (code={classify_error})"

    rationale = classify_result.get("rationale", {})
    judgement = {
        "source": "llm",
        "grade": classify_result["grade"],
        "code": classify_result["code"],
        "confidence": classify_result["confidence"],
        "probs": classify_result["probs"],
        "primary_reason": rationale.get("primary_reason", ""),
        "detail": rationale.get("detail", ""),
        "keywords": rationale.get("keywords", []),
    }
    return judgement, ""


#------------------------------------------------------------------
# VLM 으로 미리보기 그림을 판정한다. (이미지 분류와 같은 함수 — 개인정보 상향 포함)
# -in : vlm_classifier = VLMClassifier (classify_image 사용)
# -in : image_path:str = 미리보기 PNG
# -out: judgement:dict = judge_with_llm 과 같은 형식 + 'pii_adjusted' (실패하면 {})
# -out: error_message:str = 실패 이유
#------------------------------------------------------------------
def judge_with_vlm(vlm_classifier, image_path:str):
    # 1) 그림 읽기 → base64
    with open(image_path, "rb") as f:
        image_bytes = f.read()
    image_b64 = base64.b64encode(image_bytes).decode("utf-8")

    # 2) VLM 판정
    try:
        vlm_result = vlm_classifier.classify_image(image_b64, "image/png")
    except Exception as e:
        return {}, f"VLM 분류 실패: {e}"

    if vlm_result.get("status") != "success":
        return {}, vlm_result.get("error", "VLM 분류 실패")

    analysis = vlm_result.get("image_analysis", {})
    classification = vlm_result.get("classification", {})
    grade = classification.get("grade", "open")
    probs = classification.get("probs", {})

    # 3) 근거 글
    description = analysis.get("description", "")
    primary_reason = "CAD 미리보기 그림 분석"
    if description:
        primary_reason = f"CAD 미리보기 그림 분석: {description[:100]}"

    detail = build_grade_detail(grade=grade, probs=probs)
    if classification.get("pii_adjusted"):
        detail += f" | 개인정보 감지로 등급 상향: {analysis.get('pii', '')[:100]}"

    judgement = {
        "source": "vlm",
        "grade": grade,
        "code": classification.get("code", GRADE_TO_CODE.get(grade, "O")),
        "confidence": classification.get("confidence", 0.0),
        "probs": probs,
        "primary_reason": primary_reason,
        "detail": detail,
        "keywords": [],
        "pii_adjusted": bool(classification.get("pii_adjusted")),
    }
    return judgement, ""


#------------------------------------------------------------------
# [bong][2026-12-16] MD-009 : 함수가 그 이름의 키워드 인자를 받는지 확인한다.
# -in : function = 확인할 함수 (예: vlm_classifier.classify_image_with_rules)
# -in : keyword:str = 'extra_images'
# -out: accepts:bool = True 면 받음 (**kwargs 로 받는 함수도 True)
#------------------------------------------------------------------
def accepts_keyword(function, keyword:str) -> bool:
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False
    if keyword in parameters:
        return True
    for parameter in parameters.values():
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            return True
    return False


#------------------------------------------------------------------
# [bong][2026-12-15] VLM 에 미리보기 그림 + 뽑은 글 + CAD_RULES 를 한 번에 주고 판정한다. (combined 방식)
# => 이미지 분류의 classify_image() 와 달리 그림 설명 생성(analyze_image, 최대 500토큰)을 건너뛰어 빠르다.
# => 규칙은 IMAGE_RULES 대신 정책의 CAD_RULES (없으면 IMAGE_RULES)
# -in : vlm_classifier = VLMClassifier (classify_image_with_rules 사용)
# -in : image_path:str = 미리보기 PNG
# -in : llm_text:str = 워커가 만든 요약 글
# -in : max_chars:int = 글 최대 길이 (예: 1500, LIMITS.MAX_DOC_CHARS)
# -option : extra_image_paths:list = [bong][2026-12-16] MD-009 함께 넣을 그림 (default=None → 미리보기 한 장)
#           => 예) ['.../titleblock.png'] 표제란 고해상도 크롭 (FR-003)
# -option : image_note:str = [bong][2026-12-16] MD-009 그림 안내 글 (default="")
# -out: judgement:dict = judge_with_llm 과 같은 형식 (실패하면 {})
# -out: error_message:str = 실패 이유
#------------------------------------------------------------------
def judge_with_vlm_combined(vlm_classifier, image_path:str, llm_text:str, max_chars:int,
                            extra_image_paths:list=None, image_note:str=""):
    # 1) 그림 읽기 → base64
    with open(image_path, "rb") as f:
        image_bytes = f.read()
    image_b64 = base64.b64encode(image_bytes).decode("utf-8")

    # 1-1) [bong][2026-12-16] MD-009 함께 넣을 그림 (표제란 크롭)
    extra_images:list = []
    if extra_image_paths:
        for extra_path in extra_image_paths:
            with open(extra_path, "rb") as f:
                extra_images.append((base64.b64encode(f.read()).decode("utf-8"), "image/png"))

    # 2) 글 자르기 (문서와 같은 한도)
    context_text = llm_text
    is_truncated = False
    if max_chars > 0 and len(context_text) > max_chars:
        context_text = context_text[:max_chars]
        is_truncated = True

    # 3) CAD 규칙 (정책에 없으면 이미지 규칙)
    policy = getattr(vlm_classifier, "policy", None)
    cad_rules = getattr(policy, "cad_rules", [])
    rules_title = "CAD 판단 규칙"
    if not cad_rules:
        cad_rules = getattr(policy, "image_rules", [])
        rules_title = "이미지 판단 규칙"

    # 4) VLM 판정 (첫 토큰 A/B/C logits)
    try:
        # [bong][2026-12-16] MD-009 : 크롭이 있을 때만 새 인자를 넘김 (없으면 예전 호출 그대로 — 시험용 가짜 분류기 호환)
        #   => 분류기가 extra_images 인자를 받지 못하면(다른 VLM 분류기 · 시험용 가짜) 미리보기 한 장으로 예전처럼
        extra_kwargs:dict = {}
        if extra_images and accepts_keyword(function=vlm_classifier.classify_image_with_rules, keyword="extra_images"):
            extra_kwargs["extra_images"] = extra_images
            extra_kwargs["image_note"] = image_note
        else:
            extra_images = []
        vlm_result = vlm_classifier.classify_image_with_rules(
            image_b64, "image/png",
            context_text=context_text, rules_override=cad_rules, rules_title=rules_title,
            **extra_kwargs,
        )
    except Exception as e:
        return {}, f"VLM 통합 판정 실패: {e}"

    if vlm_result.get("status") != "success":
        return {}, vlm_result.get("error", "VLM 통합 판정 실패")

    grade = vlm_result.get("label", "open")
    probs = vlm_result.get("probs", {})

    detail = build_grade_detail(grade=grade, probs=probs)
    if is_truncated:
        detail += f" | 글이 길어 앞 {max_chars}자만 함께 봄"
    if vlm_result.get("stitched"):
        detail += " | 표제란 확대 그림을 미리보기와 이어 붙여 한 장으로 봄"   # [bong][2026-12-16] MD-009 대체 경로

    judgement = {
        "source": "vlm_combined",
        "grade": grade,
        "code": vlm_result.get("code", GRADE_TO_CODE.get(grade, "O")),
        "confidence": vlm_result.get("confidence", 0.0),
        "probs": probs,
        "primary_reason": "CAD 미리보기 그림 + 도면 글 VLM 통합 판정",
        "detail": detail,
        "keywords": [],
        "images": len(extra_images) + 1,   # [bong][2026-12-16] MD-009 VLM 에 넣은 그림 수
    }
    return judgement, ""


#------------------------------------------------------------------
# [bong][2026-12-16] MD-008 : 결과 processing.cad 에 남길 CAD 정보
# -out: info:dict = {'format', 'kind', 'dwg_backend', 'dwg_source', 'preview_px', 'preview_format', 'fallback_reason'} (값 있는 것만)
#------------------------------------------------------------------
def cad_processing_info(cad_result:dict) -> dict:
    meta = cad_result.get("meta", {}) or {}
    info = {"format": cad_result.get("format", ""), "kind": cad_result.get("kind", "")}
    for key in ("dwg_backend", "dwg_source", "preview_px", "preview_format", "fallback_reason"):
        if meta.get(key):
            info[key] = meta[key]

    #==============================================================
    # [bong][2026-12-16] MD-009 : 표제란 영역 글 수 · 크롭 사용 여부 · 사유 · 영역 좌표 (FR-005)
    #   => 크롭하면 titleblock_crop_reason (forced | no_text_high_ink),
    #      안 하면 titleblock_crop_skipped (off | text_available | low_ink | no_extents | error | not_rendered)
    #==============================================================
    titleblock = cad_result.get("titleblock", {}) or {}
    if titleblock:
        info["titleblock_text_count"] = titleblock.get("text_count", 0)
        info["titleblock_crop"] = bool(titleblock.get("crop", False))
        crop_reason = titleblock.get("crop_reason", "")
        if titleblock.get("crop"):
            info["titleblock_crop_reason"] = crop_reason
            info["titleblock_region"] = titleblock.get("crop_region", [])
            info["titleblock_ink_ratio"] = titleblock.get("crop_ink_ratio", 0.0)
            info["titleblock_candidate"] = titleblock.get("crop_candidate_name", "")
        else:
            info["titleblock_crop_skipped"] = crop_reason
            if titleblock.get("text_region"):
                info["titleblock_region"] = titleblock.get("text_region", [])

    #==============================================================
    # [bong][2026-12-16] MD-010 : 표시 신호 (긍정 · 부정 · 외부 참조가 하나라도 있을 때만)
    #   => review_grade 는 트리아지(marking_not_supported)가 읽는다 (app._marking_review_grade)
    #==============================================================
    markings = cad_result.get("markings", {}) or {}
    has_any_marking = bool(markings.get("keywords_found")) or bool(markings.get("negated")) or bool(markings.get("xrefs"))
    if has_any_marking:
        info["markings"] = {
            "marking_grade": markings.get("marking_grade"),
            "review_grade": markings.get("review_grade"),
            "layers_flagged": (markings.get("layers_flagged") or [])[:MAX_MARKING_ITEMS],
            "xrefs": (markings.get("xrefs") or [])[:MAX_MARKING_ITEMS],
            "attr_tags_flagged": (markings.get("attr_tags_flagged") or [])[:MAX_MARKING_ITEMS],
            "keywords_found": (markings.get("keywords_found") or [])[:MAX_MARKING_ITEMS],
            "negated": (markings.get("negated") or [])[:MAX_MARKING_ITEMS],
            "step_security": (markings.get("step_security") or [])[:MAX_MARKING_ITEMS],
            "keywords_found_count": len(markings.get("keywords_found") or []),
            "negated_count": len(markings.get("negated") or []),
        }
    if cad_result.get("llm_text_truncated"):
        info["llm_text_truncated"] = True   # [bong][2026-12-16] MD-010 판정 글이 글자 수 상한에 잘림
    return info


#------------------------------------------------------------------
# [bong][2026-12-16] MD-010 : 워커에 넘길 표시 사전 설정을 정한다.
# => 넘겨받은 정책 → VLM 분류기의 정책 → LLM 분류기의 정책 순서로 찾고, 정책에 표시 사전이 없으면 None (워커 기본 사전)
# -in : policy = CsoPolicy (None 이어도 됨), llm_classifier · vlm_classifier = 분류기 (None 이어도 됨)
# -out: marking_config:dict|None = {'keywords', 'negations', 'window'}
#------------------------------------------------------------------
def resolve_marking_config(policy, llm_classifier, vlm_classifier):
    candidates:list = [policy, getattr(vlm_classifier, "policy", None), getattr(llm_classifier, "policy", None)]
    for candidate in candidates:
        if candidate is None or not hasattr(candidate, "cad_marking_config"):
            continue
        return candidate.cad_marking_config()
    return None


#------------------------------------------------------------------
# 판정 여러 개 중 가장 엄한 등급을 고른다. (같으면 확신도가 높은 쪽)
# -in : judgements:list = [judgement, ...] (1개 이상)
# -out: chosen:dict = 고른 판정
#------------------------------------------------------------------
def pick_strictest(judgements:list) -> dict:
    assert judgements, f'judgements is empty'

    chosen = judgements[0]
    for judgement in judgements[1:]:
        chosen_severity = GRADE_SEVERITY.get(chosen["grade"], 0)
        new_severity = GRADE_SEVERITY.get(judgement["grade"], 0)

        is_stricter = new_severity > chosen_severity
        is_same_but_surer = new_severity == chosen_severity and judgement["confidence"] > chosen["confidence"]
        if is_stricter or is_same_but_surer:
            chosen = judgement

    return chosen


#------------------------------------------------------------------
# CAD 파일 하나를 C/S/O 로 판정한다. (추출 → LLM/VLM 판정 → 가장 엄한 등급 → 작업 폴더 정리)
# -in : path:str = 로컬 경로 또는 URL
# -in : settings:dict = settings.yaml 전체
# -in : llm_classifier = LLMClassifier (None 이면 LLM 못 씀)
# -in : vlm_classifier = VLMClassifier (None 이면 VLM 못 씀)
# -option : llm_ready_check = LLM 점검 함수 (호출하면 (allowed:bool, message:str)), None 이면 점검 안 함
# -out: outcome:dict = {
#         'label', 'code', 'confidence', 'probs',
#         'primary_reason', 'detail', 'policy_item', 'keywords',
#         'extracted_text_length', 'used':['llm','vlm'], 'format', 'kind'
#       } (실패하면 {})
# -out: error_code:str = "" 이면 성공, 그 외 'EXTRACTION_ERROR' · 'MODEL_ERROR' 등
# -out: error_message:str = 오류 메시지
#------------------------------------------------------------------
def classify_cad(path:str, settings:dict, llm_classifier, vlm_classifier, llm_ready_check=None, item_estimator=None,
                 policy=None):
    # [bong][2026-12-16] MD-010 : policy 인자 — 표시 사전(CAD_MARKING_*)을 워커에 넘기려고 (None 이면 분류기의 정책)
    assert path, f'path is empty'

    cad_cfg = build_cad_config(settings=settings)
    cad_result:dict = {}

    try:
        # 1) 추출 (워커) — [bong][2026-12-16] MD-010 표시 사전 전달
        #    => 사전은 extract_cad 가 marking_config 인자를 받을 때만 넘김 (시험에서 바꿔 끼운 가짜 추출기 호환)
        marking_config = resolve_marking_config(policy=policy, llm_classifier=llm_classifier, vlm_classifier=vlm_classifier)
        extract_kwargs:dict = {}
        if marking_config is not None and accepts_keyword(function=extract_cad, keyword="marking_config"):
            extract_kwargs["marking_config"] = marking_config
        cad_result, extract_error = extract_cad(path=path, settings=settings, **extract_kwargs)
        if extract_error != 0:
            error_code, error_message = map_extract_error(extract_error=extract_error, cad_result=cad_result)
            return {}, error_code, error_message

        llm_text = cad_result.get("llm_text", "")
        content_chars = cad_result.get("content_chars", 0)
        image_path = cad_result.get("image_path", "")

        # [bong][2026-12-16] MD-008 : DWG 내장 미리보기로 판정하면 VLM 에 '저해상도 미리보기' 임을 알림 (plan 결정 5)
        cad_meta = cad_result.get("meta", {}) or {}
        is_dwg_preview = cad_meta.get("dwg_source") == "embedded_preview"
        if is_dwg_preview:
            preview_px = cad_meta.get("preview_px") or [0, 0]
            llm_text = (f"[알림] 이 그림은 DWG 파일 안에 저장된 저해상도 미리보기({preview_px[0]}×{preview_px[1]}px)입니다. "
                        "마지막으로 저장할 때의 화면이라 도면 전체가 아닐 수 있고 작은 글자는 읽기 어렵습니다. "
                        "보이는 표식 · 제목 · 도면 모양으로 판단하세요.\n" + llm_text)

        # [bong][2026-12-16] MD-009 : 표제란 크롭 그림 (워커가 만들었을 때만)
        titleblock_info = cad_result.get("titleblock", {}) or {}
        titleblock_image_path = cad_result.get("titleblock_image_path", "") or ""
        has_titleblock_crop = bool(titleblock_image_path) and os.path.exists(titleblock_image_path)

        # 2) 쓸 수 있는 판정기 확인
        llm_available = llm_classifier is not None
        llm_block_message = ""
        if llm_available and llm_ready_check is not None:
            llm_allowed, llm_block_message = llm_ready_check()
            llm_available = llm_allowed
        vlm_available = vlm_classifier is not None

        # 3) 무엇으로 판정할지
        has_text = content_chars >= cad_cfg["min_text_chars"]
        has_image = bool(image_path) and os.path.exists(image_path)
        use_llm, use_vlm = decide_judges(
            vlm_mode=cad_cfg["vlm_mode"], has_text=has_text, has_image=has_image,
            llm_available=llm_available, vlm_available=vlm_available,
        )
        if not use_llm and not use_vlm:
            message = "CAD 판정에 쓸 모델이 없습니다 (LLM 점검 실패 또는 미초기화, VLM 없음 또는 그림 없음)."
            if llm_block_message:
                message += f" {llm_block_message}"
            return {}, "MODEL_ERROR", message

        # 4) 판정
        judgements:list = []
        failure_messages:list = []

        if use_llm:
            judgement, failure = judge_with_llm(llm_classifier=llm_classifier, llm_text=llm_text)
            if judgement:
                judgements.append(judgement)
            else:
                failure_messages.append(failure)

        if use_vlm:
            #==============================================================
            # [bong][2026-12-15] combined 면 그림 + 글 통합 판정, 그 외(auto · always)는 그림만 보는 예전 방식
            #==============================================================
            if cad_cfg["vlm_mode"] == COMBINED_MODE:
                max_doc_chars = settings.get("LIMITS", {}).get("MAX_DOC_CHARS", 1500)
                #==============================================================
                # [bong][2026-12-16] MD-009 : 표제란 크롭이 있으면 두 번째 그림 + 안내 글 (FR-003)
                #==============================================================
                crop_kwargs:dict = {}
                if has_titleblock_crop:
                    crop_kwargs["extra_image_paths"] = [titleblock_image_path]
                    crop_kwargs["image_note"] = build_titleblock_image_note(
                        region_name=titleblock_info.get("crop_candidate_name", ""))
                judgement, failure = judge_with_vlm_combined(
                    vlm_classifier=vlm_classifier, image_path=image_path,
                    llm_text=llm_text, max_chars=max_doc_chars, **crop_kwargs,
                )
            else:
                judgement, failure = judge_with_vlm(vlm_classifier=vlm_classifier, image_path=image_path)

            if judgement:
                judgements.append(judgement)
            else:
                failure_messages.append(failure)
                #==============================================================
                # [bong][2026-12-15] VLM 이 실패했는데 LLM 은 안 했으면 LLM 으로 다시 (판정 없이 끝나지 않게)
                #==============================================================
                if not use_llm and llm_available:
                    print(f"[warn]classify_cad=>VLM 실패, LLM 으로 대신 판정: {failure}")
                    judgement, failure = judge_with_llm(llm_classifier=llm_classifier, llm_text=llm_text)
                    if judgement:
                        judgements.append(judgement)
                    else:
                        failure_messages.append(failure)

        if not judgements:
            return {}, "MODEL_ERROR", " / ".join(failure_messages)

        # 5) 가장 엄한 등급
        chosen = pick_strictest(judgements=judgements)

        # 6) 근거 글
        #    => '조문 범위 | 등급 설명(확률) | CAD 정보 | 판정 방법 | (발췌)'
        policy_item, policy_reason = build_policy_reason(grade=chosen["grade"])
        used_sources:list = []
        for judgement in judgements:
            used_sources.append(judgement["source"])

        detail_parts:list = [policy_reason]
        if chosen["detail"]:
            detail_parts.append(chosen["detail"])

        file_format = cad_result.get("format", "")
        kind = cad_result.get("kind", "")
        format_name = file_format.upper()
        if file_format == "fcstd":
            format_name = "FreeCAD(FCStd)"   # [bong][2026-12-15]
        kind_name = kind.upper()
        if kind == "native":
            # [bong][2026-12-15] 상용 원본 : 'SolidWorks 부품(SLDPRT) 내장 미리보기' 처럼 보이게
            format_name = cad_result.get("meta", {}).get("program", format_name)
            kind_name = "내장 미리보기"
        if is_dwg_preview:
            kind_name = "내장 미리보기"   # [bong][2026-12-16] MD-008
        detail_parts.append(f"CAD {format_name} {kind_name} · 뽑은 글 {content_chars}자")
        #==============================================================
        # [bong][2026-12-16] MD-008 : 미리보기 판정 한계 · 대체 사실을 근거에 (US4 수용 1 · 5)
        #==============================================================
        if is_dwg_preview:
            preview_px = cad_meta.get("preview_px") or [0, 0]
            detail_parts.append(f"DWG 내장 미리보기(저해상도 {preview_px[0]}×{preview_px[1]}px {cad_meta.get('preview_format', '')})로 판정 "
                                "— 도각 세부는 확인 못 함, 마지막 저장 때 화면이라 도면 전체가 아닐 수 있음")
            if cad_meta.get("fallback_reason"):
                detail_parts.append(f"DWG 변환기 대신 미리보기 사용 ({cad_meta['fallback_reason']})")

        #==============================================================
        # [bong][2026-12-16] MD-010 : 표시 신호 요약 · '표시 있으나 내용 근거 부족' · 긍정/부정 충돌 (FR-005, US1 · US2)
        #   => 표시만으로 등급을 올리지 않는다 (CAD_RULES). 검토로 보낼지는 서버 트리아지가 최종 등급으로 정함
        #==============================================================
        markings = cad_result.get("markings", {}) or {}
        marking_parts = build_markings_rationale(markings=markings, judged_code=chosen.get("code", GRADE_TO_CODE.get(chosen["grade"], "O")))
        detail_parts.extend(marking_parts)
        if cad_result.get("llm_text_truncated"):
            detail_parts.append(f"판정 글이 길어 앞 {cad_cfg['max_doc_chars']}자만 씀 (표시 신호 · 표제란 글을 앞에 둠)")

        if len(judgements) > 1:
            # 두 판정 결과를 모두 밝힘
            summary_parts:list = []
            for judgement in judgements:
                summary_parts.append(f"{judgement['source'].upper()}={judgement['grade']}")
            detail_parts.append(f"판정: {', '.join(summary_parts)} → 더 엄한 {chosen['grade']}")
        elif chosen["source"] == "vlm_combined":
            detail_parts.append("판정: 미리보기 그림 + 도면 글 VLM 통합 판정")   # [bong][2026-12-15]
        elif chosen["source"] == "llm":
            detail_parts.append("판정: 도면 글로 LLM 판정")
        else:
            detail_parts.append("판정: 글이 적어 미리보기 그림으로 VLM 판정")

        #==============================================================
        # [bong][2026-12-16] MD-009 : 표제란 확대 · 판독 (US1 수용 1 · US2)
        #   => VLM 통합 판정에 크롭 그림을 실제로 넣었을 때만 (LLM 대신 판정 등은 크롭을 안 봄)
        #==============================================================
        crop_used_in_judgement = has_titleblock_crop and chosen.get("source") == "vlm_combined" and chosen.get("images", 1) > 1
        titleblock_reading:dict = {}
        if crop_used_in_judgement:
            region_ko = titleblock_info.get("crop_candidate_name_ko", "") or "표제란 후보 영역"
            detail_parts.append(f"표제란 확대 그림({region_ko}, {titleblock_info.get('crop_reason', '')})을 함께 봄")
            if cad_cfg["titleblock_read"] and vlm_classifier is not None and hasattr(vlm_classifier, "read_titleblock"):
                with open(titleblock_image_path, "rb") as f:
                    crop_b64 = base64.b64encode(f.read()).decode("utf-8")
                titleblock_reading = vlm_classifier.read_titleblock(crop_b64, "image/png")
                if titleblock_reading.get("fields_text"):
                    detail_parts.append(f"표제란 판독: {titleblock_reading['fields_text']}")
                else:
                    detail_parts.append("표제란 판독 불가")   # spec Edge Case : 크롭도 못 읽으면

        include_excerpt = settings.get("SECURITY", {}).get("INCLUDE_EXCERPT", True)
        texts = cad_result.get("texts", [])
        if include_excerpt and texts:
            excerpt = " / ".join(texts)[:EXCERPT_CHARS]
            detail_parts.append(f"도면 글: {excerpt}")

        #==============================================================
        # [bong][2026-12-15] 세부 호수 추정 (참고용) — 미리보기 그림은 작업 폴더를 지우기 전인 여기서만 쓸 수 있다
        #==============================================================
        item_estimate = None
        if item_estimator is not None and chosen["grade"] != "open":
            estimate_image_b64 = None
            if image_path and os.path.exists(image_path):
                with open(image_path, "rb") as f:
                    estimate_image_b64 = base64.b64encode(f.read()).decode("utf-8")
            item_estimate = item_estimator.estimate(
                grade=chosen["grade"], text=llm_text, kind="CAD 도면 · 3D 모델", image_b64=estimate_image_b64,
            )

        outcome = {
            "item_estimate": item_estimate,   # [bong][2026-12-15] 세부 호수 추정 결과 (없으면 None)
            "label": chosen["grade"],
            "code": chosen["code"],
            "confidence": chosen["confidence"],
            "probs": chosen["probs"],
            "primary_reason": chosen["primary_reason"],
            "detail": " | ".join(detail_parts),
            "policy_item": policy_item,
            "keywords": chosen.get("keywords", []),
            "extracted_text_length": content_chars,
            "used": used_sources,
            "format": file_format,
            "kind": kind,
            "material_text": llm_text,   # [bong][2026-12-16] MD-004 택소노미 판정에 같은 글을 다시 씀 (추출 1회)
            "cad": cad_processing_info(cad_result=cad_result),   # [bong][2026-12-16] MD-008 결과 processing.cad
        }
        #==============================================================
        # [bong][2026-12-16] MD-009 : 판정에 크롭을 실제로 넣었는지 · 판독 결과를 processing.cad 에도
        #==============================================================
        if outcome["cad"].get("titleblock_crop"):
            outcome["cad"]["titleblock_crop_used"] = bool(crop_used_in_judgement)
        if titleblock_reading:
            outcome["cad"]["titleblock_reading"] = titleblock_reading.get("fields_text", "")
            outcome["cad"]["titleblock_read_sec"] = titleblock_reading.get("elapsed_sec", 0.0)
        return outcome, "", ""

    finally:
        # 7) 작업 폴더 정리 (성공 · 실패 모두)
        remove_cad_work_dir(cad_result=cad_result, settings=settings)
