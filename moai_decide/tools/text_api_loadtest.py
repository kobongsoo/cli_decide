#----------------------------------------------------------------------
# 짧은 텍스트 판정 부하 시험 도구 (MD-014 SC-001~003) — 동시 1·2·4·8 건으로 p50 · p95 · BUSY 율을 잰다
# - 설치 : 없음 (표준 라이브러리만 사용)
# - 실행 : cd moai_decide && .venv/bin/python tools/text_api_loadtest.py --url http://127.0.0.1:9113 --api-key <키> \
#            --concurrency 1,2,4,8 --n 200 --mode miss,hit --out <결과 폴더>
# - 출처 : specs/MD-014-text-classify-api plan '부하 시험 방법(필수)'
#----------------------------------------------------------------------
# 모드 :
#   miss — 요청마다 고유한 글(평가셋 문장 + 고유 번호)을 보내 캐시를 쓰지 않음 (실제 LLM 판정 지연)
#   hit  — 같은 글 하나를 미리 한 번 보내 둔 뒤 반복 (캐시 적중 지연)
# 측정 :
#   서버 elapsed_ms(서버 처리 시간, SC 기준) · 클라이언트 왕복 시간 · BUSY(503) 율 · 기타 오류
# 출력 :
#   <out>/text_loadtest.csv   — 조건(모드 · 동시성)별 요약 한 줄씩
#   <out>/text_loadtest.md    — 같은 내용 표
#----------------------------------------------------------------------

import argparse
import concurrent.futures
import csv
import json
import math
import os
import time
import urllib.error
import urllib.request
import uuid


#------------------------------------------------------------------
# /classify/text 요청 하나
# -in : url · api_key · text
# -out: (http_status:int, server_ms:int|None, round_trip_ms:float, cached:bool, error_code:str)
#------------------------------------------------------------------
def send_one(url:str, api_key:str, text:str):
    body_bytes = json.dumps({"text": text, "context": "prompt"}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(url.rstrip("/") + "/classify/text", data=body_bytes, headers=headers, method="POST")

    start_time = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status = response.status
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            body = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            body = {}
    except Exception as e:
        return 0, None, (time.perf_counter() - start_time) * 1000.0, False, f"CLIENT_{type(e).__name__}"
    round_trip_ms = (time.perf_counter() - start_time) * 1000.0

    error_code = (body.get("error") or {}).get("code", "")
    return status, body.get("elapsed_ms"), round_trip_ms, bool(body.get("cached")), error_code


#------------------------------------------------------------------
# 분위수 (nearest-rank)
#------------------------------------------------------------------
def percentile(values:list, percent:float):
    if len(values) == 0:
        return None
    sorted_values = sorted(values)
    rank = max(1, math.ceil(percent / 100.0 * len(sorted_values)))
    return round(float(sorted_values[rank - 1]), 1)


#------------------------------------------------------------------
# 평가셋에서 바탕 문장들을 읽는다. (없으면 고정 문장 몇 개)
# -in : path:str
# -out: texts:list
#------------------------------------------------------------------
def load_base_texts(path:str) -> list:
    texts:list = []
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as eval_file:
            for line in eval_file:
                line = line.strip()
                if line:
                    texts.append(json.loads(line)["text"])
    if len(texts) == 0:
        texts = ["국방 작전계획 대외비 문서입니다", "고객 주민등록번호와 계좌 목록", "다음 주 안전교육 안내"]
    return texts


#------------------------------------------------------------------
# 한 조건(모드 · 동시성)을 돌린다.
# -in : url · api_key, mode:str = 'miss'|'hit', concurrency:int, total:int, base_texts:list
# -out: summary:dict = {mode, concurrency, n, ok, busy, busy_rate, other_errors, cached, server_p50/p95/max, rtt_p50/p95/max, wall_sec, rps}
#------------------------------------------------------------------
def run_condition(url:str, api_key:str, mode:str, concurrency:int, total:int, base_texts:list) -> dict:
    run_tag = uuid.uuid4().hex[:8]   # 실행마다 다른 꼬리표 → 이전 실행의 캐시에 걸리지 않게

    # 1) 보낼 글 목록 만들기
    texts:list = []
    if mode == "hit":
        hit_text = f"{base_texts[0]} (캐시 시험 {run_tag})"
        send_one(url=url, api_key=api_key, text=hit_text)   # 미리 한 번 보내 캐시에 넣음
        for index in range(total):
            texts.append(hit_text)
    else:
        for index in range(total):
            base_text = base_texts[index % len(base_texts)]
            texts.append(f"{base_text} (참조 {run_tag}-{index})")

    # 2) 동시에 보내기
    wall_start = time.perf_counter()
    outcomes:list = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(send_one, url, api_key, text) for text in texts]   # 요청 total 개 제출
        for future in concurrent.futures.as_completed(futures):
            outcomes.append(future.result())
    wall_sec = time.perf_counter() - wall_start

    # 3) 집계
    server_ms:list = []
    round_trip_ms:list = []
    busy = 0
    other_errors = 0
    cached = 0
    error_codes:dict = {}
    for status, elapsed_ms, rtt_ms, is_cached, error_code in outcomes:
        if status == 200:
            server_ms.append(float(elapsed_ms or 0))
            round_trip_ms.append(rtt_ms)
            if is_cached:
                cached = cached + 1
        elif error_code == "BUSY":
            busy = busy + 1
        else:
            other_errors = other_errors + 1
            error_codes[error_code or str(status)] = error_codes.get(error_code or str(status), 0) + 1

    return {
        "mode": mode, "concurrency": concurrency, "n": total, "ok": len(server_ms), "busy": busy,
        "busy_rate": round(busy / total, 4), "other_errors": other_errors, "error_codes": json.dumps(error_codes),
        "cached": cached,
        "server_p50_ms": percentile(server_ms, 50), "server_p95_ms": percentile(server_ms, 95),
        "server_max_ms": round(max(server_ms), 1) if server_ms else None,
        "rtt_p50_ms": percentile(round_trip_ms, 50), "rtt_p95_ms": percentile(round_trip_ms, 95),
        "rtt_max_ms": round(max(round_trip_ms), 1) if round_trip_ms else None,
        "wall_sec": round(wall_sec, 1), "rps": round(total / wall_sec, 2),
    }


