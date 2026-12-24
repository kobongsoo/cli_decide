#----------------------------------------------------------------------
# 유사 문서 군집 · 등급 전파 측정 (MD-013) — 문턱을 바꿔 가며 SC-001~SC-004 와 시간을 잰다
# - 설치 : 없음 (서버와 같은 .venv)
# - 실행 : cd moai_decide && 아래 셋 중 하나
#   1) 실서버   : python tools/measure_cluster.py --server http://127.0.0.1:9119 --embed-url http://127.0.0.1:8090/v1 \
#                        --embed-model bge-m3 --thresholds 0.80,0.85,0.90 --out /tmp/cluster_measure.json
#   2) 주어진 임베딩 : python tools/measure_cluster.py --embeddings vectors.jsonl --thresholds 0.80,0.85,0.90
#                        한 줄 = {"id", "group", "truth", "vector":[…], "content_grade"(선택), "probs"(선택)}
#   3) 만든 벡터 : python tools/measure_cluster.py --synthetic 10000 --dim 1024 --thresholds 0.85      (SC-004 시간만 볼 때)
# - 출처 : specs/MD-013-similar-doc-clusters (spec SC-001~SC-004, plan quickstart)
#----------------------------------------------------------------------
# 재는 방법 :
#   - 실서버는 '분류 등급'만 준다 (POST /classify). 임베딩은 이 도구가 임베딩 서버에 직접 묻고, 군집 · 확정 · 전파는
#     임시 폴더의 DB 에서 서버와 같은 코드(ClusterService · _commit_review)로 돈다.
#     => 분류 한 번으로 문턱을 여러 개 비교할 수 있고, 서버의 등급 · 군집 DB 를 바꾸지 않는다 (분류 결과 행은 서버에 남음).
#     => 서버의 CLUSTER.EMBED_ENABLED 는 꺼져 있어도 된다. 파일을 읽어야 하므로 서버와 같은 컴퓨터에서 돌린다.
#   - 확정은 대표 3건의 정답 등급으로 한다 (담당자가 대표를 옳게 봤다고 침). 대표끼리 다르면 가장 높은 등급.
#     그 등급이 전파 금지(C)면 확정하지 않고 군집 전체를 개별 검토로 센다.
#   - content_grade 가 없는 2) · 3) 은 정답의 --sim-error 비율을 틀리게 만든 '흉내 판정'이다 → 정확도는 실제 성능이 아님.
#----------------------------------------------------------------------

import argparse
import contextlib
import copy
import io
import json
import math
import os
import random
import shutil
import statistics
import sys
import tempfile
import time

# 프로젝트 루트(moai_decide)를 import 경로에 넣음
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import requests  # pip install requests

import src.server.app as app_module
import src.server.result_store as result_store_module
from src.classifier.text_embedder import TextEmbedder, normalize_vector
from src.server.cluster import ClusterService, merge_cluster_settings
from src.server.cluster_store import read_result_rows
from src.server.schemas import ClusterBuildRequest, ClusterConfirmRequest
from src.server.triage import CODE_TO_LABEL, GRADE_RANK, decide_review_status, higher_grade, merge_triage_settings

DEFAULT_SAMPLES = os.path.join(PROJECT_ROOT, "tests", "samples", "cluster", "cluster_eval.jsonl")
MISC_GROUP = "misc"          # 양식 묶음이 아닌 문서
BATCH_ID = "measure"         # 임시 결과 DB 의 배치 이름
SIM_SEED = 20261222          # 흉내 판정 · 만든 벡터의 난수 씨앗
SYNTHETIC_CLUSTER_SIZE = 40  # 만든 벡터 : 묶음 하나의 문서 수
SYNTHETIC_MEMBER_COS = 0.93  # 만든 벡터 : 묶음 중심과의 유사도 (구성원끼리는 약 0.86)
SYNTHETIC_BASE_COS = 0.75    # 만든 벡터 : 모든 글이 공통으로 갖는 방향의 비중 (서로 다른 묶음끼리 약 0.56)


