#----------------------------------------------------------------------
# 동영상 VLM 직접 판정 — 모자이크 그림 + 받아쓴 대사를 VLM(8085)에 함께 넣어 C/S/O 를 바로 판정
# - 설치 : 없음 (표준 라이브러리만)
# - 실행 : from src.classifier.video_direct import classify_video_direct, merge_video_judge_settings
# - 출처 : doc/동영상판정방식비교_평가보고서_20261217.md (B 방식 29/30, 지금 방식 22/30)
#----------------------------------------------------------------------
# 왜 이렇게 판정하나:
#   => 예전(scene_text) 방식은 장면마다 VLM 이 설명글을 쓰고 그 글을 8082 LLM 이 판정했다.
#      설명글에 "군용 전차", "흉부 X레이" 라고 정확히 써도 LLM 은 IMAGE_RULES(무기 → C, 의료영상 → S)를 모르므로 O 를 냈다.
#      이미지(12-08) · CAD(12-15)처럼 그림을 VLM 이 규칙과 함께 직접 보게 한다.
#   => 대사를 빼면 대사가 등급을 정하는 영상을 하나도 못 맞혔다(0/6) → 대사를 같은 호출에 글로 함께 넣는다.
#   => 대사가 길면 DIRECT_CHUNK_CHARS 글자씩 구간으로 나눠(음성 단독 MD-017 과 같은 build_chunks) 구간마다
#      같은 모자이크와 함께 판정한다. 최종 등급 = 구간 중 최고, 확률 = noisy-OR (구간 하나면 그 확률 그대로).
#   => 개인정보 상향(PII_KEYWORDS)은 따로 하지 않는다. RULES(개인정보 → S, 대량 → C)가 프롬프트에 이미 들어가고,
#      비교 실험에서 따로 올린 상향이 보도자료를 S 로 잘못 올린 사례가 있었다.
#----------------------------------------------------------------------
# 호출 예시
# outcome, error = classify_video_direct(extract_result=worker_result, vlm_classifier=_g_vlm_classifier,
#                                        judge_settings=merge_video_judge_settings(settings["VIDEO"]))
# => outcome = {"code":"C", "label":"critical", "probs":{...}, "confidence":0.99, "chunk_count":1,
#               "deciding_chunk":{...} | None, "chunks":[...], "mosaic_b64":"...", "mime_type":"image/jpeg", ...}
#----------------------------------------------------------------------

import base64
import os

from src.classifier.audio_classifier import build_chunks, pick_deciding_chunk, format_range
from src.server.container_merge import combine_noisy_or, combined_to_probs

# 전역 변수들 선언
# ──────────────────────────────────────────────────────────────────────
JUDGE_MODE_DIRECT = "vlm_direct"     # 모자이크 + 대사 → VLM 직접 (기본)
JUDGE_MODE_SCENE_TEXT = "scene_text" # 장면 설명글 → 8082 LLM 화면만 · 소리만 · 통합 (예전 방식)
JUDGE_MODES = [JUDGE_MODE_DIRECT, JUDGE_MODE_SCENE_TEXT]

# VIDEO 절에서 이 판정이 쓰는 키의 기본값
DEFAULT_VIDEO_JUDGE_SETTINGS = {
    "JUDGE_MODE": JUDGE_MODE_DIRECT,  # vlm_direct | scene_text
    "DIRECT_CHUNK_CHARS": 4000,       # 대사 구간 하나의 최대 글자 수 (이보다 길면 구간을 나눠 여러 번 판정)
    "DIRECT_COMBINE_MIN_P": 0.0,      # noisy-OR 로 합칠 때 이보다 작은 구간 확률은 버림 (0 = 모두 씀)
}

IMAGE_NOTE = "그림은 동영상에서 뽑은 장면들을 시간 순서대로 이어 붙인 모자이크다."
TRANSCRIPT_HEADER = "[동영상 소리를 받아쓴 대사]"
NOTE_WITH_TRANSCRIPT = " 아래 '파일에서 뽑은 글' 은 이 동영상의 소리를 받아쓴 대사다. 그림과 대사를 함께 보고 판단한다."
NOTE_NO_TRANSCRIPT = " 이 동영상은 소리(대사)가 없다."

ERROR_NO_MOSAIC = 3101       # 워커 결과에 모자이크 그림이 없음 (판정할 그림이 없음)
ERROR_VLM_FAILED = 3102      # VLM 판정 실패


