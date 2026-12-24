#----------------------------------------------------------------------
# 긴 문서 구간 판정 측정 (MD-026 US2) — 구간 크기별 적중 · 오탐 · 판정 수 · 시간을 재고 '끔' 과 견준다
# - 설치 : 서버와 같은 환경 (moai_decide/.venv) — 새 패키지 없음
# - 준비 : .venv/bin/python tests/make_long_doc_samples.py   (평가셋 만들기)
# - 실행 1 (분류기 직접 — LLM 8082 만 있으면 됨, 구간 크기를 한 번에 여러 개) :
#     .venv/bin/python tools/measure_doc_chunks.py --llm-url http://127.0.0.1:8082 --sizes 1500,600,300 --out <결과폴더>
# - 실행 2 (떠 있는 분류 서버로 — 서버마다 DOC_CHUNK 설정이 정해져 있으므로 끔 · 켬 서버 주소를 따로 줌) :
#     .venv/bin/python tools/measure_doc_chunks.py --server-off http://127.0.0.1:9119 --server-on http://127.0.0.1:9120 --out <결과폴더>
#     => 서버가 이 평가셋 폴더를 읽을 수 있어야 함 (SECURITY.ALLOWED_LOCAL_DIRS). 결과는 그 서버의 DB 에도 저장됨
#     => API 키가 있으면 환경변수 MOAI_DECIDE_API_KEY 로 줌
# - 출처 : cli_decide/specs/MD-026-long-doc-chunk-judge (spec SC-001 ~ SC-004, tasks T017 · T018)
#----------------------------------------------------------------------
# 결과 (<out> 폴더, 글 내용은 어디에도 쓰지 않음):
#   results.jsonl : 문서 × 조건마다 한 줄 (등급 · 확률 · 구간 수 · 구간별 등급 · 시간)
#   summary.json  : 표에 쓴 숫자
#   table.md      : 보고서에 옮길 표 (화면에도 같은 내용을 출력)
# 멈췄다 다시 돌리면(--resume) results.jsonl 에 있는 것은 건너뛴다.
#
# 구간 상한(MAX_CHUNKS)은 기본으로 끄고 잰다(--max-chunks 0). 구간마다 등급을 남기므로
# '상한이 40 · 80 이었다면 몇 건을 맞혔을지' 는 --caps 로 다시 재지 않고 계산한다.
#----------------------------------------------------------------------

import argparse
import json
import math
import os
import random
import sys
import time
import urllib.request

# 서버 루트(moai_decide)를 import 경로에 넣음 (tools/ 에서 실행하므로)
SERVER_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, SERVER_ROOT)

from src.classifier import text_chunk_judge                       # noqa: E402
from src.classifier.llm_classifier import LlmClassifier           # noqa: E402
from src.policy.policy_loader import load_policy                  # noqa: E402
from src.server import app as server_app                          # noqa: E402
from src.server.schemas import ClassifyRequest                    # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_DATA_DIR = os.path.join(SERVER_ROOT, "tests", "samples", "long_docs")
GRADE_RANK = {"O": 0, "S": 1, "C": 2}               # 클수록 높은 등급
OFF_NAME = "끔"                                      # 기준 조건 이름
POSITION_NAMES = {"front": "앞(1,500자 안)", "middle": "중간", "rear": "뒤", "appendix": "부록(맨 끝)"}
AFTER_LIMIT_POSITIONS = ["rear", "appendix"]        # SC-001 의 '뒤쪽' 20건
LONG_30_PAGES_CHARS = 30000                         # 30쪽으로 보는 문서의 목표 글자 수 (SC-004)
BOOTSTRAP_COUNT = 5000                              # 95% 구간을 구할 때 다시 뽑는 횟수
PROGRESS_SEC = 60                                   # 이 시간마다 진행 상황 출력
API_KEY_ENV = "MOAI_DECIDE_API_KEY"


#######################################################################################################
# 1) 판정 (직접 · 서버)
#######################################################################################################

