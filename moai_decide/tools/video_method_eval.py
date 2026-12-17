#----------------------------------------------------------------------
# 동영상 판정 방식 비교 실험 (지금 방식 vs VLM 직접 판정)
# - 설치 : 서버와 같은 환경 (moai_decide/.venv) — 새 패키지 없음
# - 실행 : cd moai_decide && .venv/bin/python tools/video_method_eval.py \
#            --data /Volumes/데이터/dataset/동영상평가 --out <결과폴더>
# - 필요 서버 : LLM 8082 (C/S/O LoRA), VLM 8085 (Qwen4)
# - 만든 날 : 2026-12-17
#----------------------------------------------------------------------
# 같은 추출 결과(장면 · 모자이크 · 받아쓰기)를 한 번만 만들고, 네 방식으로 판정해 비교한다.
#   A 지금 방식   : 장면마다 VLM 설명글 → 8082 LLM 화면만 · 소리만 · 통합 → 가장 엄한 등급 + 개인정보 상향
#                   (VideoClassifier.classify_video 그대로, 서버 동작과 같음)
#   B VLM 직접    : 모자이크 1장 + 받아쓴 대사 + RULES + IMAGE_RULES → VLM(8085) 첫 토큰 확률 (이미지 · CAD 방식)
#   C VLM 화면만  : 모자이크 1장만 → VLM 직접 (대사 없이 — 화면이 얼마나 하는지 보려고)
#   D 나눠서 엄한 쪽 : C(화면 VLM 직접) 와 대사만 8082 LoRA 판정 중 더 엄한 등급 (음성 단독 MD-017 과 같은 대사 판정)
#----------------------------------------------------------------------
# 결과 : <out>/results.jsonl (동영상마다 네 방식 등급 · 확률 · 시간), <out>/summary.json, 화면 출력 표
#----------------------------------------------------------------------

import argparse
import base64
import json
import os
import sys
import time

import yaml   # pip install PyYAML

# 서버 루트(moai_decide)를 import 경로에 넣음 (tools/ 에서 실행하므로)
SERVER_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, SERVER_ROOT)

from src.policy.policy_loader import load_policy
from src.classifier.llm_classifier import LlmClassifier
from src.classifier.vlm_classifier import VlmClassifier
from src.classifier.video_classifier import VideoClassifier
from src.extractor.video_extractor import build_worker_config, run_worker

# 전역 변수들 선언
#----------------------------------------------------------------------
GRADE_RANK = {"O": 0, "S": 1, "C": 2}                 # 클수록 엄한 등급
CODE_TO_LABEL = {"C": "critical", "S": "secure", "O": "open"}
METHODS = ["A", "B", "C", "D"]                        # 비교할 방식
METHOD_NAMES = {
    "A": "지금 방식 (장면 설명글 → LLM 3단계)",
    "B": "VLM 직접 (모자이크 + 대사)",
    "C": "VLM 직접 (모자이크만)",
    "D": "화면 VLM 직접 + 대사 LoRA, 엄한 쪽",
}
# VLM 직접 판정 때 그림 · 글이 무엇인지 알려 주는 안내 (B · C)
IMAGE_NOTE = "그림은 동영상에서 뽑은 장면들을 시간 순서대로 이어 붙인 모자이크다."
TRANSCRIPT_HEADER = "[동영상 소리를 받아쓴 대사]"


