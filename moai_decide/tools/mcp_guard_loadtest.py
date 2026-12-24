#----------------------------------------------------------------------
# MCP 등급 가드 측정 도구 (MD-029 SC-001~004) — MCP 경로와 직접 API 의 지연 · 등급 일치 · 부하
# - 설치 : pip install -r requirements.txt (mcp)
# - 실행 : cd moai_decide && .venv/bin/python tools/mcp_guard_loadtest.py --url http://127.0.0.1:9116 \
#            --concurrency 1,2,4,8 --n 100 --out <결과 폴더>
# - 출처 : specs/MD-029-agent-grade-guard (tasks T024)
#----------------------------------------------------------------------
# 순서 :
#   1) 일치(SC-002) : 평가셋 문항마다 직접 API → MCP 로 물어 등급 · 확률 비교.
#      같은 글은 캐시에 걸리므로, 사이에 POST /policy/reload 로 캐시를 비워 MCP 쪽도 모델이 다시 판정하게 한다.
#   2) 지연(SC-001) : 직접 · MCP 를 번갈아 한 건씩 (고유한 글이라 캐시 안 걸림). 번갈아 재야 모델 속도 변화가 양쪽에 같이 걸린다.
#   3) 부하(SC-004) : 동시 N건을 MCP 로 보내 ok · busy 비율과 최대 시간
#   대상 서버는 시험용으로 따로 띄운 것이어야 한다 (캐시를 비우고 가드 기록이 쌓임).
#----------------------------------------------------------------------

import argparse
import asyncio
import json
import math
import os
import sys
import time
import urllib.request
import uuid

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from mcp import Client, StdioServerParameters


