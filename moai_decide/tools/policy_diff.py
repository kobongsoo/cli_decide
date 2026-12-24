#----------------------------------------------------------------------
# 정부 지침 문서 ↔ cso_policy.yaml 차이 비교표 (MD-033)
# - 실행 : cd moai_decide && .venv/bin/python tools/policy_diff.py --source <지침 txt · pdf · hwp · hwpx · docx>
#          (모델 없이)      .venv/bin/python tools/policy_diff.py --source <지침> --no-model
#          (지침 두 판 비교) .venv/bin/python tools/policy_diff.py --old <지난 판> --new <새 판>
# - 결과 : data/criteria_draft/policy_diff_<날짜>.md · policy_edition_diff_<날짜>.md (있으면 -2, -3 …)
# - cso_policy.yaml 은 읽기만 한다. 고치거나 승인하는 기능은 없다.
# - 종료 코드 : 0 성공 (모델이 멈춰도 글자 비교표는 나옴) · 2 입력 거부
# - 출처 : specs/MD-033-guideline-policy-diff
#----------------------------------------------------------------------

import argparse
import collections
import os
import sys
import time
from datetime import date

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import yaml                                                                                   # noqa: E402

from src.policy import policy_diff as diff                                                     # noqa: E402
from src.policy.criteria_draft import writer                                                   # noqa: E402
from src.policy.criteria_draft.llm import LocalModel, ModelError                               # noqa: E402
from src.policy.policy_version import files_sha256                                              # noqa: E402
from src.server.security import validate_source_path                                           # noqa: E402
from tools.criteria_draft import load_settings, merged_settings, read_document                 # noqa: E402


#------------------------------------------------------------------
# 정책 파일 경로 (서버와 같은 설정)
#------------------------------------------------------------------
def policy_path_of(settings:dict) -> str:
    path = (settings.get("POLICY") or {}).get("PATH", "config/cso_policy.yaml")
    return path if os.path.isabs(path) else os.path.join(PROJECT_ROOT, path)


#------------------------------------------------------------------
# 지침 문서 읽기 → 비교 단위
#------------------------------------------------------------------
def read_units(path:str, settings:dict):
    if not path or not os.path.isfile(path):
        raise writer.ReviewError(f"문서가 없습니다: {path}")
    is_allowed, message = validate_source_path(path=path, settings=settings)
    if not is_allowed:
        raise writer.ReviewError(message)
    units, stats = diff.units_of(doc=read_document(path, settings))
    if not units:
        raise writer.ReviewError(f"문서에서 글을 읽지 못했습니다 (글이 없는 스캔본일 수 있음): {os.path.basename(path)}")
    return units, stats


#------------------------------------------------------------------
# 결과 쓰기 (있는 파일은 덮어쓰지 않고 -2, -3 …)
#------------------------------------------------------------------
def write_result(name:str, text:str, work_dir:str) -> str:
    base_name = f"{name}_{date.today().strftime('%Y%m%d')}"
    path = os.path.join(work_dir, f"{base_name}.md")
    index = 1
    while os.path.exists(path):
        index += 1
        path = os.path.join(work_dir, f"{base_name}-{index}.md")
    writer.write_new(path=path, text=text)
    return path


#------------------------------------------------------------------
# 지침 ↔ 정책
#------------------------------------------------------------------
def run_policy_diff(arguments, settings:dict, section:dict, policy:dict, policy_text:str, policy_sha256:str) -> int:
    # 1) 글자 비교
    units, stats = read_units(path=arguments.source, settings=settings)
    result = diff.compare_document(units=units, stats=stats, policy=policy, memos=diff.decision_memos(policy_text))
    rows = result["rows"]

    # 2) 모델 의견 (종류만). 멈춰도 글자 비교 결과는 그대로 냄
    model_line = "쓰지 않음 (차이 종류를 '글자가 다름' 으로만 적음)"
    if not arguments.no_model and section["LLM_BASE_URL"]:
        model = LocalModel(base_url=section["LLM_BASE_URL"], model=section["LLM_MODEL"], timeout_sec=float(section["TIMEOUT_SEC"]))
        try:
            asked_count = diff.label_with_model(rows=rows, model=model)
            model_line = f"{os.path.basename(model.model)} — {asked_count}줄에 뜻이 같은지 의견을 붙임 (확정 아님)"
        except ModelError as e:
            model_line = f"도중에 멈춤 ({e}) — 남은 줄은 '글자가 다름' 으로만 적음"
            print(f"*[주의] 모델: {model_line}")
    diff.add_actions(rows=rows, policy=policy)

    # 3) 쓰기
    head = [f"지침: {os.path.basename(arguments.source)} (sha256 {writer.file_sha256(arguments.source)})",
            f"정책: {os.path.basename(policy_path_of(settings))} (지문 {policy_sha256})", f"만든 날: {date.today().isoformat()}", f"모델: {model_line}"]
    path = write_result(name="policy_diff", text=diff.render_policy_diff(result=result, head=head, stats=stats), work_dir=section["WORK_DIR"])
    counts = collections.Counter(row.kind for row in rows)
    matched = {row.number for row in rows if row.guideline_label and row.number.isdigit()}
    unit_count = len(units) if result["mode"] == "item" else sum(1 for row in rows if row.guideline_label)
    print(f"*지침 단위 {unit_count}개 · 짝지은 호 {len(matched)}개" + ("" if result["mode"] == "item" else " (제9조 1~8호 틀이 아니라 글이 비슷한 것끼리 이음)"))
    print("*" + " · ".join(f"{name} {counts[kind]}" for kind, name in diff.KIND_NAMES.items() if counts[kind]))
    print(f"*확인할 줄 {sum(1 for row in rows if row.needs_review())} / {len(rows)}")
    print(f"*비교표: {path}")
    return 0


