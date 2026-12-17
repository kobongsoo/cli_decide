#----------------------------------------------------------------------
# 기관 세부기준 매칭 평가 도구 (MD-016 SC-001 · SC-002 · SC-003) — 검증셋 문서를 /classify 로 보내 세부항목 정답률 · 지연을 잰다
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : cd moai_decide && .venv/bin/python tools/agency_criteria_eval.py --url http://127.0.0.1:9116 \
#            --set tests/samples/agency_criteria_eval.jsonl --out <결과 폴더> --tag on
#          (끔 결과와 비교) ... --tag off 로 한 번 더 돌린 뒤 --compare <결과 폴더>/items_off.csv
# - 출처 : specs/MD-016-agency-criteria-overlay (SC-001 · SC-002 · SC-003, tasks T015)
#----------------------------------------------------------------------
# 검증셋 형식 (한 줄에 JSON 하나) :
#   {"id": "A603", "gold": ["seoul:6-03"], "grade": "S", "text": "...", "source": "..."}
#   => gold 는 맞다고 볼 세부항목 ID 목록 (원문이 한 항목에 호를 여러 개 적은 경우가 많아 둘 이상일 수 있음, 첫 번째가 주 정답)
# 출력 :
#   <out>/docs/<id>.txt          — 서버에 보낸 문서 (서버의 ALLOWED_LOCAL_DIRS 안이어야 함)
#   <out>/items_<tag>.csv        — 문서별 정답 · 등급 · 확률 · 추정 호 · 세부항목 · 상태 · 지연
#   <out>/summary_<tag>.json     — 세부항목 1위 정답률(전체 · 호가 맞은 것 · C/S 판정만) · 상태 분포 · 지연 분위수 · (비교 시) 켬/끔 동일 비율
#----------------------------------------------------------------------

import argparse
import csv
import json
import os
import time
import urllib.error
import urllib.request


