#----------------------------------------------------------------------
# MD-027 원본 지문 측정 (SC-001 파생본 상속 · SC-002 무관 문서 오탐 · SC-003 조회 지연)
# - 설치 : 없음 (표준 라이브러리)
# - 실행 : cd moai_decide && .venv/bin/python tools/measure_fingerprint.py --out 결과.json
#          옵션 --split eval|tune (default=eval), --fingerprints 1000, --queries 200, --real-docs ../doc ../specs
# - 모델 서버를 부르지 않는다 : 가짜 LLM(늘 O 0.97)으로 서버의 분류 함수를 그대로 부르고, 지문이 최종 등급을 올렸는지만 본다.
# - 출처 : cli_decide/specs/MD-027-source-fingerprint/spec.md (Success Criteria)
#----------------------------------------------------------------------
# 재는 것 :
#   1) 서버 경로 : 원본 10 등록 · 승인 → 파생 40 · 무관 100 분류 (공통 문구 = 운영 예시 파일 / 우리 양식 등록 두 조건)
#   2) 추정 오차 : 표본 스케치 · MinHash(128)+LSH(32×4) 를 정확 계산과 비교 (왜 MinHash 를 안 썼는지의 근거)
#   3) 지연 : 지문 1,000개일 때 match_document 한 번 (3만 자 문서), 색인 만들기 · DB 크기
#   4) 참고 : 낱말을 바꿔 쓴 비율별 탐지, 원본을 긴 새 문서에 끼운 경우, 지문 1,000개일 때 오탐, 실제 한국어 문서끼리의 겹침
#----------------------------------------------------------------------

import argparse
import atexit
import contextlib
import copy
import glob
import hashlib
import io
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import src.server.app as app_module                                                       # noqa: E402
import src.server.result_store as store_module                                            # noqa: E402
from src.policy import fingerprint as fp                                                  # noqa: E402
from src.server.fingerprint_store import STATUS_ACTIVE                                    # noqa: E402
from src.server.schemas import ClassifyRequest                                            # noqa: E402
from tests import make_fingerprint_samples as samples                                     # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
KEY_ENV = "MOAI_FINGERPRINT_KEY_MEASURE"
SECRET = "measure-only-secret-0123456789"
QUERY_CHARS = 30000                 # SC-003 새 문서 길이
SOURCE_CHARS = 12000                # SC-003 지문 원본 길이 (spec 예시 12,000자)
MINHASH_PERMS = 128                 # 비교용 MinHash 서명 길이 (plan 처음 안)
LSH_BANDS = 32                      # 비교용 LSH 밴드 수 (밴드마다 4칸)
REWORD_RATES = [0.1, 0.2, 0.3, 0.4, 0.5, 0.7]   # 낱말을 바꿔 쓴 비율
EMBED_TIMES = [0.5, 1, 2, 3, 5]     # 원본 길이의 몇 배인 새 글에 원본을 통째로 끼우는지


#------------------------------------------------------------------
# 가짜 LLM : 무엇이든 O 0.97 (지문이 없으면 모두 O 로 남는 조건)
#------------------------------------------------------------------
class AlwaysOpenClassifier:
    model = "fake-model"

    def classify_with_rationale(self, text:str):
        probs = {"critical": 0.01, "secure": 0.02, "open": 0.97}
        rationale = {"primary_reason": "가짜 판정", "detail": "", "policy_item": "O", "keywords": []}
        return {"grade": "open", "code": "O", "confidence": 0.97, "probs": probs, "rationale": rationale}, 0


