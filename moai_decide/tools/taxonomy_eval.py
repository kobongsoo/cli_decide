#----------------------------------------------------------------------
# 택소노미 분류 정답지 평가 (MD-004 T013 · T016)
# - 설치 : pip install openpyxl PyYAML (requirements-dev.txt)
# - 실행 : cd moai_decide
#          python3 tools/taxonomy_eval.py --taxonomy <내보내기 JSON> --golden <정답지 xlsx> \
#                  --synonyms-dir <유의어 폴더> --out <결과 폴더(저장소 밖)> [--limit 20] [--permutations 2,1]
#          python3 tools/taxonomy_eval.py robust --samples-dir <samples 폴더> --out <결과 폴더>   (업종 8종 견고성)
# - 출처 : cli_decide/specs/MD-004-taxonomy-classify-poc (SC-001 ~ SC-006)
#----------------------------------------------------------------------
# 주의 (스펙 데이터 보안) :
#   => 분류체계 · 정답지는 고객 실데이터다. 경로로만 읽고 cli_decide 저장소에 복사하지 않는다.
#   => --out 은 저장소 밖 폴더를 쓴다. 행별 결과(rows.jsonl)에는 no · dc_id · 확률 · 지연만 적고 파일 이름 · 본문은 적지 않는다.
#   => --dump-prompts 는 본문이 들어간 프롬프트를 쓰므로 반드시 저장소 밖 경로에.
#
# 정답지 칸 (시트 '평가셋') :
#   no, 파일명, 첫 줄, 앞부분 발췌(300자), 정답1_dc_id, 정답2_dc_id, 판정(정답있음|분류대상아님|체계에없음|판단불가), ref_현행엔진('DC_a;DC_b')
#   => 원문 폴더가 없으면(T018) 파일명 · 첫 줄 · 발췌만으로 판정한다. --docs-root 를 주면 ref_상대경로로 원문을 읽는다.
#
# 세 방식 비교 :
#   rule     = ref_현행엔진 (MpowerClassify 규칙 엔진) 첫 dc_id, 없으면 무판정(unassigned)
#   vlm      = 이 PoC 의 단계별 VLM 판정
#   rule+vlm = 규칙이 정했으면 규칙, 못 정했으면 VLM (TAXONOMY.MODE=fallback 과 같음)
#
# 지표 (판정=정답있음 문서) :
#   top-1   = 예측 dc_id 가 정답1 · 정답2 중 하나
#   top-2   = 예측 또는 2위가 정답 중 하나 (rule 은 ref 의 두 번째 dc_id 를 2위로 봄)
#   최상위   = 예측의 최상위 조상이 정답의 최상위 조상과 같음
#   경로     = 예측이 정답과 같거나 정답의 조상 (덜 구체적이지만 틀리지 않음)
#   오버림   = 정답이 있는데 unassigned 로 낸 비율
# 지표 (판정=분류대상아님 · 체계에없음) : unassigned 재현율 = unassigned 로 낸 비율
#----------------------------------------------------------------------

import argparse
import glob
import json
import os
import sys
import time

# 저장소 루트(moai_decide)를 import 경로에 넣음 (tools/ 에서 실행해도 src 를 찾게)
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.policy.taxonomy_describe import prepare_taxonomy                 # noqa: E402
from src.classifier.taxonomy_classifier import TaxonomyClassifier, NONE_ID  # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
SHEET_NAME = "평가셋"
VERDICT_HAS_ANSWER = "정답있음"
VERDICTS_UNASSIGNED = ["분류대상아님", "체계에없음"]     # 정답이 unassigned 인 판정
METHODS = ["rule", "vlm", "rule+vlm"]
DEFAULT_VLM_URL = "http://localhost:8085"