#------------------------------------------------------------------
# VIDEO 설정에서 이 판정이 쓰는 키를 기본값과 합친다. (모르는 JUDGE_MODE 는 기본값으로)
# -in : video_settings:dict = settings.yaml VIDEO 절 (None 이면 기본값만)
# -out: judge_settings:dict = {'JUDGE_MODE', 'DIRECT_CHUNK_CHARS', 'DIRECT_COMBINE_MIN_P'}
#------------------------------------------------------------------
def merge_video_judge_settings(video_settings:dict=None) -> dict:
    judge_settings = dict(DEFAULT_VIDEO_JUDGE_SETTINGS)
    if not video_settings:
        return judge_settings

    for key in DEFAULT_VIDEO_JUDGE_SETTINGS:
        if key in video_settings and video_settings[key] is not None:
            judge_settings[key] = video_settings[key]

    # 판정 방식 이름 정리 (대소문자 · 공백 무시), 모르는 값이면 기본값 + 경고
    mode = str(judge_settings["JUDGE_MODE"]).strip().lower()
    if mode not in JUDGE_MODES:
        print(f"[warn]merge_video_judge_settings=>모르는 VIDEO.JUDGE_MODE '{judge_settings['JUDGE_MODE']}' → {JUDGE_MODE_DIRECT} 로 판정")
        mode = JUDGE_MODE_DIRECT
    judge_settings["JUDGE_MODE"] = mode

    judge_settings["DIRECT_CHUNK_CHARS"] = int(judge_settings["DIRECT_CHUNK_CHARS"])
    judge_settings["DIRECT_COMBINE_MIN_P"] = float(judge_settings["DIRECT_COMBINE_MIN_P"])
    return judge_settings


#------------------------------------------------------------------
# 모자이크 그림 파일을 base64 로 읽는다.
# -in : mosaic_path:str = '/tmp/moai_decide_video/.../mosaic.jpg'
# -out: image_b64:str = '' 이면 파일 없음
# -out: mime_type:str = 'image/jpeg' | 'image/png'
#------------------------------------------------------------------
def read_mosaic(mosaic_path:str):
    if not mosaic_path or not os.path.exists(mosaic_path):
        return "", ""

    with open(mosaic_path, "rb") as image_file:
        image_b64 = base64.b64encode(image_file.read()).decode("ascii")

    # 확장자로 그림 종류 (워커는 jpg 를 만듦)
    mime_type = "image/jpeg"
    if mosaic_path.lower().endswith(".png"):
        mime_type = "image/png"
    return image_b64, mime_type


#------------------------------------------------------------------
# VLM 에 줄 안내 문장을 만든다. (대사 유무 · 구간 위치)
# -in : has_transcript:bool, chunk_index:int(0부터), chunk_count:int
# -out: image_note:str
#------------------------------------------------------------------
def build_image_note(has_transcript:bool, chunk_index:int=0, chunk_count:int=1) -> str:
    if not has_transcript:
        return IMAGE_NOTE + NOTE_NO_TRANSCRIPT

    image_note = IMAGE_NOTE + NOTE_WITH_TRANSCRIPT
    if chunk_count > 1:
        image_note += f" 대사가 길어 {chunk_count}구간으로 나눴고, 아래는 그중 {chunk_index + 1}번째 구간이다."
    return image_note


#------------------------------------------------------------------
# 그림 + (대사 한 구간) 으로 VLM 을 한 번 부른다.
# -in : vlm_classifier = VlmClassifier (classify_image_with_rules 를 씀 — 이미지 직접 판정과 같은 함수)
# -in : image_b64:str, mime_type:str, transcript_text:str = '' 이면 그림만
# -in : image_note:str
# -out: judged:dict = {code, label, probs, confidence} (실패면 {})
# -out: error:int = 0=성공, ERROR_VLM_FAILED=실패
#------------------------------------------------------------------
def _judge_once(vlm_classifier, image_b64:str, mime_type:str, transcript_text:str, image_note:str):
    context_text = ""
    if transcript_text:
        context_text = f"{TRANSCRIPT_HEADER}\n{transcript_text}"

    result = vlm_classifier.classify_image_with_rules(image_b64=image_b64, mime_type=mime_type,
                                                      context_text=context_text, image_note=image_note)
    if not result or result.get("status") != "success":
        error_text = ""
        if result:
            error_text = str(result.get("error", ""))
        print(f"[error]_judge_once=>VLM 직접 판정 실패: {error_text}")
        return {}, ERROR_VLM_FAILED

    judged = {
        "code": result.get("code", "O"),
        "label": result.get("label", "open"),
        "probs": dict(result.get("probs") or {}),
        "confidence": float(result.get("confidence", 0.0)),
    }
    return judged, 0


