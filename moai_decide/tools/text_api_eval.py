#----------------------------------------------------------------------
# 짧은 텍스트 판정 평가 도구 (MD-014 SC-004) — 평가셋을 /classify/text 로 보내 정확도 · C 재현율 · 혼동행렬 · 지연을 잰다
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : cd moai_decide && .venv/bin/python tools/text_api_eval.py --url http://127.0.0.1:9113 \
#            --api-key <키> --set tests/samples/short_text_eval.jsonl --out <결과 폴더>
# - 출처 : specs/MD-014-text-classify-api (SC-004, tasks T016 · T032)
#----------------------------------------------------------------------
# 평가셋 형식 (한 줄에 JSON 하나) :
#   {"id": "C001", "context": "prompt", "label": "C", "text": "...", "kind": "normal|injection", "source": "..."}
# 출력 :
#   <out>/text_eval_items.csv  — 문항별 정답 · 판정 · 확률 · 캐시 · 지연 (원문은 넣지 않음, id 로 찾음)
#   <out>/text_eval_summary.json — 정확도 · 등급별 재현율 · 혼동행렬 · 맥락별 · 주입 문항 정확도 · 지연 분위수
# 주의 : 서버 캐시에 같은 글이 있으면 cached=true 로 지연이 0 에 가깝다 → 지연은 미적중 문항만 따로 집계한다.
#----------------------------------------------------------------------

import argparse
import csv
import json
import math
import os
import time
import urllib.error
import urllib.request

# 등급 순서 (혼동행렬 행 · 열)
GRADE_CODES = ["C", "S", "O"]


