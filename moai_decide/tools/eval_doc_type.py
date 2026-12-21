#----------------------------------------------------------------------
# 문서유형(doc_type) 판별 검증 표본 평가 (MD-023 T013 · T014)
# - 설치 : 없음 (표준 라이브러리 + PyYAML)
# - 실행 : cd moai_decide
#   1) 서버 방식 (권장 — 실제 서버의 글 추출(hwp · pdf · docx)과 같은 경로) :
#      서버 settings 에 DOC_TYPE.ENABLED: true, SECURITY.ALLOWED_LOCAL_DIRS 에 표본 폴더를 넣고 서버를 띄운 뒤
#      python3 tools/eval_doc_type.py --samples-dir tests/samples/doc_types --server http://localhost:9100 --out <결과 폴더>
#   2) 직접 방식 (글 파일 .txt · .md 만 — 합성 표본 빠른 확인용) :
#      python3 tools/eval_doc_type.py --samples-dir tests/samples/doc_types --vlm-url http://localhost:8085 --out <결과 폴더>
# - 출처 : cli_decide/specs/MD-023-doc-type-pack/spec-v2.md SC-001 · SC-003, tasks-v2.md T013 · T014
#----------------------------------------------------------------------
# 표본 폴더 형식 :
#   <samples-dir>/<유형ID>/<파일>      예) tests/samples/doc_types/bid_evaluation/공개_평가표_01.hwp
#   => 폴더 이름 = 정답 유형 ID (팩에 없는 ID 폴더는 경고하고 건너뜀)
#   => 파일 이름이 'syn_' 으로 시작하면 합성 문서 (보고서에 합성 비율을 적음, spec Assumptions)
#   => 파일 이름이 'boundary_' 로 시작하면 경계 쌍 표본 (기안문 ↔ 보고서, 입찰 제안 ↔ 계약서 등) — 따로 적중률을 냄
#   => [bong][2026-12-21] 'boundary_syn_' 으로 시작하면 경계 쌍 + 합성 문서 둘 다로 셈
#   => 숨김 파일('.' 으로 시작)은 뺌
#
# 지표 (status=error 는 채점에서 빼고 따로 셈) :
#   top-1          = 예측 유형 == 정답
#   top-2          = 예측 또는 2위 후보 중 정답
#   group_hit      = 예측(또는 unassigned 의 묶음)의 상위 묶음 == 정답의 상위 묶음
#   unassigned     = 유형을 단정하지 않은 비율
#   시간           = 문서당 판정 시간 중앙 · p90 · 합계 (doc_type.elapsed_sec)
#   production 전환 기준 (2026-12-21 확정) : group_hit ≥ 0.90 그리고 top-1 ≥ 0.80 → 사용자 확인 뒤 RELIABILITY: production
#
# 주의 : --out 결과(rows.jsonl)에는 파일 이름 · 본문을 적지 않는다 (정답 ID · 예측 · 확률 · 시간만). 실제 공공 문서여도 안전하게.
#----------------------------------------------------------------------

import argparse
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request

# 저장소 루트(moai_decide)를 import 경로에 넣음 (tools/ 에서 실행해도 src 를 찾게)
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.classifier import doc_type as doc_type_module                    # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
SYNTHETIC_PREFIX = "syn_"               # 합성 문서 파일 이름 앞머리
BOUNDARY_PREFIX = "boundary_"           # 경계 쌍 표본 파일 이름 앞머리
# [bong][2026-12-21] T003 : 합성 경계 쌍은 'boundary_syn_' 으로 이름 붙임 → 경계 쌍이면서 합성 문서로도 셈
BOUNDARY_SYNTHETIC_PREFIX = BOUNDARY_PREFIX + SYNTHETIC_PREFIX
TEXT_EXTENSIONS = [".txt", ".md"]       # 직접 방식에서 읽을 수 있는 형식
GROUP_TARGET = 0.90                     # production 전환 기준 : 상위 묶음 적중
TOP1_TARGET = 0.80                      # production 전환 기준 : 유형 top-1
MIN_SAMPLES_PER_TYPE = 10               # 유형당 최소 표본 수 (spec : 10건 이상)
DEFAULT_PACK = os.path.join(ROOT_DIR, "config", "taxonomies", "doc_types_public.yaml")
CONFUSION_LIMIT = 15                    # 혼동표에 보일 최대 줄 수


