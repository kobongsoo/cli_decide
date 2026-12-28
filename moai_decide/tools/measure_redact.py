#----------------------------------------------------------------------
# MD-038 근거 가림 측정 (SC-001 원래 값 새어 나감 · SC-002 등급 불변 · SC-004 늘어난 시간 · SC-005 인명 규칙)
# - 설치 : 없음 (서버와 같은 .venv)
# - 준비 : 판정 모델 8082 · 그림 모델 8085 가 켜져 있어야 함. 표본은 tests/make_redact_samples.py 로 만듦
# - 실행 : cd moai_decide && .venv/bin/python tools/measure_redact.py --samples <표본 폴더> --out 결과.json
#          옵션 --names-only : 모델 없이 SC-005 만
# - 운영 설정 · 결과 DB 는 건드리지 않는다 : 설정은 메모리에서만 바꾸고, 결과는 임시 DB 에 저장한다.
# - 출처 : cli_decide/specs/MD-038-evidence-redact/spec.md (Success Criteria)
#----------------------------------------------------------------------
# 재는 방법 :
#   1) 진짜 모델로 한 번 판정한다. 저장된 결과(원래 근거)와 나간 응답(가린 근거)을 견준다
#      => 같은 판정 하나를 견주므로 모델이 흔들려 생기는 차이가 섞이지 않는다
#   2) 저장된 결과를 콜백 · 작업 조회 · 결과 조회 · 웹 화면 · MCP 의 실제 코드로 내보내 원래 값이 있는지 찾는다
#----------------------------------------------------------------------

import argparse
import asyncio
import contextlib
import copy
import io
import json
import os
import re
import statistics
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import src.server.app as app_module                                     # noqa: E402
import src.server.callback as callback_module                           # noqa: E402
import src.server.result_store as store_module                          # noqa: E402
from src.server.evidence_redact import redact_response_dict             # noqa: E402
from src.server.mcp_server import GuardTools, merge_mcp_settings        # noqa: E402
from src.server.schemas import ClassifyRequest                          # noqa: E402
from src.server.sensitive_types import find_sensitive                   # noqa: E402

GRADE_KEYS = ["code", "label", "confidence", "probs"]
PARALLEL = 3           # 모델 판정을 동시에 몇 건
REPEAT = 50            # 시간은 짧아서 한 건을 50번 재고 중앙값을 씀


#------------------------------------------------------------------
# 결과 글에 원래 값이 있는지 (붙임표 · 띄어쓰기를 바꿔 쓴 것도 찾음)
# -out: leaked:list = 새어 나간 값들
#------------------------------------------------------------------
def leaked_values(body, values:list) -> list:
    text = json.dumps(body, ensure_ascii=False)
    squeezed = re.sub(r"[\s\-.]", "", text)
    return [value for value in values if value in text or re.sub(r"[\s\-.]", "", value) in squeezed]


#------------------------------------------------------------------
# 저장된 결과를 나가는 길 다섯 곳의 실제 코드로 내보낸다.
# -in : raw:dict = 가리기 전 /classify 응답, request_id:str
# -out: outputs:dict = {'callback': …, 'jobs': …, 'results_api': …, 'web_ui': …, 'mcp': …}
#------------------------------------------------------------------
def channel_outputs(raw:dict, path:str, settings:dict) -> dict:
    outputs:dict = {}
    row = app_module.get_result_store().get_result(raw["request_id"])
    outputs["results_api"] = app_module._redact_stored_row(row=row, ui_header=None)
    outputs["web_ui"] = app_module._redact_row(row=row, channel="web_ui")

    job = {"job_id": "j_1", "doc_id": "d", "source_type": "document", "path": path, "status": "done", "created_at": "-", "result": raw,
           "callback_url": "http://127.0.0.1:1/x"}
    outputs["jobs"] = app_module._job_to_response(job).model_dump(mode="json")
    sender = callback_module.CallbackSender(job_store=mock.Mock(get_job=lambda job_id: job), settings_getter=lambda: settings,
                                            lexicon_getter=app_module._keyword_lexicon)
    with mock.patch.object(callback_module, "is_callback_url_allowed", return_value=(True, "")), \
         mock.patch.object(callback_module, "send_callback", return_value=(True, 1, "")) as send:
        sender._send_and_record("j_1")
    outputs["callback"] = send.call_args.kwargs["payload"]

    tools = GuardTools(mcp_settings=merge_mcp_settings({"EVIDENCE_REDACT": settings["EVIDENCE_REDACT"]}, environ={}), guard_settings={},
                       log_file=io.StringIO())
    tools.client.post = mock.AsyncMock(return_value=(200, raw))
    outputs["mcp"] = asyncio.run(tools.classify_file(path=path))
    return outputs