#------------------------------------------------------------------
# 판정 서버에 직접 POST
# -in : url:str, path:str = '/classify/text', body:dict
# -out: response_body:dict
#------------------------------------------------------------------
def post_direct(url:str, path:str, body:dict) -> dict:
    headers = {"Content-Type": "application/json", "X-API-Key": os.environ.get("MOAI_API_KEY", "")}
    request = urllib.request.Request(url + path, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


#------------------------------------------------------------------
# 분위수 (nearest-rank)
#------------------------------------------------------------------
def percentile(values:list, percent:float):
    if len(values) == 0:
        return None
    sorted_values = sorted(values)
    rank = max(1, math.ceil(percent / 100.0 * len(sorted_values)))
    return round(sorted_values[rank - 1], 1)


#------------------------------------------------------------------
# MCP 도구를 한 번 부른다.
# -out: (result:dict, elapsed_ms:float)
#------------------------------------------------------------------
async def call_mcp(client:Client, text:str):
    start_time = time.perf_counter()
    result = await client.call_tool("classify_text", {"text": text, "agent": "loadtest", "tool_name": "measure"})
    elapsed_ms = (time.perf_counter() - start_time) * 1000.0
    if result.is_error:
        raise RuntimeError(result.content[0].text)
    return result.structured_content, elapsed_ms


#------------------------------------------------------------------
# 1) 등급 일치
#------------------------------------------------------------------
async def measure_agreement(client:Client, url:str, texts:list) -> dict:
    direct_results:list = []
    for text in texts:
        body = await asyncio.to_thread(post_direct, url, "/classify/text", {"text": text})
        direct_results.append(body["result"])
    await asyncio.to_thread(post_direct, url, "/policy/reload", {})   # 캐시를 비워 MCP 쪽도 모델이 다시 판정하게

    same_code = 0
    same_probs = 0
    cached = 0
    for text, direct in zip(texts, direct_results):
        result, _ = await call_mcp(client=client, text=text)
        same_code = same_code + int(result["code"] == direct["code"])
        same_probs = same_probs + int(result["probs"] == direct["probs"])
        cached = cached + int(bool(result["cached"]))
    return {"n": len(texts), "same_code": same_code, "same_probs": same_probs, "mcp_cached": cached}


#------------------------------------------------------------------
# 2) 지연 : 직접 · MCP 번갈아 한 건씩
#------------------------------------------------------------------
async def measure_latency(client:Client, url:str, texts:list, total:int) -> dict:
    tag = uuid.uuid4().hex[:8]   # 실행마다 다른 꼬리표 (캐시에 걸리지 않게)
    direct_ms:list = []
    mcp_ms:list = []
    for index in range(total):
        base_text = texts[index % len(texts)]
        start_time = time.perf_counter()
        await asyncio.to_thread(post_direct, url, "/classify/text", {"text": f"{base_text} (참조 {tag}-d{index})"})
        direct_ms.append((time.perf_counter() - start_time) * 1000.0)
        _, elapsed_ms = await call_mcp(client=client, text=f"{base_text} (참조 {tag}-m{index})")
        mcp_ms.append(elapsed_ms)
    return {"n": total, "direct_p50_ms": percentile(direct_ms, 50), "direct_p95_ms": percentile(direct_ms, 95),
            "mcp_p50_ms": percentile(mcp_ms, 50), "mcp_p95_ms": percentile(mcp_ms, 95)}


#------------------------------------------------------------------
# 3) 부하 : 동시 concurrency 건씩 total 건
#------------------------------------------------------------------
async def measure_load(client:Client, texts:list, concurrency:int, total:int) -> dict:
    tag = uuid.uuid4().hex[:8]
    limit = asyncio.Semaphore(concurrency)
    statuses:dict = {}
    all_ms:list = []

    async def run_one(index:int):
        async with limit:
            result, elapsed_ms = await call_mcp(client=client, text=f"{texts[index % len(texts)]} (참조 {tag}-{index})")
        status = result["guard"]["status"]
        statuses[status] = statuses.get(status, 0) + 1
        all_ms.append(elapsed_ms)

    start_time = time.perf_counter()
    await asyncio.gather(*[run_one(index) for index in range(total)])   # total 건을 동시 한도 안에서
    wall_sec = time.perf_counter() - start_time
    return {"concurrency": concurrency, "n": total, "statuses": statuses, "p50_ms": percentile(all_ms, 50),
            "p95_ms": percentile(all_ms, 95), "max_ms": round(max(all_ms), 1), "rps": round(total / wall_sec, 2)}


#------------------------------------------------------------------
# 전체 측정 → <out>/mcp_guard_loadtest.json
#------------------------------------------------------------------
async def run(arguments):
    texts:list = []
    with open(arguments.eval_file, "r", encoding="utf-8") as eval_file:
        for line in eval_file:
            if line.strip():
                texts.append(json.loads(line)["text"])

    environ = {"MOAI_URL": arguments.url, "MOAI_API_KEY": os.environ.get("MOAI_API_KEY", "")}
    parameters = StdioServerParameters(command=sys.executable, args=["-m", "src.server.mcp_server"], cwd=PROJECT_ROOT, env=environ)
    report:dict = {}
    async with Client(parameters) as client:
        report["agreement"] = await measure_agreement(client=client, url=arguments.url, texts=texts)
        print(f"*일치:{report['agreement']}", flush=True)
        report["latency"] = await measure_latency(client=client, url=arguments.url, texts=texts, total=arguments.n)
        print(f"*지연:{report['latency']}", flush=True)
        report["load"] = []
        for concurrency_text in arguments.concurrency.split(","):
            row = await measure_load(client=client, texts=texts, concurrency=int(concurrency_text), total=arguments.n)
            report["load"].append(row)
            print(f"*부하:{row}", flush=True)

    os.makedirs(arguments.out, exist_ok=True)
    with open(os.path.join(arguments.out, "mcp_guard_loadtest.json"), "w", encoding="utf-8") as report_file:
        json.dump(report, report_file, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="시험용 판정 서버 주소")
    parser.add_argument("--concurrency", default="1,2,4,8")
    parser.add_argument("--n", type=int, default=100, help="지연 · 부하 조건마다 요청 수")
    parser.add_argument("--eval-file", default=os.path.join(PROJECT_ROOT, "tests/samples/short_text_eval.jsonl"))
    parser.add_argument("--out", required=True)
    asyncio.run(run(parser.parse_args()))