#------------------------------------------------------------------
# 표본 폴더를 훑어 (파일, 정답, 합성 여부) 목록을 만든다.
# -in : samples_dir:str = 'tests/samples/doc_types'
# -in : taxonomy:Taxonomy = 문서유형 팩 (정답 ID 확인용)
# -out: samples:list = [{path, answer, synthetic, boundary}], warnings:list
#------------------------------------------------------------------
def collect_samples(samples_dir:str, taxonomy) -> tuple:
    assert samples_dir, f'samples_dir is empty'
    samples:list = []
    warnings:list = []
    if not os.path.isdir(samples_dir):
        return samples, [f"표본 폴더가 없습니다: {samples_dir}"]

    for type_id in sorted(os.listdir(samples_dir)):
        type_dir = os.path.join(samples_dir, type_id)
        if not os.path.isdir(type_dir) or type_id.startswith("."):
            continue
        if type_id not in taxonomy.nodes:
            warnings.append(f"팩에 없는 유형 폴더라 건너뜀: {type_id}")
            continue
        for file_name in sorted(os.listdir(type_dir)):
            if file_name.startswith("."):
                continue
            file_path = os.path.join(type_dir, file_name)
            if not os.path.isfile(file_path):
                continue
            # [bong][2026-12-21] 합성 여부 : 'syn_' 또는 'boundary_syn_' 으로 시작하면 합성 문서
            is_synthetic = file_name.startswith(SYNTHETIC_PREFIX) or file_name.startswith(BOUNDARY_SYNTHETIC_PREFIX)
            samples.append({
                "path": file_path,
                "answer": type_id,
                "synthetic": is_synthetic,
                "boundary": file_name.startswith(BOUNDARY_PREFIX),
            })
    return samples, warnings


#------------------------------------------------------------------
# 서버 방식 : POST /classify 응답의 result.doc_type 을 받는다.
# -in : server_url:str = 'http://localhost:9100'
# -in : file_path:str = 표본 절대 경로 (서버 ALLOWED_LOCAL_DIRS 안이어야 함)
# -option : api_key:str = X-API-Key (서버 SECURITY.API_KEY 가 있으면)
# -option : timeout:float = 요청 최대 시간(초) (default=300)
# -out: doc_type:dict = 실패하면 {status:'error', error}
#------------------------------------------------------------------
def judge_by_server(server_url:str, file_path:str, api_key:str="", timeout:float=300.0) -> dict:
    body = {"source_type": "document", "path": os.path.abspath(file_path)}
    if file_path.lower().endswith((".dwg", ".dxf")):
        body["source_type"] = "cad"
    body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(server_url.rstrip("/") + "/classify", data=body_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"status": "error", "error": f"HTTP {e.code}"}
    except Exception as e:
        return {"status": "error", "error": f"요청 실패: {e}"}

    result = data.get("result") or {}
    doc_type = result.get("doc_type")
    if doc_type is None:
        error_info = data.get("error") or {}
        return {"status": "error", "error": error_info.get("message") or "응답에 doc_type 이 없음 (서버 DOC_TYPE.ENABLED 확인)"}
    return doc_type


