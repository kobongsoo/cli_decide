#----------------------------------------------------------------------
# 트리아지 문턱 보정 스크립트 (MD-003 T010)
# - 설치 : 없음 (collect 는 서버와 같은 패키지 · LLM 서버 8082 필요)
# - 실행 :
#   1) 평가셋 확률 모으기 (Decide C/S/O 시험지 → 문서마다 정답 · 확률 한 줄)
#      cd moai_decide && /usr/bin/python3 tools/triage_calibrate.py collect \
#          /Volumes/데이터/project/Decide/finetune/cso/data/eval.jsonl data/triage_eval_docs.jsonl
#   2) 문턱 조합별 표 (여러 결과 파일을 합쳐 계산)
#      /usr/bin/python3 tools/triage_calibrate.py grid data/triage_eval_docs.jsonl \
#          /Volumes/데이터/dataset/캐드/평가_20261215/all84_eval.jsonl --out /tmp/triage_grid.md
# - 출처 : cli_decide/specs/MD-003-triage-review/plan.md (위험과 대책), spec.md SC-001 · SC-001a
#----------------------------------------------------------------------
# 결과 파일 한 줄 형식 (CAD 평가 jsonl 과 같은 키) :
#   {"file": "…", "truth": "critical", "label": "secure", "probs": {"critical":…, "secure":…, "open":…}, "error": ""}
# 고르는 순서 (plan 의 위험과 대책) :
#   1) C 놓침률(실제 C 가 S·O 로 자동 확정된 비율) ≤ 1%  (SC-001a, 가장 먼저)
#   2) 자동 확정 집합의 오분류율 ≤ 2% 이고 검토 비율(표본 제외) ≤ 25%  (SC-001)
#   3) 그중 검토 비율이 가장 낮은 조합
#----------------------------------------------------------------------

import argparse
import json
import os
import sys
import time

# 스크립트를 moai_decide 폴더 밖에서 불러도 src 를 찾도록 (moai_decide 를 경로에 넣음)
SERVER_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SERVER_ROOT)

from src.server.triage import decide_review_status, REVIEW_AUTO_CONFIRMED, LABEL_TO_CODE

# 전역 변수들 선언
#----------------------------------------------------------------------
# 시험할 문턱 값들 (조합 수 = 6 × 4 × 6 × 5 = 720)
GRID_AUTO_CONFIRM = [0.6, 0.7, 0.8, 0.9, 0.95, 0.99]
GRID_MIN_MARGIN = [0.0, 0.1, 0.2, 0.3]
GRID_C_RISK = [0.005, 0.01, 0.02, 0.05, 0.1, 0.2]
GRID_S_RISK = [0.05, 0.1, 0.2, 0.3, 0.5]

# 성공 기준
MAX_C_MISS_RATE = 0.01         # SC-001a : C 놓침 ≤ 1%
MAX_AUTO_ERROR_RATE = 0.02     # SC-001 : 자동 확정 오분류 ≤ 2%
MAX_REVIEW_RATE = 0.25         # SC-001 : 검토 비율 ≤ 25%

# 기본 설정 (settings.yaml 의 초기값) — 표에 늘 함께 보임
DEFAULT_COMBO = {"AUTO_CONFIRM_THRESHOLD": 0.9, "MIN_MARGIN": 0.2, "C_RISK_THRESHOLD": 0.1, "S_RISK_THRESHOLD": 0.2}

DOC_MAX_CHARS = 1500           # 서버 LIMITS.MAX_DOC_CHARS 와 같게 앞부분만 LLM 에 넣음