#------------------------------------------------------------------
# 임시 폴더 · 설정으로 서버 함수를 준비하고 끝나면 되돌린다.
# -in : boilerplate_file:str = 공통 문구 파일
#------------------------------------------------------------------
@contextlib.contextmanager
def server_with_fingerprint(work_dir:str, boilerplate_file:str):
    os.environ[KEY_ENV] = SECRET
    saved_loader = app_module._load_settings
    saved_store = store_module._g_result_store
    settings = copy.deepcopy(saved_loader())
    settings["SECURITY"] = {"ALLOWED_LOCAL_DIRS": [work_dir], "API_KEY": ""}
    for section in ["ITEM_ESTIMATE", "BUSINESS_GRADE", "DOC_TYPE", "ASYNC", "RETENTION"]:
        settings[section] = {"ENABLED": False}
    settings["FINGERPRINT"].update({"ENABLED": True, "HASH_KEY": f"env:{KEY_ENV}", "BOILERPLATE_FILE": boilerplate_file,
                                    "DB_PATH": tempfile.mktemp(suffix=".db", dir=work_dir)})
    app_module._load_settings = lambda: settings
    app_module._g_classifier = AlwaysOpenClassifier()
    app_module._g_item_estimator = None
    app_module._g_llm_selfcheck = None
    with contextlib.redirect_stdout(io.StringIO()):
        store_module._g_result_store = store_module.ResultStore(db_path=tempfile.mktemp(suffix="_r.db", dir=work_dir))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            error = app_module._g_fingerprint.load()
        assert not error, f'fingerprint load failed: {error}'
        yield app_module._g_fingerprint, settings
    finally:
        app_module._load_settings = saved_loader
        store_module._g_result_store = saved_store
        with contextlib.redirect_stdout(io.StringIO()):
            app_module._g_fingerprint.load()


#------------------------------------------------------------------
# 시간 목록(ms) → 중앙 · p90 · p95 · 최대 · 합계
#------------------------------------------------------------------
def time_summary(times_ms:list) -> dict:
    ordered = sorted(times_ms)

    def percentile(rate:float) -> float:
        return ordered[min(len(ordered) - 1, int(len(ordered) * rate))]

    return {"count": len(ordered), "median_ms": round(statistics.median(ordered), 2), "p90_ms": round(percentile(0.9), 2),
            "p95_ms": round(percentile(0.95), 2), "max_ms": round(ordered[-1], 2), "total_s": round(sum(ordered) / 1000, 2)}


#------------------------------------------------------------------
# 1) 서버 경로로 SC-001 · SC-002
# -out: report:dict = {inherited_by_variant, inherited_total, false_total, …, rows}
#------------------------------------------------------------------
def measure_accuracy(split:str, documents:list, split_dir:str, boilerplate_file:str) -> dict:
    folder_of_kind = {"original": "originals", "derived": "derived", "unrelated": "unrelated"}
    rows:list = []
    times_ms:list = []
    with server_with_fingerprint(work_dir=split_dir, boilerplate_file=boilerplate_file) as (service, settings):
        id_of_name:dict = {}
        with contextlib.redirect_stdout(io.StringIO()):
            for document in documents:
                if document["kind"] != "original":
                    continue
                path = os.path.join(split_dir, "originals", document["name"] + ".txt")
                row = service.register(path=path, request_id="", name=document["name"], grade="C", reason="측정", registered_by="a")
                service.approve(fingerprint_id=row["id"], approver="b")
                id_of_name[document["name"]] = row["id"]
            for document in documents:
                if document["kind"] == "original":
                    continue
                path = os.path.join(split_dir, folder_of_kind[document["kind"]], document["name"] + ".txt")
                started = time.perf_counter()
                response = app_module.classify(ClassifyRequest(source_type="document", path=path))
                times_ms.append((time.perf_counter() - started) * 1000)
                result = response.result
                match = result.fingerprint or {}
                raised = result.final_grade == "C" and result.grade_source == "fingerprint"
                rows.append({"name": document["name"], "kind": document["kind"], "variant": document["variant"], "raised": raised,
                             "right_source": match.get("id") == id_of_name.get(document["source"]),
                             "containment": match.get("containment"), "jaccard": match.get("jaccard"),
                             "content_unchanged": result.code == "O" and result.confidence == 0.97,
                             "reviewed": result.review_reason == "fingerprint_raise"})

    derived = [row for row in rows if row["kind"] == "derived"]
    unrelated = [row for row in rows if row["kind"] == "unrelated"]
    by_variant:dict = {}
    for variant in samples.VARIANTS:
        by_variant[variant] = sum(1 for row in derived if row["variant"] == variant and row["raised"] and row["right_source"])
    return {"boilerplate": os.path.basename(os.path.dirname(boilerplate_file)) + "/" + os.path.basename(boilerplate_file),
            "threshold": settings["FINGERPRINT"]["MATCH_CONTAINMENT"],
            "inherited_total": sum(by_variant.values()), "derived_count": len(derived), "inherited_by_variant": by_variant,
            "false_total": sum(1 for row in unrelated if row["raised"]), "unrelated_count": len(unrelated),
            "false_shared_form": sum(1 for row in unrelated if row["raised"] and row["variant"] == "양식공유"),
            "content_unchanged_all": all(row["content_unchanged"] for row in rows),
            "raised_all_reviewed": all(row["reviewed"] for row in rows if row["raised"]),
            "classify_time": time_summary(times_ms), "rows": rows}