#------------------------------------------------------------------
# 정답지 xlsx 를 읽는다.
# -in : path:str = 정답지 파일
# -out: rows:list = [{no, file_name, first_line, excerpt, answers:[dc_id…], verdict, rule:[dc_id…], rel_path}]
#------------------------------------------------------------------
def load_golden(path:str) -> list:
    import warnings
    import openpyxl  # pip install openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")   # 'Data Validation extension is not supported' 경고 (무해)
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet = workbook[SHEET_NAME]

    sheet_rows = sheet.iter_rows(values_only=True)
    header = [str(cell or "").strip() for cell in next(sheet_rows)]

    def cell(values, column_name:str):
        if column_name not in header:
            return None
        return values[header.index(column_name)]

    rows:list = []
    for values in sheet_rows:
        if cell(values, "no") is None:
            continue
        answers:list = []
        for column_name in ["정답1_dc_id", "정답2_dc_id"]:
            answer = str(cell(values, column_name) or "").strip()
            if answer:
                answers.append(answer)
        rule_text = str(cell(values, "ref_현행엔진") or "").strip()
        rule_ids:list = []
        for rule_id in rule_text.split(";"):
            if rule_id.strip():
                rule_ids.append(rule_id.strip())
        rows.append({
            "no": cell(values, "no"),
            "file_name": str(cell(values, "파일명") or ""),
            "first_line": str(cell(values, "첫 줄") or ""),
            "excerpt": str(cell(values, "앞부분 발췌(300자)") or ""),
            "answers": answers,
            "verdict": str(cell(values, "판정") or "").strip(),
            "rule": rule_ids,
            "rel_path": str(cell(values, "ref_상대경로") or ""),
        })
    workbook.close()
    return rows


#------------------------------------------------------------------
# 원문 폴더가 있으면 원문 글을 읽는다. (없으면 '')
#   => 문서 파서는 서버 것을 그대로 씀 (C/S/O 와 같은 추출)
#------------------------------------------------------------------
def read_original(docs_root:str, rel_path:str, max_chars:int) -> str:
    if not docs_root or not rel_path:
        return ""
    full_path = os.path.join(docs_root, rel_path)
    if not os.path.exists(full_path):
        return ""
    try:
        # 서버와 같은 파서 · 추출 (C/S/O 판정과 같은 글)
        from src.extractor.doc_parser import parse_document
        from src.extractor.text_extractor import extract_text
        if full_path.lower().endswith((".txt", ".md", ".csv")):
            with open(full_path, encoding="utf-8", errors="ignore") as text_file:
                return text_file.read()[:max_chars]
        doc, parse_error = parse_document(full_path)
        if parse_error != 0:
            return ""
        text, _stats = extract_text(doc, max_chars=max_chars, max_pages=5)
    except Exception as e:
        print(f"[warn]원문 읽기 실패 no={rel_path} => {e}")
        return ""
    return str(text)[:max_chars]


#------------------------------------------------------------------
# 한 방식의 예측 하나를 정답과 비교한다.
# -in : taxonomy, predicted:str|None, second:str|None, row:dict
# -out: marks:dict = {top1, top2, root, path, unassigned}
#------------------------------------------------------------------
def mark(taxonomy, predicted, second, row:dict) -> dict:
    marks = {"top1": False, "top2": False, "root": False, "path": False, "unassigned": predicted is None}
    answers = [answer for answer in row["answers"] if answer in taxonomy.nodes]   # 체계에 있는 정답만
    if predicted is None or predicted not in taxonomy.nodes:
        return marks

    marks["top1"] = predicted in answers
    marks["top2"] = marks["top1"] or (second is not None and second in answers)
    for answer in answers:
        if taxonomy.root_of(answer) == taxonomy.root_of(predicted):
            marks["root"] = True
        if taxonomy.is_same_or_descendant(dc_id=answer, ancestor_id=predicted):
            marks["path"] = True
    return marks