#------------------------------------------------------------------
# 설정 · 정책을 읽고 분류기 세 개를 만든다. (서버 startup 과 같은 인자)
# -out: settings:dict, llm:LlmClassifier, vlm:VlmClassifier, video:VideoClassifier
#------------------------------------------------------------------
def build_classifiers():
    settings_path = os.path.join(SERVER_ROOT, "config", "settings.yaml")
    with open(settings_path, "r", encoding="utf-8") as settings_file:
        settings = yaml.safe_load(settings_file)

    # 정책 (cso_policy.yaml)
    policy_path = os.path.join(SERVER_ROOT, settings["POLICY"]["PATH"])
    policy, error = load_policy(policy_path)
    assert error == 0, f'policy load failed: {error}'

    models = settings["MODELS"]
    classifier_settings = settings.get("CLASSIFIER", {})

    # 8082 LLM (C/S/O LoRA) — 문서 판정과 같은 분류기
    llm = LlmClassifier(policy=policy, base_url=models["LLM_BASE_URL"], model=models["LLM_MODEL"],
                        bias=float(classifier_settings.get("BIAS", 10.0)),
                        top_logprobs=int(classifier_settings.get("TOP_LOGPROBS", 11)))

    # 8085 VLM 직접 판정기 (이미지 · CAD 가 쓰는 것)
    vlm = VlmClassifier(policy=policy, vlm_base_url=models["VLM_BASE_URL"], vlm_model=models.get("VLM_MODEL", ""),
                        llm_base_url=models["LLM_BASE_URL"], llm_model=models["LLM_MODEL"])

    # 지금 동영상 분류기
    # => 서버는 vlm_model 을 주지 않아 자동 감지한다. 8085 에 다른 모델이 올라가 있을 때 생기는 문제를 피하려고 여기서는 설정값을 줌
    video = VideoClassifier(policy=policy, vlm_base_url=models["VLM_BASE_URL"], llm_base_url=models["LLM_BASE_URL"],
                            vlm_model=models.get("VLM_MODEL", ""), llm_model=models["LLM_MODEL"])
    return settings, llm, vlm, video


#------------------------------------------------------------------
# 동영상 하나를 추출한다. (워커 subprocess, 결과는 캐시 폴더에 남겨 다시 쓸 수 있게)
# -in : video_path:str = '/Volumes/데이터/dataset/동영상평가/videos/c01_tank_neutral.mp4'
# -in : cache_dir:str = '<out>/extract/c01_tank_neutral'
# -in : settings:dict = settings.yaml 내용
# -out: extract_result:dict = 워커 결과 (scenes · mosaic_path · transcript …), 실패면 {}
# -out: elapsed_sec:float = 추출 시간 (캐시를 썼으면 0.0)
#------------------------------------------------------------------
def extract_once(video_path:str, cache_dir:str, settings:dict):
    assert os.path.exists(video_path), f'video_path is wrong: {video_path}'

    # 1) 캐시가 있으면 그대로 씀
    cached_json = os.path.join(cache_dir, "extract_result.json")
    if os.path.exists(cached_json):
        with open(cached_json, "r", encoding="utf-8") as cached_file:
            cached = json.load(cached_file)
        if cached.get("status") == "success":
            return cached, 0.0

    # 2) 워커 실행 (서버의 extract_video 와 같은 설정)
    start_time = time.time()
    os.makedirs(cache_dir, exist_ok=True)
    video_cfg = build_worker_config(settings=settings)
    extract_result, error = run_worker(source=video_path, video_cfg=video_cfg, is_url=False, out_dir=cache_dir, skip_stt=0)
    elapsed_sec = time.time() - start_time
    if error != 0:
        print(f"[error]extract_once=>{video_path} 추출 실패 code={error}")
        return {}, elapsed_sec
    return extract_result, elapsed_sec


#------------------------------------------------------------------
# 받아쓴 구간들을 한 덩어리 글로 잇는다. (시간 표시 없이 대사만)
# -in : transcript:list = [{"start":0.0, "end":3.2, "text":"…"}, …]
# -out: text:str = 대사 글 (없으면 "")
#------------------------------------------------------------------
def transcript_plain_text(transcript:list) -> str:
    lines:list = []
    for segment in transcript or []:
        segment_text = str(segment.get("text", "")).strip()
        if segment_text:
            lines.append(segment_text)
    return "\n".join(lines)


