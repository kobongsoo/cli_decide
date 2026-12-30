#----------------------------------------------------------------------
# 기준 문서의 종류 추정 (MD-047 웹 화면이 씀)
# - 실행 : guess_kind(doc, periods, dispositions)
# - 모델을 쓰지 않는다. 앞에서 만든 읽기 규칙(MD-030 · MD-032)이 실제로 몇 줄을 읽는지로 정한다
# - 확실하지 않으면 추정하지 않는다 (kind = '') → 화면에서 사람이 고름
#----------------------------------------------------------------------

#--------------------------------------------------------------------------------
# 호출 예시
# guess = guess_kind(doc=doc, periods=["1년", …], dispositions=["이관", …])
# guess["kind"], guess["reason"]   # 'retention', "기록관리기준표로 보입니다. 단위과제와 보존기간이 있는 표에서 833줄을 …"
#--------------------------------------------------------------------------------

import re

from src.policy import retention_draft
from src.policy.criteria_draft import segment

# 전역 변수들 선언
#----------------------------------------------------------------------
KIND_AGENCY:str = "agency"             # 비공개 세부기준
KIND_RETENTION:str = "retention"       # 기록관리기준표
KIND_GUIDELINE:str = "guideline"       # 법 · 정부 지침
KINDS:tuple = (KIND_AGENCY, KIND_RETENTION, KIND_GUIDELINE)
KIND_NAMES:dict = {KIND_AGENCY: "비공개 세부기준", KIND_RETENTION: "기록관리기준표", KIND_GUIDELINE: "법 · 정부 지침"}

MIN_NUMBERED_ROWS:int = 10             # 근거 호가 적힌 줄이 이보다 적으면 세부기준으로 보지 않음
HEAD_CHARS:int = 600                   # 법령 표시를 찾아볼 앞부분 글자 수
LAW_MARK = re.compile(r"\[\s*(?:법률|대통령령|총리령|[가-힣]*부령|[가-힣]*훈령|[가-힣]*예규|[가-힣]*고시)\s*제\s*[\d-]+\s*호")   # '[법률 제19408호'
MIN_GRADE_WORDS:dict = {"기밀": 3, "민감": 3, "등급": 10}    # C/S/O 등급을 다루는 지침인지 (N2SF 가이드라인 : 20 · 16 · 224번)


def document_text(doc:dict) -> str:
    texts = [str(block.get("text") or "") for block in doc.get("blocks") or []]
    return "\n".join(texts).strip() or str(doc.get("raw_text") or "").strip()


#------------------------------------------------------------------
# 문서 종류 추정
# -in : doc:dict = 파서 결과, periods · dispositions:list = 허용 보존기간 · 처리
# -out: guess:dict = {kind:'agency'|'retention'|'guideline'|'', reason:'화면에 보일 글', is_empty:글이 없는 문서인지}
#------------------------------------------------------------------
def guess_kind(doc:dict, periods:list, dispositions:list) -> dict:
    text = document_text(doc)
    if not text:
        return {"kind": "", "reason": "문서에서 글을 찾지 못했습니다. 그림으로만 된 스캔본일 수 있습니다.", "is_empty": True}

    # 1) 단위과제 · 보존기간 표가 있으면 기준표
    retention_rows, _ = retention_draft.read_rows(doc=doc, allowed_periods=periods, dispositions=dispositions)
    table_count = sum(1 for row in retention_rows if not row.is_unread)
    if table_count:
        return _guess(KIND_RETENTION, f"단위과제와 보존기간이 있는 표에서 {table_count}줄을 찾았습니다.")

    # 2) 근거 호가 적힌 줄이 많으면 세부기준
    split = segment.split_candidates(doc=doc)
    candidates = split["candidates"]
    numbered_count = sum(1 for candidate in candidates if candidate.numbers)
    if numbered_count >= MIN_NUMBERED_ROWS and numbered_count * 2 > len(candidates):
        return _guess(KIND_AGENCY, f"근거 호(제1호~제8호)가 적힌 줄 {numbered_count}개를 찾았습니다.")

    # 3) 앞부분에 법령 번호가 있거나, C/S/O 등급을 다루는 글이면 지침
    law_mark = LAW_MARK.search(text[:HEAD_CHARS])
    if law_mark:
        return _guess(KIND_GUIDELINE, f"앞부분에 법령 번호({law_mark.group(0).lstrip('[ ')})가 있습니다.")
    if all(text.count(word) >= count for word, count in MIN_GRADE_WORDS.items()):
        return _guess(KIND_GUIDELINE, "기밀 · 민감 등급을 여러 번 다루는 글입니다.")

    # 4) 나머지는 단정하지 않음
    return {"kind": "", "reason": "어떤 문서인지 확실하지 않습니다. 아래에서 골라 주세요.", "is_empty": False}


def _guess(kind:str, reason:str) -> dict:
    return {"kind": kind, "reason": f"{KIND_NAMES[kind]} 문서로 보입니다. {reason}", "is_empty": False}
