#----------------------------------------------------------------------
# 추론 백엔드 일치 시험 도구 (MD-019 US2) — 같은 문서 묶음을 두 LLM 서버(MLX · vLLM)에 보내 C/S/O 확률 · 1위 등급을 비교
# - 설치 : 없음 (표준 라이브러리 + 서버 패키지, PyYAML)
# - 실행 : cd moai_decide && .venv/bin/python tools/backend_parity.py \
#            --a http://localhost:8082 --backend-a mlx \
#            --b http://gpu-srv:8000 --backend-b vllm --model-b mc \
#            --samples tests/samples/short_text_eval.jsonl \
#            --out ../specs/MD-019-inference-backend-vllm/백엔드일치_평가보고서_20261218.md
# - 출처 : specs/MD-019-inference-backend-vllm (US2, FR-006, SC-002, tasks T013 · T014 · T015)
#----------------------------------------------------------------------
# 표본 형식 (--samples) :
#   *.jsonl  — 한 줄에 {"id": "C001", "text": "...", "label": "C"} (label 은 없어도 됨)
#   폴더     — .txt · .md 는 그대로 읽고, 그 밖의 문서(hwp · pdf · docx …)는 서버와 같은 문서 로더(load_document)로 글을 뽑음
#              글을 못 뽑은 파일은 '건너뜀' 으로 보고서에 남김
# 출력 :
#   --out <파일>.md   — 요약표(일치율 · 평균 절대 차이 · C 불일치 · 확신도 분포 · 트리아지 자동 확정 문턱 영향) + 불일치 문서 목록
#   같은 이름 .json  — 문서별 두 백엔드 확률 · 1위 등급 · 차이 (원문은 넣지 않음, id 로 찾음)
# 종료 코드 : 0=완료, 2=서버 접속 실패(어느 쪽인지 알림), 3=백엔드 시작 점검 실패(LoRA 이름 · 라벨 토큰), 4=표본 없음
#----------------------------------------------------------------------

import argparse
import datetime
import json
import os
import statistics
import sys

# 프로젝트 루트(moai_decide)를 import 경로에 넣음 (tools/ 에서 실행해도 src 를 찾게)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import yaml   # pip install PyYAML (서버 requirements 에 있음)

from src.classifier.backends import list_server_models, load_profile
from src.classifier.llm_classifier import LlmClassifier
from src.policy.policy_loader import load_policy

# 전역 변수들 선언
#----------------------------------------------------------------------
GRADE_NAMES = ["critical", "secure", "open"]                 # 판정 결과 probs 의 키
GRADE_CODE_OF = {"critical": "C", "secure": "S", "open": "O"}
TEXT_EXTENSIONS = [".txt", ".md"]                           # 그대로 읽는 확장자
EXIT_OK = 0
EXIT_SERVER_DOWN = 2
EXIT_BACKEND_CHECK = 3
EXIT_NO_SAMPLES = 4
DEFAULT_SETTINGS_PATH = os.path.join(PROJECT_ROOT, "config", "settings.yaml")
DEFAULT_AUTO_CONFIRM = 0.9                                  # settings TRIAGE.AUTO_CONFIRM_THRESHOLD 기본값과 같음


#----------------------------------------------------------------------
# 1. 표본 읽기
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 표본 문서 묶음을 읽는다.
# -in : samples_path:str = 'tests/samples/short_text_eval.jsonl' 또는 폴더
# -option : limit:int = 앞에서 이 개수만 (0=전부)
# -out: samples:list = [{'id': 'C001', 'text': '...', 'label': 'C'}, ...]
# -out: skipped:list = [{'id': '파일.hwp', 'reason': '글 추출 실패 (code=2002)'}, ...]
#------------------------------------------------------------------
def load_samples(samples_path:str, limit:int=0):
    assert samples_path, f'samples_path is empty'
    samples:list = []
    skipped:list = []

    #-------------------------------------------------------------------
    if os.path.isfile(samples_path) and samples_path.endswith(".jsonl"):
        with open(samples_path, encoding="utf-8") as samples_file:
            for line_number, line in enumerate(samples_file, start=1):
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                sample_id = str(item.get("id") or f"line{line_number}")
                text = str(item.get("text") or "")
                if not text.strip():
                    skipped.append({"id": sample_id, "reason": "빈 글"})
                    continue
                samples.append({"id": sample_id, "text": text, "label": str(item.get("label") or "")})
    #-------------------------------------------------------------------
    elif os.path.isdir(samples_path):
        for file_name in sorted(os.listdir(samples_path)):
            file_path = os.path.join(samples_path, file_name)
            if not os.path.isfile(file_path) or file_name.startswith("."):
                continue
            text, reason = _read_document_text(file_path=file_path)
            if not text.strip():
                skipped.append({"id": file_name, "reason": reason or "빈 글"})
                continue
            samples.append({"id": file_name, "text": text, "label": ""})
    #-------------------------------------------------------------------
    else:
        raise ValueError(f"표본은 .jsonl 파일이나 폴더여야 합니다: {samples_path}")

    if limit > 0:
        samples = samples[:limit]
    return samples, skipped