#------------------------------------------------------------------
# 직접 방식 : 글 파일(.txt · .md)을 읽어 doc_type 모듈로 판정한다. (서버 없이 VLM 만)
# -in : classifier:TaxonomyClassifier · doc_type_settings:dict · file_path:str
# -out: doc_type:dict
#------------------------------------------------------------------
def judge_directly(classifier, doc_type_settings:dict, file_path:str) -> dict:
    extension = os.path.splitext(file_path)[1].lower()
    if extension not in TEXT_EXTENSIONS:
        return {"status": "error", "error": f"직접 방식은 {TEXT_EXTENSIONS} 만 읽음 — 서버 방식(--server)을 쓰세요"}
    with open(file_path, "r", encoding="utf-8") as text_file:
        text = text_file.read()
    return doc_type_module.judge_doc_type(classifier=classifier, text=text, doc_type_settings=doc_type_settings,
                                          file_name=os.path.basename(file_path))


#------------------------------------------------------------------
# 비율 계산 (분모가 0 이면 0.0)
#------------------------------------------------------------------
def _ratio(count:int, total:int) -> float:
    if total <= 0:
        return 0.0
    return count / total


#------------------------------------------------------------------
# p90 (값이 적으면 가장 큰 값)
#------------------------------------------------------------------
def _p90(values:list) -> float:
    if not values:
        return 0.0
    sorted_values = sorted(values)
    index = int(round(0.9 * (len(sorted_values) - 1)))
    return sorted_values[index]


#------------------------------------------------------------------
# 기록 하나를 채점한다.
# -in : record:dict = {answer, synthetic, boundary, doc_type}
# -in : taxonomy:Taxonomy
# -out: marks:dict = {top1, top2, group_hit, unassigned}
#------------------------------------------------------------------
def mark_record(record:dict, taxonomy) -> dict:
    answer_id = record["answer"]
    doc_type = record.get("doc_type") or {}
    answer_group = taxonomy.path_ids(answer_id)[0]

    predicted_id = doc_type.get("id")
    second_ids:list = []
    for candidate in doc_type.get("second") or []:
        second_ids.append(candidate.get("id"))

    # 예측 묶음 : 유형을 정했으면 그 묶음, unassigned 이지만 묶음만 정했으면 그 묶음
    predicted_group = doc_type.get("group_id")
    if predicted_group is None and predicted_id in taxonomy.nodes:
        predicted_group = taxonomy.path_ids(predicted_id)[0]

    is_top1 = predicted_id == answer_id
    is_top2 = is_top1 or answer_id in second_ids
    return {
        "top1": is_top1,
        "top2": is_top2,
        "group_hit": predicted_group == answer_group,
        "unassigned": doc_type.get("status") == "unassigned",
    }