#------------------------------------------------------------------
# 평가셋 목록을 읽는다.
# -in : data_dir:str, kinds:list = ['long','short'], limit:int = 종류마다 앞 N건만 (0 = 모두, 시험 삼아 돌릴 때)
# -out: samples:list = manifest 줄 + 'path'
#------------------------------------------------------------------
def load_samples(data_dir:str, kinds:list, limit:int=0) -> list:
    manifest_path = os.path.join(data_dir, "manifest.jsonl")
    assert os.path.exists(manifest_path), f'manifest not found (tests/make_long_doc_samples.py 를 먼저 실행): {manifest_path}'

    samples:list = []
    count_by_kind:dict = {}
    with open(manifest_path, "r", encoding="utf-8") as manifest_file:
        for line in manifest_file:
            if not line.strip():
                continue
            sample = json.loads(line)
            if sample["kind"] not in kinds:
                continue
            count_by_kind[sample["kind"]] = count_by_kind.get(sample["kind"], 0) + 1
            if limit > 0 and count_by_kind[sample["kind"]] > limit:
                continue
            sample["path"] = os.path.join(os.path.abspath(data_dir), sample["file"])
            assert os.path.exists(sample["path"]), f'sample file not found (make_long_doc_samples.py 를 먼저 실행): {sample["path"]}'
            samples.append(sample)
    return samples


#------------------------------------------------------------------
# 서버와 같은 인자로 LLM 분류기를 만든다.
#------------------------------------------------------------------
def build_classifier(settings:dict, llm_url:str) -> LlmClassifier:
    policy, error = load_policy(os.path.join(SERVER_ROOT, settings["POLICY"]["PATH"]))
    assert error == 0, f'policy load failed: {error}'
    classifier_settings = settings.get("CLASSIFIER") or {}
    return LlmClassifier(policy=policy, base_url=llm_url, model=settings["MODELS"].get("LLM_MODEL") or None,
                         bias=float(classifier_settings.get("BIAS", 10.0)),
                         top_logprobs=int(classifier_settings.get("TOP_LOGPROBS", 11)))


#------------------------------------------------------------------
# 문서 하나를 분류기로 직접 판정한다. (서버 _classify_document 와 같은 추출 · 판정 함수)
# -in : chunk_settings:dict = 구간 설정, None 이면 '끔' (앞 1,500자만)
# -out: judged:dict = {'code','probs','document'(끔이면 None)}
#------------------------------------------------------------------
def judge_direct(path:str, settings:dict, classifier, chunk_settings) -> dict:
    request = ClassifyRequest(source_type="document", path=path)
    is_on = chunk_settings is not None
    doc_text, stats, error_code, error_message = server_app._extract_document_text(request=request, settings=settings,
                                                                                    keep_full=is_on)
    assert not error_code, f'extract failed: {path} {error_code} {error_message}'

    if is_on:
        judged, error = text_chunk_judge.judge_document(
            extraction_stats=stats, llm_classifier=classifier, chunk_settings=chunk_settings,
            max_doc_chars=int(settings["LIMITS"]["MAX_DOC_CHARS"]), max_pages=chunk_settings["MAX_PAGES"])
    else:
        judged, error = classifier.classify_with_rationale(doc_text)
    assert error == 0, f'LLM failed: {path} code={error}'
    return {"code": judged["code"], "probs": judged["probs"], "document": judged.get("document")}


#------------------------------------------------------------------
# 문서 하나를 분류 서버(POST /classify)로 판정한다.
#------------------------------------------------------------------
def judge_server(path:str, server_url:str) -> dict:
    headers = {"Content-Type": "application/json"}
    if os.environ.get(API_KEY_ENV):
        headers["X-API-Key"] = os.environ[API_KEY_ENV]
    body = json.dumps({"source_type": "document", "path": path}).encode("utf-8")
    request = urllib.request.Request(server_url.rstrip("/") + "/classify", data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=600) as http_response:
        response = json.loads(http_response.read())
    assert response.get("status") == "success", f'server failed: {path} {response.get("error")}'
    result = response["result"]
    return {"code": result["code"], "probs": result["probs"], "document": result.get("document")}