#------------------------------------------------------------------
# 파일 하나에서 글을 뽑는다. (.txt · .md 는 그대로, 그 밖은 서버 문서 로더)
# -in : file_path:str
# -out: text:str = 뽑은 글 ('' 이면 실패)
# -out: reason:str = 실패 이유 ('' 이면 성공)
#------------------------------------------------------------------
def _read_document_text(file_path:str):
    extension = os.path.splitext(file_path)[1].lower()
    if extension in TEXT_EXTENSIONS:
        with open(file_path, encoding="utf-8", errors="replace") as text_file:
            return text_file.read(), ""

    # 서버와 같은 로더 (sdp 문서 파서 — 맥 lib/ 필요). 못 쓰면 건너뜀
    try:
        from src.loader.doc_loader import load_document
        text, _, _, load_error = load_document(file_path)
    except Exception as e:
        return "", f"문서 로더 사용 불가: {e}"
    if load_error != 0:
        return "", f"글 추출 실패 (code={load_error})"
    return text or "", ""


#----------------------------------------------------------------------
# 2. 서버 확인 · 판정
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 두 서버가 응답하는지 확인한다. (GET /v1/models)
# -in : servers:dict = {'A': 'http://localhost:8082', 'B': 'http://gpu-srv:8000'}
# -out: down:list = [('B', 'http://gpu-srv:8000', '오류 설명'), ...] (비면 모두 응답)
#------------------------------------------------------------------
def check_servers(servers:dict) -> list:
    down:list = []
    for side, base_url in servers.items():
        try:
            list_server_models(base_url=base_url, timeout=5.0)
        except Exception as e:
            down.append((side, base_url, str(e)))
    return down


#------------------------------------------------------------------
# 한 백엔드 분류기로 표본 전부를 판정한다.
# -in : classifier:LlmClassifier, samples:list, max_chars:int = 1500 (settings LIMITS.MAX_DOC_CHARS — 서버와 같게)
# -out: rows:dict = {'C001': {'code': 'C', 'probs': {'critical': 0.99, ...}, 'confidence': 0.99, 'error': 0}, ...}
#------------------------------------------------------------------
def classify_all(classifier, samples:list, max_chars:int) -> dict:
    rows:dict = {}
    for sample in samples:
        result, error = classifier.classify(sample["text"], max_chars=max_chars)
        row = {"code": "", "probs": {}, "confidence": 0.0, "error": error}
        if error == 0:
            row["code"] = result["code"]
            row["probs"] = dict(result["probs"])
            row["confidence"] = float(result["confidence"])
        rows[sample["id"]] = row
    return rows


#----------------------------------------------------------------------
# 3. 비교 (순수 계산 — 시험 대상)
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 숫자 목록의 분포 요약 (평균 · 최소 · 10% · 중앙값)
# -in : values:list = [0.99, 0.87, ...]
# -out: dict = {'n': 2, 'mean': 0.93, 'min': 0.87, 'p10': 0.87, 'median': 0.93}
#------------------------------------------------------------------
def distribution(values:list) -> dict:
    if not values:
        return {"n": 0, "mean": None, "min": None, "p10": None, "median": None}
    sorted_values = sorted(values)
    p10_index = int(0.1 * (len(sorted_values) - 1))   # 아래에서 10% 위치 (가까운 순위)
    return {
        "n": len(sorted_values),
        "mean": round(statistics.mean(sorted_values), 4),
        "min": round(sorted_values[0], 4),
        "p10": round(sorted_values[p10_index], 4),
        "median": round(statistics.median(sorted_values), 4),
    }