#------------------------------------------------------------------
# 비교용 MinHash(128) 서명 : 조각마다 32비트 값 하나를 만들고 (a·x+b) mod p 의 최솟값 128개
#------------------------------------------------------------------
class MinHasher:

    def __init__(self):
        rng = random.Random(27)
        self.prime = (1 << 61) - 1
        self.params = [(rng.randrange(1, self.prime), rng.randrange(self.prime)) for _ in range(MINHASH_PERMS)]

    def signature(self, pieces:set) -> list:
        values = [int.from_bytes(hashlib.blake2b(piece, digest_size=4).digest(), "little") for piece in pieces]
        return [min((a * value + b) % self.prime for value in values) for a, b in self.params]


#------------------------------------------------------------------
# 2) 추정 오차 : 스케치 · MinHash 를 정확 계산과 (파생 40쌍), LSH 후보에 들어가는지
#------------------------------------------------------------------
def measure_estimates(documents:list, shingle_chars:int, modulus:int, threshold:float) -> dict:
    text_of = {document["name"]: document["text"] for document in documents}
    key = fp.derive_key(SECRET)
    hasher = MinHasher()
    originals = [document["name"] for document in documents if document["kind"] == "original"]
    pieces_of = {name: set(fp.shingle_list(fp.normalize_text(text_of[name]), shingle_chars)) for name in originals}
    signature_of = {name: hasher.signature(pieces_of[name]) for name in originals}
    sketch_of = {name: fp.make_sketch(text_of[name], key, shingle_chars=shingle_chars, sample_modulus=modulus) for name in originals}
    rows_per_band = MINHASH_PERMS // LSH_BANDS

    sketch_errors:list = []
    minhash_errors:list = []
    by_variant:dict = {variant: {"exact_containment": [], "exact_jaccard": [], "lsh_candidate": 0, "minhash_detected": 0} for variant in samples.VARIANTS}
    for document in documents:
        if document["kind"] != "derived":
            continue
        source = document["source"]
        exact_c, exact_j = fp.exact_ratios(document["text"], text_of[source], shingle_chars=shingle_chars)
        sketch_c, _ = fp.compare_sketches(fp.make_sketch(document["text"], key, shingle_chars=shingle_chars, sample_modulus=modulus),
                                          sketch_of[source].hashes)
        pieces = set(fp.shingle_list(fp.normalize_text(document["text"]), shingle_chars))
        signature = hasher.signature(pieces)
        same_slots = sum(1 for left, right in zip(signature, signature_of[source]) if left == right)
        jaccard = same_slots / MINHASH_PERMS
        minhash_c = jaccard * (len(pieces) + len(pieces_of[source])) / ((1 + jaccard) * len(pieces))   # plan 의 환산식
        is_candidate = False
        for band in range(LSH_BANDS):
            start = band * rows_per_band
            if signature[start:start + rows_per_band] == signature_of[source][start:start + rows_per_band]:
                is_candidate = True
                break
        sketch_errors.append(abs(sketch_c - exact_c))
        minhash_errors.append(abs(minhash_c - exact_c))
        stats = by_variant[document["variant"]]
        stats["exact_containment"].append(exact_c)
        stats["exact_jaccard"].append(exact_j)
        stats["lsh_candidate"] += int(is_candidate)
        stats["minhash_detected"] += int(is_candidate and minhash_c >= threshold)

    for stats in by_variant.values():
        for name in ["exact_containment", "exact_jaccard"]:
            values = stats.pop(name)
            stats[name] = {"min": round(min(values), 3), "median": round(statistics.median(values), 3), "max": round(max(values), 3)}
    return {"sketch_error": {"mean": round(statistics.mean(sketch_errors), 4), "max": round(max(sketch_errors), 4)},
            "minhash_error": {"mean": round(statistics.mean(minhash_errors), 4), "max": round(max(minhash_errors), 4)},
            "by_variant": by_variant}