#------------------------------------------------------------------
# 조건 하나로 모든 문서를 판정한다.
# -in : condition:str = '끔' | '600자'
# -in : judge = 함수(path) → {'code','probs','document'}
# -in : done:dict = {(조건, 문서 id): row} 이미 잰 것 (--resume)
# -in : results_file = 결과를 바로 덧붙일 파일 (중간에 멈춰도 남게)
# -out: rows:list
#------------------------------------------------------------------
def run_condition(condition:str, samples:list, judge, done:dict, results_file) -> list:
    rows:list = []
    start_time = time.time()
    last_report_time = start_time
    for index, sample in enumerate(samples):
        saved_row = done.get((condition, sample["id"]))
        if saved_row is not None:
            rows.append(saved_row)
            continue

        # 1) 판정 · 시간 재기
        judge_start = time.time()
        judged = judge(sample["path"])
        elapsed_sec = time.time() - judge_start

        # 2) 한 줄로 남기기 (글 내용은 넣지 않음)
        document = judged["document"] or {}
        chunk_codes:list = []
        for chunk in document.get("chunks") or []:
            chunk_codes.append(chunk["code"])
        deciding = document.get("deciding_chunk") or {}
        row = {"condition": condition, "id": sample["id"], "kind": sample["kind"], "expected": sample["expected"],
               "position": sample["position"], "target_chars": sample["target_chars"], "chars": sample["chars"],
               "plant_start": sample["plant_start"], "plant_end": sample["plant_end"],
               "code": judged["code"], "probs": judged["probs"],
               "judge_count": document.get("chunk_count", 1), "chunk_total": document.get("chunk_total", 1),
               "chunk_chars": document.get("chunk_chars"), "chunk_codes": "".join(chunk_codes),
               "deciding_start": deciding.get("start"), "deciding_end": deciding.get("end"),
               "stopped_early": bool(document.get("stopped_early")), "truncated": bool(document.get("truncated")),
               "elapsed_sec": round(elapsed_sec, 3)}
        rows.append(row)
        results_file.write(json.dumps(row, ensure_ascii=False) + "\n")
        results_file.flush()

        # 3) 진행 상황
        now = time.time()
        if now - last_report_time >= PROGRESS_SEC:
            last_report_time = now
            print(f"*[{condition}] {index + 1}/{len(samples)}건 · {(now - start_time) / 60:.1f}분 지남", flush=True)
    print(f"*[{condition}] 끝 {len(rows)}건 · {(time.time() - start_time) / 60:.1f}분", flush=True)
    return rows


#######################################################################################################
# 2) 집계
#######################################################################################################

#------------------------------------------------------------------
# 백분위 값 (가까운 순위 방식 — 값이 적어도 실제로 잰 값 하나가 나옴)
# -in : values:list = [0.3, 1.2, …], ratio:float = 0.95
#------------------------------------------------------------------
def percentile(values:list, ratio:float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(len(ordered) * ratio))   # 1부터 세는 순위
    return ordered[rank - 1]


#------------------------------------------------------------------
# 시간 요약 {n, median, p90, p95, max, total} (초)
#------------------------------------------------------------------
def time_summary(rows:list) -> dict:
    seconds:list = []
    for row in rows:
        seconds.append(row["elapsed_sec"])
    return {"n": len(seconds), "median": percentile(seconds, 0.5), "p90": percentile(seconds, 0.9),
            "p95": percentile(seconds, 0.95), "max": max(seconds, default=0.0), "total": round(sum(seconds), 1)}


#------------------------------------------------------------------
# 적중 수를 센다.
# -out: {'n': 문서 수, 'exact': 기대 등급과 같음, 'at_least': 기대 등급 이상(더 높게 본 것도 놓치지는 않은 것)}
#------------------------------------------------------------------
def count_hits(rows:list) -> dict:
    exact = 0
    at_least = 0
    for row in rows:
        if row["code"] == row["expected"]:
            exact += 1
        if GRADE_RANK[row["code"]] >= GRADE_RANK[row["expected"]]:
            at_least += 1
    return {"n": len(rows), "exact": exact, "at_least": at_least}


