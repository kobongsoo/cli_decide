#----------------------------------------------------------------------
# MD-020 0단계 : 1차 판정기 후보 넷을 같은 글로 견준다 (4B LoRA · 2B LoRA · Jev 2B · 임베딩 + 작은 계산식)
# - 실행 : cd moai_decide && ~/mlx/.venv/bin/python tools/compare_fast_judges.py time|judge|report …   (numpy 가 있는 파이썬)
#     time   : 길이별 20건씩 한 건 시간 (다른 작업이 없을 때, 판정보다 먼저 — 서버가 같은 글을 기억하지 않게)
#     judge  : 모든 글을 판정해 확률 저장 (넷을 동시에 돌림, 시간은 재지 않음)
#     report : 임베딩 위에 계산식을 학습하고 정확도 · 맡길 수 있는 비율 셈
# - 주소는 저장소에 적지 않고 인자로 받는다 (사내 서버 주소)
# - 글은 결과 파일에 남기지 않는다 (id · 정답 · 확률 · 벡터만)
#----------------------------------------------------------------------

import argparse
import concurrent.futures
import json
import os
import statistics
import sys
import time
import urllib.request

import numpy as np   # 학습 도구 전용 (서버에는 필요 없음)

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.classifier.llm_classifier import LlmClassifier   # noqa: E402
from src.policy.policy_loader import load_policy          # noqa: E402

# 전역 변수들 선언
#----------------------------------------------------------------------
CODES = ["C", "S", "O"]
GRADE_TO_CODE = {"critical": "C", "secure": "S", "open": "O"}
MAX_CHARS = 1500          # 운영과 같은 앞부분 글자 수
EMBED_BATCH = 16          # 임베딩 한 묶음 건수 (정확도 잴 때만)
THRESHOLDS = [0.9, 0.95, 0.99, 0.995, 0.999]
L2_CHOICES = [1e-4, 1e-3, 1e-2, 1e-1]


#------------------------------------------------------------------
# 자료 읽기
# -in : cso_dir:str = Decide/finetune/cso/data, long_dir:str = dataset/긴문서구간
# -out: sets:dict = {묶음이름: [{'id', 'gold', 'text'}]}  (train_ · valid 로 시작하면 학습용)
#------------------------------------------------------------------
def load_sets(cso_dir:str, long_dir:str) -> dict:
    def read(path:str) -> list:
        with open(path, encoding="utf-8") as json_file:
            return [json.loads(line) for line in json_file if line.strip()]

    def from_choices(path:str) -> list:   # LoRA 학습 자료 형식 (state · answer)
        return [{"id": row["id"], "gold": GRADE_TO_CODE[row["answer"]], "text": row["state"][:MAX_CHARS]} for row in read(path)]

    def from_folder(name:str, keep) -> list:   # 문서 폴더 (manifest + txt)
        rows:list = []
        for row in read(os.path.join(long_dir, name, "manifest.jsonl")):
            if keep(row):
                with open(os.path.join(long_dir, name, row["file"]), encoding="utf-8") as text_file:
                    rows.append({"id": row["id"], "gold": row["expected"], "text": text_file.read()[:MAX_CHARS]})
        return rows

    samples = os.path.join(ROOT_DIR, "tests", "samples")
    return {
        "train_cso": from_choices(os.path.join(cso_dir, "train.jsonl")),
        "train_chunk": from_choices(os.path.join(long_dir, "학습자료_20261222", "data", "train.jsonl")),
        "train_short": from_choices(os.path.join(long_dir, "학습자료_20261223_짧은글", "data", "train.jsonl")),
        "valid": from_choices(os.path.join(cso_dir, "valid.jsonl")),
        "문서500": from_choices(os.path.join(cso_dir, "eval.jsonl")),
        "짧은글159": [{"id": row["id"], "gold": row["label"], "text": row["text"][:MAX_CHARS]}
                    for row in read(os.path.join(samples, "short_text_eval.jsonl"))],
        "섞인민감30": from_folder("새평가셋", lambda row: row["expected"] != "O"),
        "실제공개": from_folder("실제공개문서", lambda row: row["kind"] == "short"),
    }