#------------------------------------------------------------------
# 길이를 맞춘 새 글 (평가셋과 다른 난수 씨앗)
#------------------------------------------------------------------
def fresh_text(split:str, seed:str, length:int, form_lines:list = None) -> str:
    maker = samples.TextMaker(split=split, rng=random.Random(seed))
    parts:list = list(form_lines or [])
    total = sum(len(part) for part in parts)
    while total < length:
        paragraph = maker.paragraph()
        parts.append(paragraph)
        total += len(paragraph)
    return "\n".join(parts)


#------------------------------------------------------------------
# 3) 지연 · 지문 1,000개에서의 오탐
#------------------------------------------------------------------
def measure_latency(split:str, documents:list, split_dir:str, boilerplate_file:str, fingerprint_count:int, query_count:int) -> dict:
    originals = [document for document in documents if document["kind"] == "original"]
    forms = samples.FORMS[split]
    with server_with_fingerprint(work_dir=split_dir, boilerplate_file=boilerplate_file) as (service, settings):
        # 1) 지문 만들기 : 평가셋 원본 10 + 새 글 (열에 셋은 양식 포함). 승인마다 색인을 다시 만들지 않게 저장소에 바로 넣음
        section = settings["FINGERPRINT"]
        sketch_times:list = []
        for number in range(fingerprint_count):
            if number < len(originals):
                text = originals[number]["text"]
            else:
                form = forms[number % len(forms)] if number % 10 < 3 else None
                form_lines = form["head"] + form["tail"] if form else None
                text = fresh_text(split, seed=f"latency-source:{number}", length=SOURCE_CHARS, form_lines=form_lines)
            started = time.perf_counter()
            sketch = service._sketch(text=text, state=service.state, settings=service.settings())
            sketch_times.append((time.perf_counter() - started) * 1000)
            service.store.insert({
                "id": f"fp_{number:05d}", "name": f"원본 {number}", "grade": "C", "reason": "측정", "status": STATUS_ACTIVE,
                "sketch": fp.hashes_to_blob(sketch.hashes), "shingle_count": sketch.shingle_count, "char_count": sketch.char_count,
                "shingle_chars": section["SHINGLE_CHARS"], "sample_modulus": section["SAMPLE_MODULUS"],
                "normalize_version": fp.NORMALIZE_VERSION, "source_kind": "text", "registered_by": "측정"})
        started = time.perf_counter()
        with contextlib.redirect_stdout(io.StringIO()):
            service.load()
        load_seconds = time.perf_counter() - started

        # 2) 조회 : 무관 · 파생이 섞인 3만 자 문서 (다섯 중 하나는 원본 하나를 통째로 품음, 셋 중 하나는 양식 포함)
        query_times:list = []
        for number in range(query_count):
            form = forms[number % len(forms)] if number % 3 == 0 else None
            text = fresh_text(split, seed=f"latency-query:{number}", length=QUERY_CHARS, form_lines=form["head"] + form["tail"] if form else None)
            if number % 5 == 0:
                text = originals[number % len(originals)]["text"] + text
            text = text[:QUERY_CHARS]
            started = time.perf_counter()
            service.match_document(request_id=f"q{number}", full_text=text)
            query_times.append((time.perf_counter() - started) * 1000)

        # 3) 무관 문서 100건이 지문 1,000개 중 하나라도 걸리는지 (지문이 늘면 우연히 겹칠 기회도 늘어남)
        false_count = 0
        for document in documents:
            if document["kind"] == "unrelated" and service.match_document(request_id="u", full_text=document["text"]) is not None:
                false_count += 1
        index = service.state.index
        index_bytes = sum(len(values) * values.itemsize for values in [index.hashes, index.starts, index.doc_numbers])
        return {"boilerplate": os.path.basename(boilerplate_file), "fingerprints": len(index), "query_chars": QUERY_CHARS, "source_chars": SOURCE_CHARS,
                "lookup": time_summary(query_times), "sketch_one_source": time_summary(sketch_times),
                "load_index_s": round(load_seconds, 2), "index_entries": len(index.doc_numbers), "index_mb": round(index_bytes / 1e6, 1),
                "db_mb": round(os.path.getsize(service.store.db_path) / 1e6, 1),
                "unrelated_false_at_this_size": false_count}


