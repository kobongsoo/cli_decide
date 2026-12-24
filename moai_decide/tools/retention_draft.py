#----------------------------------------------------------------------
# 기록관리기준표 문서 → 보존기간 규칙 초안 YAML (MD-032)
# - 실행 : cd moai_decide && .venv/bin/python tools/retention_draft.py --agency kma --name "기상청" --source <기준표 xlsx · hwpx · pdf> --edition 2022
#          (검토표를 고친 뒤) .venv/bin/python tools/retention_draft.py --approve kma
#          (새 판과 견주기)   .venv/bin/python tools/retention_draft.py --diff kma --with kma-2
# - 결과 : config/retention/kma.draft.yaml (서버가 읽지 않음) · data/criteria_draft/kma_retention_review.csv
# - 종료 코드 : 0 성공 · 2 입력 거부 · 4 로더 검사 실패
# - 출처 : specs/MD-032-retention-draft
#----------------------------------------------------------------------

import argparse
import collections
import os
import re
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.policy import retention_draft as draft                                                # noqa: E402
from src.policy.agency_criteria import AGENCY_KEY_PATTERN                                       # noqa: E402
from src.policy.criteria_draft import writer                                                   # noqa: E402
from src.policy.retention_rules import DEFAULT_ALLOWED_PERIODS, DEFAULT_DISPOSITIONS, normalize_period   # noqa: E402
from src.server.security import is_output_dir_allowed, validate_source_path                    # noqa: E402
from tools.criteria_draft import load_settings, read_document                                  # noqa: E402

DEFAULT_SETTINGS:dict = {"OUT_DIR": "config/retention", "WORK_DIR": "data/criteria_draft"}
DRAFT_NAME_PATTERN = re.compile(r"^[a-z0-9_]{1,40}(-\d+)?$")       # kma · kma-2
SHOW_CHANGES:int = 20                                              # 화면에 보일 비교 줄 수 (전체는 csv)


#------------------------------------------------------------------
# 설정 : RETENTION_DRAFT 절 + 허용 값은 서버와 같은 RETENTION 절에서
#------------------------------------------------------------------
def merged_settings(settings:dict) -> dict:
    section = dict(DEFAULT_SETTINGS)
    section.update(settings.get("RETENTION_DRAFT") or {})
    for key in ("OUT_DIR", "WORK_DIR"):
        folder = section[key] if os.path.isabs(section[key]) else os.path.join(PROJECT_ROOT, section[key])
        is_allowed, message = is_output_dir_allowed(output_dir=folder, settings=settings)
        if not is_allowed:
            raise writer.ReviewError(message)
        section[key] = folder
    retention = settings.get("RETENTION") or {}
    section["PERIODS"] = [normalize_period(value) for value in (retention.get("ALLOWED_PERIODS") or DEFAULT_ALLOWED_PERIODS)]
    section["DISPOSITIONS"] = list(retention.get("DISPOSITIONS") or DEFAULT_DISPOSITIONS)
    return section


def draft_path_of(name:str, section:dict) -> str:
    if not DRAFT_NAME_PATTERN.match(name):
        raise writer.ReviewError(f"초안 이름 '{name}' 이 잘못됐습니다 (예: kma 또는 kma-2)")
    return os.path.join(section["OUT_DIR"], f"{name}.draft.yaml")


def review_path_of(name:str, section:dict) -> str:
    return os.path.join(section["WORK_DIR"], f"{name}_retention_review.csv")