def post(url:str, body:dict, timeout:float = 60.0) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


#------------------------------------------------------------------
# 후보마다 '글 → 확률 [C, S, O]' (임베딩은 벡터) 함수를 만든다.
#------------------------------------------------------------------
def make_judges(args) -> dict:
    policy, error = load_policy(os.path.join(ROOT_DIR, "config", "cso_policy.yaml"))
    assert error == 0, f'policy load failed: {error}'
    options = {name: policy.get_option_text(name) for name in GRADE_TO_CODE}

    def llm(url:str, model:str):
        classifier = LlmClassifier(policy=policy, base_url=url, model=model)

        def judge(text:str) -> list:
            result, judge_error = classifier.classify(text)
            assert judge_error == 0, f'classify failed: {judge_error}'
            return [result["probs"][grade] for grade in GRADE_TO_CODE]
        return judge

    def jev(text:str) -> list:
        answer = post(args.jev + "/v1/decide", {"state": text, "question": policy.question, "options": options})
        return [answer["probabilities"][grade] for grade in GRADE_TO_CODE]

    return {"4B LoRA": llm(args.url4b, args.model4b), "2B LoRA": llm(args.url2b, args.model2b), "Jev 2B": jev,
            "임베딩": lambda text: embed(args, [text])[0]}


def embed(args, texts:list) -> list:
    answer = post(args.embed, {"model": args.embed_model, "input": texts})
    return [row["embedding"] for row in sorted(answer["data"], key=lambda row: row["index"])]


#------------------------------------------------------------------
# 한 건 시간 : 길이 세 묶음 × 20건, 후보를 하나씩 차례로
#------------------------------------------------------------------
def run_time(args, sets:dict):
    judges = make_judges(args)
    middle = [row for row in sets["문서500"] if 350 <= len(row["text"]) <= 450][:20]
    longest = [row for row in sets["실제공개"] if len(row["text"]) >= 1200][:20]
    groups = {"짧은 글": sets["짧은글159"][:20], "약 400자": middle, "1,200자 이상": longest}
    for name, judge in judges.items():
        for warm_row in sets["valid"][:3]:   # 첫 요청의 준비 시간은 뺌
            judge(warm_row["text"])
        for group_name, rows in groups.items():
            times:list = []
            for row in rows:
                start = time.perf_counter()
                judge(row["text"])
                times.append((time.perf_counter() - start) * 1000)
            times.sort()
            chars = statistics.median(len(row["text"]) for row in rows)
            print(f"{name:8s} {group_name:9s} n={len(rows)} 글자 {chars:.0f} 중앙 {statistics.median(times):6.0f}ms "
                  f"p90 {times[int(len(times) * 0.9) - 1]:6.0f}ms 합계 {sum(times) / 1000:.1f}초", flush=True)


#------------------------------------------------------------------
# 정확도용 판정 : 후보마다 한 줄씩 저장 (후보끼리는 동시에, 이미 있는 줄은 건너뜀)
#------------------------------------------------------------------
def run_judge(args, sets:dict):
    judges = make_judges(args)
    test_rows = [(name, row) for name, rows in sets.items() if not name.startswith("train_") for row in rows]
    all_rows = [(name, row) for name, rows in sets.items() for row in rows]

    def work(judge_name:str):
        path = os.path.join(args.out, f"{judge_name.replace(' ', '_')}.jsonl")
        done = set()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as json_file:
                done = {(row["set"], row["id"]) for row in map(json.loads, json_file)}
        is_embedding = judge_name == "임베딩"
        todo = [(name, row) for name, row in (all_rows if is_embedding else test_rows) if (name, row["id"]) not in done]
        step = EMBED_BATCH if is_embedding else 1
        with open(path, "a", encoding="utf-8") as json_file:
            for start in range(0, len(todo), step):
                part = todo[start:start + step]
                if is_embedding:
                    values = embed(args, [row["text"] for _name, row in part])
                else:
                    values = [judges[judge_name](part[0][1]["text"])]
                for (name, row), value in zip(part, values):
                    json_file.write(json.dumps({"set": name, "id": row["id"], "gold": row["gold"], "value": value}, ensure_ascii=False) + "\n")
                json_file.flush()
        return judge_name, len(todo)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for judge_name, count in pool.map(work, judges):
            print(f"*{judge_name}: 새로 {count}건", flush=True)