#------------------------------------------------------------------
# 구간 상한이 cap 이었다면 나왔을 등급 (앞 cap 개 구간 중 최고 등급)
# => 조기 종료는 C 에서만 일어나므로 등급 계산에 영향이 없다. 구간이 없는 조건(끔)은 원래 등급.
#------------------------------------------------------------------
def code_with_cap(row:dict, cap:int) -> str:
    if not row["chunk_codes"]:
        return row["code"]
    best_code = "O"
    for code in row["chunk_codes"][:cap]:
        if GRADE_RANK[code] > GRADE_RANK[best_code]:
            best_code = code
    return best_code


#------------------------------------------------------------------
# 같은 문서 짝으로 두 조건의 적중 차이를 본다. (차이 · 95% 구간(짝 부트스트랩) · 부호 검정 p · 판정)
# -in : base_rows · new_rows:list = 같은 문서들의 결과
# -out: {'n','diff','low','high','p','verdict'}
#------------------------------------------------------------------
def compare_hits(base_rows:list, new_rows:list) -> dict:
    base_by_id:dict = {}
    for row in base_rows:
        base_by_id[row["id"]] = row

    # 1) 문서마다 차이 (+1 = 새로 맞힘, −1 = 새로 놓침, 0 = 같음)
    differences:list = []
    for row in new_rows:
        base_row = base_by_id.get(row["id"])
        if base_row is None:
            continue
        new_hit = int(row["code"] == row["expected"])
        base_hit = int(base_row["code"] == base_row["expected"])
        differences.append(new_hit - base_hit)
    if not differences:
        return {"n": 0, "diff": 0.0, "low": 0.0, "high": 0.0, "p": 1.0, "verdict": "잴 문서 없음"}

    # 2) 짝 부트스트랩 95% 구간 (문서를 다시 뽑아 평균 차이의 흔들림을 봄)
    generator = random.Random(0)   # 늘 같은 구간이 나오게 고정
    means:list = []
    for _ in range(BOOTSTRAP_COUNT):
        picked = generator.choices(differences, k=len(differences))
        means.append(sum(picked) / len(picked))
    low = percentile(means, 0.025)
    high = percentile(means, 0.975)

    # 3) 부호 검정 : 달라진 문서만 보고, 좋아짐 · 나빠짐이 반반이라면 이만큼 치우칠 확률 (양쪽)
    better = differences.count(1)
    worse = differences.count(-1)
    changed = better + worse
    p_value = 1.0
    if changed > 0:
        tail = 0
        for count in range(0, min(better, worse) + 1):
            tail += math.comb(changed, count)
        p_value = min(1.0, 2 * tail / 2 ** changed)

    # 4) 판정 : 구간이 0 을 포함하면 '차이 없음'
    verdict = "차이 없음"
    if low > 0:
        verdict = "좋아짐"
    elif high < 0:
        verdict = "나빠짐"
    return {"n": len(differences), "diff": sum(differences) / len(differences), "low": low, "high": high,
            "p": p_value, "verdict": verdict}


#------------------------------------------------------------------
# 켬 · 끔의 등급 · 확률이 같은 문서 수 (SC-002, 짧은 문서)
# -out: {'n', 'same', 'different_ids'}
#------------------------------------------------------------------
def compare_same(base_rows:list, new_rows:list) -> dict:
    base_by_id:dict = {}
    for row in base_rows:
        base_by_id[row["id"]] = row
    different_ids:list = []
    for row in new_rows:
        base_row = base_by_id[row["id"]]
        is_same = row["code"] == base_row["code"] and row["probs"] == base_row["probs"]
        if not is_same:
            different_ids.append(row["id"])
    return {"n": len(new_rows), "same": len(new_rows) - len(different_ids), "different_ids": different_ids}