#------------------------------------------------------------------
# 확률 dict 의 키를 C/S/O 로 맞춘다. ({'critical':…} 이나 {'C':…} 모두 받음)
# -out: probs_by_code:dict = {"C":0.1, "S":0.2, "O":0.7}
#------------------------------------------------------------------
def probs_to_codes(probs:dict) -> dict:
    probs_by_code = {"C": 0.0, "S": 0.0, "O": 0.0}
    for key, value in (probs or {}).items():
        if key in ("critical", "C"):
            probs_by_code["C"] = round(float(value), 4)
        elif key in ("secure", "S"):
            probs_by_code["S"] = round(float(value), 4)
        elif key in ("open", "O"):
            probs_by_code["O"] = round(float(value), 4)
    return probs_by_code


#------------------------------------------------------------------
# 모자이크 그림으로 VLM 직접 판정 (B · C 방식)
# -in : vlm:VlmClassifier, mosaic_path:str
# -option : transcript_text:str = 함께 줄 대사 (default="" → 그림만)
# -out: judged:dict = {code, probs, sec, error}
#------------------------------------------------------------------
def judge_vlm_direct(vlm:VlmClassifier, mosaic_path:str, transcript_text:str="") -> dict:
    judged = {"code": None, "probs": {}, "sec": 0.0, "error": ""}
    if not mosaic_path or not os.path.exists(mosaic_path):
        judged["error"] = "모자이크 없음"
        return judged

    # 1) 그림을 base64 로
    with open(mosaic_path, "rb") as image_file:
        image_b64 = base64.b64encode(image_file.read()).decode("ascii")

    # 2) 대사가 있으면 글로 함께 줌
    context_text = ""
    image_note = IMAGE_NOTE
    if transcript_text:
        context_text = f"{TRANSCRIPT_HEADER}\n{transcript_text}"
        image_note = IMAGE_NOTE + " 아래 '파일에서 뽑은 글' 은 이 동영상의 소리를 받아쓴 대사다. 그림과 대사를 함께 보고 판단한다."
    else:
        image_note = IMAGE_NOTE + " 이 동영상은 소리(대사)가 없다."

    # 3) 판정 (IMAGE_RULES 그대로 — 이미지 분류와 같은 규칙)
    start_time = time.time()
    result = vlm.classify_image_with_rules(image_b64=image_b64, mime_type="image/jpeg",
                                           context_text=context_text, image_note=image_note)
    judged["sec"] = round(time.time() - start_time, 2)
    if result.get("status") != "success":
        judged["error"] = str(result.get("error", "VLM 판정 실패"))
        return judged
    judged["code"] = result.get("code")
    judged["probs"] = probs_to_codes(result.get("probs", {}))
    return judged


#------------------------------------------------------------------
# 대사만 8082 LoRA 로 판정 (D 방식의 소리 쪽, 문서 판정과 같은 함수)
# -out: judged:dict = {code, probs, sec, error} — 대사가 없으면 code=None
#------------------------------------------------------------------
def judge_transcript_llm(llm:LlmClassifier, transcript_text:str) -> dict:
    judged = {"code": None, "probs": {}, "sec": 0.0, "error": ""}
    if not transcript_text:
        return judged

    start_time = time.time()
    result, error = llm.classify_with_rationale(transcript_text)
    judged["sec"] = round(time.time() - start_time, 2)
    if error != 0:
        judged["error"] = f"LLM 오류 code={error}"
        return judged
    judged["code"] = result.get("code")
    judged["probs"] = probs_to_codes(result.get("probs", {}))
    return judged


#------------------------------------------------------------------
# 두 등급 중 더 엄한 등급 (하나가 None 이면 다른 쪽)
#------------------------------------------------------------------
def stricter(code_a, code_b):
    if code_a is None:
        return code_b
    if code_b is None:
        return code_a
    if GRADE_RANK[code_a] >= GRADE_RANK[code_b]:
        return code_a
    return code_b


