#----------------------------------------------------------------------
# MD-047 기준 관리 화면 측정 — 켜져 있는 시험 서버에 실제 공개 문서를 넣어 성공 기준을 잰다
# - 실행 : .venv/bin/python tools/measure_criteria_admin.py --url http://127.0.0.1:9145 --keys keys.json --docs <세부기준 폴더> --others <조문형 규정 폴더>
# - 준비 : 시험 서버는 CRITERIA_ADMIN 을 켜고 관리자 2명 이상, CRITERIA_DRAFT.ASSIGN_MODE 는 rule_only (명령줄과 같은 조건으로 견주려고).
#          시험 서버와 이 도구에 같은 MOAI_DECIDE_SETTINGS 를 준다. 빈 CRITERIA_ADMIN.DIR 에서 시작할 것
# - keys.json : {"관리자 이름": "키", …} (저장소에 넣지 않음)
# - 운영 서버에 돌리지 말 것 (기준을 실제로 바꾸고, 끝에 '설정 파일에 적힌 대로' 로 돌려놓음)
#----------------------------------------------------------------------

import argparse
import csv
import glob
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import yaml

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.policy import policy_diff                                          # noqa: E402
from src.extractor.doc_parser import parse_document                         # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
KIND_DOCS:list = [   # (폴더, 파일, 맞는 답. '' = 고르게 해야 함, '!' = 세부기준 · 기준표로 단정하면 안 됨)
    ("docs", "서울시_비공개세부기준_20260625.pdf", "agency"), ("docs", "인천시_비공개세부기준_202603.hwpx", "agency"),
    ("docs", "보령시_비공개세부기준.pdf", "agency"), ("docs", "TBS_비공개세부기준_202212.pdf", "agency"),
    ("docs", "강동구_비공개세부기준_202404.txt", "agency"), ("docs", "서울시설공단_행정정보공개업무편람_2019.pdf", "agency"),
    ("docs", "기상청_기록관리기준표_2020.xlsx", "retention"), ("docs", "기상청_기록관리기준표_2022.xlsx", "retention"),
    ("docs", "기상청_기록관리기준표_2025.xlsx", "retention"), ("docs", "정보공개법_20231117.txt", "guideline"),
    ("docs", "정보공개법_20231117.pdf", "guideline"), ("docs", "정보공개법_20231117.hwpx", "guideline"),
    ("docs", "N2SF_보안가이드라인_1.0/본문_국가망보안체계_보안가이드라인_1.0.pdf", "guideline"),
    ("others", "한국교육개발원_정보공개_규정.pdf", ""), ("others", "한국철도공사_정보공개_규정_240614.pdf", ""),
    ("others", "우송대학교_학칙.pdf", "!"), ("others", "서울시설공단_gujung_34.pdf", "!")]
MIN_TEXT_CHARS:int = 30          # 파일 판정은 20자가 안 되면 거부함
STEPS:tuple = ("kinds", "same", "grades", "retention")
PROTECTED:tuple = ("config/cso_policy.yaml", "config/settings.yaml", "config/retention_rules.yaml")


class Client:
    def __init__(self, url:str, keys:dict):
        self.url = url.rstrip("/")
        self.names, self.keys = list(keys), keys

    #------------------------------------------------------------------
    # 화면이 부르는 것과 같은 요청
    # -out: 응답 (JSON 이면 dict, 아니면 bytes). 실패하면 까닭을 담은 RuntimeError
    #------------------------------------------------------------------
    def call(self, method:str, path:str, body=None, who:int=0, file_name:str=""):
        headers = {"X-Moai-Ui": "1", "X-Moai-Manager-Key": self.keys[self.names[who]], "Content-Type": "application/json"}
        if file_name:
            headers.update({"X-File-Name": urllib.parse.quote(file_name), "Content-Type": "application/octet-stream"})
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                raw = response.read()
                return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path} => {e.code} {e.read().decode('utf-8', 'replace')[:300]}")

    def criteria(self, method:str, path:str, body=None, **options):
        return self.call(method, "/ui/criteria" + path, body, **options)

    def receive(self, path:str) -> dict:
        with open(path, "rb") as source_file:
            return self.criteria("POST", "/files", source_file.read(), file_name=os.path.basename(path))

    def make(self, path:str, kind:str, name:str, edition:str) -> str:
        draft_id = self.receive(path)["id"]
        self.criteria("POST", f"/drafts/{draft_id}/build", {"kind": kind, "name": name, "edition": edition})
        while True:
            draft = self.criteria("GET", f"/drafts/{draft_id}")
            if draft["state"] == "editing":
                return draft_id
            if draft["state"] not in ("queued", "building"):
                raise RuntimeError(f"초안 실패: {draft['state']} {draft['message']}")
            time.sleep(0.2)

    def all_rows(self, draft_id:str, filter_name:str="all") -> list:
        rows:list = []
        while True:
            page = self.criteria("GET", f"/drafts/{draft_id}/rows?filter={filter_name}&offset={len(rows)}")
            rows += page["rows"]
            if len(rows) >= page["total"] or not page["rows"]:
                return rows

    def apply(self, draft_id:str) -> dict:
        for start in range(100):                                    # 한 쪽씩 확인
            rows = self.criteria("GET", f"/drafts/{draft_id}/rows?filter=todo")["rows"]
            if not rows:
                break
            self.criteria("POST", f"/drafts/{draft_id}/confirm", {"rows": [[row["no"], row["revision"]] for row in rows]})
        counts = self.criteria("GET", f"/drafts/{draft_id}")["counts"]
        self.criteria("POST", f"/drafts/{draft_id}/submit", {"accept_skipped": counts.get("no_key", 0)})
        diff = self.criteria("GET", f"/drafts/{draft_id}/diff", who=1)
        return self.criteria("POST", f"/drafts/{draft_id}/approve", {"content_sha256": diff["content_sha256"], "active_token": diff["active_token"]}, who=1)

    def classify(self, name:str, text:str) -> dict:
        job = self.call("POST", "/ui/classify", text.encode("utf-8"), file_name=name)
        while job["state"] in ("waiting", "working"):
            time.sleep(0.1)
            job = self.call("GET", "/ui/classify/" + job["id"])
        if job["state"] != "done":
            raise RuntimeError(f"판정 실패: {job.get('message')}")
        return job["row"]