#------------------------------------------------------------------
# Decide 시험지(eval.jsonl)를 서버와 같은 LLM 분류기로 돌려 정답 · 확률을 모은다.
# -in : eval_path:str = '…/finetune/cso/data/eval.jsonl' (state=본문, answer=정답 등급 이름)
# -in : out_path:str = 'data/triage_eval_docs.jsonl'
# -out: count:int = 쓴 줄 수
#------------------------------------------------------------------
def collect_decide(eval_path:str, out_path:str) -> int:
    assert os.path.exists(eval_path), f'eval_path is not found: {eval_path}'

    # 서버와 같은 설정 · 정책 · 분류기 (늦게 불러와 grid 만 쓸 때는 필요 없게)
    import yaml
    from src.classifier.llm_classifier import LlmClassifier
    from src.policy.policy_loader import load_policy

    settings_path = os.path.join(SERVER_ROOT, "config", "settings.yaml")
    with open(settings_path, "r", encoding="utf-8") as settings_file:
        settings = yaml.safe_load(settings_file)
    policy_path = os.path.join(SERVER_ROOT, settings["POLICY"]["PATH"])
    policy, error = load_policy(policy_path)
    assert error == 0, f'policy load failed: {error}'

    classifier = LlmClassifier(
        policy=policy,
        base_url=settings["MODELS"]["LLM_BASE_URL"],
        model=settings["MODELS"].get("LLM_MODEL") or None,
        bias=float(settings["CLASSIFIER"].get("BIAS", 10.0)),
        top_logprobs=int(settings["CLASSIFIER"].get("TOP_LOGPROBS", 11)),
    )

    # 시험지 읽기
    eval_rows:list = []
    with open(eval_path, "r", encoding="utf-8") as eval_file:
        for line in eval_file:
            if line.strip():
                eval_rows.append(json.loads(line))

    start_time = time.time()
    written:int = 0
    with open(out_path, "w", encoding="utf-8") as out_file:
        for index, eval_row in enumerate(eval_rows):
            text = eval_row["state"][:DOC_MAX_CHARS]
            result, error = classifier.classify(text)

            out_row = {"file": eval_row["id"], "truth": eval_row["answer"], "label": result.get("grade", ""),
                       "probs": result.get("probs", {}), "error": "" if error == 0 else f"code={error}",
                       "hard": eval_row.get("hard", False)}
            out_file.write(json.dumps(out_row, ensure_ascii=False) + "\n")
            out_file.flush()
            written += 1

            if (index + 1) % 50 == 0:
                elapsed_time = "{:.1f}".format(time.time() - start_time)
                print(f"*collect : {index + 1}/{len(eval_rows)} ({elapsed_time}초)", flush=True)

    return written


#------------------------------------------------------------------
# 등급 표기를 코드로 : 'critical' · 'C' → 'C' (평가 파일마다 표기가 달라서)
#------------------------------------------------------------------
def to_grade_code(value) -> str:
    if not isinstance(value, str):
        return None
    if value in LABEL_TO_CODE:
        return LABEL_TO_CODE[value]
    if value.upper() in ["C", "S", "O"]:
        return value.upper()
    return None


#------------------------------------------------------------------
# 결과 파일 여러 개를 읽어 쓸 수 있는 줄(정답 · 확률 · 판정 있음, 오류 없음)만 모은다.
# -in : paths:list = ['data/triage_eval_docs.jsonl', '…/all84_eval.jsonl']
# -option : mode:str = CAD 평가처럼 'mode' 키가 있는 줄은 이 모드만 씀 (default='combined' = 서버 기본 VLM_MODE)
# -out: rows:list = [{"source":파일이름, "truth":"C", "pred":"S", "probs":{…}}, …]
#------------------------------------------------------------------
def load_results(paths:list, mode:str="combined") -> list:
    rows:list = []
    for path in paths:
        source_name = os.path.basename(path)
        with open(path, "r", encoding="utf-8") as result_file:
            for line in result_file:
                if not line.strip():
                    continue
                raw_row = json.loads(line)

                # 모드가 있는 줄(CAD 비교 평가)은 서버 기본 모드만 — 같은 파일을 두 번 세지 않게
                if mode and "mode" in raw_row and raw_row["mode"] != mode:
                    continue

                # 오류 · 정답 없음 · 판정 없음은 건너뜀
                if raw_row.get("error"):
                    continue
                truth_code = to_grade_code(raw_row.get("truth", ""))
                pred_code = to_grade_code(raw_row.get("label", ""))
                if truth_code is None or pred_code is None or not raw_row.get("probs"):
                    continue

                rows.append({"source": source_name, "id": raw_row.get("file", ""),
                             "truth": truth_code, "pred": pred_code, "probs": raw_row["probs"]})
    return rows


