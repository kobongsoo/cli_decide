#----------------------------------------------------------------------
# 세부기준 초안 채점 (MD-030 FR-010, SC-001 ~ SC-003) — 서버 · 모델 없이 돈다
# - 실행 : cd moai_decide && .venv/bin/python tools/criteria_draft_eval.py --draft config/agency_criteria/seoul_draft.draft.yaml \
#            --review data/criteria_draft/seoul_draft_review.csv --source <원문> --gold tests/samples/criteria_draft/seoul_rows_gold.jsonl \
#            --reference config/agency_criteria/seoul.yaml --out <폴더>
# - 정답 한 줄 : {"page": 3, "target": "대상 정보 앞부분", "numbers": [5, 6]}  (정답이 있는 쪽은 그 쪽의 모든 행이 들어 있어야 함)
#----------------------------------------------------------------------

import argparse
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.policy.criteria_draft import writer                                                    # noqa: E402
from src.policy.criteria_draft.group import bigrams                                             # noqa: E402
from src.policy.criteria_draft.segment import is_quote_in_source, squeeze                       # noqa: E402

MATCH_RATIO:float = 0.6      # 짧은 쪽 글의 두 글자 묶음 중 이만큼 겹치면 같은 내용으로 봄


#------------------------------------------------------------------
# short 글이 long 글 안에 얼마나 들어 있는지 (0~1)
#------------------------------------------------------------------
def contained_ratio(short:str, long:str) -> float:
    short_set = bigrams(short)
    return len(short_set & bigrams(long)) / len(short_set)


#------------------------------------------------------------------
# 채점
# -in : draft:dict = 초안 YAML, review_rows:list = 검토표, gold_rows:list, reference_items:dict = 손작업본 ITEMS, doc:dict = 원문 파서 결과
# -out: summary:dict
#------------------------------------------------------------------
def score(draft:dict, review_rows:list, gold_rows:list, reference_items:dict, doc:dict) -> dict:
    # 1) 검토표의 원문 행 (두 호에 걸쳐 두 줄인 행은 하나로)
    found_rows:dict = {}
    for row in review_rows:
        if row["kind"] == "row":
            found_rows[row["cid"]] = {"page": writer._to_int(row["page"]), "target": row["target_text"], "method": row["method"],
                                      "numbers": sorted(int(number) for number in row["numbers"].split())}

    # 2) 호 배정 정확도 : 같은 쪽에서 가장 비슷한 행과 견줌 (한 행은 한 번만 씀)
    correct, wrong, missing = 0, [], []
    used:set = set()
    for gold in gold_rows:
        best_cid, best_ratio = "", 0.0
        for cid, row in found_rows.items():
            if cid in used or row["page"] != gold["page"]:
                continue
            is_same = squeeze(row["target"]) == squeeze(gold["target"])
            # 정답 글이 행에 들어 있는 정도 + (비슷한 행이 여럿일 때 가르는) 행 앞부분이 정답에 들어 있는 정도
            ratio = 2.0 if is_same else contained_ratio(gold["target"], row["target"]) + 0.1 * contained_ratio(row["target"][:len(gold["target"])], gold["target"])
            if ratio > best_ratio:
                best_cid, best_ratio = cid, ratio
        if best_ratio < MATCH_RATIO:
            missing.append(gold)
            continue
        used.add(best_cid)
        if found_rows[best_cid]["numbers"] == sorted(gold["numbers"]):
            correct += 1
        else:
            wrong.append({"page": gold["page"], "target": gold["target"][:40], "gold": gold["numbers"],
                          "found": found_rows[best_cid]["numbers"], "method": found_rows[best_cid]["method"]})
    gold_pages = {gold["page"] for gold in gold_rows}
    # 정답이 있는 쪽인데 어느 정답과도 짝이 안 된 행 (잘못 나뉘었거나 정답에 없는 행)
    extra = [cid for cid, row in found_rows.items() if cid not in used and row["page"] in gold_pages]

    # 3) 근거 : 인용이 원문 그 자리에 있는가
    span_total, span_valid, unsupported, item_total = 0, 0, 0, 0
    for entries in (draft.get("ITEMS") or {}).values():
        for entry in entries:
            item_total += 1
            valid_here = 0
            spans = entry.get("SOURCE_SPAN") or []
            for span in spans:
                span_total += 1
                if is_quote_in_source(doc=doc, block=span["block"], row=span.get("row"), quote=span["quote"]):
                    span_valid += 1
                    valid_here += 1
            if not spans or valid_here < len(spans):
                unsupported += 1

    # 4) 손작업본 예시 재현율 : 같은 호로 배정된 원문 행에 그 예시 내용이 있는가
    example_total, example_found, missed_examples = 0, 0, []
    for number, entries in (reference_items or {}).items():
        row_texts = [row["target"] for row in found_rows.values() if int(number) in row["numbers"]]
        for entry in entries:
            for example in entry.get("EXAMPLES") or []:
                example_total += 1
                if any(contained_ratio(example, text) >= MATCH_RATIO for text in row_texts):
                    example_found += 1
                else:
                    missed_examples.append(f"{entry['ID']} {example}")

    return {
        "gold_rows": len(gold_rows), "assign_acc": round(correct / len(gold_rows), 4) if gold_rows else None,
        "wrong_rows": len(wrong), "missing_rows": len(missing), "extra_rows": len(extra),
        "items": item_total, "unsupported_items": unsupported, "spans": span_total,
        "span_valid_rate": round(span_valid / span_total, 4) if span_total else None,
        "reference_examples": example_total, "example_recall": round(example_found / example_total, 4) if example_total else None,
        "wrong": wrong, "missing": missing, "extra": [found_rows[cid]["target"][:60] for cid in extra], "missed_examples": missed_examples,
    }


def main():
    parser = argparse.ArgumentParser(description="MD-030 세부기준 초안 채점")
    parser.add_argument("--draft", required=True)
    parser.add_argument("--review", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--gold", default="")
    parser.add_argument("--reference", default="")
    parser.add_argument("--out", required=True)
    arguments = parser.parse_args()

    from tools.criteria_draft import load_settings, read_document
    gold_rows:list = []
    if arguments.gold:
        with open(arguments.gold, encoding="utf-8") as gold_file:
            gold_rows = [json.loads(line) for line in gold_file if line.strip()]
    reference_items = writer.read_draft(arguments.reference)["ITEMS"] if arguments.reference else {}
    summary = score(draft=writer.read_draft(arguments.draft), review_rows=writer.read_review(arguments.review), gold_rows=gold_rows,
                    reference_items=reference_items, doc=read_document(arguments.source, load_settings()))
    os.makedirs(arguments.out, exist_ok=True)
    with open(os.path.join(arguments.out, "summary.json"), "w", encoding="utf-8") as summary_file:
        json.dump(summary, summary_file, ensure_ascii=False, indent=2)
    for key, value in summary.items():
        if not isinstance(value, list):
            print(f"*{key}: {value}")


if __name__ == "__main__":
    main()