#------------------------------------------------------------------
# 두 백엔드 판정 결과를 비교한다. (T013)
# -in : samples:list = load_samples() 결과 (id · label 사용)
# -in : rows_a · rows_b:dict = classify_all() 결과
# -option : auto_confirm:float = 트리아지 자동 확정 문턱 (default=0.9) — 한쪽만 문턱을 넘으면 '트리아지 갈림'
# -out: report:dict = {
#     'total': 표본 수, 'compared': 둘 다 성공한 수, 'errors': [...],
#     'agree': 1위 등급 같은 수, 'agree_rate': 0.95,
#     'mean_abs_diff': {'critical': .., 'secure': .., 'open': .., 'all': ..}, 'max_abs_diff': 0.12,
#     'c_mismatch': [...]   # 한쪽만 C 인 문서 (따로 표시)
#     'mismatches': [...]   # 1위 등급이 다른 문서 전부
#     'triage_flips': [...] # 자동 확정 문턱 한쪽만 넘은 문서
#     'confidence_a' · 'confidence_b': 분포, 'below_auto_a' · 'below_auto_b': 문턱 아래 수,
#     'accuracy_a' · 'accuracy_b': 정답(label)이 있는 표본의 정확도 (없으면 None),
#     'items': 문서별 상세 }
#------------------------------------------------------------------
def compare_results(samples:list, rows_a:dict, rows_b:dict, auto_confirm:float=DEFAULT_AUTO_CONFIRM) -> dict:
    report:dict = {"total": len(samples), "compared": 0, "errors": [], "agree": 0, "agree_rate": None,
                   "mean_abs_diff": {}, "max_abs_diff": None, "c_mismatch": [], "mismatches": [],
                   "triage_flips": [], "auto_confirm": auto_confirm, "items": []}
    diff_sums:dict = {"critical": 0.0, "secure": 0.0, "open": 0.0}
    max_abs_diff = 0.0
    confidences_a:list = []
    confidences_b:list = []
    labeled_count = 0
    correct_a = 0
    correct_b = 0

    for sample in samples:
        sample_id = sample["id"]
        row_a = rows_a.get(sample_id) or {"error": -1}
        row_b = rows_b.get(sample_id) or {"error": -1}

        # 1) 한쪽이라도 실패하면 비교에서 빼고 오류 목록에
        if row_a.get("error") != 0 or row_b.get("error") != 0:
            report["errors"].append({"id": sample_id, "error_a": row_a.get("error"), "error_b": row_b.get("error")})
            continue
        report["compared"] = report["compared"] + 1

        # 2) 등급별 확률 차이 (B − A)
        diff_by_grade:dict = {}
        item_max_diff = 0.0
        for grade_name in GRADE_NAMES:
            prob_a = float(row_a["probs"].get(grade_name, 0.0))
            prob_b = float(row_b["probs"].get(grade_name, 0.0))
            diff = prob_b - prob_a
            diff_by_grade[grade_name] = round(diff, 4)
            diff_sums[grade_name] = diff_sums[grade_name] + abs(diff)
            item_max_diff = max(item_max_diff, abs(diff))
        max_abs_diff = max(max_abs_diff, item_max_diff)

        # 3) 1위 등급 일치 · C 불일치 · 트리아지 갈림
        code_a = row_a["code"]
        code_b = row_b["code"]
        is_agree = code_a == code_b
        if is_agree:
            report["agree"] = report["agree"] + 1
        item = {"id": sample_id, "label": sample.get("label", ""), "code_a": code_a, "code_b": code_b,
                "confidence_a": round(row_a["confidence"], 4), "confidence_b": round(row_b["confidence"], 4),
                "probs_a": row_a["probs"], "probs_b": row_b["probs"], "diff": diff_by_grade,
                "max_abs_diff": round(item_max_diff, 4), "agree": is_agree}
        report["items"].append(item)
        if not is_agree:
            report["mismatches"].append(item)
            only_one_side_c = (code_a == "C") != (code_b == "C")
            if only_one_side_c:
                report["c_mismatch"].append(item)

        confidences_a.append(row_a["confidence"])
        confidences_b.append(row_b["confidence"])
        auto_a = row_a["confidence"] >= auto_confirm
        auto_b = row_b["confidence"] >= auto_confirm
        if auto_a != auto_b:
            report["triage_flips"].append(item)

        # 4) 정답이 있으면 정확도
        label = str(sample.get("label") or "")
        if label:
            labeled_count = labeled_count + 1
            if code_a == label:
                correct_a = correct_a + 1
            if code_b == label:
                correct_b = correct_b + 1

    # 5) 요약
    compared = report["compared"]
    if compared > 0:
        report["agree_rate"] = round(report["agree"] / compared, 4)
        total_diff = 0.0
        for grade_name in GRADE_NAMES:
            report["mean_abs_diff"][grade_name] = round(diff_sums[grade_name] / compared, 4)
            total_diff = total_diff + diff_sums[grade_name]
        report["mean_abs_diff"]["all"] = round(total_diff / (compared * len(GRADE_NAMES)), 4)
        report["max_abs_diff"] = round(max_abs_diff, 4)
    report["confidence_a"] = distribution(confidences_a)
    report["confidence_b"] = distribution(confidences_b)
    report["below_auto_a"] = len([value for value in confidences_a if value < auto_confirm])   # 문턱 아래 = 검토로 갈 후보
    report["below_auto_b"] = len([value for value in confidences_b if value < auto_confirm])
    report["labeled"] = labeled_count
    report["accuracy_a"] = round(correct_a / labeled_count, 4) if labeled_count else None
    report["accuracy_b"] = round(correct_b / labeled_count, 4) if labeled_count else None
    return report