def file_sha256(path:str) -> str:
    with open(path, "rb") as target_file:
        return hashlib.sha256(target_file.read()).hexdigest()


def config_fingerprints() -> dict:
    paths = [os.path.join(PROJECT_ROOT, path) for path in PROTECTED] + glob.glob(os.path.join(PROJECT_ROOT, "config", "agency_criteria", "*.yaml"))
    return {path: file_sha256(path) for path in paths if os.path.exists(path)}


# SC-001 -----------------------------------------------------------------
def measure_kinds(client:Client, folders:dict):
    wrong, right, slowest = [], 0, 0.0
    for folder, name, expected in KIND_DOCS:
        start = time.time()
        draft = client.receive(os.path.join(folders[folder], name))
        slowest = max(slowest, time.time() - start)
        guess = draft["info"]["guess"]
        client.criteria("POST", f"/drafts/{draft['id']}/cancel")
        is_right = guess not in ("agency", "retention") if expected == "!" else guess == expected
        right += is_right
        if not is_right:
            wrong.append(f"{name}: {guess or '고르게 함'}")
    print(f"SC-001 종류 추정 {right}/{len(KIND_DOCS)} · 틀림 {wrong or '없음'} · 가장 오래 걸린 읽기 {slowest:.1f}초")


#------------------------------------------------------------------
# SC-002 : 명령줄로 만든 검토표 · 비교 줄과 화면이 만든 것이 같은지
#------------------------------------------------------------------
def table_of(data:bytes) -> list:
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))
    return [{key: value for key, value in row.items() if key != "draft_sha12"} for row in rows]     # 초안 머리말(기관 키 · 때)이 달라 지문만 다름


def command_line_review(tool:str, source:str) -> list:
    with tempfile.TemporaryDirectory() as folder:
        with open(os.environ.get("MOAI_DECIDE_SETTINGS") or os.path.join(PROJECT_ROOT, "config", "settings.yaml"), encoding="utf-8") as settings_file:
            settings = yaml.safe_load(settings_file)
        settings["SECURITY"]["ALLOWED_LOCAL_DIRS"] = []
        for section in ("CRITERIA_DRAFT", "RETENTION_DRAFT"):
            settings[section].update(OUT_DIR=os.path.join(folder, section), WORK_DIR=os.path.join(folder, "work"))
        settings_path = os.path.join(folder, "settings.yaml")
        with open(settings_path, "w", encoding="utf-8") as settings_file:
            yaml.safe_dump(settings, settings_file, allow_unicode=True)
        done = subprocess.run([sys.executable, os.path.join("tools", tool), "--agency", "measure", "--name", "측정", "--source", source], cwd=PROJECT_ROOT,
                              env={**os.environ, "MOAI_DECIDE_SETTINGS": settings_path}, capture_output=True, text=True)
        reviews = glob.glob(os.path.join(folder, "work", "*review.csv"))
        if not reviews:
            raise RuntimeError(f"명령줄 실패: {done.stdout[-500:]} {done.stderr[-500:]}")
        with open(reviews[0], "rb") as review_file:
            return table_of(review_file.read())