#------------------------------------------------------------------
# 문턱 한 조합으로 전체를 판정해 지표를 낸다. (표본 점검은 끔 — SC-001 은 표본 제외)
# -in : rows:list = load_results() 결과
# -in : combo:dict = {"AUTO_CONFIRM_THRESHOLD":0.9, "MIN_MARGIN":0.2, "C_RISK_THRESHOLD":0.1, "S_RISK_THRESHOLD":0.2}
# -out: metrics:dict = 검토 비율 · 자동 확정 오분류율 · C 놓침률 · 건수
#------------------------------------------------------------------
def evaluate_combo(rows:list, combo:dict) -> dict:
    triage_settings = dict(combo)
    triage_settings["SAMPLE_RATE"] = 0.0     # 표본은 따로 셈
    triage_settings["SAMPLE_RATES"] = {}

    review_count:int = 0
    auto_count:int = 0
    auto_error_count:int = 0
    truth_c_count:int = 0
    c_missed_count:int = 0          # 실제 C 인데 S·O 로 자동 확정
    reviewed_wrong_count:int = 0    # 검토로 간 것 중 실제로 틀린 것 (검토가 잡아낸 오분류)

    for row_index, row in enumerate(rows):
        review = decide_review_status(code=row["pred"], probs=row["probs"],
                                      request_id=f"calib-{row_index}", triage_settings=triage_settings)
        is_wrong = row["pred"] != row["truth"]
        is_auto = review["review_status"] == REVIEW_AUTO_CONFIRMED

        if row["truth"] == "C":
            truth_c_count += 1

        if is_auto:
            auto_count += 1
            if is_wrong:
                auto_error_count += 1
            if row["truth"] == "C" and row["pred"] != "C":
                c_missed_count += 1
        else:
            review_count += 1
            if is_wrong:
                reviewed_wrong_count += 1

    total = len(rows)
    metrics = dict(combo)
    metrics["total"] = total
    metrics["review_rate"] = review_count / total if total else 0.0
    metrics["auto_error_rate"] = auto_error_count / auto_count if auto_count else 0.0
    metrics["c_miss_rate"] = c_missed_count / truth_c_count if truth_c_count else 0.0
    metrics["review_count"] = review_count
    metrics["auto_error_count"] = auto_error_count
    metrics["c_missed_count"] = c_missed_count
    metrics["truth_c_count"] = truth_c_count
    metrics["reviewed_wrong_count"] = reviewed_wrong_count
    return metrics


#------------------------------------------------------------------
# 모든 조합을 계산하고 기준대로 하나를 고른다.
# -in : rows:list = load_results() 결과
# -out: all_metrics:list = 조합별 지표
# -out: chosen:dict|None = 기준을 만족하는 조합 중 검토 비율이 가장 낮은 것 (같으면 문턱이 보수적인 쪽)
#------------------------------------------------------------------
def run_grid(rows:list):
    all_metrics:list = []
    for auto_confirm in GRID_AUTO_CONFIRM:
        for min_margin in GRID_MIN_MARGIN:
            for c_risk in GRID_C_RISK:
                for s_risk in GRID_S_RISK:
                    combo = {"AUTO_CONFIRM_THRESHOLD": auto_confirm, "MIN_MARGIN": min_margin,
                             "C_RISK_THRESHOLD": c_risk, "S_RISK_THRESHOLD": s_risk}
                    all_metrics.append(evaluate_combo(rows=rows, combo=combo))

    # 기준 통과 조합
    passing:list = []
    for metrics in all_metrics:
        meets_c_miss = metrics["c_miss_rate"] <= MAX_C_MISS_RATE
        meets_auto_error = metrics["auto_error_rate"] <= MAX_AUTO_ERROR_RATE
        meets_review = metrics["review_rate"] <= MAX_REVIEW_RATE
        if meets_c_miss and meets_auto_error and meets_review:
            passing.append(metrics)

    chosen = None
    if passing:
        # 검토 비율 낮은 순 → 같으면 C 문턱이 낮은(보수적인) 순 → 자동 확정 문턱이 높은 순
        def sort_key(metrics:dict):
            return (metrics["review_rate"], metrics["C_RISK_THRESHOLD"], -metrics["AUTO_CONFIRM_THRESHOLD"],
                    -metrics["MIN_MARGIN"], metrics["S_RISK_THRESHOLD"])
        passing.sort(key=sort_key)
        chosen = passing[0]
    return all_metrics, chosen, passing


#------------------------------------------------------------------
# 지표 한 줄을 마크다운 표 줄로
#------------------------------------------------------------------
def metrics_line(metrics:dict, note:str="") -> str:
    return (f"| {metrics['AUTO_CONFIRM_THRESHOLD']} | {metrics['MIN_MARGIN']} | {metrics['C_RISK_THRESHOLD']} | "
            f"{metrics['S_RISK_THRESHOLD']} | {metrics['review_rate'] * 100:.1f}% ({metrics['review_count']}) | "
            f"{metrics['auto_error_rate'] * 100:.2f}% ({metrics['auto_error_count']}) | "
            f"{metrics['c_miss_rate'] * 100:.2f}% ({metrics['c_missed_count']}/{metrics['truth_c_count']}) | "
            f"{metrics['reviewed_wrong_count']} | {note} |")


