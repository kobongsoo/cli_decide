#----------------------------------------------------------------------
# MD-033 측정 : 법 원문에 일부러 넣은 차이 20곳이 비교표에 나오는지 (SC-001 · 002 · 003)
# - 실행 : cd moai_decide && .venv/bin/python tools/policy_diff_eval.py --source <정보공개법 txt> [--no-model]
# - 방법 : 원문 사본(메모리 안)에서 한 곳만 바꿔 비교하고, 바꾸기 전 결과와 견줌. 한 번에 한 곳씩 20번
#     지침↔정책 : 바꾼 조항의 줄이 달라졌고 '확인할 것'(위쪽)에 있어야 찾은 것으로 침
#     판 비교   : 바뀐 조항이 정확히 그 하나만 나오고 맞는 정책 문구에 이어져야 찾은 것으로 침
# - 종료 코드 : 0 모두 찾음 · 1 놓친 것이 있음
#----------------------------------------------------------------------

import argparse
import os
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

import yaml                                                                                   # noqa: E402

from src.policy import policy_diff as diff                                                     # noqa: E402
from src.policy.criteria_draft.llm import LocalModel                                           # noqa: E402
from src.policy.criteria_draft.writer import file_sha256                                       # noqa: E402
from tools.criteria_draft import load_settings, merged_settings, read_document                 # noqa: E402
from tools.policy_diff import policy_path_of                                                   # noqa: E402

ITEM:str = "제9조 제1항 제{}호"
# (종류, 바뀔 줄의 꼬리표, 원문 글, 바꾼 글)
CHANGES:list = [
    ("숫자", ITEM.format(6), "제2조제1호에 따른 개인정보", "제2조제2호에 따른 개인정보"),
    ("숫자", ITEM.format(5) + " 단서", "제13조제5항에 따라", "제13조제6항에 따라"),
    ("숫자", ITEM.format(3), "국민의 생명ㆍ신체 및 재산의 보호", "10명 이상 국민의 생명ㆍ신체 및 재산의 보호"),
    ("숫자", ITEM.format(8), "특정인에게 이익", "특정인 3명 이상에게 이익"),
    ("숫자", "제9조 제2항", "기간의 경과 등으로", "30년의 기간 경과 등으로"),
    ("예외", ITEM.format(6) + " 바목", "위촉한 개인의 성명ㆍ직업\n", "위촉한 개인의 성명ㆍ직업\n바. 사망한 지 오래된 사람의 이력에 관한 정보\n"),
    ("예외", ITEM.format(6) + " 라목", "라. 직무를 수행한 공무원의 성명ㆍ직위", "라. 직무를 수행한 공무원의 성명"),
    ("예외", ITEM.format(8) + " 단서", "불이익을 줄 우려가 있다고 인정되는 정보\n", "불이익을 줄 우려가 있다고 인정되는 정보. 다만, 이미 고시된 개발계획은 제외한다.\n"),
    ("예외", ITEM.format(2) + " 단서", "해칠 우려가 있다고 인정되는 정보\n3.", "해칠 우려가 있다고 인정되는 정보. 다만, 비밀이 해제된 외교문서는 제외한다.\n3."),
    ("예외", ITEM.format(7) + " 나목", "나. 위법ㆍ부당한 사업활동으로부터 국민의 재산 또는 생활을 보호하기", "나. 위법한 사업활동으로부터 국민의 재산을 보호하기"),
    ("조건", ITEM.format(2), "국가의 중대한 이익을 현저히 해칠", "국가의 이익을 해칠"),
    ("조건", ITEM.format(3), "재산의 보호에 현저한 지장을 초래할", "재산의 보호에 지장을 초래할"),
    ("조건", ITEM.format(1), "대통령령 및 조례로 한정한다", "대통령령ㆍ부령 및 조례로 한정한다"),
    ("조건", ITEM.format(4), "진행 중인 재판에 관련된", "진행 중이거나 확정된 재판에 관련된"),
    ("조건", ITEM.format(7), "경영상ㆍ영업상 비밀에", "경영상ㆍ영업상ㆍ기술상 비밀에"),
    ("부정어", ITEM.format(1), "비공개 사항으로 규정된 정보", "비공개 사항으로 규정되지 아니한 정보"),
    ("부정어", ITEM.format(6), "침해할 우려가 있다고 인정되는", "침해할 우려가 없다고 인정되지 아니하는"),
    ("부정어", ITEM.format(6) + " 나목", "부당하게 침해하지 아니하는 정보", "부당하게 침해하는 정보"),
    ("부정어", ITEM.format(4), "공정한 재판을 받을 권리를 침해한다고", "공정한 재판을 받을 권리를 침해하지 아니한다고"),
    ("부정어", "제9조 제2항", "비공개의 필요성이 없어진 경우", "비공개의 필요성이 남아 있는 경우"),
]


