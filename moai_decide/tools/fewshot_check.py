#----------------------------------------------------------------------
# 이미지 유형 예시 묶음 사전 점검 · 임베딩 모델 A/B 비교 도구 (MD-022 US2)
# - 설치 : 실모델(dinov2 · siglip2)은 pip install -r requirements-fewshot.txt + 가중치 반입(models/, SHA256SUMS)
#          thumb8(시험 전용 가짜)은 추가 설치 없음
# - 실행 : cd moai_decide
#          .venv/bin/python tools/fewshot_check.py --dir config/image_examples
#          .venv/bin/python tools/fewshot_check.py --dir <시험표본> --compare dinov2,siglip2
#          .venv/bin/python tools/fewshot_check.py --dir tests/samples/image_examples --model thumb8 --json
# - 출처 : cli_decide/specs/MD-022-image-fewshot-examples (spec US2 · plan 도구 계약 · tasks T014)
#----------------------------------------------------------------------
# 보고 내용 (유형마다) :
#   - 양성 · 음성 장수, 경고 (TOO_FEW_POSITIVE · NO_NEGATIVE · NO_META · UNSUPPORTED_FORMAT · UNREADABLE_FILE …)
#   - 양성 내부 유사도 : 양성끼리 평균 코사인 (높을수록 예시가 한 유형으로 잘 묶임)
#   - 양성 LOO 점수   : 양성 한 장을 빼고 나머지와 비교한 top-k 평균 (= 새 양성 사진이 받을 sim 의 근사)
#   - 음성 점수       : 음성 사진이 이 유형 양성과 받는 top-k 평균의 최댓값 (= 헷갈리는 사진이 받을 sim)
#   - 분리도          : 양성 LOO 최솟값 − 음성 점수 최댓값 (클수록 문턱을 잡기 쉬움, 음수면 겹침)
#   - 유형 간 혼동     : 다른 유형 양성과의 교차 유사도가 자기 유형 LOO 평균에 가까우면 CONFUSED
#   - 같은 사진(같은 sha256)이 두 유형 양성에 있으면 DUPLICATE_ACROSS_TYPES
#   그리고 SIM_THRESHOLD · NEG_MARGIN 제안값 (참고용 — 실모델 시험 표본으로 T015 에서 확정)
#
# --compare dinov2,siglip2 : 모델마다 같은 점검을 돌려 분리도 · 장당 임베딩 시간 · 제안 문턱을 나란히 보여 줌
#   => 모델 하나가 적재에 실패해도(가중치 없음 등) 나머지는 계속, 종료 코드 1
# 주의 : 이 도구는 캐시를 쓰지 않는다 (장당 시간을 재기 위해 매번 계산). 서버 캐시 파일도 건드리지 않음.
#----------------------------------------------------------------------

import argparse
import json
import os
import sys
import time
from typing import List, Optional

import yaml   # pip install PyYAML

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

from src.classifier.image_fewshot import (merge_fewshot_settings, make_embedder, build_index, cosine,   # noqa: E402
                                          top_k_mean, make_warning, resolve_path, ALL_MODELS,
                                          WARN_CONFUSED, WARN_DUPLICATE)

# 전역 변수들 선언
#----------------------------------------------------------------------
DEFAULT_SETTINGS_PATH = os.path.join(ROOT_DIR, "config", "settings.yaml")
CONFUSED_GAP = 0.05          # 교차 유사도가 자기 유형 LOO 평균 − 이 값 이상이면 CONFUSED (0~1, 클수록 엄격)
NO_NEGATIVE_BACKOFF = 0.05   # 음성이 없는 유형의 문턱 제안 = 양성 LOO 최솟값 − 이 값
DECIMALS = 4                 # 보고 소수 자리


#------------------------------------------------------------------
# settings.yaml 의 FEWSHOT 절 (없으면 빈 dict)
#------------------------------------------------------------------
def read_fewshot_section(settings_path:str) -> dict:
    if not settings_path or not os.path.isfile(settings_path):
        return {}
    with open(settings_path, "r", encoding="utf-8") as settings_file:
        settings = yaml.safe_load(settings_file) or {}
    return settings.get("FEWSHOT") or {}


#------------------------------------------------------------------
# 평균 (빈 목록이면 None)
#------------------------------------------------------------------
def mean_or_none(values:List[float]) -> Optional[float]:
    if not values:
        return None
    return sum(values) / len(values)