#------------------------------------------------------------------
# 행별 결과를 모아 방식별 지표를 낸다.
# -out: summary:dict = {method: {n_answer, top1, top2, root, path, overdrop, n_unassigned_gold, unassigned_recall, …}}
#------------------------------------------------------------------
def summarize(records:list, taxonomy) -> dict:
    summary:dict = {}
    for method in METHODS:
        answer_records = [record for record in records if record["verdict"] == VERDICT_HAS_ANSWER]
        unassigned_gold = [record for record in records if record["verdict"] in VERDICTS_UNASSIGNED]

        counts = {"top1": 0, "top2": 0, "root": 0, "path": 0, "overdrop": 0}
        for record in answer_records:
            method_marks = record["marks"][method]
            for key in ["top1", "top2", "root", "path"]:
                if method_marks[key]:
                    counts[key] += 1
            if method_marks["unassigned"]:
                counts["overdrop"] += 1

        unassigned_hits:int = 0
        for record in unassigned_gold:
            if record["marks"][method]["unassigned"]:
                unassigned_hits += 1

        # 판정 정밀도 (SC-002) : 무엇이든 판정을 낸 것(정답있음 + 정답이 unassigned 인 문서) 중 맞은 비율
        #   => 정답이 unassigned 인 문서에 분류를 내면 틀린 판정
        assigned_count:int = 0
        for record in answer_records + unassigned_gold:
            if not record["marks"][method]["unassigned"]:
                assigned_count += 1

        answer_count = len(answer_records) or 1
        summary[method] = {
            "precision": round(counts["top1"] / (assigned_count or 1), 4),
            "assigned": assigned_count,
            "n_answer": len(answer_records),
            "top1": round(counts["top1"] / answer_count, 4),
            "top2": round(counts["top2"] / answer_count, 4),
            "root": round(counts["root"] / answer_count, 4),
            "path": round(counts["path"] / answer_count, 4),
            "overdrop": round(counts["overdrop"] / answer_count, 4),
            "counts": counts,
            "n_unassigned_gold": len(unassigned_gold),
            "unassigned_recall": round(unassigned_hits / (len(unassigned_gold) or 1), 4),
            "macro_top1": macro_top1(records=answer_records, method=method, taxonomy=taxonomy),
        }
    return summary


#------------------------------------------------------------------
# dc_id 별 매크로 top-1 (정답1 기준으로 묶음, SC-003 소수 노드 확인용)
#------------------------------------------------------------------
def macro_top1(records:list, method:str, taxonomy) -> float:
    per_id:dict = {}
    for record in records:
        if not record["answers"]:
            continue
        first_answer = record["answers"][0]
        bucket = per_id.setdefault(first_answer, [0, 0])
        bucket[1] += 1
        if record["marks"][method]["top1"]:
            bucket[0] += 1
    if not per_id:
        return 0.0
    rate_sum:float = 0.0
    for hits, total in per_id.values():
        rate_sum += hits / total
    return round(rate_sum / len(per_id), 4)


#------------------------------------------------------------------
# dc_id 별 표 (정답1 기준) : 건수 · 방식별 적중
#------------------------------------------------------------------
def per_node_table(records:list) -> dict:
    table:dict = {}
    for record in records:
        if record["verdict"] != VERDICT_HAS_ANSWER or not record["answers"]:
            continue
        first_answer = record["answers"][0]
        entry = table.setdefault(first_answer, {"n": 0, "rule": 0, "vlm": 0, "rule+vlm": 0})
        entry["n"] += 1
        for method in METHODS:
            if record["marks"][method]["top1"]:
                entry[method] += 1
    return dict(sorted(table.items()))


#------------------------------------------------------------------
# 혼동 (VLM 이 틀린 것 : 정답1 → 예측) 상위
#------------------------------------------------------------------
def confusion_top(records:list, method:str="vlm", limit:int=15) -> list:
    pair_counts:dict = {}
    for record in records:
        if record["verdict"] != VERDICT_HAS_ANSWER or record["marks"][method]["top1"]:
            continue
        predicted = record["pred"][method]["dc_id"] or "unassigned"
        key = f"{record['answers'][0]} → {predicted}"
        pair_counts[key] = pair_counts.get(key, 0) + 1
    ordered = sorted(pair_counts.items(), key=lambda pair: -pair[1])
    return ordered[:limit]