#------------------------------------------------------------------
# SC-001 · SC-002 · SC-004
#------------------------------------------------------------------
def measure_pipeline(samples_dir:str) -> dict:
    with open(os.path.join(samples_dir, "manifest.json"), encoding="utf-8") as manifest_file:
        manifest = json.load(manifest_file)

    # 1) 설정은 메모리에서만 : 가림 켬, 임시 결과 DB
    settings = copy.deepcopy(app_module._load_settings())
    settings["EVIDENCE_REDACT"] = {"ENABLED": True, "HASH_SECRET": "measure-only"}
    settings["SECURITY"] = {**settings["SECURITY"], "ALLOWED_LOCAL_DIRS": [samples_dir], "INCLUDE_EXCERPT": True, "API_KEY": ""}
    settings["ASYNC"] = {"ENABLED": False, "CALLBACK_SECRET": "measure-only"}
    app_module._load_settings = lambda: settings
    log = io.StringIO()
    rows:list = []
    with tempfile.TemporaryDirectory() as work_dir, contextlib.redirect_stdout(log):
        store_module._g_result_store = store_module.ResultStore(db_path=os.path.join(work_dir, "r.db"))
        app_module.startup_event()

        # 2) 판정 원본을 잡아 두려고 저장 함수의 결과를 옆에서 받아 적음
        raw_of:dict = {}
        original_classify = app_module._classify_and_save

        def classify_and_keep(request, batch_id=None):
            response = original_classify(request=request, batch_id=batch_id)
            raw_of[request.path] = response.model_dump(mode="json")
            return response
        app_module._classify_and_save = classify_and_keep

        # 3) 판정 : 요청 모양을 먼저 모두 만들어 보고(틀리면 바로 멈춤) 3건씩 동시에 부른다
        requests = [ClassifyRequest(source_type=sample["source_type"], path=sample["path"]) for sample in manifest]

        def classify_one(request):
            started = time.perf_counter()
            response = app_module.classify(request).model_dump(mode="json")
            return response, (time.perf_counter() - started) * 1000
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            answers = list(pool.map(classify_one, requests))

        # 4) 견주기 (모델을 부르지 않음, 시간은 하나씩 잼)
        for sample, (safe, classify_ms) in zip(manifest, answers):
            raw = raw_of[sample["path"]]
            row = {"name": os.path.basename(sample["path"]), "group": sample["group"], "kind": sample["kind"], "status": raw["status"],
                   "classify_ms": round(classify_ms, 1)}
            if raw["status"] != "success":
                row["error"] = raw.get("error")
                rows.append(row)
                continue
            row["code"] = raw["result"]["code"]
            row["same_grade"] = all(raw["result"][key] == safe["result"][key] for key in GRADE_KEYS)

            # 새어 나감 : 가리기 전에 값이 있었는지(시험이 뜻이 있는지) · 채널마다 나간 값
            row["raw_leaks"] = len(leaked_values(raw, sample["values"]))
            outputs = {"response": safe, **channel_outputs(raw=raw, path=sample["path"], settings=settings)}
            row["leaks"] = {channel: len(leaked_values(body, sample["values"])) for channel, body in outputs.items()}
            row["rationale"] = safe["result"]["rationale"]

            # 가림에 걸린 시간
            times_ms:list = []
            for _ in range(REPEAT):
                started = time.perf_counter()
                redact_response_dict(response=raw, channel="response", settings=settings, lexicon=app_module._keyword_lexicon())
                times_ms.append((time.perf_counter() - started) * 1000)
            row["redact_ms"] = round(statistics.median(times_ms), 3)
            rows.append(row)

    done = [row for row in rows if row["status"] == "success"]
    critical = [row for row in done if row["group"] == "c"]
    judged_c = [row for row in critical if row["code"] == "C"]
    redact_times = sorted(row["redact_ms"] for row in done)
    all_values = [value for sample in manifest for value in sample["values"]]
    return {
        "samples": len(rows), "failed": [row for row in rows if row["status"] != "success"],
        "critical_samples": len(critical), "judged_c": len(judged_c),
        "raw_had_values": sum(1 for row in judged_c if row["raw_leaks"]),
        "leaked_docs_by_channel": {channel: sum(1 for row in judged_c if row["leaks"][channel]) for channel in judged_c[0]["leaks"]},
        "values_in_redact_log": sum(1 for line in log.getvalue().splitlines() if line.startswith("*[redact]") and leaked_values(line, all_values)),
        "same_grade": sum(1 for row in done if row["same_grade"]), "same_grade_of": len(done),
        "redact_ms": {"median": statistics.median(redact_times), "p90": redact_times[int(len(redact_times) * 0.9)], "max": redact_times[-1],
                      "median_c": statistics.median(row["redact_ms"] for row in judged_c)},
        "classify_total_s": round(sum(row["classify_ms"] for row in rows) / 1000, 1), "rows": rows,
    }