#------------------------------------------------------------------
# 지침 지난 판 ↔ 새 판
#------------------------------------------------------------------
def run_edition_diff(arguments, settings:dict, section:dict, policy:dict, policy_sha256:str) -> int:
    if not arguments.old or not arguments.new:
        raise writer.ReviewError("--old <지난 판> --new <새 판> 을 함께 적어 주세요")
    old_units, old_stats = read_units(path=arguments.old, settings=settings)
    new_units, new_stats = read_units(path=arguments.new, settings=settings)
    if old_stats["format"] != "article" or new_stats["format"] != "article":
        raise writer.ReviewError("두 판 비교는 '제n조' 로 된 문서만 됩니다")
    changes = diff.compare_editions(old_units=old_units, new_units=new_units, policy=policy)
    head = [f"지난 판: {os.path.basename(arguments.old)} (sha256 {writer.file_sha256(arguments.old)})",
            f"새 판: {os.path.basename(arguments.new)} (sha256 {writer.file_sha256(arguments.new)})",
            f"정책: {os.path.basename(policy_path_of(settings))} (지문 {policy_sha256})", f"만든 날: {date.today().isoformat()}"]
    stats = {"tables": old_stats["tables"] + new_stats["tables"]}
    path = write_result(name="policy_edition_diff", text=diff.render_edition_diff(changes=changes, head=head, stats=stats), work_dir=section["WORK_DIR"])
    linked = [change for change in changes if change["links"]]
    print(f"*지난 판 {len(old_units)}개 → 새 판 {len(new_units)}개 · 바뀐 곳 {len(changes)} (정책 문구에 닿는 것 {len(linked)})")
    for change in linked:
        print(f"  [{change['kind']}] {change['label']} → {', '.join(change['links'])}")
    print(f"*비교표: {path}")
    return 0


#------------------------------------------------------------------
# 시작점
# -out: exit_code:int = 0 성공 · 2 입력 거부
#------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MD-033 정부 지침 ↔ cso_policy.yaml 차이 비교표 (정책은 고치지 않음)")
    parser.add_argument("--source", default="", help="지침 문서 (txt · pdf · hwp · hwpx · docx)")
    parser.add_argument("--no-model", action="store_true", help="모델 의견 없이 글자 비교만")
    parser.add_argument("--old", default="", help="지침 지난 판")
    parser.add_argument("--new", default="", help="지침 새 판")
    arguments = parser.parse_args(argv)
    start_time = time.time()
    try:
        settings = load_settings()
        section = merged_settings(settings=settings)
        policy_path = policy_path_of(settings)
        policy_sha256 = files_sha256([policy_path])
        with open(policy_path, encoding="utf-8") as policy_file:
            policy_text = policy_file.read()
        policy = yaml.safe_load(policy_text)
        if arguments.old or arguments.new:
            exit_code = run_edition_diff(arguments=arguments, settings=settings, section=section, policy=policy, policy_sha256=policy_sha256)
        else:
            exit_code = run_policy_diff(arguments=arguments, settings=settings, section=section, policy=policy, policy_text=policy_text, policy_sha256=policy_sha256)
    except (writer.ReviewError, ValueError) as e:
        print(f"[error]policy_diff=>{e}")
        return 2
    print(f"*걸린 시간 {time.time() - start_time:.1f}초")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
