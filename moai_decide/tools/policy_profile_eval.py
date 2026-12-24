#----------------------------------------------------------------------
# MD-028 정책 프로파일(영업비밀 등급) 판정 재기 — 같은 글 · 같은 기준 글로 두 모델을 견준다
# - 실행 : cd moai_decide && .venv/bin/python tools/policy_profile_eval.py --profile trade_secret --split tune --out 결과.json
# - 서버 : settings.yaml 의 MODELS.LLM_BASE_URL (C/S/O LoRA) · MODELS.VLM_BASE_URL (LoRA 없음). 설정 · DB 는 바꾸지 않는다
# - 샘플 : tests/samples/<프로파일>/{tune,eval}.jsonl  (tune = 기준 글을 고칠 때, eval = 고정한 뒤 재는 데만)
# - 결과 : 등급별 맞음 · 극비→일반 · 일반→극비 · 한 건 시간. 결과 파일에 기준 글 파일의 sha256 을 남겨 어느 기준 글로 쟀는지 알 수 있다
# - 주의 : 두 모델을 동시에 돌리지 않는다 (같은 GPU 라 시간이 섞임)
#----------------------------------------------------------------------

import argparse
import hashlib
import json
import math
import os
import re
import statistics
import sys

import yaml   # pip install PyYAML

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.classifier.llm_classifier import LlmClassifier                 # noqa: E402
from src.policy.policy_loader import load_policy, select_policy_path    # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
SETTINGS_PATH = os.path.join(ROOT_DIR, "config", "settings.yaml")
CODES = ["C", "S", "O"]
SECRECY_CUES = ["알리지", "알려", "알면", "모른", "모릅", "비밀", "외부", "공개", "발표", "금고", "암호화", "내보내지", "말하지", 
                "열람", "만 본다", "만 읽는다", "돌려 달라", "두지 말아", "특허", "경쟁사", "경쟁 제품", "핵심"]   # '숨기는 글' 임을 알려 주는 말
MIN_ACCURACY = 0.80   # 계속 진행 기준 (spec SC-003) : 전체 맞음 80% 이상 + 극비→일반 0건


#------------------------------------------------------------------
# 샘플 jsonl 읽기
# -in : path:str = 'tests/samples/trade_secret/tune.jsonl'
# -out: rows:list = [{'id', 'label', 'item', 'hard', 'text'}]
#------------------------------------------------------------------
def read_samples(path:str) -> list:
    rows:list = []
    with open(path, encoding="utf-8") as sample_file:
        for line in sample_file:
            if line.strip():
                rows.append(json.loads(line))
    assert rows, f'samples is empty: {path}'
    return rows


#------------------------------------------------------------------
# 극비 글에서 '숨기는 글' 임을 알려 주는 문장을 뺀다. (모델이 내용이 아니라 그 문장만 보고 맞히는지 보려고)
# -in : samples:list = read_samples() 결과
# -out: stripped:list = 극비 글만, 힌트 문장을 뺀 것 (남은 글이 20자 미만이면 뺌)
#------------------------------------------------------------------
def strip_secrecy_cues(samples:list) -> list:
    stripped:list = []
    for sample in samples:
        if sample["label"] != "C":
            continue
        kept:list = []
        for sentence in re.split(r"(?<=[.?])\s+", sample["text"]):
            if not any(cue in sentence for cue in SECRECY_CUES):
                kept.append(sentence)
        text = " ".join(kept)
        if len(text) >= 20:
            stripped.append({**sample, "text": text})
    return stripped


#------------------------------------------------------------------
# 판정 결과를 셈한다. (모델을 부르지 않음 — 시험에서 답을 아는 묶음으로 확인)
# -in : results:list = [{'label': 'C', 'code': 'S', 'hard': False, 'elapsed_ms': 120.0}]  (판정 실패면 code 가 '')
# -out: summary:dict = 전체 · 등급별 맞음, 극비→일반(under), 일반→극비(over), 표(confusion), 시간, 계속 기준 통과 여부
#------------------------------------------------------------------
def summarize(results:list) -> dict:
    total = len(results)
    assert total > 0, f'results is empty'

    # 1) 정답 × 판정 표 (failed = 판정 실패)
    confusion = {label: {code: 0 for code in CODES + ["failed"]} for label in CODES}
    for row in results:
        confusion[row["label"]][row["code"] or "failed"] += 1

    # 2) 맞음 (판정 실패는 틀린 것으로 셈)
    correct = sum(confusion[label][label] for label in CODES)
    by_grade:dict = {}
    for label in CODES:
        by_grade[label] = {"correct": confusion[label][label], "total": sum(confusion[label].values())}
    hard_rows = [row for row in results if row["hard"]]
    hard_correct = sum(1 for row in hard_rows if row["code"] == row["label"])

    # 3) 시간 (중앙 · p90 · 합계)
    times = sorted(float(row["elapsed_ms"]) for row in results)
    p90_index = max(0, math.ceil(0.9 * total) - 1)

    under_count = confusion["C"]["O"]   # 극비를 일반으로 = 가장 위험한 실수
    accuracy = correct / total
    return {
        "total": total, "correct": correct, "accuracy": round(accuracy, 4), "by_grade": by_grade,
        "hard": {"correct": hard_correct, "total": len(hard_rows)}, "confusion": confusion,
        "critical_as_open": under_count, "open_as_critical": confusion["O"]["C"],
        "secure_as_open": confusion["S"]["O"],
        "ms_median": round(statistics.median(times), 1), "ms_p90": round(times[p90_index], 1),
        "sec_total": round(sum(times) / 1000, 1),
        "passed": under_count == 0 and accuracy >= MIN_ACCURACY,
    }