#------------------------------------------------------------------
# SC-005 인명 규칙 : 이름이 든 글 · 이름이 아닌 낱말이 든 글 
# -in : file_name:str = names.json(규칙을 고칠 때 본 문장) | names_new.json(고친 뒤 새로 쓴 문장 — 이쪽으로 판단)
#   => 이름표 · 직함 옆이 아닌 '문장 속 이름' 은 규칙이 잡지 못하는 자리라 따로 센다
#------------------------------------------------------------------
def measure_names(file_name:str) -> dict:
    with open(os.path.join(ROOT_DIR, "tests", "samples", "redact", file_name), encoding="utf-8") as names_file:
        cases = json.load(names_file)
    groups:dict = {}
    false_found:list = []
    found_total = 0
    for case in cases:
        found = [match.value for match in find_sensitive(text=case["text"], types=["person"])]
        found_total += len(found)
        for name in case["names"]:
            group = groups.setdefault(case["place"], {"names": 0, "missed": []})
            group["names"] += 1
            if name not in found:
                group["missed"].append(case["text"])
        false_found += [f"{value} ← {case['text']}" for value in found if value not in case["names"]]
    near = [group for place, group in groups.items() if place != "문장 속"]
    near_names = sum(group["names"] for group in near)
    all_names = sum(group["names"] for group in groups.values())
    return {"places": groups, "missed_near": sum(len(group["missed"]) for group in near), "names_near": near_names,
            "missed_all": sum(len(group["missed"]) for group in groups.values()), "names_all": all_names,
            "found": found_total, "false_found": false_found}


def main() -> int:
    parser = argparse.ArgumentParser(description="MD-038 근거 가림 측정")
    parser.add_argument("--samples", default="", help="tests/make_redact_samples.py 가 만든 폴더")
    parser.add_argument("--out", default="", help="결과 JSON 파일")
    parser.add_argument("--names-only", action="store_true", help="모델 없이 인명 규칙만")
    args = parser.parse_args()
    report:dict = {"names_tuned": measure_names("names.json"), "names_new": measure_names("names_new.json")}
    if not args.names_only:
        assert args.samples, f'--samples is empty'
        report["pipeline"] = measure_pipeline(samples_dir=os.path.abspath(args.samples))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as out_file:
            json.dump(report, out_file, ensure_ascii=False, indent=1)
    if "pipeline" in report:
        print(json.dumps({key: value for key, value in report["pipeline"].items() if key != "rows"}, ensure_ascii=False, indent=1))
    for key in ("names_tuned", "names_new"):
        print(key, json.dumps(report[key], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