#------------------------------------------------------------------
# 표 전체를 마크다운으로 만든다.
#------------------------------------------------------------------
def build_report(rows:list, all_metrics:list, chosen, passing:list) -> str:
    lines:list = []
    header = ("| AUTO_CONFIRM | MIN_MARGIN | C_RISK | S_RISK | 검토 비율 | 자동 확정 오분류 | C 놓침 | 검토가 잡은 오분류 | 비고 |\n"
              "|---|---|---|---|---|---|---|---|---|")

    # 데이터 요약
    sources:dict = {}
    wrong_count:int = 0
    for row in rows:
        sources[row["source"]] = sources.get(row["source"], 0) + 1
        if row["pred"] != row["truth"]:
            wrong_count += 1
    lines.append(f"데이터 {len(rows)}건 (" + ", ".join(f"{name} {count}" for name, count in sources.items())
                 + f"), 판정 오분류 {wrong_count}건")
    lines.append("")

    # 기본값 · 고른 값
    default_metrics = evaluate_combo(rows=rows, combo=DEFAULT_COMBO)
    lines.append(header)
    lines.append(metrics_line(default_metrics, note="기본값"))
    if chosen is not None:
        lines.append(metrics_line(chosen, note="**선택**"))
    lines.append("")
    lines.append(f"기준 통과 조합 {len(passing)}/{len(all_metrics)}개")
    lines.append("")

    # C_RISK 별 (나머지는 기본값) — C 놓침과 검토 비율의 맞교환
    lines.append("C_RISK_THRESHOLD 만 바꿈 (나머지 기본값):")
    lines.append("")
    lines.append(header)
    for c_risk in GRID_C_RISK:
        combo = dict(DEFAULT_COMBO)
        combo["C_RISK_THRESHOLD"] = c_risk
        lines.append(metrics_line(evaluate_combo(rows=rows, combo=combo)))
    lines.append("")

    # AUTO_CONFIRM 별
    lines.append("AUTO_CONFIRM_THRESHOLD 만 바꿈 (나머지 기본값):")
    lines.append("")
    lines.append(header)
    for auto_confirm in GRID_AUTO_CONFIRM:
        combo = dict(DEFAULT_COMBO)
        combo["AUTO_CONFIRM_THRESHOLD"] = auto_confirm
        lines.append(metrics_line(evaluate_combo(rows=rows, combo=combo)))
    lines.append("")

    # 통과 조합 상위 10
    lines.append("기준 통과 조합 (검토 비율 낮은 순 10개):")
    lines.append("")
    lines.append(header)
    for metrics in passing[:10]:
        lines.append(metrics_line(metrics))
    return "\n".join(lines)


#------------------------------------------------------------------
# 명령줄 진입점
#------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="트리아지 문턱 보정 (MD-003)")
    sub_parsers = parser.add_subparsers(dest="command", required=True)

    collect_parser = sub_parsers.add_parser("collect", help="Decide 시험지로 정답 · 확률 모으기")
    collect_parser.add_argument("eval_path")
    collect_parser.add_argument("out_path")

    grid_parser = sub_parsers.add_parser("grid", help="문턱 조합별 표")
    grid_parser.add_argument("paths", nargs="+")
    grid_parser.add_argument("--out", default="", help="마크다운 표를 쓸 파일 (없으면 화면에만)")
    grid_parser.add_argument("--mode", default="combined", help="CAD 평가 파일의 mode (빈 값이면 전부)")

    args = parser.parse_args()

    if args.command == "collect":
        start_time = time.time()
        count = collect_decide(eval_path=args.eval_path, out_path=args.out_path)
        elapsed_time = "{:.1f}".format(time.time() - start_time)
        print(f"*collect 끝 : {count}줄 → {args.out_path} ({elapsed_time}초)")
        return

    rows = load_results(paths=args.paths, mode=args.mode)
    assert rows, f'no usable rows'
    all_metrics, chosen, passing = run_grid(rows=rows)
    report = build_report(rows=rows, all_metrics=all_metrics, chosen=chosen, passing=passing)
    print(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as out_file:
            out_file.write(report + "\n")


if __name__ == "__main__":
    main()