#------------------------------------------------------------------
# 조건 하나의 숫자를 모은다.
# -in : rows:list = 이 조건 결과, off_rows:list = '끔' 결과, caps:list = [40, 80]
# -out: summary:dict
#------------------------------------------------------------------
def summarize_condition(rows:list, off_rows:list, caps:list) -> dict:
    planted = [row for row in rows if row["kind"] == "long" and row["position"] != "none"]      # 심은 긴 문서
    public = [row for row in rows if row["kind"] == "long" and row["position"] == "none"]       # 공개 긴 문서
    short = [row for row in rows if row["kind"] == "short"]                                      # 짧은 문서
    after_limit = [row for row in planted if row["position"] in AFTER_LIMIT_POSITIONS]           # 뒤 + 부록
    long_rows = planted + public
    # [bong][2026-12-22] 짧은 문서도 나누게 되어 적중 · 오탐을 따로 셈
    short_planted = [row for row in short if row["expected"] != "O"]                             # 민감 문단이 든 짧은 문서
    short_public = [row for row in short if row["expected"] == "O"]                              # 공개 짧은 문서
    off_short_planted = [row for row in off_rows if row["kind"] == "short" and row["expected"] != "O"]

    # 1) 자리별 · 등급별 적중
    by_position:dict = {}
    for position in POSITION_NAMES:
        position_rows = [row for row in planted if row["position"] == position]                  # 그 자리에 심은 문서
        by_position[position] = count_hits(position_rows)
        for grade in ["C", "S"]:
            by_position[position][grade] = count_hits([row for row in position_rows if row["expected"] == grade])

    # 2) 결정 구간이 심은 글과 겹치는지 (다른 곳 때문에 우연히 맞은 것이 아닌지)
    located = 0
    for row in planted:
        has_location = row["deciding_start"] is not None and row["code"] == row["expected"]
        if has_location and row["deciding_start"] < row["plant_end"] and row["deciding_end"] > row["plant_start"]:
            located += 1

    # 3) 구간 상한별 적중 · 오탐 (다시 재지 않고 계산)
    by_cap:dict = {}
    for cap in caps:
        capped_rows:list = []
        for row in long_rows:
            capped_rows.append(dict(row, code=code_with_cap(row, cap)))
        capped_after = [row for row in capped_rows if row["position"] in AFTER_LIMIT_POSITIONS]
        cut_count = sum(1 for row in long_rows if row["chunk_total"] > cap)                       # 상한에 걸리는 문서 수
        by_cap[str(cap)] = {"planted": count_hits([row for row in capped_rows if row["position"] != "none"]),
                            "after_limit": count_hits(capped_after), "cut_documents": cut_count}

    # 4) 판정 수 · 시간
    judge_counts = [row["judge_count"] for row in long_rows]                                      # 문서당 LLM 부른 수
    pages_30 = [row for row in long_rows if row["target_chars"] == LONG_30_PAGES_CHARS]          # 약 30쪽 문서
    pages_30_full = [row for row in pages_30 if not row["stopped_early"]]                         # 끝까지 판정한 것만 (가장 오래 걸리는 경우)
    off_planted = [row for row in off_rows if row["kind"] == "long" and row["position"] != "none"]
    off_after = [row for row in off_planted if row["position"] in AFTER_LIMIT_POSITIONS]

    return {
        "planted": count_hits(planted),
        "after_limit": count_hits(after_limit),
        "by_position": by_position,
        "located": located,
        "false_positives": sum(1 for row in public if row["code"] != "O"),
        "public_count": len(public),
        "false_positive_ids": [row["id"] for row in public if row["code"] != "O"],
        "short_same": compare_same(base_rows=[row for row in off_rows if row["kind"] == "short"], new_rows=short),
        "short_planted": count_hits(short_planted),
        "short_public_count": len(short_public),
        "short_false_positives": sum(1 for row in short_public if row["code"] != "O"),
        "short_false_positive_ids": [row["id"] for row in short_public if row["code"] != "O"],
        # S+C 확률이 0.2 이상인 O → 트리아지 underclass_risk_s 로 검토에 가는 공개 문서 (등급은 그대로 O)
        "short_risk_reviews": sum(1 for row in short_public if row["code"] == "O"
                                  and row["probs"]["critical"] + row["probs"]["secure"] >= 0.2),
        "vs_off_short_planted": compare_hits(base_rows=off_short_planted, new_rows=short_planted),
        "short_judge_mean": round(sum(row["judge_count"] for row in short) / max(1, len(short)), 1),
        "time_short": time_summary(short),
        "judge_mean": round(sum(judge_counts) / max(1, len(judge_counts)), 1),
        "judge_max": max(judge_counts, default=0),
        "judge_total": sum(judge_counts),
        "time_long": time_summary(long_rows),
        "time_30_pages": time_summary(pages_30),
        "time_30_pages_full": time_summary(pages_30_full),
        "vs_off_planted": compare_hits(base_rows=off_planted, new_rows=planted),
        "vs_off_after_limit": compare_hits(base_rows=off_after, new_rows=after_limit),
        "by_cap": by_cap,
    }