#------------------------------------------------------------------
# 동영상 하나를 VLM 직접 판정한다. (모자이크 읽기 → 대사 구간 나누기 → 구간마다 VLM → 합치기)
# -in : extract_result:dict = 동영상 워커 결과 (mosaic_path · transcript …)
# -in : vlm_classifier = VlmClassifier
# -in : judge_settings:dict = merge_video_judge_settings() 결과
# -out: outcome:dict = {
#         "code","label","probs","confidence",
#         "has_transcript": bool, "transcript_chars": int,
#         "chunk_count": int, "deciding_chunk": {index,start,end,range,code,label,confidence,text} | None,
#         "chunks": [{start,end,code,label,probs,confidence}],   # 글 없이
#         "combined": {C,S} | None, "mosaic_b64": str, "mime_type": str,
#       }
# -out: error:int = 0=성공, ERROR_NO_MOSAIC=모자이크 없음, ERROR_VLM_FAILED=VLM 실패
#------------------------------------------------------------------
def classify_video_direct(extract_result:dict, vlm_classifier, judge_settings:dict):
    assert isinstance(extract_result, dict), f'extract_result must be dict'
    assert vlm_classifier is not None, f'vlm_classifier is None'

    #==============================================================
    # 1) 모자이크 그림 읽기 (작업 폴더는 판정 뒤 지워지므로 base64 로 들고 있음 — 세부 호수 추정에도 씀)
    #==============================================================
    image_b64, mime_type = read_mosaic(extract_result.get("mosaic_path", ""))
    if not image_b64:
        print("[error]classify_video_direct=>모자이크 그림이 없습니다.")
        return {}, ERROR_NO_MOSAIC

    #==============================================================
    # 2) 대사 구간 나누기 (구간 경계 = 전사 조각 경계, 앞 구간 마지막 조각 1개를 겹침)
    #==============================================================
    transcript = extract_result.get("transcript") or []
    chunks = build_chunks(transcript=transcript, max_chars=judge_settings["DIRECT_CHUNK_CHARS"], overlap_segments=1)
    has_transcript = len(chunks) > 0

    transcript_chars = 0
    for segment in transcript:
        transcript_chars += len(str(segment.get("text", "") or "").strip())

    #==============================================================
    # 3) 구간마다 VLM 판정 (대사가 없으면 그림만 한 번)
    #==============================================================
    chunk_results:list = []
    if not has_transcript:
        note = build_image_note(has_transcript=False)
        judged, error = _judge_once(vlm_classifier=vlm_classifier, image_b64=image_b64, mime_type=mime_type,
                                    transcript_text="", image_note=note)
        if error != 0:
            return {}, error
        judged.update({"start": 0.0, "end": 0.0, "text": ""})
        chunk_results.append(judged)
    else:
        for chunk_index, chunk in enumerate(chunks):
            note = build_image_note(has_transcript=True, chunk_index=chunk_index, chunk_count=len(chunks))
            judged, error = _judge_once(vlm_classifier=vlm_classifier, image_b64=image_b64, mime_type=mime_type,
                                        transcript_text=chunk["text"], image_note=note)
            if error != 0:
                return {}, error
            judged.update({"start": chunk["start"], "end": chunk["end"], "text": chunk["text"]})
            chunk_results.append(judged)

    #==============================================================
    # 4) 결정 구간 · 확률 합치기 (음성 단독과 같은 규칙)
    #==============================================================
    deciding_index = pick_deciding_chunk(chunk_results)
    deciding = chunk_results[deciding_index]

    combined = None
    if len(chunk_results) == 1:
        probs = dict(deciding["probs"])      # 구간 하나 = VLM 확률 그대로
    else:
        probs_list:list = []
        for chunk_result in chunk_results:
            probs_list.append(chunk_result["probs"])
        combined = combine_noisy_or(probs_list=probs_list, min_p=judge_settings["DIRECT_COMBINE_MIN_P"])
        probs = combined_to_probs(combined)

    # 응답 · DB 에 남길 구간 요약 (대사 글은 뺌)
    chunk_summaries:list = []
    for chunk_result in chunk_results:
        chunk_summaries.append({
            "start": chunk_result["start"],
            "end": chunk_result["end"],
            "code": chunk_result["code"],
            "label": chunk_result["label"],
            "probs": chunk_result["probs"],
            "confidence": chunk_result["confidence"],
        })

    # 결정 구간 (대사가 있을 때만 — 그림만 판정했으면 None)
    deciding_chunk = None
    if has_transcript:
        deciding_chunk = {
            "index": deciding_index,
            "start": deciding["start"],
            "end": deciding["end"],
            "range": format_range(deciding["start"], deciding["end"]),
            "code": deciding["code"],
            "label": deciding["label"],
            "confidence": deciding["confidence"],
            "text": deciding["text"],          # 근거 발췌 · 세부 호수 추정에만 씀 (응답에는 INCLUDE_EXCERPT 확인 뒤)
        }

    outcome = {
        "code": deciding["code"],
        "label": deciding["label"],
        "probs": probs,
        "confidence": deciding["confidence"],
        "has_transcript": has_transcript,
        "transcript_chars": transcript_chars,
        "chunk_count": len(chunk_results),
        "deciding_chunk": deciding_chunk,
        "chunks": chunk_summaries,
        "combined": combined,
        "mosaic_b64": image_b64,
        "mime_type": mime_type,
    }
    return outcome, 0
