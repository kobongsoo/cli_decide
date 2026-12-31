#----------------------------------------------------------------------
# MD-040 PC 에이전트 측정 (SC-001 · 002 · 003 · 005 · 006)
# - 실행 : cd moai_decide && .venv/bin/python tools/measure_pc_agent.py --out 결과.json     (1분 안쪽)
# - 진짜 서버를 127.0.0.1 에 띄우고 판정기만 가짜로 바꿈 (개수 · 시간 · 새는 것을 재는 것이라 등급의 정확도와 무관)
#----------------------------------------------------------------------

import argparse
import contextlib
import io
import json
import os
import random
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.moai_agent import snapshot                                   # noqa: E402
from agent.moai_agent.client import AgentClient                         # noqa: E402
from agent.moai_agent.scanner import Scanner                            # noqa: E402
from agent.moai_agent.ui import count_grades                            # noqa: E402
from agent.tests.test_agent_scan import LiveServerTest                  # noqa: E402
from tests.test_pc_agent_api import ADMIN, body_of                      # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
SECRET_WORDS:tuple = ("비밀사업", "인사기록", "바탕화면", "예산안")          # 파일 이름 · 폴더 이름에만 넣는 낱말


# PC 한 대 흉내 : 폴더 · 자료 폴더 · 오간 요청의 기록
class FakePc:

    def __init__(self, live:LiveServerTest, name:str, **settings):
        self.live = live
        self.folder = os.path.join(live.base.work_dir, name, "바탕화면")
        self.data_dir = os.path.join(live.base.work_dir, name, "agent")
        self.settings = {**live.settings, "folders": [self.folder], "max_uploads_per_run": 100000, **settings}
        self.sent:list = []

    def put(self, number:int):
        path = os.path.join(self.folder, f"인사기록{number % 20}", f"예산안_비밀사업_{number}.txt")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as source_file:
            source_file.write(body_of(number))

    def scan(self) -> dict:
        store = snapshot.LocalStore(self.data_dir)
        client = AgentClient(server=self.settings["server"], data_dir=self.data_dir)
        send = client.request

        def record(method, path, body=None, headers={}):
            self.sent.append((method, path, json.dumps(headers, ensure_ascii=False), body.decode("utf-8") if isinstance(body, bytes) else ""))
            return send(method, path, body, headers)

        client.request = record
        start = time.perf_counter()
        result = Scanner(settings=self.settings, store=store, client=client).run()
        result["seconds"] = round(time.perf_counter() - start, 2)
        self.counts = count_grades(list(store.load().values()))
        store.close()
        return result


# 요청과 서버 DB 에서 이름 낱말 찾기 (그대로 · \\uXXXX · URL 인코딩)
def find_leaks(pcs:list, db_path:str) -> int:
    from urllib.parse import quote
    texts = ["\n".join(" ".join(request) for pc in pcs for request in pc.sent)]
    with contextlib.closing(sqlite3.connect(db_path)) as connection:
        texts.append("\n".join(connection.iterdump()))
    return sum(text.count(form) for text in texts for word in SECRET_WORDS for form in {word, word.encode("unicode_escape").decode(), quote(word)})


def measure() -> dict:
    live = LiveServerTest("test_waits_for_result")
    live.setUp()
    try:
        base, random_source, result = live.base, random.Random(40), {}
        base.settings["PC_AGENT"]["MAX_WAITING_PER_PC"] = 100000

        # SC-001 : 1,000개 가운데 300개는 서버가 이미 판정한 본문
        for number in range(300):
            base.judge_on_server(body_of(number), random_source.choice("CSO"))
        base.classifier.code = "S"
        first_pc = FakePc(live, "PC-A")
        for number in range(1000):
            first_pc.put(number)
        first = first_pc.scan()
        base.work()
        middle, second = first_pc.scan(), first_pc.scan()
        result["SC-001"] = {"first": first, "after_judge": middle, "second": second,
                            "ok": first["uploaded"] == 700 and middle["uploaded"] == second["uploaded"] == second["hashed"] == second["asked"] == 0}

        # SC-005 : 실패하는 판정을 섞어도 남은 파일이 없는지
        second_pc = FakePc(live, "PC-B")
        for number in list(range(50)) + list(range(2000, 2040)):
            second_pc.put(number)
        second_pc.scan()
        judge, count = base.classifier.classify_with_rationale, [0]

        def sometimes_fail(*arguments, **options):
            count[0] += 1
            if count[0] % 3 == 0:
                raise RuntimeError("시험 오류")
            return judge(*arguments, **options)

        base.classifier.classify_with_rationale = sometimes_fail
        base.settings["ASYNC"]["MAX_ATTEMPTS"] = 1
        with contextlib.redirect_stderr(io.StringIO()):
            base.work()
        base.classifier.classify_with_rationale = judge
        second_pc.scan()
        result["SC-005"] = {"left_files": len(base.uploaded_files()), "failed": second_pc.counts["unknown"], "ok": not base.uploaded_files() and second_pc.counts["unknown"] > 0}

        # SC-006 : 리포트와 PC 화면의 건수
        report = base.client.get("/agent/report", headers=ADMIN).json()["devices"]
        report_counts = sorted(json.dumps(pc["counts"]) for pc in report)
        screens = [first_pc.counts, second_pc.counts]
        result["SC-006"] = {"screens": screens, "ok": report_counts == sorted(json.dumps(counts) for counts in screens)}

        # SC-003 : 서버로 간 것과 서버 DB 에 이름 · 경로가 있는지
        requests = len(first_pc.sent) + len(second_pc.sent)
        result["SC-003"] = {"requests": requests, "leaks": find_leaks([first_pc, second_pc], base.store.db_path)}
        result["SC-003"]["ok"] = result["SC-003"]["leaks"] == 0

        # SC-002 : 바뀐 것 없는 1만 개. 다시 스캔 3번 가운데 가장 느린 것 (올리기는 재지 않으므로 끔)
        big_pc = FakePc(live, "PC-C", max_uploads_per_run=0)
        for number in range(10000):
            big_pc.put(number + 10000)
        initial = big_pc.scan()
        again = [big_pc.scan() for _count in range(3)]
        slowest = max(scan["seconds"] for scan in again)
        result["SC-002"] = {"first_seconds": initial["seconds"], "again_seconds": [scan["seconds"] for scan in again], "hashed_again": again[-1]["hashed"],
                            "ok": slowest <= 30 and again[-1]["hashed"] == 0}
        return result
    finally:
        live.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    given = parser.parse_args()
    started = time.perf_counter()
    with contextlib.redirect_stdout(io.StringIO()):
        measured = measure()
    measured["total_seconds"] = round(time.perf_counter() - started, 1)
    text = json.dumps(measured, ensure_ascii=False, indent=2)
    if given.out:
        with open(given.out, "w", encoding="utf-8") as out_file:
            out_file.write(text + "\n")
    print(text)
    sys.exit(0 if all(value["ok"] for value in measured.values() if isinstance(value, dict)) else 1)
