#----------------------------------------------------------------------
# 기관 규정 · 비공개 세부기준 문서 → 세부기준 초안 YAML (MD-030)
# - 실행 : cd moai_decide && .venv/bin/python tools/criteria_draft.py --agency busan --name "부산광역시" \
#            --source <문서 pdf · hwp · hwpx · docx · txt> --source-version 2026-03-01
#          (검토표를 고친 뒤) .venv/bin/python tools/criteria_draft.py --approve busan
# - 결과 : config/agency_criteria/busan.draft.yaml (서버가 읽지 않음) · data/criteria_draft/busan_review.csv
# - 종료 코드 : 0 성공 · 2 입력 거부 · 3 모델 오류(--resume 으로 이어서) · 4 로더 검사 실패
# - 출처 : specs/MD-030-criteria-draft
#----------------------------------------------------------------------

import argparse
import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import yaml                                                                                   # noqa: E402

from src.policy.agency_criteria import AGENCY_KEY_PATTERN, DEFAULT_MAX_CHOICES                  # noqa: E402
from src.policy.criteria_draft import build, writer                                             # noqa: E402
from src.policy.criteria_draft.llm import LocalModel, ModelError                               # noqa: E402
from src.server.security import is_output_dir_allowed, validate_source_path                    # noqa: E402

DEFAULT_DRAFT_SETTINGS:dict = build.DEFAULT_DRAFT_SETTINGS      # [bong][2026-12-29] MD-047 : 웹 화면과 같은 기본값


#------------------------------------------------------------------
# 설정 읽기 (환경변수 MOAI_DECIDE_SETTINGS 가 있으면 그 파일)
#------------------------------------------------------------------
def load_settings() -> dict:
    path = os.environ.get("MOAI_DECIDE_SETTINGS") or os.path.join(PROJECT_ROOT, "config", "settings.yaml")
    with open(path, encoding="utf-8") as settings_file:
        return yaml.safe_load(settings_file)


#------------------------------------------------------------------
# 문서 읽기 (Struct-DocParse)
#------------------------------------------------------------------
def read_document(path:str, settings:dict) -> dict:
    from src.extractor.doc_parser import parse_document
    doc, error = parse_document(path, settings["DOCPARSER"]["LIB_DIR"])
    if error != 0:
        raise writer.ReviewError(f"문서를 읽지 못했습니다 (오류 {error})")
    return doc


def merged_settings(settings:dict) -> dict:
    section = dict(DEFAULT_DRAFT_SETTINGS)
    section.update(settings.get("CRITERIA_DRAFT") or {})
    if section["ASSIGN_MODE"] not in ("rule_only", "rule_then_llm"):
        raise writer.ReviewError(f"CRITERIA_DRAFT.ASSIGN_MODE '{section['ASSIGN_MODE']}' 를 모릅니다 (rule_only | rule_then_llm)")
    for key in ("OUT_DIR", "WORK_DIR"):
        folder = section[key] if os.path.isabs(section[key]) else os.path.join(PROJECT_ROOT, section[key])
        is_allowed, message = is_output_dir_allowed(output_dir=folder, settings=settings)
        if not is_allowed:
            raise writer.ReviewError(message)
        section[key] = folder
    return section


#------------------------------------------------------------------
# 초안 만들기
# -out: exit_code:int = 0 | 4
#------------------------------------------------------------------
def make_draft(arguments, settings:dict, section:dict) -> int:
    start_time = time.time()
    max_choices = int((settings.get("AGENCY_CRITERIA") or {}).get("MAX_CHOICES", DEFAULT_MAX_CHOICES))

    # 1) 입력 검사
    if not AGENCY_KEY_PATTERN.match(arguments.agency):
        raise writer.ReviewError(f"기관 키 '{arguments.agency}' 는 영소문자 · 숫자 · _ 40자 이하여야 합니다")
    if not arguments.source or not os.path.isfile(arguments.source):
        raise writer.ReviewError(f"문서가 없습니다: {arguments.source}")
    is_allowed, message = validate_source_path(path=arguments.source, settings=settings)
    if not is_allowed:
        raise writer.ReviewError(message)

    # 2) 모델 준비 (문서를 읽을 수 있는지 먼저 확인)
    doc = read_document(arguments.source, settings)
    source_sha256 = writer.file_sha256(arguments.source)
    model = None
    if section["ASSIGN_MODE"] == "rule_then_llm":
        os.makedirs(section["WORK_DIR"], exist_ok=True)
        cache_path = os.path.join(section["WORK_DIR"], f"{arguments.agency}_{source_sha256[:12]}_work.jsonl")
        if os.path.exists(cache_path) and not arguments.resume:
            os.remove(cache_path)                        # 이 도구가 만든 중간 파일. 처음부터 다시 할 때만 지움
        model = LocalModel(base_url=section["LLM_BASE_URL"], model=section["LLM_MODEL"], timeout_sec=float(section["TIMEOUT_SEC"]), cache_path=cache_path)

    # 3) 초안 만들기  [bong][2026-12-29] MD-047 : 웹 화면과 같은 함수(build.py)를 씀
    info = {"agency": arguments.agency, "name": arguments.name or arguments.agency, "source": arguments.title or os.path.splitext(os.path.basename(arguments.source))[0],
            "source_version": arguments.source_version, "source_file": os.path.basename(arguments.source), "source_sha256": source_sha256}
    options = {"max_choices": max_choices, "max_examples": section["MAX_EXAMPLES"], "min_prob": section["ASSIGN_MIN_PROB"],
               "item_texts": build.read_item_texts(os.path.join(PROJECT_ROOT, "config", "cso_policy.yaml"))}
    result = build.build_draft(doc=doc, info=info, options=options, model=model, report=lambda text: print(text, flush=True))
    if result.error:
        print(f"[error]criteria_draft=>로더 검사 실패: {result.error}")
        return 4
    if arguments.dry_run:
        print(f"*미리보기만 함 (파일을 쓰지 않음) · {time.time() - start_time:.0f}초")
        return 0

    # 4) 쓰기 (있는 파일은 덮어쓰지 않음)
    draft_name = writer.free_draft_name(agency=arguments.agency, out_dir=section["OUT_DIR"], work_dir=section["WORK_DIR"])
    draft_path = os.path.join(section["OUT_DIR"], f"{draft_name}.draft.yaml")
    review_path = os.path.join(section["WORK_DIR"], f"{draft_name}_review.csv")
    writer.write_new(path=draft_path, text=result.yaml_text)
    writer.write_review(path=review_path, items=result.items, candidates=result.candidates, draft_sha256=writer.file_sha256(draft_path))
    print(f"*초안: {draft_path} (로더 검사 통과, 적용 안 됨)")
    print(f"*검토표: {review_path}")
    print(f"*걸린 시간 {time.time() - start_time:.0f}초" + (f" · 모델 호출 {model.call_count}번" if model else ""))
    return 0