#------------------------------------------------------------------
# 4) 참고 : 어디까지 고치면 놓치는지 (정확 계산이 아니라 운영과 같은 스케치로)
#------------------------------------------------------------------
def measure_limits(split:str, documents:list, shingle_chars:int, modulus:int, threshold:float) -> dict:
    key = fp.derive_key(SECRET)
    nouns = samples.WORDS[split]["nouns"].split()
    originals = [document for document in documents if document["kind"] == "original"]

    def containment_of(new_text:str, source_text:str) -> float:
        new_sketch = fp.make_sketch(new_text, key, shingle_chars=shingle_chars, sample_modulus=modulus)
        source = fp.make_sketch(source_text, key, shingle_chars=shingle_chars, sample_modulus=modulus)
        return fp.compare_sketches(new_sketch, source.hashes)[0]

    def summary(values:list) -> dict:
        return {"min": round(min(values), 3), "median": round(statistics.median(values), 3),
                "detected": sum(1 for value in values if value >= threshold), "count": len(values)}

    # 1) 낱말 바꿔 쓰기 : 띄어쓴 낱말마다 rate 확률로 앞 두 글자를 다른 낱말로
    reword:dict = {}
    for rate in REWORD_RATES:
        values:list = []
        for document in originals:
            rng = random.Random(f"reword:{rate}:{document['name']}")
            words = [rng.choice(nouns) + word[2:] if rng.random() < rate else word for word in document["text"].split(" ")]
            values.append(containment_of(" ".join(words), document["text"]))
        reword[str(rate)] = summary(values)

    # 2) 원본을 통째로 새 긴 글에 끼움 : 새 문서 기준 포함률이라 새 글이 길수록 낮아짐
    embed:dict = {}
    for times in EMBED_TIMES:
        values = []
        for document in originals:
            extra = fresh_text(split, seed=f"embed:{times}:{document['name']}", length=int(len(document["text"]) * times))
            values.append(containment_of(extra + "\n" + document["text"], document["text"]))
        embed[str(times)] = summary(values)
    return {"reword_rate": reword, "embedded_new_text_times": embed}