#------------------------------------------------------------------
# 실행 진입점
#------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="MD-014 텍스트 판정 부하 시험")
    parser.add_argument("--url", default="http://127.0.0.1:9100")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--concurrency", default="1,2,4,8", help="쉼표로 나눈 동시성 목록")
    parser.add_argument("--n", type=int, default=200, help="조건마다 보낼 요청 수")
    parser.add_argument("--mode", default="miss,hit", help="miss · hit (쉼표)")
    parser.add_argument("--set", default="tests/samples/short_text_eval.jsonl", help="miss 모드 바탕 문장")
    parser.add_argument("--label", default="", help="결과 파일 이름 꼬리 (예: mc2)")
    parser.add_argument("--out", default="data/text_loadtest")
    args = parser.parse_args()

    concurrency_list = [int(value) for value in args.concurrency.split(",") if value.strip()]   # '1,2,4' → [1, 2, 4]
    mode_list = [value.strip() for value in args.mode.split(",") if value.strip()]
    base_texts = load_base_texts(args.set)
    os.makedirs(args.out, exist_ok=True)

    print("=" * 80)
    print(f"*부하 시험: {args.url} · 모드 {mode_list} · 동시성 {concurrency_list} · 조건마다 {args.n}건")
    summaries:list = []
    for mode in mode_list:
        for concurrency in concurrency_list:
            summary = run_condition(url=args.url, api_key=args.api_key, mode=mode, concurrency=concurrency,
                                    total=args.n, base_texts=base_texts)
            summaries.append(summary)
            print(f"\t{mode} 동시 {concurrency}: 서버 p50 {summary['server_p50_ms']} · p95 {summary['server_p95_ms']} · "
                  f"왕복 p95 {summary['rtt_p95_ms']} ms · BUSY {summary['busy']}/{summary['n']} · 기타 오류 {summary['other_errors']} · "
                  f"{summary['rps']} 건/초", flush=True)

    # 결과 파일
    suffix = ""
    if args.label:
        suffix = "_" + args.label
    csv_path = os.path.join(args.out, f"text_loadtest{suffix}.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=list(summaries[0].keys()))
        writer.writeheader()
        writer.writerows(summaries)

    md_path = os.path.join(args.out, f"text_loadtest{suffix}.md")
    with open(md_path, "w", encoding="utf-8") as md_file:
        md_file.write("| 모드 | 동시 | n | 성공 | BUSY율 | 기타오류 | 서버 p50 | 서버 p95 | 서버 최대 | 왕복 p95 | 건/초 |\n")
        md_file.write("|---|---|---|---|---|---|---|---|---|---|---|\n")
        for summary in summaries:
            md_file.write(f"| {summary['mode']} | {summary['concurrency']} | {summary['n']} | {summary['ok']} | "
                          f"{summary['busy_rate']:.1%} | {summary['other_errors']} | {summary['server_p50_ms']} | "
                          f"{summary['server_p95_ms']} | {summary['server_max_ms']} | {summary['rtt_p95_ms']} | {summary['rps']} |\n")
    print(f"*결과: {csv_path}, {md_path}")
    print("=" * 80)


if __name__ == "__main__":
    main()
