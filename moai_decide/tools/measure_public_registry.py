#----------------------------------------------------------------------
# MD-034 공표 원문 측정 (SC-001 고친 문서 제안 · SC-002 민감 문단 · SC-003 무관 문서 · SC-004 끔 = 같음 · SC-005 조회 지연)
# - 설치 : 없음 (표준 라이브러리)
# - 실행 : cd moai_decide && .venv/bin/python tools/measure_public_registry.py --out 결과.json
#          옵션 --split eval|tune (default=eval), --public 1000, --queries 200, --thresholds 0.7,0.8 (default=tune 은 셋 다 · eval 은 운영값),
#          --real-docs 폴더 (참고 — 원본이 다른 실제 공개 문서끼리의 겹침)
# - 모델 서버를 부르지 않는다 : 가짜 LLM(늘 S 0.97)으로 서버의 분류 함수를 그대로 부르고, 제안이 붙는지 · 등급이 그대로인지 본다.
# - 출처 : cli_decide/specs/MD-034-public-registry/spec.md (Success Criteria)
#----------------------------------------------------------------------

import argparse
import atexit
import contextlib
import copy
import io
import json
import os
import shutil
import statistics
import sys
import tempfile
import time

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import src.server.app as app_module                                                       # noqa: E402
import src.server.result_store as store_module                                            # noqa: E402
from src.policy import fingerprint as fp                                                  # noqa: E402
from src.server.fingerprint_store import KIND_PUBLIC, STATUS_ACTIVE, STATUS_PENDING       # noqa: E402
from src.server.schemas import ClassifyRequest                                            # noqa: E402
from tests import make_public_samples as public_samples                                   # noqa: E402
from tools.measure_fingerprint import device_name, fresh_text, time_summary               # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
KEY_ENV = "MOAI_FINGERPRINT_KEY_MEASURE"
SECRET = "measure-only-secret-0123456789"
THRESHOLDS = [0.7, 0.8, 0.9]        # 견줘 볼 문턱 (Phase 0 결정 1)
QUERY_CHARS = 30000                 # SC-005 새 문서 길이 (MD-027 과 같은 조건)
PUBLIC_CHARS = 3000                 # SC-005 공표 원문 길이
KINDS = ["edited", "sensitive", "unrelated"]


#------------------------------------------------------------------
# 가짜 LLM : 무엇이든 S 0.97 (제안이 붙을 수 있는 조건 — C 일 가능성은 문턱 0.1 아래)
#------------------------------------------------------------------
class AlwaysSecureClassifier:
    model = "fake-model"

    def classify_with_rationale(self, text:str):
        probs = {"critical": 0.01, "secure": 0.97, "open": 0.02}
        rationale = {"primary_reason": "가짜 판정", "detail": "", "policy_item": "S", "keywords": []}
        return {"grade": "secure", "code": "S", "confidence": 0.97, "probs": probs, "rationale": rationale}, 0


#------------------------------------------------------------------
# 임시 폴더 · 설정으로 서버 함수를 준비하고 끝나면 되돌린다.
# -in : threshold:float = 0.8, form_phrases:list = 뺄 양식 문구 ([] 이면 운영 예시 파일 그대로)
#------------------------------------------------------------------
@contextlib.contextmanager
def server_with_public(work_dir:str, threshold:float, form_phrases:list):
    os.environ[KEY_ENV] = SECRET
    saved_loader = app_module._load_settings
    saved_store = store_module._g_result_store
    settings = copy.deepcopy(saved_loader())
    settings["SECURITY"] = {"ALLOWED_LOCAL_DIRS": [work_dir], "API_KEY": ""}
    for section in ["ITEM_ESTIMATE", "BUSINESS_GRADE", "DOC_TYPE", "ASYNC", "RETENTION"]:
        settings[section] = {"ENABLED": False}
    settings["TRIAGE"]["SAMPLE_RATE"] = 0.0
    boilerplate_path = os.path.join(ROOT_DIR, settings["FINGERPRINT"]["BOILERPLATE_FILE"])
    if form_phrases:
        boilerplate_path = os.path.join(work_dir, "own_boilerplate.yaml")
        with open(boilerplate_path, "w", encoding="utf-8") as yaml_file:
            yaml_file.write("PHRASES:\n")
            for phrase in form_phrases:
                yaml_file.write(f"  - {json.dumps(phrase, ensure_ascii=False)}\n")
    settings["FINGERPRINT"].update({"ENABLED": False, "HASH_KEY": f"env:{KEY_ENV}", "BOILERPLATE_FILE": boilerplate_path,
                                    "DB_PATH": tempfile.mktemp(suffix=".db", dir=work_dir)})
    settings["PUBLIC_REGISTRY"] = {"ENABLED": True, "MATCH_CONTAINMENT": threshold, "MODE": "suggest"}
    app_module._load_settings = lambda: settings
    app_module._g_classifier = AlwaysSecureClassifier()
    app_module._g_item_estimator = None
    app_module._g_llm_selfcheck = None
    with contextlib.redirect_stdout(io.StringIO()):
        store_module._g_result_store = store_module.ResultStore(db_path=tempfile.mktemp(suffix="_r.db", dir=work_dir))
        error = app_module._g_fingerprint.load()
    assert not error, f'fingerprint load failed: {error}'
    try:
        yield app_module._g_fingerprint, settings
    finally:
        app_module._load_settings = saved_loader
        store_module._g_result_store = saved_store
        with contextlib.redirect_stdout(io.StringIO()):
            app_module._g_fingerprint.load()