def measure_same(client:Client, docs:str):
    cases = [("agency", "criteria_draft.py", "보령시_비공개세부기준.pdf"), ("agency", "criteria_draft.py", "인천시_비공개세부기준_202603.hwpx"),
             ("retention", "retention_draft.py", "기상청_기록관리기준표_2022.xlsx")]
    results:list = []
    for kind, tool, name in cases:
        draft_id = client.make(os.path.join(docs, name), kind, "측정", "1판")
        screen = table_of(client.criteria("GET", f"/drafts/{draft_id}/review.csv"))
        results.append(screen == command_line_review(tool, os.path.join(docs, name)))
        print(f"       {name}: {len(screen)}줄 {'같음' if results[-1] else '다름'}")
        client.criteria("POST", f"/drafts/{draft_id}/cancel")

    # 법 : 화면이 저장한 비교 줄 ↔ 같은 문서를 바로 비교한 줄 (순서는 화면이 다시 정렬하므로 모아서 견줌)
    law = os.path.join(docs, "정보공개법_20231117.pdf")
    draft_id = client.make(law, "guideline", "정보공개법", "2023")
    with open(os.path.join(PROJECT_ROOT, "config", "settings.yaml"), encoding="utf-8") as settings_file:
        lib_dir = yaml.safe_load(settings_file)["DOCPARSER"]["LIB_DIR"]
    doc, _ = parse_document(law, lib_dir)
    units, stats = policy_diff.units_of(doc=doc)
    with open(os.path.join(PROJECT_ROOT, "config", "cso_policy.yaml"), encoding="utf-8") as policy_file:
        policy_text = policy_file.read()
    direct, _, _ = policy_diff.run_compare(units=units, stats=stats, policy=yaml.safe_load(policy_text), policy_text=policy_text, model=None)
    columns = ("number", "kind", "guideline_label", "guideline_text", "policy_text", "flags")
    screen_rows = sorted(json.dumps([row["values"][column] for column in columns], ensure_ascii=False) for row in client.all_rows(draft_id))
    direct_rows = sorted(json.dumps([getattr(row, column) for column in columns], ensure_ascii=False) for row in direct["rows"])
    results.append(screen_rows == direct_rows)
    print(f"       정보공개법: {len(screen_rows)}줄 {'같음' if results[-1] else '다름'}")
    client.criteria("POST", f"/drafts/{draft_id}/cancel")
    print(f"SC-002 명령줄과 같음 {sum(results)}/4")


