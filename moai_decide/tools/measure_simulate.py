#----------------------------------------------------------------------
# MD-045 실제 측정 — 따로 띄운 시험 서버에서 문서를 분류한 뒤, 후보 정책으로 시뮬레이션해 시간 · 불변 · 맞음을 잰다
# - 실행 : python tools/measure_simulate.py --work <빈 폴더> --files files.txt --sample 300
# - files.txt = 문서 절대 경로를 한 줄에 하나씩
# - 결과 DB · 시뮬레이션 DB 는 --work 폴더에만 만든다. 운영 서버(9100)와 운영 DB 는 건드리지 않는다. LLM 서버(8082)는 같이 쓴다
# - 결과 : <work>/measure.json (문서 글 없음)
#----------------------------------------------------------------------
# 순서 :
#   1) 지금 정책으로 모두 분류 (비교 기준)      2) 후보 정책으로 시뮬레이션 (stored) — 도중에 실시간 작업 하나를 넣어 기다린 시간을 잼
#   3) 결과 DB 가 그대로인지                     4) 후보 정책을 실제로 적용한 서버에서 바뀐 문서를 분류해 시뮬레이션과 같은지
#----------------------------------------------------------------------

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.request

import yaml      # pip install PyYAML

# 전역 변수들 선언
#----------------------------------------------------------------------
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT:int = 9146
HOST_URL:str = f"http://127.0.0.1:{PORT}"
CHECK_COUNT:int = 40             # 4) 에서 실제로 분류해 볼 문서 수 (등급이 바뀐 문서 먼저)
OLD_TEXT:str = "Secure: 감사·입찰계약·기술개발·인사관리·의사결정 과정, 개인정보"
NEW_TEXT:str = "Secure: 입찰계약·기술개발, 개인정보"   # 후보 : S 등급 설명에서 '감사 · 인사관리 · 의사결정 과정' 을 뺀 가상의 개정


# 서버 프로세스 본체 (결과 DB 를 --work 로 돌리고 uvicorn 실행)
def serve(result_db:str):
    sys.path.insert(0, ROOT_DIR)
    import uvicorn
    from src.server import result_store
    result_store._g_result_store = result_store.ResultStore(db_path=result_db)
    from src.server.app import app
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