#------------------------------------------------------------------
# 기록 전체를 요약한다. (SC-001 · SC-003)
# -in : records:list = [{answer, synthetic, boundary?, doc_type}]
# -in : taxonomy:Taxonomy
# -out: report:dict = {total, judged, errors, top1, top2, group_hit, unassigned_rate, synthetic_ratio,
#                      boundary_top1, time, per_type, confusion, production_ready, short_types}
#------------------------------------------------------------------
def summarize(records:list, taxonomy) -> dict:
    judged_records:list = []
    error_count:int = 0
    synthetic_count:int = 0
    for record in records:
        if record.get("synthetic"):
            synthetic_count += 1
        status = (record.get("doc_type") or {}).get("status")
        if status in ("ok", "unassigned"):
            judged_records.append(record)
        else:
            error_count += 1   # error · skipped 는 채점에서 뺌

    top1_count = 0; top2_count = 0; group_count = 0; unassigned_count = 0
    boundary_total = 0; boundary_top1 = 0
    elapsed_values:list = []
    per_type:dict = {}
    confusion_counts:dict = {}

    for record in judged_records:
        marks = mark_record(record=record, taxonomy=taxonomy)
        doc_type = record["doc_type"]
        answer_id = record["answer"]

        # 1) 전체 지표
        if marks["top1"]:
            top1_count += 1
        if marks["top2"]:
            top2_count += 1
        if marks["group_hit"]:
            group_count += 1
        if marks["unassigned"]:
            unassigned_count += 1
        if record.get("boundary"):
            boundary_total += 1
            if marks["top1"]:
                boundary_top1 += 1
        elapsed_values.append(float(doc_type.get("elapsed_sec") or 0.0))

        # 2) 유형별
        type_stats = per_type.setdefault(answer_id, {"count": 0, "top1": 0, "group_hit": 0})
        type_stats["count"] += 1
        if marks["top1"]:
            type_stats["top1"] += 1
        if marks["group_hit"]:
            type_stats["group_hit"] += 1

        # 3) 혼동 (틀렸고 유형을 낸 경우만)
        predicted_id = doc_type.get("id")
        if predicted_id and not marks["top1"]:
            pair = (answer_id, predicted_id)
            confusion_counts[pair] = confusion_counts.get(pair, 0) + 1

    judged_total = len(judged_records)
    confusion:list = []
    for pair, count in sorted(confusion_counts.items(), key=lambda item: -item[1])[:CONFUSION_LIMIT]:
        confusion.append({"answer": pair[0], "predicted": pair[1], "count": count})

    # 표본이 10건이 안 되는 유형 (spec : 유형당 10건 이상)
    short_types:list = []
    for type_id, type_stats in sorted(per_type.items()):
        if type_stats["count"] < MIN_SAMPLES_PER_TYPE:
            short_types.append(type_id)

    top1_rate = _ratio(top1_count, judged_total)
    group_rate = _ratio(group_count, judged_total)
    median_sec = 0.0
    if elapsed_values:
        median_sec = statistics.median(elapsed_values)
    return {
        "total": len(records),
        "judged": judged_total,
        "errors": error_count,
        "top1": top1_rate,
        "top2": _ratio(top2_count, judged_total),
        "group_hit": group_rate,
        "unassigned_rate": _ratio(unassigned_count, judged_total),
        "synthetic_ratio": _ratio(synthetic_count, len(records)),
        "boundary_top1": _ratio(boundary_top1, boundary_total),
        "boundary_count": boundary_total,
        "time": {"median_sec": round(median_sec, 3), "p90_sec": round(_p90(elapsed_values), 3),
                 "total_sec": round(sum(elapsed_values), 2)},
        "per_type": per_type,
        "confusion": confusion,
        "short_types": short_types,
        "production_ready": group_rate >= GROUP_TARGET and top1_rate >= TOP1_TARGET,
    }


#------------------------------------------------------------------
# 요약을 화면에 찍는다.
#------------------------------------------------------------------
def print_summary(report:dict):
    print("=" * 80)
    print(f"*표본 {report['total']}건 (채점 {report['judged']} · 오류/건너뜀 {report['errors']}) · 합성 비율 {report['synthetic_ratio']:.0%}")
    print(f"*상위 묶음 적중 {report['group_hit']:.1%} (목표 {GROUP_TARGET:.0%}) · 유형 top-1 {report['top1']:.1%} (목표 {TOP1_TARGET:.0%}) "
          f"· top-2 {report['top2']:.1%} · unassigned {report['unassigned_rate']:.1%}")
    if report["boundary_count"]:
        print(f"*경계 쌍 top-1 {report['boundary_top1']:.1%} ({report['boundary_count']}건)")
    time_info = report["time"]
    print(f"*문서당 시간 중앙 {time_info['median_sec']}초 · p90 {time_info['p90_sec']}초 · 합계 {time_info['total_sec']}초")
    if report["short_types"]:
        print(f"[warn]표본 {MIN_SAMPLES_PER_TYPE}건 미만 유형: {report['short_types']}")
    if report["production_ready"]:
        print("*production 전환 기준 충족 → 사용자 확인 뒤 DOC_TYPE.RELIABILITY: production")
    else:
        print("*production 전환 기준 미달 → RELIABILITY: reference 유지, 설명 보강 뒤 재측정")
    print("=" * 80)