#------------------------------------------------------------------
# 초안 만들기
# -out: exit_code:int = 0 | 4
#------------------------------------------------------------------
def make_draft(arguments, settings:dict, section:dict) -> int:
    start_time = time.time()

    # 1) 입력 검사
    if not AGENCY_KEY_PATTERN.match(arguments.agency):
        raise writer.ReviewError(f"기관 키 '{arguments.agency}' 는 영소문자 · 숫자 · _ 40자 이하여야 합니다")
    if not arguments.source or not os.path.isfile(arguments.source):
        raise writer.ReviewError(f"문서가 없습니다: {arguments.source}")
    is_allowed, message = validate_source_path(path=arguments.source, settings=settings)
    if not is_allowed:
        raise writer.ReviewError(message)

    # 2) 표 읽기 → 처리 원칙 → 상태
    rows, stats = draft.read_rows(doc=read_document(arguments.source, settings), allowed_periods=section["PERIODS"], dispositions=section["DISPOSITIONS"])
    if not rows:
        raise writer.ReviewError("기준표를 찾지 못했습니다 ('단위과제' 와 '보존기간' 열이 있는 표가 없음)")
    filled_count = draft.apply_disposition_rule(rows=rows, rule=arguments.disposition_rule)
    draft.mark_status(rows=rows)
    table_rows = [row for row in rows if not row.is_unread]
    readable_count = sum(1 for row in table_rows if row.period)
    status_counts = collections.Counter(status for row in rows for status in row.status)
    print(f"*표 {stats['tables']} (기준표가 아니라 건너뜀 {stats['skipped_tables']}) · 읽은 열 {', '.join(stats['columns'])}")
    print(f"*단위과제 {len(table_rows)}줄 · 보존기간 읽음 {readable_count} · 못 읽음 {len(table_rows) - readable_count} "
          f"· 건너뛴 줄 {stats['skipped_rows']} · 표로 안 읽힌 줄 {stats['unread']}")
    print("*상태: " + " · ".join(f"{name} {count}" for name, count in sorted(status_counts.items())))
    if filled_count:
        print(f"*[주의] 처리 {filled_count}줄은 원문이 아니라 원칙(30년 이상 = 이관, 그 밖 = 폐기)으로 채웠습니다. 기관 확인이 필요합니다")

    # 3) 규칙 YAML → 로더 검사
    rules = draft.draft_rules(rows=rows)
    info = {"source_file": os.path.basename(arguments.source), "source_sha256": writer.file_sha256(arguments.source), "edition": arguments.edition}
    source = {"name": arguments.name or arguments.agency, "edition": arguments.edition, "file": info["source_file"],
              "source_sha256": info["source_sha256"], "disposition_rule": arguments.disposition_rule or "none"}
    yaml_text = draft.render_yaml(head_lines=draft.draft_head(info=info, row_count=len(table_rows), rule_count=len(rules["BY_CODE"]),
                                                              disposition_rule=arguments.disposition_rule), source=source, rules=rules)
    error = draft.check_with_loader(yaml_text=yaml_text, allowed_periods=section["PERIODS"], dispositions=section["DISPOSITIONS"])
    if error:
        print(f"[error]retention_draft=>로더 검사 실패: {error}")
        return 4
    if arguments.dry_run:
        print("*미리보기만 함 (파일을 쓰지 않음)")
        return 0

    # 4) 쓰기 (있는 파일은 덮어쓰지 않고 kma-2 처럼 새 이름)
    name, index = arguments.agency, 1
    while os.path.exists(draft_path_of(name, section)) or os.path.exists(review_path_of(name, section)):
        index += 1
        name = f"{arguments.agency}-{index}"
    writer.write_new(path=draft_path_of(name, section), text=yaml_text)
    draft.write_review(path=review_path_of(name, section), rows=rows, draft_sha256=writer.file_sha256(draft_path_of(name, section)))
    print(f"*초안: {draft_path_of(name, section)} (바로 쓸 수 있는 규칙 {len(rules['BY_CODE'])}개, 로더 검사 통과, 적용 안 됨)")
    print(f"*검토표: {review_path_of(name, section)}")
    if status_counts[draft.STATUS_NEED_KEY]:
        print(f"*업무 코드가 없는 줄 {status_counts[draft.STATUS_NEED_KEY]} — 쓸 업무만 검토표의 folder(또는 dc_id · business_code) 칸을 채우세요")
    print(f"*걸린 시간 {time.time() - start_time:.1f}초")
    return 0


#------------------------------------------------------------------
# 승인 : 검토표를 반영해 {기관}.yaml 만들기
#------------------------------------------------------------------
def approve_draft(arguments, section:dict) -> int:
    # 1) 초안 · 검토표 찾기
    name = arguments.approve
    draft_path = draft_path_of(name, section)
    review_path = arguments.review or review_path_of(name, section)
    agency = arguments.approve_as or name.split("-")[0]
    if not AGENCY_KEY_PATTERN.match(agency):
        raise writer.ReviewError(f"기관 키 '{agency}' 는 영소문자 · 숫자 · _ 40자 이하여야 합니다")
    for path in (draft_path, review_path):
        if not os.path.isfile(path):
            raise writer.ReviewError(f"파일이 없습니다: {path}")
    approved_path = os.path.join(section["OUT_DIR"], f"{agency}.yaml")
    if os.path.exists(approved_path):
        raise writer.ReviewError(f"승인본이 이미 있습니다: {agency}.yaml (덮어쓰지 않음). 새 이름으로 하려면 --as {agency}_v2")

    # 2) 검토표 반영 → 로더 검사 → 새 파일
    draft_sha256 = writer.file_sha256(draft_path)
    rules, counts, changed_lines = draft.approved_rules(rows=draft.read_review(review_path), draft_sha256=draft_sha256,
                                                        allowed_periods=section["PERIODS"], dispositions=section["DISPOSITIONS"])
    source = writer.read_draft(draft_path)["SOURCE"]
    source["draft_sha256"] = draft_sha256
    disposition_line = "30년 이상 = 이관, 그 밖 = 폐기 원칙(archive30)으로 채운 값이 있음" if source["disposition_rule"] == "archive30" else "원문 또는 담당자가 적은 값"
    head_lines = draft.approved_head(draft_name=os.path.basename(draft_path), draft_sha256=draft_sha256,
                                     source_line=f"{source['file']} (sha256 {source['source_sha256']})", disposition_line=disposition_line, counts=counts)
    yaml_text = draft.render_yaml(head_lines=head_lines, source=source, rules=rules)
    error = draft.check_with_loader(yaml_text=yaml_text, allowed_periods=section["PERIODS"], dispositions=section["DISPOSITIONS"])
    if error:
        print(f"[error]retention_draft=>로더 검사 실패: {error}")
        return 4
    writer.write_new(path=approved_path, text=yaml_text)
    print(f"*승인본: {approved_path} · 규칙 {counts['rules']}개 (코드 {len(rules['BY_CODE'])} · 분류 {len(rules['BY_DC_ID'])} · 폴더 {len(rules['BY_FOLDER'])})")
    print(f"*키가 없어 뺀 줄 {counts['no_key']} · 지운 줄 {counts['dropped']}")
    if changed_lines:
        print(f"*[주의] 코드나 보존기간이 원문과 달라진 줄 {counts['changed']}: {', '.join(map(str, changed_lines[:10]))} "
              "— 일부러 고친 것인지 확인하세요 (엑셀이 코드 앞의 0 을 지웠을 수 있음)")
    print(f"*적용하려면 settings.yaml 의 RETENTION (ENABLED: true, FILE: \"config/retention/{agency}.yaml\") 을 맞춘 뒤 서버를 다시 시작")
    return 0