#------------------------------------------------------------------
# 다항 로지스틱 회귀 (등급마다 숫자 한 줄). 전체 자료로 기울기를 반복해 내려감 — 난수가 없어 늘 같은 결과
# -in : x = (건수, 차원), y = 0(C) · 1(S) · 2(O), l2 = 숫자가 커지는 것을 막는 세기
#------------------------------------------------------------------
def softmax(logits):
    shifted = np.exp(logits - logits.max(axis=1, keepdims=True))
    return shifted / shifted.sum(axis=1, keepdims=True)


def train_head(x, y, l2:float, steps:int = 1500, rate:float = 0.05):
    weights = np.zeros((x.shape[1], 3))
    bias = np.zeros(3)
    target = np.eye(3)[y]
    state = [np.zeros_like(weights), np.zeros_like(weights), np.zeros(3), np.zeros(3)]   # Adam 의 평균 · 제곱평균
    for step in range(1, steps + 1):
        gap = (softmax(x @ weights + bias) - target) / len(x)
        grads = [x.T @ gap + l2 * weights / 10, gap.sum(axis=0)]
        for index, (param, grad) in enumerate(zip([weights, bias], grads)):
            state[index * 2][:] = 0.9 * state[index * 2] + 0.1 * grad
            state[index * 2 + 1][:] = 0.999 * state[index * 2 + 1] + 0.001 * grad ** 2
            param -= rate * (state[index * 2] / (1 - 0.9 ** step)) / (np.sqrt(state[index * 2 + 1] / (1 - 0.999 ** step)) + 1e-8)
    return weights, bias


# 정답의 평균 로그 손실 (작을수록 좋음)
def log_loss(probs, y) -> float:
    return float(-np.log(np.clip(probs[np.arange(len(y)), y], 1e-12, 1)).mean())