#------------------------------------------------------------------
# 모델 하나로 모든 샘플을 차례대로 판정한다.
# -in : classifier = classify(text) → (결과 dict, 에러코드) 를 가진 판정기
# -out: results:list = 샘플마다 {'id', 'label', 'item', 'hard', 'code', 'confidence', 'probs', 'elapsed_ms'}
#------------------------------------------------------------------
def judge_all(classifier, samples:list) -> list:
    classifier.classify(samples[0]["text"])   # 첫 요청은 준비 시간이 섞여 재지 않음
    results:list = []
    for sample in samples:
        judged, error = classifier.classify(sample["text"])
        if error != 0:
            print(f"[error]judge_all=>{sample['id']} code={error}")
            judged = {"code": "", "confidence": 0.0, "probs": {}, "elapsed_ms": 0.0}
        results.append({"id": sample["id"], "label": sample["label"], "item": sample["item"], "hard": sample["hard"],
                        "code": judged["code"], "confidence": judged["confidence"], "probs": judged["probs"],
                        "elapsed_ms": judged["elapsed_ms"]})
    return results


#------------------------------------------------------------------
# 모델 하나의 결과를 표로 보인다.
#------------------------------------------------------------------
def print_summary(name:str, summary:dict, display:dict):
    grade_text = " · ".join(f"{display.get(code, code)} {summary['by_grade'][code]['correct']}/{summary['by_grade'][code]['total']}"
                            for code in CODES)
    print(f"*{name}: 맞음 {summary['correct']}/{summary['total']} ({summary['accuracy']:.1%}) | {grade_text} | "
          f"헷갈림 {summary['hard']['correct']}/{summary['hard']['total']}")
    print(f"\t극비→일반 {summary['critical_as_open']} · 일반→극비 {summary['open_as_critical']} · 대외비→일반 {summary['secure_as_open']} | "
          f"중앙 {summary['ms_median']}ms · p90 {summary['ms_p90']}ms · 합계 {summary['sec_total']}초 | "
          f"계속 기준 {'통과' if summary['passed'] else '미달'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="정책 프로파일 판정 재기")
    parser.add_argument("--profile", default="trade_secret", help="settings POLICY.PROFILES 의 이름. 'base' 면 공공 기준(참고용)")
    parser.add_argument("--split", choices=["tune", "eval"], required=True)
    parser.add_argument("--samples", default="trade_secret", help="tests/samples 아래 폴더 이름")
    parser.add_argument("--strip-cues", action="store_true", help="극비 글만, '알리지 않는다' 같은 힌트 문장을 빼고 잰다 (참고용, 계속 기준은 보지 않음)")
    parser.add_argument("--out", default="", help="결과 JSON 경로 (글은 넣지 않음)")
    args = parser.parse_args()

    # 1) 정책 · 샘플 · 모델 주소
    with open(SETTINGS_PATH, encoding="utf-8") as settings_file:
        settings = yaml.safe_load(settings_file)
    policy_settings = dict(settings["POLICY"])
    policy_settings["PROFILE"] = "" if args.profile == "base" else args.profile
    policy_path, _profile = select_policy_path(policy_settings)
    policy_path = os.path.join(ROOT_DIR, policy_path)
    policy, error = load_policy(policy_path)
    if error != 0:
        return 1
    with open(policy_path, "rb") as policy_file:
        policy_sha = hashlib.sha256(policy_file.read()).hexdigest()
    samples = read_samples(os.path.join(ROOT_DIR, "tests", "samples", args.samples, f"{args.split}.jsonl"))
    if args.strip_cues:
        samples = strip_secrecy_cues(samples)
        print(f"*힌트 문장을 뺀 극비 글 {len(samples)}건 (예: {samples[0]['text'][:60]}…)")
    models = settings["MODELS"]
    targets = [("LoRA 있음 (LLM)", models["LLM_BASE_URL"], models["LLM_MODEL"]),
               ("LoRA 없음 (VLM)", models["VLM_BASE_URL"], models["VLM_MODEL"])]

    # 2) 모델마다 판정
    report = {"profile": args.profile, "split": args.split, "strip_cues": args.strip_cues, "policy_sha256": policy_sha, "models": []}
    for name, base_url, model in targets:
        classifier = LlmClassifier(policy=policy, base_url=base_url, model=model,
                                   bias=settings["CLASSIFIER"]["BIAS"], top_logprobs=settings["CLASSIFIER"]["TOP_LOGPROBS"])
        results = judge_all(classifier=classifier, samples=samples)
        summary = summarize(results)
        print_summary(name=name, summary=summary, display=policy.display_labels)
        for row in results:
            if row["code"] != row["label"]:
                print(f"\t틀림 {row['id']} ({row['item']}{', 헷갈림' if row['hard'] else ''}) {row['label']}→{row['code'] or '실패'} "
                      f"확률 {row['confidence']:.2f}")
        report["models"].append({"name": name, "base_url": base_url, "model": model, "summary": summary, "results": results})

    # 3) 저장
    if args.out:
        with open(args.out, "w", encoding="utf-8") as out_file:
            json.dump(report, out_file, ensure_ascii=False, indent=1)
        print(f"*저장: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