#------------------------------------------------------------------
# 4-2) 실제 한국어 문서(이 저장소의 설명서 · 스펙)끼리 겹침 — 합성 글이 아닌 배경값. 이름 · 내용은 결과에 넣지 않음
#------------------------------------------------------------------
def measure_real_background(folders:list, shingle_chars:int, threshold:float) -> dict:
    texts:list = []
    for folder in folders:
        for path in sorted(glob.glob(os.path.join(folder, "**", "*.md"), recursive=True)):
            with open(path, "r", encoding="utf-8") as text_file:
                text = text_file.read()
            if len(text) >= 1500:
                texts.append(text)
    piece_sets = [set(fp.shingle_list(fp.normalize_text(text), shingle_chars)) for text in texts]
    values:list = []
    for new_index, new_pieces in enumerate(piece_sets):
        for source_index, source_pieces in enumerate(piece_sets):
            if new_index != source_index:
                values.append(len(new_pieces & source_pieces) / len(new_pieces))
    if not values:
        return {}
    values.sort()
    return {"documents": len(texts), "pairs": len(values), "median": round(statistics.median(values), 3),
            "p99": round(values[int(len(values) * 0.99)], 3), "max": round(values[-1], 3),
            "over_threshold": sum(1 for value in values if value >= threshold)}


#------------------------------------------------------------------
# 장치 이름 (맥이면 칩 이름까지)
#------------------------------------------------------------------
def device_name() -> str:
    if platform.system() == "Darwin":
        chip = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
        return f"{chip} CPU 1코어 · macOS {platform.mac_ver()[0]} · Python {platform.python_version()}"
    return f"{platform.processor() or platform.machine()} CPU 1코어 · {platform.system()} · Python {platform.python_version()}"


def main():
    parser = argparse.ArgumentParser(description="MD-027 원본 지문 측정")
    parser.add_argument("--split", default="eval", choices=["eval", "tune"])
    parser.add_argument("--fingerprints", type=int, default=1000)
    parser.add_argument("--queries", type=int, default=200)
    parser.add_argument("--real-docs", nargs="*", default=[], help="참고용 실제 문서 폴더 (.md)")
    parser.add_argument("--out", default="", help="결과 JSON 경로")
    args = parser.parse_args()

    started = time.perf_counter()
    work_dir = os.path.realpath(tempfile.mkdtemp(prefix="md027_measure_"))
    atexit.register(shutil.rmtree, work_dir, ignore_errors=True)   # 끝나면 임시 평가셋 · DB 지움
    samples.write_split(split=args.split, out_dir=work_dir)
    split_dir = os.path.join(work_dir, args.split)
    documents = samples.build_split(args.split)
    section = app_module._load_settings()["FINGERPRINT"]
    shipped_boilerplate = os.path.join(ROOT_DIR, section["BOILERPLATE_FILE"])
    own_boilerplate = os.path.join(split_dir, "boilerplate.yaml")
    judge = {"shingle_chars": section["SHINGLE_CHARS"], "modulus": section["SAMPLE_MODULUS"], "threshold": section["MATCH_CONTAINMENT"]}

    report:dict = {"split": args.split, "device": device_name(), "settings": judge}
    report["accuracy_shipped_boilerplate"] = measure_accuracy(args.split, documents, split_dir, shipped_boilerplate)
    report["accuracy_own_boilerplate"] = measure_accuracy(args.split, documents, split_dir, own_boilerplate)
    report["estimates"] = measure_estimates(documents, **judge)
    report["latency"] = measure_latency(args.split, documents, split_dir, shipped_boilerplate, args.fingerprints, args.queries)
    # 양식을 등록한 조건으로 한 번 더 (지문이 많을 때의 오탐이 양식 때문인지 보려고)
    report["latency_own_boilerplate"] = measure_latency(args.split, documents, split_dir, own_boilerplate, args.fingerprints, args.queries)
    report["limits"] = measure_limits(args.split, documents, **judge)
    if args.real_docs:
        report["real_background"] = measure_real_background(args.real_docs, judge["shingle_chars"], judge["threshold"])
    report["total_s"] = round(time.perf_counter() - started, 1)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as json_file:
            json.dump(report, json_file, ensure_ascii=False, indent=1)
    shown = copy.deepcopy(report)
    for name in ["accuracy_shipped_boilerplate", "accuracy_own_boilerplate"]:
        shown[name].pop("rows")
    print(json.dumps(shown, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