def run_report(args):
    data:dict = {}
    for name in ["4B LoRA", "2B LoRA", "Jev 2B", "임베딩"]:
        with open(os.path.join(args.out, f"{name.replace(' ', '_')}.jsonl"), encoding="utf-8") as json_file:
            data[name] = [json.loads(line) for line in json_file]

    # 1) 임베딩 위에 계산식 학습. 세기(l2)와 온도는 valid 로만 고름
    def matrix(set_names:list):
        rows = [row for row in data["임베딩"] if row["set"] in set_names]
        x = np.array([row["value"] for row in rows], dtype=np.float64)
        return x / np.linalg.norm(x, axis=1, keepdims=True), np.array([CODES.index(row["gold"]) for row in rows])
    valid_x, valid_y = matrix(["valid"])
    for head_name, train_sets in [("임베딩+계산식(1,380)", ["train_cso"]), ("임베딩+계산식(전체)", ["train_cso", "train_chunk", "train_short"])]:
        x, y = matrix(train_sets)
        candidates:list = []
        for l2 in L2_CHOICES:
            weights, bias = train_head(x, y, l2)
            for temperature in [0.5, 0.7, 1.0, 1.4, 2.0, 3.0]:
                loss = log_loss(softmax((valid_x @ weights + bias) / temperature), valid_y)
                candidates.append((loss, l2, temperature, weights, bias))
        loss, l2, temperature, weights, bias = min(candidates, key=lambda item: item[0])
        valid_hit = (softmax(valid_x @ weights + bias).argmax(axis=1) == valid_y).mean()
        print(f"*{head_name}: 학습 {len(x)}건 (C {(y == 0).sum()} · S {(y == 1).sum()} · O {(y == 2).sum()}) l2={l2} 온도={temperature} valid {valid_hit:.3f}")
        data[head_name] = []
        for row in data["임베딩"]:
            if row["set"].startswith("train_") or row["set"] == "valid":
                continue
            vector = np.array(row["value"]) / np.linalg.norm(row["value"])
            data[head_name].append({**row, "value": softmax(((vector @ weights + bias) / temperature)[None])[0].tolist()})
    del data["임베딩"]

    # 2) 정확도와 놓침
    set_names = ["문서500", "짧은글159", "섞인민감30", "실제공개"]
    by_key = {name: {(row["set"], row["id"]): row for row in rows if row["set"] in set_names} for name, rows in data.items()}
    predict = lambda row: CODES[int(np.argmax(row["value"]))]
    summary:dict = {}
    for name, rows in by_key.items():
        for set_name in set_names:
            part = [row for key, row in rows.items() if key[0] == set_name]
            right = sum(predict(row) == row["gold"] for row in part)
            critical_low = sum(row["gold"] == "C" and predict(row) != "C" for row in part)
            missed = sum(row["gold"] != "O" and predict(row) == "O" for row in part)
            over = sum(row["gold"] == "O" and predict(row) != "O" for row in part)
            summary[f"{name}|{set_name}"] = {"n": len(part), "right": right, "c_low": critical_low, "missed": missed, "over": over}
            print(f"{name:14s} {set_name}: 맞음 {right}/{len(part)} ({right / len(part):.3f}) C를 낮춤 {critical_low} · 민감→O {missed} · 공개→민감 {over}")

    # 3) 1차 판정기로 썼을 때 : O · S 로 보고 확률이 문턱 이상이면 바로 끝냄, 나머지는 4B
    big = by_key["4B LoRA"]
    for name, rows in by_key.items():
        if name == "4B LoRA":
            continue
        for threshold in THRESHOLDS:
            for label, sets_in in [("정답 있는 659", ["문서500", "짧은글159"]), ("섞인민감30", ["섞인민감30"]), ("실제공개", ["실제공개"])]:
                keys = [key for key in rows if key[0] in sets_in]
                closed = [key for key in keys if predict(rows[key]) != "C" and max(rows[key]["value"]) >= threshold]
                c_missed = sum(rows[key]["gold"] == "C" for key in closed)
                s_missed = sum(rows[key]["gold"] == "S" and predict(rows[key]) == "O" for key in closed)
                closed_set = set(closed)
                right = sum(predict(rows[key] if key in closed_set else big[key]) == rows[key]["gold"] for key in keys)
                summary[f"{name}|{threshold}|{label}"] = {"n": len(keys), "closed": len(closed), "c_missed": c_missed,
                                                          "s_to_o": s_missed, "right_with_4b": right}
                print(f"{name:14s} 문턱 {threshold} {label}: 바로 끝냄 {len(closed)}/{len(keys)} ({len(closed) / len(keys):.0%}) "
                      f"C놓침 {c_missed} · S→O {s_missed} | 4B 와 합친 정답 {right}/{len(keys)}")
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as json_file:
        json.dump(summary, json_file, ensure_ascii=False, indent=1)


def main():
    parser = argparse.ArgumentParser(description="1차 판정기 후보 견주기")
    parser.add_argument("step", choices=["time", "judge", "report"])
    parser.add_argument("--out", required=True, help="결과 폴더")
    parser.add_argument("--cso", default="", help="Decide/finetune/cso/data")
    parser.add_argument("--long", default="", help="dataset/긴문서구간")
    parser.add_argument("--url4b", default="http://127.0.0.1:8082")
    parser.add_argument("--model4b", default="")
    parser.add_argument("--url2b", default="http://127.0.0.1:8094")
    parser.add_argument("--model2b", default="")
    parser.add_argument("--jev", default="", help="jev 서버 주소")
    parser.add_argument("--embed", default="", help="임베딩 주소 (…/v1/embeddings)")
    parser.add_argument("--embed-model", default="bge-m3-ko")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    if args.step == "report":
        run_report(args)
        return
    sets = load_sets(cso_dir=args.cso, long_dir=args.long)
    print("*자료:", {name: len(rows) for name, rows in sets.items()})
    if args.step == "time":
        run_time(args, sets)
    else:
        run_judge(args, sets)


if __name__ == "__main__":
    main()