# SC-003 · SC-006 ---------------------------------------------------------
def measure_grades(client:Client, docs:str):
    with open(os.path.join(PROJECT_ROOT, "tests", "samples", "short_text_eval.jsonl"), encoding="utf-8") as sample_file:
        samples = [json.loads(line)["text"] for line in sample_file if line.strip()]
    samples = [text for text in samples if len(text) >= MIN_TEXT_CHARS]
    texts = samples[::max(1, len(samples) // 20)][:20]              # 세 등급이 고루 들어가게 띄엄띄엄
    draft_id = client.make(os.path.join(docs, "보령시_비공개세부기준.pdf"), "agency", "측정", "1판")

    def judge() -> list:
        return [client.classify(f"measure_{index:02d}.txt", text) for index, text in enumerate(texts)]

    before = judge()
    start = time.time()
    answer = client.apply(draft_id)
    apply_seconds = time.time() - start
    after = judge()
    same = sum(old["code"] == new["code"] for old, new in zip(before, after))
    largest = max(abs(old["probs"][key] - new["probs"][key]) for old, new in zip(before, after) for key in old["probs"])
    matched = sum(1 for row in after if (row.get("rationale") or {}).get("criteria_status") == "matched")
    print(f"SC-003 등급 같음 {same}/{len(texts)} · 확률 최대 차이 {largest} · 적용 뒤 세부항목이 붙은 결과 {matched}건 · 확인~적용 {apply_seconds:.1f}초")

    policy = client.call("GET", "/policy/version")["policy_version"]
    key, version = answer["active"]["key"], answer["active"]["version"]
    client.apply(client.make(os.path.join(docs, "TBS_비공개세부기준_202212.pdf"), "agency", "측정", "2판"))
    start = time.time()
    client.criteria("POST", "/active", {"kind": "agency", "mode": "version", "key": key, "version": version, "reason": "측정"})
    seconds = time.time() - start
    print(f"SC-006 되돌린 뒤 정책 지문 {'같음' if client.call('GET', '/policy/version')['policy_version'] == policy else '다름'} · {seconds:.2f}초")
    client.criteria("POST", "/active", {"kind": "agency", "mode": "settings", "reason": "측정 끝"})


#------------------------------------------------------------------
# SC-007 · SC-008 : 기준표 (첫 판의 업무 코드는 문서에 없으므로 시험용 번호를 넣음)
#------------------------------------------------------------------
def measure_retention(client:Client, docs:str):
    start = time.time()
    largest = client.make(os.path.join(docs, "기상청_기록관리기준표_2025.xlsx"), "retention", "기상청", "2025")
    page = client.criteria("GET", f"/drafts/{largest}/rows?filter=all")
    ready = time.time() - start
    row = page["rows"][0]
    start = time.time()
    client.criteria("PATCH", f"/drafts/{largest}/rows/{row['no']}", {"revision": row["revision"], "values": {"disposition": "폐기"}})
    client.criteria("GET", f"/drafts/{largest}/rows?filter=todo")
    saved = time.time() - start
    print(f"SC-007 {page['draft']['counts']['total']}줄 확인 화면까지 {ready:.1f}초 · 줄 하나 저장하고 다시 그리기 {saved:.2f}초")
    client.criteria("POST", f"/drafts/{largest}/cancel")

    first = client.make(os.path.join(docs, "기상청_기록관리기준표_2022.xlsx"), "retention", "기상청", "2022")
    client.criteria("POST", f"/drafts/{first}/fill", {"method": "rule"})
    lines = list(csv.DictReader(io.StringIO(client.criteria("GET", f"/drafts/{first}/review.csv").decode("utf-8-sig"), newline="")))
    for index, line in enumerate(lines):
        line["business_code"] = f"M{index:05d}"
    text = io.StringIO(newline="")
    sheet = csv.DictWriter(text, fieldnames=list(lines[0]))
    sheet.writeheader()
    sheet.writerows(lines)
    client.criteria("POST", f"/drafts/{first}/review.csv", text.getvalue().encode("utf-8-sig"), file_name="review.csv")
    for row in client.all_rows(first, "todo"):                       # 보존기간을 못 읽은 줄은 뺌
        if row["blocking"] and "bad_period" in row["flags"]:
            client.criteria("PATCH", f"/drafts/{first}/rows/{row['no']}", {"revision": row["revision"], "values": {"action": "drop"}})
    old_rows = {row["values"]["business_code"]: row["values"] for row in client.all_rows(first)}
    client.apply(first)
    second = client.make(os.path.join(docs, "기상청_기록관리기준표_2025.xlsx"), "retention", "기상청", "2025")
    carried, wrong = 0, 0
    new_rows = client.all_rows(second)
    for row in new_rows:
        if row["origins"].get("business_code") == "carried":
            carried += 1
            old = old_rows[row["values"]["business_code"]]
            is_same = "".join(old["name"].split()) == "".join(row["values"]["name"].split()) and old["period"] == row["values"]["period"]
            wrong += not is_same or old["disposition"] != row["values"]["disposition"]
    info = client.criteria("GET", f"/drafts/{second}")["info"]
    print(f"SC-008 2022 → 2025: {len(new_rows)}줄 중 이어받음 {carried} · 잘못 이어받음 {wrong} · 겹쳐서 비워 둠 {info['carried']['ambiguous']} · 없어진 업무 {len(info['removed'])}")
    client.criteria("POST", f"/drafts/{second}/cancel")
    client.criteria("POST", "/active", {"kind": "retention", "mode": "settings", "reason": "측정 끝"})


def main() -> int:
    parser = argparse.ArgumentParser(description="MD-047 기준 관리 화면 측정")
    parser.add_argument("--url", required=True)
    parser.add_argument("--keys", required=True, help="{이름: 키} JSON (2명 이상)")
    parser.add_argument("--docs", required=True, help="공개 세부기준 · 기준표 · 법 문서 폴더")
    parser.add_argument("--others", required=True, help="조문형 규정 폴더")
    parser.add_argument("--steps", nargs="+", choices=STEPS, default=list(STEPS), help="잴 것 (기본: 모두)")
    arguments = parser.parse_args()
    with open(arguments.keys, encoding="utf-8") as key_file:
        client = Client(arguments.url, json.load(key_file))
    start, before = time.time(), config_fingerprints()
    works = {"kinds": lambda: measure_kinds(client, {"docs": arguments.docs, "others": arguments.others}), "same": lambda: measure_same(client, arguments.docs),
             "grades": lambda: measure_grades(client, arguments.docs), "retention": lambda: measure_retention(client, arguments.docs)}
    for step in arguments.steps:
        works[step]()
    print(f"SC-009 설정 · 정책 · 원래 기준 파일 {len(before)}개 지문 {'그대로' if before == config_fingerprints() else '바뀜'}")
    print(f"*걸린 시간 {time.time() - start:.0f}초")
    return 0


if __name__ == "__main__":
    sys.exit(main())