def signature(row) -> tuple:
    return row.guideline_text, row.kind, tuple(row.guideline_parts), tuple(row.policy_parts), tuple(row.flags)


def main() -> int:
    parser = argparse.ArgumentParser(description="MD-033 일부러 넣은 차이 20곳 측정")
    parser.add_argument("--source", required=True, help="정보공개법 원문 txt")
    parser.add_argument("--no-model", action="store_true")
    arguments = parser.parse_args()
    start_time = time.time()

    # 1) 준비 : 원문 · 정책 · 모델
    settings = load_settings()
    section = merged_settings(settings=settings)
    policy_path = policy_path_of(settings)
    before_sha256 = file_sha256(policy_path)
    with open(policy_path, encoding="utf-8") as policy_file:
        policy_text = policy_file.read()
    policy = yaml.safe_load(policy_text)
    memos = diff.decision_memos(policy_text)
    source_text = read_document(arguments.source, settings)["raw_text"]
    model = None
    if not arguments.no_model:
        model = LocalModel(base_url=section["LLM_BASE_URL"], model=section["LLM_MODEL"], timeout_sec=float(section["TIMEOUT_SEC"]))

    def compare(units:list) -> list:
        rows = diff.compare_guideline(units=units, policy=policy, memos=memos)["rows"]
        if model:
            diff.label_with_model(rows=rows, model=model)      # 같은 질문은 기억해 둔 답을 씀
        return rows

    # 2) 바꾸기 전 결과 · 1~8호 짝 (SC-001)
    base_units, _ = diff.units_of(doc={"raw_text": source_text, "blocks": []})
    base_rows = compare(base_units)
    base_signatures = {row.guideline_label: signature(row) for row in base_rows if row.guideline_label}
    paired = sorted({row.number for row in base_rows if row.guideline_label == ITEM.format(row.number) and row.policy_path.endswith(f"ITEMS.{row.number}")})
    print(f"*1~8호 짝: {len(paired)}/8")

    # 3) 한 곳씩 바꿔 보기 (SC-002)
    policy_hits, edition_hits = 0, 0
    for index, (kind, label, old_text, new_text) in enumerate(CHANGES):
        assert source_text.count(old_text) == 1, f"원문에서 한 번만 나와야 함({source_text.count(old_text)}): {old_text}"
        units, _ = diff.units_of(doc={"raw_text": source_text.replace(old_text, new_text), "blocks": []})
        row = next((row for row in compare(units) if row.guideline_label == label), None)
        is_changed = row is not None and signature(row) != base_signatures.get(label)
        is_policy_hit = is_changed and row.needs_review()
        changes = diff.compare_editions(old_units=base_units, new_units=units, policy=policy)
        is_edition_hit = [change["label"] for change in changes] == [label] and bool(changes[0]["links"])
        policy_hits += is_policy_hit
        edition_hits += is_edition_hit
        shown = f"{row.kind} {row.flags} {row.model_note}" if row else "줄 없음"
        print(f"  {index + 1:2d} [{kind}] {label} · 지침↔정책 {'O' if is_policy_hit else 'X'} · 판 비교 {'O' if is_edition_hit else 'X'} · {shown}")

    # 4) 정책 파일이 그대로인지 (SC-003)
    is_untouched = file_sha256(policy_path) == before_sha256
    print(f"*지침↔정책 {policy_hits}/{len(CHANGES)} · 판 비교 {edition_hits}/{len(CHANGES)} · 정책 파일 그대로 {is_untouched} · {time.time() - start_time:.1f}초")
    is_all_found = policy_hits == edition_hits == len(CHANGES) and len(paired) == 8 and is_untouched
    return 0 if is_all_found else 1


if __name__ == "__main__":
    sys.exit(main())