def write_text(work_dir:str, name:str, text:str) -> str:
    path = os.path.join(work_dir, name + ".txt")
    with open(path, "w", encoding="utf-8") as text_file:
        text_file.write(text)
    return path


# 묶음의 보도자료 · 공고 양식 문구 ({org} 앞뒤를 따로)
def own_form_phrases(split:str) -> list:
    phrases:list = []
    for form in public_samples.PUBLIC_FORMS[split]:
        for line in form["head"] + form["tail"]:
            for piece in line.split("{org}"):
                if piece.strip():
                    phrases.append(piece.strip())
    return phrases


#------------------------------------------------------------------
# 분류 한 번의 응답에서 요청마다 달라지는 값을 뺀 것 (SC-004 비교용)
#------------------------------------------------------------------
def comparable(response) -> dict:
    data = response.model_dump(mode="json")
    for name in ["request_id", "elapsed_ms", "timestamp"]:
        data.pop(name)
    data["result"]["processing"].pop("policy_loaded_at")
    return data


#------------------------------------------------------------------
# 1) 서버 경로로 SC-001 ~ SC-004
#------------------------------------------------------------------
def measure_accuracy(split:str, documents:list, work_dir:str, threshold:float, form_phrases:list) -> dict:
    rows:list = []
    times_ms:list = []
    text_of = {document["name"]: document["text"] for document in documents}
    excluded = fp.boilerplate_shingles(phrases=form_phrases)
    with server_with_public(work_dir=work_dir, threshold=threshold, form_phrases=form_phrases) as (service, settings):
        with contextlib.redirect_stdout(io.StringIO()):
            path_of = {document["name"]: write_text(work_dir, document["name"], document["text"]) for document in documents}

            # 끈 것 · 켰지만 0건인 것이 같은지 (고친 문서 40건 전체 응답)
            edited_names = [document["name"] for document in documents if document["kind"] == "edited"]
            empty_responses = [comparable(app_module.classify(ClassifyRequest(source_type="document", path=path_of[name]))) for name in edited_names]
            settings["PUBLIC_REGISTRY"]["ENABLED"] = False
            service.load()
            off_responses = [comparable(app_module.classify(ClassifyRequest(source_type="document", path=path_of[name]))) for name in edited_names]
            settings["PUBLIC_REGISTRY"]["ENABLED"] = True
            service.load()
            different_count = sum(1 for left, right in zip(empty_responses, off_responses) if left != right)

            # 등록 · 승인
            id_of_name:dict = {}
            for document in documents:
                if document["kind"] == "public":
                    row = service.register(path=path_of[document["name"]], request_id="", name=document["name"], grade="", reason="측정",
                                           registered_by="a", kind=KIND_PUBLIC, published_ref="측정", published_on="2026-12-01")
                    service.approve(fingerprint_id=row["id"], approver="b")
                    id_of_name[document["name"]] = row["id"]

            # 분류
            for document in documents:
                if document["kind"] == "public":
                    continue
                started = time.perf_counter()
                result = app_module.classify(ClassifyRequest(source_type="document", path=path_of[document["name"]])).result
                times_ms.append((time.perf_counter() - started) * 1000)
                match = result.public_match or {}
                row = {"name": document["name"], "kind": document["kind"], "variant": document["variant"],
                       "suggested": match.get("suggested_grade") == "O", "right_source": match.get("id") == id_of_name.get(document["source"]),
                       "containment": match.get("containment"), "rest_chars": match.get("rest_chars"),
                       "grade_unchanged": (result.code, result.final_grade, result.confidence) == ("S", "S", 0.97),
                       "reviewed": result.review_reason == "public_match"}
                if match:   # 겹치지 않은 글자 수의 정확한 값
                    ratio = fp.exact_ratios(new_text=document["text"], source_text=text_of[document["source"]] if document["source"] else "", boilerplate=excluded)[0]
                    body_count = fp.make_sketch(document["text"], fp.derive_key(SECRET), boilerplate=excluded).body_count
                    row["exact_rest_chars"] = round(body_count * (1 - ratio))
                    row["inserted_chars"] = len(fp.normalize_text(document["inserted"]))
                rows.append(row)

    summary:dict = {"threshold": threshold, "own_forms": bool(form_phrases)}
    for kind in KINDS:
        by_variant:dict = {}
        for row in rows:
            if row["kind"] == kind:
                counts = by_variant.setdefault(row["variant"], {"suggested": 0, "count": 0})
                counts["count"] += 1
                counts["suggested"] += int(row["suggested"])
        summary[kind] = {"suggested": sum(counts["suggested"] for counts in by_variant.values()),
                         "count": sum(counts["count"] for counts in by_variant.values()), "by_variant": by_variant}
    suggested_rows = [row for row in rows if row["suggested"]]
    rest_errors = [abs(row["rest_chars"] - row["exact_rest_chars"]) for row in suggested_rows]
    sensitive_rows = [row for row in suggested_rows if row["kind"] == "sensitive"]
    summary["right_source_all"] = all(row["right_source"] for row in suggested_rows)
    summary["suggested_all_reviewed"] = all(row["reviewed"] for row in suggested_rows)
    summary["grade_changed"] = sum(1 for row in rows if not row["grade_unchanged"])
    summary["off_vs_empty_different"] = different_count
    summary["rest_chars_error"] = {"median": statistics.median(rest_errors), "max": max(rest_errors)} if rest_errors else {}
    summary["sensitive_shown_rest"] = [{"inserted": row["inserted_chars"], "rest": row["rest_chars"]} for row in sensitive_rows]
    summary["classify_time"] = time_summary(times_ms)
    summary["rows"] = rows
    return summary


