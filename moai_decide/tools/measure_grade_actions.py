#----------------------------------------------------------------------
# MD-050 등급별 보호 조치 측정 (SC-001 ~ SC-007) — 판정기 · 받는 쪽은 가짜, 저장 · 규칙 · 전송은 실제 코드
# - 실행 : cd moai_decide && .venv/bin/python tools/measure_grade_actions.py --out ../specs/MD-050-grade-protection-actions/측정결과.json
# - 걸리는 시간 : 약 30초. 임시 폴더의 결과 DB 를 쓰고 운영 DB 는 건드리지 않는다
#----------------------------------------------------------------------

import argparse
import collections
import contextlib
import io
import json
import os
import random
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import src.server.app as app_module                                                    # noqa: E402
from src.server.actions.facts import open_db                                           # noqa: E402
from src.server.actions.local_encrypt import decrypt_copy                              # noqa: E402
from src.server.schemas import ClassifyRequest                                         # noqa: E402
from tests.test_grade_actions import C_RULE, KEY_TEXT, S_RULE, ReceiverHandler, ServerTest   # noqa: E402

RANDOM = random.Random(50)


class Bench(ServerTest):
    """시험의 준비 과정(가짜 판정기 · 받는 쪽 · 임시 DB)을 그대로 씀"""

    def runTest(self):
        pass

    # 판정 하나. kind : C · S · O · wait(사람 확인 대기) · error(없는 파일)
    def judge(self, name:str, kind:str, doc_id:str):
        self.classifier.code = kind if kind in "CSO" else "S"
        path = self.write(name) if kind != "error" else os.path.join(self.work_dir, "없음_" + name)
        with app_module_wait(self, kind == "wait"):
            return app_module._classify_and_save(ClassifyRequest(source_type="document", path=path), doc_id=doc_id)

    def post(self, path:str, **body) -> dict:
        return self.client.post(path, json=body).json()


# 저장 직후 · 조치 앞에서 '사람 확인 대기' 로 바꿔 둠
@contextlib.contextmanager
def app_module_wait(bench, is_waiting:bool):
    original = app_module._send_zone_alert
    if is_waiting:
        app_module._send_zone_alert = lambda response, **_more: bench.mark_review(response.request_id)
    try:
        yield
    finally:
        app_module._send_zone_alert = original


# SC-001 : 섞인 30건
def measure_rules(bench) -> dict:
    kinds = ["S"] * 9 + ["C"] * 7 + ["O"] * 7 + ["wait"] * 4 + ["error"] * 3
    RANDOM.shuffle(kinds)
    expected = {"S": "encrypt", "C": "export_deny"}
    for index, kind in enumerate(kinds):
        bench.judge(f"r{index}.txt", kind, f"R-{index}")
    bench.service.wait_idle()
    sent = collections.defaultdict(list)
    for item in ReceiverHandler.received:
        sent[item["body"]["doc_id"]].append(item["body"]["action"])
    right = sum(sent.get(f"R-{index}", []) == ([expected[kind]] if kind in expected else []) for index, kind in enumerate(kinds))
    return {"documents": len(kinds), "right": right, "sent": len(ReceiverHandler.received), "pass": right == 30}


# SC-002 : 저장된 500건 사전 시험
def measure_dry_run(bench) -> dict:
    bench.settings["GRADE_ACTIONS"]["ENABLED"] = False
    kinds = RANDOM.choices("CSO", weights=(1, 6, 5), k=500)
    for index, kind in enumerate(kinds):
        bench.judge(f"d{index}.txt", kind, f"D-{index}")
    bench.settings["GRADE_ACTIONS"]["ENABLED"] = True
    bench.use_rules([S_RULE])
    started = time.perf_counter()
    counts = bench.post("/actions/dry-run")["counts"]
    seconds = time.perf_counter() - started
    is_same = counts["by_action"] == {"S · dms · encrypt": kinds.count("S")} and counts["uncovered_cs"] == kinds.count("C") and counts["documents"] == 500
    bench.service.wait_idle()
    return {"documents": 500, "counts": counts, "seconds": round(seconds, 3), "received": len(ReceiverHandler.received), "pass": is_same and not ReceiverHandler.received}