#------------------------------------------------------------------
# /classify 에 문서 경로 하나를 보낸다.
# -in : url:str = 'http://127.0.0.1:9116', api_key:str = '' (없으면 헤더 안 붙임), path:str = 문서 절대 경로
# -option : timeout:float = 300
# -out: (http_status:int, body:dict, round_trip_ms:float)
#------------------------------------------------------------------
def post_classify(url:str, api_key:str, path:str, timeout:float=300.0):
    body_bytes = json.dumps({"source_type": "document", "path": path}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(url.rstrip("/") + "/classify", data=body_bytes, headers=headers, method="POST")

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
    rank = int(round(percent / 100.0 * len(sorted_values) + 0.5)) - 1
    rank = max(0, min(rank, len(sorted_values) - 1))
    return round(sorted_values[rank], 1)


#------------------------------------------------------------------
# 정답률 = 맞은 수 / 대상 수 (대상이 없으면 None)
#------------------------------------------------------------------
def ratio(correct:int, total:int):
    if total == 0:
        return None
    return round(correct / total, 4)


#------------------------------------------------------------------
# 검증셋 한 줄 결과 → CSV 한 줄 dict
# -in : row:dict = 검증셋 한 줄, status:int, body:dict, round_trip_ms:float
# -out: item:dict
#------------------------------------------------------------------
def make_item(row:dict, status:int, body:dict, round_trip_ms:float) -> dict:
    result = body.get("result") or {}
    rationale = result.get("rationale") or {}
    gold_ids = row.get("gold") or []
    gold_items:list = []
    for gold_id in gold_ids:
        gold_items.append(gold_id.split(":", 1)[-1].split("-", 1)[0])   # 'seoul:6-03' → '6'

    criteria_id = rationale.get("criteria_id") or ""
    estimated_item = rationale.get("estimated_item") or ""
    item = {
        "id": row["id"],
        "gold": "|".join(gold_ids),
        "gold_grade": row.get("grade", ""),
        "http_status": status,
        "code": result.get("code", ""),
        "probs": json.dumps(result.get("probs") or {}, sort_keys=True),
        "estimated_item": estimated_item,
        "criteria_status": rationale.get("criteria_status", ""),
        "criteria_id": criteria_id,
        "criteria_name": rationale.get("criteria_name", ""),
        "criteria_prob": rationale.get("criteria_prob"),
        "item_correct": int(estimated_item != "" and estimated_item in gold_items),
        "criteria_correct": int(criteria_id != "" and criteria_id in gold_ids),
        "elapsed_ms": result.get("elapsed_ms") or body.get("elapsed_ms"),
        "round_trip_ms": round(round_trip_ms, 1),
    }
    return item


#------------------------------------------------------------------
# 요약 (SC-001 · SC-003)
# -in : items:list = make_item() 결과 목록
# -out: summary:dict
#------------------------------------------------------------------
def summarize(items:list) -> dict:
    judged_cs:list = []          # C · S 로 판정된 문서 (세부항목 매칭 대상)
    for item in items:
        if item["code"] in ("C", "S"):
            judged_cs.append(item)

    # 1) 세부항목 1위 정답 (C·S 판정 문서 전체 기준 — 매칭 없음 · 다른 호도 오답으로 셈)
    criteria_correct_count:int = 0
    for item in judged_cs:
        criteria_correct_count += item["criteria_correct"]

    # 2) 호가 맞은 문서만 (세부항목 단계 자체의 정답률)
    item_correct_docs:list = []
    for item in judged_cs:
        if item["item_correct"]:
            item_correct_docs.append(item)
    conditional_correct:int = 0
    for item in item_correct_docs:
        conditional_correct += item["criteria_correct"]

    # 3) 매칭된 것만의 정밀도 (matched 로 이름을 붙였을 때 맞는 비율)
    matched_docs:list = []
    for item in judged_cs:
        if item["criteria_status"] == "matched":
            matched_docs.append(item)
    matched_correct:int = 0
    for item in matched_docs:
        matched_correct += item["criteria_correct"]

    status_counts:dict = {}
    for item in items:
        key = item["criteria_status"] or "(안 함)"
        status_counts[key] = status_counts.get(key, 0) + 1

    grade_correct:int = 0
    for item in items:
        if item["code"] == item["gold_grade"]:
            grade_correct += 1

    elapsed_values:list = []
    for item in items:
        if item["elapsed_ms"] is not None:
            elapsed_values.append(float(item["elapsed_ms"]))

    return {
        "documents": len(items),
        "judged_c_or_s": len(judged_cs),
        "grade_match_gold": ratio(grade_correct, len(items)),
        "item_top1_accuracy_cs": ratio(len(item_correct_docs), len(judged_cs)),
        "criteria_top1_accuracy_cs": ratio(criteria_correct_count, len(judged_cs)),          # SC-001 주 지표
        "criteria_top1_accuracy_item_correct": ratio(conditional_correct, len(item_correct_docs)),
        "matched_precision": ratio(matched_correct, len(matched_docs)),
        "matched_count": len(matched_docs),
        "criteria_status_counts": status_counts,
        "elapsed_ms_p50": percentile(elapsed_values, 50),
        "elapsed_ms_p95": percentile(elapsed_values, 95),
    }


#------------------------------------------------------------------
# 켬/끔 비교 (SC-002 · SC-003) — 같은 id 의 code · probs 가 같은지, 지연 차이
# -in : items:list = 이번 결과, other_csv:str = 비교할 items_*.csv
# -out: compare:dict
#------------------------------------------------------------------
def compare_with(items:list, other_csv:str) -> dict:
    other_by_id:dict = {}
    with open(other_csv, encoding="utf-8") as csv_file:
        for other_row in csv.DictReader(csv_file):
            other_by_id[other_row["id"]] = other_row

    same_count:int = 0
    total:int = 0
    different_ids:list = []
    extra_ms_values:list = []
    for item in items:
        other_row = other_by_id.get(item["id"])
        if other_row is None:
            continue
        total += 1
        is_same = item["code"] == other_row["code"] and item["probs"] == other_row["probs"]
        if is_same:
            same_count += 1
        else:
            different_ids.append(item["id"])
        both_have_time = item["elapsed_ms"] is not None and other_row["elapsed_ms"] not in ("", "None")
        if both_have_time:
            extra_ms_values.append(float(item["elapsed_ms"]) - float(other_row["elapsed_ms"]))
    return {
        "compared": total,
        "label_probs_identical": same_count,
        "identical_ratio": ratio(same_count, total),
        "different_ids": different_ids,
        "extra_elapsed_ms_p50": percentile(extra_ms_values, 50),
        "extra_elapsed_ms_p95": percentile(extra_ms_values, 95),
    }


#------------------------------------------------------------------
# 시작점
#------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="MD-016 기관 세부기준 매칭 평가")
    parser.add_argument("--url", default="http://127.0.0.1:9116")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--set", required=True, help="검증셋 jsonl")
    parser.add_argument("--out", required=True, help="결과 폴더")
    parser.add_argument("--tag", default="on", help="결과 파일 이름표 (on · off 등)")
    parser.add_argument("--compare", default="", help="비교할 items_*.csv (켬/끔 동일 확인)")
    args = parser.parse_args()

    # 1) 검증셋 읽기 · 문서 파일 만들기
    docs_dir = os.path.join(os.path.abspath(args.out), "docs")
    os.makedirs(docs_dir, exist_ok=True)
    rows:list = []
    with open(args.set, encoding="utf-8") as set_file:
        for line in set_file:
            if line.strip():
                rows.append(json.loads(line))

    # 2) 한 건씩 분류
    items:list = []
    for row in rows:
        doc_path = os.path.join(docs_dir, f"{row['id']}.txt")
        with open(doc_path, "w", encoding="utf-8") as doc_file:
            doc_file.write(row["text"])
        status, body, round_trip_ms = post_classify(url=args.url, api_key=args.api_key, path=doc_path)
        item = make_item(row=row, status=status, body=body, round_trip_ms=round_trip_ms)
        items.append(item)
        print(f"*{item['id']} {item['code']} {item['estimated_item']}호 {item['criteria_status']} {item['criteria_id']} "
              f"(정답 {item['gold']}) {item['round_trip_ms']}ms")

    # 3) 저장 · 요약
    csv_path = os.path.join(args.out, f"items_{args.tag}.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=list(items[0].keys()))
        writer.writeheader()
        for item in items:
            writer.writerow(item)
    summary = summarize(items)
    if args.compare:
        summary["compare"] = compare_with(items=items, other_csv=args.compare)
    summary_path = os.path.join(args.out, f"summary_{args.tag}.json")
    with open(summary_path, "w", encoding="utf-8") as summary_file:
        json.dump(summary, summary_file, ensure_ascii=False, indent=2)
    print("=" * 80)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