#------------------------------------------------------------------
# 2) 지연 : 공표 원문 1,000개일 때 조회 한 번 · 승인 한 번
#------------------------------------------------------------------
def measure_latency(split:str, documents:list, work_dir:str, threshold:float, public_count:int, query_count:int) -> dict:
    publics = [document["text"] for document in documents if document["kind"] == "public"]
    with server_with_public(work_dir=work_dir, threshold=threshold, form_phrases=[]) as (service, settings):
        section = settings["FINGERPRINT"]
        for number in range(public_count):
            text = publics[number] if number < len(publics) else fresh_text(split, seed=f"public:{number}", length=PUBLIC_CHARS)
            sketch = service._sketch(text=text, state=service.state, settings=service.settings())
            is_last = number == public_count - 1   # 마지막 하나는 승인 시간을 재려고 대기로 둠
            service.store.insert({
                "id": f"pub_{number:05d}", "kind": KIND_PUBLIC, "published_ref": "측정", "published_on": "2026-12-01",
                "name": f"공표 {number}", "grade": "O", "reason": "측정", "status": STATUS_PENDING if is_last else STATUS_ACTIVE,
                "sketch": fp.hashes_to_blob(sketch.hashes), "shingle_count": sketch.shingle_count, "char_count": sketch.char_count,
                "shingle_chars": section["SHINGLE_CHARS"], "sample_modulus": section["SAMPLE_MODULUS"],
                "normalize_version": fp.NORMALIZE_VERSION, "source_kind": "text", "registered_by": "측정"})
        with contextlib.redirect_stdout(io.StringIO()):
            service.load()
            started = time.perf_counter()
            service.approve(fingerprint_id=f"pub_{public_count - 1:05d}", approver="b")
            approve_seconds = time.perf_counter() - started

        times_ms:list = []
        for number in range(query_count):
            text = fresh_text(split, seed=f"public-query:{number}", length=QUERY_CHARS)
            if number % 5 == 0:   # 다섯 중 하나는 공표 원문을 품음
                text = publics[number % len(publics)] + text
            text = text[:QUERY_CHARS]
            started = time.perf_counter()
            service.match_all(request_id=f"q{number}", full_text=text)
            times_ms.append((time.perf_counter() - started) * 1000)
        return {"public": len(service.state.public_index), "query_chars": QUERY_CHARS, "lookup": time_summary(times_ms),
                "approve_one_s": round(approve_seconds, 3), "db_mb": round(os.path.getsize(service.store.db_path) / 1e6, 1)}