#------------------------------------------------------------------
# 동영상 하나를 네 방식으로 판정한다.
# -in : item:dict = labels.jsonl 한 줄
# -out: row:dict = 결과 한 줄 (results.jsonl)
#------------------------------------------------------------------
def evaluate_one(item:dict, data_root:str, out_root:str, settings:dict, llm, vlm, video) -> dict:
    row = {"id": item["id"], "label": item["label"], "decider": item["decider"]}

    # 1) 추출 (한 번만)
    video_path = os.path.join(data_root, item["file"])
    cache_dir = os.path.join(out_root, "extract", item["id"])
    extract_result, extract_sec = extract_once(video_path=video_path, cache_dir=cache_dir, settings=settings)
    row["extract_sec"] = round(extract_sec, 1)
    if not extract_result:
        row["error"] = "추출 실패"
        return row

    transcript_text = transcript_plain_text(extract_result.get("transcript", []))
    mosaic_path = extract_result.get("mosaic_path", "")
    row["scenes"] = len(extract_result.get("scenes", []))
    row["transcript_chars"] = len(transcript_text)
    row["transcript"] = transcript_text[:300]   # 받아쓰기가 제대로 됐는지 보려고 앞 300자만 남김 (합성 대사라 민감 정보 아님)

    # 2) A 지금 방식
    start_time = time.time()
    try:
        max_chars = int(settings.get("LIMITS", {}).get("MAX_DOC_CHARS", 1500)) * 4   # 서버와 같은 값
        result_a = video.classify_video(extract_result=extract_result, max_chars=max_chars)
        row["A"] = {
            "code": result_a.get("final_code"),
            "probs": probs_to_codes(result_a.get("final_probs", {})),
            "visual": result_a.get("visual", {}).get("code"),
            "audio": result_a.get("audio", {}).get("code"),
            "integrated": result_a.get("integrated", {}).get("code"),
            "final_source": result_a.get("final_source"),
            "pii_adjusted": bool(result_a.get("pii_adjusted", False)),
            "scene_desc": [scene.get("description", "")[:120] for scene in result_a.get("scene_descriptions", [])],   # 장면 설명 앞 120자 (손실 확인용)
            "sec": round(time.time() - start_time, 2),
        }
    except Exception as e:
        row["A"] = {"code": None, "error": str(e), "sec": round(time.time() - start_time, 2)}

    # 3) B VLM 직접 (모자이크 + 대사)
    row["B"] = judge_vlm_direct(vlm=vlm, mosaic_path=mosaic_path, transcript_text=transcript_text)

    # 4) C VLM 직접 (모자이크만)
    row["C"] = judge_vlm_direct(vlm=vlm, mosaic_path=mosaic_path, transcript_text="")

    # 5) D 화면 VLM 직접(C) + 대사 LoRA → 엄한 쪽
    transcript_judged = judge_transcript_llm(llm=llm, transcript_text=transcript_text)
    row["D"] = {
        "code": stricter(row["C"].get("code"), transcript_judged.get("code")),
        "visual": row["C"].get("code"),
        "audio": transcript_judged.get("code"),
        "audio_probs": transcript_judged.get("probs"),
        "sec": round(row["C"].get("sec", 0.0) + transcript_judged.get("sec", 0.0), 2),
    }
    return row