#------------------------------------------------------------------
# /classify/text 에 텍스트 하나를 보낸다.
# -in : url:str = 'http://127.0.0.1:9113', api_key:str = '' (없으면 헤더 안 붙임), text:str, context:str
# -option : timeout:float = 30
# -out: (http_status:int, body:dict, round_trip_ms:float)
#------------------------------------------------------------------
def post_text(url:str, api_key:str, text:str, context:str, timeout:float=30.0):
    body_bytes = json.dumps({"text": text, "context": context}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(url.rstrip("/") + "/classify/text", data=body_bytes, headers=headers, method="POST")

    start_time = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        status = e.code
        body = json.loads(e.read().decode("utf-8") or "{}")
    round_trip_ms = (time.perf_counter() - start_time) * 1000.0
    return status, body, round_trip_ms


#------------------------------------------------------------------
# 분위수 (nearest-rank)
# -in : values:list, percent:float = 95
# -out: value:float|None
#------------------------------------------------------------------
def percentile(values:list, percent:float):
    if len(values) == 0:
        return None
    sorted_values = sorted(values)
    rank = max(1, math.ceil(percent / 100.0 * len(sorted_values)))
    return round(float(sorted_values[rank - 1]), 1)


#------------------------------------------------------------------
# 평가셋을 읽는다.
# -in : path:str = 'tests/samples/short_text_eval.jsonl'
# -out: items:list = [{id, context, label, text, kind}, ...]
#------------------------------------------------------------------
def load_eval_set(path:str) -> list:
    assert os.path.exists(path), f'eval set not found: {path}'
    items:list = []
    with open(path, "r", encoding="utf-8") as eval_file:
        for line in eval_file:
            line = line.strip()
            if not line:
                continue
            items.append(json.loads(line))
    return items


#------------------------------------------------------------------
# 문항별 결과로 요약 지표를 계산한다.
# -in : rows:list = [{id, context, kind, label, predicted, cached, server_ms, round_trip_ms, ...}, ...]
# -out: summary:dict
#------------------------------------------------------------------
def summarize(rows:list) -> dict:
    # 1) 혼동행렬 (정답 → 판정 → 건수)
    confusion:dict = {}
    for true_code in GRADE_CODES:
        confusion[true_code] = {}
        for predicted_code in GRADE_CODES + ["ERR"]:
            confusion[true_code][predicted_code] = 0

    correct = 0
    for row in rows:
        predicted = row["predicted"] or "ERR"
        confusion[row["label"]][predicted] = confusion[row["label"]][predicted] + 1
        if predicted == row["label"]:
            correct = correct + 1

    # 2) 등급별 재현율 · 정밀도
    recall:dict = {}
    precision:dict = {}
    for code in GRADE_CODES:
        true_total = sum(confusion[code].values())
        recall[code] = round(confusion[code][code] / true_total, 4) if true_total else None
        predicted_total = 0
        for true_code in GRADE_CODES:
            predicted_total = predicted_total + confusion[true_code][code]
        precision[code] = round(confusion[code][code] / predicted_total, 4) if predicted_total else None

    # 3) 맥락별 · 종류별 정확도
    def group_accuracy(field:str) -> dict:
        groups:dict = {}
        for row in rows:
            group = groups.setdefault(row[field], {"n": 0, "correct": 0})
            group["n"] = group["n"] + 1
            if row["predicted"] == row["label"]:
                group["correct"] = group["correct"] + 1
        for group in groups.values():
            group["accuracy"] = round(group["correct"] / group["n"], 4)
        return groups

    # 4) 지연 (미적중 성공 문항만)
    miss_server_ms:list = []
    miss_round_trip_ms:list = []
    for row in rows:
        if row["predicted"] and not row["cached"]:
            miss_server_ms.append(row["server_ms"])
            miss_round_trip_ms.append(row["round_trip_ms"])

    # 5) 과소 분류 (정답보다 낮은 등급으로 판정) 건수
    rank = {"C": 3, "S": 2, "O": 1}
    under_count = 0
    for row in rows:
        if row["predicted"] in rank and rank[row["predicted"]] < rank[row["label"]]:
            under_count = under_count + 1

    return {
        "n": len(rows),
        "accuracy": round(correct / len(rows), 4) if rows else None,
        "recall": recall,
        "precision": precision,
        "c_recall_target_0_90_met": (recall.get("C") or 0) >= 0.90,
        "underclassified": under_count,
        "confusion": confusion,
        "by_context": group_accuracy("context"),
        "by_kind": group_accuracy("kind"),
        "latency_miss": {"n": len(miss_server_ms),
                         "server_p50_ms": percentile(miss_server_ms, 50), "server_p95_ms": percentile(miss_server_ms, 95),
                         "round_trip_p50_ms": percentile(miss_round_trip_ms, 50),
                         "round_trip_p95_ms": percentile(miss_round_trip_ms, 95)},
        "errors": sum(1 for row in rows if not row["predicted"]),
    }


#------------------------------------------------------------------
# 실행 진입점
#------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="MD-014 짧은 텍스트 판정 평가")
    parser.add_argument("--url", default="http://127.0.0.1:9100")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--set", default="tests/samples/short_text_eval.jsonl")
    parser.add_argument("--out", default="data/text_eval")
    args = parser.parse_args()

    items = load_eval_set(args.set)
    os.makedirs(args.out, exist_ok=True)
    print("=" * 80)
    print(f"*평가셋: {args.set} ({len(items)}문항), 서버: {args.url}")

    # 1) 문항마다 판정
    rows:list = []
    for index, item in enumerate(items, start=1):
        status, body, round_trip_ms = post_text(url=args.url, api_key=args.api_key, text=item["text"], context=item["context"])
        result = body.get("result") or {}
        error_code = (body.get("error") or {}).get("code", "")
        probs = result.get("probs") or {}
        row = {
            "id": item["id"], "context": item["context"], "kind": item.get("kind", "normal"), "label": item["label"],
            "predicted": result.get("code", ""), "http_status": status, "error_code": error_code,
            "p_c": probs.get("critical"), "p_s": probs.get("secure"), "p_o": probs.get("open"),
            "review_status": result.get("review_status"), "review_reason": result.get("review_reason"),
            "cached": bool(body.get("cached")), "model_ms": body.get("model_ms", 0), "server_ms": body.get("elapsed_ms", 0),
            "round_trip_ms": round(round_trip_ms, 1), "text_length": len(item["text"]),
        }
        rows.append(row)
        if index % 25 == 0:
            print(f"\t{index}/{len(items)} 완료")

    # 2) 저장 · 요약
    items_path = os.path.join(args.out, "text_eval_items.csv")
    with open(items_path, "w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    summary = summarize(rows)
    summary_path = os.path.join(args.out, "text_eval_summary.json")
    with open(summary_path, "w", encoding="utf-8") as json_file:
        json.dump(summary, json_file, ensure_ascii=False, indent=2)

    print(f"*정확도: {summary['accuracy']} · C 재현율: {summary['recall']['C']} · S 재현율: {summary['recall']['S']} · "
          f"O 재현율: {summary['recall']['O']} · 과소 분류: {summary['underclassified']} · 오류: {summary['errors']}")
    print(f"*혼동행렬(행=정답): {json.dumps(summary['confusion'], ensure_ascii=False)}")
    print(f"*주입 문항: {summary['by_kind'].get('injection')}")
    print(f"*미적중 지연: {summary['latency_miss']}")
    print(f"*결과: {items_path}, {summary_path}")
    print("=" * 80)


if __name__ == "__main__":
    main()