#------------------------------------------------------------------
# 명령행 진입점
#------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="MD-023 문서유형 판별 검증 표본 평가")
    parser.add_argument("--samples-dir", required=True, help="표본 폴더 (<유형ID>/<파일>)")
    parser.add_argument("--out", required=True, help="결과 폴더 (summary.json · rows.jsonl)")
    parser.add_argument("--server", default="", help="서버 방식 : moai_decide 서버 주소 (예 http://localhost:9100)")
    parser.add_argument("--api-key", default=os.environ.get("MOAI_DECIDE_API_KEY", ""), help="서버 X-API-Key (환경변수 MOAI_DECIDE_API_KEY)")
    parser.add_argument("--vlm-url", default="", help="직접 방식 : VLM 서버 주소 (예 http://localhost:8085, .txt · .md 만)")
    parser.add_argument("--pack", default=DEFAULT_PACK, help="문서유형 팩 YAML")
    parser.add_argument("--extension", default="", help="고객 확장 YAML (선택)")
    parser.add_argument("--limit", type=int, default=0, help="앞에서 N건만 (0 = 전부)")
    args = parser.parse_args()

    assert args.server or args.vlm_url, f'--server 또는 --vlm-url 중 하나가 필요합니다'

    # 1) 팩 · 표본
    taxonomy, warnings, error = doc_type_module.load_doc_type_pack(pack_path=args.pack, extension_path=args.extension)
    assert taxonomy is not None, f'문서유형 팩 로드 실패: {error}'
    samples, sample_warnings = collect_samples(samples_dir=args.samples_dir, taxonomy=taxonomy)
    for warning in warnings + sample_warnings:
        print(f"[warn]{warning}")
    if args.limit > 0:
        samples = samples[:args.limit]
    print(f"*표본 {len(samples)}건 · 방식 {'서버' if args.server else '직접'}")

    # 2) 직접 방식이면 분류기 준비
    classifier = None
    doc_type_settings = doc_type_module.merge_doc_type_settings(None)
    if not args.server:
        from src.classifier.taxonomy_classifier import TaxonomyClassifier
        classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url=args.vlm_url,
                                        settings=doc_type_module.classifier_settings_for(taxonomy_settings={}, doc_type_settings=doc_type_settings))

    # 3) 표본마다 판정
    os.makedirs(args.out, exist_ok=True)
    records:list = []
    start_time = time.time()
    rows_path = os.path.join(args.out, "rows.jsonl")
    with open(rows_path, "w", encoding="utf-8") as rows_file:
        for index, sample in enumerate(samples):
            if args.server:
                doc_type = judge_by_server(server_url=args.server, file_path=sample["path"], api_key=args.api_key)
            else:
                doc_type = judge_directly(classifier=classifier, doc_type_settings=doc_type_settings, file_path=sample["path"])
            record = {"answer": sample["answer"], "synthetic": sample["synthetic"], "boundary": sample["boundary"], "doc_type": doc_type}
            records.append(record)
            # 파일 이름 · 본문은 적지 않음 (정답 · 예측 · 확률 · 시간만)
            row = {"no": index + 1, "answer": sample["answer"], "synthetic": sample["synthetic"], "boundary": sample["boundary"],
                   "status": doc_type.get("status"), "id": doc_type.get("id"), "group_id": doc_type.get("group_id"),
                   "prob": doc_type.get("prob"), "second": doc_type.get("second"), "elapsed_sec": doc_type.get("elapsed_sec")}
            rows_file.write(json.dumps(row, ensure_ascii=False) + "\n")
            if (index + 1) % 20 == 0:
                print(f"\t{index + 1}/{len(samples)} 건 ({time.time() - start_time:.0f}초)")

    # 4) 요약
    report = summarize(records=records, taxonomy=taxonomy)
    report["wall_sec"] = round(time.time() - start_time, 2)
    report["pack_version"] = taxonomy.version
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as summary_file:
        json.dump(report, summary_file, ensure_ascii=False, indent=2)
    print_summary(report)


if __name__ == "__main__":
    main()