#######################################################################################################
# 3) 표
#######################################################################################################

def hit_text(hits:dict) -> str:
    text = f"{hits['exact']}/{hits['n']}"
    if hits["at_least"] != hits["exact"]:
        text += f" ({hits['at_least']})"   # 괄호 = 기대 등급 이상
    return text


#------------------------------------------------------------------
# 보고서에 옮길 마크다운 표를 만든다.
# -in : summaries:dict = {조건: summarize_condition() 결과}
#------------------------------------------------------------------
def build_table(summaries:dict, caps:list) -> str:
    lines:list = []
    lines.append("### 적중 (기대 등급과 정확히 같은 문서 수, 괄호 = 기대 등급 이상)")
    lines.append("| 조건 | 심은 문서 전체 | 뒤쪽 (뒤+부록, SC-001) | " + " | ".join(POSITION_NAMES.values()) + " | C | S | 결정 구간이 심은 곳 |")
    lines.append("|---" * (6 + len(POSITION_NAMES)) + "|")
    for condition, summary in summaries.items():
        position_texts:list = []
        grade_totals:dict = {"C": {"n": 0, "exact": 0, "at_least": 0}, "S": {"n": 0, "exact": 0, "at_least": 0}}
        for position in POSITION_NAMES:
            position_hits = summary["by_position"][position]
            position_texts.append(hit_text(position_hits))
            for grade, totals in grade_totals.items():
                for key in totals:
                    totals[key] += position_hits[grade][key]
        lines.append(f"| {condition} | {hit_text(summary['planted'])} | {hit_text(summary['after_limit'])} | " + " | ".join(position_texts)
                     + f" | {hit_text(grade_totals['C'])} | {hit_text(grade_totals['S'])} | {summary['located']} |")

    lines.append("")
    lines.append("### 비교 : 끔 대비 적중률 차이")
    lines.append("| 조건 | 대상 | 문서 | 차이 | 95% 구간 | 부호 p | 판정 |")
    lines.append("|---|---|---|---|---|---|---|")
    for condition, summary in summaries.items():
        if condition == OFF_NAME:
            continue
        for name, key in [("심은 문서 전체", "vs_off_planted"), ("뒤쪽", "vs_off_after_limit"),
                          ("심은 짧은 문서", "vs_off_short_planted")]:
            compared = summary[key]
            lines.append(f"| {condition} | {name} | {compared['n']} | {compared['diff']:+.3f} | "
                         f"[{compared['low']:+.3f}, {compared['high']:+.3f}] | {compared['p']:.4f} | {compared['verdict']} |")

    lines.append("")
    lines.append("### 오탐 · 짧은 문서 (SC-003 · SC-002)")
    lines.append("| 조건 | 공개 긴 문서 오탐 | 오탐 문서 | 짧은 문서 끔과 같음 |")
    lines.append("|---|---|---|---|")
    for condition, summary in summaries.items():
        same = summary["short_same"]
        ids_text = ", ".join(summary["false_positive_ids"]) or "-"
        lines.append(f"| {condition} | {summary['false_positives']}/{summary['public_count']} | {ids_text} | {same['same']}/{same['n']} |")

    lines.append("")
    lines.append("### 짧은 문서 (1,500자 이하, 초)")
    lines.append("| 조건 | 심은 문서 적중 | 공개 문서 오탐 | 검토로 가는 공개 문서 (P(S)+P(C) ≥ 0.2) | 판정 평균 | 중앙 | p90 | 합계 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for condition, summary in summaries.items():
        times = summary["time_short"]
        lines.append(f"| {condition} | {hit_text(summary['short_planted'])} | {summary['short_false_positives']}/{summary['short_public_count']} | "
                     f"{summary['short_risk_reviews']} | {summary['short_judge_mean']} | {times['median']:.2f} | {times['p90']:.2f} | {times['total']:.1f} |")

    lines.append("")
    lines.append("### 판정 수 · 시간 (긴 문서, 초)")
    lines.append("| 조건 | 문서당 판정 평균 | 최대 | 합계 | 중앙 | p90 | p95 | 최대 시간 | 합계 시간 |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for condition, summary in summaries.items():
        times = summary["time_long"]
        lines.append(f"| {condition} | {summary['judge_mean']} | {summary['judge_max']} | {summary['judge_total']} | {times['median']:.2f} | "
                     f"{times['p90']:.2f} | {times['p95']:.2f} | {times['max']:.2f} | {times['total']:.1f} |")

    lines.append("")
    lines.append(f"### 약 30쪽(3만 자) 문서 시간 (SC-004, 초)")
    lines.append("| 조건 | 대상 | 문서 | 중앙 | p90 | p95 | 최대 |")
    lines.append("|---|---|---|---|---|---|---|")
    for condition, summary in summaries.items():
        for name, key in [("모두", "time_30_pages"), ("끝까지 판정한 것만", "time_30_pages_full")]:
            times = summary[key]
            lines.append(f"| {condition} | {name} | {times['n']} | {times['median']:.2f} | {times['p90']:.2f} | {times['p95']:.2f} | {times['max']:.2f} |")

    lines.append("")
    lines.append("### 구간 상한(MAX_CHUNKS)이 이 값이었다면 (구간별 등급으로 계산)")
    lines.append("| 조건 | 상한 | 심은 문서 전체 | 뒤쪽 | 상한에 걸리는 긴 문서 |")
    lines.append("|---|---|---|---|---|")
    for condition, summary in summaries.items():
        if condition == OFF_NAME:
            continue
        for cap in caps:
            capped = summary["by_cap"][str(cap)]
            lines.append(f"| {condition} | {cap} | {hit_text(capped['planted'])} | {hit_text(capped['after_limit'])} | {capped['cut_documents']} |")
    return "\n".join(lines) + "\n"


#######################################################################################################
# 4) 실행
#######################################################################################################

#------------------------------------------------------------------
# '1500,600,300' → [1500, 600, 300]
#------------------------------------------------------------------
def parse_numbers(text:str) -> list:
    numbers:list = []
    for piece in text.split(","):
        if piece.strip():
            numbers.append(int(piece))
    return numbers


#------------------------------------------------------------------
# 잴 조건 목록을 만든다.
# -out: conditions:list = [(조건 이름, 판정 함수), ...] 첫 번째는 늘 '끔'
#------------------------------------------------------------------
def build_conditions(arguments, settings:dict) -> list:
    conditions:list = []

    #==============================================================
    # 1) 떠 있는 분류 서버로 재기
    #==============================================================
    if arguments.server_off or arguments.server_on:
        assert arguments.server_off and arguments.server_on, f'--server-off 와 --server-on 을 함께 주세요'

        def make_server_judge(server_url:str):
            return lambda path: judge_server(path=path, server_url=server_url)

        conditions.append((OFF_NAME, make_server_judge(arguments.server_off)))
        for server_url in arguments.server_on.split(","):
            conditions.append((f"켬 {server_url.strip()}", make_server_judge(server_url.strip())))
        return conditions

    #==============================================================
    # 2) 분류기 직접 (구간 크기를 여러 개)
    #==============================================================
    llm_url = arguments.llm_url or settings["MODELS"]["LLM_BASE_URL"]
    classifier = build_classifier(settings=settings, llm_url=llm_url)

    def make_direct_judge(chunk_settings):
        return lambda path: judge_direct(path=path, settings=settings, classifier=classifier, chunk_settings=chunk_settings)

    conditions.append((OFF_NAME, make_direct_judge(None)))
    for size in parse_numbers(arguments.sizes):
        section = dict(settings.get("DOC_CHUNK") or {})   # 겹침 · 합치기 문턱은 settings.yaml 값 그대로
        section.update({"ENABLED": True, "CHUNK_CHARS": size, "MAX_CHUNKS": arguments.max_chunks, "INCLUDE_EXCERPT": False})
        conditions.append((f"{size}자", make_direct_judge(text_chunk_judge.merge_doc_chunk_settings(section))))
    return conditions


#------------------------------------------------------------------
# 측정 전체 : 조건마다 판정 → 집계 → 표 저장
# -in : conditions:list = build_conditions() 결과, samples:list, out_dir:str, caps:list, resume:bool
# -out: summaries:dict
#------------------------------------------------------------------
def measure(conditions:list, samples:list, out_dir:str, caps:list, resume:bool=False) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    results_path = os.path.join(out_dir, "results.jsonl")

    # 1) 이어서 재기 : 이미 있는 줄 읽기
    done:dict = {}
    if resume and os.path.exists(results_path):
        with open(results_path, "r", encoding="utf-8") as saved_file:
            for line in saved_file:
                row = json.loads(line)
                done[(row["condition"], row["id"])] = row
    file_mode = "w"
    if resume:
        file_mode = "a"

    # 2) 조건마다 판정
    rows_by_condition:dict = {}
    with open(results_path, file_mode, encoding="utf-8") as results_file:
        for condition, judge in conditions:
            rows_by_condition[condition] = run_condition(condition=condition, samples=samples, judge=judge, done=done,
                                                         results_file=results_file)

    # 3) 집계 · 저장
    summaries:dict = {}
    for condition, rows in rows_by_condition.items():
        summaries[condition] = summarize_condition(rows=rows, off_rows=rows_by_condition[OFF_NAME], caps=caps)
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as summary_file:
        json.dump(summaries, summary_file, ensure_ascii=False, indent=2)
    table = build_table(summaries=summaries, caps=caps)
    with open(os.path.join(out_dir, "table.md"), "w", encoding="utf-8") as table_file:
        table_file.write(table)
    print("\n" + table)
    return summaries


def main():
    parser = argparse.ArgumentParser(description="MD-026 긴 문서 구간 판정 측정")
    parser.add_argument("--data", default=DEFAULT_DATA_DIR, help="평가셋 폴더 (manifest.jsonl)")
    parser.add_argument("--out", required=True, help="결과 폴더")
    parser.add_argument("--sizes", default="1500,600,300", help="구간 크기 목록 (분류기 직접일 때)")
    parser.add_argument("--llm-url", default="", help="LLM 서버 주소 (비우면 settings.yaml MODELS.LLM_BASE_URL)")
    parser.add_argument("--max-chunks", type=int, default=0, help="구간 상한 (0 = 제한 없음, 상한 효과는 --caps 로 계산)")
    parser.add_argument("--caps", default="40,80,100,150", help="상한이 이 값이었다면을 계산할 목록")
    parser.add_argument("--server-off", default="", help="DOC_CHUNK 를 끈 분류 서버 주소")
    parser.add_argument("--server-on", default="", help="DOC_CHUNK 를 켠 분류 서버 주소 (여러 개면 쉼표)")
    parser.add_argument("--kinds", default="long,short", help="잴 종류")
    parser.add_argument("--limit", type=int, default=0, help="종류마다 앞 N건만 (시험 삼아 돌릴 때)")
    parser.add_argument("--resume", action="store_true", help="results.jsonl 에 있는 것은 건너뛰고 이어서 잼")
    arguments = parser.parse_args()

    settings = server_app._load_settings()
    samples = load_samples(data_dir=arguments.data, kinds=arguments.kinds.split(","), limit=arguments.limit)
    conditions = build_conditions(arguments=arguments, settings=settings)
    print(f"*문서 {len(samples)}건 × 조건 {len(conditions)}개")
    measure(conditions=conditions, samples=samples, out_dir=arguments.out, caps=parse_numbers(arguments.caps),
            resume=arguments.resume)
    print(f"*결과 저장: {arguments.out} (results.jsonl · summary.json · table.md)")


if __name__ == "__main__":
    main()