# API 호출  -out: 응답 dict
def call(method:str, path:str, body=None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(HOST_URL + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


# 시험 서버 켜기 (정책 파일만 바꿔 두 번 씀)
def start_server(work:str, policy_path:str, name:str):
    with open(os.path.join(ROOT_DIR, "config", "settings.yaml"), encoding="utf-8") as settings_file:
        settings = yaml.safe_load(settings_file)
    settings["POLICY"]["PATH"] = policy_path
    settings["ASYNC"]["ENABLED"] = True
    settings["WEB_UI"]["ENABLED"] = False
    settings["RECLASSIFY_SIMULATE"].update({"ENABLED": True, "CANDIDATE_DIR": os.path.join(work, "candidates"), "DB_PATH": os.path.join(work, "simulations.db")})
    settings_path = os.path.join(work, f"settings_{name}.yaml")
    with open(settings_path, "w", encoding="utf-8") as settings_file:
        yaml.safe_dump(settings, settings_file, allow_unicode=True, sort_keys=False)
    log_file = open(os.path.join(work, f"server_{name}.log"), "w", encoding="utf-8")
    process = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--serve", os.path.join(work, f"results_{name}.db")], cwd=ROOT_DIR,
                               env={**os.environ, "MOAI_DECIDE_SETTINGS": settings_path}, stdout=log_file, stderr=log_file)
    for _ in range(120):
        try:
            call("GET", "/health")
            return process
        except OSError:
            time.sleep(1)
    process.terminate()
    raise RuntimeError("시험 서버가 뜨지 않음")


# 비동기로 모두 분류하고 끝날 때까지 기다림  -out: ({경로: 결과}, 걸린 초)
def classify_all(paths:list, prefix:str):
    start_time = time.time()
    job_ids:dict = {}
    for index, path in enumerate(paths):
        accepted = call("POST", "/classify/async", {"source_type": "document", "path": path, "doc_id": f"{prefix}-{index:03d}"})
        job_ids[path] = accepted["job_id"]
    results:dict = {}
    while len(results) < len(paths):
        for path, job_id in job_ids.items():
            if path in results:
                continue
            job = call("GET", f"/jobs/{job_id}")
            if job["status"] not in ("done", "error"):
                break                                  # 넣은 순서대로 처리되므로 뒤는 아직
            results[path] = job
        print(f"*{prefix} {len(results)}/{len(paths)}", flush=True)
        time.sleep(3)
    return results, time.time() - start_time


# 결과 DB 내용의 해시 (작업 표만 빼고)
def digest_results(path:str) -> str:
    digest = hashlib.sha256()
    with sqlite3.connect(path) as connection:
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'classify_jobs' ORDER BY name")]
        for table in tables:
            digest.update(repr(connection.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()).encode())
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", default="")
    parser.add_argument("--work", default="")
    parser.add_argument("--files", default="")
    parser.add_argument("--sample", type=int, default=300)
    arguments = parser.parse_args()
    if arguments.serve:
        serve(arguments.serve)
        return

    work = os.path.abspath(arguments.work)
    os.makedirs(os.path.join(work, "candidates"), exist_ok=True)
    with open(arguments.files, encoding="utf-8") as list_file:
        paths = [line.strip() for line in list_file if line.strip()]
    policy_path = os.path.join(ROOT_DIR, "config", "cso_policy.yaml")
    with open(policy_path, encoding="utf-8") as policy_file:
        policy_text = policy_file.read()
    assert policy_text.count(OLD_TEXT) == 1, f'policy text changed'
    candidate_path = os.path.join(work, "candidates", "cso_policy_candidate.yaml")
    with open(candidate_path, "w", encoding="utf-8") as candidate_file:
        candidate_file.write(policy_text.replace(OLD_TEXT, NEW_TEXT))
    report:dict = {"documents": len(paths)}

    # 1) ~ 3)
    process = start_server(work, policy_path, "current")
    try:
        _results, report["classify_seconds"] = classify_all(paths, "BASE")
        result_db = os.path.join(work, "results_current.db")
        before = digest_results(result_db)
        start_time = time.time()
        created = call("POST", "/reclassify/simulate", {"candidate_policy": "cso_policy_candidate.yaml", "sample_size": arguments.sample, "seed": 20261230, "requested_by": "측정"})
        report["create_seconds"] = time.time() - start_time
        simulation_id = created["simulation_id"]

        # 도는 중에 실시간 작업 하나 (이 작업이 남기는 결과 1건은 아래 불변 비교 뒤에 셈)
        live_wait = None
        while True:
            simulation = call("GET", f"/reclassify/simulate/{simulation_id}?items=500")
            if simulation["status"] not in ("queued", "running"):
                break
            if live_wait is None and simulation["progress"]["judged"] >= 20:
                report["unchanged_while_running"] = digest_results(result_db) == before
                live_start = time.time()
                job_id = call("POST", "/classify/async", {"source_type": "document", "path": paths[-1], "doc_id": "LIVE", "options": {}, "force": True})["job_id"]
                while call("GET", f"/jobs/{job_id}")["status"] not in ("done", "error"):
                    time.sleep(0.2)
                live_wait = time.time() - live_start
                before = digest_results(result_db)
            print(f"*시뮬레이션 {simulation['progress']}", flush=True)
            time.sleep(3)
        report["simulate_seconds"] = time.time() - start_time
        report["live_job_seconds"] = live_wait
        report["unchanged_after"] = digest_results(result_db) == before
        with sqlite3.connect(result_db) as connection:
            report["jobs_with_result"] = connection.execute(
                "SELECT COUNT(*) FROM classify_jobs WHERE options_json LIKE '%_simulate%' AND json_extract(result_json, '$.result') IS NOT NULL").fetchone()[0]
        with urllib.request.urlopen(f"{HOST_URL}/reclassify/simulate/{simulation_id}?format=md") as response:
            markdown = response.read().decode()
        with open(os.path.join(work, "report.md"), "w", encoding="utf-8") as markdown_file:
            markdown_file.write(markdown)
    finally:
        process.terminate()
        process.wait()
    report["simulation"] = {key: value for key, value in simulation.items() if key not in ("lowered_items", "evidence_changed_items")}

    # 4) 후보를 실제로 적용한 서버의 판정과 견줌 (등급이 바뀐 문서 먼저, 나머지로 채움)
    with sqlite3.connect(os.path.join(work, "simulations.db")) as connection:
        items = connection.execute("SELECT source_request_id, from_grade, to_grade FROM simulation_items WHERE status = 'judged' "
                                   "ORDER BY from_grade = to_grade, source_request_id").fetchall()
    with sqlite3.connect(result_db) as connection:
        path_of = dict(connection.execute("SELECT request_id, input_path FROM classify_results").fetchall())
    simulated = {path_of[request_id]: to_grade for request_id, _from_grade, to_grade in items[:CHECK_COUNT]}
    process = start_server(work, candidate_path, "candidate")
    try:
        real, _seconds = classify_all(list(simulated), "REAL")
    finally:
        process.terminate()
        process.wait()
    same:int = 0
    for path, job in real.items():
        result = (job.get("result") or {}).get("result") or {}
        same += (result.get("final_grade") or result.get("code")) == simulated[path]
    report["applied_check"] = {"checked": len(real), "same": same}

    with open(os.path.join(work, "measure.json"), "w", encoding="utf-8") as report_file:
        json.dump(report, report_file, ensure_ascii=False, indent=1)
    print(json.dumps({key: value for key, value in report.items() if key != "simulation"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