# SC-003 : 500 세 번 뒤 200
def measure_retry(bench) -> dict:
    ReceiverHandler.statuses = [500, 500, 500]
    bench.judge("t.txt", "S", "T-1")
    bench.service.wait_idle()
    statuses = [item["status"] for item in ReceiverHandler.received]
    log = [(item["status"], item["attempts"]) for item in bench.log()]
    return {"statuses": statuses, "log": log, "pass": statuses == [500, 500, 500, 200] and log == [("sent", 4)]}


# SC-004 : 판정 한 건이 늦어지는 정도. 켬 · 끔을 번갈아 재서 컴퓨터 상태 차이를 없앰
def measure_delay(bench) -> dict:
    times = {True: [], False: []}
    for index in range(400):
        is_on = index % 2 == 0
        bench.settings["GRADE_ACTIONS"]["ENABLED"] = is_on
        started = time.perf_counter()
        bench.judge(f"p{index}.txt", "S", f"P-{index}")
        times[is_on].append((time.perf_counter() - started) * 1000)
    bench.settings["GRADE_ACTIONS"]["ENABLED"] = True
    bench.service.wait_idle()
    result = {"on_ms": round(statistics.median(times[True]), 2), "off_ms": round(statistics.median(times[False]), 2),
              "on_p90_ms": round(statistics.quantiles(times[True], n=10)[8], 2), "off_p90_ms": round(statistics.quantiles(times[False], n=10)[8], 2)}
    result["added_ms"] = round(result["on_ms"] - result["off_ms"], 2)
    return {**result, "runs_each": 200, "pass": result["added_ms"] <= 20}


# SC-005 : 200건에 v1 을 건 뒤, 일부는 등급이 바뀌고 규칙표도 v2 로
def measure_reapply(bench) -> dict:
    grades = RANDOM.choices("CSO", k=200)
    for index, grade in enumerate(grades):
        bench.judge(f"a{index}.txt", grade, f"A-{index}")
    bench.service.wait_idle()
    bench.settings["GRADE_ACTIONS"]["ENABLED"] = False                    # 바뀐 등급은 계획에서 찾게
    expected = set()
    for index in range(200):
        old_grade, new_grade = grades[index], grades[index]
        if index % 10 == 0:
            new_grade = RANDOM.choice([grade for grade in "CSO" if grade != old_grade])
            bench.judge(f"a{index}.txt", new_grade, f"A-{index}")
        old_actions = {"S": {"encrypt"}, "C": {"export_deny"}, "O": set()}[old_grade]
        new_actions = {"S": {"encrypt"}, "C": {"export_deny", "watermark"}, "O": set()}[new_grade]
        expected |= {(f"A-{index}", "add", action) for action in new_actions - old_actions}
        expected |= {(f"A-{index}", "manual", action) for action in old_actions - new_actions}
    bench.settings["GRADE_ACTIONS"]["ENABLED"] = True
    bench.settings["GRADE_ACTIONS"]["LIST_LIMIT"] = 1000
    bench.use_rules([S_RULE, {**C_RULE, "do": C_RULE["do"] + [{"target": "dms", "action": "watermark"}]}])
    plan = bench.post("/actions/reapply/plan", dry_run_id=bench.post("/actions/dry-run")["dry_run_id"])
    found = {(item["doc_id"], item["kind"], item["action"]) for item in plan["items"]}
    bench.post("/actions/reapply", plan_id=plan["plan_id"])
    bench.service.wait_idle()
    run = bench.client.get(f"/actions/runs/{plan['plan_id']}").json()
    return {"documents": 200, "expected": len(expected), "found": len(found), "same": len(found & expected), "counts": plan["counts"], "run": run["progress"],
            "pass": found == expected and run["status"] == "done"}