#------------------------------------------------------------------
# 지난 판 · 새 판 비교 (이름은 초안 이름 kma · kma-2, 또는 규칙 yaml 경로)
#------------------------------------------------------------------
def show_diff(arguments, settings:dict, section:dict) -> int:
    paths:list = []
    for target in (arguments.diff, arguments.diff_with):
        if not target:
            raise writer.ReviewError("--diff <지난 판> --with <새 판> 을 함께 적어 주세요 (예: --diff kma --with kma-2)")
        path = target
        if not target.endswith((".yaml", ".yml")):
            draft_path_of(target, section)                         # 이름 검사
            path = review_path_of(target, section)
        is_allowed, message = validate_source_path(path=path, settings=settings)
        if not is_allowed:
            raise writer.ReviewError(message)
        if not os.path.isfile(path):
            raise writer.ReviewError(f"파일이 없습니다: {path}")
        paths.append(path)
    old_entries, new_entries = draft.load_for_compare(paths[0]), draft.load_for_compare(paths[1])
    changes = draft.compare_editions(old_entries=old_entries, new_entries=new_entries)
    counts = collections.Counter(change["kind"] for change in changes)
    print(f"*지난 판 {len(old_entries)}줄 → 새 판 {len(new_entries)}줄")
    print("*" + " · ".join(f"{kind} {counts[kind]}" for kind in draft.KIND_ORDER))
    for change in changes[:SHOW_CHANGES]:
        shown_name = f"{change['old_name']} → {change['name']}" if change["kind"] == "이름 바뀜?" else change["name"]
        print(f"  [{change['kind']}] {shown_name} : {change['old_period'] or '-'} → {change['new_period'] or '-'}")
    if len(changes) > SHOW_CHANGES:
        print(f"  … 그 밖에 {len(changes) - SHOW_CHANGES}줄")
    new_name = os.path.splitext(os.path.basename(paths[1]))[0].replace("_retention_review", "")
    change_path = os.path.join(section["WORK_DIR"], f"{new_name}_retention_diff.csv")
    draft.write_changes(path=change_path, changes=changes)
    print(f"*전체 목록: {change_path}")
    return 0


#------------------------------------------------------------------
# 시작점
# -out: exit_code:int = 0 성공 · 2 입력 거부 · 4 로더 검사 실패
#------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MD-032 기록관리기준표 → 보존기간 규칙 초안")
    parser.add_argument("--agency", default="", help="기관 키 (파일 이름이 됨, 예 kma)")
    parser.add_argument("--name", default="", help="표시 이름 (예 기상청 기록관리기준표)")
    parser.add_argument("--source", default="", help="기준표 문서 (xlsx · hwpx · hwp · docx · pdf)")
    parser.add_argument("--edition", default="", help="기준표 판 (예 2022)")
    parser.add_argument("--disposition-rule", default="", choices=["", "archive30"], help="처리 열이 없을 때 채울 원칙 (archive30 = 30년 이상 이관, 그 밖 폐기)")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 요약만")
    parser.add_argument("--approve", default="", help="승인할 초안 이름 (예 kma · kma-2)")
    parser.add_argument("--review", default="", help="검토표 경로 (비우면 WORK_DIR 의 <초안>_retention_review.csv)")
    parser.add_argument("--as", dest="approve_as", default="", help="승인본을 다른 이름으로 (예 kma_2025)")
    parser.add_argument("--diff", default="", help="지난 판 (초안 이름 또는 규칙 yaml 경로)")
    parser.add_argument("--with", dest="diff_with", default="", help="새 판 (초안 이름 또는 규칙 yaml 경로)")
    arguments = parser.parse_args(argv)
    try:
        settings = load_settings()
        section = merged_settings(settings=settings)
        if arguments.diff or arguments.diff_with:
            return show_diff(arguments=arguments, settings=settings, section=section)
        if arguments.approve:
            return approve_draft(arguments=arguments, section=section)
        return make_draft(arguments=arguments, settings=settings, section=section)
    except (writer.ReviewError, ValueError) as e:
        print(f"[error]retention_draft=>{e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