#------------------------------------------------------------------
# 승인 : 검토표를 반영해 {기관}.yaml 만들기
#------------------------------------------------------------------
def approve_draft(arguments, settings:dict, section:dict) -> int:
    max_choices = int((settings.get("AGENCY_CRITERIA") or {}).get("MAX_CHOICES", DEFAULT_MAX_CHOICES))
    draft_name = arguments.approve
    base_name = draft_name.split("-")[0]
    agency = arguments.approve_as or base_name
    for key in (base_name, agency):
        if not AGENCY_KEY_PATTERN.match(key):
            raise writer.ReviewError(f"기관 키 '{key}' 는 영소문자 · 숫자 · _ 40자 이하여야 합니다")
    if draft_name != base_name and not draft_name[len(base_name) + 1:].isdigit():
        raise writer.ReviewError(f"초안 이름 '{draft_name}' 이 잘못됐습니다 (예: busan 또는 busan-2)")

    # 1) 초안 · 검토표 찾기
    draft_path = os.path.join(section["OUT_DIR"], f"{draft_name}.draft.yaml")
    review_path = arguments.review or os.path.join(section["WORK_DIR"], f"{draft_name}_review.csv")
    for path in (draft_path, review_path):
        if not os.path.isfile(path):
            raise writer.ReviewError(f"파일이 없습니다: {path}")
    approved_path = os.path.join(section["OUT_DIR"], f"{agency}.yaml")
    if os.path.exists(approved_path):
        raise writer.ReviewError(f"승인본이 이미 있습니다: {agency}.yaml (덮어쓰지 않음). 새 이름으로 하려면 --as {base_name}_v2")

    # 2) 검토표 반영 → 로더 검사 → 새 파일
    with open(draft_path, encoding="utf-8") as draft_file:
        draft_yaml = draft_file.read()
    yaml_text, counts, error = build.build_approved(rows=writer.read_review(review_path), draft_yaml=draft_yaml, draft_sha256=writer.file_sha256(draft_path),
                                                    agency=agency, draft_name=os.path.basename(draft_path), max_choices=max_choices)
    if error:
        print(f"[error]criteria_draft=>로더 검사 실패: {error}")
        return 4
    writer.write_new(path=approved_path, text=yaml_text)
    print(f"*승인본: {approved_path} · 세부항목 {counts['items']}개 · 원문 행 {counts['rows']}개 · 뺀 행 {counts['dropped']}개")
    print(f"*적용하려면 settings.yaml 의 AGENCY_CRITERIA (ENABLED: true, DEFAULT: \"{agency}\") 를 맞춘 뒤 POST /policy/reload")
    return 0


#------------------------------------------------------------------
# 시작점
# -out: exit_code:int = 0 성공 · 2 입력 거부 · 3 모델 오류 · 4 로더 검사 실패
#------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MD-030 기관 규정 문서 → 세부기준 초안")
    parser.add_argument("--agency", default="", help="기관 키 (파일 이름이 됨, 예 busan)")
    parser.add_argument("--name", default="", help="표시 이름 (예 부산광역시)")
    parser.add_argument("--source", default="", help="규정 문서 (pdf · hwp · hwpx · docx · txt)")
    parser.add_argument("--source-version", default="", help="원문 판 (예 2026-03-01)")
    parser.add_argument("--title", default="", help="원문 제목 (비우면 파일 이름)")
    parser.add_argument("--resume", action="store_true", help="모델 오류로 끊긴 작업을 이어서")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 요약만")
    parser.add_argument("--approve", default="", help="승인할 초안 이름 (예 busan · busan-2)")
    parser.add_argument("--review", default="", help="검토표 경로 (비우면 WORK_DIR 의 <초안>_review.csv)")
    parser.add_argument("--as", dest="approve_as", default="", help="승인본을 다른 기관 키로 (예 busan_v2)")
    arguments = parser.parse_args(argv)
    try:
        settings = load_settings()
        section = merged_settings(settings=settings)
        if arguments.approve:
            return approve_draft(arguments=arguments, settings=settings, section=section)
        return make_draft(arguments=arguments, settings=settings, section=section)
    except ModelError as e:
        print(f"[error]criteria_draft=>{e}. 모델 서버를 확인한 뒤 같은 명령에 --resume 을 붙이면 이어서 합니다.")
        return 3
    except (writer.ReviewError, ValueError) as e:
        print(f"[error]criteria_draft=>{e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
