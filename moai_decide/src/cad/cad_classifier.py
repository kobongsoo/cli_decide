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
)
from src.policy.policy_loader import build_grade_detail, build_policy_reason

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
# [bong][2026-12-15] VLM 에 미리보기 그림 + 뽑은 글 + CAD_RULES 를 한 번에 주고 판정한다. (combined 방식)
# => 이미지 분류의 classify_image() 와 달리 그림 설명 생성(analyze_image, 최대 500토큰)을 건너뛰어 빠르다.
# => 규칙은 IMAGE_RULES 대신 정책의 CAD_RULES (없으면 IMAGE_RULES)
# -in : vlm_classifier = VLMClassifier (classify_image_with_rules 사용)
# -in : image_path:str = 미리보기 PNG
# -in : llm_text:str = 워커가 만든 요약 글
# -in : max_chars:int = 글 최대 길이 (예: 1500, LIMITS.MAX_DOC_CHARS)
# -out: judgement:dict = judge_with_llm 과 같은 형식 (실패하면 {})
# -out: error_message:str = 실패 이유
#------------------------------------------------------------------
def judge_with_vlm_combined(vlm_classifier, image_path:str, llm_text:str, max_chars:int):
    # 1) 그림 읽기 → base64
    with open(image_path, "rb") as f:
        image_bytes = f.read()
    image_b64 = base64.b64encode(image_bytes).decode("utf-8")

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
        vlm_result = vlm_classifier.classify_image_with_rules(
            image_b64, "image/png",
            context_text=context_text, rules_override=cad_rules, rules_title=rules_title,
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

    judgement = {
        "source": "vlm_combined",
        "grade": grade,
        "code": vlm_result.get("code", GRADE_TO_CODE.get(grade, "O")),
        "confidence": vlm_result.get("confidence", 0.0),
        "probs": probs,
        "primary_reason": "CAD 미리보기 그림 + 도면 글 VLM 통합 판정",
        "detail": detail,
        "keywords": [],
    }
    return judgement, ""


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
def classify_cad(path:str, settings:dict, llm_classifier, vlm_classifier, llm_ready_check=None, item_estimator=None):
    assert path, f'path is empty'

    cad_cfg = build_cad_config(settings=settings)
    cad_result:dict = {}

    try:
        # 1) 추출 (워커)
        cad_result, extract_error = extract_cad(path=path, settings=settings)
        if extract_error != 0:
            error_code, error_message = map_extract_error(extract_error=extract_error, cad_result=cad_result)
            return {}, error_code, error_message

        llm_text = cad_result.get("llm_text", "")
        content_chars = cad_result.get("content_chars", 0)
        image_path = cad_result.get("image_path", "")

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
                judgement, failure = judge_with_vlm_combined(
                    vlm_classifier=vlm_classifier, image_path=image_path,
                    llm_text=llm_text, max_chars=max_doc_chars,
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
        detail_parts.append(f"CAD {format_name} {kind_name} · 뽑은 글 {content_chars}자")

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
        }
        return outcome, "", ""

    finally:
        # 7) 작업 폴더 정리 (성공 · 실패 모두)
        remove_cad_work_dir(cad_result=cad_result, settings=settings)