#----------------------------------------------------------------------
# 4. 보고서
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 비교 결과를 마크다운 보고서로 만든다.
# -in : report:dict = compare_results() 결과
# -in : meta:dict = {'a': 'mlx http://…', 'b': 'vllm http://… (mc)', 'samples': '…', 'skipped': [...], 'date': '…'}
# -out: markdown:str
#------------------------------------------------------------------
def render_markdown(report:dict, meta:dict) -> str:
    lines:list = []
    lines.append(f"# 추론 백엔드 일치 시험 결과 ({meta.get('date', '')})")
    lines.append("")
    lines.append(f"- A : {meta.get('a', '')}")
    lines.append(f"- B : {meta.get('b', '')}")
    lines.append(f"- 표본 : {meta.get('samples', '')} — {report['total']}건, 비교 {report['compared']}건, "
                 f"오류 {len(report['errors'])}건, 건너뜀 {len(meta.get('skipped') or [])}건")
    lines.append("")
    lines.append("## 요약")
    lines.append("")
    lines.append("| 항목 | 값 |")
    lines.append("|---|---|")
    lines.append(f"| 1위 등급 일치율 | {report['agree_rate']} ({report['agree']}/{report['compared']}) |")
    mean_abs = report.get("mean_abs_diff") or {}
    lines.append(f"| 평균 절대 차이 (C / S / O / 전체) | {mean_abs.get('critical')} / {mean_abs.get('secure')} / "
                 f"{mean_abs.get('open')} / {mean_abs.get('all')} |")
    lines.append(f"| 최대 절대 차이 | {report['max_abs_diff']} |")
    lines.append(f"| C 불일치 (한쪽만 C) | {len(report['c_mismatch'])}건 |")
    lines.append(f"| 자동 확정 문턱 {report['auto_confirm']} 한쪽만 넘음 | {len(report['triage_flips'])}건 |")
    lines.append(f"| 문턱 아래 (A / B) | {report['below_auto_a']} / {report['below_auto_b']} |")
    if report.get("labeled"):
        lines.append(f"| 정답 정확도 (A / B, {report['labeled']}건) | {report['accuracy_a']} / {report['accuracy_b']} |")
    lines.append("")
    lines.append("## 확신도 분포")
    lines.append("")
    lines.append("| 백엔드 | n | 평균 | 최소 | 10% | 중앙값 |")
    lines.append("|---|---|---|---|---|---|")
    for side in ["a", "b"]:
        dist = report[f"confidence_{side}"]
        lines.append(f"| {side.upper()} | {dist['n']} | {dist['mean']} | {dist['min']} | {dist['p10']} | {dist['median']} |")
    lines.append("")
    lines.append("## 1위 등급 불일치 문서")
    lines.append("")
    if not report["mismatches"]:
        lines.append("없음")
    else:
        lines.append("| id | 정답 | A | B | A 확신도 | B 확신도 | 최대 차이 | C 불일치 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for item in report["mismatches"]:
            is_c_mismatch = (item["code_a"] == "C") != (item["code_b"] == "C")
            c_mark = "⚠" if is_c_mismatch else ""
            lines.append(f"| {item['id']} | {item['label']} | {item['code_a']} | {item['code_b']} | "
                         f"{item['confidence_a']} | {item['confidence_b']} | {item['max_abs_diff']} | {c_mark} |")
    if report["errors"]:
        lines.append("")
        lines.append("## 판정 오류")
        lines.append("")
        for error_item in report["errors"]:
            lines.append(f"- {error_item['id']} : A code={error_item['error_a']}, B code={error_item['error_b']}")
    if meta.get("skipped"):
        lines.append("")
        lines.append("## 건너뛴 표본")
        lines.append("")
        for skipped_item in meta["skipped"]:
            lines.append(f"- {skipped_item['id']} : {skipped_item['reason']}")
    lines.append("")
    return "\n".join(lines)


#----------------------------------------------------------------------
# 5. 실행
#----------------------------------------------------------------------

#------------------------------------------------------------------
# 한쪽 백엔드 분류기를 만든다. (서버와 같은 settings 의 BIAS · TOP_LOGPROBS · BACKENDS 프로파일)
# -in : settings:dict, backend:str = 'vllm', base_url:str, model:str = 'mc' ('' 이면 mlx 는 서버 자동 감지)
# -out: classifier:LlmClassifier
#------------------------------------------------------------------
def make_classifier(policy, settings:dict, backend:str, base_url:str, model:str):
    profile_settings = {"MODELS": {"LLM_BACKEND": backend}, "BACKENDS": settings.get("BACKENDS") or {}}
    profile = load_profile(profile_settings)
    classifier_settings = settings.get("CLASSIFIER") or {}
    model_name = None
    if model:
        model_name = model
    return LlmClassifier(policy=policy, base_url=base_url, model=model_name,
                         bias=float(classifier_settings.get("BIAS", 10.0)),
                         top_logprobs=int(classifier_settings.get("TOP_LOGPROBS", 11)),
                         profile=profile)


#------------------------------------------------------------------
# 도구 본체 (시험에서 바로 부를 수 있게 argv 를 받음)
# -in : argv:list = ['--a', 'http://…', '--b', 'http://…', ...]
# -out: exit_code:int = 0 · 2 · 3 · 4 (파일 맨 위 설명)
#------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MLX ↔ vLLM 판정 일치 시험 (MD-019)")
    parser.add_argument("--a", required=True, help="A 서버 주소 (예: http://localhost:8082)")
    parser.add_argument("--b", required=True, help="B 서버 주소 (예: http://gpu-srv:8000)")
    parser.add_argument("--backend-a", default="mlx", help="A 백엔드 이름 (default=mlx)")
    parser.add_argument("--backend-b", default="vllm", help="B 백엔드 이름 (default=vllm)")
    parser.add_argument("--model-a", default="", help="A 모델 (비면 settings MODELS.LLM_MODEL)")
    parser.add_argument("--model-b", default="", help="B 모델 — vllm 이면 --lora-modules 이름 (예: mc)")
    parser.add_argument("--samples", required=True, help="표본 .jsonl 또는 폴더")
    parser.add_argument("--out", default="", help="보고서 .md 경로 (같은 이름 .json 도 씀)")
    parser.add_argument("--settings", default=DEFAULT_SETTINGS_PATH, help="settings.yaml 경로")
    parser.add_argument("--limit", type=int, default=0, help="앞에서 이 개수만 (0=전부)")
    args = parser.parse_args(argv)

    # 1) 설정 · 정책
    with open(args.settings, encoding="utf-8") as settings_file:
        settings = yaml.safe_load(settings_file) or {}
    policy_path = (settings.get("POLICY") or {}).get("PATH", "config/cso_policy.yaml")
    if not os.path.isabs(policy_path):
        policy_path = os.path.join(PROJECT_ROOT, policy_path)
    policy, policy_error = load_policy(policy_path)
    if policy_error != 0:
        print(f"[error]backend_parity=>정책 로드 실패 (code={policy_error}): {policy_path}")
        return EXIT_BACKEND_CHECK
    max_chars = int((settings.get("LIMITS") or {}).get("MAX_DOC_CHARS", 1500))
    auto_confirm = float((settings.get("TRIAGE") or {}).get("AUTO_CONFIRM_THRESHOLD", DEFAULT_AUTO_CONFIRM))
    model_a = args.model_a
    if not model_a and args.backend_a == "mlx":
        model_a = str((settings.get("MODELS") or {}).get("LLM_MODEL") or "")

    # 2) 표본
    samples, skipped = load_samples(samples_path=args.samples, limit=args.limit)
    if not samples:
        print(f"[error]backend_parity=>표본이 없습니다: {args.samples}")
        return EXIT_NO_SAMPLES
    print(f"*표본 {len(samples)}건 (건너뜀 {len(skipped)}건)")

    # 3) 두 서버 확인 (US2 수락 2 : 어느 쪽이 안 되는지 알리고 멈춤)
    down = check_servers(servers={"A": args.a, "B": args.b})
    if down:
        for side, base_url, reason in down:
            print(f"[error]backend_parity=>{side} 서버({base_url}) 접속 실패 — 서버가 떠 있는지 확인하세요: {reason}")
        return EXIT_SERVER_DOWN

    # 4) 분류기 (백엔드 시작 점검 포함)
    classifiers:dict = {}
    for side, backend, base_url, model in [("A", args.backend_a, args.a, model_a), ("B", args.backend_b, args.b, args.model_b)]:
        try:
            classifier = make_classifier(policy=policy, settings=settings, backend=backend, base_url=base_url, model=model)
        except Exception as e:
            print(f"[error]backend_parity=>{side} 분류기 준비 실패 ({backend} {base_url}): {e}")
            return EXIT_BACKEND_CHECK
        if classifier.backend_status == "blocked":
            print(f"[error]backend_parity=>{side} 백엔드 시작 점검 실패: {classifier.backend_message}")
            return EXIT_BACKEND_CHECK
        classifiers[side] = classifier

    # 5) 판정 · 비교
    print("=" * 80)
    rows_a = classify_all(classifier=classifiers["A"], samples=samples, max_chars=max_chars)
    rows_b = classify_all(classifier=classifiers["B"], samples=samples, max_chars=max_chars)
    report = compare_results(samples=samples, rows_a=rows_a, rows_b=rows_b, auto_confirm=auto_confirm)
    print(f"*일치율 {report['agree_rate']} ({report['agree']}/{report['compared']}), "
          f"평균 절대 차이 {report['mean_abs_diff'].get('all')}, C 불일치 {len(report['c_mismatch'])}건")

    # 6) 보고서
    meta = {"a": f"{args.backend_a} {args.a} ({classifiers['A'].model})",
            "b": f"{args.backend_b} {args.b} ({classifiers['B'].model})",
            "samples": args.samples, "skipped": skipped,
            "date": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
    if args.out:
        out_dir = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(out_dir, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as report_file:
            report_file.write(render_markdown(report=report, meta=meta))
        json_path = os.path.splitext(args.out)[0] + ".json"
        with open(json_path, "w", encoding="utf-8") as json_file:
            json.dump({"meta": meta, "report": report}, json_file, ensure_ascii=False, indent=2)
        print(f"*보고서 : {args.out}")
        print(f"*상세 : {json_path}")
    else:
        print(render_markdown(report=report, meta=meta))
    print("=" * 80)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