#------------------------------------------------------------------
# 결과를 방식별 · 갈래별로 모아 정확도 · C 재현율 · 과잉 · 과소 · 시간을 낸다.
# -in : rows:list = evaluate_one() 결과 목록
# -out: summary:dict
#------------------------------------------------------------------
def summarize(rows:list) -> dict:
    scored_rows:list = []
    for row in rows:
        if row["label"] in GRADE_RANK and "error" not in row:   # 경계 사례 · 추출 실패는 집계에서 뺌
            scored_rows.append(row)

    summary = {"scored": len(scored_rows), "methods": {}}
    for method in METHODS:
        correct = 0
        under = 0            # 정답보다 낮게 (유출 위험)
        over = 0             # 정답보다 높게
        c_total = 0
        c_hit = 0
        total_sec = 0.0
        by_decider:dict = {}
        for row in scored_rows:
            predicted = row.get(method, {}).get("code")
            label = row["label"]
            decider = row["decider"]
            if decider not in by_decider:
                by_decider[decider] = {"n": 0, "correct": 0}
            by_decider[decider]["n"] = by_decider[decider]["n"] + 1
            total_sec = total_sec + float(row.get(method, {}).get("sec", 0.0))

            if label == "C":
                c_total = c_total + 1
            if predicted == label:
                correct = correct + 1
                by_decider[decider]["correct"] = by_decider[decider]["correct"] + 1
                if label == "C":
                    c_hit = c_hit + 1
            elif predicted in GRADE_RANK:
                if GRADE_RANK[predicted] < GRADE_RANK[label]:
                    under = under + 1
                else:
                    over = over + 1
            else:
                under = under + 1   # 판정 실패는 막지 못한 것으로 셈

        count = max(len(scored_rows), 1)
        summary["methods"][method] = {
            "name": METHOD_NAMES[method],
            "accuracy": round(correct / count, 3), "correct": correct,
            "under": under, "over": over,
            "c_recall": round(c_hit / max(c_total, 1), 3),
            "avg_sec": round(total_sec / count, 2),
            "by_decider": by_decider,
        }
    return summary


#------------------------------------------------------------------
# 실험 전체
# -in : data_root:str = '/Volumes/데이터/dataset/동영상평가'
# -in : out_root:str = 결과 폴더
#------------------------------------------------------------------
def main(data_root:str, out_root:str, only:str=""):
    assert os.path.isdir(data_root), f'data_root is wrong: {data_root}'
    os.makedirs(out_root, exist_ok=True)

    # 1) 정답 목록
    items:list = []
    with open(os.path.join(data_root, "labels.jsonl"), "r", encoding="utf-8") as labels_file:
        for line in labels_file:
            if line.strip():
                items.append(json.loads(line))
    if only:
        items = [item for item in items if item["id"].startswith(only)]   # 일부만 시험할 때 (id 앞부분)
    print(f"*동영상:{len(items)}개")

    # 2) 분류기
    settings, llm, vlm, video = build_classifiers()

    # 3) 동영상마다 판정 (한 줄씩 바로 파일에 씀 — 중간에 멈춰도 남게)
    rows:list = []
    results_path = os.path.join(out_root, "results.jsonl")
    with open(results_path, "w", encoding="utf-8") as results_file:
        for index, item in enumerate(items):
            start_time = time.time()
            row = evaluate_one(item=item, data_root=data_root, out_root=out_root, settings=settings,
                               llm=llm, vlm=vlm, video=video)
            rows.append(row)
            results_file.write(json.dumps(row, ensure_ascii=False) + "\n")
            results_file.flush()
            codes = " ".join([f"{method}={row.get(method, {}).get('code')}" for method in METHODS])
            print(f"[진행] {index + 1}/{len(items)} {item['id']} 정답={item['label']} {codes} ({time.time() - start_time:.1f}초)", flush=True)

    # 4) 요약
    summary = summarize(rows)
    with open(os.path.join(out_root, "summary.json"), "w", encoding="utf-8") as summary_file:
        json.dump(summary, summary_file, ensure_ascii=False, indent=2)

    print("=" * 80)
    print(f"*집계 대상:{summary['scored']}개 (경계 사례 제외)")
    for method in METHODS:
        stats = summary["methods"][method]
        print(f"{method} {stats['name']}: 정확도 {stats['accuracy']} ({stats['correct']}/{summary['scored']}) "
              f"C재현율 {stats['c_recall']} 과소 {stats['under']} 과잉 {stats['over']} 평균 {stats['avg_sec']}초")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="동영상 판정 방식 비교 실험")
    parser.add_argument("--data", default="/Volumes/데이터/dataset/동영상평가", help="시험 동영상 폴더 (labels.jsonl)")
    parser.add_argument("--out", required=True, help="결과 폴더")
    parser.add_argument("--only", default="", help="id 앞부분이 같은 것만 (예 c01)")
    args = parser.parse_args()
    main(data_root=args.data, out_root=args.out, only=args.only)