#------------------------------------------------------------------
# 시간 요약 : 건당 중앙 · p90 · 합계 (초)
#------------------------------------------------------------------
def summarize_times(seconds:list) -> dict:
    if not seconds:
        return {"count": 0, "median_ms": None, "p90_ms": None, "total_sec": 0.0}
    ordered = sorted(seconds)
    p90_index = max(0, math.ceil(len(ordered) * 0.9) - 1)
    return {"count": len(ordered), "median_ms": round(statistics.median(ordered) * 1000, 1),
            "p90_ms": round(ordered[p90_index] * 1000, 1), "total_sec": round(sum(ordered), 2)}


#------------------------------------------------------------------
# jsonl 읽기
#------------------------------------------------------------------
def read_jsonl(path:str) -> list:
    records:list = []
    with open(path, "r", encoding="utf-8") as input_file:
        for line in input_file:
            if line.strip():
                records.append(json.loads(line))
    return records


#------------------------------------------------------------------
# 실서버로 등급을, 임베딩 서버로 벡터를 받는다.
# -out: records 에 code · probs · vector 를 채움 / times:dict = {'classify': [...], 'embed': [...]}
#------------------------------------------------------------------
def collect_from_server(records:list, args) -> dict:
    times:dict = {"classify": [], "embed": []}
    max_chars = int((app_module._load_settings().get("LIMITS") or {}).get("MAX_DOC_CHARS", 1500))
    embedder = TextEmbedder(base_url=args.embed_url, model=args.embed_model, timeout_sec=args.embed_timeout)
    status = embedder.check()
    if not status["ok"]:
        raise SystemExit(f"[error]임베딩 서버 점검 실패: {status['message']}")
    print(f"*임베딩 서버:{args.embed_url} 모델 {args.embed_model} 차원 {status['dim']}")

    headers:dict = {}
    api_key = os.environ.get("MOAI_DECIDE_API_KEY", "")   # 키는 명령줄에 남지 않게 환경변수로만
    if api_key:
        headers["X-API-Key"] = api_key

    work_dir = tempfile.mkdtemp(prefix="cluster_docs_", dir=args.work_dir)
    try:
        for number, record in enumerate(records, 1):
            # 1) 파일로 써서 분류
            path = os.path.join(work_dir, record["id"] + ".txt")
            with open(path, "w", encoding="utf-8") as text_file:
                text_file.write(record["text"])
            start_time = time.time()
            response = requests.post(args.server.rstrip("/") + "/classify", headers=headers, timeout=args.timeout,
                                     json={"source_type": "document", "path": os.path.realpath(path)})
            times["classify"].append(time.time() - start_time)
            response.raise_for_status()
            body = response.json()
            if body.get("status") != "success":
                raise SystemExit(f"[error]분류 실패 {record['id']}: {body.get('error')}")
            record["code"] = body["result"]["code"]
            record["probs"] = body["result"]["probs"]

            # 2) 서버가 판정에 쓰는 것과 같은 글(앞 max_chars 자)로 임베딩
            start_time = time.time()
            record["vector"] = embedder.embed(record["text"].strip()[:max_chars])
            times["embed"].append(time.time() - start_time)
            if record["vector"] is None:
                raise SystemExit(f"[error]임베딩 실패 {record['id']}")
            if number % 50 == 0:
                print(f"*진행:{number}/{len(records)}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    return times


#------------------------------------------------------------------
# 만든 벡터 : 80% 는 40건짜리 묶음, 20% 는 낱개 (모두 공통 방향을 가져 서로 완전히 직각이 아님 — 실제 글 임베딩처럼)
#------------------------------------------------------------------
def make_synthetic(count:int, dim:int) -> list:
    generator = random.Random(SIM_SEED)

    def random_unit() -> list:
        return list(normalize_vector([generator.gauss(0, 1) for _ in range(dim)]))

    def mix(base:list, other:list, base_cos:float) -> list:   # base 와의 유사도가 약 base_cos 인 벡터
        other_weight = math.sqrt(1 - base_cos * base_cos)
        return list(normalize_vector([base_cos * a + other_weight * b for a, b in zip(base, other)]))

    common = random_unit()
    records:list = []
    clustered_count = int(count * 0.8)
    center:list = []
    truth = "O"
    for number in range(count):
        if number < clustered_count:
            if number % SYNTHETIC_CLUSTER_SIZE == 0:
                center = mix(base=common, other=random_unit(), base_cos=SYNTHETIC_BASE_COS)
                truth = generator.choice(["O", "S"])
            group = f"form_{number // SYNTHETIC_CLUSTER_SIZE:04d}"
            vector = mix(base=center, other=random_unit(), base_cos=SYNTHETIC_MEMBER_COS)
        else:
            group = MISC_GROUP
            truth = generator.choice(["O", "S"])
            vector = mix(base=common, other=random_unit(), base_cos=SYNTHETIC_BASE_COS)
        records.append({"id": f"syn_{number:05d}", "group": group, "truth": truth, "vector": normalize_vector(vector)})
    generator.shuffle(records)   # 저장 순서가 묶음 순서와 같지 않게
    return records


#------------------------------------------------------------------
# 흉내 판정 : 정답 그대로(확률 0.96), --sim-error 비율은 한 등급 틀리고 확률도 낮게(0.6)
#------------------------------------------------------------------
def fill_simulated_grades(records:list, error_rate:float):
    generator = random.Random(SIM_SEED)
    wrong_grade = {"O": "S", "S": "O", "C": "S"}
    for record in records:
        code = record.get("content_grade")
        top_prob = 0.96
        if code not in GRADE_RANK:
            code = record["truth"]
            if generator.random() < error_rate:
                code = wrong_grade[code]
                top_prob = 0.6
        record["code"] = code
        if not record.get("probs"):
            probs:dict = {}
            for grade, label in CODE_TO_LABEL.items():
                probs[label] = (1 - top_prob) / 2
                if grade == code:
                    probs[label] = top_prob
            record["probs"] = probs


#------------------------------------------------------------------
# 임시 결과 DB 에 결과를 넣는다. (서버가 저장할 때와 같은 트리아지 규칙)
#------------------------------------------------------------------
def save_results(records:list, result_store, triage_settings:dict):
    for record in records:
        review = decide_review_status(code=record["code"], probs=record["probs"], request_id=record["id"],
                                      triage_settings=triage_settings)
        review.update({"final_grade": record["code"], "manual_override": False, "reviewer": None, "reviewed_at": None})
        result_store.save_result(
            {"request_id": record["id"], "source_type": "document", "input_path": f"/measure/{record['id']}.txt",
             "status": "success", "elapsed_ms": 0,
             "result": {"label": CODE_TO_LABEL[record["code"]], "code": record["code"],
                        "confidence": max(record["probs"].values()), "probs": record["probs"]}},
            batch_id=BATCH_ID, content_sha256=record["id"], review=review)


#------------------------------------------------------------------
# 문턱 하나를 잰다. (임시 DB 를 새로 만들어 앞 문턱의 전파가 남지 않게)
# -out: row:dict = 결과 표 한 줄
#------------------------------------------------------------------
def measure_threshold(records:list, threshold:float, base_settings:dict, work_dir:str) -> dict:
    # 1) 임시 DB · 서비스
    settings = copy.deepcopy(base_settings)
    settings["CLUSTER"]["DB_PATH"] = os.path.join(work_dir, f"cluster_{threshold}.db")
    settings["CLUSTER"]["MAX_DOCS_PER_BUILD"] = max(len(records), settings["CLUSTER"]["MAX_DOCS_PER_BUILD"])
    triage_settings = merge_triage_settings(settings.get("TRIAGE"))
    result_store = result_store_module.ResultStore(db_path=os.path.join(work_dir, f"results_{threshold}.db"))
    result_store_module._g_result_store = result_store   # app._commit_review 도 이 DB 를 쓰게
    save_results(records=records, result_store=result_store, triage_settings=triage_settings)
    service = ClusterService(settings_fn=lambda: settings, result_store_fn=lambda: result_store,
                             commit_fn=app_module._commit_review)
    service.store().save_embeddings(items=[(record["id"], record["vector"]) for record in records],
                                    model=settings["CLUSTER"]["EMBED_MODEL"])
    record_by_id:dict = {}
    for record in records:
        record_by_id[record["id"]] = record

    # 2) 군집 만들기 (시간 = 벡터 읽기 + 계산 + 저장 + 목록 응답까지)
    start_time = time.time()
    build = service.build(request=ClusterBuildRequest(batch_id=BATCH_ID, threshold=threshold))
    build_sec = time.time() - start_time

    # 3) 군집마다 대표 정답 등급으로 확정
    individually_reviewed:set = set()   # 사람이 한 건씩 봐야 하는 문서 (군집 안)
    clustered_ids:set = set()
    cluster_of:dict = {}
    pending_total:int = 0
    raised_total:int = 0
    blocked_clusters:int = 0
    confirm_seconds:list = []
    for cluster in build["clusters"]:
        member_ids = [link["request_id"] for link in service.store().list_members(cluster["id"])]
        clustered_ids.update(member_ids)
        for member_id in member_ids:
            cluster_of[member_id] = cluster["id"]

        representative_ids = [member["request_id"] for member in cluster["representatives"]]
        individually_reviewed.update(representative_ids)
        grade = "O"
        for representative_id in representative_ids:
            grade = higher_grade(grade, record_by_id[representative_id]["truth"])
        blocked_grades = service._blocked_grades(settings["CLUSTER"])
        if grade in blocked_grades:
            blocked_clusters += 1
            individually_reviewed.update(member_ids)
            continue

        start_time = time.time()
        response = service.confirm(cluster_id=cluster["id"], actor="measure",
                                   request=ClusterConfirmRequest(grade=grade, representative_ids=representative_ids))
        confirm_seconds.append(time.time() - start_time)
        raised_total += response["raised"]
        pending_total += response["pending_downgrade"]

    # 4) 전파 뒤 상태
    final_rows = read_result_rows(result_db_path=result_store.db_path, request_ids=[record["id"] for record in records])
    wrong_count:int = 0
    under_count:int = 0          # 정답보다 낮은 등급
    lowered_count:int = 0        # 내용 판정보다 낮아진 등급 (자동 하향 — 0 이어야 함)
    waiting_ids:set = set()
    for request_id, row in final_rows.items():
        if row["review_status"] in ["needs_review", "pending_approval"]:
            waiting_ids.add(request_id)
        if request_id not in clustered_ids:
            continue
        truth = record_by_id[request_id]["truth"]
        if row["final_grade"] != truth:
            wrong_count += 1
        if GRADE_RANK[row["final_grade"]] < GRADE_RANK[truth]:
            under_count += 1
        if GRADE_RANK[row["final_grade"]] < GRADE_RANK[row["code"]]:
            lowered_count += 1

    # 5) SC-003 : 양식마다 가장 많이 모인 군집의 비율 / 군집 순도 : 군집 안에서 가장 많은 양식의 비율
    group_ids:dict = {}
    for record in records:
        if record["group"] != MISC_GROUP:
            group_ids.setdefault(record["group"], []).append(record["id"])
    group_recalls:dict = {}
    for group, ids in group_ids.items():
        group_recalls[group] = round(largest_share([cluster_of.get(request_id) for request_id in ids]), 4)
    pure_count:int = 0
    groups_by_cluster:dict = {}
    for request_id, cluster_id in cluster_of.items():
        groups_by_cluster.setdefault(cluster_id, []).append(record_by_id[request_id]["group"])
    for groups in groups_by_cluster.values():
        pure_count += round(largest_share(groups) * len(groups))

    # 6) SC-001 : 사람이 본 문서 = 대표 + 막힌 군집 + 전파 뒤에도 대기 중인 것(표본 · held · 승인 대기 · 낱개의 트리아지 대기)
    total = len(records)
    reviewed_ids = individually_reviewed | waiting_ids
    singles_ids = set(record_by_id) - clustered_ids
    reviewed_in_clusters = len(reviewed_ids & clustered_ids)
    row = {
        "threshold": threshold, "documents": total, "clusters": len(build["clusters"]), "clustered": len(clustered_ids),
        "singles": len(singles_ids), "blocked_clusters": blocked_clusters, "raised": raised_total,
        "pending_downgrade": pending_total,
        "sc001_reviewed": len(reviewed_ids), "sc001_reduction": round(1 - len(reviewed_ids) / total, 4),
        "reduction_in_clusters": ratio(len(clustered_ids) - reviewed_in_clusters, len(clustered_ids)),
        "reduction_singles_all_reviewed": round(1 - (reviewed_in_clusters + len(singles_ids)) / total, 4),
        "sc002_wrong": wrong_count, "sc002_error_rate": ratio(wrong_count, len(clustered_ids)),
        "sc002_under": under_count, "sc002_auto_lowered": lowered_count,
        "sc003_by_group": group_recalls, "sc003_min": min(group_recalls.values(), default=None),
        "purity": ratio(pure_count, len(clustered_ids)),
        "build_sec": round(build_sec, 2), "build_compute_sec": round(build["elapsed_ms"] / 1000, 2),
        "confirm": summarize_times(confirm_seconds),
    }
    row["sc001_pass"] = row["sc001_reduction"] >= 0.70
    row["sc002_pass"] = row["sc002_error_rate"] is not None and row["sc002_error_rate"] <= 0.05 and lowered_count == 0
    row["sc003_pass"] = row["sc003_min"] is not None and row["sc003_min"] >= 0.90
    return row


#------------------------------------------------------------------
# 목록에서 가장 많은 값의 비율 (None = 군집에 못 든 것 → 많아도 세지 않음)
#------------------------------------------------------------------
def largest_share(values:list) -> float:
    counts:dict = {}
    for value in values:
        if value is not None:
            counts[value] = counts.get(value, 0) + 1
    return max(counts.values(), default=0) / len(values)


def ratio(part:int, whole:int):
    if whole == 0:
        return None
    return round(part / whole, 4)


#------------------------------------------------------------------
# 결과 표 출력 (마크다운 — 보고서에 그대로 옮김)
#------------------------------------------------------------------
def print_report(report:dict):
    print("=" * 80)
    print(f"*입력:{report['mode']} · 문서 {report['documents']}건 · 판정 등급:{report['grades']}")
    print("\n| 문턱 | 군집 | 낱개 | SC-001 검토 절감 | (군집 안) | (낱개 모두 검토) | SC-002 오류 | 과소 | 자동 하향 | SC-003 최소 | 순도 | build 초 |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for row in report["rows"]:
        print(f"| {row['threshold']} | {row['clusters']} | {row['singles']} | {row['sc001_reduction']} | "
              f"{row['reduction_in_clusters']} | {row['reduction_singles_all_reviewed']} | {row['sc002_error_rate']} | "
              f"{row['sc002_under']} | {row['sc002_auto_lowered']} | {row['sc003_min']} | {row['purity']} | {row['build_sec']} |")
    print("\n| 시간 | 건수 | 중앙 ms | p90 ms | 합계 초 |")
    print("|---|---|---|---|---|")
    for name, times in report["times"].items():
        print(f"| {name} | {times['count']} | {times['median_ms']} | {times['p90_ms']} | {times['total_sec']} |")
    for row in report["rows"]:
        times = row["confirm"]
        print(f"| 확정 (문턱 {row['threshold']}, 군집당) | {times['count']} | {times['median_ms']} | {times['p90_ms']} | "
              f"{times['total_sec']} |")
    if report["documents"] >= 10000:
        for row in report["rows"]:
            print(f"*SC-004 (1만 건 60초):문턱 {row['threshold']} {row['build_sec']}초 → "
                  f"{'통과' if row['build_sec'] <= 60 else '미달'}")


def main():
    parser = argparse.ArgumentParser(description="유사 문서 군집 측정 (MD-013)")
    parser.add_argument("--server", default="", help="분류 서버 주소 (예: http://127.0.0.1:9119)")
    parser.add_argument("--embed-url", default="", help="임베딩 서버 주소 (예: http://127.0.0.1:8090/v1)")
    parser.add_argument("--embed-model", default="bge-m3")
    parser.add_argument("--embed-timeout", type=float, default=30.0)
    parser.add_argument("--timeout", type=float, default=300.0, help="분류 1건 최대 시간 (초)")
    parser.add_argument("--samples", default=DEFAULT_SAMPLES)
    parser.add_argument("--work-dir", default=None, help="문서 파일을 잠시 쓸 폴더 (서버 ALLOWED_LOCAL_DIRS 안이어야 함)")
    parser.add_argument("--embeddings", default="", help="벡터가 든 jsonl")
    parser.add_argument("--synthetic", type=int, default=0, help="만든 벡터 건수 (예: 10000)")
    parser.add_argument("--dim", type=int, default=1024)
    parser.add_argument("--sim-error", type=float, default=0.05, help="흉내 판정을 틀리게 할 비율")
    parser.add_argument("--thresholds", default="0.80,0.85,0.90")
    parser.add_argument("--out", default="", help="결과 JSON 경로")
    parser.add_argument("--save-embeddings", default="", help="실서버에서 받은 벡터 · 등급을 저장할 jsonl (2)로 다시 잴 때)")
    args = parser.parse_args()
    thresholds:list = [float(text) for text in args.thresholds.split(",")]   # '0.80,0.85' → [0.8, 0.85]

    # 1) 입력
    times:dict = {}
    grades = "흉내 판정 (실제 성능 아님)"
    if args.synthetic > 0:
        mode = f"만든 벡터 {args.dim}차원"
        records = make_synthetic(count=args.synthetic, dim=args.dim)
        fill_simulated_grades(records=records, error_rate=args.sim_error)
    elif args.embeddings:
        mode = f"주어진 임베딩 {os.path.basename(args.embeddings)}"
        records = read_jsonl(args.embeddings)
        for record in records:
            record["vector"] = normalize_vector(record["vector"])
            assert record["vector"] is not None, f"vector is wrong: {record['id']}"
        if all(record.get("content_grade") in GRADE_RANK for record in records):
            grades = "파일의 content_grade"
        fill_simulated_grades(records=records, error_rate=args.sim_error)
    else:
        if not args.server or not args.embed_url:
            parser.error("--server 와 --embed-url 을 주거나, --embeddings · --synthetic 중 하나를 쓰세요.")
        mode = f"실서버 {args.server}"
        grades = "실서버 판정"
        records = read_jsonl(args.samples)
        times = collect_from_server(records=records, args=args)
        if args.save_embeddings:
            with open(args.save_embeddings, "w", encoding="utf-8") as output_file:
                for record in records:
                    output_file.write(json.dumps({"id": record["id"], "group": record["group"], "truth": record["truth"],
                                                  "content_grade": record["code"], "probs": record["probs"],
                                                  "vector": list(record["vector"])}, ensure_ascii=False) + "\n")

    # 2) 문턱마다 측정 (임시 DB)
    base_settings = copy.deepcopy(app_module._load_settings())
    base_settings["CLUSTER"] = merge_cluster_settings(base_settings)
    saved_store = result_store_module._g_result_store
    work_dir = tempfile.mkdtemp(prefix="cluster_measure_")
    rows:list = []
    try:
        for threshold in thresholds:
            print(f"*문턱 {threshold} 재는 중 …", flush=True)
            with contextlib.redirect_stdout(io.StringIO()):   # 저장소가 한 건마다 찍는 로그는 숨김
                rows.append(measure_threshold(records=records, threshold=threshold, base_settings=base_settings,
                                              work_dir=work_dir))
    finally:
        result_store_module._g_result_store = saved_store
        shutil.rmtree(work_dir, ignore_errors=True)

    # 3) 정리
    correct_count = sum(1 for record in records if record["code"] == record["truth"])
    report = {"mode": mode, "documents": len(records), "grades": grades,
              "content_accuracy": round(correct_count / len(records), 4),
              "times": {name: summarize_times(seconds) for name, seconds in times.items()}, "rows": rows}
    print_report(report=report)
    print(f"*내용 판정 정확도:{report['content_accuracy']}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as output_file:
            json.dump(report, output_file, ensure_ascii=False, indent=2)
        print(f"*결과 파일:{args.out}")


if __name__ == "__main__":
    main()