#------------------------------------------------------------------
# 정답지 평가 실행
#------------------------------------------------------------------
def run_golden(args):
    os.makedirs(args.out, exist_ok=True)
    permutations = [int(part) for part in args.permutations.split(",") if part.strip()]   # '2,1' → [2, 1]

    # 1) 분류체계 + 설명
    taxonomy, warnings, error = prepare_taxonomy(path=args.taxonomy, name=args.name, synonyms_dir=args.synonyms_dir,
                                                 industries=args.industry or [], descriptions_path=args.descriptions)
    if taxonomy is None:
        print(f"[error]분류체계 로드 실패 => {error}")
        sys.exit(1)
    for warning in warnings:
        print(f"[warn]{warning}")
    print(f"*분류체계:{taxonomy.summary()}")

    settings = {"PERMUTATIONS_BY_LEVEL": permutations, "MIN_PROB": args.min_prob, "STOP_PROB": args.stop_prob}
    classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url=args.vlm_url, settings=settings)

    # 2) 정답지
    rows = load_golden(args.golden)
    if args.limit:
        rows = rows[:args.limit]
    print(f"*정답지 {len(rows)}행")

    prompt_file = None
    if args.dump_prompts:
        prompt_file = open(args.dump_prompts, "w", encoding="utf-8")

    # 3) 행마다 판정 (이어 하기 : 이미 rows.jsonl 에 있는 no 는 건너뜀)
    rows_path = os.path.join(args.out, "rows.jsonl")
    done_records:dict = {}
    if os.path.exists(rows_path) and not args.fresh:
        with open(rows_path, encoding="utf-8") as rows_file:
            for line in rows_file:
                record = json.loads(line)
                done_records[str(record["no"])] = record

    start_time = time.time()
    with open(rows_path, "a", encoding="utf-8") as rows_file:
        for index, row in enumerate(rows):
            if str(row["no"]) in done_records:
                continue
            text = read_original(docs_root=args.docs_root, rel_path=row["rel_path"], max_chars=classifier.max_text_chars)
            if not text:
                text = row["excerpt"]
            if prompt_file is not None:
                material = classifier.build_material(text=text, file_name=row["file_name"], first_line=row["first_line"])
                prompt_file.write(json.dumps({"no": row["no"], "material": material}, ensure_ascii=False) + "\n")

            result = classifier.classify(text=text, file_name=row["file_name"], first_line=row["first_line"])
            record = {
                "no": row["no"], "verdict": row["verdict"], "answers": row["answers"], "rule": row["rule"],
                "vlm": {"dc_id": result.get("dc_id"), "prob": result.get("prob"),
                        "second": (result.get("second") or {}).get("dc_id"),
                        "unassigned": result.get("unassigned"), "stopped_at_level": result.get("stopped_at_level"),
                        "status": result.get("status"), "calls": result.get("vlm_calls"),
                        "elapsed_sec": result.get("elapsed_sec"),
                        "levels": [{"parent": level["parent"], "chosen": level["chosen"],
                                    "prob": level["probs"][level["chosen"]], "perm_top": level["perm_top"]}
                                   for level in result.get("levels", [])]},
            }
            rows_file.write(json.dumps(record, ensure_ascii=False) + "\n")
            rows_file.flush()
            done_records[str(row["no"])] = record

            if (index + 1) % 25 == 0:
                elapsed = time.time() - start_time
                print(f"*진행 {index + 1}/{len(rows)} ({elapsed:.0f}초)", flush=True)

    if prompt_file is not None:
        prompt_file.close()

    # 4) 채점
    records:list = []
    for row in rows:
        record = done_records[str(row["no"])]
        rule_first = record["rule"][0] if record["rule"] else None
        rule_second = record["rule"][1] if len(record["rule"]) > 1 else None
        vlm_pred = record["vlm"]["dc_id"]
        record["pred"] = {
            "rule": {"dc_id": rule_first, "second": rule_second},
            "vlm": {"dc_id": vlm_pred, "second": record["vlm"]["second"]},
        }
        if rule_first is not None:
            record["pred"]["rule+vlm"] = {"dc_id": rule_first, "second": rule_second or vlm_pred}
        else:
            record["pred"]["rule+vlm"] = {"dc_id": vlm_pred, "second": record["vlm"]["second"]}
        record["marks"] = {}
        for method in METHODS:
            record["marks"][method] = mark(taxonomy=taxonomy, predicted=record["pred"][method]["dc_id"],
                                           second=record["pred"][method]["second"], row=record)
        records.append(record)

    summary = summarize(records=records, taxonomy=taxonomy)
    latency = sorted(record["vlm"]["elapsed_sec"] or 0.0 for record in records)
    calls = [record["vlm"]["calls"] or 0 for record in records]
    position_bias = measure_position_bias(records)
    report = {
        "taxonomy": taxonomy.summary(), "golden_rows": len(records), "permutations": permutations,
        "min_prob": args.min_prob, "stop_prob": args.stop_prob, "summary": summary,
        "latency": {"mean": round(sum(latency) / max(1, len(latency)), 2),
                    "p50": latency[len(latency) // 2] if latency else 0,
                    "p95": latency[int(len(latency) * 0.95)] if latency else 0,
                    "calls_mean": round(sum(calls) / max(1, len(calls)), 2)},
        "per_node": per_node_table(records), "confusion_vlm": confusion_top(records),
        "position_bias": position_bias,
        "stopped": sum(1 for record in records if record["vlm"]["stopped_at_level"] is not None),
        "errors": sum(1 for record in records if record["vlm"]["status"] != "success"),
    }
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as summary_file:
        json.dump(report, summary_file, ensure_ascii=False, indent=2)
    print_summary(report)


#------------------------------------------------------------------
# 위치 편향 (SC-004) : 최상위에서 순서를 바꿔 물었을 때 1위가 달라진 비율
#------------------------------------------------------------------
def measure_position_bias(records:list) -> dict:
    multi:int = 0
    changed:int = 0
    for record in records:
        levels = record["vlm"]["levels"]
        if not levels or len(levels[0]["perm_top"]) < 2:
            continue
        multi += 1
        if len(set(levels[0]["perm_top"])) > 1:
            changed += 1
    return {"docs": multi, "top_changed": changed, "rate": round(changed / multi, 4) if multi else None}


def print_summary(report:dict):
    print("=" * 80)
    print(f"{'방식':10s} {'top-1':>7s} {'top-2':>7s} {'최상위':>7s} {'경로':>7s} {'오버림':>7s} {'unassigned재현':>14s} {'매크로':>7s} {'정밀도':>7s}")
    for method, values in report["summary"].items():
        print(f"{method:10s} {values['top1']:7.3f} {values['top2']:7.3f} {values['root']:7.3f} {values['path']:7.3f} "
              f"{values['overdrop']:7.3f} {values['unassigned_recall']:14.3f} {values['macro_top1']:7.3f} {values['precision']:7.3f}")
    print(f"*지연 {report['latency']} · 멈춤 {report['stopped']} · 오류 {report['errors']} · 위치편향 {report['position_bias']}")
    print("=" * 80)


#------------------------------------------------------------------
# 업종 예시 8종 견고성 (SC-006) : 로드 · 보기 수 · 설명 생성 · 시범 판정 1건
#   => 업종 예시는 가짜 데이터라 경로 · 제목을 보고서에 써도 됨
#------------------------------------------------------------------
def run_robust(args):
    os.makedirs(args.out, exist_ok=True)
    results:list = []
    for path in sorted(glob.glob(os.path.join(args.samples_dir, "doc_classification_export.*.json"))):
        name = os.path.basename(path).split(".")[1]
        industry = [name] if os.path.exists(os.path.join(args.synonyms_dir or "", f"doc_synonyms.{name}.yaml")) else []
        taxonomy, warnings, error = prepare_taxonomy(path=path, name=name, synonyms_dir=args.synonyms_dir,
                                                     industries=industry)
        entry = {"name": name, "ok": taxonomy is not None, "error": error, "warnings": warnings}
        if taxonomy is not None:
            entry["summary"] = taxonomy.summary()
            with_alias:int = 0
            for node in taxonomy.nodes.values():
                if "별칭:" in node.description:
                    with_alias += 1
            entry["nodes_with_alias"] = with_alias
            if not args.no_vlm:
                # 첫 잎 노드의 제목으로 가짜 문서를 만들어 그 노드로 가는지 본다
                leaf_id = first_leaf(taxonomy)
                classifier = TaxonomyClassifier(taxonomy=taxonomy, vlm_base_url=args.vlm_url)
                leaf_title = taxonomy.nodes[leaf_id].title
                result = classifier.classify(text=f"{leaf_title}\n본 문서는 {taxonomy.path_text(leaf_id)} 에 해당하는 {leaf_title} 입니다.",
                                             file_name=f"{leaf_title}.docx")
                entry["probe"] = {"expect": leaf_id, "got": result.get("dc_id"), "prob": result.get("prob"),
                                  "calls": result.get("vlm_calls"), "elapsed_sec": result.get("elapsed_sec")}
        results.append(entry)
        probe = entry.get("probe", {})
        print(f"*{name:14s} ok={entry['ok']} {entry.get('summary', {}).get('max_choices_per_level', '')} "
              f"alias={entry.get('nodes_with_alias', '')} probe={probe.get('expect')}→{probe.get('got')} {error}")
    with open(os.path.join(args.out, "robust.json"), "w", encoding="utf-8") as robust_file:
        json.dump(results, robust_file, ensure_ascii=False, indent=2)


def first_leaf(taxonomy) -> str:
    current_id = None
    while True:
        choices = taxonomy.choices_under(current_id)
        if not choices:
            return current_id
        current_id = choices[0]


#------------------------------------------------------------------
# 명령줄
#------------------------------------------------------------------
def main():
    import warnings
    warnings.filterwarnings("ignore", message="Data Validation extension")   # openpyxl 이 시트를 읽을 때 내는 무해한 경고
    parser = argparse.ArgumentParser(description="MD-004 택소노미 정답지 평가")
    sub = parser.add_subparsers(dest="command")

    robust = sub.add_parser("robust", help="업종 예시 8종 견고성 (SC-006)")
    robust.add_argument("--samples-dir", required=True)
    robust.add_argument("--synonyms-dir", default="")
    robust.add_argument("--vlm-url", default=DEFAULT_VLM_URL)
    robust.add_argument("--no-vlm", action="store_true", help="로드 · 설명만 보고 VLM 시범 판정은 안 함")
    robust.add_argument("--out", required=True)

    parser.add_argument("--taxonomy", help="엠파워 내보내기 JSON (또는 단층 YAML)")
    parser.add_argument("--golden", help="정답지 xlsx")
    parser.add_argument("--name", default="empower")
    parser.add_argument("--synonyms-dir", default="")
    parser.add_argument("--industry", action="append", help="업종 사전 겹 (여러 번 줄 수 있음)")
    parser.add_argument("--vlm-url", default=DEFAULT_VLM_URL)
    parser.add_argument("--permutations", default="2,1", help="단계별 섞기 횟수 (예 '2,1')")
    parser.add_argument("--min-prob", type=float, default=0.35)
    parser.add_argument("--stop-prob", type=float, default=0.5)
    parser.add_argument("--descriptions", default="", help="고객 설명 YAML (dc_id → 설명, 비면 분류체계 옆 <name>.descriptions.yaml)")
    parser.add_argument("--docs-root", default="", help="원문 폴더 (ref_상대경로 기준, 없으면 발췌만)")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dump-prompts", default="", help="판정 자료 글을 jsonl 로 (저장소 밖 경로)")
    parser.add_argument("--fresh", action="store_true", help="rows.jsonl 이어 하기 안 함 (처음부터)")
    parser.add_argument("--out", help="결과 폴더 (저장소 밖)")
    args = parser.parse_args()

    if args.command == "robust":
        run_robust(args)
        return
    if not (args.taxonomy and args.golden and args.out):
        parser.error("--taxonomy · --golden · --out 이 필요합니다.")
    if os.path.abspath(args.out).startswith(os.path.dirname(ROOT_DIR)):
        print("[warn]--out 이 cli_decide 저장소 안입니다. 고객 데이터 결과는 저장소 밖에 두세요.")
    run_golden(args)


if __name__ == "__main__":
    main()
