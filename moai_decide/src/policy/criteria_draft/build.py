#----------------------------------------------------------------------
# 세부기준 초안 · 승인본 만들기의 알맹이 (MD-030 명령줄과 MD-047 웹 화면이 함께 씀)
# - 설치 : 없음
# - 실행 : tools/criteria_draft.py (명령줄) · src/server/criteria_admin.py (웹 화면) 이 부른다
# - 파일을 쓰지 않는다. 만든 글(yaml_text)과 후보를 돌려주기만 한다 → 어디에 쓸지는 부르는 쪽이 정함
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시
# result = build_draft(doc=doc, info={"agency": "busan", "name": "부산광역시", …}, options={…}, model=None, report=print)
# if result.error: …          # 서버 로더가 거부한 까닭
# approved = build_approved(rows=review_rows, draft_yaml=text, draft_sha256=sha, …)
#--------------------------------------------------------------------------------

import collections
import os
import time
from dataclasses import dataclass, field

import yaml   # pip install PyYAML

from src.policy.criteria_draft import assign, group, segment, writer

# CRITERIA_DRAFT 설정 기본값 (명령줄 · 웹 화면이 같은 값을 씀)
DEFAULT_DRAFT_SETTINGS:dict = {
    "LLM_BASE_URL": "", "LLM_MODEL": "", "TIMEOUT_SEC": 180, "ASSIGN_MODE": "rule_then_llm", "ASSIGN_MIN_PROB": 0.7,
    "MAX_EXAMPLES": 5, "OUT_DIR": "config/agency_criteria", "WORK_DIR": "data/criteria_draft",
}
PROGRESS_EVERY:int = 50        # 몇 행마다 '묶는 중' 을 알릴지


#------------------------------------------------------------------
# 초안 만들기 결과
#------------------------------------------------------------------
@dataclass
class DraftResult:
    yaml_text:str = ""
    error:str = ""                                    # 서버 로더가 거부한 까닭 ('' 이면 통과)
    items:list = field(default_factory=list)          # [DraftItem, …]
    candidates:list = field(default_factory=list)     # [Candidate, …] (원문 행 모두)
    doc_format:str = ""                               # table | article | lines


#------------------------------------------------------------------
# 호 설명 (cso_policy.yaml 의 ITEMS)  → {'1': '…', …, '8': '…'}
# -in : policy_path = 'config/cso_policy.yaml'
#------------------------------------------------------------------
def read_item_texts(policy_path:str) -> dict:
    with open(policy_path, encoding="utf-8") as policy_file:
        policy = yaml.safe_load(policy_file)
    texts:dict = {}
    for label in policy["LABELS"].values():
        for number, text in (label.get("ITEMS") or {}).items():
            if str(number) in "12345678":
                texts[str(number)] = str(text)
    return texts