# SC-006 · SC-007 : 데모 사본 30건과 키
def measure_demo(bench) -> dict:
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        bench.use_demo()
        grades = RANDOM.choices("CSO", k=30)
        before = {}
        for index, grade in enumerate(grades):
            bench.judge(f"e{index}.txt", grade, None)
            path = os.path.join(bench.work_dir, f"e{index}.txt")
            with open(path, "rb") as source_file:
                before[index] = (os.stat(path).st_mtime_ns, source_file.read())
        bench.service.wait_idle()
        shown = "".join(bench.client.get(path).text for path in ("/actions/rules", "/actions/log")) + json.dumps(bench.post("/actions/dry-run"))
    copies = set(os.listdir(os.path.join(bench.work_dir, "poc")))
    expected = {f"e{index}.txt.moaienc" for index, grade in enumerate(grades) if grade != "O"}
    is_restored, is_untouched = True, True
    for index, (mtime, content) in before.items():
        path = os.path.join(bench.work_dir, f"e{index}.txt")
        with open(path, "rb") as source_file:
            is_untouched = is_untouched and (os.stat(path).st_mtime_ns, source_file.read()) == (mtime, content)
        if f"e{index}.txt.moaienc" in copies:
            is_restored = is_restored and decrypt_copy(os.path.join(bench.work_dir, "poc", f"e{index}.txt.moaienc"), bytes(range(32)))[0] == content
    with open(bench.store.db_path, "rb") as db_file:
        db_bytes = db_file.read()
    key_count = (output.getvalue() + shown).count(KEY_TEXT) + db_bytes.count(KEY_TEXT.encode("ascii")) + db_bytes.count(bytes(range(32)))
    return {"SC-006": {"documents": 30, "copies": len(copies), "expected": len(expected), "restored": is_restored, "originals_untouched": is_untouched,
                       "pass": copies == expected and is_restored and is_untouched},
            "SC-007": {"key_found": key_count, "pass": key_count == 0}}


# 계획서의 성능 목표 : 1만 건 사전 시험 10초 이하
def measure_large(bench) -> dict:
    bench.judge("base.txt", "S", "L-0")
    with open_db(bench.store.db_path) as connection:
        names = [row["name"] for row in connection.execute("PRAGMA table_info(classify_results)") if row["name"] not in ("id", "request_id", "doc_id")]
        columns = ", ".join(names)                                         # 표에서 읽은 칸 이름 (바깥 값이 아님)
        connection.execute(f"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 9999) INSERT INTO classify_results (request_id, doc_id, {columns}) "
                           f"SELECT 'L' || i, 'L-' || i, {columns} FROM n, classify_results WHERE id = 1")
    started = time.perf_counter()
    counts = bench.post("/actions/dry-run")["counts"]
    seconds = round(time.perf_counter() - started, 2)
    return {"documents": counts["documents"], "seconds": seconds, "pass": counts["documents"] == 10000 and seconds <= 10}


def main() -> int:
    parser = argparse.ArgumentParser(description="MD-050 측정")
    parser.add_argument("--out", default="", help="결과 JSON 파일")
    args = parser.parse_args()
    results:dict = {}
    steps = [("SC-001", measure_rules), ("SC-002", measure_dry_run), ("SC-003", measure_retry), ("SC-004", measure_delay), ("SC-005", measure_reapply),
             ("demo", measure_demo), ("1만 건 사전 시험", measure_large)]
    for name, measure in steps:
        bench = Bench()
        with contextlib.redirect_stdout(io.StringIO()):                    # 결과 저장소 로그는 숨김
            bench.setUp()
            try:
                result = measure(bench)
            finally:
                bench.doCleanups()
        results.update(result if name == "demo" else {name: result})
    for name, result in results.items():
        print(f"{'통과' if result['pass'] else '미달'}  {name}  {json.dumps(result, ensure_ascii=False)}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as out_file:
            json.dump(results, out_file, ensure_ascii=False, indent=2)
    return 0 if all(result["pass"] for result in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