#------------------------------------------------------------------
# 소수 자리 맞추기 (None 은 그대로)
#------------------------------------------------------------------
def rounded(value:Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return round(value, DECIMALS)


#------------------------------------------------------------------
# 유형 하나 분석
# -in : index:FewshotIndex, type_key:str
# -out: info:dict = {positive, negative, intra_mean, loo_mean, loo_min, negative_max, separation, suggested_threshold}
#------------------------------------------------------------------
def analyze_type(index, type_key:str) -> dict:
    positive_vectors = index.positive_vectors.get(type_key, [])
    negative_vectors = index.negative_vectors.get(type_key, [])
    top_k = index.top_k

    # 1) 양성 내부 유사도 (서로 다른 두 장의 평균 코사인)
    pair_sims:List[float] = []
    for first_number in range(len(positive_vectors)):
        for second_number in range(first_number + 1, len(positive_vectors)):
            pair_sims.append(cosine(positive_vectors[first_number], positive_vectors[second_number]))

    # 2) 양성 LOO : 한 장을 빼고 나머지 양성과의 top-k 평균
    loo_scores:List[float] = []
    for held_number, held_vector in enumerate(positive_vectors):
        other_sims:List[float] = []
        for other_number, other_vector in enumerate(positive_vectors):
            if other_number == held_number:
                continue
            other_sims.append(cosine(held_vector, other_vector))
        if other_sims:
            loo_scores.append(top_k_mean(values=other_sims, top_k=top_k))

    # 3) 음성 점수 : 음성 사진이 이 유형 양성과 받는 top-k 평균
    negative_scores:List[float] = []
    for negative_vector in negative_vectors:
        sims_to_positive:List[float] = []
        for positive_vector in positive_vectors:
            sims_to_positive.append(cosine(negative_vector, positive_vector))
        negative_scores.append(top_k_mean(values=sims_to_positive, top_k=top_k))

    # 4) 분리도 · 문턱 제안
    loo_min = None
    if loo_scores:
        loo_min = min(loo_scores)
    negative_max = None
    if negative_scores:
        negative_max = max(negative_scores)
    separation = None
    suggested_threshold = None
    if loo_min is not None and negative_max is not None:
        separation = loo_min - negative_max
        suggested_threshold = (loo_min + negative_max) / 2.0       # 양성 최저와 음성 최고의 가운데
    elif loo_min is not None:
        suggested_threshold = loo_min - NO_NEGATIVE_BACKOFF       # 음성이 없으면 양성 최저보다 조금 아래

    return {"positive": len(positive_vectors), "negative": len(negative_vectors),
            "intra_mean": rounded(mean_or_none(pair_sims)), "loo_mean": rounded(mean_or_none(loo_scores)),
            "loo_min": rounded(loo_min), "negative_max": rounded(negative_max), "separation": rounded(separation),
            "suggested_threshold": rounded(suggested_threshold)}


#------------------------------------------------------------------
# 유형 간 혼동 · 중복 사진 점검
# -in : index:FewshotIndex, type_infos:dict = analyze_type 결과 {유형 키: info}
# -out: confusion:list = [{type, other, cross}], warnings:list
#------------------------------------------------------------------
def check_confusion(index, type_infos:dict):
    confusion:list = []
    warnings:list = []
    type_keys = sorted(index.positive_vectors)

    # 1) 같은 사진이 두 유형 양성에 (sha256 같음)
    owner_by_hash:dict = {}
    for type_key in type_keys:
        for sha256 in index.positive_hashes.get(type_key, []):
            first_owner = owner_by_hash.get(sha256)
            if first_owner is not None and first_owner != type_key:
                warnings.append(make_warning(code=WARN_DUPLICATE, type_key=type_key,
                                             message=f"'{first_owner}' 양성과 같은 사진이 있음 (sha256 {sha256[:12]}…)"))
            else:
                owner_by_hash[sha256] = type_key

    # 2) 교차 유사도 : A 양성 각 장이 B 양성과 받는 top-k 평균의 평균
    for type_key in type_keys:
        own_loo_mean = type_infos[type_key].get("loo_mean")
        for other_key in type_keys:
            if other_key == type_key:
                continue
            cross_scores:List[float] = []
            for vector in index.positive_vectors[type_key]:
                sims_to_other:List[float] = []
                for other_vector in index.positive_vectors[other_key]:
                    sims_to_other.append(cosine(vector, other_vector))
                cross_scores.append(top_k_mean(values=sims_to_other, top_k=index.top_k))
            cross_mean = mean_or_none(cross_scores)
            confusion.append({"type": type_key, "other": other_key, "cross": rounded(cross_mean)})
            is_confused = own_loo_mean is not None and cross_mean is not None and cross_mean >= own_loo_mean - CONFUSED_GAP
            if is_confused:
                warnings.append(make_warning(code=WARN_CONFUSED, type_key=type_key,
                                             message=f"'{other_key}' 양성과의 교차 유사도 {cross_mean:.3f} 가 자기 유형 평균 {own_loo_mean:.3f} 에 가까움 "
                                                     f"— 두 유형 예시를 더 구분되게 고르거나 합치세요"))
    return confusion, warnings


#------------------------------------------------------------------
# 전체 문턱 제안 : 모든 유형의 양성이 통과하도록 가장 낮은 유형 제안값, 음성 차이는 분리도 최솟값의 절반
#------------------------------------------------------------------
def suggest_thresholds(type_infos:dict) -> dict:
    thresholds:List[float] = []
    separations:List[float] = []
    for info in type_infos.values():
        if info.get("suggested_threshold") is not None:
            thresholds.append(info["suggested_threshold"])
        if info.get("separation") is not None:
            separations.append(info["separation"])
    sim_threshold = None
    if thresholds:
        sim_threshold = rounded(min(thresholds))
    neg_margin = None
    if separations:
        neg_margin = rounded(max(0.0, min(separations) / 2.0))
    return {"SIM_THRESHOLD": sim_threshold, "NEG_MARGIN": neg_margin}


#------------------------------------------------------------------
# 모델 하나로 점검
# -in : folder:str, settings:dict, model_kind:str
# -option : model_path:str = 가중치 폴더 (default='' → 설정 · 기본 경로)
# -out: report:dict = {model, model_id, error, load_ms, ms_per_image, types{}, confusion[], warnings[], suggestion{}}
#------------------------------------------------------------------
def check_with_model(folder:str, settings:dict, model_kind:str, model_path:str="") -> dict:
    report:dict = {"model": model_kind, "model_id": "", "error": "", "load_ms": None, "ms_per_image": None,
                   "types": {}, "confusion": [], "warnings": [], "suggestion": {}}

    # 1) 임베더 (가중치 검사 · 적재 시간)
    load_start = time.time()
    embedder, error = make_embedder(settings=settings, base_dir=ROOT_DIR, model_kind=model_kind, model_path=model_path)
    if embedder is None:
        report["error"] = error
        return report
    report["load_ms"] = int((time.time() - load_start) * 1000)
    report["model_id"] = embedder.name

    # 2) 색인 (캐시 없이 — 장당 시간 측정)
    embed_start = time.time()
    index = build_index(folder=folder, embedder=embedder, settings=settings, cache_path="")
    embed_seconds = time.time() - embed_start
    computed_count = index.stats["computed"]
    if computed_count > 0:
        report["ms_per_image"] = round(embed_seconds * 1000.0 / computed_count, 2)
    report["warnings"] = list(index.warnings)

    # 3) 유형별 분석 · 혼동 · 제안
    type_infos:dict = {}
    for type_key in sorted(index.positive_vectors):
        info = analyze_type(index=index, type_key=type_key)
        info["name"] = index.types[type_key].name
        info["default_grade"] = index.types[type_key].default_grade
        type_infos[type_key] = info
    confusion, confusion_warnings = check_confusion(index=index, type_infos=type_infos)
    report["types"] = type_infos
    report["confusion"] = confusion
    report["warnings"].extend(confusion_warnings)
    report["suggestion"] = suggest_thresholds(type_infos)
    return report


#------------------------------------------------------------------
# 사람이 읽을 보고 글
#------------------------------------------------------------------
def format_report(reports:List[dict], folder:str) -> str:
    lines:List[str] = []
    lines.append("=" * 80)
    lines.append(f"이미지 유형 예시 점검 : {folder}")
    lines.append("=" * 80)
    for report in reports:
        lines.append(f"\n[모델 {report['model']}] {report['model_id']}")
        if report["error"]:
            lines.append(f"  [error] 적재 실패 → {report['error']}")
            continue
        lines.append(f"  적재 {report['load_ms']}ms · 장당 임베딩 {report['ms_per_image']}ms")
        for type_key, info in report["types"].items():
            lines.append(f"  - 유형 '{info['name']}' (기본 등급 {info['default_grade'] or '없음'}) 양성 {info['positive']} · 음성 {info['negative']}")
            lines.append(f"      양성 내부 {info['intra_mean']} · 양성 LOO 평균 {info['loo_mean']} · 최저 {info['loo_min']}"
                         f" · 음성 최고 {info['negative_max']} · 분리도 {info['separation']} · 문턱 제안 {info['suggested_threshold']}")
        for warning in report["warnings"]:
            lines.append(f"  [warn] {warning['code']} {warning['type']} {warning['file']} {warning['message']}".rstrip())
        lines.append(f"  제안 (참고, 실모델 시험 표본으로 확정) : SIM_THRESHOLD {report['suggestion'].get('SIM_THRESHOLD')}"
                     f" · NEG_MARGIN {report['suggestion'].get('NEG_MARGIN')}")

    # 비교 표 (모델이 둘 이상)
    if len(reports) > 1:
        lines.append("\n[비교] 모델 | 장당 ms | 유형별 분리도 | 제안 SIM_THRESHOLD · NEG_MARGIN")
        for report in reports:
            if report["error"]:
                lines.append(f"  {report['model']} | 적재 실패 | - | -")
                continue
            separation_parts:List[str] = []
            for info in report["types"].values():
                separation_parts.append(f"{info['name']}={info['separation']}")
            lines.append(f"  {report['model']} | {report['ms_per_image']} | {', '.join(separation_parts)} | "
                         f"{report['suggestion'].get('SIM_THRESHOLD')} · {report['suggestion'].get('NEG_MARGIN')}")
    return "\n".join(lines)


#------------------------------------------------------------------
# 점검 실행 (시험에서도 부름)
# -in : folder:str = 예시 폴더
# -option : settings_section:dict = FEWSHOT 설정 (default=None → 기본값)
# -option : models:list = ['dinov2', 'siglip2'] (default=None → 설정 MODEL 하나)
# -option : model_path:str = 모델이 하나일 때 가중치 폴더 (default='')
# -out: reports:list = check_with_model 결과들
#------------------------------------------------------------------
def run_check(folder:str, settings_section:Optional[dict]=None, models:Optional[List[str]]=None,
              model_path:str="") -> List[dict]:
    assert folder, f'folder is empty'
    settings = merge_fewshot_settings(settings_section)
    model_list = models
    if not model_list:
        model_list = [settings["MODEL"]]
    chosen_path = ""
    if len(model_list) == 1:
        chosen_path = model_path   # 비교할 때는 모델마다 기본 경로 (DEFAULT_MODEL_PATHS 또는 설정 MODEL_PATH)

    reports:List[dict] = []
    for model_kind in model_list:
        reports.append(check_with_model(folder=folder, settings=settings, model_kind=model_kind, model_path=chosen_path))
    return reports


#------------------------------------------------------------------
# 명령줄 진입점
# -out: exit_code:int = 0 정상 · 1 모델 적재 실패 · 2 예시 폴더 없음
#------------------------------------------------------------------
def main(argv:Optional[List[str]]=None) -> int:
    parser = argparse.ArgumentParser(description="이미지 유형 예시 묶음 점검 · 임베딩 모델 A/B 비교 (MD-022)")
    parser.add_argument("--dir", required=True, help="예시 폴더 (<유형>/positive · negative · meta.yaml)")
    parser.add_argument("--settings", default=DEFAULT_SETTINGS_PATH, help="FEWSHOT 설정을 읽을 settings.yaml")
    parser.add_argument("--model", default="", help=f"쓸 모델 {ALL_MODELS} (기본 = 설정 MODEL)")
    parser.add_argument("--model-path", default="", help="가중치 폴더 (모델 하나일 때만)")
    parser.add_argument("--compare", default="", help="쉼표로 여러 모델 비교, 예 dinov2,siglip2")
    parser.add_argument("--min-positive", type=int, default=None, help="양성 권장 최소 장수 (기본 = 설정 MIN_POSITIVE)")
    parser.add_argument("--top-k", type=int, default=None, help="양성 top-k (기본 = 설정 TOP_K)")
    parser.add_argument("--json", action="store_true", help="보고를 JSON 으로 출력")
    args = parser.parse_args(argv)

    # 1) 설정 (명령줄 값이 우선)
    section = dict(read_fewshot_section(args.settings))
    if args.min_positive is not None:
        section["MIN_POSITIVE"] = args.min_positive
    if args.top_k is not None:
        section["TOP_K"] = args.top_k
    if args.model:
        section["MODEL"] = args.model

    # 2) 모델 목록
    models:List[str] = []
    if args.compare:
        for name in args.compare.split(","):
            if name.strip():
                models.append(name.strip().lower())

    # 3) 폴더
    folder = resolve_path(args.dir, os.getcwd())
    if not os.path.isdir(folder):
        print(f"[error]예시 폴더가 없음: {folder}")
        return 2

    # 4) 점검 · 출력
    reports = run_check(folder=folder, settings_section=section, models=models or None, model_path=args.model_path)
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        print(format_report(reports=reports, folder=folder))

    for report in reports:
        if report["error"]:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