#------------------------------------------------------------------
# 문서 → 세부기준 초안
# -in : doc:dict = 파서 결과
# -in : info:dict = {agency, name, source, source_version, source_file, source_sha256}
# -in : options:dict = {max_choices, max_examples, min_prob, item_texts}
# -in : model = LocalModel 또는 None (None 이면 모델 없이 규칙만)
# -option : report = 진행 글을 받는 함수 (명령줄은 print), progress = 숫자를 받는 함수 (단계 이름, 끝난 수, 전체 수)
# -out: DraftResult. 후보가 없거나 호를 하나도 못 정하면 ReviewError
#------------------------------------------------------------------
def build_draft(doc:dict, info:dict, options:dict, model, report=None, progress=None) -> DraftResult:
    report = report or (lambda text: None)
    progress = progress or (lambda stage, done, total: None)
    start_time = time.time()

    # 1) 문서 → 후보 행
    split = segment.split_candidates(doc=doc)
    candidates, stats = split["candidates"], split["stats"]
    if not candidates:
        raise writer.ReviewError("세부기준으로 볼 행을 찾지 못했습니다 (글이 없는 스캔본이거나 세부기준 표 · 조문이 없음)")
    methods = collections.Counter(candidate.method for candidate in candidates)
    report(f"*읽은 블록 {stats['blocks']} · 표 {stats['tables']} (세부기준이 아니라 건너뜀 {stats['skipped_tables']}) · 형식 {split['format']} "
           f"· OCR 블록 {stats['ocr_blocks']}")
    report(f"*후보 {len(candidates)}행 · 규칙 {methods['rule']} · 합친 칸 {methods['inherit']} · 제목 {methods['heading']} "
           f"· 깨진 쪽 {methods['loose']} · 숫자 없음 {methods['none']}")
    if split["format"] != "table":
        # 2026-12-23 실측 : 조문형 1건에서 호가 붙은 17개 가운데 9개가 절차 조항(위원회 운영 등)이었음
        report("*[주의] 세부기준 표가 아닌 문서입니다. 비공개 기준이 아닌 줄이 섞일 수 있으니 검토표를 모두 확인하세요")

    # 2) 숫자 없는 행만 모델에게 묻기
    if model is not None:
        asked = assign.assign_with_model(candidates=candidates, model=model, item_texts=options["item_texts"], min_prob=float(options["min_prob"]),
                                         progress=lambda done, total: progress("assign", done, total))
        report(f"*모델에게 호를 물은 행 {asked} · 모델 {os.path.basename(model.model)}")

    # 3) 묶기 (두 호에 걸친 행은 호마다 한 번씩 센다)
    total_count = sum(len(candidate.numbers) for candidate in candidates)
    grouped_rows:list = []

    def show_progress(number:int, group_count:int):
        grouped_rows.append(number)
        progress("group", len(grouped_rows), total_count)
        if len(grouped_rows) % PROGRESS_EVERY == 0:
            report(f"*묶는 중: {len(grouped_rows)}행 (지금 {number}호 · 묶음 {group_count}개) · {time.time() - start_time:.0f}초")

    max_items = int(options["max_choices"]) - 1
    items = group.build_items(candidates=candidates, max_items=max_items, max_examples=int(options["max_examples"]), model=model, progress=show_progress)
    unassigned = sum(1 for candidate in candidates if not candidate.numbers)
    report(f"*호 배정 {len(candidates) - unassigned} (미배정 {unassigned}) · 세부항목 {len(items)}개 (호당 최대 {max_items})")
    if not items:
        raise writer.ReviewError("호를 정한 행이 하나도 없습니다")

    # 4) YAML 만들고 서버 로더로 검사
    head_lines = writer.draft_head(info=info, items=items, model_name=os.path.basename(model.model) if model else "")
    yaml_text = writer.render_yaml(head_lines=head_lines, info=info, items_section=writer.items_section_of(items))
    error = writer.check_with_loader(yaml_text=yaml_text, agency=info["agency"], max_choices=int(options["max_choices"]))
    return DraftResult(yaml_text=yaml_text, error=error, items=items, candidates=candidates, doc_format=split["format"])


#------------------------------------------------------------------
# 검토표 → 승인본 글
# -in : rows:list = 검토표 줄들, draft_yaml:str = 초안 글, draft_sha256:str = 초안 지문
# -in : agency:str = 'busan' (승인본의 기관 키), draft_name:str = 'busan.draft.yaml' (머리 주석에 적음)
# -out: yaml_text:str, counts:dict = {items, rows, dropped}, error:str ('' 이면 로더 통과)
#------------------------------------------------------------------
def build_approved(rows:list, draft_yaml:str, draft_sha256:str, agency:str, draft_name:str, max_choices:int):
    items_section, counts = writer.approved_section(rows=rows, draft_sha256=draft_sha256)
    draft = yaml.safe_load(draft_yaml)
    source_line = ""
    for line in draft_yaml.splitlines():
        if line.startswith("# - 원문 : "):
            source_line = line[len("# - 원문 : "):].strip()
            break
    info = {"agency": agency, "name": draft["NAME"], "source": draft["SOURCE"], "source_version": draft["SOURCE_VERSION"], "source_line": source_line}
    head_lines = writer.approved_head(info=info, draft_name=draft_name, draft_sha256=draft_sha256, counts=counts)
    yaml_text = writer.render_yaml(head_lines=head_lines, info=info, items_section=items_section)
    return yaml_text, counts, writer.check_with_loader(yaml_text=yaml_text, agency=agency, max_choices=max_choices)