#------------------------------------------------------------------
# 3) 참고 : 실제 공개 문서에서 '원본이 다른' 문서끼리 문턱을 넘는지 (문서 이름 · 글은 결과에 넣지 않음)
#   => 한 원본에서 자른 글끼리는 당연히 겹치므로 원본마다 가장 긴 글 하나만 쓴다
# -in : folder:str = manifest.jsonl({id, file, source, chars}) 과 txt 가 있는 폴더
# -out: groups:dict = {'seoul': {documents, pairs, median, p99, max, over: {'0.8': {pairs, documents}}}, …} (id 의 가운데 마디로 묶음)
#------------------------------------------------------------------
def measure_real_background(folder:str) -> dict:
    # 1) 원본마다 가장 긴 글 하나
    longest:dict = {}
    with open(os.path.join(folder, "manifest.jsonl"), encoding="utf-8") as manifest_file:
        for line in manifest_file:
            item = json.loads(line)
            saved = longest.get(item["source"])
            if saved is None or item["chars"] > saved["chars"]:
                longest[item["source"]] = item

    # 2) 지문 (운영처럼 300자 미만은 뺌)
    key = fp.derive_key(SECRET)
    hashes_by_group:dict = {}
    for item in longest.values():
        with open(os.path.join(folder, item["file"]), encoding="utf-8") as text_file:
            sketch = fp.make_sketch(text_file.read(), key)
        if sketch.body_count >= 300:
            hashes_by_group.setdefault(item["id"].split("_")[1], []).append(set(sketch.hashes))

    # 3) 모든 짝의 겹침 (새 문서 기준)
    groups:dict = {}
    for group, hash_sets in hashes_by_group.items():
        values:list = []   # (겹침, 새 문서 번호)
        for new_number, new_hashes in enumerate(hash_sets):
            for source_number, source_hashes in enumerate(hash_sets):
                if new_number != source_number and new_hashes:
                    values.append((len(new_hashes & source_hashes) / len(new_hashes), new_number))
        if not values:
            continue
        values.sort()
        ratios = [value[0] for value in values]
        over:dict = {}
        for threshold in THRESHOLDS:
            over_numbers = [number for ratio, number in values if ratio >= threshold]
            over[str(threshold)] = {"pairs": len(over_numbers), "documents": len(set(over_numbers))}
        groups[group] = {"documents": len(hash_sets), "pairs": len(values), "median": round(statistics.median(ratios), 3),
                         "p99": round(ratios[int(len(ratios) * 0.99)], 3), "max": round(ratios[-1], 3), "over": over}
    return groups


def main():
    parser = argparse.ArgumentParser(description="MD-034 공표 원문 측정")
    parser.add_argument("--split", default="eval", choices=["eval", "tune"])
    parser.add_argument("--public", type=int, default=1000)
    parser.add_argument("--queries", type=int, default=200)
    parser.add_argument("--thresholds", default="", help="쉼표로 여러 문턱 (비면 tune=0.7,0.8,0.9 · eval=운영값)")
    parser.add_argument("--real-docs", default="", help="참고용 실제 공개 문서 폴더 (manifest.jsonl 있는 곳)")
    parser.add_argument("--out", default="", help="결과 JSON 경로")
    args = parser.parse_args()

    started = time.perf_counter()
    work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md034_measure_"))
    atexit.register(shutil.rmtree, work_dir, ignore_errors=True)
    documents = public_samples.build_public_split(args.split)
    operating_threshold = float(app_module._load_settings()["PUBLIC_REGISTRY"]["MATCH_CONTAINMENT"])

    report:dict = {"split": args.split, "device": device_name(), "operating_threshold": operating_threshold}
    thresholds = THRESHOLDS if args.split == "tune" else [operating_threshold]   # 문턱을 고르는 일은 tune 에서만
    if args.thresholds:
        thresholds = [float(value) for value in args.thresholds.split(",")]
    report["accuracy"] = []
    for threshold in thresholds:
        for phrases in [[], own_form_phrases(args.split)]:
            report["accuracy"].append(measure_accuracy(split=args.split, documents=documents, work_dir=work_dir, threshold=threshold, form_phrases=phrases))
    if args.public > 0:
        report["latency"] = measure_latency(split=args.split, documents=documents, work_dir=work_dir, threshold=operating_threshold,
                                            public_count=args.public, query_count=args.queries)
    if args.real_docs:
        report["real_background"] = measure_real_background(folder=args.real_docs)
    report["total_s"] = round(time.perf_counter() - started, 1)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as json_file:
            json.dump(report, json_file, ensure_ascii=False, indent=1)
    shown = copy.deepcopy(report)
    for accuracy in shown["accuracy"]:
        accuracy.pop("rows")
    print(json.dumps(shown, ensure_ascii=False))


if __name__ == "__main__":
    main()
